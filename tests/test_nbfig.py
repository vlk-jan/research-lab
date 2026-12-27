"""A figure that nbfig saves draws when it is opened by itself, so it carries the SVG namespace."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
from nbfig import Plot


class Namespace(unittest.TestCase):
    def test_a_saved_figure_names_the_svg_namespace_on_one_line(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "fig", "a.svg")
            Plot(330, 250, x=(0, 1), y=(0, 1)).save(p)
            with open(p) as f:
                s = f.read().strip()
        self.assertTrue(s.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 330 250"'), s)
        self.assertTrue(s.endswith("</svg>"))
        self.assertNotIn("\n", s)


if __name__ == "__main__":
    unittest.main()
