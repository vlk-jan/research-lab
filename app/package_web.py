"""Owner-only wheel installs. Work entries, including the requested names and reasons, are agent-written."""
import ctypes
import errno
import hashlib
import hmac
import json
import os
import secrets
import selectors
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
import re
import stat
import tomllib

from package_request import PREFIX, valid


def name(spec):
    return re.sub(r"[-_.]+", "-", re.split(r"[^a-zA-Z0-9._-]", spec.strip(), maxsplit=1)[0]).lower()


def declared(root):
    try:
        fd = os.open(os.path.join(root, "pyproject.toml"), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            raw = f.read(262145)
        if len(raw) <= 262144:
            project = tomllib.loads(raw.decode()).get("project")
            deps = project.get("dependencies") if isinstance(project, dict) else None
            if isinstance(deps, list) and all(isinstance(d, str) for d in deps):
                return {name(d) for d in deps}
    except (OSError, ValueError, RecursionError):
        return None


def review(title, get_deps):
    if not title.startswith(PREFIX):
        return None
    specs = title[len(PREFIX):].split(" ")
    if not valid(specs):
        return None
    deps = get_deps()
    return [s + " — " + ("unknown" if deps is None else "declared" if name(s) in deps else "not listed") for s in specs]


KEY = secrets.token_bytes(32)
BUSY = threading.Lock()
BINARIES = (os.path.expanduser("~/.local/bin/uv"), "/usr/local/bin/uv", "/opt/homebrew/bin/uv", "/usr/bin/uv")
PYTHONS = ("/usr", "/opt/homebrew", "/opt/local", "/Library/Frameworks/Python.framework",
           os.path.expanduser("~/.local/share/uv/python"), os.path.expanduser("~/.pyenv/versions"))


def mark(w, shown):
    """Cover both the request and what the owner saw, including a previous failed attempt."""
    values = [w.get(k) for k in ("name", "note", "started", "status", "ended", "run", "who", "link", "rule_run", "job", "package_output", "package_attempt")]
    return hmac.digest(KEY, json.dumps([values, shown], ensure_ascii=True).encode(), "sha256").hex()


def trusted_file(path, root):
    """Reject project programs and externally replaceable files or ancestors."""
    real = Path(path).resolve(strict=True)
    if real.is_relative_to(root) or not real.is_file() or not os.access(real, os.X_OK):
        raise ValueError("The installer or interpreter is not an executable outside the project.")
    for ancestor in (real, *real.parents):
        st = ancestor.stat()
        if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o022:
            raise ValueError("The installer or interpreter is on a shared or untrusted path.")
    return real


def check_acl(path):
    """Mode bits alone do not rule out additional writers on macOS."""
    if sys.platform == "darwin":
        acl = LIBC.acl_get_file(os.fsencode(path), 0x100)   # ACL_TYPE_EXTENDED
        if acl:
            LIBC.acl_free(ctypes.c_void_p(acl))
            raise ValueError("An access control list on the installation target needs manual review.")
        if ctypes.get_errno() != errno.ENOENT:
            raise ValueError("Cannot verify permissions on the installation target.")
    elif sys.platform != "linux" or "system.posix_acl_default" in os.listxattr(path, follow_symlinks=False):
        raise ValueError("Unsupported or inherited permissions on the installation target.")


if sys.platform == "darwin":
    LIBC = ctypes.CDLL(None, use_errno=True)
    LIBC.acl_get_file.restype = ctypes.c_void_p


def target(sv):
    """Use the same owner-controlled environment as a launch, with additional checks on installation destinations."""
    root = Path(sv.ROOT).resolve()
    v = root / ".venv"
    py = v / "bin/python"
    for ancestor in root.parents:
        st = ancestor.stat()
        if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX:
            raise ValueError("The project lies in a shared writable directory.")
    for folder in (root, v, v / "bin", v / "lib"):
        st = folder.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o022:
            raise ValueError("Use an owner-controlled project and .venv without shared writes or directory links.")
        check_acl(folder)
    interpreter = trusted_file(py, root)
    if not any(interpreter.is_relative_to(d) for d in PYTHONS) or not re.fullmatch(r"python(?:3(?:\.\d+)?t?)?", interpreter.name):
        raise ValueError("Use an external system or user-installed Python for .venv.")

    def failed(err):
        raise err

    for folder, dirs, files in os.walk(v, onerror=failed):
        for entry in dirs + files:
            path = Path(folder, entry)
            st = path.lstat()
            if stat.S_ISLNK(st.st_mode) and st.st_uid == os.getuid():
                if path.parent == v / "bin" and re.fullmatch(r"python(?:3(?:\.\d+)?t?)?", entry) and path.resolve() == interpreter:
                    dest = Path(os.readlink(path))
                    if ".." in dest.parts:
                        raise ValueError("Use direct Python links in .venv/bin.")
                    first = path.parent / dest
                    if ((first.parent == v / "bin" and re.fullmatch(r"python(?:3(?:\.\d+)?t?)?", first.name))
                            or (not first.is_relative_to(root) and any(first.is_relative_to(d) for d in PYTHONS))):
                        continue
                if path == v / "lib64" and os.readlink(path) == "lib":
                    continue
            if (st.st_uid != os.getuid() or st.st_mode & 0o022 or not
                    (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode) and st.st_nlink == 1)):
                raise ValueError("The project's .venv contains shared writes, links or non-ordinary files.")
            check_acl(path)
    if not sv.project_venv():
        raise ValueError("The project needs a healthy owner-controlled .venv.")
    uv = next((p for p in BINARIES if os.path.isfile(p)), None)
    if not uv:
        raise ValueError("No trusted uv installation was found.")
    return str(trusted_file(uv, root)), str(py)


def execute(cmd, cwd, env):
    """Drain without retaining an unbounded output stream or waiting forever."""
    deadline = time.monotonic() + 180
    output = b""
    with subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, start_new_session=True, umask=0o022) as proc, selectors.DefaultSelector() as sel:
        try:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while time.monotonic() < deadline and sel.select(max(0, deadline - time.monotonic())):
                data = os.read(proc.stdout.fileno(), 65536)
                if not data:
                    code = proc.wait(timeout=max(0, deadline - time.monotonic()))
                    text = output.decode("utf-8", "replace")
                    return code == 0, "".join(c for c in text if c.isprintable() or c in "\n\t")
                output = (output + data)[-4096:]
        except subprocess.TimeoutExpired:
            pass
        finally:
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    return False, "Installation timed out. Check .venv before retrying."


def current(sv, request):
    if not isinstance(request, str) or not re.fullmatch("[0-9a-f]{64}", request):
        return None
    visible = [x for x in sv.needs_view() if x.get("package_id") == request]
    return visible[0]["packages"] if len(visible) == 1 else None


def find(items, request, shown):
    matches = [w for w in items if isinstance(w, dict) and w.get("status") == "waiting" and w.get("ended") is None
               and mark(w, shown) == request]
    return matches[0] if len(matches) == 1 else None


def install(sv, request):
    import work
    try:
        uv, python = target(sv)
        home = Path(sv.guard_home())
        if home.resolve() != home or home.is_relative_to(Path(sv.ROOT).resolve()) or home.stat().st_mode & 0o077 or home.stat().st_uid != os.getuid():
            raise ValueError("The installer needs a private working directory outside the project.")
        with tempfile.TemporaryDirectory(dir=home) as cwd:
            shown = current(sv, request)
            w = find(work.read_items(), request, shown) if shown else None
            if not w or review(w["name"], lambda: declared(sv.ROOT)) != shown:
                return dict(error="The request changed. Review the current list in Needs you.")
            specs = w["name"][len(PREFIX):].split(" ")
            cmd = [uv, "pip", "install", "--no-config", "--no-cache", "--no-python-downloads", "--no-progress",
                   "--no-deps", "--only-binary", ":all:", "--default-index", "https://pypi.org/simple",
                   "--link-mode", "copy", "--python", python, "--", *specs]
            ok, output = execute(cmd, cwd, dict(HOME=cwd, TMPDIR=cwd, PATH="/usr/bin:/bin", PYTHONNOUSERSITE="1"))
    except (OSError, ValueError, RuntimeError) as exc:
        ok, output = False, str(exc)[:4096]
        shown = current(sv, request)
    result = ("Installed" if ok else "Install failed") + ": " + (output or "uv returned no output.")
    with work.updating() as items:
        w = find(items, request, shown) if shown else None
        if w is None:
            return dict(error=result + "\nThe request changed. Its replacement was left alone.")
        w.update(package_output=result, package_attempt=time.time())
        if ok:
            w.update(status="done", ended=time.time(), result=result)
        work.save(items)
    return dict(ok=True, output=result) if ok else dict(error=result)


def launch_active(sv):
    if sv.EXP_PROCS:
        return True
    # A previous server may have started a launch that still uses this environment.
    for name, rec in sv.experiment.load().items():
        launch = rec.get("launch")
        if not isinstance(launch, dict) or launch.get("by") != "lab" or launch.get("exit_t"):
            continue
        pid = launch.get("pid")
        if not pid or sv.pid_state(pid, "LAB_EXPERIMENT=" + name, launch.get("pid_t")) is not False:
            return True
    return False


def post(sv, action, q):
    request = q.get("request")
    if action == "token":
        if current(sv, request):
            return dict(token=sv.token_add("install:" + request))
        return dict(error="Review the current request in Needs you.")
    got = sv.token_take(q.get("token"))
    if not got or time.time() - got[1] > 300 or not isinstance(request, str) or got[0] != "install:" + request:
        return dict(error="Refused: review the current request in Needs you.")
    if not BUSY.acquire(blocking=False):
        return dict(error="Another installation is in progress.")
    try:
        if not sv.EXP_LOCK.acquire(blocking=False):
            return dict(error="A launch is starting. Try again later.")
        try:
            if launch_active(sv):
                return dict(error="Wait for the running launch to finish before installing.")
            return install(sv, request)
        finally:
            sv.EXP_LOCK.release()
    finally:
        BUSY.release()
