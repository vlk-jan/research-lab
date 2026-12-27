"""Tests of the project's .venv on PATH: an experiment start command gets it, no other program the Lab starts does.

    python3 -m unittest discover -s tests        (from the top of the app; nothing is started)
"""
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

import test_judge_first as J   # its Lab and its way of getting a start command approved

APP = J.APP
sys.path.insert(0, os.path.join(APP, "app"))
import project  # noqa: E402
import server  # noqa: E402

VENV = os.path.join(project.ROOT, ".venv")


def make(where=VENV):
    os.makedirs(os.path.join(where, "bin"))
    open(os.path.join(where, "pyvenv.cfg"), "w").close()
    for name in ("python", "python3"):
        os.symlink(sys.executable, os.path.join(where, "bin", name))   # a link to an interpreter outside, as venv makes it


class Venv(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.clean)
        self.clean()

    def clean(self):
        if os.path.islink(VENV):
            os.remove(VENV)
        else:
            shutil.rmtree(VENV, ignore_errors=True)

    def test_the_experiment_environment_has_the_venv_first(self):
        make()
        env = server.child_env(True)
        self.assertEqual(env["PATH"].split(os.pathsep)[0], os.path.join(VENV, "bin"))
        self.assertEqual(env["VIRTUAL_ENV"], VENV)

    def test_every_other_environment_is_as_before(self):
        make()
        env = server.child_env()
        self.assertNotIn(os.path.join(VENV, "bin"), env["PATH"].split(os.pathsep))
        self.assertNotEqual(env.get("VIRTUAL_ENV"), VENV)
        self.assertNotIn(os.path.join(VENV, "bin"), os.path.dirname(server.stable_python()))
        self.assertNotIn(VENV, shutil.which("python3", path=env["PATH"]) or "")

    def test_a_linked_or_missing_venv_is_ignored(self):
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside, True)
        for build in (lambda: None, lambda: (make(outside), os.symlink(outside, VENV)),
                      lambda: (os.makedirs(VENV), make(os.path.join(outside, "x")), os.symlink(os.path.join(outside, "x", "bin"), os.path.join(VENV, "bin"))),
                      lambda: os.makedirs(os.path.join(VENV, "bin")),   # none, folder linked out, bin linked out, no python
                      lambda: (make(), os.remove(os.path.join(VENV, "bin", "python")), os.makedirs(os.path.join(VENV, "bin", "python"))),   # python a folder
                      lambda: (make(), os.remove(os.path.join(VENV, "pyvenv.cfg"))),   # not made by venv
                      lambda: (make(), os.remove(os.path.join(VENV, "bin", "python")), os.mkfifo(os.path.join(VENV, "bin", "python"), 0o755))):   # not a file
            self.clean()
            build()
            env = server.child_env(True)
            self.assertNotIn(os.path.join(VENV, "bin"), env["PATH"].split(os.pathsep))
            self.assertNotEqual(env.get("VIRTUAL_ENV"), VENV)

    def test_a_python_that_is_no_interpreter_outside_is_ignored(self):
        inner = os.path.join(project.ROOT, "invented-python3"); self.addCleanup(lambda: os.path.lexists(inner) and os.remove(inner))
        for name in ("python", "python3"):
            f = os.path.join(VENV, "bin", name)
            for put in (lambda f=f: open(f, "w").write("#!/bin/sh\ntrue\n"), lambda f=f: shutil.copy(sys.executable, f),   # a script, a program that lies in the venv
                        lambda f=f: (shutil.copy(sys.executable, inner), os.symlink(inner, f)), lambda f=f: os.symlink("/bin/sh", f)):   # a link into the project, to another program
                self.clean(); make()
                os.remove(f); put()
                if not os.path.islink(f):
                    os.chmod(f, 0o755)
                self.assertNotEqual(server.child_env(True).get("VIRTUAL_ENV"), VENV)
        self.clean(); make()
        py = os.path.join(VENV, "bin", "python")
        self.assertEqual(J.X.versions([])[2], py)
        os.remove(py); shutil.copy(sys.executable, py)
        self.assertNotEqual(J.X.versions([])[2], py)   # the record of a launch asks no such program either

    def test_a_venv_of_another_account_is_ignored(self):
        make()
        with mock.patch.object(server.guard_module().os, "getuid", return_value=os.getuid() + 1):
            self.assertNotEqual(server.child_env(True).get("VIRTUAL_ENV"), VENV)
        self.assertEqual(server.child_env(True).get("VIRTUAL_ENV"), VENV)


class Start(J.Base):
    def setUp(self):
        super().setUp()
        server.EXP_PROCS.pop(J.NAME, None)
        self.addCleanup(Venv.clean, self)
        self.runs, self.argv = [], []
        real = server.subprocess.Popen

        def start(*a, **k):
            if k.get("start_new_session"):
                self.runs.append(k.get("env")); self.argv.append(a[0])
                return mock.Mock(pid=4242, wait=lambda: time.sleep(3600))
            return real(*a, **k)
        p = mock.patch.object(server.subprocess, "Popen", side_effect=start); p.start(); self.addCleanup(p.stop)

    def test_the_start_command_runs_with_the_venv(self):
        Venv.clean(self)
        make()
        self.ruled_may_launch()
        self.assertIsNone(J.X.approve(J.NAME))
        self.assertTrue(server.lab_launch(J.NAME))
        env = [e for e in self.runs if e and e.get("LAB_EXPERIMENT")][-1]
        self.assertEqual(env["PATH"].split(os.pathsep)[0], os.path.join(VENV, "bin"))
        self.assertEqual(env["VIRTUAL_ENV"], VENV)

    def test_one_string_runs_in_the_shell_by_its_path(self):
        make()
        J.ready(argv=("echo run",)); J.judge("may launch"); J.X.settle(J.NAME)
        self.assertIsNone(J.X.approve(J.NAME))
        self.assertTrue(server.lab_launch(J.NAME))
        self.assertEqual(self.argv[-1], ["/bin/bash", "-c", "echo run"])   # a bash in .venv/bin, first on its PATH, is not it


if __name__ == "__main__":
    unittest.main()
