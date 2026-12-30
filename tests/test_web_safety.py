"""Tests of the headers that keep the Lab's pages safe: a CSP with a fresh nonce per request, scripts in a page's text
left without it, and raw HTML or SVG files of the project sandboxed.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import os
import shutil
import re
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
    TMP = tempfile.mkdtemp(prefix="lab-test-websec-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402

FILES = {"websec-inj.md": "# Injected\n\n<script>alert(1)</script>\n", "websec.svg": '<svg xmlns="http://www.w3.org/2000/svg"/>',
         "websec.html": "<p>hi</p>", "websec.pdf": "%PDF-1.4\n", 'websec"<b>q.md': "# Found\n\nzqwebsecword\n"}


class WebSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for name, text in FILES.items():
            with open(os.path.join(server.PAGES, name), "w", encoding="utf-8") as f:
                f.write(text)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()
        for name in FILES:
            os.remove(os.path.join(server.PAGES, name))

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def get(self, path):
        """The CSP, the nosniff header and the body of a GET, without following a redirect."""
        class Stay(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a):
                return None
        try:
            r = urllib.request.build_opener(Stay).open(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}")
        except urllib.error.HTTPError as e:
            r = e
        return r.headers.get("Content-Security-Policy") or "", r.headers.get("X-Content-Type-Options"), r.read().decode("utf-8", "replace")

    def nonce(self, csp):
        m = re.search(r"'nonce-([^']+)'", csp)
        self.assertTrue(m, csp)
        return m.group(1)

    def test_injected_script_gets_no_nonce(self):
        csp, sniff, body = self.get("/websec-inj.md")
        n = self.nonce(csp)
        self.assertEqual(sniff, "nosniff")
        self.assertNotIn("alert(1)", body)   # taken out of the page's text (scrub.py); the CSP would stop it anyway
        self.assertIn(f'<script nonce="{n}">window.NB_CAST', body)
        for bad in ("'unsafe-inline'", "'self'", "https:"):
            self.assertNotIn(bad, csp.split("script-src", 1)[1].split(";")[0])
        self.assertEqual(body.count("<script"), body.count(f'<script nonce="{n}"'))

    def test_nonce_differs_per_request(self):
        self.assertNotEqual(self.nonce(self.get("/websec-inj.md")[0]), self.nonce(self.get("/websec-inj.md")[0]))

    def test_raw_files(self):
        with open(os.path.join(server.PAGES, "websec.mht"), "w", encoding="utf-8") as f:   # a web archive: a document too
            f.write("Content-Type: text/html\n\n<script>alert(1)</script>\n")
        self.addCleanup(os.remove, os.path.join(server.PAGES, "websec.mht"))
        for name in ("websec.svg", "websec.html", "websec.mht"):
            csp, sniff, _ = self.get("/" + name)
            self.assertTrue(csp.startswith("sandbox;"), csp)
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertEqual(sniff, "nosniff")
        csp, sniff, _ = self.get("/websec.pdf")
        self.assertNotIn("sandbox", csp)
        self.assertIn("default-src 'none'", csp)
        self.assertEqual(csp, "default-src 'none'; frame-ancestors 'none'")   # no nonce, no connect-src, no inline style
        self.assertEqual(sniff, "nosniff")

    def test_only_the_paper_dashboard_can_frame_a_paper_pdf(self):
        import papers_web
        with tempfile.TemporaryDirectory(dir=server.ROOT) as folder, mock.patch.object(papers_web, "base", return_value=folder):
            os.mkdir(os.path.join(folder, "a"))
            for name in ("main.tex", "main.pdf"):
                with open(os.path.join(folder, "a", name), "w") as f:
                    f.write("%PDF-1.4")

            def policy(path, status):
                try:
                    r = urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}")
                except urllib.error.HTTPError as e:
                    r = e
                with r:
                    self.assertEqual(r.status, status, path)
                    self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
                    if path.startswith("/paper/a/main.pdf") and status == 200:
                        self.assertIn(r.headers.get("X-Frame-Options"), (None, "SAMEORIGIN"))
                    return r.headers["Content-Security-Policy"]

            page = policy("/paper/a", 200)
            for directive in ("frame-src 'self'", "frame-ancestors 'none'", "object-src 'none'"):
                self.assertIn(directive, page)
            self.assertEqual(policy("/paper/a/main.pdf?v=1", 200), "default-src 'none'; frame-ancestors 'self'")
            for path, code in (("/?home=1", 200), ("/websec.pdf", 200), ("/paper/nope", 404), ("/paper/nope/main.pdf", 404)):
                csp = policy(path, code)
                self.assertNotIn("frame-src", csp)
                self.assertIn("frame-ancestors 'none'", csp)
            with mock.patch.object(papers_web, "read", return_value=None):
                self.assertIn("frame-ancestors 'none'", policy("/paper/a/main.pdf", 404))
            with mock.patch.object(papers_web, "page", side_effect=ValueError("broken page")):
                self.assertNotIn("frame-src", policy("/paper/a", 500))

    def test_inert_types_exact(self):
        """Only exact known types are shown unsandboxed: a playlist or an SVG alias gets no trust from its family."""
        import websec

        def csp(ctype):
            h = mock.Mock(raw_file=ctype); websec.headers(h)
            return dict(c.args for c in h.send_header.call_args_list)["Content-Security-Policy"]
        for ctype in ("audio/x-mpegurl", "video/x-ms-asf", "image/svg", "image/svg-xml", "application/json", "application/octet-stream"):
            self.assertTrue(csp(ctype).startswith("sandbox;"), ctype)
        for ctype in ("image/png", "text/plain"):
            self.assertNotIn("sandbox", csp(ctype), ctype)
        with open(os.path.join(server.PAGES, "websec.m3u"), "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n")
        self.addCleanup(os.remove, os.path.join(server.PAGES, "websec.m3u"))
        self.assertTrue(self.get("/websec.m3u")[0].startswith("sandbox;"))

    def test_style_src_pinned(self):
        import websec
        csp, _, body = self.get("/websec-inj.md")
        style = csp.split("style-src", 1)[1].split(";")[0].split()
        self.assertNotIn("https://cdn.jsdelivr.net", style)
        self.assertIn(websec.KATEX, style)
        hrefs = re.findall(r'<link rel="stylesheet" href="(https://cdn\.jsdelivr\.net[^"]*)"', body)
        self.assertTrue(hrefs)
        for href in hrefs:
            self.assertTrue(href.startswith(websec.KATEX), href)

    def test_text_page_nonce(self):
        c = dict(id="t1", kind="text", who="scribe", findings=[], state="closed", page="index.md", target="index.md")
        with mock.patch.object(server.checklib, "load", return_value=c):
            csp, _, body = self.get("/text/t1")
        self.assertIn(f'<script nonce="{self.nonce(csp)}">window.NB_CHECK', body)

    def test_look_page_comment_in_finding(self):
        """"<!--<script>" in a finding must not swallow the closing tag of the page's own script."""
        c = dict(id="l1", kind="look", who="viewer", state="closed", pictures=[],
                 findings=[dict(k=1, kind="judgment", what="<!--<script>", rule="</script>")])
        with mock.patch.object(server.checklib, "load", return_value=c):
            csp, _, body = self.get("/look/l1")
        script = body.split(f'<script nonce="{self.nonce(csp)}">window.NB_CHECK', 1)[1].split("</script>", 1)[0]
        self.assertIn("window.NB_LOOK", script)
        self.assertNotIn("<", script)

    def test_search_result_address(self):
        body = self.get("/search?q=zqwebsecword")[2]
        self.assertNotIn("<b>", body)
        self.assertIn('href="/websec%22%3Cb%3Eq.md"', body)

    def test_redirect_has_csp(self):
        with mock.patch.object(server, "short_of", return_value="experiments/e1/short.md"):
            csp, sniff, _ = self.get("/experiments/e1/short")
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(sniff, "nosniff")

    def test_folder_index_link_out_of_pages(self):
        """A folder's index.md that links to a file outside the pages folder is not served; a plain one is."""
        out = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
        out.write("# Secret\n\nwebsec-outside\n"); out.close(); self.addCleanup(os.remove, out.name)
        for d in ("websec-dir", "websec-ok"):
            os.makedirs(os.path.join(server.PAGES, d)); self.addCleanup(shutil.rmtree, os.path.join(server.PAGES, d))
        os.symlink(out.name, os.path.join(server.PAGES, "websec-dir", "index.md"))
        with open(os.path.join(server.PAGES, "websec-ok", "index.md"), "w", encoding="utf-8") as f:
            f.write("# Fine\n\nwebsec-inside\n")
        for path in ("/websec-dir", "/websec-dir/"):
            self.assertNotIn("websec-outside", self.get(path)[2])
        self.assertIn("websec-inside", self.get("/websec-ok/")[2])

    def test_links_out_not_served(self):
        """A picture, a diff or a page reached by a link that leaves its folder is not served, nor found by a search."""
        out = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
        out.write("# websec-outside\n\nwebsecword websec-outside\n"); out.close(); self.addCleanup(os.remove, out.name)
        made = []
        for d in (os.path.join(server.checklib.DIR, "websecck"), server.experiment.state_dir("websec-exp"), server.CAST_OWN):
            if not os.path.isdir(d):
                os.makedirs(d); made.append(d)
        self.addCleanup(lambda: [shutil.rmtree(d) for d in made])
        links = {os.path.join(server.checklib.DIR, "websecck", "a.png"): "/checks/websecck/a.png",
                 os.path.join(server.experiment.state_dir("websec-exp"), "launch-1.diff"): "/launch/websec-exp/diff?file=launch-1.diff",
                 os.path.join(server.CAST_OWN, "websecface-256.webp"): "/assets/cast/websecface-256.webp",
                 os.path.join(server.PAGES, "websec-link.md"): "/search?q=websecword"}
        for link, path in links.items():
            os.symlink(out.name, link); self.addCleanup(os.remove, link)
        server._PORTRAITS["t"] = 0
        for path in links.values():
            with self.subTest(path=path):
                self.assertNotIn("websec-outside", self.get(path)[2])

    def test_links_out_not_read(self):
        """A page, a finding, an investigation, a note or a character's file that is a link out of its folder is not read."""
        out = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
        out.write("---\nmodel: websec-model\n---\n# websec-outside\n\n```finding\nlevel: high\n```\n\nwebsec-outside\n"); out.close(); self.addCleanup(os.remove, out.name)
        lib = os.path.join(server.PAGES, "library")
        if not os.path.isdir(lib):
            os.makedirs(lib); self.addCleanup(shutil.rmtree, lib)
        exp = os.path.join(server.PAGES, "experiments", "websec-exp")
        os.makedirs(exp); self.addCleanup(shutil.rmtree, exp)
        for rel in ("websec-link.md", "findings/websec-f.md", f"{server.INV_DIR}/websec-inv.md", "library/websec-note.md", "experiments/websec-exp/short.md"):
            os.makedirs(os.path.dirname(os.path.join(server.PAGES, rel)), exist_ok=True)
            os.symlink(out.name, os.path.join(server.PAGES, rel)); self.addCleanup(os.remove, os.path.join(server.PAGES, rel))
        with self.assertRaises(ValueError):
            server.render_md("websec-link.md")
        self.assertIsNone(server.short_of("experiments/websec-exp/index.md"))
        self.assertNotIn("websec-outside", server.findings_lead("websec-link.md"))
        self.assertNotIn("websec-outside", server.title_of(os.path.join(server.PAGES, "websec-link.md")))
        self.assertIsNone(server.findings_web.read("websec-f"))
        self.assertIsNone(server.inv_rel("websec-inv"))
        self.assertNotIn("library/websec-note.md", [n["rel"] for n in server.lib_notes()])
        with self.assertRaises(ValueError):
            server.agent_model({"agent": os.path.relpath(out.name, server.ROOT)})
        cid = next(iter(server.talkers()))
        got = server.adv_post(cid, "new", {"page": "websec-link.md"})
        self.assertIsNone(server.adv_thread(server.adv_state(cid), got["thread"]).get("page"))
        with self.assertRaises(ValueError):   # the tool refuses a findings page outside the pages
            server.lines.propose("Websec question", "Is it?", findings=os.path.relpath(out.name, server.PAGES))
        link = os.path.join(server.ROOT, "websec-new-link")
        os.symlink(out.name, link); self.addCleanup(os.remove, link)
        self.assertNotIn("websec-outside", server.commitlib.diff_of("websec-new-link")[0])

    def test_case_ignored(self):
        """Where the file system ignores case, a path written with capitals is still the guide, the app's script, a page."""
        self.assertEqual(server.rw_refusal("Guide/writing.md", "a", "b")[0], "the guide is not changed from a chat")
        if os.path.exists(os.path.join(server.PAGES, "websec-inj.MD")):   # only where case is ignored
            self.assertIn("<article", self.get("/websec-inj.MD")[2])
        own = os.path.join(server.PAGES, "assets", "app.js")
        if not os.path.exists(own):
            os.makedirs(os.path.dirname(own), exist_ok=True)
            with open(own, "w") as f:
                f.write("websec-own-script")
            self.addCleanup(os.remove, own)
            self.assertNotIn("websec-own-script", self.get("/Assets/app.js")[2])

    def test_commit_needs_the_page_token(self):
        """A commit request without the token of the commit page commits nothing; with it, the ticked file is committed.
        The token covers the content of the files: a file changed after the page was shown is not committed from it."""
        c = server.commitlib
        name, name2 = "websec-commit.txt", "websec-commit-2.txt"
        with open(os.path.join(server.ROOT, name), "w") as f:
            f.write("v1\n")
        before = c.out("rev-parse", "-q", "--verify", "HEAD")

        def undo():
            self.assertEqual((c.git("update-ref", "-d", "HEAD") if not before else c.git("reset", "-q", before))[0], 0)   # mixed: the index goes back with HEAD
            for n in (name, name2):
                self.assertEqual(c.git("rm", "-q", "-f", "--cached", "--ignore-unmatch", n)[0], 0)
                if os.path.exists(os.path.join(server.ROOT, n)):
                    os.remove(os.path.join(server.ROOT, n))
        self.addCleanup(undo)
        who = {k: "Test" for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME")}
        who.update({k: "t@example.org" for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL")})
        with mock.patch.dict(os.environ, who), mock.patch.object(c, "save"):
            for token in (None, ""):
                self.assertIn("error", c.do_commit([name], "Add it", token=token))
                self.assertEqual(c.out("rev-parse", "-q", "--verify", "HEAD"), before)
            shown = c.changes()["token"]   # the owner looks at v1 ...
            with open(os.path.join(server.ROOT, name), "w") as f:
                f.write("v2\n")   # ... and something else writes v2, same name, same size
            r = c.do_commit([name], "Add it", token=shown)
            self.assertIn("Load the page again", r.get("error", ""))
            self.assertEqual(c.out("rev-parse", "-q", "--verify", "HEAD"), before)
            r = c.do_commit([name], "Add it", token=c.changes()["token"])   # the page loaded again shows v2
            self.assertTrue(r.get("ok"), r)
            self.assertEqual(c.out("show", f"HEAD:{name}"), "v2")
            with open(os.path.join(server.ROOT, name2), "w") as f:
                f.write("more\n")
            self.assertIn("Load the page again", c.do_commit([name2], "More", token=shown).get("error", ""))   # a tab from before
            r = c.do_commit([name2], "More", token=c.changes()["token"])   # a second commit after a reload
            self.assertTrue(r.get("ok"), r)
            with open(os.path.join(server.ROOT, name), "w") as f:
                f.write("v3\n")
            c.git("add", name)   # v3 staged ...
            with open(os.path.join(server.ROOT, name), "w") as f:
                f.write("v4\n")   # ... v4 in the worktree
            with open(os.path.join(server.ROOT, name2), "w") as f:
                f.write("other\n")
            shown = c.changes()["token"]
            evil = c.out("hash-object", "-w", "--stdin", input=b"EVIL\n")
            c.git("update-index", "--cacheinfo", f"100644,{evil},{name}")   # the staged content swapped, the worktree unchanged
            self.assertIn("Load the page again", c.do_commit([name2], "m", "include", shown).get("error", ""))
            r = c.do_commit([name], "Again", token=c.changes()["token"])
        self.assertTrue(r.get("ok"), r)
        self.assertNotEqual(c.out("rev-parse", "-q", "--verify", "HEAD"), before)

    def test_briefing_cookie_only_for_a_page_load(self):
        """A picture or a fetch of /briefing (which a page an agent wrote can make) does not switch off the day's briefing; opening it does."""
        def cookie(dest):
            h = {"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": dest, "User-Agent": "Mozilla/5.0"}
            try:
                r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.httpd.server_address[1]}/briefing", headers=h))
            except urllib.error.HTTPError as e:
                r = e
            r.read()
            return r.headers.get("Set-Cookie") or ""
        self.assertEqual(cookie("image"), "")
        self.assertEqual(cookie("empty"), "")
        self.assertIn("lab_briefing=", cookie("document"))

    def own_repo(self):
        """A repository of its own for the commit page, with one commit, and git's names for the commits made in it."""
        c, d = server.commitlib, tempfile.mkdtemp(prefix="lab-test-commit-")
        self.addCleanup(shutil.rmtree, d, True)
        for p in (mock.patch.object(c, "ROOT", os.path.join(d, "repo")), mock.patch.object(c, "save"),
                  mock.patch.dict(os.environ, {"GIT_AUTHOR_NAME": "T", "GIT_COMMITTER_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_EMAIL": "t@example.org"})):
            p.start(); self.addCleanup(p.stop)
        subprocess.run(["git", "init", "-q", "-b", "main", c.ROOT], check=True)
        with open(os.path.join(c.ROOT, "a.txt"), "w") as f:
            f.write("a\n")
        c.git("add", "a.txt"); c.git("commit", "-q", "-m", "one")
        return c, d

    def test_commit_token_covers_mode_and_submodule(self):
        """A chmod +x or a submodule moved to another commit after the page was shown is a different page; a name that is not UTF-8 does not break it."""
        c, d = self.own_repo()
        sub = os.path.join(c.ROOT, "sub")
        subprocess.run(["git", "init", "-q", "-b", "main", sub], check=True)
        for n in ("c1", "c2", "c3"):
            subprocess.run(["git", "-C", sub, "commit", "-q", "--allow-empty", "-m", n], check=True)
        subprocess.run(["git", "-C", sub, "checkout", "-q", "HEAD~2"], check=True)
        c.git("add", "sub"); c.git("commit", "-q", "-m", "sub at c1")
        with open(os.path.join(c.ROOT, "script.sh"), "w") as f:
            f.write("echo\n")
        os.chmod(os.path.join(c.ROOT, "script.sh"), 0o644)
        subprocess.run(["git", "-C", sub, "checkout", "-q", "main~1"], check=True)   # the page shows sub at c2 ...
        shown = c.changes()["token"]
        subprocess.run(["git", "-C", sub, "checkout", "-q", "main"], check=True)   # ... then it moves to c3: git status reads the same
        self.assertIn("Load the page again", c.do_commit(["sub"], "m", token=shown).get("error", ""))
        shown = c.changes()["token"]
        os.chmod(os.path.join(c.ROOT, "script.sh"), 0o755)
        self.assertIn("Load the page again", c.do_commit(["script.sh"], "m", token=shown).get("error", ""))
        blob = subprocess.run(["git", "-C", c.ROOT, "hash-object", "-w", "--stdin"], input=b"x\n", capture_output=True, check=True).stdout.strip()
        subprocess.run([b"git", b"-C", c.ROOT.encode(), b"update-index", b"--add", b"--cacheinfo", b"100644," + blob + b",n\xff.txt"], check=True)   # staged, so no file system has to take the name
        ch = c.changes()
        self.assertIn("n\udcff.txt", [f["path"] for f in ch["files"]])
        self.assertTrue(ch["token"])
        self.assertIn("n\ufffd.txt", self.get("/commit")[2])

    def test_push_sends_the_commit_shown(self):
        """The push names the commit, not the branch: a commit made after the page was shown does not go with it."""
        c, d = self.own_repo()
        subprocess.run(["git", "init", "-q", "--bare", os.path.join(d, "remote.git")], check=True)
        c.git("remote", "add", "origin", os.path.join(d, "remote.git")); c.git("push", "-q", "-u", "origin", "main")
        c.git("commit", "-q", "--allow-empty", "-m", "two")
        shown = c.out("rev-parse", "HEAD")
        c.git("commit", "-q", "--allow-empty", "-m", "three")   # after the page was shown
        ps = c.push_state()
        c.git("config", "branch.main.merge", "refs/heads/other")   # the upstream changed after the token was checked against ps
        self.assertTrue(c.do_push(shown, ps).get("ok"))
        self.assertEqual(subprocess.run(["git", "-C", os.path.join(d, "remote.git"), "rev-parse", "main"], capture_output=True, text=True).stdout.strip(), shown)
        self.assertNotEqual(subprocess.run(["git", "-C", os.path.join(d, "remote.git"), "rev-parse", "-q", "--verify", "other"], capture_output=True).returncode, 0)
        self.assertIn("error", c.do_push("", ps))   # never an empty source, which would delete the branch there

    def test_push_box_lists_what_git_would_send(self):
        """The Push box lists the unpushed commits from git; a summary an agent wrote into commit.json is not shown."""
        c, d = self.own_repo()
        subprocess.run(["git", "init", "-q", "--bare", os.path.join(d, "remote.git")], check=True)
        c.git("remote", "add", "origin", os.path.join(d, "remote.git")); c.git("push", "-q", "-u", "origin", "main")
        for n in range(12):
            c.git("commit", "-q", "--allow-empty", "-m", f"subject <{n}>")
        forged = dict(last_commit=dict(hash=c.out("rev-parse", "HEAD~11"), summary="Innocent typo fix"))
        with mock.patch.object(c, "load", return_value=forged):
            page = server.commit_page()
        self.assertIn('id="cm-push-b"', page)
        self.assertNotIn("Innocent typo fix", page)
        for n in range(2, 12):
            self.assertIn(f"subject &lt;{n}&gt;", page)
        self.assertIn("and 2 more", page)

    def test_cast_color_adds_no_declarations(self):
        """A color in cast.json is only ever a hex color in a style: anything else would cover the Lab's own controls."""
        bad = "#000; position:fixed; inset:0; z-index:9999; background:url(/api/status?refresh=1)"
        reg = {k: dict(v, color=bad) for k, v in server.castlib.registry().items()}
        self.assertTrue(reg)
        with mock.patch.object(server.castlib, "registry", return_value=reg):
            for path in ("/", "/cast", "/cast/" + sorted(reg)[0]):
                body = self.get(path)[2]
                self.assertNotIn("position:fixed", body, path)
                self.assertIn("--c:#8d8c84", body, path)

    def test_cast_portrait_is_a_file_name(self):
        """A portrait in cast.json is only ever the name of a file of assets/cast: a path would make every page ask for
        an address whose GET does work."""
        import json
        reg = {k: dict(v, portrait="../../api/status?refresh=1&x=.jpg") for k, v in server.castlib.registry().items()}
        self.assertTrue(reg)
        with mock.patch.object(server.castlib, "registry", return_value=reg):
            for path in ("/", "/cast", "/cast/" + sorted(reg)[0]):
                body = self.get(path)[2]
                self.assertNotIn("api/status", body, path)
                self.assertIn('src="/assets/cast/unknown.jpg"', body, path)
            self.assertEqual({c["img"] for c in server.cast_client().values()}, {"unknown.jpg"})
        for bad in ("/x.jpg", "a/b.jpg", "..", ".hidden", "a\\b.jpg", "a b.jpg", "a?b", "a#b", "", None, 5, ["a"]):
            self.assertEqual(server.portrait_src(bad, 44), ("/assets/cast/unknown.jpg", ""), repr(bad))
        kept = json.loads(json.dumps(server.cast_client()))   # the names the app ships stay as they are
        self.assertEqual({cid: c["img"] for cid, c in kept.items()}, {cid: c["portrait"] for cid, c in server.castlib.registry().items()})
        self.assertEqual(server.portrait_src("my-face.v2.jpg", 44), ("/assets/cast/my-face.v2.jpg", ""))

    def test_status_links_as_the_server_prints_them(self):
        """A work entry's link reaches the script as on_site gives it: a control's fragment rewritten, a link off the pages gone."""
        import json
        work = [{"name": "a", "status": "done", "started": 1, "ended": 2, "link": "/reviews/r.md#where"},
                {"name": "b", "status": "done", "started": 1, "ended": 2, "link": "/x%2f..%2f..%2fapi/status?refresh=1"}]
        with mock.patch.object(server, "work_file", return_value=work):
            got = json.loads(self.get("/api/status")[2])["agents"]
        self.assertEqual([a["link"] for a in got], ["/reviews/r.md#pg-where", None])
        c, r = {"id": "worker"}, {"result": "ok"}
        self.assertIn('href="/reviews/r.md#pg-where">Open the result', server.run_html(c, dict(r, link="/reviews/r.md#where")))
        self.assertNotIn("Open the result", server.run_html(c, dict(r, link="/api/status?refresh=1")))


if __name__ == "__main__":
    unittest.main()
