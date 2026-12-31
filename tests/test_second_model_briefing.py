"""The morning briefing is written with the Herald's lessons, on either family.

    python3 -m unittest discover -s tests        (no model is called; the stand-ins of test_second_model.py record the prompt)
"""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # so the sibling imports when run by module name
from test_second_model import BIN, Base, answer, calls, cast, chatelaine, fallback, herald, server, write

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

    def fail_after_output(self, text):
        herald("chatgpt")
        write(text)
        with open(os.path.join(BIN, "codex"), "a", encoding="utf-8") as stub:
            stub.write('print(json.dumps(dict(type="turn.completed", usage=dict(input_tokens=12, output_tokens=3))))\n'
                       'print(json.dumps(dict(type="turn.failed", error=dict(message="interrupted"))))\nsys.exit(1)\n')

    def test_failed_judging_cannot_suppress_a_message(self):
        message = dict(name="Review", who="worker", ended=123, say="Original message")
        key = server.item_key(message)
        self.fail_after_output(json.dumps({"items": [dict(key=key, importance="skip", headline="H", text="T", needs_you=False)]}))
        with mock.patch.object(server, "news_today", return_value=[]), mock.patch.object(server, "work_file", return_value=[message]), \
                mock.patch.object(server, "HERALD_TRIES", {}):
            server.herald_once()
            self.assertNotIn(key, server.herald_load())
            server.herald_once()
        item = server.herald_load()[key]
        self.assertTrue(item["unjudged"])
        self.assertEqual((item["importance"], item["text"]), ("later", message["say"]))
        self.assertEqual([(r["status"], r["tokens_in"]) for r in cast.log_read("herald")], [("failed", 12)] * 2)

    def test_failed_briefing_uses_plain_facts(self):
        self.fail_after_output("## Incomplete draft")
        facts = dict(scored=[], lines=[], ended=[], running=[], open_items=[], waits_for_owner=[], rulings=[], since="today")
        with mock.patch.object(chatelaine, "briefing_facts", return_value=facts), mock.patch.object(chatelaine, "change"):
            path, by = chatelaine.write_briefing(direct=True)
        self.assertEqual(by, "plain")
        with open(path, encoding="utf-8") as f:
            self.assertNotIn("Incomplete draft", f.read())
        row, = cast.log_read("herald")
        self.assertEqual((row["status"], row["tokens_out"]), ("failed", 3))
        self.assertIn("interrupted", row["result"])

    def test_lesson_reaches_fallback_and_a_lost_draft_keeps_the_facts(self):
        herald("claude")
        fallback("herald", "chatgpt")
        self.without("claude")
        cast.write_atomic(self.file, "- 1.1.2026: " + MARK + "\n")
        write("Draft")
        with open(os.path.join(BIN, "codex"), "a", encoding="utf-8") as stub:
            stub.write('os.remove(args[args.index("-o") + 1])\n')
        facts = dict(scored=[], lines=[], ended=[], running=[], open_items=[], waits_for_owner=[], rulings=[], since="today")
        with mock.patch.object(chatelaine, "briefing_facts", return_value=facts), mock.patch.object(chatelaine, "change"):
            path, by = chatelaine.write_briefing(direct=True)
        call, = calls()
        self.assertEqual((call["name"], call["prompt"].count(MARK)), ("codex", 1))
        self.assertEqual(by, "plain")
        with open(path, encoding="utf-8") as f:
            self.assertIn("plain list", f.read())
        row, = cast.log_read("herald")
        self.assertEqual(row["status"], "failed")
        self.assertNotIn(MARK, row["result"])

    def test_partial_scores_stay_marked_in_plain_and_generated_briefings(self):
        records = {"demo": dict(scored=10, partial="one task failed"), "whole": dict(scored=12)}
        with mock.patch.object(chatelaine.experiment, "load", return_value=records):
            scores = chatelaine.experiments_between(1, 15)["scored"]
        self.assertEqual([x["title"] for x in scores], ["Partial result — demo", "whole"])
        facts = dict(scored=scores, lines=[], ended=[], running=[], open_items=[], waits_for_owner=[], rulings=[], since="today")
        self.assertIn("Partial result — demo", chatelaine.briefing_plain(facts, "offline"))
        herald("claude")
        answer(result="## Today")
        with mock.patch.object(chatelaine, "briefing_facts", return_value=facts), mock.patch.object(chatelaine, "change"):
            path, by = chatelaine.write_briefing(direct=True)
        self.assertEqual(by, "herald")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("**Partial results** · [demo](/experiments/demo/index.md)", text)
        self.assertNotIn("whole", text)
        self.assertNotIn("one task failed", calls()[0]["prompt"])

    def test_a_lesson_is_in_the_prompt_once_on_claude(self):
        self.assertEqual(self.brief("claude", True).count(MARK), 1)

    def test_a_lesson_is_in_the_prompt_once_on_chatgpt(self):
        self.assertEqual(self.brief("chatgpt", True).count(MARK), 1)

    def test_without_lessons_the_prompt_has_none(self):
        p = self.brief("claude", False)
        brief = chatelaine.read_page(os.path.join(chatelaine.PAGES, "guide", "briefs", "herald.md"))
        self.assertTrue(p.startswith(brief + "\n\nTheir own statement of what matters"))
        self.assertNotIn(MARK, p); self.assertNotIn("Lessons from earlier runs", p)


if __name__ == "__main__":
    unittest.main()
