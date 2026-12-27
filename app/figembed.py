"""A figure written as a Markdown picture is drawn into the page, so that it follows the theme.

    svg_lines(src, rel)  src with each line `![caption](<path>.svg)` of the page rel rewritten as an included figure
                         (`<figure class="nb-fig">` around a line `--8<-- "<path under pages>"`), when the file is a
                         one-line SVG in the page's own folder; any other line stays a picture

The SVG then reaches the page only through server.includes() and scrub.scrub, as every `--8<--` include does.
"""
import html
import os
import re

PIC = re.compile(r'^!\[([^\]\n]*)\]\(([^)\s"#?\\]+\.svg)\)[ \t]*$', re.M | re.I)
LIMIT = 512 * 1024   # bytes: an nbfig figure is a few KB


def svg_lines(src, rel):
    import findings_web
    import server
    folder = os.path.join(server.PAGES, os.path.dirname(rel))

    def one(m):
        cap, href = m.group(1), m.group(2)
        if href.startswith("/") or re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", href):
            return m.group(0)
        full = os.path.join(folder, href)
        # ponytail: the file is read here and again by includes(); harmless at 512 KB, and one reader decides what reaches the page
        raw = server.read_inside(full, folder) if server.inside(full, folder) else None
        try:
            svg = raw.decode("utf-8").strip() if raw is not None and len(raw) <= LIMIT else ""
        except UnicodeDecodeError:
            svg = ""
        if "\n" in svg or not svg.startswith("<svg"):
            return m.group(0)
        path = os.path.relpath(full, server.PAGES).replace(os.sep, "/")
        out = [f'<figure class="nb-fig" style="max-width:{findings_web.figure_width(path, svg)}px">', f'--8<-- "{path}"']
        return "\n".join(out + ([f"<figcaption>{html.escape(cap)}</figcaption>"] if cap else []) + ["</figure>"])
    return PIC.sub(one, src)
