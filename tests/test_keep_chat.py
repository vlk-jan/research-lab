"""Tests of the copy of the Archmage's chat that New conversation keeps: state/archmage/<time>.json.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-keepchat-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402


class KeepChat(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.join(server.STATE, "archmage")
        shutil.rmtree(self.dir, True)
        self.addCleanup(shutil.rmtree, self.dir, True)
        old = open(server.ARCH_FILE, "rb").read() if os.path.isfile(server.ARCH_FILE) else None   # the chat of the shared test Lab comes back as it was
        self.addCleanup(lambda: self.put(old) if old is not None else os.path.lexists(server.ARCH_FILE) and os.remove(server.ARCH_FILE))
        if old is not None:
            os.remove(server.ARCH_FILE)

    def put(self, raw):
        with open(server.ARCH_FILE, "wb") as f:
            f.write(raw)

    def copies(self):
        return sorted(os.listdir(self.dir)) if os.path.isdir(self.dir) else []

    def test_chat_is_copied_byte_for_byte(self):
        raw = json.dumps(dict(session="s", chat=[dict(role="owner", text="hi")], waiting=[])).encode()
        self.put(raw)
        server.arch_archive()
        names = self.copies()
        self.assertEqual(len(names), 1)
        self.assertEqual(open(os.path.join(self.dir, names[0]), "rb").read(), raw)

    def test_nothing_to_copy(self):
        if os.path.exists(server.ARCH_FILE):
            os.remove(server.ARCH_FILE)
        server.arch_archive()
        self.assertEqual(self.copies(), [])
        self.put(json.dumps(dict(session=None, started=False, chat=[], waiting=[])).encode())   # what New conversation leaves
        for _ in range(3):
            server.arch_archive()
        self.assertEqual(self.copies(), [])

    def test_empty_threads_do_not_evict_old_conversations(self):
        self.put(b'{"chat":[{"role":"you","text":"old"}]}')
        server.arch_archive()
        saved = self.copies()
        self.put(b'{"chat":[],"waiting":[]}')
        for _ in range(22):
            server.arch_new()
        self.assertEqual(self.copies(), saved)
        self.assertEqual(len(server.arch_state()["threads"]), 22)

    def test_a_secondary_thread_with_messages_is_backed_up(self):
        for field in ("chat", "waiting"):
            thread = dict(id="af" * 8, chat=[], waiting=[])
            thread[field].append(dict(role="you", text="keep"))
            raw = json.dumps(dict(chat=[], threads=[thread])).encode()
            self.put(raw)
            server.arch_new()
            self.assertEqual(open(os.path.join(self.dir, self.copies()[-1]), "rb").read(), raw)

    def test_twenty_newest_are_kept(self):
        self.put(b'{"chat": [{"role": "owner", "text": "x"}]}')
        for _ in range(21):
            server.arch_archive()
        self.assertEqual(len(self.copies()), 20)

    def test_oldest_goes_first(self):
        os.makedirs(self.dir)
        for i in range(20):
            open(os.path.join(self.dir, f"2000010{i % 10}-{i:06d}.json"), "w").write("{}")
        oldest = self.copies()[0]
        self.put(b'{"chat": [{"role": "owner", "text": "x"}]}')
        server.arch_archive()
        self.assertEqual(len(self.copies()), 20)
        self.assertNotIn(oldest, self.copies())

    def test_unparsable_file_is_copied(self):
        self.put(b"{not json")
        server.arch_archive()
        names = self.copies()
        self.assertEqual(len(names), 1)
        self.assertEqual(open(os.path.join(self.dir, names[0]), "rb").read(), b"{not json")

    def test_two_calls_in_one_second_leave_two_copies(self):
        self.put(b'{"chat": [{"role": "owner", "text": "x"}]}')
        with mock.patch.object(server.time, "strftime", return_value="20260101-000000"):
            server.arch_archive(); server.arch_archive()
        self.assertEqual(len(self.copies()), 2)

    def test_unwritable_folder_raises_and_file_stays(self):
        raw = b'{"chat": [{"role": "owner", "text": "x"}]}'
        self.put(raw)
        open(self.dir, "w").close()   # a file where the folder should be
        self.addCleanup(lambda: os.path.isfile(self.dir) and os.remove(self.dir))
        with self.assertRaises(OSError):
            server.arch_archive()
        self.assertEqual(open(server.ARCH_FILE, "rb").read(), raw)

    def test_linked_folder_is_refused_and_nothing_removed(self):
        other = tempfile.mkdtemp(prefix="lab-test-keepchat-link-")
        self.addCleanup(shutil.rmtree, other, True)
        for i in range(21):
            open(os.path.join(other, f"{i:02d}.json"), "w").write("{}")
        os.symlink(other, self.dir)
        self.addCleanup(lambda: os.path.islink(self.dir) and os.remove(self.dir))
        self.put(b'{"chat": [{"role": "owner", "text": "x"}]}')
        with self.assertRaises(OSError):
            server.arch_archive()
        self.assertEqual(len(os.listdir(other)), 21)

    def test_linked_chat_is_not_copied_and_raises(self):
        other = tempfile.mkdtemp(prefix="lab-test-keepchat-link-")
        self.addCleanup(shutil.rmtree, other, True)
        with open(os.path.join(other, "secret.json"), "w") as f:
            f.write('{"chat": [{"role": "owner", "text": "SECRET"}]}')
        os.symlink(os.path.join(other, "secret.json"), server.ARCH_FILE)
        self.addCleanup(lambda: os.path.islink(server.ARCH_FILE) and os.remove(server.ARCH_FILE))
        with self.assertRaises(OSError):
            server.arch_archive()
        self.assertEqual(self.copies(), [])

    def test_state_folder_that_leads_out_of_the_project_gets_no_copy(self):
        other = tempfile.mkdtemp(prefix="lab-test-keepchat-out-")
        self.addCleanup(shutil.rmtree, other, True)
        with open(os.path.join(other, "archmage.json"), "wb") as f:
            f.write(b'{"chat": [{"role": "owner", "text": "x"}]}')
        with mock.patch.object(server, "STATE", other), mock.patch.object(server, "ARCH_FILE", os.path.join(other, "archmage.json")):
            with self.assertRaises(OSError):
                server.arch_archive()
        self.assertEqual(os.listdir(other), ["archmage.json"])   # no folder was made there either


if __name__ == "__main__":
    unittest.main()
