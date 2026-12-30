"""Tests of who writes the log of the runs (state/log): the running Lab alone. A tool an agent runs (work.py,
library.py found, ownernote.py level) asks it, and a ruling is taken only from a run the Lab knows is going.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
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
import urllib.error
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-runlog-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402
import work  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

SERVER_JSON = os.path.join(project.STATE, "server.json")
PAGE = "experiments/run-log-test/index.md"
NOTE = ["--verdict", "Let it run.", "--effect", "The bars can be read.", "--todo", "Nothing.", "--level", "fine"]
RULE = ["done", "Protocol check", "--who", "referee", "--page", PAGE, "--ruling", "may launch", "--reason", "checked"]


class OfflineWork(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=project.STATE)
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch.object(work, "PATH", os.path.join(tmp.name, "work.json")),
                      mock.patch.object(cast, "LOG_DIR", tmp.name)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_only_the_list_survives_an_outage(self):
        import ask
        with mock.patch("runlog.send", side_effect=ask.Offline("offline")) as send, \
                mock.patch.object(work, "time", wraps=time) as clock:
            clock.monotonic.side_effect = [0, 1, 21, 0, 21]
            clock.sleep.return_value = None
            work.main(["start", "A job", "--who", "worker"])
            self.assertEqual(send.call_count, 2)
            clock.sleep.assert_called_once_with(2)
            with self.assertRaisesRegex(SystemExit, "did not receive the ruling"):
                work.main(RULE)
        self.assertEqual([x["status"] for x in work.load()], ["running", "done"])
        self.assertNotIn("ruling", work.load()[1])
        self.assertFalse(cast.log_read("referee"))

    def test_refusal_does_not_save_or_retry(self):
        with mock.patch("runlog.send", side_effect=SystemExit("refused")) as send, self.assertRaises(SystemExit):
            work.main(["start", "A job", "--who", "worker"])
        self.assertEqual(send.call_count, 1)
        self.assertEqual(work.load(), [])

    def test_another_run_closes_only_workers(self):
        import logbook
        for who in ("worker", "referee"):
            row = dict(run=cast.new_run(), name="Work", who=who, started=time.time(), status="running")
            cast.log_put(dict(row, via="turn:old"))
            me = dict(kind="turn", id="new", who=who, t=time.time())
            with mock.patch.object(logbook, "caller", return_value=me):
                result = logbook.post(dict(state=project.STATE, row=dict(row, status="done")), "key")
            self.assertEqual(bool(result.get("ok")), who == "worker")
            self.assertEqual(bool(cast.log_read(who)[0].get("ended")), who == "worker")

    def test_worker_closure_keeps_the_opening_run_and_its_attribution(self):
        import logbook
        closer = dict(kind="job", id="jbbbbbbb", who="worker", sent_by="archmage", turn="other", because="finishing", t=time.time())
        for origin in (dict(via="turn:old", turn="old"), dict(via="job:jaaaaaaa", turn="old", job="jaaaaaaa"),
                       dict(via="rule:r-old", rule_run="r-old"), dict(via="unvouched"), {}):
            with self.subTest(origin=origin):
                row = dict(run=cast.new_run(), name="Work", who="worker", started=123, status="running", **origin)
                cast.log_put(dict(row, sent_by="rule", because="start", task="code"))
                finish = dict(run=row["run"], name="Other", who="worker", started=456, status="done", task="search", result="Finished")
                with mock.patch.object(logbook, "caller", return_value=closer):
                    self.assertEqual(logbook.post(dict(state=project.STATE, row=finish), "key"), dict(ok=True))
                saved = cast.log_read("worker")[-1]
                for key in ("via", "turn", "job", "rule_run"):
                    self.assertEqual(saved.get(key), origin.get(key), key)
                self.assertEqual((saved["name"], saved["started"], saved["sent_by"], saved["because"], saved["task"]), ("Work", 123, "rule", "start", "code"))
                self.assertEqual((saved["result"], saved["status"]), ("Finished", "done"))
                self.assertTrue(saved["ended"])


class RunLog(unittest.TestCase):
    def setUp(self):
        files = [SERVER_JSON, work.PATH, *(cast.log_path(c) for c in ("referee", "speed", "worker", "citations", "main"))]
        kept = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in files}   # the Lab is shared with the other tests
        self.addCleanup(lambda: [cast.write_atomic(p, t) if t is not None else os.path.exists(p) and os.remove(p) for p, t in kept.items()])
        for p in files:
            if os.path.exists(p):
                os.remove(p)
        page = os.path.join(project.PAGES, PAGE)
        cast.write_atomic(page, "# A test\n\n## Bars\n\n- B1: below 0.1.\n\n## Setup\n\n- script: run.py\n")
        self.addCleanup(shutil.rmtree, os.path.dirname(page))
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)   # a free port, never the owner's
        self.port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        for p in (mock.patch.dict(server.SERVER, port=self.port), mock.patch.dict(server.ARCH_RUN)):
            p.start(); self.addCleanup(p.stop)
        cast.write_atomic(SERVER_JSON, json.dumps(dict(port=self.port)))

    def give(self, kind="rule", who="referee", rid=None, **kw):
        import logbook
        rid = rid or cast.new_run()
        self.addCleanup(logbook.drop, rid)
        return logbook.give(rid, kind, who, **kw)

    def tool(self, name, *args, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith("LAB_")}
        return subprocess.run([sys.executable, os.path.join(APP, "tools", name), *args], capture_output=True, text=True, cwd=project.ROOT, env=dict(base, LAB_DIR=project.LAB, **env), timeout=60)

    def refused(self, r, words):
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(words, r.stderr)

    def post(self, row=None, key=None, headers=None, **body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/log", data=json.dumps(dict(dict(state=project.STATE), **(dict(row=row) if row else {}), **body)).encode(),
                                     headers={"Content-Type": "application/json", "X-Lab-Caller": key or "", **(headers or {})})
        try:
            r = urllib.request.urlopen(req, timeout=60)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, json.loads(r.read() or b"{}")

    def row(self, **kw):
        return dict(dict(run=cast.new_run(), who="referee", name="Protocol check", status="done", started=time.time(), page=PAGE), **kw)

    def test_a_terminal_review_is_only_a_note_even_if_it_claims_a_rule(self):
        import logbook
        with tempfile.TemporaryDirectory(dir=project.STATE) as tmp, mock.patch.object(cast, "LOG_DIR", tmp):
            for env in ({}, dict(LAB_SENT_BY="rule", LAB_RULE_RUN="r1")):
                result = self.tool("work.py", *RULE, **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("information only", result.stderr)
                self.assertEqual(logbook.outside_text(PAGE, "referee", True), "may launch · checked")
                self.assertNotIn("ruling", work.load()[-1])
                self.assertEqual(cast.log_read("referee"), [])

    def test_an_invalid_key_is_refused(self):
        going = self.give()["LAB_CALLER"].split(".")[0]   # the id of a run is no secret
        for env in (dict(LAB_CALLER="r1.guess"), dict(LAB_CALLER=going), dict(LAB_CALLER=going + ".guess")):   # what a caller says of itself counts for nothing
            self.refused(self.tool("work.py", *RULE, **env), "no run of referee")
        self.assertEqual((cast.log_read("referee"), work.load()), ([], []))

    def test_a_job_links_to_its_own_stream_not_the_one_claimed_by_work(self):
        jid = "j01122ff"
        env = self.give(kind="job", who="worker", rid=jid, sent_by="archmage", turn="parent")
        result = self.tool("work.py", "done", "Read", "--who", "worker", LAB_SENT_BY="archmage", LAB_JOB="jaaaaaaa", **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        rec, = cast.log_read("worker")
        self.assertEqual((rec["job"], rec["turn"]), (jid, "parent"))
        with tempfile.TemporaryDirectory(dir=project.STATE) as d, mock.patch.object(server.joblib, "DIR", d), \
                mock.patch.object(server.joblib, "find", return_value=dict(id=jid, status="done")):
            with open(server.joblib.log_file(jid), "w") as file:
                file.write("{}\n")
            self.assertIn(f'href="/run/{jid}">steps</a>', server.run_html(cast.registry()["worker"], rec))
        self.assertIn("error", self.post(self.row(job=jid), env["LAB_CALLER"])[1])

    def test_a_rule_run_is_recorded(self):
        env = self.give(sent_by="rule", because="before a launch", rule_run="r-known")
        self.assertEqual(self.tool("work.py", "start", "Protocol check", "--who", "referee", "--page", PAGE, **env).returncode, 0)
        self.assertEqual(cast.log_read("referee")[0]["status"], "running")
        r = self.tool("work.py", *RULE, "--to-fix", "a wording", *NOTE, LAB_SENT_BY="archmage", LAB_RULE_RUN="r-claimed", **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        rec, = cast.log_read("referee")
        self.assertEqual([rec[k] for k in ("ruling", "to_fix", "rule_run", "sent_by", "because", "status", "page")], ["may launch", ["a wording"], "r-known", "rule", "before a launch", "done", PAGE])
        self.assertEqual({k: rec[k] for k in ("bars_hash", "setup_hash")}, server.experiment.marks_of(PAGE))
        self.assertEqual(rec["owner_note"]["level"], "fine"); self.assertTrue(rec["ended"]); self.assertTrue(rec["via"].startswith("rule:"))
        self.assertEqual([(w["name"], w["status"], w["run"]) for w in work.load()], [("Protocol check", "done", rec["run"])])

    def test_a_run_rules_only_as_its_own_character_and_while_it_goes(self):
        import logbook
        self.refused(self.tool("work.py", *RULE, **self.give(who="speed")), "no run of referee")
        env = self.give(rid="r-over")
        logbook.drop("r-over")
        self.refused(self.tool("work.py", *RULE, **env), "no run of referee")
        self.assertEqual(cast.log_read("referee"), [])

    def test_a_reviewer_in_a_turn_of_the_archmage(self):
        env = self.give("turn", "main", "t1", sent_by="archmage", turn="t1")
        sent = dict(k="sent", who="referee", status="running")
        for run in (dict(turn=None, trace=[sent]), dict(turn="t2", trace=[sent]), dict(turn="t1", trace=[]), dict(turn="t1", trace=[dict(sent, status="done")]), dict(turn="t1", trace=[dict(sent, who="worker")]),
                    dict(turn="t1", trace=[dict(sent, k="refused")])):
            server.ARCH_RUN.update(run)
            self.refused(self.tool("work.py", *RULE, **env), "no run of referee")
        server.ARCH_RUN.update(turn="t1", trace=[sent])
        self.refused(self.tool("work.py", *RULE, **env), "run of his own")   # the helpers of a turn share its secret
        self.assertEqual(cast.log_read("referee"), [])
        r = self.tool("work.py", *["fine" if x == "may launch" else x for x in RULE], **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        rec, = cast.log_read("referee")
        self.assertEqual([rec[k] for k in ("ruling", "turn", "sent_by", "via")], ["fine", "t1", "archmage", "turn:t1"])

    def test_a_turn_and_a_run_get_their_secret_and_lose_it(self):
        import chat_pick
        import logbook
        home = self.enterContext(tempfile.TemporaryDirectory(dir=project.STATE))
        self.enterContext(mock.patch.object(chat_pick, "path", return_value=os.path.join(home, "chats.json")))
        seen = []

        def follow(cmd, env, run, *a):
            run["turn"] = env["LAB_TURN"]
            seen.append((env, logbook.caller(env["LAB_CALLER"])))
            run["turn"] = None
            return dict(answer="ok", err=None, model="m", tin=1, tout=1, cost=0)
        with mock.patch.object(server, "claude_follow", follow), mock.patch.object(server, "arch_save"), mock.patch.object(server, "arch_state", return_value=dict(session=None, started=False, chat=[])), \
                mock.patch.object(server, "arch_inbox"):
            server.arch_run("Hello.")
        env, me = seen[0]
        self.assertEqual((me["kind"], me["who"], me["id"], env["LAB_PORT"]), ("turn", "main", env["LAB_TURN"], str(self.port)))
        self.assertFalse(os.path.exists(logbook.path(me["id"])))
        self.assertIn("ok", [r["result"] for r in cast.log_read("main")])   # his own turn is recorded by the server itself
        with mock.patch.dict(os.environ, env):   # a Lab started by an agent hands the agent's own secret to nobody
            self.assertFalse({"LAB_CALLER", "LAB_PORT"} & set(server.child_env()))

    def test_the_secret_goes_to_the_lab_that_gave_it(self):
        env = self.give()
        cast.write_atomic(SERVER_JSON, json.dumps(dict(port=1)))   # an agent can write this file
        self.assertEqual(self.tool("work.py", *RULE, **env).returncode, 0)

    def test_work_without_a_ruling_is_recorded_as_before(self):
        for a in (["start", "A job", "--who", "worker", "--task", "code", "--note", "reading"], ["done", "A job", "--who", "worker", "--note", "three files"]):
            r = self.tool("work.py", *a)
            self.assertEqual(r.returncode, 0, r.stderr)
        rec, = cast.log_read("worker")
        self.assertEqual([rec[k] for k in ("asked", "result", "status", "task", "via")], ["reading", "three files", "done", "code", "unvouched"])
        self.assertEqual(self.tool("work.py", "start", "No character").returncode, 0)   # shown in the list, no row

    def test_no_page_may_ask(self):
        key = self.give()["LAB_CALLER"]
        for h in ({"Origin": f"http://127.0.0.1:{self.port}"}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}, {"Content-Type": "text/plain"}):
            self.assertEqual(self.post(self.row(), key, h)[0], 403, h)
        self.assertIn("another project", self.post(self.row(), key, state=os.path.join(project.ROOT, "other", "state"))[1]["error"])
        self.assertEqual(cast.log_read("referee"), [])

    def test_a_row_is_changed_only_by_its_own_run(self):
        key, other = self.give()["LAB_CALLER"], self.give()["LAB_CALLER"]
        row = self.row(status="running")
        self.assertEqual(self.post(row, key)[1], dict(ok=True))
        for r, k in ((dict(row, status="done"), other), (dict(row, status="done"), None), (dict(row, page="experiments/other/index.md"), key)):
            self.assertIn("error", self.post(r, k)[1])
        self.assertEqual(self.post(dict(row, status="done", ruling="not yet", blocking=["x"]), key)[1], dict(ok=True))
        self.assertIn("has ended", self.post(dict(row, ruling="may launch"), key)[1]["error"])
        mine = cast.new_run()
        cast.log_put(cast.record(run=mine, who="referee", name="n", started=1, status="running"))   # a row the server wrote, or an earlier version
        self.assertIn("opened by another", self.post(self.row(run=mine, ruling="may launch"), key)[1]["error"])
        self.assertEqual([r["ruling"] for r in cast.log_read("referee")], ["not yet", None])

    def test_a_ruling_takes_nothing_from_a_row_of_another(self):
        key, run = self.give()["LAB_CALLER"], cast.new_run()
        self.assertEqual(self.post(self.row(run=run, status="running", page=None, asked="planted"))[1], dict(ok=True))
        self.assertEqual(self.post(self.row(run=run, ruling="may launch"), key)[1], dict(ok=True))
        self.assertIsNone(cast.log_read("referee")[0]["asked"])

    def rewrite(self, **kw):   # state/work.json is any agent's to write
        cast.write_atomic(work.PATH, json.dumps([dict(w, **kw) for w in work.load()]))

    def test_the_ruling_given_last_counts(self):
        env, later = self.give(), self.give()
        self.assertEqual(self.tool("work.py", "start", "Protocol check 2", "--who", "referee", "--page", PAGE, **later).returncode, 0)
        self.rewrite(started=1)
        self.assertEqual(self.tool("work.py", *RULE, **env).returncode, 0)
        self.assertTrue(server.experiment.status("run-log-test")["judge_ok"])
        r = self.tool("work.py", "done", "Protocol check 2", "--who", "referee", "--page", PAGE, "--ruling", "not yet", "--blocking", "a bar", **later)
        self.assertEqual(r.returncode, 0, r.stderr)
        st = server.experiment.status("run-log-test")
        self.assertEqual((st["judge"]["ruling"], st["judge_ok"]), ("not yet", False))
        self.assertGreater(st["judge"]["started"], time.time() - 600)

    def test_the_page_of_a_ruling_is_the_one_its_run_gave(self):
        rule = [x for x in RULE if x not in ("--page", PAGE)]
        for run, page in ((None, PAGE), (cast.new_run(), None)):
            env = self.give()
            self.assertEqual(self.tool("work.py", "start", "Protocol check", "--who", "referee", "--page", PAGE, **env).returncode, 0)
            self.rewrite(page="experiments/other/index.md", link="/look/other", **(dict(run=run) if run else {}))
            r = self.tool("work.py", *rule, **env)
            self.assertEqual(r.returncode, 0, r.stderr)
            rec = cast.log_read("referee")[-1]
            self.assertEqual((rec["ruling"], rec["page"], rec["link"], bool(rec.get("bars_hash"))), ("may launch", page, None, bool(page)))

    def test_a_row_of_another_shape_is_refused(self):
        key = self.give()["LAB_CALLER"]
        for bad in (dict(run="../x"), dict(run=5), dict(who="nobody"), dict(who="../main"), dict(name=" "), dict(status="fine"), dict(started="now"), dict(tokens_in=-1), dict(cost_usd=True), dict(asked=["x"]),
                    dict(result="a\0b"), dict(blocking="x"), dict(rule_run="r1"), dict(via="rule:x"), dict(ended=1), dict(bars_hash="x"), dict(sent_by="owner"), dict(ruling="yes"), dict(ruling="not yet"),
                    dict(ruling="may launch", blocking=["x"]), dict(to_fix=["x"]), dict(ruling="fine", owner_note=dict(verdict="x")), dict(ruling="fine", owner_note=5)):
            self.assertIn("error", self.post(self.row(**bad), key)[1], bad)
        self.assertIn("error", self.post(self.row(who="speed", ruling="may launch"), self.give(who="speed")["LAB_CALLER"])[1])
        self.assertIn("error", self.post(None, key)[1])
        self.assertEqual((cast.log_read("referee"), cast.log_read("speed")), ([], []))

    def test_machine_tool_needs_an_active_run(self):
        machine = dict(name="cluster", kind="slurm", ssh=["cluster"])
        h = dict(kind="slurm", via="cluster", checked=100, ok=True, jobs=[dict(id="7", state="running")], done=[])
        with mock.patch.object(server, "machines_cfg", return_value=[machine]), mock.patch.dict(server.STATUS, hosts=dict(cluster=h)):
            self.refused(self.tool("machine.py", "cluster", "7"), "running Lab agent")
            r = self.tool("machine.py", "cluster", "7", **self.give(kind="job", who="worker"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout), dict(checked=100, jobs=h["jobs"]))

    def test_remote_file_requests_use_the_running_agent_and_one_form(self):
        env = self.give(kind="job", who="worker")
        with mock.patch.object(server, "machine_read", return_value={"log": "done"}) as read:
            self.refused(self.tool("machine.py", "cluster", "--log", "demo", "out.txt"), "running Lab agent")
            self.refused(self.tool("machine.py", "cluster", "7", "--fetch", "demo", "out.txt", **env), "only for status")
            self.refused(self.tool("machine.py", "cluster", "--log", "demo", "out", "--fetch", "demo", "out", **env), "not allowed")
            read.assert_not_called()
            for action in ("log", "fetch"):
                result = self.tool("machine.py", "cluster", "--" + action, "demo", "run/out.txt", **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                read.assert_called_once_with({"state": project.STATE, "machine": "cluster", "experiment": "demo", action: "run/out.txt"}, env["LAB_CALLER"])
                read.reset_mock()

    def test_the_other_tools_ask_too(self):
        r = self.tool("library.py", "found", "A work, 2020", "--does", "the same")
        self.assertEqual(r.returncode, 0, r.stderr)
        rec, = cast.log_read("citations")
        self.assertEqual((rec["name"], rec["run"]), ("Prior work found", work.load()[-1]["run"]))
        self.assertEqual(self.tool("work.py", *RULE, *NOTE[:-1], "next", **self.give()).returncode, 0)
        run = cast.log_read("referee")[0]["run"]
        for level in ("fine", "next"):
            self.refused(self.tool("ownernote.py", "level", run, level), "settled only by a run")
        self.assertEqual(cast.log_read("referee")[0]["owner_note"]["level"], "next")
        r = self.tool("ownernote.py", "level", run, "result")   # anyone may reopen a point
        self.assertEqual((r.returncode, cast.log_read("referee")[0]["level_via"]), (0, "unvouched"), r.stderr)
        r = self.tool("ownernote.py", "level", run, "fine", **self.give(who="worker", rid="r-settles"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([cast.log_read("referee")[0][k] for k in ("level_via", "ruling")], ["rule:r-settles", "may launch"])
        self.assertEqual(cast.log_read("referee")[0]["owner_note"]["level"], "fine")
        self.refused(self.tool("ownernote.py", "level", "nosuchrun", "result"), "No review record")
        cast.write_atomic(SERVER_JSON, json.dumps(dict(port=1)))
        self.refused(self.tool("ownernote.py", "level", run, "result"), "Lab")
        self.refused(self.tool("library.py", "found", "Another, 2021", "--does", "the same"), "Lab")
        self.assertEqual((len(work.load()), len(cast.log_read("citations")), cast.log_read("referee")[0]["owner_note"]["level"]), (2, 1, "fine"))


if __name__ == "__main__":
    unittest.main()
