"""Tests of the page of one run (app/runview.py): what a job or a rule run did, from the events it wrote.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

fixtures/run_stream.jsonl is an invented stream in the form Claude Code prints.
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
    TMP = tempfile.mkdtemp(prefix="lab-test-runview-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import cast  # noqa: E402
    import rules  # noqa: E402
    import runview  # noqa: E402
    import server  # noqa: E402

with open(os.path.join(APP, "tests", "fixtures", "run_stream.jsonl"), encoding="utf-8") as f:
    STREAM = f.read()


class Timeline(unittest.TestCase):
    def test_results_and_a_helpers_steps_lie_under_their_call(self):
        rows = runview.timeline(STREAM.split("\n"))
        self.assertEqual([r["k"] for r in rows], ["text", "tool", "tool", "tool", "tool", "text", "end"])
        _, bash, agent, silent, failed, _, end = rows
        self.assertEqual((bash["step"], bash["what"]), ("running a command", "cat fruit/pears.txt"))
        self.assertTrue(bash["result"].startswith("three pears"))
        self.assertEqual([r.get("step") or r["text"] for r in agent["rows"] if r["k"] != "state"], ["I open the list of plums.", "reading plums.txt"])
        self.assertEqual(agent["rows"][-1]["result"], "plum 40 g")
        self.assertEqual(agent["state"], "completed, 5 s, 1.2k tokens")
        self.assertEqual([r["text"] for r in silent["rows"]], ["started", "Reading figs.txt"])   # no event of its own steps: its state is what there is
        self.assertTrue(failed["error"])
        self.assertEqual((end["tokens_in"], end["tokens_out"], end["cost"], end["text"]), (2000, 300, 0.25, ""))   # its text is the message above it

    def test_only_the_newest_of_several_results_has_the_totals(self):
        more = [json.dumps({"type": "result", "result": t, "total_cost_usd": c, "usage": {"input_tokens": n, "output_tokens": 1}}) for t, c, n in (("One fig too.", 0.5, 3000), ("Two figs.", 0.75, 4000))]
        rows = runview.timeline(STREAM.split("\n") + more)
        self.assertEqual([r["k"] for r in rows][-4:], ["tool", "text", "text", "end"])
        self.assertEqual([r["text"] for r in rows[-3:]], ["Three pears, one plum.", "One fig too.", "Two figs."])
        self.assertEqual((rows[-1]["tokens_in"], rows[-1]["cost"]), (4000, 0.75))

    def test_a_half_written_last_line_and_odd_events_are_left_out(self):
        whole = runview.timeline(STREAM.split("\n"))
        odd = ['[1]', '7', '{"type": "assistant", "message": "x"}', '{"type": "result", "modelUsage": "x"}', '{"type": "result", "usage": {"input_tokens": 1, "output_tokens": "x"}}', '{"type": "system", "subtype": "task_started", "tool_use_id": []}', '{"type": "assistant", "mess']
        self.assertEqual(runview.timeline(STREAM.split("\n") + odd), whole)


    def call(self, n, parent=None):
        return json.dumps({"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [{"type": "tool_use", "id": f"c{n}", "name": "Agent", "input": {"description": f"plum {n}."}}]}})

    def test_calls_far_inside_one_another_are_shown_side_by_side(self):
        rows = runview.timeline([self.call(0)] + [self.call(n, f"c{n - 1}") for n in range(1, 3000)])
        page = runview.draw(rows)
        self.assertTrue(all(f"plum {n}." in page for n in range(3000)))
        deep, now = 0, 0
        for tag in page.split("<"):
            now += tag.startswith("details ") - tag.startswith("/details>")
            deep = max(deep, now)
        self.assertEqual((now, 1 < deep <= 20), (0, True))

    def test_many_results_are_read_in_a_moment(self):
        t0 = time.time()
        rows = runview.timeline([json.dumps({"type": "result", "result": f"r{n}", "usage": {"input_tokens": n}}) for n in range(15000)])
        self.assertLess(time.time() - t0, 2)
        self.assertEqual(([r["text"] for r in rows] == [f"r{n}" for n in range(15000)], [r["k"] for r in rows].count("end"), rows[-1]["tokens_in"]), (True, 1, 14999))

    def test_a_step_whose_call_is_not_in_the_events_is_not_taken_for_the_agents_own(self):
        rows = runview.timeline([self.call(2, "c1"), self.call(3, "c1"), self.call(4)])
        self.assertEqual([[k["what"] for k in r["rows"]] for r in rows], [["plum 2.", "plum 3."], []])


class Page(unittest.TestCase):
    def setUp(self):
        kept = open(rules.FILE, encoding="utf-8").read() if os.path.exists(rules.FILE) else None
        self.addCleanup(lambda: cast.write_atomic(rules.FILE, kept) if kept is not None else os.path.exists(rules.FILE) and os.remove(rules.FILE))   # the Lab is shared with other modules
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))

    def queue(self, **entry):
        now = time.time()
        cast.write_atomic(rules.FILE, json.dumps([dict(dict(who="maintainability", because="a rule", request="Look <b>here</b>.", queued=now - 9, started=now - 8), **entry)]))

    def get(self, path):
        try:
            r = urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}")
        except urllib.error.HTTPError as e:
            r = e
        with r:
            return r.status, r.read().decode("utf-8")

    def test_a_job_with_its_report_and_every_string_as_text(self):
        jid = "j0123abc"
        self.queue(id=jid, kind="job", who="worker", name="Count <i>fruit</i>", status="done", ended=time.time())
        cut = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t9", "content": "\ud83d" + "a" * 2500 + "<b>end"}]}}   # half of an emoji, where Claude Code cut the text
        self.put(server.joblib.log_file(jid), STREAM + json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t9", "name": "<u>odd", "input": {"query": "<u>q"}}]}}) + "\n" + json.dumps(cut) + "\n")
        self.put(server.joblib.report_file(jid), "The **report** <script>alert(3)</script>\n")
        code, page = self.get("/run/" + jid)
        self.assertEqual(code, 200)
        for s in ("three pears &lt;script&gt;alert(1)&lt;/script&gt; &lt;img src=x onerror=alert(2)&gt;", "Count &lt;i&gt;fruit", "Look &lt;b&gt;here", "&lt;u&gt;odd", "&lt;u&gt;q", "&lt;b&gt;end",
                  "<strong>report</strong> &lt;script&gt;alert(3)", "$0.250", "2.0k", "the rest"):
            self.assertIn(s, page)
        for s in ("<script>alert", "<img src=x", "<i>fruit", "<b>here", "<u>"):
            self.assertNotIn(s, page)

    def test_a_rule_run_while_it_goes_and_after_it_failed(self):
        rid = "0a1b2c3d4e5f"
        self.queue(id=rid, status="running")
        log = os.path.join(server.RULE_DIR, rid + ".jsonl")
        self.put(log, STREAM)
        code, page = self.get("/run/" + rid)
        self.assertEqual(code, 200)
        self.assertIn("I count the pears first.", page)
        self.queue(id=rid, status="failed", ended=time.time(), note="no <ruling>")
        failed = os.path.join(server.RULE_DIR, rid + ".failed.jsonl")
        self.addCleanup(lambda: os.path.exists(failed) and os.remove(failed))
        os.replace(log, failed)
        code, page = self.get("/run/" + rid)
        self.assertEqual(code, 200)
        self.assertIn("I count the pears first.", page); self.assertIn("no &lt;ruling&gt;", page)
        os.remove(failed)
        self.assertIn("No events are kept", self.get("/run/" + rid)[1])

    def test_a_line_separator_inside_a_message_does_not_end_its_line(self):
        jid = "j0123abc"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        self.put(server.joblib.log_file(jid), json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "pears\u2028and plums\x85too"}]}}, ensure_ascii=False) + "\n")
        self.assertIn("pears\u2028and plums\x85too", self.get("/run/" + jid)[1])

    def test_a_stream_or_a_report_with_a_second_name_is_not_shown(self):
        jid = "j0123abd"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        with tempfile.TemporaryDirectory(dir=os.path.dirname(server.STATE)) as d:   # on the volume of the state folder
            for f in (server.joblib.log_file(jid), server.joblib.report_file(jid)):
                self.put(os.path.join(d, "out"), STREAM); os.makedirs(server.joblib.DIR, exist_ok=True)
                os.link(os.path.join(d, "out"), f)
                try:
                    self.assertNotIn("pears", self.get("/run/" + jid)[1])
                finally:
                    os.remove(f)

    def test_a_stream_that_is_a_link_out_of_the_lab_is_not_read(self):
        jid = "j0123abd"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write(STREAM); f.flush()
            os.makedirs(server.joblib.DIR, exist_ok=True)
            os.symlink(f.name, server.joblib.log_file(jid)); self.addCleanup(os.remove, server.joblib.log_file(jid))
            self.assertNotIn("pears", self.get("/run/" + jid)[1])

    def test_an_unknown_id_or_one_with_path_characters_is_not_found(self):
        self.queue(id="../rules", status="running")
        for p in ("/run/", "/run/j0000000", "/run/ffffffffffff", "/run/../rules", "/run/..%2Frules", "/run/%2e%2e%2frules.json", "/run/a%00b", "/api/run/j0000000"):
            self.assertEqual(self.get(p)[0], 404, p)


if __name__ == "__main__":
    unittest.main()
