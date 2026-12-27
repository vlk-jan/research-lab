"""Tests that a Summon names the route that works: a job for who send.py accepts, the Agent tool for an advisor.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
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
    TMP = tempfile.mkdtemp(prefix="lab-test-summonroute-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import project  # noqa: E402
import send  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

NAME = "2026-01-02-toy"


class SummonRoute(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"})   # no real claude
        p.start(); self.addCleanup(p.stop)

    def summon(self, cid, text):
        with mock.patch.object(server, "arch_start", return_value=None) as start:
            self.assertEqual(server.cast_post(cid, "summon", {"text": text}), dict(ok=True))
        return start.call_args.args[0]

    def button(self, who):
        return server.sr_summon(who, "after", NAME, server.castlib.registry()[who])["text"]

    def test_an_advisor_is_started_with_the_agent_tool(self):
        for cid, sub, text in (("skeptic", "review-skeptic", self.button("skeptic")), ("proof", "review-proof", self.button("proof")),
                               ("citations", "review-citations", f"Check the citations. Name the page with --page experiments/{NAME}.")):
            got = self.summon(cid, text)
            for part in ("Agent tool", sub, "--page experiments/" + NAME, "Not with send.py hand", "not with ask.py"):
                self.assertIn(part, got)

    def test_another_reviewer_is_sent_as_a_job(self):
        got = self.summon("referee", self.button("referee"))
        self.assertIn("send.py hand", got)
        self.assertIn("--as referee", got)
        self.assertNotIn("Agent tool", got)

    def test_the_hand_is_sent_as_a_job_without_as(self):
        got = self.summon("worker", "Tidy the toy figure.")
        self.assertIn("send.py hand", got)
        self.assertNotIn("--as", got)

    def test_a_summoned_job_is_sent_by_you(self):
        for summoned, want in (("referee", "you"), ("", "archmage")):
            with mock.patch.dict(os.environ, {"LAB_SENT_BY": "archmage", "LAB_SUMMON": summoned}), mock.patch.object(send.rules, "change", lambda add: add([])):
                self.assertEqual(send.put("x", "y", "s", who="referee")["sent_by"], want)

    def test_the_refusal_names_the_agent_tool(self):
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "send.py"), "hand", "x", "Look at the toy page closely.", "--as", "skeptic"],
                           env=dict(os.environ, LAB_DIR=project.LAB), capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        for part in ("Agent tool", "review-skeptic", "ask.py duelist"):
            self.assertIn(part, r.stderr)

    def test_a_new_project_brief_says_how_an_advisor_reviews(self):
        with open(os.path.join(project.LAB, "pages", "guide", "briefs", "archmage.md"), encoding="utf-8") as f:
            job = next(p for p in f.read().split("\n\n") if p.startswith("as one plain command"))
        self.assertIn("review-skeptic", job)
        self.assertIn("Agent tool", job)


if __name__ == "__main__":
    unittest.main()
