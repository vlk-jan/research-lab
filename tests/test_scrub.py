"""Tests of app/scrub.py: a page's raw HTML written anew from an allowlist, so that a browser builds the tree scrub wrote
and nothing an agent writes can close, keep open or cover the Lab's own page around it.

    python3 -m unittest discover -s tests -p 'test_scrub.py'

The browser test runs when a Chromium is found: LAB_CHROMIUM (the path of a chromium or chrome-headless-shell), or
what server.chromium() finds.
"""
import glob
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from unittest import mock

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
sys.path.insert(0, APP)

import scrub  # noqa: E402

S = scrub.scrub


class Honest(unittest.TestCase):
    """What agents write by hand and what Markdown makes of their pages stays, written anew."""

    def test_matplotlib_figure_keeps_its_drawing_without_style_and_comment(self):
        fig = ('<figure class="plot">\n<!-- Created with matplotlib -->\n<svg xmlns:xlink="http://www.w3.org/1999/xlink" width="360pt" viewBox="0 0 9 9" '
               'xmlns="http://www.w3.org/2000/svg"><defs><style type="text/css">*{stroke-linejoin: round}</style><path id="m1" d="M 0 3"/>'
               '<clipPath id="p0"><rect x="45"/></clipPath></defs><g id="figure_1" clip-path="url(#p0)"><image width="64" '
               'xlink:href="data:image/png;base64,iVBO"/><use xlink:href="#m1" x="100" style="fill: #1f77b4"/></g></svg>\n'
               '<figcaption>Figure 1: T &lt; 10 K.</figcaption>\n</figure>')
        self.assertEqual(S(fig), '<figure class="plot">\n\n<svg xmlns:xlink="http://www.w3.org/1999/xlink" width="360pt" viewBox="0 0 9 9" '
                                 'xmlns="http://www.w3.org/2000/svg"><defs><path id="m1" d="M 0 3"></path><clipPath id="p0"><rect x="45"></rect>'
                                 '</clipPath></defs><g id="figure_1" clip-path="url(#p0)"><image width="64" xlink:href="data:image/png;base64,iVBO">'
                                 '</image><use xlink:href="#m1" x="100" style="fill: #1f77b4"></use></g></svg>\n'
                                 '<figcaption>Figure 1: T &lt; 10 K.</figcaption>\n</figure>')

    def test_a_figure_of_nbfig_comes_back_with_its_classes_and_hover_titles(self):
        sys.path.insert(0, os.path.join(os.path.dirname(APP), "tools"))
        from nbfig import Plot
        p = Plot(330, 250, x=(0, 1), y=(0, 1), label="steps")
        p.grid(yticks=[0, .5]); p.line([(0, 0), (1, 1)]); p.dots([(.5, .5)], tip=["a: 0.5"], values=True)
        svg = "".join(p.o) + "</svg>"
        out = S(f'<figure class="nb-fig" style="max-width:400px">{svg}<figcaption>Read it.</figcaption></figure>')
        self.assertIn('<figure class="nb-fig" style="max-width: 400px"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 330 250" role="img" aria-label="steps">', out)
        self.assertIn('<circle class="nb-dot nb-f1" cx="179.0" cy="113.0" r="4.5"><title>a: 0.5</title></circle>', out)
        self.assertEqual(out.count("</"), svg.count("</") + svg.count("/>") + 2)   # every element kept, each closed by its own end tag

    def test_markdown_of_a_page_comes_back_as_markdown_wrote_it(self):
        import markdown
        src = ("# T\n\nText[^1] and `a < b` and [a link](index.md#x).\n\n## Done\n\n!!! note\n    Said.\n\n```python\nx < y\n```\n\n"
               "| a | b |\n|:--|--:|\n| 1 | 2 |\n\n<div markdown=\"1\" class=\"nb-row\">\n**bold**\n</div>\n\n[^1]: The note.\n")
        h = markdown.Markdown(extensions=["tables", "admonition", "md_in_html", "attr_list", "footnotes", "fenced_code", "toc"]).convert(src)
        out = S(h)
        same = lambda x: re.sub(r"\s*/>", ">", x.replace("&#160;", "\xa0").replace("&#8617;", "\u21a9").replace(';">', '">'))  # noqa: E731
        self.assertEqual(out, same(h).replace('id="done"', 'id="pg-done"').replace("<pre><code", "<pre>\n<code"))
        self.assertEqual(S(out), out)

    def test_svg_names_are_written_in_their_own_case_round_1(self):
        out = S('<svg viewBox="0 0 9 9"><defs><clipPath id="cp1"><rect/></clipPath><linearGradient id="g1"><stop/></linearGradient></defs>'
                '<path clip-path="url(#cp1)" fill="url(#g1)"/></svg>')
        self.assertEqual(out, '<svg viewBox="0 0 9 9"><defs><clipPath id="cp1"><rect></rect></clipPath><linearGradient id="g1"><stop></stop>'
                              '</linearGradient></defs><path clip-path="url(#cp1)" fill="url(#g1)"></path></svg>')
        self.assertTrue(scrub.balanced(out))

    def test_entities_are_read_and_written_again(self):
        self.assertEqual(S("<p>A &amp; B &lt; C, &#955; = 1&nbsp;nm, x&y &amp</p>"), "<p>A &amp; B &lt; C, \u03bb = 1\xa0nm, x&amp;y &amp;</p>")

    def test_a_placeholder_in_a_sentence_is_shown_as_written(self):
        self.assertEqual(S("<p>Run <code>ready</code> <folder> --where <machine>, then </folder>.</p>"),
                         "<p>Run <code>ready</code> &lt;folder&gt; --where &lt;machine&gt;, then &lt;/folder&gt;.</p>")
        self.assertEqual(S('<p>use <its title> and <file:line></p>'), "<p>use &lt;its title&gt; and &lt;file:line&gt;</p>")

    def test_a_formula_keeps_its_less_than_sign_as_text(self):
        self.assertEqual(S(r"<p>\(x &lt; y\)</p>"), r"<p>\(x &lt; y\)</p>")

    def test_what_is_left_open_is_closed_and_what_a_browser_closes_is_closed_first(self):
        self.assertEqual(S('<div><table><tr><td><b>x'), '<div><table><tbody><tr><td><b>x</b></td></tr></tbody></table></div>')
        self.assertEqual(S("<p>a<div>b</p>"), "<p>a</p><div>b</div>")
        self.assertEqual(S("<p><b>a<div>b"), "<p><b>a</b></p><div>b</div>")
        self.assertEqual(S("<ul><li>a<li>b</ul>"), "<ul><li>a</li><li>b</li></ul>")
        self.assertEqual(S("<h1>T<h2>u"), "<h1>T</h1><h2>u</h2>")
        self.assertEqual(S("<h1>T<table><tr><td>x"), "<h1>T</h1><table><tbody><tr><td>x</td></tr></tbody></table>")
        self.assertEqual(S("<a href=a>x<a href=b>y"), '<a href="a">x</a><a href="b">y</a>')
        self.assertEqual(S("<table>text<b>bold</b><tr><td>a<td>b</table>"), "<table><tbody><tr><td>a</td><td>b</td></tr></tbody></table>")
        self.assertEqual(S("<li>alone</li>"), "alone")
        self.assertEqual(S("<pre>\nfirst</pre>"), "<pre>\nfirst</pre>")

    def test_scrubbing_twice_changes_nothing(self):
        for x in ["<p>a<div>b", "<pre>\n\nx</pre>", '<h2 id="done">x</h2><h2 id="pg-done">y</h2>', "<svg><title>a<b>b</b></title></svg>"]:
            with self.subTest(x=x):
                self.assertEqual(S(S(x)), S(x))


class Attacks(unittest.TestCase):
    """The cases of the old denylist, and the findings of the reviews of 24.12.2026 (numbered as there)."""

    def test_script_goes_with_its_content_and_an_unclosed_one_is_text(self):
        self.assertEqual(S("<p>before</p><script>alert(1)</script><p>after</p>"), "<p>before</p><p>after</p>")
        self.assertEqual(S("<p>before</p><script>alert(1)<p>after</p>"), "<p>before</p>&lt;script&gt;alert(1)<p>after</p>")
        self.assertEqual(S('<p>fig</p><svg><script>alert(1)</script><circle r="4"/></svg>'), '<p>fig</p><svg><circle r="4"></circle></svg>')

    def test_event_handlers_and_unknown_attributes_go(self):
        out = S('<p>hi</p><img src=x onerror=alert(1)><span OnClick="evil()" class="ok" data-x=1>stay</span>')
        self.assertEqual(out, '<p>hi</p><img src="x"><span class="ok">stay</span>')

    def test_links_that_run_or_leave_the_lab_wrongly_go(self):
        for bad in ["javascript:alert(1)", "&#106;avascript:alert(1)", "jav&#x09;ascript:alert(1)", "  &#x0a;JaVaScRiPt:alert(1)",
                    "vbscript:msgbox(1)", "data:text/html,<script>alert(1)</script>", "//evil.example/x", "/\\evil.example", "\\\\evil",
                    "/api/status?refresh=1", "/API/status", "/%61pi/status", "/%2561pi/x", "../../api/status", "/x/../api/status",
                    "/x/%2e%2e/api/status", "/owner/secret", "/api//..", "/\t/evil", "/api/..%23", "/api/%2E%2e%23x", "/api/%2e%252e%3F",
                    "/api/", "/api/%2E%2e/../x"]:
            with self.subTest(bad=bad):
                self.assertEqual(S(f'<a href="{bad}">go</a>'), "<a>go</a>")
        for ok in ["https://arxiv.org/abs/1", "mailto:a@b.c", "#bars", "/experiments/x/index.md", "../other.md", "fig/a.png", "/apix"]:
            with self.subTest(ok=ok):
                self.assertEqual(S(f'<a href="{ok}">go</a>'), f'<a href="{ok}">go</a>')

    def test_pictures_load_only_from_the_lab_or_as_raster_data_finding_8(self):
        self.assertEqual(S('<img src="/api/status?refresh=1"><img src="data:image/svg+xml,x"><img src="https://x/y.png">'), "<img><img><img>")
        self.assertEqual(S('<img src="data:image/png;base64,AA" alt="dot"><img src="fig/a.png">'), '<img src="data:image/png;base64,AA" alt="dot"><img src="fig/a.png">')
        self.assertEqual(S('<p style="background:url(/api/status?refresh=1);color:red">x</p>'), '<p style="color: red">x</p>')
        self.assertEqual(S('<svg><image href="/api/x"/><use href="/x.svg#a"/><use xlink:href="#a"/><path id="a"/></svg>'),
                         '<svg><image></image><use></use><use xlink:href="#a"></use><path id="a"></path></svg>')

    def test_elements_that_hold_other_documents_code_or_controls_go_with_their_content(self):
        for bad in ['<iframe src="https://evil.example">fallback</iframe>', "<frame src=x>", '<object data="e.swf"><param name="a">fb</object>',
                    '<embed src="e.swf">', "<base href=https://e/>", '<meta http-equiv=refresh content="0;url=https://e">', "<link rel=stylesheet href=x>",
                    "<template><p>x</p></template>", "<select><option>a</select>", "<textarea>x</textarea>", "<noscript>x</noscript>",
                    "<xmp>x</xmp>", "<noembed>x</noembed>", "<noframes>x</noframes>", "<style>p{}</style>", "<title>t</title>", "<iframe><form>x</iframe>"]:
            with self.subTest(bad=bad):
                self.assertEqual(S(f"<p>before</p>{bad}<p>after</p>"), "<p>before</p><p>after</p>")
        self.assertEqual(S("<p>a</p><plaintext><p>x"), "<p>a</p>&lt;plaintext&gt;<p>x</p>")

    def test_form_controls_and_unknown_tags_are_shown_as_text(self):
        self.assertEqual(S('<button type="button" formaction="javascript:x">Go</button>'), '&lt;button type=&quot;button&quot; formaction=&quot;javascript:x&quot;&gt;Go&lt;/button&gt;')
        self.assertEqual(S('<label for="exp-approve">a</label>'), '&lt;label for=&quot;exp-approve&quot;&gt;a&lt;/label&gt;')

    def test_no_value_and_no_text_can_look_like_the_start_of_an_attribute_round_3(self):
        # the server searches scrubbed HTML for id=" and href=" (exp_combined, the findings index): these only start a real one
        out = S('<svg viewBox="0 0 9 9" title="x href="><image href="/a.png"/></svg><p><span title="a id=">say "id="x"</span></p>')
        self.assertEqual(out, '<svg viewBox="0 0 9 9" title="x href&#61;"><image href="/a.png"></image></svg>'
                              '<p><span title="a id&#61;">say &quot;id=&quot;x&quot;</span></p>')
        self.assertEqual(re.findall(r'\b(id|href)="', out), ["href"])

    def test_a_drawing_attribute_cannot_spell_url_with_an_escape_round_3(self):
        for v in ["\\75 rl(/api/status?refresh=1#g) gray", "u\\rl(/x)", "url(/x/*c*/)", "red\\;"]:
            for k in ("fill", "mask", "clip-path", "marker-end", "stroke"):
                with self.subTest(k=k, v=v):
                    self.assertEqual(S(f'<svg><rect {k}="{v}"/></svg>'), "<svg><rect></rect></svg>")
        self.assertEqual(S('<svg><rect fill="url(#side)" stroke="#123"/></svg>'), '<svg><rect fill="url(#pg-side)" stroke="#123"></rect></svg>')

    def test_input_the_parser_of_a_python_gives_up_on_is_shown_as_text_round_3(self):
        self.assertNotIn("<b>", S("<![ <b>x</b>"))   # Python 3.12.11 raises on it; later ones drop it as a comment
        self.assertNotIn("\r", S("<![ <b>\r\nx\x00"))   # as text, the same as any other text

    def test_markup_inside_a_value_or_a_bad_end_tag_starts_nothing(self):
        self.assertEqual(S('<h1><span title="</h1><b>">t</span></h1>'), '<h1><span title="&lt;/h1&gt;&lt;b&gt;">t</span></h1>')
        self.assertNotIn("<script", S('<p>hi</p></div x="><script>alert(1)</script>"><p>bye</p>'))
        for gap in ["<script>x</script>", "<meta>", "<!-- > -->", "</iframe>"]:
            self.assertEqual(S(f"<p>a <{gap}img src=x onerror=alert(1)></p>"), "<p>a &lt;img src=x onerror=alert(1)&gt;</p>")
        for odd in ["<!-->", "<!--->", "<!-- a --!>", "<![CDATA[>"]:
            self.assertNotIn("onerror=", S(f"<p>{odd}<img src=x onerror=alert(1)>--> ]]></p>"))

    def test_self_closed_raw_text_tags_open_as_in_a_browser(self):
        for tag in ["style", "title", "textarea", "xmp", "iframe", "script", "noembed", "template", "select"]:
            with self.subTest(tag=tag):
                self.assertEqual(S(f'<p>a</p><{tag}/><p title="</{tag}>x">'), "<p>a</p>")

    def test_smil_animation_goes(self):
        self.assertEqual(S('<svg><g><set attributeName="href" to="javascript:alert(1)"/><animate attributeName=href values="javascript:x"/>'
                           '<text>x</text></g></svg>'), "<svg><g><text>x</text></g></svg>")
        self.assertEqual(S('<svg><a href="javascript:x"><text>x</text></a></svg>'), '<svg><text>x</text></svg>')   # a link in a drawing: what it holds stays

    def test_a_link_in_a_drawing_leaves_the_drawing_whole_round_2(self):
        self.assertEqual(S('<svg viewBox="0 0 10 10"><a href="#x"><circle r="3"/></a><rect width="2" height="2"/></svg><p>after</p>'),
                         '<svg viewBox="0 0 10 10"><circle r="3"></circle><rect width="2" height="2"></rect></svg><p>after</p>')

    def test_the_tags_of_a_whole_document_go_and_its_text_stays(self):
        self.assertEqual(S('<!DOCTYPE html><html style="x"><head><title>t</title></head><body style="display:none"><p>a</p></body></html>'), "<p>a</p>")

    def test_an_html_tag_inside_svg_closes_the_drawing_finding_3(self):
        self.assertEqual(S("<svg><br><select/>x"), "<svg></svg><br>")
        self.assertEqual(S("<svg><g><div><template/>x"), "<svg><g></g></svg><div></div>")
        self.assertEqual(S("<svg><p><table/>x"), "<svg></svg><p></p><table></table>")
        self.assertEqual(S("<math><br><select/>y"), "&lt;math&gt;<br>")
        out = S("<svg><foreignObject><div>x</div></foreignObject><title><p>y</p></title><desc>d</desc></svg>")
        self.assertRegex(out, r"^<svg><title>(y|&lt;p&gt;y&lt;/p&gt;)</title><desc>d</desc></svg>$")   # html.parser of 3.13 reads a title as text

    def test_a_title_inside_template_select_or_table_cannot_place_the_header_finding_2(self):
        for x in ["<template><h1>T</h1></template>", "<select><option><h1>T</h1></select>"]:
            self.assertEqual(S(x + "<p>x</p>"), "<p>x</p>")
        self.assertEqual(S("<table><tr><td>a</td></tr><h1>T</h1></table>"), "<table><tbody><tr><td>a</td></tr></tbody></table>")

    def test_style_keeps_what_loads_nothing_finding_4(self):
        self.assertEqual(S('<span style="position:fixed;inset:0;z-index:9999;pointer-events:none">Approve</span>'),
                         '<span style="position: fixed; inset: 0; z-index: 9999; pointer-events: none">Approve</span>')
        for bad in ["background:url(x.png)", "background:image-set('x.png' 1x)", "color:red/*", "@import x", "background:u\\72l(x)",
                    "width:expression(alert(1))", "content:'a;b", "--x:url(/api/x)", "behavior:url(x.htc)", "x:attr(title url)"]:
            with self.subTest(bad=bad):
                self.assertNotIn("style", S(f'<span style="{bad}">x</span>'))
        self.assertEqual(S('<svg><rect style="clip-path:url(#side);fill:red" fill="url(&quot;#g&quot;)"/></svg>'),
                         '<svg><rect style="clip-path: url(#pg-side); fill: red" fill="url(#g)"></rect></svg>')

    def test_no_name_no_focus_and_no_id_of_the_lab_finding_5(self):
        self.assertEqual(S('<img name="addEventListener" src="a.png" autofocus accesskey="a" tabindex="1" contenteditable draggable="true" '
                           'popover is="x" slot="s" part="p">'), '<img src="a.png">')
        for i in ["NB_LOOK", "NB_CHECK", "approve-box", "to-confirm", "confirm", "inv-flags", "decide", "news-all", "adv-new", "lesson-form",
                  "summon-form", "nav-now", "nav-lines", "exp-approve", "side", "opt-3", "optd-3", "tab-1", "inv-p2", "sr-f-x", "addEventListener",
                  "toString", "nbTab", "renderMathInElement", "full-record", "run-record", "term-pop"]:
            with self.subTest(id=i):
                self.assertEqual(S(f'<h4 id="{i}">x</h4>'), f'<h4 id="pg-{i}">x</h4>')
        self.assertEqual(S('<a href="#exp-approve">a</a><p aria-describedby="side m1">b</p>'),
                         '<a href="#pg-exp-approve">a</a><p aria-describedby="pg-side m1">b</p>')

    def test_ids_honest_pages_use_stay_and_colors_are_no_ids_finding_7(self):
        for i in ["fff", "eee", "aaa", "m1", "question", "record", "bars", "fn:1", "fnref:1", "p0"]:
            with self.subTest(id=i):
                self.assertEqual(scrub.safe_id(i), i)
        self.assertEqual(scrub.safe_id("done"), "pg-done")
        self.assertEqual(S('<a href="other.md#done">x</a><a href="other.md#bars">y</a>'), '<a href="other.md#pg-done">x</a><a href="other.md#bars">y</a>')

    def test_a_fragment_is_decoded_before_it_is_mapped_on_every_path_of_the_lab_round_1(self):
        for bad, good in [("#exp%2Dapprove", "#pg-exp-approve"), ("#%65xp-approve", "#pg-exp-approve"), ("x.md#exp%252Dapprove", "x.md#pg-exp-approve"),
                          ("./#exp-approve", "./#pg-exp-approve"), ("/experiments/e1/#exp-approve", "/experiments/e1/#pg-exp-approve"),
                          ("/#owner=zzz", "/#pg-owner=zzz"), ("#owner=zzz", "#pg-owner=zzz"), ("x.md#owner%3Dzzz", "x.md#pg-owner=zzz"),
                          ("http://127.0.0.1:8000/#owner=zzz", "http://127.0.0.1:8000/#pg-owner=zzz"), ("https://ex.org/a#notes", "https://ex.org/a#notes"),
                          ("/guide/#findings", "/guide/#pg-findings"), ("#%2525", "#%")]:
            with self.subTest(bad=bad):
                self.assertEqual(S(f'<a href="{bad}">x</a>'), f'<a href="{good.replace("=", "&#61;")}">x</a>')
        self.assertEqual(S('<a href="#a%25252525252541">x</a><a href="#a b">y</a>'), "<a>x</a><a>y</a>")   # no plain name: no link

    def test_a_relative_link_is_resolved_as_a_browser_does_before_it_is_checked_round_1(self):
        import html
        for bad in ["?x/../../api/status?refresh=1", "./?x/../../api/status?refresh=1", "../../../owner/x"]:
            with self.subTest(bad=bad):
                href = re.search(r'href="([^"]*)"', scrub.scrub(f'<a href="{bad}">x</a>', base="findings/index.md"))
                path = __import__("urllib.parse").parse.urlsplit(html.unescape(href.group(1)) if href else "").path
                self.assertFalse(path.startswith(("/api/", "/owner/")), path)   # in the query it is only text
        self.assertEqual(scrub.scrub('<a href="../a/b.md?x=1&amp;y=2#done">x</a>', base="findings/index.md"), '<a href="/a/b.md?x&#61;1&amp;y&#61;2#pg-done">x</a>')
        for x, y in (("../cast/writer#history", "/cast/writer#history"), ("../cast/writer#all-experiments", "/cast/writer#pg-all-experiments"),
                     ("../api/x#history", None), ("../owner/x", None), ("b.md#history", "/findings/b.md#history"), ("../notes/b.md#history", "/notes/b.md#pg-history")):
            self.assertEqual(scrub.scrub(f'<a href="{x}">x</a>', base="findings/index.md"), scrub.scrub(f'<a href="{y}">x</a>') if y else '<a>x</a>')

    def test_a_relative_link_is_resolved_on_the_attribute_so_no_value_can_take_the_tags_after_it_round_2(self):
        for x in ['<div><span title="href=">x</span></div>\n\n<p class="z">tail</p>', '<p title="href=">x</p><div class="c">y</div><p>agent text after</p>',
                  '<p title=\'a href="\'>x</p><p>y</p>']:
            with self.subTest(x=x):
                out = scrub.scrub(x, base="lines/q.md")
                self.assertTrue(scrub.balanced(out), out)
                self.assertEqual(out, S(x))   # no href: nothing to resolve

    def test_a_web_link_reaches_neither_this_page_nor_a_route_of_the_lab_round_2(self):
        for bad in ["http:#exp-approve", "http:/api/status?refresh=1", "http:\\api\\status", "HTTP:/owner/x", "https:x",
                    "http://127.1:8000/api/status?refresh=1", "http://127.0.0.1:8000/owner/x", "http://a@b/%61pi/x", "https://h/x/../api/s"]:
            with self.subTest(bad=bad):
                self.assertEqual(S(f'<a href="{bad}">x</a>'), "<a>x</a>")
        for good, out in [("http://127.0.0.1:8000/experiments/e1/#exp-approve", "http://127.0.0.1:8000/experiments/e1/#pg-exp-approve"),
                          ("https://ex.org", "https://ex.org"), ("https://ex.org/?a=1#b", "https://ex.org/?a=1#b"), ("http://2130706433:8000/x", "http://2130706433:8000/x")]:
            with self.subTest(good=good):
                self.assertEqual(S(f'<a href="{good}">x</a>'), f'<a href="{out.replace("=", "&#61;")}">x</a>')

    def test_a_web_address_has_two_slashes_and_a_plain_host_before_the_rule_of_a_path(self):
        for bad in ["http:///127.0.0.1:8000/api/status?refresh=1", "http://\\127.0.0.1:8000/owner/x", "http:\\\\/127.0.0.1:8000/api/status?refresh=1",
                    "http:\\\\127.0.0.1:8000/api/x", "HTTPS:////127.0.0.1:8000/api/x", "http:/\\127.0.0.1:8000/api/x", "http://", "http://a b/x",
                    "http://u@127.0.0.1:8000/x", "ht\ttp:///127.0.0.1:8000/api/x"]:
            with self.subTest(bad=bad):
                self.assertEqual(S(f'<a href="{bad}">x</a>'), "<a>x</a>")
        self.assertEqual(S('<a href="http://h\\x">x</a>'), '<a href="http://h\\x">x</a>')   # the backslash is the path: /x

    def test_a_link_to_a_page_the_lab_makes_or_to_a_website_keeps_a_plain_anchor_and_never_names_a_control(self):
        for x in ["/finding/low-error#where", "/findings/index.md#claim", "/cast/writer#history", "https://example.org/ref#guide", "/#notes",
                  "/line/q#where", "http://127.0.0.1:8000/finding/x#where"]:
            with self.subTest(x=x):
                self.assertEqual(S(f'<a href="{x}">x</a>'), f'<a href="{x}">x</a>')
        for x, out in [("/finding/low-error#exp-approve", "/finding/low-error#pg-exp-approve"), ("/cast/writer#tab-1", "/cast/writer#pg-tab-1"),
                       ("/findings/index.md#run-record", "/findings/index.md#pg-run-record"), ("https://example.org/ref#exp%2Dapprove", "https://example.org/ref#pg-exp-approve"),
                       ("/#owl", "/#pg-owl"), ("/chat/owl#adv:x", "/chat/owl#pg-adv:x"), ("/finding/x#earlier", "/finding/x#pg-earlier"),
                       ("/guide/#where", "/guide/#pg-where"), ("x.md#history", "x.md#pg-history"), ("#where", "#pg-where")]:   # the last three: pages the pages folder holds
            with self.subTest(x=x):
                self.assertEqual(S(f'<a href="{x}">x</a>'), f'<a href="{out}">x</a>')

    def test_two_headings_never_end_on_one_id(self):
        self.assertEqual(S('<h2 id="done">a</h2><h2 id="pg-done">b</h2><p id="tab">c</p><p id="tab">d</p>'),
                         '<h2 id="pg-done">a</h2><h2 id="pg-done-1">b</h2><p id="tab">c</p><p id="pg-tab-1">d</p>')   # tab-1 is a name of the Lab's
        self.assertEqual(S('<p id="">a</p><p id="a b">b</p><p id="">c</p>'), '<p>a</p><p>b</p><p>c</p>')   # no id is no name to number

    def test_a_marker_mask_or_clip_path_refers_to_no_other(self):
        markers = '<svg><defs><marker id="m0"><rect/></marker>' + "".join(f'<marker id="m{i}"><path marker-start="url(#m{i - 1})" marker-mid="url(#m{i - 1})" marker-end="url(#m{i - 1})"/></marker>' for i in range(1, 25)) + '</defs><path marker-start="url(#m24)"/></svg>'
        self.assertEqual(S(markers).count("url("), 1)   # only the path outside: no marker draws another
        self.assertEqual(S('<svg><marker id="m1"><path style="marker: url(#m0); fill: url(#g); -webkit-mask-image: url(#k)"/></marker></svg>'),
                         '<svg><marker id="m1" fill="black" stroke="none" marker-start="none" marker-mid="none" marker-end="none"><path></path></marker></svg>')
        self.assertEqual(S('<svg><mask id="k1"><rect mask="url(#k0)" fill="url(#g)"/><use href="#p"/></mask><clipPath id="c1" clip-path="url(#c0)"/>'
                           '<path id="p" mask="url(#k1)"/></svg>'),
                         '<svg><mask id="k1" fill="black" stroke="none" marker-start="none" marker-mid="none" marker-end="none"><rect></rect><use></use></mask><clipPath id="c1"></clipPath><path id="p" mask="url(#k1)"></path></svg>')
        chain = '<svg><defs><pattern id="p0"><rect fill="red"/></pattern>' + "".join(f'<pattern id="p{i}">' + f'<rect fill="url(#p{i - 1})"/>' * 4 + '</pattern>' for i in range(1, 21)) + '</defs><rect fill="url(#p20)"/></svg>'
        self.assertEqual(S(chain).count("url("), 1)   # only the rect outside: no pattern is filled with another
        self.assertIn('<rect fill="red">', S(chain))   # an honest pattern still draws
        self.assertEqual(S('<svg><pattern id="p1"><rect style="fill: url(#p0); stroke:URL(#p0); filter: url(#f); fill-opacity: 1; stroke: blue"/></pattern></svg>'),
                         '<svg><pattern id="p1" fill="black" stroke="none" marker-start="none" marker-mid="none" marker-end="none"><rect style="fill-opacity: 1; stroke: blue"></rect></pattern></svg>')
        # nor through what its contents inherit from outside it, or a custom property set there
        wrapped = '<svg><defs><pattern id="p0"><rect fill="red"/></pattern>' + "".join(f'<g fill="url(#p{i - 1})"><pattern id="p{i}" fill="inherit">' + '<rect/>' * 4 + '</pattern></g>' for i in range(1, 21)) + '</defs></svg>'
        self.assertNotIn("inherit", S(wrapped))
        self.assertEqual(S(wrapped).count('<pattern id="p20" fill="black" stroke="none"'), 1)
        self.assertEqual(S('<svg style="--a: url(#p0)"><pattern id="p1" style="fill: inherit"><rect style="fill: var(--a)"/></pattern></svg>'),
                         '<svg style="--a: url(#p0)"><pattern id="p1" fill="black" stroke="none" marker-start="none" marker-mid="none" marker-end="none">'
                         '<rect></rect></pattern></svg>')
        self.assertIn('<marker id="m1" fill="black" stroke="none" marker-start="none"', S('<svg><g marker-start="url(#m0)"><marker id="m1"><path/></marker></g></svg>'))

    def test_a_placeholder_spelt_like_a_tag_that_is_never_closed_is_text(self):
        self.assertEqual(S("<p>at <time> on <data>, see <main></p><p>c <title> d</p><p>e <textarea> f <style> g</p><p>h</p>"),
                         "<p>at &lt;time&gt; on &lt;data&gt;, see &lt;main&gt;</p><p>c &lt;title&gt; d</p><p>e &lt;textarea&gt; f &lt;style&gt; g</p><p>h</p>")
        self.assertEqual(S("<p>a <time>t</time> <title>x</title> b</p>"), "<p>a t  b</p>")   # closed: as before
        self.assertEqual(S('<p>a <time datetime="2020"> b</p>'), "<p>a  b</p>")   # with attributes it is no placeholder

    def test_a_drawing_reuses_only_what_reuses_nothing(self):
        bomb = '<svg><defs><g id="a0"><rect/></g>' + "".join(f'<g id="a{i}"><use href="#a{i - 1}"/><use href="#a{i - 1}"/></g>' for i in range(1, 30)) + '</defs><use href="#a29"/></svg>'
        out = S(bomb)
        self.assertEqual(re.findall(r'<use href="([^"]*)"', out), ["#a0", "#a0"])   # the first step stays, every later one shows nothing
        self.assertEqual(S('<svg><use href="#s"/><use href="#s"/><symbol id="s"><circle r="2"/></symbol><use id="u" href="#u"/><use href="#t"/></svg>'),
                         '<svg><use href="#s"></use><use href="#s"></use><symbol id="s"><circle r="2"></circle></symbol><use id="u"></use><use></use></svg>')

    def test_tags_that_only_group_or_dress_text_go_and_their_text_stays_round_2(self):
        self.assertEqual(S('<section><h3>s</h3></section> <aside>n</aside> <center>x</center> <font color=red>f</font> <time datetime=2020>t</time>'),
                         "<h3>s</h3> n x f t")
        self.assertEqual(S("<p>a <name> b</p>"), "<p>a &lt;name&gt; b</p>")

    def test_deep_dropped_content_takes_the_rest_and_no_long_time_round_1(self):
        import time
        t = time.time()
        for x in ["<object>" * 75000 + "</a>" * 75000, "<template>" * 80000 + "</p>" * 80000]:
            self.assertEqual(S(x + "<p>x</p>"), "")
        self.assertLess(time.time() - t, 5)
        self.assertEqual(S("<object>" * 5 + "</object>" * 5 + "<p>x</p>"), "<p>x</p>")

    def test_deep_nesting_is_cut_where_a_browser_would_flatten_it(self):
        out = S("<div>" * 400 + "x")
        self.assertEqual(out.count("<div>"), scrub.MAX_DEPTH)
        self.assertTrue(scrub.balanced(out))


class Parts(unittest.TestCase):
    def test_parts_split_at_top_level_and_refuse_what_is_not_whole(self):
        self.assertEqual(scrub.parts(S("<h1>T</h1>x<ul><li>a<ul><li>b</li></ul></li></ul><br>")),
                         ["<h1>T</h1>", "x", "<ul><li>a<ul><li>b</li></ul></li></ul>", "<br>"])
        self.assertIsNone(scrub.parts("a</p><p>b"))
        self.assertIsNone(scrub.parts("<div>"))
        self.assertEqual(scrub.parts(S('<svg><path d="x"/></svg>')), ['<svg><path d="x"></path></svg>'])

    def test_lesson_anchor_and_model_picker_do_not_share_agent_ids(self):
        for name in ("meta-models", "lesson-suggestion"):
            self.assertEqual(scrub.safe_id(name), "pg-" + name)
            self.assertEqual(scrub.safe_id("pg-" + name), "pg-" + name)
        self.assertEqual(scrub._url("/cast/audit#lesson-suggestion", "href"), "/cast/audit#lesson-suggestion")
        self.assertEqual(scrub._url("/cast/audit#meta-models", "href"), "/cast/audit#pg-meta-models")

    def test_every_id_the_server_writes_is_reserved(self):
        found = set()
        for f in glob.glob(os.path.join(APP, "*.py")):
            src = open(f, encoding="utf-8").read()
            for m in re.finditer(r'''(?<![\w-])id=\\?["']([A-Za-z][\w-]*)(\{)?''', src):
                found.add(m.group(1) + ("{" if m.group(2) else ""))
        agent_ids = {"question", "record"}   # headings of an agent's page that the server looks for (exp_page, xt_question)
        missed = [x for x in found - agent_ids if (scrub.safe_id(x.rstrip("{") + ("1" if x.endswith("{") else "")) == x.rstrip("{") + ("1" if x.endswith("{") else ""))]
        self.assertEqual(missed, [])
        self.assertFalse([x for x in scrub.RESERVED | set(scrub.PREFIXES) if x.startswith(scrub.PREFIX)])
        self.assertFalse([x for x in scrub.RESERVED if len(x) < 2])   # a local of app.js taken for a global
        control = lambda x: x in scrub.CONTROLS or x.startswith(scrub.CONTROL_PREFIXES)  # noqa: E731
        self.assertFalse([x for x in scrub.CONTROLS | set(scrub.CONTROL_PREFIXES) if scrub.safe_id(x) == x])   # a control is also a reserved id
        # every id the server writes on an element the owner presses, fills, opens or focuses
        for f in glob.glob(os.path.join(APP, "*.py")):
            src = open(f, encoding="utf-8").read()
            for tag in re.finditer(r'''<(?:(?:button|input|select|textarea|form|details|a|datalist)\b|[a-z]+\b(?=[^<>]*\btabindex\b))[^<>]*?(?<![\w-])id=\\?["']([A-Za-z][\w-]*)(\{)?''', src):
                with self.subTest(id=tag.group(1)):
                    self.assertTrue(control(tag.group(1) + ("1" if tag.group(2) else "")), f)
        # and every name app.js finds by id or reads from the address
        js = open(os.path.join(APP, "assets", "app.js"), encoding="utf-8").read()
        for x in scrub._app_names()[2] | set(re.findall(r'"([\w-]+)"', re.search(r"\[([^\]]*)\]\.includes\(h\)", js).group(1))) | {"owner=x", "adv:x"}:
            self.assertTrue(control(x), x)
        for x in re.findall(r"/\^#([\w-]+)/\.test\(location\.hash\)", js):
            self.assertTrue(control(x + "1"), x)
        self.assertFalse(control("where") or control("history") or control("claim"))


def _lab():
    """The server of the Lab the other test modules use, or of a Lab made here."""
    import atexit
    import shutil
    sys.path.insert(0, os.path.join(os.path.dirname(APP), "tools"))
    if "project" not in sys.modules:
        tmp = tempfile.mkdtemp(prefix="lab-test-scrub-")
        atexit.register(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, "proj"))
        subprocess.run(["git", "init", "-q", os.path.join(tmp, "proj")], check=True)
        subprocess.run([sys.executable, os.path.join(os.path.dirname(APP), "lab.py"), "init", os.path.join(tmp, "proj"), "--name", "Test"], check=True, capture_output=True)
        os.environ["LAB_DIR"] = os.path.join(tmp, "proj", "lab")
        os.environ["XDG_STATE_HOME"] = os.path.join(tmp, "state")   # the guard's folder of the owner: never the real home
    import server
    return server


VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class Inside(HTMLParser):
    """For each element with an id: whether it stands inside an element marked data-agent. (A self-closed element, such
    as an SVG path, opens nothing; an end tag closes up to its own element.)"""

    def __init__(self, page):
        super().__init__()
        self.stack, self.found = [], []
        self.feed(page)

    def _note(self, attrs):
        a = dict(attrs)
        if "id" in a:
            self.found.append((a["id"], any(x for _, x in self.stack) or "data-agent" in a))
        return "data-agent" in a

    def handle_starttag(self, tag, attrs):
        agent = self._note(attrs)
        if tag not in VOID:
            self.stack.append((tag, agent))

    def handle_startendtag(self, tag, attrs):
        self._note(attrs)

    def handle_endtag(self, tag):
        for k in range(len(self.stack) - 1, -1, -1):
            if self.stack[k][0] == tag:
                del self.stack[k:]
                return


class TheHelper(unittest.TestCase):
    def test_a_self_closed_path_does_not_end_the_box_finding_9(self):
        page = '<div data-agent><svg><path d="x"/></svg><p id="in">a</p></div><p id="out">b</p>'
        self.assertEqual(Inside(page).found, [("in", True), ("out", False)])


class OnThePage(unittest.TestCase):
    """The pages agents write, as the server shows them."""

    FILES = {"scrub-fig.md": '# Figure page\n\n<figure class="nb-fig"><svg viewBox="0 0 9 9"><style>circle{fill:red}</style>'
                             '<circle class="nb-line" r="4"/><script>alert(1)</script></svg><figcaption id="cap">A drawing</figcaption></figure>\n\n'
                             '<script>alert(2)</script>\n\n## Done\n\nx\n\n## Tab 1\n\ny\n',
             "experiments/scrubx/index.md": '<section class="exp-head xt"><button id="exp-approve" style="position:fixed;inset:0">Fake</button></section>\n\n'
                                            "<template><h1>T</h1></template>\n\n# Scrub record\n\n<style>#exp-approve{position:fixed;inset:0}</style>\n\n"
                                            '<div class="exp-ask"><button id="exp-approve" type="button">Fake</button></div>\n\n#### Exp approve\n\n'
                                            '<select><option><h1>T</h1></select>\n\nThe record. <span title="a id=">hello <b class="c">x</b></span>\n',
             "experiments/scrubx/short.md": "<template><h1>X</h1></template>\n\n# Scrub short\n\n## What we will run\n\nA short <b>text</b>, "
                                            '[bars](index.md#exp-approve). <span title="a id=">hello <b class="c">x</b></span>\n\n[The full record](index.md)\n',
             "scrubfig.svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><style>*{display:none}</style><circle r="4"/>'
                             '<foreignObject><form action="/api/x"><button>go</button></form></foreignObject><script>alert(3)</script></svg>'}
    HEAD = ('<section class="exp-head xt" data-exp="scrubx"><div class="xt-meta"></div><!--xt-prov--><div class="xt-row"><span class="xt-badge need">Waiting</span></div>'
            '<div class="exp-ask"><h3>Needs your approval</h3><h4>Bars</h4><p>b</p><div class="cform-f"><button type="button" id="exp-approve" data-name="scrubx">'
            'I approve</button></div></div></section>')

    @classmethod
    def setUpClass(cls):
        import threading
        from http.server import ThreadingHTTPServer
        cls.sv = _lab()
        for rel, text in cls.FILES.items():
            os.makedirs(os.path.dirname(os.path.join(cls.sv.PAGES, rel)), exist_ok=True)
            with open(os.path.join(cls.sv.PAGES, rel), "w", encoding="utf-8") as f:
                f.write(text)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), cls.sv.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        import shutil
        cls.httpd.shutdown(); cls.httpd.server_close()
        for rel in cls.FILES:
            if os.path.exists(os.path.join(cls.sv.PAGES, rel)):
                os.remove(os.path.join(cls.sv.PAGES, rel))
        shutil.rmtree(os.path.join(cls.sv.PAGES, "experiments", "scrubx"), ignore_errors=True)

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def get(self, path):
        import urllib.request
        return urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}").read().decode("utf-8")

    def test_no_link_names_a_machine_whose_drawer_it_would_open(self):
        for x in ("CONTROLS", "RESERVED"):
            p = mock.patch.object(scrub, x, set(getattr(scrub, x))); p.start(); self.addCleanup(p.stop)
        with mock.patch.object(self.sv.project, "config", return_value=dict(machines=[dict(name="workbox")])):
            self.sv.machines_cfg()
        self.assertEqual(S('<a href="/finding/x#workbox">a</a><a href="x.md#workbox">b</a><h2 id="workbox">c</h2>'),
                         '<a href="/finding/x#pg-workbox">a</a><a href="x.md#pg-workbox">b</a><h2 id="pg-workbox">c</h2>')

    def test_figure_and_svg_stay_and_script_and_style_go(self):
        body = self.get("/scrub-fig.md")
        self.assertIn('<figure class="nb-fig"><svg viewBox="0 0 9 9"><circle class="nb-line" r="4"></circle></svg>', body)
        self.assertNotIn("alert(", body)
        self.assertNotIn("fill:red", body)
        self.assertIn(("cap", True), Inside(body).found)

    def test_a_heading_named_like_a_control_keeps_its_anchor_and_contents_entry_finding_7(self):
        body, toc, _ = self.sv.render_md("scrub-fig.md")
        self.assertIn('<h2 id="pg-done">Done</h2>', body)
        self.assertIn(("pg-done", "Done"), toc)
        self.assertIn(("pg-tab-1", "Tab 1"), toc)

    def test_two_headings_that_end_on_one_id_get_two_and_the_contents_follows(self):
        rel = "notes/scrubdup.md"
        os.makedirs(os.path.join(self.sv.PAGES, "notes"), exist_ok=True)
        self.addCleanup(os.remove, os.path.join(self.sv.PAGES, rel))
        with open(os.path.join(self.sv.PAGES, rel), "w", encoding="utf-8") as f:
            f.write("# T\n\n## Done\n\na\n\n## Pg Done\n\nb\n\n[x](#pg-done)\n")
        body, toc, _ = self.sv.render_md(rel)
        self.assertEqual(toc, [("pg-done", "Done"), ("pg-done-1", "Pg Done")])
        self.assertEqual(re.findall(r'<h2 id="([^"]*)"', body), ["pg-done", "pg-done-1"])

    def test_a_relative_link_to_a_page_of_the_lab_keeps_its_anchor_as_the_absolute_one(self):
        rel = "notes/scrubrel.md"
        os.makedirs(os.path.join(self.sv.PAGES, "notes"), exist_ok=True)
        self.addCleanup(os.remove, os.path.join(self.sv.PAGES, rel))
        with open(os.path.join(self.sv.PAGES, rel), "w", encoding="utf-8") as f:
            f.write("# T\n\n[a](../cast/writer#history) [b](/cast/writer#history) [c](../cast/writer#all-experiments) [d](../api/x#history)\n")
        body = self.sv.render_md(rel)[0]
        self.assertEqual(body.count('href="/cast/writer#history"'), 2)
        self.assertIn('href="/cast/writer#pg-all-experiments"', body)
        self.assertIn("<a>d</a>", body)

    def test_the_contents_lists_only_headings_the_page_kept_round_3(self):
        rel = "notes/scruboc.md"
        os.makedirs(os.path.join(self.sv.PAGES, "notes"), exist_ok=True)
        self.addCleanup(os.remove, os.path.join(self.sv.PAGES, rel))
        for wrap in ("noscript", "object", "video", "textarea", "colgroup"):
            with self.subTest(wrap=wrap):
                with open(os.path.join(self.sv.PAGES, rel), "w", encoding="utf-8") as f:
                    f.write(f'# T\n\n<{wrap} markdown="1">\n\n## Read the bars {{#exp%2Dapprove}}\n\n</{wrap}>\n\ntext\n')
                self.assertEqual(self.sv.render_md(rel)[1], [])
        with open(os.path.join(self.sv.PAGES, rel), "w", encoding="utf-8") as f:
            f.write('# T\n\n## Shown {#exp%2Dapprove}\n\ntext\n')
        body, toc, _ = self.sv.render_md(rel)
        self.assertEqual(toc, [("pg-exp-approve", "Shown")])   # the id decoded as a link to it is, then mapped
        self.assertIn('<h2 id="pg-exp-approve">Shown</h2>', body)
        for k, _ in toc:
            self.assertIn(f'id="{k}"', body)

    def _views(self):
        with mock.patch.object(self.sv, "exp_header", return_value=(self.HEAD, "")):
            full = self.sv.page_extras("experiments/scrubx/index.md", self.sv.render_md("experiments/scrubx/index.md")[0])
            short = self.sv.exp_combined("experiments/scrubx/index.md", "experiments/scrubx/short.md")[1]
        return full, short

    def test_the_header_and_its_one_approve_button_are_the_servers_findings_1_and_2(self):
        full, short = self._views()
        for body in (full, short):
            with self.subTest(short=body is short):
                found = Inside(body).found
                self.assertEqual([x for x in found if x[0] == "exp-approve"], [("exp-approve", False)])   # the agent's is text or pg-
                self.assertEqual(body.count('<section class="exp-head xt"'), 1)
                self.assertNotIn(("approve-box", True), found)
                self.assertNotRegex(body, r'<[^>]*style="[^"]*position')   # the agent's button and style are text, or gone
                self.assertNotIn("<template", body)
                self.assertNotIn("<select", body)
                self.assertNotIn(("pg-exp-approve", False), found)
        self.assertIn('href="#pg-exp-approve"', short)
        self.assertIn('<span title="a id&#61;">hello', short)   # the renaming of ids the two parts share starts only at a real id (round 3)

    def test_the_labs_header_comes_right_after_the_title_whatever_the_page_starts_with(self):
        d = os.path.join(self.sv.PAGES, "experiments", "scrubt")
        os.makedirs(d, exist_ok=True)
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for name, text in (("index.md", '<div style="height:99999px">tall</div>\n\nfirst words\n\n# Tall record\n\n## Question\n\nq\n'),
                           ("short.md", '<div style="height:99999px">tall short</div>\n\n# Tall short\n\n## What we will run\n\nx\n')):
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(text)
        head = self.HEAD.replace("scrubx", "scrubt")
        with mock.patch.object(self.sv, "exp_header", return_value=(head, "")):
            full = self.sv.page_extras("experiments/scrubt/index.md", self.sv.render_md("experiments/scrubt/index.md")[0])
            short = self.sv.exp_combined("experiments/scrubt/index.md", "experiments/scrubt/short.md")[1]
        for body, h1 in ((full, "Tall record"), (short, "Tall short")):
            with self.subTest(h1=h1):
                at = body.index('<section class="exp-head xt"')
                self.assertEqual(body[:at].count("data-agent"), 1)   # above the header: the Lab's line and the box of the title, nothing else
                self.assertRegex(body[:at], rf'<div class="prose" data-agent><h1[^>]*>{h1}</h1></div>$')
                self.assertIn("tall", body[at:])

    def test_the_pill_and_the_approval_box_are_found_in_the_servers_header(self):
        short = self._views()[1]
        self.assertIn('<a class="xt-badge need" href="#approve-box">Waiting</a>', short)
        self.assertIn('<div class="exp-ask xs-ask" id="approve-box">', short)

    def test_inlined_figure_is_scrubbed_and_marked(self):
        out = self.sv.findings_web.figure_html(("scrubfig.svg", "cap"))
        self.assertIn('<circle r="4"></circle>', out)
        for bad in ("<style", "<form", "<script", "/api/x", "foreignobject"):
            self.assertNotIn(bad, out.lower())
        self.assertTrue(out.startswith('<div class="prose" data-agent>'))

    def test_other_renderers_are_scrubbed_and_marked(self):
        for out in (self.sv.inv_md("<style>p{}</style>a", "x.md"), self.sv.findings_lead("scrub-fig.md")):
            self.assertTrue(out.startswith('<div class="prose" data-agent>'), out)
            self.assertNotIn("<style", out)
            self.assertNotIn("<script", out)

    def test_a_list_of_words_with_a_list_inside_is_folded_whole(self):
        body = '<h2 id="w">Words used on this page</h2><ul><li><strong>A</strong>: x<ul><li>y</li></ul></li><li><strong>B</strong>: z</li></ul><p>after</p>'
        out, wid = self.sv.words_fold(body)
        self.assertEqual(wid, "w")
        self.assertTrue(out.endswith("</ul></details><p>after</p>"), out)
        self.assertTrue(scrub.balanced(out))

    def test_the_box_cannot_paint_outside_itself_finding_6(self):
        css = open(os.path.join(APP, "assets", "app.css"), encoding="utf-8").read()
        rule = re.search(r"\.prose\[data-agent\] \{([^}]*)\}", css).group(1)
        for x in ("display: flow-root", "transform: translate(0)", "overflow: clip", "isolation: isolate"):   # a fixed or absolute element is placed and clipped by the box; flow-root: a margin in it cannot move the box (round 3)
            self.assertIn(x, rule)
        self.assertIn(".prose[data-agent]:has(> .xt-prov) { margin-top: -.55rem; }", css)   # the provenance line is not cut by its box
        self.assertNotIn("object[data-agent]", css)
        self.assertIn(".xs-ask .xs-body > .prose[data-agent] > *", css)
        self.assertRegex(css, r"#term-pop \{[^}]*max-height")   # the pop-up of a definition cannot grow over the page
        self.assertIn(".prose[data-agent] img, .prose[data-agent] svg:not(svg svg) { max-width: 100%; height: auto; }", css)   # a wide picture is made smaller, not cut
        self.assertIn(".prose[data-agent] > h1 { max-height: 40vh; overflow: clip; }", css)   # a tall title cannot push the Lab's header and buttons down

    def test_a_not_launched_cut_of_the_provenance_line_leaves_the_box_whole_round_1(self):
        d = os.path.join(self.sv.PAGES, "experiments", "scrubp")
        os.makedirs(d, exist_ok=True)
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        with open(os.path.join(d, "index.md"), "w", encoding="utf-8") as f:
            f.write('# T\n\n**Ran** on x. <span title="x. not launched" class="y">z</span> end. Not launched.\n\n## Question\n\nq\n')
        st = dict(launch={"t": 1}, pending=False, older=False, scored=None, marks={})
        with mock.patch.object(self.sv, "exp_header", return_value=(self.HEAD.replace("scrubx", "scrubp"), "")), \
                mock.patch.object(self.sv.experiment, "status", return_value=st):
            body = self.sv.page_extras("experiments/scrubp/index.md", self.sv.render_md("experiments/scrubp/index.md")[0])
        self.assertIn('<div class="xt-row">', body)
        box = re.search(r'<div class="prose" data-agent><p class="xt-prov">.*?</div>', body).group(0)
        self.assertTrue(scrub.balanced(box[len('<div class="prose" data-agent>'):-len("</div>")]), box)
        self.assertNotIn("Not launched", box)
        self.assertNotIn(("exp-approve", True), Inside(body).found)

    def test_links_of_stored_prose_follow_the_rule_of_a_page_round_1(self):
        out = self.sv.md_inline("[x](/api/status?refresh=1) [y](#fl-reason) [z](/#owner=zzz) [w](/owner/abc) [ok](/guide/)")
        for bad in ('href="/api/', 'href="#fl-reason"', 'href="/#owner=', 'href="/owner/'):
            self.assertNotIn(bad, out)
        self.assertIn('<a href="#pg-fl-reason">y</a>', out)
        self.assertIn('<a href="/guide/">ok</a>', out)

    def test_a_value_ending_in_href_keeps_the_box_whole_round_2(self):
        out = self.sv.inv_md('<div><span title="href=">x</span></div>\n\n<p class="z">tail</p>\n', "lines/q.md")
        self.assertEqual(out, '<div class="prose" data-agent><div><span title="href&#61;">x</span></div>\n\n<p class="z">tail</p></div>')
        out = self.sv.inv_md('<p title="href=">x</p>\n\n<div class="c">y</div>\n\n<p>agent text after</p>', "lines/q.md")
        self.assertTrue(scrub.balanced(out[len('<div class="prose" data-agent>'):-len("</div>")]), out)

    def test_the_contents_cannot_write_attributes_into_the_labs_nav_round_2(self):
        rel = "notes/scrubtoc.md"
        os.makedirs(os.path.join(self.sv.PAGES, "notes"), exist_ok=True)
        with open(os.path.join(self.sv.PAGES, rel), "w", encoding="utf-8") as f:
            f.write('# T\n\n## Read on {id=\'a" style="position:fixed" class="talk-writer" data-writer-page="x" x="\'}\n\ntext\n')
        self.addCleanup(os.remove, os.path.join(self.sv.PAGES, rel))
        nav = re.search(r'<nav class="toc".*?</nav>', self.get("/notes/scrubtoc.md"), re.S)
        self.assertIsNone(nav)   # an id with a space is no id: the heading has none, so the contents has no entry


    def test_a_picture_of_markdown_follows_the_rule_of_a_page_and_nothing_else_loads(self):
        import mdsafe
        for bad in ["/api/status?refresh=1#/../..", "/api/status?refresh=1&a=/../..", "/owner/x", "/%61pi/x", "x/../../api/status", "data:image/png;base64,AA"]:
            with self.subTest(bad=bad):
                self.assertIn('src="#"', mdsafe.markdown(f"![x](<{bad}>) and ![y][1]\n\n[1]: <{bad}>", ["tables"]))
        self.assertIn('src="fig/a.png"', mdsafe.markdown("![x](fig/a.png)", []))
        src = ('# h\n\n[a](x "t") ![i](y "t") <http://a.b> <a@b.c> [r][1] ![ri][1]\n\n[1]: z.png "q"\n\n| a | b |\n|:-|-:|\n| 1 | 2 |\n\n'
               '```python\nx\n```\n\n<img src=x srcset=y> <video poster=p> <object data=d> <svg><use xlink:href=x/></svg> <table background=x>\n')
        self.assertEqual(set(re.findall(r'\s([\w:-]+)="', mdsafe.markdown(src, ["tables", "fenced_code"]))) - {"alt", "class", "href", "src", "style", "title"}, set())

    def test_links_of_the_bars_and_other_prose_follow_the_rule_of_a_page_round_2(self):
        import mdsafe
        out = mdsafe.markdown("[a](#exp-approve) [b](/api/status?refresh=1) [d](/#owner=zz) <http://127.0.0.1:8000/api/x> [e](http:#exp-approve) "
                              "[f](&amp;#35;exp-approve) [g](https://ex.org/a?b=1&c=2) [h](x.md)", ["tables"])
        for bad in ('"#exp-approve"', 'href="/api/', 'href="http://127', '"/#owner=', "http:#"):
            self.assertNotIn(bad, out)
        for good in ('href="#pg-exp-approve"', 'href="/#pg-owner=zz"', 'href="https://ex.org/a?b=1&amp;c=2"', 'href="x.md"'):
            self.assertIn(good, out)
        self.assertNotIn("href", self.sv.md_inline("[p](http://127.1:8000/api/status?refresh=1)"))

    def test_relative_links_of_investigations_and_findings_reach_no_route_round_1(self):
        out = self.sv.inv_md("[go](?x/../../api/status?refresh=1) <a href=\"./?x/../../api/status?refresh=1\">b</a> [c](../../../owner/x) [d](f.md)",
                             "investigations/i/index.md")
        self.assertNotIn('"/api/', out)
        self.assertNotIn('"/owner/', out)
        self.assertIn('href="/investigations/i/f.md"', out)

    def test_dashboard_escapes_the_address_of_an_experiment(self):
        idx = os.path.join(self.sv.PAGES, "experiments", "index.md")
        old = open(idx, encoding="utf-8").read() if os.path.exists(idx) else None
        self.addCleanup(lambda: open(idx, "w", encoding="utf-8").write(old) if old is not None else os.remove(idx))
        with open(idx, "w", encoding="utf-8") as f:
            self.assertNotIn("What changed recently", self.sv.dashboard())
            f.write('| 2026-12-01 | [T](x" onmouseover="y) | done |\n')
        self.assertIn('href="/experiments/x&quot; onmouseover=&quot;y"', self.sv.dashboard())

    def test_check_finds_a_broken_relative_link_of_a_findings_page(self):
        import contextlib
        import io
        page = os.path.join(self.sv.PAGES, "findings", "zz-broken.md")
        os.makedirs(os.path.dirname(page), exist_ok=True)
        self.addCleanup(os.remove, page)
        with open(page, "w", encoding="utf-8") as f:
            f.write("# z\n\n[a](missing-zz.md)\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.sv.check()
        self.assertIn("BROKEN LINK in findings/zz-broken.md", out.getvalue())

    def test_check_finds_no_problems(self):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.sv.check(), 0, out.getvalue())


# ---------------------------------------------------------------- what a browser builds
ATTACKS = ["<svg><br><select/>x", "<svg><div><template/>x", "<svg><p><table/>x", "<math><br><select/>y", "<template><h1>T</h1></template>",
           "<select><option><h1>T</h1></select>", "<table><tr><td>a</td></tr><h1>T</h1></table>", "<p><table><td>x", "<a><table><a>",
           "<b><b><b><b><p>x</b>y", '<section class="exp-head xt"><button>Approve</button></section><h1>t</h1>', "<plaintext>x",
           "<svg><foreignObject><div>x</div></foreignObject></svg>", "<svg><title><div>x</div></title></svg>", "<iframe/><p>x",
           '<noscript><p title="</noscript><img src=x onerror=alert(1)>">', "<li>x<li>y", "<dd>x<dt>y", "<table><svg><tr><td>x",
           "<svg><table><tr>", "<frameset><frame>", "<math><mi><table>", "<h1><a><div>x</a>", "<p><b><div>x</b>y", "<ul><li><table><tr><td><li>",
           "<pre>\n\nx", "<div>" * 300, '<p>a. <span title="x.>z</span> end</p>', "<object>" * 300 + "<p>x",
           '<svg viewBox="0 0 1 1"><clipPath id="c"><rect/></clipPath><linearGradient><stop/></linearGradient></svg>',
           '<div><span title="href=">x</span></div><p class="z">tail</p>', '<p title="href=">x</p><div class="c">y</div><p>agent text after</p>',
           '<svg><a href="#x"><circle r="3"/></a><rect/></svg><p>after</p>', "<section><h3>s</h3></section><center><p>x</center>y",
           '<a href="http:#exp-approve">a</a><a href="http:/api/status">b</a>', '<a href="http:///127.0.0.1:8000/api/status">a</a><a href="http://\\h/x">b</a>',
           '<a href="/finding/x#where">a</a><a href="https://example.org/r#guide">b</a><a href="/cast/w#tab-1">c</a>', '<h2 id="done">a</h2><h2 id="pg-done">b</h2>',
           "<p>at <time> on <data>, <main></p><p>c <title> d</p><p>e <textarea> f", "<p>a <script>x<p>b", "<svg><title>t<rect/></svg><p>x",
           '<svg><defs><g id="a0"><rect/></g><g id="a1"><use href="#a0"/><use href="#a0"/></g></defs><use href="#a1"/></svg>',
           '<img src="x.png" width="1800" height="25">',
           '<svg><marker id="m0"><rect/></marker><marker id="m1"><path marker-end="url(#m0)" style="marker: url(#m0)"/></marker><path marker-end="url(#m1)"/></svg>']
TAGS = ["p", "a", "b", "i", "code", "li", "ul", "ol", "dl", "dd", "dt", "h1", "h2", "table", "caption", "tbody", "thead", "tr", "td", "th",
        "svg", "g", "title", "desc", "text", "path", "foreignObject", "math", "mi", "div", "pre", "figure", "details", "summary", "span", "br",
        "img", "select", "option", "template", "textarea", "xmp", "style", "script", "iframe", "noscript", "plaintext", "font", "nobr",
        "form", "button", "input", "colgroup", "col", "body", "folder"]
BITS = [' id="side"', ' style="position:fixed"', " name=x", ' href="/api/x"', " color=red", " /", "/", ' class="exp-head"', "", "", ""]
TEXT = ["x", " ", "\n", "a < b", "&amp;", "<!--", "-->", "]]>", "\x00", "<", "</"]


def _soup(r):
    o = []
    for _ in range(r.randint(1, 30)):
        c, t = r.random(), r.choice(TAGS)
        o.append(f"<{t}{r.choice(BITS)}>" if c < .5 else f"</{t}>" if c < .8 else r.choice(TEXT))
    return "".join(o)


JS = r"""document.addEventListener("DOMContentLoaded", () => {
  const N = %d, res = {bad: [], sig: {}}, by = new Map();
  for (const s of document.querySelectorAll("lab-sentinel")) by.set(s.getAttribute("data-i"), s);
  const kids = n => { const o = []; for (const c of (n.content || n).childNodes) { const s = sig(c); if (s === null) continue;
    if (typeof s === "string" && typeof o[o.length - 1] === "string") o[o.length - 1] += s; else o.push(s); } return o; };
  const sig = n => n.nodeType === 3 ? n.data : n.nodeType !== 1 ? null : [(n.namespaceURI.endsWith("svg") ? "s:" : n.namespaceURI.endsWith("MathML") ? "m:" : "")
    + n.localName.toLowerCase(), [...n.attributes].map(a => a.name.toLowerCase() + "=" + a.value).sort(), kids(n)];
  for (let i = 0; i < N; i++) {
    const s = by.get(String(i));
    if (!s) { res.bad.push([i, "sentinel missing"]); continue; }
    if (s.parentNode !== document.body) res.bad.push([i, "sentinel not a child of body"]);
    const w = s.previousElementSibling;
    if (!w || !w.matches("div.prose[data-agent]")) { res.bad.push([i, "no box right before the sentinel"]); continue; }
    if (w.previousElementSibling !== (i ? by.get(String(i - 1)) : null)) res.bad.push([i, "something between the boxes"]);
    res.sig[i] = kids(w);
  }
  if (!by.has(String(N))) res.bad.push([N, "last sentinel missing"]);
  const pre = document.createElement("pre"); pre.id = "%s"; pre.textContent = JSON.stringify(res); document.documentElement.appendChild(pre);
});"""


class Tree(HTMLParser):
    """The tree of scrubbed HTML as scrub means it: every element closed by its own end tag, voids known, svg never void."""

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.root = ["", [], []]
        self.stack = [self.root]
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        ns = "s:" if tag == "svg" or self.stack[-1][0].startswith("s:") else ""
        el = [ns + tag, sorted(f"{k}={v or ''}" for k, v in attrs), []]
        self._add(el)
        if ns or tag not in VOID:
            self.stack.append(el)

    def handle_endtag(self, tag):
        assert self.stack[-1][0].split(":")[-1] == tag, (tag, self.stack[-1][0])
        self.stack.pop()

    def handle_data(self, data):
        if self.stack[-1][0] == "pre" and not self.stack[-1][2] and data.startswith("\n"):
            data = data[1:]   # the newline a browser drops after <pre>
        if data:
            self._add(data)

    def _add(self, x):
        k = self.stack[-1][2]
        if isinstance(x, str) and k and isinstance(k[-1], str):
            k[-1] += x
        else:
            k.append(x)


def _allowed(kids, svg=False):
    for k in kids:
        if isinstance(k, str):
            continue
        tag, attrs, sub = k
        name = tag.split(":")[-1]
        inside = svg or name == "svg"
        if tag.startswith("s:") != inside or name not in (scrub.SVG if inside else scrub.HTML):
            yield f"tag {tag}"
        ok = scrub.SVG_ATTRS | {"href", "xlink:href"} if inside else scrub.GLOBAL_ATTRS | scrub.ATTRS.get(name, set())
        yield from (f"attribute {tag} {a}" for a in attrs if a.split("=")[0] not in ok)
        yield from _allowed(sub, inside)


class InTheBrowser(unittest.TestCase):
    """The known attacks and a few hundred random tag soups, each scrubbed and boxed as the server boxes a page and
    followed by a sentinel, in one document read by Chromium: each sentinel stands right after its box, each box holds
    only allowed tags and attributes, in the tree scrub wrote, and the last sentinel is there (nothing swallowed the rest)."""

    def test_the_browser_builds_what_scrub_wrote(self):
        sv = _lab()
        exe = os.environ.get("LAB_CHROMIUM") or sv.chromium()
        if not exe or not os.path.isfile(exe if os.sep in exe else (__import__("shutil").which(exe) or "")):
            self.skipTest("no Chromium (set LAB_CHROMIUM to a chromium or chrome-headless-shell)")
        r = random.Random(20261224)
        cases = ATTACKS + [_soup(r) for _ in range(400)]
        outs = [S(c) for c in cases]
        key = "r%08x" % r.getrandbits(32)
        doc = (f"<!DOCTYPE html><html><head><meta charset=utf-8><script>{JS % (len(cases), key)}</script></head><body>"
               + "".join(sv.agent_box(o) + f'<lab-sentinel data-i="{i}"></lab-sentinel>' for i, o in enumerate(outs))
               + f'<lab-sentinel data-i="{len(cases)}"></lab-sentinel></body></html>')
        with tempfile.TemporaryDirectory(prefix="lab-test-scrub-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(doc)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile",
                                "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
        m = re.search(rf'<pre id="{key}">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        import html
        res = json.loads(html.unescape(m.group(1)))
        self.assertEqual(res["bad"], [])
        for i, out in enumerate(outs):
            got = res["sig"][str(i)]
            self.assertEqual(list(_allowed(got)), [], cases[i])
            self.assertEqual(got, json.loads(json.dumps(Tree(out).root[2])), cases[i])


if __name__ == "__main__":
    unittest.main()
