"""Gemini Herald with a synthetic agy stream and no machine or provider access."""
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_second_model_agy import Base, agy_answer, sm  # noqa: E402


class Herald(Base):
    def setUp(self):
        super().setUp()
        sm.herald("gemini", model="gemini-test", effort="high")
        sm.fallback("herald", None)
        message = dict(name="Test", who="worker", ended=time.time(), status="done", say="orchid", link="/report.md")
        self.key = sm.server.item_key(message)
        self.verdict = dict(items=[dict(key=self.key, importance="later", headline="Test", text="Done", needs_you=False)])
        for p in (mock.patch.object(sm.server, "news_today", return_value=[]), mock.patch.object(sm.server, "work_file", return_value=[message]),
                  mock.patch.object(sm.chatelaine, "briefing_facts", return_value=dict(test="orchid")), mock.patch.object(sm.chatelaine, "change"),
                  mock.patch.object(sm.chatelaine, "briefing_plain", return_value="Plain")):
            p.start()
            self.addCleanup(p.stop)

    def test_judging_and_briefing(self):
        sm.private_words(["orchid"])
        notice = Path(sm.server.STATE, "notice-gemini-herald")
        self.addCleanup(notice.unlink, missing_ok=True)
        agy_answer(self.verdict)
        sm.server.herald_once()
        self.assertEqual(sm.server.herald_load()[self.key]["text"], "Done")
        self.assertTrue(notice.exists())
        notice.unlink()
        agy_answer("## Today")
        path, by = sm.chatelaine.write_briefing(direct=True)
        self.assertEqual((by, Path(path).read_text()), ("herald", "## Today\n"))
        self.assertTrue(notice.exists())
        self.assertEqual([x["name"] for x in sm.calls()], ["agy"] * 3)
        _, judge, briefing = sm.calls()
        for call in (judge, briefing):
            self.assertFalse(call["files"] or call["key"] or call["context"])
            self.assertIn("gemini-test", call["args"])
            self.assertEqual(call["args"][call["args"].index("--effort") + 1], "high")
            self.assertIn("orchid", call["args"][1])
        self.assertEqual(json.loads(judge["args"][judge["args"].index("--json-schema") + 1]), sm.server.HERALD_SCHEMA)
        self.assertNotIn("--json-schema", briefing["args"])
        self.assertEqual([(r["model"], r["tokens_in"], r["status"]) for r in sm.cast.log_read("herald")], [("gemini (agy 1.6.3)", 28539, "done")] * 2)

    def test_no_agy(self):
        self.without("agy")
        sm.server.herald_once()
        self.assertTrue(sm.server.herald_load()[self.key]["unjudged"])
        self.assertEqual(sm.chatelaine.write_briefing(direct=True)[1], "plain")
        self.assertEqual(sm.calls(), [])

    def test_private_project(self):
        sm.private(True)
        sm.fallback("herald", "chatgpt")
        sm.answer(self.verdict)
        sm.server.herald_once()
        sm.answer(result="## Today")
        self.assertEqual(sm.chatelaine.write_briefing(direct=True)[1], "herald")
        self.assertEqual([x["name"] for x in sm.calls()], ["claude", "claude"])
        self.assertTrue(all("gemini-test" not in x["args"] for x in sm.calls()))

    def test_gemini_fallback(self):
        self.without("codex")
        sm.herald("chatgpt", model="gpt-x")
        sm.fallback("herald", "gemini")
        agy_answer(self.verdict)
        sm.server.herald_once()
        self.assertEqual([x["name"] for x in sm.calls()], ["agy", "agy"])
        self.assertNotIn("--model", sm.calls()[-1]["args"])
        agy_answer("## Today")
        with mock.patch.object(sm.cast, "lessons", return_value=["Lesson marker"]):
            self.assertEqual(sm.chatelaine.write_briefing(direct=True)[1], "herald")
        self.assertEqual(sm.calls()[-1]["args"][1].count("Lesson marker"), 1)

    def test_settings(self):
        sm.herald("claude")
        self.assertTrue(sm.server.cast_post("herald", "settings", dict(was="claude", family="gemini")).get("ok"))
        c = sm.cast.registry()["herald"]
        self.assertEqual(sm.server.model_now(c)["engine"], "agy")
        self.assertIn("experimental", sm.server.settings_html(c))
        self.assertIn("cannot be chosen", sm.server.cast_post("writer", "settings", dict(family="gemini"))["error"])


if __name__ == "__main__":
    unittest.main()
