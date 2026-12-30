"""The owner's click covers the contents of project files named in a launch."""
import os
from pathlib import Path
import tempfile
from unittest import mock

from test_seal import J, NAME, X, seal, server


class Script(J.Base):
    def setUp(self):
        super().setUp()
        d = tempfile.TemporaryDirectory(dir=X.ROOT)
        self.addCleanup(d.cleanup)
        self.script = Path(d.name, "run me.py")
        self.script.write_text("print(1)")
        self.word = os.path.relpath(self.script, X.ROOT)
        seal.start()
        self.addCleanup(setattr, seal, "KEY", None)
        self.addCleanup(setattr, X, "sealed", None)
        procs = mock.patch.dict(server.EXP_PROCS, clear=True)
        procs.start()
        self.addCleanup(procs.stop)

    def approve(self, argv):
        J.ready(argv=argv)
        J.judge("may launch")
        self.assertIsNone(X.approve(NAME, seal=seal.sign))
        self.assertTrue(X.status(NAME)["seen"])

    def test_change_between_preview_and_approval(self):
        J.ready(argv=["python", self.word])
        J.judge("may launch")
        st = X.status(NAME)
        marks = dict(st["marks"], shown=X.shown_mark(st))
        self.script.write_text("print(2)")
        self.assertEqual(X.approve(NAME, marks, seal.sign), X.SHOWN_CHANGED)
        self.assertNotIn(NAME, seal.CLICKS)

    def test_forced_command_with_shell_punctuation_is_bound_to_files(self):
        argv = [f"python '{self.word}'; echo done"]
        J.ready(argv=argv)
        X.change(lambda d: d[NAME]["ready"].update(force=dict(t=1, reason="test")))
        rd = X.status(NAME)["ready"]
        click = X.cost_mark(argv), X.force_mark(rd)
        self.assertIn(self.word, X.command_files(argv))
        with mock.patch.object(X, "provenance", side_effect=lambda *a: self.script.write_text("changed")), mock.patch.object(server.subprocess, "Popen") as start:
            self.assertFalse(server.lab_launch(NAME, click))
            start.assert_not_called()
        self.assertNotEqual(click[1], X.force_mark(rd))
        self.assertFalse(server.lab_launch(NAME, click))

    def test_edit_requires_a_new_click(self):
        self.approve(["python", self.word])
        self.script.write_text("print(2)")
        self.assertFalse(server.lab_launch(NAME))
        self.assertNotIn("launch", X.load()[NAME])
        self.assertIn(self.word + " changed since you approved", "".join(server.exp_header(NAME)))
        self.assertTrue(X.status(NAME)["offer"])
        self.assertIsNone(X.approve(NAME, seal=seal.sign))
        with mock.patch.object(server.subprocess, "Popen", return_value=mock.Mock(pid=123)) as start, mock.patch.object(server.threading, "Thread"), mock.patch.object(X, "provenance", return_value={}):
            self.assertTrue(server.lab_launch(NAME))
            self.assertEqual(start.call_args.args[0], ["python", self.word])

    def test_edit_while_the_lab_collects_provenance(self):
        self.approve(["python", self.word])
        with mock.patch.object(X, "provenance", side_effect=lambda *a: self.script.write_text("print(2)")):
            self.assertFalse(server.lab_launch(NAME))
        self.assertNotIn("launch", X.load()[NAME])

    def test_shell_word_removed(self):
        self.approve([f"python '{self.word}'"])
        self.script.unlink()
        self.assertFalse(server.lab_launch(NAME))

    def test_new_file(self):
        self.script.unlink()
        self.approve(["python", self.word])
        self.script.write_text("print(1)")
        self.assertFalse(server.lab_launch(NAME))

    def test_uncovered_words(self):
        J.ready(argv=["/bin/sh", self.word, "."])
        J.judge("may launch")
        self.assertIn("Not covered by file checks: /bin/sh, .", "".join(server.exp_header(NAME)))

    def test_invalid_times(self):
        rec = dict(approval=dict(t="x"), withdrawals=[dict(t="x"), dict(t=42)])
        self.assertIsNone(X.status(NAME, {NAME: rec})["seen"])
