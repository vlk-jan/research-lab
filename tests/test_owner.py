"""Tests of the owner's session: the owner's buttons answer only a browser that opened the address `lab serve`
printed; a question to an advisor (tools/ask.py) stays open.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-owner-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")

import server  # noqa: E402

OWNER_ONLY = ("/api/experiment/e1/approve", "/api/commit", "/api/commit/push", "/api/cast/citations/instruction", "/api/cast/citations/settings",
              "/api/advisor/proof/adopt", "/api/advisor/writer/place", "/api/advisor/writer/undo", "/api/advisor/citations/discuss",
              "/api/advisor/citations/new", "/api/advisor/citations/send", "/api/advisor/citations/stop", "/api/advisor/citations/rename",
              "/api/advisor/citations/archive", "/api/advisor/citations/paper", "/api/archmage", "/api/archmage/new", "/api/archmage/stop",
              "/api/archmage/unwait", "/api/needs/dismiss", "/api/needs/finish", "/api/open-items", "/api/jobs/j0123abc/stop",
              "/api/line/l1/plan", "/api/line/l1/close", "/api/check/text/c1/undo", "/api/notation/abcdef/accept", "/api/flag/fig-1/fix",
              "/api/finding/f1/confirm")
SAID = "Open the address `lab serve` printed"   # the session's refusal, not an older check's


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


class OwnerSession(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        import owner
        owner.CODES.clear(); owner.SESSIONS.clear()
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        if self._testMethodName == "test_refusal_leaves_cast_json":   # nothing mocked: the real handler behind the refusal
            return
        self.acts = {}
        for obj, name in ((server.experiment, "approve"), (server.commitlib, "do_commit"), (server.commitlib, "do_push"), (server, "cast_post"), (server, "adv_post"), (server, "lab_launch")):
            p = mock.patch.object(obj, name, return_value={} if name != "approve" else None); self.acts[name] = p.start(); self.addCleanup(p.stop)

    def open(self, path, body=None, owner=None, site="same-origin", origin=None):
        """The status, the Location header and the body of a request (a POST when body is given), as a browser on the Lab's page sends it."""
        h = {"Content-Type": "application/json"}
        if site:
            h["Sec-Fetch-Site"] = site
        if owner is not None:
            h["X-Lab-Owner"] = owner
        if origin:
            h["Origin"] = origin
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=None if body is None else json.dumps(body).encode(), headers=h)
        try:
            r = urllib.request.build_opener(Stay).open(req)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, r.headers.get("Location") or "", r.read().decode("utf-8", "replace")

    def session(self):
        import owner
        code, loc, _ = self.open(owner.login_url(self.port).split(str(self.port), 1)[1])
        self.assertEqual(code, 302)
        self.assertTrue(loc.startswith("/#owner="), loc)
        return loc.split("=", 1)[1]

    def test_owner_acts_refused_without_session(self):
        for path in OWNER_ONLY:
            code, _, body = self.open(path, dict(msg=0, k=0, thread="t", text="x", token="t"))
            self.assertEqual(code, 403, path + " " + body)
            self.assertIn(SAID, body, path)
        for name, m in self.acts.items():
            self.assertFalse(m.called, name)

    def test_refusal_leaves_cast_json(self):
        reg = server.castlib.REGISTRY
        with open(reg, "rb") as f:
            before = f.read()
        code, _, body = self.open("/api/cast/citations/settings", dict(may_interrupt=False))
        self.assertEqual(code, 403, body)
        self.assertIn(SAID, body)
        with open(reg, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_advisor_ask_stays_open(self):
        code, _, _ = self.open("/api/advisor/citations/ask", dict(question="q"), site=None)   # as tools/ask.py sends it
        self.assertEqual(code, 200)
        self.assertEqual(self.acts["adv_post"].call_args[0][:2], ("citations", "ask"))

    def test_origin_of_another_port_refused(self):
        other = f"http://127.0.0.1:{self.port + 1}"
        self.assertEqual(self.open("/api/advisor/citations/ask", dict(question="q"), site=None, origin=other)[0], 403)
        self.assertFalse(self.acts["adv_post"].called)
        self.assertEqual(self.open("/api/advisor/citations/ask", dict(question="q"), site=None, origin=f"http://localhost:{self.port}")[0], 200)

    def test_code_works_once_and_expires(self):
        import owner
        path = owner.login_url(self.port).split(str(self.port), 1)[1]
        self.assertEqual(self.open(path)[0], 302)
        self.assertEqual(self.open(path)[0], 403)
        path = owner.login_url(self.port).split(str(self.port), 1)[1]
        with mock.patch.object(owner.time, "monotonic", return_value=owner.time.monotonic() + 601):
            self.assertEqual(self.open(path)[0], 403)

    def test_session_passes_wrong_header_refused(self):
        s = self.session()
        self.assertEqual(self.open("/api/commit", dict(files=[]), owner=s)[0], 200)
        self.assertTrue(self.acts["do_commit"].called)
        self.assertEqual(self.open("/api/commit/push", {}, owner=s + "x")[0], 403)
        self.assertEqual(self.open("/api/commit/push", {}, owner="é")[0], 403)
        self.assertEqual(self.open("/api/commit/push", {}, owner=s, site=None)[0], 403)   # a session still needs the page's own request
        self.assertFalse(self.acts["do_push"].called)


if __name__ == "__main__":
    unittest.main()
