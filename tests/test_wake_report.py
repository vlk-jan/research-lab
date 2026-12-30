"""Tests of a job's report on its way to the Archmage: a report whose turn failed or never ended is sent again, once.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The real arch_run runs; the turn itself (claude_follow) is stood in for, and the turns that arch_inbox starts in a
thread are kept and run one after the other by the test.
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-wake-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import jobwake  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import send  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings
import work  # noqa: E402

GOOD = dict(answer="hello", err=None, model="claude-fake-1", tin=None, tout=None, cost=None)
BAD = dict(answer="", err="Claude Code is not installed", model=None, tin=None, tout=None, cost=None)


class WakeReport(unittest.TestCase):
    def setUp(self):
        files = (server.ARCH_FILE, work.PATH, cast.log_path("main"))
        kept, run, queue = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in files}, dict(server.ARCH_RUN), rules.load()
        first = jobwake.FIRST[0]

        def put_back():
            server.ARCH_RUN.clear(); server.ARCH_RUN.update(run)
            rules.change(lambda items: (items.clear(), items.extend(queue)))
            jobwake.HELD.clear(); jobwake.OWED.clear(); jobwake.HOLD[0] = False; jobwake.FIRST[0] = first
            for p, text in kept.items():
                if text is not None:
                    cast.write_atomic(p, text)
                elif os.path.exists(p):
                    os.remove(p)
        self.addCleanup(put_back)
        jobwake.HELD.clear(); jobwake.OWED.clear(); jobwake.HOLD[0] = False; jobwake.FIRST[0] = True   # as if the server had just started
        rules.change(lambda items: [items.remove(i) for i in list(items) if i.get("kind") == "job"])
        server.ARCH_RUN.update(busy=False)
        server.arch_save(dict(session=None, started=False, chat=[]))
        self.started, self.texts, self.answer, self.broken, self.cut = [], [], GOOD, 0, 0
        change = rules.change

        def flaky(fn):   # self.broken: the number of queue writes after the turn that fail
            if self.broken:
                self.broken -= 1
                raise OSError("the queue is locked")
            return change(fn)

        class Later:   # a turn started in a thread is kept until the test runs it
            def __init__(me, target, args=(), daemon=None):
                me.go = lambda: target(*args)

            def start(me):
                self.started.append(me.go)

        def follow(cmd, *a):
            self.texts.append(cmd[2])
            self.broken = self.cut
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        for p in (mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}),   # no real claude
                  mock.patch.object(server.threading, "Thread", Later), mock.patch.object(server, "claude_follow", follow), mock.patch.object(rules, "change", flaky)):
            p.start(); self.addCleanup(p.stop)

    def turns(self):
        """Run the started turns, and those they start, until none is left; the number of turns run."""
        n = len(self.texts)
        while self.started:
            self.started.pop(0)()
        return len(self.texts) - n

    def job(self, jid, wake="pending", seconds=30):
        t = time.time() - 60
        rules.change(lambda items: items.append(dict(id=jid, kind="job", who="worker", name="job " + jid, queued=t, started=t, ended=t + 30, seconds=seconds, status="done", wake=wake)))

    def report(self, jid, text):
        f = send.report_file(jid)
        self.addCleanup(lambda: os.path.lexists(f) and os.remove(f))
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(text)

    def wake(self, jid):
        return send.find(jid).get("wake")

    def test_a_failed_delivery_waits_for_the_next_good_turn(self):
        self.job("j0000a01")
        self.answer = BAD
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000a01"), "pending")
        self.assertFalse(server.ARCH_RUN["busy"])
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)
        self.answer = GOOD
        self.assertIsNone(server.arch_start("hello"))
        self.assertEqual(self.turns(), 2)   # the owner's turn, then the report
        self.assertIn("j0000a01", self.texts[-1])
        self.assertEqual(self.wake("j0000a01"), "told")

    def test_a_report_left_telling_is_delivered(self):
        self.job("j0000a02", wake="telling")
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertIn("j0000a02", self.texts[-1])
        self.assertEqual(self.wake("j0000a02"), "told")

    def test_the_owners_turn_does_not_settle_a_report_left_behind(self):
        self.job("j0000a03", wake="telling")
        d = server.arch_state(); d["waiting"] = [dict(id="w1", text="a message of the owner", t=time.time())]; server.arch_save(d)
        server.arch_inbox()
        self.started.pop(0)()   # the owner's turn; at its end it starts the delivery
        self.assertEqual(len(self.texts), 1)
        self.assertTrue(self.texts[0].endswith("a message of the owner"))
        self.assertEqual(self.wake("j0000a03"), "telling")
        self.assertEqual(self.turns(), 1)
        self.assertIn("j0000a03", self.texts[-1])
        self.assertEqual(self.wake("j0000a03"), "told")

    def test_an_error_in_the_turn_leaves_the_report_pending(self):
        self.job("j0000a04")
        self.answer = RuntimeError("the chat broke")
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000a04"), "pending")
        self.assertFalse(server.ARCH_RUN["busy"])

    def test_a_failed_record_after_the_answer_does_not_send_it_again(self):
        self.job("j0000a08")
        run = subprocess.run

        def broken(cmd, *a, **k):   # the step that records the turn in the list of work, after his answer is saved
            if "--usage-scope" in cmd:
                raise OSError("no room left")
            return run(cmd, *a, **k)
        with mock.patch.object(server.subprocess, "run", broken):
            server.arch_inbox()
            self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000a08"), "told")
        self.assertFalse(server.ARCH_RUN["busy"])
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)

    def test_a_broken_entry_does_not_leave_him_busy(self):
        self.job("j0000a09", seconds="x"); self.job("j0000a10")
        with mock.patch.object(server, "job_wake_text", side_effect=RuntimeError("broken")):
            server.arch_inbox()
        self.assertEqual(self.started, [])
        self.assertFalse(server.ARCH_RUN["busy"])
        self.assertEqual((self.wake("j0000a09"), self.wake("j0000a10")), ("pending", "pending"))
        self.assertIsNone(server.arch_start("hello"))
        self.assertEqual(self.turns(), 2)   # the owner's turn, then both reports; the queue reads a time that is no number as none, so the job's start and end tell how long it took
        self.assertIn("## Job j0000a09: job j0000a09\n\nStatus: done after 30 s.", self.texts[-1])
        self.assertIn("done after an unknown time", server.job_wake_text([dict(id="j0000a09", status="done", seconds="x")]))   # an entry that did not come through the queue's reader
        self.assertEqual((self.wake("j0000a09"), self.wake("j0000a10")), ("told", "told"))

    def test_an_entry_whose_id_is_no_string_does_not_leave_him_busy(self):
        self.job("j0000c01")
        rules.change(lambda items: items.extend([dict(id=["j1"], status="done", queued=1), dict(id={"a": 1}, kind="job", status="done", wake="pending", queued=1)]))
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertFalse(server.ARCH_RUN["busy"])
        self.assertEqual(self.wake("j0000c01"), "told")

    def test_a_failed_settle_does_not_leave_him_busy(self):
        self.job("j0000c02")
        with mock.patch.object(server, "job_wake_text", side_effect=RuntimeError("broken")), mock.patch.object(jobwake, "settle", side_effect=OSError("the queue is locked")):
            server.arch_inbox()
        self.assertEqual(self.started, [])
        self.assertFalse(server.ARCH_RUN["busy"])

    def test_a_first_look_that_could_not_write_is_made_again(self):
        self.job("j0000c03", wake="telling")
        self.broken = 1
        server.arch_inbox()
        self.assertEqual((self.started, server.ARCH_RUN["busy"], self.wake("j0000c03")), ([], False, "telling"))
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000c03"), "told")

    def test_a_good_turn_whose_queue_write_failed_is_told_once(self):
        self.job("j0000c04")
        self.cut = 1
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)   # the look at the end of the turn writes what the turn could not
        self.assertEqual(work.load()[-1].get("status"), "done")
        self.assertEqual(self.wake("j0000c04"), "told")
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)

    def test_a_failed_turn_whose_queue_write_failed_is_sent_after_a_good_turn(self):
        self.job("j0000c05")
        self.answer, self.cut = BAD, 1
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000c05"), "pending")
        self.assertFalse(server.ARCH_RUN["busy"])
        self.answer, self.cut = GOOD, 0
        self.assertIsNone(server.arch_start("hello"))
        self.assertEqual(self.turns(), 2)
        self.assertIn("j0000c05", self.texts[-1])
        self.assertEqual(self.wake("j0000c05"), "told")

    def test_a_server_stopped_before_the_queue_write_does_not_send_it_again(self):
        self.job("j0000c06")
        self.cut = 99   # the queue cannot be written until the server stops
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000c06"), "telling")
        self.broken = 0
        jobwake.OWED.clear(); jobwake.HELD.clear(); jobwake.HOLD[0] = False; jobwake.FIRST[0] = True   # a new server
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)
        self.assertEqual(self.wake("j0000c06"), "told")

    def test_a_settled_turn_releases_its_reports(self):
        self.job("j0000c07")
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(jobwake.HELD, set())
        self.answer = BAD   # the owner's turn fails: it carried no report, so a report that comes now is not held back
        self.assertIsNone(server.arch_start("hello"))
        self.job("j0000c08")
        self.started.pop(0)()
        self.answer = GOOD
        self.assertEqual(self.turns(), 1)
        self.assertIn("j0000c08", self.texts[-1])
        self.assertEqual(self.wake("j0000c08"), "told")

    def test_many_long_reports_go_in_several_turns(self):
        ids = [f"j0000b{n:02d}" for n in range(12)]
        for jid in ids:
            self.job(jid); self.report(jid, "x" * 12000)
        rules.change(lambda items: [i.update(name="n" * 200000, note="m" * 200000, status="f" * 200000, sent_by="s" * 200000) for i in items if i.get("id") == ids[0]])   # written by hand
        server.arch_inbox()
        n = self.turns()
        self.assertGreater(n, 1)
        for text in self.texts[-n:]:
            self.assertLess(len(text.encode("utf-8")), 100000)
        for jid in ids:
            self.assertEqual(sum(jid in t for t in self.texts[-n:]), 1, jid)
            self.assertEqual(self.wake(jid), "told")

    def test_telling_written_after_the_start_is_not_sent(self):
        jobwake.due()   # the first look after the start
        self.job("j0000a11", wake="telling")
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)
        self.assertEqual(self.wake("j0000a11"), "telling")

    def test_a_report_that_is_a_link_is_not_read(self):
        out = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
        out.write("SECRET outside the project"); out.close()
        self.addCleanup(os.remove, out.name)
        self.job("j0000a12")
        f = send.report_file("j0000a12")
        os.symlink(out.name, f); self.addCleanup(os.remove, f)
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertNotIn("SECRET", self.texts[-1])
        self.assertIn("unreadable", self.texts[-1])

    def test_a_report_with_a_second_name_is_not_read(self):
        # a hard link: the same rule as send.py status (send.read_kept)
        self.job("j0000a13")
        f = send.report_file("j0000a13")
        twin = os.path.join(tempfile.mkdtemp(dir=os.path.dirname(send.DIR)), "twin.md")
        self.addCleanup(shutil.rmtree, os.path.dirname(twin))
        with open(twin, "w") as o:
            o.write("SECRET of another file")
        os.link(twin, f); self.addCleanup(os.remove, f)
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertNotIn("SECRET", self.texts[-1])
        self.assertIn("unreadable", self.texts[-1])

    def test_two_reports_go_in_one_turn(self):
        self.job("j0000a05"); self.job("j0000a06")
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual((self.wake("j0000a05"), self.wake("j0000a06")), ("told", "told"))

    def test_a_job_stopped_while_it_waits_is_kept(self):
        t = time.time()
        rules.change(lambda items: items.append(dict(id="j0000a07", kind="job", who="worker", name="never ran", request="look", queued=t, status="waiting")))
        self.addCleanup(lambda: [os.remove(f) for f in (os.path.join(send.DIR, "j0000a07.json"),) if os.path.exists(f)])
        self.assertIsNone(server.job_stop("j0000a07"))
        rules.change(lambda items: items.extend(dict(id=f"r{n}", who="referee", queued=t + 1 + n, status="done") for n in range(130)))
        rules.change(lambda items: [i.update(wake="told") for i in items if i.get("id") == "j0000a07"])
        self.assertNotIn("j0000a07", [i.get("id") for i in rules.load()])
        p = subprocess.run([sys.executable, os.path.join(APP, "tools", "send.py"), "status", "j0000a07"], env=dict(os.environ, LAB_DIR=project.LAB), capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("stopped", p.stdout)


if __name__ == "__main__":
    unittest.main()
