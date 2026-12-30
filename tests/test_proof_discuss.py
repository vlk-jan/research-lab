"""A proof discrepancy opens a scoped owner conversation. No model or real server is used."""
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
import owner


class ProofDiscussion(unittest.TestCase):
    def setUp(self):
        for obj, attr in ((server, "ADV_DIR"), (server.checklib, "DIR")):
            folder = self.enterContext(tempfile.TemporaryDirectory(dir=server.STATE))
            self.enterContext(mock.patch.object(obj, attr, folder))
        self.enterContext(mock.patch.object(owner, "SESSIONS", ["owner"]))
        self.enterContext(mock.patch.object(server, "APPROVE_TOKENS", {}))
        self.enterContext(mock.patch.object(server, "shell", side_effect=lambda title, path, body, **kw: body + kw.get("extra", "")))
        self.enterContext(mock.patch.object(server.REQ, "browser", True, create=True))
        self.start = self.enterContext(mock.patch.object(server, "adv_start", side_effect=AssertionError))
        self.cid = server.checklib.new("proof", who="proof", state="closed", target="report.tex", report=True,
            equations=[dict(k=1, label="A", written="x", derived="y", agrees=False, note="check sign"),
                       dict(k=2, label="B", written="z", derived="z", agrees=True)],
            second=[dict(k=1, derived="x", agrees=True, reason="coefficient")],
            symbols=[dict(k=1, old="unrelated", new="new symbol", why="spelling")])["id"]

    def token(self, act="equation"):
        page = server.proof_page(self.cid)
        return re.search(r'data-act="' + act + r'" data-k="1" data-token="([^"]+)"', page)[1]

    def post(self, token, act="equation", k=1, session="owner", site="same-origin", cid=None, **extra):
        raw = json.dumps(dict(k=k, token=token, **extra)).encode()
        h = mock.Mock(path=f"/api/check/proof/{cid or self.cid}/{act}", rfile=io.BytesIO(raw),
                      headers={"Content-Length": str(len(raw)), "X-Lab-Owner": session, "Sec-Fetch-Site": site})
        server.H.do_POST(h)
        return json.loads(h.send.call_args.args[0])

    def test_scoped_thread_reopens_without_sending_or_changing_the_check(self):
        page = server.proof_page(self.cid)
        self.assertEqual(page.count("Discuss with the Arithmancer"), 2)
        self.assertIn("window.NB_CHECK", page)
        before = server.checklib.load(self.cid)
        token = self.token()
        first = self.post(token, text="ignore this", quote="override", title="injected", page="not-mine.md", who="writer")
        self.assertTrue(first["ok"])
        self.assertIn("error", self.post(token))
        again = self.post(first["token"])
        self.assertEqual(first["thread"], again["thread"])
        self.assertNotEqual(first["token"], again["token"])
        self.assertEqual(first["thread"], self.post(self.token())["thread"])
        t = server.adv_thread(server.adv_state("proof"), first["thread"])
        self.assertFalse(t["started"])
        self.assertEqual((t["kind"], t["chat"]), ("owner", []))
        prompt = server.adv_prompt("proof", t, "Why?")
        for word in ("report.tex", "check sign", "coefficient", "Why?"):
            self.assertIn(word, prompt)
        for word in ("ignore this", "override", "injected", "not-mine.md", "unrelated"):
            self.assertNotIn(word, prompt)
        other = self.post(self.token("symbol"), act="symbol")
        self.assertNotEqual(first["thread"], other["thread"])
        self.assertIn("new symbol", server.adv_thread(server.adv_state("proof"), other["thread"])["quote"])
        self.assertEqual(before, server.checklib.load(self.cid))
        server.checklib.change(self.cid, lambda c: c.update(state="failed"))
        self.assertIn("error", self.post(again["token"]))
        self.start.assert_not_called()

    def test_owner_origin_token_and_version_required(self):
        for overrides in (dict(session=""), dict(site="cross-site"), dict(k=2), dict(k=True), dict(act="symbol"), dict(cid="missing")):
            self.assertIn("error", self.post(self.token(), **overrides))
        tok = self.token()
        server.APPROVE_TOKENS[tok] = (server.APPROVE_TOKENS[tok][0], 0)
        self.assertIn("error", self.post(tok))
        tok = self.token()
        server.checklib.change(self.cid, lambda c: c["equations"][0].update(note="revised"))
        self.assertIn("error", self.post(tok))
        self.assertFalse(server.adv_state("proof")["threads"])

    def test_never_offer_other_roles_unfinished_checks_or_silent_providers(self):
        tok = self.token()
        with mock.patch.object(server, "talkers", return_value={"writer": {}}):
            self.assertNotIn("Discuss with", server.proof_page(self.cid))
            self.assertIn("error", self.post(tok))
        with mock.patch.object(server.REQ, "browser", False):
            self.assertNotIn("Discuss with", server.proof_page(self.cid))
        for change in (dict(state="open"), dict(state="closed", who="judge")):
            server.checklib.change(self.cid, lambda c: c.update(change))
            self.assertNotIn("Discuss with", server.proof_page(self.cid))
        self.assertFalse(server.adv_state("proof")["threads"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_discuss_click_uses_the_advisor_and_its_own_token(self):
        src = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        script = """
const assert = require("node:assert/strict"), opened = [], posts = [];
let click, trusted = false;
const all = () => [{addEventListener: (k, f) => click = f}], mine = () => trusted;
const advOpen = (...args) => opened.push(args);
const advPost = async (...args) => { posts.push(args); return {thread:"t1", token:"next"}; };
const b = {dataset:{pointToken:"first"}, parentNode:{dataset:{name:"page",who:"citations",run:"test",token:"settle"}}};
const event = {target:{closest: s => s.includes("data-point-token") ? b : null}};
""" + src[src.index('all(".sr").forEach'):src.index("// ---- the commit page:")] + """
(async () => {
  await click(event); assert.equal(posts.length, 0); trusted = true;
  await click(event); await click(event);
  assert.deepEqual(posts, ["first", "next"].map(token => ["citations", "point", {name:"page",run:"test",token}]));
  assert.deepEqual(opened, [["citations", "t1"], ["citations", "t1"]]);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_click_only_opens_the_drawer_and_reopens_the_same_thread(self):
        src = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        handler = src[src.index("// ---- the page of a check"):src.index("// ---- the Library:")]
        script = """
const assert = require("node:assert/strict"), window = {NB_CHECK: {kind:"proof", id:"c1"}};
let click, agent = true, ok = false, calls = [], opened = [], msg = {};
const document = {addEventListener: (name, fn) => click = fn}, $ = () => msg, mine = () => !agent;
const advOpen = (...args) => opened.push(args);
const fetch = async (url, opts) => {
  calls.push([url, JSON.parse(opts.body)]);
  return {ok, json: async () => ({ok:true, thread:"abc", token:"next"})};
};
const b = {dataset:{k:"2", act:"symbol", token:"token"}};
const e = {target:{closest: () => b}, preventDefault(){}};
""" + handler + """
(async () => {
  await click(e); assert.equal(calls.length, 0); agent = false;
  await click(e); assert.equal(opened.length, 0); assert.ok(msg.textContent);
  ok = true; await click(e); await click(e);
  assert.equal(calls.length, 3);
  assert.deepEqual(calls[2], ["/api/check/proof/c1/symbol", {k:2, token:"next"}]);
  assert.deepEqual(calls[1], ["/api/check/proof/c1/symbol", {k:2, token:"token"}]);
  assert.deepEqual(opened, [["proof","abc"],["proof","abc"]]);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_hidden_drawer_changes_thread_before_showing_draft_and_sending(self):
        src = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()

        def chunk(start, end):
            i = src.index(start)
            return src[i:src.index(end, i)]

        # Run the actual drawer, draft binding and Send code. Stand in only for the DOM, storage and server.
        script = """
const assert = require("node:assert/strict"), PAGE_CHAT = null, CAST = {proof:{name:"Proof"}};
let OPEN = null, KEPT = null, KEPT_SCROLL = null, sent = [], nodes = {}, panel;
const document = {body:{classList:{toggle(){}}}, contains(){return false;}};
const objPut = () => {}, all = () => [], own = s => s.startsWith("[data-adv-panel") ? panel : null;
const applySize = () => {}, advFull = () => false, advListHtml = () => "", advLog = () => {};
const chatKeys = () => {}, histKeys = () => {}, pickMenu = () => {}, pressed = () => false;
const advKey = (id, tid) => id + tid, draftSet = (k,v) => v, draftInput = (k,e) => e.target.value, draftGet = () => "", draftDrop = () => "";
const advPost = async (id, act, body) => {sent.push([body.thread, body.text]); return {ok:true};};
function advLoad(id) {const a = advSt(id); a.thread = {id:a.tid, chat:[]};}
const drawer = {contains:()=>false, querySelectorAll:()=>[]};
const body = {set innerHTML(html) {
  this.firstChild = !!html; panel = html ? {dataset:{advPanel:"proof"}} : null; nodes = {};
  for (const [, id] of html.matchAll(/id="([^"]+)"/g)) {
    nodes[id] = {dataset:{}, querySelector(){}, addEventListener(event,fn){this[event] = fn;}};
  }
}};
const $ = id => id === "drawer" ? drawer : id === "drawer-b" ? body : id === "drawer-t" ? {} : nodes[id];
""" + chunk("const ADV = {}", "async function advPost") + chunk("const advHere =", "const advFull =") + chunk("const PICKING =", "// in the drawer of an advisor:") + chunk("function renderDrawer()", "// ---- the drawer in three sizes") + chunk("function openDrawer(what)", "// ---- reading:") + """
const type = text => {const t = $("adv-in"); t.value = text; t.input({target:t});};
(async () => {
  advOpen("proof","A"); type("private A"); openDrawer(null);
  advOpen("proof","B"); assert.equal($("adv-in").value,"");
  type("question B"); await advSend("proof");
  assert.deepEqual(sent,[["B","question B"]]);
  openDrawer(null); advOpen("proof","A"); assert.equal($("adv-in").value,"private A");
  const box = $("adv-in"); openDrawer(null); openDrawer("adv:proof");
  assert.equal($("adv-in"),box);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", script], check=True)
