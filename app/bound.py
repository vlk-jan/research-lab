"""Approval tree-binding and Slurm resource-cap extraction.

    git_tree(root)                                  the current git tree hash (never a commit id)
    bind(state_dir, exp_name, *, argv, machine, tree, key)
                                                    persist an HMAC-SHA256-signed binding in <state_dir>/bound.json
    verify(state_dir, exp_name, *, argv, machine, tree, key)
                                                    True only when <state_dir>/bound.json holds a valid matching binding
    probe_caps(argv, script_text="")                extract Slurm resource caps from argv and #SBATCH directives
    probe_problems(argv, script_text, *, partitions, partition_seconds=None, gpu_remaining=1)  per-submission limits only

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


def _run_git(root, args, env=None, *, raw=False):
    r = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=not raw,
        stdin=subprocess.DEVNULL,
        env=_git_env() if env is None else env,
        timeout=30,
    )
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or "").strip()
        raise RuntimeError(f"git {' '.join(args)} failed: {msg}")
    return r.stdout if raw else r.stdout.strip()


def git_tree(root):
    """Compute the current git tree hash for `root` (never a commit id).

    Match rci's private index even if Git status hides untracked files.
    """
    env = _git_env()
    real_index = _run_git(root, ["rev-parse", "--git-path", "index"], env=env)
    if not os.path.isabs(real_index):
        real_index = os.path.join(str(root), real_index)
    fd, tmp_index = tempfile.mkstemp(prefix="lab-tree-index-")
    os.close(fd)
    try:
        if os.path.isfile(real_index):
            shutil.copy2(real_index, tmp_index)   # with its time: git compares the content of a file changed in the second the index was written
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
    from agy_stream import unique_keys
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
            data = json.load(f, object_pairs_hook=unique_keys)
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
        if existing is None:   # the bindings of the other experiments may still be recovered from it
            raise OSError(f"refusing to replace an unreadable binding history: {path}")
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


_SHORT = {"-p": "partition", "-t": "time", "-c": "cpus_per_task", "-a": "array", "-G": "gpus", "-n": "ntasks", "-N": "nodes"}
_RESOURCES = {*_SHORT.values(), "gres", "mem", "gpus_per_node", "gpus_per_task", "gpus_per_socket"}
_PROBE_FLAGS = {*_SHORT, *("--" + k.replace("_", "-") for k in _RESOURCES),
                "-A", "-J", "-q", "-e", "-o", "--account", "--job-name", "--qos", "--error", "--output", "--export"}
# Non-resource options that consume a separate value before the batch filename.
_VALUE_OPTIONS = {
    "-A", "-C", "-D", "-d", "-e", "-i", "-J", "-L", "-M", "-m", "-o", "-q", "-w", "-x",
    "--account", "--constraint", "--chdir", "--dependency", "--error", "--input", "--job-name",
    "--licenses", "--clusters", "--distribution", "--output", "--qos", "--nodelist", "--exclude",
    "--export", "--wrap", "--comment", "--expect-tree", "--begin", "--mail-type", "--mail-user", "--reservation", "--signal",
    "--hint", "--acctg-freq", "--gpu-bind", "--time-min", "--tmp",
    "--mem-per-cpu", "--mem-per-gpu", "--ntasks-per-node", "--ntasks-per-gpu", "--cpus-per-gpu",
}


def _apply_tokens(tokens, caps, exports=None, *, probe=False):
    """Stop at the batch filename. Options after it belong to the script."""
    args = iter(tokens)
    uncertain = False
    for tok in args:
        if tok == "--":
            return next(args, None)
        if not tok.startswith("-") or tok == "-":
            if not uncertain:
                return tok
            # An unknown option may consume this word. Keep checking exports without guessing a filename.
            if exports is None:
                return None
            continue
        if probe:
            flag = tok.partition("=")[0] if tok.startswith("--") else tok[:2]
            if flag not in _PROBE_FLAGS:
                raise ValueError("The probe uses a Slurm option whose resource effects cannot be verified.")
        if tok.startswith("--"):
            flag, sep, value = tok.partition("=")
            key = flag[2:].replace("-", "_")
            if key not in _RESOURCES and flag not in _VALUE_OPTIONS:
                if not sep and flag not in ("--exclusive", "--requeue", "--no-requeue", "--parsable", "--wait", "--hold",
                                            "--oversubscribe", "--contiguous", "--test-only", "--quiet", "--verbose"):
                    uncertain = True
                continue
            if not sep:
                value = next(args, "")
        else:
            key = _SHORT.get(tok[:2])
            if not key and tok[:2] not in _VALUE_OPTIONS:
                if len(tok) == 2 and tok not in ("-H", "-Q", "-v", "-W", "-s"):
                    uncertain = True
                continue
            value = tok[2:] or next(args, "")
        if probe and (not value or value.startswith("-") or key in caps):
            raise ValueError("A probe option has a missing, ambiguous or repeated value.")
        if key == "export" and exports is not None:
            exports.append(value)
        if key in _RESOURCES:
            caps[key] = int(value) if key == "cpus_per_task" and re.fullmatch(r"[0-9]{1,9}", value) else value


def _batch_args(argv):
    if isinstance(argv, str):
        try:
            argv = shlex.split(argv)
        except ValueError:
            return []
    tokens = [str(x) for x in argv or ()]
    if tokens and os.path.basename(tokens[0]) == "rci" and tokens[1:2] == ["submit"]:
        return tokens[2:]
    if tokens and os.path.basename(tokens[0]) == "sbatch":
        return tokens[1:]
    return tokens if tokens and tokens[0].startswith("-") else []


def batch_script(argv):
    """The script argument of a direct sbatch or rci submit command, if present."""
    return _apply_tokens(_batch_args(argv), {})


def reported_snapshot(root, output, ids):
    """Resolve the launcher's abbreviated commit locally. A log entry never authorizes actions."""
    if len(ids) != 1:
        return None
    lines = [line.strip() for line in output.splitlines() if line.strip()][:20]
    reports = [line for line in lines if line.startswith("rci: job ")]
    if len(reports) != 1:
        return None
    match = re.fullmatch(r"rci: job ([0-9]{1,20}) +commit ([a-f0-9]{10}) +snapshot .+ +cleanup (?:none|[0-9]+)", reports[0])
    if not match or match[1] != ids[0]:
        return None
    result = dict(job=match[1], prefix=match[2])
    try:
        commit = _run_git(root, ["rev-parse", "--disambiguate=" + match[2]])
        if TREE_RE.fullmatch(commit) and _run_git(root, ["cat-file", "-t", commit]) == "commit":
            tree = _run_git(root, ["rev-parse", commit + "^{tree}"])
            if TREE_RE.fullmatch(tree):
                result.update(commit=commit, tree=tree)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
        pass
    return result


def snapshot_script(root, tree, argv):
    """Read only a regular batch file in the approved tree, preserving directive indentation."""
    script = batch_script(argv)
    if not script or os.path.isabs(script) or ".." in script.split("/") or not TREE_RE.fullmatch(tree):
        return ""
    try:
        entry = _run_git(root, ["--literal-pathspecs", "ls-tree", "-l", tree, "--", script])
        blob = re.fullmatch(r"100(?:644|755) blob ([0-9a-f]{40,64}) +([0-9]+)\t[^\n]+", entry)
        if blob and int(blob[2]) <= 65536:
            return _run_git(root, ["cat-file", "blob", blob[1]], raw=True).decode("utf-8")
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
        pass
    return ""


def _directives(script_text, *, probe=False):
    for line in str(script_text or "").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            break
        if probe and line.lstrip().startswith(("#SBATCH", "#SLURM")) and not re.match(r"^#SBATCH\s", line):
            raise ValueError("The batch script has an ambiguous Slurm directive.")
        if re.match(r"^#SBATCH\s", line):
            try:
                yield shlex.split(line[7:], comments=True)
            except ValueError:
                if probe:
                    raise ValueError("The batch script has an unreadable Slurm directive.")
                continue


def dependency_problem(command, script_text=""):
    """A job whose dependency failed stays in the queue for good unless Slurm is told to cancel it."""
    # ponytail: read as text, so that a chain of submits in a shell string counts too; an option of the script itself can look the same
    text = "\n".join([*(" ".join(tokens) for tokens in _directives(script_text)), command])   # the command last: it overrides the directives
    if (re.search(r"""(?:^|[\s'"])(?:--dependency\b|-d[\s'"]*(?:after|singleton|expand))""", text)
            and re.findall(r"--kill-on-invalid-dep[=\s]+['\"]?(\w+)", text)[-1:] != ["yes"]):
        return "If the job it depends on fails, this job stays in the queue and never starts. Add --kill-on-invalid-dep=yes to let Slurm cancel it."


def export_problem(argv, script_text=""):
    """RCI sets snapshot and commit metadata in the environment passed to sbatch."""
    if not all(isinstance(arg, str) for arg in argv):
        return "RCI submission arguments must be strings."
    exports = []
    _apply_tokens(argv, {}, exports)
    if not exports:   # Command-line options override directives.
        for tokens in _directives(script_text):
            _apply_tokens(tokens, {}, exports)
    if any("ALL" not in value.split(",") for value in exports):
        return "RCI needs --export=ALL to keep RCI_SNAPSHOT and RCI_COMMIT. Include ALL or remove --export."


def probe_caps(argv, script_text=""):
    """Extract Slurm resource caps from `#SBATCH` directives and `argv` (`argv` overrides `#SBATCH`)."""
    caps = {
        "partition": None,
        "time": None,
        "gres": None,
        "cpus_per_task": None,
        "mem": None,
    }
    for tokens in _directives(script_text):
        _apply_tokens(tokens, caps)
    _apply_tokens(_batch_args(argv), caps)
    return caps


def _array_size(spec):
    """Count all elements and the largest simultaneous group without expanding ranges."""
    ranges, _, throttle = spec.partition("%")
    if "%" in spec and not re.fullmatch(r"[1-9][0-9]{0,8}", throttle):
        raise ValueError("The array concurrency limit needs a positive integer.")
    count = 0
    for part in ranges.split(","):
        match = re.fullmatch(r"([0-9]{1,9})(?:-([0-9]{1,9})(?::([1-9][0-9]{0,8}))?)?", part)
        if not match or int(match[2] or match[1]) < int(match[1]):
            raise ValueError("The probe array size cannot be verified.")
        count += 1 + (int(match[2] or match[1]) - int(match[1])) // int(match[3] or 1)
    return count, min(count, int(throttle)) if throttle else count


def probe_problems(argv, script_text, *, partitions, partition_seconds=None, gpu_remaining=1):
    """Check one structured RCI request. Global quotas and live job counts are separate."""
    if not (isinstance(argv, (list, tuple)) and len(argv) >= 3 and all(isinstance(t, str) and "\0" not in t and t != ":" for t in argv)
            and os.path.basename(argv[0]) == "rci" and argv[1] == "submit"):
        return ["Probes require rci submit with separate arguments."]
    if not isinstance(script_text, str) or not script_text.strip() or "\0" in script_text:
        return ["The probe needs a readable batch script."]
    caps, cli = {}, {}
    try:
        for tokens in _directives(script_text, probe=True):
            if not tokens or "--" in tokens or _apply_tokens(tokens, caps, probe=True) is not None:
                return ["The batch script has an ambiguous Slurm directive."]
        script = _apply_tokens(argv[2:], cli, probe=True)
        if not script or script == "-" or os.path.isabs(script) or ".." in script.split("/"):
            return ["The probe needs a project-relative batch file."]
        caps.update(cli)
        size, concurrent = _array_size(caps.get("array", "0"))
    except ValueError as e:
        return [str(e)]

    export = export_problem(argv[2:], script_text)
    problems = [export] if export else []
    part = caps.get("partition", "")
    if not part or isinstance(partitions, str) or part not in (partitions or ()) or "," in part:
        problems.append("Select one partition explicitly allowed for probes.")
    # Slurm reads two fields as minutes:seconds and three as hours:minutes:seconds.
    duration = caps.get("time", "")
    seconds = 0
    if re.fullmatch(r"[0-9]{1,4}(?::[0-5]?[0-9]){0,2}", duration):
        for field in duration.split(":"):
            seconds = seconds * 60 + int(field)
        if ":" not in duration:
            seconds *= 60
    if not 0 < seconds <= 240 * 60:
        problems.append("Set a positive probe time of at most 240 minutes.")
    elif (maximum := (partition_seconds or {}).get(part)) and seconds > maximum:
        problems.append(f"The latest check of {part} reports a limit of {maximum // 60} min {maximum % 60} s.")

    if any(not re.fullmatch(r"[1-9][0-9]{0,8}", caps[k]) for k in ("nodes", "ntasks") if k in caps):
        return problems + ["Probe node and task counts must be positive integers."]
    nodes = int(caps.get("nodes", 1))
    tasks = max(nodes, int(caps.get("ntasks", 1)))
    if tasks * size > 100:
        problems.append("A probe may request at most 100 tasks across the entire array.")

    # GRES applies per node. Without a node count tasks may land on separate nodes.
    per_node = nodes if "nodes" in caps else tasks
    gpu_args = [(k, n) for k, n in (("gres", per_node), ("gpus_per_node", per_node),
                                    ("gpus_per_task", tasks), ("gpus", 1)) if k in caps]
    if "gpus_per_socket" in caps or len(gpu_args) > 1:
        problems.append("Use one GPU option with a verifiable total.")
    elif gpu_args:
        key, multiplier = gpu_args[0]
        value = caps[key]
        gpu = re.fullmatch((r"gpu:" if key == "gres" else "") + r"(?:[A-Za-z0-9_.-]+:)?([0-9]{1,9})", value)
        if not gpu or int(gpu[1]) * multiplier * concurrent > 1:
            problems.append("A probe may use at most one GPU across concurrent array jobs.")
        elif int(gpu[1]):
            if gpu_remaining is None:
                problems.append("Cannot check the GPU cap without a recent, complete queue and GPU count.")
            elif gpu_remaining < 1:
                problems.append("Your running jobs and waiting probes already meet or exceed the configured GPU cap.")
        if "h200" in value.lower() and "h200" not in part.lower():
            problems.append("H200 probes require an explicitly allowed H200 partition.")
    return problems
