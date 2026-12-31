"""The owner's own skills that the runs of the Lab may load: the folders lab.json names under "skills", and under the "skills" of a machine.

    named(text)          (folder, the sum of the files the owner has read or None) of each skill for a run given this text: the project's, and those of each machine the text names (None: of every machine)
    look(d)              what the skill in this folder brings, and the sum of its files
    copy(to, skills)     copy these skills into the folder to
    give(notes, text)    the folder for --add-dir of the run with this notes file, with its skills in .claude/skills; None when it gets none
    drop(notes)          remove that folder
    report()             the lines for `lab check`: every skill a run can load, and each one left out

A run gets a copy, made as it starts, beside its notes in the owner's folder (server.guard_home), which the guard keeps the
agents from writing. A skill that cannot be given is left out, and the run goes on. One whose header brings hooks or
allowed tools is given only while its files are those the owner has read: their sum stands beside its folder in lab.json.
"""
import hashlib
import json
import os
import re
import shutil
import tempfile

import project

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")   # as guard.skill_refusal
SCRIPT = (".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".ps1", ".bat", ".cmd", ".command")


def named(text=None):
    cfg = project.config()
    out = list(cfg["skills"])
    for m in cfg["machines"]:
        if text is None or any(re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", text, re.I) for n in (m["name"], m["label"], *m["ssh"])):   # as experiment.request_of finds a machine
            out += m["skills"]
    return list(dict.fromkeys((s, None) if isinstance(s, str) else (s["path"], s["read"]) for s in out))


def remove(d):
    for up, _, _ in os.walk(d):   # a folder copied as read-only could not be removed
        try:
            os.chmod(up, 0o700)
        except OSError:
            pass
    shutil.rmtree(d, ignore_errors=True)


def asks(body):
    """What the header of this SKILL.md brings that works without the Lab's check: hooks, and tools that ask no question."""
    unread = ["a header the Lab cannot read, which may hold `hooks:` or `allowed-tools:`"]
    try:
        text = body.decode("utf-8").replace("\r\n", "\n").lstrip("\ufeff \t\r\n")   # a lone \r ends no header here: another reader may read on past it
    except UnicodeDecodeError:
        return unread
    if not text.startswith("---"):
        return []
    head = re.split(r"\n---[ \t]*(?:\n|$)", text[3:], maxsplit=1)[0]
    # a text match, also of words in a description: there is no YAML reader here. A key can be written so that the match passes it
    # ("\x68ooks"), so every line that is not indented must be a plain key, a list item or a comment, and the first one a key
    found = sorted({f"`{k.lower()}:`" for k in re.findall(r"\b(hooks|allowed[-_]?tools)[\"']?\s*:", head, re.I)})
    lines = [x for x in head.splitlines() if x.strip() and not x.startswith("#")]
    odd = any(not re.match(r"[A-Za-z][\w-]*[ \t]*:([ \t]|$)", x) and (n == 0 or x[0] not in " \t-") for n, x in enumerate(lines))
    return found or (unread if odd else [])


def look(d):
    """(what in it works without the Lab's check, what else to know of it, the sum of its files) for the skill in the folder d"""
    free, loads, scripts, files = set(), False, 0, []
    for up, ds, fs in os.walk(d):
        for n in ds + fs:
            p = os.path.join(up, n)
            link, body = os.readlink(p) if os.path.islink(p) else None, b""
            if os.path.isfile(p):
                with open(p, "rb") as f:
                    body = f.read()
            elif link is None:
                continue
            runs = os.path.isfile(p) and os.stat(p).st_mode & 0o111 != 0
            files.append([os.path.relpath(p, d), link, runs, hashlib.sha256(body).hexdigest()])
            scripts += link is None and (runs or body.startswith(b"#!") or n.lower().endswith(SCRIPT))
            if n.casefold() == "skill.md":   # at any depth: a pack may hold more than one
                free.update(asks(body))
                loads = loads or bool(re.search(rb"!`|```[ \t]*!", body))
    more = ([f"{scripts} script{'s' * (scripts > 1)}"] if scripts else []) + (["commands that run on loading, which the Lab turns off"] if loads else [])
    return sorted(free), more, hashlib.sha256(json.dumps(sorted(files, key=lambda f: f[0])).encode()).hexdigest()[:32]


def refused(folder, to, read=None):
    """Why the skill in this folder is not given, or None once its copy stands in the folder to."""
    src = os.path.expanduser(folder)
    name = os.path.basename(os.path.normpath(src))
    if not NAME.fullmatch(name):
        return "its name has characters other than letters, digits, _ and -"
    if not os.path.isfile(os.path.join(src, "SKILL.md")):
        return "there is no such folder with a SKILL.md in it"
    if project.inside(src, project.ROOT) or project.inside(src, project.LAB):   # agents write there, and what they write would instruct the next run
        return "it lies in the project; a skill of the project stands in its .claude/skills"
    try:
        taken = {n.casefold() for n in os.listdir(os.path.join(project.ROOT, ".claude", "skills"))}
    except OSError:
        taken = set()
    if name.casefold() in taken:
        return "the project has a skill of that name in .claude/skills"
    dst = os.path.join(to, name)
    if os.path.lexists(dst):
        return "another skill of that name is listed before it"
    new = to + ".new"   # moved into its place once it is checked, so a copy that is refused is never given, also when it cannot be removed
    # ponytail: copied whole for each run; keep one copy by content if a skill ever holds large files
    try:
        shutil.copytree(src, new, symlinks=True, copy_function=shutil.copy)
        why = None
        for up, ds, fs in os.walk(new):   # the copy is looked at, not the source, which may change meanwhile
            os.chmod(up, 0o700)   # a folder copied as read-only could not be moved
            if any(os.path.islink(p) and not project.inside(p, new) for p in (os.path.join(up, n) for n in ds + fs)):
                why = "it holds a link that leads out of its folder"
        if os.path.lexists(os.path.join(new, ".claude-plugin")):
            why = "it is a plugin (.claude-plugin), which may bring hooks that run without the Lab's check"
        if not why:
            free, more, now = look(new)
            if free and read != now:   # Claude Code runs hooks itself, past the guard and the sandbox, and asks nothing for an allowed tool
                details = f" The skill also contains {' and '.join(more)}." if more else ""
                why = (f"{'its files changed since you listed it, and ' if read else ''}its SKILL.md holds {' and '.join(free)}, which would work without the Lab's check.{details} "
                       f"Once you have read its files, list it as {json.dumps(dict(path=folder, read=now))} to give it")
        if not why:
            os.makedirs(to, exist_ok=True)
            os.rename(new, dst)
    except OSError as e:   # shutil.Error too, which lists every file
        why = f"it could not be copied ({e.strerror or type(e).__name__})"
    remove(new)
    return why


def copy(to, skills):
    for folder, read in skills:
        refused(folder, to, read)


def folder_of(notes):
    return notes.removesuffix(".jsonl") + ".skills"


def drop(notes):
    remove(folder_of(notes))


def give(notes, text):
    top = folder_of(notes)
    drop(notes)   # left by a server that was stopped
    if re.search(r"[*?\[\]]", top):   # the sandbox would read it as a pattern, and the copy would not be closed
        if named(text):
            print(f"skills: {top} has *, ?, [ or ] in its path, so the run gets no skills of the owner; rename it", flush=True)
        return None
    copy(os.path.join(top, ".claude", "skills"), named(text))
    return top if os.path.isdir(os.path.join(top, ".claude", "skills")) else None


def line(name, source, d, read=None, listed=True):
    free, more, now = look(d)
    if free:
        more.insert(0, f"its SKILL.md holds {' and '.join(free)}, which work without the Lab's check")
    if read and read != now:
        more.insert(0, "its files changed since you listed it")
    return f"SKILL {name}, from {source}" + (f" (files {now})" if listed and read != now else "") + (": " + "; ".join(more) if more else "")


def report():
    out, own = [], os.path.join(project.ROOT, ".claude", "skills")
    for n in sorted(os.listdir(own)) if os.path.isdir(own) else []:   # Claude Code loads these from the project itself, so they are only named
        if os.path.isfile(os.path.join(own, n, "SKILL.md")):
            shown = n if NAME.fullmatch(n) else ascii(n)
            try:
                out.append(line(shown, "the project's .claude/skills", os.path.join(own, n), listed=False))
            except OSError as e:
                out.append(f"NOTE the skill {shown} of the project's .claude/skills could not be read ({e.strerror})")
    with tempfile.TemporaryDirectory(prefix="lab-skills-") as d:   # what a run would do, so nothing is missed
        to = os.path.join(d, "skills")
        for folder, read in named():
            why, name = refused(folder, to, read), os.path.basename(os.path.normpath(folder))
            out.append(f"NOTE the skill {folder} is not given to the runs: {why}" if why else line(name, folder, os.path.join(to, name), read))
    return out
