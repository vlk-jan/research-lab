"""One chat size, kept once in the browser, is the size of every chat.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-shared-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

# runs in the page after app.js: the old per-chat sizes are ignored, a size chosen once holds for the other chats and after a reload
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), cls = () => document.body.className.match(/dw-(narrow|half|full)/)[1], got = JSON.parse(sessionStorage.getItem("got") || "[]");
  await sleep(300);
  if (!sessionStorage.getItem("got")) {
    localStorage.setItem("nb-size", JSON.stringify({archmage: "half", owl: "narrow"}));
    openDrawer("archmage"); await sleep(300); got.push(cls());
    setSize("archmage", "full"); await sleep(100);
    openDrawer("owl"); await sleep(300); got.push(cls());
    openDrawer("news"); await sleep(300); got.push(cls());
    document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true})); await sleep(100); got.push(cls());
    setSize("news", "full"); sessionStorage.setItem("got", JSON.stringify(got)); location.reload(); return;
  }
  got.push(cls(), localStorage.getItem("nb-size"));
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""

class ChatSizeShared(unittest.TestCase):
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

    def test_the_size_is_one_for_every_chat(self):
        got = self.dump("#archmage", DRIVE)
        self.assertEqual(got[:4], ["narrow", "full", "full", "narrow"])   # old entries ignored; Escape from Full goes back to the size before
        self.assertEqual(got[4], "full")   # kept after a reload
        self.assertEqual(json.loads(got[5])["all"], "full")

    def test_the_first_paint_has_no_per_chat_size(self):
        self.assertNotIn("adv:proof", server.PANEL_JS)


if __name__ == "__main__":
    unittest.main()
