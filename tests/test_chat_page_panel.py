"""A chat shown as a page of its own (/chat/<id>) keeps the navigation panel: open, folding to the strip, the chat fills the rest.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-chatpanel-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

# runs in the page after app.js: measures the side and the drawer, folds and shows the panel with its toggle
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = [];
  const snap = () => { const s = $("side").getBoundingClientRect(), d = $("drawer").getBoundingClientRect(), t = document.querySelector("[data-side-tog]");
    got.push([Math.round(s.width), Math.round(d.left), Math.round(s.right), Math.round(d.right), innerWidth, getComputedStyle(t).display, document.documentElement.dataset.side || ""]); };
  await sleep(500); snap();
  document.querySelector("[data-side-tog]").click(); await sleep(400); snap();
  document.querySelector("[data-side-tog]").click(); await sleep(400); snap();
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""


class ChatPagePanel(unittest.TestCase):
    def dump(self, width):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        html = urllib.request.urlopen(base + "chat/archmage").read().decode()
        html = html.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", DRIVE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-chatpanel-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", f"--window-size={width},900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        return json.loads(m.group(1).replace("&quot;", '"'))

    def test_the_panel_folds_beside_the_chat(self):
        a, b, c = self.dump(1400)
        self.assertEqual(a[0], 314); self.assertLessEqual(abs(a[1] - a[2]), 1); self.assertEqual(a[3], a[4]); self.assertNotEqual(a[5], "none")
        self.assertEqual(b[0], 55); self.assertLessEqual(abs(b[1] - 55), 1); self.assertEqual(b[6], "closed")
        self.assertEqual(c[0], 314); self.assertLessEqual(abs(c[1] - c[2]), 1)

    def test_a_phone_has_the_strip_without_the_toggle(self):
        a = self.dump(700)[0]
        self.assertEqual(a[0], 55); self.assertEqual(a[5], "none")

    def test_the_css_shows_the_panel_and_lifts_the_hovered_strip(self):
        css = open(os.path.join(APP, "app", "assets", "app.css"), encoding="utf-8").read()
        self.assertNotIn("body.chat-page .side {", css)
        self.assertIn("@media (max-width: 760px) { body { --lp: var(--strip); } .side:hover { z-index: 5; }", css)


if __name__ == "__main__":
    unittest.main()
