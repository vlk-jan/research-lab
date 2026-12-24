"""The morning briefing is written with the Herald's lessons, on either family.

    python3 -m unittest discover -s tests        (no model is called; the stand-ins of test_second_model.py record the prompt)
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # so the sibling imports when run by module name
from test_second_model import Base, answer, calls, cast, chatelaine, herald, write

MARK = "zq-marker-lesson"


class Briefing(Base):
    def setUp(self):
        self.kept_files = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None
                           for p in (os.path.join(chatelaine.BRIEF_DIR, f"{chatelaine.today()}-facts.json"), cast.log_path("herald"), cast.log_path("herald") + ".lock")}
        super().setUp()
        self.file = os.path.join(cast.ROOT, cast.registry()["herald"]["lessons"])
        self.had = open(self.file, encoding="utf-8").read() if os.path.exists(self.file) else None
        self.addCleanup(self.restore)

    def restore(self):
        for p, text in self.kept_files.items():
            if text is None:
                os.path.exists(p) and os.remove(p)
            else:
                cast.write_atomic(p, text)
        if self.had is None:
            os.path.exists(self.file) and os.remove(self.file)
        else:
            cast.write_atomic(self.file, self.had)

    def brief(self, family, lesson):
        herald(family)
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        cast.write_atomic(self.file, ("- 2026-01-01 " + MARK + "\n") if lesson else "")
        answer(result="## Today") if family == "claude" else write("## Today")
        with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None):
            path, by = chatelaine.write_briefing()
        os.remove(path)
        self.assertEqual(by, "herald")
        return calls()[0]["prompt"]

    def test_a_lesson_is_in_the_prompt_once_on_claude(self):
        self.assertEqual(self.brief("claude", True).count(MARK), 1)

    def test_a_lesson_is_in_the_prompt_once_on_chatgpt(self):
        self.assertEqual(self.brief("chatgpt", True).count(MARK), 1)

    def test_without_lessons_the_prompt_has_none(self):
        p = self.brief("claude", False)
        self.assertNotIn(MARK, p); self.assertNotIn("Lessons from earlier runs", p)


if __name__ == "__main__":
    unittest.main()
