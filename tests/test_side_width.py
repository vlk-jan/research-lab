"""The left panel's rows keep their width while the panel is between open and shut (needs LAB_CHROMIUM, else skipped)."""
import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CSS = os.path.join(HERE, "..", "app", "assets", "app.css")


class SideWidth(unittest.TestCase):
    def test_a_row_is_as_wide_half_open_as_open(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        js = ("var w=[];for(var s of ['var(--side)','calc(var(--strip) + 2rem)']){var e=document.querySelector('.side');e.style.width=s;"
              "w.push(document.querySelector('.r').getBoundingClientRect().width)}"
              "document.body.insertAdjacentHTML('beforeend','<pre id=w>'+w.join(' ')+'</pre>')")
        doc = (f'<!DOCTYPE html><html><head><meta charset=utf-8><link rel=stylesheet href="{CSS}"></head><body>'
               '<div class="side"><div class="side-full"><a class="r" href="#">row</a></div></div>'
               f"<script>{js}</script></body></html>")
        with tempfile.TemporaryDirectory(prefix="lab-test-side-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(doc)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--window-size=1200,800", f"--user-data-dir={d}/profile",
                                "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        i = p.stdout.find("<pre id=\"w\">")
        self.assertGreater(i, -1, p.stderr[-500:])
        full, half = (float(x) for x in p.stdout[i + 12:].split("<")[0].split())
        self.assertEqual(full, half)


if __name__ == "__main__":
    unittest.main()
