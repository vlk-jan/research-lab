"""First-turn orientation, using the real Archmage turn with a stand-in for the provider."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_run_log import cast, project, server, work


class Start(unittest.TestCase):
    def setUp(self):
        import chat_pick
        d = tempfile.TemporaryDirectory(dir=project.STATE)
        self.addCleanup(d.cleanup)
        self.base = Path(d.name)
        self.facts = dict(since="yesterday", lines=[dict(id="open", title="Compare controls", state="open")],
                          scored=[], ended=[], running=[], open_items=[], waits_for_owner=[], rulings=[])
        self.follow = mock.Mock(return_value=dict(answer="Ready", err=None, model="stub", tin=1, tout=1, cost=0))
        for patch in (mock.patch.object(server, "claude_follow", self.follow), mock.patch.object(server, "arch_inbox"),
                      mock.patch.object(server, "ARCH_RUN", dict(server.ARCH_RUN, stopped=False)),
                      mock.patch.object(server, "ARCH_FILE", str(self.base / "archmage.json")),
                      mock.patch.object(chat_pick, "path", return_value=str(self.base / "chats.json")),
                      mock.patch.object(work, "PATH", str(self.base / "work.json")),
                      mock.patch.object(cast, "LOG_DIR", str(self.base / "log")),
                      mock.patch.object(server.chat, "PAGES", str(self.base / "pages")),
                      mock.patch.object(server.chat, "STATE", str(self.base / "state")),
                      mock.patch.dict(os.environ, PATH="/usr/bin:/bin")):
            patch.start()
            self.addCleanup(patch.stop)
        self.log = self.base / "pages" / "log"
        self.log.mkdir(parents=True)
        for day in ("2026-09-11", "2026-09-08"):
            (self.log / (day + ".md")).touch()
        self.gather = mock.Mock(return_value=self.facts)
        p = mock.patch.object(server.chat, "briefing_facts", self.gather)
        p.start()
        self.addCleanup(p.stop)

    def send(self, message, **kw):
        server.arch_run(message, **kw)
        return self.follow.call_args.args[0][2]

    def test_only_the_first_turn_gets_facts_and_the_chat_keeps_the_message(self):
        self.facts["open_items"] = [dict(what="Check the plots", next="")]
        first = self.send("Where are we?")
        self.assertTrue(first.startswith("The Lab's records at "))
        self.assertTrue(first.endswith("Where are we?"))
        self.assertIn("Compare controls", first)
        self.assertIn("Check the plots", first)
        self.assertNotIn("Herald could not", first)
        self.assertNotIn("state/archmage/", first)
        self.assertEqual(self.send("Next?"), "Next?")
        self.gather.assert_called_once_with()
        self.assertEqual([m["text"] for m in server.arch_state()["chat"] if m["role"] == "you"], ["Where are we?", "Next?"])

    def test_a_job_report_can_open_the_conversation(self):
        previous = self.base / "state" / "archmage"
        previous.mkdir(parents=True)
        for day in ("20260911", "20260910"):
            (previous / (day + "-000000-000000000.json")).touch()
        prompt = self.send("Job ended", rule="a job he sent ended")
        self.assertIn("Compare controls", prompt)
        self.assertIn("state/archmage/20260911-000000-000000000.json", prompt)
        self.assertNotIn("20260910", prompt)
        self.assertTrue(prompt.endswith("Job ended"))

    def test_similarly_named_jobs_do_not_hide_an_approval_on_the_first_turn(self):
        chat = server.chat
        waiting = [dict(name="Approval: sweep-large", status="waiting"), dict(name="Check sweep", status="waiting")]
        with mock.patch.object(chat, "read_record", return_value=waiting), \
                mock.patch.object(chat.experiment, "load", return_value={"sweep-large": {}, "sweep": {}}), \
                mock.patch.object(chat.experiment, "status", return_value=dict(offer=True, ready=None)):
            self.facts["waits_for_owner"] = chat.waiting_for_owner()
        prompt = self.send("What needs me?")
        self.assertIn("[Approval: sweep](/experiments/sweep/index.md)", prompt)
        self.assertEqual(prompt.count("Approval: sweep-large"), 1)
        self.assertIn("Check sweep", prompt)

    def test_failed_briefing_leaves_the_message_intact(self):
        self.gather.side_effect = ValueError("unreadable record")
        self.assertEqual(self.send("Tell me more"), "Tell me more")
        self.assertEqual(server.prompt_arg(server.chat.first_turn("--help")), " --help")

    def test_the_paths_survive_a_long_list(self):
        self.facts["waits_for_owner"] = [dict(what="Review", note="review this experiment")] * 500
        prompt = self.send("Hello")
        self.assertLess(len(prompt) - len("Hello"), 3000)
        for path in ("pages/index.md", "pages/log/2026-09-11.md", "pages/open-items.md", "pages/findings/order.md"):
            self.assertIn(project.LABREL + "/" + path, prompt)
        self.assertNotIn("2026-09-08", prompt)
        self.assertTrue(prompt.endswith("Hello"))

    def test_long_utf8_argument_keeps_the_message_only(self):
        message = "é" * 65535
        self.assertEqual(self.send(message), message)

    def test_a_pipe_in_place_of_the_record_is_ignored(self):
        record = self.base / "chatelaine.json"
        os.mkfifo(record)
        with mock.patch.object(server.chat, "FILE", str(record)):
            self.gather.side_effect = lambda: dict(self.facts, **server.chat.load())
            self.assertIn("Compare controls", self.send("Hello"))

    def test_slow_reader_does_not_hold_the_turn_or_accumulate_readers(self):
        release, started = threading.Event(), threading.Event()

        def slow():
            started.set()
            release.wait(5)
            return self.facts

        self.gather.side_effect = slow
        try:
            with mock.patch.object(server.chat, "FIRST_WAIT", 0.1):
                before = time.monotonic()
                self.assertEqual(server.chat.first_turn("Hello"), "Hello")
                self.assertTrue(started.is_set())
                self.assertEqual(server.chat.first_turn("Next"), "Next")
                self.gather.assert_called_once_with()
                self.assertLess(time.monotonic() - before, 2)
        finally:
            release.set()
            with server.chat.FIRST_LOCK:
                pass
