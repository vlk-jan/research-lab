"""A Scribe discussion uses only the visible finding, with no edit or automatic turn."""
import io
import json
import re
import tempfile
import unittest
from unittest import mock

from test_second_model import server
import owner


class ScribeDiscussion(unittest.TestCase):
    def setUp(self):
        for obj, attr in ((server, "ADV_DIR"), (server.checklib, "DIR")):
            folder = self.enterContext(tempfile.TemporaryDirectory(dir=server.STATE))
            self.enterContext(mock.patch.object(obj, attr, folder))
        self.enterContext(mock.patch.object(owner, "SESSIONS", ["owner"]))
        self.enterContext(mock.patch.object(server, "APPROVE_TOKENS", {}))
        self.enterContext(mock.patch.object(server, "ADV_RUNS", {}))
        self.enterContext(mock.patch.object(server, "shell", side_effect=lambda title, path, body, **kw: body))
        self.enterContext(mock.patch.object(server.REQ, "browser", True, create=True))
        self.worker = self.enterContext(mock.patch.object(server.threading, "Thread"))
        judgment = dict(rule="Define terms", where="Unknown term.", aim="Explain it.")
        self.cid = server.checklib.new("text", who="editor", state="closed", apply=True, target="draft.md",
            findings=[dict(k=1, round=1, kind="mechanical", rule="Spelling", old="color", new="colour"),
                      dict(k=2, round=1, kind="judgment", **judgment),
                      dict(k=3, round=2, kind="judgment", passage=1, rule="Precision", where="unclear", aim="Define units.")],
            passages=[dict(k=1, finding=2, rewrite="Still unclear.", passed=False, **judgment)])["id"]
        self.path = f"/api/check/text/{self.cid}/discuss"

    def tokens(self):
        return dict(re.findall(r'data-act="discuss" data-k="([0-9]+)" data-token="([^"]+)"', server.text_page(self.cid)))

    def post(self, path, session="owner", site="same-origin", **body):
        raw = json.dumps(body).encode()
        h = mock.Mock(path=path, rfile=io.BytesIO(raw), headers={"Content-Length": str(len(raw)),
                      "X-Lab-Owner": session, "Sec-Fetch-Site": site})
        server.H.do_POST(h)
        return json.loads(h.send.call_args.args[0])

    def test_scoped_open_and_send(self):
        before = server.checklib.load(self.cid)
        for args in (dict(session=""), dict(site="cross-site"), dict(k=True), dict(k=2)):
            self.assertIn("error", self.post(self.path, token=self.tokens()["1"], **({"k": 1} | args)))
        tokens = self.tokens()
        self.assertEqual(set(tokens), {"1", "2", "3"})
        for k, expected in enumerate(("colour", "Unknown term.", "Define units."), 1):
            token = tokens[str(k)]
            opened = self.post(self.path, k=k, token=token, quote="forged", text="start")
            self.assertIn("error", self.post(self.path, k=k, token=token))
            tid = opened["thread"]
            self.assertEqual(self.post(self.path, k=k, token=opened["token"])["thread"], tid)
            t = server.adv_thread(server.adv_state("editor"), tid)
            self.assertEqual(t["chat"], [])
            self.assertIn(expected, t["quote"])
            for other in {"colour", "Unknown term.", "Define units.", "forged"} - {expected}:
                self.assertNotIn(other, t["quote"])
        self.assertEqual(before, server.checklib.load(self.cid))
        self.worker.assert_not_called()
        self.assertIn("error", self.post("/api/advisor/editor/new", title="General"))
        token = server.adv_thread_view("editor", tid, clicks=True)["send_token"]
        self.assertTrue(self.post("/api/advisor/editor/send", thread=tid, token=token, text="Why?")["ok"])
        self.worker.return_value.start.assert_called_once()

    def test_stale_hidden_and_mismatched_findings(self):
        with mock.patch.object(server.REQ, "browser", False):
            self.assertEqual(self.tokens(), {})
        tokens = self.tokens()
        tid = self.post(self.path, token=tokens["3"], k=3)["thread"]
        token = server.adv_thread_view("editor", tid, clicks=True)["send_token"]
        server.checklib.change(self.cid, lambda c: c["passages"][0].update(final="unclear and unclear"))
        self.assertNotIn("3", self.tokens())
        self.assertIn("error", self.post(self.path, token=tokens["2"], k=2))
        self.assertIn("error", self.post("/api/advisor/editor/send", thread=tid, token=token, text="Why?"))
        c = server.checklib.load(self.cid)
        for change in (dict(standing=True), dict(who="main"), dict(state="open"),
                       dict(findings=c["findings"] + [c["findings"][0]]), dict(passages=c["passages"] * 2)):
            self.assertFalse(server.scribe_topics(self.cid, c | change))
        c["findings"][0]["old"] = "hidden\u200btext"
        self.assertNotIn(("discuss", 1), server.scribe_topics(self.cid, c))
        c["findings"][0]["old"] = "color"
        c["passages"][0]["finding"] = 1
        self.assertFalse(server.scribe_topics(self.cid, c))
        self.worker.assert_not_called()
