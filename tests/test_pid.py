"""Tests of pid_alive: a process id given to another program after a restart is not taken for a run of ours.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-pid-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402


class PidAlive(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def start(self, env=None):
        p = subprocess.Popen(["sleep", "30"], env=dict(os.environ, **(env or {})))
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p

    def test_stranger_is_not_ours(self):
        p = self.start()
        self.assertFalse(server.pid_alive(p.pid, "LAB_JOB=x1", since=time.time() - 3600))

    def test_own_run_is_alive(self):
        p = self.start({"LAB_JOB": "x1"})
        self.assertTrue(server.pid_alive(p.pid, "LAB_JOB=x1", since=time.time() - 1))

    def test_reaped_is_gone(self):
        p = subprocess.Popen(["true"])
        p.wait()
        self.assertFalse(server.pid_alive(p.pid, "LAB_JOB=x1", since=time.time() - 1))

    def test_without_proc(self):   # macOS: the start time and state from ps decide, also on a Linux runner
        t = 1798059600   # Wed Dec 23 21:00:00 2026 UTC
        def ask(out, code=0, since=t + 5):
            with mock.patch.object(server.os.path, "isdir", return_value=False), mock.patch("server.open", side_effect=OSError, create=True), \
                    mock.patch.object(server.subprocess, "run", return_value=subprocess.CompletedProcess([], code, stdout=out, stderr="")) as run:
                alive = server.pid_alive(os.getpid(), "LAB_JOB=x1", since=since)
            self.assertEqual(run.call_args.kwargs["env"]["TZ"], "UTC")
            return alive
        self.assertTrue(ask("S    Wed Dec 23 21:00:00 2026\n"))   # our own run
        self.assertFalse(ask("S    Wed Dec 23 21:00:00 2026\n", since=t - 3600))   # a stranger started an hour after our run
        self.assertFalse(ask("S    Wed Dec 23 21:00:00 2026\n", since=t + 3600))   # one started an hour before it
        self.assertFalse(ask("", code=1))   # ended between the two looks
        self.assertFalse(ask("Z    Wed Dec 23 21:00:00 2026\n"))   # ended and not yet collected

    def test_job_stop(self):   # a stranger that got the id is not signalled; the group of a leader that ended is
        def stop(pid):
            job = dict(id="x1", status="running", pid=pid, started=time.time() - 3600)
            with mock.patch.object(server.joblib, "find", return_value=job), mock.patch.object(server.rules, "change"), mock.patch.object(server.threading, "Thread") as th:
                self.assertIsNone(server.job_stop("x1"))
            server.JOB_STOP.pop("x1", None)
            return [c.kwargs["args"] for c in th.call_args_list if c.kwargs.get("target") is server.stop_group]
        self.assertEqual(stop(self.start().pid), [])
        p = subprocess.Popen(["true"])
        p.wait()
        self.assertEqual(stop(p.pid), [(p.pid,)])


if __name__ == "__main__":
    unittest.main()
