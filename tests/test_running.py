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
        server.ARCH_RUN.update(busy=False, trace=[])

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
        self.assertIsNone(by["advisor"]["model"])
        server.ADV_RUNS[t["id"]]["model"] = "gpt-x"
        self.assertEqual(next(r for r in runlist.running() if r["id"] == "ta")["model"], "gpt-x")
        self.assertEqual((by["chat"]["id"], by["chat"]["who"], by["chat"]["since"]), ("t1", "main", now - 10))
        json.dumps(rows)   # plain data

    def test_stops_name_only_the_displayed_turn_and_live_jobs(self):
        import runview
        now = time.time()
        t = server.adv_new("writer", "Stop test")
        tid = t["id"]
        self.addCleanup(server.adv_change, "writer", lambda d: d.update(threads=[x for x in d["threads"] if x["id"] != tid]))
        server.ADV_RUNS[tid] = dict(busy=True, who="writer", since=now, log="advturn", turn="advturn")
        server.ARCH_RUN.update(busy=True, since=now, log="mainturn", turn="mainturn", stopped=False)
        cast.write_atomic(rules.FILE, json.dumps([dict(kind=kind, id=rid, who="worker", status="waiting", queued=now)
                                                 for kind, rid in (("job", "j1234567"), ("rule", "r1234567"), ("job", "bogus"))]))
        actions = {r["id"]: r["stop"] for r in runlist.running()}
        self.assertEqual(actions["advturn"], dict(route="/api/advisor/writer/stop", body=dict(turn="advturn", thread=tid)))
        self.assertEqual(actions["mainturn"], dict(route="/api/archmage/stop", body=dict(turn="mainturn")))
        self.assertEqual(actions["j1234567"], dict(route="/api/jobs/j1234567/stop", body={}))
        self.assertIsNone(actions["r1234567"])
        self.assertIsNone(actions["bogus"])
        for rid in ("advturn", "mainturn", "j1234567"):
            self.assertIn(server.E(json.dumps(actions[rid])), runview.parts(rid)["head"])
        self.assertNotIn("data-run-stop", runview.parts("r1234567")["head"])
        for body in ({}, dict(turn="old")):
            self.assertIn("Refresh", server.stop_turn(server.ARCH_RUN, body)["error"])
            self.assertIn("Refresh", server.adv_post("writer", "stop", dict(body, thread=tid))["error"])
        self.assertFalse(server.ARCH_RUN["stopped"])
        self.assertFalse(server.ADV_RUNS[tid].get("stopped"))
        self.assertTrue(server.stop_turn(server.ARCH_RUN, actions["mainturn"]["body"])["ok"])
        self.assertTrue(server.adv_post("writer", "stop", actions["advturn"]["body"])["ok"])
        for r in runlist.running():
            if r["kind"] in ("chat", "advisor"):
                self.assertEqual(r["state"], "stopping")
                self.assertIsNone(r["stop"])
                self.assertNotIn("data-run-stop", runview.parts(r["id"])["head"])

    def test_reviewer_stop_is_shown_on_the_list_and_run_page(self):
        import runview
        item = rules.put("viewer", "a test", None, "Check the figure")
        rid = item["id"]
        expected = dict(route=f"/api/rules/{rid}/stop", body={})
        self.assertEqual(runlist.running()[0]["stop"], expected)
        self.assertIn(server.E(json.dumps(expected)), runview.parts(rid)["head"])
        rules.change(lambda items: items[0].update(status="running", stop="the owner"))
        row = runlist.running()[0]
        self.assertEqual((row["state"], row["stop"]), ("stopping", None))
        self.assertNotIn("data-run-stop", runview.parts(rid)["head"])

    def test_new_turn_does_not_inherit_the_last_stop_target(self):
        server.ARCH_RUN.update(busy=False, turn=None, log="old")
        with mock.patch.object(threading.Thread, "start"):
            self.assertIsNone(server.arch_start("hello"))
        self.assertIsNone(runlist.running()[0]["stop"])
        self.assertIn("error", server.stop_turn(server.ARCH_RUN, dict(turn="old")))
        self.assertFalse(server.ARCH_RUN["stopped"])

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

    def test_a_running_helper_is_a_child_of_its_turn(self):
        now = time.time()
        trace = [dict(k="read", n=1, what=["a.md"], t=now - 9),
                 dict(k="sent", who="worker", sub="hand", desc="Fix the loader", task="code", status="running", doing="Reading b.py", t=now - 8, run="w1"),
                 dict(k="sent", who="worker", sub="hand", desc="Plot it", status="done", seconds=2, t=now - 7, run="w0")]
        cast.write_atomic(work.PATH, json.dumps([dict(name="Loader", who="worker", note="needs a word", status="waiting", started=now - 6, ended=None, turn="t1", run="w1")]))
        server.ARCH_RUN.update(busy=True, activity="", since=now - 10, turn="t1", trace=trace)
        server.ADV_RUNS["x"] = dict(busy=True, who="librarian", since=now - 3, turn="ta", trace=[dict(k="sent", who="searcher", sub="searcher", desc="Find it", status="running", t=now - 2)])
        rows = runlist.running()
        self.assertEqual([r["kind"] for r in rows], ["chat", "advisor"])   # the helper's own entry is folded into the child
        self.assertEqual(rows[0]["children"], [dict(who="worker", sub="hand", task="code", name="Fix the loader", step="needs a word", since=now - 8, state="waiting", run="w1")])
        self.assertEqual([(c["who"], c["name"], c["state"]) for c in rows[1]["children"]], [("searcher", "Find it", "running")])

    def test_a_job_keeps_its_row_when_the_trace_gives_its_run_to_a_helper(self):
        now = time.time()
        cast.write_atomic(rules.FILE, json.dumps([dict(id="j4", kind="job", who="worker", name="Plot it", status="running", queued=now - 9, started=now - 8)]))
        cast.write_atomic(work.PATH, json.dumps([dict(name="Plotting", who="worker", note="my note", status="running", started=now - 6, ended=None, job="j4", run="w1")]))
        server.ARCH_RUN.update(busy=True, activity="", since=now - 10, turn="t1", trace=[dict(k="sent", who="worker", desc="Fix it", status="running", t=now - 8, run="w1")])
        chat, job = runlist.running()
        self.assertEqual((chat["children"][0]["step"], job["name"], job["step"]), (None, "Plotting", "my note"))

    def test_what_a_job_runs_in_the_background_is_a_child(self):
        now = time.time()
        cast.write_atomic(rules.FILE, json.dumps([dict(id="j3", kind="job", who="worker", name="Plot it", status="running", queued=now - 9, started=now - 8)]))
        server.JOB_LIVE["j3"] = dict(step="thinking", bg={"b1": "make plot"})
        self.assertEqual([[c["name"] for c in r["children"]] for r in runlist.running()], [["make plot"]])

    def test_a_rule_run_has_a_current_step_until_it_closes(self):
        go, stub = os.path.join(TMP, "go"), os.path.join(TMP, "steps.py")
        evs = [dict(type="system", subtype="task_started", task_id="b1", description="count the lines"),
               dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Read", input=dict(file_path="src/model.py"))]))]
        with open(stub, "w", encoding="utf-8") as f:
            f.write(f"import os, time\nprint({chr(10).join(map(json.dumps, evs))!r}, flush=True)\nend = time.time() + 30\nwhile not os.path.exists({go!r}) and time.time() < end: time.sleep(.05)\n")
        it = dict(id="r7", who="maintainability", because="a rule", request="Review it.", status="running", queued=time.time(), started=time.time())
        cast.write_atomic(rules.FILE, json.dumps([it]))
        with mock.patch.dict(os.environ, LAB_RULE_STUB=f"{sys.executable} {stub}"), mock.patch.object(server, "rule_close"):
            self.addCleanup(lambda: [os.remove(os.path.join(server.RULE_DIR, f)) for f in os.listdir(server.RULE_DIR) if f.startswith("r7.")])
            t = threading.Thread(target=server.rule_follow, args=(it,)); t.start()
            try:
                end = time.time() + 15
                while not (r := runlist.running()[0])["step"] and time.time() < end:
                    time.sleep(.05)
            finally:
                open(go, "w").close(); t.join(30)
        self.assertEqual((r["step"], [c["name"] for c in r["children"]]), ("reading model.py", ["count the lines"]))
        self.assertNotIn("r7", server.JOB_LIVE)

    def test_a_rule_run_is_followed_past_events_of_another_form(self):
        go, stub = os.path.join(TMP, "go-odd"), os.path.join(TMP, "odd.py")
        deep = '{"type": "assistant", "message": ' + "[" * 100000 + "]" * 100000 + "}"
        evs = [json.dumps(e) for e in (dict(type="assistant", message="unexpected"), dict(type="user", message=["x"]), dict(type="assistant", message=dict(content="x")), dict(type="user", message=dict(content=7)),
                                       dict(type="assistant", message=dict(content=[dict(type="text", text=5), dict(type="tool_use", name=["x"], input="x")])), dict(type="system", subtype="task_notification", task_id=[]),
                                       dict(type="result", result=["x"], modelUsage="x"), dict(type="result", usage=[1]), dict(type="result", usage=dict(output_tokens="x"), total_cost_usd="x"))]
        evs += [deep, json.dumps(dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Read", input=dict(file_path="src/model.py"))])))]
        with open(stub, "w", encoding="utf-8") as f:
            f.write(f"import os, time\nprint({chr(10).join(evs)!r}, flush=True)\nend = time.time() + 30\nwhile not os.path.exists({go!r}) and time.time() < end: time.sleep(.05)\n")
        it = dict(id="r8", who="maintainability", because="a rule", request="Review it.", status="running", queued=time.time(), started=time.time(), no_retry=True)
        cast.write_atomic(rules.FILE, json.dumps([it]))
        logs = cast.log_path("maintainability")
        old = open(logs, encoding="utf-8").read() if os.path.exists(logs) else None
        self.addCleanup(lambda: cast.write_atomic(logs, old) if old is not None else os.path.exists(logs) and os.remove(logs))
        with mock.patch.dict(os.environ, LAB_RULE_STUB=f"{sys.executable} {stub}"):
            self.addCleanup(lambda: [os.remove(os.path.join(server.RULE_DIR, f)) for f in os.listdir(server.RULE_DIR) if f.startswith("r8.")])
            t = threading.Thread(target=server.rule_follow, args=(it,)); t.start()
            try:
                end = time.time() + 15
                while t.is_alive() and not (server.JOB_LIVE.get("r8") or {}).get("step") and time.time() < end:
                    time.sleep(.05)
                step, status = (server.JOB_LIVE.get("r8") or {}).get("step"), rules.load()[0]["status"]
            finally:
                open(go, "w").close(); t.join(30)
        self.assertEqual((step, status), ("reading model.py", "running"))
        self.assertEqual(rules.load()[0]["status"], "failed")   # it closed, although the same events are read again for its record
        self.assertNotIn("Error(", str(rules.load()[0]["note"]))

    def test_an_empty_lab_gives_an_empty_list(self):
        self.assertEqual(runlist.running(), [])

    def test_entries_that_are_not_records_are_skipped(self):
        cast.write_atomic(rules.FILE, json.dumps(["not an entry", 3]))
        server.ARCH_RUN.update(busy=True, activity="", since=time.time(), turn="t1")
        self.assertEqual([r["kind"] for r in runlist.running()], ["chat"])

    def test_malformed_queue_ids_do_not_hide_later_runs(self):
        cast.write_atomic(rules.FILE, json.dumps([
            dict(id=["j1"], kind="job", who="worker", status="running"),
            dict(id="r1", who={}, status="running"),
            dict(id="j1234567", kind="job", who="worker", status="running"),
            dict(id="r2", who="maintainability", status="running")]))
        self.assertEqual([(r["kind"], r["id"]) for r in runlist.running()], [("job", "j1234567"), ("rule", "r2")])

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

    def test_experiment_output_only_for_a_lab_launch(self):
        recs = {n: dict(launch=dict(t=time.time(), by=n)) for n in ("lab", "hand")}
        with mock.patch.object(server.experiment, "load", return_value=recs):
            self.assertEqual({r["id"]: r["log"] for r in runlist.running() if r["kind"] == "experiment"}, {"lab": True, "hand": False})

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
