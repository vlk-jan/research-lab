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
        if not os.path.isdir("/proc"):
            try:
                subprocess.run(["ps", "-o", "state=,lstart=", "-p", str(p.pid)], capture_output=True, timeout=5)
            except PermissionError:
                self.skipTest("the sandbox denies ps and this host has no /proc")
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

    def test_three_answers(self):   # ended, ours, or not known: only a certain end is an end, and only a certain one of ours is signalled
        p = self.start()
        with mock.patch("server.open", side_effect=OSError, create=True):
            for err in (PermissionError("ps"), subprocess.TimeoutExpired("ps", 5)):
                with mock.patch.object(server.subprocess, "run", side_effect=err):
                    self.assertIsNone(server.pid_state(p.pid, "LAB_JOB=x1", since=time.time())); self.assertFalse(server.pid_alive(p.pid, "LAB_JOB=x1", since=time.time()))
            for out in ("", "no time\n"):   # ps was refused, or wrote something else
                with mock.patch.object(server.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, stdout=out, stderr="not permitted")):
                    self.assertIsNone(server.pid_state(p.pid, "LAB_JOB=x1", since=time.time()))
        with mock.patch.object(server.os, "kill", side_effect=PermissionError):   # another account's now, as a command run through sudo
            self.assertIsNone(server.pid_state(p.pid, "LAB_JOB=x1", since=time.time())); self.assertFalse(server.pid_alive(p.pid))
        self.assertIsNone(server.pid_state(p.pid, "LAB_JOB=x1"))   # neither its mark nor its start is known
        with mock.patch.object(server.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout="S    Wed Dec 23 21:00:00 2026\n")):
            self.assertIs(server.pid_state(p.pid, "LAB_JOB=x1", since=1798059600 - 3600), False)   # the id was reused
        for bad in (None, 0, -1, True, "x"):
            self.assertIsNone(server.pid_state(bad))
        p.kill(); p.wait()
        self.assertIs(server.pid_state(p.pid, "LAB_JOB=x1", since=time.time()), False)

    def test_run_taken_up_again_ends_only_for_certain(self):
        item = dict(id="taken1", who="maintainability", request="Review x.", because="a test", page=None, pid=4242, started=time.time(), limit_s=120)

        def follow(looks, item=item, **clock):   # what each look at its process says, the last one again and again; (looks made, how it was closed, what was signalled)
            seen, now = [], [time.time()]

            def look(*a):
                seen.append(looks[min(len(seen), len(looks) - 1)])
                if isinstance(seen[-1], Exception):
                    raise seen[-1]
                return seen[-1]
            with mock.patch.object(server, "pid_state", side_effect=look), mock.patch.object(server, "stop_group") as stop, mock.patch.object(server, "rule_close") as close, \
                    mock.patch.object(server.time, "sleep", lambda s: now.__setitem__(0, now[0] + s)), mock.patch.object(server.time, "time", lambda: now[0]), \
                    mock.patch.object(server, "rule_notes", return_value=clock.get("notes")), mock.patch.object(server, "guard_notes", return_value=(False, [])), \
                    mock.patch.object(server, "read_text", return_value='{"type":"system","subtype":"init","mcp_servers":[]}\n{"type":"assistant"}' if clock.get("notes") else ""):
                server.rule_follow(item, adopt=True)
            close.assert_called_once()
            return len(seen), close.call_args.args, [c.args for c in stop.call_args_list]
        n, (_, _, _, timeout, err), stopped = follow([None, None, True, False])
        self.assertEqual((n, timeout, err, stopped), (4, False, None, []))   # asked again, not signalled
        n, args, stopped = follow([None])   # never known: its limit and a minute more, then closed as out of time, which starts no second one
        self.assertGreater(n, 170); self.assertEqual((args[3], stopped), (True, []))
        self.assertEqual(follow([None] * 125 + [True])[2], [])   # a start time alone cannot authorize a signal after restart
        n, args, stopped = follow([None, None, True], notes="notes.jsonl")   # a missing guard invalidates the run without signalling an unverified process
        self.assertEqual((n, stopped), (3, [])); self.assertIn("could not be switched on", args[4])
        self.assertTrue(follow([OSError("look")])[1][0].get("no_retry"))   # it may still run

    @unittest.skipUnless(os.path.isdir("/proc/self"), "Linux only")
    def test_without_its_mark_a_process_is_not_known(self):
        p = self.start()
        self.assertIsNone(server.pid_state(p.pid, "LAB_JOB=x1", since=time.time()))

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
