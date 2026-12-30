"""Advisor runs in Work and model menus inside their chat forms."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_work_drawer import CHAT, JS, drawn


class ChatDrawer(unittest.TestCase):
    def test_advisor_without_helpers_has_one_activity_link(self):
        turn = dict(CHAT, kind="advisor", who="librarian", children=[])
        entry = dict(who="librarian", turn=turn["id"], status="running", name="Reading")
        for agents in ([], [entry]):
            page = drawn([turn], agents)
            self.assertEqual(page.count("<li>"), 1)
            self.assertEqual(page.count('href="/run/t1"'), 1)

    @unittest.skipUnless(os.environ.get("LAB_CHROMIUM"), "needs LAB_CHROMIUM")
    def test_menu_stays_in_form(self):
        css = (Path(__file__).resolve().parents[1] / "app/assets/app.css").read_text()
        with tempfile.TemporaryDirectory() as d:
            page = Path(d) / "menu.html"
            for chat in ("arch", "adv"):
                start = JS.index(f'<form id="{chat}-form">')
                form = f'<form id="{chat}-form">' + JS[JS.index('<div class="owl-f">', start):JS.index("</form>", start)] + "</form>"
                form = form.replace(" hidden>", ">").replace('<span class="form-msg"></span>', '<span class="form-msg">This choice cannot be used for this conversation.</span>')
                form = form.replace('class="pick"></details>', 'class="pick" open><summary>Claude</summary><div>Model</div></details>')
                page.write_text(f'<!doctype html><style>{css}</style><div style="padding: 200px 24px">{form}</div>' + """
<script>
const rect = s => document.querySelector(s).getBoundingClientRect();
const menu = rect(".pick > div"), form = rect("form");
if (menu.left >= form.left && menu.right <= form.right && form.right <= innerWidth &&
    (!document.querySelector(".form-msg") || rect(".form-msg").top >= rect(".pick").bottom))
  document.title = "Fits";
</script>""")
                for width in (390, 500, 700):
                    result = subprocess.run([os.environ["LAB_CHROMIUM"], "--headless", "--disable-gpu",
                                             f"--user-data-dir={d}/profile", f"--window-size={width},900",
                                             "--dump-dom", page.as_uri()], capture_output=True, text=True, timeout=30)
                    self.assertIn("<title>Fits</title>", result.stdout, (chat, width, result.stderr[-500:]))
