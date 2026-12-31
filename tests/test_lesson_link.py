"""Only a final Archmage suggestion can offer text for the owner's lesson box."""
import html
import io
import json
import re
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from test_run_log import cast, server
import owner
import seal


class LessonLink(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(seal, "KEY", b"k" * 32), mock.patch.object(owner, "SESSIONS", ["owner"]),
                  mock.patch.object(server, "settings_html", return_value=""), mock.patch.object(server, "jobs_view", return_value=[]),
                  mock.patch.object(server, "shell", side_effect=lambda title, cur, body, *a: body)):
            p.start()
            self.addCleanup(p.stop)

    def reply(self, text, **kw):
        m = dict(dict(role="archmage", text=text), **kw)
        with mock.patch.object(server, "arch_state", return_value=dict(chat=[m])):
            return server.arch_view()["chat"][0]["html"]

    def address(self, text):
        body = self.reply(text)
        match = re.search(r'href="([^"]+)"', body)
        self.assertIsNotNone(match, body)
        return html.unescape(match[1])

    def request(self, path, body=None, session=""):
        h = object.__new__(server.H)
        raw = json.dumps(body).encode()
        h.local, h.send = lambda: True, mock.Mock()
        h.headers = {"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json", "Content-Length": str(len(raw)), "X-Lab-Owner": session}
        h.path, h.rfile = path, io.BytesIO(raw)
        h.do_GET() if body is None else h.do_POST()
        return h.send.call_args.args[0], h.send.call_args.kwargs.get("code", 200)

    def test_final_line_only_and_known_roles(self):
        for role in ("the Judge", "Judge", "review-referee", "referee"):
            u = urlsplit(self.address("Done.\n\nLesson for " + role + ": X & <b>\n\n"))
            self.assertEqual(u.path, "/cast/referee")
            self.assertEqual(u.fragment, "lesson-suggestion")
            self.assertEqual(parse_qs(u.query)["chat"], ["closed"])
            self.assertEqual(parse_qs(u.query)["lesson"], ["X & <b>"])
        self.assertNotIn("?lesson=", self.reply("Lesson for nobody: X"))

    def test_no_suggestions_from_examples_or_other_voices(self):
        line = "Lesson for audit: X"
        for text in (line + "\nMore.", "```md\n" + line, "~~~\n" + line, "````\n```\n" + line, "    " + line):
            self.assertNotIn("?lesson=", self.reply(text))
        for kw in (dict(stopped=True), dict(error=True), dict(role="advisor")):
            self.assertNotIn("?lesson=", self.reply(line, **kw))
        self.assertIn("?lesson=", self.reply("```\nexample\n```\n" + line))
        self.assertNotIn("?lesson=", server.adv_html(line, 0))
        with mock.patch.object(server, "ask_owl", return_value=(line, None)):
            body, status = self.request("/api/ask", dict(question="Why?"), "owner")
            self.assertEqual(status, 200)
            self.assertNotIn("?lesson=", json.loads(body)["html"])

    def test_signed_link_offers_escaped_text_and_never_fills_or_adds_it(self):
        lesson = 'a </textarea><script> & "x"'
        with mock.patch.object(cast, "write_atomic") as save:
            link = self.address("Lesson for audit: " + lesson)
            page, status = self.request(link)
            self.assertEqual(status, 200)
            self.assertEqual(page.count(f'id="{urlsplit(link).fragment}"'), 1)
            self.assertNotIn('id="pg-lessons"', page)
            self.assertIn('data-lesson="' + html.escape(lesson) + '"', page)
            self.assertRegex(page, r'<textarea id="lesson-in"[^>]*></textarea>')
            self.assertNotIn("</textarea><script>", page)
            denied, code = self.request("/api/cast/audit/lesson", dict(add=lesson))
            self.assertEqual(code, 403, denied)
            save.assert_not_called()
            reply, code = self.request("/api/cast/audit/lesson", dict(add=lesson), "owner")
            self.assertTrue(json.loads(reply).get("ok"), reply)
            save.assert_called_once()
            self.assertIn(lesson, save.call_args.args[1])

    def test_reopening_a_saved_suggestion_reflects_add_and_delete(self):
        lesson = "Check  the totals again."
        link = self.address("Lesson for audit: " + lesson)
        path = "/api/cast/audit/lesson"
        added, _ = self.request(path, dict(add=lesson), "owner")
        entry = json.loads(added)["lessons"][-1]
        try:
            page, _ = self.request(link)
            self.assertIn('id="lesson-suggestion">That lesson is already in the file.', page)
            self.assertNotIn("Copy to the lesson box", page)
        finally:
            deleted, _ = self.request(path, dict(delete=entry), "owner")
            self.assertTrue(json.loads(deleted).get("ok"), deleted)
        self.assertIn("Copy to the lesson box", self.request(link)[0])

    def test_hidden_characters_cannot_be_offered_for_copy(self):
        link = self.address("Lesson for audit: Check\u200b totals.")
        page, _ = self.request(link)
        self.assertIn("a character that cannot be seen", page)
        self.assertNotIn("Copy to the lesson box", page)

    def test_link_cannot_be_retargeted_or_reused_after_restart(self):
        link = self.address("Lesson for audit: Check totals.")
        for path in (link.split("&mark=")[0], link.replace("/audit", "/referee"), link.replace("totals", "averages"), link.replace("&mark=", "&mark=é")):
            self.assertNotIn('data-lesson="Check ', self.request(path)[0])
        with mock.patch.object(seal, "KEY", b"new" * 10):
            self.assertNotIn('data-lesson="Check ', self.request(link)[0])
