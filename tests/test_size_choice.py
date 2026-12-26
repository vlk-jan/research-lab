"""The chat's head offers Full, Half and Narrow as three buttons: one click gives that size, the current one shows pressed.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-size-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

# runs in the page after app.js: clicks the buttons and reads which one is pressed
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = [];
  let g;
  const snap = w => got.push([w, document.body.className.match(/dw-(narrow|half|full)/)[1], [...g.querySelectorAll("button[aria-pressed=true]")].map(b => b.dataset.size)]);
  await sleep(300); g = $("drawer-size"); advOpen("writer", "%s"); await sleep(500);
  setSize(OPEN, "narrow"); await sleep(100); snap("start");
  g.querySelector("[data-size=full]").click(); await sleep(100); snap("full");
  g.querySelector("[data-size=narrow]").click(); await sleep(100); snap("narrow");
  g.querySelector("[data-size=narrow]").click(); await sleep(100); snap("again");
  g.querySelector("[data-size=half]").click(); await sleep(100); snap("half");
  document.dispatchEvent(new KeyboardEvent("keydown", {key: "w", code: "KeyW", altKey: true, bubbles: true})); await sleep(100); snap("step");
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""

PAGE = """<script>(async () => { await new Promise(r => setTimeout(r, 500));
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify([$("drawer-size").hidden, getComputedStyle($("drawer-size")).display]) + "</pre>");
})()</script>"""


class SizeChoice(unittest.TestCase):
    def dump(self, url, script):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        html = urllib.request.urlopen(base + url).read().decode()
        html = html.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", script + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-size-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        return json.loads(m.group(1).replace("&quot;", '"'))

    def test_one_click_gives_the_size_and_the_current_one_is_pressed(self):
        tid = server.adv_new("writer")["id"]
        self.addCleanup(server.adv_change, "writer", lambda d: d.update(threads=[x for x in d["threads"] if x["id"] != tid]))
        got = self.dump("", DRIVE % tid)
        self.assertEqual(got, [["start", "narrow", ["narrow"]], ["full", "full", ["full"]], ["narrow", "narrow", ["narrow"]],
                               ["again", "narrow", ["narrow"]], ["half", "half", ["half"]], ["step", "full", ["full"]]])

    def test_the_buttons_read_full_half_narrow(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        page = urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/").read().decode()
        self.assertEqual(re.findall(r'data-size="(\w+)"', page), ["full", "half", "narrow"])

    def test_the_group_is_hidden_on_a_chat_page(self):
        got = self.dump("chat/archmage", PAGE)
        self.assertEqual(got[0], True)
        self.assertEqual(got[1], "none")


if __name__ == "__main__":
    unittest.main()
