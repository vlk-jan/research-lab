"""The owner's own skills that the runs of the Lab may load: the folders lab.json names under "skills", and under the "skills" of a machine.

    named(text)          the folders for a run given this text: the project's, and those of each machine the text names (None: of every machine)
    copy(to, folders)    copy these skills into the folder to; the problems, one line for each skill left out
    give(notes, text)    the folder for --add-dir of the run with this notes file, with its skills in .claude/skills; None when it gets none
    drop(notes)          remove that folder
    problems()           the lines for `lab check`

A run gets a copy, made as it starts, beside its notes in the owner's folder (server.guard_home), which the guard keeps the
agents from writing. A skill that cannot be given is left out, and the run goes on.
"""
import os
import re
import shutil
import tempfile

import project

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")   # as guard.skill_refusal


def named(text=None):
    cfg = project.config()
    out = list(cfg["skills"])
    for m in cfg["machines"]:
        if text is None or any(re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", text, re.I) for n in (m["name"], m["label"], *m["ssh"])):   # as experiment.request_of finds a machine
            out += m["skills"]
    return list(dict.fromkeys(out))


def remove(d):
    for up, _, _ in os.walk(d):   # a folder copied as read-only could not be removed
        try:
            os.chmod(up, 0o700)
        except OSError:
            pass
    shutil.rmtree(d, ignore_errors=True)


def refused(folder, to):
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
            with open(os.path.join(new, "SKILL.md"), encoding="utf-8", errors="replace") as f:
                head = f.read().lstrip("\ufeff")
            # ponytail: a text match, which a key written with escapes ("\x68ooks") passes; read the YAML if skills of others are ever listed
            if head.startswith("---") and re.search(r"\bhooks[\"']?\s*:", head[3:].split("\n---", 1)[0]):   # Claude Code runs them itself, past the guard and the sandbox
                why = "the header of its SKILL.md holds `hooks:`, and hooks would run without the Lab's check"
        if not why:
            os.makedirs(to, exist_ok=True)
            os.rename(new, dst)
    except OSError as e:   # shutil.Error too, which lists every file
        why = f"it could not be copied ({e.strerror or type(e).__name__})"
    remove(new)
    return why


def copy(to, folders):
    return [f"the skill {f} is not given to the runs: {why}" for f in folders for why in [refused(f, to)] if why]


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


def problems():
    with tempfile.TemporaryDirectory(prefix="lab-skills-") as d:   # what a run would do, so nothing is missed
        return copy(os.path.join(d, "skills"), named())
