"""One-time host/browser pairing codes (`lab pair` and `POST /api/pair/redeem`).

    create_code(state_dir, *, ttl_s=300)    mint a 64-bit code formatted XXXX-XXXX-XXXX-XXXX; stores only SHA-256 hash + expiry
    redeem(state_dir, code, *, now=None)    constant-time SHA-256 lookup, deletes on first valid use, returns True/False
    allow_attempt(key, *, now=None)         sliding-window rate limit check for /api/pair/redeem
    record_attempt(key, *, ok=False)        record a pairing attempt (clears window on success)
    reset_rate_limit()                      clear in-memory rate-limit counters

Codes are stored in <state_dir>/pairing.json with mode 0o600, refusing symlinks via O_NOFOLLOW.
Both hold the lock file (_locked), which owner.py also holds to change the file of sign-ins. While another holds it they
raise BlockingIOError after LOCK_WAIT_S. Plaintext codes are never written to disk; at most MAX_CODES active hashes are kept.
"""
import fcntl
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import stat
import tempfile
import threading
import time
from contextlib import contextmanager

FILE = "pairing.json"
LOCK = "lock"
LOCK_WAIT_S = 2
MAX_CODES = 5
DEFAULT_TTL_S = 300
MAX_TTL_S = 86400
MAX_FILE_BYTES = 65536
MAX_ATTEMPTS = 5
WINDOW_S = 300

CODE_RE = re.compile(r"^[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}$")
HASH_RE = re.compile(r"^[0-9a-f]{64}$")

_RATE_LOCK = threading.Lock()
_ATTEMPTS = {}


def _now(now):
    if now is None:
        return time.time()
    if isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now):
        raise ValueError("now must be a finite number")
    return float(now)


def _normalize(code):
    if not isinstance(code, str):
        return None
    norm = code.strip().upper()
    return norm if CODE_RE.fullmatch(norm) else None


def _hash_code(norm_code):
    return hashlib.sha256(norm_code.encode("ascii")).hexdigest()


@contextmanager
def _locked(state_dir, wait=None):
    """Hold the lock file of state_dir, which the CLI and the server share; BlockingIOError when it is still busy after wait seconds (LOCK_WAIT_S).
    The agents' sandbox lets them read the folder, and flock asks for no more than an open file. So the lock file opens for writing only
    (mode 0200), which the sandbox denies them, and nobody waits without an end for one who gets hold of it all the same."""
    top = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(LOCK, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o200, dir_fd=top)
    finally:
        os.close(top)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o200 or st.st_nlink != 1:
            raise OSError(f"{os.path.join(state_dir, LOCK)} is not the Lab's own lock file. Remove it and try again.")
        end = time.monotonic() + (LOCK_WAIT_S if wait is None else wait)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise BlockingIOError(f"{os.path.join(state_dir, LOCK)} is held by another process. Try again.") from None
            time.sleep(0.02)
        yield
    finally:
        os.close(fd)


def _read_entries(state_dir):
    """Read raw entries from <state_dir>/pairing.json without following symlinks.
    Returns [] if the file does not exist; raises OSError if it is a symlink or non-regular file."""
    path = os.path.join(state_dir, FILE)
    if not os.path.lexists(path):
        return []
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_nlink != 1 or st.st_size > MAX_FILE_BYTES:
            raise OSError(f"{path} is not a valid regular pairing file")
        with os.fdopen(fd, "rb") as f:
            fd = None
            raw = f.read(MAX_FILE_BYTES + 1)
    finally:
        if fd is not None:
            os.close(fd)
    if len(raw) > MAX_FILE_BYTES:
        raise OSError(f"{path} exceeds size limit")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return []
    items = data.get("codes") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        h, exp = item.get("hash"), item.get("exp")
        if (isinstance(h, str) and HASH_RE.fullmatch(h)
                and isinstance(exp, (int, float)) and not isinstance(exp, bool) and math.isfinite(exp)):
            out.append({"hash": h, "exp": float(exp)})
    return out


def _write_entries(state_dir, entries):
    """Atomically write entries to <state_dir>/pairing.json with mode 0o600, refusing symlinks."""
    path = os.path.join(state_dir, FILE)
    if os.path.lexists(path):
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise OSError(f"{path} is a symlink or not a regular file")
    payload = (json.dumps({"codes": entries}, separators=(",", ":")) + "\n").encode("utf-8")
    tfd, tmp = tempfile.mkstemp(prefix=".pairing-", dir=state_dir)
    try:
        os.fchmod(tfd, 0o600)
        with os.fdopen(tfd, "wb") as f:
            tfd = None
            f.write(payload)
        if os.path.lexists(path):
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                raise OSError(f"{path} is a symlink or not a regular file")
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except BaseException:
        if tfd is not None:
            os.close(tfd)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def create_code(state_dir, *, ttl_s=DEFAULT_TTL_S, now=None):
    """Mint a one-time pairing code and persist only its SHA-256 hash and expiry."""
    if isinstance(ttl_s, bool) or not isinstance(ttl_s, (int, float)) or not math.isfinite(ttl_s) or not (0 < ttl_s <= MAX_TTL_S):
        raise ValueError(f"ttl_s must be between 0 and {MAX_TTL_S}")
    raw = secrets.token_hex(8).upper()
    code = f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}-{raw[12:16]}"
    digest = _hash_code(code)
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    with _locked(state_dir):
        existing = _read_entries(state_dir)
        t = _now(now)
        active = [e for e in existing if e["exp"] > t]
        active.append({"hash": digest, "exp": t + float(ttl_s)})
        active = active[-MAX_CODES:]
        _write_entries(state_dir, active)
    return code


def redeem(state_dir, code, *, now=None):
    """Redeem a one-time pairing code. Deletes it immediately on first valid use. BlockingIOError: the lock is busy, so nothing is known of the code."""
    norm = _normalize(code)
    if norm is None:
        return False
    target = _hash_code(norm)
    try:
        with _locked(state_dir):
            entries = _read_entries(state_dir)
            t = _now(now)
            active = [e for e in entries if e["exp"] > t]
            remaining = [e for e in active if not hmac.compare_digest(e["hash"], target)]
            if len(remaining) == len(active):
                return False
            _write_entries(state_dir, remaining)
            return True
    except BlockingIOError:
        raise
    except OSError:
        return False


def allow_attempt(key="local", *, now=None):
    """Return True if key has not exceeded MAX_ATTEMPTS failed redemptions within WINDOW_S."""
    t = _now(now)
    cutoff = t - WINDOW_S
    with _RATE_LOCK:
        bucket = [ts for ts in _ATTEMPTS.get(key, ()) if ts > cutoff]
        if bucket:
            _ATTEMPTS[key] = bucket
        else:
            _ATTEMPTS.pop(key, None)
        return len(bucket) < MAX_ATTEMPTS


def record_attempt(key="local", *, ok=False, now=None):
    """Record a pairing redemption outcome for rate limiting."""
    t = _now(now)
    cutoff = t - WINDOW_S
    with _RATE_LOCK:
        if ok:
            _ATTEMPTS.pop(key, None)
            return
        bucket = [ts for ts in _ATTEMPTS.get(key, ()) if ts > cutoff]
        bucket.append(t)
        _ATTEMPTS[key] = bucket


def reset_rate_limit():
    """Clear all in-memory pairing rate-limit state."""
    with _RATE_LOCK:
        _ATTEMPTS.clear()
