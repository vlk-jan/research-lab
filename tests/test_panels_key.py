"""The key "\\" (hide both panels, bring them back) keeps what it remembers apart from News's list of read messages, and a value of the
wrong kind already stored in a browser does no harm to either.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-panels-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {}, key = k => document.dispatchEvent(new KeyboardEvent("keydown", {key: k, bubbles: true})), news = () => { try { return newsDetail().includes("NEWSHEAD"); } catch (e) { return String(e); } };
  await sleep(500); S = {hosts: {}, digest: [{key: "k1", text: "t", headline: "NEWSHEAD", importance: "info", t: 1700000000, gkey: "g", group: "G"}]};
  setSide(true); showChat(true); localStorage.clear(); localStorage.setItem("nb-read", '["a","b"]');
  key("\\\\"); key("\\\\"); got.readKept = localStorage.getItem("nb-read") === '["a","b"]'; got.panelsKept = !!JSON.parse(localStorage.getItem("nb-panels") || "{}").side; got.owlList = Array.isArray(OWL);
  localStorage.removeItem("nb-read"); setSide(true); showChat(true);
  key("\\\\"); got.hidden = sideClosed(); got.news1 = news(); key("\\\\"); got.back = !sideClosed() && !!OPEN; got.news2 = news();
  localStorage.setItem("nb-read", JSON.stringify({side: true, chat: false})); got.newsObj = news();   // a wrong kind left by an older page
  setSide(false); showChat(false); localStorage.removeItem("nb-read"); localStorage.setItem("nb-panels", JSON.stringify(["x"])); key("\\\\"); got.listOk = !sideClosed();
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""


class PanelsKey(unittest.TestCase):
    def test_the_key_and_news_do_not_share_a_stored_value(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        html = urllib.request.urlopen(base).read().decode()
        html = html.replace("<head>", f'<head><base href="{base}">', 1).replace("<head>", '<head><script>sessionStorage.setItem("nb-owl", "{}")</script>', 1).replace("</body>", DRIVE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-panels-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        import html as h
        self.assertEqual(json.loads(h.unescape(m.group(1))), {"readKept": True, "panelsKept": True, "owlList": True, "hidden": True, "news1": True, "back": True, "news2": True, "newsObj": True, "listOk": True})


if __name__ == "__main__":
    unittest.main()
