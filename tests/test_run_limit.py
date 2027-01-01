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
                  mock.patch.dict(server.RUN_ORDER, queue_first=False, next_turn="reports"),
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

    def test_ten_simultaneous_usage_resumes_share_the_limit(self):
        for n in range(3, 10):
            rules.put("referee", f"test {n}", "a.md", "look")
        reset = server.time.time() + 60
        rules.change(lambda items: [i.update(usage_family="claude", usage_resumes=1, not_before=reset) for i in items])
        queued = [i["id"] for i in rules.load()]
        self.assertEqual(len(queued), 10)
        with tempfile.TemporaryDirectory() as state, mock.patch.object(server, "STATE", state), \
                mock.patch.object(server.threading, "Thread") as thread, mock.patch.object(server.time, "time") as clock:
            clock.return_value = reset - 1
            server.usage_resume.record(state, "claude", reset)
            self.assertEqual(self.running(), 0)
            thread.assert_not_called()
            clock.return_value = reset
            for n in range(2, 11, 2):
                self.assertEqual(self.running(), 2)
                self.assertEqual(self.running(), 2)   # repeated polls cannot start another copy
                self.assertEqual([call.kwargs["args"][0]["id"] for call in thread.call_args_list], queued[:n])
                rules.change(lambda items: [i.update(status="done") for i in items if i["status"] == "running"])
                server.RULE_LIVE.clear()
            self.assertEqual(self.running(), 0)
            self.assertEqual(thread.call_count, 10)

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

    def test_limit_settings_are_complete_and_strict(self):
        split = dict(hands=1, reviewers=16, advisors=4)
        for limits in ({}, split):
            cfg, errors = project.check_config(dict(run_limits=limits, archmage_bypass=False))
            self.assertFalse(errors)
            self.assertEqual(cfg["run_limits"], limits)
            self.assertFalse(cfg["archmage_bypass"])
        for bad in (False, None, [], {}, 0, 17, 1.5, "1"):
            for limits in (dict(split, hands=bad), dict(split, unsupported=bad)):
                cfg, errors = project.check_config(dict(run_limits=limits))
                self.assertEqual(cfg["run_limits"], {})
                self.assertTrue(any("run_limits" in e for e in errors))
        for bad in (None, True, 1, [], dict(hands=1)):
            cfg, errors = project.check_config(dict(run_limits=bad))
            self.assertEqual(cfg["run_limits"], {})
            self.assertTrue(errors)
        for bad in (1, 0, "false", [], None):
            cfg, errors = project.check_config(dict(archmage_bypass=bad))
            self.assertTrue(cfg["archmage_bypass"])
            self.assertTrue(any("archmage_bypass" in e for e in errors))
        cfg, _ = project.check_config({})
        self.assertEqual((cfg["run_limit"], cfg["run_limits"], cfg["archmage_bypass"]), (4, {}, True))

    def split(self):
        project.config.return_value.update(run_limit=1, run_limits=dict(hands=1, reviewers=1, advisors=1))
        # Two Hands (including a worker invoked by a rule), then a job sent as a reviewer.
        rules.change(lambda items: [i.update(who="worker") for i in items[:2]])

    def test_full_kind_does_not_block_another_kind_or_reorder_its_queue(self):
        self.split()
        server.ADV_RUNS["t"] = dict(busy=True)
        self.assertEqual(self.running(), 2)
        self.assertEqual([i["status"] for i in rules.load()], ["running", "waiting", "running"])
        self.assertEqual(self.running(), 2)
        rules.change(lambda items: items[0].update(status="done"))
        self.assertEqual(self.running(), 2)
        self.assertEqual([i["status"] for i in rules.load()], ["done", "running", "running"])

    def test_advisor_limit_is_independent_and_owner_is_exempt(self):
        self.split()
        self.assertEqual(self.running(), 2)
        cid = next(iter(server.talkers()))
        with mock.patch.object(server, "adv_thread", return_value=dict(kind="owner")), mock.patch.object(server.threading.Thread, "start"):
            self.assertIsNone(server.adv_start(cid, "a", "question", consult=True))
            self.assertIn("run_limits", server.adv_start(cid, "b", "question", consult=True))
            self.assertIn("run_limits", server.adv_start(cid, "c", "question"))
            self.assertIsNone(server.adv_start(cid, "d", "question", owner_chat=True))
            server.ADV_RUNS["a"]["busy"] = False
            self.assertIsNone(server.adv_start(cid, "e", "question"))

    def test_archmage_bypass_is_for_automatic_turns_only(self):
        with mock.patch.dict(server.ARCH_RUN, busy=False), mock.patch.object(server, "arch_state", return_value={"chat": []}), \
                mock.patch.object(server.threading.Thread, "start"):
            self.assertEqual(self.running(), 2)
            self.assertIsNone(server.arch_start("automatic", rule="rule"))
            server.ARCH_RUN.update(busy=False)
            project.config.return_value.update(archmage_bypass=False)
            self.assertIn("limit", server.arch_start("automatic", rule="rule"))
            self.assertFalse(server.ARCH_RUN["busy"])
            self.assertIsNone(server.arch_message("owner"))
            self.assertTrue(server.ARCH_RUN["busy"])
            rules.change(lambda items: [i.update(status="done") for i in items if i["status"] == "running"])
            self.assertEqual(self.running(), 1)
            server.ARCH_RUN.update(busy=False)
            self.assertIsNone(server.arch_start("automatic", rule="rule"))
            self.assertIn("run_limit", self.advise("owner"))

    def test_queued_owner_message_still_bypasses_the_limit(self):
        project.config.return_value.update(archmage_bypass=False)
        self.assertEqual(self.running(), 2)
        chat = dict(chat=[])
        with mock.patch.dict(server.ARCH_RUN, busy=False), mock.patch.object(server, "arch_state", return_value=chat), \
                mock.patch.object(server, "arch_save"), mock.patch.object(server.threading.Thread, "start"):
            with mock.patch.dict(server.ARCH_RUN, busy=True):
                server.arch_message("from owner")
            server.arch_inbox()
            self.assertTrue(server.ARCH_RUN["busy"])
            self.assertFalse(server.ARCH_RUN["limited"])
            self.assertEqual(chat["waiting"][0]["text"], "from owner")  # until the thread records delivery

    def test_changing_modes_does_not_cancel_existing_runs(self):
        self.split()
        self.assertEqual(self.running(), 2)
        project.config.return_value.update(run_limits={})
        self.assertEqual(self.running(), 2)
        project.config.return_value.update(run_limit=3)
        self.assertEqual(self.running(), 3)

    def test_job_reports_wait_without_being_taken_and_then_use_a_hand_slot(self):
        import jobwake
        self.split()
        project.config.return_value.update(archmage_bypass=False)
        with mock.patch.dict(server.ARCH_RUN, busy=False), mock.patch.object(server, "arch_state", return_value={"chat": []}), \
                mock.patch.object(server.threading.Thread, "start"), mock.patch.object(jobwake, "take") as take, \
                mock.patch.object(jobwake, "due", return_value=[dict(_thread="main", id="j1234567", name="Job", status="done", ended=1)]) as due, \
                mock.patch.object(server, "job_wake_text", return_value="report"):
            self.assertEqual(self.running(), 2)
            server.arch_inbox()
            take.assert_not_called()
            self.assertFalse(server.ARCH_RUN["busy"])
            rules.change(lambda items: items[0].update(status="done"))
            server.arch_inbox()
            take.assert_called_with(due.return_value)
            self.assertTrue(server.ARCH_RUN["busy"])
            self.assertEqual(self.running(), 1)
            server.ARCH_RUN.update(busy=False)
            self.assertEqual(self.running(), 2)

    def test_continuous_queue_and_automatic_sources_take_turns(self):
        import jobwake
        project.config.return_value.update(run_limit=1, archmage_bypass=False)
        page = "experiments/fair/index.md"
        report = dict(_thread="main", id="j1234567", name="Job", status="done")
        returned = dict(run="review", page=page, ruling="return", ended=2)
        def record():
            return {"fair": dict(launch=dict(t=1, minutes=5, where="local"))}
        with mock.patch.dict(server.ARCH_RUN, busy=False), mock.patch.object(server, "arch_state", return_value={"chat": []}), \
                mock.patch.object(server.threading, "Thread") as thread, mock.patch.object(server, "exp_tick"), \
                mock.patch.object(jobwake, "due", return_value=[report]), mock.patch.object(jobwake, "take"), \
                mock.patch.object(server, "job_wake_text", return_value="report"), \
                mock.patch.object(server.experiment, "load", side_effect=record), \
                mock.patch.object(server.experiment, "change", side_effect=lambda fn, **kw: fn(record())), \
                mock.patch.object(server.castlib, "review_log", return_value=[returned]), \
                mock.patch.object(server.chat, "load", return_value=dict(to_archmage=[dict(t=1, text="request")])), \
                mock.patch.object(server.chat, "change"):
            for n, expected in enumerate([server.RULE_JOB_END, "queue", server.RULE_RETURN, "queue", "request", "queue"]):
                # Multiple polls while the slot is occupied must not change who goes next.
                for k in (n * 2, n * 2 + 1):
                    for step in server.queue_steps(k):
                        step()
                self.assertEqual(thread.call_count, 1)
                args = thread.call_args.kwargs["args"]
                got = "queue" if thread.call_args.kwargs["target"] == server.rule_follow else "request" if args[0] == "request" else args[2]
                self.assertEqual(got, expected)
                thread.reset_mock()
                server.ARCH_RUN.update(busy=False)
                rules.change(lambda items: [i.update(status="done") for i in items if i["status"] == "running"])
                server.arch_wake()   # an eager wake on completion must not jump the queue
                thread.assert_not_called()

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
