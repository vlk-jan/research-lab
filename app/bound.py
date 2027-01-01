"""Approval tree-binding and Slurm resource-cap extraction.

    git_tree(root)                                  the current git tree hash (never a commit id)
    bind(state_dir, exp_name, *, argv, machine, tree, key)
                                                    persist an HMAC-SHA256-signed binding in <state_dir>/bound.json
    verify(state_dir, exp_name, *, argv, machine, tree, key)
                                                    True only when <state_dir>/bound.json holds a valid matching binding
    probe_caps(argv, script_text="")                extract Slurm resource caps from argv and #SBATCH directives

Why: `git commit-tree` changes the commit hash without changing a single file, while a git tree hash identifies the
exact file contents. Binding an owner approval to (exp_name, argv, machine, tree) with an HMAC key held by the server
catches any edit to the repository, command or target machine after approval, as well as tampering with `bound.json`.
"""
import fcntl
import hashlib
import hmac
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import time

TREE_RE = re.compile(r"[0-9a-f]{40,64}")
FILE_NAME = "bound.json"


def _git_env():
    return {k: v for k, v in os.environ.items() if k != "METACENTRUM_API_KEY"}


def _run_git(root, args, env=None):
    r = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env=_git_env() if env is None else env,
        timeout=30,
    )
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or "").strip()
        raise RuntimeError(f"git {' '.join(args)} failed: {msg}")
    return r.stdout.strip()


def git_tree(root):
    """Compute the current git tree hash for `root` (never a commit id).

    Uses `rev-parse HEAD^{tree}` when the working tree is clean; otherwise stages the working tree into a private
    temporary index and runs `write-tree` so uncommitted edits change the tree hash without touching the real index.
    """
    env = _git_env()
    status = _run_git(root, ["status", "--porcelain"], env=env)
    if not status:
        try:
            tree = _run_git(root, ["rev-parse", "HEAD^{tree}"], env=env)
            if TREE_RE.fullmatch(tree):
                return tree
        except RuntimeError:
            pass   # unborn HEAD: fall through to write-tree
        tree = _run_git(root, ["write-tree"], env=env)
        if not TREE_RE.fullmatch(tree):
            raise RuntimeError(f"unexpected git tree hash: {tree!r}")
        return tree

    # Dirty working tree: compute tree hash in a temporary index file so the repo's real index is untouched.
    git_dir = _run_git(root, ["rev-parse", "--git-dir"], env=env)
    if not os.path.isabs(git_dir):
        git_dir = os.path.join(str(root), git_dir)
    real_index = os.path.join(git_dir, "index")
    fd, tmp_index = tempfile.mkstemp(prefix="lab-tree-index-")
    os.close(fd)
    try:
        if os.path.isfile(real_index):
            shutil.copyfile(real_index, tmp_index)
        else:
            os.unlink(tmp_index)   # let git create a fresh index
        tmp_env = dict(env, GIT_INDEX_FILE=tmp_index)
        _run_git(root, ["add", "-A"], env=tmp_env)
        tree = _run_git(root, ["write-tree"], env=tmp_env)
        if not TREE_RE.fullmatch(tree):
            raise RuntimeError(f"unexpected git tree hash: {tree!r}")
        return tree
    finally:
        try:
            os.unlink(tmp_index)
        except OSError:
            pass


def _key_bytes(key):
    if isinstance(key, str):
        raw = key.encode("utf-8")
    elif isinstance(key, (bytes, bytearray)):
        raw = bytes(key)
    else:
        raise ValueError("key must be non-empty bytes or str")
    if not raw:
        raise ValueError("key must be non-empty")
    return raw


def _mac(key_bytes, exp_name, argv, machine, tree):
    payload = json.dumps(
        [str(exp_name), list(argv), str(machine), str(tree)],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hmac.new(key_bytes, payload, hashlib.sha256).hexdigest()


def _read_no_follow(path):
    """Read and parse JSON dict from `path` without following symlinks. Returns {} if missing, None if invalid."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            fd = -1
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, RecursionError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)


def _write_atomic(path, text):
    if os.path.islink(path):
        raise OSError(f"refusing to write through symlink: {path}")
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    tmp = None
    for attempt in range(32):
        candidate = os.path.join(folder, f".{FILE_NAME}.{os.getpid()}.{attempt}.tmp")
        try:
            fd = os.open(candidate, flags, 0o600)
            tmp = candidate
            break
        except FileExistsError:
            continue
    if tmp is None:
        raise OSError("could not create temporary file for atomic write")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if os.path.islink(path):
            raise OSError(f"refusing to replace symlink: {path}")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def bind(state_dir, exp_name, *, argv, machine, tree, key):
    """Persist an HMAC-SHA256-signed approval binding in `<state_dir>/bound.json`."""
    if not isinstance(exp_name, str) or not exp_name.strip():
        raise ValueError("exp_name must be a non-empty string")
    if not isinstance(argv, (list, tuple)) or not all(isinstance(x, str) for x in argv):
        raise ValueError("argv must be a sequence of strings")
    if not isinstance(machine, str) or not isinstance(tree, str):
        raise ValueError("machine and tree must be strings")
    kb = _key_bytes(key)
    os.makedirs(state_dir, exist_ok=True)
    path = os.path.join(str(state_dir), FILE_NAME)
    lock_path = path + ".lock"
    entry = {
        "argv": list(argv),
        "machine": machine,
        "tree": tree,
        "t": time.time(),
        "mac": _mac(kb, exp_name, argv, machine, tree),
    }
    with open(lock_path, "a", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)) as lk:
        if not stat.S_ISREG(os.fstat(lk.fileno()).st_mode):
            raise OSError("Invalid binding lock")
        fcntl.flock(lk, fcntl.LOCK_EX)
        existing = _read_no_follow(path)
        if existing is None:
            if os.path.islink(path):
                raise OSError(f"refusing symlink: {path}")
            existing = {}
        existing[exp_name] = entry
        _write_atomic(path, json.dumps(existing, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    return dict(entry)


def verify(state_dir, exp_name, *, argv, machine, tree, key):
    """Return True iff `<state_dir>/bound.json` contains a valid, untampered binding for these exact parameters."""
    if not isinstance(exp_name, str) or not exp_name.strip():
        return False
    if not isinstance(argv, (list, tuple)) or not all(isinstance(x, str) for x in argv):
        return False
    if not isinstance(machine, str) or not isinstance(tree, str):
        return False
    try:
        kb = _key_bytes(key)
    except ValueError:
        return False
    path = os.path.join(str(state_dir), FILE_NAME)
    data = _read_no_follow(path)
    if not isinstance(data, dict):
        return False
    entry = data.get(exp_name)
    if not isinstance(entry, dict):
        return False
    if entry.get("argv") != list(argv) or entry.get("machine") != machine or entry.get("tree") != tree:
        return False
    stored = entry.get("mac")
    if not isinstance(stored, str) or not stored.isascii():
        return False
    expected = _mac(kb, exp_name, argv, machine, tree)
    return hmac.compare_digest(stored, expected)


def _apply_tokens(tokens, caps):
    """Parse Slurm resource flags from `tokens` into `caps` (later values override earlier ones)."""
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in ("--partition", "-p"):
            if i + 1 < n:
                caps["partition"] = tokens[i + 1]
                i += 2
                continue
        elif tok.startswith("--partition="):
            caps["partition"] = tok.split("=", 1)[1]
        elif tok.startswith("-p") and len(tok) > 2 and not tok.startswith("--"):
            caps["partition"] = tok[2:]
        elif tok in ("--time", "-t"):
            if i + 1 < n:
                caps["time"] = tokens[i + 1]
                i += 2
                continue
        elif tok.startswith("--time="):
            caps["time"] = tok.split("=", 1)[1]
        elif tok.startswith("-t") and len(tok) > 2 and not tok.startswith("--"):
            caps["time"] = tok[2:]
        elif tok == "--gres":
            if i + 1 < n:
                caps["gres"] = tokens[i + 1]
                i += 2
                continue
        elif tok.startswith("--gres="):
            caps["gres"] = tok.split("=", 1)[1]
        elif tok in ("--cpus-per-task", "-c"):
            if i + 1 < n:
                val = tokens[i + 1]
                caps["cpus_per_task"] = int(val) if val.isdigit() else val
                i += 2
                continue
        elif tok.startswith("--cpus-per-task="):
            val = tok.split("=", 1)[1]
            caps["cpus_per_task"] = int(val) if val.isdigit() else val
        elif tok.startswith("-c") and len(tok) > 2 and tok[2:].isdigit():
            caps["cpus_per_task"] = int(tok[2:])
        elif tok == "--mem":
            if i + 1 < n:
                caps["mem"] = tokens[i + 1]
                i += 2
                continue
        elif tok.startswith("--mem="):
            caps["mem"] = tok.split("=", 1)[1]
        i += 1


def probe_caps(argv, script_text=""):
    """Extract Slurm resource caps from `#SBATCH` directives and `argv` (`argv` overrides `#SBATCH`)."""
    caps = {
        "partition": None,
        "time": None,
        "gres": None,
        "cpus_per_task": None,
        "mem": None,
    }
    if script_text:
        for line in str(script_text).splitlines():
            m = re.match(r"^\s*#SBATCH\s+(.+)$", line)
            if not m:
                continue
            raw = m.group(1).strip()
            try:
                toks = shlex.split(raw, comments=True)
            except ValueError:
                toks = raw.split()
            _apply_tokens(toks, caps)
    if isinstance(argv, str):
        try:
            argv_tokens = shlex.split(argv)
        except ValueError:
            argv_tokens = argv.split()
    elif argv:
        argv_tokens = [str(x) for x in argv]
    else:
        argv_tokens = []
    _apply_tokens(argv_tokens, caps)
    return caps
