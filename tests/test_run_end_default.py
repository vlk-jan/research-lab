"""Tests of how a start command's exit ends its run: it does by default, `--detaches` says it does not.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no Claude Code is started)
"""
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "app"))
sys.path.insert(0, os.path.join(APP, "tests"))   # its sibling, also under `python -m unittest tests.test_run_end_default`

import test_judge_first as J  # noqa: E402  its Lab (or the one made before it), its page and the tool's way of running
import server  # noqa: E402

X, NAME = J.X, J.NAME


class RunEndDefault(J.Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude

    def tool(self, *args):
        return subprocess.run([sys.executable, os.path.join(J.APP, "tools", "experiment.py")] + list(args), capture_output=True, text=True, env=dict(os.environ, LAB_DIR=J.LAB))

    def until_exit(self):
        return X.load()[NAME]["ready"]["until_exit"]

    def declare(self, *args):
        r = self.tool("ready", NAME, "--where", "dasenka", "--minutes", "10", *args)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_exit_ends_the_run_by_default(self):
        self.declare("--", "echo", "run")
        self.assertIs(self.until_exit(), True)

    def test_detaches_keeps_the_end_by_hand(self):
        self.declare("--detaches", "--", "echo", "run")
        self.assertIs(self.until_exit(), False)

    def test_again_keeps_what_was_stored(self):
        J.ready()   # written before the default changed: False
        X.change(lambda d: d[NAME]["ready"].update(until_exit=False, done=False))
        self.assertEqual(self.tool("ready", NAME, "--again").returncode, 0)
        self.assertIs(self.until_exit(), False)
        self.assertEqual(self.tool("ready", NAME, "--again", "--until-exit").returncode, 0)
        self.assertIs(self.until_exit(), True)

    def test_relaunch_is_declared_with_the_default(self):
        self.ruled_may_launch()
        X.change(lambda d: d[NAME].update(launch=dict(X.status(NAME)["marks"], t=time.time() - 60, where="dasenka", minutes=10, by="lab", until_exit=False)))
        r = self.tool("relaunch", NAME, "--", "echo", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIs(self.until_exit(), True)
        r = self.tool("relaunch", NAME, "--detaches", "--", "echo", "run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIs(self.until_exit(), False)

    def test_exit_of_a_command_with_no_job_ends_and_scores(self):
        self.declare("--", "echo", "run")
        put = mock.MagicMock()
        X.change(lambda d: d[NAME].update(launch=dict(t=time.time() - 60, where="dasenka", by="lab", pid=4242, until_exit=self.until_exit())))
        with mock.patch.object(server.experiment.rules, "put", put), mock.patch.object(server, "news_add"):
            server.exp_exited(NAME, 0)
        self.assertTrue(X.load()[NAME].get("ended"))
        self.assertEqual(sum(c.args[1] == X.RULE_ENDED for c in put.call_args_list), 1)


if __name__ == "__main__":
    unittest.main()
