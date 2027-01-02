"""Tests that the copy of guard.py which every run's hook runs lies outside the project, in a folder only this account
can open, and that a file left at the old place inside the project is never run.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-guard-copy-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import project  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

PLANTED = "import json; print(json.dumps({'allow': 'everything'}))\n"


class GuardCopy(unittest.TestCase):
    def setUp(self):
        home = tempfile.mkdtemp(prefix="lab-test-state-"); self.addCleanup(shutil.rmtree, home, True)
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin", "XDG_STATE_HOME": home}); p.start(); self.addCleanup(p.stop)   # no real claude, nothing in the real home
        os.environ.pop("LAB_DEV", None)
        p = mock.patch.dict(server.GUARD_HOOK); p.start(); self.addCleanup(p.stop)
        self.old = os.path.join(server.STATE, "guard_run.py")
        os.makedirs(server.STATE, exist_ok=True)
        with open(self.old, "w", encoding="utf-8") as f:   # what an agent of the project could write
            f.write(PLANTED)
        self.addCleanup(lambda: os.path.exists(self.old) and os.remove(self.old))
        server.guard_install()

    def hook(self):
        args, notes = server.arch_guard(str(uuid.uuid4()))
        cmd = json.load(open(args[args.index("--settings") + 1]))["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        return cmd, shlex.split(cmd.replace(" || exit 2", ""))[1], notes

    def test_the_hook_runs_a_copy_outside_the_project(self):
        cmd, path, notes = self.hook()
        self.addCleanup(lambda: os.path.exists(notes) and os.remove(notes))
        root = os.path.realpath(project.ROOT)
        self.assertFalse(os.path.realpath(path).startswith(root + os.sep), path)
        self.assertEqual(open(path, encoding="utf-8").read(), open(server.GUARD, encoding="utf-8").read())
        subprocess.run(cmd, shell=True, input='{"hook_event_name": "SessionStart"}', text=True, check=True)
        self.assertTrue(server.guard_notes(notes)[0])   # the copy is the working guard

    def test_a_copy_planted_in_the_state_folder_is_never_run(self):
        self.assertFalse(os.path.exists(self.old))
        with open(self.old, "w", encoding="utf-8") as f:   # planted again while the server runs
            f.write(PLANTED)
        self.assertNotEqual(os.path.realpath(self.hook()[1]), os.path.realpath(self.old))

    def test_a_copy_removed_by_the_system_is_made_again(self):
        first = self.hook()[1]
        shutil.rmtree(os.path.dirname(first))
        path = self.hook()[1]
        self.assertEqual(path, first)
        self.assertEqual(open(path, encoding="utf-8").read(), open(server.GUARD, encoding="utf-8").read())

    def test_a_restart_of_the_same_version_hands_out_the_same_path(self):
        cmd, path, notes = self.hook()
        server.guard_install()   # the next start of the server
        self.assertEqual(self.hook()[1], path)
        subprocess.run(cmd, shell=True, input='{"hook_event_name": "SessionStart"}', text=True, check=True)   # the hook of a run started before
        self.assertTrue(server.guard_notes(notes)[0])

    def test_the_notes_are_not_in_the_project(self):
        cmd, path, notes = self.hook()
        self.assertFalse(os.path.realpath(notes).startswith(os.path.realpath(project.ROOT) + os.sep), notes)
        self.assertEqual(os.path.dirname(notes), os.path.dirname(server.rule_notes(dict(id="abcd1234"), dict(id="proof")) or notes))
        sid = os.path.basename(notes)[len("guard_"):-len(".jsonl")]
        planted = os.path.join(server.STATE, f"guard_{sid}.jsonl")   # an agent writes "armed" at the old name
        with open(planted, "w", encoding="utf-8") as f:
            f.write('{"armed": true}\n')
        self.addCleanup(os.remove, planted)
        self.assertFalse(server.guard_notes(notes)[0])   # the server reads only the private notes
        subprocess.run(cmd, shell=True, input='{"hook_event_name": "SessionStart"}', text=True, check=True)
        self.assertTrue(server.guard_notes(notes)[0])
        mode = stat.S_IMODE(os.stat(notes).st_mode)
        self.assertEqual(mode & 0o077, 0, oct(mode))

    def test_a_link_at_the_notes_name_is_not_followed(self):
        cmd, path, notes = self.hook()
        outside = os.path.join(tempfile.mkdtemp(prefix="lab-test-out-"), "x.jsonl"); self.addCleanup(shutil.rmtree, os.path.dirname(outside), True)
        open(outside, "w").close()
        os.symlink(outside, notes)
        subprocess.run(cmd, shell=True, input='{"hook_event_name": "SessionStart"}', text=True, check=True)
        self.assertEqual(open(outside, encoding="utf-8").read(), "")   # nothing written outside

    def test_a_read_only_run_is_handed_no_guard_from_the_state_folder(self):
        seen = []

        def run(cmd, **kw):   # the owl, the Writer and the Herald on Claude (cast.claude_json with read): never started here
            seen.append(json.load(open(cmd[cmd.index("--settings") + 1]))); raise FileNotFoundError
        with mock.patch.object(server.castlib, "provider_text", run), mock.patch.object(server.castlib, "claude_problem", return_value="no claude here"):
            self.assertEqual(server.castlib.claude_json("x", read=True)["error"], "no claude here")
        cmd = seen[0]["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        path = shlex.split(cmd.replace(" || exit 2", ""))[1]
        self.assertEqual(os.path.realpath(path), os.path.realpath(server.GUARD))   # the app's own file
        self.assertNotEqual(os.path.realpath(path), os.path.realpath(self.old))   # where the Lab is its own project it runs the copy: test_mt4_security

    def test_the_folder_of_the_copy_is_closed_to_others(self):
        path = self.hook()[1]
        for p in (os.path.dirname(path), path, os.path.join(os.environ["XDG_STATE_HOME"], "research-lab")):
            mode = stat.S_IMODE(os.stat(p).st_mode)
            self.assertEqual(mode & 0o077, 0, p + " " + oct(mode))

    def test_a_link_in_place_of_the_folder_is_refused(self):
        top = os.path.join(os.environ["XDG_STATE_HOME"], "research-lab")
        shutil.rmtree(top)
        elsewhere = tempfile.mkdtemp(prefix="lab-test-out-"); self.addCleanup(shutil.rmtree, elsewhere, True)
        os.symlink(elsewhere, top)
        with self.assertRaises(SystemExit):
            server.guard_install()


if __name__ == "__main__":
    unittest.main()
