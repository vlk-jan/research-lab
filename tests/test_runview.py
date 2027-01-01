"""Tests of the page of one run (app/runview.py): what a job or a rule run did, from the events it wrote.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

fixtures/run_stream.jsonl is an invented stream in the form Claude Code prints.
The browser test runs only with LAB_CHROMIUM (a chromium or chrome-headless-shell).
"""
import atexit
import html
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
    TMP = tempfile.mkdtemp(prefix="lab-test-runview-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import cast  # noqa: E402
    import owner  # noqa: E402
    import rules  # noqa: E402
    import runview  # noqa: E402
    import server  # noqa: E402

with open(os.path.join(APP, "tests", "fixtures", "run_stream.jsonl"), encoding="utf-8") as f:
    STREAM = f.read()

# runs in the page after app.js, with a stand-in fetch that gives the server's own answers one after another
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = [], asked = [], end = document.scrollingElement;
  window.LAB_OWNER = "run-test";
  window.fetch = (u, o) => { if (!u.startsWith("/api/run/")) return Promise.resolve({ok: true, json: async () => ({})});
    asked.push(u + " " + (o && o.headers || {})["X-Lab-Owner"]); const a = ANSWERS.shift(); return a ? Promise.resolve({ok: true, json: async () => a}) : Promise.reject(new Error("down")); };
  const box = document.querySelector("[data-run] > [data-agent]"), fold = t => [...box.querySelectorAll("details")].find(d => d.querySelector("summary").textContent.includes(t));
  const snap = () => got.push({active: box.querySelector(".rv-group").open, text: box.textContent, open: [...box.querySelectorAll("details.rv[open] > summary")].map(s => s.textContent), same: fold("pears.txt") === first, atEnd: end.scrollHeight - end.scrollTop - end.clientHeight < 2, top: end.scrollTop, inner: fold("fruit/plums.txt").querySelector("pre").scrollTop,
    head: document.querySelector("[data-run-head]").textContent, report: document.querySelector("[data-run]").lastElementChild.textContent});
  await sleep(500);   // app.js has run
  const said = {title: document.title, name: document.querySelector("[data-run] > h1").innerHTML, task: document.querySelector("[data-run-task]").textContent, top: end.scrollTop};
  const first = fold("pears.txt");
  document.head.insertAdjacentHTML("beforeend", "<style>[data-run] { padding-top: 3000px; } [data-run] details > pre { max-height: 12px !important; }</style>");
  fold("pears.txt").open = true; fold("Weigh").open = true; end.scrollTop = end.scrollHeight;
  await sleep(2300); snap();
  fold("fruit/plums.txt").open = true; fold("fruit/plums.txt").querySelector("pre").scrollTop = 5; end.scrollTop = 100;
  const group = box.querySelector(".rv-group > summary"), helper = fold("fruit/plums.txt").parentElement.querySelector("summary");
  group.click(); helper.click(); await sleep(50); group.click(); helper.click();
  await sleep(2000); snap();
  await sleep(2000); snap();
  await sleep(6000);
  document.body.insertAdjacentHTML("beforeend", "<pre id=res></pre>"); document.getElementById("res").textContent = JSON.stringify({got, asked, said});
})()</script>"""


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

    def test_groups_and_errors(self):
        rows = runview.timeline(STREAM.splitlines())
        page = runview.draw(rows)
        self.assertEqual(page.count('class="rv-group"'), 2)
        line = page.split("<summary>", 1)[1].split("</summary>", 1)[0]
        self.assertIn("Ran 1 command", line)
        self.assertIn("2 helpers", line)
        self.assertIn("failed", line)
        self.assertIn("none.txt", line)
        self.assertNotIn("<script>", page)
        self.assertNotIn("data-active", page)

    def test_group_counts_paths_per_action_and_commands_per_call(self):
        prefix = "directory/" * 31    # distinct names even with identical shortened display text
        ops = [("Bash", "pwd"), ("Bash", "pwd"), ("Read", prefix + "a"), ("Read", prefix + "a"), ("Read", prefix + "b"),
               ("Write", prefix + "a"), ("Edit", prefix + "a"), ("MultiEdit", prefix + "a"), ("Edit", "failed.txt"),
               ("NotebookEdit", "b.ipynb"), ("NotebookEdit", "b.ipynb")]
        calls, results = [], []
        for n, (tool, path) in enumerate(ops):
            key = "command" if tool == "Bash" else "notebook_path" if tool == "NotebookEdit" else "file_path"
            calls.append(dict(type="tool_use", id=str(n), name=tool, input={key: path}))
            if tool != "NotebookEdit":
                results.append(dict(type="tool_result", tool_use_id=str(n), content="done", is_error=path == "failed.txt"))
        lines = [json.dumps(dict(type=role, message=dict(content=blocks))) for role, blocks in (("assistant", calls), ("user", results))]
        page = runview.draw(runview.timeline(lines), live=True)
        line = page.split("</summary>", 1)[0]
        self.assertIn("Ran 2 commands, read 2 files, changed 1 file, changing 1 file", line)
        self.assertIn("failed.txt", line)
        self.assertEqual(page.count('class="rv"'), len(ops))

    def test_group_distinguishes_pending_work_and_preserves_command_descriptions(self):
        calls = [dict(type="tool_use", id=str(n), name=name, input=data) for n, (name, data) in enumerate([
            ("Grep", dict(pattern="red")), ("Glob", dict(pattern="*.md")), ("WebSearch", dict(query="fruit")),
            ("Bash", dict(command="cat fruit", description="Check <fruit>")), ("Read", dict(file_path="fruit")),
            ("Agent", dict(description="Count the pears"))])]
        results = [dict(type="tool_result", tool_use_id=str(n), content="ok") for n in range(3)]
        lines = [json.dumps(dict(type=role, message=dict(content=blocks))) for role, blocks in (("assistant", calls), ("user", results))]
        page = runview.draw(runview.timeline(lines), live=True)
        self.assertIn("Ran 2 file searches, ran 1 web search, running 1 command, reading 1 file", page.split("</summary>", 1)[0])
        self.assertIn("Check &lt;fruit&gt; <code>cat fruit</code>", page)
        self.assertEqual(page.count("Count the pears"), 1)

    def test_current_group_timing_and_refusal(self):
        lines = [json.dumps({"type": "assistant", "timestamp": "2026-01-02T03:04:05Z",
                             "message": {"content": [{"type": "tool_use", "name": "Write", "id": "i", "input": {"file_path": "<b>.md"}}]}}),
                 json.dumps({"type": "user", "timestamp": "2026-01-02T03:04:09Z",
                             "message": {"content": [{"type": "tool_result", "tool_use_id": "i", "content": "Refused by the Lab", "is_error": True}]}})]
        page = runview.draw(runview.timeline(lines), live=True)
        self.assertIn("data-active open", page)
        self.assertIsNone(runview.stamp({"timestamp": True}))
        pending = runview.timeline(lines[:1])
        self.assertIn(f'data-since="{pending[0]["start"]}"', runview.draw(pending, live=True))
        self.assertNotIn("data-since", runview.draw(pending))
        self.assertNotIn("data-since", page)
        line = page.split("<summary>", 1)[1].split("</summary>", 1)[0]
        self.assertIn("4 s", line)
        self.assertIn("refused", line)
        self.assertIn("&lt;b&gt;.md", line)
        self.assertNotIn("Changed", line)
        self.assertNotIn("data-active", runview.draw(runview.timeline(lines + [STREAM.splitlines()[1]]), live=True))

    def test_folded_group_reports_nested_failures_even_after_helper_completes(self):
        def event(kind, **fields):
            return json.dumps(dict(type=kind, **fields))
        calls = [{"type": "tool_use", "name": "Read", "id": name, "input": {"file_path": name}} for name in ("<file>", "missing")]
        lines = [self.call(0), self.call(1, "c0"),
                 event("system", subtype="task_started", task_id="t", tool_use_id="c1"),
                 event("assistant", parent_tool_use_id="c1", message=dict(content=calls)),
                 event("system", subtype="permission_denied", tool_use_id="<file>"),
                 event("user", message=dict(content=[dict(type="tool_result", tool_use_id="missing", is_error=True)])),
                 event("system", subtype="task_notification", task_id="t", status="completed")]
        line = runview.draw(runview.timeline(lines)).split("</summary>", 1)[0]
        for word in ("refused", "&lt;file&gt;", "failed", "missing", "1 helper"):
            self.assertIn(word, line)
        self.assertNotIn("<file>", line)

    def test_background_timing_uses_completion_instead_of_launch_acknowledgement(self):
        def event(line, t):
            return json.dumps(dict(json.loads(STREAM.splitlines()[line]), timestamp=t))

        call, start, ack, done = event(4, 100), event(5, 101), event(6, 102), event(11, 120)
        pending = runview.draw(runview.timeline([call, start, ack]), live=True)
        self.assertIn('data-since="100"', pending)
        for events in ([call, start, ack, done], [call, start, done, ack]):
            line = runview.draw(runview.timeline(events), live=True).split("</summary>", 1)[0]
            self.assertIn("20 s", line)
            self.assertNotIn("data-since", line)

    def test_group_timing_when_a_refusal_or_helper_has_no_tool_result(self):
        call = json.dumps(dict(json.loads(self.call(0)), timestamp=100))
        denied = json.dumps(dict(type="system", subtype="permission_denied", tool_use_id="c0", timestamp=107))
        start = json.dumps(dict(type="system", subtype="task_started", task_id="t", tool_use_id="c0", is_backgrounded=True))
        end = json.dumps(dict(type="system", subtype="task_notification", task_id="t", status="completed", usage=dict(duration_ms=120000)))
        for events, duration in (([call, denied], "7 s"), ([call, start, end], "2 min")):
            with self.subTest(duration=duration):
                line = runview.draw(runview.timeline(events), live=True).split("</summary>", 1)[0]
                self.assertIn(duration, line)
                self.assertNotIn("data-since", line)

    def test_helper_activity_uses_notifications_instead_of_progress_wording(self):
        start = dict(type="system", subtype="task_started", task_id="t", tool_use_id="c0", is_backgrounded=True)
        progress = dict(type="system", subtype="task_progress", task_id="t", description="completed setup, reading files")
        end = dict(type="system", subtype="task_notification", task_id="t", status="cancelled")
        lines = [self.call(0), json.dumps(start), self.call(1, "c0"), json.dumps(progress)]
        self.assertEqual(runview.draw(runview.timeline(lines), live=True).count("data-active open"), 2)
        rows = runview.timeline(lines + [json.dumps(end), json.dumps(progress)])
        self.assertEqual(rows[0]["state"], "cancelled")
        self.assertEqual(runview.draw(rows, live=True).count("data-active open"), 1)

    def test_folded_group_distinguishes_launch_from_background_completion(self):
        lines = STREAM.splitlines()[4:8]

        def folded(events, live):
            return runview.draw(runview.timeline(events), live=live).split("</summary>", 1)[0]

        self.assertNotIn("no completion recorded", folded(lines, True))
        stopped = folded(lines, False)
        self.assertIn("no completion recorded", stopped)
        self.assertIn("Weigh the plums", stopped)
        for status in ("cancelled", "stopped", "failed", "completed"):
            end = json.dumps(dict(type="system", subtype="task_notification", task_id="b1", status=status))
            with self.subTest(status=status):
                line = folded(lines + [end], True)
                self.assertNotIn("no completion recorded", line)
                if status != "completed":
                    self.assertIn(status, line)
                    self.assertIn("Weigh the plums", line)
                else:
                    self.assertIn("Sent 1 helper", line)

    def test_failed_background_launch_stops_the_group_timer(self):
        call, start, ack = map(json.loads, STREAM.splitlines()[4:7])
        call["timestamp"], ack["timestamp"] = 100, 103
        ack["message"]["content"][0].update(is_error=True, content="Could not start")
        line = runview.draw(runview.timeline(map(json.dumps, [call, start, ack])), live=True).split("</summary>", 1)[0]
        self.assertIn("failed", line)
        self.assertIn("3 s", line)
        self.assertNotIn("data-since", line)

    def test_bad_usage_does_not_hide_helper_status_or_neighboring_calls(self):
        start = dict(type="system", subtype="task_started", task_id="t", tool_use_id="c0", is_backgrounded=True)
        end = dict(type="system", subtype="task_notification", task_id="t", status="failed")
        for tokens in ("bad", [12], True, -1):
            with self.subTest(tokens=tokens):
                done = dict(end, usage=dict(duration_ms=2000, total_tokens=tokens))
                rows = runview.timeline([self.call(0), json.dumps(start), json.dumps(done), self.call(1)])
                self.assertEqual([r["state"] for r in rows], ["failed, 2 s", ""])
                self.assertTrue(rows[0]["error"])

    def test_missing_and_repeated_task_ids_do_not_reassign_a_helper(self):
        start = dict(type="system", subtype="task_started", task_id="t", tool_use_id="c0", is_backgrounded=True)
        end = dict(type="system", subtype="task_notification", task_id="t", status="completed")
        events = [start, dict(start, tool_use_id="c1"), end, start, dict(start, task_id=None, tool_use_id="c1"),
                  dict(type="system", subtype="task_notification", status="failed")]
        rows = runview.timeline([self.call(0), self.call(1), *map(json.dumps, events)])
        self.assertEqual([r["state"] for r in rows], ["completed", ""])
        self.assertFalse(rows[0]["task_live"])
        self.assertFalse(rows[1]["error"])

    def test_helper_failure_survives_late_launch_result(self):
        start = dict(type="system", subtype="task_started", task_id="t", tool_use_id="c0")
        end = dict(type="system", subtype="task_notification", task_id="t", status="failed")
        result = dict(type="user", message=dict(content=[dict(type="tool_result", tool_use_id="c0", content="Started")]))
        rows = runview.timeline([self.call(0), *map(json.dumps, [start, end, result])])
        self.assertTrue(rows[0]["error"])

    def test_two_thousand_steps(self):
        lines = [self.call(n) for n in range(2000)]
        start = time.monotonic()
        page = runview.draw(runview.timeline(lines))
        self.assertLess(time.monotonic() - start, 1)
        self.assertIn("2000 helpers", page)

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

    def test_a_very_long_result_is_cut(self):
        page = runview.draw(runview.timeline([self.call(0), json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "c0", "content": "a" * 100000}]}})]))
        self.assertLess(len(page), 30000); self.assertIn("80000 more", page)


class PrunedRuns(unittest.TestCase):
    def test_only_retained_finished_runs_show_their_own_closure(self):
        events = server.events
        with tempfile.TemporaryDirectory() as state, mock.patch.object(server, "STATE", state):
            job = dict(id="j01239ae", who="worker", status="done", ended=101.75)
            rule = dict(id="ab35cf42", who="referee", status="failed", ended=123.5)
            events.append(state, "job_closed", t=101, id=job["id"], ended=job["ended"], status="done", seconds=17, page="example/<b>.md")
            events.append(state, "job_wake", t=102, id=job["id"], ended=job["ended"], status="delivered", turn="private")
            events.append(state, "job_wake", t=103, id=job["id"], ended=99, status="pending")
            events.append(state, "rule_closed", t=124, id=rule["id"], status="failed", because="Check <script>")
            events.append(state, "rule_closed", t=125, id="other", status="failed", because="Other run")
            events.append(state, "job_closed", t=126, id=rule["id"], status="failed", page="Wrong kind")
            events.append(state, "rule_closed", t=127, id=rule["id"], status="done", because="Wrong status")
            events.append(state, "rule_closed", t=128, id=rule["id"], ended=128, status="failed", because="Wrong attempt")
            events.append(state, "rule_closed", t=90, id=rule["id"], status="failed", because="Earlier attempt")
            with mock.patch.object(server.joblib, "find", return_value=job), mock.patch.object(rules, "load", return_value=[rule]):
                page = runview.parts(job["id"])
                text = page["log"]
                self.assertIn("17 s", text)
                self.assertIn("example/&lt;b&gt;.md", text)
                self.assertNotIn("Report delivered", page["head"] + text)
                self.assertNotIn("private", text)
                self.assertNotIn("pending", text)
                text = runview.parts(rule["id"])["log"]
                self.assertIn("Check &lt;script&gt;", text)
                self.assertNotRegex(text, "Other run|Wrong|Earlier attempt")
                rule["status"] = "running"
                self.assertIn("No events yet", runview.parts(rule["id"])["log"])
            with mock.patch.object(rules, "load", return_value=[]), mock.patch.object(runview, "turn", return_value=None):
                self.assertIsNone(runview.parts(rule["id"]))

    def test_receipt_survives_interrupted_settlement_and_expired_events(self):
        import chat_pick
        job = dict(id="j01239ae", who="worker", status="done", ended=101.75, wake="telling")
        with tempfile.TemporaryDirectory() as state, mock.patch.object(server, "STATE", state), \
                mock.patch.object(server.joblib, "find", return_value=job), \
                mock.patch.object(chat_pick, "path", return_value=os.path.join(state, "chats.json")):
            chat_pick.put("report/" + job["id"], closed=job)
            chat_pick.put("report/" + job["id"], closed=None, delivered=job["ended"])
            page = runview.parts(job["id"])
            self.assertIn("Report delivered", page["head"])
            self.assertIn("No events are kept", page["log"])
            job.update(ended=102, wake="told")
            self.assertNotIn("Report delivered", runview.parts(job["id"])["head"])

    def test_missing_damaged_or_linked_event_log_keeps_the_empty_state(self):
        rule = dict(id="ab35cf42", who="referee", status="failed", ended=123)
        with tempfile.TemporaryDirectory() as state, mock.patch.object(server, "STATE", state), mock.patch.object(rules, "load", return_value=[rule]):
            path = os.path.join(state, server.events.FILE)
            self.assertIn("No events are kept", runview.parts(rule["id"])["log"])
            with open(path, "w") as f:
                f.write("broken\n")
            server.events.append(state, "rule_closed", t=10**100, id=rule["id"], status="failed")
            self.assertIn("No events are kept", runview.parts(rule["id"])["log"])
            server.events.append(state, "rule_closed", t=123, id=rule["id"], status="failed")
            os.rename(path, path + ".real")
            os.symlink(path + ".real", path)
            self.assertIn("No events are kept", runview.parts(rule["id"])["log"])


class Page(unittest.TestCase):
    def setUp(self):
        kept = open(rules.FILE, encoding="utf-8").read() if os.path.exists(rules.FILE) else None
        self.addCleanup(lambda: cast.write_atomic(rules.FILE, kept) if kept is not None else os.path.exists(rules.FILE) and os.remove(rules.FILE))   # the Lab is shared with other modules
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))
        p = mock.patch.object(owner, "SESSIONS", ["run-test"]); p.start(); self.addCleanup(p.stop)

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))

    def queue(self, **entry):
        now = time.time()
        cast.write_atomic(rules.FILE, json.dumps([dict(dict(who="maintainability", because="a rule", request="Look <b>here</b>.", queued=now - 9, started=now - 8), **entry)]))

    def get(self, path, **headers):
        try:
            r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}", headers={k.replace("_", "-"): v for k, v in headers.items()}))
        except urllib.error.HTTPError as e:
            r = e
        with r:
            return r.status, r.read().decode("utf-8")

    def test_experiment_log_is_owner_only_and_follows_the_launch(self):
        name = "trial-ui31"
        rid = "exp/" + name
        log = server.experiment.run_log(name)
        self.addCleanup(shutil.rmtree, os.path.join(server.PAGES, "experiments", name), True)
        self.put(os.path.join(server.PAGES, "experiments", name, "index.md"), "# Test")
        self.addCleanup(shutil.rmtree, os.path.dirname(log), True)
        self.put(log, "oldest\n" + "kept\n" * 199 + "<script>alert(0)</script>\n")
        rec = dict(launch=dict(by="lab", t=time.time(), where="node", command="run <task>"))
        with mock.patch.object(server.experiment, "load", return_value={name: rec}):
            self.assertEqual(self.get("/run/exp/missing")[0], 404)
            self.assertEqual(self.get("/api/run/" + rid)[0], 403)
            code, page = self.get("/run/" + rid)
            self.assertEqual(code, 200)
            self.assertIn(f'data-run="{rid}"', page)
            self.assertNotIn("alert(0)", page)
            d = self.ask(rid)
            self.assertTrue(d["live"])
            self.assertIn("/launch/" + name, d["head"])
            self.assertIn("/experiments/" + name + "/index.md", d["head"])
            self.assertNotIn("oldest", d["log"])
            self.assertEqual(d["log"].count("kept"), 199)
            self.assertIn("&lt;script&gt;alert(0)&lt;/script&gt;", d["log"])
            rec["launch"].update(exit=0, exit_t=time.time(), job="41", jobs=["41", "42"], jobs_ended={"41": {"failed": 1}})
            progress = self.ask(rid, d["at"])
            self.assertIsNone(progress["log"])
            self.assertTrue(progress["live"])
            self.assertIn("start command exited with code 0", progress["head"])
            self.assertIn("1 of 2 jobs ended", progress["head"])
            with open(log, "ab") as f:
                f.write(b"last\xff")
            rec.update(ended=time.time())
            end = self.ask(rid, d["at"])
            self.assertFalse(end["live"])
            self.assertIn("last\ufffd", end["log"])
            self.assertIn("41: 1 failed", end["head"])
            self.assertIn("42: end unknown", end["head"])
            self.put(log, "old failure\n# 2026-01-01 10:00:00 the Lab starts: retry\nnew output\n")
            self.assertEqual(self.ask(rid)["log"], "<pre>new output</pre>")
            os.remove(log)
            os.symlink(server.project.CONFIG, log)
            self.assertNotIn("private_words", self.ask(rid)["log"])
            rec["launch"]["by"] = "hand"
            self.assertEqual(self.get("/api/run/" + rid, X_Lab_Owner="run-test", Sec_Fetch_Site="same-origin")[0], 404)

    def test_a_job_with_its_report_and_every_string_as_text(self):
        jid = "j0123abc"
        self.queue(id=jid, kind="job", who="worker", name="Count <i>fruit</i>", status="done", ended=time.time())
        cut = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t9", "content": "\ud83d" + "a" * 2500 + "<b>end"}]}}   # half of an emoji, where Claude Code cut the text
        self.put(server.joblib.log_file(jid), STREAM + json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t9", "name": "<u>odd", "input": {"query": "<u>q"}}]}}) + "\n" + json.dumps(cut) + "\n")
        self.put(server.joblib.report_file(jid), "The **report** <script>alert(3)</script>\n")
        page = self.shown(jid)
        for s in ("three pears &lt;script&gt;alert(1)&lt;/script&gt; &lt;img src=x onerror=alert(2)&gt;", "&lt;u&gt;odd", "&lt;u&gt;q", "&lt;b&gt;end",
                  "<strong>report</strong> &lt;script&gt;alert(3)", "$0.250", "2.0k", "the rest"):
            self.assertIn(s, page)
        for s in ("<script>alert", "<img src=x", "<u>"):
            self.assertNotIn(s, page)
        d = self.ask(jid)
        self.assertEqual((d["name"], d["request"]), ("Count <i>fruit</i>", "Look <b>here</b>."))   # plain data: the page sets them as text

    def test_only_the_owners_session_is_told_what_a_run_did(self):
        jid = "j0123aba"
        self.queue(id=jid, kind="job", who="worker", name="Count fruit", status="running")
        self.put(server.joblib.log_file(jid), STREAM)
        for h in ({}, dict(X_Lab_Owner="wrong", Sec_Fetch_Site="same-origin"), dict(X_Lab_Owner="run-test"), dict(X_Lab_Owner="run-test", Sec_Fetch_Site="cross-site")):
            code, d = self.get("/api/run/" + jid, **h)
            self.assertEqual((code, list(json.loads(d))), (403, ["error"]), h)
        code, page = self.get("/run/" + jid)
        self.assertEqual(code, 200)
        for s in ("pears", "Count fruit", "b&gt;here", "<b>here"):
            self.assertNotIn(s, page)
        self.assertEqual(self.get("/run/j0000000")[0], 200)   # the page alone does not say whether there is such a run

    def test_only_owner_can_recover_an_undelivered_report_without_job_files(self):
        import chat_pick
        import jobwake
        jid = "j0123ac9"
        job = dict(id=jid, kind="job", name="Lost job", status="done", queued=1, ended=2, session="job")
        with tempfile.TemporaryDirectory() as home, mock.patch.object(chat_pick, "path", return_value=os.path.join(home, "chats.json")):
            chat_pick.put("report/" + jid, route=dict(thread="missing", turn=None, session="job", queued=1))
            jobwake.closed(job, "Saved report <script>bad()</script>" + "x" * 12000)
            self.assertNotIn("Saved report", self.get("/run/" + jid)[1])
            self.assertEqual(self.get("/api/run/" + jid)[0], 403)
            self.assertIsNone(server.joblib.find(jid))
            for queued in (False, True):
                if queued:
                    self.queue(**job)
                got = self.ask(jid)
                self.assertEqual((got["name"], got["live"]), ("Lost job", False))
                self.assertIn("Report pending", got["head"])
                self.assertIn("Saved report &lt;script&gt;", got["report"])
                self.assertIn("12,000", got["report"])
                self.assertNotIn("<script>", got["report"])
            self.queue(**dict(job, ended=3))
            self.assertNotIn("Report pending", self.ask(jid)["head"])
            self.assertNotIn("Saved report", self.ask(jid)["report"])
            self.queue(**job)
            self.put(server.joblib.log_file(jid), STREAM)
            self.put(server.joblib.report_file(jid), "Full report")
            page = self.ask(jid)
            self.assertIn("Report pending", page["head"])
            self.assertIn("Full report", page["report"])
            chat_pick.put("report/" + jid, closed=None, delivered=job["ended"])
            self.assertIn("Report delivered", self.ask(jid)["head"])

    def test_finished_job_prefers_the_reported_model_then_the_launch_choice(self):
        jid = "j0123acd"
        job = dict(id=jid, kind="job", who="worker", status="failed", ended=time.time(), model="requested", launch_model="launched")
        self.queue(**job)
        head = self.ask(jid)["head"]
        self.assertIn("launched", head)
        self.assertNotIn("requested", head)
        self.queue(**job, model_used="reported")
        head = self.ask(jid)["head"]
        self.assertIn("reported", head)
        self.assertNotIn("launched", head)

    def test_finished_reviews_keep_their_recorded_model_after_switching_provider(self):
        rid = "0a1b2c3d4e5f"
        with mock.patch("runlist.model", return_value="new-default"):
            self.queue(id=rid, status="running")
            self.assertIn("new-default", self.ask(rid)["head"])
            for recorded in ("gemini", "gpt-x", None):
                self.queue(id=rid, status="done", ended=time.time(), model=recorded)
                head = self.ask(rid)["head"]
                self.assertNotIn("new-default", head)
                if recorded:
                    self.assertIn(recorded, head)

    def test_a_rule_run_while_it_goes_and_after_it_failed(self):
        rid = "0a1b2c3d4e5f"
        self.queue(id=rid, status="running")
        log = os.path.join(server.RULE_DIR, rid + ".jsonl")
        self.put(log, STREAM)
        self.assertIn("I count the pears first.", self.shown(rid))
        self.queue(id=rid, status="failed", ended=time.time(), note="no <ruling>")
        failed = os.path.join(server.RULE_DIR, rid + ".failed.jsonl")
        self.addCleanup(lambda: os.path.exists(failed) and os.remove(failed))
        os.replace(log, failed)
        self.assertEqual(runview.history_id(dict(rule_run=rid)), rid)
        page = self.shown(rid)
        self.assertIn("I count the pears first.", page); self.assertIn("no &lt;ruling&gt;", page)
        os.remove(failed)
        self.assertIn("No events are kept", self.shown(rid))

    def refuse(self, rid, *calls):
        """The notes of a run in which the guard itself refused these calls."""
        notes = os.path.join(server.guard_home(), f"guard_rule_{rid}.jsonl")
        self.addCleanup(lambda: [os.remove(p) for p in (notes, server.refused_file(rid)) if os.path.exists(p)])
        for tool, inp, *who in calls:
            r = subprocess.run([sys.executable, os.path.join(APP, "app", "guard.py"), server.ROOT, server.LABREL, notes, "open", APP], input=json.dumps(dict(tool_name=tool, tool_input=inp, cwd=server.ROOT, **(who[0] if who else {}))), capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, r.stderr)
        return notes

    def test_successful_rules_have_their_own_limit_and_only_this_account_can_read_them(self):
        with tempfile.TemporaryDirectory(dir=server.STATE) as d, mock.patch.object(server, "RULE_DIR", d):
            self.queue(id="stillrunning", status="running")
            for n, name in enumerate(["stillrunning.jsonl", "failure.failed.jsonl"] + [f"ok{i}.jsonl" for i in range(61)]):
                path = os.path.join(d, name)
                with open(path, "w") as file:
                    file.write(STREAM)
                os.chmod(path, 0o644)
                os.utime(path, (n + 1, n + 1))
            server.prune_streams(d, server.JOB_KEEP)
            self.assertEqual(set(os.listdir(d)), {"stillrunning.jsonl", "failure.failed.jsonl"} | {f"ok{i}.jsonl" for i in range(1, 61)})
            self.assertEqual(os.stat(os.path.join(d, "ok1.jsonl")).st_mode & 0o777, 0o600)

    def test_history_prefers_the_reviewers_own_steps_to_the_parent_job(self):
        rid, jid = "0a1b2c3d4e5e", "j0123aba"
        self.queue(id=rid, status="failed", ended=time.time())
        rules.change(lambda items: items.append(dict(id=jid, kind="job", who="worker", status="done", queued=time.time())))
        self.put(server.joblib.log_file(jid), STREAM)
        records = [dict(rule_run=rid, job=jid), dict(rule_run=rid, via="job:" + jid)]
        self.assertEqual([runview.history_id(r) for r in records], [jid, jid])
        self.put(os.path.join(server.RULE_DIR, rid + ".failed.jsonl"), STREAM)
        self.assertEqual([runview.history_id(r) for r in records], [rid, rid])

    def test_history_uses_the_advisors_run_and_skips_a_cleared_turn(self):
        rid = cast.new_run()
        t = server.adv_new("writer", "History")
        self.addCleanup(server.adv_change, "writer", lambda d: d["threads"].remove(server.adv_thread(d, t["id"])))
        def chat(d):
            return server.adv_thread(d, t["id"])["chat"]
        server.adv_change("writer", lambda d: chat(d).append(dict(turn=rid, text="Here", role="advisor", t=time.time())))
        rec = cast.record(run=rid, who="writer", name="History", status="done")
        reg = cast.registry()
        self.assertNotIn(">steps</a>", server.run_html(reg["writer"], rec))
        self.put(os.path.join(server.RUN_DIR, rid + ".jsonl"), STREAM)
        self.assertIn(f'href="/run/{rid}">steps</a>', server.run_html(reg["writer"], rec))
        self.assertEqual(runview.history_id(dict(turn=rid, run="other")), rid)
        jid = "j0123abe"
        self.queue(id=jid, kind="job", who="worker", status="done", ended=time.time())
        records = [dict(job=jid, turn=rid), dict(via="job:" + jid, turn=rid)]
        for row in records:
            self.assertIsNone(runview.history_id(row))
        self.put(os.path.join(server.joblib.DIR, jid + ".jsonl"), STREAM)
        for row in records:
            self.assertEqual(runview.history_id(row), jid)
        self.assertNotIn(">steps</a>", server.run_html(reg["main"], rec))
        server.adv_change("writer", lambda d: chat(d).clear())
        self.assertNotIn(">steps</a>", server.run_html(reg["writer"], rec))

    def test_the_refused_steps_of_a_rule_run_that_ended_well_are_kept(self):
        rid, run = "0a1b2c3d4e60", cast.new_run()
        self.queue(id=rid, status="running")
        kept = cast.log_read("maintainability")
        self.addCleanup(lambda: cast.write_atomic(cast.log_path("maintainability"), "".join(json.dumps(r) + "\n" for r in kept)))
        cast.log_put(cast.record(run=run, who="maintainability", name="Look", started=time.time() - 8, ended=time.time(), status="done", rule_run=rid))
        out = os.path.join(server.RULE_DIR, rid + ".jsonl"); self.put(out, STREAM)
        self.put(out + ".err", "diagnostic")
        long = "git push # <b>" + "x" * 3000
        notes = self.refuse(rid, ("Bash", dict(command=long)), ("Bash", dict(command=f"echo hello > {server.LABREL}/pages/guide/briefs/hand.md")), *[("Bash", dict(command="git push"))] * 20)
        item = rules.load()[0]
        with mock.patch.dict(os.environ):
            os.environ.pop("LAB_RULE_STUB", None); os.environ.pop("LAB_RULE_KEEP", None)
            server.rule_close(item, cast.registry()["maintainability"], out, False, None)
        self.assertTrue(os.path.exists(out)); self.assertFalse(os.path.exists(out + ".err")); self.assertFalse(os.path.exists(notes))
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o600)
        self.assertIn("three pears", self.shown(rid))
        n, steps = server.refused_of(rid)
        self.assertEqual((n, len(steps)), (22, 20))
        self.assertEqual(steps[0]["what"], long[:2000]); self.assertIn("git", steps[0]["why"])
        self.assertIn("echo hello", steps[1]["what"]); self.assertTrue(steps[1]["why"])
        page = self.shown(rid)
        for x in ("refused 22 of its steps", "git push # &lt;b&gt;xxx", "echo hello", "2 more"):
            self.assertIn(x, page)
        self.assertNotIn("<b>xxx", page)
        rec = next(r for r in cast.log_read("maintainability") if r["run"] == run)
        self.assertEqual(rec["blocked"], 22)
        self.assertNotIn("echo hello", json.dumps(rec))   # the log lies in the project; what was refused does not
        self.assertIn(f'href="/run/{rid}">steps</a>', server.run_html(cast.registry()["maintainability"], rec))
        self.assertEqual(self.get("/api/run/" + rid)[0], 403)
        self.queue(id="0a1b2c3d4e61", status="running")   # the queue no longer has the first run
        server.refused_keep("0a1b2c3d4e61", None)
        self.assertEqual(server.refused_of(rid), (0, []))
        self.assertNotIn("/run/", server.run_html(cast.registry()["maintainability"], rec))

    def test_the_refused_steps_of_a_job_are_kept(self):
        jid = "j0123abe"
        self.queue(id=jid, kind="job", who="worker", name="Count", request="x", status="running", pid=None, limit_s=60)
        notes = self.refuse(jid, ("Bash", dict(command="git push")))
        with mock.patch.dict(os.environ), mock.patch.object(server, "job_close") as close, mock.patch.object(server, "pid_state", return_value=False):
            os.environ.pop("LAB_RULE_STUB", None)
            server.rule_follow(rules.load()[0], adopt=True)
        close.assert_called_once(); self.assertFalse(os.path.exists(notes))
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        self.assertIn("refused 1 of its steps", self.shown(jid)); self.assertIn("git push", self.shown(jid))

    def test_the_line_refused_to_a_reviewer_who_is_a_helper_is_kept(self):
        jid, helper = "j0123abf", dict(agent_id="a1", agent_type="review-maintainability")
        self.queue(id=jid, kind="job", who="worker", name="Count", status="running")
        notes = self.refuse(jid, ("Bash", dict(command="echo hello > notes.txt"), helper), ("Bash", dict(command="rm results.csv"), helper),
                            ("Write", dict(file_path=os.path.join(server.ROOT, "pears.txt"), content="x"), helper), ("Agent", dict(subagent_type="fruit-hand", prompt="x"), helper))
        self.assertEqual(server.refused_keep(jid, notes), 4)
        steps = server.refused_of(jid)[1]
        self.assertEqual([os.path.basename(d["what"]) for d in steps], ["echo hello > notes.txt", "rm results.csv", "pears.txt", "fruit-hand"])
        self.assertNotIn("The Lab refused", self.shown(jid))   # while it goes, the list is not closed
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        page = self.shown(jid)
        for x in ("refused 4 of its steps", "Bash of a helper (review-maintainability)", "<pre class=chk-t>echo hello &gt; notes.txt</pre>"):
            self.assertIn(x, page)

    def test_what_a_refusal_says_is_shown_as_text_and_a_full_disk_stops_nothing(self):
        jid = "j0123ac0"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        notes = self.refuse(jid)
        self.put(notes, json.dumps(dict(blocked="Bash", what="an older line", why="x")) + "\n")
        self.assertEqual(server.refused_keep(jid, notes), 1)
        self.put(notes, json.dumps(dict(blocked="<u>tool", what="<u>line" + "x" * 3000, why="<u>why", agent="<u>who")) + "\n")
        self.assertEqual(server.refused_keep(jid, notes), 1)
        page = self.shown(jid)
        for x in ("tool", "line", "why", "who"):
            self.assertIn("&lt;u&gt;" + x, page)
        self.assertNotIn("<u>", page); self.assertNotIn("an older line", page)
        self.assertEqual(len(server.refused_of(jid)[1][0]["what"]), 2000)
        with mock.patch.object(server, "refused_file", return_value=os.path.join(server.guard_home(), "missing", "x.json")):
            self.assertEqual(server.refused_keep(jid, notes), 1)   # it is counted, and the run is closed

    def test_the_chat_keeps_the_start_of_a_refusal(self):
        t = server.Trace("t", time.time(), owner="skeptic")
        t.items.append(dict(k="refused", by="lab", tool="Bash", what="x", t=1))
        t.close([dict(blocked="Bash", what="a" * 900, why="b" * 900), dict(blocked="Bash", what="c" * 900, why="d" * 900, agent="hand")])
        self.assertEqual([t.items[0]["why"], t.items[1]["what"], t.items[1]["why"]], ["b" * 300, "c" * 300, "d" * 300])

    def test_a_line_separator_inside_a_message_does_not_end_its_line(self):
        jid = "j0123abc"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        self.put(server.joblib.log_file(jid), json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "pears\u2028and plums\x85too"}]}}, ensure_ascii=False) + "\n")
        self.assertIn("pears\u2028and plums\x85too", self.shown(jid))

    def test_a_stream_or_a_report_with_a_second_name_is_not_shown(self):
        jid = "j0123abd"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        with tempfile.TemporaryDirectory(dir=os.path.dirname(server.STATE)) as d:   # on the volume of the state folder
            for f in (server.joblib.log_file(jid), server.joblib.report_file(jid)):
                self.put(os.path.join(d, "out"), STREAM); os.makedirs(server.joblib.DIR, exist_ok=True)
                os.link(os.path.join(d, "out"), f)
                try:
                    self.assertNotIn("pears", self.shown(jid))
                finally:
                    os.remove(f)

    def test_a_stream_that_is_a_link_out_of_the_lab_is_not_read(self):
        jid = "j0123abd"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write(STREAM); f.flush()
            os.makedirs(server.joblib.DIR, exist_ok=True)
            os.symlink(f.name, server.joblib.log_file(jid)); self.addCleanup(os.remove, server.joblib.log_file(jid))
            self.assertNotIn("pears", self.shown(jid))

    def ask(self, rid, at=""):
        code, d = self.get(f"/api/run/{rid}?at={at}", X_Lab_Owner="run-test", Sec_Fetch_Site="same-origin")
        self.assertEqual(code, 200)
        return json.loads(d)

    def shown(self, rid):
        d = self.ask(rid)
        return d["head"] + d["log"] + d["report"]

    def grow(self, jid, *lines):
        """The answers of a job whose stream grows to each number of lines and then ends."""
        self.queue(id=jid, kind="job", who="worker", name="Count", status="running")
        out, at = [], ""
        for n in lines:
            self.put(server.joblib.log_file(jid), "\n".join(STREAM.split("\n")[:n]) + "\n")
            out.append(self.ask(jid, at)); at = out[-1]["at"]
        self.put(server.joblib.log_file(jid), STREAM); self.put(server.joblib.report_file(jid), "The report\n")
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        return out + [self.ask(jid, at)]

    def test_the_answer_grows_with_the_stream_and_says_when_the_run_ended(self):
        jid = "j0123abe"
        first, more, last = self.grow(jid, 4, 11)
        self.assertIn("three pears", first["log"]); self.assertNotIn("plum 40 g", first["log"])
        self.assertEqual((more["state"], more["live"], more["report"]), ("running", True, ""))
        self.assertIn("plum 40 g", more["log"]); self.assertNotIn("one plum.", more["log"])
        self.assertIn("three pears &lt;script&gt;", more["log"]); self.assertNotIn("<script", more["log"])
        self.assertEqual((last["state"], last["live"]), ("done", False))
        self.assertIn("one plum.", last["log"]); self.assertIn("The report", last["report"]); self.assertIn("done", last["head"])

    def test_interruption_refreshes_parallel_steps_even_when_the_stream_stops_growing(self):
        jid = "j0123ab0"
        self.queue(id=jid, kind="job", who="worker", status="running")
        calls = [dict(type="tool_use", id=str(n), name=tool, input={}) for n, tool in enumerate(("Bash", "Read", "Bash", "Agent"))]
        events = [dict(type="assistant", timestamp=100, message=dict(content=calls)),
                  dict(type="user", timestamp=101, message=dict(content=[dict(type="tool_result", tool_use_id="2", content="ok")]))]
        self.put(server.joblib.log_file(jid), "\n".join(map(json.dumps, events)))
        live = self.ask(jid)
        self.assertIn('data-since="100"', live["log"])
        self.assertIn("Running 1 command, reading 1 file, ran 1 command", live["log"])
        self.queue(id=jid, kind="job", who="worker", status="stopped", ended=time.time())
        stopped = self.ask(jid, live["at"])
        self.assertIsNotNone(stopped["log"])
        line = stopped["log"].split("</summary>", 1)[0]
        self.assertIn("Ran 1 command · No result for 1 command, 1 file, 1 helper", line)
        self.assertNotIn("data-since", stopped["log"])
        self.assertIsNone(self.ask(jid, stopped["at"])["log"])

    def test_a_long_stream_is_read_from_a_place_near_its_end(self):
        jid = "j0123ab0"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="running")
        line = lambda n: json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"c{n}", "name": "Bash", "input": {"command": f"plum {n}."}}]}, "pad": "a" * 9800}) + "\n"  # noqa: E731
        self.put(server.joblib.log_file(jid), "".join(map(line, range(700))))
        with mock.patch.object(server, "read_inside", side_effect=server.read_inside) as read:
            d = self.ask(jid)
        self.assertLessEqual(max(c.args[2] for c in read.call_args_list if c.args[0] == server.joblib.log_file(jid)), runview.WINDOW)
        self.assertIn("plum 699.", d["log"]); self.assertNotIn("plum 0.", d["log"]); self.assertIn("Only the newest", d["log"])
        folds = lambda x: dict(re.findall(r'data-f="([^"]*)"><summary>[^<]*<code>([^<]*)', x["log"]))  # noqa: E731
        with open(server.joblib.log_file(jid), "a") as f:
            f.write("".join(map(line, range(700, 850))))
        a, b = folds(d), folds(self.ask(jid, d["at"]))
        self.assertGreater(len(a.keys() & b.keys()), 100); self.assertGreater(len(a.keys() - b.keys()), 0)   # the place has moved on
        self.assertTrue(all(a[k] == b[k] for k in a.keys() & b.keys()))   # and a fold keeps its key

    def test_of_a_very_long_report_the_end_is_shown(self):
        jid = "j0123ab2"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        self.put(server.joblib.report_file(jid), "one plum\n\n" * 100000 + "The last words.\n")
        d = self.ask(jid)
        self.assertIn("The last words.", d["report"]); self.assertIn("Only the end", d["report"]); self.assertLess(len(d["report"]), 2 * runview.REPORT)

    def test_a_stream_written_anew_to_the_same_size_is_read_again(self):
        jid = "j0123ab1"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="running")
        log = server.joblib.log_file(jid)
        self.put(log, STREAM)
        d = self.ask(jid); st = os.stat(log)
        self.assertIsNone(self.ask(jid, d["at"])["log"])
        with open(log, "r+", encoding="utf-8") as f:   # truncated and grown again
            f.truncate(0); f.write(STREAM.replace("three pears", "seven pears"))
        os.utime(log, ns=(st.st_atime_ns, st.st_mtime_ns + 1))
        d = self.ask(jid, d["at"])
        self.assertIn("seven pears", d["log"])
        self.put(log + ".new", STREAM.replace("three pears", "eight pears")); st = os.stat(log)   # another file in its place
        os.utime(log + ".new", ns=(st.st_atime_ns, st.st_mtime_ns)); os.replace(log + ".new", log)
        self.assertIn("eight pears", self.ask(jid, d["at"])["log"])

    def test_a_rule_run_that_ends_while_its_events_are_read_loses_none_of_them(self):
        rid = "0a1b2c3d4e5d"
        log, failed = (os.path.join(server.RULE_DIR, rid + s) for s in (".jsonl", ".failed.jsonl"))
        self.addCleanup(lambda: os.path.exists(failed) and os.remove(failed))
        read = server.read_inside
        for end in (lambda: os.replace(log, failed), lambda: os.remove(log)):
            self.queue(id=rid, status="running")
            self.put(log, "\n".join(STREAM.split("\n")[:4]) + "\n")
            at = self.ask(rid)["at"]
            self.put(log, STREAM); self.queue(id=rid, status="failed", ended=time.time())

            def ending(full, *a):
                if full == log and os.path.exists(log):
                    end()
                return read(full, *a)
            with mock.patch.object(server, "read_inside", ending):
                d = self.ask(rid, at)
            self.assertFalse(d["live"])   # the page asks no more
            if os.path.exists(failed):
                self.assertIn("one plum.", d["log"]); self.assertIsNone(self.ask(rid, d["at"])["log"])
                os.remove(failed)
            else:
                self.assertIsNone(d["log"])   # what the reader has stays

    def test_a_report_that_markdown_cannot_take_is_shown_as_it_is_written(self):
        jid = "j0123ab3"
        self.queue(id=jid, kind="job", who="worker", name="Count", status="done", ended=time.time())
        self.put(server.joblib.log_file(jid), STREAM)
        for text in ("\n".join("  " * i + "- a" for i in range(120)), "\n".join("  " * i + "- a" for i in range(500)), "[" * 16000, "`" * 4000, "\\\\`" * 5000, "|a" * 2000 + "\n" + "|-" * 2000 + "\n" + "|a\n" * 2000, "pear " * 50000):
            self.put(server.joblib.report_file(jid), text + "\n<b>The last words.\n")
            t0 = time.time()
            d = self.ask(jid)
            self.assertLess(time.time() - t0, 5, text[:20])
            self.assertIn("one plum.", d["log"]); self.assertIn("&lt;b&gt;The last words.", d["report"])

    def test_the_stream_is_read_again_only_when_it_changed(self):
        rid = "0a1b2c3d4e5e"
        self.queue(id=rid, status="running")
        none = self.ask(rid)
        self.assertIn("No events yet", none["log"]); self.assertIsNone(self.ask(rid, none["at"])["log"])   # no file yet
        log = os.path.join(server.RULE_DIR, rid + ".jsonl")
        self.put(log, STREAM)
        at = self.ask(rid, none["at"])["at"]
        with mock.patch.object(server, "read_inside", side_effect=server.read_inside) as read:   # it also reads the agent's file, for the model
            self.assertIsNone(self.ask(rid, at)["log"])
            self.assertNotIn(log, [c.args[0] for c in read.call_args_list])
            self.ask(rid)
            self.assertIn(log, [c.args[0] for c in read.call_args_list])
        os.remove(log); self.queue(id=rid, status="done", ended=time.time())   # the stream was pruned
        d = self.ask(rid, at)
        self.assertEqual((d["log"], d["live"]), (None, False))   # the page keeps what it shows
        self.assertIn("No events are kept", self.ask(rid, none["at"])["log"])

    def test_the_open_page_follows_the_run(self):
        answers = self.grow("j0123abf", 9, 11, 16)
        res = self.browse(self.get("/run/j0123abf")[1], DRIVE.replace("<script>", "<script>const ANSWERS = " + json.dumps(answers).replace("<", "\\u003c") + ";", 1))
        one, two, three = res["got"]
        self.assertEqual([x["active"] for x in res["got"]], [True, True, True])
        said = res["said"]
        self.assertTrue(said["title"].startswith("Count ·"), said)
        self.assertEqual((said["name"], said["task"], said["top"]), ("Count", "Look <b>here</b>.", 0))
        self.assertIn("plum 40 g", one["text"]); self.assertTrue(one["atEnd"])   # the reader was at the end
        self.assertEqual(len(one["open"]), 2)   # one row left as it was, one replaced: both still open
        self.assertIn("none.txt", two["text"]); self.assertEqual(len(two["open"]), 3)   # also the helper's own step
        self.assertEqual((two["top"], two["same"]), (100, True))   # the reader had scrolled up
        self.assertIn("one plum.", three["text"]); self.assertIn("done", three["head"]); self.assertIn("The report", three["report"])
        self.assertEqual((len(three["open"]), two["inner"], three["inner"]), (3, 5, 5))   # a result scrolled inside its box stays there
        self.assertEqual(res["asked"], [f"/api/run/j0123abf?at={a} run-test" for a in ("", *(x["at"] for x in answers[:3]))])   # each with what it shows and the owner's session; it stops when the run has ended

    def test_work_inspection_follows_only_an_open_run(self):
        answers = self.grow("j0123abf", 9, 11)
        page = server.shell("Work", "/", "<p>Work</p>")
        drive = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), asked = [], result = {asked};
  window.LAB_OWNER = "run-test";
  window.fetch = async (u, o) => {
    if (!u.startsWith("/api/run/")) return {ok:true, json:async () => ({})};
    asked.push([u, o.headers["X-Lab-Owner"]]);
    return {ok:true, json:async () => ANSWERS.shift()};
  };
  await sleep(500);
  S = {hosts:{}, machines:[], running:[{id:"j0123abf", kind:"job", name:"Count", who:"worker", state:"running", stop:{}}]};
  openDrawer("work"); await sleep(100);
  result.before = asked.length;
  const panel = document.querySelector(".work-inspect"), box = panel.querySelector("[data-agent]");
  panel.open = true; await sleep(100);
  const group = box.querySelector(".rv-group"), summary = group.querySelector("summary");
  result.active = group.open;
  box.style.maxHeight = "30px"; box.scrollTop = 5; renderDrawer();
  result.scroll = box.scrollTop;
  summary.click(); summary.focus(); await sleep(100); renderDrawer(); await sleep(2100);
  result.closed = !box.querySelector(".rv-group").open;
  result.focus = document.activeElement === box.querySelector(".rv-group > summary");
  result.updated = box.textContent.includes("plum 40 g");
  panel.open = false; await sleep(2300);
  document.body.insertAdjacentHTML("beforeend", "<pre id=res></pre>");
  document.getElementById("res").textContent = JSON.stringify(result);
})()</script>"""
        res = self.browse(page, drive.replace("<script>", "<script>const ANSWERS = " + json.dumps(answers).replace("<", "\\u003c") + ";", 1))
        self.assertEqual(res["asked"], [[f"/api/run/j0123abf?at={at}", "run-test"] for at in ("", answers[0]["at"])])
        self.assertEqual((res["before"], res["scroll"]), (0, 5))
        self.assertTrue(all(res[k] for k in ("active", "closed", "focus", "updated")), res)

    def test_a_page_that_lists_runs_asks_for_none(self):
        page = server.shell("A character", "/cast/x", '<ul><li class="run" data-run="r1">one run</li></ul>')
        res = self.browse(page, """<script>(async () => { const bad = [], asked = []; addEventListener("error", e => bad.push(e.message));
  window.fetch = u => { asked.push(u); return Promise.resolve({ok: true, json: async () => ({})}); };
  await new Promise(r => setTimeout(r, 5000));
  document.body.insertAdjacentHTML("beforeend", "<pre id=res></pre>"); document.getElementById("res").textContent = JSON.stringify({bad, asked: asked.filter(u => u.startsWith("/api/run/"))}); })()</script>""")
        self.assertEqual(res, dict(bad=[], asked=[]))

    def browse(self, page, drive):
        """What the script drive leaves in #res of the page, opened in a browser with app.js."""
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        base = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        page = page.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", drive + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-runview-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(page)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        return json.loads(html.unescape(m.group(1)))

    def test_an_unknown_id_or_one_with_path_characters_is_not_found(self):
        self.queue(id="../rules", status="running")
        for p in ("/run/", "/run/../rules", "/run/..%2Frules", "/run/%2e%2e%2frules.json", "/run/a%00b", "/api/run/j0000000", "/api/run/ffffffffffff"):
            self.assertEqual(self.get(p, X_Lab_Owner="run-test", Sec_Fetch_Site="same-origin")[0], 404, p)


if __name__ == "__main__":
    unittest.main()
