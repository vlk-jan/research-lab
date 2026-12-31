"""A machine's card lists my jobs (a cluster) or my busiest processes (a box), and machine text stays text.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The browser test runs only with LAB_CHROMIUM (a chromium or chrome-headless-shell).
"""
import atexit
import html as htmllib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-mjobs-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

MACHINES = [dict(name="boxa", label="Box A", kind="box", gpu_cap=0), dict(name="clus", label="Cluster", kind="slurm", gpu_cap=0)]
NOW = time.time()
BOX = dict(ok=True, dot="mine", say="running my work", checked=NOW, load=1.0, cores=32, mem_used=1.0, mem_total=100.0, skipped=0,
           gpus=[dict(index=0, name="A100", mem_used=1.0, mem_total=40.0, util=50.0, users=[dict(user="me", gb=1.0, mine=True, pid="4242")])],
           mine=[dict(pid="4242", elapsed="01:02:03", cpu=99.0, gb=2.0, cmd="train.py --lr 0.1"),
                 dict(pid="4343", elapsed="00:10:00", cpu=5.0, gb=0.1, cmd="train.py <img src=x onerror=alert(1)>")],
           lab={"k": ["expa", "4242", "Box A"]})
JOB = dict(state="running", elapsed="0:10:00", limit="1:00:00", partition="gpu", gres="gpu:a100:1", cpus="8", mem="32G", where="node01")
SLURM = dict(ok=True, dot="mine", say="2 of my jobs running", checked=NOW, pools={}, done=[], skipped=0, gpus_in_use=1, jobs=[
    dict(JOB, id="123_4", name="train-a", lab="expa"),
    dict(JOB, id="124_[0-3]", name="sweep <b>x</b>", state="pending", where="(Priority)", limit="2:00:00"),
    dict(JOB, id="125", name="side", lab="mark:red-fox")])

# before app.js: the status is made up here, so no machine is asked
FAKE = """<script>window.fetch = u => Promise.resolve({ok: true, json: async () => ({machines: %s, hosts: {boxa: %s, clus: %s}, digest: [], agents: [], advisors: {}})});</script>""" % (json.dumps(MACHINES), json.dumps(BOX), json.dumps(SLURM))

# after app.js
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {};
  await sleep(500);
  for (const k of ["boxa", "clus"]) { openDrawer("m:" + k); await sleep(300); got[k] = {text: $("drawer-b").innerText, imgs: document.querySelectorAll("#drawer-b img").length}; }
  const pre = document.createElement("pre"); pre.id = "res"; pre.textContent = JSON.stringify(got); document.body.append(pre);
})()</script>"""


class MachineJobs(unittest.TestCase):
    def test_box_command_marks_only_a_successful_process_listing(self):
        cmd = server.BOX_CMD.split('echo "#mine";', 1)[1].split('echo "#pids"', 1)[0]
        rows = "1 00:01 1 200 grep python\n" + "".join(f"{pid} 01:00 10 100 python task.py\n" for pid in range(2, 16))
        for status, count in ((0, 12), (1, 12), (0, 14)):
            script = f'ps() {{ cat; return {status}; }}; ' + cmd
            out = subprocess.check_output(["sh", "-c", script], input=''.join(rows.splitlines(True)[:count + 1]), text=True)
            self.assertEqual(out.endswith("#mine-ok\n"), status == 0 and count <= 12)
            self.assertEqual(out.splitlines()[:12], rows.splitlines()[1:13])
            self.assertNotIn("14 01:00", out)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_box_distinguishes_empty_from_incomplete_process_list(self):
        with open(os.path.join(server.ASSETS, "app.js")) as f:
            js = f.read()
        script = 'const document = {addEventListener(){}}, esc = String, bar = () => "", ago = () => "", hms = () => 100;\n'
        script += js[js.index("const MSTOP ="):js.index("function workItems()")]
        row = "4242 1-01:20:30 99 100 train.py\n"
        for rows, complete in (("", False), ("#mine-ok", True), ("12 00:01\n#mine-ok", False),
                               (row + "42 " + "9" * 400 + "-01:20:30 10 55 a.py\n#mine-ok", False),
                               (row + "42 NaN 12 55 a.py\n#mine-ok", False), (row + "#mine-ok", True)):
            host = server.probe_box(f"#mine\n{rows}\n#pids\n#end")
            page = subprocess.check_output(["node", "-e", script + f'console.log(boxDetail("boxa", {json.dumps(host)}))'], text=True)
            self.assertEqual("None of mine." in page, complete and row not in rows)
            self.assertEqual("Incomplete process list" in page, not complete)
            self.assertEqual("train.py" in page, row in rows)
            self.assertEqual(server.machine_data(host)["processes_complete"], complete)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_box_matches_gpu_processes_by_owner_and_pid(self):
        gpu = BOX["gpus"][0]
        other = dict(gpu, index=1, users=[dict(user="other", mine=False, gb=1, pid="4242")])
        host = dict(BOX, gpus=[gpu, other, dict(gpu, index=2, users=[]), dict(gpu, index=3)])
        with open(os.path.join(server.ASSETS, "app.js")) as f:
            js = f.read()
        script = 'const document = {addEventListener(){}}, esc = String, bar = () => "", ago = () => "", hms = () => 100;\n'
        script += js[js.index("const MSTOP ="):js.index("function workItems()")]
        page = subprocess.check_output(["node", "-e", script + f'console.log(boxDetail("boxa", {json.dumps(host)}))'], text=True)
        self.assertIn("GPU 0, 3 · experiment expa", page)
        self.assertIn("other 1.0 GB", page)
        self.assertIn("No GPU processes reported", page)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_incomplete_queue_never_claims_no_jobs_or_zero_gpu_use(self):
        with open(os.path.join(server.ASSETS, "app.js")) as f:
            js = f.read()
        script = 'const document = {addEventListener(){}}, esc = String, bar = () => "", ago = () => "", plural = String;\n'
        script += js[js.index("const MSTOP ="):js.index("function workItems()")]
        for queue, complete in (("", False), ("#queue-ok", True), ("124_[0-3]|sweep|PENDING|0:00|1:00|gpu|gpu:1|4|16G|(Priority)", False)):
            host = server.probe_slurm(f"#jobs\n{queue}\n#end")
            server.labjobs.mark(host, MACHINES[1], launches=[])
            page = subprocess.check_output(["node", "-e", script + f'console.log(slurmDetail({json.dumps(host)}, 0, "clus"))'], text=True)
            self.assertEqual(host["state"], "no jobs of mine" if complete else "incomplete queue")
            self.assertEqual("None of mine." in page, complete)
            self.assertEqual("0 in use" in page, complete)
            self.assertEqual("Incomplete queue" in page, not complete)
            if host["jobs"]:
                self.assertIn("124_[0-3]", page)
                self.assertNotIn("Stop the whole array", page)

    def test_a_browser_card_lists_the_jobs_as_text(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        with mock.patch.object(server, "machines_cfg", lambda: MACHINES):
            page = urllib.request.urlopen(base).read().decode()
        page = page.replace("<head>", f'<head><base href="{base}">' + FAKE, 1).replace("</body>", DRIVE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-mjobs-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(page)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        got = json.loads(htmllib.unescape(m.group(1)))
        box, clus = got["boxa"], got["clus"]
        self.assertIn("4242 train.py --lr 0.1", box["text"])
        self.assertIn("01:02:03 · 0.99 cores · 2.0 GB · GPU 0 · experiment expa", box["text"])
        self.assertIn("4242 train.py --lr 0.1\nrunning\n01:02:03", box["text"])
        self.assertIn("onerror=alert(1)>\nidle", box["text"])
        self.assertIn("<img", box["text"])   # shown as text
        self.assertEqual((box["imgs"], clus["imgs"]), (0, 0))
        self.assertIn("123_4", clus["text"])
        self.assertIn("gpu · gpu:a100:1, 8 cores, 32G · 0:10:00 of 1:00:00 · node01 · experiment expa", clus["text"])
        self.assertIn("124_[0-3]", clus["text"])
        self.assertIn("(Priority)", clus["text"])
        self.assertIn("sweep <b>x</b>", clus["text"])
        self.assertIn("the Lab's job red-fox", clus["text"])


if __name__ == "__main__":
    unittest.main()
