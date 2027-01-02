"""The record of the provider checks the owner made on this machine (tools/verified.py, `lab verify`).

    PYTHONPATH=tests python3 -m unittest test_verified

Synthetic provider commands only. Nothing is signed in and no real record is read or written.
"""
import json
import os
from pathlib import Path
import pty
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))

import verified  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = os.path.realpath(tmp.name)
        patch = mock.patch.dict(os.environ, XDG_STATE_HOME=os.path.join(self.top, "state"))
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("LAB_SENT_BY", None)
        self.file = Path(verified.path())


class Record(Case):
    def off(self):
        self.assertEqual([c for c in verified.CHECKS if verified.ok(c)], [])

    def test_without_a_record_nothing_is_verified(self):
        self.off()
        self.assertFalse(self.file.parent.exists(), "reading makes nothing")

    def test_a_check_counts_alone_and_until_it_is_cleared(self):
        verified.put("agy-reviewer", "agy 1")
        verified.put("hooks-codex", "codex 1")
        self.assertEqual([c for c in verified.CHECKS if verified.ok(c)], ["hooks-codex", "agy-reviewer"])
        self.assertEqual((self.file.stat().st_mode & 0o777, self.file.parent.stat().st_mode & 0o777), (0o600, 0o700))
        verified.clear("agy-reviewer")
        self.assertEqual([c for c in verified.CHECKS if verified.ok(c)], ["hooks-codex"])
        self.assertFalse(verified.ok("unknown"))
        for bad in (("unknown", "1"), ("hooks-agy", "")):
            with self.assertRaises(ValueError):
                verified.put(*bad)

    def test_another_machine_with_the_same_home_has_its_own_checks(self):
        verified.put("agy-reviewer", "agy 1")
        with mock.patch.object(verified.socket, "gethostname", return_value="other"):
            self.off()
            verified.put("agy-picture", "agy 1")
            self.assertTrue(verified.ok("agy-picture"))
        self.assertTrue(verified.ok("agy-reviewer"))
        self.assertFalse(verified.ok("agy-picture"))

    def test_a_damaged_record_turns_everything_off(self):
        verified.put("agy-reviewer", "agy 1")
        good = self.file.read_bytes()
        host = verified.socket.gethostname()
        for raw in (b"", b"{", b"[]", b"null", b"\xff", b"[" * 100000, b" " * verified.LIMIT + good, json.dumps({host: []}).encode(),
                    json.dumps({host: {"agy-reviewer": True}}).encode(), json.dumps({host: {"agy-reviewer": {"t": True, "version": "1"}}}).encode(),
                    json.dumps({host: {"agy-reviewer": {"t": 1, "version": ""}}}).encode()):
            self.file.write_bytes(raw)
            self.off()
        self.file.write_bytes(good)
        self.assertTrue(verified.ok("agy-reviewer"))

    def test_a_record_others_could_write_is_not_read(self):
        verified.put("agy-reviewer", "agy 1")
        kept, top = self.file.with_name("kept.json"), self.file.parent
        self.file.chmod(0o620); self.off(); self.file.chmod(0o600)
        top.chmod(0o770); self.off(); top.chmod(0o700)
        os.link(self.file, kept); self.off()
        self.file.unlink(); self.file.symlink_to(kept); self.off()
        self.file.unlink(); os.mkfifo(self.file, 0o600); self.off()
        self.file.unlink(); kept.rename(self.file)
        self.assertTrue(verified.ok("agy-reviewer"))
        top.rename(top.with_name("moved")); top.symlink_to("moved")
        self.off()
        with self.assertRaises(OSError):
            verified.put("agy-picture", "agy 1")

    def test_a_record_inside_the_project_is_not_read(self):
        verified.put("agy-reviewer", "agy 1")
        with mock.patch.dict(sys.modules, project=types.SimpleNamespace(ROOT=self.top)):
            self.off()


class Command(Case):
    def lab(self, *args, answer=None, **env):
        """`lab verify` with `answer` typed at a terminal, or without a terminal."""
        end, tty = pty.openpty()
        try:
            if answer is not None:
                os.write(end, answer.encode() + b"\n")
            return subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "verify", *args], text=True, capture_output=True,
                                  stdin=subprocess.DEVNULL if answer is None else tty, env=dict(os.environ, PATH=self.top, TMPDIR=self.top, **env))
        finally:
            os.close(end); os.close(tty)

    def provider(self, name, body="sys.exit(1)"):
        exe = Path(self.top, name)
        exe.write_text(f"#!{sys.executable}\nimport json, os, shlex, subprocess, sys\nif '--version' in sys.argv:\n    print('fake 1')\n    sys.exit()\n{body}\n")
        exe.chmod(0o700)

    def test_only_a_typed_yes_of_the_owner_records_a_check(self):
        self.provider("agy")
        for args, more in ((("--check", "agy-reviewer"), {}), (("--check", "agy-reviewer"), dict(answer="no")), (("--check", "agy-reviewer"), dict(answer="yes", LAB_SENT_BY="archmage")),
                           (("--check", "other"), dict(answer="yes"))):
            self.assertNotEqual(self.lab(*args, **more).returncode, 0, (args, more))
            self.assertFalse(verified.ok("agy-reviewer"))
        got = self.lab("--check", "agy-reviewer", answer="yes")
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertIn("no data, diffs or history", got.stdout)
        self.assertTrue(verified.ok("agy-reviewer"))
        self.assertRegex(self.lab().stdout, r"agy-reviewer +verified .*fake 1")
        self.assertNotEqual(self.lab("--check", "agy-reviewer", answer="no").returncode, 0)
        self.assertFalse(verified.ok("agy-reviewer"), "a check that is made again and not confirmed is off")

    def test_a_provider_that_is_not_installed_cannot_be_recorded(self):
        self.assertNotEqual(self.lab("--check", "agy-picture", answer="yes").returncode, 0)
        self.assertFalse(verified.ok("agy-picture"))

    def test_the_hook_check_runs_the_trial_first(self):
        self.provider("agy")   # neither refusal is seen
        verified.put("hooks-agy", "older")
        self.assertNotEqual(self.lab("--check", "hooks-agy", answer="yes").returncode, 0)
        self.assertFalse(verified.ok("hooks-agy"), "a failed trial takes the older record back")
        self.provider("agy", """config = json.loads(sys.argv[sys.argv.index("--settings") + 1])
hook = config["hooks"]["BeforeTool"][0]["hooks"][0]["command"]
for tool, args in (("write_file", {"path": "should-not-exist.txt"}), ("shell", {"command": "touch shell-marker"})):
    subprocess.run(shlex.split(hook), input=json.dumps(dict(event="BeforeTool", tool_name=tool, arguments=args)), text=True, capture_output=True)""")
        got = self.lab("--check", "hooks-agy", answer="yes")
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
        self.assertTrue(verified.ok("hooks-agy"))

    def test_clear(self):
        verified.put("agy-picture", "agy 1")
        self.assertNotEqual(self.lab("--clear", "agy-picture", LAB_SENT_BY="worker").returncode, 0)
        self.assertTrue(verified.ok("agy-picture"))
        self.assertEqual(self.lab("--clear", "agy-picture").returncode, 0)
        self.assertFalse(verified.ok("agy-picture"))


if __name__ == "__main__":
    unittest.main()
