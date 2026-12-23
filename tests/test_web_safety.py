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

import server  # noqa: E402

FILES = {"websec-inj.md": "# Injected\n\n<script>alert(1)</script>\n", "websec.svg": '<svg xmlns="http://www.w3.org/2000/svg"/>',
         "websec.html": "<p>hi</p>", "websec.pdf": "%PDF-1.4\n"}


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


if __name__ == "__main__":
    unittest.main()
