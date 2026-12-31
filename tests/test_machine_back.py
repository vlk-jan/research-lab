"""A machine opened from News has a "‹ News" button that returns to News; one opened from the address or restored at load has none.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-mback-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

JS = open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8").read()
MACHINE = dict(name="box1", label="Box <One>", kind="box", gpu_cap=0)

# before app.js: the status is made up here, so no machine is asked
FAKE = """<script>window.fetch = u => Promise.resolve({ok: true, json: async () => ({machines: [%s], hosts: {box1: {ok: false, error: "made up"}}, digest: [], agents: [], advisors: {}})});</script>""" % json.dumps(MACHINE)

# after app.js
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {}, go = () => document.querySelector('#drawer-b [data-goto="m:box1"]'), back = () => !!$("drawer-back");
  await sleep(500);
  if (location.hash) { got.title = $("drawer-t").textContent; got.back = back(); }
  else {
    if (OPEN !== "news") openDrawer("news"); await sleep(300); go().click(); await sleep(300);
    got.title = $("drawer-t").textContent; got.back = back(); got.text = back() && $("drawer-back").textContent;
    load(false); await sleep(300); got.polled = back();   // the view is rebuilt on every poll
    setSize("m:box1", "half"); await sleep(200); got.sized = back();
    const fake = document.createElement("div"); fake.dataset.agent = "x"; fake.innerHTML = '<button id="drawer-back">x</button>'; document.body.append(fake);
    fake.firstChild.click(); await sleep(300); got.agent = $("drawer-t").textContent; fake.remove();   // a button inside an agent's text does not go back
    if (back()) $("drawer-back").click(); await sleep(300); got.title2 = $("drawer-t").textContent; got.back2 = back();
  }
  const pre = document.createElement("pre"); pre.id = "res"; pre.textContent = JSON.stringify(got); document.body.append(pre);
})()</script>"""


class MachineBack(unittest.TestCase):
    def test_the_script_sets_the_flag_in_the_goto_handler(self):
        self.assertRegex(JS, r"NEWS_BACK = OPEN === \"news\" && !toast \?")
        self.assertIn("drawer-back", JS)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_return_link_survives_hiding_but_not_visiting_another_drawer(self):
        script = JS[JS.index("function renderDrawer()"):JS.index("// ---- the drawer in three sizes")] + """
const assert = require("node:assert/strict"), S = {hosts:{}}, body = {};
const $ = id => id === "drawer-b" ? body : id === "drawer-t" ? {} : null;
const advOf = () => null, mOf = () => null, machines = () => [], archBuild = () => {};
const workDetail = () => "work", renderWork = html => body.innerHTML = html;
let OPEN = NEWS_BACK = "work";
renderDrawer();
assert.match(body.innerHTML, /drawer-back/);
OPEN = null; renderDrawer();
OPEN = "work"; renderDrawer();
assert.match(body.innerHTML, /drawer-back/);
OPEN = "archmage"; renderDrawer();
OPEN = "work"; renderDrawer();
assert.doesNotMatch(body.innerHTML, /drawer-back/);
"""
        subprocess.run(["node", "-e", script], check=True)

    def run_page(self, hash=""):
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
        with tempfile.TemporaryDirectory(prefix="lab-test-mback-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html") + hash], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        import html as h
        return json.loads(h.unescape(m.group(1)))

    def test_a_machine_opened_from_news_returns_to_news(self):
        self.assertEqual(self.run_page(), {"title": "Box <One>", "back": True, "text": "‹ News", "polled": True, "sized": True, "agent": "Box <One>", "title2": "News", "back2": False})

    def test_a_machine_opened_from_the_address_has_no_button(self):
        self.assertEqual(self.run_page("#box1"), {"title": "Box <One>", "back": False})


if __name__ == "__main__":
    unittest.main()
