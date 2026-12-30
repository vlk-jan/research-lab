"""The owner's recovery command uses only a disposable Lab and a scripted editor."""
import fcntl
import html
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from test_run_log import APP, cast, project, server
import repair


class Repair(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scratch = Path(tmp.name) / "scratch"
        self.scratch.mkdir()
        self.lab = Path(tmp.name) / "project" / "lab"
        self.lab.mkdir(parents=True)
        (self.lab / "cast.json").write_text("{}")
        self.source = self.lab / "lab.json"
        self.broken = '{"project":"test"\n  "port": 8000}'
        self.source.write_text(self.broken)
        self.editor = Path(tmp.name) / "fake editor.py"

    def repair(self, script, success=False, **env):
        self.editor.write_text(f"""import sys, os, stat
from pathlib import Path
copy = Path(sys.argv[-1])
original = Path({str(self.source)!r})
assert copy != original and copy.read_text() == {self.broken!r}
assert stat.S_IMODE(copy.stat().st_mode) == 0o600
assert 'METACENTRUM_API_KEY' not in os.environ
""" + script)
        settings = dict(os.environ, TMPDIR=str(self.scratch), LAB_SENT_BY="", METACENTRUM_API_KEY="test",
                        EDITOR=shlex.join([sys.executable, "-I", str(self.editor)]))
        settings.update(env)
        result = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "repair", self.lab],
                                env=settings, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(list(self.lab.glob(".lab-repair-*")))
        return result.stderr

    def test_exact_refusal_and_banner(self):
        with mock.patch.object(project, "CONFIG", str(self.source)), mock.patch.object(project, "_CACHE", {"mtime": None}):
            self.assertTrue(project.config()["private_images"])
            err = "Expecting ',' delimiter: line 2 column 3"
            self.assertIn(err, cast.family_problem("claude"))
            with self.assertRaises(SystemExit) as exc:
                server.serve(0)
            self.assertIn(err, str(exc.exception))
            page = html.unescape(server.shell("Title", "/papers", "body"))
            self.assertIn(err, page)
            self.assertIn("lab repair", page)
            self.source.write_text("{}")
            self.assertNotIn("lab repair", server.shell("Title", "/papers", "body"))

    def test_valid_edit_is_preserved_exactly(self):
        good = '{ "project": "Dášenka", "private": true }\n'
        self.source.chmod(0o640)
        original = self.source.stat()
        self.repair(f"copy.write_text({good!r})", success=True)
        self.assertEqual(self.source.read_text(), good)
        self.assertEqual(self.source.stat().st_mode & 0o777, 0o640)
        self.assertEqual((self.source.stat().st_uid, self.source.stat().st_gid), (original.st_uid, original.st_gid))
        recovery, = self.scratch.glob("lab-recovery-*/lab.json")
        self.assertTrue(os.path.samestat(recovery.stat(), original))
        self.assertEqual(recovery.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(recovery.read_text(), self.broken)

    def test_incompatible_permissions_and_metadata_are_not_replaced(self):
        for mode in (0o444, 0o1600):
            self.source.chmod(mode)
            self.repair('copy.write_text("{}")')
            self.assertEqual(self.source.stat().st_mode & 0o7777, mode)
        self.source.chmod(0o600)
        folder = os.open(self.lab, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, folder)
        with mock.patch.object(os, "geteuid", return_value=-1), self.assertRaises(ValueError):
            repair.check_permissions("lab.json", folder)
        if sys.platform == "darwin":
            subprocess.run(["xattr", "-w", "org.example.lab", "value", self.source], check=True)
        else:
            os.setxattr(self.source, "user.lab", b"value")
        self.assertIn("attributes", self.repair('copy.write_text("{}")'))
        self.assertEqual(self.source.read_text(), self.broken)
        self.assertFalse(list(self.scratch.glob("lab-*")))

    @unittest.skipUnless(sys.platform == "darwin", "macOS extended ACL")
    def test_mac_acl_is_not_silently_removed(self):
        subprocess.run(["chmod", "+a", "everyone allow read", self.source], check=True)
        self.assertIn("access control list", self.repair('copy.write_text("{}")'))
        self.assertEqual(self.source.read_text(), self.broken)

    @unittest.skipUnless(sys.platform == "darwin", "macOS inherited ACL")
    def test_inherited_recovery_acl_refused(self):
        subprocess.run(["chmod", "+a", "everyone allow list,directory_inherit", self.scratch], check=True)
        self.assertIn("access control list", self.repair('copy.write_text("{}")'))
        self.assertEqual(self.source.read_text(), self.broken)
        self.assertFalse(list(self.scratch.glob("lab-*")))

    def test_marker_failure_does_not_block_recovery(self):
        state = os.open(self.lab, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, state)
        with mock.patch.object(os, "fsync", side_effect=OSError("disk full")), self.assertRaises(OSError):
            repair.mark_pending(state, "failed")
        self.assertFalse((self.lab / project.PENDING).exists())
        repair.mark_pending(state, "first")
        with self.assertRaises(FileExistsError):
            repair.mark_pending(state, "second")
        self.assertEqual((self.lab / project.PENDING).read_text().strip(), "first")
        self.assertFalse(list(self.lab.glob(".settings-*")))

    def test_partial_settings_publication_blocks_repair_even_after_the_editor_opens(self):
        state = self.lab / "state"
        state.mkdir()
        path = state / "settings.pending"
        path.write_text("pending")
        self.assertIn("state/settings.pending", self.repair("raise RuntimeError('must not edit')"))
        path.unlink()
        self.assertIn("state/settings.pending", self.repair(f'copy.write_text("{{}}")\nPath({str(path)!r}).touch()'))
        self.assertEqual(self.source.read_text(), self.broken)
        self.assertTrue(path.exists())
        self.assertFalse(list(self.scratch.glob("lab-*")))

    def test_settings_publication_lock_and_unsupported_exchange(self):
        folder = os.open(self.lab, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(folder, fcntl.LOCK_EX)
            self.repair('copy.write_text("{}")')
        finally:
            os.close(folder)
        self.assertEqual(self.source.read_text(), self.broken)
        with mock.patch.object(project, "CONFIG", str(self.source)), mock.patch.object(project, "LAB", str(self.lab)), \
                mock.patch.object(tempfile, "tempdir", str(self.scratch)), mock.patch.object(repair, "edit", return_value=b"{}"), \
                mock.patch.object(repair, "exchange", side_effect=OSError("unsupported")), self.assertRaisesRegex(OSError, "unsupported"):
            repair.run()
        self.assertEqual(self.source.read_text(), self.broken)
        self.assertFalse(list(self.scratch.glob("lab-*")))

    def test_exchange_only_ignores_ctime(self):
        before = repair.snapshot(self.source)
        for i in (4, 5, 6, 7):
            changed = list(before)
            changed[i] += 1
            self.assertEqual(repair.same_version(before, tuple(changed)), i == 4)

    def test_replacement_racing_final_check_is_recoverable(self):
        exchange = repair.exchange

        def raced(*args):
            other = self.lab / "editor"
            other.write_text('{"private":true}')
            other.replace(self.source)
            exchange(*args)

        with mock.patch.object(project, "CONFIG", str(self.source)), mock.patch.object(project, "LAB", str(self.lab)), \
                mock.patch.object(tempfile, "tempdir", str(self.scratch)), mock.patch.object(repair, "edit", return_value=b"{}"), \
                mock.patch.object(repair, "exchange", side_effect=raced), self.assertRaisesRegex(SystemExit, "raced"):
            repair.run()
        self.assertEqual(self.source.read_text(), "{}")
        recovery, = self.scratch.glob("lab-recovery-*/lab.json")
        self.assertEqual(recovery.read_text(), '{"private":true}')
        with mock.patch.object(project, "STATE", str(self.lab / "state")), mock.patch.object(project, "CONFIG", str(self.source)):
            self.assertTrue(project.config()["private_images"])
            self.assertEqual((self.lab / "state/settings.pending").read_text().strip(), str(recovery.parent))

    def test_interruption_after_exchange_never_deletes_the_displaced_original(self):
        exchange = repair.exchange

        def interrupted(*args):
            exchange(*args)
            raise KeyboardInterrupt

        with mock.patch.object(project, "CONFIG", str(self.source)), mock.patch.object(project, "LAB", str(self.lab)), \
                mock.patch.object(tempfile, "tempdir", str(self.scratch)), mock.patch.object(repair, "edit", return_value=b"{}"), \
                mock.patch.object(repair, "exchange", side_effect=interrupted), self.assertRaises((KeyboardInterrupt, SystemExit)):
            repair.run()
        self.assertEqual(self.source.read_text(), "{}")
        recovery, = self.scratch.glob("lab-recovery-*/lab.json")
        self.assertEqual(recovery.read_text(), self.broken)

    def test_old_open_descriptor_can_still_write_the_retained_version(self):
        with self.source.open("r+") as writer:
            self.repair('copy.write_text("{}")', success=True)
            writer.write("late write")
            writer.truncate()
        recovery, = self.scratch.glob("lab-recovery-*/lab.json")
        self.assertEqual(recovery.read_text(), "late write")
        self.assertEqual(self.source.read_text(), "{}")

    def test_validation_and_editor_failure_leave_original_untouched(self):
        for text, reason in ((self.broken, "line 2 column 3"), ('{"port": 4}', "1024"), ("[]", "one object"), ('{"project":NaN}', "JSON number"), ('{"private_images":true}', "private images"),
                             ('{"private":true,"private":false}', "twice"), ('{"machines": 5}', "invalid setting")):
            with self.subTest(text=text):
                self.assertIn(reason, self.repair(f"copy.write_text({text!r})"))
                self.assertEqual(self.source.read_text(), self.broken)
        self.assertIn("editor", self.repair('copy.write_text("{}")\nsys.exit(1)'))
        self.assertIn("EDITOR", self.repair("", EDITOR=""))
        self.assertIn("owner", self.repair("", LAB_SENT_BY="owl"))
        self.assertEqual(self.source.read_text(), self.broken)

    def test_newer_owner_edit_wins(self):
        self.assertIn("changed", self.repair('copy.write_text("{}")\noriginal.write_text("newer")'))
        self.assertEqual(self.source.read_text(), "newer")

    def test_non_regular_files_are_never_installed_or_edited(self):
        for change in ("copy.symlink_to(original)", "os.link(original, copy)", "os.mkfifo(copy)"):
            self.repair("copy.unlink()\n" + change)
            self.assertEqual(self.source.read_text(), self.broken)
        self.source.unlink()
        self.source.symlink_to(self.lab / "cast.json")
        self.assertIn("Unsafe", self.repair(""))
        self.source.unlink()
        os.mkfifo(self.source)
        self.assertIn("regular", self.repair(""))
