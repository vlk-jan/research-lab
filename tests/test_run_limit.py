"""Tests of the one limit on runs at once (run_limit in lab.json): rule runs, jobs and advisors share it.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-runlimit-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import project  # noqa: E402
import rules  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings


class RunLimit(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}),   # no real claude
                  mock.patch.object(server, "rule_follow", lambda *a: None),
                  mock.patch.object(project, "config", return_value=dict(project.config(), run_limit=2)),
                  mock.patch.dict(server.ADV_RUNS, clear=True), mock.patch.dict(server.RULE_LIVE, clear=True)):
            p.start(); self.addCleanup(p.stop)
        self.kept = rules.load()
        self.addCleanup(lambda: rules.change(lambda items: (items.clear(), items.extend(self.kept))))
        rules.change(lambda items: items.clear())
        for n in range(3):
            rules.put("referee", f"test {n}", "a.md", "look")
        rules.change(lambda items: [i.update(kind="job") for i in items if i["because"] != "test 1"])   # two jobs and a rule run

    def running(self):
        server.rules_tick()
        return sum(1 for i in rules.load() if i.get("status") == "running")

    def test_the_limit_counts_jobs_and_rule_runs_together(self):
        self.assertEqual(self.running(), 2)

    def test_a_busy_advisor_takes_a_place(self):
        server.ADV_RUNS["t"] = dict(busy=True)
        self.assertEqual(self.running(), 1)

    def test_a_bad_limit_is_a_problem_and_becomes_4(self):
        for bad in (0, "x", True, 2.5, None, 17):
            cfg, problems = project.check_config(dict(run_limit=bad))
            self.assertEqual(cfg["run_limit"], 4)
            self.assertTrue(any("run_limit" in p for p in problems))
        for good in (1, 16):
            cfg, problems = project.check_config(dict(run_limit=good))
            self.assertEqual(cfg["run_limit"], good)
            self.assertFalse(any("run_limit" in p for p in problems))
        self.assertEqual(project.check_config({})[0]["run_limit"], 4)

    def advise(self, kind):
        cid = next(iter(server.talkers()))
        with mock.patch.object(server, "adv_thread", return_value=dict(kind=kind)), mock.patch.object(server, "adv_run", lambda *a: None):
            return server.adv_start(cid, "t-" + kind, "a question")

    def test_a_run_that_dies_frees_its_place(self):
        cid = next(iter(server.talkers()))
        with mock.patch.object(server, "adv_thread", return_value=dict(kind="owner")), mock.patch.object(server, "adv_change") as change, \
                mock.patch.object(server, "adv_run", side_effect=OSError("disk full")):
            self.assertIsNone(server.adv_start(cid, "t-dies", "a question"))
            for _ in range(200):
                if not server.ADV_RUNS["t-dies"]["busy"] and change.called:
                    break
                server.time.sleep(0.01)
        self.assertFalse(server.ADV_RUNS["t-dies"]["busy"])
        self.assertTrue(change.called)   # the reason goes into the thread

    def test_a_request_without_a_session_still_counts(self):
        self.assertEqual(self.running(), 2)
        self.assertIn("run_limit", self.advise("owner") or "")
        self.assertNotIn("t-owner", server.ADV_RUNS)

    def test_owner_messages_neither_take_nor_need_a_place(self):
        cid = next(iter(server.talkers()))
        with mock.patch.object(server, "adv_run", lambda *a: None):
            for n in range(2):
                result = server.adv_post(cid, "new", dict(text="question"), session=True)
                tid = result["thread"]
                self.addCleanup(server.adv_change, cid, lambda d, key=tid: d["threads"].remove(server.adv_thread(d, key)))
                self.assertTrue(result.get("ok"), result)
                self.assertEqual(self.running(), 2)
                server.ADV_RUNS[tid]["busy"] = False
                q = dict(thread=tid, text="next", owner=True)
                self.assertIn("run_limit", server.adv_post(cid, "send", q)["error"])
                self.assertTrue(server.adv_post(cid, "send", q, session=True).get("ok"))
                self.assertIn("still working", server.adv_post(cid, "send", q, session=True)["error"])

    def test_a_consultation_is_not_refused_but_counts(self):
        self.assertEqual(self.running(), 2)
        cid = next(iter(server.talkers()))
        with mock.patch.object(server, "adv_run", lambda *a: None):
            tid = server.adv_post(cid, "ask", dict(question="a question", by="test")).get("thread")
            self.assertTrue(tid)
            self.addCleanup(server.adv_change, cid, lambda d: d["threads"].remove(server.adv_thread(d, tid)))
            self.assertTrue(server.ADV_RUNS[tid]["busy"])
            server.ADV_RUNS[tid]["busy"] = False   # the answer came; the owner writes into the same thread
            self.assertIn("run_limit", server.adv_post(cid, "send", dict(thread=tid, text="and more")).get("error", ""))
            server.ADV_RUNS[tid]["busy"] = True
        rules.change(lambda items: [i.update(status="done") for i in items if i.get("status") == "running"])
        server.RULE_LIVE.clear()
        self.assertEqual(self.running(), 1)


if __name__ == "__main__":
    unittest.main()
