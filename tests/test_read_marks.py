"""What was read in News and which message boxes were closed stays so when today's digest is longer than the lists the browser keeps.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-marks-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

# before app.js: a digest of 250 messages, newest first as the server sends it, all worth a box in the second half of the test
FAKE = """<script>window.fetch = () => Promise.resolve({ok: true, json: async () => ({machines: [], hosts: {}, agents: [{who: "main", name: "reply", started: 1, ended: 2, say: "a long reply"}], advisors: {}, needs: [], handed: [],
  digest: [...Array(250).keys()].map(i => ({key: "k" + i, text: "t" + i, headline: "H" + i, importance: sessionStorage.phase > 1 ? "now" : "later", needs_you: true, t: 1700000000 - i, gkey: "g" + i % 5, group: "G" + i % 5}))})});</script>"""

# after app.js; the page keeps its phase in sessionStorage and reloads itself: one browser launch, real reloads
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = JSON.parse(sessionStorage.got || "{}"), unread = () => $("news-n").hidden ? 0 : +$("news-n").textContent, again = n => { sessionStorage.phase = n; sessionStorage.got = JSON.stringify(got); location.reload(); };
  const box = () => $("say") && !$("say").hidden ? $("say").querySelector("b").textContent : "", hit = () => { const b = $("news-all"), r = b.getBoundingClientRect(); return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === b; };
  await sleep(500);
  if (!sessionStorage.phase) {
    if ($("say")) $("say-x").click();   // the reply's own box
    got.before = unread(); if (OPEN !== "news") openDrawer("news"); got.missed = [];
    for (const side of [true, false]) for (const size of SIZES) { setSide(side); setSize("news", size); await sleep(400); localStorage.removeItem("nb-read"); render(); if (!hit()) got.missed.push([side, size, "covered"]); $("news-all").click(); if (unread() || $("news-all")) got.missed.push([side, size, unread()]); }
    return again(1);
  }
  if (sessionStorage.phase === "1") {
    got.reloaded = unread(); got.reply = box();
    localStorage.setItem("nb-read", JSON.stringify([...Array(900).keys()].map(i => "old" + i))); if (OPEN !== "news") openDrawer("news"); render(); $("news-all").click(); got.kept = [unread(), store("nb-read").length];   // the keys of other days do not pile up
    localStorage.removeItem("nb-read");   // unread again, and now urgent: a read message never rises
    return again(2);
  }
  if (sessionStorage.phase === "2") {   // one box rises for all of them: closing it brings no other, and every one is marked as said
    got.box = [box(), $("say").querySelector(".say-f a").textContent]; $("say-x").click(); got.next = box(); got.said = new Set(store("nb-said").filter(k => /^k\\d+$/.test(k))).size;
    return again(3);
  }
  got.risen = box(); document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""


class ReadMarks(unittest.TestCase):
    def test_marks_cover_the_whole_digest(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        page = urllib.request.urlopen(base).read().decode().replace("<head>", f'<head><base href="{base}">' + FAKE, 1).replace("</body>", DRIVE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-marks-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(page)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=40000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        got = json.loads(h.unescape(m.group(1)))
        self.assertEqual(got["before"], 250)
        self.assertEqual(got["missed"], [])   # the button is reached and clears the count, with the side panel open and folded, at every size of the drawer
        self.assertEqual(got["reloaded"], 0)
        self.assertEqual(got["kept"][0], 0)
        self.assertLessEqual(got["kept"][1], 450)
        self.assertEqual([got["box"], got["next"], got["said"]], [["H0", "and 249 more in the inbox"], "", 250])
        self.assertEqual([got["reply"], got["risen"]], ["", ""])   # nor does the Archmage's reply, closed first, rise again


if __name__ == "__main__":
    unittest.main()
