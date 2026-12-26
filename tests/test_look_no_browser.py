"""The look check on a machine with no Chromium browser: it ends with a note and no traceback, and the tour of the screens is not started.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no browser, no model is called)
"""
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # a sibling test module, whichever way the tests are run
import test_second_model as sm  # noqa: E402
from test_second_model import server  # noqa: E402


class NoBrowser(sm.Base):
    def setUp(self):
        super().setUp()
        empty = tempfile.TemporaryDirectory(prefix="lab-test-nopath-")
        self.addCleanup(empty.cleanup)
        p = mock.patch.dict(os.environ, PATH=empty.name)   # no chromium, chromium-browser or google-chrome on it
        p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(server, "MAC_BROWSERS", [])   # a Mac with Chrome in /Applications would find it
        p.start(); self.addCleanup(p.stop)
        os.environ.pop("LAB_CHROMIUM", None)
        self.assertIsNone(server.chromium())

    def test_a_page_round_ends_with_a_note(self):
        c = server.checklib.new("look", state="pictures", look="page", page="x", because="a test", who="viewer", pictures=[],
                                specs=[dict(kind="page", ref="/x", what="the page x")])
        self.addCleanup(os.remove, server.checklib.path(c["id"]))
        with mock.patch.object(threading, "excepthook") as hook:   # called when a thread of the Lab raises
            t = threading.Thread(target=server.look_round_start, args=(c["id"], 1)); t.start(); t.join()
        hook.assert_not_called()
        got = server.checklib.load(c["id"])
        self.assertEqual((got["state"], got["pictures"]), ("failed", [])); self.assertIn("no Chromium browser", got["note"])

    def test_the_tour_leaves_no_check(self):
        before = len(server.checklib.all_checks("look"))
        self.assertIsNone(server.look_start("tour", "a test", specs=server.tour_specs()))
        self.assertEqual(len(server.checklib.all_checks("look")), before)


class FindsBrowser(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lab-test-browser-")
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "nopath"); os.mkdir(self.path)
        p = mock.patch.dict(os.environ, PATH=self.path)
        p.start(); self.addCleanup(p.stop)
        os.environ.pop("LAB_CHROMIUM", None)

    def prog(self, name, mode=0o755):
        f = os.path.join(self.tmp.name, name)
        open(f, "w").write("#!/bin/sh\n"); os.chmod(f, mode)
        return f

    def test_a_fixed_application_path(self):
        f = self.prog("Chrome")
        with mock.patch.object(server, "MAC_BROWSERS", [f]):
            self.assertEqual(server.chromium(), f)

    def test_a_listed_file_that_cannot_run_is_not_found(self):
        with mock.patch.object(server, "MAC_BROWSERS", [self.prog("flat", 0o644), os.path.join(self.tmp.name, "gone")]):
            self.assertIsNone(server.chromium())

    def test_lab_chromium_wins_over_the_list_and_path(self):
        f, g = self.prog("Chrome"), self.prog("mine")
        os.symlink(self.prog("onpath"), os.path.join(self.path, "chromium"))
        with mock.patch.object(server, "MAC_BROWSERS", [f]), mock.patch.dict(os.environ, LAB_CHROMIUM=g):
            self.assertEqual(server.chromium(), g)

    def test_a_browser_on_path_wins_over_the_list(self):
        os.symlink(self.prog("onpath"), os.path.join(self.path, "chromium"))
        with mock.patch.object(server, "MAC_BROWSERS", [self.prog("Chrome")]):
            self.assertEqual(server.chromium(), os.path.join(self.path, "chromium"))


if __name__ == "__main__":
    unittest.main()
