"""A Builder run signs only its own findings, on the running Lab."""
import os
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
