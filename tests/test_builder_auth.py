"""A Builder run signs only its own findings, on the running Lab."""
import io
import json
import os
import re
import tempfile
import unittest
from unittest import mock

from test_run_log import server
import commit
import logbook


class BuilderAuth(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(dir=server.STATE))
        self.enterContext(mock.patch.object(commit, "BUILDER", os.path.join(folder, "builder.json")))
        self.enterContext(mock.patch.object(logbook, "BUILDER_POINTS", {}))
        self.rid = server.castlib.new_run()
        self.key = self.give(self.rid)
        self.f = dict(title="Repeated sum", where="src/a.py:3", what="Adds a value twice.", fix=None,
                      results=True, size="hour", copies=False)

    def give(self, rid, kind="rule", who="maintainability", because=commit.RULE_COMMIT):
        self.addCleanup(logbook.drop, rid)
        return logbook.give(rid, kind, who, rule_run=rid, because=because)["LAB_CALLER"]

    def post(self, key, **change):
        return logbook.post(dict(state=server.STATE, builder_finding=dict(self.f, **change), rule_run=self.rid), key)

    def test_discussion_rechecks_proposal_and_finding(self):
        import owner
        self.post(self.key)
        logbook.drop(self.rid)
        files = ["src/a.py"]
        p = commit.commit_queue.fit(dict(t=1, message="Review", head="abc", builder_run=self.rid,
                                         builder_files=files, builder_hashes={files[0]: "hash"}))
        item = dict(id=self.rid, status="done", because=commit.RULE_COMMIT, who="maintainability",
                    request=commit.builder_request(commit.RULE_COMMIT, files))
        rec = dict(via="rule:" + self.rid, status="done", ruling="fine", rule_run=self.rid)

        def changes(builder_hashes):
            builder_hashes[files[0]] = "hash"
            return dict(busy=False, head="abc", files=[dict(path=files[0], kind="code", status="new", marks=[], text=True)])

        folder = self.enterContext(tempfile.TemporaryDirectory(dir=server.STATE))
        with (mock.patch.object(server, "ADV_DIR", folder), mock.patch.object(server, "APPROVE_TOKENS", {}),
              mock.patch.object(commit, "changes", side_effect=changes), mock.patch.object(commit, "load", return_value=dict(proposal=p)),
              mock.patch.object(server.rules, "load", return_value=[item]), mock.patch.object(owner, "SESSIONS", ["ok"]),
              mock.patch.object(server.castlib, "review_log", return_value=[rec]), mock.patch.object(server.threading, "Thread") as worker):
            h = mock.Mock(path="/api/commit/builder", headers={"Sec-Fetch-Site": "same-origin"})
            server.H.do_GET(h)
            self.assertNotIn("data-builder-point", json.loads(h.send.call_args.args[0])["html"])
            h.headers["X-Lab-Owner"] = "ok"
            server.H.do_GET(h)
            html = json.loads(h.send.call_args.args[0])["html"]
            token = re.search(r'data-builder-point="1" data-token="([^"]+)"', html)[1]
            q = dict(point=1, token=token, quote="forged")
            role = "maintainability"
            self.assertIn("error", server.adv_post(role, "finding", q))
            # the click itself goes through the real route, which must hand the owner's session to the token
            body = json.dumps(q).encode()
            h = mock.Mock(path=f"/api/advisor/{role}/finding", client_address=("127.0.0.1", 1), rfile=io.BytesIO(body),
                          headers={"Sec-Fetch-Site": "same-origin", "X-Lab-Owner": "ok", "Content-Length": str(len(body))})
            server.H.do_POST(h)
            first = json.loads(h.send.call_args.args[0])
            self.assertIn("error", server.adv_post(role, "finding", q, session=True))
            tid = first["thread"]
            view = server.adv_thread_view(role, tid, clicks=True)
            self.assertIn("Repeated sum", view["pending"]["quote"])
            self.assertNotIn("forged", view["pending"]["quote"])
            self.assertFalse(view["chat"])
            p["builder_hashes"][files[0]] = "changed"
            self.assertIn("error", server.adv_post(role, "draft", dict(thread=tid, token=view["hand_token"]), session=True))
            self.assertIn("error", server.adv_post(role, "send", dict(thread=tid, token=view["send_token"], text="Why?"), session=True))
            self.assertIsNone(server.builder_topic(1))
            p["builder_hashes"][files[0]] = "hash"
            item["status"] = "running"
            self.assertIsNone(server.builder_topic(1))
            item["status"] = "done"
            fs = commit.findings_of(self.rid)
            self.assertEqual(server.builder_topics(p, fs + fs), {})
            self.assertEqual(server.builder_topics(p, [dict(fs[0], title="changed")]), {})
            worker.assert_not_called()

    def test_only_the_active_builder_can_record_a_finding(self):
        for key in ("", "wrong", self.give("other")):
            self.assertIn("error", self.post(key))
        self.assertIn("error", self.post(self.give(self.rid, "job")))
        self.assertIn("error", self.post(self.give(self.rid, who="referee")))
        key = self.give(self.rid)
        self.assertIn("error", self.post(self.key))
        logbook.drop(self.rid)
        self.assertIn("error", self.post(key))
        self.assertEqual(commit.findings_of(self.rid), [])
        self.assertEqual(logbook.BUILDER_POINTS, {})

    def test_marker_binds_original_text_position_and_run(self):
        for change in (dict(title=""), dict(size=[]), dict(n=3), dict(results=1), dict(copies="false"),
                       dict(fix="x" * 2001), dict(what="hidden\u200b"), dict(where="\ud800")):
            self.assertIn("error", self.post(self.key, **change))
        self.assertEqual(self.post(self.key), dict(ok=True, n=1))
        row, = commit.findings_of(self.rid)
        logbook.drop(self.rid)
        self.assertTrue(logbook.builder_verified(self.rid, row))
        self.assertFalse(logbook.builder_verified("other", row))
        for change in (dict(n=2), dict(n=[]), dict(n=True), dict(what="Changed"), dict(results=False)):
            self.assertFalse(logbook.builder_verified(self.rid, dict(row, **change)))
        self.give(self.rid)
        self.assertFalse(logbook.builder_verified(self.rid, row))

    def test_daily_finding_cannot_stand_in_for_a_proposal(self):
        key = self.give(self.rid, because=commit.RULE_DAILY)
        self.assertTrue(self.post(key)["ok"])
        row, = commit.findings_of(self.rid)
        self.assertFalse(logbook.builder_verified(self.rid, row))

    def test_environment_alone_cannot_claim_a_run_and_manual_notes_stay_local(self):
        with mock.patch.dict(os.environ, LAB_SENT_BY="rule", LAB_RULE_RUN=self.rid, LAB_CALLER=""):
            with self.assertRaises(SystemExit):
                commit.add_finding(self.f)
        with mock.patch.dict(os.environ, LAB_SENT_BY="terminal", LAB_RULE_RUN=self.rid):
            rid, n = commit.add_finding(self.f)
        self.assertTrue(rid.startswith("hand-"))
        self.assertEqual(n, 1)
        self.assertEqual(commit.findings_of(self.rid), [])
        self.assertEqual(logbook.BUILDER_POINTS, {})
