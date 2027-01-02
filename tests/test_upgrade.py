"""A project written by an older copy of the app is served by this one. tests/fixtures/old_project was made by
`lab init` and the state writers of the first trial tip (refs/backup/trial/tip, 25 December 2026): a single
Archmage chat with no threads, and records without the fields added since. The state has no format version.

    python3 -m unittest discover -s tests -p 'test_upgrade.py'
"""
import http.cookiejar
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD = os.path.join(APP, "tests", "fixtures", "old_project")
# address -> words the answer must hold: what was written by the old app is still shown, or the heading or key that only this page has
VIEWS = {
    "/": "Older", "/api/status": "Sweep of ramps", "/api/archmage": "Where do we stand?", "/api/advisor/citations": "Ramp sources",
    "/line": "Ramp shape", "/line/ramp-shape": "Which ramp shape holds", "/findings": "Linear ramps hold", "/finding/ramp": "Linear ramps hold",
    "/experiments/2026-12-01-ramp/": "Ramp form", "/experiments/2026-12-02-edge/": "Edge form", "/paper/ramp": "Ramp paper", "/papers/ramp.md": "Ramp paper",
    "/proposals": "Does a steeper ramp hold?", "/open-items": "Decide on the ramp shape", "/commit": "Add the ramp finding", "/machines": "<h1>Machines</h1>", "/manual": "<h1>Manual</h1>",
    "/settings": "<title>Settings ·", "/briefing": "<h1>Briefing</h1>", "/cast": "The Archmage", "/api/cast": "The Archmage", "/search?q=ramp": "Ramp", "/notation": "<h1>Changes to the notation page</h1>", "/api/choices/citations": '"families": [{',
    "/chat/archmage": "<title>The Archmage ·", "/chat/citations": "<title>The Librarian ·",
    "/text/6c44a3e26c": "Edit review",
}


class OlderProject(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = os.path.join(os.path.realpath(tmp.name), "project")
        shutil.copytree(OLD, cls.root)
        os.makedirs(os.path.join(cls.root, ".claude"))
        os.rename(os.path.join(cls.root, "claude-agents"), os.path.join(cls.root, ".claude", "agents"))
        subprocess.run(["git", "init", "-q", cls.root], check=True)
        cls.lab = os.path.join(cls.root, "lab")
        # no real claude or codex on PATH, and neither the guard's folder nor a settings file of the developer's
        cls.env = dict(os.environ, PATH="/usr/bin:/bin", XDG_STATE_HOME=os.path.join(os.path.realpath(tmp.name), "xdg"), HOME=os.path.join(tmp.name, "home"))
        cls.env.pop("LAB_DIR", None); cls.env.pop("LAB_SENT_BY", None); cls.env.pop("RESEARCH_LAB_HOME", None)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.url = f"http://127.0.0.1:{s.getsockname()[1]}"
        cls.log = os.path.join(tmp.name, "serve.log")
        with open(cls.log, "w") as f:
            p = subprocess.Popen([sys.executable, os.path.join(APP, "lab.py"), "serve", cls.lab, "--port", cls.url.rsplit(":", 1)[1]],
                                 stdout=f, stderr=f, env=cls.env)
        cls.addClassCleanup(p.wait); cls.addClassCleanup(p.kill)
        cls.web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        for _ in range(600):
            try:
                cls.web.open(cls.url + "/api/status", timeout=30).close()
                break
            except urllib.error.URLError:
                if p.poll() is not None:
                    break
                time.sleep(0.1)
        if p.poll() is not None:
            raise AssertionError(cls.said())

    @classmethod
    def said(cls):
        with open(cls.log) as f:
            return f.read()

    def get(self, path, headers={}):
        try:
            with self.web.open(urllib.request.Request(self.url + path, headers=headers), timeout=30) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    def lab_py(self, *argv):
        return subprocess.run([sys.executable, os.path.join(APP, "lab.py"), *argv], capture_output=True, text=True, env=self.env, timeout=120)

    def test_the_pages_and_the_views_show_what_the_old_app_wrote(self):
        for path, words in VIEWS.items():
            with self.subTest(path=path):
                code, body = self.get(path)
                self.assertEqual(code, 200, self.said()[-2000:])
                self.assertIn(words, body)
        self.assertNotIn("Traceback", self.said())

    def test_the_owner_reads_the_record_of_an_old_run(self):
        code = re.search(r"[A-Z0-9]{4}(-[A-Z0-9]{4}){3}", self.lab_py("pair", self.lab).stdout).group(0)
        req = urllib.request.Request(self.url + "/api/pair/redeem", data=json.dumps(dict(code=code)).encode(), headers={"Content-Type": "application/json"})
        with self.web.open(req, timeout=30) as r:
            secret = json.load(r)["owner"]
        with open(os.path.join(self.lab, "state", "advisors", "citations.json")) as f:
            thread = json.load(f)["threads"][0]["id"]
        for path, words in (("/api/events", '"events": ['), ("/api/run/j0a1b2c3", "Run the sweep."), (f"/api/advisor/citations/thread/{thread}", "Who used a ramp first?")):
            with self.subTest(path=path):
                code, body = self.get(path, {"X-Lab-Owner": secret, "Sec-Fetch-Site": "same-origin"})
                self.assertEqual(code, 200, self.said()[-2000:])
                self.assertIn(words, body)
        self.assertNotIn("Traceback", self.said())

    def test_the_old_wrappers_and_the_commands_of_lab(self):
        r = subprocess.run([sys.executable, os.path.join(self.lab, "tools", "experiment.py"), "status", "2026-12-01-ramp"], capture_output=True, text=True, env=self.env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        for argv in (("check", self.lab), ("doctor", self.lab), ("update", self.root), ("check", self.lab)):   # update adds what is new since; check again after it
            with self.subTest(command=argv[0]):
                r = self.lab_py(*argv)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
