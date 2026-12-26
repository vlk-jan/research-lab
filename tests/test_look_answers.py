"""The Painter's report says what each answer does, and an answered finding says what happened.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no browser, no model is called)
"""
import os
import re
import shutil
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # a sibling test module, whichever way the tests are run
from test_second_model import server  # noqa: E402

C = server.checklib
H = mock.Mock(client_address=("127.0.0.1", 1), headers={"Sec-Fetch-Site": "same-origin"})


class LookAnswers(unittest.TestCase):
    def setUp(self):   # the answers write the open items and the figure guide of the shared Lab: put them back
        for f in (server.chat.PAGE, os.path.join(server.PAGES, "guide", "figures.md")):
            old = open(f, encoding="utf-8").read() if os.path.exists(f) else None
            self.addCleanup(lambda f=f, old=old: (open(f, "w", encoding="utf-8").write(old) if old is not None else os.path.exists(f) and os.remove(f)))
        open(server.chat.PAGE, "w", encoding="utf-8").write("# Open items\n\nWhat is still to be done.\n")

    def check(self, findings, state="closed", look="figure"):
        c = C.new("look", who="viewer", look=look, page="experiments/demo-fig/index.md", target=None, because="a test", specs=[], script=None, state=state, pictures=[], findings=findings)
        self.addCleanup(lambda: (os.remove(C.path(c["id"])), shutil.rmtree(os.path.join(C.DIR, c["id"]), True)))
        return c["id"]

    def card(self, page, k):
        return re.search(rf'<article class="lk-card [a-z]+" id="finding-{k}">.*?</article>', page, re.S).group(0)

    def test_the_page_says_what_each_answer_does(self):
        cid = self.check([dict(k=1, kind="right", round=1, what="the axis has no unit", sent=True, status="fixed"),
                          dict(k=2, kind="right", round=1, what="the legend is cut"), dict(k=3, kind="judgment", round=1, what="the colours")])
        page = server.look_page(cid)
        self.assertIn("makes one open item", page)
        self.assertIn("went to a Hand once", page)
        self.assertNotIn("went to a Hand once", server.look_page(self.check([dict(k=1, kind="judgment", round=1, what="the colours")])))

    def test_an_agreed_finding_says_what_happened(self):   # a finding a Hand fixed: only the word is kept
        cid = self.check([dict(k=1, kind="right", round=1, what="the axis has no unit", sent=True, status="fixed")])
        self.assertNotIn("Recorded on this check only", server.look_page(cid))
        self.assertNotIn("make an open item", self.card(server.look_page(cid), 1))
        self.assertEqual(server.check_post(H, "look", cid, "agreed", dict(k=1, token=self.token(cid, 1))), dict(ok=True))
        self.assertIn("Recorded on this check only", self.card(server.look_page(cid), 1))
        self.assertEqual(self.items(), [])

    def token(self, cid, k):
        server.REQ.browser = True
        try:
            card = self.card(server.look_page(cid), k)
        finally:
            server.REQ.browser = False
        return re.search(r'class="look-v" data-token="([^"]+)"', card).group(1)

    def items(self):
        return server.chat.items(server.chat.read_page())

    def queues(self):
        work = os.path.join(server.STATE, "work.json")
        return len(server.rules.load()), server.read_text(work) if os.path.exists(work) else 0

    def test_agreed_makes_one_open_item_and_starts_nothing(self):
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the colours  of\nthe two runs")])
        before = self.queues()
        self.assertIn("Agreed: make an open item", self.card(server.look_page(cid), 3))
        self.assertEqual(server.check_post(H, "look", cid, "agreed", dict(k=3, token=self.token(cid, 3))), dict(ok=True))
        its = self.items()
        self.assertEqual(len(its), 1)
        self.assertIn(f"/look/{cid}#finding-3", its[0]["where"])
        self.assertIn("the colours of the two runs", its[0]["what"])
        self.assertEqual(its[0]["who"], "agent")
        self.assertIn(f'href="/open-items.md#{its[0]["id"]}"', self.card(server.look_page(cid), 3))
        r = server.check_post(H, "look", cid, "agreed", dict(k=3, token=server.token_add(f"look:{cid}:3")))   # a second tab, shown before the first answer
        self.assertEqual(r, dict(error="You answered this finding already."))
        self.assertEqual(len(self.items()), 1)
        self.assertEqual(self.queues(), before)

    def test_an_agreed_finding_with_a_character_that_cannot_be_seen_makes_no_item(self):   # an agent reads the item as its task
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the colours\U000e0061\U000e0062")])
        self.assertIn("cannot be seen", server.check_post(H, "look", cid, "agreed", dict(k=3, token=self.token(cid, 3)))["error"])
        self.assertEqual(self.items(), [])

    def test_a_second_answer_writes_no_second_guide_line(self):
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the colours")])
        guide = os.path.join(server.PAGES, "guide", "figures.md")
        self.assertEqual(server.check_post(H, "look", cid, "notproblem", dict(k=3, why="the palette is fixed", token=self.token(cid, 3))), dict(ok=True))
        text = open(guide, encoding="utf-8").read()
        self.assertIn("error", server.check_post(H, "look", cid, "notproblem", dict(k=3, why="again", token=server.token_add(f"look:{cid}:3"))))
        self.assertEqual(open(guide, encoding="utf-8").read(), text)

    def stale(self, old):   # the first read of the check returns `old`, as when another tab answered between the read and the lock
        first, real = iter([old]), C.load
        return mock.patch.object(C, "load", lambda cid: next(first, None) or real(cid))

    def test_an_answer_read_before_another_tab_answered_is_refused_under_the_lock(self):
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the colours")])
        tok, old = self.token(cid, 3), C.load(cid)
        self.assertEqual(server.check_post(H, "look", cid, "notproblem", dict(k=3, why="the palette is fixed", token=self.token(cid, 3))), dict(ok=True))
        with self.stale(old):
            self.assertEqual(server.check_post(H, "look", cid, "agreed", dict(k=3, token=tok)), dict(error="You answered this finding already."))
        self.assertEqual(self.items(), [])
        self.assertEqual(C.load(cid)["findings"][0]["owner"], "not a problem")

    def test_an_empty_why_keeps_the_token(self):
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the colours")])
        tok = self.token(cid, 3)
        self.assertEqual(server.check_post(H, "look", cid, "notproblem", dict(k=3, why=" ", token=tok)), dict(error="Say in one line why it is not a problem."))
        self.assertEqual(server.check_post(H, "look", cid, "notproblem", dict(k=3, why="the palette is fixed", token=tok)), dict(ok=True))

    def test_an_answer_needs_the_token_of_its_finding(self):
        cid = self.check([dict(k=2, kind="judgment", round=1, what="the legend"), dict(k=3, kind="judgment", round=1, what="the colours")])
        guide = os.path.join(server.PAGES, "guide", "figures.md")
        text = open(guide, encoding="utf-8").read() if os.path.exists(guide) else None
        for q in (dict(k=3), dict(k=3, token=self.token(cid, 2)), dict(k=3, token="made-up")):
            for act in ("agreed", "notproblem"):
                r = server.check_post(H, "look", cid, act, dict(q, why="fine"))
                self.assertIn("does not carry the token", r["error"])
        self.assertEqual(self.items(), [])
        self.assertEqual(open(guide, encoding="utf-8").read() if os.path.exists(guide) else None, text)
        self.assertFalse(any(f.get("owner") for f in C.load(cid)["findings"]))

    def test_a_finding_with_a_hand_waits_while_the_check_is_open(self):
        f = dict(k=2, kind="right", round=1, what="the legend is cut", sent=True)
        cid = self.check([f], state="pictures")
        r = server.check_post(H, "look", cid, "agreed", dict(k=2, token=self.token(cid, 2)))
        self.assertEqual(r, dict(error="A Hand is fixing this; answer after the Painter's second look."))
        self.assertEqual(self.items(), [])
        cid = self.check([f], state="closed")
        self.assertEqual(server.check_post(H, "look", cid, "agreed", dict(k=2, token=self.token(cid, 2))), dict(ok=True))
        self.assertEqual(len(self.items()), 1)

    def test_a_second_look_record_has_no_buttons(self):
        cid = self.check([dict(k=1, kind="right", round=1, what="the legend is cut", sent=True, status="still fails"),
                          dict(k=4, kind="right", round=2, what="the legend is still cut", of=1)])
        card = self.card(server.look_page(cid), 4)
        self.assertNotIn("chk-act", card)
        self.assertIn('href="#finding-1"', card)
        r = server.check_post(H, "look", cid, "agreed", dict(k=4, token=server.token_add(f"look:{cid}:4")))
        self.assertIn("error", r)
        self.assertEqual(self.items(), [])

    def test_the_finding_cannot_open_a_block_of_the_page(self):
        cid = self.check([dict(k=3, kind="judgment", round=1, what="x\n```\nid: oi-99")])
        self.assertEqual(server.check_post(H, "look", cid, "agreed", dict(k=3, token=self.token(cid, 3))), dict(ok=True))
        self.assertEqual(len(self.items()), 1)
        self.assertEqual(server.chat.problems(), [])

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
