"""Tests that the chat panel's header links the notation page while the Arithmancer's chat is open.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import os
import re
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*p):
    with open(os.path.join(APP, *p), encoding="utf-8") as f:
        return f.read()


class NotationLink(unittest.TestCase):
    def test_header_link_once(self):
        html = read("app", "server.py")
        self.assertEqual(len(re.findall(r'<a id="drawer-note" href="/guide/notation\.md" target="_blank" rel="noopener" hidden>Notation</a>', html)), 1)
        self.assertLess(html.index('id="drawer-note"'), html.index('id="drawer-tab"'))   # in the header, next to the other links

    def test_shown_only_for_the_arithmancer(self):
        js = read("app", "assets", "app.js")
        fn = js[js.index("function applySize()"):js.index("function openDrawer(")]
        self.assertRegex(fn, r'\$\("drawer-note"\)[^\n]*hidden = OPEN !== "adv:proof"')


if __name__ == "__main__":
    unittest.main()
