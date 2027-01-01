"""Tests of send.py hand --as <id>: a job runs as the character named, if it is a worker or a reviewer with a subagent.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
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
    TMP = tempfile.mkdtemp(prefix="lab-test-sendas-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

BRIEF = "A brief that is long enough to be accepted by the tool."


class SendAs(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        os.environ.pop("LAB_RULE_STUB", None)   # the command of Claude Code itself, not a stand-in; the patch puts it back
        self.kept = open(cast.REGISTRY, encoding="utf-8").read()
        data = json.loads(self.kept)
        data["cast"].append(dict(id="tester", kind="reviewer", family="claude", subagent="review-tester"))
        data["cast"].append(dict(id="oracle", kind="reviewer", tier="advisor", family="claude", subagent="review-oracle"))
        cast.write_atomic(cast.REGISTRY, json.dumps(data))
        self.jobs = rules.load()
        rules.change(lambda items: items.clear())

    def tearDown(self):
        cast.write_atomic(cast.REGISTRY, self.kept)
        rules.change(lambda items: (items.clear(), items.extend(self.jobs)))

    def send(self, *args):
        args = args if args[:1] == ("continue",) else ("hand", "a job", BRIEF) + args
        p = subprocess.run([sys.executable, os.path.join(APP, "tools", "send.py"), *args],
                           env=dict(os.environ, LAB_DIR=project.LAB), capture_output=True, text=True)
        return p.returncode, [i for i in rules.load() if i.get("kind") == "job"], p.stderr

    def test_as_tester(self):
        code, got, _ = self.send("--as", "tester")
        self.assertEqual(code, 0)
        self.assertEqual([i["who"] for i in got], ["tester"])
        cmd = server.rule_cmd(got[0], cast.registry()["tester"])
        self.assertEqual(cmd[cmd.index("--agent") + 1], "review-tester")

    def test_advisors_refused(self):
        for who in ("herald", "citations", "oracle"):
            code, got, err = self.send("--as", who)
            self.assertNotEqual(code, 0)
            self.assertIn(f"--as {who}: only a worker or a reviewer", err)
            self.assertEqual(got, [])

    def test_steward_keeps_her_profile(self):
        code, got, _ = self.send("--as", "steward")
        self.assertEqual(code, 0)
        # with a shell sandbox she gets the reader's venv; where none can start, nothing is added
        for platform, missing, extra in (("darwin", None, " reader-venv"), ("linux", "bwrap is not installed here", "")):
            with self.subTest(platform=platform), mock.patch.object(sys, "platform", platform), mock.patch.object(server, "sandbox_missing", return_value=missing), \
                    mock.patch.dict(server.SANDBOX_WORKED, ok=False):
                cmd = server.rule_cmd(got[0], cast.registry()["steward"])
                hook = json.load(open(cmd[cmd.index("--settings") + 1]))["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
                self.assertTrue(hook.endswith(f" steward {server.APP}{extra} || exit 2"), hook)

    def test_continue_keeps_who(self):
        old = dict(kind="job", name="a job", request=BRIEF, status="done", started=1, session="0b1c2d3e-0000-4000-8000-000000000001")   # an old job has no "who"
        rules.change(lambda items: items.extend([dict(old, id="jtester", who="tester", session="0b1c2d3e-0000-4000-8000-000000000002"), dict(old, id="jold")]))
        for jid, who in (("jtester", "tester"), ("jold", "worker")):
            code, got, err = self.send("continue", jid, "A follow-up message for the Hand.")
            self.assertEqual(code, 0, err)
            self.assertEqual(got[-1]["who"], who)

    def test_continue_takes_the_page(self):
        old = dict(kind="job", id="jpage", name="a job", request=BRIEF, status="done", started=1, page="experiments/old/index.md", session="0b1c2d3e-0000-4000-8000-000000000003")
        rules.change(lambda items: items.append(dict(old)))
        code, got, err = self.send("continue", "jpage", "A follow-up.", "--page", "2026-01-01-demo")
        self.assertEqual((code, got and got[-1]["page"]), (0, "experiments/2026-01-01-demo/index.md"), err)
        rules.change(lambda items: items.clear())
        rules.change(lambda items: items.append(dict(old)))
        self.assertEqual(self.send("continue", "jpage", "A follow-up.")[1][-1]["page"], old["page"])   # without it, that of the job
        fixer = dict(id="r1", who="worker", because="the Judge ruled not yet", status="running", page="experiments/2026-01-01-demo/index.md")
        rules.change(lambda items: (items.clear(), items.extend([dict(old), fixer])))
        code, got, err = self.send("continue", "jpage", "A follow-up.", "--page", "2026-01-01-demo")
        self.assertNotEqual(code, 0); self.assertIn("answering the Judge", err)
        code, got, err = self.send("continue", "jpage", "A follow-up.", "--page", "experiments//2026-01-01-demo/report.md")   # another spelling names it too
        self.assertNotEqual(code, 0); self.assertIn("answering the Judge", err)
        self.assertEqual(self.send("continue", "jpage", "A follow-up.", "--page", "2026-01-01-demo", "--anyway")[0], 0)

    def test_default_is_worker(self):
        code, got, _ = self.send()
        self.assertEqual(code, 0)
        self.assertEqual([i["who"] for i in got], ["worker"])


if __name__ == "__main__":
    unittest.main()
