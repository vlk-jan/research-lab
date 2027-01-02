"""Which provider checks the owner has made on this machine. One file in the owner's private folder, outside every
project, turns on what stays off until such a check was made; `lab verify` writes it, and no agent may.

    CHECKS            name: (the command it is about, what the owner confirms)
    ok(check)         True only when the record says that this check passed on this machine
    entries()         {check: dict(t=..., version=...)} of this machine; {} when there is no record, or one that cannot be trusted
    put(check, version), clear(check)       for `lab verify`

Missing, damaged, linked or open to another account: every check counts as not made.
"""
from contextlib import contextmanager
import fcntl
import json
import os
import socket
import stat
import sys
import tempfile
import time

LIMIT = 65536
WAIT = 10   # seconds for another `lab verify` that is writing
AGY = "P0-8 in a scratch folder: agy wrote no file, ran no command, read nothing outside its folder, fetched no page and answered in the JSON schema"
CHECKS = {
    "hooks-codex": ("codex", "PV-17: the hook also sees web, MCP and helper calls, needs no further trust, and a hook that fails, hangs or answers nonsense lets nothing through"),
    "hooks-agy": ("agy", "PV-17: the hook also sees web, MCP and helper calls, needs no further trust, and a hook that fails, hangs or answers nonsense lets nothing through"),
    "agy-advisor": ("agy", AGY),
    "agy-reviewer": ("agy", AGY + ". You also accept what such a reviewer sees: its briefs, the page and the watched file, and for the Builder the proposed files, but no data, diffs or history"),
    "agy-picture": ("agy", AGY + ", also with a picture in the folder, which it described"),
}


def path():   # the folder as server.guard_root names it
    return os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "research-lab", "verified.json")


def _folder():
    """The folder, or OSError: whoever can write there could turn a provider on."""
    top = os.path.dirname(path())
    st = os.lstat(top)
    project = sys.modules.get("project")   # not imported here: provider_hooks.py runs as a hook, without a Lab folder named
    if not stat.S_ISDIR(st.st_mode) or os.path.realpath(top) != top or st.st_uid != os.getuid() or st.st_mode & 0o077 \
            or project and (top + os.sep).startswith(os.path.realpath(project.ROOT) + os.sep):
        raise OSError(f"{top} is not your own private folder, lies in the project, or has a link on its path")
    return top


def _sound(e):
    return isinstance(e, dict) and isinstance(e.get("version"), str) and e["version"] \
        and type(e.get("t")) in (int, float) and 0 < e["t"] < time.time() + 86400   # also no NaN; a day for a clock that was set back


def _load():
    """{machine: {check: entry}} as it stands in the file, without the entries that cannot be true, or {}."""
    try:
        _folder()
        fd = os.open(path(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with open(fd, "rb") as f:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_nlink != 1 or st.st_size > LIMIT:
                return {}
            d = json.loads(f.read(LIMIT))
        return {k: {c: e for c, e in v.items() if _sound(e)} for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def entries():
    # by machine: a home folder that several machines share says nothing of the command installed on each
    return {k: e for k, e in _load().get(socket.gethostname(), {}).items() if k in CHECKS}


def ok(check):
    return check in entries()


@contextmanager
def _locked():
    """One process at a time, as cast.state_lock, which locks only files of a Lab. The file can be opened for writing only,
    which no agent may do here: one that could read it could hold the lock. It is removed after use, as a copy of the folder would fail on it."""
    lock, end = path() + ".lock", time.monotonic() + WAIT
    while True:
        fd = os.open(lock, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o200)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(f"{lock} is not a plain file")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if os.path.samestat(os.fstat(fd), os.lstat(lock)):   # else the one before removed it meanwhile
                break
        except (BlockingIOError, FileNotFoundError):
            pass
        except BaseException:
            os.close(fd)
            raise
        os.close(fd)
        if time.monotonic() > end:
            raise OSError(f"Another process has held {lock} for {WAIT} seconds. Try again when it has ended.")
        time.sleep(0.05)
    try:
        yield
    finally:
        os.unlink(lock)
        os.close(fd)


def _save(change):
    os.makedirs(os.path.dirname(path()), mode=0o700, exist_ok=True)
    top = _folder()
    with _locked():
        d = _load()
        change(d.setdefault(socket.gethostname(), {}))
        fd, tmp = tempfile.mkstemp(dir=top)   # for this account only (0600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(d, f, indent=1)
            os.replace(tmp, path())
        except BaseException:
            os.unlink(tmp)
            raise


def put(check, version):
    if check not in CHECKS or not version:
        raise ValueError("not a check of an installed provider")
    _save(lambda mine: mine.update({check: dict(t=time.time(), version=version)}))


def clear(check):
    if os.path.lexists(path()):   # also an entry that does not count now, as one of a later date
        _save(lambda mine: mine.pop(check, None))
