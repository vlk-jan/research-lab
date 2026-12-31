"""Painter finding chats with synthetic state and a captured Claude command."""
import io
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest import mock

from test_second_model import server
import chat_pick
import owner


class PainterDiscussion(unittest.TestCase):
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
        self.cid = server.checklib.new("look", who="viewer", state="closed", look="pdf", target="report.pdf",
            findings=[dict(k=2, what="Unrelated"), dict(k=1, what="Small labels", picture="r1-1.png", rule="Readable")])["id"]
        self.path = f"/api/check/look/{self.cid}/discuss"

    def token(self):
        return re.search(r'data-act="discuss" data-k="1" data-token="([^"]+)"', server.look_page(self.cid))[1]

    def post(self, path, session="owner", site="same-origin", **body):
        raw = json.dumps(body).encode()
        h = mock.Mock(path=path, rfile=io.BytesIO(raw), headers={"Content-Length": str(len(raw)),
                      "X-Lab-Owner": session, "Sec-Fetch-Site": site})
        server.H.do_POST(h)
        return json.loads(h.send.call_args.args[0])

    def test_scoped_open_and_replay(self):
        before = server.checklib.load(self.cid)
        for args in (dict(session=""), dict(site="cross-site"), dict(k=True), dict(k=2)):
            self.assertIn("error", self.post(self.path, token=self.token(), **dict({"k": 1}, **args)))
        token = self.token()
        first = self.post(self.path, token=token, k=1, who="proof", text="start", quote="override")
        self.assertIn("error", self.post(self.path, token=token, k=1))
        self.assertEqual(first["thread"], self.post(self.path, token=first["token"], k=1)["thread"])
        t = server.adv_state("viewer")["threads"][0]
        self.assertEqual((t["chat"], t["started"], t["kind"]), ([], False, "owner"))
        self.assertIn("Small labels", t["quote"])
        self.assertIn("report.pdf", t["quote"])
        self.assertNotRegex(t["quote"], "Unrelated|override")
        self.assertEqual(before, server.checklib.load(self.cid))
        self.worker.assert_not_called()

    def test_visible_current_recipient_only(self):
        with mock.patch.object(server.REQ, "browser", False):
            self.assertNotIn("Discuss with the Painter", server.look_page(self.cid))
        token = self.token()
        server.checklib.change(self.cid, lambda c: c["findings"][1].update(what="Changed"))
        self.assertIn("error", self.post(self.path, token=token, k=1))
        token = self.token()
        for change in (dict(who="proof"), dict(who="viewer", state="open"),
                       dict(state="closed", findings=[dict(k=1, what="A\u200b"), dict(k=2, what="Second", of=1)]),
                       dict(state="closed", findings=[dict(k=1, what="A"), dict(k=1, what="B")])):
            server.checklib.change(self.cid, lambda c: c.update(change))
            self.assertNotIn("Discuss with the Painter", server.look_page(self.cid))
        self.assertIn("error", self.post(self.path, token=token, k=1))
        self.worker.assert_not_called()

    def test_private_images_and_changed_finding_block_send(self):
        tid = self.post(self.path, token=self.token(), k=1)["thread"]
        token = server.adv_thread_view("viewer", tid, clicks=True)["send_token"]
        with mock.patch.object(server.project, "config", return_value={"private_images": True}):
            self.assertNotIn("Discuss with the Painter", server.look_page(self.cid))
        server.checklib.change(self.cid, lambda c: c["findings"][1].update(what="Changed"))
        self.assertIn("error", self.post("/api/advisor/viewer/send", thread=tid, token=token, text="Why?"))
        self.worker.assert_not_called()

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_stale_finding_keeps_the_draft_and_disables_send(self):
        self.assertTrue(server.cast_client()["viewer"]["finding"])
        js = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        code = js[js.index("function advLog("):js.index("function settleGeminiDraft(")]
        code += js[js.index("async function advSend("):js.index("function advBuild(")]
        subprocess.run(["node", "-e", code + """
const assert = require("node:assert/strict"), CAST = {viewer:{finding:true}}, window = {};
const log = {dataset:{}, querySelectorAll:()=>[]}, input = {value:"draft"}, send = {}, warning = {};
const $ = k => ({"adv-log":log, "adv-in":input, "adv-send":send, "adv-load-error":warning})[k];
const thread = {id:"t", chat:[], busy:false, send_token:"abc"}, advSt = () => ({thread, tid:"t"});
const pic = () => "", logEnd = pic, logAfter = pic, turnStop = pic;
advLog("viewer");
assert.match(log.innerHTML, /quoted finding/);
assert.equal(send.disabled, false);
delete thread.send_token;
advLog("viewer");
assert.equal(send.disabled, true);
assert.equal(warning.hidden, false);
advSend("viewer").then(() => {
  assert.equal(input.value, "draft");
  thread.send_token = "new";
  advLog("viewer");
  assert.equal(send.disabled, false);
  assert.equal(warning.hidden, true);
});
"""], check=True)

    def test_hand_draft_is_read_only_and_separate_from_a_painter_fix(self):
        tid = self.post(self.path, token=self.token(), k=1)["thread"]
        view = server.adv_thread_view("viewer", tid, clicks=True)
        token = view["hand_token"]
        self.assertNotEqual(token, view["send_token"])
        before = server.checklib.load(self.cid)
        got = dict(answer="Increase label size.", err=None, model="sonnet", tin=1, tout=1, cost=0)
        with mock.patch.object(server.rules, "put") as queue, \
                mock.patch.object(server, "arch_guard", return_value=(["--guard"], None)) as guard, \
                mock.patch.object(server, "claude_follow", return_value=got) as follow, \
                mock.patch.object(server.castlib, "log_put"):
            self.assertTrue(self.post("/api/advisor/viewer/draft", thread=tid, token=token)["ok"])
            self.worker.return_value.start.assert_called_once()
            launch = self.worker.call_args.kwargs
            launch["target"](*launch["args"])
            # Simulate an eligible figure so only the editing authorization is missing.
            fresh = server.adv_thread_view("viewer", tid, clicks=True)["hand_token"]
            with mock.patch.object(server, "painter_fix", return_value=("painter-fix:one", "Edit", "fig.py")) as fix:
                self.assertIn("error", self.post(f"/api/check/look/{self.cid}/fix", k=1, token=fresh))
                fix.assert_called_once()
            queue.assert_not_called()
        self.assertEqual(guard.call_args.args[1:3], ("reader", "reader"))
        cmd = follow.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--tools") + 1], "Read,Grep,Glob")
        self.assertIn("Small labels", cmd[cmd.index("-p") + 1])
        answer = server.adv_thread_view("viewer", tid)["chat"][-1]
        self.assertTrue(answer["hand"])
        self.assertEqual(answer["text"], got["answer"])
        self.assertEqual(server.checklib.load(self.cid), before)

    def test_changed_finding_blocks_hand_draft(self):
        tid = self.post(self.path, token=self.token(), k=1)["thread"]
        token = server.adv_thread_view("viewer", tid, clicks=True)["hand_token"]
        server.checklib.change(self.cid, lambda c: c["findings"][1].update(what="Changed"))
        self.assertNotIn("hand_token", server.adv_thread_view("viewer", tid, clicks=True))
        self.assertIn("error", self.post("/api/advisor/viewer/draft", thread=tid, token=token))
        self.worker.assert_not_called()

    def test_only_send_runs_and_only_as_reader(self):
        tid = self.post(self.path, token=self.token(), k=1)["thread"]
        self.assertEqual(chat_pick.CHAT_FAMILIES["viewer"], ("claude",))
        self.assertNotIn("viewer", server.ADV_PROFILE)
        self.assertNotIn("send_token", server.adv_thread_view("viewer", tid))
        h = mock.Mock(path=f"/api/advisor/viewer/thread/{tid}", headers={"X-Lab-Owner": "owner", "Sec-Fetch-Site": "same-origin"})
        server.H.do_GET(h)
        token = json.loads(h.send.call_args.args[0])["send_token"]
        q = dict(thread=tid, text="Why?", question="Why?", token=token)
        for act in ("ask", "new", "point", "paper"):
            self.assertIn("error", self.post("/api/advisor/viewer/" + act, **q))
        path = "/api/advisor/viewer/send"
        for args in (dict(session=""), dict(site="cross-site"), dict(gemini=True), dict(token="")):
            self.assertIn("error", self.post(path, **(q | args)))
        self.worker.assert_not_called()
        self.assertTrue(self.post(path, **q)["ok"])
        self.worker.return_value.start.assert_called_once()
        got = dict(answer="Ruling: fine", err=None, model="test", tin=1, tout=1, cost=0)
        with mock.patch.object(server, "arch_guard", return_value=(["--guard"], None)) as guard, \
                mock.patch.object(server, "claude_follow", return_value=got) as follow, \
                mock.patch.object(server.castlib, "log_put") as log:
            server.adv_run("viewer", tid, "Why?", "you")
        self.assertEqual(guard.call_args.args[1:], ("reader", "reader"))
        cmd = follow.call_args.args[0]
        for flag in ("--tools", "--allowed-tools"):
            self.assertEqual(cmd[cmd.index(flag) + 1], "Read,Grep,Glob")
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        self.assertIn("--safe-mode", cmd)
        self.assertIn("--guard", cmd)
        self.assertIsNone(log.call_args.args[0].get("ruling"))
        self.assertIn("error", self.post(path, **q))
        self.worker.return_value.start.assert_called_once()

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_click_opens_viewer_without_answering(self):
        src = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        handler = src[src.index("// ---- the page of a check"):src.index("// ---- the Library:")]
        script = """
const assert = require("node:assert/strict"), window = {NB_CHECK:{kind:"look", id:"c1"}};
let click, opened = [], posts = [];
const document = {addEventListener: (_, fn) => click = fn}, $ = () => null, mine = () => true;
const advOpen = (...args) => opened.push(args);
const fetch = async (url, opts) => {
  posts.push([url, JSON.parse(opts.body)]);
  return {ok:true, json:async () => ({ok:true, thread:"abc", token:"next"})};
};
const b = {dataset:{k:"1", act:"discuss", token:"first"}};
const e = {target:{closest: () => b}, preventDefault(){}};
""" + handler + """
(async () => {
  await click(e); await click(e);
  assert.deepEqual(posts, ["first","next"].map(token => ["/api/check/look/c1/discuss",{k:1,token}]));
  assert.deepEqual(opened, [["viewer","abc"],["viewer","abc"]]);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", script], check=True)
