"""A chat log follows new text only when the reader is at its end or has just sent a message; otherwise it keeps the place and shows a "New activity" button.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The browser test runs only with LAB_CHROMIUM (a chromium or chrome-headless-shell).
"""
import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-follow-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

JS = open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8").read()

# runs in the page after app.js, with a stand-in fetch that gives chats of 40 messages which the test grows
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {}, msg = n => ({role: "agent", text: "message " + n + " " + "word ".repeat(40)}), many = () => Array.from({length: 40}, (_, i) => msg(i));
  const A = {chat: many(), busy: true, jobs: [], model: null}, T = {id: "t1", title: "t", chat: many(), busy: true, model: null};
  let ask = null;
  window.fetch = (u, o) => { const post = o && o.method === "POST", j = x => Promise.resolve({ok: true, json: async () => JSON.parse(JSON.stringify(x))});
    if (u === "/api/ask") return new Promise(r => { ask = () => r({ok: true, json: async () => ({text: "late answer", html: "late answer"})}); });
    if (u === "/api/archmage") return j(post ? {chat: A.chat} : A);
    if (/\\/api\\/advisor\\/writer\\/thread\\//.test(u)) return j(T);
    if (u === "/api/advisor/writer/send") return j({ok: true});
    if (/\\/api\\/advisor\\/writer$/.test(u)) return j({threads: [], discuss: []});
    return j({}); };
  const at = l => l.scrollHeight - l.scrollTop - l.clientHeight < 60, btn = l => !!l.querySelector(".new-act");
  const seen = (l, w) => got[w] = [at(l), btn(l), l.scrollTop === 0];
  const up = l => { l.scrollTop = 0; l.dispatchEvent(new Event("scroll")); };
  const down = l => { l.scrollTop = l.scrollHeight; l.dispatchEvent(new Event("scroll")); };
  await sleep(300);
  const chats = {
    arch: {log: "arch-log", open: () => openDrawer("archmage"), load: archLoad, grow: () => { A.chat.push(msg(A.chat.length)); }, empty: () => { A.chat = []; }, limit: () => { A.chat = many(); }, roll: () => { A.chat.shift(); A.chat.push(msg(99)); }, send: async () => { $("arch-in").value = "hello"; archSend(); }},
    adv: {log: "adv-log", open: () => advOpen("writer", "t1"), load: () => advLoad("writer"), grow: () => { T.chat.push(msg(T.chat.length)); }, empty: () => { T.chat = []; }, limit: () => { T.chat = many(); }, roll: () => { T.chat.shift(); T.chat.push(msg(99)); }, send: async () => { T.busy = false; advSt("writer").thread.busy = false; $("adv-in").value = "hello"; await advSend("writer"); }},
  };
  for (const [k, c] of Object.entries(chats)) {
    c.open(); await sleep(500); const l = () => $(c.log);
    seen(l(), k + " open");
    up(l()); c.grow(); await c.load(); await sleep(100); seen(l(), k + " grown at top");
    (l().querySelector(".new-act") || {click() {}}).click(); await sleep(100); seen(l(), k + " pressed");
    c.grow(); await c.load(); await sleep(100); seen(l(), k + " grown at end");
    up(l()); c.grow(); await c.load(); await sleep(100); await c.send(); await sleep(300); seen(l(), k + " sent");
    up(l()); c.grow(); await c.load(); await sleep(100); down(l()); await sleep(100); seen(l(), k + " scrolled by hand");
    up(l()); c.grow(); await c.load(); await sleep(100); c.empty(); await c.load(); await sleep(100); seen(l(), k + " emptied");
    c.limit(); await c.load(); await sleep(100); c.roll(); await c.load(); await sleep(100); got[k + " at the limit"] = l().textContent.includes("message 99");   // the oldest dropped, one of the same length came
  }
  OWL = Array.from({length: 40}, (_, i) => ({role: "you", text: "question " + i + " " + "word ".repeat(40)}));
  openDrawer("owl"); await sleep(300); let l = $("owl-log"); $("owl-in").value = "now"; owlAsk(); await sleep(100); seen(l, "owl asked");
  up(l); ask(); await sleep(300); seen(l, "owl late answer");
  up(l); $("owl-forget").click(); await sleep(100); seen(l, "owl forgot");
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""


class LogFollow(unittest.TestCase):
    def test_busy_no_longer_forces_the_scroll(self):
        self.assertFalse("if (atEnd || " in JS, "busy still forces the scroll")

    def test_the_listeners_of_the_new_activity_button_check_the_page_is_ours(self):
        self.assertEqual(len(re.findall(r'closest\("button\.new-act"\); if \(b && mine\(b\)\)', JS)), 1)
        self.assertIn('l.querySelector("button.new-act"); if (b && mine(b) && logEnd(l))', JS)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_math_layout_precedes_scroll_and_activity_checks(self):
        script = JS[JS.index("const logAfter ="):JS.index('document.addEventListener("scroll"', JS.index("const logAfter ="))] + """
const assert = require("node:assert/strict"), contextMessages = () => {}, MATH_D = {};
const logEnd = l => l.scrollHeight - l.scrollTop - l.clientHeight < 60;
const window = {renderMathInElement(l) { l.scrollHeight += 180; }}, renderMathInElement = window.renderMathInElement;
const log = {scrollTop:0, scrollHeight:100, clientHeight:100, insertAdjacentHTML() { this.button = true; }};
logAfter(log, true);
assert.equal(log.scrollTop, 280);
log.scrollTop = 180;
logAfter(log, false);
assert.equal(log.scrollTop, 180);
assert.ok(log.button);
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_paper_discussion_follows_a_visible_composer_only_on_changes(self):
        start = JS.index("  const draw = d => {   // the same markup as paper_msgs")
        script = """
const assert = require("node:assert/strict"), c = {}, box = {dataset:{}}, window = {}, send = {};
let T = null, bottom = 700, scrolled = 0, renders = 0;
const innerHeight = 720, form = {getBoundingClientRect: () => ({top:bottom-100,bottom}),
  scrollIntoView(opts) { assert.equal(opts.block,"nearest"); scrolled++; }};
const pic = () => "", when = () => "", esc = String, contextMessages = () => {};
const log = {set innerHTML(html) { renders++; bottom += 400; }};
""" + JS[start:JS.index("  const poll = async", start)] + """
const update = d => { draw(d); T = d; };
update({busy:true,chat:[]});
assert.equal(scrolled,1);
bottom = 700;
update({busy:true,chat:[]});
assert.equal(renders,1);
bottom = 1000;
update({busy:false,chat:[{role:"citations",text:"reply"}]});
assert.equal(scrolled,1);
assert.equal(renders,2);
assert.equal(send.disabled,false);
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_paper_poll_recovers_from_a_temporary_failure_and_stops_on_missing(self):
        start = JS.index("  const poll = async", JS.index("// the same markup as paper_msgs"))
        script = """
const assert = require("node:assert/strict"), box = {dataset:{thread:"t1"}}, msg = {}, send = {disabled:true};
let T, response, timer, renders = 0;
const fetch = async () => ({json:async () => response}), draw = () => renders++;
const setTimeout = (fn, delay) => {timer = [fn, delay];};
""" + JS[start:JS.index("  const ta = form.querySelector", start)] + """
(async () => {
  response = {error:"Retrying"}; await poll();
  assert.equal(msg.textContent, "Retrying"); assert.deepEqual(timer, [poll, 5000]);
  assert.ok(send.disabled);
  response = {busy:true}; await timer[0]();
  assert.equal(msg.textContent, ""); assert.deepEqual(timer, [poll, 1500]);
  timer = null; response = {error:"Gone", missing:true}; await poll();
  assert.equal(timer, null); assert.equal(msg.textContent,"Gone"); assert.equal(renders,1);
  assert.equal(send.disabled,false); assert.equal(box.dataset.thread,"");
})().catch(e=>{console.error(e); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", script], check=True)

    def test_a_log_follows_only_at_its_end_or_after_a_send(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        html = urllib.request.urlopen(base).read().decode()
        html = html.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", DRIVE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-follow-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=40000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        import html as h
        got = json.loads(h.unescape(m.group(1)))
        for k in ("arch", "adv"):   # [at its end, a button, at its top]
            self.assertEqual(got[k + " open"], [True, False, False], k)
            self.assertEqual(got[k + " grown at top"], [False, True, True], k)   # the place is kept and the button is there
            self.assertEqual(got[k + " pressed"], [True, False, False], k)
            self.assertEqual(got[k + " grown at end"], [True, False, False], k)
            self.assertEqual(got[k + " sent"], [True, False, False], k)
            self.assertEqual(got[k + " scrolled by hand"], [True, False, False], k)
            self.assertEqual(got[k + " emptied"][1], False, k)   # no button over an emptied log
            self.assertTrue(got[k + " at the limit"], k)   # a new message of the same length as the dropped one is drawn
        self.assertEqual(got["owl asked"][:2], [True, False])
        self.assertEqual(got["owl late answer"], [False, True, True])
        self.assertFalse(got["owl forgot"][1])


if __name__ == "__main__":
    unittest.main()
