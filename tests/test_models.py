"""Test of the model the Writer's chat runs on: his chat is always Claude, so it is given a Claude model name only.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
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
    TMP = tempfile.mkdtemp(prefix="lab-test-models-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")

import cast  # noqa: E402
import server  # noqa: E402


class Stop(Exception):
    pass


class WriterModel(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def argv(self, family, settings):
        """The command the Writer's chat would run for a Writer of this family and these settings."""
        reg = dict(cast.registry())
        reg[server.WRITER] = dict(reg[server.WRITER], family=family, settings=settings)
        t = server.adv_new(server.WRITER)
        self.addCleanup(server.adv_change, server.WRITER, lambda d: d.update(threads=[x for x in d["threads"] if x["id"] != t["id"]]))
        server.ADV_RUNS[t["id"]] = dict(busy=True, who=server.WRITER, activity="", partial="", proc=None, since=0, stopped=False, trace=[], refused=0)
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        self.addCleanup(self.close_runs, t["id"])   # adv_run logged a running Writer and was interrupted before it could end it
        with mock.patch.object(cast, "registry", return_value=reg), mock.patch.object(server, "claude_follow", side_effect=Stop) as follow:
            with self.assertRaises(Stop):
                server.adv_run(server.WRITER, t["id"], "hello", "you")
        return follow.call_args[0][0]

    def close_runs(self, tid):
        for r in cast.log_read(server.WRITER):
            if r.get("thread") == tid and r.get("status") == "running":
                cast.log_change(server.WRITER, r["run"], lambda old: dict(old, status="done", ended=old["started"]))

    def model(self, cmd):
        return cmd[cmd.index("--model") + 1]

    def test_chatgpt_writer_gets_opus(self):
        cmd = self.argv("chatgpt", dict(model="gpt-x", effort="high"))
        self.assertEqual(self.model(cmd), "opus")
        self.assertNotIn("--effort", cmd)

    def test_claude_writer_keeps_his_model(self):
        cmd = self.argv("claude", dict(model="sonnet", effort="high"))
        self.assertEqual(self.model(cmd), "sonnet")
        self.assertIn("--effort", cmd)


if __name__ == "__main__":
    unittest.main()
