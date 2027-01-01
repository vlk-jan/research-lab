"""Owner-only Hand drafts in a finding discussion, using synthetic chat state."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "needs Node")
class HandDraftUI(unittest.TestCase):
    def test_scoped_click_and_polling(self):
        js = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        code = js[js.index("const compactHtml ="):js.index("// A press may span a poll")] + js[js.index("function advLog("):js.index("// in the drawer of an advisor:")]
        result = subprocess.run(["node", "-e", code + r"""
const assert = require("node:assert/strict"), CAST = {editor:{finding:true,img:"scribe"},worker:{img:"hand"}}, window = {};
const noop = () => "", pic = img => "[" + img + "]", logEnd = noop, logAfter = noop, turnStop = noop;
const modelLine = noop, traceHtml = noop, TRACE_ASK = true, FAMILY = {}, LIVE_SHUT = false, mins = noop, esc = String;
const advOf = () => "editor", advSt = () => a, advHere = (id,tid) => id===advOf() && tid===a.tid, advFull = () => false;
const log = {dataset:{},querySelectorAll:()=>[]}, input = {value:"unsent"}, send = {}, warning = {};
const button = {parentNode:{}}, msg = {classList:{toggle:noop}}, own = () => msg;
const $ = k => ({"adv-log":log,"adv-in":input,"adv-send":send,"adv-load-error":warning,"adv-hand":button})[k];
const fresh = () => ({id:"a",chat:[],busy:false,send_token:"review",hand_token:"fix"});
const a = {tid:"a",thread:fresh(),draft:{a:"unsent"}}, pressed = () => false, posts = [], setTimeout = noop;
let finish, old, reply;
const advPost = (...args) => { posts.push(args); return new Promise(resolve => finish=resolve); };
const fetch = async () => ({ok:true,json:async () => reply || new Promise(resolve => old=resolve)});
const click = () => advHand("editor","a",button), paint = data => {a.thread=data;advLog("editor");};
(async () => {
  assert.match(advBuild.toString(), /type="button"[^>]+id="adv-hand"[^>]*>Draft a fix with a Hand/);
  assert.match(advBuild.toString(), /Claude Sonnet · Read-only · No file edits/);
  for (const change of [{hand_token:null},{send_token:null},{busy:true},{id:"b"}]) {
    paint({...fresh(),...change}); assert(button.parentNode.hidden); await click();
  }
  assert.equal(posts.length,0);
  paint(fresh()); assert(!button.parentNode.hidden && !button.disabled);
  const poll = advLoad("editor"); await Promise.resolve();
  const request = click();
  paint(fresh()); assert(button.disabled && send.disabled);
  await click(); await advSend("editor");
  assert.deepEqual(posts,[["editor","draft",{thread:"a",token:"fix"},false]]);
  a.draft.a = input.value = "still typing";
  reply = {...fresh(),busy:true,hand:true,hand_token:null};
  finish({ok:true}); await request;
  old(fresh()); await poll;
  assert(button.parentNode.hidden && send.disabled);
  assert.match(log.innerHTML,/\[hand\].*Drafting a fix/s);
  paint({...fresh(),chat:[{role:"advisor",hand:true,text:"Change A."}]});
  assert.match(log.innerHTML,/\[hand\].*A Hand.*Change A/s);
  assert(!log.innerHTML.includes("[scribe]"));
  assert.equal(input.value,"still typing"); assert.equal(a.draft.a,input.value);
  const failed = click(); reply=fresh(); finish({error:"Reload the finding."}); await failed;
  assert.equal(msg.textContent,"Reload the finding."); assert(!button.disabled);
  const late = click(); a.tid="b"; paint({...fresh(),id:"b"}); msg.textContent="Thread B";
  finish({error:"Reply for A"}); await late; await click();
  assert.equal(posts.length,3); assert.equal(msg.textContent,"Thread B");
  assert.equal(input.value,"still typing"); assert.equal(a.draft.a,input.value);
  console.log("ok");
})().catch(err=>{console.error(err);process.exitCode=1;});
"""], check=True, stdout=subprocess.PIPE, text=True)
        self.assertEqual(result.stdout.strip(), "ok")
