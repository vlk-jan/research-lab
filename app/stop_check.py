"""The Stop, SubagentStop and PostToolUse hook of a run of the Lab: an agent about to end with something missing is
told once what it is, and goes on; after Write or Edit on a page of the Lab, broken links, plain SVG pictures and page
hygiene problems are named at once. It only advises, so it fails open: whatever goes wrong, the run goes on or ends as
before. The gates are the server's.

    python3 app/stop_check.py <top of the project> <Lab folder from there> <the guard's notes file> <the app's folder> [<the Hand's checkout>]

The app's folder is given for its pictures (ASSETS): a run is handed a copy of this file that stands without them.

A Hand with a checkout of its own writes its pages there: they are the ones checked, and a page or picture that only the
project's own pages folder has (SHARED) counts as there, since the checkout starts without the uncommitted ones.

    missing(d, notes)    what the agent of this Stop or SubagentStop call still owes, as sentences
    review(cid, rid)     a reviewer: the ruling of this run, the note for the owner, the Librarian's notes
    pages(since)         a Hand: what the Lab's page check finds in the pages changed since the run started
    page_problems(path)  a single page just written or edited: links, pictures, SVG figures and page hygiene
"""
import json
import os
import re
import signal
import stat
import sys
import urllib.parse

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")   # the app's own pictures, only looked up
SHARED = []   # the project's pages folder, when the run works in a checkout
MAX_PAGE = 1024 * 1024   # 1 MB: skip large files so the PostToolUse hook stays fast
SVG_LIMIT = 512 * 1024   # same limit as app/figembed.py
LINK = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
SVG_LINE = re.compile(r"^!\[[^\]\n]*\]\(([^)\s\"#?\\]+\.svg)\)[ \t]*$", re.I)


def _timeout(*_):
    raise TimeoutError()


def _strip_code(text):
    text = re.sub(r"^(```|~~~).*?^\1[^\n]*$", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.M | re.S)
    return re.sub(r"`[^`\n]+`", "", text)


def _inside(path, folder):
    real, base = os.path.realpath(path), os.path.realpath(folder)
    return real == base or real.startswith(base + os.sep)


def _link_exists(target, pages_dir, assets_dir):
    if not _inside(target, pages_dir):
        return False
    if os.path.exists(target):
        return True
    own_assets = os.path.join(pages_dir, "assets")
    if _inside(target, own_assets):
        in_app = os.path.join(assets_dir, os.path.relpath(os.path.realpath(target), os.path.realpath(own_assets)))
        return _inside(in_app, assets_dir) and os.path.exists(in_app)
    return False


def _svg_embeddable(line, dest, target, folder):
    if dest.startswith("/") or not SVG_LINE.fullmatch(line) or not _inside(target, folder) or os.path.islink(target):
        return False
    try:
        st = os.stat(target)
        if not stat.S_ISREG(st.st_mode) or st.st_size > SVG_LIMIT:
            return False
        with open(target, "rb") as f:
            svg = f.read(SVG_LIMIT + 1).decode("utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return False
    return "\n" not in svg and svg.startswith("<svg")


def review(cid, rid):
    import cast
    import ownernote
    from project import LABREL, STATE
    # ponytail: the reviewers of one turn share its secret, so a second run of one reviewer there is taken as recorded by the first
    rows = [r for r in cast.log_read(cid) if str(r.get("via")).partition(":")[2] == rid]
    out = []
    if not any(r.get("status") in ("failed", "waiting") for r in rows):   # he said why there is no ruling
        ruled = [r for r in rows if r.get("ended") and (r.get("ruling") or cid == "steward")]   # her brief closes with no ruling
        if not ruled:
            out.append(f"No ruling is recorded for this run. Close your entry as your brief says, with `python3 {LABREL}/tools/work.py done \"<name>\" --who {cid}`"
                       + ("" if cid == "steward" else " --ruling, --reason, --verdict, --effect, --todo and --level") + "; if the job cannot be done, use `fail` and say why in --note.")
        elif cid != "steward" and not any(ownernote.of(r, STATE) for r in ruled):
            out.append("The ruling has no note for the owner: record it again with the same --ruling, --reason and --page (and the Judge's --blocking and --to-fix), "
                       f"and with --verdict, --effect, --todo and --level (`python3 {LABREL}/tools/ownernote.py check` says what a note may hold).")
    if cid == "citations":
        import library
        out += library.problems()
    return out


def pages(since):
    import ask
    import project
    changed = {os.path.relpath(p, project.PAGES) for d, _, names in os.walk(project.PAGES) for p in (os.path.join(d, n) for n in names)
               if p.endswith(".md") and os.lstat(p).st_mtime >= since}
    if not changed:
        return []
    if SHARED:   # the running Lab checks the project's pages
        return [x for p in sorted(changed) for x in page_problems(os.path.join(project.PAGES, p))]
    d = ask.call("/api/pagecheck", dict(state=project.STATE), timeout=90, at=int(os.environ["LAB_PORT"]))   # `lab check`, run by the Lab
    return [ln for ln in d.get("out", "").splitlines() if (m := re.match(r"(?:BROKEN LINK in|MISSING PICTURE in|BROKEN FIGURE in|FAIL) (.+?):", ln)) and m[1] in changed]


def missing(d, notes):
    import cast
    agent = str(d.get("agent_type") or "").strip().casefold()   # none: the chat of the Archmage
    c = next((c for c in cast.registry().values() if agent and str(c.get("subagent")).casefold() == agent), {})
    if c.get("kind") == "reviewer":
        rid = os.environ.get("LAB_CALLER", "").partition(".")[0]   # the run, as the rows of its log name it
        return review(c["id"], rid) if rid else []
    if agent == "hand":
        return pages(os.path.getmtime(notes.removesuffix(".jsonl") + ".settings.json"))   # written as the run started
    return []


def page_problems(path):
    """Fast, read-only, in-process check of one Markdown page under project.PAGES (stdlib + tools only)."""
    import project
    if not path or not path.endswith(".md") or os.path.islink(path):
        return []
    pages_dir = os.path.realpath(project.PAGES)
    real = os.path.realpath(path)
    if not real.startswith(pages_dir + os.sep):   # refuse anything outside PAGES, including symlinks escaping it
        return []
    try:
        fd = os.open(real, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return []
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_PAGE:
            return []
        with open(fd, "rb", closefd=False) as f:
            text = f.read(MAX_PAGE + 1).decode("utf-8", "replace")
    except OSError:
        return []
    finally:
        os.close(fd)
    if len(text.encode("utf-8")) > MAX_PAGE:
        return []
    rel = os.path.relpath(real, pages_dir).replace(os.sep, "/")
    folder = os.path.dirname(real)
    tops = [pages_dir, *SHARED]
    at = lambda top, p: os.path.join(top, os.path.relpath(p, pages_dir))  # noqa: E731
    clean = _strip_code(text)
    out = []
    for line in clean.splitlines():
        for m in LINK.finditer(line):
            bang, dest = m.group(1), m.group(3).strip("<>").split("#", 1)[0].split("?", 1)[0]
            if not dest or re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", dest):
                continue
            if dest.startswith("/"):
                top = dest.split("/")[1]
                if not bang and top != "assets" and not dest.lower().endswith(".md") and not any(os.path.exists(os.path.join(t, top)) for t in tops):
                    continue   # app route (/cast, /machines, /paper/...)
                target = os.path.normpath(os.path.join(pages_dir, urllib.parse.unquote(dest.lstrip("/"))))
            else:
                target = os.path.normpath(os.path.join(folder, urllib.parse.unquote(dest)))
            found = next((t for t in tops if _link_exists(at(t, target), t, ASSETS)), None)
            if found is None:
                out.append(f"{'MISSING PICTURE' if bang else 'BROKEN LINK'} in {rel}: {dest}")
            elif bang and dest.lower().endswith(".svg") and not dest.startswith("/assets/") and not _svg_embeddable(line, dest, at(found, target), at(found, folder)):
                out.append(f"BROKEN FIGURE in {rel}: {dest}: an SVG shown as a picture loses the Lab's colours or is not drawn; "
                           "put ![caption](fig/<name>.svg) on a line of its own, with the one-line SVG file in the page's folder")
    for m in re.finditer(r'^--8<--\s+"([^"]+)"\s*$', clean, re.M):
        incs = [(os.path.normpath(os.path.join(t, m.group(1))), t) for t in tops]
        if not any(_inside(inc, t) and os.path.isfile(inc) for inc, t in incs):
            out.append(f"BROKEN INCLUDE in {rel}: {m.group(1)}")
    if rel.startswith("library/") and rel != "library/index.md":
        if rel.count("/") > 1:
            out.append(f"{rel}: a Library note belongs directly in pages/library/, not in a subfolder")
        else:
            import library
            out.extend(p for p in library.problems() if p.startswith(rel + ":"))
    elif rel == "open-items.md" and "```item" in text:
        import chatelaine
        out.extend(f"open-items.md: {p}" for p in chatelaine.problems(text))
    elif rel.startswith("investigations/") and rel.count("/") == 1 and rel != "investigations/index.md":
        import line as lines
        lid = rel[len("investigations/"):-3]
        if lid not in {x["id"] for x in lines.load()["lines"]}:
            out.append(f"{rel}: no investigation of lines.json has the id {lid}, so the page is shown only at its own address")
    elif rel.startswith("experiments/") and rel.endswith("/short.md"):
        if not any(os.path.isfile(os.path.join(at(t, folder), "index.md")) for t in tops):
            out.append(f"{rel}: a short page without a full record (index.md) beside it is shown as a page of its own")
    return list(dict.fromkeys(out))


def main():
    global ASSETS
    root, labrel, notes, app = sys.argv[1:5]
    ASSETS = os.path.join(app, "app", "assets")
    os.environ["LAB_DIR"] = os.path.join(root, labrel)
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
    if len(sys.argv) > 5:   # before library.py takes the folder from there
        import project
        SHARED[:] = [os.path.realpath(project.PAGES)]
        project.PAGES = os.path.join(sys.argv[5], labrel, "pages")
    d = json.load(sys.stdin)
    event = d.get("hook_event_name")
    if event == "PostToolUse":
        if hasattr(signal, "alarm"):
            signal.signal(signal.SIGALRM, _timeout)
            signal.alarm(5)   # strict in-process guard matching the hook timeout
        inp = d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
        raw = inp.get("file_path") or inp.get("path")
        if not isinstance(raw, str) or not raw.strip():
            return
        full = raw if os.path.isabs(raw) else os.path.join(str(d.get("cwd") or root), raw)
        out = page_problems(full)
        if out:
            print(json.dumps(dict(hookSpecificOutput=dict(
                hookEventName="PostToolUse",
                additionalContext="Page check on the file you just wrote:\n" + "\n".join("- " + x for x in out),
            ))))
        return
    # told already; or the agent only waits for its background work, which wakes it. Only Stop: a helper's list is the whole session's
    if d.get("stop_hook_active") or event == "Stop" and d.get("background_tasks"):
        return
    out = missing(d, notes)
    if out:
        print(json.dumps(dict(decision="block", reason="Before you end, the Lab finds this missing (you are told once):\n" + "\n".join("- " + x for x in out)
                                                  + "\nThen give your whole final report again: only your last message is read.")))


if __name__ == "__main__":
    try:
        main()
    except BaseException:  # noqa: BLE001  also a sys.exit of a tool: advice that fails holds no run
        pass
