"""Stop on a job or process of a machine's card: only the owner, only an id the Lab's last check listed as his, and
only checked digits (and a checked sha256) in the line sent over ssh. No machine is reached: ssh is a recorder.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import hashlib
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
import urllib.error
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-mstop-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402
import owner  # noqa: E402

MACHINES = [dict(name="boxa", label="Box A", kind="box", ssh=["boxa", "boxa-far"], partitions=[], gpu_cap=None, ignore_gpus=[], pools={}),
            dict(name="clus", label="Cluster", kind="slurm", ssh=["clus"], partitions=[], gpu_cap=None, ignore_gpus=[], pools={})]
SUM = hashlib.sha256(b"python train.py --lr 0.1\n").hexdigest()
T = int(time.time()) - 60   # a launch of a minute ago: the Herald follows launches of the last 14 days
JOB = dict(state="running", elapsed="0:10:00", limit="1:00:00", partition="gpu", gres="gpu:a100:1", cpus="8", mem="32G", where="node01")


def probes():
    box = dict(ok=True, kind="box", via="boxa", pids=["4242", "4343"], lab={f"expb|{T}|4242": ["expb", "4242", "Box A"]},
               mine=[dict(pid="4242", elapsed="01:00:00", cpu=99.0, gb=1.0, cmd="train.py --lr 0.1", sum=SUM),
                     dict(pid="4343", elapsed="01:00:00", cpu=99.0, gb=1.0, cmd="old.py")])   # no sum: no Stop
    clus = dict(ok=True, kind="slurm", via="clus", done=[], lab={f"expc|{T}|202": ["expc", "202", "Cluster"]},
                jobs=[dict(JOB, id="123_4", name="train-a"), dict(JOB, id="124_[0-3]", name="sweep", state="pending", array=True),
                      dict(JOB, id="125", name="side"), dict(JOB, id="202_1", name="exp-c", lab="expc"), dict(JOB, id="202", name="exp-c", lab="expc")])
    return dict(boxa=box, clus=clus)


# the page: the status is made up and the two POSTs of a Stop are answered here, so nothing is asked; confirm() says yes and keeps its text
FAKE = """<script>window.GOT = {asked: [], posts: []}; window.confirm = t => { GOT.asked.push(t); return true; };
window.fetch = (u, o) => { if (o && o.method === "POST") { GOT.posts.push([u, JSON.parse(o.body)]);
  return Promise.resolve({ok: true, json: async () => GOT.posts.length === 1 ? {ask: "Stop job 123_4 (<img src=x>) on Cluster? Slurm cancels it.", token: "t1"} : {said: "Stopped <img src=x> on Cluster."}}); }
  return Promise.resolve({ok: true, json: async () => ({machines: %s, hosts: %s, digest: [], agents: [], advisors: {}})}); };</script>"""
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  await sleep(500); openDrawer("m:clus@far"); await sleep(300);
  const ids = [...document.querySelectorAll("#drawer-b [data-mstop]")].map(b => b.dataset.id);
  document.querySelector('#drawer-b [data-id="123_4"]').click(); await sleep(800);
  const pre = document.createElement("pre"); pre.id = "res";
  pre.textContent = JSON.stringify(Object.assign(GOT, {ids, text: $("drawer-b").innerText, imgs: document.querySelectorAll("#drawer-b img").length})); document.body.append(pre);
})()</script>"""


class ArrayStop(unittest.TestCase):
    def test_confirm_the_listed_array_and_stop_its_launch_once(self):
        import machine_stop
        hosts = probes()
        hosts["clus"]["jobs"].extend([dict(JOB, id="124_5"), dict(JOB, id="1240_1")])
        data = {"sweep": {"launch": {"t": T, "where": "clus", "by": "lab", "exit_t": T + 1,
                                     "job": "125", "jobs": ["125", "124"], "followed": True}}}
        h = mock.Mock(headers={"Sec-Fetch-Site": "same-origin"})
        with mock.patch.object(server, "machines_cfg", return_value=MACHINES), mock.patch.dict(server.STATUS["hosts"], hosts), \
                mock.patch.object(server.experiment, "change", lambda fn: fn(data)), mock.patch.object(server, "ssh", return_value="#rc 0") as ssh:
            def stop(i, **body):
                return machine_stop.stop(h, "clus", dict(id=i, **body))
            for bad in ("124", "124_[0-4]", "124_[0-3];", "124_[1-2:0]"):
                self.assertIn("error", stop(bad))
            row = "124_[0-3]"
            q = stop(row)
            self.assertIn("4 waiting, 1 running", q["ask"])
            self.assertIn("error", stop(row, token="wrong"))
            ssh.assert_not_called()
            self.assertIn("said", stop(row, token=q["token"]))
            self.assertIn("error", stop(row, token=q["token"]))
            ssh.assert_called_once_with("clus", machine_stop.command("slurm", "124"), timeout=30)
            rec = data["sweep"]
            self.assertIn("owner_stop", rec["launch"])
            with mock.patch.object(server.experiment, "queue_scoring") as score:
                server.exp_job_ended(f"sweep|{T}|124", {"cancelled": 4, "completed": 1})
                self.assertFalse(rec.get("ended"))
                self.assertTrue(server.experiment.partial_problem(rec, "end checked"))
                server.exp_job_ended(f"sweep|{T}|125", {"completed": 1})
                score.assert_not_called()
            self.assertEqual(rec["stopped"], "stopped by the owner from the card of Cluster")
            self.assertFalse(server.experiment.may_score(rec, T))
            self.assertTrue(server.experiment.partial_problem(rec, "use one task"))
            self.assertIsNone(server.experiment.partial_problem(rec, "End checked, use one task"))
            self.assertEqual(server.experiment.incomplete(rec["launch"]), "124: 4 cancelled")
        self.assertEqual(machine_stop.waiting_tasks("98_[0-6:2,9%3]"), 5)


class MachineStop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        self.calls = []

        def ssh(alias, cmd, timeout=20):
            self.calls.append((alias, cmd))
            return self.reply
        self.reply = '#rc 0\n#end\n'
        for p in (mock.patch.object(server, "ssh", ssh), mock.patch.object(server, "machines_cfg", lambda: MACHINES),
                  mock.patch.dict(server.STATUS["hosts"], probes(), clear=True), mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"})):
            p.start(); self.addCleanup(p.stop)
        self.sess = secrets_session()

    def post(self, name, body, sess=True, site="same-origin"):
        h = {"Content-Type": "application/json", "Sec-Fetch-Site": site}
        if sess:
            h["X-Lab-Owner"] = self.sess
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/machine/{name}/stop", data=json.dumps(body).encode(), headers=h)
        try:
            r = urllib.request.urlopen(req)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, json.loads(r.read().decode())

    def stop(self, name, i):
        code, d = self.post(name, {"id": i})
        self.assertEqual(code, 200, d)
        self.assertIn("token", d, d)
        return d, self.post(name, {"id": i, "token": d["token"]})

    def test_a_cluster_job_is_stopped_after_the_ask(self):
        d, (code, r) = self.stop("clus", "123_4")
        self.assertEqual(d["ask"], "Stop job 123_4 (train-a) on Cluster? Slurm cancels it.")
        self.assertEqual(code, 200, r)
        self.assertEqual(self.calls, [("clus", 'scancel -u "$USER" 123_4 2>&1; echo "#rc $?"; echo "#end"')])
        self.assertIn("Stopped", r["said"])

    def test_b_ids_not_listed_never_reach_ssh(self):
        for name, i in (("clus", "999"), ("clus", "123;rm -rf ~"), ("clus", "124_[0-4]"), ("clus", "-1"), ("clus", "123\n"), ("clus", 123), ("clus", "１２３"),
                        ("boxa", "4343"), ("boxa", "4242 "), ("nosuch", "123"), ("clus", "123_4$(id)")):
            for body in ({"id": i}, {"id": i, "token": "x"}):
                code, d = self.post(name, body)
                self.assertTrue(d.get("error"), (name, i, d))
                self.assertNotIn("token", d)
        server.STATUS["hosts"]["clus"] = dict(ok=False, kind="slurm", error="no answer")
        self.assertTrue(self.post("clus", {"id": "123_4"})[1].get("error"))
        self.assertEqual(self.calls, [])

    def test_c_token_rules(self):
        a = self.post("clus", {"id": "123_4"})[1]["token"]
        code, d = self.post("clus", {"id": "125", "token": a})   # the token of job A for job B
        self.assertEqual(code, 403, d)
        b = self.post("clus", {"id": "125"})[1]["token"]
        self.assertEqual(self.post("clus", {"id": "125", "token": b})[0], 200)
        code, d = self.post("clus", {"id": "125", "token": b})   # used once already
        self.assertEqual(code, 403, d)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.post("clus", {"id": "125"}, sess=False)[0], 403)
        self.assertEqual(self.post("clus", {"id": "125"}, site="cross-site")[0], 403)
        t = self.post("clus", {"id": "125"})[1]["token"]
        self.assertEqual(self.post("clus", {"id": "125", "token": t}, site="cross-site")[0], 403)
        self.assertEqual(self.post("clus", {"id": "125", "token": t}, sess=False)[0], 403)
        self.assertEqual(len(self.calls), 1)

    def test_d_a_changed_process_is_refused(self):
        d = self.post("boxa", {"id": "4242"})[1]
        self.assertIn("Only this process gets it; its child processes may keep running.", d["ask"])
        server.STATUS["hosts"]["boxa"] = dict(probes()["boxa"], mine=[dict(probes()["boxa"]["mine"][0], sum="0" * 64)])
        code, r = self.post("boxa", {"id": "4242", "token": d["token"]})
        self.assertEqual(code, 403, r)
        self.assertEqual(self.calls, [])

    def test_e_a_launch_gets_the_owner_s_stop(self):
        server.experiment.change(lambda d: d.update(expb={"launch": {"t": T, "where": "boxa", "by": "lab", "job": "4242", "exit": 0, "exit_t": T + 1}},
                                                    expc={"launch": {"t": T, "where": "clus", "by": "lab", "job": "202"}}))
        self.addCleanup(server.experiment.change, lambda d: [d.pop(k, None) for k in ("expb", "expc")])
        self.assertIn("said", self.stop("boxa", "4242")[1][1])
        self.assertEqual(self.calls[0][0], "boxa")
        self.assertIn("said", self.stop("clus", "202_1")[1][1])   # one task of the launch's job: not the whole job
        d = server.experiment.load()
        self.assertEqual(d["expb"]["launch"]["owner_stop"]["label"], "Box A")
        self.assertFalse(d["expb"].get("ended"))   # only once the process has left the machine
        self.assertNotIn("owner_stop", d["expc"]["launch"])
        self.reply = "#changed\n#end\n"
        self.assertIn("error", self.stop("clus", "202")[1][1])
        self.assertNotIn("owner_stop", server.experiment.load()["expc"]["launch"])
        import labjobs
        h = dict(ok=True, kind="box", pids=["1"])   # the next answer of the box, without the pid: the job has left the machine
        labjobs.mark(h, MACHINES[0])
        self.assertEqual(list(h["ends"]), [f"expb|{T}|4242"])
        with mock.patch.object(server.experiment, "item_wait") as item, mock.patch.object(server.experiment, "queue_scoring") as score:
            for k, states in h["ends"].items():   # as poll_once does
                server.exp_job_ended(k, states)
        rec = server.experiment.load()["expb"]
        self.assertTrue(rec.get("ended"))
        self.assertEqual(rec.get("stopped"), "stopped by the owner from the card of Box A")
        item.assert_not_called(); score.assert_not_called()

    def test_ea_a_check_before_the_answer_or_no_answer_still_ends_the_run_as_stopped(self):
        server.experiment.change(lambda d: d.update(expb={"launch": {"t": T, "where": "boxa", "by": "lab", "job": "4242", "exit": 0, "exit_t": T + 1}},
                                                    expc={"launch": {"t": T, "where": "clus", "by": "lab", "job": "202", "exit": 0, "exit_t": T + 1}}))
        self.addCleanup(server.experiment.change, lambda d: [d.pop(k, None) for k in ("expb", "expc")])

        def ssh(alias, cmd, timeout=20):   # the Herald's check sees the process gone before the kill's answer is back
            self.calls.append((alias, cmd))
            server.exp_job_ended(f"expb|{T}|4242", {})
            return "#rc 0\n#end\n"

        def lost(alias, cmd, timeout=20):   # the scancel went out, its answer never came back
            self.calls.append((alias, cmd))
            raise TimeoutError("timed out")
        with mock.patch.object(server.experiment, "item_wait") as item, mock.patch.object(server.experiment, "queue_scoring") as score:
            with mock.patch.object(server, "ssh", ssh):
                self.assertIn("said", self.stop("boxa", "4242")[1][1])
            with mock.patch.object(server, "ssh", lost):
                self.assertIn("error", self.stop("clus", "202")[1][1])
            server.exp_job_ended(f"expc|{T}|202", {"202": "cancelled"})
        d = server.experiment.load()
        for x, label in (("expb", "Box A"), ("expc", "Cluster")):
            self.assertTrue(d[x].get("ended"), x)
            self.assertEqual(d[x].get("stopped"), "stopped by the owner from the card of " + label)
        item.assert_not_called(); score.assert_not_called()

    def test_eb_the_stop_goes_to_the_address_that_listed_the_job(self):
        server.STATUS["hosts"]["boxa"]["via"] = "boxa-far"   # the box answered on its second address
        self.assertIn("said", self.stop("boxa", "4242")[1][1])
        self.assertEqual(self.calls[0][0], "boxa-far")
        d = self.post("clus", {"id": "125"})[1]
        with mock.patch.object(server, "machines_cfg", lambda: [MACHINES[0], dict(MACHINES[1], ssh=["clus-new"])]):   # lab.json changed after the ask
            self.assertIn("error", self.post("clus", {"id": "125", "token": d["token"]})[1])
            self.assertIn("error", self.post("clus", {"id": "125"})[1])
        d = self.post("clus", {"id": "125"})[1]
        with mock.patch.object(server, "machines_cfg", lambda: [MACHINES[0], dict(MACHINES[1], ssh=["clus", "clus-b"])]):
            server.STATUS["hosts"]["clus"]["via"] = "clus-b"   # a later check answered on another address
            self.assertIn("error", self.post("clus", {"id": "125", "token": d["token"]})[1])
        server.STATUS["hosts"]["clus"] = dict(probes()["clus"], kind="box")   # an answer of another kind of machine than lab.json says
        self.assertIn("error", self.post("clus", {"id": "125"})[1])
        self.assertEqual(len(self.calls), 1)

    def test_ec_the_mark_follows_the_launch_record_now(self):
        server.experiment.change(lambda d: d.update(expb={"launch": {"t": T, "where": "boxa", "by": "lab", "job": "4242"}},
                                                    expc={"launch": {"t": T, "where": "clus", "by": "lab", "job": "125", "owner_stop": {"t": 1, "label": "Cluster"}}}))
        self.addCleanup(server.experiment.change, lambda d: [d.pop(k, None) for k in ("expb", "expc")])
        server.STATUS["hosts"]["boxa"]["lab"] = {}   # the check ran before the launch recorded its process
        self.assertIn("said", self.stop("boxa", "4242")[1][1])
        self.assertEqual(server.experiment.load()["expb"]["launch"]["owner_stop"]["label"], "Box A")
        self.assertIn("said", self.stop("clus", "125")[1][1])
        self.assertEqual(server.experiment.load()["expc"]["launch"]["owner_stop"], {"t": 1, "label": "Cluster", "n": 2})   # the first press's mark stays, counted twice

        def relaunch(alias, cmd, timeout=20):   # a new launch with a Stop of its own (here even an equal one) while this one waits for the machine
            self.calls.append((alias, cmd))
            server.experiment.change(lambda d: d.update(expb={"launch": {"t": T + 5, "where": "boxa", "by": "lab", "job": "4242", "owner_stop": d["expb"]["launch"]["owner_stop"]}}))
            return "#changed\n#end\n"
        server.experiment.change(lambda d: d["expb"]["launch"].pop("owner_stop"))
        with mock.patch.object(server, "ssh", relaunch):
            self.assertIn("error", self.stop("boxa", "4242")[1][1])
        self.assertIn("owner_stop", server.experiment.load()["expb"]["launch"])
        server.experiment.change(lambda d: d.update(expb={"launch": {"t": T, "where": "boxa", "by": "lab", "job": "4242"}}))

        def remark(alias, cmd, timeout=20):   # the same launch got another mark meanwhile: not this press's to take off
            self.calls.append((alias, cmd))
            server.experiment.change(lambda d: d["expb"]["launch"].update(owner_stop={"t": 3, "label": "Box A"}))
            return "#changed\n#end\n"
        with mock.patch.object(server, "ssh", remark):
            self.assertIn("error", self.stop("boxa", "4242")[1][1])
        self.assertEqual(server.experiment.load()["expb"]["launch"]["owner_stop"], {"t": 3, "label": "Box A"})

    def test_ed_the_question_is_one_line_of_plain_text(self):
        server.STATUS["hosts"]["clus"]["jobs"].append(dict(JOB, id="126", name="x\nOK?\r\x1b[2J\u202eevil\u2028y"))
        server.STATUS["hosts"]["boxa"]["mine"][0]["cmd"] = "a.py\n\nStop job 1 on Cluster?\x07"
        for name, i in (("clus", "126"), ("boxa", "4242")):
            ask = self.post(name, {"id": i})[1]["ask"]
            self.assertFalse(re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202e]", ask), ask)
        self.assertEqual(self.post("clus", {"id": "126"})[1]["ask"], "Stop job 126 (x OK? [2J evil y) on Cluster? Slurm cancels it.")

    def test_ee_a_refused_stop_leaves_a_run_that_ended_by_itself_as_it_ended(self):
        server.experiment.change(lambda d: d.update(expb={"launch": {"t": T, "where": "boxa", "by": "lab", "job": "4242", "exit": 0, "exit_t": T + 1}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop("expb", None))

        def gone(alias, cmd, timeout=20):   # the process ended by itself while the kill was on its way: the machine says it is not the one listed
            self.calls.append((alias, cmd))
            server.exp_job_ended(f"expb|{T}|4242", {})
            return "#changed\n#end\n"
        with mock.patch.object(server, "ssh", gone), mock.patch.object(server.experiment, "item_wait") as item, mock.patch.object(server.experiment, "queue_scoring") as score:
            self.assertIn("error", self.stop("boxa", "4242")[1][1])
        rec = server.experiment.load()["expb"]
        self.assertTrue(rec.get("ended")); self.assertIsNone(rec.get("stopped")); self.assertNotIn("owner_stop", rec["launch"])
        self.assertEqual([c.args for c in score.call_args_list], [("expb", 0, T)]); item.assert_not_called()

    def test_ef_a_second_press_keeps_the_stop_the_first_could_not_make(self):
        server.experiment.change(lambda d: d.update(expb={"launch": {"t": T, "where": "boxa", "by": "lab", "job": "4242", "exit": 0, "exit_t": T + 1}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop("expb", None))

        def second(alias, cmd, timeout=20):   # the other tab's signal lands
            self.calls.append((alias, cmd))
            return "#rc 0\n#end\n"

        def first(alias, cmd, timeout=20):   # another tab's press gets there first; then the process has gone, and this one finds it changed
            self.calls.append((alias, cmd))
            with mock.patch.object(server, "ssh", second):
                self.assertIn("said", self.stop("boxa", "4242")[1][1])
            server.exp_job_ended(f"expb|{T}|4242", {})
            return "#changed\n#end\n"
        with mock.patch.object(server, "ssh", first), mock.patch.object(server.experiment, "item_wait") as item, mock.patch.object(server.experiment, "queue_scoring") as score:
            self.assertIn("error", self.stop("boxa", "4242")[1][1])
        rec = server.experiment.load()["expb"]
        self.assertEqual(rec.get("stopped"), "stopped by the owner from the card of Box A"); self.assertIn("owner_stop", rec["launch"])
        item.assert_not_called(); score.assert_not_called()

    def test_eg_a_stop_on_one_of_several_jobs(self):
        server.experiment.change(lambda d: d.update(expc={"launch": {"t": T, "where": "clus", "by": "lab", "job": "125", "jobs": ["125", "202"], "exit": 0, "exit_t": T + 1}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop("expc", None))
        self.reply = "#changed\n#end\n"   # nothing was stopped: the mark comes off
        with mock.patch.object(server, "ssh", side_effect=lambda *a, **k: (marks.append(server.experiment.load()["expc"]["launch"].get("owner_stop")), self.reply)[1]):
            marks = []
            self.assertIn("error", self.stop("clus", "202")[1][1])
            self.assertTrue(marks[0]); self.assertNotIn("owner_stop", server.experiment.load()["expc"]["launch"])
            self.reply = "#rc 0\n#end\n"
            self.assertIn("said", self.stop("clus", "202")[1][1])
        with mock.patch.object(server.experiment, "item_wait") as item, mock.patch.object(server.experiment, "queue_scoring") as score:
            server.exp_job_ended(f"expc|{T}|202", {"cancelled": 1})
            self.assertFalse(server.experiment.load()["expc"].get("ended"))   # the other one still runs
            server.exp_job_ended(f"expc|{T}|125", {"completed": 1})
        self.assertEqual(server.experiment.load()["expc"].get("stopped"), "stopped by the owner from the card of Cluster")
        item.assert_not_called(); score.assert_not_called()

    def test_f_a_command_that_waits_ends_as_stopped(self):
        server.experiment.change(lambda d: d.update(expd={"launch": {"t": 100, "where": "boxa", "by": "lab", "until_exit": True, "owner_stop": {"t": 200, "label": "Box A"}}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop("expd", None))
        with mock.patch.object(server, "news_add"), mock.patch.object(server.experiment, "item_wait") as item, mock.patch.object(server.experiment, "queue_scoring") as score:
            server.exp_exited("expd", 143, 100)
        rec = server.experiment.load()["expd"]
        self.assertTrue(rec.get("ended"))
        self.assertEqual(rec.get("stopped"), "stopped by the owner from the card of Box A")
        item.assert_not_called(); score.assert_not_called()

    def test_g_the_command_holds_only_checked_values(self):
        import machine_stop
        self.assertEqual(machine_stop.command("box", "4242", SUM),
                         'p=4242; if [ "$(ps -o uid= -p $p | tr -d \' \')" = "$(id -u)" ] && [ "$(ps -ww -o args= -p $p | sha256sum | cut -c1-64)" = "' + SUM + '" ]; '
                         'then kill -TERM $p 2>&1; echo "#rc $?"; else echo "#changed"; fi; echo "#end"')
        for bad in (("box", "4242;x", SUM), ("box", "4242", SUM + "\n"), ("box", "4242", SUM.upper()), ("box", "4242", None), ("slurm", "1 2", None), ("slurm", "\uff11", None),
                    ("box", "4242\n", SUM), ("slurm", 123, None), ("other", "1", SUM)):
            with self.assertRaises(Exception):
                machine_stop.command(*bad)

    def test_i_a_browser_asks_once_and_shows_the_answer_as_text(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        base = f"http://127.0.0.1:{self.port}/"
        page = urllib.request.urlopen(base).read().decode()
        cfg = [dict(name=m["name"] + "@far" * (m["kind"] == "slurm"), label=m["label"], kind=m["kind"], gpu_cap=0) for m in MACHINES]   # an @ in a name, as project.NAME allows
        clus = dict(probes()["clus"], dot="mine", say="2 of my jobs running", checked=time.time(), pools={}, skipped=0, gpus_in_use=1)
        page = page.replace("<head>", f'<head><base href="{base}">' + FAKE % (json.dumps(cfg), json.dumps({"clus@far": clus})), 1).replace("</body>", DRIVE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-mstop-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(page)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        got = json.loads(htmllib.unescape(m.group(1)))
        self.assertEqual(got["ids"], ["123_4", "124_[0-3]", "125", "202_1", "202"])
        self.assertEqual(got["asked"], ["Stop job 123_4 (<img src=x>) on Cluster? Slurm cancels it."])
        got["posts"] = [p for p in got["posts"] if p[0] != "/api/refresh"]   # the page asking for fresh machine data, not the Stop click
        self.assertEqual([b for _, b in got["posts"]], [{"id": "123_4"}, {"id": "123_4", "token": "t1"}])
        self.assertEqual({u for u, _ in got["posts"]}, {"/api/machine/clus@far/stop"})
        with mock.patch.object(server, "machines_cfg", lambda: MACHINES + [dict(MACHINES[1], name="clus@far")]):   # the server's route takes the address the page made
            server.STATUS["hosts"]["clus@far"] = probes()["clus"]
            code, d = self.post("clus@far", {"id": "123_4"})
        self.assertEqual((code, d.get("ask")), (200, "Stop job 123_4 (train-a) on Cluster? Slurm cancels it."))
        self.assertIn("Stopped <img src=x> on Cluster.", got["text"])
        self.assertEqual(got["imgs"], 0)

    @unittest.skipUnless(sys.platform.startswith("linux"), "GNU ps and sha256sum")
    def test_h_the_box_command_on_this_machine(self):
        import machine_stop
        for right in (True, False):
            p = subprocess.Popen(["sleep", "300"])
            self.addCleanup(p.kill)
            args = subprocess.run(["ps", "-ww", "-o", "args=", "-p", str(p.pid)], capture_output=True, text=True).stdout
            s = hashlib.sha256(args.encode()).hexdigest() if right else "0" * 64
            out = subprocess.run(["bash", "-c", machine_stop.command("box", str(p.pid), s)], capture_output=True, text=True).stdout
            if right:
                self.assertIn("#rc 0", out)
                self.assertIsNotNone(p.wait(timeout=10))
            else:
                self.assertIn("#changed", out)
                time.sleep(0.3)
                self.assertIsNone(p.poll())


def secrets_session():
    import secrets
    s = secrets.token_urlsafe(24)
    with owner.LOCK:
        owner.SESSIONS.append(s)
    return s


if __name__ == "__main__":
    unittest.main()
