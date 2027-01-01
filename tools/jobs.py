"""Slurm job submission and reconciliation through `rci`.

    submit(argv, *, root, expect_tree=None, env=None, timeout=120)
        Launch through `rci submit` (with `--expect-tree <tree>` when given), parse the Slurm job ID, and return
        {"ok", "job_id", "out", "err", "code"}.

    reconcile(job_ids, *, env=None, timeout=30)
        Query `sacct -X -j <ids> --parsable2 --noheader --format=JobIDRaw,State,ExitCode,JobName` (through `rci --`,
        falling back to direct `sacct` when `rci` is absent), filter out `rci-cleanup` helper jobs, and return
        "unknown" status when RCI is unreachable (exit 255, timeout, or OSError) without crashing.
"""
import os
import re
import shutil
import subprocess

JOB_ID_RE = re.compile(r"Submitted\s+batch\s+job\s+(\d+)", re.I)
JOB_KV_RE = re.compile(r"\bjob[_\s-]?id\s*[:=]\s*(\d+)\b", re.I)
PARSABLE_RE = re.compile(r"^\s*(\d+)(?:;[A-Za-z0-9_.-]+)?\s*$")
VALID_JOB_ID = re.compile(r"\d+(?:_\d+)?")
CLEANUP_NAME = "rci-cleanup"


def _clean_env(env):
    if env is None:
        return {k: v for k, v in os.environ.items() if k != "METACENTRUM_API_KEY"}
    return {k: v for k, v in env.items() if k != "METACENTRUM_API_KEY"}


def parse_job_id(text):
    """Extract a Slurm job ID from `rci submit` / `sbatch` stdout, or None."""
    if not text:
        return None
    m = JOB_ID_RE.search(text)
    if m:
        return m.group(1)
    m = JOB_KV_RE.search(text)
    if m:
        return m.group(1)
    for line in reversed(text.splitlines()):
        m = PARSABLE_RE.match(line)
        if m:
            return m.group(1)
    return None


def _submit_cmd(argv, expect_tree):
    args = [str(x) for x in argv]
    if args and os.path.basename(args[0]) == "rci":
        cmd = list(args)
        if expect_tree and "--expect-tree" not in cmd and not any(a.startswith("--expect-tree=") for a in cmd):
            idx = 2 if len(args) >= 2 and args[1] == "submit" else 1
            cmd[idx:idx] = ["--expect-tree", str(expect_tree)]
        return cmd
    cmd = ["rci", "submit"]
    if expect_tree:
        cmd += ["--expect-tree", str(expect_tree)]
    return cmd + args


def submit(argv, *, root, expect_tree=None, env=None, timeout=120):
    """Submit a Slurm job via `rci submit`, returning {"ok", "job_id", "out", "err", "code"}."""
    cmd = _submit_cmd(argv, expect_tree)
    run_env = _clean_env(env)
    if expect_tree:
        run_env["RCI_EXPECT_TREE"] = str(expect_tree)
    try:
        r = subprocess.run(
            cmd,
            cwd=str(root),
            env=run_env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        out = e.stdout if isinstance(e.stdout, str) else (e.stdout.decode("utf-8", "replace") if e.stdout else "")
        err = e.stderr if isinstance(e.stderr, str) else (e.stderr.decode("utf-8", "replace") if e.stderr else "")
        return {"ok": False, "job_id": None, "out": out, "err": err or f"timed out after {timeout}s", "code": -1}
    except OSError as e:
        return {"ok": False, "job_id": None, "out": "", "err": str(e), "code": -1}
    job_id = parse_job_id(r.stdout)
    return {
        "ok": r.returncode == 0 and job_id is not None,
        "job_id": job_id,
        "out": r.stdout,
        "err": r.stderr,
        "code": r.returncode,
    }


def _unknown(ids):
    return {jid: {"state": "unknown", "exit_code": None, "name": None} for jid in ids}


def is_cleanup(name):
    low = (name or "").strip().lower()
    return low == CLEANUP_NAME or low.startswith(CLEANUP_NAME + "-")


def reconcile(job_ids, *, env=None, timeout=30):
    """Query Slurm accounting via `sacct -X -j <ids> --parsable2 --noheader --format=JobIDRaw,State,ExitCode,JobName`.

    Filters out `rci-cleanup` helper jobs and returns `"unknown"` state on unreachable host / timeout / OSError.
    """
    if isinstance(job_ids, (str, int)):
        raw_ids = [str(job_ids)]
    else:
        raw_ids = [str(j) for j in (job_ids or ())]
    ids = list(dict.fromkeys(j.strip() for j in raw_ids if VALID_JOB_ID.fullmatch(j.strip())))
    if not ids:
        return {}
    run_env = _clean_env(env)
    path = run_env.get("PATH")
    sacct = [
        "sacct",
        "-X",
        "-j",
        ",".join(ids),
        "--parsable2",
        "--noheader",
        "--format=JobIDRaw,State,ExitCode,JobName",
    ]
    if shutil.which("rci", path=path):
        cmd = ["rci", "--", *sacct]
    elif shutil.which("sacct", path=path):
        cmd = sacct
    else:
        return _unknown(ids)

    try:
        r = subprocess.run(
            cmd,
            env=run_env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return _unknown(ids)
    if r.returncode != 0:
        return _unknown(ids)

    out = {}
    skipped_cleanup = set()
    for line in r.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("|")
        if len(parts) < 4:
            continue
        jid = parts[0].strip()
        state_raw = parts[1].strip()
        exit_code = parts[2].strip()
        job_name = "|".join(parts[3:]).strip()
        if jid not in ids:
            continue
        if is_cleanup(job_name):
            skipped_cleanup.add(jid)
            continue
        state = state_raw.split()[0].lower() if state_raw else "unknown"
        out[jid] = {"state": state, "exit_code": exit_code, "name": job_name}

    for jid in ids:
        if jid not in out and jid not in skipped_cleanup:
            out[jid] = {"state": "unknown", "exit_code": None, "name": None}
    return out
