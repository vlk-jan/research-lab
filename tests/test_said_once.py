"""A rule the rules block states is not stated again in the Archmage's brief, which he is sent with it.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import os
import unittest

T = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "template")


class SaidOnce(unittest.TestCase):
    def test_each_rule_once_across_block_and_archmage(self):
        text = "".join(open(os.path.join(T, *p), encoding="utf-8").read() for p in (("CLAUDE.block.md",), ("pages", "guide", "briefs", "archmage.md")))
        for sentence in ("a reader of a paper or report will read", "whether an idea is new", "a derivation"):
            self.assertEqual(text.count(sentence), 1, sentence)


if __name__ == "__main__":
    unittest.main()
