"""Text typed to an advisor, the Archmage or the owl is kept in this browser until it is sent or emptied: it is in its box after a reload.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The browser test runs only with LAB_CHROMIUM (a chromium or chrome-headless-shell).
"""
import atexit
import html as h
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
    TMP = tempfile.mkdtemp(prefix="lab-test-reload-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

# the page keeps its phase in sessionStorage and reloads itself: one browser launch, a real reload
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), K = "nb-drafts:" + NB_LAB.project, keys = () => Object.keys(objGet(K)).sort(), type = (id, v) => { $(id).value = v; $(id).dispatchEvent(new Event("input")); };
  const real = window.fetch, post = f => { window.fetch = (u, o) => o && o.method === "POST" ? f() : real(u, o); };
  await sleep(300);
  if (!sessionStorage.phase) {
    advOpen("writer", "%(tid)s"); await sleep(500); type("adv-in", "adv text");
    openDrawer("archmage"); await sleep(300); type("arch-in", "arch text\\nsecond line");
    openDrawer("owl"); await sleep(300); type("owl-in", "owl text");
    sessionStorage.phase = "1"; sessionStorage.got = JSON.stringify({typed: keys()}); location.reload(); return;
  }
  const got = JSON.parse(sessionStorage.got); got.err = []; addEventListener("error", e => got.err.push(e.message));
  openDrawer("adv:writer"); await sleep(500); got.adv = $("adv-in").value;
  openDrawer("archmage"); await sleep(300); got.arch = $("arch-in").value;
  openDrawer("owl"); await sleep(300); got.owl = $("owl-in").value; got.after = keys();
  post(() => Promise.resolve({ok: true, json: async () => ({chat: [], text: "ok"})}));
  owlAsk(); await sleep(300); got.sent = keys();
  openDrawer("archmage"); await sleep(300); type("arch-in", "  \\n"); got.emptied = keys();
  post(() => Promise.reject(new Error("down")));
  type("arch-in", "lost  text "); archSend(); await sleep(300); got.failed = objGet(K).arch;
  window.fetch = (u, o) => Promise.resolve({ok: true, json: async () => ({error: "gone", missing: true, threads: [], discuss: []})});   // the thread is no longer on the server
  openDrawer("adv:writer"); await sleep(500); got.gone = keys(); window.fetch = real;
  localStorage.removeItem(K); for (let i = 0; i < 40; i++) draftSet("adv:x:" + i, "t" + i);
  got.cap = [keys().length, keys().includes("adv:x:0"), keys().includes("adv:x:10"), keys().includes("adv:x:39")];
  localStorage.removeItem(K); draftSet("owl", "x".repeat(30000)); got.long = objGet(K).owl.length; draftSet("owl", " \\n"); got.blank = keys();
  got.wrong = []; for (const raw of ["[1,2]", '"str"', "not json", "7", '{"owl":5,"arch":[1],"adv:a:b":null}']) { localStorage.setItem(K, raw); got.wrong.push([draftGet("owl"), draftGet("arch"), draftGet("adv:a:b")]); draftSet("owl", "ok"); got.wrong.push(objGet(K).owl); }
  const other = text => { const o = objGet(K); o.arch = text; localStorage.setItem(K, JSON.stringify(o)); };   // another tab of the same chat writes
  openDrawer("archmage"); await sleep(300); type("arch-in", "old");
  post(() => Promise.resolve({ok: true, json: async () => ({chat: [], text: "ok"})})); other("newer"); archSend(); await sleep(300); got.race1 = objGet(K).arch || "";
  type("arch-in", "old2"); post(() => Promise.reject(new Error("down"))); archSend(); other("newer2"); await sleep(300); got.race2 = [objGet(K).arch || "", $("arch-in").value]; window.fetch = real;
  localStorage.removeItem(K); const keep = Storage.prototype.setItem; Storage.prototype.setItem = () => { throw new Error("full"); };   // a browser that keeps nothing
  type("arch-in", "old3"); post(() => Promise.reject(new Error("down"))); archSend(); type("arch-in", "newer3"); await sleep(300); got.race3 = ARCH_DRAFT; Storage.prototype.setItem = keep; window.fetch = real;
  localStorage.setItem(K, JSON.stringify({"adv:hand:t": "by hand"})); draftSet("owl", "mine"); got.tabs = keys();
  localStorage.setItem(K, JSON.stringify({owl: "from the first project"}));
  sessionStorage.got = JSON.stringify(got); location.href = "%(other)s";   // a link to another page, of another project
})()</script>"""
OTHER = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)); await sleep(300); openDrawer("owl"); await sleep(300);
  const got = JSON.parse(sessionStorage.got); got.other = [NB_LAB.project, $("owl-in").value, Object.keys(objGet("nb-drafts:" + NB_LAB.project))];
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""


class KeptDraftReload(unittest.TestCase):
    def test_only_a_readable_thread_list_can_confirm_removal(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(server, "adv_file", return_value=os.path.join(tmp, "threads")):
            for body in (None, "{", "{}", '{"threads":[{"id":"a"}]}', '{"threads":[]}'):
                if body is not None:
                    with open(server.adv_file("writer"), "w") as f:
                        f.write(body)
                result = server.adv_thread_view("writer", "a")
                self.assertIn("error", result)
                self.assertEqual(bool(result.get("missing")), body == '{"threads":[]}', body)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_draft_limit_keeps_whole_characters_on_reload_and_send(self):
        with open(os.path.join(APP, "app", "assets", "app.js")) as f:
            js = f.read()
        script = 'const LAB = {project:"test"};\n' + js[js.index("const objGet ="):js.index("// Consuming a command")] + r"""
const assert = require("node:assert/strict");
let stored;
const localStorage = {getItem:()=>stored, setItem:(_, v)=>stored=v};
const prefix = "x".repeat(19999), text = prefix + "😀";
assert.equal(draftSet("owl", text), text);
assert.equal(JSON.parse(stored).owl, prefix);
assert.equal(draftGet("owl"), prefix);
draftDrop("owl", text);
assert.equal(draftGet("owl"), "");
const fits = prefix.slice(1) + "😀";
draftSet("owl", fits + "more");
draftDrop("owl", text);
assert.equal(draftGet("owl"), fits);
stored = JSON.stringify({owl:text.slice(0, 20000)});
assert.equal(draftGet("owl"), prefix);
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_advisor_restore_keeps_draft_and_old_archive_cannot_close_reopened_thread(self):
        with open(os.path.join(APP, "app", "assets", "app.js")) as f:
            js = f.read()
        script = js[js.index('  $("adv-arch").addEventListener'):js.index('  $("adv-done").addEventListener')] + """
(async () => {
  await click();
  assert.equal(posts.length, 0);
  a.thread = {id:tid, archived:true};
  const restore = click();
  assert(button.disabled);
  await click();
  assert.deepEqual(posts, [{thread:tid, archived:false}]);
  complete({ok:true});
  await restore;
  assert(!button.disabled);
  assert.deepEqual(actions, ["refresh"]);
  a.thread = {id:tid, archived:false};
  const archive = click();
  button.isConnected = false;  // the user left and reopened this same thread
  complete({ok:true});
  await archive;
  assert.deepEqual(actions, ["refresh"]);
})().catch(err => {console.error(err); process.exitCode = 1});
"""
        setup = """
const assert = require("node:assert/strict"), tid = "abc", id = "writer", a = {thread:null}, posts = [], actions = [];
let click, complete;
const button = {isConnected:true, addEventListener(_, cb) {click = () => cb({currentTarget:button});}}, $ = () => button;
const advPost = (_, act, data) => new Promise(resolve => {posts.push(data); complete = resolve;});
const advHere = () => true, advLoad = () => actions.push("refresh"), advOpen = () => actions.push("leave");
"""
        subprocess.run(["node", "-e", setup + script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_thread_refresh_leaves_topic_and_expanded_archive_alone(self):
        with open(os.path.join(APP, "app", "assets", "app.js")) as f:
            js = f.read()
        script = js[js.index("function advListHtml("):js.index("function advLog(")]
        script += js[js.index("async function advLoad("):js.index("const PICKING =")] + """
const assert = require("node:assert/strict");
const a = {tid:null, list:null}, advSt = () => a, advHere = () => true, advOf = () => "writer";
const CAST = {writer:{name:"Writer"}}, esc = s => s, dayOf = () => "", plural = () => "";
const fetch = async () => ({json:async () => ({threads:[{archived:true}], discuss:[]})}), setTimeout = () => {};
let updates = 0, archive = {open:true}, rendered;
const choices = {querySelector:() => archive, set innerHTML(html) {rendered = html; updates++; archive = {open:false};}};
const $ = id => id === "adv-choices" ? choices : null;
(async () => {
  await advLoad("writer");
  await advLoad("writer");
  assert.deepEqual([updates, archive.open], [1, true]);
  assert.match(rendered, /<details>/);
  assert.doesNotMatch(rendered, /adv-new-in/);
  a.tid = a.list.threads[0].id = "saved";
  const selected = advListHtml("writer");
  assert.match(selected, /<details open>/);
  assert.match(selected, /data-thread="saved" aria-current="true"/);
})().catch(err => {console.error(err); process.exitCode = 1});
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_temporary_poll_failure_keeps_the_open_draft(self):
        with open(os.path.join(APP, "app", "assets", "app.js")) as f:
            js = f.read()
        script = js[js.index("async function advLoad("):js.index("const PICKING =")] + """
const assert = require("node:assert/strict");
const a = {tid:"a", draft:{a:"keep"}}, advSt = () => a, advHere = () => true, advOf = () => "writer";
const advFull = () => false, advKey = () => "key", advOpen = (_, id) => a.tid = id;
let stored = "keep", draftSet = (_, text) => stored = text, retry, reply, rendered;
const fetch = async () => ({ok:true, json:async () => { if (!reply) throw Error("offline"); return reply; }}), setTimeout = fn => retry = fn;
const warning = {}, $ = () => warning, settleGeminiDraft = () => {}, advLog = () => rendered = true;
(async () => {
  await advLoad("writer");
  assert.match(warning.textContent, /Retrying/);
  assert.equal(stored, "keep");
  reply = {error:"unavailable"};
  await advLoad("writer");
  assert.deepEqual([stored, a.draft.a, a.tid], ["keep","keep","a"]);
  assert.equal(warning.textContent, "unavailable");
  reply = {chat:[]};
  await retry();
  assert.ok(rendered && warning.hidden);
  reply = {error:"gone", missing:true};
  await retry();
  assert.deepEqual([stored, a.draft.a, a.tid], ["","",null]);
})().catch(err => {console.error(err); process.exitCode = 1});
"""
        subprocess.run(["node", "-e", script], check=True)

    def test_drafts_survive_a_reload(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        tid = server.adv_new("writer")["id"]
        self.addCleanup(server.adv_change, "writer", lambda d: d.update(threads=[x for x in d["threads"] if x["id"] != tid]))
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        page = urllib.request.urlopen(base).read().decode().replace("<head>", f'<head><base href="{base}">', 1)
        with tempfile.TemporaryDirectory(prefix="lab-test-reload-browser-") as d:
            other = os.path.join(d, "other.html")
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(page.replace("</body>", (DRIVE % {"tid": tid, "other": "file://" + other}) + "</body>"))
            with open(other, "w", encoding="utf-8") as f:
                f.write(page.replace('"project": "Test"', '"project": "Other"').replace("</body>", OTHER + "</body>"))
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=40000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        got = json.loads(h.unescape(m.group(1)))
        adv = f"adv:writer:{tid}"
        self.assertEqual(got["typed"], sorted([adv, "arch", "owl"]))
        self.assertEqual([got["adv"], got["arch"], got["owl"]], ["adv text", "arch text\nsecond line", "owl text"])   # after the reload
        self.assertEqual(got["after"], sorted([adv, "arch", "owl"]))
        self.assertEqual(got["sent"], sorted([adv, "arch"]))   # a send drops its key and keeps the others
        self.assertEqual(got["emptied"], [adv])   # spaces only count as empty
        self.assertEqual(got["failed"], "lost  text ")   # put back after a failed send, exactly as typed
        self.assertEqual(got["gone"], ["arch"])   # a thread the server no longer has
        self.assertEqual(got["cap"], [30, False, True, True])
        self.assertEqual(got["long"], 20000)
        self.assertEqual(got["blank"], [])
        self.assertEqual(got["wrong"], [["", "", ""], "ok"] * 5)   # a wrong kind of value is empty and replaced at the next write
        self.assertEqual(got["race1"], "newer")   # a send removes the kept text only when it is still what was sent
        self.assertEqual(got["race2"], ["newer2", "old2"])   # and a failed send does not put its text over newer text of another tab, but back in its own box
        self.assertEqual(got["race3"], "newer3")   # nor over newer text of its own tab, also when the browser keeps nothing
        self.assertEqual(got["tabs"], ["adv:hand:t", "owl"])   # a key written by another tab stays
        self.assertEqual(got["other"], ["Other", "", []])   # another project at the same address
        self.assertEqual(got["err"], [])


if __name__ == "__main__":
    unittest.main()
