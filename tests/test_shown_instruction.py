"""Test of the instruction on a character's page: it is shown as formatted text (through the page renderer and the
scrubber, in the agent box), and the Markdown box is under an Edit disclosure.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import os
import re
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
    TMP = tempfile.mkdtemp(prefix="lab-test-shown-instr-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402


class ShownInstruction(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude
        self.reg = cast.registry()

    def view(self, page):
        """The text of the first agent box of the instruction section, and the rest of the section after it."""
        sec = page.split('id="instruction"', 1)[1].split("</section>", 1)[0]
        return re.search(r'<div class="prose" data-agent>(.*?)</div>\s*<details class="instr-edit">', sec, re.S).group(1), sec

    def test_a_brief_is_shown_formatted_and_its_markdown_is_under_edit(self):
        c = self.reg["owl"]
        path = server.cast_path(c, c["instruction"])
        with open(path, encoding="utf-8") as f:
            old = f.read()
        self.addCleanup(lambda: open(path, "w", encoding="utf-8").write(old))
        with open(path, "w", encoding="utf-8") as f:
            f.write("# The heading of the owl\n\nSome *words* here.\n")
        view, sec = self.view(server.cast_page("owl"))
        self.assertIn("<h1>The heading of the owl</h1>", view)
        self.assertNotIn("# The heading", view)
        self.assertIn("<summary>Edit</summary>", sec)
        self.assertRegex(sec, r'<details class="instr-edit">.*<textarea[^>]*>\# The heading of the owl')

    def test_what_an_agent_wrote_does_not_reach_the_view(self):
        c = self.reg["owl"]
        path = server.cast_path(c, c["instruction"])
        with open(path, encoding="utf-8") as f:
            old = f.read()
        self.addCleanup(lambda: open(path, "w", encoding="utf-8").write(old))
        with open(path, "w", encoding="utf-8") as f:
            f.write("# T\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n")
        view, sec = self.view(server.cast_page("owl"))
        self.assertNotIn("<script", view); self.assertNotIn("onerror", view)
        self.assertNotIn("<script>alert", sec)   # in the textarea it is escaped

    def test_an_agent_definition_is_shown_without_its_front_matter(self):
        cid = next(k for k, c in self.reg.items() if c.get("instruction") == c.get("agent") and c.get("instruction"))
        c = self.reg[cid]
        path = server.cast_path(c, c["instruction"])
        with open(path, encoding="utf-8") as f:
            old = f.read()
        self.addCleanup(lambda: open(path, "w", encoding="utf-8").write(old))
        with open(path, "w", encoding="utf-8") as f:
            f.write("---\nname: x-agent\ndescription: d\n---\n## Body heading\n\nText.\n")
        view, _ = self.view(server.cast_page(cid))
        self.assertIn("<h2>Body heading</h2>", view)
        self.assertNotIn("name:", view); self.assertNotIn("x-agent", view)

    def test_a_fenced_block_stays_a_block(self):
        page = server.cast_page(server.WRITER)
        sec = page.split('id="instruction"', 1)[1].split("</section>", 1)[0]
        self.assertRegex(sec, r"(?s)<pre>\s*<code[^>]*>[^<]*page: experiments/&lt;folder&gt;")


if __name__ == "__main__":
    unittest.main()
