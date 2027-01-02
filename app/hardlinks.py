"""The files of the Lab that the disk knows under more than one name (hard links): `lab check` and the start of the server name them.

    notes(guard, own, areas)    the lines to show: the files the agents may not change (the lists of guard.py, given as its module; own is the copy of it that runs; every copy kept in the state folder is looked at too) and the output areas of the runs
    look(starts, root, skip)    the same for given files and folders, with names from root on; nothing under skip is looked at

The checks of a run go by the path of a file. A file with a second name is changed through either, so the owner is told.
Nothing is changed and nothing is stopped.
"""
import os
import stat
import time

SECONDS = 10   # a project may hold any number of files: the look ends here, and says so
SHOWN = 20     # files named; the rest are counted


def notes(guard, own, areas):
    import commit
    import project
    root, lab, app = project.ROOT, project.LAB, os.path.realpath(project.APP)
    code, common, _ = commit.git("rev-parse", "--git-common-dir")   # in a linked worktree the repository lies elsewhere
    git = os.path.join(root, os.fsdecode(common).rstrip("\n") if code == 0 else ".git")
    # the owner's and the guarded files first: a look that stops early has seen them
    top = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "research-lab")   # as server.guard_home, which would make it
    starts = [own, os.path.join(top, "labmcp"), os.path.join(top, "guard"), *guard.STANDING_HOME, *(os.path.join(git, p) for p in ("config", "hooks"))]
    starts += [p for p in [os.path.join(lab, p) for p in (*guard.STANDING, "lab", "tools", os.path.join("state", "lab_home"))] + [os.path.join(root, p) for p in guard.STANDING_ROOT] if project.inside(p, root)]
    if not (guard.same(app, root) and project.config().get("lab_is_project") is True):   # as guard.program_refusal
        starts.append(app)
    starts += [p for p in (os.path.join(lab, a) for a in areas) if project.inside(p, root)]   # an area that is a link out of the project is not followed
    # git and uv make hard links of their own there (a clone's objects, installed packages), by the thousand
    return look([os.path.realpath(p) for p in starts], root, [os.path.join(app, ".git"), os.path.join(app, ".venv"), os.path.join(root, ".claude", "worktrees"), os.path.join(root, ".lab-work")])


def look(starts, root, skip=()):
    name = lambda p: repr(os.path.relpath(p, root) if p.startswith(root + os.sep) else p)  # noqa: E731  repr: a name with a line break stays on its line
    found, shut, seen, out, end = {}, [], set(skip), [], time.monotonic() + SECONDS
    todo = list(reversed(starts))
    while todo:
        if time.monotonic() > end:
            out.append(f"the look for hard links stopped after {SECONDS} seconds, before {name(todo[-1])}; files not looked at may have a second name")
            break
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        try:
            st = os.lstat(p)   # a link in a folder is not followed
            if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
                found.setdefault((st.st_dev, st.st_ino), (st.st_nlink, []))[1].append(p)
            elif stat.S_ISDIR(st.st_mode):
                with os.scandir(p) as it:
                    for e in it:
                        todo.append(e.path)
                        if time.monotonic() > end:   # one folder may hold a million files
                            break
        except (FileNotFoundError, NotADirectoryError):   # not in every project, or gone since
            pass
        except OSError:
            shut.append(p)
    if shut:
        out.append(f"{name(shut[0])} could not be read" + (f", nor could {len(shut) - 1} more" if shut[1:] else "") + ", so no hard link was looked for there")
    files = []
    for n, paths in list(found.values())[:SHOWN]:
        files.append(f"hard link: {', '.join(map(name, paths))}: one file with {n} names" + (f", {n - len(paths)} of them not in the folders looked at" if n > len(paths) else ""))
    if len(found) > SHOWN:
        files.append(f"hard link: {len(found) - SHOWN} more files have a second name")
    if found:
        files.append("a change through one name of such a file changes it under every name, also where agents may not write it: read it, then copy it over itself (cp -p FILE FILE.new && mv FILE.new FILE)")
    return files + out
