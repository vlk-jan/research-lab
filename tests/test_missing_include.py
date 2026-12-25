"""A page that includes a file that is not there, or one outside the pages folder, still shows, with a sentence in its place.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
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
    TMP = tempfile.mkdtemp(prefix="lab-test-miss-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402

OUTSIDE = os.path.join(os.path.dirname(server.PAGES), "missinc-outside.txt")
FILES = {"missinc.md": '# Missing\n\nzqbefore\n\n--8<-- "fig/<b>gone.svg"\n\n--8<-- "a\0b"\n\nzqafter\n',
         "missinc-out.md": '# Out\n\nzqbefore\n\n--8<-- "../missinc-outside.txt"\n\n--8<-- "fig/out.md"\n\nzqafter\n',
         "missinc-dir.md": '# Dir\n\nzqbefore\n\n--8<-- "fig"\n\nzqafter\n',
         "missinc-target.md": "zqsecret\n",
         "missinc-link.md": '# Link\n\n--8<-- "fig/link.md"\n\nzqafter\n',
         "missinc-fifo.md": '# Fifo\n\n--8<-- "fig/hang.md"\n\nzqafter\n',
         "missinc-bin.md": '# Bin\n\n--8<-- "fig/bin.md"\n\nzqafter\n',
         "missinc-many.md": "# Many\n\n" + '--8<-- "missinc-target.md"\n\n' * 60 + "zqafter\n",
         "missinc-nest.md": '# Nest\n\n--8<-- "missinc-link.md"\n'}


class MissingInclude(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.made = not os.path.isdir(os.path.join(server.PAGES, "fig"))
        os.makedirs(os.path.join(server.PAGES, "fig"), exist_ok=True)
        for name, text in FILES.items():
            with open(os.path.join(server.PAGES, name), "w", encoding="utf-8") as f:
                f.write(text)
        os.symlink(os.path.join(server.PAGES, "missinc-target.md"), os.path.join(server.PAGES, "fig", "link.md"))
        with open(OUTSIDE, "w", encoding="utf-8") as f:
            f.write("zqoutside\n")
        os.symlink(OUTSIDE, os.path.join(server.PAGES, "fig", "out.md"))
        with open(os.path.join(server.PAGES, "fig", "bin.md"), "wb") as f:
            f.write(b"\xff\xfe\x00zq")
        if hasattr(os, "mkfifo"):
            os.mkfifo(os.path.join(server.PAGES, "fig", "hang.md"))
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()
        for name in FILES:
            os.remove(os.path.join(server.PAGES, name))
        os.remove(OUTSIDE)
        for name in ("link.md", "out.md", "bin.md", "hang.md"):
            if os.path.lexists(os.path.join(server.PAGES, "fig", name)):
                os.remove(os.path.join(server.PAGES, "fig", name))
        if cls.made:
            os.rmdir(os.path.join(server.PAGES, "fig"))

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def get(self, path):
        try:
            r = urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}", timeout=5)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, r.read().decode("utf-8", "replace")

    def test_missing_file_is_a_sentence(self):
        code, body = self.get("/missinc.md")
        self.assertEqual(code, 200)
        self.assertIn("zqbefore", body); self.assertIn("zqafter", body)
        self.assertIn("fig/&lt;b&gt;gone.svg", body)
        self.assertNotIn("<b>gone", body)
        self.assertEqual(body.count("is missing."), 2)   # a name with a NUL is a sentence as well, not a 500

    def test_folder_is_a_sentence_too(self):
        code, body = self.get("/missinc-dir.md")
        self.assertEqual(code, 200)
        self.assertIn("zqafter", body); self.assertIn("The file fig is missing.", body)

    def test_outside_is_a_sentence_and_not_read(self):
        code, body = self.get("/missinc-out.md")
        self.assertEqual(code, 200)
        self.assertIn("The file ../missinc-outside.txt is missing.", body); self.assertIn("The file fig/out.md is missing.", body)
        self.assertIn("zqafter", body); self.assertNotIn("zqoutside", body)

    def test_check_still_reports_it(self):
        for rel in ("missinc.md", "missinc-out.md", "missinc-bin.md", "missinc-link.md", "missinc-many.md"):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                server.render_md(rel, True)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no mkfifo here")
    def test_fifo_is_a_sentence_at_once(self):
        r = urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}/missinc-fifo.md", timeout=1)   # a pipe is never waited on
        body = r.read().decode("utf-8")
        self.assertEqual(r.status, 200)
        self.assertIn("The file fig/hang.md is missing.", body); self.assertIn("zqafter", body)

    def test_link_is_a_sentence_and_not_followed(self):
        code, body = self.get("/missinc-link.md")
        self.assertEqual(code, 200)
        self.assertIn("The file fig/link.md is missing.", body); self.assertNotIn("zqsecret", body)

    def test_binary_is_a_sentence(self):
        code, body = self.get("/missinc-bin.md")
        self.assertEqual(code, 200)
        self.assertIn("The file fig/bin.md is missing.", body); self.assertIn("zqafter", body)

    def test_includes_are_bounded_and_not_expanded_again(self):
        body = server.render_md("missinc-many.md")[0]
        self.assertEqual(body.count("zqsecret"), 50)
        self.assertEqual(body.count("is not included: a page includes at most 50 files"), 10)
        body = server.render_md("missinc-nest.md")[0]
        self.assertIn('--8&lt;-- "fig/link.md"', body.replace("&quot;", '"')); self.assertNotIn("zqsecret", body)

    def inv(self, text):
        server.lines.propose("Missinc question", "Is it?", line_id="missinc-inv")
        self.addCleanup(server.lines.change, lambda d: d["lines"].remove(next(x for x in d["lines"] if x["id"] == "missinc-inv")))
        full = os.path.join(server.PAGES, server.INV_DIR, "missinc-inv.md")
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write("# Missinc question\n\n## Main question\n\nIs it?\n\n" + text)
        self.addCleanup(os.remove, full)
        return self.get("/line/missinc-inv")

    def test_investigation_page_shows_the_sentence(self):
        code, body = self.inv('## Background\n\nzqbefore\n\n--8<-- "fig/gone.svg"\n\n--8<-- "../missinc-outside.txt"\n\n--8<-- "fig/out.md"\n')
        self.assertEqual(code, 200)
        self.assertIn("zqbefore", body); self.assertIn("The file fig/gone.svg is missing.", body)
        self.assertIn("The file ../missinc-outside.txt is missing.", body); self.assertIn("The file fig/out.md is missing.", body)
        self.assertNotIn("zqoutside", body)

    def test_investigation_page_counts_includes_once(self):
        part = '--8<-- "missinc-target.md"\n\n' * 30
        code, body = self.inv("## Background\n\n" + part + "## More background\n\n" + part)
        self.assertEqual(code, 200)
        self.assertEqual(body.count("zqsecret"), 50)
        self.assertEqual(body.count("is not included: a page includes at most 50 files"), 10)


if __name__ == "__main__":
    unittest.main()
