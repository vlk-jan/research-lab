"""Unified append-only event log (<state_dir>/events.jsonl) and wake-up retry checks.

    append(state_dir, kind, **data)             append one JSON line under a thread lock, refusing symlinks
    tail(state_dir, *, since, kind, limit)      read the newest matching events, tolerating malformed lines
    due_wakes(state_dir, now, *, cooldown_s)    undelivered closed job reports not retried within cooldown_s

Every line is a JSON object `{"t": <unix seconds>, "kind": "<event>", ...}` with ASCII control
characters sanitized. When the log exceeds MAX_LINES or MAX_BYTES, it is trimmed atomically to
the newest KEEP_LINES lines (and within MAX_BYTES).
"""
import json
import math
import os
import re
import stat
import tempfile
import threading
import time

FILE = "events.jsonl"
RULES_FILE = "rules.json"
MAX_LINES = 3000
KEEP_LINES = 2000
MAX_BYTES = 2 * 1024 * 1024
WAKE_KINDS = ("wake_retry", "job_wake")
LOCK = threading.Lock()

_CTRL_SPACE = re.compile(r"[\t\n\r]+")
_CTRL_DROP = re.compile(r"[\x00-\x1f\x7f]+")


def _clean(value):
    """Sanitize ASCII control characters recursively for safe single-line JSONL output."""
    if isinstance(value, str):
        return _CTRL_DROP.sub("", _CTRL_SPACE.sub(" ", value))
    if isinstance(value, dict):
        return {_clean(str(k)): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return _clean(str(value))


def _open_regular_ro(path):
    """Open an existing regular file read-only without following symlinks."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise OSError(f"{path} is not a regular file")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _trim_locked(state_dir, path):
    """Trim events.jsonl to at most KEEP_LINES lines and MAX_BYTES bytes. Caller holds LOCK."""
    fd = _open_regular_ro(path)
    with os.fdopen(fd, "rb") as f:
        lines = f.readlines()
    total_bytes = sum(len(ln) for ln in lines)
    if len(lines) <= MAX_LINES and total_bytes <= MAX_BYTES:
        return
    kept = lines[-KEEP_LINES:] if KEEP_LINES > 0 else []
    kept_bytes = sum(len(ln) for ln in kept)
    while len(kept) > 1 and kept_bytes > MAX_BYTES:
        kept_bytes -= len(kept.pop(0))
    tfd, tmp = tempfile.mkstemp(prefix=".events-", dir=state_dir)
    try:
        with os.fdopen(tfd, "wb") as f:
            f.writelines(kept)
        # Re-verify destination is not a symlink before replacing.
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{path} is not a regular file")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def append(state_dir, kind, **data):
    """Append one JSON event line to <state_dir>/events.jsonl under LOCK, refusing symlinks."""
    ts = data.pop("t", None)
    if type(ts) in (int, float) and 0 <= ts < math.inf:
        ts = int(ts)
    else:
        ts = int(time.time())
    rec = {"t": ts, "kind": _clean(str(kind or ""))}
    for k, v in data.items():
        if v is not None:
            rec[_clean(str(k))] = _clean(v)
    line = (json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    if len(line) > MAX_BYTES:
        raise OSError("Event exceeds the log size limit")

    os.makedirs(state_dir, exist_ok=True)
    path = os.path.join(state_dir, FILE)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
    with LOCK:
        fd = os.open(path, flags, 0o644)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise OSError(f"{path} is not a regular file")
            # A partial final line from an interrupted write must not swallow the next event.
            if st.st_size and os.pread(fd, 1, st.st_size - 1) != b"\n":
                line = b"\n" + line
            if os.write(fd, line) != len(line):
                raise OSError("Incomplete event write")
            size = os.fstat(fd).st_size
        finally:
            os.close(fd)
        # Minimum possible JSON line `{"t":0,"kind":""}\n` is 18 bytes; skip scanning tiny files.
        if size > MAX_BYTES or size >= MAX_LINES * 16:
            _trim_locked(state_dir, path)
    return rec


def tail(state_dir, *, since=None, kind=None, limit=100):
    """Read newest matching events from <state_dir>/events.jsonl, tolerating malformed lines and refusing symlinks."""
    if limit is not None and limit <= 0:
        return []
    path = os.path.join(state_dir, FILE)
    try:
        fd = _open_regular_ro(path)
    except FileNotFoundError:
        return []
    if isinstance(kind, str):
        kinds = {kind} if kind else None
    elif kind is not None:
        kinds = set(kind)
    else:
        kinds = None

    matched = []
    with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            raw = raw.strip()
            if not raw:
                continue
            try:
                ev = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            if not isinstance(ev, dict) or not isinstance(ev.get("kind"), str):
                continue
            t = ev.get("t")
            if type(t) not in (int, float) or not 0 <= t < math.inf or (since is not None and t < since):
                continue
            if kinds is not None and ev.get("kind") not in kinds:
                continue
            matched.append(ev)
    if limit is not None and len(matched) > limit:
        return matched[-limit:]
    return matched


def due_wakes(state_dir, now=None, *, cooldown_s=300):
    """Return undelivered closed job reports in rules.json that have not been retried within cooldown_s."""
    now = time.time() if now is None else float(now)
    rules_path = os.path.join(state_dir, RULES_FILE)
    try:
        fd = _open_regular_ro(rules_path)
    except FileNotFoundError:
        return []
    with os.fdopen(fd, "r", encoding="utf-8") as f:
        try:
            items = json.load(f)
        except (ValueError, RecursionError):
            return []
    if not isinstance(items, list):
        return []

    pending = []
    for item in items:
        if not isinstance(item, dict) or item.get("kind") != "job":
            continue
        jid = item.get("id")
        ended = item.get("ended")
        if (not isinstance(jid, str) or not jid
                or item.get("wake") != "pending"
                or item.get("status") in ("waiting", "running")
                or type(ended) not in (int, float) or not 0 <= ended < math.inf):
            continue
        pending.append(item)
    if not pending:
        return []

    last_wake = {}
    for ev in tail(state_dir, kind=WAKE_KINDS, limit=None):
        jid = ev.get("id") or ev.get("job_id")
        t = ev.get("t")
        if isinstance(jid, str) and isinstance(t, (int, float)) and not isinstance(t, bool):
            prev = last_wake.get(jid)
            if prev is None or t > prev:
                last_wake[jid] = t

    due = []
    for item in pending:
        jid = item["id"]
        last = last_wake.get(jid)
        if last is None or (now - last) >= cooldown_s:
            row = dict(id=jid, name=item.get("name"), status=item.get("status"), ended=item.get("ended"), last_wake=last)
            if item.get("page"):
                row["page"] = item["page"]
            due.append(row)
    return due
