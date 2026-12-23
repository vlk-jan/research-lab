"""Markdown an agent wrote (the Bars and Setup of a page, the Setup in a launch record) reaches the page as text, not as HTML.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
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
    TMP = tempfile.mkdtemp(prefix="lab-test-mdsafe-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")

import mdsafe  # noqa: E402
import server  # noqa: E402

BAD = ('<script>alert(1)</script>\n\nAn image <img src=x onerror="alert(1)"> and [a link](javascript:alert(1)), '
       '[another](&#106;avascript:alert(1)), [a third](<java\tscript:alert(1)>) and ![a picture](data:text/html,x).\n\n')
GOOD = "| a | b |\n|---|---|\n| 1 | 2 |\n\n```\nx < y\n```\n\nA formula \\(a < b\\) and [a page](/experiments/x/index.md).\n"
EVIL_MATH = '[a](\\(x"onmouseover="alert(1)\\))\n'


class Escape(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def check(self, out):
        for bad in ("<script", "<img src=x", "script:", "data:", "onmouseover=\""):
            self.assertNotIn(bad, out)
        self.assertIn("&lt;script&gt;", out)
        self.assertIn("<table>", out)
        self.assertIn("<pre><code>x &lt; y", out)
        self.assertIn("\\(a &lt; b\\)", out)
        self.assertIn('href="/experiments/x/index.md"', out)

    def test_markdown(self):
        self.check(server.with_math(BAD + GOOD + EVIL_MATH, lambda t: mdsafe.markdown(t, ["tables", "fenced_code"])))

    def test_launch_record(self):
        rec = {"x": {"launch": {"t": 1, "record": {"command": "run", "by": "lab", "setup": BAD + GOOD}}}}
        with mock.patch.object(server.experiment, "load", return_value=rec):
            page, code = server.launch_page("x")
        self.assertEqual(code, 200)
        self.check(page.split("<h3>Setup")[1].split("</section>")[0])

    def test_quotes_in_text_kept(self):
        out = mdsafe.markdown('`href="javascript:void(0)"` and src="data:text/plain,hello", [a link](javascript:alert(1))', ["fenced_code"])
        self.assertIn('<code>href="javascript:void(0)"</code> and src="data:text/plain,hello"', out)
        self.assertIn('<a href="#">a link</a>', out)

    def test_no_id_or_class_of_the_page(self):
        out = mdsafe.markdown("```{#exp-approve .python .exp-ask}\nx\n```\n\n```python\ny\n```\n", ["tables", "fenced_code"])
        self.assertNotIn("id=", out)
        self.assertNotIn("exp-ask", out)
        self.assertEqual(out.count('<code class="language-python">'), 2)
        for ext in ("attr_list", "md_in_html", "extra"):
            with self.assertRaises(ValueError):
                mdsafe.markdown("x", [ext])

    def test_chat_reply(self):
        out = server.md_chat('**bold** <img src=x onerror="alert(1)">\n\n' + GOOD)
        self.assertNotIn("<img", out)
        self.assertIn("&lt;img", out)
        self.assertIn("<strong>bold</strong>", out)
        self.assertIn("\\(a &lt; b\\)", out)

    def test_proposal_card(self):
        with mock.patch.object(server, "notation_rows", return_value=(None, {})), mock.patch.object(server.notation_web, "chat_cards", return_value=""):
            out = server.adv_html('A line <script>x</script>:\n\n```notation\nlatex: a\nmeaning: **the** <b>size</b>\n```\n', 0)
        self.assertNotIn("<script", out)
        self.assertNotIn("<b>size", out)
        self.assertIn('<div class="prop"><div class="prop-h">', out)
        self.assertIn('<button type="button" class="adopt" data-msg="0" data-k="0">Adopt</button>', out)
        self.assertIn("<strong>the</strong>", out)

    def test_open_item(self):
        out = server.item_html({"id": "oi-1", "what": BAD, "next": "**go**", "where": "x"})
        self.assertNotIn("<script", out)
        self.assertNotIn("<img src=x", out)
        self.assertIn('<li class="oi" id="oi-1">', out)
        self.assertIn("<strong>go</strong>", out)

    def test_briefing(self):
        with mock.patch.object(server.chat, "briefings", return_value=["2026-01-02"]), mock.patch.object(server, "read_text", return_value=BAD + GOOD):
            page, code = server.briefing_page()
        self.assertEqual(code, 200)
        body = page.split("<h1>Briefing of")[1].split("</article>")[0]   # the page's own scripts come after
        self.assertNotIn("<script", body)
        self.assertNotIn("<img src=x", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertIn("<table>", body)

    def test_card_mark_in_text(self):
        honest = "```notation\nlatex: a\nmeaning: b\n```\n"
        forged = '[click](https://example.com "zzprop0zz") ![zzrw0zz](/x.png) zzprop99zz zzrw99zz\n\nzzprop0zz\n\n'
        with mock.patch.object(server, "notation_rows", return_value=(None, {})), mock.patch.object(server.notation_web, "chat_cards", return_value=""):
            out = server.adv_html(forged + honest, 0)
        self.assertEqual(out.count('<div class="prop">'), 1)
        self.assertEqual(out.count("<button"), 1)
        self.assertIn('title="zzprop0zz"', out)
        out = server.writer_html(forged + "```rewrite\npage: x.md\n--- old\na\n--- new\nb\n```\n", 0, {})
        self.assertEqual(out.count("<button"), out.count("<button", out.index("zzrw99zz")))   # every button comes from the one real card, after the text
        self.assertIn('alt="zzrw0zz"', out)
        self.assertEqual(out.count('<div class="prop rw">'), 1)

    def test_open_items_without_items(self):
        with mock.patch.object(server, "read_text", return_value="# Open items\n\n" + BAD):
            page = server.open_items_page()
        body = page.split('<article class="prose oi-page">')[1].split("</article>")[0]
        self.assertNotIn("<script", body)
        self.assertNotIn("<img src=x", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertIn('id="oi-look"', body)
        self.assertIn("0 open", body)

    def test_open_item_id(self):
        self.assertNotIn('id="drawer-b"', server.item_html({"id": "drawer-b", "what": "x"}))
        self.assertIn(">drawer-b</span>", server.item_html({"id": "drawer-b", "what": "x"}))

    def test_addresses(self):
        for target, ok in (("https://example.com/a", True), ("http://x", True), ("mailto:a@b.c", True), ("#oi-3", True),
                           ("/experiments/x/index.md", True), ("figs/a.png", True), ("../a.md", True), ("/api/status", False),
                           ("javascript:alert(1)", False), ("data:text/html,x", False), ("file:///etc/passwd", False), ("blob:x", False),
                           ("ssh://h", False), ("vscode://x", False), ("//evil.com/a", False), ("/\\evil.com", False), ("HTTPS:x", False), ("HTTPS://x", True)):
            out = mdsafe.markdown(f"[a](<{target}>)", [])
            self.assertEqual('href="#"' not in out, ok, target)
        for target, ok in (("figs/a.png", True), ("/files/a.png", True), ("/apiary.png", True),
                           ("/api/status?refresh=1", False), ("api/status", False), ("../../api/status", False), ("./api/x", False),
                           ("/%2e%2e/api/x", False), ("/%61pi/x", False), ("/API/x", False), ("//evil.com/a.png", False),
                           ("https://example.com/a.png", False), ("data:image/png;base64,AA", False), ("file:///a.png", False)):
            out = mdsafe.markdown(f"![a](<{target}>)", [])
            self.assertEqual('src="#"' not in out, ok, target)

    def test_math_token_in_text(self):
        self.assertIn("zzmath0zz", server.with_math("zzmath0zz", lambda t: mdsafe.markdown(t, ["fenced_code"])))
        self.assertIn("\\(a\\) zzmath5zz", server.with_math("\\(a\\) zzmath5zz", lambda t: mdsafe.markdown(t, ["fenced_code"])))

    def test_math_token_copies_not_filled(self):
        src = "\\(" + "x" * 1000 + "\\)" + " zzmath0zz" * 100
        self.assertLess(len(server.with_math(src, lambda t: mdsafe.markdown(t, ["fenced_code"]))), 3 * len(src))

    def test_math_not_in_a_tag(self):
        out = server.with_math("```\\(x exp-ask talk-writer pp\\)\ny\n```\n", lambda t: mdsafe.markdown(t, ["tables", "fenced_code"]))
        for cls in (c.split('"')[0] for c in out.split('class="')[1:]):
            self.assertTrue(cls.startswith("language-") and " " not in cls, cls)
        for ui in ("exp-ask", "talk-writer"):
            self.assertNotIn(ui, out)
        self.assertIn("\\(a &lt; b\\) and \\(c &gt; d\\)", server.with_math("\\(a < b\\) and \\(c > d\\)", lambda t: mdsafe.markdown(t, ["fenced_code"])))

    def test_unknown_extension_refused(self):
        with self.assertRaises(ValueError):
            mdsafe.markdown("[a](http://x){@onmouseover=alert(1)}", ["legacy_attrs"])


if __name__ == "__main__":
    unittest.main()
