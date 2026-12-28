"""Tests of the log row of an advisor's run: a consultation says that it is one and who asked, and it stays out of the
reviews of every page.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The turn itself (claude_follow) is stood in for.
"""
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
    TMP = tempfile.mkdtemp(prefix="lab-test-consult-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import experiment  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

WHO = "proof"


class ConsultRow(unittest.TestCase):
    def setUp(self):
        files = (server.adv_file(WHO), cast.log_path(WHO))
        kept = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in files}

        def put_back():
            for p, text in kept.items():
                if text is not None:
                    cast.write_atomic(p, text)
                elif os.path.exists(p):
                    os.remove(p)
        self.addCleanup(put_back)
        got = dict(answer="hello", err=None, model="claude-fake-1", tin=10, tout=5, cost=0.25)
        for p in (mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}),   # no real claude
                  mock.patch.object(server, "claude_follow", return_value=got)):
            p.start(); self.addCleanup(p.stop)

    def run_once(self, kind, by, consult=None):
        """One run of the advisor; the rows of the log that it added."""
        had = {r["run"] for r in cast.log_read(WHO)}
        t = server.adv_new(WHO, "a test", kind=kind, by=None if by == "you" else by)
        server.ADV_RUNS[t["id"]] = dict(busy=True, who=WHO, activity="", partial="", proc=None, since=0, stopped=False, trace=[], refused=0,
                                          consult=kind == "consult" if consult is None else consult)   # as adv_start marks a question of ask.py
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        server.adv_run(WHO, t["id"], "Is this right?", by)
        return [r for r in cast.log_read(WHO) if r["run"] not in had]

    def test_a_consultation_says_why_and_who(self):
        [r] = self.run_once("consult", "archmage")
        self.assertEqual((r["because"], r["sent_by"], r["asked_by"]), ("a consultation through ask.py", "archmage", "archmage"))
        self.assertEqual(r["cost_usd"], 0.25)
        self.assertIsNone(r["page"])
        [r] = self.run_once("consult", "terminal")   # not one who sends work: only asked_by names it
        self.assertEqual((r["sent_by"], r["asked_by"]), (None, "terminal"))

    def test_it_is_not_a_review_of_a_page(self):
        name = "zz-consult"
        folder = os.path.join(server.PAGES, "experiments", name)
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder)
        page = f"experiments/{name}/index.md"
        cast.write_atomic(os.path.join(server.PAGES, page), "# A test\n\nWith a formula \\(x\\).\n")

        def cells():
            st = experiment.status(name)
            return experiment.reviews(page), server.sr_reviews(name, st, cast.registry())
        before = cells()
        self.run_once("consult", "archmage")
        self.assertEqual(cells(), before)

    def test_a_run_that_breaks_off_is_closed_as_failed(self):
        had = {r["run"] for r in cast.log_read(WHO)}
        for broken in ("claude_follow", "guard_notes"):   # while the advisor works, and after his answer
            t = server.adv_new(WHO, "a test", kind="consult", by="archmage")
            server.ADV_RUNS[t["id"]] = dict(busy=True, who=WHO, activity="", partial="", proc=None, since=0, stopped=False, trace=[], refused=0, consult=True)
            self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
            with mock.patch.object(server, broken, side_effect=RuntimeError("it broke")):
                server.adv_turn(WHO, t["id"], "Is this right?", "archmage")
            [r] = [r for r in cast.log_read(WHO) if r["run"] not in had]
            had.add(r["run"])
            self.assertEqual((r["status"], bool(r["ended"]), r["asked_by"]), ("failed", True, "archmage"))
            self.assertIn("it broke", r["result"])
            self.assertFalse(server.adv_busy(t["id"]))

    def test_a_run_that_breaks_off_after_the_answer_is_closed_before_it_is_free(self):
        real_log, real_change, seen = cast.log_change, server.adv_change, []

        def follow(cmd, env, run, *a):   # as the real one leaves the run when Claude Code has ended
            run["turn"] = None
            return dict(answer="hello", err=None, model="claude-fake-1", tin=1, tout=1, cost=0.1)
        for lost in (False, True):   # with the thread kept, and with a thread that cannot be written either
            t = server.adv_new(WHO, "a test")
            run = server.ADV_RUNS[t["id"]] = dict(busy=True, who=WHO, activity="", partial="", proc=None, since=0, stopped=False, trace=[], refused=0, consult=False)
            self.addCleanup(server.ADV_RUNS.pop, t["id"], None)

            def change(cid, fn, tid=t["id"]):
                if lost and server.adv_thread(server.adv_state(cid), tid)["chat"]:   # the message is there, what follows it is not written
                    raise OSError("disk full")
                return real_change(cid, fn)
            with mock.patch.object(server, "claude_follow", side_effect=follow), mock.patch.object(server, "guard_notes", side_effect=RuntimeError("it broke")), \
                    mock.patch.object(server, "adv_change", change), mock.patch.object(cast, "log_change", side_effect=lambda *a, **k: (seen.append(run["busy"]), real_log(*a, **k))[1]):
                server.adv_turn(WHO, t["id"], "Is this right?", "you")
            r = cast.log_read(WHO)[-1]
            self.assertEqual((r["thread"], r["status"], bool(r["ended"])), (t["id"], "failed", True))
            self.assertIn("it broke", r["result"])
            self.assertEqual((run["busy"], seen[-1]), (False, True))   # its place is free only when its row is closed

    def test_a_chat_of_the_owner(self):
        [r] = self.run_once("owner", "you")
        self.assertEqual((r["because"], r["sent_by"]), ("a chat with the owner", None))
        [r] = self.run_once("consult", "you", consult=False)   # the owner writes on in a consultation's thread
        self.assertEqual((r["because"], r["sent_by"]), ("a chat with the owner", None))


if __name__ == "__main__":
    unittest.main()
