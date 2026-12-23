"""Markdown that an agent wrote, as HTML that runs nothing: raw HTML in it is shown as text, and a link or an image
whose address is not of a kind allowed below points to # instead.

    markdown(text, extensions)     the text as HTML (checked with markdown 3.7)
"""
import html
import posixpath
import re
import urllib.parse

import markdown as md_lib
import scrub
from markdown.treeprocessors import Treeprocessor


def allowed(a, v):
    """A link may go to the web, to mail, to a fragment or to a path of the Lab; an image only to a path of the Lab
    that is not one of its routes /api/..., which the browser would call each time the text is shown."""
    # the browser decodes entities, drops spaces and control characters and reads \ as /
    v = re.sub(r"[\x00-\x20]", "", html.unescape(v)).replace("\\", "/").lower()
    if v.startswith("//") or re.match(r"[^/?#]*:", v):   # another host, or a scheme
        return a == "href" and re.match(r"(https?|mailto):", v) is not None
    # from the top page a relative address is a path under /; dots, also written %2e, climb toward /api
    return a == "href" or not (posixpath.normpath("/" + urllib.parse.unquote(v).lstrip("/")) + "/").startswith("/api/")


def unescaped(v):
    """v with its character references decoded until none is left (the serializer writes one that looks whole as it is)."""
    while html.unescape(v) != v:
        v = html.unescape(v)
    return v


class Attrs(Treeprocessor):
    """On the real attributes of the tree, not on the HTML text: a quote shown in the text is left as it is."""
    def run(self, root):
        for el in root.iter():
            for a in ("href", "src"):   # and as on a page: no /api/ or /owner/ however written, no id of the Lab's own (scrub.py)
                if a in el.attrib:
                    el.set(a, allowed(a, el.get(a)) and scrub._url(unescaped(el.get(a)), a) or "#")
            el.attrib.pop("id", None)   # the page's script finds its buttons by id
            cls = [c for c in el.get("class", "").split() if c.startswith("language-")]   # the page's classes would dress the text up as its controls
            if cls:
                el.set("class", " ".join(cls))
            else:
                el.attrib.pop("class", None)


def markdown(text, extensions):
    """Markdown as HTML, with raw HTML escaped, unsafe addresses of links and images replaced, and no id or class of the page."""
    if set(extensions) - {"tables", "fenced_code"}:   # attr_list, md_in_html, legacy_attrs and others let the text write attributes or HTML
        raise ValueError("only the tables and fenced_code extensions are allowed here: others may let the text write attributes or HTML")
    md = md_lib.Markdown(extensions=extensions)
    md.preprocessors.deregister("html_block")
    md.inlinePatterns.deregister("html")
    md.treeprocessors.register(Attrs(md), "mdsafe", -1)   # after every other, the unescaping of \ included
    # a fenced block is stored as HTML, outside the tree: its {#id .class} keeps only the language
    if "fenced_code_block" in md.preprocessors:
        md.preprocessors["fenced_code_block"].handle_attrs = lambda attrs: ("", [v for k, v in attrs if k == "."][:1], {})
    return md.convert(text)
