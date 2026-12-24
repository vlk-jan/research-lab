"""Several proposed commits that wait in order, for tools/commit.py: commit.json holds the proposal and, under "next",
the ones that follow it. The owner commits each on the page; the next one then takes the form, with no agent turn between.

subject(message)    the message's subject as git gives it, for the page and `commit.py status`
read(d)             commit.json as the page, the queue and a commit use it: every value of the type they expect
norm(name)          a name of --include as the Lab compares it, or None for a spelling it does not take
put(d, p, after)    store p as the proposal (withdrawing the series), or with after behind the ones that wait; a refusal in words, or None
advance(d, new)     after a commit of the proposal: the first that waits becomes the proposal, made at the new head new
after(new, had, p)  once commit.json is written: the Builder and "needs you" again for the proposal p that came up, or close it
"""
import os
import re
import time

import cast
import project

LIMIT = 10


def norm(name):
    """From the top of the repository, with no ./, // or .. left, and through a link inside the project by the folder it
    reaches; a folder keeps its closing /. None when absolute, empty, or outside the repository."""
    import commit   # commit.py imports this file
    if not isinstance(name, str) or not name.strip() or "\0" in name or os.path.isabs(name):
        return None
    n = os.path.normpath(name)
    if n == "." or n == ".." or n.startswith("../"):
        return None
    root = os.path.realpath(commit.ROOT)
    folder = name.endswith("/")   # named as a folder: a link is followed to the folder it is
    up = os.path.realpath(os.path.join(root, n if folder else os.path.dirname(n)))
    if project.inside(up, root):   # else the link itself (the last part) stays a name of its own: git tracks it as one file
        n = os.path.relpath(up if folder else os.path.join(up, os.path.basename(n)), root)
    return n + ("/" if name.endswith("/") else "")


def folds(root):
    """Does the volume of the repository ignore letter case? Then its .git answers to .GIT too."""
    return os.path.lexists(os.path.join(root, ".GIT"))


def under(path, name, fold=False):
    if fold:
        path, name = path.casefold(), name.casefold()
    return path == name or path.startswith(name.rstrip("/") + "/")


def subject(message):
    """The subject git gives the message (log --format=%s): its first paragraph, the lines joined by a space."""
    return " ".join(x.rstrip() for x in re.split(r"\n[ \t]*\n", message.strip())[0].split("\n")) or "(no message)"


def fit(e):
    """One proposal as written by an agent, with each value checked, or None when it cannot be used."""
    if not isinstance(e, dict) or not isinstance(e.get("message"), str):
        return None
    t = e.get("t")
    if not isinstance(t, (int, float)) or isinstance(t, bool) or not 0 < t < 1e10:   # a time the page can print: the range refuses nan, inf and a whole number too large for a float, with nothing converted
        return None
    inc = e.get("include")
    inc = [n for n in map(norm, inc) if n] if isinstance(inc, list) and inc else None   # a list with no usable name names nothing
    text = lambda k: e[k] if isinstance(e.get(k), str) else None  # noqa: E731
    bf = e.get("builder_files")
    # one kind of line end, as git reads it; another line or page separator or control character would end a line on the page only
    msg = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]", " ", e["message"].replace("\r\n", "\n").replace("\r", "\n"))
    return dict(e, t=t, message=msg, include=inc, by=e.get("by") if isinstance(e.get("by"), str) and e.get("by") in cast.registry() else "worker", group=text("group"),
                head=text("head"), builder_run=text("builder_run"), builder_files=[x for x in bf if isinstance(x, str)] if isinstance(bf, list) else [])


def read(d):
    """dict(proposal (or None), next (the ones that wait, at most LIMIT - 1), unread (how many waiting entries cannot be
    used, said on the page), over (how many usable ones stand beyond the limit: left out, and said on the page),
    last_commit (or None), commits (the ones made from the page), withdrawn (a list), proposed_days (days as words), daily (its day and run, the words of each that is one)).
    commit.json is written by agents: nothing in it is taken on trust."""
    nxt = d.get("next") if isinstance(d.get("next"), list) else []
    good = [e for e in map(fit, nxt) if e and e["include"]]
    commit = lambda c: isinstance(c, dict) and isinstance(c.get("hash"), str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", c["hash"])  # noqa: E731   handed to git: a commit id, never an option or a null byte
    last = d.get("last_commit")
    done = d.get("commits") if isinstance(d.get("commits"), list) else []
    days = d.get("proposed_days") if isinstance(d.get("proposed_days"), list) else []
    return dict(commits=[c for c in done if commit(c)], proposal=fit(d.get("proposal")), next=good[:LIMIT - 1], unread=len(nxt) - len(good), over=max(0, len(good) - (LIMIT - 1)),
                last_commit=last if commit(last) else None, withdrawn=d.get("withdrawn") if isinstance(d.get("withdrawn"), list) else [],
                proposed_days=[x for x in days if isinstance(x, str)], daily={k: v for k, v in (d.get("daily") if isinstance(d.get("daily"), dict) else {}).items() if k in ("day", "run") and isinstance(v, str)})


def over_text(n):
    """The one sentence of the page and of `commit.py status` about proposals beyond the limit; put() never stores one."""
    return (f"{n} more proposal{'s were' if n != 1 else ' was'} written behind these, beyond the {LIMIT - 1} that can wait at once: "
            f"{'they are' if n != 1 else 'it is'} left out and will not come up, so propose {'them' if n != 1 else 'it'} again once these are committed.")


def overlap(a, b, fold=False):
    return under(a, b, fold) or under(b, a, fold)


def put(d, p, after):
    if after and not p.get("include"):
        return "a series of commits needs every proposal in it to name its files with --include; nothing was proposed"
    now = p.get("t") or time.time()
    r = read(d)
    if after and r["proposal"]:
        series = [r["proposal"]] + r["next"]
        # a proposal without files named ticks every file that is not amber, so a series needs every file named
        if not all(e["include"] for e in series):
            return "a series of commits needs every proposal in it to name its files with --include, also the one the owner sees now; nothing was proposed"
        if len(series) + 1 > LIMIT:
            return f"at most {LIMIT} proposals wait at once; nothing was proposed"
        import commit
        fold = folds(commit.ROOT)
        both = sorted({x for e in series for x in e["include"] for y in p["include"] if overlap(x, y, fold)})
        if both:
            return "a file has one content, so it cannot go into two commits of a series: put that file into one commit (" + ", ".join(both[:10]) + "); nothing was proposed"
        d["next"] = r["next"] + [p]
        return None
    gone = [e for e in [d.get("proposal")] + (d.get("next") if isinstance(d.get("next"), list) else []) if isinstance(e, dict)]
    if gone:   # a plain proposal withdraws the whole series
        d["withdrawn"] = (r["withdrawn"] + [dict(e, replaced=now) for e in gone])[-20:]
    d.pop("next", None)
    d["proposal"] = p
    return None


def advance(d, new):
    good = read(d)["next"]
    d.pop("next", None)
    if not good:
        return None
    d["proposal"] = dict(good[0], head=new)   # made at the commit just made: the branch has not moved since
    if good[1:]:
        d["next"] = good[1:]
    return d["proposal"]


def after(new, had, p):
    import commit   # commit.py imports this file
    if p:
        commit.came_up(p)
    elif had:
        commit.item_close(f"The owner committed it on the commit page as {new[:7]}.")
