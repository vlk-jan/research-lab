"""Tests of the two limits on a turn of a chat in lab.json, turn_stall_minutes and turn_limit_minutes: both are off unless
set, and a turn they end is over at once, said in the chat and in News, and not started again.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The script named `claude` of test_runs.py stands in for Claude Code, or one that writes a line every quarter of a second.
"""
import os
import sys
import time
import unittest
from unittest import mock

import test_runs
from test_runs import cast, project, server

TICKING = f"""#!{sys.executable}
import json, time
print(json.dumps(dict(type="system", subtype="init", model="claude-fake-1")), flush=True)
for _ in range(12):
    time.sleep(0.25)
    print(json.dumps(dict(type="system", subtype="status")), flush=True)
print(json.dumps(dict(type="result", is_error=False, result="done")), flush=True)
"""


class TurnWatch(unittest.TestCase):
    def setUp(self):
        test_runs.ChatModel.setUp(self)   # keeps the chats, the log and the list of work
        p = mock.patch.object(server, "claude_follow", test_runs.FOLLOW); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(server, "news_add"); self.news = p.start(); self.addCleanup(p.stop)
        os.environ.update(FAKE_ARM="1", FAKE_SLEEP="30")

    def limits(self, **minutes):
        p = mock.patch.object(project, "config", return_value=dict(project.config(), **minutes))
        p.start(); self.addCleanup(p.stop)

    def follow(self, run=None):
        t0 = time.time()
        got = server.claude_follow(["claude", "-p", "hi"], dict(os.environ), dict(partial="") if run is None else run, server.Trace("t", t0), None, "UNARMED")
        return got, time.time() - t0

    def ticking(self):
        with open(os.path.join(test_runs.BIN, "claude"), "w", encoding="utf-8") as f:
            f.write(TICKING)

    def test_both_limits_are_off_unless_set_and_take_whole_minutes(self):
        for key in ("turn_stall_minutes", "turn_limit_minutes"):
            cfg, problems = project.check_config({})
            self.assertEqual((cfg[key], problems), (None, []))
            self.assertIsNone(project.check_config([])[0][key])
            for good in (1, 20, 1440, None):
                self.assertEqual((project.check_config({key: good})[0][key], project.check_config({key: good})[1]), (good, []))
            for bad in (0, -1, 1.5, 1441, True, "20", []):
                with self.subTest(key=key, bad=bad):
                    cfg, problems = project.check_config({key: bad})
                    self.assertIsNone(cfg[key])
                    self.assertTrue(any(p.startswith(key) for p in problems))

    def test_a_turn_that_writes_nothing_is_ended_with_all_it_started(self):
        pid = os.path.join(test_runs.BIN, "child.pid")
        os.environ.update(FAKE_CHILD="1", FAKE_CHILD_PID=pid)
        self.limits(turn_stall_minutes=0.03)
        with mock.patch.object(server, "usage_pause") as pause:
            got, took = self.follow()
        self.assertLess(took, 15)
        self.assertEqual((got["answer"], got["overdue"]), ("", True))
        self.assertIn("turn_stall_minutes", got["err"])
        pause.assert_not_called()   # the Lab's own words are no error of the provider
        with open(pid) as f:
            self.assertRaises(OSError, os.kill, int(f.read()), 0)
        for _ in range(50):
            if got["err"] in str(self.news.mock_calls):   # said once the programs are gone
                break
            time.sleep(0.1)
        self.assertIn("The Archmage: " + got["err"], str(self.news.mock_calls))

    def test_a_turn_that_keeps_writing_is_held_by_the_overall_limit_only(self):
        self.ticking()
        self.limits(turn_stall_minutes=0.03)
        got, _ = self.follow()
        self.assertEqual((got["answer"], got["err"], got.get("overdue")), ("done", None, None))
        self.limits(turn_limit_minutes=0.03)
        got, took = self.follow()
        self.assertLess(took, 2.9)
        self.assertIn("turn_limit_minutes", got["err"])
        got, took = self.follow(dict(partial="", since=time.time() - 600))   # counted from the start of the turn, not of this process
        self.assertLess(took, 1.5)
        self.assertIn("turn_limit_minutes", got["err"])

    def test_a_silent_turn_goes_on_without_the_limits(self):
        os.environ["FAKE_SLEEP"] = "3"
        self.assertEqual(self.follow()[0]["answer"], "done")
        self.news.assert_not_called()

    def test_the_chats_say_why_and_are_free_again(self):
        self.limits(turn_stall_minutes=0.03)
        server.ARCH_RUN.update(busy=True, since=time.time(), stopped=False, partial="")
        server.arch_turn("hi")
        self.assertFalse(server.ARCH_RUN["busy"])
        said = server.arch_state()["chat"][-1]
        self.assertTrue(said["error"])
        self.assertIn("turn_stall_minutes", said["text"])
        self.assertIn("turn_stall_minutes", cast.log_read("main")[-1]["result"])
        t = server.adv_new(server.WRITER, "a test")
        server.ADV_RUNS[t["id"]] = dict(busy=True, who=server.WRITER, activity="", partial="", proc=None, since=time.time(), stopped=False, trace=[], refused=0, pick=dict(family="claude"))
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        server.adv_turn(server.WRITER, t["id"], "hi", "you")
        self.assertFalse(server.adv_busy(t["id"]))
        said = server.adv_thread(server.adv_state(server.WRITER), t["id"])["chat"][-1]
        self.assertTrue(said["error"])
        self.assertIn("turn_stall_minutes", said["text"])
        self.assertEqual(cast.log_read(server.WRITER)[-1]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
