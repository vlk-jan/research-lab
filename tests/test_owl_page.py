"""Tests of what the owl is told about the page that is open: a Markdown page is named as before; a page the Lab makes
itself (an investigation, the briefing, ...) is given as its address and its text; any other address gives a sentence
that she has no page, and nothing is built for it.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-owlpage-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

NODE = shutil.which("node")   # before a test narrows PATH

import owner  # noqa: E402
import server  # noqa: E402
import owl_page  # noqa: E402


class OwlPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        owner.SESSIONS.append("owl-test"); self.addCleanup(owner.SESSIONS.remove, "owl-test")
        self.stubs = []   # her family and her call, stood in for
        for obj, name, value in ((server.castlib, "family_now", ("claude", {})), (server, "ask_owl_claude", ("The answer.", None))):
            p = mock.patch.object(obj, name, return_value=value); m = p.start(); self.addCleanup(p.stop); self.stubs.append(p)
        self.claude = m

    def ask(self, page):
        """The prompt the owl got for a question asked on this page, as the browser sends it."""
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/ask", data=json.dumps(dict(page=page, question="Summarise this page.", history=[])).encode(),
                                     headers={"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin", "X-Lab-Owner": "owl-test"})
        try:
            r = urllib.request.urlopen(req)
        except urllib.error.HTTPError as e:
            r = e
        d = json.loads(r.read())
        self.assertEqual(d.get("text"), "The answer.", d)
        return self.claude.call_args[0][0]

    def test_line_page_is_given(self):
        x = server.lines.propose("Owls on generated pages", "Does the owl see the text of an investigation page?")
        self.addCleanup(server.lines.change, lambda d: d["lines"].remove(next(y for y in d["lines"] if y["id"] == x["id"])))
        got = self.ask(f"/line/{x['id']}")
        self.assertIn(f"/line/{x['id']}", got)
        self.assertIn("Owls on generated pages", got); self.assertIn("Does the owl see the text of an investigation page?", got)
        self.assertNotIn("README", got); self.assertNotIn(owl_page.NO_PAGE, got)
        self.assertNotIn("Own tab", got)   # the page's own content, not the frame

    def test_markdown_page_as_before(self):
        got = self.ask("index.md")
        self.assertEqual(got, "\n\n".join([server.with_lessons("owl", server.brief("owl")), f"The scientist is reading this page of the Lab: {server.LABREL}/pages/index.md\nRead it first.",
                                           "Their question now:\nSummarise this page."]))

    def test_folder_is_its_index(self):
        os.makedirs(os.path.join(server.PAGES, "owl-folder"), exist_ok=True); self.addCleanup(shutil.rmtree, os.path.join(server.PAGES, "owl-folder"), True)
        with open(os.path.join(server.PAGES, "owl-folder", "index.md"), "w") as f:
            f.write("# A folder\n")
        self.assertIn(f"{server.LABREL}/pages/owl-folder/index.md\nRead it first.", self.ask("/owl-folder/"))

    def test_folder_named_with_a_space_or_an_accent_is_its_index(self):   # app.js sends the address decoded, as the folder is named
        for name in ("owl folder", "owlm\u011bsto"):
            self.put(os.path.join(server.PAGES, name, "index.md"), "# A folder\n")
            self.assertIn(f"{server.LABREL}/pages/{name}/index.md\nRead it first.", self.ask(f"/{name}/"))

    def test_the_browser_sends_the_address_decoded(self):
        node = NODE
        if not node:
            self.skipTest("node is not installed: what app.js sends was not run")
        with open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8") as f:
            js = f.read()
        part = lambda a, b: js[js.index(a):js.index(b)]  # noqa: E731
        code = ("const run = async (pathname, md) => { let sent = null; const window = md === undefined ? {} : {NB_MD: md}, location = {pathname}, box = {value: 'why?'}, $ = () => box;\n"
                "let OWL = [], OWL_PICK = null, OWL_DRAFT = '', OWL_QUOTE = '', OWL_BUSY = false, OWL_GEN = 0, OWL_IMAGE = null, OWL_REV = 0; const owlQuote = () => {}, owlLog = () => {}, owlKeep = () => {}, answered = () => true, draftSet = (k, t) => t, draftGet = () => '', draftDrop = () => '';\n"
                "const fetch = async (url, o) => { sent = JSON.parse(o.body).page; return {ok: true, json: async () => ({text: 't', html: 't'})}; };\n"
                + part("const owlPage = ", "function owlLog(") + part("async function owlAsk()", "function owlBuild()") + "\nawait owlAsk(); return sent; };\n"
                "(async () => { const out = []; for (const [p, md] of [['/owl%20folder/'], ['/owlm%C4%9Bsto/'], ['/findings/'], ['/experiments/e%201/index.md'], ['/'], ['/paper/p', 'papers/p.md']]) "
                "out.push(await run(p, md)); console.log(JSON.stringify(out)); })();")
        got = json.loads(subprocess.run([node, "-e", code], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(got, ["/owl folder/", "/owlm\u011bsto/", "/findings/", "/experiments/e 1/index.md", "/", "/paper/p"])   # the address it is on, also where the page names its Markdown

    def test_home_is_the_index(self):   # app.js sends "/" there, as it sends every address
        self.assertEqual(self.ask("/"), self.ask("index.md"))

    def test_findings_before_the_first_finding_is_its_index(self):   # the GET shows pages/findings/index.md then, and so the owl reads it
        self.assertIsNone(server.findings_web.list_page())
        self.assertTrue(os.path.isfile(os.path.join(server.PAGES, "findings", "index.md")))
        for page in ("/findings/", "/findings"):
            got = self.ask(page)
            self.assertIn(f"{server.LABREL}/pages/findings/index.md\nRead it first.", got, page); self.assertNotIn(owl_page.NO_PAGE, got, page)

    def test_made_page_before_its_markdown(self):   # where the page shown is made from a Markdown file, she is given what is shown
        self.made_pages()
        self.put(os.path.join(server.PAGES, "papers", "owlp.md"), "# Owl paper\n")
        self.put(os.path.join(server.ROOT, "papers", "owlp", "main.log"), "OWL_DIAGNOSTIC in the log\n")
        for page, words in (("/paper/owlp", "OWL_DIAGNOSTIC"), ("/findings/index.md", "The finding words hold."), ("/open-items.md", "The item words.")):
            with self.subTest(page=page):
                got = self.ask(page)
                self.assertIn("<<<", got); self.assertIn(words, got); self.assertNotIn("Read it first.", got)

    def test_page_not_found_is_no_page(self):   # a builder that answers anything but 200 gives no page, not the text of its 404 page
        for page in ("/briefing/1999-01-01", "/finding/no-such-finding"):
            with self.subTest(page=page):
                got = self.ask(page)
                self.assertIn(owl_page.NO_PAGE, got); self.assertNotIn("<<<", got)

    def test_other_addresses_give_no_page(self):
        built = {}
        for name in ("line_page", "line_list_page", "commit_page", "launch_page", "settings_page", "dashboard", "briefing_page", "open_items_page"):
            p = mock.patch.object(server, name, return_value=None); built[name] = p.start(); self.addCleanup(p.stop)
        for page in ("/api/status", "/api/archmage", "/line/../../etc/passwd", "../README.md", "http://example.com/line/x", "//example.com/line/x", "/line/x?y=1",
                     "/commit", "/launch/x", "/settings", "/owner/abc", "/nothing", ""):
            got = self.ask(page)
            self.assertIn(owl_page.NO_PAGE, got, page); self.assertNotIn("<<<", got, page)
        self.assertEqual([n for n, m in built.items() if m.called], [])

    def put(self, path, text):
        """A file of the test, taken away afterwards with the folders made for it; one that was there comes back."""
        d = os.path.dirname(path)
        while not os.path.isdir(d):
            self.addCleanup(shutil.rmtree, d, True); d = os.path.dirname(d)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path):
            old = open(path, "rb").read(); self.addCleanup(lambda: open(path, "wb").write(old))
        else:
            self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def made_pages(self):
        """Something to show on every page of owl_page.PAGES; the addresses, each with words its text must hold."""
        chat, day = server.chat, server.chat.today()
        x = server.lines.propose("Owls on generated pages", "Does the owl see the text of an investigation page?")
        self.addCleanup(server.lines.change, lambda d: d["lines"].remove(next(y for y in d["lines"] if y["id"] == x["id"])))
        self.put(os.path.join(chat.BRIEF_DIR, day + ".md"), "# Today\n\nThe briefing words.\n")
        self.put(chat.PAGE, "# Open items\n\n```item\nid: owl-1\nwhat: The item words.\nwhere: index.md\nraised: 2026-01-01\nnext: look\nwho: owner\nstate: open\n```\n")
        self.put(os.path.join(server.PAGES, "findings", "owl-finding.md"), "# The finding words hold.\n\n```finding\nshort: Owl finding\nlevel: tentative\nwhy: One run.\nkind: positive\npaper: claim\n```\n\n## Where it holds\n\nHere.\n")
        self.put(os.path.join(server.ROOT, "papers", "owlp", "main.tex"), "The paper words.\n")
        self.put(os.path.join(server.PAGES, server.INV_DIR, x["id"] + ".md"), "# Owls on generated pages\n\n## Main question\n\nDoes the owl see the text of an investigation page?\n")
        return {"/line/": "Owls on generated pages", f"/line/{x['id']}": "Does the owl see", "/briefing": "The briefing words.", f"/briefing/{day}": "The briefing words.",
                "/open-items": "The item words.", "/findings/": "The finding words hold.", "/finding/owl-finding": "The finding words hold.", "/paper/owlp": "owlp"}

    def test_a_question_changes_no_file(self):   # the builders only read: nothing under the Lab folder or the papers is written, made or removed by a question
        import hashlib

        def tree():
            out = {}
            for top in (server.project.LAB, os.path.join(server.ROOT, "papers")):
                for d, dirs, names in os.walk(top):
                    out[d] = None
                    for n in names:
                        with open(os.path.join(d, n), "rb") as f:
                            out[os.path.join(d, n)] = hashlib.sha256(f.read()).hexdigest()
            return out
        pages = self.made_pages()
        self.assertEqual(len(pages), len(owl_page.PAGES) + 1)   # every page of the list (the briefing twice): a page added to it is added here
        tokens = dict(server.APPROVE_TOKENS)
        due = {"owl-flag-1": dict(id="owl-flag-1", due=True, runs_since_decision=3, lost_since_decision=30, fix=10)}   # a flag that has just come due: the list "needs you" notes when it first showed it
        p = mock.patch.object(server, "flag_hist", return_value=due); p.start(); self.addCleanup(p.stop)
        self.addCleanup(lambda: os.path.exists(server.FLAG_RAISED) and os.remove(server.FLAG_RAISED))
        self.assertFalse(os.path.exists(server.FLAG_RAISED))
        stale = dict(name="Request: owl-exp", who="worker", status="waiting", started=1.0)   # an item that waits for a launch no longer asked for: the list closes it when it is read
        for obj, name, value in ((server, "work_file", [stale]), (server.experiment, "item_close", None)):
            p = mock.patch.object(obj, name, return_value=value); closed = p.start(); self.addCleanup(p.stop)
        for page, words in pages.items():
            with self.subTest(page=page):
                before = tree()
                got = self.ask(page)
                self.assertIn("<<<", got); self.assertIn(words, got)
                after = tree()
                self.assertEqual(sorted(p for p in set(before) | set(after) if before.get(p, 0) != after.get(p, 0)), [])
        self.assertEqual(dict(server.APPROVE_TOKENS), tokens)   # and no button of the owner is given a token
        self.assertFalse(closed.called)
        self.assertEqual([i["key"] for i in server.needs_view() if i["key"].startswith("fl|")], ["fl|owl-flag-1|3"])   # the list itself, asked by the owner's page, still notes it
        self.assertIn("fl|owl-flag-1|3", json.load(open(server.FLAG_RAISED, encoding="utf-8")))
        closed.assert_called_once_with("Request: owl-exp", "no longer waits for approval")

    def test_the_text_of_a_made_page_goes_only_where_her_other_text_may(self):
        """The text of a made page is part of her prompt, so it is held by every rule of a call of hers: nothing is
        started for a project with private images, nothing on Codex for a private project, and private_words
        says nothing of providers; where Codex is her family and nothing forbids it, the cut text is what Codex is given."""
        pages = self.made_pages()
        addr = next(a for a in pages if a.startswith("/line/") and a != "/line/")
        about = owl_page.about(addr)
        self.assertIn("Does the owl see", about)
        for p in self.stubs:   # her real family and her real calls, with nothing that could start
            p.stop()
        runs = []
        P, C = server.project, server.castlib
        reg = C.registry()
        fake = lambda cmd, *a, **k: runs.append((cmd, k.get("env") or {})) or mock.Mock(stdout="", stderr="", returncode=1)  # noqa: E731
        base = [mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin", "METACENTRUM_API_KEY": "owl-test-key"}), mock.patch.object(server.subprocess, "run", fake), mock.patch.object(C.subprocess, "run", fake),
                mock.patch.object(C.subprocess, "Popen", side_effect=lambda cmd, *a, **k: runs.append((cmd, k.get("env") or {})) or (_ for _ in ()).throw(FileNotFoundError())),
                mock.patch.object(C, "log_put", lambda *a, **k: None), mock.patch.object(C, "codex_problem", return_value=None),
                mock.patch.object(C, "claude_problem", return_value="The claude command line is not installed on this computer.")]   # the shared Lab's log of runs stays as it is

        def ask(cfg, **owl):
            runs.clear()
            with contextlib.ExitStack() as es:
                for p in base + [mock.patch.object(P, "config", return_value=dict(P.config(), **cfg)), mock.patch.object(C, "registry", return_value=dict(reg, owl=dict(reg["owl"], **owl)))]:
                    es.enter_context(p)
                return server.ask_owl("", "", "Summarise this page.", [], about)
        started = lambda: [c[0] for c, _ in runs if c and c[0] in ("codex", "claude")]  # noqa: E731
        for family in ("chatgpt", "metacentrum", "claude"):
            text, err = ask(dict(private_images=True), family=family)
            self.assertIsNone(text, family); self.assertIn(P.IMAGES, err, family)
            self.assertEqual(started(), [], family)
        for family in ("chatgpt", "metacentrum"):
            text, err = ask(dict(private=True), family=family, fallback=None)   # Claude takes the place of a forbidden family, and the reason is his
            self.assertIsNone(text, family); self.assertIn("Claude gave no answer", err, family)
            self.assertEqual(started(), ["claude"], family)
            ask(dict(private_words=["Owls"]), family=family, fallback=None)
            self.assertEqual(started(), ["codex"], family)
        text, err = ask(dict(private=True), family="claude", fallback="chatgpt")   # claude is not installed here: she does not fall back to Codex
        self.assertIsNone(text)
        self.assertNotIn("codex", started())
        for more in ({}, dict(private_words=["Owls"])):   # where the project is not private she does
            ask(more, family="claude", fallback="chatgpt")
            self.assertIn("codex", started())
        for family in ("chatgpt", "metacentrum"):
            ask({}, family=family)
            (cmd, env), = [r for r in runs if r[0][0] == "codex"]
            self.assertIn("<<<\n", cmd[-1]); self.assertIn("Does the owl see", cmd[-1])
            self.assertEqual("METACENTRUM_API_KEY" in env, family == "metacentrum")   # the key goes to MetaCentrum only
        with mock.patch.object(server, "line_page", return_value=server.shell("Long", "/line/long", "<article><p>" + "word " * 20000 + "LAST</p></article>")):
            about = owl_page.about("/line/long")
        ask({}, family="chatgpt")
        self.assertLess(len(runs[-1][0][-1]), owl_page.CAP + 3000); self.assertNotIn("LAST", runs[-1][0][-1])

    def test_long_page_is_cut(self):
        long = "<h1>Long</h1>" + "<p>" + "word " * 20000 + "LAST</p>"
        with mock.patch.object(server, "line_page", return_value=server.shell("Long", "/line/long", f'<article class="prose">{long}</article>')):
            got = self.ask("/line/long")
        self.assertIn("Long", got); self.assertNotIn("LAST", got)
        self.assertLess(len(got), owl_page.CAP + 3000)


if __name__ == "__main__":
    unittest.main()
