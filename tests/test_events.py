"""Tests for Phase 2 unified event log & wake-ups (app/events.py + state/events.jsonl).

    PYTHONPATH=tests python3 -m unittest tests/test_events.py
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
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:
    TMP = tempfile.mkdtemp(prefix="lab-test-events-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import budget  # noqa: E402
import events  # noqa: E402
import owner  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import schedules  # noqa: E402
import server  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")


class EventsLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lab-events-state-")
        self.addCleanup(self.tmp.cleanup)
        self.state = self.tmp.name

    def test_append_and_tail_filtering(self):
        self.assertEqual(events.tail(self.state), [])

        events.append(self.state, "job_closed", t=1000, id="j1", status="done")
        events.append(self.state, "rule_closed", t=1010, id="r1", who="referee", status="done")
        events.append(self.state, "job_closed", t=1020, id="j2", status="failed")
        events.append(self.state, "budget_paused", t=1030, spent=10.5, limit=10.0)

        all_ev = events.tail(self.state)
        self.assertEqual(len(all_ev), 4)
        self.assertEqual([e["kind"] for e in all_ev], ["job_closed", "rule_closed", "job_closed", "budget_paused"])
        self.assertIsInstance(all_ev[0]["t"], int)

        # Filter by since
        since_ev = events.tail(self.state, since=1015)
        self.assertEqual([e["t"] for e in since_ev], [1020, 1030])

        # Filter by kind
        jobs_ev = events.tail(self.state, kind="job_closed")
        self.assertEqual([e["id"] for e in jobs_ev], ["j1", "j2"])

        # Filter by kind + since + limit
        limited = events.tail(self.state, limit=2)
        self.assertEqual([e["t"] for e in limited], [1020, 1030])
        self.assertEqual(events.tail(self.state, limit=0), [])

    def test_control_char_sanitization(self):
        rec = events.append(
            self.state,
            "job\nclosed\x00",
            t=2000,
            note="line1\nline2\r\ttab\x07bell\x1b[31mred",
            nested={"k\x00": ["a\nb", "c\x7fd"]},
        )
        self.assertEqual(rec["kind"], "job closed")
        self.assertEqual(rec["note"], "line1 line2 tabbell[31mred")
        self.assertEqual(rec["nested"], {"k": ["a b", "cd"]})

        # Ensure file has strictly one single line
        raw = open(os.path.join(self.state, events.FILE), encoding="utf-8").read()
        self.assertEqual(len(raw.splitlines()), 1)
        self.assertNotIn("\x00", raw)
        self.assertNotIn("\x1b", raw)

    def test_malformed_line_resilience(self):
        path = os.path.join(self.state, events.FILE)
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"t": 100, "kind": "job_closed", "id": "j1"}\n')
            f.write("{truncated json\n")
            f.write("\n")
            f.write('["not", "a", "dict"]\n')
            f.write('"just a string"\n')
            f.write('{"t": 200, "kind": "rule_closed", "id": "r1"}\n')

        got = events.tail(self.state)
        self.assertEqual(len(got), 2)
        self.assertEqual([e["t"] for e in got], [100, 200])

    def test_partial_write_and_invalid_fields_do_not_hide_the_next_event(self):
        path = os.path.join(self.state, events.FILE)
        with open(path, "w") as f:
            f.write('{"t":1,"kind":[]}\n{"kind":"wake_retry","t":NaN}\n{"t":')
        row = events.append(self.state, "wake_retry", t=1000, id="j1")
        self.assertEqual(events.tail(self.state), [row])
        self.assertEqual(events.tail(self.state, kind=events.WAKE_KINDS), [row])

    def test_oversized_event_preserves_history(self):
        row = events.append(self.state, "tick")
        with mock.patch.object(events, "MAX_BYTES", 100), self.assertRaises(OSError):
            events.append(self.state, "big", payload="x" * 100)
        self.assertEqual(events.tail(self.state), [row])

    def test_symlink_refusal_append_tail_and_due_wakes(self):
        target = os.path.join(self.state, "victim.txt")
        with open(target, "w", encoding="utf-8") as f:
            f.write('{"t": 1, "kind": "secret"}\n')
        link = os.path.join(self.state, events.FILE)
        os.symlink(target, link)

        with self.assertRaises(OSError):
            events.append(self.state, "job_closed", id="j1")
        with self.assertRaises(OSError):
            events.tail(self.state)
        # Victim file must remain completely untouched
        self.assertEqual(open(target, encoding="utf-8").read(), '{"t": 1, "kind": "secret"}\n')

        # Also test symlink refusal on rules.json in due_wakes
        os.unlink(link)
        os.link(target, link)
        with self.assertRaises(OSError):
            events.append(self.state, "job_closed", id="j1")
        with self.assertRaises(OSError):
            events.tail(self.state)
        rules_target = os.path.join(self.state, "rules_victim.json")
        with open(rules_target, "w", encoding="utf-8") as f:
            json.dump([{"id": "j1", "kind": "job", "status": "done", "wake": "pending", "ended": 1000}], f)
        os.symlink(rules_target, os.path.join(self.state, events.RULES_FILE))
        with self.assertRaises(OSError):
            events.due_wakes(self.state, now=2000)

    def test_rotation_line_cap_and_byte_cap(self):
        with mock.patch.object(events, "MAX_LINES", 30), mock.patch.object(events, "KEEP_LINES", 20):
            for i in range(35):
                events.append(self.state, "tick", t=1000 + i, seq=i)
            got = events.tail(self.state, limit=100)
            self.assertLessEqual(len(got), 30)
            self.assertGreaterEqual(len(got), 20)
            # Triggered at 31 -> trimmed to 20 (seqs 11..30), then 31..34 added => 24 lines, newest seq is 34
            self.assertEqual(got[-1]["seq"], 34)
            self.assertEqual(len(got), 24)
            self.assertEqual(got[0]["seq"], 11)

        # Byte cap trimming
        state2 = os.path.join(self.state, "bytes_cap")
        with mock.patch.object(events, "MAX_LINES", 5000), mock.patch.object(events, "KEEP_LINES", 100), mock.patch.object(events, "MAX_BYTES", 500):
            for i in range(10):
                events.append(state2, "big", t=2000 + i, payload="x" * 120, seq=i)
            size = os.path.getsize(os.path.join(state2, events.FILE))
            self.assertLessEqual(size, 500)
            got = events.tail(state2, limit=100)
            self.assertEqual(got[-1]["seq"], 9)

    def test_concurrent_appends_under_lock(self):
        errors = []

        def worker(idx):
            try:
                for j in range(25):
                    events.append(self.state, "concurrent", t=3000 + j, worker=idx, seq=j)
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        got = events.tail(self.state, limit=200)
        self.assertEqual(len(got), 100)


class DueWakesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lab-wakes-state-")
        self.addCleanup(self.tmp.cleanup)
        self.state = self.tmp.name

    def _write_rules(self, items):
        with open(os.path.join(self.state, events.RULES_FILE), "w", encoding="utf-8") as f:
            json.dump(items, f)

    def test_due_wakes_filters_and_deduplicates_by_cooldown(self):
        self._write_rules([
            {"id": "j0000001", "kind": "job", "name": "Job A", "status": "done", "wake": "pending", "ended": 1000, "page": "experiments/a/index.md"},
            {"id": "j0000002", "kind": "job", "name": "Job B", "status": "failed", "wake": "pending", "ended": 1010},
            {"id": "j0000003", "kind": "job", "name": "Already told", "status": "done", "wake": "told", "ended": 1000},
            {"id": "j0000004", "kind": "job", "name": "Still running", "status": "running", "wake": None, "ended": None},
            {"id": "r0000001", "kind": "rule", "who": "referee", "status": "done", "ended": 1000},
        ])

        # Initially both undelivered closed jobs are due
        due0 = events.due_wakes(self.state, now=1050, cooldown_s=300)
        self.assertEqual([d["id"] for d in due0], ["j0000001", "j0000002"])
        self.assertEqual(due0[0]["page"], "experiments/a/index.md")
        self.assertIsNone(due0[0]["last_wake"])

        # Record wake_retry for j0000001 at t=1050
        events.append(self.state, "wake_retry", t=1050, id="j0000001")

        # Within cooldown (t=1200, 150s elapsed < 300s): only j0000002 is due
        due1 = events.due_wakes(self.state, now=1200, cooldown_s=300)
        self.assertEqual([d["id"] for d in due1], ["j0000002"])

        # Record wake_retry for j0000002 at t=1200
        events.append(self.state, "wake_retry", t=1200, id="j0000002")

        # Neither is due at t=1349
        self.assertEqual(events.due_wakes(self.state, now=1349, cooldown_s=300), [])

        # At t=1350 (300s after j0000001's retry): j0000001 is due again, j0000002 still cooling down
        due2 = events.due_wakes(self.state, now=1350, cooldown_s=300)
        self.assertEqual([d["id"] for d in due2], ["j0000001"])
        self.assertEqual(due2[0]["last_wake"], 1050)

        # At t=1500: both are due again
        due3 = events.due_wakes(self.state, now=1500, cooldown_s=300)
        self.assertEqual([d["id"] for d in due3], ["j0000001", "j0000002"])


class ServerEventsIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.ev_path = os.path.join(server.STATE, events.FILE)
        if os.path.exists(self.ev_path):
            os.unlink(self.ev_path)
        self.addCleanup(lambda: os.path.exists(self.ev_path) and os.unlink(self.ev_path))
        self.kept_sessions = list(owner.SESSIONS)
        self.addCleanup(lambda: (owner.SESSIONS.clear(), owner.SESSIONS.extend(self.kept_sessions)))

    def _call_get(self, path, headers=None):
        h = mock.Mock()
        h.local.return_value = True
        h.path = path
        h.headers = headers or {}
        server.H.do_GET(h)
        args, kwargs = h.send.call_args
        code = kwargs.get("code", 200)
        return code, json.loads(args[0])

    def test_api_events_requires_owner_session_and_filters(self):
        events.append(server.STATE, "job_closed", t=5000, id="j1", status="done")
        events.append(server.STATE, "rule_closed", t=5010, id="r1", who="referee", status="done")
        events.append(server.STATE, "schedule_fired", t=5020, id="daily-brief")

        # Without owner session -> 403
        code, body = self._call_get("/api/events")
        self.assertEqual(code, 403)
        self.assertIn("error", body)

        # With valid owner session + same-origin header -> 200
        secret = "test-owner-session-secret"
        owner.SESSIONS.append(secret)
        hdrs = {"X-Lab-Owner": secret, "Sec-Fetch-Site": "same-origin"}

        code, body = self._call_get("/api/events", headers=hdrs)
        self.assertEqual(code, 200)
        self.assertEqual(len(body["events"]), 3)

        code, body = self._call_get("/api/events?since=5005&kind=rule_closed&limit=10", headers=hdrs)
        self.assertEqual(code, 200)
        self.assertEqual(len(body["events"]), 1)
        self.assertEqual(body["events"][0]["id"], "r1")

        code, body = self._call_get("/api/events?limit=2", headers=hdrs)
        self.assertEqual(code, 200)
        self.assertEqual([e["t"] for e in body["events"]], [5010, 5020])

        # Invalid query parameters -> 400
        code, body = self._call_get("/api/events?since=notanumber", headers=hdrs)
        self.assertEqual(code, 400)
        code, body = self._call_get("/api/events?limit=xyz", headers=hdrs)
        self.assertEqual(code, 400)

    def test_server_lifecycle_hooks_emit_events(self):
        # 1. budget_paused via rules_tick
        kept_rules = rules.load()
        self.addCleanup(lambda: rules.change(lambda items: (items.clear(), items.extend(kept_rules))))
        rules.change(lambda items: items.clear())
        rules.put("referee", "auto rule", "a.md", "check")
        server._BUDGET_LOGGED = False
        with mock.patch.object(server.project, "config", return_value=dict(server.project.config(), daily_budget=5.0)), \
                mock.patch.object(budget, "today_cost", return_value=6.0):
            server.rules_tick()
        bp = events.tail(server.STATE, kind="budget_paused")
        self.assertEqual(len(bp), 1)
        self.assertEqual(bp[0]["limit"], 5.0)

        # 2. schedule_fired via schedules_tick
        with mock.patch.object(schedules, "tick", return_value={"triggered": ["morning-brief", "hourly-check"], "paused_by_budget": False, "problems": []}):
            server.schedules_tick()
        sf = events.tail(server.STATE, kind="schedule_fired")
        self.assertEqual([e["id"] for e in sf], ["morning-brief", "hourly-check"])

        # 3. job_closed via job_close
        out_path = os.path.join(server.STATE, "tmp_job_out.jsonl")
        self.addCleanup(lambda: os.path.exists(out_path) and os.unlink(out_path))
        with mock.patch.object(server, "rule_output", return_value={"has_result": True, "answer": "all done"}), \
                mock.patch.object(server, "arch_wake"), \
                mock.patch.object(server, "prune_streams"):
            server.job_close({"id": "jabcdef1", "name": "Test Job", "started": time.time() - 5, "page": "experiments/x/index.md"}, out_path, False, None)
        jc = events.tail(server.STATE, kind="job_closed")
        self.assertEqual(len(jc), 1)
        self.assertEqual(jc[0]["id"], "jabcdef1")
        self.assertEqual(jc[0]["status"], "done")

        # 4. rule_closed via rule_close
        rule_out = os.path.join(server.STATE, "tmp_rule_out.jsonl")
        self.addCleanup(lambda: os.path.exists(rule_out) and os.unlink(rule_out))
        with mock.patch.object(server, "rule_output", return_value={"error": None, "model": None, "tokens_in": None, "tokens_out": None, "cost_usd": None}), \
                mock.patch.object(server, "rule_notes", return_value=None), \
                mock.patch.object(server, "rule_retry", return_value=None), \
                mock.patch.object(server, "prune_streams"), \
                mock.patch.object(server.subprocess, "run"):
            server.rule_close({"id": "abcdef123456", "who": "referee", "because": "ready", "page": "experiments/x/index.md", "started": time.time() - 2}, {"name": "The Judge", "label": "judge"}, rule_out, False, None)
        rc = events.tail(server.STATE, kind="rule_closed")
        self.assertEqual(len(rc), 1)
        self.assertEqual(rc[0]["id"], "abcdef123456")
        self.assertEqual(rc[0]["who"], "referee")


if __name__ == "__main__":
    unittest.main()
