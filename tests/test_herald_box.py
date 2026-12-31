"""Run the News click handlers with a digest larger than the old browser limits."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "needs node to run app.js")
class HeraldBox(unittest.TestCase):
    def test_dismiss_and_handoff_clear_the_news_mark_without_waiting_for_a_poll(self):
        js = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        code = """
const assert = require("node:assert/strict"), clicks = [], box = {};
const document = {addEventListener(type, cb){if (type === "click") clicks.push(cb);}};
const mine = () => true, render = () => {}, needs = () => S.needs, $ = () => box;
let SAYING = "first";
const S = {digest:["first","second","other"].map(key=>({key, needs_you:true})),
           needs:["h|first","h|second","h|other"].map(key=>({key}))};
const fetch = async () => ({json:async()=>({ok:true})});
""" + js[js.index("let PACKAGE_BUSY"):js.index("function inbox()")] + """
(async () => {
  for (const [action, key] of [["dismiss","first"],["finish","second"]]) {
    const button = {dataset:{[action]:"h|"+key}};
    const target = {closest:s=>s==="[data-"+action+"]" ? button : null};
    for (const click of clicks) await click({target, preventDefault(){}});
  }
  assert.deepEqual(S.needs, [{key:"h|other"}]);
  assert.deepEqual(S.digest.map(m=>m.needs_you), [false,false,true]);
  assert.equal(SAYING, null);
  assert.equal(box.hidden, true);
})().catch(err=>{console.error(err); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", code], check=True)

    def test_restoring_an_open_group_does_not_read_new_arrivals(self):
        js = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        start = js.index("const NEWS_OPEN")
        code = """
const assert = require("node:assert/strict"), read = [], items = [{key:"first"}, {key:"minor", importance:"skip"}];
const mine = () => true, inbox = () => items, sayKey = m => m.key;
const document = {addEventListener(_, fn){this.toggle = fn}};
const markNewsRead = keys => {read.push(...keys); return false;};
const group = open => ({target:{open, matches:()=>true, dataset:{g:"other"}}});
""" + js[start:js.index('document.addEventListener("click", e => { if (e.target.id !== "news-all"', start)] + """
document.toggle(group(true));
assert.deepEqual(read, ["first"]);
items.push({key:"arrived"});
// Polling or a storage event in another tab rebuilt the drawer with <details open>.
document.toggle(group(true));
assert.deepEqual(read, ["first"]);
document.toggle(group(false));
document.toggle(group(true));
assert.deepEqual(read, ["first", "first", "arrived"]);
"""
        subprocess.run(["node", "-e", code], check=True)

    def test_digest(self):
        js = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()

        def part(start, end):
            i = js.index(start)
            return js[i:js.index(end, i)]

        code = """
const data = {}, mode = process.argv[1], localStorage = {
  getItem(k) { if (mode === "blocked") throw Error("denied"); return data[k]; },
  setItem(k,v) { if (mode !== "normal") throw Error("full"); data[k] = v; }
};
const CAST = {herald: {}}, SHOT = false, OPEN = "", mine = () => true, render = () => {};
const esc = s => s, pic = (_, size) => { if (size > 32) throw Error("oversized portrait"); return ""; };
const setInterval = () => { throw Error("toast must display the whole message immediately"); };
const box = {style:{setProperty(){}}, classList:{toggle(){},remove(){},add(){}},
             addEventListener(_, fn){this.close = fn}}, $ = () => box;
const document = {addEventListener(_, fn){this.markAll = fn}};
let onStorage;
const addEventListener = (name, fn) => { if (name === "storage") onStorage = fn; };
const item = i => ({key:"k"+i, importance:"now", needs_you:i>0, text:"message "+i});
const S = {digest:[item(0)]};
"""
        code += part("const sayKey =", "const SHOT =")
        code += part("const onSite =", "function say(w")
        code += part("function say(w", "// Who started")
        code += part("const jobAck =", "// What needs you")
        code += part("function inbox()", "// The Herald")
        code += part('document.addEventListener("click", e => { if (e.target.id !== "news-all"', "function render()")
        code += """
newMessages();
const quiet = SAYING;
const slurms = () => [{name:"cluster"}];
S.hosts = {cluster:{done:[{id:"12"}]}};
store("nb-ack", ["job|cluster|12", "job|other|12", ...Array.from({length:200}, (_,i) => "old"+i)]);
if (!store("nb-ack").includes("job|cluster|12") || store("nb-ack").includes("job|other|12")) throw Error("wrong job kept");
S.digest = Array.from({length:250}, (_,i) => item(249-i));
S.digest[0].link = "/report";
newMessages();
const first = SAYING, more = box.innerHTML.includes("248 more in the inbox");
if (box.textContent !== "message 249" || !box.innerHTML.includes('href="/report"')) throw Error("missing text or report");
// This one arrives while the previous box is still open. Reading it must prevent a later pop-up.
S.digest.unshift(item(250));
newMessages();
document.markAll({target:{id:"news-all"}});
if (!box.hidden || SAYING) throw Error("marking all read left the current alert open");
newMessages();
const closed = SAYING;
const unread = () => inbox().filter(m => !store("nb-read").includes(m.key)).length;
const left = unread();
say(inbox()[0]);
if (markNewsRead(inbox().map(sayKey)) || box.hidden) throw Error("re-render closed a requested replay");
box.close();
S.digest.unshift({...item(251), link:"/api/run/x"});
newMessages();
if (box.innerHTML.includes("Read the report")) throw Error("unsafe report link");
console.log(JSON.stringify({quiet, first, more, closed, left, next:SAYING, unread:unread()}));
if (mode === "normal") {
  const oldValue = data["nb-read"];
  data["nb-read"] = JSON.stringify([...store("nb-read"), "k251"]);
  onStorage({key:"nb-read", oldValue});
  if (!box.hidden || SAYING) throw Error("other tab left the alert open");
  say(inbox()[0]);
  onStorage({key:"nb-read", oldValue:data["nb-read"]});
  if (box.hidden || SAYING !== "k251") throw Error("other tab closed a replay");
}
box.close();
CAST.main = {name:"Archmage"};
S.agents = [2, 5, 3].map(ended => ({who:"main", name:"reply", started:ended-1, ended, say:"reply " + ended}));
newMessages();
if (box.textContent !== "reply 5" || !box.innerHTML.includes('data-goto="work"')) throw Error("missing latest reply or work link");
box.close();
if (SAYING) throw Error("older replies queued another alert");
S.agents.push({who:"main", name:"reply", started:6, ended:7, say:"fresh"});
newMessages();
if (box.textContent !== "fresh") throw Error("later reply suppressed");
"""
        for mode in ("normal", "blocked", "full"):
            with self.subTest(mode=mode):
                got = json.loads(subprocess.check_output(["node", "-e", code, mode], text=True))
                self.assertEqual(got, dict(quiet=None, first="k249", more=True, closed=None, left=0, next="k251", unread=1))
