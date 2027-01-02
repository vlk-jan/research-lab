"""Tests for Phase 2 usage-limit detection, reset parsing, persistence, and automatic resume.

    PYTHONPATH=tests python3 -m unittest tests/test_usage_resume.py
"""
import atexit
import contextlib
from datetime import datetime, timezone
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
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:
    TMP = tempfile.mkdtemp(prefix="lab-test-usage-resume-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import project  # noqa: E402
import rules  # noqa: E402
import server  # noqa: E402
import usage_resume  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")


class UsageLimitDetectionTests(unittest.TestCase):
    def test_detects_claude_codex_gemini_limit_messages(self):
        positives = [
            "You've hit your usage limit. Resets in 2 hours.",
            "5-hour limit reached · resets at 2026-06-15T14:00:00Z",
            "Weekly limit reached",
            "Out of extra usage",
            "rate_limit_error: Too many requests",
            "Error 429: Rate limit exceeded, try again in 30s",
            "You exceeded your current quota, please check your plan.",
            "insufficient_quota",
            "RESOURCE_EXHAUSTED: Quota exceeded for quota metric",
            "Gemini API quota exhausted",
            "HTTP 429 Too Many Requests",
        ]
        for msg in positives:
            with self.subTest(msg=msg):
                self.assertTrue(usage_resume.is_usage_limit(msg))

    def test_ignores_non_limit_messages(self):
        negatives = [
            None,
            "",
            "   ",
            "SyntaxError: invalid syntax",
            "context length exceeded for model",
            "maximum token limit for prompt",
            "FileNotFoundError: no such file",
            "Process exited with status 1",
        ]
        for msg in negatives:
            with self.subTest(msg=msg):
                self.assertFalse(usage_resume.is_usage_limit(msg))


class ParseResetAtTests(unittest.TestCase):
    def test_claude_and_codex_clock_messages(self):
        now = datetime(2026, 6, 15, 13).timestamp()
        for message, hour, minute in (
            ("You've hit your limit · resets 2pm", 14, 0),
            ("You've hit your session limit · resets 3:45pm", 15, 45),
            ("You've hit your usage limit. Upgrade to Pro, or try again at 2:07 PM.", 14, 7),
        ):
            self.assertTrue(usage_resume.is_usage_limit(message))
            self.assertEqual(usage_resume.parse_reset_at(message, now), datetime(2026, 6, 15, hour, minute).timestamp())
        utc = datetime(2026, 6, 15, 21, 30, tzinfo=timezone.utc).timestamp()
        self.assertEqual(usage_resume.parse_reset_at("resets 12am (Europe/Prague)", utc), utc + 1800)
        for message in ("resets 1pm", "resets 1:60pm", "resets 14pm", "resets 2pm (Unknown/Zone)"):
            self.assertEqual(usage_resume.parse_reset_at(message, now), now + usage_resume.DEFAULT_COOLDOWN)

    def test_dst_and_malformed_clock_zones(self):
        message = "resets 2:30am (Europe/Prague)"
        # 02:30 happens twice. At 02:45 summer time the next occurrence is 45 minutes away.
        autumn = datetime(2026, 10, 25, 0, 45, tzinfo=timezone.utc).timestamp()
        self.assertEqual(usage_resume.parse_reset_at(message, autumn), autumn + 2700)
        # 02:30 does not exist when Prague switches to summer time.
        spring = datetime(2026, 3, 29, 0, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(usage_resume.parse_reset_at(message, spring), spring + usage_resume.DEFAULT_COOLDOWN)
        now = datetime(2026, 6, 15, 13).timestamp()
        for suffix in ("(Europe/Prague", "(Bad Zone)", "(../../foo)", "()"):
            with self.subTest(suffix=suffix):
                self.assertEqual(usage_resume.parse_reset_at("resets 2pm " + suffix, now), now + usage_resume.DEFAULT_COOLDOWN)

    def test_iso_timestamp_utc_and_offset(self):
        now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc).timestamp()
        target = datetime(2026, 6, 15, 14, 30, 0, tzinfo=timezone.utc).timestamp()

        got_utc = usage_resume.parse_reset_at("Usage limit reached. Resets at 2026-06-15T14:30:00Z", now=now)
        self.assertAlmostEqual(got_utc, target, places=3)

        got_off = usage_resume.parse_reset_at("Resets at 2026-06-15T16:30:00+02:00", now=now)
        self.assertAlmostEqual(got_off, target, places=3)

    def test_unix_epoch_seconds_and_millis(self):
        now = 1780000000.0
        target = 1780003600.0
        self.assertAlmostEqual(usage_resume.parse_reset_at('{"resetsAt": 1780003600}', now=now), target, places=3)
        self.assertAlmostEqual(usage_resume.parse_reset_at("resets_at=1780003600000", now=now), target, places=3)

    def test_relative_durations(self):
        now = 10000.0
        self.assertAlmostEqual(usage_resume.parse_reset_at("Resets in 20 minutes", now=now), now + 1200.0, places=3)
        self.assertAlmostEqual(usage_resume.parse_reset_at("Resets in 2 hours", now=now), now + 7200.0, places=3)
        self.assertAlmostEqual(usage_resume.parse_reset_at("Resets in 1 hour 30 minutes", now=now), now + 5400.0, places=3)
        self.assertEqual(usage_resume.parse_reset_at("Resets in 2h49m25s.", now=now), now + 10165)
        self.assertAlmostEqual(usage_resume.parse_reset_at("Rate limit exceeded, try again in 45s", now=now), now + 45.0, places=3)
        self.assertAlmostEqual(usage_resume.parse_reset_at("429 Too Many Requests. Retry-After: 120", now=now), now + 120.0, places=3)

    def test_retry_after_http_date(self):
        now = datetime(2026, 6, 15, 13, tzinfo=timezone.utc).timestamp()
        for value, delay in (
            ("Mon, 15 Jun 2026 14:30:00 GMT", 5400),
            ("Mon, 15 Jun 2026 12:00:00 GMT", usage_resume.DEFAULT_COOLDOWN),
            ("Mon, 31 Jun 2026 14:30:00 GMT", usage_resume.DEFAULT_COOLDOWN),
            ("Mon, 29 Jun 2026 14:30:00 GMT", usage_resume.MAX_COOLDOWN),
        ):
            with self.subTest(value=value):
                message = f"HTTP 429 Too Many Requests\r\nretry-after: {value}\r\n"
                self.assertEqual(usage_resume.parse_reset_at(message, now), now + delay)

    def test_relative_units_are_complete(self):
        now = 10000.0
        for message, delay in (
            ("Rate limit exceeded, try again in 500ms", 0.5),
            ("Retry after 1s250ms", 1.25),
            ("Resets in 1 day, 2 hours and 4 minutes", 93840),
            ("Resets in 8d", usage_resume.MAX_COOLDOWN),
            ("Wait for 5 messages", usage_resume.DEFAULT_COOLDOWN),
            ("Try again in 2 months", usage_resume.DEFAULT_COOLDOWN),
        ):
            with self.subTest(message=message):
                self.assertEqual(usage_resume.parse_reset_at(message, now), now + delay)

    def test_fallback_and_upper_bound(self):
        now = 10000.0
        self.assertAlmostEqual(usage_resume.parse_reset_at("Out of extra usage", now=now), now + usage_resume.DEFAULT_COOLDOWN, places=3)
        self.assertAlmostEqual(usage_resume.parse_reset_at("", now=now), now + usage_resume.DEFAULT_COOLDOWN, places=3)
        self.assertAlmostEqual(usage_resume.parse_reset_at(None, now=now), now + usage_resume.DEFAULT_COOLDOWN, places=3)
        # Past timestamp falls back to safe default cooldown
        self.assertAlmostEqual(
            usage_resume.parse_reset_at("Resets at 2020-01-01T00:00:00Z", now=1780000000.0),
            1780000000.0 + usage_resume.DEFAULT_COOLDOWN,
            places=3,
        )
        # Absurdly far-future timestamp is capped
        far = usage_resume.parse_reset_at("Resets at 2099-01-01T00:00:00Z", now=now)
        self.assertAlmostEqual(far, now + usage_resume.MAX_COOLDOWN, places=3)


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lab-usage-state-")
        self.addCleanup(self.tmp.cleanup)
        self.state = self.tmp.name

    def test_record_active_blocked_until_and_clear_expired(self):
        now = 1780000000.0
        usage_resume.record(self.state, "claude", now + 600, reason="5-hour limit", now=now)
        usage_resume.record(self.state, "chatgpt", now + 1200, reason="429 rate limit", now=now)

        act = usage_resume.active(self.state, now=now)
        self.assertEqual(set(act.keys()), {"claude", "chatgpt"})
        self.assertAlmostEqual(act["claude"]["reset_at"], now + 600)
        self.assertAlmostEqual(act["claude"]["remaining_s"], 600.0)
        self.assertAlmostEqual(usage_resume.blocked_until(self.state, "claude", now=now), now + 600)
        self.assertIsNone(usage_resume.blocked_until(self.state, "gemini", now=now))

        # Advance past claude's reset_at, before chatgpt's
        later = now + 700
        self.assertIsNone(usage_resume.blocked_until(self.state, "claude", now=later))
        self.assertAlmostEqual(usage_resume.blocked_until(self.state, "chatgpt", now=later), now + 1200)
        self.assertEqual(list(usage_resume.active(self.state, now=later).keys()), ["chatgpt"])

        cleared = usage_resume.clear_expired(self.state, now=later)
        self.assertEqual(cleared, ["claude"])
        with open(os.path.join(self.state, usage_resume.STATE_FILE), encoding="utf-8") as f:
            on_disk = json.load(f)
        self.assertEqual(list(on_disk.keys()), ["chatgpt"])

    def test_malformed_file_is_ignored_gracefully(self):
        path = os.path.join(self.state, usage_resume.STATE_FILE)
        with open(path, "w", encoding="utf-8") as f:
            f.write("{broken json")
        self.assertEqual(usage_resume.active(self.state, now=1000.0), {})
        self.assertIsNone(usage_resume.blocked_until(self.state, "claude", now=1000.0))

        with open(path, "w", encoding="utf-8") as f:
            json.dump({"claude": {"reset_at": 10**400}, "gemini": {"reset_at": 1e100}}, f)
        self.assertEqual(usage_resume.active(self.state, now=1000.0), {})

        with open(path, "w", encoding="utf-8") as f:
            json.dump(["not", "a", "dict"], f)
        self.assertEqual(usage_resume.active(self.state, now=1000.0), {})

    def test_symlink_is_not_followed(self):
        victim = os.path.join(self.state, "victim.json")
        with open(victim, "w", encoding="utf-8") as f:
            json.dump({"claude": {"reset_at": 9999999999.0, "reason": "injected"}}, f)
        link = os.path.join(self.state, usage_resume.STATE_FILE)
        os.symlink(victim, link)

        self.assertEqual(usage_resume.active(self.state, now=1000.0), {})
        self.assertIsNone(usage_resume.blocked_until(self.state, "claude", now=1000.0))
        with self.assertRaises(OSError):
            usage_resume.record(self.state, "claude", 2000.0, reason="test", now=1000.0)


class ServerUsageResumeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.pause_file = os.path.join(server.STATE, usage_resume.STATE_FILE)
        self._clear_pause_file()
        self.addCleanup(self._clear_pause_file)

        for p in (
            mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}),
            mock.patch.object(server, "rule_follow", lambda *a: None),
            mock.patch.dict(server.RUN_ORDER, queue_first=False, next_turn="reports"),
            mock.patch.object(project, "config", return_value=dict(project.config(), run_limit=2, daily_budget=None)),
            mock.patch.dict(server.ADV_RUNS, clear=True),
            mock.patch.dict(server.RULE_LIVE, clear=True),
        ):
            p.start()
            self.addCleanup(p.stop)

        self.kept = rules.load()
        self.addCleanup(lambda: rules.change(lambda items: (items.clear(), items.extend(self.kept))))
        rules.change(lambda items: items.clear())

    def _clear_pause_file(self):
        for fn in (usage_resume.STATE_FILE, usage_resume.LOCK_FILE):
            p = os.path.join(server.STATE, fn)
            if os.path.exists(p) or os.path.islink(p):
                os.unlink(p)

    def test_rule_close_holds_rate_limited_item_with_not_before_and_records_pause(self):
        item = rules.put("referee", "check", "a.md", "review it")
        rules.change(lambda items: [i.update(status="running", started=1000.0) for i in items if i["id"] == item["id"]])
        item = next(i for i in rules.load() if i["id"] == item["id"])
        c = server.castlib.registry().get("referee") or {"id": "referee", "name": "Referee", "kind": "reviewer"}

        out_dir = tempfile.TemporaryDirectory(prefix="lab-rule-out-")
        self.addCleanup(out_dir.cleanup)
        out = os.path.join(out_dir.name, item["id"] + ".jsonl")
        open(out, "w", encoding="utf-8").close()
        with open(out + ".err", "w", encoding="utf-8") as f:
            f.write("Error: You've hit your usage limit. Resets in 30 minutes.\n")

        now = 1780000000.0
        with mock.patch.object(server.time, "time", return_value=now):
            server.rule_close(item, c, out, timeout=False, err="You've hit your usage limit. Resets in 30 minutes.")

        all_items = rules.load()
        # No duplicate immediate retry entry was spawned
        self.assertEqual(len(all_items), 1)
        held = all_items[0]
        self.assertEqual(held["status"], "waiting")
        self.assertAlmostEqual(held["not_before"], now + 1800.0, places=3)
        self.assertEqual(held["usage_resumes"], 1)
        self.assertIn("usage limit", held["note"])

        # Provider pause persisted in state/usage_limits.json
        self.assertAlmostEqual(usage_resume.blocked_until(server.STATE, "claude", now=now), now + 1800.0, places=3)

    def test_an_answer_that_mentions_a_limit_pauses_nobody(self):
        """Only the error channels of the provider count: the reviewer speaks of limits, and gave no ruling."""
        says = "The client does not handle HTTP 429: the API's rate limit exceeded, resets in 6 days."
        with tempfile.TemporaryDirectory(dir=project.STATE) as folder, mock.patch.object(server, "arch_wake"), mock.patch.object(server.subprocess, "run"):
            out = os.path.join(folder, "run.jsonl")
            with open(out, "w", encoding="utf-8") as f:
                f.write(json.dumps(dict(type="result", result=says)) + "\n")
            item = rules.put("referee", "check", "a.md", "review it")
            server.rule_close(item, server.castlib.registry()["referee"], out, False, None)
            self.assertEqual(usage_resume.reported(server.STATE), {})
            closed, again = rules.load()   # an ordinary failure: tried once more
            self.assertEqual((closed["status"], again["retry_of"]), ("failed", item["id"]))
            self.assertIn("rate limit", closed["note"])
            job = dict(id="j0000044", kind="job", who="worker", name="job", status="running")
            rules.change(lambda items: (items.clear(), items.append(job)))
            with open(out, "w", encoding="utf-8") as f:
                f.write(json.dumps(dict(type="result", result=says)) + "\n")
            server.job_close(job, out, False, "the process ended")
            self.assertEqual(usage_resume.reported(server.STATE), {})
            self.assertEqual(rules.load()[0]["status"], "failed")
            with open(out, "w", encoding="utf-8") as f:   # the same words as the provider's error do pause it
                f.write(json.dumps(dict(type="result", is_error=True, result="Rate limit exceeded, resets in 2 hours")) + "\n")
            server.job_close(job, out, False, None)
            self.assertEqual(list(usage_resume.reported(server.STATE)), ["claude"])

    def test_a_held_rule_run_logs_the_usage_of_each_attempt(self):
        with tempfile.TemporaryDirectory(dir=project.STATE) as folder, mock.patch.object(server.castlib, "LOG_DIR", os.path.join(folder, "log")), \
                mock.patch.object(server.subprocess, "run"):
            out = os.path.join(folder, "run.jsonl")
            item = rules.put("referee", "check", "a.md", "review it")
            event = dict(type="result", is_error=True, result="You've hit your usage limit. Resets in 2 hours.", total_cost_usd=1.5, usage=dict(input_tokens=70, output_tokens=7))
            for attempt in (1, 2):
                with open(out, "w", encoding="utf-8") as f:
                    f.write(json.dumps(event) + "\n")
                rules.change(lambda items: items[0].update(status="running", started=time.time()))
                item, = rules.load()
                for _ in range(2):   # a close repeated after a crash replaces its own row
                    server.rule_close(item, server.castlib.registry()["referee"], out, False, None)
                self.assertEqual(rules.load()[0]["status"], "waiting")
                rows = server.castlib.log_read("referee")
                self.assertEqual([(r["tokens_in"], r["tokens_out"], r["cost_usd"]) for r in rows], [(70, 7, 1.5)] * attempt)
                self.assertEqual(server.budget.today_cost(folder), 1.5 * attempt)
            # the next attempt dies before the reviewer opens its entry: no held row is taken for its review
            with open(out, "w", encoding="utf-8") as f:
                f.write(json.dumps(dict(type="result", result="", total_cost_usd=0.5)) + "\n")
            item, = rules.load()
            server.rule_close(item, server.castlib.registry()["referee"], out, False, None)
            self.assertEqual(rules.load()[0]["status"], "failed")
            self.assertEqual(server.budget.today_cost(folder), 3.5)

    def test_restart_resumes_a_clock_hold_once(self):
        item = rules.put("referee", "check", "a.md", "review it")
        now = datetime(2026, 6, 15, 13).timestamp()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(server.time, "time", return_value=now):
            server.rule_close(item, {}, os.path.join(folder, "run"), False, "You've hit your limit · resets 2pm")
        reset = datetime(2026, 6, 15, 14).timestamp()
        self.assertEqual(usage_resume.blocked_until(server.STATE, "claude", now), reset)
        # A fresh server process has only persisted queue and pause data.
        code = """
import server, sys
from unittest import mock
with mock.patch.object(server.threading, 'Thread') as thread, mock.patch.object(server.time, 'time') as clock:
    clock.return_value = float(sys.argv[1]) - 1
    server.rules_tick()
    thread.assert_not_called()
    clock.return_value += 1
    server.rules_tick()
    server.rules_tick()
    thread.assert_called_once()
"""
        subprocess.run([sys.executable, "-c", code, str(reset)], cwd=os.path.join(APP, "app"),
                       env=dict(os.environ, LAB_DIR=project.LAB), check=True)
        resumed, = rules.load()
        self.assertEqual((resumed["id"], resumed["status"], resumed["usage_resumes"]), (item["id"], "running", 1))

    def test_rule_close_fails_permanently_after_max_resumes(self):
        item = rules.put("referee", "check", "a.md", "review it")
        rules.change(lambda items: [
            i.update(status="running", started=1000.0, usage_resumes=usage_resume.MAX_RESUMES)
            for i in items if i["id"] == item["id"]
        ])
        item = next(i for i in rules.load() if i["id"] == item["id"])
        c = server.castlib.registry().get("referee") or {"id": "referee", "name": "Referee", "kind": "reviewer"}

        out_dir = tempfile.TemporaryDirectory(prefix="lab-rule-out-")
        self.addCleanup(out_dir.cleanup)
        out = os.path.join(out_dir.name, item["id"] + ".jsonl")
        open(out, "w", encoding="utf-8").close()

        now = 1780000000.0
        with mock.patch.object(server.time, "time", return_value=now), \
                mock.patch.object(server.subprocess, "run"):
            server.rule_close(item, c, out, timeout=False, err="Rate limit exceeded, try again in 60s")

        all_items = rules.load()
        self.assertEqual(len(all_items), 1)
        self.assertEqual(all_items[0]["status"], "failed")
        self.assertIn("maximum", all_items[0]["note"])

    def test_job_stops_after_three_resumes_and_reports_the_limit(self):
        item = dict(id="j0000042", kind="job", who="worker", name="job", status="running")
        rules.change(lambda items: items.append(item))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(server, "arch_wake") as wake:
            out = os.path.join(folder, "job.jsonl")
            for count in range(4):
                server.job_close(item, out, False, "429 Too Many Requests. Retry-After: 60")
                item, = rules.load()
                if count < 3:
                    self.assertEqual((item["status"], item["usage_resumes"]), ("waiting", count + 1))
                    wake.assert_not_called()
                    with mock.patch.object(server.time, "time", return_value=item["not_before"] + 1):
                        server.rules_tick()
                    item, = rules.load()
                    self.assertEqual(item["status"], "running")
            self.assertEqual(item["status"], "failed")
            self.assertIn("maximum of 3", item["note"])
            wake.assert_called_once()

    def test_a_limit_without_a_reset_time_does_not_use_up_the_resumes(self):
        item = dict(id="j0000045", kind="job", who="worker", name="job", status="running")
        rules.change(lambda items: items.append(item))
        with tempfile.TemporaryDirectory(dir=project.STATE) as folder, mock.patch.object(server, "arch_wake"):
            out = os.path.join(folder, "job.jsonl")
            for count in range(1, 6):   # refused at the start, as on a weekly limit whose reset the Lab cannot read
                server.job_close(item, out, False, "You've hit your weekly limit")
                item, = rules.load()
                self.assertEqual((item["status"], item["usage_waits"], item.get("usage_resumes")), ("waiting", count, None))
            self.assertEqual(usage_resume.attempt(item), "0-5")
            review = rules.put("referee", "check", "a.md", "review it")
            for usage, counted in ((dict(input_tokens=0, output_tokens=0), "usage_waits"), (dict(input_tokens=70, output_tokens=0), "usage_resumes")):
                with open(out, "w", encoding="utf-8") as f:   # input alone is spend too
                    f.write(json.dumps(dict(type="result", is_error=True, result="Rate limit exceeded", usage=usage)) + "\n")
                for run, close in ((item, server.job_close), (review, lambda i, *a: server.rule_close(i, server.castlib.registry()["referee"], *a))):
                    fresh = {k: v for k, v in run.items() if not k.startswith("usage_")}
                    with self.subTest(usage=usage, who=run["who"]):
                        rules.change(lambda items: (items.clear(), items.append(dict(fresh, status="running"))))
                        close(fresh, out, False, None)
                        held, = rules.load()
                        self.assertEqual({k: held[k] for k in ("usage_waits", "usage_resumes") if k in held}, {counted: 1})
            rules.change(lambda items: (items.clear(), items.append(item)))
            with open(out, "w", encoding="utf-8") as f:   # an attempt that had worked counts: each one costs again
                f.write(json.dumps(dict(type="result", is_error=True, result="Rate limit exceeded", total_cost_usd=1)) + "\n")
            with mock.patch.object(server.budget, "record_job"):
                for count in range(1, 4):
                    server.job_close(item, out, False, None)
                    item, = rules.load()
                    self.assertEqual((item["status"], item["usage_resumes"]), ("waiting", count))
                server.job_close(item, out, False, None)
            self.assertEqual(rules.load()[0]["status"], "failed")
            os.remove(out)   # and the waits end too
            rules.change(lambda items: items[0].update(status="running", usage_resumes=0, usage_waits=usage_resume.MAX_WAITS))
            server.job_close(rules.load()[0], out, False, "You've hit your weekly limit")
            self.assertEqual(rules.load()[0]["status"], "failed")

    def test_an_undated_limit_does_not_shorten_a_dated_pause(self):
        now = time.time()
        self.assertEqual(server.usage_pause("claude", "Usage limit reached. Resets in 2 days", now), (now + 172800, True))
        self.assertEqual(server.usage_pause("claude", "Usage limit reached", now + 60), (now + 172800, False))
        self.assertIsNone(server.usage_pause("claude", "stream disconnected", now))

    def test_a_pause_cleared_while_a_run_is_being_held_releases_the_run(self):
        """The owner clears the pause between its record and the hold of the run that met it."""
        record, clears = usage_resume.record, []

        def cleared(*a, **kw):
            record(*a, **kw)
            clears.append(threading.Thread(target=server.usage_unpause, args=("claude",)))
            clears[-1].start()
            clears[-1].join(0.3)   # done by now, unless it waits for the hold
        with tempfile.TemporaryDirectory(dir=project.STATE) as folder, mock.patch.object(server, "arch_wake"), mock.patch.object(usage_resume, "record", cleared):
            out = os.path.join(folder, "run.jsonl")
            for run, close in ((dict(id="j0000046", kind="job", who="worker", name="job"), server.job_close),
                               (dict(id="0123456789ab", who="referee", request="review it"), lambda i, *a: server.rule_close(i, server.castlib.registry()["referee"], *a))):
                with self.subTest(who=run["who"]):
                    rules.change(lambda items: (items.clear(), items.append(dict(run, status="running"))))
                    with server.REVIEW_END if run["who"] == "referee" else contextlib.nullcontext():   # as rule_follow holds it
                        close(run, out, False, "Rate limit exceeded, resets in 2 days")
                    clears[-1].join(10)
                    self.assertFalse(clears[-1].is_alive())
                    held, = rules.load()
                    self.assertEqual((held["status"], held["not_before"], usage_resume.reported(server.STATE)), ("waiting", 0, {}))

    def test_a_chat_turn_that_hits_a_limit_pauses_its_provider(self):
        """The Archmage's and an advisor's turns (claude_follow), and the Writer's chat through Codex."""
        start = subprocess.Popen

        def provider(event):
            code = f"print({json.dumps(json.dumps(event))})\nraise SystemExit(1)"
            return mock.patch.object(server.castlib, "provider_start", lambda family, cmd, **kw: start([sys.executable, "-c", code], **kw))
        says = "You've hit your usage limit. Try again in 2 hours."
        with mock.patch.object(server.shutil, "which", return_value="claude"):
            for text, paused in (("API error: stream disconnected", []), (says, ["claude"])):
                with provider(dict(type="result", is_error=True, result=text)):
                    got = server.claude_follow(["claude"], dict(os.environ), dict(partial=""), server.Trace("t9", time.time()), None, "UNARMED")
                self.assertEqual(got["err"], text)
                self.assertEqual(list(usage_resume.active(server.STATE)), paused)
        with provider(dict(type="turn.failed", error=dict(message=says))), mock.patch.object(server.castlib, "codex_args", return_value=[]):
            got = server.writer_codex("system", "question", "chatgpt", {}, {}, "t9")
        self.assertEqual(got["err"], says)
        self.assertEqual(sorted(usage_resume.active(server.STATE)), ["chatgpt", "claude"])

    def test_bad_resume_counter_cannot_restart_a_job_or_rule(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(server, "arch_wake"):
            out = os.path.join(folder, "run.jsonl")
            for job in (True, False):
                for count in (-1, 1.5, True, None, "invalid", []):
                    with self.subTest(job=job, count=count):
                        item = dict(id="j0000043", who="worker", name="work", status="running", usage_resumes=count)
                        if job:
                            item["kind"] = "job"
                        rules.change(lambda items: (items.clear(), items.append(item)))
                        if job:
                            server.job_close(item, out, False, "Rate limit exceeded")
                        else:
                            server.rule_close(item, {}, out, False, "Rate limit exceeded")
                        failed, = rules.load()
                        self.assertEqual(failed["status"], "failed")
                        self.assertIn("invalid", failed["note"])

    def test_job_close_holds_rate_limited_job(self):
        item = rules.put("worker", "sent as a job", "a.md", "run job")
        rules.change(lambda items: [i.update(kind="job", status="running", started=1000.0) for i in items if i["id"] == item["id"]])
        item = next(i for i in rules.load() if i["id"] == item["id"])

        out_dir = tempfile.TemporaryDirectory(prefix="lab-job-out-")
        self.addCleanup(out_dir.cleanup)
        out = os.path.join(out_dir.name, item["id"] + ".jsonl")
        open(out, "w", encoding="utf-8").close()

        now = 1780000000.0
        with mock.patch.object(server.time, "time", return_value=now), \
                mock.patch.object(server, "arch_wake") as wake:
            server.job_close(item, out, timeout=False, err="429 Too Many Requests. Retry-After: 120")

        wake.assert_not_called()
        held = next(i for i in rules.load() if i["id"] == item["id"])
        self.assertEqual(held["status"], "waiting")
        self.assertAlmostEqual(held["not_before"], now + 120.0, places=3)
        self.assertEqual(held["usage_resumes"], 1)

        with mock.patch.object(server.time, "time", return_value=now + 10):
            rules.put("worker", "delayed", "later.md", "later", delay=600)
            self._clear_pause_file()
            server.rules_tick()
            self.assertTrue(all(i["status"] == "waiting" for i in rules.load()))
        usage_resume.record(server.STATE, "claude", now + 240, now=now + 10)
        with mock.patch.object(server.time, "time", return_value=now + 20):
            server.rules_tick()
        self.assertEqual(next(i for i in rules.load() if i["id"] == item["id"])["not_before"], now + 240)
        usage_resume.record(server.STATE, "claude", now + 60, now=now + 30)
        with mock.patch.object(server.time, "time", return_value=now + 61):
            server.rules_tick()
        resumed, delayed = sorted(rules.load(), key=lambda i: i["id"] != item["id"])
        self.assertEqual(resumed["status"], "running")
        self.assertIsNone(resumed["note"])
        self.assertNotIn("usage_family", resumed)
        self.assertEqual(delayed["status"], "waiting")

    def test_rules_tick_skips_paused_provider_and_resumes_after_reset(self):
        t0 = 1780000000.0
        reset_at = t0 + 600.0
        with mock.patch.object(rules.time, "time", return_value=t0):
            i1 = rules.put("referee", "rule 1", "a.md", "check 1")
            i2 = rules.put("worker", "job 1", "a.md", "work 1")
        rules.change(lambda items: [i.update(kind="job") for i in items if i["id"] == i2["id"]])

        # Pause claude until reset_at
        usage_resume.record(server.STATE, "claude", reset_at, reason="5-hour limit", now=t0)

        # While paused (t0 + 100), neither item starts
        with mock.patch.object(server.time, "time", return_value=t0 + 100):
            server.rules_tick()
        self.assertEqual([i["status"] for i in rules.load()], ["waiting", "waiting"])
        self.assertIn("claude", usage_resume.active(server.STATE, now=t0 + 100))

        # Once now >= reset_at, expired pause is cleared and both items start
        with mock.patch.object(server.time, "time", return_value=reset_at + 1):
            server.rules_tick()
        self.assertEqual([i["status"] for i in rules.load()], ["running", "running"])
        self.assertEqual(usage_resume.active(server.STATE, now=reset_at + 1), {})

    def test_rules_tick_allows_unpaused_provider_while_another_is_paused(self):
        t0 = 1780000000.0
        reset_at = t0 + 600.0
        with mock.patch.object(rules.time, "time", return_value=t0):
            claude_item = rules.put("referee", "claude review", "a.md", "check claude")
            codex_item = rules.put("skeptic", "codex review", "a.md", "check codex")

        fake_reg = {
            "referee": {"id": "referee", "kind": "reviewer", "family": "claude"},
            "skeptic": {"id": "skeptic", "kind": "reviewer", "family": "chatgpt"},
        }
        usage_resume.record(server.STATE, "claude", reset_at, reason="claude limit", now=t0)

        with mock.patch.object(server.time, "time", return_value=t0 + 60), \
                mock.patch.object(server.castlib, "registry", return_value=fake_reg), \
                mock.patch.object(server.castlib, "family_now", side_effect=lambda c, **kw: (c.get("family") or "chatgpt", {})):
            server.rules_tick()

        by_id = {i["id"]: i["status"] for i in rules.load()}
        self.assertEqual(by_id[claude_item["id"]], "waiting")
        self.assertEqual(by_id[codex_item["id"]], "running")

    def test_api_status_exposes_usage_pauses(self):
        now = time.time()
        usage_resume.record(server.STATE, "claude", now + 900, reason="5-hour limit", now=now)

        h = mock.Mock()
        h.local.return_value = True
        h.path = "/api/status"
        h.headers = {}
        server.H.do_GET(h)
        payload = json.loads(h.send.call_args[0][0])

        self.assertIn("usage_pauses", payload)
        self.assertIn("claude", payload["usage_pauses"])
        self.assertAlmostEqual(payload["usage_pauses"]["claude"]["reset_at"], now + 900, places=1)
        self.assertEqual(payload["usage_pauses"]["claude"]["reason"], "5-hour limit")


if __name__ == "__main__":
    unittest.main()
