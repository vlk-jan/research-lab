"""The Painter's report says what each answer does, and an answered finding says what happened.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no browser, no model is called)
"""
import os
import re
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # a sibling test module, whichever way the tests are run
from test_second_model import server  # noqa: E402

C = server.checklib


class LookAnswers(unittest.TestCase):
    def check(self, findings):
        c = C.new("look", who="viewer", look="figure", page=None, target=None, because="a test", specs=[], script=None, state="closed", pictures=[], findings=findings)
        self.addCleanup(lambda: (os.remove(C.path(c["id"])), shutil.rmtree(os.path.join(C.DIR, c["id"]), True)))
        return c["id"]

    def card(self, page, k):
        return re.search(rf'<article class="lk-card [a-z]+" id="finding-{k}">.*?</article>', page, re.S).group(0)

    def test_the_page_says_what_each_answer_does(self):
        cid = self.check([dict(k=1, kind="right", round=1, what="the axis has no unit", sent=True, status="fixed"),
                          dict(k=2, kind="right", round=1, what="the legend is cut"), dict(k=3, kind="judgment", round=1, what="the colours")])
        page = server.look_page(cid)
        self.assertIn("nothing else happens", page)
        self.assertIn("went to a Hand once", page)
        self.assertNotIn("went to a Hand once", server.look_page(self.check([dict(k=1, kind="judgment", round=1, what="the colours")])))

    def test_an_agreed_finding_says_what_happened(self):
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the colours")])
        self.assertNotIn("Recorded on this check only", server.look_page(cid))
        self.assertEqual(server.look_verdict(cid, 3, "agreed", ""), dict(ok=True))
        self.assertIn("Recorded on this check only", self.card(server.look_page(cid), 3))

    def test_a_sent_finding_without_a_status_says_so(self):
        cid = self.check([dict(k=2, kind="right", round=1, what="the legend is cut", sent=True)])
        self.assertIn("the Hand did not run, or the second look did not finish", self.card(server.look_page(cid), 2))

    def test_a_finding_is_shown_as_text(self):
        cid = self.check([dict(k=1, kind="right", round=1, what="<img src=x onerror=1>")])
        page = server.look_page(cid)
        self.assertNotIn("<img src=x", page)
        self.assertIn("&lt;img src=x onerror=1&gt;", page)


if __name__ == "__main__":
    unittest.main()
