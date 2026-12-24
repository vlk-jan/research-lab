"""The chat's entrance animation plays when the chat opens, not when the left panel is toggled (browser part needs LAB_CHROMIUM, else skipped)."""
import os
import re
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "..", "app", "assets")
CSS = os.path.join(ASSETS, "app.css")


def read(name):
    with open(os.path.join(ASSETS, name), encoding="utf-8") as f:
        return f.read()


class ChatEntrance(unittest.TestCase):
    def test_the_text_of_the_css_and_the_js(self):
        css, js = read("app.css"), read("app.js")
        self.assertRegex(css, r"html\.tog-chat \.drawer:not\(\[hidden\]\) \{ animation: dw-in")
        self.assertNotRegex(css, r"html\.tog-anim \.drawer")
        self.assertEqual(re.findall(r"togAnim\(true\)", js), ["togAnim(true)"])   # only showChat asks for the chat's entrance
        self.assertNotIn("togAnim(true)", js[js.index("function setSide"):js.index("function toggleSide")])

    def test_a_toggle_of_the_panel_does_not_replay_the_entrance(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        js = ("var d=document.querySelector('.drawer'),h=document.documentElement,o=[];"
              "h.classList.add('tog-anim');o.push(getComputedStyle(d).animationName);"      # the panel toggled, the chat open
              "h.classList.add('tog-chat');o.push(getComputedStyle(d).animationName);"      # the chat opened
              "document.body.insertAdjacentHTML('beforeend','<pre id=w>'+o.join(' ')+'</pre>')")
        doc = (f'<!DOCTYPE html><html><head><meta charset=utf-8><link rel=stylesheet href="{CSS}"></head><body>'
               f'<div class="drawer">chat</div><script>{js}</script></body></html>')
        with tempfile.TemporaryDirectory(prefix="lab-test-chat-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(doc)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--window-size=1200,800", f"--user-data-dir={d}/profile",
                                "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        i = p.stdout.find("<pre id=\"w\">")
        self.assertGreater(i, -1, p.stderr[-500:])
        self.assertEqual(p.stdout[i + 12:].split("<")[0].split(), ["none", "dw-in"])


if __name__ == "__main__":
    unittest.main()
