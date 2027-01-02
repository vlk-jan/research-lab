"""Tests of the page at an experiment's address when it has a short page (exp_combined in app/server.py): the cost
the owner approves, the two kinds of link to a heading both pages have, and a title with an ampersand.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no model is called)

It works in the Lab and with the helpers of test_judge_first.py.
"""
import os
import re
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # a sibling test module, whichever way the tests are run
import test_judge_first as J  # noqa: E402

sys.path.insert(0, os.path.join(J.APP, "app"))
import server  # noqa: E402

SHORT = os.path.dirname(J.PAGE) + "/short.md"


class Combined(J.Base):
    def setUp(self):
        super().setUp()
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        p = os.path.join(J.LAB, "pages")
        full = open(os.path.join(p, J.PAGE), encoding="utf-8").read().replace("# A test run", "# Test & measure").replace("## Setup", "## Reviews\n\nDone.\n\n## Setup")
        open(os.path.join(p, J.PAGE), "w", encoding="utf-8").write(full)
        open(os.path.join(p, SHORT), "w", encoding="utf-8").write(
            "# The short page\n\n## Reviews\n\n[short](#reviews) and [full](index.md#reviews).\n")
        self.addCleanup(os.remove, os.path.join(p, SHORT))

    def page(self):
        self.ruled_may_launch()
        return self.combined()

    def combined(self):
        body = server.exp_combined(J.PAGE, SHORT)[1]
        if re.search(r'id="exp-approve"[^>]*data-cmd="[^"]', body):   # a button that starts a command: the command is shown above it, out of the fold
            box = body[body.index('id="approve-box"'):body.index('id="exp-approve"')]
            self.assertIn('<pre class="exp-cmd">', box[box.rindex("</details>"):])
        return body

    def test_scored_answer_precedes_reviews_only_after_the_run(self):
        with open(os.path.join(J.LAB, "pages", SHORT), "w", encoding="utf-8") as page:
            page.write("# Test\n\n## The answer\n\nYes, A & B improved.\n")
        self.assertNotIn('class="xt-answer"', self.page())
        J.X.approve(J.NAME)
        J.X.launch_record(J.NAME, J.X.status(J.NAME), where="ws-alpha", minutes=10)
        J.X.end_record(J.NAME)
        J.X.change(lambda d: d[J.NAME].update(scored=time.time()))
        body = self.combined()
        self.assertLess(body.index('class="xt-answer"'), body.index("Steps and reviews"))
        self.assertIn("A &amp; B improved", body[:body.index("Steps and reviews")])

    def test_the_cost_is_shown_once_and_the_bars_are_not_shown_twice(self):
        body = self.page()
        self.assertEqual(body.count('class="exp-cost"'), 1)
        self.assertEqual(body.count("the error is below 0.1"), 1)

    def test_a_link_to_the_full_record_and_a_link_to_the_short_pages_heading_end_at_two_headings(self):
        body = self.page()
        short = re.search(r'<a href="#([^"]+)">short</a>', body).group(1)
        full = re.search(r'<a href="#([^"]+)">full</a>', body).group(1)
        self.assertNotEqual(short, full)
        for target in (short, full):
            self.assertEqual(body.count(f'id="{target}"'), 1, target)

    def test_the_approval_box_shows_the_command_in_both_forms(self):
        for argv, label in ((("echo", "run"), "Start command</h4>"), (("echo test-shell",), "Start command (through bash -c)</h4>")):
            with self.subTest(argv=argv):
                J.ready(argv=argv)
                J.judge("may launch")
                J.X.settle(J.NAME)
                body = self.combined()
                box = body[body.rindex("</details>", 0, body.index('id="exp-approve"')):body.index('id="exp-approve"')]   # out of the fold, above the button
                self.assertIn(label + f'<pre class="exp-cmd">{" ".join(argv)}</pre>', box)

    def test_the_title_of_the_fold_is_escaped_once(self):
        body = self.page()
        self.assertIn("Test &amp; measure", body)
        self.assertNotIn("&amp;amp;", body)


if __name__ == "__main__":
    unittest.main()
