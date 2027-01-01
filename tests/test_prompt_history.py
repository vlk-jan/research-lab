"""In a chat box, Up on the first line steps back through the messages the owner sent in that chat and Down on the last line forward; the kept draft is untouched until he edits.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The browser test runs only with LAB_CHROMIUM (a chromium or chrome-headless-shell).
"""
import atexit
import html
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
    TMP = tempfile.mkdtemp(prefix="lab-test-hist-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

JS = open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8").read()
XSS = "<img src=x onerror=window.PWN=1>"

# runs in the page after app.js: each box gets three messages of the owner (the newest is the markup) among messages he did not write
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {}, posts = [], XSS = %s, TID = "t1x";
  const own = [{role: "you", text: "l1\\nl2"}, {role: "you", text: "first"}, {role: "you", text: XSS}];
  const fx = {arch: {chat: [{role: "you", text: "by rule", rule: "r"}, own[0], {role: "you", text: "by button", via: "b"}, own[1], {role: "arch", text: "hi"}, own[2]], busy: false, jobs: [], waiting: []},
    thread: {id: TID, title: "t", busy: false, chat: [own[0], {role: "you", text: "by agent", by: "skeptic"}, own[1], {role: "writer", text: "hi"}, own[2]]}};
  window.fetch = (u, o) => o && o.method === "POST" ? (/chat-markdown/.test(u) || posts.push(o.body), Promise.resolve({ok: true, json: async () => ({ok: true, chat: [], text: "ok"})}))
    : Promise.resolve({ok: true, json: async () => u === "/api/archmage" ? fx.arch : /\\/thread\\//.test(u) ? fx.thread : {threads: [], discuss: []}});
  await sleep(300);
  OWL = [own[0], {role: "you", text: "Explain this passage.", quote: "a quote"}, {role: "owl", text: "hi"}, own[1], own[2]];
  const box = id => $(id), key = (id, k, o) => { const e = new KeyboardEvent("keydown", Object.assign({key: k, cancelable: true, bubbles: true}, o)); box(id).dispatchEvent(e); return e.defaultPrevented; };
  const put = (id, v, s, e) => { box(id).value = v; box(id).dispatchEvent(new Event("input")); box(id).setSelectionRange(s ?? v.length, e ?? s ?? v.length); };
  const boxes = {
    owl: ["owl-in", "owl", async () => { openDrawer("owl"); await sleep(300); }, async () => { openDrawer("archmage"); await sleep(300); openDrawer("owl"); await sleep(300); }],
    arch: ["arch-in", "arch", async () => { openDrawer("archmage"); await sleep(400); }, async () => { openDrawer("owl"); await sleep(300); openDrawer("archmage"); await sleep(400); }],
    adv: ["adv-in", "adv:writer:" + TID, async () => { advOpen("writer", TID); await sleep(500); }, async () => { openDrawer("owl"); await sleep(300); openDrawer("adv:writer"); await sleep(500); }]};
  for (const [name, [id, dk, open, rebuild]] of Object.entries(boxes)) {
    const r = got[name] = {}, stored = () => objGet(DKEY)[dk], seen = [];
    await open(); put(id, "");
    const step = k => { key(id, k); seen.push(box(id).value); return box(id).value; };
    r.up = [step("ArrowUp"), step("ArrowUp"), step("ArrowUp")]; box(id).setSelectionRange(0, 0); r.up.push(step("ArrowUp")); r.up4 = key(id, "ArrowUp") === false; box(id).setSelectionRange(5, 5);   // the oldest message has two lines: the caret goes to its first
    r.down = [step("ArrowDown"), step("ArrowDown"), step("ArrowDown")]; r.down4 = key(id, "ArrowDown") === false;
    put(id, "half-typed"); r.half = [step("ArrowUp"), stored()];
    draftSet(dk, "from another tab"); r.back = [step("ArrowDown"), stored()];
    step("ArrowUp"); put(id, box(id).value + "!", undefined); await rebuild(); r.edit = [box(id).value, stored() === XSS + "!"]; put(id, "");
    put(id, "a\\nb", 3); r.line2 = [key(id, "ArrowUp"), box(id).value]; box(id).setSelectionRange(1, 1); r.line1 = [key(id, "ArrowUp"), box(id).value];
    key(id, "ArrowUp"); key(id, "ArrowUp"); const two = box(id).value; box(id).setSelectionRange(1, 1); r.downFirst = [two, key(id, "ArrowDown"), box(id).value];
    box(id).setSelectionRange(5, 5); r.downLast = [key(id, "ArrowDown"), box(id).value]; key(id, "ArrowDown"); r.draft = [key(id, "ArrowDown"), box(id).value];
    put(id, "x", 0); r.mods = [];
    for (const o of [{shiftKey: true}, {altKey: true}, {ctrlKey: true}, {metaKey: true}, {isComposing: true}]) r.mods.push([key(id, "ArrowUp", o), box(id).value]);
    box(id).setSelectionRange(0, 1); r.sel = [key(id, "ArrowUp"), box(id).value];
    put(id, "old draft"); key(id, "ArrowUp"); key(id, "ArrowUp"); r.pre = box(id).value;
    key(id, "Enter"); await sleep(300); r.sent = [posts[posts.length - 1], box(id).value, stored()];
    await rebuild(); r.after = [box(id).value]; r.seen = seen;
  }
  got.pwn = [window.PWN === undefined, !document.querySelector('img[src="x"]')];
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got).replace(/</g, "\\\\u003c") + "</pre>");
})()</script>""" % json.dumps(XSS)


class PromptHistory(unittest.TestCase):
    def test_the_script_has_the_helper_and_three_hooks(self):
        self.assertIn("const histKeys = (box, texts) =>", JS)
        self.assertRegex(JS, r'histKeys\(\$\("owl-in"\), \(\) => OWL\.filter\(.*m\.role === "you".*m\.text')
        self.assertRegex(JS, r'histKeys\(\$\("arch-in"\), \(\) => .*ARCH\.chat\.filter\(.*!m\.rule && !m\.via')
        self.assertRegex(JS, r'histKeys\(\$\("adv-in"\), \(\) => .*advSt\(id\)\.thread.*!m\.by')

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_forget_exits_owl_history_and_preserves_the_unsent_draft(self):
        script = JS[JS.index("const histKeys ="):JS.index("function sizeOf(")] + """
const assert = require("node:assert/strict");
let OWL, OWL_PICK, OWL_IMAGE, OWL_GEN = 0, OWL_BUSY;
const box = {value:"draft", selectionStart:5, selectionEnd:5, addEventListener(name, fn){this[name] = fn;},
             setSelectionRange(i,j){this.selectionStart=i; this.selectionEnd=j;}};
const $ = () => box, owlPreview = () => {}, owlKeep = () => {}, owlLog = () => {}, unpick = () => {};
histKeys(box, () => OWL);
""" + JS[JS.index('  $("owl-forget").addEventListener'):JS.index('  owlQuote(); owlLog();', JS.index('  $("owl-forget").addEventListener'))] + """
for (const edited of [false, true]) {
  OWL = ["older", "newer"];
  box.keydown({key:"ArrowUp",preventDefault(){}});
  assert.equal(box.value, "newer");
  if (edited) box.value = "edited";
  box.click();
  assert.equal(box.value, edited ? "edited" : "draft");
  assert(!box._h);
  box.keydown({key:"ArrowUp",preventDefault(){assert.fail("forgotten messages recalled");}});
}
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_owl_history_skips_only_automatic_attachment_questions(self):
        script = JS[JS.index("async function owlAsk()"):JS.index("function owlBuild()")]
        script += """
const assert = require("node:assert/strict"), box = {}, $ = () => box, location = {pathname:"/"};
const OWL = [{role:"you", pictured:true, text:"Explain this image."}], OWL_PICK = {family:"chatgpt"};
let OWL_BUSY = false, OWL_IMAGE, OWL_QUOTE, OWL_DRAFT, OWL_REV = 0, OWL_GEN = 0, history;
const owlQuote = () => {}, owlPreview = () => {}, owlLog = () => {}, owlKeep = () => {}, draftDrop = () => "";
const fetch = async () => ({json:async () => ({text:"ok"})}), answered = () => true;
const histKeys = (_, texts) => history = texts;
""" + JS[JS.index('histKeys($("owl-in")'):JS.index('  const unpick = OWL_MENU')] + """
(async () => {
  for (const image of [true, false]) {
    const prompt = image ? "Explain this image." : "Explain this passage.";
    for (const text of [" ", prompt]) {
      OWL_IMAGE = image ? {image:{}} : null;
      OWL_QUOTE = image ? "" : "a quote";
      box.value = text;
      await owlAsk();
      assert.equal(OWL.at(-2).text, prompt);
    }
  }
  assert.deepEqual(history(), ["Explain this image.", "Explain this passage."]);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_archmage_send_and_failed_draft_stay_with_the_selected_thread(self):
        script = JS[JS.index("let ARCH_ID"):JS.index("function archLog(")] + JS[JS.index("function archSend("):JS.index("function archBuild(")] + r"""
const assert = require("node:assert/strict");
const box = {value: ""}, $ = () => box, pressed = () => null, PICKING = {}, OPEN = "archmage";
const saved = {}, draftGet = k => saved[k] || "", draftSet = (k, v) => saved[k] = v, draftDrop = k => saved[k] = "";
let ARCH, ARCH_DRAFT = "main draft", sent;
function archBuild() { box.value = ARCH_DRAFT; ARCH = {chat: []}; }
function archLog() {}
function archPost(url, body) { sent = body; return null; }
PICKING.arch = Promise.resolve(true);  // the failed pick in Main must not block this send
archSwitch("repair");
ARCH.threads = [{id:"main", waiting:1}];
box.value = ARCH_DRAFT = " repair draft ";
archSend();
assert.deepEqual(ARCH.waiting, [{text:"repair draft"}]);
assert.equal(ARCH.chat.length, 0);
archSwitch("main");
setImmediate(() => {
  assert.equal(sent.thread, "repair");
  assert.equal(box.value, "main draft");
  assert.equal(saved["arch:repair"], " repair draft ");
  archSwitch("repair");
  assert.equal(box.value, " repair draft ");
  PICKING["arch:repair"] = Promise.resolve(true);
  archSend();
  assert.ok(ARCH.busy);
  box.value = ARCH_DRAFT = "second";
  archSend();
  assert.deepEqual(ARCH.waiting, [{text:"second"}]);
  box.value = ARCH_DRAFT = "newer edit";
  setImmediate(() => {
    assert.equal(ARCH.busy, false);
    assert.deepEqual(ARCH.chat, []);
    assert.deepEqual(ARCH.waiting, []);
    assert.equal(box.value, "newer edit");
  });
});
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_archmage_thread_list_separates_archives_and_escapes_titles(self):
        script = JS[JS.index("function archChoices("):JS.index("function archLog(")] + r"""
const assert = require("node:assert/strict");
let ARCH_ID = "main", focused;
const document = {}, esc = text => text.replaceAll("<", "&lt;"), dayOf = () => "Today", plural = (n,k)=>n+" "+k;
const controls = {"arch-title":{}, "arch-archive":{}, "arch-rename":{}}, $ = id => controls[id];
const list = {dataset:{},contains:()=>!!document.activeElement, querySelector:s=>s==="details"?null:{scrollIntoView(){},focus(){focused=s}}};
const threads = [{id:"main",title:"Main",busy:true,n:1,updated:1},{id:"abcdef1234567890",title:"<img>",archived:true,n:0}];
archChoices(list,threads);
assert.match(list.innerHTML,/aria-current="true"/);
assert.match(list.innerHTML,/working · Today · 1 message/);
assert.match(list.innerHTML,/<details>.*&lt;img>/);
assert.equal(controls["arch-archive"].disabled,true);
document.activeElement = {dataset:{chatId:threads[1].id}};
threads[0].busy=false;
archChoices(list,threads);
assert.ok(focused.includes(threads[1].id));
ARCH_ID = threads[1].id; list.dataset={};
archChoices(list,threads);
assert.match(list.innerHTML,/<details open>/);
assert.equal(controls["arch-archive"].textContent,"Restore");
assert.equal(controls["arch-title"].textContent,"<img>");
Object.assign(threads[0], {title:"General", archived:true, review_count:1});
Object.assign(threads[1], {title:"Main", archived:false});
archChoices(list,threads);
assert.match(list.innerHTML, /<summary>.*Main.*1 job to review.*<\/summary>/);
assert.match(list.innerHTML, /<b>General<\/b>.*Main · Lab notices/);
assert.equal(list.innerHTML.match(/Lab notices/g).length,1);
assert.equal(controls["arch-title"].textContent,"Main");
delete threads[0].review_count;
archChoices(list,threads);
assert(!list.innerHTML.includes("to review"));
const ARCH = {threads}, button = controls["arch-archive"], layout = {};
button.isConnected = true;
controls["arch-list"] = list;
let release;
const archPost = () => new Promise(resolve => { release = resolve; });
""" + JS[JS.index('$("arch-archive").onclick'):JS.index('$("arch-rename").onclick')] + r"""
(async () => {
  const request = button.onclick({currentTarget:button});
  threads[0].busy = true;
  archChoices(list,threads);
  assert.equal(button.disabled,true);  // polling another thread must not unlock an in-flight click
  assert.match(list.innerHTML, /<summary>.*working.*<\/summary>/);
  threads[1].waiting = 1;
  archChoices(list,threads);
  release(null);
  await request;
  assert.equal(button.disabled,true);  // a waiting thread still cannot be archived
  threads[1].archived = true;
  archChoices(list,threads);
  assert.equal(button.textContent,"Restore");
  assert.equal(button.disabled,false);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_list_keys_keep_the_original_send_shortcuts_and_fire_input(self):
        for box in ("owl", "arch", "adv"):
            self.assertIn(f'chatKeys($("{box}-in"),', JS)
        self.assertIn('chatKeys(form.querySelector("textarea"), () => form.requestSubmit(), true)', JS)
        script = JS[JS.index("function chatKeys("):JS.index("// Up on the first line")] + r"""
const assert = require("node:assert/strict");
function enter(value, keys = {}, paper = false, s = value.length, end = s) {
  let sent = 0, edited = 0, blocked = false;
  const box = {value, selectionStart: s, selectionEnd: end,
    addEventListener(name, fn) { this.key = fn; },
    setRangeText(t, a, b, mode) { assert.equal(mode, "end"); this.value = value.slice(0, a) + t + value.slice(b); },
    dispatchEvent(e) { assert.equal(e.type, "input"); edited++; }};
  chatKeys(box, () => sent++, paper);
  box.key({key:"Enter", preventDefault() { blocked = true; }, ...keys});
  assert.equal(blocked, !!(sent || edited || keys.repeat));
  assert.equal(edited, Number(box.value !== value));
  return sent ? "sent" : box.value;
}
const shift = {shiftKey:true};
assert.equal(enter("- one"), "sent");
assert.equal(enter("- - -", shift), "- - -");
assert.equal(enter("  * ** *  ", {}, true), "  * ** *  ");
assert.equal(enter("- -", shift), "- -\n- ");
assert.equal(enter("* **bold**", shift), "* **bold**\n* ");
assert.equal(enter("> quoted", {repeat:true}), "> quoted");
assert.equal(enter("> quoted", {repeat:true, ctrlKey:true}, true), "> quoted");
assert.equal(enter("  - one", shift), "  - one\n  - ");
assert.equal(enter("009. one", shift), "009. one\n010. ");
assert.equal(enter("- [ ]", shift), "");
assert.equal(enter("1. [X]", {}, true), "");
assert.equal(enter("- [x](url)", shift), "- [x](url)\n- ");
assert.equal(enter("* [x] done", shift), "* [x] done\n* [ ] ");
assert.equal(enter("- one\n- ", shift), "- one\n");
assert.equal(enter("- one\nnext", shift, false, 5), "- one\n- \nnext");
assert.equal(enter("- one", shift, false, 3), "- one");
assert.equal(enter("- one", shift, false, 3, 5), "- one");
assert.equal(enter("~~~js\n- one", shift), "~~~js\n- one");
assert.equal(enter("~~~\n~~~\n- one", shift), "~~~\n~~~\n- one\n- ");
assert.equal(enter("a line", shift), "a line");
for (const keys of [{isComposing:true}, {keyCode:229}, {defaultPrevented:true}]) assert.equal(enter("- one", keys), "- one");
assert.equal(enter("+ one", {}, true), "+ one\n+ ");
assert.equal(enter("+ one", {ctrlKey:true}, true), "sent");
assert.equal(enter("+ one", {metaKey:true}, true), "sent");
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_owl_renders_only_trusted_output_and_keeps_raw_text(self):
        script = JS[JS.index("const ownerText ="):JS.index("function owlQuote()")] + r"""
const assert = require("node:assert/strict");
const OWL = [{role:"you", text:"**test**", quote:"<q>", html:"<script>bad</script>"}, {role:"you", text:"x".repeat(20001)}], OWL_BUSY = false;
const log = {}, $ = () => log, logEnd = () => true, logAfter = () => {}, window = {};
const esc = s => s.replace(/</g,"&lt;").replace(/>/g,"&gt;");
let calls = 0, sent;
const fetch = async (url, opts) => {
  calls++; sent = [url, JSON.parse(opts.body)];
  return {ok:true, json: async () => ({html:["<p><strong>test</strong></p>"]})};
};
owlLog();
assert.ok(log.innerHTML.includes("**test**"));
assert.ok(!log.innerHTML.includes("<script>"));
setImmediate(() => {
  assert.deepEqual(sent, ["/api/chat-markdown", {texts:["**test**"]}]);
  assert.ok(log.innerHTML.includes("<strong>test</strong>"));
  assert.ok(log.innerHTML.includes("&lt;q&gt;"));
  assert.ok(!log.innerHTML.includes("<script>"));
  assert.equal(OWL[0].text, "**test**");
  assert.equal(calls, 1);
});
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_paper_history_before_and_after_a_poll(self):
        text = "**Hello**\n" + XSS
        thread = dict(id="t1", chat=[dict(role="you", text=text), dict(role="you", text="automatic", by="agent")])
        with mock.patch.object(server, "lib_threads", return_value={"a.md": thread}):
            body = server.library_discussion("a.md")
        history = html.unescape(re.search(r'data-history="([^"]+)"', body)[1])
        self.assertEqual(json.loads(history), [text])
        self.assertNotIn(XSS, body)
        start = JS.index("  const history = JSON.parse(box.dataset.history")
        script = JS[JS.index("const histKeys ="):JS.index("function sizeOf(")] + """
const assert = require("node:assert/strict"), box = {dataset:{history: %s}};
const ta = {value:"draft", selectionStart:5, selectionEnd:5, addEventListener(_, fn){this.key = fn;},
            setSelectionRange(i,j){this.selectionStart=i; this.selectionEnd=j;}};
let T = null;
""" % json.dumps(history) + JS[start:JS.index("  if (box.dataset.busy", start)] + """
const step = key => { ta.key({key, preventDefault(){}}); return ta.value; };
assert.equal(step("ArrowUp"), history[0]);
T = {chat:[{role:"you",text:"first"}, {role:"you",text:"new"}, {role:"you",by:"agent",text:"skip"}, {role:"citations",text:"reply"}]};
assert.equal(step("ArrowDown"), "draft");  // polling cannot move the draft while browsing
assert.equal(step("ArrowUp"), "new");
assert.equal(step("ArrowDown"), "draft");
"""
        subprocess.run(["node", "-e", script], check=True)

    def test_markdown_is_for_display_only_and_never_uses_authored_html(self):
        text = "**Hello**\n\n- one\n- two\n\n" + XSS + " [link](javascript:bad)"
        msg = dict(role="you", text=text, html="<script>bad</script>")
        thread = dict(id="t1", title="topic", kind="chat", chat=[msg])
        with mock.patch.object(server, "arch_state", return_value=dict(chat=[msg], waiting=[msg])), \
                mock.patch.object(server, "adv_state", return_value=dict(threads=[thread])):
            arch = server.arch_view()
            adv = server.adv_thread_view("writer", "t1")
            paper = server.paper_msgs(thread, False)
        for out in (arch["chat"][0], arch["waiting"][0], adv["chat"][0]):
            self.assertEqual(out["text"], text)
            self.assertEqual(out["html"], server.md_chat(text))
        for html in (paper, adv["chat"][0]["html"]):
            self.assertIn("<strong>Hello</strong>", html)
            self.assertIn("<li>two</li>", html)
            self.assertIn("&lt;img", html)
            self.assertNotIn("<script>", html)
            self.assertNotIn("javascript:", html)

    def test_up_and_down_step_through_what_he_sent(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        html = urllib.request.urlopen(base).read().decode()
        html = html.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", DRIVE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-hist-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=40000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        import html as h
        got = json.loads(h.unescape(m.group(1)))
        L2 = "l1\nl2"
        for name, sent_key in (("owl", "question"), ("arch", "text"), ("adv", "text")):
            r = got[name]
            with self.subTest(name):
                self.assertEqual(r["up"], [XSS, "first", L2, L2])   # newest first; the fourth stays on the oldest
                self.assertTrue(r["up4"])   # and is not stopped
                self.assertEqual(r["down"], ["first", XSS, ""])   # forward, ends on what he had typed (nothing)
                self.assertTrue(r["down4"])   # not stepping: the browser's own move
                self.assertEqual(r["half"], [XSS, "half-typed"])   # stepping leaves the kept draft alone
                self.assertEqual(r["back"], ["half-typed", "from another tab"])   # and so does what another tab kept
                self.assertEqual(r["edit"], [XSS + "!", True])   # an edit is kept, also over a rebuild
                self.assertEqual(r["line2"], [False, "a\nb"])   # the caret on the second line of a draft: the browser moves it
                self.assertEqual(r["line1"], [True, XSS])
                self.assertEqual(r["downFirst"], [L2, False, L2])   # a stepped two-line message: Down on its first line is not stopped
                self.assertEqual(r["downLast"], [True, "first"])
                self.assertEqual(r["draft"], [True, "a\nb"])   # ends on the text he had typed
                self.assertEqual(r["mods"], [[False, "x"]] * 5)   # Shift, Alt, Ctrl, Meta and composition are left alone
                self.assertEqual(r["sel"], [False, "x"])   # a selection too
                self.assertEqual(r["pre"], "first")
                self.assertIn(json.dumps({sent_key: "first"}, separators=(",", ":"))[1:-1], r["sent"][0])   # the stepped text is what is sent
                self.assertEqual(r["sent"][1:], ["", "old draft"])   # the box is empty, the kept draft is not replaced
                self.assertEqual(r["after"], ["old draft"])   # it comes back at the next rebuild
                for no in ("by rule", "by button", "by agent", "Explain this passage."):
                    self.assertNotIn(no, r["seen"])   # what a rule, a button, an agent or the owl wrote is never stepped
        self.assertEqual(got["pwn"], [True, True])   # markup is text


if __name__ == "__main__":
    unittest.main()
