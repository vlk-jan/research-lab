"""News starts with two links, "Needs you" and "Background work"; the view opened from one has a "‹ News" button that returns to News.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-nlinks-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

JS = open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8").read()
MACHINE = dict(name="box1", label="Box One", kind="box", gpu_cap=0)
HANDED = dict(key="h1", handed=1700000000, title="<b>x</b>", who="herald", what="made up")

# before app.js: nothing runs, nothing needs the owner, one item was handed to the Archmage; no machine is asked
FAKE = """<script>window.fetch = u => Promise.resolve({ok: true, json: async () => ({machines: [%s], hosts: {box1: {ok: false, error: "made up"}}, digest: [], agents: [], advisors: {}, needs: [], handed: [%s]})});</script>""" % (json.dumps(MACHINE), json.dumps(HANDED))

# after app.js
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {}, back = () => !!$("drawer-back"), body = () => $("drawer-b").textContent;
  const link = k => document.querySelector('#drawer-b [data-goto="' + k + '"]');
  await sleep(500);
  if (OPEN !== "news") openDrawer("news"); await sleep(300);
  got.links = [link("needs") && link("needs").textContent, link("work") && link("work").textContent]; got.newsBack = back();
  link("needs").click(); await sleep(300);
  got.needs = [$("drawer-t").textContent, body().includes("Nothing new waits for you."), back(), !!document.querySelector("#drawer-b details.nd-handed")];
  const d = document.querySelector("#drawer-b details.nd-handed"); d.open = true; await sleep(100);
  got.handed = [d.querySelector("b").textContent, !!d.querySelector("b b")];
  load(false); await sleep(300); got.polled = back();
  $("chat-tog").click(); await sleep(300); $("chat-tog").click(); await sleep(300); got.shown = [$("drawer-t").textContent, back()];
  $("drawer-back").click(); await sleep(300); got.news = [$("drawer-t").textContent, back()];
  link("work").click(); await sleep(300);
  got.work = [$("drawer-t").textContent, body().includes("Nothing is working in the background."), body().includes("Nothing has finished today."), back()];
  $("drawer-back").click(); await sleep(300); got.news2 = [$("drawer-t").textContent, back()];
  link("m:box1").click(); await sleep(300); got.machine = [$("drawer-t").textContent, back()];
  $("drawer-back").click(); await sleep(300); got.news3 = [$("drawer-t").textContent, back()];
  const pre = document.createElement("pre"); pre.id = "res"; pre.textContent = JSON.stringify(got); document.body.append(pre);
})()</script>"""


class NewsViewLinks(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_return_focus_and_notification_navigation(self):
        start = JS.rindex('document.addEventListener("click"', 0, JS.index('const g = e.target.closest("[data-goto]")'))
        script = """
const assert = require("node:assert/strict"), clicks = [], document = {addEventListener(k,f){ clicks.push(f); }};
let OPEN = "news", NEWS_BACK = "", SAYING = "reply", focus;
const mine = () => true, openDrawer = target => { OPEN = target; };
const back = {focus(){focus = "back";}}, box = {hidden:false};
const $ = id => id === "drawer-back" ? back : box;
const link = {dataset:{goto:"work"},focus(){focus = "source";},closest:()=>null};
const all = () => [link];
function click(g,b) { clicks.forEach(fn=>fn({target:{closest:s=>s==="[data-goto]" ? g : b},preventDefault(){}})); }
""" + JS[start:JS.index('$("drawer-size").addEventListener', start)] + """
click(link,null);
assert.equal(focus,"back");
click(null,back);
assert.equal(focus,"source");
click({...link,closest:()=>box},null);
assert(box.hidden && !SAYING && !NEWS_BACK);
assert.equal(OPEN,"work");
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_drawer_refresh_keeps_each_history_group_independent(self):
        script = """
const assert = require("node:assert/strict"), S = {handed:[{handed:1}]}, CAST = {herald:{}};
let toggle;
const document = {addEventListener(k, fn) { if (k === "toggle") toggle = fn; }};
const needs = () => [{old:true}], inbox = () => [{importance:"skip"}], store = () => [], machines = () => [];
const mine = () => true, esc = String, pic = () => "", whenWords = pic, leadsTo = pic, plural = pic, sayKey = pic, onSite = () => false;
""" + JS[JS.index("function needsDetail()"):JS.index("function inbox()")] + JS[JS.index("const NEWS_OPEN"):JS.index('document.addEventListener("toggle"', JS.index("function newsDetail"))] + """
for (const name of ["older", "handed", "minor"]) {
  const draw = () => needsDetail() + newsDetail();
  const fold = {dataset:{drawerFold:name}, open:true, matches:s=>s.includes("data-drawer-fold")};
  toggle({target:fold});
  assert.ok(draw().includes('data-drawer-fold="' + name + '" open'));
  assert.equal(draw().split(" open>").length, 2);
  fold.open = false; toggle({target:fold});
  assert.ok(!draw().includes(" open>"));
}
"""
        subprocess.run(["node", "-e", script], check=True)


    def test_the_script_links_the_two_views_and_returns_to_the_one_opened_from(self):
        i = JS.index("function newsDetail")
        self.assertIn('data-goto="needs"', JS[i:i + 6000])
        self.assertIn('data-goto="work"', JS[i:i + 6000])
        self.assertIn("NEWS_BACK === OPEN", JS)

    def test_news_links_to_needs_and_work_and_each_returns_to_news(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        with mock.patch.object(server, "machines_cfg", lambda: [MACHINE]):
            html = urllib.request.urlopen(base).read().decode()
        html = html.replace("<head>", f'<head><base href="{base}">' + FAKE, 1).replace("</body>", DRIVE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-nlinks-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        import html as h
        got = json.loads(h.unescape(m.group(1)))
        self.assertEqual(got, {"links": ["Needs you", "Background work"], "newsBack": False,
                               "needs": ["Needs you", True, True, True], "handed": ["<b>x</b>", False], "polled": True, "shown": ["Needs you", True],
                               "news": ["News", False], "work": ["Background work", True, True, True], "news2": ["News", False],
                               "machine": ["Box One", True], "news3": ["News", False]})


if __name__ == "__main__":
    unittest.main()
