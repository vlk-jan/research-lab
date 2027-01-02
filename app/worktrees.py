"""Per-Hand git worktree isolation and single-instance `serve.lock` guard.

    base_dir(root)                      <root>/.lab-work, validated inside root (no symlinks)
    create(root, job_id, base_ref=...)  create an isolated detached worktree for a Hand job
    list_active(root)                   list active Lab-managed worktrees with HEAD/branch and dirty state
    diff_summary(wt_path)               changed files and `git diff --stat` inside a worktree, its own index not trusted
    remove(root, job_id, force=False)   safely remove one managed worktree
    cleanup_stale(root, active_ids)     remove clean orphaned worktrees not in active_ids (never dirty ones)
    merge_back(root, job_id, refuse)    bring a Hand's edits to the project's files, all of them or none
    acquire_serve_lock(state_dir)       exclusive non-blocking flock on <state_dir>/serve.lock (no symlinks)
"""
import errno
import fcntl
import hashlib
import os
import re
import shlex
import stat
import subprocess
import tempfile
import threading
import time

JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
REF_BAD_RE = re.compile(r"[\x00-\x1f\x7f\s]")
SERVE_LOCK_FILE = "serve.lock"
START = "refs/worktree/lab-start"  # Git keeps this ref private to the checkout and removes it with it.
# Trees of a merge-back, private to the checkout too: what the Hand left, the project's files before and after, and what was brought back.
HAND, BEFORE, AFTER, MERGED = ("refs/worktree/lab-" + n for n in ("hand", "before", "after", "merged"))
MERGE_LOCK = threading.Lock()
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


def _git_bytes(cwd, *args, timeout=60, data=None, index=None):
    """Run git in cwd returning raw bytes stdout/stderr (for -z NUL-delimited output). data: its input; index: the index file it uses instead of its own."""
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, timeout=timeout, input=data, env=dict(_git_env(), **({"GIT_INDEX_FILE": index} if index else {})))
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
        try:
            dirty = bool(_changes(wt_real)[0]) or start.strip() != st.get("head")
        except (OSError, RuntimeError):
            dirty = True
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


def _status(path, index=None):
    """{path: status} of git status, with the checkout's own index or another one."""
    rows = _must(path, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", "--ignored=matching", index=index).split(b"\0")
    return {r[3:].decode("utf-8", "replace"): r[:2].decode("ascii", "replace") for r in rows if len(r) >= 4}   # only shown, and saved as UTF-8


def _changes(path):
    """({path: status}, `git diff --stat` since the start) of a checkout, with the edits that a flag in its own index hides."""
    own = _status(path)   # what is only staged shows here alone
    with tempfile.TemporaryDirectory(dir=_git_dir(path)) as tmp:
        index = _fresh_index(path, tmp)
        _git_bytes(path, "add", "-u", "--", ".", index=index)   # what it cannot read stays " M" below
        # a file still missing after that lies outside a sparse checkout, where _snapshot keeps it too
        fresh = {p: xy for p, xy in _status(path, index).items() if xy != " D"}
        code, out, _ = _git_bytes(path, "diff", "--cached", "--stat", _ref(path, START) or "HEAD", index=index)
    return {**own, **fresh}, "" if code else out.decode("utf-8", "replace").strip()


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

    changes, stat_text = _changes(wt_real)
    files = [dict(path=p, status=xy.strip()) for p, xy in changes.items()]
    head, start = _ref(wt_real, "HEAD"), _ref(wt_real, START)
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
    """Safely remove one managed worktree without pruning unrelated Git metadata. One with changes goes only when the project has them all."""
    top = _root_real(root)
    _, wt_path = _worktree_path(top, job_id)
    if not os.path.lexists(wt_path):
        return False
    summary = diff_summary(wt_path)
    if not summary["start"]:
        raise RuntimeError("Not a Lab-managed worktree.")
    if not force and (_git(wt_path, "symbolic-ref", "-q", "HEAD")[0] != 1 or summary["dirty"] and not _brought_back(wt_path, summary)):
        raise RuntimeError("Worktree has changes or is no longer detached.")
    args = ["worktree", "remove"]
    if force or summary["dirty"]:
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
        try:
            remove(top, jid, force=False)
        except RuntimeError:
            if not wt["dirty"]:
                raise
            kept_dirty.append(jid)
            continue
        removed.append(jid)
    return dict(removed=removed, kept_dirty=kept_dirty, kept_active=kept_active)


# ------------------------------------------------------------------ bringing a Hand's edits back to the project
def _must(cwd, *args, **kw):
    """The output of a git step that has to succeed."""
    code, out, err = _git_bytes(cwd, *args, **kw)
    if code:
        raise RuntimeError(f"git {args[0]} failed: " + (err.decode("utf-8", "replace").strip()[:400] or f"exit status {code}"))
    return out


def _ref(path, name):
    return _git(path, "rev-parse", "-q", "--verify", name)[1].strip()


def _entries(cwd, tree):
    """{path: "mode id"} of every file in a tree."""
    out = {}
    for row in _must(cwd, "ls-tree", "-r", "-z", tree).split(b"\0"):
        if row:
            head, _, name = row.partition(b"\t")
            mode, _, oid = head.decode("ascii").split()
            out[os.fsdecode(name)] = f"{mode} {oid}"
    return out


def _fresh_index(path, tmp):
    """A new index of the checkout's commit: not the checkout's own, where a flag can hide an edit."""
    index = os.path.join(tmp, "hand")
    _must(path, "read-tree", "HEAD", index=index)
    return index


def _snapshot(path, tmp):
    """The checkout as a tree: what was committed there, edited, deleted and newly written, without what Git ignores."""
    index = _fresh_index(path, tmp)
    _must(path, "add", "-A", "--", ".", index=index)
    return _must(path, "write-tree", index=index).decode().strip()


def _brought_back(path, summary):
    """Whether the project has all that the checkout holds: no commit of its own, no ignored file, no edit since the merge-back."""
    mark = _ref(path, MERGED)
    if not mark or summary["start"] != summary["head"] or any(f["status"] == "!!" for f in summary["files"]):
        return False
    # The snapshot uses a fresh index. A staged version may exist only in the checkout's own index.
    def staged_changes(tree):
        return set(_must(path, "diff", "--cached", "--name-only", "--no-renames", "-z", tree, "--").split(b"\0")[:-1])

    staged = staged_changes("HEAD")
    if staged and staged & staged_changes(mark):
        return False
    with tempfile.TemporaryDirectory(dir=_git_dir(path)) as tmp:
        return _snapshot(path, tmp) == mark


def _git_dir(path):
    """The checkout's own folder in the project's .git: no agent writes there, and it goes with the checkout."""
    return _must(path, "rev-parse", "--absolute-git-dir").decode("utf-8", "surrogateescape").rstrip("\n")


def _index(cwd, tmp, entries):
    """A new index file that holds these entries."""
    fd, index = tempfile.mkstemp(dir=tmp)
    os.close(fd)
    os.remove(index)   # Git takes an empty file for a damaged index
    _must(cwd, "update-index", "-z", "--index-info", index=index, data=b"".join(os.fsencode(f"{e}\t{p}") + b"\0" for p, e in entries.items() if e))
    return index


def _now(top, tmp, paths):
    """(tree, entries) of these paths as the project's files are now, whether Git tracks them or not."""
    index = _index(top, tmp, {})
    _must(top, "update-index", "--add", "--remove", "-z", "--stdin", index=index, data=b"".join(os.fsencode(p) + b"\0" for p in paths))
    tree = _must(top, "write-tree", index=index).decode().strip()
    return tree, _entries(top, tree)


def _unreachable(top, paths, tmp):
    """Why one of these files cannot be put in its place, or None: its folder is a link or a file, in a repository of its own, closed, or on another disk than .git."""
    for p in paths:
        up = os.path.dirname(os.path.join(top, p))
        while not os.path.lexists(up):
            up = os.path.dirname(up)
        if os.path.realpath(up) != up or not os.path.isdir(up):
            return f"the folder of {p} is a link or a file in the project"
        if os.stat(up).st_dev != os.stat(tmp).st_dev or not os.access(up, os.W_OK | os.X_OK):
            return f"the folder of {p} cannot be written from the project's .git"
        while up != top:
            if os.path.lexists(os.path.join(up, ".git")):
                return f"{p} is in a Git repository of its own in the project"
            up = os.path.dirname(up)
    return None


def _folder(top, p, make=False):
    """An open handle of the folder of p in the project, reached through no link. make: make the folders that are missing."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(top, flags)
    try:
        for part in p.split("/")[:-1]:
            if make:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            inner = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = inner
    except BaseException:
        os.close(fd)
        raise
    return fd


def _look(folder, name):
    """What a file is now, to tell whether it changed since: (mode, inode, size, time, hash), or None when there is none."""
    try:
        if not stat.S_ISREG(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode):
            raise OSError(errno.EINVAL, "not a plain file", name)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:
        return None
    with open(fd, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").digest()
    st = os.stat(name, dir_fd=folder, follow_symlinks=False)   # after the reading, which takes long for a large file
    return st.st_mode, st.st_ino, st.st_size, st.st_mtime_ns, digest


def _seen(top, p):
    """_look at a path of the project."""
    try:
        folder = _folder(top, p)
    except FileNotFoundError:
        return None
    try:
        return _look(folder, os.path.basename(p))
    finally:
        os.close(folder)


def _put(new, top, p, seen):
    """Put the file `new` in the place of p, or delete p when new is None, if p is still what _look saw."""
    folder, name = _folder(top, p, make=new is not None), os.path.basename(p)
    changed = f"{p} changed in the project while the merge-back was at work"
    try:
        if _look(folder, name) != seen:
            raise OSError(changed)
        # ponytail: a save between that look and the next call is lost, some microseconds; so is one that a program still writes to
        # the file it opened before. No call of the standard library replaces a file only if it is unchanged. A new file has no such gap.
        if new is None:
            os.unlink(name, dir_fd=folder)
        elif seen is None:
            try:
                os.link(new, name, dst_dir_fd=folder)   # never replaces a file
            except FileExistsError:
                raise OSError(changed) from None
            except OSError:   # ponytail: a disk without hard links has the gap for new files too
                os.replace(new, name, dst_dir_fd=folder)
        else:
            os.replace(new, name, dst_dir_fd=folder)
    finally:
        os.close(folder)


def merge_back(root, job_id, refuse, hold=None):
    """Bring what a Hand left in its checkout, committed or not, to the project's files: all of it or nothing.

    refuse(path) says why a file may not be changed in the project, or None; hold, why nothing is brought back this time.
    The change goes in as `git apply` would put it, and neither the project's index nor its history is touched. Returns
    dict(merged, paths, ignored, why, done, command): why is given when something stays in the checkout only, done names
    the files that an interrupted merge-back had already changed, and command applies the rest by hand.

    The trees before and after are kept in the checkout's refs before the first file is changed, so a merge-back that was
    interrupted goes on from there. A file that changes in the project meanwhile stops it (see _put for what is left of that
    gap); the other Hands' merge-backs wait for the lock."""
    top = _root_real(root)
    path = existing(top, job_id)
    if not path:
        raise ValueError("The Hand checkout is missing.")
    with MERGE_LOCK, tempfile.TemporaryDirectory(dir=_git_dir(path), prefix="lab-merge-") as tmp:
        start, left = _ref(path, START), _snapshot(path, tmp)
        base, hand = _entries(top, start), _entries(top, left)
        paths = sorted(p for p in base.keys() | hand.keys() if base.get(p) != hand.get(p))
        shown = lambda ps: [os.fsencode(p).decode("utf-8", "replace") for p in ps]  # noqa: E731
        out = dict(merged=False, paths=shown(paths), ignored=[f["path"] for f in diff_summary(path)["files"] if f["status"] == "!!"], why=None, done=[], command=None)
        if not paths or _ref(path, MERGED) == left:
            return dict(out, merged=bool(paths))

        def stays(why, done=()):
            q = shlex.quote(top)
            only = " -- " + " ".join(shlex.quote(":(literal)" + p) for p in paths if p not in done) if done else ""
            return dict(out, why=" ".join(shown([why])[0].split()), done=shown(done), command=shown([f"git -C {q} diff --binary {start} {left}{only} | git -C {q} apply --reject"])[0])

        before, after = _ref(path, BEFORE), _ref(path, AFTER)
        if after and _ref(path, HAND) != left:
            return stays("the checkout was changed after a merge-back that was interrupted")
        _must(path, "update-ref", HAND, left)   # Git keeps the tree for the command
        if hold and not after:   # one that has begun is finished
            return stays(hold)
        for p in paths:
            if {e.split()[0] for e in (base.get(p), hand.get(p)) if e} - {"100644", "100755"}:
                return stays(f"{p} is a link or a repository of its own")
            if p.split("/")[0].casefold() == ".lab-work":
                return stays(f"{p} lies in the folder of the Hand checkouts")
            if p not in hand and os.path.lexists(os.path.join(path, p)):
                return stays(f"{p} was taken out of Git but is still in the checkout")
            if why := refuse(p):
                return stays(why)
        if why := _unreachable(top, paths, tmp):
            return stays(why)
        try:
            seen = {p: _seen(top, p) for p in paths}   # before git reads them: a later save differs from it
            tree, now = _now(top, tmp, paths)
        except (OSError, RuntimeError) as e:   # a folder stands where the file goes
            return stays(f"it does not fit the project's files as they are now ({e})")
        if not after:
            # a file that the project already has as the Hand left it counts as unchanged there
            index = _index(top, tmp, {p: base.get(p) if now.get(p) == hand.get(p) else now.get(p) for p in paths})
            patch = _must(top, "diff-tree", "-p", "-U3", "--binary", "--full-index", "--no-renames", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", start, left)
            code, _, err = _git_bytes(top, "-c", "apply.ignoreWhitespace=no", "apply", "--cached", "--whitespace=nowarn", "-", index=index, data=patch)
            if code:
                said = "; ".join(ln.removeprefix("error: ") for ln in err.decode("utf-8", "replace").splitlines() if ln.startswith("error: "))
                return stays(f"it does not apply cleanly to the project's files as they are now ({said[:400] or 'git apply failed'})")
            before, after = tree, _must(top, "write-tree", index=index).decode().strip()
            _must(path, "update-ref", BEFORE, before)
            _must(path, "update-ref", AFTER, after)   # last: with it the merge-back has begun
        was, want = _entries(top, before), _entries(top, after)
        done = [p for p in paths if now.get(p) == want.get(p) != was.get(p)]
        if odd := [p for p in paths if now.get(p) not in (was.get(p), want.get(p))]:
            return stays(f"a merge-back was interrupted, and {', '.join(odd[:5])} changed in the project since", done)
        todo = [p for p in paths if now.get(p) != want.get(p)]
        new = os.path.join(tmp, "new")
        _must(top, "checkout-index", "-a", f"--prefix={new}/", index=_index(top, tmp, {p: want.get(p) for p in todo}))

        def halted(why):
            if not done:   # the project is as it was: the next merge-back begins anew
                _git(path, "update-ref", "-d", AFTER)
            return stays(why, done)

        def changed(p):
            try:
                return _seen(top, p) != seen[p]
            except OSError:
                return True
        if late := [p for p in todo if changed(p)]:   # all of them before the first is replaced
            return halted(f"{', '.join(late[:5])} changed in the project while the merge-back was at work")
        try:
            for p in todo:
                src = os.path.join(new, p) if p in want else None
                if src and seen[p]:   # a private file stays private
                    mode = stat.S_IMODE(seen[p][0])
                    if was[p].split()[0] != want[p].split()[0]:   # who may read it may now run it, or nobody may
                        mode = mode | (mode & 0o444) >> 2 if want[p].startswith("100755") else mode & ~0o111
                    os.chmod(src, mode)
                _put(src, top, p, seen[p])
                done.append(p)
        except OSError as e:
            return halted(f"the merge-back was interrupted ({e})")
        _must(path, "update-ref", MERGED, left)
        return dict(out, merged=True)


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
