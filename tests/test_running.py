"""Tests of the one list of what runs at this moment (app/runlist.py, "running" in /api/status).

    python3 -m unittest discover -s tests        (from the top of the app; no server, no model is called)
"""
import atexit
import json
import os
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
TMP = tempfile.mkdtemp(prefix="lab-test-running-")
atexit.register(shutil.rmtree, TMP, True)
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import server  # noqa: E402
import work  # noqa: E402
import runlist  # noqa: E402


class Running(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        kept = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in (rules.FILE, work.PATH, server.experiment.FILE, server.ARCH_FILE)}

        def put_back():   # the Lab is shared with other modules
            for p, text in kept.items():
                if text is not None:
                    cast.write_atomic(p, text)
                elif os.path.exists(p):
                    os.remove(p)
        self.addCleanup(put_back)
        for p in kept:
            if os.path.exists(p):
                os.remove(p)
        arch, adv, live = dict(server.ARCH_RUN), dict(server.ADV_RUNS), dict(server.JOB_LIVE)
        self.addCleanup(lambda: (server.ARCH_RUN.clear(), server.ARCH_RUN.update(arch), server.ADV_RUNS.clear(), server.ADV_RUNS.update(adv), server.JOB_LIVE.clear(), server.JOB_LIVE.update(live)))
        server.ADV_RUNS.clear(); server.JOB_LIVE.clear()
        server.ARCH_RUN.update(busy=False)

    def test_one_row_per_run_with_the_work_entry_folded_in(self):
        now = time.time()
        cast.write_atomic(rules.FILE, json.dumps([
            dict(id="r1", who="maintainability", because="a rule", page="experiments/e1", request="Review it.", status="running", queued=now - 60, started=now - 50),
            dict(id="j1", kind="job", who="worker", name="Fix the loader", because="sent with send.py", request="Fix it.", status="waiting", queued=now - 5, sent_by="archmage", task="code")]))
        cast.write_atomic(work.PATH, json.dumps([dict(name="Protocol check", who="maintainability", note="reading", status="running", started=now - 40, ended=None, rule_run="r1", run="w1")]))
        t = server.adv_new("writer", "A thread title")
        self.addCleanup(server.adv_change, "writer", lambda d: d.update(threads=[x for x in d["threads"] if x["id"] != t["id"]]))
        server.ADV_RUNS[t["id"]] = dict(busy=True, who="writer", activity="Read: a.md", since=now - 3, turn="ta")
        server.ARCH_RUN.update(busy=True, activity="thinking", since=now - 10, turn="t1")
        rows = runlist.running()
        self.assertEqual(sorted(r["kind"] for r in rows), ["advisor", "chat", "job", "rule"])
        keys = {"kind", "id", "who", "name", "model", "since", "state", "step", "sent_by", "because", "page"}
        for r in rows:
            self.assertTrue(keys <= set(r), r)
        by = {r["kind"]: r for r in rows}
        self.assertEqual((by["rule"]["id"], by["rule"]["who"], by["rule"]["name"], by["rule"]["step"], by["rule"]["state"], by["rule"]["model"], by["rule"]["sent_by"], by["rule"]["page"]),
                         ("r1", "maintainability", "Protocol check", "reading", "running", "sonnet", "rule", "experiments/e1"))
        self.assertEqual((by["job"]["id"], by["job"]["name"], by["job"]["state"], by["job"]["sent_by"]), ("j1", "Fix the loader", "waiting", "archmage"))
        self.assertEqual((by["advisor"]["id"], by["advisor"]["who"], by["advisor"]["name"]), ("ta", "writer", "A thread title"))
        self.assertEqual((by["chat"]["id"], by["chat"]["who"], by["chat"]["since"]), ("t1", "main", now - 10))
        json.dumps(rows)   # plain data

    def test_entries_of_a_turn(self):
        now = time.time()
        cast.write_atomic(rules.FILE, json.dumps([dict(id="j2", kind="job", who="worker", name="Plot it", status="running", queued=now - 9, started=now - 8, sent_by="archmage", turn="t1")]))
        server.JOB_LIVE["j2"] = dict(step="Bash: make plot")
        cast.write_atomic(work.PATH, json.dumps([
            dict(name="Archmage", who="main", status="running", started=now - 10, ended=None),
            dict(name="Search papers", who="searcher", note="three found", status="running", started=now - 6, ended=None, turn="t1", sent_by="archmage", run="w2"),
            dict(name="Plotting", who="worker", status="running", started=now - 7, ended=None, turn="t1", job="j2", run="w3")]))
        server.ARCH_RUN.update(busy=True, activity="", since=now - 10, turn="t1")
        rows = runlist.running()
        self.assertEqual(sorted((r["kind"], r["who"]) for r in rows), [("chat", "main"), ("job", "worker"), ("work", "searcher")])
        by = {r["kind"]: r for r in rows}
        self.assertEqual((by["work"]["name"], by["work"]["sent_by"]), ("Search papers", "archmage"))
        self.assertEqual((by["job"]["name"], by["job"]["step"]), ("Plotting", "Bash: make plot"))

    def test_an_empty_lab_gives_an_empty_list(self):
        self.assertEqual(runlist.running(), [])

    def test_entries_that_are_not_records_are_skipped(self):
        cast.write_atomic(rules.FILE, json.dumps(["not an entry", 3]))
        server.ARCH_RUN.update(busy=True, activity="", since=time.time(), turn="t1")
        self.assertEqual([r["kind"] for r in runlist.running()], ["chat"])

    def test_the_status_answer_survives_entries_that_are_not_records(self):
        now = time.time()
        cast.write_atomic(rules.FILE, json.dumps(["not an entry", 3, dict(id="r1", who="maintainability", because="a rule", status="waiting", queued=now)]))
        cast.write_atomic(work.PATH, json.dumps([None, dict(name="Search papers", who="searcher", status="running", started=now, ended=None, run="w1")]))
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        r = urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/api/status")
        self.assertEqual(r.status, 200)
        d = json.loads(r.read())
        self.assertEqual([i["id"] for i in d["rules"]], ["r1"])
        self.assertEqual([w["name"] for w in d["agents"]], ["Search papers"])
        self.assertEqual(sorted((i["kind"], i["id"]) for i in d["running"]), [("rule", "r1"), ("work", "w1")])

    def test_messages_that_wait_for_the_turn(self):
        server.ARCH_RUN.update(busy=True, activity="", since=time.time(), turn="t1")
        server.arch_message("And also the <b>plot</b>.")
        rows = runlist.running()
        self.assertEqual([(r["kind"], r["state"]) for r in rows], [("chat", "running"), ("chat", "waiting")])
        self.assertEqual(rows[1]["name"], "And also the <b>plot</b>.")   # plain data: the page escapes it

    def test_experiments_that_wait_for_approval_or_the_judge(self):
        now = time.time()
        X = {"e1": dict(name="e1", page="experiments/e1/index.md", state="approval", sline="waiting for your approval"),
             "e2": dict(name="e2", page="experiments/e2/index.md", state="ready", sline=None),
             "e3": dict(name="e3", page="experiments/e3/index.md", state="scored", sline="scored")}
        recs = {n: dict(ready=dict(t=now - 9)) for n in X}
        cast.write_atomic(work.PATH, json.dumps([dict(name="Approval: e1", who="referee", note="e1 is ready for your approval", status="waiting", started=now - 8, ended=None, run="w1")]))
        with mock.patch.object(server, "exp_index", return_value=X), mock.patch.object(server.experiment, "load", return_value=recs):
            rows = runlist.running()
        self.assertEqual(sorted((r["kind"], r["id"], r["state"]) for r in rows), [("experiment", "e1", "waiting"), ("experiment", "e2", "waiting")])
        by = {r["id"]: r for r in rows}
        self.assertEqual((by["e1"]["name"], by["e1"]["step"], by["e1"]["since"], by["e1"]["page"]), ("Approval: e1", "waiting for your approval", now - 9, "/experiments/e1/index.md"))
        self.assertEqual(by["e2"]["step"], server.STATE_WORDS["ready"])


if __name__ == "__main__":
    unittest.main()
