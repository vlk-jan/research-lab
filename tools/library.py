"""The Library: one note per work the Librarian has read, under <Lab folder>/pages/library/.

    python <Lab folder>/tools/library.py check
    python <Lab folder>/tools/library.py found "<the work, as cited>" --does "<what it does that we thought was new>" [--note <its note in the Library>] [--page <our page that says it is new>]

`check` reads every note and says which are not in the fixed form: the name of the file (first author, year and a
short word, lower case, no decimal point, such as runnalls2007-reduction.md) and the seven sections, in this order:
Citation; How it was read; What it does; What it does not do; Passages relied on; Why it matters to this project;
Which of our pages cite it. It also says which notes the index does not list.

`found` is for the one case that cannot wait: a published work already does what this project thought was new. The
message goes to the Herald marked so that she tells the owner at once (when the Librarian may interrupt; otherwise
it is kept, marked as needing the owner).
"""
import argparse
import json
import os
import re
import sys
import time

import cast
from project import PAGES, STATE

DIR = os.path.join(PAGES, "library")
SECTIONS = ("Citation", "How it was read", "What it does", "What it does not do", "Passages relied on", "Why it matters to this project", "Which of our pages cite it")
NAME = re.compile(r"[a-z][a-z-]*\d{4}[a-z]?(-[a-z0-9]+)+\.md")


def notes():
    return sorted(f for f in os.listdir(DIR) if f.endswith(".md") and f != "index.md") if os.path.isdir(DIR) else []


def section(text, name):
    m = re.search(rf"^## +{re.escape(name)}[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


def reading_depth(text):
    how = section(text, "How it was read").lower().strip(' *_"“')
    how = re.sub(r"^[-*+]\s+", "", how).strip("*_")
    how = re.sub(r"^(?:\d{1,2}\.\d{1,2}\.\d{4}|\d{4}-\d\d-\d\d)\s*[:,-]?\s*", "", how)
    how = re.sub(r"^(?:read\s+)?(?:(?:the|a)\s+)?", "", how)
    how = re.sub(r"^\((abstract only|full text|full pdf|fetch summary)\)", r"\1", how)
    how = re.sub(r"\bweb[ -]?fetch\b", "fetch", how)
    # Accept an explicit reading level, never infer it from a mention later in the note.
    levels = {"abstract only": "Abstract only", "full text": "Full text", "full pdf": "Full text",
              "fetch summary": "Fetch summary", "summary of fetch": "Fetch summary"}
    how = re.sub(r"summary of (?:a |the )fetch", "summary of fetch", how)
    matches = re.findall(r"\b(?:" + "|".join(levels) + r")\b", how)
    if matches and how.startswith(matches[0]) and len({levels[m] for m in matches}) == 1 and not re.search(
            r"\b(?:not|unavailable|unread|without|only a summary|full (?:text|pdf) summary|inaccessible)\b", how):
        return levels[matches[0]]
    return "Unknown"


def problems():
    """Sentences about notes that are not in the fixed form."""
    out = []
    try:
        index = open(os.path.join(DIR, "index.md"), encoding="utf-8").read()
    except OSError:
        index = ""; out.append("library/index.md is missing")
    for f in notes():
        text = open(os.path.join(DIR, f), encoding="utf-8").read()
        if not NAME.fullmatch(f):
            out.append(f"library/{f}: the name is not first author, year and a short word (such as runnalls2007-reduction.md)")
        heads = [h.strip() for h in re.findall(r"^## +(.+?)\s*$", text, re.M)]
        missing = [s for s in SECTIONS if s not in heads]
        if missing:
            out.append(f"library/{f}: no section " + ", ".join(f'"{m}"' for m in missing))
        elif [h for h in heads if h in SECTIONS] != list(SECTIONS):
            out.append(f"library/{f}: the sections are not in the fixed order")
        if reading_depth(text) == "Unknown":
            out.append(f'library/{f}: start "How it was read" with "Full text", "Fetch summary" or "Abstract only"')
        if f"({f})" not in index:
            out.append(f"library/{f}: the index does not list it")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="The Library of the Lab.")
    sub = ap.add_subparsers(dest="verb", required=True)
    sub.add_parser("check")
    p = sub.add_parser("found"); p.add_argument("work"); p.add_argument("--does", required=True); p.add_argument("--note", default=None); p.add_argument("--page", default=None)
    a = ap.parse_args()
    if a.verb == "check":
        bad = problems()
        print("\n".join(bad + [f"{len(notes())} note{'s' if len(notes()) != 1 else ''} in the Library, {len(bad)} not in the fixed form"]))
        sys.exit(1 if bad else 0)
    note = os.path.basename(a.note) if a.note else None
    if note and not os.path.isfile(os.path.join(DIR, note)):
        sys.exit(f"There is no note library/{note}. Write the note first, then report the work.")
    import runlog
    import work as worklib
    now = time.time()
    say = (f"A published work already does what we thought was new: {' '.join(a.work.split())[:300]}. What it does: {' '.join(a.does.split())[:600]}"
           + (f" It concerns our page {a.page}." if a.page else ""))
    item = dict(name="Prior work found", kind="agent", where="local", who="citations", status="done", started=now, ended=now, run=cast.new_run(), say=say, urgent=True,
                note=" ".join(a.work.split())[:120], **(dict(link=f"/library/{note}") if note else {}), **(dict(page=a.page) if a.page else {}))
    worklib.read_items()   # a damaged list stops here, before the log has the report
    runlog.send(row=dict(run=item["run"], who="citations", name=item["name"], asked=item["note"], started=now, status="done", result=say, link=item.get("link")))
    with worklib.updating() as items:
        items.append(item); worklib.save(items)
    print("Reported. The Herald tells the owner at once" + ("" if ((cast.registry().get("citations") or {}).get("settings") or {}).get("may_interrupt", True)
                                                             else " as soon as the Librarian may interrupt; until then it is kept, marked as needing the owner") + ".")
