"""Tests of tools/engine_run.py: a reviewer's answer in the review schema is recorded as work.py and commit.py would.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import json
import atexit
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
    TMP = tempfile.mkdtemp(prefix="lab-test-engine-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")

import commit  # noqa: E402
import engine_run  # noqa: E402
import project  # noqa: E402
import work  # noqa: E402

ITEM = dict(id="r1", who="referee", page="experiments/engine-test/index.md")


def answer(**kw):
    a = {k: "" for k in engine_run.REVIEW_SCHEMA["required"]}
    a.update(blocking=[], to_fix=[], findings=[])
    a.update(name="Engine review", ruling="not yet", reason="The bars have no numbers.", verdict="Fix the bars first.",
             effect="The bars name no number, so the result cannot be judged.", todo="Give each bar a number.", level="result",
             blocking=["Each bar needs a number."], say="Not yet: the bars need numbers.", report_file="reviews/engine-test.md", report="# Engine review\n\nThe bars.\n")
    a.update(kw)
    return a


class RecordAnswer(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"LAB_DIR": project.LAB, "LAB_SENT_BY": "rule", "LAB_RULE_RUN": "r1"}); env.start(); self.addCleanup(env.stop)
        self.kept = {p: open(p, "rb").read() for p in self.state()}
        self.addCleanup(self.restore)
        self.report = os.path.join(project.PAGES, "reviews", "engine-test.md")
        self.addCleanup(lambda: os.path.exists(self.report) and os.remove(self.report))

    def state(self):
        return [os.path.join(d, f) for d, _, fs in os.walk(project.STATE) for f in fs]

    def restore(self):   # the Lab is shared with the other test modules: every file of its state as it was
        for p in self.state():
            if p not in self.kept:
                os.remove(p)
        for p, b in self.kept.items():
            with open(p, "wb") as f:
                f.write(b)

    def entry(self, name="Engine review"):
        return next((w for w in work.load() if w["name"] == name and w.get("rule_run") == "r1"), None)

    def test_not_yet_recorded(self):
        self.assertIsNone(engine_run.record("referee", ITEM, answer()))
        w = self.entry()
        self.assertEqual((w["ruling"], w["status"], w["blocking"], w["link"]), ("not yet", "done", ["Each bar needs a number."], "/reviews/engine-test.md"))
        self.assertEqual(open(self.report, encoding="utf-8").read(), "# Engine review\n\nThe bars.\n")

    def files(self):   # every file of the pages and the state, with its bytes: a refused answer leaves them as they were
        return {os.path.join(d, f): open(os.path.join(d, f), "rb").read() for top in (project.PAGES, project.STATE) for d, _, fs in os.walk(top) for f in fs}

    def refused(self, cid, item, a):
        before = self.files()
        err = engine_run.record(cid, item, a)
        self.assertIsInstance(err, str)
        self.assertEqual(self.files(), before)

    def test_answer_checked_whole(self):
        f = dict(title="t", where="a.py:1", size="hour", results="no", what="w", fix="", copies=False)

        def b(**kw):   # a Builder's answer that would be recorded, but for kw
            return answer(**dict(dict(ruling="flag", blocking=[]), **kw))
        for bad in ([], dict(b(), extra=""), dict(b(), report=7), b(report_file=None), b(blocking="fix"), b(level="high"),
                    b(findings=[dict(f, copies="false")]), b(findings=[{k: v for k, v in f.items() if k != "where"}]),
                    b(findings=[f] * (engine_run.MAX_ITEMS + 1)), b(say="x" * (engine_run.MAX_TEXT + 1)), b(report="x" * (engine_run.MAX_REPORT + 1)),
                    b(report_file=""), b(report=""), b(say="a\0b"), b(reason="a\x1bb"), b(name="   "), b(findings=[dict(f, title="   ")]), b(findings=[dict(f, what="")]),
                    b(ruling=""), b(ruling="not yet"), b(ruling="flag", to_fix=["x"]), b(effect="")):
            with self.subTest(bad=str(bad)[:80]):
                self.refused("maintainability", ITEM, bad)
        with self.subTest("findings of another than the Builder"):
            self.refused("referee", ITEM, answer(findings=[f]))
        with self.subTest("the Judge without a ruling"):
            self.refused("referee", ITEM, answer(ruling="", blocking=[]))
        with self.subTest("another reviewer without a ruling"):
            self.refused("speed", ITEM, answer(ruling="", blocking=[]))
        with self.subTest("a ruling of the Judge from another"):
            self.refused("speed", ITEM, answer())
        with self.subTest("\"may launch\" with a blocking point"):
            self.refused("referee", ITEM, answer(ruling="may launch"))

    def test_report_only_new_in_reviews_or_experiment(self):
        old = os.path.join(project.PAGES, "reviews", "engine-old.md")
        with open(old, "w", encoding="utf-8") as f:
            f.write("old\n")
        self.addCleanup(os.remove, old)
        os.symlink(old, os.path.join(project.PAGES, "reviews", "engine-link.md")); self.addCleanup(os.remove, os.path.join(project.PAGES, "reviews", "engine-link.md"))
        for rel in ("../outside.md", ITEM["page"], "experiments/engine-test/sub/a.md", "experiments/other/a.md", "reviews/briefs/referee.md", "reviews/index.md", "experiments/engine-test/short.md",
                    "reviews/engine-old.md", "reviews/engine-link.md", "reviews/engine-link.md/", "reviews/.md", "reviews/a\n.md", "reviews/a\0.md",
                    os.path.join(project.PAGES, "reviews", "abs.md"), "findings/f.md", "reviews/a.txt"):
            with self.subTest(rel=rel):
                self.refused("referee", ITEM, answer(report_file=rel))
        with self.subTest("experiments/<folder> only for an experiment page"):
            self.refused("referee", dict(ITEM, page="open-items.md"), answer(report_file="experiments/engine-test/a.md"))
        with self.subTest("a case variant of a file that is there"):   # the same file where names ignore case, so refused everywhere
            ino = os.stat(old).st_ino
            self.refused("referee", ITEM, answer(report_file="reviews/ENGINE-OLD.md", blocking=[]))
            self.assertEqual(os.stat(old).st_ino, ino)
        with self.subTest("a Builder's report that is there"):
            self.refused("maintainability", ITEM, answer(report_file="reviews/engine-old.md", ruling="flag", blocking=[],
                                                         findings=[dict(title="t", where="a.py:1", size="hour", results="no", what="w", fix="", copies=False)]))

    def test_tools_run_as_the_rule_run(self):
        self.refused("referee", dict(ITEM, id=None), answer())
        with mock.patch.dict(os.environ, {"LAB_RULE_RUN": "other", "LAB_SUMMON": "referee", "LAB_TURN": "t9"}):
            del os.environ["LAB_SENT_BY"]
            self.assertIsNone(engine_run.record("referee", ITEM, answer(name="Env review")))
        w = self.entry("Env review")
        self.assertEqual((w["sent_by"], w.get("turn")), ("rule", None))

    def test_work_refusal_returned(self):
        fs = [dict(title="t", where="a.py:1", size="hour", results="no", what="w", fix="", copies=False)]
        # with 40 runs in the history the finding pushes the oldest out: the refusal puts the history back byte for byte
        commit.builder_change(lambda d: d.update({"old%d" % i: dict(t=i + 1, findings=[]) for i in range(40)}))
        real = engine_run.run
        with mock.patch.object(engine_run, "run", lambda argv, env=None: "work.py refused" if argv[0].endswith("work.py") else real(argv, env)):
            for _ in range(2):   # a refusal leaves nothing behind, so a retry adds nothing twice
                before = self.files()
                err = engine_run.record("maintainability", ITEM, answer(name="Refused review", ruling="flag", blocking=[], findings=fs))
                self.assertIn("Nothing was recorded.", err)
                self.assertEqual(self.files(), before)
                self.assertIsNone(self.entry("Refused review"))

    def test_log_missing_returned(self):
        if os.geteuid() == 0:
            self.skipTest("root writes into a read-only folder")
        log = os.path.join(project.STATE, "log")
        os.makedirs(log, exist_ok=True); os.chmod(log, 0o555); self.addCleanup(os.chmod, log, 0o755)
        self.assertIn("permanent log was not written", engine_run.record("referee", ITEM, answer(name="Unlogged review")))
        self.assertEqual(self.entry("Unlogged review")["status"], "done")

    def test_findings_under_run(self):
        fs = [dict(title="-x looks like a flag", where="src/a.py:3", size="hour", results="yes", what="A copy of b.", fix="", copies=True),
              dict(title="Second", where="src/b.py:9", size="large", results="no", what="Slow loop.", fix="Vectorize it.", copies=False)]
        self.addCleanup(lambda: commit.builder_change(lambda d: d.pop("r1", None)))
        self.assertIsNone(engine_run.record("maintainability", ITEM, answer(name="Builder review", ruling="flag", blocking=[], findings=fs,
                                                                            report_file="", report="")))
        got = commit.findings_of("r1")
        self.assertEqual([(f["title"], f["results"], f["fix"], f["copies"]) for f in got],
                         [("-x looks like a flag", True, None, True), ("Second", False, "Vectorize it.", False)])


if __name__ == "__main__":
    unittest.main()
