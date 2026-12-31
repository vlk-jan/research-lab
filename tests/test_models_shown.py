"""The running list, settings and failure message follow the same route as the command."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_models import cast, server  # noqa: E402
import runlist  # noqa: E402


class Shown(unittest.TestCase):
    def setUp(self):
        self.reg = cast.registry()
        for patch in (mock.patch.object(cast, "registry", return_value=self.reg),
                      mock.patch.object(cast, "family_problem", return_value=None),
                      mock.patch.object(server, "codex_models", return_value=[]),
                      mock.patch.dict(server.ADV_RUNS, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)

    def member(self, family, cid="referee"):
        c = dict(self.reg[cid], family=family, fallback=None, settings=dict(model="test-x", effort="high"))
        self.reg[cid] = c
        return c

    def test_running_review_and_card_use_the_same_engine(self):
        for family in cast.CODEX_FAMILIES:
            c = self.member(family)
            item = dict(id="r1", who="referee", status="running", model="haiku")
            with mock.patch.object(server.rules, "load", return_value=[item]):
                row = next(r for r in runlist.running() if r["id"] == "r1")
            for m in (row, server.model_now(c)):
                self.assertEqual((m["engine"], m["family"], m["model"], m["effort"]), ("codex", family, "test-x", "high"))
            self.assertEqual(runlist.model(server, c, item), "test-x")
            self.assertEqual(runlist.model(server, c, dict(item, kind="job")), "haiku")
            self.assertIn("Codex", server.model_words(c, []))
        editor = self.member("chatgpt", "editor")
        self.assertEqual(server.model_now(editor)["engine"], "claude")

    def test_unknown_family_is_not_named_codex(self):
        c = self.member("another")
        m = runlist.model_info(server, c, {})
        self.assertEqual((m["family"], m["model"]), ("another", None))
        self.assertIn("another", server.model_words(c, []))
        self.assertNotIn("Codex", server.model_words(c, []))

    def test_hand_draft_names_the_worker_but_stops_the_host_thread(self):
        for cid in server.HAND_DRAFTS:
            self.member("chatgpt", cid)
            server.ADV_RUNS["t"] = dict(busy=True, who=cid, turn="turn", hand=True)
            row = next(r for r in runlist.running() if r["id"] == "turn")
            self.assertEqual((row["who"], row["model"], row["hand"]), (cid, server.FIX_MODEL, True))
            self.assertEqual(row["stop"], dict(route=f"/api/advisor/{cid}/stop", body=dict(thread="t", turn="turn")))

    def test_writer_chat_names_only_the_model_reported_by_the_run(self):
        self.member("chatgpt", "writer")
        chat = server.ADV_RUNS["t"] = dict(busy=True, who="writer", turn="turn")
        def shown():
            return next(r for r in runlist.running() if r["id"] == "turn")["model"]
        self.assertIsNone(shown())
        chat.update(pick=dict(family="claude", model="opus"))
        self.assertIsNone(shown())
        chat.update(model="actual")
        self.assertEqual(shown(), "actual")

    def test_stopped_before_result_names_the_program(self):
        item = dict(id="r1", who="referee", started=time.time(), no_retry=True)
        with tempfile.TemporaryDirectory(dir=server.STATE) as d, mock.patch.object(cast, "log_read", return_value=[]), \
                mock.patch.object(cast, "log_put") as put, mock.patch.object(server.subprocess, "run"), \
                mock.patch.object(server.rules, "change"), mock.patch.object(server, "prune_streams"):
            out = Path(d, "r1.jsonl")
            for family, program in (("chatgpt", "Codex"), ("metacentrum", "Codex"), ("another", "another")):
                out.write_text(json.dumps(dict(type="system", subtype="init")))
                server.rule_close(item, self.member(family), str(out), False, None)
                why = put.call_args.args[0]["result"]
                self.assertIn(program + " ended without", why)
                self.assertNotIn("Claude Code", why)
            self.assertNotIn("claude", server.failure_words(str(out), str(out) + ".err", {}, None, "Codex").lower())

    def test_a_job_keeps_the_launched_model_until_the_stream_identifies_it(self):
        job = dict(kind="job", id="j1234567", who="worker", request="Read", status="running")
        with tempfile.TemporaryDirectory(dir=server.STATE) as d, mock.patch.object(server.joblib, "DIR", d), \
                mock.patch.object(server.rules, "change", side_effect=lambda edit: edit([job])), \
                mock.patch.object(server.joblib, "jobs", return_value=[job]), mock.patch.object(server, "job_close"), \
                mock.patch.object(server, "rule_notes", return_value=None), mock.patch.object(server.shutil, "which", return_value="claude"), \
                mock.patch.object(server, "rule_cmd", return_value=["claude", "--model", "sonnet"]), \
                mock.patch.object(server.subprocess, "Popen", return_value=mock.Mock(pid=123, poll=lambda: 0)), \
                mock.patch.object(server, "agent_model", return_value="haiku"), mock.patch.dict(server.JOB_LIVE, clear=True), \
                mock.patch.dict(os.environ):
            os.environ.pop("LAB_RULE_STUB", None)
            server.rule_follow(job)
            self.assertEqual(job["launch_model"], "sonnet")
            self.assertNotIn("model", job)
            self.assertEqual(server.jobs_view()[0]["model"], "sonnet")
            self.assertEqual(runlist.model(server, self.reg["worker"], job), "sonnet")
            stream = Path(d, "stream")
            stream.write_text(json.dumps(dict(type="system", subtype="init", model="claude-sonnet-test")) + "\n")
            server.job_watch(job["id"], stream)
            self.assertEqual(server.jobs_view()[0]["model"], "claude-sonnet-test")
            self.assertEqual(runlist.model(server, self.reg["worker"], job), "claude-sonnet-test")

    def test_claude_suggestions_only_use_claude_history(self):
        c = self.member("claude", "main")
        recs = [dict(model=m) for m in ("claude-old", "gpt-x", "gemini-pro", "cluster-x")]
        recs.extend([dict(model="custom", family="claude"), dict(model="claude-other", family="metacentrum")])
        form = server.settings_html(c, recs)
        for m in ("claude-old", "custom"):
            self.assertIn(f'<option value="{m}">', form)
        for m in ("gpt-x", "gemini-pro", "cluster-x", "claude-other"):
            self.assertNotIn(m, form)

    def test_metacentrum_accepts_a_model_not_in_the_local_codex_list(self):
        self.member("metacentrum", "owl")["settings"]["model"] = "cluster-model"
        form = server.settings_html(self.member("metacentrum", "writer"))
        self.assertIn('<option value="cluster-model">', form)
        self.assertIn('input name="model" type="text" value="test-x"', form)
        self.assertIn('maxlength="80"', form)
        with mock.patch.object(cast, "set_settings", return_value=True) as saved:
            self.assertTrue(server.cast_post("writer", "settings", dict(model="meta-1.0_X"))["ok"])
            self.assertEqual(saved.call_args.args[1]["model"], "meta-1.0_X")
            for bad in ("-bad", "x" * 81, "bad model", 123):
                self.assertIn("error", server.cast_post("writer", "settings", dict(model=bad)))
            saved.assert_called_once()

    def test_fallback_is_shown_next_to_the_configured_provider(self):
        c = self.member("chatgpt", "writer")
        c["fallback"] = "claude"
        with mock.patch.dict(cast._CODEX, t=time.time()), mock.patch.object(cast, "family_now", return_value=("claude", {})):
            self.assertIn("active fallback is Claude", server.settings_html(c))
            self.assertIn("fallback", server.model_words(c, []))
