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
        self.assertIn("<script>alert(1)</script>", body)
        self.assertIn(f'<script nonce="{n}">window.NB_CAST', body)
        for bad in ("'unsafe-inline'", "'self'", "https:"):
            self.assertNotIn(bad, csp.split("script-src", 1)[1].split(";")[0])
        self.assertEqual(body.count("<script"), body.count(f'<script nonce="{n}"') + 1)   # all but the page's own text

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


if __name__ == "__main__":
    unittest.main()
