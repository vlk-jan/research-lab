"""Tests of app/scrub.py: stripping active HTML while keeping harmless markup and inline SVG byte-identical.

    python3 -m unittest discover -s tests -p 'test_scrub.py'
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import scrub  # noqa: E402


class Untouched(unittest.TestCase):
    def test_matplotlib_inline_svg_figure_comes_back_byte_identical(self):
        figure = (
            '<figure class="plot">\n'
            '<!-- Created with matplotlib 3.9 -->\n'
            '<svg xmlns:xlink="http://www.w3.org/1999/xlink" width="360pt" height="240pt" viewBox="0 0 360 240" xmlns="http://www.w3.org/2000/svg">\n'
            ' <defs>\n'
            '  <style type="text/css">*{stroke-linejoin: round; stroke-linecap: butt}\n'
            'g > path { fill: none; }</style>\n'
            '  <path id="m1a2b" d="M 0 3 C 0.79 3 1.56 2.68 2.12 2.12"/>\n'
            '  <clipPath id="p0">\n'
            '   <rect x="45" y="28.8" width="279" height="184.8"/>\n'
            '  </clipPath>\n'
            ' </defs>\n'
            ' <g id="figure_1" clip-path="url(#p0)">\n'
            '  <image id="img0" width="64" height="64" x=\'10\' y=\'20\' xlink:href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABpfZFQAAAAABJRU5ErkJggg=="/>\n'
            '  <use xlink:href="#m1a2b" x="100" y="120" style="fill: #1f77b4"/>\n'
            '  <path d="M 45 213.6 L 324 28.8" style="stroke: #1f77b4; stroke-width: 1.5"/>\n'
            ' </g>\n'
            '</svg>\n'
            '<figcaption>Figure 1: spectrum at T &lt; 10 K.</figcaption>\n'
            '</figure>'
        )
        self.assertEqual(scrub.scrub(figure), figure)

    def test_doctype_mathml_and_data_image_src_are_kept_byte_identical(self):
        doc = (
            '<!DOCTYPE html>\n'
            '<DIV data-k=\'1\' class="box">'
            '<math xmlns="http://www.w3.org/1998/Math/MathML"><mrow><mi>x</mi><mo>=</mo><mn>1</mn></mrow></math>'
            '<img src="data:image/png;base64,AAAA" alt="dot" />'
            '</DIV>'
        )
        self.assertEqual(scrub.scrub(doc), doc)

    def test_entities_and_character_references_in_text_are_kept_exactly(self):
        text = "<p>A &amp; B &lt; C, &#955; = 1&nbsp;nm, &#x03bb; and raw x&y &amp</p>"
        self.assertEqual(scrub.scrub(text), text)


class Attacks(unittest.TestCase):
    def test_script_with_content_is_removed(self):
        out = scrub.scrub("<p>before</p><script>alert(1)</script><p>after</p>")
        self.assertEqual(out, "<p>before</p><p>after</p>")

    def test_unclosed_script_drops_everything_after_it(self):
        out = scrub.scrub("<p>before</p><script>alert(1)<p>after</p><b>still bad</b>")
        self.assertEqual(out, "<p>before</p>")

    def test_event_handlers_including_unquoted_and_mixed_case_are_removed(self):
        out = scrub.scrub('<p>hi</p><img src=x onerror=alert(1)><span OnClick="evil()" class="ok">stay</span>')
        self.assertNotIn("onerror", out.lower())
        self.assertNotIn("onclick", out.lower())
        self.assertNotIn("alert", out)
        self.assertIn('<img src=x >', out)
        self.assertIn('<span class="ok">stay</span>', out)
        self.assertIn("<p>hi</p>", out)

    def test_javascript_and_vbscript_href_forms_are_removed(self):
        cases = [
            '<a href="javascript:alert(1)">go</a>',
            '<a href=javascript:alert(1)>go</a>',
            '<a href="&#106;avascript:alert(1)">go</a>',
            '<a href="jav&#x09;ascript:alert(1)">go</a>',
            '<a href="  &#x0a;JaVaScRiPt:alert(1)">go</a>',
            '<a href="vbscript:msgbox(1)">go</a>',
            '<a xlink:href="javascript:alert(1)">go</a>',
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                out = scrub.scrub(f"<p>lead</p>{bad}<p>tail</p>")
                self.assertEqual(out, "<p>lead</p><a >go</a><p>tail</p>")

    def test_data_url_on_anchor_and_non_image_src_is_removed(self):
        out = scrub.scrub('<p>a</p><a href="data:text/html,<script>alert(1)</script>">click</a><img src="data:text/html,x"><p>b</p>')
        self.assertNotIn("data:", out.lower())
        self.assertNotIn("script", out.lower())
        self.assertIn("<p>a</p><a >click</a><img ><p>b</p>", out)

    def test_dangerous_container_and_void_elements_are_removed(self):
        cases = [
            '<iframe src="https://evil.example">fallback</iframe>',
            '<frame src="https://evil.example">',
            '<object data="evil.swf"><param name="a" value="1">fallback</object>',
            '<embed src="evil.swf" type="application/x-shockwave-flash">',
            '<base href="https://evil.example/">',
            '<meta http-equiv=refresh content="0;url=https://evil.example">',
            '<form action="https://evil.example"><input name="x"><button>send</button></form>',
            '<link rel=stylesheet href="https://evil.example/a.css">',
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                out = scrub.scrub(f"<p>before</p>{bad}<p>after</p>")
                self.assertEqual(out, "<p>before</p><p>after</p>")

    def test_script_inside_svg_is_removed_while_svg_stays(self):
        out = scrub.scrub('<p>fig</p><svg><script>alert(1)</script><circle r="4"/></svg><p>end</p>')
        self.assertEqual(out, '<p>fig</p><svg><circle r="4"/></svg><p>end</p>')

    def test_formaction_on_button_is_removed(self):
        out = scrub.scrub('<p>pre</p><button type="button" formaction="javascript:alert(1)">Go</button><p>post</p>')
        self.assertEqual(out, '<p>pre</p><button type="button" >Go</button><p>post</p>')

    def test_nested_dropped_elements_and_void_inside_dropped_are_handled(self):
        self.assertEqual(
            scrub.scrub('<p>a</p><form><iframe src="x">in</iframe>still</form><p>b</p>'),
            "<p>a</p><p>b</p>",
        )
        self.assertEqual(
            scrub.scrub('<p>a</p><object><embed src="x.swf"></object><p>b</p>'),
            "<p>a</p><p>b</p>",
        )
        self.assertEqual(
            scrub.scrub('<p>a</p><iframe><form>unclosed</iframe><p>b</p>'),
            "<p>a</p><p>b</p>",
        )

    def test_attributes_left_in_a_tag_keep_their_bytes(self):
        out = scrub.scrub('<svg viewBox="0 0 9 9" onload="bad()"><image X=\'a"b&amp;c\' href="data:image/png;base64,AA"/></svg>')
        self.assertEqual(out, '<svg viewBox="0 0 9 9" ><image X=\'a"b&amp;c\' href="data:image/png;base64,AA"/></svg>')
        self.assertEqual(scrub.scrub('<button disabled formaction="data:text/html,hi">Ok</button>'), "<button disabled >Ok</button>")

    def test_urls_are_decoded_once_and_only_c0_and_space_are_stripped(self):
        harmless = '<a href="&amp;#106;avascript:x">a</a><a href="javascript&amp;colon;x">b</a><a href="&nbsp;javascript:x">c</a>'
        self.assertEqual(scrub.scrub(harmless), harmless)

    def test_malformed_end_tag_cannot_smuggle_a_script(self):
        out = scrub.scrub('<p>hi</p></div x="><script>alert(1)</script>"><p>bye</p>')
        self.assertNotIn("<script", out.lower())
        self.assertIn("<p>hi</p>", out)
        self.assertIn("<p>bye</p>", out)


class BrowserReadsItOtherwise(unittest.TestCase):
    """Markup that html.parser and a browser split differently; the payload must not come back as a live tag."""

    PAYLOAD = "<img src=x onerror=alert(1)>"

    def test_style_title_and_textarea_inside_svg_or_math_cannot_start_a_tag(self):
        for outer, inner in [("svg", "style"), ("math", "style"), ("svg", "title"), ("svg", "textarea")]:
            with self.subTest(outer=outer, inner=inner):
                out = scrub.scrub(f"<{outer}><{inner}>{self.PAYLOAD}</{inner}></{outer}>")
                self.assertEqual(out, f"<{outer}><{inner}>&lt;img src=x onerror=alert(1)></{inner}></{outer}>")
        # An unclosed one: older html.parser drops the rest, newer ones keep it as text; neither may start a tag.
        for inner in ["style", "title", "textarea"]:
            with self.subTest(unclosed=inner):
                out = scrub.scrub(f"<svg><{inner}>{self.PAYLOAD}")
                self.assertTrue(out.startswith(f"<svg><{inner}>"))
                self.assertNotIn("<img", out)

    def test_dropped_element_cannot_join_a_stray_less_than_sign_to_a_tag(self):
        for gap in ["<script>x</script>", "<meta>", "<!-- > -->", "</iframe>"]:
            with self.subTest(gap=gap):
                out = scrub.scrub(f"<p>a <{gap}img src=x onerror=alert(1)></p>")
                self.assertEqual(out, "<p>a &lt;img src=x onerror=alert(1)></p>")
                self.assertEqual(scrub.scrub(out), out)

    def test_end_tag_quoted_in_an_attribute_ends_title_and_textarea(self):
        # A browser ends title and textarea at the first </title>, </textarea>, even inside what looks like a quote.
        for outer in ["", "<svg>"]:
            for inner in ["title", "textarea", "style"]:
                with self.subTest(outer=outer, inner=inner):
                    out = scrub.scrub(f'{outer}<{inner}><p title="</{inner}>{self.PAYLOAD}">')
                    self.assertNotIn("onerror", out)

    def test_css_with_a_less_than_sign_stays_byte_identical(self):
        css = "<style>@media (width < 600px) { p { margin: 0 } }</style>"
        self.assertEqual(scrub.scrub(css), css)

    def test_elements_whose_end_browsers_find_elsewhere_are_dropped(self):
        for tag in ["noscript", "NOSCRIPT", "xmp", "noembed", "noframes"]:
            with self.subTest(tag=tag):
                out = scrub.scrub(f'<{tag}><p title="</{tag}>{self.PAYLOAD}"></{tag}>')
                self.assertNotIn("onerror", out)
        self.assertEqual(scrub.scrub("<p>a</p><plaintext>" + self.PAYLOAD), "<p>a</p>")

    def test_self_closed_raw_text_tag_is_dropped(self):
        for tag in ["style", "title", "textarea", "xmp", "noembed", "iframe", "script"]:
            with self.subTest(tag=tag):
                out = scrub.scrub(f'<{tag}/><p title="</{tag}>x">')
                self.assertEqual(out, f'<p title="</{tag}>x">')

    def test_comment_or_cdata_holding_a_closing_bracket_is_dropped(self):
        for odd in ["<!-->", "<!--->", "<!-- a --!>", "<![CDATA[>"]:
            with self.subTest(odd=odd):
                out = scrub.scrub(f"<p>{odd}{self.PAYLOAD}--> ]]></p>")
                self.assertNotIn("onerror", out)
        kept = "<!-- Created with matplotlib --><svg><![CDATA[a < b]]></svg>"
        self.assertEqual(scrub.scrub(kept), kept)

    def test_smil_animation_cannot_write_a_javascript_url(self):
        for anim in ['<set attributeName="href" to="javascript:alert(1)"/>',
                     '<animate attributeName=href values="#a; javascript:alert(1)" />',
                     '<animate attributeName="xlink:href" from="&#106;avascript:alert(1)" by="vbscript:x"/>']:
            with self.subTest(anim=anim):
                out = scrub.scrub(f"<svg><a>{anim}<text>x</text></a></svg>")
                self.assertNotIn("script:", out)
                self.assertNotIn("&#106;", out)
        ok = '<animate attributeName="opacity" values="0;1" dur="1s"/>'
        self.assertEqual(scrub.scrub(ok), ok)


if __name__ == "__main__":
    unittest.main()
