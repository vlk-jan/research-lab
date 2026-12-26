"""Each panel has one toggle, in the top bar: the navigation panel's first, the chat's last, so neither moves with its panel."""
import os
import re
import unittest

A = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
FILES = [os.path.join(A, "server.py"), os.path.join(A, "assets", "app.js"), os.path.join(A, "assets", "app.css")]


def text(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


class TogglePlace(unittest.TestCase):
    def test_both_toggles_are_in_the_bar(self):
        s = text(FILES[0])
        bar = s[s.index('<header class="bar">'):s.index("</header>", s.index('<header class="bar">'))]
        self.assertIn("data-side-tog", bar)
        self.assertIn('id="chat-tog"', bar)

    def test_the_navigation_toggle_is_written_once_and_in_the_bar(self):
        s = text(FILES[0])
        self.assertEqual(len(re.findall("data-side-tog", s)), 1)
        self.assertLess(s.index('<header class="bar">'), s.index("data-side-tog"))
        self.assertLess(s.index("data-side-tog"), s.index("</header>", s.index('<header class="bar">')))
        self.assertNotIn("tog()", s)

    def test_the_old_toggles_are_gone(self):
        for p in FILES:
            for old in ("chat-handle", "drawer-x"):
                self.assertNotIn(old, text(p), (p, old))


if __name__ == "__main__":
    unittest.main()
