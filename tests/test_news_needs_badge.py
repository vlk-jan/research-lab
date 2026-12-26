"""Tests that a message of the Herald carries "needs you" in News only while it is on the list of what needs the owner:
a dismissed or handed message loses it, and a message about a commit or an approval (already settled when the
Herald hears of it) is not on the list at all.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-badge-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402

NAMES = ("Open", "Dismissed", "Handed", "A commit is ready to look at", "Approval: exp-1", "Never marked")


class Badge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude or codex
        now = time.time()
        self.keys = {n: f"{n}|{int((now - i) * 1000)}" for i, n in enumerate(NAMES)}
        herald = {k: dict(key=k, t=now - i, importance="later", headline=n, text="t", needs_you=n != "Never marked", source="herald")
                  for i, (n, k) in enumerate(self.keys.items())}
        needs = dict(dismissed={"h|" + self.keys["Dismissed"]: now},
                     handed={"h|" + self.keys["Handed"]: dict(handed=now, title="Handed", who="herald", what="t", t=now)})
        for name, d in (("herald.json", herald), ("needs.json", needs)):   # the Lab is shared with the other modules: each file is given back as it was
            f = os.path.join(server.STATE, name)
            if os.path.exists(f):
                old = open(f, "rb").read()
                self.addCleanup(lambda f=f, old=old: open(f, "wb").write(old))
            else:
                self.addCleanup(lambda f=f: os.path.exists(f) and os.remove(f))
            with open(f, "w") as fh:
                json.dump(d, fh)

    def marked(self, view):
        return {d["headline"] for d in view if d.get("needs_you")}

    def test_marked_only_while_listed(self):
        self.assertEqual(self.marked(server.herald_view(server.needs_view())), {"Open"})

    def test_lab_waits_not_listed(self):
        self.assertEqual([x["key"] for x in server.needs_view() if x["key"].startswith("h|")], ["h|" + self.keys["Open"]])

    def test_bare_view_same_marks(self):
        self.assertEqual(self.marked(server.herald_view()), {"Open"})

    def test_status_agrees(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}/api/status") as r:
            got = json.load(r)
        listed = {x["key"] for x in got["needs"]}
        self.assertTrue(got["digest"])   # not all six: near midnight the older ones fall on yesterday
        for d in got["digest"]:
            self.assertEqual(bool(d.get("needs_you")), "h|" + d["key"] in listed, d["headline"])


if __name__ == "__main__":
    unittest.main()
