"""Commits of the project: a proposal waits for the owner, who commits on the Lab's commit page (/commit).

No agent commits. A Hand prepares a proposal; the owner looks at it on the page, unticks files, edits the message
and presses Commit; the server itself then commits exactly the ticked files, with the content the page showed, and the
message in the box. Pushing is a second button. Used from the project root:

    python3 <Lab folder>/tools/commit.py propose --message-file <file> [--group "<how the files were grouped>"] [--include <path> ...] [--by worker] [--after]
    python3 <Lab folder>/tools/commit.py status       what is changed, in the groups of the commit page
    python3 <Lab folder>/tools/commit.py clear        withdraw the proposal and those that wait behind it
    python3 <Lab folder>/tools/commit.py finding "<title>" --where <file:line> --size hour|halfday|large --results yes|no --what "<what is there and why it matters>" [--fix "<suggested change>"] [--copies]
                                                  the Builder records one finding of his run, so that the page can list it
    python3 <Lab folder>/tools/commit.py findings     the findings of the Builder's latest run

`propose` stores the message and raises "A commit is ready to look at" under "needs you", which leads to the page.
It also queues the Builder (cast id `maintainability`) by the rule "a commit is prepared", on the code files of the
proposal only. His findings stand beside the list of files; they do not hold the commit. `--include` names the files
or folders the proposal is about: only those are ticked when the page opens, also in a new folder; large, data or
forced files stay unticked. `--after` puts the proposal behind the one that waits (tools/commit_queue.py): after each
commit on the page the next comes up, so a series of commits needs no agent turn between them; the Builder is
queued and the owner's item raised for each when it comes up.

The repository is the git top-level that contains the Lab folder. The state is <Lab folder>/state/commit.json (the
proposal, those that wait behind it under next, the last commit made from the page) and
<Lab folder>/state/builder.json (the Builder's findings by rule
run). The library part is used by the server (app/server.py) for the page and the two buttons.
"""
import argparse
import functools
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

import cast
import commit_queue
import rules
from project import APP, CONFIG, LABREL, ROOT, STATE, config

FILE = os.path.join(STATE, "commit.json")
BUILDER = os.path.join(STATE, "builder.json")
WORK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "work.py")
ITEM = "A commit is ready to look at"
RULE_COMMIT = "a commit is prepared"
RULE_DAILY = "code changed today"
SIZES = {"hour": "under an hour", "halfday": "half a day", "large": "large"}
KINDS = (("code", "Code"), ("pages", "Pages of the Lab"), ("settings", "Instructions and settings"), ("report", "The report"), ("other", "Other"))
CODE_EXT = {".py", ".pyx", ".pxd", ".sh", ".bash", ".zsh", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".cu", ".cuh", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".rs", ".go",
            ".jl", ".m", ".r", ".R", ".java", ".kt", ".scala", ".lua", ".pl", ".rb", ".swift", ".f90", ".f", ".glsl", ".wgsl", ".hlsl", ".ipynb", ".sql", ".slurm", ".sbatch"}
SETTINGS_NAMES = {"CLAUDE.md", "AGENTS.md", "GEMINI.md", ".gitignore", ".gitattributes", ".gitmodules", "pyproject.toml", "setup.cfg", "setup.py", "uv.lock", "uv.toml",
                  "requirements.txt", "environment.yml", "environment.yaml", "Makefile", "justfile", ".pre-commit-config.yaml", "pixi.toml", "package.json", ".python-version"}
SETTINGS_DIRS = (".claude/", ".github/", ".codex/", ".vscode/", ".devcontainer/")
DATA_EXT = {".npz", ".npy", ".pt", ".pth", ".ckpt", ".safetensors", ".onnx", ".h5", ".hdf5", ".pkl", ".pickle", ".joblib", ".parquet", ".feather", ".arrow", ".csv", ".tsv",
            ".jsonl", ".log", ".bin", ".dat", ".mat", ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".zst", ".mp4", ".avi", ".mov", ".mkv", ".webm", ".out", ".db",
            ".sqlite", ".lmdb", ".tfrecord", ".msgpack", ".nc", ".zarr", ".bag", ".mcap", ".tfevents", ".err"}
DATA_DIRS = {"results", "result", "data", "dataset", "datasets", "logs", "log", "out", "outs", "output", "outputs", "checkpoints", "checkpoint", "ckpt", "ckpts", "runs",
             "wandb", "mlruns", "artifacts", "cache", "tmp", "scratch", "dumps"}
DATA_DIR = re.compile(r"(?:(?:\w+[_-])?(?:" + "|".join(sorted(DATA_DIRS)) + r")(?:[_-]\w+)?)")   # results, results_sweep, train_logs, data-2026
DIFF_LINES, DIFF_BYTES, TEXT_MAX = 400, 60_000, 2_000_000
STATUS = {"M": "modified", "A": "added", "D": "deleted", "R": "renamed", "C": "copied", "T": "type changed", "U": "in conflict", "?": "new"}


# ------------------------------------------------------------------ git, run by the Lab itself
DENIED = ("UV_RUN_RECURSION_DEPTH", "LAB_RULE_STUB", "LAB_RULE_KEEP", "LAB_DEV", "LAB_RULE_MODEL", "METACENTRUM_API_KEY")   # as the server's child_env


def git(*args, input=None, timeout=60, env=None):
    """Run git in the project's repository: (exit code, standard output, standard error). Never asks for anything.
    Hooks and other programs git starts get the server's environment without the variables its other children are denied."""
    e = dict({k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") and k not in DENIED}, LC_ALL="C", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_EDITOR="true", GIT_PAGER="cat", **(env or {}))
    try:
        r = subprocess.run(["git", "-C", ROOT, *args], input=input, capture_output=True, timeout=timeout, env=e)
    except (OSError, subprocess.TimeoutExpired) as ex:
        return 124 if isinstance(ex, subprocess.TimeoutExpired) else 1, b"", str(ex).encode()   # 124 as timeout(1): git may have finished its work
    return r.returncode, r.stdout, r.stderr


def out(*args, **kw):
    code, o, _ = git(*args, **kw)
    return o.decode("utf-8", "replace").strip() if code == 0 else None


def large_mb():
    v = (config().get("commit_large_file_mb") if isinstance(config(), dict) else None)
    return float(v) if isinstance(v, (int, float)) and v > 0 else 1.0


def report_dirs():
    v = config().get("report_dir")
    if v:
        return [v.strip("/") + "/"]
    return [d + "/" for d in ("docs/report", "report", "paper") if os.path.isdir(os.path.join(ROOT, d))]


def kind_of(path):
    base, ext = os.path.basename(path), os.path.splitext(path)[1]
    if path.startswith(LABREL + "/pages/"):
        return "pages"
    if base in SETTINGS_NAMES or path.startswith(SETTINGS_DIRS) or path in (f"{LABREL}/cast.json", f"{LABREL}/lab.json", f"{LABREL}/template.json") or re.fullmatch(r"requirements[\w-]*\.txt", base):
        return "settings"
    if any(path.startswith(d) for d in report_dirs()):
        return "report"
    if ext in CODE_EXT:
        return "code"
    return "other"


def area_of(path):
    parts = path.split("/")
    return "the top of the repository" if len(parts) == 1 else parts[0] if len(parts) == 2 else "/".join(parts[:2])


def data_like(path, kind):
    """Does the file look like a result, data or model file? By its extension anywhere; by a folder named like results,
    data, logs, out or checkpoints for a file that is not code and not a page of the Lab (those folders also hold the
    data of experiment pages, which are the record)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in DATA_EXT:
        return f"a {ext} file looks like a result, data or model file"
    if kind not in ("code", "pages"):
        hit = next((p for p in path.split("/")[:-1] if DATA_DIR.fullmatch(p.lower())), None)
        if hit:
            return f"it lives in a folder named {hit}/, like results, data or logs"
    return None


def is_text(full):
    try:
        if os.path.getsize(full) > TEXT_MAX:
            return False
        with open(full, "rb") as f:
            return b"\0" not in f.read(8000)
    except OSError:
        return False


def busy():
    """A merge, rebase, cherry-pick, revert or bisect in progress, in words, or None."""
    gd = out("rev-parse", "--git-dir")
    if gd is None:
        return "this folder is not in a git repository"
    gd = os.path.join(ROOT, gd)
    for f, what in (("MERGE_HEAD", "a merge"), ("rebase-merge", "a rebase"), ("rebase-apply", "a rebase or git am"), ("CHERRY_PICK_HEAD", "a cherry-pick"), ("REVERT_HEAD", "a revert"),
                    ("BISECT_LOG", "a bisect")):
        if os.path.exists(os.path.join(gd, f)):
            return f"{what} is in progress"
    return None


def nul(b):
    return [x.decode("utf-8", "surrogateescape") for x in b.split(b"\0") if x]


def index_of(raw):
    """The output of `git ls-files -s -z` as {path: (mode, object, stage)}."""
    d = {}
    for x in raw.split(b"\0"):
        meta, _, p = x.partition(b"\t")
        if p:
            mode, sha, stage = meta.decode().split()
            d[p.decode("utf-8", "surrogateescape")] = (mode, sha, stage)
    return d


def changes(keep=(), *, builder_hashes=None):
    """What is changed and untracked, for the page and for `status`. A dict:
    repo, branch, head, short, files [{path, status, x, y, size, kind, area, marks [words], folder, text, tick}],
    folders [{path, n, bytes, kind, area}], groups [{kind, label, area, files, folders}], staged [paths in the index],
    busy (words or None), token (a mark of all of it, so that a commit can tell the page was current),
    blobs {path: (mode, bytes) or None for a deletion} of the paths in keep, as they were read for the token,
    index {path: (mode, object, stage)}, the staged entries the token covers,
    ids {path: object} of each file whose content the token covers, as git would store it now (filters, attributes, encoding).
    If supplied, builder_hashes receives the raw file digests for a proposal's review."""
    branch = out("symbolic-ref", "-q", "HEAD")
    branch = branch and branch.removeprefix("refs/heads/")   # never --short: a tag of the same name makes it heads/<name>
    head = out("rev-parse", "-q", "--verify", "HEAD")
    code, raw, err = git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    if code != 0:
        return dict(repo=ROOT, branch=branch, head=head, short=(head or "")[:7], files=[], folders=[], groups=[], staged=[], busy=err.decode("utf-8", "replace").strip() or "git status failed", token="")
    entries = [(e[0], e[1], e[3:]) for e in nul(raw)]
    tracked = nul(git("ls-files", "-z")[1])
    tdirs = {"/".join(p.split("/")[:k]) for p in tracked for k in range(1, p.count("/") + 1)}
    forced = set(nul(git("ls-files", "-z", "-ci", "--exclude-standard")[1]))
    staged = nul(git("diff", "--cached", "--name-only", "-z", "--no-renames")[1])   # also without HEAD: an entry of git add -N is not staged
    limit = large_mb() * 1e6
    files, folders, blobs, conv, big = [], {}, {}, [], []
    # The token covers what the page shows: HEAD, the names, the staged names and the content of every listed file, so a
    # file changed after the page was shown is not committed from it. A link counts by where it points (never followed),
    # a file reached through a link out of the repository by its name only, and a file larger than the large mark by its
    # size and change time (ctime, which every write changes and utime cannot set back) instead of being read. The mode of
    # each path (its type and the executable bit) counts too, and a folder that is a repository of its own (a submodule) by its HEAD.
    # The branch counts too, so that a page shown on one branch does not commit on another at the same commit.
    mark = hashlib.sha256(raw + b"|" + (head or "").encode() + b"|" + (branch or "").encode("utf-8", "surrogateescape") + b"|" + "\0".join(staged).encode("utf-8", "surrogateescape"))
    top = os.path.realpath(ROOT) + os.sep
    ls = git("ls-files", "-s", "-z")[1]
    mark.update(ls)   # what is staged, by content: an index swapped under an unchanged worktree is a different page
    for x, y, path in entries:
        full = os.path.join(ROOT, path)
        mark.update(b"\0" + path.encode("utf-8", "surrogateescape") + b"\0")
        try:
            lst = os.lstat(full)
            mode = lst.st_mode
            mark.update(b"%o" % mode)
            if os.path.islink(full):
                to = os.readlink(full).encode("utf-8", "surrogateescape")   # read once: the same value is hashed and committed
                mark.update(to)
                if path in keep:
                    blobs[path] = ("120000", to)
            elif os.path.isfile(full) and os.path.realpath(full).startswith(top):
                # opened once, never through a final link, and only if it is the file the listing saw; the bytes read are
                # the bytes committed. A large file counts by size and times, taken on the same descriptor before and after the read.
                with os.fdopen(os.open(full, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb") as fh:
                    st = os.fstat(fh.fileno())
                    if (st.st_dev, st.st_ino, st.st_mode) != (lst.st_dev, lst.st_ino, lst.st_mode):
                        raise OSError("the file was replaced while it was read")
                    data = fh.read() if st.st_size <= limit or path in keep else None
                    if st.st_size > limit:
                        mark.update(f"{st.st_size} {st.st_mtime_ns} {st.st_ctime_ns}".encode())
                        big.append(path)
                        st2 = os.fstat(fh.fileno())
                        if (st2.st_size, st2.st_mtime_ns, st2.st_ctime_ns) != (st.st_size, st.st_mtime_ns, st.st_ctime_ns) or data is not None and len(data) != st.st_size:
                            raise OSError("the file changed while it was read")
                    else:
                        mark.update(data)
                        if builder_hashes is not None:
                            builder_hashes[path] = hashlib.sha256(data).hexdigest()
                        conv.append(path)
                if path in keep:
                    blobs[path] = ("100755" if mode & 0o100 else "100644", data)
            elif os.path.isdir(full):
                # a repository of its own only at its own top: inside this repository rev-parse would answer for the enclosing one
                code, h, _ = git("-C", full, "rev-parse", "--show-toplevel", "HEAD")
                h = h.split(b"\n")
                nested = code == 0 and len(h) > 1 and os.path.realpath(h[0].decode("utf-8", "surrogateescape")) == os.path.realpath(full)
                mark.update(h[1] if nested else b"dir")
                if path in keep and nested:
                    blobs[path] = ("160000", h[1].strip())
                elif path in keep and "D" in (x, y):   # a tracked file whose name is now a folder: its deletion
                    blobs[path] = None
        except OSError:
            mark.update(b"?")
            if path in keep and not os.path.lexists(full):
                blobs[path] = None
        try:
            size = os.path.getsize(full) if os.path.isfile(full) else 0
        except OSError:
            size = 0
        kind = kind_of(path)
        st = STATUS.get(y if y not in (" ", "?") else x, "changed") if x != "?" else "new"
        if x in "D" or y == "D":
            st = "deleted"
        marks = []
        folder = None
        if x == "?":
            parts = path.split("/")
            for k in range(1, len(parts)):
                d = "/".join(parts[:k])
                if d not in tdirs:
                    folder = d
                    break
        if size > limit:
            marks.append(f"larger than {large_mb():g} MB")
        dl = data_like(path, kind)
        if dl and st != "deleted":
            marks.append(dl)
        if path in forced:
            marks.append("git would ignore it; it was added by force")
        if os.path.islink(full):
            marks.append("symbolic link")   # it may point anywhere: only the owner ticks it
        files.append(dict(path=path, x=x, y=y, status=st, size=size, kind=kind, area=area_of(folder or path), marks=marks, folder=folder,
                          text=st != "deleted" and is_text(full), tick=not marks and not folder))
        if folder:
            f = folders.setdefault(folder, dict(path=folder, n=0, bytes=0, kinds={}))
            f["n"] += 1; f["bytes"] += size; f["kinds"][kind] = f["kinds"].get(kind, 0) + 1
    for f in folders.values():
        f["kind"] = max(f["kinds"], key=f["kinds"].get)
        f["area"] = area_of(f["path"])
    groups = {}
    for f in files:
        k = (folders[f["folder"]]["kind"] if f["folder"] else f["kind"], f["area"])
        g = groups.setdefault(k, dict(kind=k[0], label=dict(KINDS)[k[0]], area=k[1], files=[], folders=[]))
        if f["folder"]:
            if f["folder"] not in g["folders"]:
                g["folders"].append(f["folder"])
        else:
            g["files"].append(f)
    order = [k for k, _ in KINDS]
    glist = sorted(groups.values(), key=lambda g: (order.index(g["kind"]), g["area"]))
    # The page commits what git stores, so the token covers that too: the object of each file read, after the filters,
    # attributes and config of this moment (a filter or an ignored .gitattributes changed after the page was shown changes
    # it), and core.fileMode; for a file above the large mark, the attributes and settings that decide it. Hashed only, nothing is written; every name C-quoted, so any byte passes one per line.
    q = [b'"' + b"".join(b"\\%03o" % c for c in p.encode("utf-8", "surrogateescape")) + b'"\n' for p in conv]
    code, o, _ = git("hash-object", "--stdin-paths", input=b"".join(q)) if conv else (0, b"", b"")
    ids = dict(zip(conv, o.decode().split())) if code == 0 else {}
    if code != 0:   # one file whose filter fails would leave every other one uncovered: each is hashed on its own, and one that cannot be is marked "?"
        for p, line in zip(conv, q):
            c, o1, _ = git("hash-object", "--stdin-paths", input=line)
            ids[p] = o1.decode().strip() if c == 0 and o1.strip() else "?"
    filemode = out("config", "--type=bool", "core.fileMode") or ""   # read once: the value hashed is the one the commit uses
    mark.update(b"|" + " ".join(ids.get(p, "?") for p in conv).encode() + b"|" + filemode.encode())
    how = big_conversion(big)
    mark.update(how)
    token = mark.hexdigest()[:16]
    return dict(repo=ROOT, branch=branch, head=head, short=(head or "")[:7], files=files, folders=sorted(folders.values(), key=lambda f: f["path"]), groups=glist,
                staged=staged, busy=busy(), token=token, blobs=blobs, index=index_of(ls), ids=ids, filemode=filemode, big=big, how=how)


def big_conversion(big):
    """A large file is not read for the page, so its object is not known: what decides its conversion stands in for it,
    its attributes and the filter and line-end settings."""
    if not big:
        return b""
    return (b"|" + git("check-attr", "-a", "-z", "--stdin", input=b"\0".join(p.encode("utf-8", "surrogateescape") for p in big))[1]
            + b"|" + git("config", "-z", "--get-regexp", r"^(filter\..*|core\.(autocrlf|eol|safecrlf))$")[1])


def apply_include(ch, include):
    """Tick what the proposal names: a file under --include is ticked even in a new folder (the folder's amber stays as
    information); a file outside it is unticked; the other amber marks (large, data, forced) still keep a file unticked."""
    if not isinstance(include, list):   # an empty list is one whose names could not be read (commit_queue.fit): it ticks nothing
        return
    include = [x for x in include if isinstance(x, str)]   # commit.json is written by agents; a list with no usable entry ticks nothing
    n, fold = 0, commit_queue.folds(ROOT)
    for f in ch["files"]:
        named = any(commit_queue.under(f["path"], x, fold) for x in include)
        n += named
        f["tick"] = named and not f["marks"] and not f["path"].endswith("/")   # a repository nested in a new folder is no file
    return n


def diff_of(path, staged=False):
    """The diff of one changed file as text, capped; for a new file, its text. (text, how many lines were left out).
    It shows what a tick commits, the working copy; staged: what 'include what is staged' commits, the staged copy."""
    full = os.path.join(ROOT, path)
    lit = dict(GIT_LITERAL_PATHSPECS="1")
    tracked = git("ls-files", "--error-unmatch", "--", path, env=lit)[0] == 0
    if staged:
        code, o, e = git("diff", "--cached", "--no-color", "--no-ext-diff", "--", path, env=lit)
        text = o.decode("utf-8", "replace") if code == 0 else e.decode("utf-8", "replace")
        if git("diff", "--quiet", "--", path, env=lit)[0] == 1:
            text = "(The working copy differs from this staged copy; a tick commits the working copy instead.)\n" + text
    elif tracked and out("rev-parse", "-q", "--verify", "HEAD"):   # without HEAD the working copy is new, as an untracked file
        code, o, e = git("diff", "HEAD", "--no-color", "--no-ext-diff", "--", path, env=lit)
        text = o.decode("utf-8", "replace") if code == 0 else e.decode("utf-8", "replace")
    elif os.path.islink(full):   # a new link: where it points, as git records it, never the file behind it
        text = "+" + os.readlink(full) + "\n"
    elif os.path.isfile(full) and os.path.getsize(full) <= TEXT_MAX:
        # what git stores for this path, after its filters, encoding and line endings, as the commit stores it; as git diff
        # does for a tracked file; written into a throwaway object folder, so that looking writes nothing into the repository
        tmp = tempfile.mkdtemp(prefix="lab-preview-")
        try:
            code, o, _ = git("hash-object", "-w", "--path", path, "--", full, env=dict(GIT_OBJECT_DIRECTORY=tmp))
            if code == 0:
                code, o, _ = git("cat-file", "blob", o.decode().strip(), env=dict(GIT_OBJECT_DIRECTORY=tmp))
        finally:
            shutil.rmtree(tmp, True)
        if code or b"\0" in o[:8000]:
            return "(not a text file, or too large to show)", 0
        text = "".join("+" + ln for ln in o[:DIFF_BYTES * 2].decode("utf-8", "replace").splitlines(True))
    else:
        return "(not a text file, or too large to show)", 0
    lines = text.splitlines(True)
    kept, n = [], 0
    for ln in lines:
        if len(kept) >= DIFF_LINES or n + len(ln) > DIFF_BYTES:
            break
        kept.append(ln); n += len(ln)
    return "".join(kept), len(lines) - len(kept)


# ------------------------------------------------------------------ the state: the proposal and the last commit of the page
def load():
    try:
        d = json.load(open(FILE, encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(d):
    os.makedirs(STATE, exist_ok=True)
    cast.write_atomic(FILE, json.dumps(d, indent=1, ensure_ascii=False) + "\n")


def change(fn):
    """Apply fn(d) to commit.json under a lock, so that a proposal, a commit and the daily look never overwrite each other."""
    import fcntl
    os.makedirs(STATE, exist_ok=True)
    with open(FILE + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        d = load()
        r = fn(d)
        save(d)
    return r


def item_open():
    try:
        return any(w.get("name") == ITEM and w.get("ended") is None for w in json.load(open(os.path.join(STATE, "work.json"), encoding="utf-8")))
    except (OSError, ValueError):
        return False


def item_close(note):
    if item_open():
        subprocess.run([sys.executable, WORK, "done", ITEM, "--no-log", "--note", note], capture_output=True, env=dict(os.environ, LAB_DIR=os.path.join(ROOT, LABREL)))


def builder_files(ch, include=None):
    """The code files of a proposal: the changed code files, or those under --include when it was given. Deleted files are left out."""
    fs = [f for f in ch["files"] if f["kind"] == "code" and f["status"] != "deleted"]
    if include:
        fold = commit_queue.folds(ROOT)
        fs = [f for f in fs if any(commit_queue.under(f["path"], p, fold) for p in include)]
    return [f["path"] for f in fs]


def builder_request(because, files):
    listing = "\n".join("- " + p for p in files[:200]) + (f"\n- and {len(files) - 200} more" if len(files) > 200 else "")
    when = "A commit has been prepared, and your findings stand beside its list of files on the commit page" if because == RULE_COMMIT else \
        "Code was changed today and no commit was prepared, so this is your daily look"
    return (f"The Lab started you by a rule ({because}). {when}. Read these code files, and what they import from the project where it matters; nothing else:\n\n{listing}\n\n"
            "Nobody reads your last message; what is kept is your ruling, its reason, the message of --say, your report and your findings. "
            f"Record every finding of your report also with `python3 {LABREL}/tools/commit.py finding ...` (see your brief), so that the commit page lists it. "
            "Your findings do not hold the commit: you only flag.")


def queue_builder(because, files, old=None):
    """Queue a run of the Builder on these files; the entry of the queue. A run that waits under the same rule is given
    these files instead: it has not started, and the files it named are no longer the ones the owner looks at. For a commit,
    only the same request or old, the run of the proposal this one replaces."""
    if not files or "maintainability" not in cast.registry():
        return None
    request = builder_request(because, files)

    def take(items):
        # each proposal of a series is read on its own files: only the same request, or the replaced one's run, is taken for a commit
        i = next((i for i in items if (i.get("who"), i.get("because"), i.get("page"), i.get("file"), i.get("status")) == ("maintainability", because, None, None, "waiting")
                  and (because != RULE_COMMIT or i.get("request") == request or (old and i.get("id") == old))), None)
        if i:
            i["request"] = request
        return i
    return rules.change(take) or rules.put("maintainability", because, None, request, limit_s=20 * 60, each=because == RULE_COMMIT)


TRAILER = re.compile(r"^\s*(?:co-authored-by|signed-off-by|claude-session|generated-by|reviewed-by|change-id)\s*:|^\s*\W*\s*generated with \[?claude", re.I)


def without_trailers(message):
    """The message without co-author lines and other trailers, and the lines that were left out. A commit made from the
    page carries the message as the owner leaves it; a proposal does not put such lines into it."""
    keep, dropped = [], []
    for ln in message.replace("\r\n", "\n").split("\n"):
        (dropped if TRAILER.search(ln) else keep).append(ln)
    return "\n".join(keep).rstrip() + "\n", [d.strip() for d in dropped]


@functools.lru_cache(maxsize=None)
def guard():
    spec = importlib.util.spec_from_file_location("lab_guard", os.path.join(APP, "app", "guard.py")); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def private_refusal(message):
    """Why this message may not go into a commit, in words, or None: it holds an entry of private_words (lab.json), found as
    the guard finds one in a web search. The caller sees only the matched entry."""
    name = f"“{commit_queue.subject(message)[:120]}”"
    try:
        hit = guard().private_word(message, os.path.dirname(CONFIG), "")
    except Exception as e:  # noqa: BLE001
        return f"the message of the commit {name} could not be checked for the private_words of lab.json ({e})"
    return f"the message of the commit {name} contains “{hit}” from private_words in lab.json. Only the owner can change that list" if hit else None


def item_wait(message, by):
    subject = commit_queue.subject(message)[:120]
    subprocess.run([sys.executable, WORK, "wait", ITEM, "--who", by if isinstance(by, str) and by in cast.registry() else "worker", "--no-log", "--link", "/commit",
                    "--note", f"A commit is ready to look at: “{subject}”. Open the commit page, check the files and the message, and press Commit."],
                   capture_output=True, env=dict(os.environ, LAB_DIR=os.path.join(ROOT, LABREL)))


def withdraw_runs(runs, note):
    """The Builder's runs of withdrawn proposals, those that still wait: their files are no longer the ones the owner looks at. One that has started is left to end."""
    now = time.time()
    rules.change(lambda items: [i.update(status="stopped", ended=now, seconds=0, note="withdrawn: " + note, stop="withdraw") for i in items
                                if i.get("status") == "waiting" and i.get("id") in runs and (i.get("who"), i.get("because")) == ("maintainability", RULE_COMMIT)])


def came_up(p, old=None):
    """p became the proposal the owner sees: the Builder reads its code files now, and the owner's item is raised.
    old is the Builder run of the proposal p replaced, which p takes over while it waits."""
    run = queue_builder(RULE_COMMIT, p["builder_files"], old)
    if old and (run or {}).get("id") != old:   # not taken over (p has no code file): it would wait for good
        withdraw_runs({old}, "replaced by a proposal that did not take it over")
    if run:
        p["builder_run"] = run["id"]
        change(lambda d: isinstance(d.get("proposal"), dict) and d["proposal"].get("t") == p["t"] and d["proposal"].update(builder_run=run["id"]))
    item_wait(p["message"], p.get("by"))


def propose(message, group=None, by=None, include=None, after=False):
    """Store a proposal; when the owner sees it now, queue the Builder and raise the item for the owner; with after,
    behind the proposals that wait, and those two come when it comes up. Returns (proposal, changes), or (None, the refusal in words)."""
    # The Builder reads raw source bytes. Git object IDs may cover a filtered version instead.
    hashes = {}
    ch = changes(builder_hashes=hashes)
    known = {f["path"] for f in ch["files"]}
    include = [x for i in include or [] for x in ([i] if any(k == i or k.startswith(i.rstrip("/") + "/") for k in known) or os.path.lexists(os.path.join(ROOT, i)) else i.splitlines()) if x.strip()]   # a name (or folder) git knows or that exists is one path, newline or not (a deleted file too); else one quoted "$(cat list)" is many paths
    bad = next((x for x in include if not commit_queue.norm(x)), None)
    if bad is not None:
        return None, f"the Lab does not take {bad!r} as a name: name a file or folder from the top of the repository, as git status shows it (like src/model.py or src/), with no leading / and no .. that leaves it; nothing was proposed"
    include = [commit_queue.norm(x) for x in include]   # one spelling for each file, so that a series can tell two names of one file
    why = after and commit_queue.put(load(), dict(include=include or None), True)   # refused before anything is stored
    if why:
        return None, why
    files = builder_files(ch, include)
    now = time.time()
    p = commit_queue.fit(dict(t=now, message=message, group=group or None, by=by or "worker", include=include or None, head=ch["head"], builder_files=files, builder_run=None,
             builder_hashes={name: hashes[name] for name in files if name in hashes},
             sent_by=os.environ.get("LAB_SENT_BY") or None, turn=os.environ.get("LAB_TURN") or None))   # as the page reads it: what is stored, shown and committed is one text
    if not p["message"].strip():
        return None, "the message is empty once its control characters are taken out; nothing was proposed"
    why = private_refusal(p["message"])
    if why:
        return None, why + "; nothing was proposed"

    def put(d):
        old = None if after else (commit_queue.read(d)["proposal"] or {}).get("builder_run")   # a plain proposal replaces this one, and takes over its run
        why = commit_queue.put(d, p, after)
        if not why:
            d["proposed_days"] = sorted(set(commit_queue.read(d)["proposed_days"] + [time.strftime("%Y-%m-%d", time.localtime(now))]))[-30:]
        return why, d.get("proposal") is p, old
    why, first, old = change(put)
    if why:
        return None, why
    if first:   # one that waits behind another is reviewed and raised when it comes up
        came_up(p, old)
    return p, ch


def clear(note="The proposal was withdrawn."):

    def drop(d):
        had = d.pop("proposal", None)
        gone = [had] + (d.pop("next", None) if isinstance(d.get("next"), list) else [])
        d["withdrawn"] = (commit_queue.read(d)["withdrawn"] + [dict(e, withdrawn=time.time(), note=note) for e in gone if isinstance(e, dict)])[-20:]
        return had, {e.get("builder_run") for e in gone if isinstance(e, dict) and isinstance(e.get("builder_run"), str)}
    had, runs = change(drop)
    if runs:   # no proposal is left to take them over
        withdraw_runs(runs, note)
    item_close(note)
    return had


# ------------------------------------------------------------------ the Builder's findings
def builder_load():
    try:
        d = json.load(open(BUILDER, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    d = {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}   # agents write this file
    for r in d.values():   # a finding is what add_finding writes: a dict whose title, place, size and text are words; any other is none, for every reader
        fs = r.get("findings")
        r["findings"] = [f for f in fs if isinstance(f, dict) and all(isinstance(f.get(k), str) for k in ("title", "where", "size", "what"))
                         and isinstance(f.get("fix"), (str, type(None)))] if isinstance(fs, list) else []
    return d


def builder_change(fn):
    import fcntl
    os.makedirs(STATE, exist_ok=True)
    with open(BUILDER + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        d = builder_load()
        r = fn(d)
        keep = sorted(d.items(), key=lambda kv: rules.num(kv[1].get("t")))[-40:]
        cast.write_atomic(BUILDER, json.dumps(dict(keep), indent=1, ensure_ascii=False) + "\n")
    return r


def findings_of(run_id):
    return (builder_load().get(run_id) or {}).get("findings") or []


def store_finding(rid, f):
    def put(d):
        r = d.setdefault(rid, dict(findings=[]))
        r["t"] = time.time()
        row = dict(f, n=len(r["findings"]) + 1, t=r["t"])
        r["findings"].append(row)
        return row
    return builder_change(put)


def add_finding(f):
    """Manual notes stay local. Only the running Lab can attribute a finding to a rule."""
    if os.environ.get("LAB_SENT_BY") == "rule":
        import runlog
        rid = os.environ.get("LAB_RULE_RUN")
        if not rid or not os.environ.get("LAB_CALLER"):
            sys.exit("A Builder finding needs a running Lab review.")
        return rid, runlog.send(builder_finding=f, rule_run=rid)["n"]
    rid = "hand-" + time.strftime("%Y-%m-%d")
    return rid, store_finding(rid, f)["n"]


# ------------------------------------------------------------------ the two buttons, run by the server
def stored(ch, paths):
    """{path: (mode, object), or None for a deletion}: each of paths as git stores the bytes read for ch's token, after its
    conversion for the path (the objects are written). In words instead when git could not store one."""
    filemode = ch["filemode"] != "false"
    want = {}
    for p in paths:
        b = ch["blobs"][p]
        if b is None or b[0] == "160000":
            want[p.rstrip("/")] = b and (b[0], b[1].decode())
            continue
        if ch["ids"].get(p) == "?":
            f = (out("check-attr", "filter", "--", p) or "").rpartition(": filter: ")[2]
            return f"git could not convert {p} with its filter {f or '(none)'} when the page was loaded, so the page cannot show what would be committed and nothing was committed. Fix the filter, or commit it in a terminal."
        code, o, e = git("hash-object", "-w", "--stdin", *(["--path", p] if b[0] != "120000" else []), input=b[1])
        if code != 0 or not o.strip():
            return "git could not store " + p + ", so nothing was committed: " + e.decode("utf-8", "replace").strip()[:500]
        if b[0] != "120000" and p not in ch["ids"] and len(b[1]) <= large_mb() * 1e6:   # a file the token covers by its object, without one: nothing to compare with
            return "The changes are not the same as when the page was loaded. Load the page again and look before committing."
        if ch["ids"].get(p, o.decode().strip()) != o.decode().strip():   # the file changed between its read and the token's look at it
            return "The changes are not the same as when the page was loaded. Load the page again and look before committing."
        mode = b[0]
        if mode in ("100644", "100755") and not filemode:   # as git add: the index keeps its mode, a new file is 100644
            mode = (ch["index"].get(p) or ("100644",))[0]
            mode = mode if mode in ("100644", "100755") else "100644"
        want[p] = (mode, o.decode().strip())
    return want


def do_commit(paths, message, staged_choice=None, token=None, proposal_t=None, expect=None):
    """Commit exactly these files with this message. Returns dict(ok, hash, summary, stat, files) or dict(error, [staged]);
    an error carries hash, short, summary and files too when the Lab's commit stands on the page's branch all the same.
    proposal_t: the time of the proposal the page showed; only that proposal is cleared. expect: for a later commit of a
    series (commit_queue.commit_all), dict(head, branch, blobs, want) in place of the token."""
    paths = [p for p in dict.fromkeys(paths or []) if isinstance(p, str) and p]
    message = (message or "").replace("\r\n", "\n")
    if not paths:
        return dict(error="Nothing is ticked, so nothing was committed.")
    if not message.strip():
        return dict(error="The message is empty, so nothing was committed.")
    why = private_refusal(message)
    if why:
        return dict(error=f"Nothing was committed: {why}.")
    ch = changes(set(paths))
    if ch["busy"]:
        return dict(error=f"Nothing was committed: {ch['busy']}. Finish or abort it in a terminal first.")
    if not ch["branch"]:
        return dict(error="Nothing was committed: the repository is not on a branch (a detached HEAD).")
    if expect is not None:   # only the bytes and modes the page's token covered, on the commit made just before
        if (ch["head"], ch["branch"]) != (expect["head"], expect["branch"]) or any(ch["blobs"].get(p, 0) != expect["blobs"].get(p, 1) for p in paths):
            return dict(error="The changes are not the same as when the page was loaded. Load the page again and look before committing.")
    elif token != ch["token"]:   # no token is no proof that the owner saw this page: refused too
        return dict(error="The changes are not the same as when the page was loaded. Load the page again and look before committing.")
    names = [f["path"] for f in ch["files"]]
    odd = [p for p in paths if p not in names]
    if odd:
        return dict(error="These are not among the changed files, so nothing was committed: " + ", ".join(odd[:10]))
    twice = [p for p in paths if names.count(p) > 1]   # git rm --cached with the file left on disk: one name, two changes
    if twice:
        return dict(error="These are staged as deleted and are also on disk as new files, so one tick cannot say which is meant and nothing was committed: "
                    + ", ".join(twice[:10]) + ". Stage or unstage them in a terminal first.")
    if any(v[2] != "0" for v in ch["index"].values()):
        return dict(error="The index holds a conflict that is not resolved, so nothing was committed. Resolve it in a terminal first.")
    ours = set(paths)
    extra = [p for p in ch["staged"] if p not in ours]
    if extra and staged_choice not in ("include", "leave"):
        return dict(error="The index already holds staged changes that this page did not make. Choose whether to include them in this commit or leave them staged.", staged=extra)
    lost = [p for p in paths if p not in ch["blobs"]]
    if lost:
        return dict(error="These could not be read as the page showed them (unreadable, or behind a link), so nothing was committed: " + ", ".join(lost[:10]))
    gd = out("rev-parse", "--absolute-git-dir")
    if not gd:
        return dict(error="git could not find the repository, so nothing was committed.")
    env = dict(GIT_LITERAL_PATHSPECS="1")
    idx = os.path.join(ROOT, out("rev-parse", "--git-path", "index") or ".git/index")
    if os.path.exists(idx + ".lock"):   # the owner's index could not follow the commit afterwards
        return dict(error="The index is locked by another git (" + idx + ".lock), so nothing was committed.")
    # What goes in: each ticked path as the bytes hashed for the token, and, when chosen, each staged entry as the token saw it.
    want = stored(ch, paths)
    if isinstance(want, str):
        return dict(error=want)
    if any(p in ch["big"] for p in paths) and big_conversion(ch["big"]) != ch["how"]:   # a large file was stored by what decides its conversion: it must still be what the token saw
        return dict(error="The changes are not the same as when the page was loaded. Load the page again and look before committing.")
    if expect is not None and any(expect["want"].get(p, 0) != v for p, v in want.items()):   # git's conversion for a path changed since
        return dict(error="The changes are not the same as when the page was loaded. Load the page again and look before committing.")
    if staged_choice == "include":
        for p in extra:
            want[p] = ch["index"][p][:2] if p in ch["index"] else None
    zero = "0" * len(ch["head"] or "0" * 40)
    line = {p: f"{v[0] if v else '0'} {v[1] if v else zero}\t".encode() + p.encode("utf-8", "surrogateescape") + b"\0" for p, v in want.items()}
    order = sorted(want, key=lambda p: want[p] is not None)   # deletions first
    # The commit is built in an index of this call only, from HEAD; git commit makes it from there, hooks, identity and
    # signing as in a terminal. The owner's index is not touched until a commit stands.
    tmpd = tempfile.mkdtemp(prefix="lab-commit-", dir=gd)
    ienv = dict(env, GIT_INDEX_FILE=os.path.join(tmpd, "index"))
    try:
        for args, data in ((("read-tree", "HEAD" if ch["head"] else "--empty"), None), (("update-index", "-z", "--index-info"), b"".join(line[p] for p in order))):
            code, o, e = git(*args, input=data, env=ienv)
            if code != 0:
                return dict(error="git could not build the commit, so nothing was committed: " + e.decode("utf-8", "replace").strip()[:500])
        tree = out("write-tree", env=ienv)
        base = ch["head"] or out("mktree", input=b"")
        code, d, e = git("diff-tree", "-r", "-z", "--no-renames", base or "", tree or "")
        code2, mine, e2 = git("ls-files", "-s", "-z", env=ienv)
        if not tree or not base or code != 0 or code2 != 0:
            return dict(error="git could not build the commit, so nothing was committed: " + (e or e2).decode("utf-8", "replace").strip()[:500])
        got = {}
        parts = d.split(b"\0")
        for meta, p in zip(parts[0::2], parts[1::2]):
            m = meta.decode().split()
            got[p.decode("utf-8", "surrogateescape")] = None if not m[1].strip("0") else (m[1], m[3])
        # every path that differs from HEAD is one that was chosen, and every chosen one is as the page showed it: a file and
        # a folder of one name would otherwise take other entries with them
        mine = index_of(mine)
        off = sorted({p for p in got if want.get(p, "") != got[p]} | {p for p in want if (mine[p][:2] if p in mine else None) != want[p]})
        if off:
            return dict(error="Nothing was committed: the commit would also change what is not ticked, or not as the page showed it (a file and a folder of the same name?): "
                        + ", ".join(off[:10]) + ". Sort it out in a terminal first.")
        if not got:
            return dict(error="git commit failed, so nothing was committed: nothing to commit.")
        msgf = os.path.join(tmpd, "message")
        with open(msgf, "w", encoding="utf-8") as fh:
            fh.write(message.strip("\n") + "\n")
        # Hooks may switch HEAD, commit on their own or fail after committing, and another program may commit meanwhile: what
        # counts is the page's branch by its full name, and only a commit this call provably made is ever taken back.
        ref, b = out("symbolic-ref", "-q", "HEAD"), ch["branch"]
        if ref != "refs/heads/" + b or out("rev-parse", "-q", "--verify", ref) != ch["head"]:
            return dict(error="The changes are not the same as when the page was loaded. Load the page again and look before committing.")
        # Ours is the commit git names on its own standard output, where no hook writes (git sends a hook's output to standard
        # error); a hook that amends or replaces it cannot make git name another. Nothing else is proof (an entry in the
        # reflog may be a hook's own commit), and without proof nothing is taken back.
        code, o, e = git("commit", "--cleanup=whitespace", "-F", msgf, env=ienv, timeout=300)
        now = out("symbolic-ref", "-q", "HEAD")
        switched = "" if now == ref else \
            f" A hook also switched the branch from {b} to {now.removeprefix('refs/heads/') if now else 'a detached HEAD'}, which is left as the hook left it."
        named = re.match(rb"\[[^\n]*? ([0-9a-f]{4,64})\] ", o)   # [branch (root-commit) id] subject; a branch name has no space
        new = out("rev-parse", "-q", "--verify", named.group(1).decode() + "^{commit}") if named else None
        cs = (out("rev-list", "--first-parent", "--reverse", ref, *(["^" + ch["head"]] if ch["head"] else [])) or "").split()   # on the branch above the page's head, oldest first

        def listed(cs):
            return ", ".join(f"{c[:7]} ({out('log', '-1', '--format=%s', c)})" for c in cs[:10]) + (", ..." if len(cs) > 10 else "")
        if new and new not in cs:   # a hook switched the branch before git committed, or replaced ours: it is named, and no branch is moved
            on = [r.removeprefix("refs/heads/") for r in (out("for-each-ref", "--contains", new, "--format=%(refname)", "refs/heads/") or "").split()]
            good = out("rev-parse", new + "^{tree}") == tree
            return dict(error=(f"The commit {new[:7]} was made on {', '.join(on)}, not on {b}, and is left there. " if on else
                               f"The commit {new[:7]} was made, but no branch holds it now (a hook replaced or moved it); git show {new[:7]} shows it. ")
                        + ("It holds what the page showed." if good else "A hook changed what it holds, so it is not what the page showed.")
                        + (f" The branch {b} now holds commits the Lab did not make, left as they are: {listed(cs)}." if cs else "") + " Nothing was set back, and your index was not changed; look at it with git status.")
        if not new:
            moved = f" The branch {b} now holds these commits above {ch['head'][:7] if ch['head'] else 'no commit'}, left as they are: {listed(cs)}." if cs else ""
            if code not in (0, 124):   # a hook said no, signing failed, the branch moved under git
                return dict(error="git commit failed, so nothing was committed: " + (e.strip() or o).decode("utf-8", "replace").strip()[-800:] + moved + switched)
            return dict(error=(f"git commit ran into its time limit, so the Lab cannot tell whether it made a commit; nothing was set back and your index was not changed." if code == 124 else
                               "git commit ended, but did not name the commit it made, so the Lab cannot tell which one is its own and nothing was set back.") + f"{moved} "
                        f"Look at it in a terminal (git log {b})." + switched)
        below, top = cs[:cs.index(new)], cs[cs.index(new) + 1:]   # another program's commits under ours, a hook's or another's above it: never moved
        # The commit stands only with the tree taken before the hooks.
        if out("rev-parse", new + "^{tree}") != tree:
            if top or below:
                return dict(error=f"The commit {new[:7]} on {b} does not hold what the page showed (a hook changed it), and the branch has commits the Lab did not make "
                            f"{'above it' if top else 'under it'}: {listed(top or below)}. Nothing was set back; look at them in a terminal (git log {b})." + switched)
            back = git("update-ref", "-m", "commit page: taken back", ref, ch["head"], new) if ch["head"] else git("update-ref", "-d", ref, new)
            if back[0] != 0:
                cur = out("rev-parse", "-q", "--verify", ref)
                return dict(error=f"A hook changed what was committed, and the branch {b} could not be set back to {ch['head'][:7] if ch['head'] else 'no commit'} "
                            f"({back[2].decode('utf-8', 'replace').strip()[:300]}): it now points at {cur[:7] if cur else 'nothing'}. Nothing more was changed; "
                            f"look at it in a terminal (git log {b})." + switched)
            mine = index_of(git("ls-files", "-s", "-z")[1]) == ch["index"]
            return dict(error=f"Nothing was committed: a hook changed what was committed (it rewrote or staged a file), so the branch {b} "
                        f"was set back to where it was ({ch['head'][:7] if ch['head'] else 'no commit yet'})." + switched
                        + (" Your index is as it was." if mine else " A hook also changed your index: look at it with git status."))
        # The owner's index follows the commit for the committed paths, under git's own lock, and only where its entry is
        # still what the page saw: what another program staged meanwhile, and every other path, stays as it is.
        left, newer = list(want), False
        try:   # after a hook switched the branch the owner's index belongs to the other one: it is not touched
            fd = None if switched else os.open(idx + ".lock", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except OSError:
            fd = None
        if fd is not None:
            work, held = dict(env, GIT_INDEX_FILE=os.path.join(tmpd, "owner")), True
            try:
                if os.path.exists(idx):
                    shutil.copyfile(idx, work["GIT_INDEX_FILE"])
                was = index_of(git("ls-files", "-s", "-z", env=work)[1])
                ok = [p for p in order if was.get(p) == ch["index"].get(p)]
                code = git("update-index", "-z", "--index-info", input=b"".join(line[p] for p in ok), env=work)[0] if ok else 0
                now = index_of(git("ls-files", "-s", "-z", env=work)[1])
                if code == 0 and {k: v for k, v in was.items() if k not in ok} == {k: v for k, v in now.items() if k not in ok}:
                    with open(work["GIT_INDEX_FILE"], "rb") as src, os.fdopen(fd, "wb") as dst:
                        fd = None
                        shutil.copyfileobj(src, dst)
                    os.replace(idx + ".lock", idx)
                    held, left, newer = False, [p for p in want if p not in ok], True
            except OSError:
                pass
            finally:
                if fd is not None:
                    os.close(fd)
                if held:   # the lock is ours until it became the index
                    os.remove(idx + ".lock")
    finally:
        shutil.rmtree(tmpd, True)
    summary = out("log", "-1", "--format=%s", new)
    stat = out("show", "--stat", "--format=", new) or ""
    in_commit = nul(git("diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "--root", new)[1])
    final = out("log", "-1", "--format=%B", new)   # a hook's sign-off or git's cleanup may change it: the commit stays, the page shows it
    final = final if final is not None and final != message.strip() else None
    became = f" A hook or git's own cleanup changed the message; the commit holds it as: {final}" if final is not None else ""
    if below:   # said with every outcome below: the branch is not where the page's commit alone would put it
        became += (f" Another program committed on {b} just before it, so it stands above {listed(below)}; it holds the ticked files as the page showed them,"
                   f" which may undo what those commits changed: look at git show {new[:7]}.")
    if top:
        became += f" The branch {b} also has commits above it that the Lab did not make, left as they are: {listed(top)}."

    def record(d):   # a proposal made while the commit ran was not reviewed: it stays
        cur = commit_queue.read(d)["proposal"]
        had = d.pop("proposal", None) if cur and str(cur["t"]) == str(proposal_t) else None
        d["last_commit"] = dict(hash=new, t=time.time(), summary=summary, files=len(in_commit), branch=ch["branch"], proposal_t=(had or {}).get("t"))
        d["commits"] = (commit_queue.read(d)["commits"] + [d["last_commit"]])[-50:]
        return had, had and commit_queue.advance(d, new)
    kept = ""
    try:
        commit_queue.after(new, *change(record))   # the item follows the state once it is written, not under its lock
    except Exception as e:  # noqa: BLE001   the commit stands: it is said beside it, never instead of it
        kept = f" The commit stands, but the Lab could not note it in its state ({e!r}), so the next proposal may not have come up."
        became += kept
    made = dict(hash=new, short=new[:7], summary=summary, files=in_commit)   # it stands, whatever is said below
    if switched:
        return dict(made, error=f"The commit {new[:7]} was made on {b}." + switched + " Your index was not changed; look at it with git status." + became)
    if left and newer:   # a reset would throw away what was staged meanwhile
        return dict(made, error=f"The commit {new[:7]} was made on {b}, but your index could not follow it for " + ", ".join(left[:10]) + ", because a newer version of "
                    + ("them was" if len(left) > 1 else "it was") + " staged meanwhile. The commit holds the version the page showed; "
                    + " ".join(f"git diff --cached -- {shlex.quote(p)}" for p in left[:10]) + " shows the difference." + became)
    if left:
        return dict(made, error=f"The commit {new[:7]} was made on {ch['branch']}, but your index could not follow it for " + ", ".join(left[:10])
                    + " (another git held the index), so it still shows them as changed. To bring the index up to date, run in a terminal: "
                    + f"git reset -q {new[:7]} -- " + " ".join(shlex.quote(p) for p in left) + became)
    if top or below:
        return dict(made, error=f"The commit {new[:7]} was made on {b}." + became)
    return dict(made, ok=True, stat=stat, message=final, note=kept.strip() or None)


def unanswered(code, err):
    """In words, that git gave no answer; at the time limit (124) it said nothing of its own."""
    why = err.decode("utf-8", "replace").strip().split("\n")[0] if code != 124 else ""
    return "git did not answer" + (f": {why}" if why else "")


def push_state(end=None):
    """dict(branch, remote, merge, upstream, ahead, error, failed) for the Push button. failed: git did not answer, which says
    nothing of the branch or its upstream. end: the time.monotonic() by which all of it is asked (launch_check)."""
    left = lambda: 60 if end is None else max(0, end - time.monotonic())  # noqa: E731

    def ask(none, *a):   # none: the exit code by which git says that there is none
        code, o, err = git(*a, timeout=left())
        if code not in (0, none) or code == 1 and err:   # 1 with words: git itself could not be started
            raise OSError(unanswered(code, err))
        return o.decode("utf-8", "replace").strip() if code == 0 else None
    b = None
    try:
        b = ask(1, "symbolic-ref", "-q", "HEAD")
        b = b and b.removeprefix("refs/heads/")   # never --short, as in changes()
        if not b:
            return dict(branch=None, error="The repository is not on a branch, so there is nothing to push.")
        remote, merge = ask(1, "config", "--get", f"branch.{b}.remote"), ask(1, "config", "--get", f"branch.{b}.merge")
        up = ask(128, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    except OSError as e:
        return dict(branch=b, failed=str(e), error=f"The Lab could not read the branch and its upstream ({e}), so nothing is pushed from here.")
    if not remote or not merge or not up:
        return dict(branch=b, error=f"The branch {b} has no upstream, so nothing is pushed from here. Set one in a terminal (git push -u <remote> {b}) if it should have one.")
    ahead = out("rev-list", "--count", "@{u}..HEAD", timeout=left())
    return dict(branch=b, remote=remote, merge=merge, upstream=up, ahead=int(ahead) if ahead and ahead.isdigit() else None, error=None)


def launch_check(text, remote):
    """What git says before a launch, for the approval box: dict(files, others, proposal, ahead, upstream, detached, local_upstream, error).
    files are the changed paths that text (the Setup, the start command, the script) or any waiting proposal names, at
    most 20: first a path text names itself, then one that ends a longer path in text, then the proposal's, then a file that only has the name of one in text; others
    counts the rest; ahead, upstream and detached (HEAD is on no branch) only for a run on another machine, as of the last
    fetch. The page waits at most 10 seconds for all of it."""
    end = time.monotonic() + 10
    queue = commit_queue.read(load())
    pending = [queue["proposal"], *queue["next"]] if queue["proposal"] else []
    r = dict(files=[], others=0, proposal=bool(pending), ahead=None, upstream=None, detached=False, local_upstream=False, error=None)
    code, raw, err = git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", timeout=max(0, end - time.monotonic()))
    if code != 0:
        return dict(r, error=unanswered(code, err))
    paths = [e[3:] for e in raw.decode("utf-8", "replace").split("\0") if e]   # to be shown, so never surrogateescape
    fold = commit_queue.folds(ROOT)
    text = text.casefold() if fold else text
    # Keep literal argv paths too. Setup prose can have unmatched quotes.
    for line in text.splitlines():
        if any(c in line for c in ("\\", "'", '"')):
            try:
                text += "\n" + "\n".join(shlex.split(line))
            except ValueError:
                pass
    roots = "|".join(re.escape(x.casefold() if fold else x) for x in {ROOT, os.path.realpath(ROOT)})
    whole = re.sub(rf"(?<![\w./-])(?:{roots})/", "", re.sub(r"[\w./-]+", lambda m: os.path.normpath(m.group()), text))   # each path as git writes it: from the top of the project, without ./
    bases = {os.path.basename(x.rstrip("./")) for x in re.findall(r"[\w./-]+", text)}

    def rank(x):
        y = (x.casefold() if fold else x).rstrip("/")
        end = re.escape(y) + r"(?![\w/-]|\.\w)"
        if y in whole and re.search(r"(?<![\w./-])" + end, whole):
            return 0
        if "/" in y and y in whole and re.search(r"(?<=/)" + end, whole):   # as the project lies on another machine, or in a folder the command goes to
            return 1
        if any(commit_queue.under(x, i, fold) for p in pending for i in p["include"] or []):
            return 2
        return 3 if os.path.basename(y) in bases or (y in text and re.search(r"(?<![\w.-])" + end, text)) else 4
    named = sorted((x for x in paths if rank(x) < 4), key=rank)
    r.update(files=named[:20], others=len(paths) - len(named[:20]))
    if remote:
        ps = push_state(end)
        if ps.get("remote") == ".":
            return dict(r, local_upstream=True)
        r.update(ahead=ps.get("ahead"), upstream=ps.get("upstream"), detached=not ps["branch"] and not ps.get("failed"), error=ps.get("failed"))
        if r["upstream"] and r["ahead"] is None:
            r["error"] = "git did not count the commits that are not pushed"
    return r


def do_push(head, ps):
    """Push the commit head (the one the page showed, never what the branch points at by then) to the upstream in ps, the push
    state the token was checked against: read again here, a branch or upstream changed in between would change where it goes."""
    if ps.get("error"):
        return dict(error=ps["error"])
    if not head:   # an empty source would delete the branch on the remote
        return dict(error="There is no commit to push.")
    if ps["remote"] == ".":
        return dict(error=f"The upstream of {ps['branch']} is a branch of this repository ({ps['upstream']}), not a remote, so nothing was pushed.")
    code, o, e = git("push", "--porcelain", ps["remote"], f"{head}:{ps['merge']}", timeout=180)
    text = (o + b"\n" + e).decode("utf-8", "replace").strip()
    if code != 0:
        return dict(error="git push failed: " + text[-800:])
    change(lambda d: d.update(last_push=dict(t=time.time(), branch=ps["branch"], upstream=ps["upstream"], commits=ps["ahead"], head=head)))
    return dict(ok=True, text=text[-1500:], upstream=ps["upstream"], commits=ps["ahead"])


# ------------------------------------------------------------------ the evening look of the Builder
def changed_today(ch=None):
    """The code files changed today: in commits since midnight, and uncommitted code files written today."""
    day0 = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    _, log, _ = git("log", "--since=" + time.strftime("%Y-%m-%d 00:00:00"), "--name-only", "--format=", "-z")
    fs = {p for p in nul(log) if kind_of(p) == "code" and os.path.isfile(os.path.join(ROOT, p))}
    for f in (changes() if ch is None else ch)["files"]:
        try:
            if f["kind"] == "code" and f["status"] != "deleted" and os.path.getmtime(os.path.join(ROOT, f["path"])) >= day0:
                fs.add(f["path"])
        except OSError:
            pass
    return sorted(fs)


def daily_evidence(ch, files):
    """Daily code includes clean files in today's commits, absent from the status listing."""
    from pathlib import Path
    import agy
    if not files or len(files) > 128 or ch["busy"] or any(
            f["marks"] or not f["text"] for f in ch["files"] if f["path"] in files):
        return None
    # Check even tracked paths and ignored replacements of files deleted today.
    code, _, _ = git("check-ignore", "--no-index", "--stdin", "-z", input=os.fsencode("\0".join(files) + "\0"))
    if code != 1:
        return None
    remaining = agy.MAX_BUNDLE
    maximum = min(TEXT_MAX, large_mb() * 1e6)
    hashes = {}
    for name in files:
        limit = int(min(remaining, maximum))
        data = agy.project_bytes(Path(name), limit)
        if data is None or len(data) > limit or b"\0" in data:
            return None
        hashes[name] = hashlib.sha256(data).hexdigest()
        remaining -= len(data)
    return dict(head=ch["head"], builder_files=files, builder_hashes=hashes)


def evening():
    """lab.json "builder_evening" as (hour, minute), 18:00 when it is not set."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(config().get("builder_evening") or "18:00"))
    return (int(m.group(1)), int(m.group(2))) if m else (18, 0)


def daily_tick():
    """Once a day, from the evening hour on, while the server runs: the Builder on the code changed today, when no
    commit was proposed today. Returns what was decided, in words, or None when it is not time."""
    now = time.localtime()
    h, m = evening()
    today = time.strftime("%Y-%m-%d", now)
    d = commit_queue.read(load())
    if (now.tm_hour, now.tm_min) < (h, m) or d["daily"].get("day") == today:
        return None
    evidence = None
    if today in d["proposed_days"]:
        why, run = "a commit was proposed today, so the Builder ran then", None
    else:
        import engines
        c = cast.registry().get("maintainability") or {}
        if "gemini" in (c.get("family"), c.get("fallback")) and "gemini" in engines.families(c):
            ch = changes()
            files = changed_today(ch)
            evidence = daily_evidence(ch, files)
        else:
            files = changed_today()
        run = queue_builder(RULE_DAILY, files) if files else None
        why = f"queued on {len(files)} code file{'s' if len(files) != 1 else ''} changed today" if run else "no code was changed today"
    daily = dict(day=today, t=time.time(), note=why, run=(run or {}).get("id"))
    if run and evidence:
        daily.update(evidence)
    change(lambda d: d.update(daily=daily))
    return why


# ------------------------------------------------------------------ the command line
def human(n):
    return f"{n} B" if n < 1000 else f"{n / 1e3:.0f} KB" if n < 1e6 else f"{n / 1e6:.1f} MB"


def print_status(ch, include=None):
    print(f"Repository {ch['repo']}, branch {ch['branch'] or '(not on a branch)'} at {ch['short'] or '(no commit yet)'}.")
    if ch["busy"]:
        print(f"NOTE: {ch['busy']}; the commit page refuses to commit until it is finished.")
    if ch["staged"]:
        print(f"Already staged (not by the page): {len(ch['staged'])} file(s): " + ", ".join(ch["staged"][:8]))
    if not ch["files"]:
        print("Nothing is changed.")
        return
    apply_include(ch, include)
    fold = {f["path"]: f for f in ch["folders"]}
    for g in ch["groups"]:
        print(f"\n{g['label']}, {g['area']}:")
        for f in g["files"]:
            print(f"  [{'x' if f['tick'] else ' '}] {f['status']:<10} {human(f['size']):>8}  {f['path']}" + ("   ! " + "; ".join(f["marks"]) if f["marks"] else ""))
        for p in g["folders"]:
            fo = fold[p]
            kids = [f for f in ch["files"] if f["folder"] == p]
            print(f"  [{'x' if all(f['tick'] for f in kids) else '-' if any(f['tick'] for f in kids) else ' '}] new folder {human(fo['bytes']):>8}  {p}/   ! added for the first time: {fo['n']} files")
            for f in kids:
                print(f"      [{'x' if f['tick'] else ' '}] {human(f['size']):>8}  {f['path']}" + ("   ! " + "; ".join(f["marks"]) if f["marks"] else ""))
    print("\n[x] ticked when the page opens; [ ] unticked; [-] partly ticked; ! marked in amber on the page.")


def main():
    ap = argparse.ArgumentParser(description="Prepare a commit for the owner, who commits on the Lab's commit page. See the top of this file.")
    ap.add_argument("verb", choices=["propose", "status", "clear", "finding", "findings"])
    ap.add_argument("title", nargs="?", help="finding: its title")
    ap.add_argument("--message-file", help="propose: a file with the proposed commit message (a short subject line, an empty line, then what and why)")
    ap.add_argument("--group", help="propose: how the files were grouped, in a sentence or two, for the owner")
    ap.add_argument("--include", nargs="+", metavar="PATH", help="propose: the files or folders this commit is about; only these are ticked when the page opens")
    ap.add_argument("--after", action="store_true", help="propose: wait behind the proposal that waits, as the next commit of a series; every proposal of it names its files with --include")
    ap.add_argument("--by", default="worker", help="propose: who prepared it (a cast id; the Hand is worker)")
    ap.add_argument("--where", help="finding: file and line")
    ap.add_argument("--size", choices=list(SIZES), help="finding: hour (under an hour), halfday (half a day) or large")
    ap.add_argument("--results", choices=["yes", "no"], help="finding: could fixing it change results")
    ap.add_argument("--what", help="finding: what is there and why it matters")
    ap.add_argument("--fix", help="finding: the suggested change")
    ap.add_argument("--copies", action="store_true", help="finding: it is about copies of the same code")
    a = ap.parse_args()
    if a.verb == "propose":
        if not a.message_file:
            ap.error("give the message with --message-file <file>")
        try:
            msg = open(a.message_file, encoding="utf-8").read()
        except OSError as e:
            sys.exit(f"The message file could not be read: {e}")
        msg, dropped = without_trailers(msg)
        if not msg.strip():
            sys.exit("The message file is empty; nothing was proposed.")
        p, ch = propose(msg, a.group, a.by, a.include, a.after)
        if p is None:
            sys.exit(f"Refused: {ch}.")
        now = (commit_queue.read(load())["proposal"] or {}).get("t") == p["t"]
        print(f"Proposal stored: “{commit_queue.subject(p['message'])}”. " + (f"The owner sees “{ITEM}” under “needs you” and commits on the page /commit; " if now else
              "It waits behind the proposals before it: the owner is shown it on the page /commit when its turn comes, after the commit before it; ")
              + "nothing was committed. Do not wait for it.")
        if dropped:
            print("Left out of the message, because a commit here carries no co-author line or other trailer: " + "; ".join(dropped))
        print("No code file is in the proposal, so the Builder will not be called." if not p["builder_files"] else
              f"The Builder reads its {len(p['builder_files'])} code file(s) when its turn comes; his findings will stand beside the list." if not now else
              f"The Builder was queued on {len(p['builder_files'])} code file(s); his findings will stand beside the list." if p["builder_run"] else "The Builder could not be queued.")
        if not rules.server_alive():
            print(f"Note: the Lab's server does not seem to be running; the Builder starts when it is ({LABREL}/lab serve).")
        print()
        print_status(ch, p["include"])
        return
    if a.verb == "status":
        r = commit_queue.read(load())
        p = r["proposal"]
        print_status(changes(), (p or {}).get("include"))
        print("\nA proposal waits: “" + commit_queue.subject(p["message"]) + "”" if p else "\nNo proposal waits.")
        for i, e in enumerate(r["next"] if p else [], 2):
            print(f"  {i}. after it: “{commit_queue.subject(e['message'])}”")
        if r["unread"]:
            print(f"{r['unread']} entr{'ies' if r['unread'] != 1 else 'y'} of the waiting list cannot be read, so the page leaves {'them' if r['unread'] != 1 else 'it'} out.")
        if r["over"]:
            print(commit_queue.over_text(r["over"]))
        return
    if a.verb == "clear":
        had = clear()
        print("The proposal was withdrawn, with any that waited behind it." if had else "No proposal was waiting.")
        return
    if a.verb == "finding":
        miss = [o for o, v in (("title", a.title), ("--where", a.where), ("--size", a.size), ("--results", a.results), ("--what", a.what)) if not v]
        if miss:
            ap.error("a finding needs " + ", ".join(miss))
        rid, n = add_finding(dict(title=" ".join(a.title.split())[:200], where=a.where[:300], size=a.size, results=a.results == "yes", what=a.what[:2000],
                                  fix=(a.fix or "")[:2000] or None, copies=bool(a.copies)))
        print(f"Finding {n} recorded for the run {rid}.")
        return
    if a.verb == "findings":
        r = commit_queue.read(load())
        rid = (r["proposal"] or {}).get("builder_run") or r["daily"].get("run")
        fs = findings_of(rid) if rid else []
        if not fs:
            print("No findings recorded for the latest run of the Builder.")
        for f in fs:
            print(f"{f.get('n', '?')}. {f['title']} ({f['where']}): {SIZES.get(f['size'], f['size'])}; could change results: {'yes' if f.get('results') else 'no'}. {f['what']}")


if __name__ == "__main__":
    main()
