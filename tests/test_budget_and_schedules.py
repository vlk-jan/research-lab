"""Tests for Phase 2 foundations: daily_budget hard stop and recurring schedules.

    PYTHONPATH=tests python3 -m unittest tests/test_budget_and_schedules.py
"""
import atexit
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from contextlib import redirect_stdout, suppress
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:
    TMP = tempfile.mkdtemp(prefix="lab-test-budget-sched-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import budget  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import schedules  # noqa: E402
import server  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")


def _write_log(state_dir, who, records):
    log_dir = os.path.join(state_dir, "log")
    os.makedirs(log_dir, exist_ok=True)
    with open(os.path.join(log_dir, f"{who}.jsonl"), "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


class DailyBudgetConfigTests(unittest.TestCase):
    def test_valid_and_omitted_daily_budget(self):
        cfg, problems = project.check_config({})
        self.assertIsNone(cfg["daily_budget"])
        self.assertFalse(any("daily_budget" in p for p in problems))

        cfg, problems = project.check_config({"daily_budget": None})
        self.assertIsNone(cfg["daily_budget"])
        self.assertFalse(any("daily_budget" in p for p in problems))

        for val, expected in ((10, 10.0), (12.5, 12.5), (0.05, 0.05)):
            cfg, problems = project.check_config({"daily_budget": val})
            self.assertEqual(cfg["daily_budget"], expected)
            self.assertIsInstance(cfg["daily_budget"], float)
            self.assertFalse(any("daily_budget" in p for p in problems))

    def test_invalid_daily_budget_reports_problem_and_falls_back_to_none(self):
        for bad in (0, -1, 10**400, -0.01, "10", "", True, False, [], {}, float("nan"), float("inf")):
            with self.subTest(bad=bad):
                cfg, problems = project.check_config({"daily_budget": bad})
                self.assertIsNone(cfg["daily_budget"])
                self.assertTrue(any("daily_budget" in p for p in problems), problems)


class BudgetCalculationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lab-budget-state-")
        self.addCleanup(self.tmp.cleanup)
        self.state = self.tmp.name

    def test_today_cost_sums_only_today_across_characters(self):
        now = time.time()
        yesterday = now - 86400
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        _write_log(self.state, "main", [
            {"run": "r1", "ended": now, "cost_usd": 1.25},
            {"run": "r2", "ended": yesterday, "cost_usd": 99.0},
            {"run": "r3", "started": now, "cost": 0.75},  # fallback to `cost` and `started`
            {"run": "r4", "ended": now, "cost_usd": None},
        ])
        _write_log(self.state, "referee", [
            {"run": "r5", "ended": now, "cost_usd": 2.5},
            {"run": "r6", "ended": now, "cost_usd": -3.0},  # ignored
        ])
        # Malformed line should be ignored gracefully
        with open(os.path.join(self.state, "log", "broken.jsonl"), "w", encoding="utf-8") as f:
            f.write("{not json\n")
            f.write(json.dumps({"ended": now, "cost_usd": 0.5}) + "\n")

        self.assertAlmostEqual(budget.today_cost(self.state, today=today), 5.0, places=6)

    def test_cached_cost_tracks_replacements_day_and_damage(self):
        now = time.time()
        cfg = {"daily_budget": 5}
        _write_log(self.state, "main", [dict(ended=now, cost_usd=1)])
        with mock.patch.object(budget, "_log_total", wraps=budget._log_total) as scan:
            for _ in range(2):
                self.assertEqual(budget.status(cfg, self.state)["spent"], 1)
            self.assertEqual(scan.call_count, 1)
            self.assertEqual(budget.today_cost(self.state, today="2001-01-01"), 0)
            self.assertEqual(budget.today_cost(self.state), 1)
            _write_log(self.state, "new", [dict(ended=now, cost_usd=6)])
            folder = os.path.join(self.state, "log")
            os.replace(os.path.join(folder, "new.jsonl"), os.path.join(folder, "main.jsonl"))
            self.assertTrue(budget.status(cfg, self.state)["reached"])
            _write_log(self.state, "main", [dict(ended=now, cost_usd="bad")])
            for _ in range(2):
                self.assertIn("problem", budget.status(cfg, self.state))
            self.assertEqual(scan.call_count, 5)

    def test_invalid_bytes_and_oversized_numbers_do_not_hide_later_costs(self):
        now = time.time()
        _write_log(self.state, "main", [{"ended": now, "cost_usd": 10**400}])
        with open(os.path.join(self.state, "log", "main.jsonl"), "ab") as f:
            f.write(b"\xff\n" + json.dumps({"ended": now, "cost_usd": 3}).encode() + b"\n")
        os.mkfifo(os.path.join(self.state, "log", "pipe.jsonl"))
        self.assertTrue(budget.status({"daily_budget": 3}, self.state)["reached"])

    def test_what_cannot_be_counted_pauses_and_says_why(self):
        now = time.time()
        log = os.path.join(self.state, "log")
        good = json.dumps(dict(ended=now, cost_usd=1)) + "\n"
        self.assertNotIn("problem", budget.status({"daily_budget": 10}, self.state))   # a new Lab has no log yet
        os.makedirs(log)
        path = os.path.join(log, "main.jsonl")
        for bad in ("{broken", "[]", json.dumps(dict(ended=now, cost_usd="2")), json.dumps(dict(ended=now, cost_usd=None, cost=True)), json.dumps(dict(ended=now, cost_usd=-3)), json.dumps(dict(ended=now, cost_usd=float("nan"))), json.dumps(dict(cost_usd=2))):
            with self.subTest(bad=bad):
                with open(path, "w") as f:
                    f.write(bad + "\n" + good)
                got = budget.status({"daily_budget": 10}, self.state)
                self.assertEqual((got["spent"], got["reached"], got["warn"]), (1, True, True))
                self.assertIn("main.jsonl", got["problem"])
                self.assertFalse(budget.status({}, self.state)["reached"])   # no cap, nothing to pause
        with open(path, "w") as f:   # an old bad cost is not today's
            f.write(json.dumps(dict(ended=now - 3 * 86400, cost_usd="2")) + "\n" + good)
        self.assertFalse(budget.status({"daily_budget": 10}, self.state)["reached"])
        os.rename(path, os.path.join(self.state, "elsewhere"))
        os.symlink(os.path.join(self.state, "elsewhere"), path)
        self.assertIn("main.jsonl", budget.status({"daily_budget": 10}, self.state)["problem"])
        shutil.rmtree(log)
        with open(log, "w"):
            pass
        self.assertTrue(budget.status({"daily_budget": 10}, self.state)["reached"])

    def test_budget_compares_the_unrounded_total_with_the_cap(self):
        now = time.time()
        _write_log(self.state, "worker", [{"ended": now, "cost_usd": x} for x in (0.1, 0.7)])
        self.assertTrue(budget.status({"daily_budget": 0.8}, self.state)["reached"])
        _write_log(self.state, "worker", [{"ended": now, "cost_usd": 0.0000004}])
        self.assertTrue(budget.status({"daily_budget": 0.0000004}, self.state)["reached"])
        _write_log(self.state, "worker", [{"ended": now, "cost_usd": 0.9999998}])
        self.assertFalse(budget.status({"daily_budget": 1}, self.state)["reached"])

    def test_status_unlimited_warn_and_reached(self):
        now = time.time()
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        _write_log(self.state, "main", [{"ended": now, "cost_usd": 8.0}])

        st_none = budget.status({"daily_budget": None}, self.state, today=today)
        self.assertEqual(st_none, {"limit": None, "spent": 8.0, "ratio": None, "warn": False, "reached": False})

        st_ok = budget.status({"daily_budget": 20.0}, self.state, today=today)
        self.assertFalse(st_ok["warn"])
        self.assertFalse(st_ok["reached"])
        self.assertAlmostEqual(st_ok["ratio"], 0.4)

        st_warn = budget.status({"daily_budget": 10.0}, self.state, today=today)
        self.assertTrue(st_warn["warn"])
        self.assertFalse(st_warn["reached"])
        self.assertAlmostEqual(st_warn["ratio"], 0.8)

        st_reached = budget.status({"daily_budget": 8.0}, self.state, today=today)
        self.assertTrue(st_reached["warn"])
        self.assertTrue(st_reached["reached"])
        self.assertAlmostEqual(st_reached["ratio"], 1.0)


class BudgetServerIntegrationTests(unittest.TestCase):
    def setUp(self):
        for p in (
            mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}),
            mock.patch.object(server, "rule_follow", lambda *a: None),
            mock.patch.dict(server.RUN_ORDER, queue_first=False, next_turn="reports"),
            mock.patch.object(project, "config", return_value=dict(project.config(), run_limit=2, daily_budget=5.0)),
            mock.patch.dict(server.ADV_RUNS, clear=True),
            mock.patch.dict(server.RULE_LIVE, clear=True),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.kept = rules.load()
        self.addCleanup(lambda: rules.change(lambda items: (items.clear(), items.extend(self.kept))))
        rules.change(lambda items: items.clear())
        rules.put("referee", "auto rule", "a.md", "check")
        rules.put("worker", "auto job", "a.md", "do work")
        rules.change(lambda items: [i.update(kind="job") for i in items if i["who"] == "worker"])

    def test_job_cost_survives_retry_and_replay_without_counting_logged_work_twice(self):
        now = time.time()
        with tempfile.TemporaryDirectory(dir=project.ROOT) as folder, \
                mock.patch.object(server.castlib, "LOG_DIR", os.path.join(folder, "log")), \
                mock.patch.object(server.joblib, "DIR", folder), mock.patch("jobkeep.keep"), \
                mock.patch.object(server.usage_resume, "record"), mock.patch.object(server, "arch_wake"):
            item = dict(id="j0000001", kind="job", who="worker", name="Job", status="running", started=now - 60)
            rules.change(lambda items: items.append(item))
            out = os.path.join(folder, "job.jsonl")
            with open(out, "w") as f:
                f.write(json.dumps(dict(type="result", total_cost_usd=2)) + "\n")
            server.job_close(item, out, False, "429 Too Many Requests")
            self.assertEqual(budget.today_cost(folder), 2)
            item.update(usage_resumes=1, started=now - 10)
            server.castlib.log_put(dict(run="task", who="worker", job=item["id"], started=now - 9, ended=now, cost_usd=1))
            for _ in range(2):
                server.job_close(item, out, False, None)
            self.assertEqual(budget.today_cost(folder), 4)
            budget.record_job(item, {"cost_usd": 2}, "done", now + 86400)
            self.assertEqual(budget.today_cost(folder), 4)
            item.update(id="j0000002", parent="j0000001", resume=True, session="same")
            with mock.patch.object(server.joblib, "find", return_value=dict(session="same", cost_usd=1)):
                server.job_close(item, out, False, None)
            self.assertEqual(budget.today_cost(folder), 5)

    def test_unlogged_attempts_pause_until_reconciled(self):
        cfg = {"daily_budget": 5}
        with tempfile.TemporaryDirectory(dir=project.ROOT) as folder, mock.patch.object(server, "STATE", folder), \
                mock.patch.object(server.castlib, "LOG_DIR", os.path.join(folder, "log")), \
                mock.patch.object(server.castlib, "log_put", side_effect=OSError("cannot write log")), \
                mock.patch.object(server.usage_resume, "record"), mock.patch.object(server.subprocess, "run"):
            out = os.path.join(folder, "result.jsonl")
            with open(out, "w") as f:
                f.write(json.dumps(dict(type="result", is_error=True, result="429 Too Many Requests", total_cost_usd=2)) + "\n")
            reviewer, job = rules.load()
            server.job_close(job, out, False, "429 Too Many Requests")
            server.rule_close(reviewer, {}, out, False, "429 Too Many Requests")
            self.assertFalse(budget._PENDING)
            self.assertIn("unlogged", budget.status(cfg, folder)["problem"])
            errors = os.path.join(folder, "unlogged")
            self.assertEqual(len(os.listdir(errors)), 2)
            for name in os.listdir(errors):
                self.assertTrue(budget.status(cfg, folder)["reached"])
                os.unlink(os.path.join(errors, name))
            self.assertFalse(budget.status(cfg, folder)["reached"])

    def test_unlogged_charge_survives_temporary_state_write_failure(self):
        with tempfile.TemporaryDirectory(dir=project.ROOT) as folder:
            with mock.patch.object(server.castlib, "write_atomic", side_effect=OSError("disk full")):
                budget.unlogged(folder, dict(id="j1", who="worker"), 1, time.time())
                self.assertTrue(budget.status({"daily_budget": 5}, folder)["reached"])
            self.assertTrue(budget.status({"daily_budget": 5}, folder)["reached"])
            self.assertFalse(budget._PENDING)

    def test_a_log_change_keeps_the_damage_that_pauses_automatic_work(self):
        now, cast = time.time(), server.castlib
        cfg = {"daily_budget": 10}
        with tempfile.TemporaryDirectory(dir=project.ROOT) as folder, mock.patch.object(cast, "LOG_DIR", os.path.join(folder, "log")):
            good = json.dumps(dict(run="old", who="main", ended=now, cost_usd=1)).encode() + b"\n"
            path = os.path.join(folder, "log", "main.jsonl")
            os.makedirs(os.path.dirname(path))
            for bad in (b"{broken", b"[]", b"\xff\r{", b"[" * 100000):
                with self.subTest(bad=bad[:10]):
                    with open(path, "wb") as f:
                        f.write(good + bad)   # cut off in the middle of its last line
                    cast.log_put(dict(run="new", who="main", ended=now, cost_usd=2))
                    cast.log_change("main", "old", lambda r: dict(r, cost_usd=3))
                    with open(path, "rb") as f:
                        self.assertEqual(f.read().split(b"\n")[1], bad)
                    self.assertEqual([r["cost_usd"] for r in map(json.loads, open(path, "rb").read().split(b"\n")[::2])], [3, 2])
                    self.assertIn("Line 2", budget.status(cfg, folder)["problem"])
            with open(path, "wb") as f:
                f.write(good)
            real = open

            def unreadable(name, *a, **kw):   # not by its mode, which root passes over
                if name == path:
                    raise PermissionError(13, "Permission denied", name)
                return real(name, *a, **kw)
            with mock.patch("builtins.open", unreadable), mock.patch.object(sys, "stderr", io.StringIO()) as said:
                with self.assertRaises(OSError):
                    cast.log_put(dict(run="new", who="main", ended=now))
                self.assertIn("main.jsonl", said.getvalue())
                self.assertTrue(budget.status(cfg, folder)["reached"])
            with open(path, "rb") as f:
                self.assertEqual(f.read(), good)
            os.remove(path)
            cast.log_put(dict(run="new", who="main", ended=now))   # no log yet
            self.assertNotIn("problem", budget.status(cfg, folder))

    def test_rules_tick_pauses_automatic_runs_when_budget_reached_but_owner_chats_unblocked(self):
        reached = {"limit": 5.0, "spent": 5.5, "ratio": 1.1, "warn": True, "reached": True}
        with mock.patch.object(budget, "status", return_value=reached):
            server.rules_tick()
            statuses = [i["status"] for i in rules.load()]
            self.assertEqual(statuses, ["waiting", "waiting"])

            # Owner's direct Archmage chat MUST NOT be blocked
            with mock.patch.dict(server.ARCH_RUN, busy=False), \
                    mock.patch.object(server, "arch_state", return_value={"chat": []}), \
                    mock.patch.object(server.threading.Thread, "start"):
                self.assertIsNone(server.arch_start("owner direct message"))
                self.assertTrue(server.ARCH_RUN["busy"])

            # Owner's direct advisor chat MUST NOT be blocked
            cid = next(iter(server.talkers()))
            with mock.patch.object(server, "adv_thread", return_value=dict(kind="owner")), \
                    mock.patch.object(server.threading.Thread, "start"):
                self.assertIsNone(server.adv_start(cid, "owner-tid", "owner question", owner_chat=True))
                self.assertTrue(server.ADV_RUNS["owner-tid"]["busy"])

        # Once budget is under limit, rules_tick starts queued runs normally
        under = {"limit": 5.0, "spent": 1.0, "ratio": 0.2, "warn": False, "reached": False}
        with mock.patch.object(budget, "status", return_value=under):
            server.rules_tick()
            statuses = [i["status"] for i in rules.load()]
            self.assertEqual(statuses, ["running", "running"])

    def test_budget_stops_automatic_turns_even_when_the_run_limit_is_bypassed(self):
        with mock.patch.object(budget, "today_cost", return_value=5), mock.patch.dict(server.ARCH_RUN, busy=False), \
                mock.patch.object(server, "arch_state", return_value={"chat": []}), \
                mock.patch.object(server.threading.Thread, "start") as start, \
                mock.patch.object(server, "adv_thread", return_value=dict(kind="owner")), \
                mock.patch.object(server.chat, "times") as times:
            for bypass in (True, False):
                project.config.return_value["archmage_bypass"] = bypass
                self.assertFalse(server.arch_reserve("reports"))
                self.assertIn("budget", server.arch_start("automatic", rule=server.RULE_RETURN))
                self.assertIn("budget", server.adv_start(next(iter(server.talkers())), "thread", "ask", consult=True))
                server.chat_tick()
            times.assert_not_called()
            start.assert_not_called()
            self.assertFalse(server.ARCH_RUN["busy"])
            budget.today_cost.return_value = 0
            self.assertTrue(server.arch_reserve("reports"))

    def test_an_automatic_reading_check_waits_at_the_cap(self):
        rd = dict(t=1, reading="pending", script="run.py")
        with mock.patch.object(budget, "today_cost", return_value=5) as cost, mock.patch.object(server, "exp_reading_script", return_value="run.py"), \
                mock.patch.object(server.threading.Thread, "start") as start, mock.patch.object(server, "EXP_SCANS", set()):
            self.assertFalse(server.exp_reading("paid-check", rd))
            start.assert_not_called()
            self.assertEqual(rd["reading"], "pending")   # asked again at the next look
            cost.return_value = 0
            self.assertTrue(server.exp_reading("paid-check", rd))
            start.assert_called_once()

    def test_a_reviewer_retry_waits_when_its_failed_run_reached_the_cap(self):
        with tempfile.TemporaryDirectory(dir=project.ROOT) as folder, mock.patch.object(server, "STATE", folder), \
                mock.patch.object(server.castlib, "LOG_DIR", os.path.join(folder, "log")), mock.patch.object(server.subprocess, "run"):
            item = next(i for i in rules.load() if i["who"] == "referee")
            rules.change(lambda items: items.__setitem__(slice(None), [dict(i, status="running", started=time.time()) for i in items if i["id"] == item["id"]]))
            out = os.path.join(folder, "run.jsonl")
            with open(out, "w") as f:
                f.write(json.dumps(dict(type="result", total_cost_usd=5.5)) + "\n")
            server.rule_close(rules.load()[0], server.castlib.registry()["referee"], out, False, None)
            self.assertEqual([i["status"] for i in rules.load()], ["failed", "waiting"])
            rules.change(lambda items: items[1].update(not_before=0))
            server.rules_tick()
            self.assertEqual(rules.load()[1]["status"], "waiting")

    def test_check_steps_that_spend_wait_at_the_cap(self):
        def check(**kw):
            return dict(dict(id="c1", who="editor", kind="text", round=None, rounds=[]), **kw)
        ended = dict(rounds=[dict(n=1, rule_run="r1")], round=1)
        paid = [check(state="writer"), check(state="second", kind="proof"), check(state="pictures", kind="look"), check(state="hand", kind="look", hand_run="h1"),
                check(state="open", **ended), check(state="open", kind="proof", **ended), check(state="open", kind="look", **ended)]
        free = check(state="again", round=2, rounds=[dict(n=2, rule_run="r2")])
        with mock.patch.object(budget, "today_cost", return_value=5) as cost, mock.patch.object(server, "run_ended", return_value=(True, None)), \
                mock.patch.object(server.threading.Thread, "start") as start, mock.patch.object(server, "CHECK_BUSY", set()) as busy, \
                mock.patch.object(server.checklib, "all_checks") as checks:
            for c in paid:
                with self.subTest(state=c["state"], kind=c["kind"]):
                    checks.return_value, cost.return_value = [c], 5
                    server.checks_tick()
                    start.assert_not_called()
                    self.assertFalse(busy)
                    cost.return_value = 0
                    server.checks_tick()
                    start.assert_called_once()
                    start.reset_mock(); busy.clear()
            checks.return_value, cost.return_value = [free], 5
            server.checks_tick()   # placing a finished rewrite calls no provider
            start.assert_called_once()

    def test_the_writer_stops_between_passages_at_the_cap_and_goes_on_later(self):
        target = os.path.join(project.ROOT, "writer-cap.md")
        with open(target, "w") as f:
            f.write("First passage.\n\nSecond passage.\n")
        self.addCleanup(os.unlink, target)
        c = server.checklib.new("text", who="editor", target="writer-cap.md", page=None, scope="file", because="test", apply=False, tex=False, applied=[], proposed=[], state="writer",
                                passages=[dict(k=k, finding=k, where=w, rule="r", aim="a") for k, w in ((1, "First passage."), (2, "Second passage."))])
        self.addCleanup(lambda: (os.unlink(server.checklib.path(c["id"])), shutil.rmtree(os.path.join(server.checklib.DIR, c["id"]), True)))
        failed = subprocess.CompletedProcess([], 1, "", "no draft")
        with mock.patch.object(budget, "today_cost", side_effect=[0, 5]), mock.patch.object(server, "writer_run", return_value=failed) as run, mock.patch.object(server, "text_close") as close:
            server.text_writer(c["id"])
            run.assert_called_once()
            close.assert_not_called()
            self.assertEqual(server.checklib.load(c["id"])["state"], "writer")
        with mock.patch.object(budget, "today_cost", return_value=0), mock.patch.object(server, "writer_run", return_value=failed) as run, mock.patch.object(server, "text_close") as close:
            server.text_writer(c["id"])
            run.assert_called_once()
            close.assert_called_once()

    def test_the_writer_of_an_automatic_run_waits_at_the_cap_but_an_owner_chat_writes(self):
        import logbook
        q = dict(state=project.STATE, task="Write.")
        done = subprocess.CompletedProcess([], 0, "Draft", "")
        kinds = dict(job=dict(kind="job", who="worker", id="j1"), turn=dict(kind="turn", who="main", id="t1", turn="t1"), thread=dict(kind="thread", who="librarian", id="a1", turn="a1", thread="x"))
        with mock.patch.object(budget, "today_cost", return_value=5), mock.patch.object(server, "writer_run", return_value=done) as run, \
                mock.patch.object(logbook, "caller", side_effect=kinds.get), mock.patch.dict(server.ARCH_RUN, turn="t1", automatic=True), \
                mock.patch.dict(server.ADV_RUNS, x=dict(turn="a1", owner_chat=False)):
            for who in (None, "job", "turn", "thread"):
                with self.subTest(automatic=who):
                    self.assertIn("budget", server.writer_post(q, who).get("error", ""))
            run.assert_not_called()
            self.assertEqual(server.WRITERS["n"], 0)
            server.ARCH_RUN["automatic"] = False
            server.ADV_RUNS["x"]["owner_chat"] = True
            for who in ("turn", "thread"):
                with self.subTest(owner=who):
                    self.assertEqual(server.writer_post(q, who).get("out"), "Draft")

    def test_archmage_turns_record_whether_the_lab_started_them(self):
        with mock.patch.object(budget, "today_cost", return_value=0):
            for source, automatic in (("reports", True), (None, False)):
                with mock.patch.dict(server.ARCH_RUN, busy=False):
                    self.assertTrue(server.arch_reserve(source))
                    self.assertIs(server.ARCH_RUN["automatic"], automatic)

    def test_an_unreadable_cost_log_pauses_automatic_work_only(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(server, "STATE", folder):
            _write_log(folder, "worker", [])
            self.assertFalse(server.budget_paused(project.config()))
            with open(os.path.join(folder, "log", "worker.jsonl"), "w") as f:
                f.write("{not json\n")
            self.assertTrue(server.budget_paused(project.config()))
            out = io.StringIO()
            with redirect_stdout(out), mock.patch.object(server, "_BUDGET_LOGGED", False), mock.patch.object(server, "emit_event") as event:
                server.rules_tick()
            self.assertEqual([i["status"] for i in rules.load()], ["waiting", "waiting"])
            self.assertIn("worker.jsonl", out.getvalue())
            self.assertIn("worker.jsonl", event.call_args.kwargs["problem"])
            with mock.patch.dict(server.ARCH_RUN, busy=False):
                self.assertTrue(server.arch_reserve(None))   # the owner's own message
            self.assertFalse(server.budget_paused(dict(daily_budget=None)))

    def test_herald_passes_news_through_at_the_budget_limit(self):
        news = dict(name="Finished", who="herald", ended=time.time(), say="Results ready")
        with mock.patch.object(budget, "today_cost", return_value=5), mock.patch.object(server, "news_today", return_value=[news]), \
                mock.patch.object(server, "work_file", return_value=[]), mock.patch.object(server, "herald_load", return_value={}), \
                mock.patch.object(server.castlib, "write_atomic") as save, mock.patch.object(server.castlib, "family_problem") as check:
            server.herald_once()
            check.assert_not_called()
            row, = json.loads(save.call_args.args[1]).values()
            self.assertTrue(row["unjudged"])
            self.assertEqual(row["text"], "Results ready")

    def test_api_status_exposes_budget_and_lab_check_notes_daily_budget(self):
        reached = {"limit": 5.0, "spent": 6.0, "ratio": 1.2, "warn": True, "reached": True}
        h = mock.Mock()
        h.local.return_value = True
        h.path = "/api/status"
        h.headers = {}
        with mock.patch.object(budget, "status", return_value=reached):
            server.H.do_GET(h)
        payload = json.loads(h.send.call_args[0][0])
        self.assertIn("budget", payload)
        self.assertTrue(payload["budget"]["reached"])
        self.assertTrue(payload["budget"]["paused"])
        self.assertEqual(payload["budget"]["limit"], 5.0)

        buf = io.StringIO()
        with redirect_stdout(buf):
            server.check()
        self.assertIn("daily_budget is $5.00 USD", buf.getvalue())


class SchedulesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lab-schedules-")
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.lab = os.path.join(self.root, "lab")
        self.state = os.path.join(self.lab, "state")
        os.makedirs(self.state, exist_ok=True)
        self.path = os.path.join(self.lab, "schedules.json")

    def _write_sched(self, data):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_validate_missing_file_is_ok(self):
        entries, problems = schedules.validate(self.path)
        self.assertEqual(entries, [])
        self.assertEqual(problems, [])

    def test_validate_valid_entries_and_malformed_entries(self):
        self._write_sched([
            {"id": "morning-brief", "kind": "briefing", "at": "08:30", "enabled": True},
            {"id": "hourly-check", "kind": "check", "every_hours": 6, "enabled": True},
            {"id": "nightly-audit", "kind": "rule", "at": "23:00", "who": "audit", "request": "Audit recent runs", "enabled": False},
            # Malformed entries:
            {"id": "bad-kind", "kind": "unknown", "every_hours": 1, "enabled": True},
            {"id": "both-timings", "kind": "check", "every_hours": 1, "at": "09:00", "enabled": True},
            {"id": "no-timing", "kind": "check", "enabled": True},
            {"id": "bad-at", "kind": "briefing", "at": "25:99", "enabled": True},
            {"id": "bad-hours", "kind": "check", "every_hours": -2, "enabled": True},
            {"id": "huge-hours", "kind": "check", "every_hours": 10**400},
            {"id": "rule-missing-who", "kind": "rule", "every_hours": 2, "request": "Do something", "enabled": True},
            {"id": "morning-brief", "kind": "briefing", "at": "09:00", "enabled": True},  # duplicate id
            "not-an-object",
        ])
        entries, problems = schedules.validate(self.path)
        self.assertEqual([e["id"] for e in entries], ["morning-brief", "hourly-check", "nightly-audit"])
        self.assertEqual(len(problems), 9, problems)

    def test_validate_non_list_or_broken_json(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{broken json")
        entries, problems = schedules.validate(self.path)
        self.assertEqual(entries, [])
        self.assertEqual(len(problems), 1)

        self._write_sched({"id": "not-a-list"})
        entries, problems = schedules.validate(self.path)
        self.assertEqual(entries, [])
        self.assertEqual(len(problems), 1)

    def test_due_every_hours_and_disabled(self):
        entries = [
            {"id": "s1", "kind": "check", "every_hours": 2.0, "enabled": True},
            {"id": "s2", "kind": "check", "every_hours": 1.0, "enabled": False},
        ]
        t0 = 1700000000.0
        self.assertEqual([e["id"] for e in schedules.due(entries, {}, t0)], ["s1"])
        # 1 hour later: not due yet
        state = {"s1": {"last_run": t0}}
        self.assertEqual(schedules.due(entries, state, t0 + 3600), [])
        # 2 hours later: due again
        self.assertEqual([e["id"] for e in schedules.due(entries, state, t0 + 7200)], ["s1"])

    def test_due_at_hh_mm_and_no_double_fire_across_restart(self):
        # Construct deterministic local timestamps for 2026-06-15
        t_0759 = time.mktime((2026, 6, 15, 7, 59, 0, 0, 0, -1))
        t_0800 = time.mktime((2026, 6, 15, 8, 0, 0, 0, 0, -1))
        t_0805 = time.mktime((2026, 6, 15, 8, 5, 0, 0, 0, -1))
        t_next_day_0801 = time.mktime((2026, 6, 16, 8, 1, 0, 0, 0, -1))

        self._write_sched([{"id": "daily-brief", "kind": "briefing", "at": "08:00", "enabled": True}])
        called = []
        handlers = {"briefing": lambda e: called.append(e["id"])}

        # Before 08:00: nothing fires
        r0 = schedules.tick(self.root, self.state, cfg={"daily_budget": None}, now=t_0759, handlers=handlers)
        self.assertEqual(r0["triggered"], [])
        self.assertEqual(called, [])

        # At 08:00: fires once and persists state atomically
        r1 = schedules.tick(self.root, self.state, cfg={"daily_budget": None}, now=t_0800, handlers=handlers)
        self.assertEqual(r1["triggered"], ["daily-brief"])
        self.assertEqual(called, ["daily-brief"])
        self.assertTrue(os.path.isfile(os.path.join(self.state, "schedules_state.json")))

        # Simulated restart at 08:05 (reloading state from disk): must NOT double-fire
        r2 = schedules.tick(self.root, self.state, cfg={"daily_budget": None}, now=t_0805, handlers=handlers)
        self.assertEqual(r2["triggered"], [])
        self.assertEqual(called, ["daily-brief"])

        # Next day at 08:01: fires again
        r3 = schedules.tick(self.root, self.state, cfg={"daily_budget": None}, now=t_next_day_0801, handlers=handlers)
        self.assertEqual(r3["triggered"], ["daily-brief"])
        self.assertEqual(called, ["daily-brief", "daily-brief"])

    def test_damaged_history_does_not_replay_work_on_restart(self):
        self._write_sched([dict(id="daily", kind="briefing", every_hours=24)])
        path = os.path.join(self.state, schedules.STATE_FILE)
        called = []

        def tick(now=1000):
            return schedules.tick(self.root, self.state, cfg={}, now=now, handlers={"briefing": called.append})

        for raw in ('{"daily":', '[]', '{"daily":{"last_run":false}}', '{"daily":' + '9' * 400 + '}'):
            with open(path, "w") as f:
                f.write(raw)
            self.assertIn(schedules.STATE_FILE, tick()["problems"][0])
            with open(path) as f:
                self.assertEqual(f.read(), raw)
        os.unlink(path)
        os.mkfifo(path)
        self.assertIn(schedules.STATE_FILE, tick()["problems"][0])
        schedules.save_state(self.state, {"daily": 900})
        self.assertEqual(tick()["triggered"], [])
        self.assertEqual(called, [])
        self.assertEqual(tick(900 + 86400)["triggered"], ["daily"])

    def test_a_busy_briefing_stays_due_and_is_not_reported_as_fired(self):
        self._write_sched([dict(id="brief", kind="briefing", every_hours=1)])
        with mock.patch.object(server, "STATE", self.state), mock.patch.object(project, "LAB", self.lab), mock.patch.object(project, "config", return_value={}), \
                mock.patch.object(server, "emit_event") as event, mock.patch.object(server.threading.Thread, "start") as start, \
                mock.patch.dict(server.CHAT_BUSY, briefing=True):
            server.schedules_tick()
            start.assert_not_called()
            event.assert_not_called()
            self.assertEqual(schedules.load_state(self.state), {})
            server.CHAT_BUSY["briefing"] = False
            server.schedules_tick()
            start.assert_called_once()
            event.assert_called_once_with("schedule_fired", id="brief")
            self.assertIn("brief", schedules.load_state(self.state))

    def test_a_failed_handler_stays_due_and_does_not_stop_the_others(self):
        self._write_sched([dict(id=i, kind=k, every_hours=1) for i, k in (("brief", "briefing"), ("check", "check"))])
        handlers = dict(briefing=mock.Mock(side_effect=RuntimeError("no thread")), check=mock.Mock(return_value=0))   # 0 is not a refusal
        got = schedules.tick(self.root, self.state, cfg={}, now=1000, handlers=handlers)
        self.assertEqual(got["triggered"], ["check"])
        self.assertIn("no thread", got["problems"][0])
        self.assertEqual(list(schedules.load_state(self.state)), ["check"])

    def test_no_handler_starts_when_the_history_cannot_be_written(self):
        self._write_sched([dict(id="brief", kind="briefing", every_hours=1)])
        handler = mock.Mock()
        with mock.patch.object(schedules, "save_state", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                schedules.tick(self.root, self.state, cfg={}, now=1000, handlers=dict(briefing=handler))
        handler.assert_not_called()   # started again at every look otherwise

    def _saves(self, *fail):
        """save_state with the given calls (1 is the first) failing."""
        calls, real = [], schedules.save_state

        def save(*args):
            calls.append(args)
            if len(calls) in fail:
                raise OSError("disk full")
            real(*args)
        return mock.patch.object(schedules, "save_state", side_effect=save)

    def test_started_work_is_not_repeated_when_the_second_save_fails(self):
        self._write_sched([dict(id="brief", kind="briefing", every_hours=1)])
        called = []

        def tick(now):
            return schedules.tick(self.root, self.state, cfg={}, now=now, handlers={"briefing": called.append})
        with self._saves(2):
            with suppress(OSError):
                tick(1000)
        tick(1030)   # the thread has ended by now, or the Lab started again
        self.assertEqual(len(called), 1)
        self.assertEqual(tick(1000 + 3600)["triggered"], ["brief"])
        self.assertEqual(len(called), 2)

    def test_work_that_was_not_taken_stays_due_when_the_second_save_fails(self):
        self._write_sched([dict(id="brief", kind="briefing", every_hours=1)])
        for refusal in (dict(return_value=False), dict(side_effect=RuntimeError("no thread"))):
            schedules.save_state(self.state, {"brief": dict(last_run=100, kind="briefing")})
            with self._saves(2):
                with suppress(OSError):
                    schedules.tick(self.root, self.state, cfg={}, now=5000, handlers=dict(briefing=mock.Mock(**refusal)))
            handler = mock.Mock()
            self.assertEqual(schedules.tick(self.root, self.state, cfg={}, now=5030, handlers=dict(briefing=handler))["triggered"], ["brief"])
            handler.assert_called_once()
            self.assertEqual(schedules.load_state(self.state)["brief"]["last_run"], 5030)

    def _server(self):
        """The server's own look at this schedule, with its News kept in a list."""
        told = []
        for p in (mock.patch.object(server, "STATE", self.state), mock.patch.object(project, "LAB", self.lab), mock.patch.object(project, "config", return_value={}),
                  mock.patch.object(server, "emit_event"), mock.patch.object(server, "news_add", side_effect=lambda where, text: told.append(text)), mock.patch.dict(server.SCHEDULE_TOLD, clear=True)):
            p.start(); self.addCleanup(p.stop)
        return told

    def test_a_scheduled_check_runs_off_the_loop_one_at_a_time_and_tells_its_result_once(self):
        self._write_sched([dict(id="check", kind="check", every_hours=1)])
        told, gate, began = self._server(), threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        def slow():
            began.set()
            gate.wait(10)
            return 2

        def finished():
            for t in threading.enumerate():
                if t.name == "scheduled check":
                    t.join(10)
        with mock.patch.object(server, "check", side_effect=slow) as check:
            server.schedules_tick()   # returns while the check still runs
            self.assertTrue(began.wait(10))
            self.assertEqual(told, [])
            schedules.save_state(self.state, {})
            server.schedules_tick()   # due again, and the first one still runs
            self.assertEqual(check.call_count, 1)
            self.assertEqual(schedules.load_state(self.state), {})
            gate.set()
            finished()
            self.assertEqual(len(told), 1)
            self.assertIn("2 problems", told[0])
            server.schedules_tick()
            finished()
            self.assertEqual((check.call_count, len(told)), (2, 1))   # the same result is not told again
            check.side_effect = SystemExit("broken")
            schedules.save_state(self.state, {})
            server.schedules_tick()
            finished()
            self.assertIn("broken", told[1])
            self.assertFalse(server.CHAT_BUSY["check"])

    def test_a_thread_that_cannot_start_frees_its_place(self):
        self._write_sched([dict(id=i, kind=k, every_hours=1) for i, k in (("brief", "briefing"), ("check", "check"))])
        told = self._server()
        with mock.patch.dict(server.CHAT_BUSY), mock.patch.object(server.threading.Thread, "start", side_effect=[RuntimeError("no thread"), RuntimeError("no thread"), None, None]) as start:
            server.schedules_tick()
            self.assertEqual(schedules.load_state(self.state), {})
            self.assertIn("no thread", told[0])
            self.assertEqual((server.CHAT_BUSY["briefing"], server.CHAT_BUSY["check"]), (False, False))
            server.schedules_tick()
            self.assertEqual(start.call_count, 4)
            self.assertEqual(sorted(schedules.load_state(self.state)), ["brief", "check"])

    def test_a_daily_thread_that_cannot_start_frees_its_place(self):   # the same flag, set by the Chatelaine's day
        day = dict(morning=dict(day="d", run=None), evening=None, briefing=None)
        with mock.patch.dict(server.CHAT_BUSY), mock.patch.object(project, "config", return_value={}), mock.patch.object(server.chat, "times", return_value=((0, 0), (0, 0))), \
                mock.patch.object(server.chat, "today", return_value="d"), mock.patch.object(server.chat, "load", side_effect=lambda: dict(day)), mock.patch.object(server, "run_ended", return_value=(True, None)), \
                mock.patch.object(server.threading.Thread, "start", side_effect=RuntimeError("no thread")):
            for key in ("briefing", "log"):
                with self.assertRaises(RuntimeError):
                    server.chat_tick()
                self.assertFalse(server.CHAT_BUSY[key], key)
                day["briefing"] = dict(day="d")   # the next look is at the evening log

    def test_a_problem_of_the_schedules_is_told_once_until_it_changes(self):
        told = self._server()
        with open(self.path, "w") as f:
            f.write("{broken")
        for _ in range(3):
            server.schedules_tick()
        self.assertEqual(len(told), 1)
        self.assertIn("schedules.json", told[0])
        self._write_sched([])
        server.schedules_tick()
        self.assertEqual(len(told), 1)
        with open(self.path, "w") as f:
            f.write("{broken")
        server.schedules_tick()
        self.assertEqual(len(told), 2)   # it came back
        self._write_sched([dict(id="brief", kind="briefing", every_hours=1)])
        with mock.patch.object(schedules, "save_state", side_effect=OSError("disk full")):
            for _ in range(2):
                with self.assertRaises(OSError):
                    server.schedules_tick()
        self.assertEqual(len(told), 3)
        self.assertIn("disk full", told[2])

    def test_different_schedules_with_the_same_reviewer_and_reason_both_queue(self):
        self._write_sched([dict(id=sid, kind="rule", every_hours=1, who="audit", because="weekly", request=sid)
                           for sid in ("first", "second")])
        with tempfile.TemporaryDirectory(dir=project.ROOT) as folder, mock.patch.object(rules, "FILE", os.path.join(folder, "rules.json")):
            result = schedules.tick(self.root, self.state, cfg={}, now=1000)
            self.assertEqual(result["triggered"], ["first", "second"])
            self.assertEqual([i["request"] for i in rules.load()], ["first", "second"])

    def test_failed_rule_enqueue_remains_due(self):
        self._write_sched([dict(id="audit", kind="rule", every_hours=1, who="audit", request="Check")])
        with mock.patch.object(rules, "put", side_effect=OSError("queue unavailable")):
            result = schedules.tick(self.root, self.state, cfg={}, now=1000)
        self.assertEqual(result["triggered"], [])
        self.assertEqual(schedules.load_state(self.state), {})

    def test_restart_after_enqueue_before_history_save_does_not_repeat_a_finished_rule(self):
        self._write_sched([dict(id="audit", kind="rule", every_hours=1, who="audit", request="Check")])
        with tempfile.TemporaryDirectory(dir=project.ROOT) as folder, \
                mock.patch.object(rules, "FILE", os.path.join(folder, "rules.json")), \
                mock.patch.object(server, "STATE", self.state), mock.patch.object(project, "LAB", self.lab), \
                mock.patch.object(project, "config", return_value={}), mock.patch.object(server, "emit_event") as event, \
                mock.patch.object(server, "news_add"):
            with mock.patch.object(schedules, "save_state", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    server.schedules_tick()
            self.assertEqual(len(rules.load()), 1)
            rules.change(lambda items: items[0].update(status="done"))
            server.schedules_tick()
            self.assertEqual(len(rules.load()), 1)
            event.assert_not_called()
            last = schedules.load_state(self.state)["audit"]["last_run"]
            result = schedules.tick(self.root, self.state, cfg={}, now=last + 3600)
            self.assertEqual(result["triggered"], ["audit"])
            self.assertEqual(len(rules.load()), 2)

    def test_tick_respects_daily_budget_hard_stop(self):
        t0 = time.mktime((2026, 6, 15, 10, 0, 0, 0, 0, -1))
        _write_log(self.state, "main", [{"ended": t0, "cost_usd": 12.0}])
        self._write_sched([{"id": "hourly-check", "kind": "check", "every_hours": 1, "enabled": True}])

        called = []
        handlers = {"check": lambda e: called.append(e["id"])}

        # Budget reached -> paused, handler not called, state not advanced
        res = schedules.tick(self.root, self.state, cfg={"daily_budget": 10.0}, now=t0, handlers=handlers)
        self.assertTrue(res["paused_by_budget"])
        self.assertEqual(res["triggered"], [])
        self.assertEqual(called, [])
        self.assertEqual(schedules.load_state(self.state), {})

        # Budget raised -> now fires
        res2 = schedules.tick(self.root, self.state, cfg={"daily_budget": 20.0}, now=t0, handlers=handlers)
        self.assertFalse(res2["paused_by_budget"])
        self.assertEqual(res2["triggered"], ["hourly-check"])
        self.assertEqual(called, ["hourly-check"])

    def test_lab_check_reports_malformed_schedules(self):
        sched_path = os.path.join(project.LAB, "schedules.json")
        self.addCleanup(lambda: os.path.exists(sched_path) and os.unlink(sched_path))
        with open(sched_path, "w", encoding="utf-8") as f:
            json.dump([{"id": "bad", "kind": "nope", "every_hours": 1, "enabled": True}], f)
        buf = io.StringIO()
        with redirect_stdout(buf):
            bad = server.check()
        self.assertGreaterEqual(bad, 1)
        self.assertIn("schedules.json", buf.getvalue())
        self.assertIn("bad", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
