"""The papers of a project in the Lab: one folder per paper under lab.json's papers_dir (default papers/), each with its
main.tex, and a page for each (/paper/<name>) that shows what the Lab knows about the folder, with a mark when
main.pdf is older than its sources.

    row(rel)        ("Paper" or "Note on", name) of the first such row in the head of a page under pages/papers, or None
    folders()       (name, folder) of each folder under papers_dir that holds a main.tex
    papers()        (name, folder or None, status page or None, [notes]) of each paper: the folders and the names of `Paper:` rows,
                    only those in lab.json's papers list when it has one
    files(folder)   (path in the folder, mtime) of its files, and whether the listing was cut at LIMIT entries
    stale(folder)   (name, mtime) of the newest source when main.pdf is older than it, else None
    log_facts(folder)  page count, error lines, undefined citations and last lines of main.log; None without one, {} when unread
    page(name)      the page of one paper, or None when there is no such paper
    pdf(name)       the path of the paper's main.pdf that the server sends (/paper/<name>/main.pdf), or None
    read(full)      the bytes of such a main.pdf, read without following a link put in since (the server's read_inside), or None

The dashboard uses the existing paper page, notes and research index. Build details are escaped plain text. A name from an address is only compared
with the names listed; a folder or file that leads out of the papers folder is left out. The status page an
agent writes is rendered like any page, below the Lab's own facts: the page whose head holds `Paper: <name>`, or else
pages/papers/<name>.md or pages/papers/<name>/index.md; a page whose head holds `Note on: <name>` is a note of the paper.
A `Paper:` row with no folder of its name declares a paper with no folder yet. The functions of the server are reached through the module `server`, which imports this one.
"""
import html
import json
import os
import re
import shutil
from html.parser import HTMLParser
from itertools import islice

from dates import eu_when

E = html.escape
DIR = "papers"   # status pages stay under pages/papers even when the source folder moves
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
LIMIT = 1000   # entries looked at in one folder: a huge or deep folder cannot stall the page
TAIL = 200000   # bytes read from the end of main.log: a huge log cannot stall the page; the end holds the outcome
ERROR = re.compile(r"!|\S[^:]*:\d+: ")   # "! ...", "!pdfTeX error: ..." or, under -file-line-error, "./main.tex:12: ..."
ROW = re.compile(r"(\*{0,2}|`)(Paper|Note on)(?:\1:|:\1)[ \t]+(.+)")   # plain or matching emphasis/code marks around the label
SOURCES = (".tex", ".bib", ".sty", ".cls", ".bst", ".pdf", ".png", ".jpg", ".jpeg", ".svg", ".eps")


def S():
    import server
    return server


def tex_program(tool):
    """Use the Lab's child PATH. A program outside the project may itself link back into it."""
    sv = S()
    found = shutil.which(tool, path=sv.child_env()["PATH"])
    if found and os.path.isabs(found) and not sv.guard_module().may_be(found, sv.ROOT):
        return found


def base():
    return os.path.join(S().ROOT, S().project.config().get("papers_dir", DIR))


def row(rel):
    sv = S()
    full = os.path.join(sv.PAGES, rel)
    if not sv.inside(full, sv.PAGES):
        return None
    data = sv.read_inside(os.path.realpath(full), sv.PAGES, head=80000)
    return row_text(data.decode("utf-8", "replace")) if data else None


def _unmark(value):
    for marker in ("**", "*", "`"):
        if value.startswith(marker) and value.endswith(marker):
            return value[len(marker):-len(marker)].strip()
    return value


def row_text(text):
    """Only an actual row in the page head, never a later section or a fenced example."""
    fence = ""
    comment = False
    lines = text[:20000].splitlines()
    for i, line in enumerate(lines):
        if comment:
            comment = "-->" not in line.rsplit("<!--", 1)[-1]
            continue
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", line):
                fence = ""
            continue
        if start := re.match(r" {0,3}(```+|~~~+)", line):
            fence = start[1]
            continue
        if line.startswith(("    ", "\t")):
            continue
        if "<!--" in line:
            comment = "-->" not in line.rsplit("<!--", 1)[1]
            continue
        if re.match(r" {0,3}##[ \t]+", line):
            break
        line = line.strip()
        m = ROW.fullmatch(line) or ROW.fullmatch(_unmark(line))
        if not m or (i + 1 < len(lines) and re.fullmatch(r" {0,3}(?:=+|-+)\s*", lines[i + 1])):
            continue
        v = _unmark(m[3])
        if NAME.fullmatch(v) and not v.endswith(".") and ".." not in v:
            return m[2], v
    return None


def folders():
    sv, b = S(), base()
    if not sv.inside(b, sv.ROOT) or not os.path.isdir(b):
        return []
    out = []
    try:
        with os.scandir(b) as it:
            names = sorted(e.name for e in islice(it, LIMIT))
    except OSError:
        return []
    for n in names:
        tex = os.path.join(b, n, "main.tex")   # realpath of the file also follows a folder that is a link
        # the folder too: a link to a folder outside whose main.tex links back in is not a paper
        if not NAME.fullmatch(n) or not sv.inside(os.path.join(b, n), b) or not sv.inside(tex, b) or not os.path.isfile(tex):
            continue
        out.append((n, os.path.join(b, n)))
    return out


def papers():
    sv, fs = S(), dict(folders())
    d = os.path.join(sv.PAGES, DIR)
    try:
        ns = sorted(os.listdir(d)) if os.path.isdir(d) else []
    except OSError:
        ns = []
    rels = [f"{DIR}/{n}" if n.endswith(".md") else f"{DIR}/{n}/index.md" for n in ns[:LIMIT] if n != "index.md" and not n.startswith(".")]
    rows = {r: row(r) for r in rels if sv.inside(os.path.join(sv.PAGES, r), sv.PAGES) and os.path.isfile(os.path.join(sv.PAGES, r))}
    names = set(fs) | {v[1] for v in rows.values() if v and v[0] == "Paper"}   # a declared name is only compared, never made a path
    reg = sv.project.config().get("papers")
    out = []
    for n in sorted(names & set(reg) if reg is not None else names):
        own = [r for r in rows if rows[r] == ("Paper", n)]
        # the first page whose row names the paper; only without one, a page of the folder's name that has no row of its own
        rel = own[0] if own else next((r for r in (f"{DIR}/{n}.md", f"{DIR}/{n}/index.md") if n in fs and r in rows and not rows[r]), None)
        out.append((n, fs.get(n), rel, own[1:] + [r for r in rows if rows[r] == ("Note on", n)]))
    return out


def files(folder):
    sv, b = S(), base()
    out, todo, n = [], [""], 0
    pdf = os.path.join(folder, "main.pdf")
    try:   # read by its name, so that a cut listing still has it
        if sv.inside(pdf, b) and os.path.isfile(pdf):
            out.append(("main.pdf", os.stat(pdf).st_mtime))
    except OSError:
        pass
    while todo and n < LIMIT:
        sub = todo.pop()
        try:   # a folder that cannot be read, or a file that vanishes during a build, is left out, not a failed page
            with os.scandir(os.path.join(folder, sub)) as it:
                for e in islice(it, LIMIT - n):
                    n += 1
                    rel, full = os.path.join(sub, e.name), os.path.join(folder, sub, e.name)
                    if rel == "main.pdf" or not sv.inside(full, b):   # every entry: a link anywhere on the way may lead out
                        continue
                    if e.is_dir(follow_symlinks=False):   # a linked folder is not walked: no loops
                        todo.append(rel)
                    else:
                        try:   # a link in a loop, or a file gone since the listing
                            if e.is_file():
                                out.append((rel, os.stat(full).st_mtime))
                        except OSError:
                            pass
        except OSError:
            continue
    return out, n >= LIMIT


def stale(folder, fs=None):
    fs = dict(files(folder)[0]) if fs is None else fs
    # ponytail: sources by extension; the exact input list of a build (main.fls) comes later
    src = [(t, r) for r, t in fs.items() if r != "main.pdf" and r.lower().endswith(SOURCES)]
    if "main.pdf" not in fs or not src or max(src)[0] <= fs["main.pdf"]:
        return None
    t, r = max(src)
    return r, t


def log_facts(folder):
    full = os.path.join(folder, "main.log")
    if not os.path.lexists(full):
        return None
    b = read(full, TAIL)
    if b is None:
        return {}
    lines = b.decode("utf-8", "replace").splitlines()
    flat = "".join(lines)   # TeX breaks log lines at 79 characters
    pages = re.findall(r"Output written on .{0,200}?\((\d+) pages?,", flat)
    return {"pages": pages[-1] if pages else None, "errors": [l for l in lines if ERROR.match(l)],
            "cites": flat.count("LaTeX Warning: Citation"), "tail": lines[-40:]}


class _References(HTMLParser):
    """Match actual links in the scrubbed status page against known local routes."""
    def __init__(self, body):
        super().__init__()
        self.paths = set()
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith("/"):
                self.paths.add(re.split(r"[?#]", href, 1)[0])


def _cards(heading, rows):
    if not rows:
        return ""
    links = "".join(f'<a href="{E(url)}"><b>{E(title)}</b><span>{E(state)}</span></a>' for url, title, state in rows)
    return f'<section class="paper-links"><h2>{heading}</h2><div>{links}</div></section>'


def _related(name, notes, body):
    sv = S()
    paths = _References(body).paths
    linked, experiments, investigations = set(), [], []
    for item in sv.exp_index().values():
        url = sv.path_url(item["url"])
        direct = url in paths or (url.endswith("/index.md") and url.removesuffix("index.md") in paths)
        if item.get("paper") != name and not direct:
            continue
        linked.update((item.get("line"), item.get("also")))   # confirmed links, never a proposed placement
        state = sv.STATE_WORDS[item["state"]]
        live = item.get("sline") or ""
        if live == "partial result" or live.startswith(("withdrawn: ", "ended: ", "running until ", "stuck: ")) or (live and item["state"] == "ready"):
            state = live
        experiments.append((url, item["title"], state))
    for line in sv.lines.load()["lines"]:
        lid = line["id"]
        if not isinstance(lid, str) or not re.fullmatch(r"[a-z0-9-]+", lid):
            continue
        url = "/line/" + lid
        inv = sv.inv_read(lid)
        attached = inv and (sv.path_url("/" + inv["rel"]) in paths or row_text(inv["text"]) == ("Paper", name))
        if lid in linked or url in paths or attached:
            investigations.append((url, line["title"], sv.inv_status_word(line)))
    cards = [(sv.path_url("/" + rel), sv.title_of(os.path.join(sv.PAGES, rel)), rel[len(DIR) + 1:]) for rel in notes]
    return _cards("Investigations", investigations) + _cards("Experiments", experiments) + _cards("Notes", cards)


def _status(body):
    """Keep the original markup, including heading ids and checkboxes, in agent boxes. Move whole sections only."""
    sv = S()
    title, rest = sv.title_split(body)
    first, later = [], []
    dest = first
    for part in sv.agent_parts(rest):
        if re.match(r"<h2\b", part):
            heading = html.unescape(re.sub("<[^>]+>", "", part)).strip().casefold()
            dest = first if re.search(r"\b(status|open questions?|checklist|before submission|owner[’']?s? decisions?|text edits?|text to address|(?:data|experiments) (?:still )?needed)\b", heading) else later
        dest.append(part)
    return title, sv.agent_box("".join(first)), sv.agent_box("".join(later)) if later else ""


def page(name):
    sv = S()
    p = next((p for p in papers() if p[0] == name), None) if NAME.fullmatch(name) else None
    if not p:
        return None
    _, folder, rel, notes = p
    fs, cut = files(folder) if folder else ([], False)
    fs = dict(fs)
    st = stale(folder, fs)
    source = E(sv.project.config().get("papers_dir", DIR).rstrip("/"))
    head = f"No folder {source}/{E(name)} yet." if not folder else (f"main.pdf of {E(eu_when(fs['main.pdf']))}" + (" " + sv.pill_raw("warn", f"older than {st[0]}, changed {eu_when(st[1])}") if st else "") + "."
            + (f' <a href="/paper/{name}/main.pdf" target="_blank">Open the PDF</a>' if pdf(name) else " A linked PDF is not served." if os.path.islink(os.path.join(folder, "main.pdf")) else "") if "main.pdf" in fs else "main.pdf is a link. A linked PDF is not served." if os.path.islink(os.path.join(folder, "main.pdf")) else f"No main.pdf in {source}/{E(name)} yet.")
    li = "".join(f"<li>{E(r)} <span class=\"muted\">{E(eu_when(t))}</span></li>" for r, t in sorted(fs.items()))
    lf = log_facts(folder) if folder else None
    det = f'<details><summary>{len(fs)} files in {source}/{E(name)}{f" (only the first {LIMIT} entries were looked at)" if cut else ""}</summary><ul>{li}</ul></details>' if folder else ""
    summary = "" if lf is None else '<p class="muted">main.log could not be read.</p>'
    log = ""
    if lf:
        when = f' · {E(eu_when(fs["main.log"]))}' if "main.log" in fs else ""
        summary = (f'<p><b>Last build log</b>{when}<br>main.log: pages {E(lf["pages"] or "not written")}, '
                   f'errors {len(lf["errors"])}, undefined citations {lf["cites"]}.</p>')
        errors = f'<pre>{E(chr(10).join(lf["errors"]))}</pre>' if lf["errors"] else ""
        log = f'<details><summary>The end of main.log</summary>{errors}<pre>{E(chr(10).join(lf["tail"]))}</pre></details>'
    title, heading, body, later, toc = name, "", "", "", ()
    status = f'<p class="muted">No status page yet: a page under pages/{DIR} with the row <code>Paper: {E(name)}</code> in its head, such as pages/{DIR}/{E(name)}.md.</p>'
    if rel:
        try:
            body, toc, title = sv.render_md(rel)
            heading, status, later = _status(body)
            if later:
                ids = re.findall(r'<h[1-6]\b[^>]*? id="([^"]*)"', status + later)
                order = {html.unescape(key): i for i, key in enumerate(ids)}
                toc = sorted(toc, key=lambda pair: order.get(pair[0], len(order)))
        except (OSError, UnicodeDecodeError, ValueError):
            status = '<p class="muted">The status page could not be read as text.</p>'
    heading = heading or f"<h1>{E(title)}</h1>"
    related = _related(name, notes, body)
    md = "<script>window.NB_MD = " + json.dumps(rel).replace("<", "\\u003c") + ";</script>" if rel else ""   # the status page's own path, for the advisors (app.js owlPage)
    return sv.shell(title, f"/paper/{name}", f'<article class="prose">{heading}<div class="paper-build"><p>{head}</p>{summary}</div>'
                    f'{status}{related}{later}{det}{log}</article>', toc, md)


def pdf(name):
    p = next((p for p in papers() if p[0] == name), None) if NAME.fullmatch(name) else None
    full = p and p[1] and os.path.join(p[1], "main.pdf")   # a paper with no folder yet has no PDF
    return full if full and S().inside(full, base()) and os.path.isfile(full) and not os.path.islink(full) else None   # the folder or main.pdf may be a link out; read() refuses a linked main.pdf


def read(full, tail=0):
    # A paper or the whole source directory may have been swapped for a link since listing.
    b = os.path.realpath(base())
    return S().read_inside(full, b, tail) if S().inside(b, S().ROOT) else None
