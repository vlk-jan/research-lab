"""Tests that the list of background work (workItems in app.js) also shows a Hand or a rule run that never called work.py,
once, and not twice when it did.

    python3 -m unittest discover -s tests        (from the top of the app; needs node, no model is called)
"""
import json
import os
import shutil
import subprocess
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = shutil.which("node")
with open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8") as f:
    JS = f.read()
WORK = JS[JS.index("function workItems"):JS.index("// The cast as characters")]
ITEM = JS[JS.index("function item(w)"):JS.index("function workDetail")]


def live(running, agents=()):
    if not NODE:
        raise unittest.SkipTest("node is not installed: what app.js builds was not run")
    code = ("const machines = () => [], hms = s => 0, ago = t => 'x ago', CAST = {worker: {name: 'W'}};\n"
            f"const S = {{hosts: {{}}, agents: {json.dumps(list(agents))}, running: {json.dumps(running)}}};\n"
            + WORK + "\nconsole.log(JSON.stringify(workItems().live));")
    return json.loads(subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout)


JOB = {"kind": "job", "id": "j1", "who": "worker", "name": "Plot it", "state": "running", "since": 1.0e9}
RULE = {"kind": "rule", "id": "r1", "who": "worker", "state": "running"}


class WorkDrawer(unittest.TestCase):
    def test_a_running_job_that_never_called_work_py_is_listed(self):
        rows = live([JOB])
        self.assertEqual([(r["kind"], r["status"], r["name"]) for r in rows], [("agent", "running", "Plot it")])

    def test_a_job_with_a_work_entry_is_listed_once(self):
        rows = live([JOB], [{"job": "j1", "status": "running", "name": "Plotting", "kind": "agent"}])
        self.assertEqual([r["name"] for r in rows], ["Plotting"])

    def test_a_rule_run_is_listed_once_with_or_without_an_entry(self):
        self.assertEqual(len(live([RULE])), 1)
        self.assertEqual(len(live([RULE], [{"rule_run": "r1", "status": "running", "name": "n"}])), 1)

    def test_other_states_and_kinds_are_not_added(self):
        rows = [dict(JOB, state="waiting")] + [dict(JOB, kind=k) for k in ("chat", "advisor", "experiment", "voice", "work")]
        self.assertEqual(live(rows), [])

    def test_an_older_server_without_the_list(self):
        self.assertEqual(live(None), [])
        self.assertEqual(live([]), [])

    def test_a_name_stays_data_and_item_escapes_it(self):
        self.assertEqual(live([dict(JOB, name="<b>x</b>")])[0]["name"], "<b>x</b>")
        self.assertIn("esc(w.name)", ITEM)


if __name__ == "__main__":
    unittest.main()
