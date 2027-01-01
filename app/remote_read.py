"""Read one regular file of an owner-approved launch. File names travel only on stdin."""
from contextlib import ExitStack, suppress
import fcntl
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import signal
import subprocess
import time

import agy
import experiment
import guard
import logbook
import project
import remote_launch

SSH = "/usr/bin/ssh"
TIMEOUT = 15
LIMITS = {"log": 65536, "fetch": 4 * 1024 * 1024}
GUARDED = {Path(p).name.casefold() for p in guard.STANDING + guard.STANDING_ROOT} | {"skill.md"}

# No shell expansion of request fields. Open each component from its parent descriptor,
# including the approved folder itself. A link anywhere in the walk is an error.
READER = """
import json, os, stat, sys
folder, path, tail, limit = json.load(sys.stdin.buffer)
parts = folder[1:].split('/') + path.split('/')
if not folder.startswith('/') or any(p in ('', '.', '..') for p in parts):
    sys.exit(1)
flags = os.O_RDONLY | os.O_NOFOLLOW
parent = os.open('/', flags | os.O_DIRECTORY)
for part in parts[:-1]:
    child = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
    os.close(parent)
    parent = child
fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=parent)
info = os.fstat(fd)
if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
    sys.exit(1)
with os.fdopen(fd, 'rb') as src:
    if tail:
        src.seek(max(0, info.st_size - limit))
    elif info.st_size > limit:
        sys.exit(1)
    # A running log can grow after fstat. Fetches must still match the observed size.
    data = src.read(min(info.st_size, limit))
    if not tail:
        after = os.fstat(fd)
        if after.st_size != info.st_size or after.st_mtime_ns != info.st_mtime_ns:
            sys.exit(1)
if len(data) != min(info.st_size, limit):
    sys.exit(1)
sys.stdout.buffer.write(len(data).to_bytes(4, 'big') + data)
"""
COMMAND = "/usr/bin/python3 -I -S -B -c " + shlex.quote(READER)


def _receive(alias, folder, path, kind):
    limit = LIMITS[kind]
    args = [SSH, "-T", "-oBatchMode=yes", "-oConnectTimeout=6", "-oRemoteCommand=none",
            "-oClearAllForwardings=yes", "-oForwardAgent=no", "-oForwardX11=no",
            "-oPermitLocalCommand=no", "-oControlPath=none", alias, COMMAND]
    env = {k: os.environ[k] for k in ("HOME", "SSH_AUTH_SOCK") if k in os.environ}
    env["PATH"] = "/usr/bin:/bin"
    deadline = time.monotonic() + TIMEOUT
    data = bytearray()
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          cwd="/", env=env, start_new_session=True) as proc:
        try:
            with proc.stdin:
                proc.stdin.write(json.dumps([folder, path, kind == "log", limit]).encode())
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while len(data) <= limit + 4:
                    left = deadline - time.monotonic()
                    if left <= 0 or not selector.select(left):
                        raise TimeoutError
                    block = os.read(proc.stdout.fileno(), min(65536, limit + 5 - len(data)))
                    if not block:
                        break
                    data.extend(block)
            if (len(data) < 4 or len(data) > limit + 4 or int.from_bytes(data[:4], "big") != len(data) - 4
                    or proc.wait(timeout=max(0, deadline - time.monotonic()))):
                raise ValueError
            return bytes(data[4:])
        finally:
            if proc.poll() is None:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)


def _save(name, path, data):
    *folders, basename = path.split("/")   # valid_input checked every component
    parent = Path(project.LABREL) / "state"
    if parent.is_absolute() or ".." in parent.parts:
        raise ValueError
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        fd = os.open(project.ROOT, flags)
        stack.callback(os.close, fd)
        for i, part in enumerate((*parent.parts, "fetched", name, *folders)):
            if i >= len(parent.parts):
                with suppress(FileExistsError):
                    os.mkdir(part, 0o700, dir_fd=fd)
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
        try:
            out = os.open(basename, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600, dir_fd=fd)
        except FileExistsError:
            return dict(error="The fetched destination already exists. Nothing was overwritten.")
        try:
            with os.fdopen(out, "wb") as stream:
                stream.write(data)
        except OSError:
            os.unlink(basename, dir_fd=fd)
            raise
    return dict(fetched=str(parent / "fetched" / name / path), bytes=len(data))


def valid_input(name, path):
    return (isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,254}", name)
            and isinstance(path, str) and remote_launch.valid_folder("/" + path)
            and agy.allowed(Path(path)) and Path(path).name.casefold() not in GUARDED)


def read(machine, q, caller_key):
    import server
    kind = "log" if "log" in q else "fetch"
    name, path = q.get("experiment"), q.get(kind)
    if (set(q) != {"state", "machine", "experiment", kind}
            or not valid_input(name, path)
            or not machine["ssh"] or not project.NAME.fullmatch(machine["ssh"][0])):
        return dict(error="Give an experiment and one safe relative file name.")
    try:
        if not logbook.caller(caller_key):
            return dict(error="Only a running Lab agent can read remote files.")
        grant = remote_launch.lookup(name, machine, with_launch=True)
        if not grant or not remote_launch.valid_folder(grant[0]):
            return dict(error="No approved remote folder for this launch.")
        data = _receive(machine["ssh"][0], grant[0], path, kind)
        # Serialize publication with caller revocation, withdrawal and launches, including CLI overrides.
        with server.EXP_LOCK, logbook.REVIEW_LOCK, open(experiment.FILE + ".lock", "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            if not logbook.caller(caller_key):
                return dict(error="The requesting run ended during the read.")
            if machine not in server.machines_cfg() or remote_launch.lookup(name, machine, with_launch=True) != grant:
                return dict(error="The approved launch changed during the read.")
            if kind == "log":
                tail = b"".join(data.splitlines(keepends=True)[-100:])
                text = tail.decode("utf-8", "replace")
                if b"\0" in tail or text.encode("utf-8") != tail:
                    return dict(log=text, warning="This preview contains null bytes or incomplete UTF-8. Use --fetch for the original bytes up to 4 MiB.")
                return dict(log=text)
            return _save(name, path, data)
    except (OSError, ValueError, subprocess.SubprocessError):
        return dict(error="Could not read or save this file within the allowed limits.")
