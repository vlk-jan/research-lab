"""Tests of the project's .venv on PATH: an experiment start command gets it, no other program the Lab starts does, and
no program the Lab starts finds one by name in another folder of the project.

    python3 -m unittest discover -s tests        (from the top of the app; nothing is started)
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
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

    def shell_python(self, profile, role, platform="darwin", excluded=()):
        with tempfile.TemporaryDirectory() as tmp:
            settings, envfile = os.path.join(tmp, "settings.json"), os.path.join(tmp, "env.sh")
            with open(settings, "w", encoding="utf-8") as f:
                json.dump(dict(sandbox=dict(enabled=True, excludedCommands=list(excluded))), f)
            with mock.patch.object(server.castlib, "USER_SETTINGS", settings), mock.patch.object(sys, "platform", platform), \
                    mock.patch.object(server, "stable_python", return_value=sys.executable), \
                    mock.patch.dict(server.SANDBOX_WORKED, ok=False), mock.patch.object(server, "sandbox_missing", return_value="no sandbox"):   # "linux" here has none, whatever this machine or an earlier test found
                cmd, notes = server.arch_guard("a1b2", profile, role)
            self.addCleanup(server.drop_notes, notes)
            with open(cmd[cmd.index("--settings") + 1], encoding="utf-8") as f:
                config = json.load(f)
            if role and platform == "darwin":
                self.assertIn(VENV, config["sandbox"]["filesystem"]["denyWrite"])
            hook = config["hooks"]["SessionStart"][0]["hooks"][0]["command"]
            env = dict(server.child_env(), CLAUDE_ENV_FILE=envfile)
            self.assertNotIn(VENV, env["PATH"])
            subprocess.run(["/bin/bash", "-c", hook], input='{"hook_event_name":"SessionStart"}', text=True, env=env, check=True)
            return subprocess.check_output(["/bin/bash", "-c", 'if test -f "$1"; then . "$1"; fi; command -v python3', "test", envfile],
                                           text=True, env=env).strip()

    def test_protected_mac_shells(self):
        make()
        for profile in ("reader", "steward", "librarian", "open"):
            with self.subTest(profile=profile):
                self.assertEqual(self.shell_python(profile, "reader"), os.path.join(VENV, "bin", "python3"))
        self.assertEqual(self.shell_python("open", "hand"), os.path.join(VENV, "bin", "python3"))

    def test_shared_turn_exclusions_and_other_platforms(self):
        make()
        for profile, role, platform, excluded in (
            ("archmage", "hand", "darwin", []), ("reader", None, "darwin", []), ("reader", "reader", "linux", []),
            ("reader", "reader", "darwin", ["/usr/bin/env"]), ("open", "hand", "darwin", ["exampletool *"]),
        ):
            with self.subTest(profile=profile, role=role, platform=platform, excluded=excluded):
                self.assertNotIn(VENV, self.shell_python(profile, role, platform, excluded))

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


class Inside(unittest.TestCase):
    """The Lab started with another environment of the project activated."""
    def setUp(self):
        self.addCleanup(Venv.clean, self)
        Venv.clean(self)
        self.dev = os.path.join(project.ROOT, "envs", "dev")
        self.assertFalse(os.path.lexists(os.path.dirname(self.dev)))
        self.addCleanup(shutil.rmtree, os.path.dirname(self.dev), True)
        self.out = os.path.realpath(tempfile.mkdtemp(prefix="lab-test-outside-")); self.addCleanup(shutil.rmtree, self.out, True)
        self.bin, self.other = os.path.join(self.dev, "bin"), os.path.join(self.out, "bin")
        for d, says in ((self.bin, "inside"), (self.other, "outside")):
            os.makedirs(d)
            for name in ("claude", "tool"):
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    f.write(f"""#!/bin/sh\necho '{{"type": "result", "is_error": false, "result": "{says}"}}'\n""")
                os.chmod(f.name, 0o755)
        self.path(self.bin, self.other, "/usr/bin", "/bin")
        os.environ["VIRTUAL_ENV"] = self.dev

    def path(self, *dirs):
        p = mock.patch.dict(os.environ, {"PATH": os.pathsep.join(dirs)}); p.start(); self.addCleanup(p.stop)

    def dirs(self, venv=False):
        return server.child_env(venv)["PATH"].split(os.pathsep)

    def test_a_run_starts_the_program_outside(self):
        got = server.claude_follow(["claude", "-p", "hi"], server.child_env(), dict(partial=""), server.Trace("t", time.time()), None, "UNARMED")
        self.assertEqual((got["err"], got["answer"]), (None, "outside"))
        self.assertNotIn("VIRTUAL_ENV", server.child_env())

    def test_a_start_command_finds_the_venv_and_nothing_else_of_the_project(self):
        make()
        for first in ((), (os.path.join(VENV, "bin"),)):   # also with .venv itself activated
            self.path(*first, self.bin, self.other, "/usr/bin", "/bin")
            self.assertEqual(self.dirs(True), [os.path.join(VENV, "bin"), self.other, "/usr/bin", "/bin"])
            self.assertEqual(self.dirs(), [self.other, "/usr/bin", "/bin"])
        self.assertIn("outside", subprocess.run(["tool"], env=server.child_env(True), capture_output=True, text=True).stdout)

    def test_a_link_a_relative_and_an_empty_entry_count_as_inside(self):
        to, away = os.path.join(self.out, "to"), os.path.join(self.dev, "away")
        os.symlink(self.dev, to); os.symlink(self.other, away)   # a link into the project, and one in it that an agent can point elsewhere
        for d in (os.path.join(to, "bin"), away, os.path.join(to, "away", "tools"), project.ROOT, self.bin + os.sep, os.path.join(self.other, "..", "to", "bin"), os.path.join("envs", "dev", "bin"), ".", "", os.path.join(self.dev, "not-yet")):
            with self.subTest(entry=d):
                self.path(d, self.other, "/usr/bin")
                self.assertEqual(self.dirs(), [self.other, "/usr/bin"])
        self.path(self.bin)   # nothing is left: an empty PATH would mean the folder a program starts in
        self.assertEqual(self.dirs(), os.defpath.split(os.pathsep))

    def test_an_environment_outside_the_project_stays(self):
        beside = project.ROOT + "-env"   # not a folder in the project, though its name begins the same
        for env in (self.out, beside):
            with mock.patch.dict(os.environ, {"PATH": os.path.join(env, "bin") + os.pathsep + "/usr/bin", "VIRTUAL_ENV": env}):
                self.assertEqual(self.dirs(), [os.path.join(env, "bin"), "/usr/bin"])
                self.assertEqual(server.child_env()["VIRTUAL_ENV"], env)

    def start(self):
        """What the start of the server prints, stopped before it listens."""
        with mock.patch.object(server, "ThreadingHTTPServer", side_effect=OSError("not listening in a test")), mock.patch.object(server.castlib, "KEY", None), \
                contextlib.redirect_stdout(io.StringIO()) as said, self.assertRaises(OSError):
            server.serve(1)
        return said.getvalue()

    def test_the_start_of_the_server_names_what_it_left_out(self):
        said = self.start()
        self.assertEqual(said.count(self.bin), 1, said)
        self.assertNotIn(self.other, said)
        self.assertEqual(shutil.which("tool"), os.path.join(self.other, "tool"))   # what the server itself starts by name: git, ssh, codex
        self.assertNotIn("VIRTUAL_ENV", os.environ)
        self.assertNotIn("PATH", self.start())   # nothing of the project is left on it


class Start(J.Base):
    def setUp(self):
        super().setUp()
        server.EXP_PROCS.pop(J.NAME, None)
        self.addCleanup(server.EXP_PROCS.pop, J.NAME, None)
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
