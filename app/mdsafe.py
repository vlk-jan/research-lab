"""Markdown that an agent wrote, as HTML that runs nothing: raw HTML in it is shown as text, and a link or an image
whose address would run a script or load inline content points to # instead.

    markdown(text, extensions)     the text as HTML (checked with markdown 3.7)
"""
import html
import re

import markdown as md_lib
from markdown.treeprocessors import Treeprocessor

BAD_SCHEMES = ("javascript:", "vbscript:", "data:")


class Attrs(Treeprocessor):
    """On the real attributes of the tree, not on the HTML text: a quote shown in the text is left as it is."""
    def run(self, root):
        for el in root.iter():
            for a in ("href", "src"):
                # the browser decodes entities and drops spaces and control characters before it reads the scheme
                if a in el.attrib and re.sub(r"[\x00-\x20]", "", html.unescape(el.get(a))).lower().startswith(BAD_SCHEMES):
                    el.set(a, "#")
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
