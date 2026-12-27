"""A figure written as a Markdown picture of a one-line SVG in the page's own folder is drawn into the page, like an included figure.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-svgemb-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402

E1, E2 = "experiments/svgemb_e1", "experiments/svgemb_e2"
OUTSIDE = os.path.join(os.path.dirname(server.PAGES), "svgemb-outside.svg")
# as nbfig writes them: one line, no xmlns
CURVE = '<svg viewBox="0 0 330 250" role="img"><path class="nb-line" d="M0 0L9 9"/><text class="nb-tick" x="1" y="1">zqcurve</text></svg>\n'
BAD = ('<svg viewBox="0 0 9 9"><script>alert(1)</script><circle class="nb-dot" r="4" onload="alert(2)"/>'
       '<foreignObject><div>zqisland</div></foreignObject><image href="javascript:alert(3)"/>'
       '<use href="http://zqhost.example/x.svg#a"/><text>zqbad</text></svg>\n')
FILES = {f"{E1}/fig/a.svg": CURVE, f"{E1}/fig/bad.svg": BAD,
         f"{E1}/fig/multi.svg": '<svg viewBox="0 0 9 9">\n<text>zqmulti</text>\n</svg>\n',
         f"{E1}/fig/big.svg": '<svg viewBox="0 0 9 9"><text>zqbig</text>' + " " * (512 * 1024) + "</svg>\n",
         f"{E1}/fig/ok.svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><text>zqok</text></svg>\n',
         f"{E2}/fig/b.svg": '<svg viewBox="0 0 9 9"><text>zqother</text></svg>\n'}


class SvgEmbed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for rel, text in FILES.items():
            os.makedirs(os.path.dirname(os.path.join(server.PAGES, rel)), exist_ok=True)
            with open(os.path.join(server.PAGES, rel), "w", encoding="utf-8") as f:
                f.write(text)
        with open(OUTSIDE, "w", encoding="utf-8") as f:
            f.write('<svg viewBox="0 0 9 9"><text>zqoutside</text></svg>\n')
        os.symlink(OUTSIDE, os.path.join(server.PAGES, E1, "fig", "c.svg"))
        os.symlink(os.path.join(server.PAGES, E2, "fig", "b.svg"), os.path.join(server.PAGES, E1, "fig", "d.svg"))

    @classmethod
    def tearDownClass(cls):
        for e in (E1, E2):
            shutil.rmtree(os.path.join(server.PAGES, e), True)
        os.remove(OUTSIDE)

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def page(self, text, strict=False):
        full = os.path.join(server.PAGES, E1, "notes.md")
        if not os.path.exists(full):
            self.addCleanup(os.remove, full)
        with open(full, "w", encoding="utf-8") as f:
            f.write("# Notes\n\n" + text + "\nzqafter\n")
        return server.render_md(f"{E1}/notes.md", strict)[0]

    def test_picture_is_drawn_inline(self):
        body = self.page("Some text.\n![The curve](fig/a.svg)\n")
        self.assertIn('<figure class="nb-fig"', body)
        self.assertIn('<svg viewBox="0 0 330 250"', body)
        self.assertIn('class="nb-line"', body)
        self.assertIn("<figcaption>The curve</figcaption>", body)
        self.assertNotIn("<img", body)
        self.assertIn("Some text.", body); self.assertIn("zqafter", body)

    def test_svg_is_scrubbed_as_an_include(self):
        body = self.page("![Bad](fig/bad.svg)\n")
        self.assertIn('<figure class="nb-fig"', body); self.assertIn("zqbad", body)
        for gone in ("<script", "alert(", "onload", "zqisland", "foreignobject", "javascript:", "zqhost"):
            self.assertNotIn(gone, body.lower())

    def test_these_stay_a_picture(self):
        for href, word in (("../svgemb_e2/fig/b.svg", "zqother"), ("fig/c.svg", "zqoutside"), ("fig/d.svg", "zqother"),
                           ("/experiments/svgemb_e1/fig/a.svg", "zqcurve"), ("fig/big.svg", "zqbig"), ("fig/multi.svg", "zqmulti")):
            with self.subTest(href=href):
                body = self.page(f"![Fig]({href})\n")
                self.assertIn("<img", body); self.assertNotIn(word, body); self.assertNotIn("nb-fig", body)

    def test_caption_is_escaped(self):
        body = self.page('![<b>x</b>"](fig/a.svg)\n')
        self.assertIn("<figcaption>&lt;b&gt;x&lt;/b&gt;&quot;</figcaption>", body)
        self.assertNotIn("<b>x", body)

    def test_picture_in_a_sentence_stays(self):
        body = self.page("See ![The curve](fig/a.svg) here.\n")
        self.assertIn("<img", body); self.assertNotIn("zqcurve", body)

    def test_missing_picture_is_still_checked(self):
        self.page("![x](fig/gone.svg)\n", True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            server.check()
        self.assertIn(f"MISSING PICTURE in {E1}/notes.md", out.getvalue())

    def checked(self, text):
        self.page(text, True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            n = server.check()
        return out.getvalue(), n

    def test_an_svg_shown_as_a_picture_is_a_broken_figure(self):
        out, _ = self.checked('<img src="fig/a.svg">\n')
        self.assertIn(f"BROKEN FIGURE in {E1}/notes.md: /{E1}/fig/a.svg", out)
        self.assertIn("![caption](fig/<name>.svg)", out)

    def test_an_svg_on_its_own_line_is_not_a_broken_figure(self):
        self.assertNotIn("BROKEN FIGURE", self.checked("![c](fig/a.svg)\n")[0])

    def test_a_plain_svg_picture_is_not_flagged(self):
        self.assertNotIn("BROKEN FIGURE", self.checked("See ![c](fig/ok.svg) here.\n")[0])


if __name__ == "__main__":
    unittest.main()
