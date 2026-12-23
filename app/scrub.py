"""Take active HTML out of a page that agents wrote, and pass everything else through byte for byte.

A second line of defence behind the Content-Security-Policy, for pages that hold raw HTML such as figures with inline
SVG. It is a small denylist on purpose, built on html.parser:

    scrub(html)   html without the elements in DROP (with their content), without on* attributes and without
                  javascript:, vbscript: and data: URLs (data:image/ stays in src and in an SVG image href); a "<" that
                  starts no tag is written &lt;

What it does not catch: html.parser is not an HTML5 tree builder, so markup that a browser reads differently in a way
the rules below do not foresee can still carry script; the Content-Security-Policy is what stops it there.
"""
import re
from html.parser import HTMLParser, attrfind_tolerant, tagfind_tolerant

# noscript, xmp, noembed, noframes and plaintext have no use in a page, and browsers and the versions of html.parser
# disagree on where their content ends.
DROP = {"script", "iframe", "frame", "object", "embed", "base", "meta", "form", "link",
        "noscript", "xmp", "noembed", "noframes", "plaintext"}
VOID_DROP = {"frame", "embed", "base", "meta", "link"}   # HTML void elements: no closing tag follows them
RAW = {"style", "title", "textarea"}   # kept elements whose content html.parser reads as text
# to, from, by and values: SMIL <set> and <animate> can write a URL into the href of an SVG link.
URL_ATTRS = {"href", "src", "xlink:href", "action", "formaction", "to", "from", "by", "values"}
BAD_SCHEMES = ("javascript:", "vbscript:", "data:")
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")
_MARKUP = re.compile(r"<(?=[A-Za-z/!?])")   # a "<" that starts a tag or a comment when read as markup
_END_TAG = re.compile(r"</[^\s/>]+\s*>")


def _bad_attr(tag, name, value):
    if name.startswith("on"):
        return True
    if name not in URL_ATTRS or value is None:
        return False
    for v in value.split(";") if name == "values" else [value]:
        # html.parser has decoded character references already. Browsers ignore tabs and newlines inside a scheme and
        # strip leading C0 controls and spaces, not other Unicode whitespace.
        clean = _CTRL.sub("", v).lstrip(" ").lower()
        image = clean.startswith("data:image/") and (name == "src" or tag == "image" and name in ("href", "xlink:href"))
        if clean.startswith(BAD_SCHEMES) and not image:
            return True
    return False


def _without(raw, bad):
    """The start tag raw without the attributes marked in bad, the rest as written (split with html.parser's regexes)."""
    k = tagfind_tolerant.match(raw, 1).end()
    out = [raw[:k]]
    for b in bad:
        end = attrfind_tolerant.match(raw, k).end()
        if not b:
            out.append(raw[k:end])
        k = end
    out.append(raw[k:])
    return "".join(out)


class _Scrubber(HTMLParser):
    def __init__(self, src):
        super().__init__(convert_charrefs=False)
        self.src = src
        self.starts = [0]
        i = 0
        while (j := src.find("\n", i)) != -1:
            self.starts.append(j + 1)
            i = j + 1
        self.drop = []   # stack of open non-void dropped elements
        self.out = []

    def _pos(self):
        line, col = self.getpos()
        return self.starts[line - 1] + col

    def _emit_tag(self, tag, attrs, closed):
        if tag in DROP:
            if not closed and tag not in VOID_DROP:
                self.drop.append(tag)
            return
        # A browser ignores the "/" of <style/>, <title/> and <textarea/> outside svg and reads what follows as text.
        if self.drop or (closed and tag in RAW):
            return
        bad = [_bad_attr(tag, k, v) for k, v in attrs]
        raw = self.get_starttag_text()
        self.out.append(_without(raw, bad) if any(bad) else raw)

    def handle_starttag(self, tag, attrs):
        self._emit_tag(tag, attrs, closed=False)
        # Older html.parser (3.12.11 and before) reads title and textarea as markup, so a quoted "</title>" inside an
        # attribute would pass while a browser ends the element there; newer ones set their own mode right after this.
        if tag in RAW:
            self.set_cdata_mode(tag)

    def handle_startendtag(self, tag, attrs):
        self._emit_tag(tag, attrs, closed=True)

    def handle_endtag(self, tag):
        if tag in DROP:
            # Close down to the matching open dropped tag; stray end tags of dropped elements are dropped too.
            for i in range(len(self.drop) - 1, -1, -1):
                if self.drop[i] == tag:
                    del self.drop[i:]
                    break
            return
        if self.drop:
            return
        m = _END_TAG.match(self.src, self._pos())   # preserve original case/spacing; neutralize malformed end tags
        self.out.append(m.group(0) if m else f"</{tag}>")

    def handle_data(self, data):
        if self.drop:
            return
        if self.cdata_elem:
            # Inside svg or math a browser reads <style>, <title> and <textarea> as markup, so no tag may start there.
            data = _MARKUP.sub("&lt;", data)
        else:
            # html.parser leaves a "<" in text only where it read no tag, and a dropped element after it would join it to
            # the text that follows ("<<script></script>img ..."); as &lt; it reads the same and starts nothing.
            data = data.replace("<", "&lt;")
        self.out.append(data)

    def handle_entityref(self, name):
        if not self.drop:
            semi = ";" if self.src.startswith(";", self._pos() + 1 + len(name)) else ""
            self.out.append(f"&{name}{semi}")

    def handle_charref(self, name):
        if not self.drop:
            semi = ";" if self.src.startswith(";", self._pos() + 2 + len(name)) else ""
            self.out.append(f"&#{name}{semi}")

    # A ">" inside a comment or a <![...]]> section can end it early in a browser (<!-->, --!>, CDATA outside svg).
    def handle_comment(self, data):
        if not self.drop and ">" not in data:
            self.out.append(f"<!--{data}-->")

    def unknown_decl(self, data):
        if not self.drop and ">" not in data:
            self.out.append(f"<![{data}]]>")

    def handle_decl(self, decl):
        if not self.drop:
            self.out.append(f"<!{decl}>")

    def handle_pi(self, data):
        if not self.drop:
            self.out.append(f"<?{data}>")


def scrub(html):
    """Return html with active elements and attributes removed, leaving harmless markup untouched."""
    p = _Scrubber(html)
    p.feed(html)
    p.close()
    return "".join(p.out)
