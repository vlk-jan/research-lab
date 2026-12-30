"""The top bar shows portraits only unless /settings says Auto; the counter of work has one width; the choice is kept in the browser."""
import atexit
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
TMP = tempfile.mkdtemp(prefix="lab-test-top-bar-")
atexit.register(shutil.rmtree, TMP, True)
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402


def text(*p):
    with open(os.path.join(APP, *p), encoding="utf-8") as f:
        return f.read()


class TopBarPictures(unittest.TestCase):
    def test_settings_has_the_appearance_choice(self):
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
            import settings_ui
            page = settings_ui.editor()
        self.assertIn('id="prefs-appearance">Appearance<', page)
        self.assertIn('name="bar-mode" value="pics"', page)
        self.assertIn('name="bar-mode" value="auto"', page)

    def test_the_head_reads_the_choice_before_the_first_paint(self):
        s = text("app", "server.py")
        self.assertNotIn("next-end", s)
        self.assertIn("nb-bar", s)

    def test_css_hides_the_names_unless_auto_and_fixes_the_counter(self):
        css = text("app", "assets", "app.css")
        self.assertIn('html:not([data-bar="auto"]) .bar > .pp .pp-t', css)
        self.assertRegex(css, r"#working \{[^}]*width: 3\.6rem")
        self.assertNotIn("next-end", css)

    def test_js_keeps_the_choice_and_drops_the_chip(self):
        js = text("app", "assets", "app.js")
        self.assertIn("dataset.bar", js)
        self.assertNotIn('"next-end"', js)


if __name__ == "__main__":
    unittest.main()
