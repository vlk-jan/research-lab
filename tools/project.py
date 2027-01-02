"""The project a running Lab serves: where its Lab folder is, and what its lab.json says.

One instance of the app serves one research project. The Lab folder of that project is given in the environment
variable LAB_DIR (the `lab` command and the wrappers in <Lab folder>/tools set it). Everything that belongs to the
project is read from that folder; the app's own folder holds no project data.

    LAB       the Lab folder (absolute)
    ROOT      the top of the git repository that contains it (the working directory of `claude` and `codex`)
    LABREL    the Lab folder as written from ROOT, for example "lab"
    PAGES     LAB/pages          STATE    LAB/state (never in git)
    config()  lab.json, checked: project name, port, machines, private_words (words that may not leave the machine in a
              web search or a commit message; they say nothing of which provider is used), watch (files outside the Lab whose change starts a character by a rule), and for
              the commit page commit_large_file_mb (files above it are marked; 1), builder_evening (when the Builder looks
              at the code changed on a day without a proposal; "18:00") and report_dir (the folder of the report, from
              the top; by default docs/report, report or paper when one exists), papers_dir (the source folder for the
              Papers tab, "papers" by default), and colors (the color scheme of the app:
              "current" (Current neutral, the default), "slate" (Night slate), "oak" (Lamp and oak) or "desk" (Lit desk)), and
              chatelaine_morning and chatelaine_evening (when the Chatelaine looks at the open items and when the daily
              log is written; "07:00" and "19:00"), and screen_width (the width in pixels of the owner's screen, at which the
              Painter's pictures of pages are taken; 1500), and second_model (the model of the two calls that belong to no
              character, the reading check for flags and the second derivation of equations: {"family": "chatgpt" | "claude" | "metacentrum" | "gemini",
              "model": "...", "fallback": the other family when its own cannot be used}; without it, ChatGPT through Codex. tools/cast.py second_model() reads it), and run_limit (how many runs
              go at once: advisors, rule runs and jobs together; 4), run_limits (optional separate caps for hands, reviewers and advisors),
              archmage_bypass (his automatic turns are exempt by default), turn_stall_minutes and turn_limit_minutes (a turn of the Archmage's or an advisor's
              chat is ended when its provider has written nothing for so long, or when it has gone on for so long; off unless set), and private (true: only Claude is used, nothing goes to Codex; false), and skills
              (folders of the owner's own skills, which app/own_skills.py gives to the runs; a machine may have its own; {"path": folder, "read": the sum of its files} for one he has read). In watch, "who" names characters by id or by name
              ("scribe", "arithmancer", "duelist", "painter", "librarian"); tools/cast.py resolve() turns names into ids.
    writable(path)      True when the Lab may write path: not a link, and in the project or the Lab folder once its folder's links are followed, never in a .git, and a page only
                        in the pages folder (tools/cast.py write_atomic refuses the rest)
    inside(path, base)  True when path is base or lies under it, after links are followed (the tools' copy of app/server.py's)
"""
import errno
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading
import urllib.parse

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]*")   # a machine name, an ssh alias, a partition: never starts with a dash
KINDS = ("box", "slurm")
POLL_S = 90
CLAUDE_MODEL = "claude-opus-5-6"   # the Claude model of the Herald and of the second model when none is named
SCHEMES = {"current": "Current neutral", "slate": "Night slate", "oak": "Lamp and oak", "desk": "Lit desk"}   # app/assets/app.css holds their colors
KEYS = ("project", "port", "machines", "private_words", "watch", "commit_large_file_mb", "builder_evening", "report_dir", "papers_dir", "colors", "chatelaine_morning", "chatelaine_evening",
        "screen_width", "second_model", "run_limit", "run_limits", "archmage_bypass", "daily_budget", "turn_stall_minutes", "turn_limit_minutes", "offline_assets", "hand_worktrees", "private", "private_images", "lab_is_project", "papers", "skills", "outside_folders", "mcp_servers")   # every key of lab.json the Lab knows: check_config reads them, and the guard reads lab_is_project (app/guard.py)
MCP_PROFILES = ("archmage", "open", "steward", "reader", "librarian", "librarian-check",
                "arithmancer", "arithmancer-check", "duelist", "duelist-check")
MCP_NAME = re.compile(r"[a-z0-9_-]+")
MCP_TOOL = re.compile(r"[A-Za-z0-9_.:-]+")
MCP_CMD_BAD = set(";&|<>()$`\\{}\n\r\0")
FORBIDDEN_PAPERS_PARTS = frozenset({".ssh", ".gnupg", ".aws", ".kube", ".claude", ".codex", ".git"})
FORBIDDEN_PAPERS_ROOTS = frozenset({"/", "/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp",
                                    "/var", "/private", "/private/var", "/etc", "/usr", "/bin",
                                    "/sbin", "/dev", "/proc", "/sys", "/System", "/Library"})
IMAGES = "This project may hold private images (private_images in lab.json, or a lab.json that cannot be trusted): the Lab calls no model for it until OS-level separation exists."


def inside(path, base):
    """True when path is base or lies under it, after links are followed."""
    if "\0" in path:   # no file is named so, and realpath would raise
        return False
    path, base = os.path.realpath(path), os.path.realpath(base)
    return path == base or path.startswith(base + os.sep)


def papers_dir_ok(value):
    """True when value is a valid papers_dir: a relative folder inside the project, or an absolute / ~/ folder outside sensitive locations."""
    if not isinstance(value, str) or not value or len(value) > 1024 or "\0" in value or not value.isprintable():
        return False
    parts_raw = value.split("/")
    if ".." in parts_raw:
        return False
    if value == "~" or (value.startswith("~") and not value.startswith("~/")):
        return False
    if not value.startswith(("/", "~/")):
        return not any(part.casefold() in FORBIDDEN_PAPERS_PARTS for part in parts_raw if part)
    expanded = os.path.expanduser(value) if value.startswith("~/") else value
    if not os.path.isabs(expanded):
        return False
    home = os.path.normpath(os.path.expanduser("~"))
    real_home = os.path.realpath(home)
    for cand in (os.path.normpath(expanded), os.path.realpath(expanded)):
        if cand in FORBIDDEN_PAPERS_ROOTS or cand in (home, real_home):
            return False
        if any(part.casefold() in FORBIDDEN_PAPERS_PARTS for part in Path(cand).parts):
            return False
        if inside(ROOT, cand) or inside(LAB, cand) or inside(cand, LAB) or inside(APP, cand) or inside(cand, APP):
            return False
    return True


def writable(path):
    """True when the Lab may write path: not a link itself, no .. in it, and its folder, links followed, lies in the project or the Lab
    folder, not in a .git, and for a path under pages/ in the pages folder."""
    if "\0" in path or ".." in path.split(os.sep) or os.path.islink(path):   # the system follows a link before its .., the check would not
        return False
    real = os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(path))), os.path.basename(path))
    if ".git" in [p.casefold() for p in real.split(os.sep)]:   # its hooks and config would run as the owner; letter case as a Mac volume ignores it
        return False
    d = os.path.dirname(os.path.abspath(path))
    while True:   # a page stays in the pages folder, whatever link its folder is; the pages are found by identity, not spelling (letter case, a linked parent)
        try:
            pages = os.path.samefile(d, PAGES)
        except OSError:
            pages = os.path.realpath(d).casefold() == os.path.realpath(PAGES).casefold()
        if pages and not inside(real, PAGES):
            return False
        if pages or os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    return inside(real, ROOT) or inside(real, LAB)


def _lab():
    d = os.environ.get("LAB_DIR")
    if not d:
        sys.exit("No Lab folder is named. Run this through `lab` or through the tools of a project's Lab folder, or set LAB_DIR.")
    d = os.path.abspath(d)
    if not os.path.isdir(d):
        sys.exit(f"The Lab folder {d} does not exist. Create it with `lab init <project root>`.")
    return d


def _root(lab):
    try:
        r = subprocess.run(["git", "-C", lab, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=10,
                           env={k: v for k, v in os.environ.items() if k != "METACENTRUM_API_KEY"})   # the key is for Codex only
        if r.returncode == 0 and r.stdout.strip():
            return os.path.realpath(r.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        pass
    return os.path.dirname(os.path.realpath(lab))   # not in a git repository: the folder above the Lab folder


LAB = os.path.realpath(_lab())
ROOT = _root(LAB)
LABREL = os.path.relpath(LAB, ROOT).replace(os.sep, "/")
PAGES = os.path.join(LAB, "pages")
STATE = os.path.join(LAB, "state")
CONFIG = os.path.join(LAB, "lab.json")
OWN = (ROOT, LAB, APP)   # where the Lab reads its own text: the project, its Lab folder where that is elsewhere, the app (templates, assets, the tools copy)
_CACHE = dict(mtime=None, value=None)
PENDING = "settings.pending"
RECOVER = "A Settings save was interrupted. Check lab.json and cast.json against the recovery folder named in state/settings.pending before removing the marker."
SETTINGS_LOCK = threading.RLock()   # no server thread sees the intermediate step of a two-file save


def outside_folder(path):
    """Only a real owner folder. The Writer also opens each component without following links at use time."""
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 1024 or not path.isprintable():
        return False
    folder = Path(path)
    if str(folder) != path or folder.anchor != "/" or any(part.startswith(".") for part in folder.parts):
        return False
    home = Path.home().resolve()
    try:
        # Match aliases on volumes which fold case or Unicode, also for a parent of the project.
        if folder.resolve(strict=True) != folder:
            return False
        for other in (Path(ROOT), Path(LAB), Path(APP), home):
            if any(folder.samefile(p) for p in (other, *other.parents)):
                return False
            if other != home and any(other.samefile(p) for p in folder.parents):
                return False
        if any(part.casefold() in ("library", "keychains", "credentials", "secrets") for part in folder.parts):
            return False
        st = folder.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            return False
        for parent in folder.parents:
            st = parent.lstat()
            if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX:
                return False
    except (OSError, RuntimeError, ValueError):
        return False
    return True


def outside_lists(value, problems):
    """Reserve the write list until both the editing tools and the shell enforce it."""
    empty = dict(read=[], write=[])
    if not isinstance(value, dict) or set(value) - {"read", "write"} or value.get("write", []) != [] or not isinstance(value.get("read", []), list):
        problems.append("outside_folders must give a read list and an empty write list. No outside sources are available.")
        return empty
    for i, folder in enumerate(value.get("read", [])):
        if not outside_folder(folder):
            problems.append(f"outside_folders.read[{i}] {folder!r} must be a private absolute folder of this account outside the project, without links or hidden names. No outside sources are available.")
            return empty
    return dict(read=list(value.get("read", [])), write=[])


def mcp_servers_cfg(value, problems):
    """Validate optional external mcp_servers map; invalid entries are reported and dropped (never failing open)."""
    if not isinstance(value, dict):
        problems.append("mcp_servers must be an object mapping server names to configurations; none is used")
        return {}
    out = {}
    for name, spec in value.items():
        if not isinstance(name, str) or name == "lab" or "__" in name or not MCP_NAME.fullmatch(name):
            problems.append(f"mcp_servers.{name!r}: server name must match [a-z0-9_-]+ (no \"__\") and may not be reserved \"lab\"; ignored")
            continue
        if not isinstance(spec, dict):
            problems.append(f"mcp_servers.{name}: entry must be an object; ignored")
            continue
        extra = set(spec) - {"command", "url", "profiles", "tools"}
        if extra:
            problems.append(f"mcp_servers.{name}: unknown keys {', '.join(sorted(map(repr, extra)))}; ignored")
            continue
        has_cmd, has_url = "command" in spec, "url" in spec
        if has_cmd == has_url:
            problems.append(f"mcp_servers.{name}: must give either \"command\" or \"url\" (not both or neither); ignored")
            continue
        if has_cmd:
            cmd = spec["command"]
            if not isinstance(cmd, list) or not cmd or not all(
                isinstance(x, str) and x and not any(ord(c) < 32 or ord(c) == 127 or c in MCP_CMD_BAD for c in x)
                for x in cmd
            ):
                problems.append(f"mcp_servers.{name}: command must be a non-empty list of safe non-empty strings without shell metacharacters; ignored")
                continue
            exe = cmd[0]
            if not exe.startswith("/") or ".." in exe.split("/") or any(c.isspace() or c in "*?[]" for c in exe):
                problems.append(f"mcp_servers.{name}: command[0] must be a safe absolute executable path; ignored")
                continue
        else:
            url = spec["url"]
            parsed = urllib.parse.urlsplit(url) if isinstance(url, str) else None
            if (
                not isinstance(url, str)
                or not url.startswith("https://")
                or parsed.scheme != "https"
                or not parsed.hostname
                or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url)
            ):
                problems.append(f"mcp_servers.{name}: url must be an https:// URL; ignored")
                continue
        profs = spec.get("profiles")
        if not isinstance(profs, list) or not profs or not all(isinstance(p, str) and p in MCP_PROFILES for p in profs):
            problems.append(f"mcp_servers.{name}: profiles must be a non-empty list of known guard profiles; ignored")
            continue
        tools = spec.get("tools")
        if not isinstance(tools, list) or not tools or not all(isinstance(t, str) and t and "*" not in t and MCP_TOOL.fullmatch(t) for t in tools):
            problems.append(f"mcp_servers.{name}: tools must be a non-empty list of exact tool names (no wildcards *); ignored")
            continue
        entry = dict(profiles=list(dict.fromkeys(profs)), tools=list(dict.fromkeys(tools)))
        if has_cmd:
            entry["command"] = list(cmd)
        else:
            entry["url"] = url
        out[name] = entry
    return out


def check_config(raw):
    """(config, problems). The config always has every field; a machine with a problem is left out and named."""
    problems = []

    def skills(d, where=""):   # folders of the owner's: a path from the project would name what agents write
        v = d.get("skills", [])
        paths = [p["path"] if isinstance(p, dict) and set(p) == {"path", "read"} and isinstance(p["read"], str) and p["read"] else p for p in v] if isinstance(v, list) else [None]
        if all(isinstance(p, str) and p.startswith(("/", "~/")) and "\0" not in p for p in paths):
            return v
        problems.append(f"{where}skills must be a list of folders, each written from / or ~/, or as {{\"path\": folder, \"read\": the sum of its files that `lab check` prints}}; none is used")
        return []
    if not isinstance(raw, dict):
        return dict(project="", port=8000, machines=[], private_words=[], watch=[], commit_large_file_mb=1, builder_evening="18:00", report_dir=None, papers_dir="papers", colors="current",
                    chatelaine_morning="07:00", chatelaine_evening="19:00", screen_width=1500, second_model=dict(family="chatgpt", model=""), run_limit=4, run_limits={}, archmage_bypass=True, daily_budget=None, turn_stall_minutes=None, turn_limit_minutes=None, offline_assets=False, hand_worktrees=False, private=True, private_images=True, papers=None, skills=[], outside_folders=dict(read=[], write=[]), mcp_servers={}), ["lab.json must hold one object"]
    port = raw.get("port", 8000)
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        problems.append(f"port {port!r} is not a number from 1024 to 65535; 8000 is used"); port = 8000
    machines, seen = [], set()
    for m in raw.get("machines") or []:
        name = str(m.get("name", "")) if isinstance(m, dict) else ""
        if not isinstance(m, dict) or not NAME.fullmatch(name) or name in seen:
            problems.append(f"machine {name or m!r}: the name is missing, repeated or has characters other than letters, digits, . _ - @"); continue
        kind, aliases = m.get("kind"), m.get("ssh") or [name]
        if kind not in KINDS:
            problems.append(f"machine {name}: kind must be \"box\" or \"slurm\""); continue
        if not isinstance(aliases, list) or not aliases or not all(isinstance(a, str) and NAME.fullmatch(a) for a in aliases):
            problems.append(f"machine {name}: ssh must be a list of host aliases"); continue
        parts = m.get("partitions") or []
        if not isinstance(parts, list) or not all(isinstance(p, str) and NAME.fullmatch(p) for p in parts):
            problems.append(f"machine {name}: partitions must be a list of partition names"); continue
        probes = m.get("probe_partitions", [])
        if (not isinstance(probes, list) or (probes and kind != "slurm")
                or not all(isinstance(p, str) and NAME.fullmatch(p) for p in probes)):
            problems.append(f"machine {name}: probe_partitions must list partition names on a Slurm cluster; probes disabled")
            probes = []
        quota = m.get("home_quota")
        if quota is not None:
            q = dict(percent=90) | quota if isinstance(quota, dict) else {}
            if (kind != "slurm" or set(q) != {"command", "percent"} or not isinstance(q["command"], str) or not q["command"].strip() or not q["command"].isprintable()
                    or type(q["percent"]) is not int or not 1 <= q["percent"] <= 100):
                problems.append(f"machine {name}: home_quota must be {{\"command\": a command of one line, \"percent\": 1 to 100}} on a Slurm cluster; its home is not checked")
                q = None
            quota = q
        cap = m.get("gpu_cap")
        if cap is not None and (not isinstance(cap, int) or cap < 1):
            problems.append(f"machine {name}: gpu_cap must be a whole number above zero, or left out"); cap = None
        ign = m.get("ignore_gpus", [])   # cards of a box that the Lab leaves out, by nvidia-smi's number
        if not isinstance(ign, list) or not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 63 for x in ign):
            problems.append(f"machine {name}: ignore_gpus must be a list of GPU numbers from 0 to 63; none is left out"); ign = []
        pools = m.get("pools", {})
        if not isinstance(pools, dict) or not all(isinstance(k, str) and NAME.fullmatch(k) and isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9 ._()-]{1,24}", v) for k, v in pools.items()):
            problems.append(f"machine {name}: pools must map GRES models or partition names to short labels (letters, digits, spaces, . _ ( ) -)"); pools = {}
        seen.add(name)
        machines.append(dict(name=name, label=str(m.get("label") or name)[:24], kind=kind, ssh=aliases, partitions=parts,
                             probe_partitions=probes, home_quota=quota, gpu_cap=cap, ignore_gpus=ign, pools=pools, skills=skills(m, f"machine {name}: ")))
    words = raw.get("private_words", [])   # only a missing key means no words: false, null or "" may be a list gone wrong
    if not isinstance(words, list) or not all(isinstance(w, str) and w.strip() for w in words):
        problems.append("private_words must be a list of words; until it is, no web search and no commit message is let through"); words = []
    watch = []
    for w in raw.get("watch") or [] if isinstance(raw.get("watch") or [], list) else [None]:
        glob, who = (str(w.get("glob") or ""), w.get("who")) if isinstance(w, dict) else ("", None)
        who = [who] if isinstance(who, str) else who
        if not glob or os.path.isabs(glob) or ".." in glob.split("/") or not isinstance(who, list) or not who or not all(isinstance(x, str) and re.fullmatch(r"[a-z]+", x) for x in who):
            problems.append(f"watch entry {w!r}: it needs \"glob\" (a path or pattern from the top of the project) and \"who\" (a list of character ids)"); continue
        watch.append(dict(glob=glob, who=who, reason=" ".join(str(w.get("reason") or "").split())[:120]))
    big = raw.get("commit_large_file_mb", 1)
    if isinstance(big, bool) or not isinstance(big, (int, float)) or big <= 0:
        problems.append(f"commit_large_file_mb {big!r} is not a number above zero; 1 is used"); big = 1
    eve = raw.get("builder_evening", "18:00")
    if not isinstance(eve, str) or not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", eve):
        problems.append(f"builder_evening {eve!r} is not a time of day such as \"18:00\"; 18:00 is used"); eve = "18:00"
    hours = {}
    for k, default in (("chatelaine_morning", "07:00"), ("chatelaine_evening", "19:00")):
        v = raw.get(k, default)
        if not isinstance(v, str) or not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", v):
            problems.append(f"{k} {v!r} is not a time of day such as \"{default}\"; {default} is used"); v = default
        hours[k] = v
    rep = raw.get("report_dir")
    if rep is not None and (not isinstance(rep, str) or os.path.isabs(rep) or ".." in rep.split("/")):
        problems.append(f"report_dir {rep!r} must be a folder from the top of the project; it is not used"); rep = None
    papers_dir = raw.get("papers_dir", "papers")
    if not papers_dir_ok(papers_dir):
        problems.append(f"papers_dir {papers_dir!r} must be a safe folder inside the project or an outside absolute/~/ folder; papers is used"); papers_dir = "papers"
    colors = raw.get("colors", "current")
    by_name = {v.lower(): k for k, v in SCHEMES.items()}
    if isinstance(colors, str) and (colors.lower() in SCHEMES or colors.lower() in by_name):
        colors = colors.lower() if colors.lower() in SCHEMES else by_name[colors.lower()]
    else:
        problems.append(f"colors {colors!r} is not one of " + ", ".join(f'"{k}" ({v})' for k, v in SCHEMES.items()) + "; \"current\" is used"); colors = "current"
    width = raw.get("screen_width", 1500)
    if isinstance(width, bool) or not isinstance(width, int) or not 600 <= width <= 4000:
        problems.append(f"screen_width {width!r} is not a whole number of pixels from 600 to 4000; 1500 is used"); width = 1500
    second = raw.get("second_model", {"family": "chatgpt"})
    if not isinstance(second, dict) or second.get("family") not in ("chatgpt", "claude", "metacentrum", "gemini"):
        problems.append(f"second_model {second!r} must be an object with \"family\": \"chatgpt\", \"claude\", \"metacentrum\" or \"gemini\"; ChatGPT through Codex is used"); second = {"family": "chatgpt"}
    family, model = second["family"], second.get("model") or ""
    if not isinstance(model, str) or (family == "gemini" and len(model) > 60) or not re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._\[\]-]{0,79})?", model):
        problems.append(f"second_model: {model!r} is not the name of a model; the default model is used"); model = ""
    fallback = second.get("fallback")
    if fallback is not None and (fallback not in ("chatgpt", "claude", "metacentrum", "gemini") or fallback == family):
        problems.append(f"second_model: fallback {fallback!r} must be another family, \"chatgpt\", \"claude\", \"metacentrum\" or \"gemini\"; no fallback is used"); fallback = None
    second = dict(family=family, model=model or (CLAUDE_MODEL if family == "claude" else ""), **({"fallback": fallback} if fallback else {}))
    limit = raw.get("run_limit", 4)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 16:
        problems.append(f"run_limit {limit!r} is not a whole number from 1 to 16; 4 is used"); limit = 4
    limits = raw.get("run_limits", {})
    if not isinstance(limits, dict) or limits and (set(limits) != {"hands", "reviewers", "advisors"} or
                                                 any(type(v) is not int or not 1 <= v <= 16 for v in limits.values())):
        problems.append("run_limits must be empty or give hands, reviewers and advisors a whole number each from 1 to 16; the shared limit is used")
        limits = {}
    bypass = raw.get("archmage_bypass", True)
    if not isinstance(bypass, bool):
        problems.append("archmage_bypass must be true or false; true is used")
        bypass = True
    daily_budget = raw.get("daily_budget")
    if daily_budget is not None:
        if type(daily_budget) not in (int, float) or not 0 < daily_budget <= sys.float_info.max:
            problems.append(f"daily_budget {daily_budget!r} must be a positive number (USD) or null; unlimited is used")
            daily_budget = None
        else:
            daily_budget = float(daily_budget)
    turns = {k: raw.get(k) for k in ("turn_stall_minutes", "turn_limit_minutes")}
    for k, v in turns.items():
        if v is not None and (type(v) is not int or not 1 <= v <= 1440):
            problems.append(f"{k} {v!r} is not a whole number of minutes from 1 to 1440, or null; no such limit is used")
            turns[k] = None
    offline_assets = raw.get("offline_assets", False)
    if not isinstance(offline_assets, bool):
        problems.append("offline_assets must be true or false; false is used")
        offline_assets = False
    hand_worktrees = raw.get("hand_worktrees", False)
    if not isinstance(hand_worktrees, bool):
        problems.append("hand_worktrees must be true or false; false is used")
        hand_worktrees = False
    private = raw.get("private", False)
    if not isinstance(private, bool):   # a doubtful value keeps the project on Claude rather than sending it out
        problems.append(f"private {private!r} is not true or false; the project is taken as private"); private = True
    images = raw.get("private_images", False)
    if images is not False:   # true, or a doubtful value, keeps the Lab from starting
        problems.append(f"private_images is {json.dumps(images)}: the Lab refuses a project with private images until OS-level separation exists"); images = True
    reg = raw.get("papers")   # the registered papers: a backup copy of a folder is not one; with no list, every folder with a main.tex is a paper
    if reg is not None and (not isinstance(reg, list) or not all(isinstance(p, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", p) for p in reg)):
        problems.append(f"papers {reg!r} must be a list of paper names; every folder with a main.tex is shown"); reg = None
    for k in raw:
        if k not in KEYS:   # a misspelt private or private_images must not leave the project open
            near = re.search("private|image", k, re.I)
            problems.append(f"{k!r} is not a key the Lab knows" + ("; it may be meant as private or private_images, so the project is taken as both" if near else ""))
            if near:
                private = images = True
    return dict(project=str(raw.get("project") or "")[:80], port=port, machines=machines, private_words=[w.strip() for w in words if w.strip()], watch=watch,
                commit_large_file_mb=big, builder_evening=eve, report_dir=rep, papers_dir=papers_dir, colors=colors, screen_width=width, second_model=second, run_limit=limit, run_limits=dict(limits), archmage_bypass=bypass,
                daily_budget=daily_budget, offline_assets=offline_assets, hand_worktrees=hand_worktrees, private=private, private_images=images, papers=reg, skills=skills(raw), outside_folders=outside_lists(raw.get("outside_folders", {}), problems),
                mcp_servers=mcp_servers_cfg(raw.get("mcp_servers", {}), problems), **hours, **turns), problems


def _once(pairs):
    """An object of lab.json read with each key once: json keeps the last of a repeated key, which could undo "private_images": true."""
    if len({k for k, _ in pairs}) < len(pairs):
        raise ValueError("a key is written twice in one object")
    return dict(pairs)


def parse_config(data):
    """The same checks for the live settings and the owner's edited copy."""
    def invalid_number(token):
        raise ValueError(f"{token} is not a JSON number")

    raw = json.loads(data.decode("utf-8"), object_pairs_hook=_once, parse_constant=invalid_number)
    if not isinstance(raw, dict):
        raise ValueError("lab.json must hold one object")
    try:
        return check_config(raw)
    except (TypeError, OverflowError) as e:
        raise ValueError(f"invalid setting ({e})") from e


def image_refusal():
    error = config().get("config_error")
    return f"lab.json: {error}\n{IMAGES}" if error else IMAGES


def config():
    with SETTINGS_LOCK:
        if os.path.lexists(os.path.join(STATE, PENDING)):
            cfg, _ = check_config({})
            return dict(cfg, private=True, private_images=True, config_error=RECOVER, problems=[RECOVER])
        return _config()


def _config():
    """lab.json, read again when the file has changed. A missing, unreadable or broken file gives an empty project, taken as private."""
    try:
        st = os.stat(CONFIG); mt = (st.st_mtime_ns, st.st_ctime_ns, st.st_size)   # with the size: a rewrite within one tick of the clock is seen too
    except OSError:
        mt = 0
    if _CACHE["mtime"] != mt:
        try:
            fd = os.open(CONFIG, os.O_RDONLY | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as f:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise OSError(errno.EINVAL, "expected a regular file")
                value, problems = parse_config(f.read())
                if value["outside_folders"]["read"]:
                    st = os.fstat(fd)
                    if st.st_uid != os.getuid() or st.st_nlink != 1 or st.st_mode & 0o022 or not os.path.samestat(st, os.lstat(CONFIG)):
                        problems.append("outside_folders requires an owner-controlled lab.json without links or shared writes.")
                        value["outside_folders"] = dict(read=[], write=[])
        except (OSError, ValueError, RecursionError) as e:
            value, problems = check_config({})
            value["private"] = value["private_images"] = True   # an unreadable file may be a private project's: send nothing out
            problems = [f"lab.json is not valid JSON: {e}" if not isinstance(e, OSError) else f"lab.json cannot be read ({e.strerror}); the project is taken as private"]
            if not isinstance(e, OSError):
                problems[0] += ". Run lab repair <Lab folder> to edit a copy."
            value["config_error"] = problems[0]
        _CACHE.update(mtime=mt, value=dict(value, problems=problems))
    return _CACHE["value"]
