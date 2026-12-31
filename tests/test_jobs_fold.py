"""The jobs the Archmage sent fold to one line (count and age of the oldest job); a job that is stopping always shows; the choice is kept in the browser.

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
    TMP = tempfile.mkdtemp(prefix="lab-test-jobsfold-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

# runs in the page after app.js, with a stand-in fetch that gives the Archmage three jobs, one of them stopping
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {}, now = Date.now() / 1000;
  const job = (id, extra) => Object.assign({id, name: "job " + id, status: "running", started: now - 720, task: "t", step: "reading"}, extra);
  const A = {chat: [], busy: false, jobs: [job("a"), job("b", {started: now - 120}), job("c", {stopping: true, started: now - 60})], model: null};
  window.fetch = (u, o) => { const j = x => Promise.resolve({ok: true, json: async () => JSON.parse(JSON.stringify(x))});
    return j(u === "/api/archmage" ? A : {}); };
  const box = () => $("arch-jobs"), vis = el => !!el && el.checkVisibility();
  const rows = () => [...document.querySelectorAll("#arch-jobs .job")].map(r => vis(r));
  await sleep(300);
  openDrawer("archmage"); await sleep(500);
  let d = box().querySelector("details.jobs-fold");
  got.start = {has: !!d, open: !!d && d.open, text: d ? d.querySelector("summary").textContent : "", rows: rows(), link: box().querySelector(".job a") && box().querySelector(".job a").getAttribute("href")};
  d.querySelector("summary").click(); await sleep(200);
  got.clicked = {open: d.open, store: localStorage.getItem("nb-fold"), rows: rows()};
  A.jobs[0].step = "writing"; await archLoad(); await sleep(100);
  got.redrawn = {has: !!box().querySelector("details.jobs-fold"), open: box().querySelector("details.jobs-fold").open, text: box().textContent.includes("writing")};
  A.jobs.length = 0; await archLoad(); await sleep(100);
  got.emptied = {hidden: box().hidden};
  A.jobs.push(job("d")); await archLoad(); await sleep(100);
  got.back = {hidden: box().hidden, open: box().querySelector("details.jobs-fold").open};
  A.jobs.push(job("e", {name: "<img src=x onerror=window.pwn=1>"})); await archLoad(); await sleep(300);
  got.xss = {img: !!box().querySelector("img[src=x]"), pwn: !!window.pwn, text: box().textContent.includes("<img src=x")};
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""


class JobsFold(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_poll_refreshes_job_names_and_times_without_a_status_change(self):
        with open(os.path.join(APP, "app/assets/app.js")) as f:
            js = f.read()
        script = js[js.index("const JOB_SURE"):js.index("function sinceTick")] + """
const assert = require("node:assert/strict"), box = {dataset:{}}, $ = () => box;
const pic = () => "", faceOf = () => "", runPage = () => "", mins = String, plural = String, objGet = () => ({});
const esc = s => s.replaceAll("<", "&lt;");
const job = {id:"j1", name:"first", status:"running", started:30};
const ARCH = {jobs:[job, {id:"j2", status:"waiting", queued:20}]};
function poll() {
""" + js[js.index('  const jb = $("arch-jobs")'):js.index("  const follow = sent", js.index("function archLog("))] + """
  return box.innerHTML;
}
assert.match(poll(), /longest <span data-since="20"/);
job.name = "<new";
assert.match(poll(), /&lt;new/);
job.started = 10;
assert.match(poll(), /longest <span data-since="10"/);
ARCH.jobs[1].queued = 5;
assert.match(poll(), /longest <span data-since="5"/);
ARCH.jobs.length = 0;
assert.equal(poll(), "");
assert.equal(box.hidden, true);
"""
        subprocess.run(["node", "-e", script], check=True)

    def test_jobs_fold_to_one_line_and_the_choice_is_kept(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        page = urllib.request.urlopen(base).read().decode()
        page = page.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", DRIVE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-jobsfold-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(page)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        got = json.loads(h.unescape(m.group(1)))
        s = got["start"]
        self.assertTrue(s["has"]); self.assertFalse(s["open"])
        self.assertIn("3 jobs", s["text"]); self.assertIn("longest 12 min", s["text"])
        self.assertEqual(s["rows"], [False, False, True])   # only the stopping one shows when folded
        self.assertEqual(s["link"], "/run/a")
        self.assertTrue(got["clicked"]["open"])
        self.assertEqual(json.loads(got["clicked"]["store"]), {"arch-jobs": True})
        self.assertEqual(got["clicked"]["rows"], [True, True, True])
        self.assertEqual(got["redrawn"], {"has": True, "open": True, "text": True})
        self.assertTrue(got["emptied"]["hidden"])
        self.assertEqual(got["back"], {"hidden": False, "open": True})
        self.assertEqual(got["xss"], {"img": False, "pwn": False, "text": True})


if __name__ == "__main__":
    unittest.main()
