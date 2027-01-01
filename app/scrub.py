"""The raw HTML of a page that agents wrote, written anew from an allowlist.

    scrub(html, base)  the page read with html.parser and written again, never copied: only the tags below, each start tag
                    with its allowed attributes quoted and escaped, every element closed by an end tag of its own, all
                    text escaped, no comment. A tag that is not on the list is shown as text (a placeholder such as
                    <folder> in a sentence stays readable); the elements in GONE go with all they hold.
    safe_id(x)      the id x, or "pg-" + x when the Lab's own page, script or style sheet uses that name
    parts(html)     the top-level pieces of scrubbed HTML (each a whole element or a run of text), or None
    balanced(html)  whether scrubbed HTML, after the server's own edits, is still a run of whole elements

Why this holds: a browser builds from the output exactly the tree written here. No element is written that changes how
the browser reads what follows (script, style, title, textarea, template, select, form controls and the like), and the
rules by which a browser closes or moves elements by itself are followed here first, with explicit end tags: a block
closes an open p and an open heading, li, dt and dd stand only in their list, no a in an a, table parts only in their
table, nothing else directly in a table, tbody or tr, and inside svg only drawing elements (an HTML tag there closes the
svg first). So no markup of an agent can close the box the server puts it in, or keep it open.
"""
import os
import posixpath
import re
import urllib.parse
from html.parser import HTMLParser

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# block elements: each closes an open p and an open heading before it (a browser closes the p itself)
BLOCK = HEADINGS | {"p", "div", "blockquote", "pre", "ul", "ol", "dl", "hr", "figure", "figcaption", "details", "summary", "table"}
INLINE = {"a", "abbr", "b", "br", "cite", "code", "del", "em", "i", "img", "ins", "kbd", "mark", "q", "s", "samp", "small", "span",
          "strong", "sub", "sup", "u", "var", "wbr"}
TABLE = {"caption", "thead", "tbody", "tfoot", "tr", "td", "th"}
HTML = BLOCK | INLINE | TABLE | {"li", "dt", "dd"}
VOID = {"br", "hr", "img", "wbr"}
SVG = {"svg", "g", "defs", "symbol", "use", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan", "title",
       "desc", "clippath", "mask", "lineargradient", "radialgradient", "stop", "pattern", "marker", "image"}
# Elements that go with all they hold: code, style, other documents, form controls whose content is not text of the
# page, and in svg its HTML island and metadata. (Their end tag must come; an unclosed one takes the rest along, as it
# does in a browser, except one of RAW that no end tag of its name follows: scrub() shows it as text.)
GONE = {"script", "style", "template", "iframe", "object", "applet", "frameset", "noscript", "noembed", "noframes", "xmp",
        "textarea", "title", "plaintext", "select", "datalist", "colgroup", "audio", "video", "canvas", "foreignobject", "metadata"}
# of these, the ones whose text a browser reads raw, up to their end tag
RAW = {"script", "style", "textarea", "title", "xmp", "iframe", "noembed", "noframes", "noscript", "plaintext"}
QUIET = {"html", "head", "body", "picture", "embed", "frame", "meta", "link", "base", "param", "source", "track", "keygen", "area", "col",
         # elements of HTML that only group or dress text: their tags go, what they hold stays
         "section", "article", "aside", "header", "footer", "nav", "main", "address", "hgroup", "search", "center", "font", "big",
         "tt", "strike", "nobr", "time", "data", "dfn", "bdi", "bdo", "ruby", "rt", "rp"}  # only the tag goes
EMPTY = {"embed", "frame", "meta", "link", "base", "param", "source", "track", "keygen", "area", "col", "input", "img", "br", "hr", "wbr"}
# the start tags with which a browser leaves svg on its own
BREAKOUT = {"b", "big", "blockquote", "body", "br", "center", "code", "dd", "div", "dl", "dt", "em", "embed", "h1", "h2", "h3", "h4", "h5",
            "h6", "head", "hr", "i", "img", "li", "listing", "menu", "meta", "nobr", "ol", "p", "pre", "ruby", "s", "small", "span",
            "strong", "strike", "sub", "sup", "table", "tt", "u", "ul", "var", "font"}
EDGE = {"table", "td", "th", "caption"}   # where a browser stops looking for an open p, a, li to close
SECTION = {"thead", "tbody", "tfoot"}
GLOBAL_ATTRS = {"class", "id", "title", "lang", "dir", "style", "role", "aria-label", "aria-hidden", "aria-labelledby", "aria-describedby"}
ATTRS = {"a": {"href"}, "img": {"src", "alt", "width", "height"}, "ol": {"start", "reversed", "type"}, "li": {"value"},
         "td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan", "scope"}, "details": {"open"}}
SVG_ATTRS = GLOBAL_ATTRS | {
    "xmlns", "xmlns:xlink", "version", "viewbox", "preserveaspectratio", "width", "height", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy",
    "r", "rx", "ry", "fx", "fy", "d", "points", "transform", "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width",
    "stroke-dasharray", "stroke-dashoffset", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit", "stroke-opacity", "opacity",
    "clip-path", "clip-rule", "clippathunits", "mask", "maskunits", "maskcontentunits", "color", "display", "visibility",
    "font-family", "font-size", "font-weight", "font-style", "font-variant", "text-anchor", "dominant-baseline",
    "alignment-baseline", "baseline-shift", "letter-spacing", "word-spacing", "text-decoration", "writing-mode", "dx", "dy",
    "rotate", "textlength", "lengthadjust", "marker-start", "marker-mid", "marker-end", "markerwidth", "markerheight", "refx",
    "refy", "orient", "markerunits", "gradientunits", "gradienttransform", "spreadmethod", "offset", "stop-color",
    "stop-opacity", "patternunits", "patterncontentunits", "patterntransform", "vector-effect", "shape-rendering",
    "text-rendering", "paint-order", "overflow"}
# the SVG names html.parser gives in lower case, written as a browser has them (and as figure_width reads viewBox)
CAMEL = {x.lower(): x for x in (
    "clipPath", "linearGradient", "radialGradient", "viewBox", "preserveAspectRatio", "clipPathUnits", "maskUnits",
    "maskContentUnits", "textLength", "lengthAdjust", "markerWidth", "markerHeight", "refX", "refY", "markerUnits",
    "gradientUnits", "gradientTransform", "spreadMethod", "patternUnits", "patternContentUnits", "patternTransform")}
REF_ATTRS = {"aria-labelledby", "aria-describedby"}   # lists of ids of the same page
RASTER = re.compile(r"data:image/(?:png|jpe?g|gif|webp|avif|bmp)[;,]", re.I)
CSS_BAD = ("\\", "/*", "@", "{", "}", "<", "expression(", "image-set(", "image(", "element(", "cross-fade(", "attr(", "src(", "paint(", "env(")
LOCAL_URL = re.compile(r"""url\(\s*(['"]?)#([\w:.-]+)\1\s*\)""", re.I)
# Inside a marker, mask, clip path or pattern nothing refers to another of them, as attribute, declaration or <use>: each
# step of such a chain draws the one before as often as it refers to it, and a few KB of them hold a browser for minutes.
RESOURCES = {"marker", "mask", "clippath", "pattern"}
RES_REF = re.compile(r"(-webkit-)?(mask(-image)?|clip-path|marker(-start|-mid|-end)?)")
RES_PAINT = {"fill", "stroke", "filter"}   # there only a plain colour: a pattern filled with another is such a chain too
RES_INHERIT = re.compile(r"url\(|var\(|inherit|unset|revert", re.I)   # and no value read from outside the resource
MAX_DEPTH = 200   # deeper than this a browser may hang elements elsewhere; their tags go

# ---- the names of the Lab's own page: an agent's id never equals one of them
PREFIX = "pg-"
# ids the server writes (app/*.py; tests/test_scrub.py finds any new one) and the prefixes of those it numbers
SERVER_IDS = {
    "all-experiments", "appearance", "approve-box", "arch-s", "arch-shield", "attention", "attention-live", "bar-more", "bar-mt", "cast", "chat-tog",
    "chat-page", "checks", "chk-msg", "claude-models", "cm-builder", "cm-commit", "cm-count", "cm-done", "cm-form", "cm-msg", "cm-push",
    "cm-push-b", "cm-staged", "confirm", "consultations", "cost", "decide", "discuss", "done", "drawer", "drawer-b", "drawer-size",
    "drawer-t", "drawer-tab", "earlier", "exp-approve", "exp-remote-note", "findings", "fl-reason", "guide", "history", "hosts", "instruction",
    "inv-flags", "lab-appearance", "lesson-form", "lesson-in", "lesson-suggestion", "lessons", "lib-n", "lib-none", "lib-q", "links", "listed", "missing", "narrowing-down",
    "nav-all", "nav-exps", "nav-finds", "nav-lib", "nav-lines", "nav-now", "nav-papers", "nav-q", "nc-table", "nc-text", "need", "news-n", "news-s",
    "not-in-one", "notes", "now", "oi-look", "open", "other", "overturn", "owl-sel", "pages", "paper", "pictures", "pp-arch",
    "refresh", "rests", "reviews", "run-record", "settings", "settings-form", "short-status", "side", "sign-out", "summon", "summon-form", "table",
    "taken-back", "taken-by", "text", "threads", "to-confirm", "upd", "where", "who", "working", "ah", "ahv", "full-record", "why",
    "going-on", "how-it-went", "still-open", "what-next", "mains", "advisors", "workers", "reviewers", "voices", "claim", "limit",
    "background", "where-it-was-stated", "why-it-was-taken-back", "term-pop", "objection"}
SERVER_PREFIXES = ("prefs-", "owner=", "finding-", "flag-", "lane-", "obj-", "opt-", "optd-", "round-", "run-", "sr-f-", "tab-", "inv-p", "oi-")
# Of these, the Lab's controls: the ids of elements the owner presses, fills, opens or focuses (button, input, form,
# details, a), those the script finds by id (taken from app.js below) and the names it reads from the address (a drawer,
# an option, the owner's key). No link of an agent names one, on any page; the others are plain anchors, which a link to
# a page the Lab makes itself keeps (tests/test_scrub.py checks the server's markup and app.js against this).
CONTROL_IDS = {"lab-appearance", "all-experiments", "earlier", "taken-back", "full-record", "claude-models", "meta-models", "lesson-form", "summon-form", "settings-form",
               "work", "owl", "archmage", "news", "needs"}
CONTROL_PREFIXES = ("prefs-", "owner=", "adv:", "opt-", "tab-")
# the first part of a path the Lab answers with a page of its own (server.py, do_GET), not one of the pages folder
GENERATED = {"", "briefing", "open-items", "open-items.md", "notation", "flag", "machines", "text", "proof", "look", "proposals", "settings", "manual",
             "line", "finding", "findings", "chat", "commit", "launch", "cast", "search"}
# An element with an id is also a property of window, found where window itself has none: in Chromium only names window
# lacks, by the standard also those of EventTarget and Object. (A name="..." would add properties of document: it is
# never kept, nor any element that takes one.) So: every name the Lab's scripts read from window, and these.
GLOBALS = {"addEventListener", "removeEventListener", "dispatchEvent", "constructor", "hasOwnProperty", "isPrototypeOf",
           "propertyIsEnumerable", "toLocaleString", "toString", "valueOf", "__proto__", "__defineGetter__", "__defineSetter__",
           "__lookupGetter__", "__lookupSetter__", "NB_LOOK", "NB_CHECK", "NB_CAST", "NB_LAB", "LAB_OWNER", "nbTab", "katex",
           "renderMathInElement"}


def _app_names():
    """Ids the style sheet selects and the script looks up or makes, and the names the script reads from window."""
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
    with open(os.path.join(d, "app.css"), encoding="utf-8") as f:
        css = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
    with open(os.path.join(d, "app.js"), encoding="utf-8") as f:
        js = f.read()
    css = {x for sel in re.findall(r"([^{};]*)\{", css) for x in re.findall(r"#([A-Za-z_][\w-]*)", sel)}   # selectors, not colors
    ids = set(re.findall(r"""(?:\$\(|getElementById\()\s*["'`]([\w-]+)""", js))
    ids |= set(re.findall(r"""["'`][^"'`\n]*?(?<![\w&])#([A-Za-z_][\w-]*)""", js))
    ids |= set(re.findall(r"""\.id\s*=\s*["']([\w-]+)""", js)) | set(re.findall(r"""\bid=\\?["']([A-Za-z_][\w-]*)""", js))
    # a bare typeof reads a global only where it asks for a function: any other is a local of the script
    ids |= set(re.findall(r"\b(?:window|self|globalThis)\.([A-Za-z_$][\w$]*)", js)) | set(re.findall(r"""\btypeof\s+([A-Za-z_$][\w$]*)\s*===?\s*["']function["']""", js))
    return ({x for x in ids | css if not x.endswith("-")}, tuple(x for x in ids | css if x.endswith("-")),
            {x for x in ids if not x.endswith("-")})   # the last: those of the script alone


_IDS, _JS_PREFIXES, _JS_IDS = _app_names()
RESERVED = _IDS | SERVER_IDS | GLOBALS | CONTROL_IDS
PREFIXES = SERVER_PREFIXES + _JS_PREFIXES + CONTROL_PREFIXES
CONTROLS = _JS_IDS | GLOBALS | CONTROL_IDS
CONTROL_PREFIXES += _JS_PREFIXES


def safe_id(x):
    """The id an agent's element gets: its own, unless the Lab uses the name (then with "pg-" in front). No name of the
    Lab starts with "pg-", so an id that does stays as it is, and scrubbing twice changes nothing."""
    return PREFIX + x if not x.startswith(PREFIX) and (x in RESERVED or x.startswith(PREFIXES)) else x


def _esc(s, quote=False):
    """s escaped; in text a " too, in a value of an attribute also =. So in the output ' x="' can only be the start of a
    real attribute: the server's own searches for id=" or href=" cannot start inside a value or in text."""
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    return s.replace("=", "&#61;") if quote else s


def _urls(v):
    """v with each url(#id) given the safe id, or None when it holds any other url( (which would load something)."""
    if v.lower().count("url(") != len(LOCAL_URL.findall(v)):
        return None
    return LOCAL_URL.sub(lambda m: f"url(#{safe_id(m.group(2))})", v)


def _style(v, res=False):
    """The declarations of a style attribute that can load nothing: no url( but to an element of the page, no
    image-set(, @, expression(, backslash or comment. Position and size stay: the box of the page holds them (app.css)."""
    decls, cur, q, depth = [], "", "", 0
    for c in v:
        if q:
            q = "" if c == q else q
        elif c in "'\"":
            q = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        if c == ";" and not q and depth <= 0:
            decls.append(cur); cur = ""
        else:
            cur += c
    if q:
        return ""
    out = []
    for d in decls + [cur]:
        name, sep, val = d.partition(":")
        name, val = name.strip().lower(), val.strip()
        if not sep or not val or not re.fullmatch(r"-{0,2}[a-z][a-z0-9-]*", name) or any(b in val.lower() for b in CSS_BAD) \
                or res and (RES_REF.fullmatch(name) or name in RES_PAINT | {"all"} and RES_INHERIT.search(val)):
            continue
        val = _urls(val)
        if val is not None:
            out.append(f"{name}: {val}")
    return "; ".join(out)


def path_url(path):
    """Quote a plain file path once, before appending any query or fragment and escaping the HTML attribute."""
    return urllib.parse.quote(path, safe="/")


def _url(v, kind):
    """A link (kind "href"), a picture ("src") or a reference inside a drawing ("use") as it may stay, or None.
    Links: http, https, mailto, #id, or a path on the Lab; pictures: a path on the Lab or data:image/ of a raster type.
    Never a path under /api/ or /owner/, however it is written."""
    u = re.sub(r"[\t\n\r]", "", v).strip("".join(map(chr, range(33))))
    if u.startswith("#"):
        f = _frag(u[1:]) if kind != "src" else None
        return "#" + f if f else None
    if kind == "use":
        return None
    m = re.match(r"([a-zA-Z][a-zA-Z0-9+.-]*):", u)
    if m and kind == "href" and m.group(1).lower() in ("http", "https"):
        # "http:#x" and "http:/api/x" are this page and the Lab itself, a third slash or a backslash makes a browser read
        # the host further on, and any host may be the Lab's own address: so exactly two slashes, a host of plain
        # characters, after it the rule of a path on the Lab, and of its fragment only the names of controls changed
        h = re.match(r"https?://([^/\\?#]+)", u, re.I)
        if not h or re.search(r"[\x00-\x20\x7f@]", h.group(1)):
            return None
        rest, hash_, frag = u[h.end():].partition("#")
        r = _url(rest, "href") if rest else ""
        f = _frag(frag, True) if hash_ else ""
        return None if r is None or f is None else u[:h.end()] + r + ("#" + f if f else "")
    if m:
        ok = m.group(1).lower() == "mailto" if kind == "href" else bool(RASTER.match(u))
        return u if ok else None
    p, raw = u, re.split(r"[?#]", u, maxsplit=1)[0]   # the path a browser asks for: a %23 or %3F in it is part of it
    path, dots = raw, posixpath.normpath("/" + raw.replace("\\", "/").lstrip("/"))
    for _ in range(5):
        p, path, dots = (urllib.parse.unquote(x) for x in (p, path, dots))
    p, path = p.replace("\\", "/"), path.replace("\\", "/")
    if "//" in path or re.match(r"/\s", p) or re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", p) or re.search(r"[\x00-\x1f\x7f]", p):
        return None
    for x in (posixpath.normpath("/" + path.lstrip("/")), dots):   # dot segments resolved before decoding or after
        if x.replace("\\", "/").split("/")[1].lower() in ("api", "owner"):
            return None
    if "#" in u:   # another page of the Lab: of a page of the pages folder its ids went through safe_id too
        base, _, frag = u.partition("#")
        f = _frag(frag, p.startswith("/") and posixpath.normpath("/" + path.lstrip("/")).split("/")[1] in GENERATED)
        return None if f is None else base + "#" + f if f else base
    return u


def _frag(f, own=False):
    """The fragment of a link as the id it may reach: decoded as far as it goes (a browser looks up the decoded name as
    well), then given the safe id. "" for an empty one, None when it will not decode to a plain name. own: the link
    goes to a page the Lab makes itself, or to a website: there a plain anchor keeps its name, only a control's changes."""
    for _ in range(5):
        f, g = urllib.parse.unquote(f), f
        if f == g:
            break
    if re.search(r"%[0-9a-fA-F]{2}|[\x00-\x20\x7f]", f):
        return None
    if own and not (f in CONTROLS or f.startswith(CONTROL_PREFIXES)):
        return f
    return safe_id(f) if f else ""


class _Writer(HTMLParser):
    def __init__(self, base=None):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.out, self.stack, self.gone = [], [], []
        self.svg = None   # index in stack of the outermost open svg
        self.pre = None   # len(out) right after a <pre>
        self.ids, self.idof = set(), []   # the ids written; the id of each open element (in step with stack)
        self.uses, self.used = [], set()   # (index in out, id) of each <use>; the ids of a <use> and of what holds one

    # -- writing
    def _open(self, tag, attrs, svg):
        allowed = SVG_ATTRS if svg else GLOBAL_ATTRS | ATTRS.get(tag, set())
        seen, kept, me, ref = set(), [], None, None
        res = svg and any(t in RESOURCES for t in self.stack + [tag])
        for k, v in attrs:
            if k in seen:
                continue   # a browser keeps the first
            seen.add(k)
            v = (v or "").replace("\x00", "")
            if k in ("href", "xlink:href") and svg and tag in ("image", "use"):
                v = _url(v, "src" if tag == "image" else "use") if not (res and tag == "use") else None
                ref = v[1:] if v and tag == "use" else ref
            elif k not in allowed or res and (RES_REF.fullmatch(k) or k in RES_PAINT and RES_INHERIT.search(v)):
                continue
            elif k in ("href", "src") and self.base and v.strip() and not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:|[/\\#]", v.strip()):
                # a relative link of a page shown at another address: made absolute the way a browser resolves it, then
                # checked ("?x/../../api/" is resolved first)
                v = _url(urllib.parse.urljoin("/" + self.base.replace(os.sep, "/"), v), k)
            elif k in ("href", "src"):
                v = _url(v, k)
            elif k == "id":
                v = me = _frag(v) or None   # decoded as a link to it is, so that a link and the contents reach it by the same name
                n = 0
                while me and me in self.ids:   # a second element of the name ("Done" and "Pg Done"): -1, -2 (links reach the first)
                    n += 1; me = safe_id(f"{v}-{n}")
                v = me
                self.ids.add(me)
            elif k in REF_ATTRS:
                v = " ".join(f for f in map(_frag, v.split()) if f)
            elif svg and k not in GLOBAL_ATTRS and any(b in v.lower() for b in CSS_BAD):
                v = None   # a drawing's attribute is read as CSS: a backslash there could spell url( (as \75 rl()
            elif k == "style":
                v = _style(v, res) or None
            elif "url(" in v.lower():
                v = _urls(v)
            if v is not None:
                kept.append(f' {CAMEL.get(k, k) if svg else k}="{_esc(v, True)}"')
        if svg and tag in RESOURCES - {"clippath"} and not any(t in RESOURCES for t in self.stack):
            # fill, stroke and marker-* are inherited, and a resource's contents inherit from its ancestors outside it:
            # their initial values here, so a url( set on a <g> around it is not read inside (a clip path draws none of them)
            has = {x.split("=")[0].strip() for x in kept}
            kept += [f' {k}="{v}"' for k, v in (("fill", "black"), ("stroke", "none"), ("marker-start", "none"), ("marker-mid", "none"),
                                                 ("marker-end", "none")) if k not in has]
        if tag == "use" and svg:
            self.uses.append((len(self.out), ref))
            self.used.update(x for x in self.idof + [me] if x)
        self.out.append(f"<{CAMEL.get(tag, tag)}{''.join(kept)}>")
        if svg or tag not in VOID:
            if tag == "svg" and self.svg is None:
                self.svg = len(self.stack)
            self.stack.append(tag)
            self.idof.append(me)
        if tag == "pre":
            self.out.append("\n")   # a browser drops the first newline in a pre (and so does _text, of the source)
            self.pre = len(self.out)

    def _close(self, k):
        """End tags for the open elements from index k up."""
        while len(self.stack) > k:
            t = self.stack.pop()
            self.idof.pop()
            self.out.append(f"</{CAMEL.get(t, t)}>")
        if self.svg is not None and self.svg >= k:
            self.svg = None

    def _find(self, names, edge=EDGE):
        """Index of the nearest open element in names, looking no further than an element of edge."""
        for k in range(len(self.stack) - 1, -1, -1):
            if self.stack[k] in names:
                return k
            if self.stack[k] in edge:
                return None
        return None

    def _text(self, s):
        s = s.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
        if self.pre == len(self.out) and s.startswith("\n"):
            s = s[1:]
        top = self.stack[-1] if self.stack else ""
        if top in SECTION or top in ("table", "tr"):
            if s.strip(" \t\n\f\r"):
                return   # a browser would move text out of the table
        self.out.append(_esc(s))

    # -- reading
    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, True)

    def _start(self, tag, attrs, closed):
        if self.gone:
            if tag == self.gone[-1] or tag in GONE and tag not in EMPTY:
                if not (closed and self.svg is not None):
                    self.gone.append(tag)
                if len(self.gone) > MAX_DEPTH:
                    self.gone = [""]   # no end tag matches it: the rest of the page goes (searching a deep stack per tag would take long)
            return
        if self.svg is not None:
            if tag in GONE and tag not in SVG:
                if not closed:
                    self.gone.append(tag)
                return
            if self.stack[-1] in ("title", "desc"):
                return   # text only
            if tag == "a":
                return   # a link in a drawing is not kept, what it holds is (its end tag finds no open a)
            if tag in SVG and len(self.stack) < MAX_DEPTH:
                self._open(tag, attrs, True)
                if closed:
                    self._close(len(self.stack) - 1)
                return
            if tag not in HTML and tag not in BREAKOUT:
                return
            self._close(self.svg)   # an HTML tag ends the drawing, as in a browser
        if tag in GONE:
            self.gone.append(tag)   # "<iframe/>" opens one all the same
            return
        if tag in QUIET:
            return
        if tag not in HTML and tag != "svg":
            self._text(self.get_starttag_text() or f"<{tag}>")
            return
        if len(self.stack) >= MAX_DEPTH:
            return
        if tag in TABLE:
            return self._table(tag, attrs)
        top = self.stack[-1] if self.stack else ""
        if top in SECTION or top in ("table", "tr"):
            return   # a browser would move it out of the table
        if tag in ("li", "dt", "dd"):
            k = self._find({"ul", "ol"} if tag == "li" else {"dl"})
            if k is None:
                return
            self._close(k + 1)
        elif tag in BLOCK:
            for names in (HEADINGS, {"p"}):
                k = self._find(names)
                if k is not None:
                    self._close(k)
        elif tag == "a" and "a" in self.stack:
            k = self._find({"a"})
            if k is None:
                return
            self._close(k)
        self._open(tag, attrs, tag == "svg")
        if closed and tag == "svg":
            self._close(len(self.stack) - 1)

    def _table(self, tag, attrs):
        t = next((k for k in range(len(self.stack) - 1, -1, -1) if self.stack[k] == "table"), None)
        if t is None:
            return   # a browser ignores a table part outside a table
        s = self.stack
        if tag in SECTION or tag == "caption":
            self._close(t + 1)
        elif tag == "tr":
            if len(s) > t + 1 and s[t + 1] in SECTION:
                self._close(t + 2)
            else:
                self._close(t + 1); self._open("tbody", [], False)
        else:
            if len(s) > t + 2 and s[t + 1] in SECTION and s[t + 2] == "tr":
                self._close(t + 3)
            elif len(s) > t + 1 and s[t + 1] in SECTION:
                self._close(t + 2); self._open("tr", [], False)
            else:
                self._close(t + 1); self._open("tbody", [], False); self._open("tr", [], False)
        self._open(tag, attrs, False)

    def handle_endtag(self, tag):
        if self.gone:
            if tag in self.gone:
                del self.gone[len(self.gone) - 1 - self.gone[::-1].index(tag):]
            return
        if tag in QUIET or tag in GONE and not (self.svg is not None and tag in SVG):
            return
        if tag not in HTML and tag not in SVG:
            if self.svg is None:
                self._text(f"</{tag}>")
            return
        if tag in TABLE or tag in ("table", "svg") or self.svg is not None:
            k = self._find({tag}, {"table"} if tag != "table" else ())
        else:
            k = self._find({tag})
        if k is not None:
            self._close(k)

    def handle_data(self, data):
        if not self.gone:
            self._text(data)


def scrub(html, base=None):
    """The page's raw HTML written again from the allowlist (see the top of this file). base: the page's path under
    pages, when the HTML is shown at another address; its relative links are then made absolute."""
    # A start tag of an element whose text a browser reads raw (title, textarea, script, ...), and a bare one of QUIET,
    # that no end tag of its name follows: text. A placeholder such as <title> or <time> in a sentence would otherwise
    # take the rest of the page along, or vanish.
    last = {m.group(1).lower(): m.start() for m in re.finditer(r"</([a-zA-Z][a-zA-Z0-9]*)", html)}
    html = re.sub(r"<(%s)(?=[\s/>])|<(%s)\s*/?>" % ("|".join(RAW), "|".join(QUIET - EMPTY)),
                  lambda m: m.group(0) if last.get((m.group(1) or m.group(2)).lower(), -1) > m.start() else "&lt;" + m.group(0)[1:], html, flags=re.I)
    w = _Writer(base)
    try:
        w.feed(html)
        w.close()
    except AssertionError:   # html.parser of some Pythons gives up on input such as "<![ <b>": then all of it is text
        w = _Writer(base)
        w._text(html)
    w._close(0)
    for k, ref in w.uses:   # a drawing reused in one that is reused again grows twice at each step in a browser: a <use> shows only an element of this page that holds none
        if ref not in w.ids or ref in w.used:
            w.out[k] = re.sub(r' (?:xlink:)?href="[^"]*"', "", w.out[k])
    return "".join(w.out)


_TAG = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9]*)[^>]*>")


def parts(html):
    """The top-level pieces of scrubbed HTML: each a whole element or a run of text. None when an end tag does not
    match (the HTML was not scrubbed, or an edit broke it)."""
    out, stack, start = [], [], 0
    for m in _TAG.finditer(html):
        if not stack and m.start() > start:
            out.append(html[start:m.start()]); start = m.start()
        if m.group(1):
            if not stack or stack.pop() != m.group(2):
                return None
        elif m.group(2) not in VOID or "svg" in stack:
            stack.append(m.group(2))
        if not stack:
            out.append(html[start:m.end()]); start = m.end()
    if stack:
        return None
    return out + ([html[start:]] if start < len(html) else [])


def balanced(html):
    return parts(html) is not None
