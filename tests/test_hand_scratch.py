"""Standalone Hand shell directories, using a local hook and no model or network."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_second_model import server


class Scratch(unittest.TestCase):
    def setUp(self):
        outer = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = outer / "project with space"
        self.state = self.root / "lab/state"
        self.state.mkdir(parents=True, mode=0o700)
        (self.root / "lab/lab.json").write_text("{}")
        (self.root / "lab/cast.json").write_text('{"cast":[]}')
        self.guard = outer / "private"
        self.guard.mkdir()
        self.notes = self.guard / "check.jsonl"
        self.env = outer / "shell"
        self.enterContext(patch.multiple(server, _GUARD={}, ROOT=str(self.root), LABREL="lab", STATE=str(self.state)))
        self.enterContext(patch.object(server, "guard_root", return_value=str(self.guard)))

    def hook(self, marker, tool=None, profile="open", **args):
        env = dict(os.environ, HOME=str(self.root.parent), LAB_HAND_SCRATCH=marker, CLAUDE_ENV_FILE=str(self.env) if self.env else "")
        data = dict(hook_event_name="SessionStart") if not tool else dict(hook_event_name="PreToolUse", tool_name=tool, tool_input=args)
        return subprocess.run([sys.executable, server.GUARD, str(self.root), "lab", self.notes, profile, server.APP],
                              env=env, input=json.dumps(data), text=True, capture_output=True).returncode

    def test_per_run_paths_and_no_new_write_grants(self):
        one, two = server.hand_scratch(), server.hand_scratch()
        self.assertNotEqual(one, two)
        self.assertEqual(self.hook(one), 0)
        exports = dict(shlex.split(line)[1].split("=", 1) for line in self.env.read_text().splitlines())
        self.assertEqual(set(exports), {"TMPDIR"})
        base = Path(exports["TMPDIR"])
        self.assertEqual(base.parent, self.state / "scratch")
        self.assertEqual(base.stat().st_mode & 0o777, 0o700)
        self.assertTrue(all(Path(p).is_relative_to(base) for p in exports.values()))
        self.assertEqual(self.hook(one, "Write", file_path=str(base / "ok")), 0)
        self.assertEqual(self.hook(one, "Bash", command='echo ok > "$TMPDIR/ok"'), 0)
        for destination in (self.guard, self.root.parent, self.root / ".venv", self.root / "lab/tools"):
            destination.mkdir(exist_ok=True)
            link = base / "out"
            link.symlink_to(destination)
            self.assertEqual(self.hook(one, "Write", file_path=str(link / "bad")), 2)
            self.assertEqual(self.hook(one, "Bash", command='echo bad > "$TMPDIR/out/bad"'), 2)
            link.unlink()
        self.assertEqual(self.hook(one, "Write", file_path="/tmp/other"), 2)
        server.hand_scratch(one)
        self.assertFalse(base.exists())
        self.assertEqual(self.hook(one), 2)
        self.env.unlink()
        self.assertEqual(self.hook(two, profile="reader"), 0)
        self.assertFalse(self.env.exists())
        server.hand_scratch(two)

    def test_no_environment_file_keeps_the_default(self):
        marker = server.hand_scratch()
        self.env = None
        self.assertEqual(self.hook(marker), 0)
        record = json.loads(self.notes.read_text())
        self.assertTrue(record["armed"])
        self.assertIs(record["scratch"], False)
        server.hand_scratch(marker)
        self.assertEqual(self.hook(marker, "Bash", command="echo ok"), 0)

    def test_failed_or_unsafe_export_cannot_arm_the_session(self):
        marker = server.hand_scratch()
        outside = self.env
        inside = self.state / "untrusted-script"
        inside.write_text("unchanged")
        outside.symlink_to(inside)
        (self.state / "linked").symlink_to(self.root.parent)
        for file in (outside, inside, self.state / "linked/env", self.guard / "startup", self.root.parent / "missing" / "env"):
            self.env = file
            self.assertEqual(self.hook(marker), 2)
            self.assertFalse(self.notes.exists())
            self.assertEqual(self.hook(marker, "Bash", command="echo ok"), 2)
        self.assertEqual(inside.read_text(), "unchanged")
        outside.unlink()
        outside.hardlink_to(inside)
        self.env = outside
        self.assertEqual(self.hook(marker), 2)
        self.assertFalse(self.notes.exists())
        self.assertEqual(inside.read_text(), "unchanged")

    def test_repeated_starts_replace_the_last_decision(self):
        marker = server.hand_scratch()
        env = self.env
        self.env = None
        self.assertEqual(self.hook(marker), 0)
        self.env = env
        self.assertEqual(self.hook(marker), 0)
        base = self.state / "scratch" / marker.split(":")[0]
        (base / "out").symlink_to(self.guard)
        self.assertEqual(self.hook(marker, "Bash", command='echo bad > "$TMPDIR/out/bad"'), 2)
        (base / "out").unlink()
        with self.notes.open("a") as out:
            out.write('{"blocked":"old"}\n' * 1000)
        with patch.object(server, "guard_home", return_value=str(self.guard)):
            self.assertTrue(server.guard_notes(str(self.notes))[0])
            self.env = self.guard / "unsafe"
            self.assertEqual(self.hook(marker), 2)
            self.assertFalse(server.guard_notes(str(self.notes))[0])
            self.assertEqual(self.hook(marker, "Bash", command="echo ok"), 2)
            self.env = env
            self.assertEqual(self.hook(marker), 0)
            self.assertTrue(server.guard_notes(str(self.notes))[0])
        self.assertEqual(self.hook(marker, "Bash", command="echo ok"), 0)
        self.env = None
        self.assertEqual(self.hook(marker), 0)
        server.hand_scratch(marker)
        self.assertEqual(self.hook(marker, "Bash", command="echo ok"), 0)
        server.drop_notes(str(self.notes))
        self.assertFalse(Path(str(self.notes) + ".scratch").exists())

    def test_partial_export_does_not_arm(self):
        marker = server.hand_scratch()
        env = dict(os.environ, LAB_HAND_SCRATCH=marker, CLAUDE_ENV_FILE=str(self.env))
        code = """
import resource, runpy, signal, sys
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (8, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        result = subprocess.run([sys.executable, "-c", code, server.GUARD, str(self.root), "lab", self.notes, "open", server.APP],
                                env=env, input='{"hook_event_name":"SessionStart"}', text=True, capture_output=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.env.read_bytes(), b"export T")
        self.assertFalse(self.notes.exists())
        self.assertEqual(self.hook(marker, "Bash", command="echo ok"), 2)
        self.env.unlink()
        self.assertEqual(self.hook(marker), 0)
        self.env.unlink()
        repeated = subprocess.run(result.args, env=env, input='{"hook_event_name":"SessionStart"}', text=True, capture_output=True)
        self.assertEqual(repeated.returncode, 2)
        self.assertEqual(self.env.read_bytes(), b"export T")
        self.assertEqual(self.hook(marker, "Bash", command="echo ok"), 2)

    def test_linked_or_guarded_scratch_is_not_used(self):
        folder = self.state / "scratch"
        folder.symlink_to(self.guard)
        self.assertIsNone(server.hand_scratch())
        self.assertFalse(list(self.guard.iterdir()))
        folder.unlink()
        folder.symlink_to(self.root.parent)
        self.assertIsNone(server.hand_scratch())
        with patch.dict(os.environ, LAB_HAND_SCRATCH="inherited"):
            self.assertNotIn("LAB_HAND_SCRATCH", server.child_env())

    def test_only_a_standalone_hand_gets_a_scratch_marker(self):
        import engines
        import logbook
        for who, kind, agent in (("worker", "worker", "hand"), ("referee", "reviewer", "review-referee")):
            item = dict(id=server.castlib.new_run(), who=who, request="test")
            registry = {who: dict(id=who, kind=kind, subagent=agent, family="claude")}
            with (patch.dict(os.environ, LAB_RULE_STUB=""),
                  patch.object(server, "RULE_DIR", str(self.state / "rules")),
                  patch.object(server, "rule_cmd", return_value=["claude"]),
                  patch.object(server, "rule_close"), patch.object(server, "rule_notes", return_value=None),
                  patch.object(logbook, "give", return_value={}), patch.object(logbook, "drop"),
                  patch.object(server.shutil, "which", return_value="claude"),
                  patch.object(server.project, "config", return_value=dict(private_images=False)),
                  patch.object(engines, "off_claude", return_value=False),
                  patch.object(server.castlib, "registry", return_value=registry),
                  patch.object(server.castlib, "provider_start", side_effect=OSError("test")) as start):
                server.rule_follow(item)
            start.assert_called_once()
            env = start.call_args.kwargs["env"]
            self.assertEqual("LAB_HAND_SCRATCH" in env, who == "worker")
            self.assertNotIn("hand-", env.get("TMPDIR", ""))
            self.assertFalse(list((self.state / "scratch").iterdir()))

    def test_cleanup_never_deletes_user_data_or_a_replacement(self):
        marker = server.hand_scratch()
        path = self.state / "scratch" / marker.split(":")[0]
        (path / "file").write_text("keep")
        with self.assertRaises(OSError):
            server.hand_scratch(marker)
        self.assertEqual((path / "file").read_text(), "keep")
        path.rename(path.with_suffix(".old"))
        path.mkdir(mode=0o700)
        self.assertEqual(self.hook(marker), 2)
        with self.assertRaises(ValueError):
            server.hand_scratch(marker)
        self.assertTrue(path.is_dir())
