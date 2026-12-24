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
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

NODE = shutil.which("node")   # found before a test narrows PATH

import mdsafe  # noqa: E402
import server  # noqa: E402

BAD = ('<script>alert(1)</script>\n\nAn image <img src=x onerror="alert(1)"> and [a link](javascript:alert(1)), '
       '[another](&#106;avascript:alert(1)), [a third](<java\tscript:alert(1)>) and ![a picture](data:text/html,x).\n\n')
GOOD = "| a | b |\n|---|---|\n| 1 | 2 |\n\n```\nx < y\n```\n\nA formula \\(a < b\\) and [a page](/experiments/x/index.md).\n"
EVIL = 'x<b>"y'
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
        real = server.read_text
        only_briefing = lambda path, *a, **k: BAD + GOOD if path.endswith("2026-01-02.md") else real(path, *a, **k)
        with mock.patch.object(server.chat, "briefings", return_value=["2026-01-02"]), mock.patch.object(server, "read_text", side_effect=only_briefing):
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

    def test_stop_option_title(self):
        out = server.inv_act_row({"id": "l1", "state": "proposed"}, {"key": "k", "stop": True, "rec": False, "title": EVIL}, {}, "x.md", {})
        self.assertNotIn("<b>", out)
        self.assertIn("Or x&lt;b&gt;&quot;y", out)

    def test_line_proposed_by(self):
        x = {"id": "l1", "state": "proposed", "title": "T", "question": "Q", "created": "2026-01-02", "proposed_by": EVIL, "close_proposal": {"by": EVIL, "reason": "r"}}
        with mock.patch.object(server.lines, "load", return_value={"lines": [x]}), mock.patch.object(server, "exp_index", return_value={}):
            out = server.line_page("l1")
        self.assertNotIn("<b>", out)
        self.assertEqual(out.count("&lt;b&gt;&quot;y"), 3)

    def test_contents_id(self):
        out = server.shell("t", "", "", toc=[(EVIL, "n")])
        self.assertNotIn("<b>", out)
        self.assertIn('href="#x&lt;b&gt;&quot;y"', out)

    def test_herald_link(self):
        reg = server.castlib.registry()
        for link, ok in (("javascript:alert(1)", False), ("//evil.com/a", False), ("/\\evil.com", False), ("/\t/evil.com", False), ("/reviews/a.md", True)):
            out = server.msg_html({"source": "herald", "importance": "now", "headline": "h", "text": "t", "t": 1, "link": link}, {}, reg)
            self.assertEqual("href=" in out, ok, link)

    def test_on_site(self):
        for link, ok in (("/reviews/a.md", True), ("/experiments/x/index.md?y=1#z", True), ("/apis/x", True), ("//evil.com", False), ("/\\evil.com", False),
                         ("/\t/x", False), ("javascript:alert(1)", False), ("/api/status?refresh=1", False), ("/owner/abc", False), ("/a/../api/x", False),
                         ("/%61pi/x", False), ("/a/%2e%2e/owner/x", False), ("/a\\..\\api\\x", False), ("/API/x", False), (None, False), (5, False),
                         ("/%5Cevil.com", False), ("/%2561pi/x", False), ("/a//evil.com", False), ("http://x/a.md", False), ("#a", False)):   # the rule of a page's links (scrub._url), and a path only
            self.assertEqual(bool(server.on_site(link)), ok, link)
        # what is printed is the address as the rule writes it: an id of the Lab's own, or #owner=, gets the pg- of a page's ids
        for link, want in (("/#owner=x", "/#pg-owner=x"), ("/x.md#exp-approve", "/x.md#pg-exp-approve"), ("/#%6Fwner=x", "/#pg-owner=x"),
                           ("/x.md#exp%2Dapprove", "/x.md#pg-exp-approve"), ("/page.md#section", "/page.md#section"), ("/reviews/a.md", "/reviews/a.md")):
            self.assertEqual(server.on_site(link), want, link)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_on_site_in_script(self):
        """app.js's onSite follows a report link where the server prints it as written, and nowhere else: a plain anchor
        on a page the Lab makes itself stays, a control's name does not, on any page."""
        import json
        import re
        with open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8") as f:
            fn = re.search(r"const onSite = .*?\n(?=function say)", f.read(), re.S).group(0)
        lab = re.search(r"window\.NB_LAB = (\{.*?\});</script>", server.shell("t", "", "")).group(1)
        keep = ("/cast/proof#history", "/finding/x#background", "/line/abc#advisors", "/open-items.md#oi-3", "/notation/change/abc123#listed",
                "/finding/abc#round-2", "/launch/e1#run-3", "/line/x#lane-2", "/#notes", "/page.md#section", "/page.md#pg-history", "/reviews/a.md",
                "/x%2f..%2f..%2fcommit#who")
        drop = ("/cast/writer#archmage", "/#owner=x", "/#%6Fwner=x", "/finding/x#tab-x", "/line/x#adv:1", "/cast/writer#run-record", "/launch/e1#exp-approve",
                "/x.md#exp%2Dapprove", "/page.md#history", "/page.md#round-2", "/finding/../page.md#history", "/finding/x#a b", "/finding/x#pg-a%20b",
                "/finding/x#%2525252525252561rchmage", "/api/x", "/a/../owner/x#history", "//evil.com#history",
                "/owner/x%2f..%2f..%2fy", "/api/status%2f..%2f..%2fx", "/a//b", "/\u0085x", "/%C2%85x")   # U+0085 is a space to Python's \s and not to JavaScript's
        def ask(lab, links=keep + drop):
            code = f"const LAB = {lab};\n{fn}\nconsole.log(JSON.stringify({json.dumps(list(links))}.map(onSite)));"
            return json.loads(subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout)
        got = ask(lab)
        for link, ok in zip(keep + drop, got):
            self.assertEqual(ok, link in keep, link)
            self.assertEqual(ok, server.on_site(link) == link, link)   # the server's rule: printed as written, or rewritten or refused
        bare = ask('{"machines": []}')   # a page without the lists: no fragment but a page's own pg- one
        self.assertEqual([l for l, ok in zip(keep + drop, bare) if ok], ["/page.md#pg-history", "/reviews/a.md"])
        # a sweep: never followed where the server would print the link otherwise or not at all
        import itertools
        parts = ("..", "%2e%2e", "%2f", "%252f", "/", "//", "\\", "api", "owner", "commit", "cast", "a.md", "\x01", "\u0085", "%C2%85")
        links = ["/" + "".join(x) + f for x in itertools.product(parts, repeat=3) for f in ("", "#who", "#pg-x")]
        for link, ok in zip(links, ask(lab, links)):
            if ok:
                self.assertEqual(server.on_site(link), link, link)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_outside_link_new_tab(self):
        """A link to another origin gets a tab of its own at click time; the Lab's own links, mailto: and #fragments do not."""
        import json
        import re
        with open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8") as f:
            js = f.read()
        fn = re.search(r"const outside = .*?\n", js).group(0)
        code = ('const location = {href: "http://127.0.0.1:8765/page.md", origin: "http://127.0.0.1:8765"};\n' + fn +
                'console.log(JSON.stringify(%s.map(outside)));' % json.dumps(["https://example.org", "http://other", "http://127.0.0.1:9999", "/finding/x",
                                                                           "page.md#a", "http://127.0.0.1:8765/x", "mailto:a@b.c", "#frag", "javascript:alert(1)"]))
        got = json.loads(subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(got, [True, True, True, False, False, False, False, False, False])
        # the real handler, on stub links: the outside one is changed, the Lab's own is not
        handler = re.search(r'document\.addEventListener\("click", e => \{ const a = .*?\n', js).group(0)
        code = ('const location = {href: "http://127.0.0.1:8765/page.md", origin: "http://127.0.0.1:8765"};\n' + fn +
                'let click; const document = {addEventListener: (t, f, cap) => { if (t === "click" && cap === true) click = f; }};\n' + handler +
                'const links = ["https://example.org", "/finding/x"].map(h => ({getAttribute: () => h}));\n'
                'links.forEach(a => click({target: {closest: s => s === "a[href]" ? a : null}}));\n'
                'console.log(JSON.stringify(links.map(a => [a.target, a.rel])));')
        got = json.loads(subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(got, [["_blank", "noopener noreferrer"], [None, None]])

    def test_links_off_site(self):
        out = server.md_inline("[a](/\\evil) [b](/api/status?refresh=1) [c](/ok.md)")
        self.assertEqual(out.count("href="), 1)
        self.assertIn('href="/ok.md"', out)
        self.assertNotIn('href="/\\', server.inv_md("[a](\\\\evil.com)", "x.md"))
        with mock.patch.object(server, "read_text", return_value="[a](\\\\evil.com)"):
            self.assertNotIn('href="/\\', server.findings_lead("x.md"))
        w = {"name": "n", "status": "waiting", "started": 1, "page": "/evil.example/b"}
        h = {"key": "k", "needs_you": True, "link": "/\\evil.example", "t": 1}
        with mock.patch.object(server, "work_file", return_value=[w]), mock.patch.object(server, "herald_today", return_value=[h]):
            got = server.needs_view()
        self.assertTrue(got)
        self.assertFalse([x for x in got if x["open"].startswith("page:")], got)
        with mock.patch.object(server, "herald_today", return_value=[dict(h, source="herald")]):
            self.assertIsNone(server.herald_view()[0]["link"])
        import propose
        with mock.patch.object(propose, "load", return_value=[{"question": "q", "bar": "b", "minutes": 1, "script": "s", "page": "/tmp"}]):
            self.assertNotIn('href="//tmp"', server.proposals_page())
        c = {"who": "viewer", "id": "c1", "page": "/evil.example/x"}
        self.assertNotIn("href=\"//", server.check_head(c, "t"))
        c = {"kind": "look", "id": "c1", "who": "viewer", "page": "/evil.example/x", "findings": []}
        with mock.patch.object(server.checklib, "load", return_value=c):
            self.assertNotIn("href=\"//", server.look_page("c1"))

    def test_line_proposed_by_not_text(self):
        x = {"id": "l1", "state": "proposed", "title": "T", "question": "Q", "created": "2026-01-02", "proposed_by": 5, "close_proposal": {"by": ["a"], "reason": "r"}}
        with mock.patch.object(server.lines, "load", return_value={"lines": [x]}), mock.patch.object(server, "exp_index", return_value={}):
            out = server.line_page("l1")
        self.assertIn("by 5", out)
        with mock.patch.object(server.lines, "load", return_value={"lines": [dict(x, findings="/evil.example/x")]}), mock.patch.object(server, "exp_index", return_value={}):
            self.assertNotIn("href=\"//", server.line_page("l1"))

    def test_job_times(self):
        job = {"id": "j1", "name": "n", "status": "running", "started": EVIL, "queued": 3}
        with mock.patch.object(server.joblib, "jobs", return_value=[job]), mock.patch.object(server.joblib, "LIVE", ("running",)):
            got = server.jobs_view()[0]
        self.assertEqual((got["started"], got["queued"]), (None, 3.0))

    def test_check_pages(self):
        look = {"kind": "look", "id": "c1", "who": "viewer", "findings": [{"k": EVIL, "of": EVIL, "kind": "right", "what": "w"}]}
        text = {"kind": "text", "id": "c2", "who": "editor", "apply": True, "target": "t.md",
                "findings": [{"k": EVIL, "kind": "mechanical", "round": 1, "rule": "r", "old": "o", "new": "n"}],
                "applied": [{"kind": "mechanical", "ref": EVIL, "k": EVIL}, {"kind": "rewrite", "ref": EVIL, "k": EVIL}],
                "passages": [{"k": EVIL, "rule": "r", "aim": "a", "where": "w", "passed": True}]}
        for c, page in ((look, server.look_page), (text, server.text_page)):
            with mock.patch.object(server.checklib, "load", return_value=c):
                out = page(c["id"])
            self.assertNotIn("<b>\"y", out)
            self.assertIn("x&lt;b&gt;&quot;y", out)

    def test_report_links_printed_rewritten(self):
        reg = server.castlib.registry()
        bad = ("/#owner=x", "/x.md#exp-approve", "/#%6Fwner=x", "/x.md#exp%2Dapprove")
        for link in bad + ("/page.md#section",):
            want = server.on_site(link)
            out = server.msg_html({"source": "herald", "importance": "now", "headline": "h", "text": "t", "t": 1, "link": link}, {}, reg)
            self.assertIn(f'href="{want}"', out, link)
            h = {"key": "k", "needs_you": True, "link": link, "t": 1, "source": "herald"}
            w = {"name": "n", "status": "waiting", "started": 1, "link": link}
            with mock.patch.object(server, "work_file", return_value=[w]), mock.patch.object(server, "herald_today", return_value=[h]):
                got = server.needs_view()
                self.assertEqual(server.herald_view()[0]["link"], want, link)
            mine = [x for x in got if x["key"] in ("h|k",) or x["title"] == "n"]
            self.assertEqual(len(mine), 2, got)
            for x in mine:
                self.assertEqual((x["link"], x["open"]), (want, "page:" + want), link)
        for link in bad:
            self.assertNotIn("owner=x", server.on_site(link).replace("pg-owner=x", ""))
            self.assertNotIn("#exp-approve", server.on_site(link))
        # a page named in a state file is a file name: its # and ? stay part of it
        self.assertIn('href="/%23owner%3Dx"', server.check_head({"who": "viewer", "id": "c1", "page": "#owner=x"}, "t"))
        self.assertNotIn("href=", server.check_head({"who": "viewer", "id": "c1", "page": "api/status?refresh=1"}, "t").split("</a>", 1)[1])

    def test_agent_addresses(self):
        # (1) a row of the experiments table on the home page
        rows = "| 2026-01-02 | [Run](../api/status?refresh=1) | ok |\n| 2026-01-03 | [Own](../#owner=deadbeef) | ok |\n| 2026-01-04 | [Fine](x/index.md) | ok |\n"
        real = server.read_text
        with mock.patch.object(server, "read_text", side_effect=lambda p: rows if p.endswith(os.path.join("experiments", "index.md")) else real(p)):
            out = server.dashboard()
        self.assertNotIn("api/status", out)
        self.assertNotIn("#owner=deadbeef", out)
        self.assertIn('href="/experiments/x/index.md"', out)
        # (2) the paper's address in a note of the Library
        for cit, want in (("Read at http://127.0.0.1:8000/api/status?refresh=1", None), ("Read at http://127.0.0.1:8000/#owner=x", "http://127.0.0.1:8000/#pg-owner=x"),
                          ("Read at https://arxiv.org/abs/1", "https://arxiv.org/abs/1")):
            with mock.patch.object(server, "read_text", return_value=f"# A 2020: T\n\n## Citation\n\nA, \"T\". {cit}\n"):
                self.assertEqual(server.lib_note("library/a.md")["link"], want, cit)
        # (3) the page of a Writer's rewording
        for page in ("api/status?refresh=1", "#owner=x"):
            p = server.rewrites(f"```rewrite\npage: {page}\n--- old\na\n--- new\nb\n```")[0]
            self.assertTrue(p["inside"], p)
            out = server.rewrite_html(p, 0, 0, {"status": "dismissed"})
            self.assertNotIn('href="/api', out)
            self.assertNotIn('href="/#owner', out)
        # (4) a figure whose file is named with a ? in a folder api/
        d = os.path.join(server.PAGES, "api")
        os.makedirs(d, exist_ok=True); self.addCleanup(shutil.rmtree, d, True)
        open(os.path.join(d, "status?refresh=1"), "w").close()
        import findings_web
        self.assertNotIn("src=", findings_web.figure_html(("api/status?refresh=1", "cap")))
        os.makedirs(os.path.join(server.PAGES, "figs"), exist_ok=True); self.addCleanup(shutil.rmtree, os.path.join(server.PAGES, "figs"), True)
        open(os.path.join(server.PAGES, "figs", "a?b.png"), "w").close()
        self.assertIn('src="/figs/a%3Fb.png"', findings_web.figure_html(("figs/a?b.png", "")))
        # (5) a picture of a look check: a plain name of the check's folder, or nothing
        c = {"kind": "look", "id": "c1", "who": "viewer", "findings": [{"k": 1, "kind": "right", "what": "w", "picture": "../../api/status?refresh=1"}],
             "pictures": [{"name": "../../api/x.png"}, {"name": "a#b.png"}, {"name": "ok.png"}]}
        with mock.patch.object(server.checklib, "load", return_value=c):
            out = server.look_page("c1")
        self.assertNotRegex(out, r"/checks/c1/[^\"]*(api|a#b|a%23b)")   # named in the text, never as a picture to load
        self.assertIn("/checks/c1/ok.png", out)
        # (6) the notation pages: a file of the pages, and the change set that replaced this one
        import notation_web
        rec = {"pages": [{"rel": "api/status?refresh=1", "n": 1, "reps": []}], "listed": [{"rel": "#owner=x", "line": 1, "text": "t", "why": "w"}]}
        self.assertNotIn('href="/api/', notation_web.pages_html(rec))
        self.assertIn('href="/%23owner%3Dx"', notation_web.listed_html(rec))
        out = notation_web.decide_html({"id": "n1", "state": "withdrawn", "decided": {"why": "replaced by ../../api/status?refresh=1", "t": 1}}, "")
        self.assertIn('Replaced by <a href="#">', out)

    def test_unclosed_marks_are_quick(self):
        import time
        t = time.time()
        server.md_inline("**a " * 20000)
        server.with_math("\\(a " * 20000, lambda s: s)
        server.with_math("\\[a " * 20000, lambda s: s)
        self.assertLess(time.time() - t, 5)
        self.assertEqual(server.md_inline("**a** and **b c**"), "<b>a</b> and <b>b c</b>")


if __name__ == "__main__":
    unittest.main()
