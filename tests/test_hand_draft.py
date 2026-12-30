"""A Hand can suggest a fix in a finding thread without joining the reviewer’s session."""
import unittest
from unittest import mock

import test_scribe_discuss as scribe
from test_scribe_discuss import server


class HandDraft(unittest.TestCase):
    path = "/api/advisor/editor/draft"

    def setUp(self):
        self.s = scribe.ScribeDiscussion()
        self.addCleanup(self.s.doCleanups)
        self.s.setUp()
        self.tid = self.open_finding(3)
        self.check = server.checklib.load(self.s.cid)
        self.queue = self.enterContext(mock.patch.object(server.rules, "put"))
        self.edit = self.enterContext(mock.patch.object(server, "text_change"))
        self.guard = self.enterContext(mock.patch.object(server, "arch_guard", return_value=(["--guard"], None)))
        self.enterContext(mock.patch.object(server.castlib, "log_put"))
        got = dict(answer="Suggested fix.", err=None, model="sonnet", tin=11, tout=3, cost=0.1)
        self.follow = self.enterContext(mock.patch.object(server, "claude_follow", return_value=got))

    def open_finding(self, k):
        return self.s.post(self.s.path, k=k, token=self.s.tokens()[str(k)])["thread"]

    def view(self):
        return server.adv_thread_view("editor", self.tid, clicks=True)

    def thread(self):
        return server.adv_thread(server.adv_state("editor"), self.tid)

    def run_turn(self):
        self.s.worker.return_value.start.assert_called_once()
        launch = self.s.worker.call_args.kwargs
        self.assertIs(launch["target"], server.adv_turn)
        launch["target"](*launch["args"])
        self.assertFalse(server.adv_busy(self.tid))

    def test_owner_only_and_distinct_from_send_and_other_findings(self):
        self.assertNotIn("hand_token", server.adv_thread_view("editor", self.tid))
        view = self.view()
        self.assertNotEqual(view["hand_token"], view["send_token"])
        other = self.open_finding(2)
        for args in (dict(session=""), dict(site="cross-site"), dict(token=""),
                     dict(token=view["send_token"]), dict(thread=other)):
            q = dict(thread=self.tid, token=self.view()["hand_token"]) | args
            self.assertIn("error", self.s.post(self.path, **q))
        token = self.view()["hand_token"]
        key, stamp = server.APPROVE_TOKENS[token]
        server.APPROVE_TOKENS[token] = (key, stamp - 86401)
        self.assertIn("error", self.s.post(self.path, thread=self.tid, token=token))
        self.s.worker.assert_not_called()
        self.assertEqual(self.thread()["chat"], [])

    def test_fresh_hand_session_never_edits_or_reuses_review_history(self):
        server.adv_change("editor", lambda d: server.adv_thread(d, self.tid).update(
            started=True, usage=dict(tin=150, tout=40, cost=1.5),
            chat=[dict(role="you", text="unrelated earlier chat", t=1)]))
        before = self.thread()
        q = dict(thread=self.tid, token=self.view()["hand_token"], text="forged request", quote="forged evidence")
        self.assertTrue(self.s.post(self.path, **q)["ok"])
        self.assertNotIn("hand_token", self.view())
        self.run_turn()
        self.follow.assert_called_once()
        cmd, env = self.follow.call_args.args[:2]
        self.assertEqual(cmd[0], "claude")
        self.assertEqual(cmd[cmd.index("--model") + 1], "sonnet")
        self.assertNotIn("--resume", cmd)
        self.assertNotIn(before["session"], cmd)
        self.assertNotEqual(self.guard.call_args.args[0], before["session"])
        self.assertEqual(self.guard.call_args.args[1:3], ("reader", "reader"))
        self.assertIn("--guard", cmd)
        self.assertIn("--safe-mode", cmd)
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        for flag in ("--tools", "--allowed-tools"):
            self.assertEqual(cmd[cmd.index(flag) + 1], "Read,Grep,Glob")
        self.assertNotIn("LAB_CALLER", env)
        self.assertIn("Define units.", cmd[cmd.index("-p") + 1])
        self.assertNotRegex(" ".join(cmd), "forged|unrelated earlier chat|colour|Unknown term")
        after = self.thread()
        for key in ("session", "started", "usage"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(after["chat"][:1], before["chat"])
        answer = after["chat"][-1]
        self.assertEqual((answer["role"], answer["text"], answer["hand"]), ("advisor", "Suggested fix.", True))
        self.assertIn("error", self.s.post(self.path, **q))
        self.s.worker.return_value.start.assert_called_once()
        self.assertEqual(server.checklib.load(self.s.cid), self.check)
        self.queue.assert_not_called()
        self.edit.assert_not_called()

    def test_privacy_change_blocks_a_previously_visible_action(self):
        token = self.view()["hand_token"]
        with mock.patch.dict(server.project.config(), private_images=True):
            self.assertNotIn("hand_token", self.view())
            self.assertIn("error", self.s.post(self.path, thread=self.tid, token=token))
        self.s.worker.assert_not_called()
        self.assertEqual(self.thread()["chat"], [])

    def test_discard_changed_finding_during_generation(self):
        def changed(*args):
            server.checklib.change(self.s.cid, lambda c: c.update(state="open"))
            return self.follow.return_value

        self.follow.side_effect = changed
        self.assertTrue(self.s.post(self.path, thread=self.tid, token=self.view()["hand_token"])["ok"])
        self.run_turn()
        last = self.thread()["chat"][-1]
        self.assertTrue(last["error"] and last["hand"])
        self.assertIn("discarded", last["text"])
        import runview
        page = runview.parts(last["turn"])
        self.assertIn("A Hand · Fix draft", page["head"])
        self.assertEqual(page["state"], "failed")
        self.assertNotIn("Suggested fix.", str(self.view()))

    def test_stop_only_the_current_hand(self):
        def stop(*args):
            busy = self.view()
            self.assertTrue(busy["hand"])
            import runview
            head = runview.parts(busy["turn"])["head"]
            self.assertIn("A Hand · Fix draft", head)
            self.assertIn("/api/advisor/editor/stop", head)
            self.assertNotIn("hand_token", busy)
            path = "/api/advisor/editor/stop"
            self.assertIn("error", self.s.post(path, thread=self.tid, turn="stale"))
            self.assertTrue(self.s.post(path, thread=self.tid, turn=busy["turn"])["ok"])
            return self.follow.return_value

        self.follow.side_effect = stop
        self.assertTrue(self.s.post(self.path, thread=self.tid, token=self.view()["hand_token"])["ok"])
        self.run_turn()
        last = self.thread()["chat"][-1]
        self.assertTrue(last["stopped"] and last["hand"])
        self.assertFalse(self.thread()["started"])
        self.assertNotIn("Suggested fix.", last["text"])
        self.assertIn("hand_token", self.view())

    def test_stale_finding_before_click(self):
        token = self.view()["hand_token"]
        server.checklib.change(self.s.cid, lambda c: c["findings"][2].update(aim="Changed"))
        self.assertNotIn("hand_token", self.view())
        self.assertIn("error", self.s.post(self.path, thread=self.tid, token=token))
        self.s.worker.assert_not_called()

    def test_stale_finding_after_click(self):
        self.assertTrue(self.s.post(self.path, thread=self.tid, token=self.view()["hand_token"])["ok"])
        server.checklib.change(self.s.cid, lambda c: c.update(state="open"))
        self.run_turn()
        self.follow.assert_not_called()
        self.queue.assert_not_called()
        self.edit.assert_not_called()
