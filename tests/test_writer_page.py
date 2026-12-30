"""A Writer placement can undo only the exact page version it produced."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from test_paths_read import server
import chat_pick
import repair


class WriterPage(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(tempfile, "tempdir", str(self.home)))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=server.PAGES)))
        self.page = self.folder / "page.md"
        self.page.write_text("Old text.\n")
        self.page.chmod(0o640)
        self.enterContext(mock.patch.object(chat_pick, "path", return_value=str(self.home / "chats.json")))
        self.enterContext(mock.patch.object(server, "ADV_DIR", str(self.folder)))
        self.enterContext(mock.patch.object(server, "rw_record"))
        self.tid = server.adv_new(server.WRITER, "Test")["id"]
        self.rel = self.page.relative_to(server.PAGES).as_posix()
        reply = f"```rewrite\npage: {self.rel}\n--- old\nOld text.\n--- new\nNew text.\n```"
        server.adv_change(server.WRITER, lambda d: d["threads"][0]["chat"].append(dict(role="advisor", text=reply)))

    def act(self, action):
        return server.rw_act(self.tid, 0, 0, action)

    def place(self):
        got = self.act("place")
        self.assertTrue(got.get("ok"), got)
        self.assertEqual(self.page.read_text(), "New text.\n")

    def test_windows_newlines_survive_placement_and_undo(self):
        original = b"First.\r\nOld text.\r\nLast.\r\n"
        self.page.write_bytes(original)
        self.assertEqual(self.act("place").get("ok"), True)
        self.assertEqual(self.page.read_bytes(), original.replace(b"Old", b"New"))
        self.assertEqual(self.act("undo"), dict(ok=True))
        self.assertEqual(self.page.read_bytes(), original)
        mixed = original.replace(b"First.\r\n", b"First.\n")
        self.page.write_bytes(mixed)
        self.assertIn("error", self.act("place"))
        self.assertEqual(self.page.read_bytes(), mixed)

    def test_round_trip_and_replayed_receipt(self):
        self.place()
        self.assertEqual(self.page.stat().st_mode & 0o777, 0o640)
        saved = Path(server.adv_file(server.WRITER)).read_bytes()
        self.assertEqual(self.act("undo"), dict(ok=True))
        self.assertEqual(self.page.read_text(), "Old text.\n")
        Path(server.adv_file(server.WRITER)).write_bytes(saved)
        self.assertIn("error", self.act("undo"))
        self.assertEqual(self.page.read_text(), "Old text.\n")

    def test_owner_edit_elsewhere_and_same_content_replacement(self):
        self.place()
        self.page.write_text("New text.\nOwner edit.\n")
        self.assertIn("error", self.act("undo"))
        self.assertEqual(self.page.read_text(), "New text.\nOwner edit.\n")
        self.page.unlink()
        self.page.write_text("New text.\n")
        self.assertIn("error", self.act("undo"))

    def test_edited_and_legacy_chat_records(self):
        self.place()
        def change(d):
            return d["threads"][0]["chat"][0]["rewrites"]["0"]
        server.adv_change(server.WRITER, lambda d: change(d).update(before="Other", before_ctx="Other"))
        self.assertIn("error", self.act("undo"))
        server.adv_change(server.WRITER, lambda d: change(d).update(before="Old text.", before_ctx="Old text.\n"))
        Path(chat_pick.path()).unlink(missing_ok=True)
        self.assertIn("error", self.act("undo"))
        self.assertEqual(self.page.read_text(), "New text.\n")

    def test_forged_target_cannot_reach_the_file_reader(self):
        self.place()
        for other in ("/tmp/evil.md", "../evil.md", "another.md", "x/../page.md"):
            server.adv_change(server.WRITER, lambda d: d["threads"][0]["chat"][0]["rewrites"]["0"].update(page=other))
            with mock.patch.object(repair, "snapshot") as read:
                self.assertIn("error", self.act("undo"))
                read.assert_not_called()

    def test_links_are_refused(self):
        other = self.folder / "other.md"
        self.page.rename(other)
        self.page.symlink_to(other)
        self.assertIn("error", self.act("place"))
        self.page.unlink()
        os.link(other, self.page)
        self.assertIn("error", self.act("place"))
        self.assertEqual(other.read_text(), "Old text.\n")

    def test_editor_save_during_exchange_is_preserved(self):
        self.place()
        exchange = repair.exchange
        def race(*args):
            if self.page.read_text() == "New text.\n":
                self.page.write_text("Owner save.\n")
            exchange(*args)
        with mock.patch.object(repair, "exchange", side_effect=race):
            self.assertIn("error", self.act("undo"))
        self.assertEqual(self.page.read_text(), "Owner save.\n")

    def test_chat_save_failure_rolls_back_both_actions(self):
        for action, expected in (("place", "Old text.\n"), ("undo", "New text.\n")):
            saved = Path(server.adv_file(server.WRITER)).read_bytes()
            receipts = chat_pick.read()
            with mock.patch.object(server, "adv_change", side_effect=OSError("disk full")):
                error = self.act(action)["error"]
            self.assertIn("lab-recovery-", error)
            self.assertEqual(self.page.read_text(), expected)
            self.assertEqual(Path(server.adv_file(server.WRITER)).read_bytes(), saved)
            self.assertEqual(chat_pick.read(), receipts)
            self.assertTrue(self.act(action).get("ok"))

    def test_displaced_file_snapshot_failure_rolls_back(self):
        snapshot, exchange = repair.snapshot, repair.exchange
        with mock.patch.object(repair, "exchange", wraps=exchange) as swap:
            def read(name, folder):
                if swap.call_count == 1 and name == "page" and not getattr(read, "failed", False):
                    read.failed = True
                    raise OSError("read failed")
                return snapshot(name, folder)
            with mock.patch.object(repair, "snapshot", side_effect=read):
                error = self.act("place")["error"]
        self.assertIn("lab-recovery-", error)
        self.assertEqual(self.page.read_text(), "Old text.\n")
        self.assertEqual(chat_pick.read(), {})

    def test_editor_save_during_rollback_keeps_both_files(self):
        exchange = repair.exchange
        def race(*args):
            if self.page.read_text() == "New text.\n":
                self.page.write_text("Second save.\n")
            exchange(*args)
        with mock.patch.object(server, "adv_change", side_effect=OSError("disk full")), mock.patch.object(repair, "exchange", side_effect=race):
            result = self.act("place")
        self.assertTrue(result["recovery"])
        error = result["error"]
        self.assertIn("lab-recovery-", error)
        self.assertEqual(self.page.read_text(), "Old text.\n")
        self.assertEqual(next(self.home.glob("lab-recovery-*/page")).read_text(), "Second save.\n")
        self.assertIn("rollback could not be verified", error)

    def test_owner_edit_before_failed_chat_save_is_never_replaced(self):
        def changed(*args):
            self.page.write_text("Edited after exchange.\n")
            raise OSError("chat unavailable")
        with mock.patch.object(server, "adv_change", side_effect=changed):
            error = self.act("place")["error"]
        self.assertIn("rollback could not be verified", error)
        backup = next(self.home.glob("lab-recovery-*/page"))
        self.assertIn(str(backup), error)
        self.assertEqual(self.page.read_text(), "Edited after exchange.\n")
        self.assertEqual(backup.read_text(), "Old text.\n")

    def test_failed_undo_cleanup_does_not_reverse_the_saved_chat(self):
        self.place()
        with mock.patch.object(chat_pick, "put", side_effect=OSError("read-only")):
            error = self.act("undo")["error"]
        self.assertIn("lab-recovery-", error)
        self.assertEqual(self.page.read_text(), "Old text.\n")
        msg = server.adv_state(server.WRITER)["threads"][0]["chat"][0]
        self.assertEqual(msg["rewrites"]["0"]["status"], "undone")
