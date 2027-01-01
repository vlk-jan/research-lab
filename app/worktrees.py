"""Per-Hand git worktree isolation and single-instance `serve.lock` guard.

    base_dir(root)                      <root>/.lab-work, validated inside root (no symlinks)
    create(root, job_id, base_ref=...)  create an isolated detached worktree for a Hand job
    list_active(root)                   list active Lab-managed worktrees with HEAD/branch and dirty state
    diff_summary(wt_path)               read-only changed files and `git diff --stat` inside a worktree
    remove(root, job_id, force=False)   safely remove one managed worktree
    cleanup_stale(root, active_ids)     remove clean orphaned worktrees not in active_ids (never dirty ones)
    acquire_serve_lock(state_dir)       exclusive non-blocking flock on <state_dir>/serve.lock (no symlinks)
"""
import errno
import fcntl
import os
import re
import stat
import subprocess
import time

JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
REF_BAD_RE = re.compile(r"[\x00-\x1f\x7f\s]")
SERVE_LOCK_FILE = "serve.lock"
START = "refs/worktree/lab-start"  # Git keeps this ref private to the checkout and removes it with it.
DENIED = ("UV_RUN_RECURSION_DEPTH", "LAB_RULE_STUB", "LAB_RULE_KEEP", "LAB_DEV", "LAB_RULE_MODEL", "METACENTRUM_API_KEY")


def _git_env():
    e = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") and k not in DENIED}
    e.update(LC_ALL="C", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_EDITOR="true", GIT_PAGER="cat")
    return e


def _git(cwd, *args, timeout=60):
    """Run git in cwd: (exit code, stdout, stderr). Never prompts or takes optional locks."""
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=timeout, env=_git_env())
    except (OSError, subprocess.TimeoutExpired) as ex:
        return (124 if isinstance(ex, subprocess.TimeoutExpired) else 1), "", str(ex)
    return r.returncode, r.stdout, r.stderr


def _git_bytes(cwd, *args, timeout=60):
    """Run git in cwd returning raw bytes stdout/stderr (for -z NUL-delimited output)."""
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, timeout=timeout, env=_git_env())
    except (OSError, subprocess.TimeoutExpired) as ex:
        return (124 if isinstance(ex, subprocess.TimeoutExpired) else 1), b"", str(ex).encode("utf-8", "replace")
    return r.returncode, r.stdout, r.stderr


def validate_job_id(job_id):
    """Validate a Hand job id for safe use as a worktree directory name."""
    if not isinstance(job_id, str) or not JOB_ID_RE.fullmatch(job_id) or ".." in job_id or "/" in job_id or "\\" in job_id:
        raise ValueError(f"Invalid worktree job_id: {job_id!r}")
    return job_id


def _validate_ref(base_ref):
    if not isinstance(base_ref, str) or not base_ref or base_ref.startswith("-") or REF_BAD_RE.search(base_ref):
        raise ValueError(f"Invalid git base_ref: {base_ref!r}")
    return base_ref


def _root_real(root):
    if not isinstance(root, (str, os.PathLike)):
        raise ValueError(f"Invalid project root: {root!r}")
    raw = os.fspath(root)
    if not raw or "\0" in raw:
        raise ValueError(f"Invalid project root: {root!r}")
    abs_root = os.path.abspath(raw)
    if not os.path.isdir(abs_root):
        raise ValueError(f"Project root is not a directory: {abs_root}")
    return os.path.realpath(abs_root)


def base_dir(root):
    """Return <root>/.lab-work, validated to stay inside root and refusing symlinks."""
    top = _root_real(root)
    wt = os.path.join(top, ".lab-work")
    if os.path.islink(wt):
        raise ValueError(f"Refusing symlinked worktrees directory: {wt}")
    if os.path.lexists(wt) and not os.path.isdir(wt):
        raise ValueError(f"Not a directory: {wt}")
    resolved = os.path.realpath(wt)
    if resolved != wt or not resolved.startswith(top + os.sep):
        raise ValueError(f"Worktrees directory escapes project root: {wt}")
    return wt


def _worktree_path(root, job_id):
    validate_job_id(job_id)
    bdir = base_dir(root)
    wt = os.path.join(bdir, job_id)
    if os.path.islink(wt):
        raise ValueError(f"Refusing symlinked worktree path: {wt}")
    resolved = os.path.realpath(wt)
    if os.path.dirname(resolved) != bdir or not resolved.startswith(bdir + os.sep):
        raise ValueError(f"Worktree path escapes worktrees directory: {wt}")
    return bdir, wt


def _prepare_dir(bdir, job_id):
    os.makedirs(bdir, exist_ok=True)
    if os.path.realpath(bdir) != bdir:
        raise ValueError("The Hand work area changed.")
    ignore = os.path.join(bdir, ".gitignore")
    try:
        with open(ignore, "x", encoding="utf-8") as f:
            f.write("*\n")
    except FileExistsError:
        if os.path.islink(ignore) or not os.path.isfile(ignore):
            raise ValueError("Invalid Hand work area ignore file.")
    if _git(bdir, "check-ignore", "-q", "--", job_id)[0]:
        raise ValueError("The Hand checkout must be ignored by the parent repository.")


def create(root, job_id, *, base_ref="HEAD"):
    """Create an isolated detached git worktree at <root>/.lab-work/<job_id>."""
    validate_job_id(job_id)
    _validate_ref(base_ref)
    top = _root_real(root)
    bdir, wt_path = _worktree_path(top, job_id)
    if os.path.lexists(wt_path):
        raise FileExistsError(f"Worktree already exists: {wt_path}")
    _prepare_dir(bdir, job_id)
    # Re-verify after makedirs in case a symlink appeared concurrently.
    bdir, wt_path = _worktree_path(top, job_id)
    code, out, err = _git(top, "worktree", "add", "--detach", wt_path, base_ref)
    if code != 0:
        msg = (err or out).strip() or f"exit status {code}"
        raise RuntimeError(f"git worktree add failed: {msg}")
    wt_real = os.path.realpath(wt_path)
    if os.path.islink(wt_path) or os.path.dirname(wt_real) != bdir:
        raise ValueError(f"Created worktree path is outside {bdir}: {wt_path}")
    head = _git(wt_real, "rev-parse", "--verify", "HEAD")[1].strip()
    if not head or _git(wt_real, "update-ref", START, head, "")[0]:
        raise RuntimeError("Could not record the Hand worktree's starting commit.")
    return dict(job_id=job_id, path=wt_real, base_ref=base_ref, head=head, detached=True, created=time.time())


def _parse_porcelain(text):
    stanzas, cur = [], {}
    for ln in text.splitlines():
        if not ln.strip():
            if cur:
                stanzas.append(cur)
                cur = {}
            continue
        key, _, val = ln.partition(" ")
        if key == "worktree":
            cur["worktree"] = val
        elif key == "HEAD":
            cur["head"] = val
        elif key == "branch":
            cur["branch"] = val.removeprefix("refs/heads/")
        elif key in ("detached", "bare", "locked", "prunable"):
            cur[key] = True
    if cur:
        stanzas.append(cur)
    return stanzas


def existing(root, job_id, recorded=None):
    """Recover a Hand checkout after restart. A saved path is a claim, never a choice of cwd."""
    bdir, path = _worktree_path(root, job_id)
    legacy = os.path.join(_root_real(root), ".claude", "worktrees", job_id)
    if recorded == legacy or (recorded is None and os.path.lexists(legacy)):
        if os.path.lexists(legacy):
            if os.path.realpath(legacy) != legacy or os.path.lexists(path):
                raise ValueError("Ambiguous or linked legacy Hand checkout.")
            old = next((w for w in list_active(root, only=job_id, legacy=True)
                        if w["detached"] and not w["locked"] and not w["prunable"]), None)
            if not old:
                raise ValueError("Cannot verify the legacy Hand checkout.")
            _prepare_dir(bdir, job_id)
            if _git(root, "worktree", "move", legacy, path)[0]:
                raise ValueError("Could not move the legacy Hand checkout. Its files were left in place.")
        recorded = path  # A restart may occur after Git moved it but before the queue was saved.
    if recorded is None and not os.path.lexists(path):
        return None
    if recorded is not None and recorded != path:
        raise ValueError("The saved worktree path does not belong to this job.")
    for wt in list_active(root, only=job_id):
        if wt["detached"] and not wt["locked"] and not wt["prunable"]:
            return path
    raise ValueError("The Hand checkout is missing, unmanaged, locked or no longer detached.")


def _linked_checkout(path):
    """The launch marker alone can belong to a sibling if its .git file was copied here."""
    gitfile = os.path.join(path, ".git")
    if os.path.islink(gitfile) or not os.path.isfile(gitfile):
        return False
    code, directory, _ = _git(path, "rev-parse", "--absolute-git-dir")
    if code:
        return False
    directory = directory.rstrip("\n")
    backlink = os.path.join(directory, "gitdir")
    if os.path.islink(backlink) or not os.path.isfile(backlink):
        return False
    try:
        with open(backlink, "rb") as f:
            target = os.fsdecode(f.read(8192).rstrip(b"\r\n"))
        return os.path.realpath(os.path.join(directory, target)) == gitfile
    except (OSError, ValueError):
        return False


def list_active(root, *, only=None, legacy=False):
    """List active Lab-managed worktrees under base_dir(root) with their branch/HEAD and dirty status."""
    top = _root_real(root)
    bdir = os.path.join(top, ".claude", "worktrees") if legacy else base_dir(top)
    code, out, err = _git(top, "worktree", "list", "--porcelain")
    if code != 0:
        msg = (err or out).strip() or f"exit status {code}"
        raise RuntimeError(f"git worktree list failed: {msg}")
    active = []
    for st in _parse_porcelain(out):
        raw = st.get("worktree")
        if not raw or os.path.islink(raw) or not os.path.isdir(raw):
            continue
        wt_real = os.path.realpath(raw)
        if os.path.dirname(wt_real) != bdir:
            continue
        job_id = os.path.basename(wt_real)
        if only is not None and job_id != only:
            continue
        try:
            validate_job_id(job_id)
        except ValueError:
            continue
        if not _linked_checkout(wt_real):
            continue
        code, start, _ = _git(wt_real, "rev-parse", "--verify", "-q", START + "^{commit}")
        if code:
            continue  # Other tools also create checkouts in .claude/worktrees.
        scode, sout, _ = _git(wt_real, "status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching")
        dirty = scode != 0 or bool(sout.strip()) or start.strip() != st.get("head")
        branch = st.get("branch")
        active.append(dict(
            job_id=job_id,
            path=wt_real,
            head=st.get("head") or "",
            branch=branch,
            detached=bool(st.get("detached") or not branch),
            dirty=dirty,
            locked=bool(st.get("locked")),
            prunable=bool(st.get("prunable")),
        ))
    active.sort(key=lambda item: item["job_id"])
    return active


def diff_summary(wt_path):
    """Return read-only changed files and `git diff --stat` summary inside a worktree."""
    if not isinstance(wt_path, (str, os.PathLike)):
        raise ValueError(f"Invalid worktree path: {wt_path!r}")
    raw = os.fspath(wt_path)
    if not raw or "\0" in raw:
        raise ValueError(f"Invalid worktree path: {wt_path!r}")
    if os.path.islink(raw):
        raise ValueError(f"Refusing symlinked worktree path: {raw}")
    if not os.path.isdir(raw):
        raise FileNotFoundError(f"Worktree directory not found: {raw}")
    wt_real = os.path.realpath(raw)
    if not _linked_checkout(wt_real):
        raise RuntimeError("The Hand checkout no longer matches its Git registration.")

    code, raw_status, err = _git_bytes(wt_real, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", "--ignored=matching")
    if code != 0:
        msg = err.decode("utf-8", "replace").strip() or f"exit status {code}"
        raise RuntimeError(f"git status failed: {msg}")
    files = []
    for entry in raw_status.split(b"\0"):
        if len(entry) < 4:
            continue
        xy = entry[:2].decode("ascii", "replace")
        rel = entry[3:].decode("utf-8", "surrogateescape")
        files.append(dict(path=rel, status=xy.strip() or xy))

    hcode, hout, _ = _git(wt_real, "rev-parse", "-q", "--verify", "HEAD")
    head = hout.strip() if hcode == 0 else ""
    start = _git(wt_real, "rev-parse", "-q", "--verify", START)[1].strip()
    dargs = ("diff", "--stat", start or "HEAD") if head else ("diff", "--stat")
    dcode, dout, _ = _git(wt_real, *dargs)
    stat_text = dout.strip() if dcode == 0 else ""
    return dict(
        path=wt_real,
        head=head,
        start=start,
        dirty=bool(files) or not start or start != head,
        files=files,
        changed_paths=[f["path"] for f in files],
        stat=stat_text,
    )


def remove(root, job_id, *, force=False):
    """Safely remove one managed worktree without pruning unrelated Git metadata."""
    top = _root_real(root)
    _, wt_path = _worktree_path(top, job_id)
    if not os.path.lexists(wt_path):
        return False
    summary = diff_summary(wt_path)
    if not summary["start"]:
        raise RuntimeError("Not a Lab-managed worktree.")
    if not force and (summary["dirty"] or _git(wt_path, "symbolic-ref", "-q", "HEAD")[0] != 1):
        raise RuntimeError("Worktree has changes or is no longer detached.")
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(wt_path)
    code, out, err = _git(top, *args)
    if code != 0:
        msg = (err or out).strip() or f"exit status {code}"
        raise RuntimeError(f"git worktree remove failed: {msg}")
    return True


def cleanup_stale(root, active_ids):
    """Remove only clean orphaned worktrees whose job_id is not in active_ids (never deleting dirty worktrees)."""
    top = _root_real(root)
    active = {str(x) for x in (active_ids or ())}
    removed, kept_dirty, kept_active = [], [], []
    for wt in list_active(top):
        jid = wt["job_id"]
        if jid in active or wt["locked"] or not wt["detached"]:
            kept_active.append(jid)
            continue
        if wt["dirty"]:
            kept_dirty.append(jid)
            continue
        remove(top, jid, force=False)
        removed.append(jid)
    return dict(removed=removed, kept_dirty=kept_dirty, kept_active=kept_active)


# ------------------------------------------------------------------ single-instance serve.lock
class ServeLockError(RuntimeError):
    """Raised when another `lab serve` already holds <STATE>/serve.lock."""
    def __init__(self, message, *, pid=None, path=None):
        super().__init__(message)
        self.pid = pid
        self.path = path


class ServeLock:
    """Handle for an acquired exclusive flock on <STATE>/serve.lock."""
    def __init__(self, path, fd, pid):
        self.path = path
        self.fd = fd
        self.pid = pid

    def release(self):
        fd = self.fd
        if fd is None:
            return
        self.fd = None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False


def _read_lock_pid(fd):
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        raw = os.read(fd, 64).decode("utf-8", "replace").strip()
        m = re.match(r"(\d+)", raw)
        return int(m.group(1)) if m else None
    except OSError:
        return None


def _lock_busy_error(fd, lock_path):
    pid = _read_lock_pid(fd)
    who = f"PID {pid}" if pid is not None else "an unknown PID"
    return ServeLockError(
        f"Another Research Lab server is already running for this project ({who}; lock: {lock_path}).",
        pid=pid,
        path=lock_path,
    )


def probe_serve_lock(state_dir):
    """Check whether an existing <state_dir>/serve.lock is held, without creating or modifying files."""
    if os.path.islink(state_dir):
        raise OSError(errno.ELOOP, "Refusing symlinked state directory", state_dir)
    lock_path = os.path.join(state_dir, SERVE_LOCK_FILE)
    if not os.path.lexists(lock_path):
        return
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    fd = os.open(lock_path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise OSError(errno.EINVAL, "serve.lock must be a regular file with one link", lock_path)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                raise _lock_busy_error(fd, lock_path) from None
            raise
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def acquire_serve_lock(state_dir):
    """Acquire an exclusive non-blocking flock on <state_dir>/serve.lock, refusing symlinks and writing PID."""
    if os.path.islink(state_dir):
        raise OSError(errno.ELOOP, "Refusing symlinked state directory", state_dir)
    os.makedirs(state_dir, exist_ok=True)
    if os.path.islink(state_dir):
        raise OSError(errno.ELOOP, "Refusing symlinked state directory", state_dir)
    lock_path = os.path.join(state_dir, SERVE_LOCK_FILE)
    flags = os.O_RDWR | os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW
    fd = os.open(lock_path, flags, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise OSError(errno.EINVAL, "serve.lock must be a regular file with one link", lock_path)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                raise _lock_busy_error(fd, lock_path) from None
            raise
        pid = os.getpid()
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, f"{pid}\n".encode("ascii"))
        return ServeLock(lock_path, fd, pid)
    except BaseException:
        os.close(fd)
        raise
