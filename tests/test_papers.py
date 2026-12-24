"""Tests of the Papers tab of the left panel: it shows when pages/papers has pages, and not otherwise.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-papers-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")

import server  # noqa: E402


class Papers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = os.path.join(server.PAGES, "papers")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        self.addCleanup(shutil.rmtree, self.dir, True)

    def get(self, path):
        return urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}").read().decode("utf-8", "replace")

    def test_tab_shows_with_pages(self):
        os.makedirs(self.dir)
        with open(os.path.join(self.dir, "x.md"), "w", encoding="utf-8") as f:
            f.write("# Paper <b>X</b>\n\nbody\n")
        for url in ("/", "/papers/x.md"):
            body = self.get(url)
            self.assertIn('data-sec="papers"', body)
            self.assertIn('data-tab="papers"', body)
            self.assertIn('href="/papers/x.md"', body)
            self.assertNotIn("Paper <b>X</b>", body.split('data-sec="papers"', 1)[1].split("</section>")[0])
        self.assertIn('data-cur-sec="papers"', self.get("/papers/x.md"))

    def test_front_page_alone_and_odd_names(self):
        os.makedirs(self.dir)
        with open(os.path.join(self.dir, "index.md"), "w", encoding="utf-8") as f:
            f.write("# Papers\n")
        body = self.get("/")
        self.assertIn('data-tab="papers"', body)
        self.assertIn('href="/papers/index.md"', body.split('data-sec="papers"', 1)[1])
        with open(os.path.join(self.dir, "a#1.md"), "w", encoding="utf-8") as f:
            f.write("# Hash\n")
        self.assertIn('href="/papers/a%231.md"', self.get("/"))

    def test_no_tab_without_pages(self):
        body = self.get("/")
        self.assertNotIn('data-sec="papers"', body)
        self.assertNotIn('data-tab="papers"', body)


if __name__ == "__main__":
    unittest.main()
