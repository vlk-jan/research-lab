"""Tests of a job's report on its way to the Archmage: a report whose turn failed or never ended is sent again, once.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The real arch_run runs; the turn itself (claude_follow) is stood in for, and the turns that arch_inbox starts in a
thread are kept and run one after the other by the test.
"""
import atexit
import json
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
FOLLOW = server.claude_follow   # the real one, which setUp replaces
BAD = dict(answer="", err="Claude Code is not installed", model=None, tin=None, tout=None, cost=None)


class WakeReport(unittest.TestCase):
    def setUp(self):
        import chat_pick
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        path = mock.patch.object(chat_pick, "path", return_value=os.path.join(home.name, "chats.json"))
        path.start(); self.addCleanup(path.stop)
        files = (server.ARCH_FILE, work.PATH, cast.log_path("main"))
        kept, run, queue = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in files}, dict(server.ARCH_RUN), rules.load()
        first = jobwake.FIRST[0]

        def put_back():
            server.ARCH_RUN.clear(); server.ARCH_RUN.update(run)
            rules.change(lambda items: (items.clear(), items.extend(queue)))
            jobwake.HELD.clear(); jobwake.OWED.clear(); jobwake.HOLD.clear(); jobwake.FIRST[0] = first
            for p, text in kept.items():
                if text is not None:
                    cast.write_atomic(p, text)
                elif os.path.exists(p):
                    os.remove(p)
        self.addCleanup(put_back)
        jobwake.HELD.clear(); jobwake.OWED.clear(); jobwake.HOLD.clear(); jobwake.FIRST[0] = True   # as if the server had just started
        rules.change(lambda items: [items.remove(i) for i in list(items) if i.get("kind") == "job"])
        server.ARCH_RUN.update(busy=False)
        server.arch_save(dict(session=None, started=False, chat=[]))
        self.started, self.texts, self.answer, self.broken, self.cut = [], [], GOOD, 0, 0
        self.commands = []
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
            self.commands.append(cmd)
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

    def job(self, jid, wake="pending", seconds=30, turn=None, tid="main"):
        t = time.time() - 60
        rules.change(lambda items: items.append(dict(id=jid, kind="job", who="worker", name="job " + jid, queued=t, started=t, ended=t + 30, seconds=seconds, status="done", wake=wake, turn=turn)))
        import chat_pick
        chat_pick.put("report/" + jid, route=dict(thread=tid, turn=turn, session=None, queued=t))
        jobwake.closed(send.find(jid), "")

    def report(self, jid, text):
        f = send.report_file(jid)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        self.addCleanup(lambda: os.path.lexists(f) and os.remove(f))
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(text)
        import chat_pick
        chat_pick.put("report/" + jid, route=dict(thread="main", turn=None, session=None, queued=send.find(jid)["queued"]))
        jobwake.closed(send.find(jid), text)

    def wake(self, jid):
        return send.find(jid).get("wake")

    def test_crash_before_first_session_confirmation_uses_a_fresh_uuid(self):
        import chat_pick
        import uuid
        tid = server.arch_new()
        stale = str(uuid.uuid4())
        key = "session/" + server.arch_key(tid)
        chat_pick.put(key, session=stale, started=False)
        server.arch_message("recover", tid=tid)
        self.assertEqual(self.turns(), 1)
        cmd = self.commands[-1]
        fresh = cmd[cmd.index("--session-id") + 1]
        self.assertNotEqual(fresh, stale)
        self.assertEqual(chat_pick.mine(key)["session"], fresh)
        server.arch_message("continue", tid=tid)
        self.assertEqual(self.turns(), 1)
        cmd = self.commands[-1]
        self.assertEqual(cmd[cmd.index("--resume") + 1], fresh)

    def test_failed_cancel_keeps_the_accepted_choice(self):
        import chat_pick
        with mock.patch.object(cast, "family_problem", return_value=None), mock.patch.dict(server.ARCH_RUN, busy=True):
            pick = dict(family="claude", model="sonnet")
            self.assertIsNone(server.arch_pick(pick))
            w = server.arch_message("keep me", shown=dict(pick=pick))
            server.arch_pick(None)
            for module, name in ((server, "arch_save"), (chat_pick, "put")):
                with mock.patch.object(module, name, side_effect=OSError("disk full")), self.assertRaises(OSError):
                    server.arch_unwait(w["id"])
                self.assertTrue(server.arch_view()["waiting"][0]["verified"])
                self.assertEqual(chat_pick.mine("waiting/" + w["id"])["choice"], pick)
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        cmd = self.commands[-1]
        self.assertEqual(cmd[cmd.index("--model") + 1], "sonnet")

    def test_authenticated_job_acknowledgement_uses_actual_routing(self):
        import io
        import runlog
        for routed in (True, False):
            caller = dict(turn=cast.new_run())
            if routed:
                caller["arch_thread"] = "main"
            with (mock.patch.dict(os.environ, LAB_CALLER="authenticated", LAB_PORT="1234"),
                  mock.patch.object(runlog, "send", side_effect=lambda register_job: jobwake.register(caller, register_job)),
                  mock.patch.object(rules, "server_alive", return_value=True),
                  mock.patch("sys.stdout", new_callable=io.StringIO) as out):
                job = send.put("test", "request", cast.new_run())
                send.ack(job)
            self.assertEqual(job["routed"], routed)
            self.assertNotIn("routed", send.find(job["id"]))
            self.assertEqual("wakes you" in out.getvalue(), routed)
            self.assertEqual("send.py status " + job["id"] in out.getvalue(), not routed)

    def test_threads_share_one_turn_and_resume_their_own_session(self):
        server.arch_save(dict(chat=[], session="old", started=True, extra=42))
        tid = server.arch_new()
        server.arch_message("repair", tid=tid)
        server.arch_message("main question")
        w = server.arch_message("second repair", tid=tid)
        self.assertFalse(server.arch_unwait(w["id"]))
        self.assertTrue(server.arch_view(tid)["busy"])
        self.assertFalse(server.arch_view()["busy"])
        self.assertEqual(len(self.started), 1)
        self.assertEqual(self.turns(), 3)
        root = server.arch_state()
        thread = server.arch_thread(root, tid)
        self.assertNotEqual(root["session"], "old")
        self.assertEqual(root["extra"], 42)
        self.assertNotEqual(thread["session"], "old")
        self.assertEqual([m["text"] for m in thread["chat"][::2]], ["repair", "second repair"])
        self.assertEqual([m["text"] for m in root["chat"][::2]], ["main question"])
        self.assertIsNone(server.arch_start("notice", rule="general"))
        self.turns()
        self.assertEqual(server.arch_state()["chat"][-2]["text"], "notice")

    def test_archives_keep_routes_and_restore_on_a_new_turn(self):
        tid = server.arch_new("Notes")
        server.arch_message("first", tid=tid)
        with self.assertRaises(ValueError):
            server.arch_edit(tid, "archive", {"archived": True})
        server.arch_message("question")
        with self.assertRaises(ValueError):
            server.arch_edit("main", "archive", {"archived": True})
        self.turns()
        server.arch_edit(tid, "archive", {"archived": True})
        server.arch_edit(tid, "rename", {"was": "Notes", "title": "New    title"})
        with self.assertRaisesRegex(ValueError, "title changed"):
            server.arch_edit(tid, "rename", {"was": "Notes", "title": "Stale"})
        thread = server.arch_view(tid)["threads"][1]
        self.assertTrue(thread["archived"])
        self.assertEqual((thread["n"], thread["title"]), (2, "New title"))
        server.arch_message("again", tid=tid)
        self.turns()
        self.assertFalse(server.arch_view(tid)["threads"][1]["archived"])
        self.assertEqual([m["text"] for m in server.arch_view(tid)["chat"][::2]], ["first", "again"])

    def test_pick_and_cancellation_are_local_to_a_conversation(self):
        import chat_pick
        tid = server.arch_new()
        pick = dict(family="claude", effort="high")
        available = mock.patch.object(cast, "family_problem", return_value=None)
        available.start(); self.addCleanup(available.stop)
        self.addCleanup(chat_pick.put, server.arch_key(tid), pick=None)
        self.assertIsNone(server.arch_pick(pick, tid))
        self.assertEqual(server.arch_view(tid)["pick"], pick)
        self.assertIsNone(server.arch_view()["pick"])
        with mock.patch.dict(server.ARCH_RUN, busy=True):
            with self.assertRaises(ValueError):
                server.arch_message("wrong choice", shown=dict(pick=None), tid=tid)
            w = server.arch_message("cancel", shown=dict(pick=pick), tid=tid)
            self.assertTrue(server.arch_unwait(w["id"], tid))
        root = server.arch_state()
        server.arch_thread(root, tid)["waiting"] = [w]
        server.arch_save(root)
        server.arch_inbox()
        self.assertFalse(self.started)
        self.assertFalse(server.arch_view(tid)["waiting"][0]["verified"])

    def test_a_replayed_job_and_changed_report_cannot_supply_a_prompt(self):
        jid = "j0000d04"
        self.job(jid)
        self.report(jid, "original")
        with open(send.report_file(jid), "w") as f:
            f.write("changed")
        rules.change(lambda items: [i.update(name="changed") for i in items if i["id"] == jid])
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertIn("original", self.texts[-1])
        self.assertNotIn("changed", self.texts[-1])
        rules.change(lambda items: [i.update(wake="pending") for i in items if i["id"] == jid])
        server.arch_inbox()
        self.assertFalse(self.started)

    def test_a_stale_queue_copy_cannot_hide_or_acknowledge_the_closed_report(self):
        jid = "j0000d09"
        self.job(jid)
        self.report(jid, "verified report")
        rules.change(lambda items: items.append(dict(send.find(jid), queued=1, ended=2, name="stale copy")))
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.texts[0].count("verified report"), 1)
        self.assertNotIn("stale copy", self.texts[0])
        self.assertEqual([i["wake"] for i in send.jobs() if i["id"] == jid], ["pending", "told"])

    def test_a_replaced_queue_entry_is_not_acknowledged_by_the_previous_turn(self):
        jid = "j0000d10"
        self.job(jid)
        server.arch_inbox()
        rules.change(lambda items: [i.update(ended=2) for i in items if i["id"] == jid])
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake(jid), "telling")

    def test_reports_split_by_launch_turn_and_recover_after_restart(self):
        tid = server.arch_new()
        server.arch_message("repair", tid=tid)
        self.turns()
        turn = server.arch_view(tid)["chat"][-1]["turn"]
        self.job("j0000d01", turn=turn, tid=tid)
        self.job("j0000d02")
        server.arch_inbox()
        self.assertEqual(self.turns(), 2)
        self.assertEqual(server.arch_view(tid)["chat"][-1]["told"], ["j0000d01"])
        self.assertEqual(server.arch_view()["chat"][-1]["told"], ["j0000d02"])
        rules.change(lambda items: [i.update(wake="telling") for i in items if i["id"] == "j0000d01"])
        jobwake.FIRST[0] = True
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)
        self.assertEqual(self.wake("j0000d01"), "told")

    def test_forged_inbox_entries_do_not_wake_either_conversation(self):
        tid = server.arch_new()
        with mock.patch.dict(server.ARCH_RUN, busy=True):
            w = server.arch_message("real", tid=tid)
        root = server.arch_state()
        root["waiting"] = [w]
        server.arch_thread(root, tid)["waiting"][0]["text"] = "altered"
        server.arch_save(root)
        rules.change(lambda items: items.append(dict(id="j0000d03", kind="job", status="done", wake="pending")))
        server.arch_inbox()
        self.assertFalse(self.started)
        self.assertEqual(self.wake("j0000d03"), "pending")
        with self.assertRaises(ValueError):
            server.arch_message("unknown", tid="../bad")
        root["threads"] *= 2
        server.arch_save(root)
        with self.assertRaises(ValueError):
            server.arch_new()

    def test_mutable_transcript_cannot_choose_a_session_or_redirect_and_ack_a_job(self):
        import logbook
        import runlog
        tid = server.arch_new()
        server.arch_message("first", tid=tid)
        self.turns()
        session = server.arch_thread(server.arch_state(), tid)["session"]
        turn = cast.new_run()
        env = logbook.give(turn, "turn", "main", arch_thread=tid, turn=turn)
        self.addCleanup(logbook.drop, turn)

        def post(path, body, headers, at):
            self.assertEqual(path, "/api/log")
            return logbook.post(body, headers["X-Lab-Caller"])

        with (mock.patch.dict(server.ARCH_RUN, turn=turn), mock.patch.dict(os.environ, dict(env, LAB_PORT="1234", LAB_TURN="forged")),
              mock.patch.object(runlog.ask, "call", side_effect=post)):
            job = send.put("test", "request", "worker-session")
        self.assertEqual(job["turn"], turn)
        self.assertIn("error", logbook.post(dict(state=project.STATE, register_job={}), "no-caller"))
        jid = job["id"]
        root = server.arch_state()
        root.update(session=session, started=True, chat=[dict(role="you", text="copied", origin_turn=turn, told=[jid])])
        server.arch_thread(root, tid).update(session="forged", started=True)
        server.arch_save(root)
        rules.change(lambda items: [i.update(status="done", ended=42, wake="telling", turn="forged") for i in items if i["id"] == jid])
        jobwake.closed(send.find(jid), "protected")
        jobwake.FIRST[0] = True
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.commands[-1][self.commands[-1].index("--resume") + 1], session)
        self.assertIn("protected", self.texts[-1])
        self.assertEqual(server.arch_view(tid)["chat"][-1]["told"], [jid])
        self.assertTrue(server.arch_view()["fresh"])
        server.arch_message("main")
        self.turns()
        self.assertNotIn("--resume", self.commands[-1])
        self.assertNotEqual(server.arch_state()["session"], session)

    def test_legacy_interrupted_and_missing_thread_reports_require_manual_review(self):
        import chat_pick
        self.job("j0000e01", turn="unknown", tid="missing")
        self.job("j0000e02", wake="telling")
        self.job("j0000e03")
        for jid in ("j0000e02", "j0000e03"):
            chat_pick.put("report/" + jid, closed=None)
        server.arch_inbox()
        self.assertFalse(self.started)
        self.assertCountEqual(server.arch_view()["review_jobs"], ["j0000e01", "j0000e02", "j0000e03"])
        self.assertTrue(chat_pick.mine("report/j0000e01")["closed"])

    def test_unacknowledged_reports_stay_visible_after_queue_changes(self):
        import jobkeep
        jobwake.due()
        self.job("j0000f01")
        self.job("j0000f02", wake="told")
        self.job("j0000f03", wake="telling")
        jobkeep.keep(send.find("j0000f01"))
        self.addCleanup(os.unlink, os.path.join(send.DIR, "j0000f01.json"))
        rules.change(lambda items: items.remove(next(i for i in items if i["id"] == "j0000f01")))
        server.arch_inbox()
        self.assertFalse(self.started)
        self.assertCountEqual(server.arch_view()["review_jobs"], ["j0000f01", "j0000f02", "j0000f03"])

    def test_a_stale_copy_does_not_duplicate_a_deliverable_report_in_main(self):
        self.job("j0000f04")
        rules.change(lambda items: items.append(dict(send.find("j0000f04"), ended=2)))
        self.assertEqual(server.arch_view()["review_jobs"], [])
        server.arch_inbox()
        self.assertEqual(server.arch_view()["review_jobs"], [])
        self.assertEqual(self.turns(), 1)
        self.assertEqual(server.arch_view()["review_jobs"], [])

    def test_manual_job_notice_stays_with_renamed_archived_main(self):
        tid = server.arch_new("Main")
        server.arch_edit("main", "rename", {"was": "Main", "title": "General"})
        server.arch_edit("main", "archive", {"archived": True})
        self.job("j0000e01", tid="missing")
        self.job("j0000e02", tid=tid)
        other = server.arch_view(tid)
        self.assertEqual(other["review_jobs"], [])
        main, selected = other["threads"]
        self.assertEqual((main["id"], main["title"], main["archived"], main["review_count"]), ("main", "General", True, 1))
        self.assertNotIn("review_count", selected)
        self.assertEqual(server.arch_view()["review_jobs"], ["j0000e01"])
        self.assertFalse(self.started)

    def test_start_or_save_failure_keeps_waiting_message_verified(self):
        with mock.patch.dict(server.ARCH_RUN, busy=True):
            server.arch_message("keep me")
        with mock.patch.object(server.threading.Thread, "start", side_effect=RuntimeError("busy")):
            server.arch_inbox()
        self.assertFalse(server.ARCH_RUN["busy"])
        self.assertTrue(server.arch_view()["waiting"][0]["verified"])
        server.arch_inbox()
        with mock.patch.object(server, "arch_save", side_effect=OSError("disk full")):
            self.assertEqual(self.turns(), 0)
        self.assertFalse(server.ARCH_RUN["busy"])
        self.assertTrue(server.arch_view()["waiting"][0]["verified"])
        import chat_pick
        server.arch_inbox()
        with mock.patch.object(chat_pick, "put_many", side_effect=OSError("guard disk full")):
            self.assertEqual(self.turns(), 0)
        self.assertFalse(server.ARCH_RUN["busy"])
        self.assertTrue(server.arch_view()["waiting"][0]["verified"])
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(server.arch_view()["waiting"], [])
        self.assertEqual([m["text"] for m in server.arch_state()["chat"] if m["role"] == "you"], ["keep me"])

    def test_interleaved_threads_do_not_batch_past_an_older_message(self):
        tid = server.arch_new("Notes")
        with mock.patch.dict(server.ARCH_RUN, busy=True):
            server.arch_message("first in Notes", tid=tid)
            server.arch_message("second in Main")
            server.arch_message("third in Notes", tid=tid)
            server.arch_message("fourth in Notes", tid=tid)
        server.arch_inbox()
        self.assertEqual(self.turns(), 3)
        self.assertIn("first in Notes", self.texts[0])
        self.assertIn("second in Main", self.texts[1])
        self.assertIn("third in Notes", self.texts[2])
        self.assertIn("fourth in Notes", self.texts[2])

    def test_a_new_message_does_not_jump_another_threads_queue_after_restart(self):
        tid = server.arch_new("Notes")
        with mock.patch.dict(server.ARCH_RUN, busy=True):
            server.arch_message("waiting in Notes", tid=tid)
        server.arch_message("new in Main")
        self.assertEqual(self.turns(), 2)
        self.assertIn("waiting in Notes", self.texts[0])
        self.assertIn("new in Main", self.texts[1])

    def test_queued_messages_keep_their_accepted_choices_in_separate_turns(self):
        with (mock.patch.object(cast, "family_problem", return_value=None), mock.patch.dict(server.ARCH_RUN, busy=True)):
            for model in ("opus", "sonnet"):
                pick = dict(family="claude", model=model)
                self.assertIsNone(server.arch_pick(pick))
                server.arch_message("use " + model, shown=dict(pick=pick))
            server.arch_pick(None)
        server.arch_inbox()
        self.assertEqual(self.turns(), 2)
        self.assertEqual([cmd[cmd.index("--model") + 1] for cmd in self.commands], ["opus", "sonnet"])

    def test_a_failed_report_only_holds_its_own_thread_after_restart(self):
        tid = server.arch_new("Notes")
        self.job("j0000d11", wake="telling", tid=tid)
        self.job("j0000d12", wake="telling")
        self.answer = BAD
        server.arch_inbox()
        self.started.pop(0)()
        self.assertIn("j0000d11", self.texts[0])
        self.answer = GOOD
        self.assertEqual(self.turns(), 1)
        self.assertEqual(server.arch_view()["chat"][-1]["told"], ["j0000d12"])
        self.assertEqual(self.wake("j0000d11"), "pending")
        server.arch_message("try again", tid=tid)
        self.assertEqual(self.turns(), 2)
        self.assertEqual(server.arch_view(tid)["chat"][-1]["told"], ["j0000d11"])
        self.assertEqual(sum("j0000d12" in text for text in self.texts), 1)

    def test_delivery_events_follow_receipts_and_do_not_trigger_duplicate_turns(self):
        import events
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(server, "emit_event", side_effect=lambda kind, **data: events.append(folder, kind, **data)):
            jid = "j0000d33"
            self.job(jid)
            self.report(jid, "private report")
            self.answer = BAD
            server.arch_inbox()
            self.assertEqual(self.turns(), 1)
            self.answer = GOOD
            self.assertIsNone(server.arch_start("hello"))
            self.assertEqual(self.turns(), 2)
            rows = events.tail(folder, kind="job_wake")
            self.assertEqual([(r["id"], r["status"]) for r in rows], [(jid, "pending"), (jid, "delivered")])
            self.assertEqual(rows[1]["turn"], server.arch_view()["chat"][-1]["turn"])
            self.assertNotIn("private report", str(rows))
            jobwake.FIRST[0] = True
            server.arch_inbox()
            self.assertEqual(self.turns(), 0)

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

    def later(self, seconds):
        """The clock of the retry, moved on."""
        clock = mock.patch.object(jobwake.time, "time", return_value=time.time() + seconds)
        clock.start(); self.addCleanup(clock.stop)
        return clock

    def test_a_failed_delivery_is_retried_by_the_clock_and_at_most_so_often(self):
        self.job("j0000a11")
        self.answer = BAD
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        clock = self.later(jobwake.COOLDOWN - 60)
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)
        clock.stop()
        for n in range(1, jobwake.RETRIES + 1):
            clock = self.later(n * (jobwake.COOLDOWN + 60))
            server.arch_inbox()
            self.assertEqual(self.turns(), 1, n)   # with no message of the owner
            server.arch_inbox()
            self.assertEqual(self.turns(), 0, n)
            clock.stop()
        self.later(10 * 86400)
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)
        self.assertEqual(self.wake("j0000a11"), "pending")
        self.answer = GOOD
        self.assertIsNone(server.arch_start("hello"))   # his message still brings it, and clears the count
        self.assertEqual(self.turns(), 2)
        self.assertEqual(self.wake("j0000a11"), "told")
        self.assertEqual(jobwake.HOLD, {})

    def restart(self):
        """What a new server knows: nothing of the old one's memory."""
        jobwake.OWED.clear(); jobwake.HELD.clear(); jobwake.HOLD.clear(); jobwake.FIRST[0] = True

    def test_a_restart_gives_a_failed_delivery_no_new_attempts(self):
        self.job("j0000a14")
        self.answer = BAD
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.restart()
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)   # the cooldown goes on
        for n in range(1, jobwake.RETRIES + 1):
            self.restart()
            clock = self.later(n * (jobwake.COOLDOWN + 60))
            server.arch_inbox()
            self.assertEqual(self.turns(), 1, n)
            clock.stop()
        self.restart()
        clock = self.later(10 * 86400)
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)
        self.assertEqual(self.wake("j0000a14"), "pending")
        clock.stop()
        self.restart()
        self.answer = GOOD
        self.assertIsNone(server.arch_start("hello"))   # his message still brings it, and clears the count for good
        self.assertEqual(self.turns(), 2)
        self.assertEqual(self.wake("j0000a14"), "told")
        self.restart()
        self.job("j0000a15")
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)

    def test_a_count_that_could_not_be_written_holds_and_is_written_later(self):
        import chat_pick
        self.job("j0000a16")
        self.answer = BAD
        publish = chat_pick.put_many

        def full(changes):
            if any(k.startswith("wake/") for k in changes):
                raise OSError("disk full")
            publish(changes)
        with mock.patch.object(chat_pick, "put_many", full):
            server.arch_inbox()
            self.assertEqual(self.turns(), 1)
            server.arch_inbox()
            self.assertEqual(self.turns(), 0)
        self.assertEqual(self.wake("j0000a16"), "pending")
        server.arch_inbox()
        self.restart()
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)

    def test_a_first_delivery_waits_for_a_paused_provider(self):
        import usage_resume
        paths = [os.path.join(server.STATE, f) for f in (usage_resume.STATE_FILE, usage_resume.LOCK_FILE)]
        self.addCleanup(lambda: [os.remove(p) for p in paths if os.path.exists(p)])
        usage_resume.record(server.STATE, "claude", time.time() + 3600, reason="usage limit")
        self.job("j0000a17")
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)
        self.assertEqual(self.wake("j0000a17"), "pending")
        self.later(3700)
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000a17"), "told")

    def test_a_clock_retry_that_works_is_told_once(self):
        self.job("j0000a12")
        self.answer = BAD
        server.arch_inbox()
        self.turns()
        self.answer = GOOD
        self.later(jobwake.COOLDOWN + 60)
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000a12"), "told")
        rules.change(lambda items: [i.update(wake="pending") for i in items if i["id"] == "j0000a12"])   # the receipt counts, not the queue
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)

    def test_a_delivery_ended_by_a_limit_of_the_lab_waits_for_the_owner(self):
        self.job("j0000a15")
        self.answer = dict(BAD, err="The Lab ended this turn.", overdue=True)
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000a15"), "pending")
        self.later(86400)
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)   # the clock does not send it again
        self.answer = GOOD
        server.arch_message("go on")
        self.assertEqual(self.turns(), 2)   # the owner's turn, and then the report
        self.assertEqual(self.wake("j0000a15"), "told")

    def test_a_clock_retry_waits_for_the_usage_limit_of_its_provider(self):
        import usage_resume
        paths = [os.path.join(server.STATE, f) for f in (usage_resume.STATE_FILE, usage_resume.LOCK_FILE)]
        self.addCleanup(lambda: [os.remove(p) for p in paths if os.path.exists(p)])
        self.job("j0000a13")
        self.answer = dict(BAD, err="You've hit your usage limit. Resets in 2 hours.")
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        server.usage_pause("claude", self.answer["err"])   # as the real claude_follow does (the next test)
        self.answer = GOOD
        clock = self.later(3600)
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)
        clock.stop()
        self.later(3 * 3600)
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000a13"), "told")

    def test_an_undated_limit_during_a_delivery_keeps_the_longer_pause(self):
        """Through the real claude_follow, which records the limit."""
        import usage_resume
        paths = [os.path.join(server.STATE, f) for f in (usage_resume.STATE_FILE, usage_resume.LOCK_FILE)]
        self.addCleanup(lambda: [os.remove(p) for p in paths if os.path.exists(p)])
        start, later = subprocess.Popen, time.time() + 86400
        code = "print(%r); raise SystemExit(1)" % json.dumps(dict(type="result", is_error=True, result="You've hit your usage limit"))

        def limited(family, cmd, **kw):   # the pause named by another run comes while this turn goes
            usage_resume.record(server.STATE, "claude", later)
            return start([sys.executable, "-c", code], **kw)
        self.job("j0000a14")
        with mock.patch.object(server, "claude_follow", FOLLOW), mock.patch.object(server.castlib, "provider_start", limited), \
                mock.patch.object(server.shutil, "which", return_value="claude"):
            server.arch_inbox()
            self.started.pop(0)()
        self.assertIn("usage limit", server.arch_state()["chat"][-1]["text"])
        self.assertEqual(self.wake("j0000a14"), "pending")
        self.assertEqual(usage_resume.blocked_until(server.STATE, "claude"), later)

    def test_a_report_left_telling_is_delivered(self):
        self.job("j0000a02", wake="telling")
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertIn("j0000a02", self.texts[-1])
        self.assertEqual(self.wake("j0000a02"), "told")

    def test_the_owners_turn_does_not_settle_a_report_left_behind(self):
        self.job("j0000a03", wake="telling")
        with mock.patch.dict(server.ARCH_RUN, busy=True):
            server.arch_message("a message of the owner")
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

    def test_recovery_leaves_an_unreadable_queue_intact_and_retries(self):
        self.job("j0000c14", wake="telling")
        with open(rules.FILE, encoding="utf-8") as f:
            original = f.read()
        try:
            for broken in (original[:-2], "{}"):
                cast.write_atomic(rules.FILE, broken)
                self.assertEqual(jobwake.due(), [])
                self.assertTrue(jobwake.FIRST[0])
                with open(rules.FILE, encoding="utf-8") as f:
                    self.assertEqual(f.read(), broken)
        finally:
            cast.write_atomic(rules.FILE, original)
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertEqual(self.wake("j0000c14"), "told")

    def test_settlement_retries_after_a_queue_read_error(self):
        self.job("j0000c15", wake="telling")
        jobwake.take([send.find("j0000c15")])

        with mock.patch.object(rules.json, "load", side_effect=OSError("queue read failed")):
            jobwake.settle(True, "main")
        self.assertTrue(jobwake.OWED)
        self.assertEqual(self.wake("j0000c15"), "telling")
        self.assertEqual(jobwake.due(), [])
        self.assertEqual(self.wake("j0000c15"), "told")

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
        jobwake.OWED.clear(); jobwake.HELD.clear(); jobwake.HOLD.clear(); jobwake.FIRST[0] = True   # a new server
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)
        self.assertEqual(self.wake("j0000c06"), "told")

    def test_restart_after_failed_receipt_write_retries_the_whole_batch_once(self):
        import chat_pick
        ids = ("j0000c11", "j0000c12")
        for jid in ids:
            self.job(jid)
        server.arch_inbox()
        publish = chat_pick.put_many

        def interrupted(changes):
            if "report/" + ids[0] in changes:
                self.broken = 99
                raise OSError("no space for receipts")
            publish(changes)

        with mock.patch.object(chat_pick, "put_many", interrupted):
            self.assertEqual(self.turns(), 1)
        self.broken = 0
        self.assertEqual([self.wake(jid) for jid in ids], ["telling", "telling"])
        self.restart()
        self.later(jobwake.COOLDOWN + 60)   # the failed delivery counts over the restart
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        for jid in ids:
            self.assertIn(jid, self.texts[-1])
            self.assertEqual(chat_pick.mine("report/" + jid), {"delivered": send.find(jid)["ended"]})
            self.assertEqual(self.wake(jid), "told")
        jobwake.FIRST[0] = True
        server.arch_inbox()
        self.assertEqual(self.turns(), 0)

    def test_a_turn_cannot_receipt_a_replacement_closure(self):
        import chat_pick
        jid = "j0000c13"
        self.job(jid)
        server.arch_inbox()
        rules.change(lambda items: [i.update(ended=42, wake="pending") for i in items if i["id"] == jid])
        self.report(jid, "replacement")
        self.assertEqual(self.turns(), 1)
        self.assertNotIn("replacement", self.texts[0])
        self.assertIn("closed", chat_pick.mine("report/" + jid))
        self.restart()
        self.later(jobwake.COOLDOWN + 60)
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertIn("replacement", self.texts[-1])
        self.assertEqual(chat_pick.mine("report/" + jid), {"delivered": 42})

    def test_a_settled_turn_releases_its_reports(self):
        self.job("j0000c07")
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertFalse(jobwake.HELD)
        self.answer = BAD   # the owner's turn fails: it carried no report, so a report that comes now is not held back
        self.assertIsNone(server.arch_start("hello"))
        self.job("j0000c08")
        self.started.pop(0)()
        self.answer = GOOD
        self.assertEqual(self.turns(), 1)
        self.assertIn("j0000c08", self.texts[-1])
        self.assertEqual(self.wake("j0000c08"), "told")

    def test_binary_text_cannot_block_delivery_of_the_batch(self):
        for jid, text in (("j0000b01", "before\0after"), ("j0000b02", "second report")):
            self.job(jid)
            self.report(jid, text)
        server.arch_inbox()
        self.assertEqual(self.turns(), 1)
        self.assertNotIn("\0", self.texts[0])
        self.assertIn("before�after", self.texts[0])
        self.assertIn("second report", self.texts[0])
        self.assertEqual(self.wake("j0000b02"), "told")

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
        self.assertIn("unreadable", server.job_wake_text([send.find("j0000a12")]))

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
        self.assertIn("unreadable", server.job_wake_text([send.find("j0000a13")]))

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
