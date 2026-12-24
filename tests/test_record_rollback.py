"""Tests of tools/engine_run.py record(): a recording that fails takes back its own findings and nothing else.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-rollback-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import commit  # noqa: E402
import engine_run  # noqa: E402
import project  # noqa: E402

FS = [dict(title="First's finding", where="a.py:1", size="hour", results="no", what="w", fix="", copies=False)]
ANSWER = dict({k: "" for k in engine_run.REVIEW_SCHEMA["required"]}, blocking=[], to_fix=[], findings=FS,
              name="Failing review", ruling="flag", reason="r", verdict="v", effect="e", todo="t", level="result", say="s")


class FailedRecording(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"LAB_DIR": project.LAB}); env.start(); self.addCleanup(env.stop)
        self.addCleanup(lambda: commit.builder_change(lambda d: [d.pop(k, None) for k in ("rb1", "rb2")]))

    def test_other_runs_findings_kept(self):
        real = engine_run.run

        def run(argv, env=None):
            if not argv[0].endswith("work.py"):
                return real(argv, env)
            # the second recording adds its finding while the first is still going, then the first fails
            second = dict(env, LAB_RULE_RUN="rb2")
            self.assertIsNone(real([os.path.join(engine_run.TOOLS, "commit.py"), "finding", " Second's finding", "--where=b.py:2",
                                    "--size=hour", "--results=no", "--what=w"], second))
            return "work.py refused"
        with mock.patch.object(engine_run, "run", run):
            self.assertIn("Nothing was recorded.", engine_run.record("maintainability", dict(id="rb1", who="maintainability"), ANSWER))
        self.assertEqual([f["title"] for f in commit.findings_of("rb2")], ["Second's finding"])
        self.assertEqual(commit.findings_of("rb1"), [])
        self.assertNotIn("rb1", commit.builder_load())


class BadEntries(unittest.TestCase):
    def test_wrong_types_dropped_or_oldest(self):
        self.addCleanup(lambda: commit.builder_change(lambda d: [d.pop(k, None) for k in list(d) if k.startswith(("ok", "bad", "new"))]))
        with open(commit.BUILDER, "w", encoding="utf-8") as f:
            json.dump({"bad": dict(t="NOT_A_NUM"), "str": "x", "ok1": dict(t=1, findings=[]), "ok2": dict(t=2, findings=[])}, f)
        commit.builder_change(lambda d: d.update(new=dict(t=9, findings=[])))
        d = commit.builder_load()
        self.assertEqual(sorted(d), ["bad", "new", "ok1", "ok2"])
        commit.builder_change(lambda d: d.update({"new%d" % i: dict(t=10 + i, findings=[]) for i in range(38)}))
        d = commit.builder_load()
        self.assertEqual(len(d), 40)
        self.assertNotIn("bad", d); self.assertNotIn("ok1", d); self.assertIn("ok2", d)

    def test_findings_of_the_wrong_type_are_no_findings(self):   # what the commit page reads of a run: a finding is a dict with a title in words
        self.addCleanup(lambda: commit.builder_change(lambda d: [d.pop(k, None) for k in ("bad1", "bad2")]))
        keep = commit.builder_load()   # beside what the Lab of the tests holds
        with open(commit.BUILDER, "w", encoding="utf-8") as f:
            json.dump(dict(keep, bad1=dict(t=1, findings=[5, "x", {"no": "title"}, {"title": ["x"]}, dict(FS[0], size=["x"]), dict(FS[0], where=None), dict(FS[0], fix=5), dict(FS[0])]), bad2=dict(t=2, findings="x")), f)
        self.assertEqual(commit.findings_of("bad1"), FS)
        self.assertEqual(commit.findings_of("bad2"), [])
        import server
        html = server.builder_html(dict(builder_files=["a.py"], builder_run="bad1"))
        self.assertIn("First&#x27;s finding", html)
        with mock.patch.dict(os.environ, {"LAB_SENT_BY": "rule", "LAB_RULE_RUN": "bad2"}):   # a new finding is added to a run whose list was not one
            self.assertEqual(commit.add_finding(dict(FS[0])), ("bad2", 1))


if __name__ == "__main__":
    unittest.main()
