"""Provider usage-limit detection, reset-time parsing, and persistent pause state.

When an automatic rule run or job fails because its provider hit a usage, rate,
or quota limit, the Lab records a provider pause in `<state_dir>/usage_limits.json`
and holds the queued item until `reset_at` instead of burning retries or failing
permanently.

    is_usage_limit(text)                      True if text reports a provider usage/rate/quota limit
    reported_reset(text, now=None)            the reset epoch seconds the provider reported, or None
    parse_reset_at(text, now=None)            the same, or a bounded default cooldown
    record(state_dir, family, reset_at, ...)  atomically persist a provider pause
    active(state_dir, now=None)               dict of currently active provider pauses
    blocked_until(state_dir, family, now=None) reset epoch if family is paused, else None
    clear_expired(state_dir, now=None)        drop expired pauses from disk; return cleared families
    clear(state_dir, family)                  drop the pause of one family before its end; True when there was one
"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import fcntl
import json
import os
import re
import stat
import tempfile
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

STATE_FILE = "usage_limits.json"
LOCK_FILE = ".usage_limits.lock"
DEFAULT_COOLDOWN = 900      # 15 minutes when no reset time is reported
MAX_COOLDOWN = 7 * 86400    # 7 days upper bound against bogus far-future timestamps
CLOCK_SKEW = 3600           # a pause recorded further ahead of the clock than this was recorded by a wrong clock
MAX_RESUMES = 3             # max automatic holds per queued item before failing permanently
MAX_WAITS = MAX_COOLDOWN // DEFAULT_COOLDOWN   # the same for holds without a reported reset whose attempt used nothing

FAMILY_RX = re.compile(r"[a-z0-9_-]{1,32}")

LIMIT_RX = re.compile(
    r"usage[\s_-]*limit"
    r"|rate[\s_-]*limit(?:ed|ing|s)?"
    r"|(?:hour|hourly|weekly|daily|session|opus|sonnet|haiku|usage|message|request)[\s_-]+limit[\s_-]+reached"
    r"|out of extra usage"
    r"|hit your (?:(?:usage|session|weekly|daily|opus|sonnet|haiku|rate)[\s_-]+)?limit"
    r"|quota[\s_-]*(?:exceeded|exhausted)"
    r"|exceeded (?:your )?(?:current )?quota"
    r"|insufficient[\s_-]*quota"
    r"|resource[\s_-]*exhausted"
    r"|too many requests"
    r"|\b429\b[^\n]{0,80}(?:rate|quota|limit|too many|try again|retry)",
    re.I,
)

ISO_RX = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)\b"
)

EPOCH_RX = re.compile(
    r"(?:resets?[\s_-]*at|ratelimit[\s_-]*reset|reset[\s_-]*time(?:stamp)?)"
    r"[\"']?\s*[:=\s]\s*[\"']?(\d{10}(?:\.\d+)?|\d{13})\b",
    re.I,
)

REL_PHRASE_RX = re.compile(
    r"(?:resets?\s+in|try\s+again\s+in|retry\s+(?:after|in)|available\s+in|wait(?:\s+for)?)\s+",
    re.I,
)

REL_PART_RX = re.compile(
    r"(\d+(?:\.\d+)?)\s*(days?|d|hours?|hrs?|h|milliseconds?|ms|minutes?|mins?|m|seconds?|secs?|s)(?=\b|\d)"
    r"\s*,?\s*(?:and\s+)?",
    re.I,
)

RETRY_AFTER_RX = re.compile(
    r"\bretry[-_\s]+after\s*[:=]\s*(?:(\d+(?:\.\d+)?)|([a-z]{3}, \d{2} [a-z]{3} \d{4} \d{2}:\d{2}:\d{2} GMT))\b",
    re.I,
)

CLOCK_RX = re.compile(
    r"\b(?:resets?(?: at)?|try again at)\s+(0?[1-9]|1[0-2])(?::([0-5]\d))?\s*(am|pm)\b"
    r"(?:\s*\(([A-Za-z0-9_+/-]+)\)|(?!\s*\())", re.I,
)


def _finite(val):
    return isinstance(val, (int, float)) and not isinstance(val, bool) and abs(val) < 1e300


def resume_problem(count, most=MAX_RESUMES):
    """An invalid queue counter must never grant another automatic attempt."""
    if type(count) is not int or count < 0:
        return "The usage-limit resume count is invalid."
    if count >= most:
        return f"Reached the maximum of {most} usage-limit resumes."


def next_hold(item, dated, spent):
    """(the counter of `item` raised by one hold, None), or (None, why it is not held again). A limit that names no reset
    (not dated) is asked again each DEFAULT_COOLDOWN, so an attempt it refused before any work (not spent) does not use up
    MAX_RESUMES: a weekly limit would end the run within the hour."""
    used = "usage_resumes" if dated or spent else "usage_waits"
    for key, most in (("usage_resumes", MAX_RESUMES), ("usage_waits", MAX_WAITS)):
        if problem := resume_problem(item.get(key, 0), most if key == used else float("inf")):
            return None, problem
    return {used: item.get(used, 0) + 1}, None


def attempt(item):
    """Which attempt of a queued item this is: part of the key under which its usage is logged."""
    return f"{item.get('usage_resumes', 0)}" + (f"-{item['usage_waits']}" if item.get("usage_waits") else "")


def is_usage_limit(text):
    """Return True when `text` looks like a Claude, Codex, or Gemini usage/rate/quota limit error."""
    if not isinstance(text, str) or not text.strip():
        return False
    return bool(LIMIT_RX.search(text))


def _bound(ts, now):
    if _finite(ts) and ts > now:
        return min(float(ts), now + MAX_COOLDOWN)
    return None


def parse_reset_at(text, now=None):
    """The reset that `text` reports, or `now + DEFAULT_COOLDOWN`."""
    now = time.time() if now is None else float(now)
    got = reported_reset(text, now)
    return now + DEFAULT_COOLDOWN if got is None else got


def reported_reset(text, now=None):
    """Extract a future reset epoch timestamp from `text`, or None."""
    now = time.time() if now is None else float(now)
    if not isinstance(text, str) or not text.strip():
        return None

    # 1. Explicit ISO-8601 timestamp
    for m in ISO_RX.finditer(text):
        raw = m.group(1).strip()
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        got = _bound(dt.timestamp(), now)
        if got is not None:
            return got

    # 2. Explicit Unix epoch timestamp (seconds or milliseconds)
    for m in EPOCH_RX.finditer(text):
        try:
            val = float(m.group(1))
        except ValueError:
            continue
        if val >= 1e12:
            val /= 1000.0
        got = _bound(val, now)
        if got is not None:
            return got

    # 3. Relative duration phrases ("resets in 2 hours", "try again in 45s", "resets in 1h 30m")
    for m in REL_PHRASE_RX.finditer(text):
        secs = 0.0
        pos = m.end()
        while part := REL_PART_RX.match(text, pos):
            pos = part.end()
            n = float(part[1])
            u = part[2].lower()
            if u.startswith("d"):
                secs += n * 86400.0
            elif u.startswith("h"):
                secs += n * 3600.0
            elif u == "ms" or u.startswith("milli"):
                secs += n / 1000.0
            elif u.startswith("m"):
                secs += n * 60.0
            else:
                secs += n
        got = _bound(now + secs, now)
        if got is not None:
            return got

    # 4. Retry-After can specify delay seconds or an absolute HTTP date.
    for seconds, date in RETRY_AFTER_RX.findall(text):
        try:
            reset = now + float(seconds) if seconds else parsedate_to_datetime(date).timestamp()
        except (ValueError, OverflowError, OSError):
            continue
        got = _bound(reset, now)
        if got is not None:
            return got

    # Claude and Codex print a wall clock, local to the CLI unless a zone is shown.
    for hour, minute, meridiem, zone in CLOCK_RX.findall(text):
        try:
            local = datetime.fromtimestamp(now, ZoneInfo(zone) if zone else None)
        except (ValueError, ZoneInfoNotFoundError, OSError, OverflowError):
            continue
        h = int(hour) % 12 + (12 if meridiem.lower() == "pm" else 0)
        reset = local.replace(hour=h, minute=int(minute or 0), second=0, microsecond=0)
        if reset == local.replace(second=0, microsecond=0):
            continue  # Minute precision cannot tell us whether this reset has already passed.
        # A repeated hour has two candidate timestamps. A skipped hour has no valid round trip.
        for day in (0, 1):
            target = reset + timedelta(days=day)
            for fold in (0, 1):
                stamp = target.replace(fold=fold).timestamp()
                if stamp > now and datetime.fromtimestamp(stamp, local.tzinfo) == target:
                    return stamp
            if target > local:
                break

    return None


def _clean_map(raw, written, now=None):
    """The entries of the state file that can be read. written: when the file was, which an entry without a usable
    recorded_at counts from, so that its bound does not move with each reading."""
    now = time.time() if now is None else float(now)
    if not isinstance(raw, dict):
        return {}
    out = {}
    for fam, entry in raw.items():
        if not isinstance(fam, str) or not FAMILY_RX.fullmatch(fam) or not isinstance(entry, dict):
            continue
        reset_at = entry.get("until") if entry.get("reset_at") is None else entry["reset_at"]   # until: an older name, which tools/cast.py reads too
        if not _finite(reset_at) or not 0 < reset_at < 253402214400:  # Leave room for local time before year 10000.
            continue
        made = entry.get("recorded_at")
        made = float(min(made, written)) if _finite(made) else written
        if made > now + CLOCK_SKEW:
            made = 0.0   # over: clear_expired removes it
        # from when it was recorded, so that a reset too far away still passes
        rec = dict(reset_at=min(float(reset_at), made + MAX_COOLDOWN), recorded_at=made)
        reason = entry.get("reason")
        if isinstance(reason, str) and reason.strip():
            rec["reason"] = " ".join(reason.split())[:300]
        else:
            rec["reason"] = ""
        out[fam] = rec
    return out


def reported(state_dir, now=None):
    path = os.path.join(state_dir, STATE_FILE)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return {}
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            return {}
        with os.fdopen(fd, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError, RecursionError):
        return {}
    return _clean_map(raw, st.st_mtime, now)


def _write(state_dir, data):
    os.makedirs(state_dir, exist_ok=True)
    path = os.path.join(state_dir, STATE_FILE)
    if os.path.islink(path):
        raise OSError(f"refusing to write through symlink: {path}")
    fd, tmp = tempfile.mkstemp(prefix=".usage_limits-", dir=state_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _lock_open(state_dir):
    os.makedirs(state_dir, exist_ok=True)
    lock_path = os.path.join(state_dir, LOCK_FILE)
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    return os.fdopen(fd, "w", encoding="utf-8")


def record(state_dir, family, reset_at, reason="", now=None):
    """Atomically record a provider pause for `family` until `reset_at`."""
    fam = str(family or "").strip().lower()
    if not FAMILY_RX.fullmatch(fam) or not _finite(reset_at):
        return {}
    now = time.time() if now is None else float(now)
    entry = dict(
        reset_at=float(reset_at),
        recorded_at=now,
        reason=" ".join(str(reason or "").split())[:300],
    )
    with _lock_open(state_dir) as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        data = reported(state_dir, now)
        data[fam] = entry
        _write(state_dir, data)
    return dict(entry)


def active(state_dir, now=None):
    """Return currently active provider pauses (`reset_at > now`) keyed by family."""
    now = time.time() if now is None else float(now)
    data = reported(state_dir, now)
    out = {}
    for fam, entry in sorted(data.items()):
        if entry["reset_at"] > now:
            out[fam] = dict(entry, remaining_s=round(entry["reset_at"] - now, 1))
    return out


def blocked_until(state_dir, family, now=None):
    """Return the active `reset_at` epoch for `family`, or None if not paused."""
    fam = str(family or "").strip().lower()
    if not FAMILY_RX.fullmatch(fam):
        return None
    entry = active(state_dir, now=now).get(fam)
    return entry["reset_at"] if entry else None


def clear_expired(state_dir, now=None):
    """Remove expired pauses (`reset_at <= now`) from disk. Returns list of cleared family names."""
    now = time.time() if now is None else float(now)
    path = os.path.join(state_dir, STATE_FILE)
    if not os.path.exists(path) or os.path.islink(path):
        return []
    with _lock_open(state_dir) as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        data = reported(state_dir, now)
        expired = [fam for fam, entry in sorted(data.items()) if entry["reset_at"] <= now]
        if not expired:
            return []
        kept = {fam: entry for fam, entry in data.items() if entry["reset_at"] > now}
        _write(state_dir, kept)
        return expired


def clear(state_dir, family):
    """Remove the pause of `family` from disk, expired or not. Returns True when there was one."""
    with _lock_open(state_dir) as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        data = reported(state_dir)
        if data.pop(family, None) is None:
            return False
        _write(state_dir, data)
        return True
