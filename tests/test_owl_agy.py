"""Gemini owl dispatch with a synthetic command line only."""
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_second_model_agy import Base, agy, agy_answer, sm  # noqa: E402
import chat_pick  # noqa: E402


class Owl(Base):
    def setUp(self):
        super().setUp()
        sm.herald("gemini", cid="owl", model="gemini-test", effort="high")
        sm.fallback("owl", "claude")
        agy_answer("Sample answer.")

    def test_only_the_page(self):
        page = Path(sm.server.PAGES, "synthetic-owl.md")
        page.write_text("test page")
        self.addCleanup(page.unlink)
        ran = {}
        original = agy.agy_json

        def checked(*args, **kw):
            self.assertTrue(sm.server.OWL_RUN)
            return original(*args, **kw)

        with mock.patch.object(agy, "agy_json", checked):
            text, error = sm.server.ask_owl(page.name, "", "Sample question?", [dict(role="owl", family="claude", text="old")], ran=ran)
        self.assertEqual((text, error), ("Sample answer.", None))
        self.assertEqual(ran, dict(family="gemini", model="gemini-test"))
        self.assertFalse(sm.server.OWL_RUN)
        self.assertEqual([c["name"] for c in sm.calls()], ["agy", "agy"])
        call = sm.calls()[-1]
        self.assertIn("You (on claude", call["args"][1])
        self.assertEqual(call["files"], [f"{sm.project.LABREL}/pages/{page.name}"])
        self.assertIn("gemini-test", call["args"])
        self.assertEqual(call["args"][call["args"].index("--effort") + 1], "high")
        rec = sm.cast.log_read("owl")[-1]
        self.assertEqual((rec["status"], rec["tokens_in"], rec["tokens_out"]), ("done", 28539, 2213))
        self.assertNotIn("Sample", str(rec))

    def test_without_agy(self):
        self.without("agy")
        sm.answer(result="Claude answer")
        ask = sm.server.ask_owl
        self.assertIn("agy", ask("", "", "Q", [], pick=dict(family="gemini"))[1])
        self.assertEqual(ask("", "", "Q", []), ("Claude answer", None))
        self.assertEqual([c["name"] for c in sm.calls()], ["claude"])

    def test_private_project(self):
        sm.private(True)
        sm.answer(result="Claude answer")
        self.assertIn("private", sm.server.ask_owl("", "", "Q", [], pick=dict(family="gemini"))[1])
        self.assertEqual(sm.server.ask_owl("", "", "Q", []), ("Claude answer", None))
        self.assertEqual([c["name"] for c in sm.calls()], ["claude"])

    def test_private_words_allow_pick(self):
        sm.herald("claude", cid="owl", model="opus")
        sm.private_words(["orchid"])
        self.assertEqual(sm.server.ask_owl("", "", "Explain orchid", [], pick=dict(family="gemini")), ("Sample answer.", None))
        self.assertNotIn("opus", sm.calls()[-1]["args"])
        self.assertTrue(any(n["who"] == "owl" and n["provider"] == "Gemini" for n in sm.server.private_notices()))
        self.addCleanup(Path(sm.server.STATE, "notice-gemini-owl").unlink, missing_ok=True)

    def test_settings(self):
        def owl():
            return sm.cast.registry()["owl"]
        with mock.patch.dict(sm.server.CODEX_MODELS, t=time.time(), items=["gpt-test"]):
            form = sm.server.settings_html(owl())
            self.assertIn('<option value="gemini" selected>Gemini', form)
            self.assertIn('value="gemini-test"', form)
            self.assertEqual(chat_pick.models("gemini"), ["gemini-test"])
            self.assertIn("error", sm.server.cast_post("owl", "settings", dict(model="--help")))
            self.assertIn("error", sm.server.cast_post("owl", "settings", dict(effort="max")))
            self.assertTrue(sm.server.cast_post("owl", "settings", dict(model="other", effort="high")).get("ok"))
            self.assertEqual(sm.server.model_now(owl())["model"], "other")
            for cid in ("writer", "main"):
                self.assertIn("cannot be chosen", chat_pick.pick_problem(cid, dict(family="gemini")))

    def test_doctor(self):
        def row():
            result = subprocess.run([sys.executable, os.path.join(sm.APP, "lab.py"), "doctor", sm.project.LAB],
                                    capture_output=True, text=True, check=True)
            return next(line for line in result.stdout.splitlines() if "agy (Gemini)" in line)
        self.assertIn("1.6.3; used by The owl", row())
        sm.private(True)
        self.assertIn("not used", row())
        self.assertEqual([c["args"] for c in sm.calls() if c["name"] == "agy"], [["--version"]])


if __name__ == "__main__":
    unittest.main()
