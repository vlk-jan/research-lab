"""Research Lab: the command line. Run it through the `lab` script beside this file.

    lab init <project root> [--dir lab] [--name "My project"] [--force]
                                   create the Lab folder of a project from template/, install the agent
                                   definitions and the skills, add the Lab's rules to CLAUDE.md, keep state/ out of git
    lab update <project root> [--dir lab] [--take <file> ...]
                                   refresh the agent definitions, the skills and the block in CLAUDE.md, and list the files
                                   of the template that changed since the project took them
    lab serve <Lab folder> [--port N] [--dev]    the web app, on this computer only (--dev: the app's files are read at each request)
    lab open <Lab folder>                the running server prints a fresh owner address in its own terminal
    lab pair <Lab folder> [--ttl N]      mint a one-time pairing code for the page /pair: the way to sign in to a Lab without a terminal (a service)
    lab devices <Lab folder> [revoke <id>]
                                         list the browsers that are signed in as the owner, or sign one out at once
    lab systemd <Lab folder> [--out FILE] [--name UNIT] [--port N]
                                         render a systemd --user .service unit for `lab serve`
    lab check <Lab folder>               render every page, report broken links and missing pictures
    lab repair <Lab folder>              edit a copy of lab.json in $EDITOR and check it before replacing the original
    lab verify [--check NAME | --clear NAME]
                                         list, make or take back your checks of a provider on this machine
    lab katex                            download the pinned KaTeX into the app, for offline assets
    lab doctor [<Lab folder>]            which optional tools are present, and whether each machine answers
    lab hub [project_dir ...] [--json] [--html <file>]
                                         read-only overview of multiple Research Lab projects
    lab import-page <src> <dest_rel> [--lab <Lab folder>] [--overwrite] [--strict-private]
                                         safely import a .md/.txt file into <Lab folder>/pages/<dest_rel>
    lab portraits <Lab folder> <folder of pictures> [--quality 80]
    lab portraits --app <folder of pictures>

Where a Lab folder is asked for, it may be left out when the environment variable LAB_DIR names it.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

APP = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(APP, "template")
START, END = "<!-- research-lab:start (written by `lab init` and `lab update`; edit outside these two lines) -->", "<!-- research-lab:end -->"
BLOCK = re.compile(r"<!-- research-lab:start.*?<!-- research-lab:end -->\n?", re.S)
SPECIAL = ("CLAUDE.block.md",)      # not copied into the Lab folder


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    if mode:
        os.chmod(path, mode)


def fill(text, labrel, name):
    return text.replace("{{LAB}}", labrel).replace("{{PROJECT}}", name)


def template_files(labrel, name, root, lab):
    """Every file the template gives a project: (kind, path as shown, absolute target, text, executable)."""
    out = []
    for d, _, files in os.walk(TEMPLATE):
        for f in sorted(files):
            src = os.path.join(d, f); rel = os.path.relpath(src, TEMPLATE).replace(os.sep, "/")
            if rel in SPECIAL or "__pycache__" in rel:
                continue
            value = json.dumps(name, ensure_ascii=False)[1:-1] if rel == "lab.json" else name
            text = fill(open(src, encoding="utf-8").read(), labrel, value)
            if rel.startswith(("agents/", "skills/")):    # a skill is installed, marked and refreshed as an agent definition is
                out.append(("agent", ".claude/" + rel, os.path.join(root, ".claude", rel), text, False))
            else:
                out.append(("lab", rel, os.path.join(lab, rel), text, os.access(src, os.X_OK)))
    return sorted(out, key=lambda t: (t[0], t[1]))


def manifest_path(lab):
    return os.path.join(lab, "template.json")


def manifest_load(lab):
    path = manifest_path(lab)
    if not os.path.exists(path):
        return {}
    try:
        files = json.load(open(path, encoding="utf-8"))["files"]
        if not isinstance(files, dict):
            raise TypeError('"files" is not an object')
    except (OSError, ValueError, KeyError, TypeError) as e:    # a quiet empty record would overwrite edited files and the record itself
        sys.exit(f"{path} cannot be read ({e!r}); fix it (it is kept in git), or delete it to start the record afresh.")
    return files


def manifest_save(lab, files):
    note = "Written by `lab init` and `lab update`: for each file taken from the template of the Research Lab, a mark of the template's text at that time. `lab update` uses it to tell a file you edited from a file that changed in the template. Keep it in git."
    write(manifest_path(lab) + ".tmp", json.dumps(dict(note=note, files=dict(sorted(files.items()))), indent=1) + "\n")
    os.replace(manifest_path(lab) + ".tmp", manifest_path(lab))    # a half-written record would stop every later update


def project_name(lab, fallback):
    try:
        return str(json.load(open(os.path.join(lab, "lab.json"), encoding="utf-8")).get("project") or fallback)
    except (OSError, ValueError):
        return fallback


def block_source(root, labrel):
    """The text of the CLAUDE block and where it came from, in words; a block that cannot be used ends the command."""
    own = os.path.join(root, labrel, "CLAUDE.block.md")    # the project's own wording wins over the template's
    src = own if os.path.isfile(own) else os.path.join(TEMPLATE, "CLAUDE.block.md")
    how = f" (from {own})" if src == own else ""
    try:
        text = open(src, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError) as e:    # before anything else was written; no quiet fall back to the template
        sys.exit(f"{src} cannot be read: {e}")
    if "<!-- research-lab:start" in text or END in text:    # a second pair of markers would corrupt every later update
        sys.exit(f"{src} must not contain the research-lab:start and research-lab:end marker lines; remove them.")
    return text, how


def claude_block(root, labrel, name, source=None):
    """Put the Lab's rules into CLAUDE.md between the two marker lines. Returns what was done, in words."""
    path = os.path.join(root, "CLAUDE.md")
    text, how = source or block_source(root, labrel)
    block = START + "\n" + fill(text, labrel, name).strip("\n") + "\n" + END + "\n"
    old = read(path)
    if old is None:
        write(path, f"# {name}\n\n" + block); return "created, with the Lab's rules" + how
    if BLOCK.search(old):
        new = BLOCK.sub(lambda m: block, old, count=1)
        if new == old:
            return "the Lab's rules are up to date" + how
        write(path, new); return "the Lab's rules were replaced (the rest of the file is as it was)" + how
    write(path, old.rstrip("\n") + "\n\n" + block); return "the Lab's rules were added at the end" + how


def gitignore(root, labrel):
    path, line = os.path.join(root, ".gitignore"), f"{labrel}/state/"
    old = read(path) or ""
    if line in [ln.strip() for ln in old.splitlines()]:
        return "already keeps " + line + " out of git"
    write(path, old + ("" if not old or old.endswith("\n") else "\n") + f"\n# Research Lab: logs, chats and news of this computer\n{line}\n")
    return "now keeps " + line + " out of git"


def pointer(lab):
    write(os.path.join(lab, "state", "lab_home"), APP + "\n")


def keep_model(new, old):
    """An agent definition as the template has it, with the `model:` line of the project's file (set on the character's page; none means inherit)."""
    front = re.match(r"---\n.*?\n---\n", new, re.S)
    if old is None or not front:
        return new
    m = re.search(r"^model:.*\n", (re.match(r"---\n.*?\n---\n", old, re.S) or [""])[0], re.M)    # only the header's, as the character's page writes it
    line, head = m.group(0) if m else "", front.group(0)
    if re.search(r"^model:", head, re.M):    # in the template's place, so an unchanged file stays byte for byte
        head = re.sub(r"^model:.*\n", lambda _: line, head, count=1, flags=re.M)
    else:
        head = head[:-4] + line + "---\n"
    return head + new[front.end():]


def mark(text):
    """The sha of an agent definition without its `model:` line, so a model chosen on the character's page is not an edit."""
    head = (re.match(r"---\n.*?\n---\n", text, re.S) or [""])[0]    # a model line in the body is the user's text
    return sha(re.sub(r"^model:.*\n", "", head, flags=re.M) + text[len(head):])


def roots(a):
    root = os.path.abspath(a.root)
    if not os.path.isdir(root):
        sys.exit(f"{root} is not a folder.")
    labrel = a.dir.strip("/").replace(os.sep, "/")
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", labrel) or ".." in labrel.split("/"):
        sys.exit("--dir is a folder inside the project, such as lab or docs/lab.")
    return root, labrel, os.path.join(root, labrel)


def cmd_init(a):
    root, labrel, lab = roots(a)
    name = a.name or project_name(lab, os.path.basename(root))
    git = subprocess.run(["git", "-C", root, "rev-parse", "--show-toplevel"], capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "METACENTRUM_API_KEY"})
    if git.returncode != 0:
        print(f"Note: {root} is not a git repository. The Lab works, but the agents are started in the folder above the Lab folder; `git init` is recommended.")
    elif os.path.realpath(git.stdout.strip()) != os.path.realpath(root):
        print(f"Note: the top of the git repository is {git.stdout.strip()}, not {root}. Agents are started at the top of the repository; run init there.")
    marks, made, same, kept = manifest_load(lab), [], [], []
    for kind, shown, target, text, exe in template_files(labrel, name, root, lab):
        old = read(target)
        if old is None or (a.force and old != text):
            write(target, text, 0o755 if exe else None); made.append(shown + (" (replaced)" if old is not None else ""))
        elif old == text:
            same.append(shown)
        else:
            kept.append(shown)
            if kind == "agent":    # the template's mark, so the next update sees the project's own file and leaves it
                marks.setdefault(shown, mark(text))
            continue
        if kind == "lab":
            marks[shown] = sha(text)
        elif kind == "agent":
            marks[shown] = mark(text)
    manifest_save(lab, marks)
    pointer(lab)
    print(f"Lab folder: {lab}")
    print(f"  written: {len(made)} file{'s' if len(made) != 1 else ''}" + ("".join("\n    " + m for m in made) if made and (same or kept) else ""))
    print(f"  already the same as the template: {len(same)}")
    if kept:
        print(f"  kept as they are, because they differ from the template ({len(kept)}; --force would replace them):" + "".join("\n    " + k for k in kept))
    print(f"CLAUDE.md: {claude_block(root, labrel, name)}")
    print(f".gitignore: {gitignore(root, labrel)}")
    print(f"Next: put the project's name and machines into {labrel}/lab.json, then run  {labrel}/lab serve")


def cmd_update(a):
    root, labrel, lab = roots(a)
    if not os.path.isfile(os.path.join(lab, "cast.json")):
        sys.exit(f"{lab} is not a Lab folder (it has no cast.json). Name it with --dir, or create it with `lab init`.")
    name = project_name(lab, os.path.basename(root))
    try:
        instructions = {c.get("instruction") for c in json.load(open(os.path.join(lab, "cast.json"), encoding="utf-8"))["cast"]}
    except (OSError, ValueError, KeyError):
        instructions = set()
    source = block_source(root, labrel)    # a refused block must stop the update before anything is written
    marks, take = manifest_load(lab), set(a.take or [])
    print("Agent definitions and skills:")
    changed = []
    for kind, shown, target, text, exe in template_files(labrel, name, root, lab):
        old = read(target)
        if kind == "agent":
            new = keep_model(text, old)
            if shown in instructions and old is not None:
                print(f"  {shown}: left as it is; cast.json names it as a character's instruction, so its text is the project's")
            elif old is not None and mark(old) != marks.get(shown, mark(text if shown.startswith(".claude/skills/") else old)):    # no mark: a skill of that name is the project's own
                print(f"  {shown}: left as it is; edited in the project")
            elif old == new:
                print(f"  {shown}: up to date"); marks[shown] = mark(text)
            else:
                write(target, new); marks[shown] = mark(text); print(f"  {shown}: {'refreshed' if old is not None else 'installed'}")
            continue
        if shown in take:
            write(target, text, 0o755 if exe else None); marks[shown] = sha(text); take.discard(shown)
            print(f"  taken from the template: {shown}"); continue
        if old == text:
            continue
        was = marks.get(shown)
        if old is None:
            changed.append(f"{shown}: not in the project (new in the template, or deleted here)")
        elif was is None:
            changed.append(f"{shown}: differs from the template; it is not known which side changed")
        elif was != sha(text):
            changed.append(f"{shown}: changed in the template" + (", and edited in the project" if sha(old) != was else "; the project's copy is the old template"))
    for t in sorted(take):
        print(f"  --take {t}: the template has no such file")
    manifest_save(lab, marks)
    pointer(lab)
    print(f"CLAUDE.md: {claude_block(root, labrel, name, source)}")
    if changed:
        print(f"Template files that changed upstream ({len(changed)}); nothing was done to them:" + "".join("\n  " + c for c in changed))
        print(f"To take one as the template has it:  lab update {a.root} --dir {labrel} --take <file>   (compare first: the template is in {TEMPLATE})")
    else:
        print("Template files that changed upstream: none.")


def use_lab(arg):
    lab = arg or os.environ.get("LAB_DIR")
    if not lab:
        sys.exit("Name the Lab folder of a project, or set LAB_DIR.")
    if not os.path.isfile(os.path.join(lab, "cast.json")):
        sys.exit(f"{os.path.abspath(lab)} is not a Lab folder (it has no cast.json). Create one with:  lab init <project root>")
    os.environ["LAB_DIR"] = os.path.abspath(lab)
    sys.path.insert(0, os.path.join(APP, "app")); sys.path.insert(0, os.path.join(APP, "tools"))
    return os.path.abspath(lab)


def cmd_serve(a):
    lab = use_lab(a.lab)
    if a.dev:   # the app's script and style sheet are read from disk at every request, and hooks run app/guard.py itself
        os.environ["LAB_DEV"] = "1"
    import server
    signal.signal(signal.SIGTERM, signal.default_int_handler)   # a service manager stops it so: the same way out as ^C
    try:
        server.serve(a.port)
    except server.ServeLockError as e:
        sys.exit(str(e))
    except OSError as e:
        sys.exit(f"The Lab could not start on port {a.port if a.port is not None else server.project.config()['port']}: {e.strerror}. Is another one running? Choose another port in lab.json or with --port.")
    except KeyboardInterrupt:
        # the chat turns run in groups of their own, so ^C does not reach them; rule runs and jobs keep running
        for run in [server.ARCH_RUN, *server.ADV_RUNS.values()]:
            proc = run.get("proc")
            if run.get("busy") and proc and proc.returncode is None:
                server.stop_group(proc.pid)


def cmd_open(a):
    if os.environ.get("LAB_SENT_BY"):
        sys.exit("Only the owner can ask for a new address.")
    lab = use_lab(a.lab)
    import server
    try:
        st = json.load(open(os.path.join(server.STATE, "server.json"), encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    st = st if isinstance(st, dict) else {}
    pid, started = st.get("pid"), st.get("started")
    gone = "No Lab server is running for this folder (or this system cannot signal it). Run `lab serve` in a terminal and read the address it prints."
    if not hasattr(signal, "SIGUSR1") or isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        sys.exit(gone)
    if st.get("open_signal") != "SIGUSR1":
        sys.exit("This server cannot print a new address: it does not write to a terminal, or it is an older version. Sign in with `lab pair`, or restart it with the current `lab serve` in a terminal.")
    if not os.path.isdir("/proc") and (isinstance(started, bool) or not isinstance(started, (int, float))):
        sys.exit(gone)   # without /proc only the start time tells our server from a stranger holding the id
    if not server.pid_alive(pid, since=started):
        sys.exit(gone)
    if os.path.isdir("/proc"):   # pid_alive without a token takes any live process on Linux: only a `lab serve` of this Lab folder gets the signal
        try:
            args = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
            env = open(f"/proc/{pid}/environ", "rb").read().split(b"\0")
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            sys.exit(gone)
        named = args[args.index(b"serve") + 1:] if b"serve" in args else []   # the Lab folder is an argument, or LAB_DIR
        named += [e[len(b"LAB_DIR="):] for e in env if e.startswith(b"LAB_DIR=")]
        if not any(x.endswith(b"lab.py") for x in args) or not any(os.path.realpath(os.path.join(cwd, os.fsdecode(x))) == os.path.realpath(lab) for x in named if x):
            sys.exit(gone)
    else:   # the start time alone would let any process of the owner's be signalled: it must also be `python lab.py serve <this Lab folder>`
        try:   # ps joins the arguments with spaces, so the whole line is read in that one shape; an odd one (a space in python's path) is refused
            env = {k: v for k, v in os.environ.items() if k != "METACENTRUM_API_KEY"}   # the key is for Codex only
            words = subprocess.run(["ps", "-o", "args=", "-p", str(pid)], capture_output=True, text=True, timeout=5, env=env).stdout.strip().split(" ")
            cwd = [ln[1:] for ln in subprocess.run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"], capture_output=True, text=True, timeout=5, env=env).stdout.splitlines() if ln.startswith("n")] if shutil.which("lsof") else []
        except (OSError, subprocess.SubprocessError):
            sys.exit(gone)
        folder = re.sub(r"(^| )(--dev|--port[ =]\d+)(?= |$)", "", " ".join(words[3:])).strip()
        # a folder named only by LAB_DIR cannot be told (no other process's environment is read here), nor a relative one without lsof
        if len(words) < 4 or not os.path.basename(words[0]).lower().startswith("python") or os.path.basename(words[1]) != "lab.py" or words[2] != "serve" \
                or not folder or not (os.path.isabs(folder) or cwd) or os.path.realpath(os.path.join(cwd[0] if cwd else "/", folder)) != os.path.realpath(lab):
            sys.exit(gone)
    os.kill(pid, signal.SIGUSR1)
    print("Asked the running Lab for a new address; it appears in the terminal where `lab serve` runs.")


def cmd_pair(a):
    if os.environ.get("LAB_SENT_BY"):
        sys.exit("Only the owner can create a pairing code.")
    if a.ttl <= 0 or a.ttl > 86400:
        sys.exit("--ttl must be between 1 and 86400 seconds.")
    use_lab(a.lab)
    import pair
    import server
    try:
        code = pair.create_code(server.guard_home(), ttl_s=a.ttl)
    except OSError as e:
        sys.exit(f"No pairing code was made: {e}")
    mins = a.ttl // 60
    dur = f"{mins} minute{'s' if mins != 1 else ''}" if a.ttl % 60 == 0 and mins > 0 else f"{a.ttl} seconds"
    print(f"One-time pairing code (valid once, for {dur}): {code}")
    try:
        port = int(json.load(open(os.path.join(server.STATE, "server.json"), encoding="utf-8"))["port"])   # the running server's, which --port may have set
    except (OSError, ValueError, KeyError, TypeError):
        port = server.project.config()["port"]
    print(f"Open http://127.0.0.1:{port}/pair in the browser to sign in and enter the code there.")


def cmd_verify(a):
    """The owner's checks of a provider on this machine (tools/verified.py). One that is made again counts as not made until it is confirmed."""
    if os.environ.get("LAB_SENT_BY"):
        sys.exit("Only the owner can record a provider check.")
    if a.lab:
        use_lab(a.lab)
    sys.path.insert(0, os.path.join(APP, "tools"))
    import verified
    if unknown := next((n for n in (a.check, a.clear) if n and n not in verified.CHECKS), None):
        sys.exit(f"{unknown!r} is not a check. They are: {', '.join(verified.CHECKS)}.")
    try:
        if a.clear:
            verified.clear(a.clear)
        if a.check:
            if not sys.stdin.isatty():
                sys.exit("Run this in a terminal of your own: it asks you to confirm the check.")
            tool, what = verified.CHECKS[a.check]
            verified.clear(a.check)
            if a.check.startswith("hooks-"):
                import verify_hooks
                if verify_hooks.trial(tool):
                    sys.exit("The trial did not show both refusals, so nothing was recorded.")
            print(what + ".")
            if input("Did you see all of this on this machine? Type yes to record it: ").strip() != "yes":
                sys.exit("Nothing was recorded.")
            verified.put(a.check, version([tool, "--version"]))
    except (OSError, EOFError, ValueError, subprocess.SubprocessError) as e:
        sys.exit(f"Nothing was recorded. {e}")
    made = verified.entries()
    for name in verified.CHECKS:
        e = made.get(name)
        print(f"  {name:14s}" + (f"verified {time.strftime('%d.%m.%Y', time.localtime(e['t']))} with {e['version']}" if e else "not verified"))


def cmd_devices(a):
    if os.environ.get("LAB_SENT_BY"):
        sys.exit("Only the owner can list or sign out browsers.")
    at = a.words.index("revoke") if "revoke" in a.words else len(a.words)
    folder, ids = a.words[:at], a.words[at + 1:]
    if len(folder) > 1 or at < len(a.words) and not (len(ids) == 1 and re.fullmatch("[0-9a-f]{8}", ids[0])):
        sys.exit("Usage: lab devices [<Lab folder>]    or    lab devices [<Lab folder>] revoke <id>, with an id of the list")
    use_lab(folder[0] if folder else None)
    import owner
    import server
    try:
        path = owner.session_file()
        found = owner.devices(path)
        if ids:
            gone = owner.revoke(path, ids[0])
            names = [d["label"] for d in found if d["id"] == ids[0]]
            if not gone or not names:
                sys.exit(f"No signed-in browser has the id {ids[0]}.")
            return print(f"Signed out: {names[0]} ({ids[0]}).")
    except ValueError as e:
        sys.exit("The sign-ins cannot be read: " + (str(e) or f"the Lab's private folder ({server.guard_root()}) is not your own alone, lies in the project, or has a link on its path. A restart of the Lab then ends every sign-in."))
    except OSError as e:
        sys.exit(f"The sign-ins cannot be read or changed: {e}")
    when = lambda t: time.strftime("%Y-%m-%d %H:%M", time.localtime(t))  # noqa: E731
    for d in found:
        print(f"{d['id']}  {d['label']:24s}signed in {when(d['paired'])}, last seen {when(d['seen'])}")
    print(("Sign one out at once with  lab devices revoke <id>. " + ("All end when the Lab restarts." if os.path.basename(path) == owner.LIVE else "Each ends 30 days after it signed in.")) if found else "No browser is signed in.")


def cmd_systemd(a):
    use_lab(a.lab)
    import deploy
    import project
    import server
    try:
        unit = deploy.systemd_unit(project.ROOT, labrel=project.LABREL, env=server.child_env(), port=a.port, name=a.name)
    except ValueError as e:
        sys.exit(f"Cannot render systemd unit: {e}")
    if a.out:
        target = os.path.abspath(a.out)
        if os.path.islink(target):
            sys.exit(f"{target} is a symlink; refusing to overwrite.")
        write(target, unit, mode=0o644)
        unit_file = os.path.basename(target)
        print(f"Wrote systemd --user unit to {target}")
        print(f"Enable with:  systemctl --user daemon-reload && systemctl --user enable --now {unit_file}")
        print("Keep it running after you log out:  loginctl enable-linger")
    else:
        print(unit, end="")


def cmd_repair(a):
    if os.environ.get("LAB_SENT_BY"):
        sys.exit("Only the owner can repair lab.json.")
    use_lab(a.lab)
    import repair
    try:
        repair.run()
    except (ValueError, RecursionError, OSError) as e:
        sys.exit(f"lab.json was not replaced. {e}")


def cmd_check(a):
    use_lab(a.lab)
    import server
    sys.exit(1 if server.check() else 0)


def cmd_katex(a):
    if os.environ.get("LAB_SENT_BY"):
        sys.exit("Only the owner can install KaTeX.")
    sys.path.insert(0, os.path.join(APP, "app"))
    import websec
    try:
        websec.install_katex()
    except (OSError, ValueError) as e:
        sys.exit(f"KaTeX was not installed. {e}")
    print(f"KaTeX installed and verified in {os.path.join(websec.ASSETS_DIR, 'vendor', 'katex')}. Reload the page of a running Lab.")


def version(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL, env={k: v for k, v in os.environ.items() if k != "METACENTRUM_API_KEY"})
        return ((r.stdout or r.stderr).strip().splitlines() or [""])[0][:70]
    except (OSError, subprocess.TimeoutExpired):
        return ""


CODEX_WITHOUT = "those that use ChatGPT stop: the owl says so, the Herald passes messages on unjudged, the Writer refuses, the reading check and the second derivation are left out"


def rci_note(path):
    """Report the local launcher interface without starting a submission."""
    if not path:
        return "not installed (needed for RCI submissions)"
    try:
        with open(path, "rb") as f:
            source = f.read(65536)
    except OSError:
        return path + " — unable to inspect snapshot support"
    if b"RCI_EXPECT_TREE" not in source:
        return path + " — snapshot check not detected. Update rci-config before submitting approved runs."
    return path + " — RCI_EXPECT_TREE detected in launcher source"


def doctor_service(row, clis):
    """What `lab serve` needs as a systemd --user service, looked up with the PATH `lab systemd` writes from this terminal."""
    import owner
    import pair
    import server
    path = server.child_env()["PATH"]
    print("As a service (`lab systemd`, run from this terminal):")
    for tool in ("uv", "git", "ssh", *clis):
        found = shutil.which(tool, path=path)
        row(bool(found), tool, found or "not on the PATH the unit gets")
    if shutil.which("uv", path=path):
        try:   # the unit's own launcher and environment: this makes the service's Python, or uses the one that is there
            r = subprocess.run(["/bin/bash", os.path.join(APP, "lab"), "--help"], capture_output=True, text=True, errors="replace", timeout=120, stdin=subprocess.DEVNULL, env=dict(HOME=os.path.expanduser("~"), PATH=path, LAB_SERVICE="1"))
            why = "" if r.returncode == 0 else (r.stderr.strip().splitlines() or ["it says no reason"])[-1][:200]
        except (OSError, subprocess.TimeoutExpired) as e:
            why = str(e)[:200]
        row(not why, "launcher", why or "starts with this PATH alone, in the service's own Python (~/.cache/research-lab)")
    try:   # a lock too: on some network file systems it fails, and pairing then refuses every code
        server.guard_home()   # makes it, as the server does
        home = owner.private_home()
        with pair._locked(home), tempfile.TemporaryFile(dir=home):
            row(True, "guard folder", home + " can be written and locked")
    except ValueError:
        row(False, "guard folder", f"{server.guard_root()} is not your own, lies in the project, or has a link on its path, so every pairing code is refused. Set XDG_STATE_HOME to its real path outside the project, then run `lab systemd` again")
    except (OSError, SystemExit) as e:
        row(False, "guard folder", str(e)[:200])
    try:   # where the server holds serve.lock: perhaps another file system than the guard folder's
        at = server.STATE if os.path.isdir(server.STATE) else server.project.LAB
        with tempfile.TemporaryFile(dir=at) as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        row(True, "state folder", at + " can be written and locked")
    except OSError as e:
        row(False, "state folder", str(e)[:200])


def doctor_devices(row):
    """How many browsers are signed in as the owner, and those not seen for 90 days."""
    import owner
    try:
        owner.read_sessions(os.path.join(owner.private_home(), owner.KEPT))   # also where the running Lab keeps its sign-ins in the other file, because it could not read this one
        found = owner.devices(owner.session_file())
    except (OSError, ValueError, SystemExit) as e:
        return row(None, "signed-in browsers", "cannot be read: " + (str(e) or "the Lab's private folder is not your own alone, lies in the project, or has a link on its path"))
    # a kept sign-in ends after 30 days (owner.LIFETIME), so only one that lasts until the restart gets this old
    stale = [f"{d['label']} ({d['id']})" for d in found if time.time() - d["seen"] > 90 * 86400]
    row(None, "signed-in browsers", str(len(found)) + (f"; not seen for 90 days: {', '.join(stale)}. Sign it out with  lab devices revoke <id>" if stale else ""))


def cmd_doctor(a):
    row = lambda ok, what, note: print(f"  {'ok     ' if ok else 'missing' if ok is False else 'note   '}  {what:22s}{note}")  # noqa: E731
    print("Needed:")
    for tool, why in (("uv", "runs the app"), ("git", "finds the top of the project")):
        row(bool(shutil.which(tool)), tool, version([tool, "--version"]) or why)
    print("Optional:")
    lab = a.lab or os.environ.get("LAB_DIR")
    on = None   # who runs on ChatGPT in this project; None when no project was named
    if lab:
        lab = use_lab(lab)
        import cast
        import papers_web
        codex = (None, "", *cast.CODEX_FAMILIES)   # a missing or empty family means chatgpt
        now = lambda f: f" (on its fallback, Claude, until {'MetaCentrum' if f == 'metacentrum' else 'Codex'} can be used)"   # such a one does not stop without Codex  # noqa: E731
        on = [c["name"] + (now(c.get("family")) if cast.family_now(c)[0] == "claude" else "") for c in cast.registry().values() if c.get("family") in codex]
        on += [c["name"] + " (only as a fallback)" for c in cast.registry().values() if c.get("fallback") in cast.CODEX_FAMILIES and c.get("family") not in codex]
        sm = cast.project.config()["second_model"]
        w = (now(sm["family"]) if cast.second_model()["family"] == "claude" else "") if sm["family"] in cast.CODEX_FAMILIES else " (only as a fallback)" if sm.get("fallback") in cast.CODEX_FAMILIES else None
        on += [f"the reading check for flags{w}", f"the second derivation of equations{w}"] if w is not None else []
        import agy
        import engines
        voices = [(c["name"], c) for c in cast.registry().values() if "gemini" in engines.families(c)]
        uses = [name + (" (only as a fallback)" if c.get("family") != "gemini" else "")
                for name, c in [*voices, ("the second model", sm)]
                if "gemini" in (c.get("family"), c.get("fallback"))]
        if why := cast.forbidden("gemini"):
            row(None, "agy (Gemini)", "not used: " + why)
        elif not uses:
            row(None, "agy (Gemini)", "not used")
        else:
            issue = agy.problem()
            row(not issue, "agy (Gemini)", (issue or agy.version()) + "; used by " + ", ".join(uses))
    else:
        row(None, "agy (Gemini)", "installed" if shutil.which("agy") else "not installed")
    has = bool(shutil.which("claude"))
    row(has, "claude (Claude Code)", (version(["claude", "--version"]) + "; whether it is signed in is not checked") if has else "without it: no Archmage chat, no Hands, no reviewers")
    if on is not None and cast.project.config()["private_images"]:
        row(None, "codex (Codex)", "not used: " + cast.project.image_refusal())
    elif on is not None and cast.project.config()["private"]:   # nothing is asked of Codex, not even whether it is signed in
        row(None, "codex (Codex)", "not used: this project is private (lab.json), so only Claude is used")
    elif on == []:
        row(None, "codex (Codex)", "not used: every character and the second model of this project use another provider")
    elif shutil.which("codex"):
        r = subprocess.run(["codex", "login", "status"], capture_output=True, text=True, stdin=subprocess.DEVNULL, env={k: v for k, v in os.environ.items() if k != "METACENTRUM_API_KEY"})
        row(r.returncode == 0, "codex (Codex)", version(["codex", "--version"]) + ("; signed in" if r.returncode == 0 else "; NOT signed in: run `codex login`. Until then: " + CODEX_WITHOUT) + (f"; used by {', '.join(on)}" if on else ""))
    else:
        row(False, "codex (Codex)", "without it: " + CODEX_WITHOUT + (f"; used by {', '.join(on)}" if on else ""))
    if on and not cast.forbidden("metacentrum") and "metacentrum" in [c.get(k) for c in [*cast.registry().values(), sm] for k in ("family", "fallback")]:   # a fallback counts, as above
        row(bool(os.environ.get("METACENTRUM_API_KEY")), "METACENTRUM_API_KEY", "set; Codex passes it to MetaCentrum" if os.environ.get("METACENTRUM_API_KEY") else "not set: those on MetaCentrum stop as without Codex")
    row(bool(shutil.which("ssh")), "ssh", "asks the machines" if shutil.which("ssh") else "without it: no machine can be watched")
    browser = next((b for b in ("chromium", "chromium-browser", "google-chrome", "chrome") if shutil.which(b)), None)
    row(bool(browser), "a Chromium browser", (browser + "; the Painter takes pictures of pages with it") if browser else "without it: the Painter (look review) cannot take pictures of pages")
    im = shutil.which("magick") or (shutil.which("convert") and shutil.which("identify"))
    row(bool(im), "ImageMagick", "makes portraits (`lab portraits`)" if im else "without it: `lab portraits` cannot make your own portraits")
    for tool, why in (("pdflatex", "paper PDFs"), ("bibtex", "bibliographies")):
        found = papers_web.tex_program(tool) if lab else shutil.which(tool)
        row(bool(found), tool, found or f"needed for {why}" + (" (looked outside the project)" if lab else ""))
    if not lab:
        print("No Lab folder was named, so no project was checked:  lab doctor <Lab folder>")
        return
    import project
    import server
    cfg = project.config()
    if sys.platform.startswith("linux"):
        w = server.sandbox_missing("bwrap", "socat")
        row(not w, "sandbox", (w + "; without it: the shell commands of the agents are held by the Lab's guard only, and `lab figure` needs bwrap") if w else "bwrap and socat work; the shell commands of the agents run in Claude Code's sandbox")
        clis = ["claude"] + ["codex"] * bool(on and not cfg["private"]) + ["agy"] * bool(uses and not cast.forbidden("gemini")) + ["rci"] * any(m.get("kind") == "slurm" for m in cfg["machines"])
        doctor_service(row, clis)
    if os.environ.get("LAB_ENABLE_TYPED_TOOLS") == "1":
        w = server.typed_tools_problem()
        row(not w, "typed tools", w or "app/labmcp.py starts; each guarded run gets the tools of its profile")
    else:
        row(None, "typed tools", "off (LAB_ENABLE_TYPED_TOOLS=1 turns them on)")
    print(f"Project: {cfg['project'] or '(no name in lab.json)'}")
    row(None, "Lab folder", f"{project.LAB}   (top of the project: {project.ROOT}; port {cfg['port']})")
    doctor_devices(row)
    for p in cfg["problems"]:
        row(False, "lab.json", p)
    notes = os.path.join(server.guard_root(), "notes")
    for name in sorted(os.listdir(notes)) if os.path.isdir(notes) else []:
        try:
            with open(os.path.join(notes, name, "project"), "rb") as f:
                was = f.read(4096).decode("utf-8", "replace")
        except OSError:
            continue
        if was and not os.path.isdir(was):
            row(None, "old private folder", f"{os.path.join(notes, name)} was kept for {was}, which is not there. If that project was moved or renamed to this one, its saved chat choices and sign-ins are still there, not in {server.guard_home()}")
    try:
        home = read(os.path.join(lab, "state", "lab_home"))
    except OSError as e:
        row(False, "state/lab_home", str(e))
    else:
        row(bool(home) and os.path.realpath(home.strip()) == os.path.realpath(APP), "state/lab_home", (home or "not written").strip() + ("" if home and os.path.realpath(home.strip()) == os.path.realpath(APP) else f"   (this app is {APP}; `lab serve` writes it)"))
    reg, missing = cast.registry(), []
    for cid, c in reg.items():
        for k in ("instruction", "lessons", "agent"):
            if c.get(k) and not os.path.isfile(os.path.join(project.ROOT, c[k])):
                missing.append(f"{cid}: {c[k]}")
        if not server.portraits()[0].get(server.stem(c.get("portrait", ""))) and not os.path.isfile(os.path.join(project.PAGES, "assets", "cast", str(c.get("portrait")))):
            missing.append(f"{cid}: no portrait named {c.get('portrait')}")
    row(not missing, "cast", f"{len(reg)} characters" + ("; missing files:" + "".join("\n" + " " * 35 + m for m in missing) if missing else ", every file they name is there"))
    print("Machines:" + ("" if cfg["machines"] else " none in lab.json (the Lab then shows no machines)"))
    if any(m.get("kind") == "slurm" for m in cfg["machines"]):
        local = os.path.expanduser("~/.local/bin/rci")   # where rci-config puts it; a shell without that folder on PATH does not find it
        rci = shutil.which("rci") or (local if os.access(local, os.X_OK) else None)
        row(None, "rci", rci_note(rci) + ("; not on PATH: add ~/.local/bin, or the Lab does not find it" if rci == local and not shutil.which("rci") else ""))
    for m in cfg["machines"]:
        err = "no ssh on this computer"
        for alias in m["ssh"] if shutil.which("ssh") else []:
            try:
                out = server.ssh(alias, server.probe_cmd(m))
                r = server.probe_box(out, m.get("ignore_gpus") or ()) if m["kind"] == "box" else server.probe_slurm(out, m.get("pools") or {})
                what = (f"{len(r['gpus'])} GPUs, {r['cores']} cores" if m["kind"] == "box" else
                        "; ".join(f"{p}: " + (f"{d['free']} of {d['total']} GPUs free" if d["gpu"] else f"{d['cores_free']} of {d['cores']} cores free") + f" ({', '.join(p + (' ' + server.dur(d['limits'][p]) if d['limits'].get(p) else '') for p in sorted(d['parts'], key=lambda p: (d['limits'].get(p) or float('inf'), p)))}" + (f", {d['out']} node{'s' if d['out'] != 1 else ''} out of service" if d["out"] else "") + ")" for p, d in r["pools"].items()) or "no node reported") + (f"; {r['skipped']} line{'s' if r['skipped'] != 1 else ''} not understood" if r.get("skipped") else "")
                if m.get("home_quota"):
                    what += "; " + ("home_quota could not be read" if r["home"] is None else f"home {int(r['home'])}% full")
                row(True, f"{m['name']} ({m['kind']})", f"answers through {alias}: {what}"); break
            except Exception as e:  # noqa: BLE001
                err = f"{alias}: {str(e)[:120]}"
        else:
            row(False, f"{m['name']} ({m['kind']})", "does not answer; " + err)


def cmd_hub(a):
    sys.path.insert(0, os.path.join(APP, "app")); sys.path.insert(0, os.path.join(APP, "tools"))
    import hub
    paths = hub.discover(a.projects or None)
    rows = hub.summarize_projects(paths)
    if a.html:
        target = os.path.abspath(a.html)
        write(target, hub.render_html(rows))
        print(f"Wrote hub overview to {target} ({len(rows)} project{'s' if len(rows) != 1 else ''}).")
    if a.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    elif not a.html:
        print(hub.format_text(rows))


def cmd_import_page(a):
    use_lab(a.lab)
    import page_import
    try:
        res = page_import.import_page(a.src, a.dest_rel, overwrite=a.overwrite, strict_private=a.strict_private)
    except (ValueError, FileExistsError, OSError) as e:
        sys.exit(f"import-page failed: {e}")
    print(f"Imported {res['dest']} ({res['bytes']} bytes)")
    for w in res["warnings"]:
        print(f"WARNING: {w}")


def cmd_portraits(a):
    sys.path.insert(0, os.path.join(APP, "tools"))
    import portraits
    if a.app:
        folder, out = (a.lab or a.folder), os.path.join(APP, "app", "assets", "cast")
    else:
        if not a.folder and a.lab and os.environ.get("LAB_DIR"):
            a.lab, a.folder = None, a.lab
        if not a.folder:
            sys.exit("Usage: lab portraits <Lab folder> <folder of pictures>    or    lab portraits --app <folder of pictures>")
        folder, out = a.folder, os.path.join(use_lab(a.lab), "pages", "assets", "cast")
    if not folder or not os.path.isdir(folder):
        sys.exit(f"{folder} is not a folder of pictures.")
    lines, bad = portraits.make(folder, out, a.quality)
    print("\n".join(lines)); print(f"Written to {out}. A running Lab shows them within a few seconds; reload the page.")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="lab", description="Research Lab: a local web app that keeps the record of one research project.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn, text in (("init", cmd_init, "create the Lab folder of a project"), ("update", cmd_update, "refresh what belongs to the app in a project")):
        p = sub.add_parser(name, help=text); p.set_defaults(fn=fn)
        p.add_argument("root", help="the top folder of the research project (its git repository)")
        p.add_argument("--dir", default="lab", help="the Lab folder inside the project (default: lab)")
    sub.choices["init"].add_argument("--name", default=None, help="the project's name as shown in the bar (default: the folder's name)")
    sub.choices["init"].add_argument("--force", action="store_true", help="replace files that differ from the template")
    sub.choices["update"].add_argument("--take", nargs="+", metavar="FILE", help="template files to copy over the project's, as listed by update")
    for name, fn, text in (("serve", cmd_serve, "run the web app"), ("open", cmd_open, "ask the running server to print a fresh owner address"), ("pair", cmd_pair, "mint a one-time code that signs a browser in on the page /pair"), ("systemd", cmd_systemd, "render a systemd --user unit file for lab serve"), ("check", cmd_check, "render every page and report broken links"), ("repair", cmd_repair, "edit and check a copy of lab.json"), ("doctor", cmd_doctor, "report optional tools and machines")):
        p = sub.add_parser(name, help=text); p.set_defaults(fn=fn)
        p.add_argument("lab", nargs="?", help="the Lab folder of the project (or set LAB_DIR)")
    sub.choices["serve"].add_argument("--port", type=int, default=None, help="instead of the port in lab.json")
    sub.choices["serve"].add_argument("--dev", action="store_true", help="for work on the app: serve app.js and app.css as they are on disk at each request (by default they are read once, at the start)")
    p = sub.add_parser("devices", help="list the browsers that are signed in as the owner, or sign one out"); p.set_defaults(fn=cmd_devices)
    p.add_argument("words", nargs="*", metavar="[<Lab folder>] [revoke <id>]", help="the Lab folder of the project (or set LAB_DIR); with revoke, the id of the browser to sign out")
    sub.choices["pair"].add_argument("--ttl", type=int, default=300, help="pairing code lifetime in seconds (default: 300)")
    sub.choices["systemd"].add_argument("--out", metavar="FILE", default=None, help="write the rendered .service unit to FILE")
    sub.choices["systemd"].add_argument("--name", metavar="UNIT", default=None, help="unit label for Description=")
    sub.choices["systemd"].add_argument("--port", type=int, default=None, help="override the port in ExecStart=")
    p = sub.add_parser("verify", help="list, make or take back your checks of a provider on this machine"); p.set_defaults(fn=cmd_verify)
    p.add_argument("lab", nargs="?", help="the Lab folder of the project (not needed)")
    p.add_argument("--check", metavar="NAME", help="make this check and record it")
    p.add_argument("--clear", metavar="NAME", help="forget this check, which turns off what it allows")
    sub.add_parser("katex", help="download the pinned KaTeX into the app, for offline assets").set_defaults(fn=cmd_katex)
    p = sub.add_parser("hub", help="read-only overview of multiple Research Lab projects"); p.set_defaults(fn=cmd_hub)
    p.add_argument("projects", nargs="*", metavar="project_dir", help="project folders (or read from ~/.local/state/research-lab/hub.json / LAB_HUB_FILE)")
    p.add_argument("--json", action="store_true", help="print the overview as JSON")
    p.add_argument("--html", metavar="FILE", help="write a standalone HTML overview to FILE")
    p = sub.add_parser("import-page", help="safely import a .md or .txt file into pages/"); p.set_defaults(fn=cmd_import_page)
    p.add_argument("src", help="path to the source .md or .txt file")
    p.add_argument("dest_rel", help="relative .md path inside <Lab folder>/pages/")
    p.add_argument("--lab", default=None, help="the Lab folder of the project (or set LAB_DIR)")
    p.add_argument("--overwrite", action="store_true", help="replace an existing destination page")
    p.add_argument("--strict-private", action="store_true", help="fail instead of warning if private_words appear")
    p = sub.add_parser("portraits", help="make portraits in four sizes from a folder of square pictures"); p.set_defaults(fn=cmd_portraits)
    p.add_argument("lab", nargs="?"); p.add_argument("folder", nargs="?")
    p.add_argument("--app", action="store_true", help="write the pictures that come with the app, not those of one project")
    p.add_argument("--quality", type=int, default=80)
    a = ap.parse_args()
    a.fn(a)
