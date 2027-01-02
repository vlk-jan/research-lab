"""Recurring schedules loaded from optional lab/schedules.json.

Each schedule entry specifies:
  - id: unique identifier ([A-Za-z0-9][A-Za-z0-9_.-]{0,63})
  - kind: "briefing", "check", or "rule"
  - every_hours (positive number) OR at ("HH:MM" local time)
  - enabled: bool (default True)
  - for kind == "rule": who (character id), request (prompt text), optional page, because

Last-run timestamps are persisted atomically in <state_dir>/schedules_state.json
so schedules do not double-fire across server restarts.
"""
import json
import os
import re
import stat
import sys
import tempfile
import time

import budget

KINDS = ("briefing", "check", "rule")
ID_RX = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
AT_RX = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
WHO_RX = re.compile(r"[a-z]+")
KNOWN_KEYS = {"id", "kind", "every_hours", "at", "who", "request", "page", "because", "enabled"}
STATE_FILE = "schedules_state.json"
NOT_TAKEN = {}   # (state folder, id) -> the history of an entry from before work that did not start, until it is written back


def schedules_file(root):
    """Locate schedules.json under <root>/lab/schedules.json (or <root>/schedules.json)."""
    p = os.path.join(root, "lab", "schedules.json")
    if os.path.exists(p):
        return p
    p2 = os.path.join(root, "schedules.json")
    if os.path.exists(p2):
        return p2
    return p


def _read(path):
    with open(path, encoding="utf-8", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("expected a regular file")
        return json.load(f)


def validate(path):
    """Validate schedules.json at path. Returns (valid_entries, problems). Never raises."""
    if not path:
        return [], []
    try:
        raw = _read(path)
    except FileNotFoundError:
        return [], []
    except (OSError, ValueError, RecursionError) as e:
        return [], [f"schedules.json could not be read: {e}"]
    if not isinstance(raw, list):
        return [], ["schedules.json must hold a JSON list of schedule entries"]

    valid, problems, seen = [], [], set()
    for idx, entry in enumerate(raw):
        label = f"entry #{idx}"
        if not isinstance(entry, dict):
            problems.append(f"{label}: schedule entry must be a JSON object")
            continue
        sid = entry.get("id")
        if not isinstance(sid, str) or not ID_RX.fullmatch(sid):
            problems.append(f"{label}: id {sid!r} must be a non-empty identifier (letters, digits, . _ -)")
            continue
        label = f"schedule {sid!r}"
        if sid in seen:
            problems.append(f"{label}: duplicate schedule id")
            continue

        extra = set(entry) - KNOWN_KEYS
        if extra:
            problems.append(f"{label}: unknown keys {', '.join(sorted(map(repr, extra)))}")
            continue

        kind = entry.get("kind")
        if kind not in KINDS:
            problems.append(f"{label}: kind {kind!r} must be one of {', '.join(KINDS)}")
            continue

        enabled = entry.get("enabled", True)
        if not isinstance(enabled, bool):
            problems.append(f"{label}: enabled {enabled!r} must be true or false")
            continue

        has_every = "every_hours" in entry and entry["every_hours"] is not None
        has_at = "at" in entry and entry["at"] is not None
        if has_every == has_at:
            problems.append(f"{label}: must specify either 'every_hours' or 'at' (not both or neither)")
            continue

        clean = dict(id=sid, kind=kind, enabled=enabled)
        if has_every:
            eh = entry["every_hours"]
            if type(eh) not in (int, float) or not 0 < eh <= sys.float_info.max / 3600:
                problems.append(f"{label}: every_hours {eh!r} must be a positive number")
                continue
            clean["every_hours"] = float(eh)
        else:
            at = entry["at"]
            m = AT_RX.fullmatch(at) if isinstance(at, str) else None
            if not m:
                problems.append(f"{label}: at {at!r} must be a time of day in HH:MM format")
                continue
            clean["at"] = f"{int(m.group(1)):02d}:{m.group(2)}"

        if kind == "rule":
            who = entry.get("who")
            req = entry.get("request")
            if not isinstance(who, str) or not WHO_RX.fullmatch(who):
                problems.append(f"{label}: rule schedule requires a valid character id in 'who'")
                continue
            if not isinstance(req, str) or not req.strip():
                problems.append(f"{label}: rule schedule requires a non-empty 'request'")
                continue
            clean["who"] = who
            clean["request"] = req.strip()
            page = entry.get("page")
            if page is not None:
                if not isinstance(page, str) or os.path.isabs(page) or ".." in page.split("/"):
                    problems.append(f"{label}: page {page!r} must be a relative path under pages/")
                    continue
                clean["page"] = page
            because = entry.get("because")
            if because is not None:
                if not isinstance(because, str):
                    problems.append(f"{label}: because must be a string")
                    continue
                clean["because"] = because.strip()

        seen.add(sid)
        valid.append(clean)

    return valid, problems


def load_state(state_dir):
    """Only a missing file is a first run. Losing history can replay paid work."""
    path = os.path.join(state_dir, STATE_FILE)
    try:
        data = _read(path)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as e:
        raise ValueError(f"{STATE_FILE} could not be read: {e}") from e
    if not isinstance(data, dict) or any(_last_run(data, sid) is None for sid in data):
        raise ValueError(f"{STATE_FILE} contains invalid schedule history")
    return data


def save_state(state_dir, state):
    """Atomically write schedule state to <state_dir>/schedules_state.json."""
    os.makedirs(state_dir, exist_ok=True)
    path = os.path.join(state_dir, STATE_FILE)
    fd, tmp = tempfile.mkstemp(prefix=".schedules-", dir=state_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _put_back(state_dir, state):
    """Work that did not start is due again: its history of before, also after a write of it that failed."""
    mine = {k: old for k, old in NOT_TAKEN.items() if k[0] == state_dir}
    if not mine:
        return
    for (_, sid), old in mine.items():
        state.pop(sid, None)
        if old is not None:
            state[sid] = old
    save_state(state_dir, state)
    for k in mine:
        del NOT_TAKEN[k]


def _last_run(state, sid):
    if not isinstance(state, dict):
        return None
    val = state.get(sid)
    if isinstance(val, dict):
        val = val.get("last_run")
    if type(val) in (int, float) and 0 <= val <= sys.float_info.max:
        return float(val)
    return None


def _scheduled_today(at_str, now):
    hh, mm = map(int, at_str.split(":"))
    lt = time.localtime(now)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, lt.tm_wday, lt.tm_yday, -1))


def due(entries, state, now=None):
    """Return the subset of enabled schedule entries that are due at `now`."""
    now = time.time() if now is None else float(now)
    out = []
    for entry in entries or []:
        if not entry.get("enabled", True):
            continue
        sid = entry.get("id")
        last = _last_run(state, sid)
        if "every_hours" in entry:
            interval = float(entry["every_hours"]) * 3600.0
            if last is None or (now - last) >= interval:
                out.append(entry)
        elif "at" in entry:
            sched_ts = _scheduled_today(entry["at"], now)
            if now >= sched_ts and (last is None or last < sched_ts):
                out.append(entry)
    return out


def tick(root, state_dir, *, cfg=None, now=None, handlers=None, schedules_path=None):
    """Evaluate due schedules and trigger them safely, respecting daily_budget hard stop.
    handlers: {kind: function(entry)}. One that returns False (busy) or raises has not taken the entry, which stays due."""
    now = time.time() if now is None else float(now)
    path = schedules_path if schedules_path is not None else schedules_file(root)
    entries, problems = validate(path)
    if not entries:
        return dict(triggered=[], paused_by_budget=False, problems=problems)

    if cfg is None:
        try:
            import project
            cfg = project.config()
        except Exception:  # noqa: BLE001
            cfg = {}

    day = time.strftime("%Y-%m-%d", time.localtime(now))
    if cfg.get("daily_budget") and budget.status(cfg, state_dir, today=day)["reached"]:
        return dict(triggered=[], paused_by_budget=True, problems=problems)

    try:
        state = load_state(state_dir)
    except ValueError as e:
        return dict(triggered=[], paused_by_budget=False, problems=[*problems, str(e)])
    _put_back(state_dir, state)
    ready = due(entries, state, now)
    if not ready:
        return dict(triggered=[], paused_by_budget=False, problems=problems)

    triggered = []
    handlers = handlers or {}
    for entry in ready:
        sid, kind = entry["id"], entry["kind"]
        queued = True
        if kind == "rule" and kind not in handlers:
            import rules
            # The previous timestamp stays the same until the queue write has been acknowledged.
            try:
                queued = rules.put(entry["who"], entry.get("because") or f"schedule:{sid}", entry.get("page"), entry["request"],
                                   schedule_slot=f"{sid}:{_last_run(state, sid)}")
            except (OSError, ValueError) as e:
                print(f"schedules: {sid} ({kind}): {e!r}", flush=True)
                problems.append(f"schedule {sid!r} could not be queued: {e}")
                continue
            state[sid] = dict(last_run=now, kind=kind)
            save_state(state_dir, state)
        else:
            # Counted as run before it starts: a write that fails, or a Lab that stops, after the start must not start paid work again.
            before = state.get(sid)
            state[sid] = dict(last_run=now, kind=kind)
            save_state(state_dir, state)
            taken = True
            try:
                if kind in handlers:
                    taken = handlers[kind](entry) is not False
                elif kind == "briefing":
                    import chatelaine
                    chatelaine.write_briefing(direct=True)
                elif kind == "check":
                    import server
                    server.check()
            except Exception as e:  # noqa: BLE001
                print(f"schedules: {sid} ({kind}): {e!r}", flush=True)
                problems.append(f"schedule {sid!r} could not start: {e}")
                taken = False
            if not taken:
                NOT_TAKEN[state_dir, sid] = before
                _put_back(state_dir, state)
                continue
        if queued:
            triggered.append(sid)

    return dict(triggered=triggered, paused_by_budget=False, problems=problems)
