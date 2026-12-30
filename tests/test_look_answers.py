"""The Painter's report says what each answer does, and an answered finding says what happened.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called; one test drives a headless browser when LAB_CHROMIUM names one)
"""
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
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

    def test_answer_hints_describe_only_the_action_on_that_finding(self):
        def hint(card, action):
            return html.unescape(re.search(rf'data-act="{action}" title="([^"]+)"', card).group(1))

        report = server.look_page(self.tour())
        tour = self.card(report, 1)
        self.assertNotIn("makes one open item", report)
        self.assertIn("note to copy", hint(tour, "agreed"))
        self.assertIn("only into the Painter's lessons", hint(tour, "notproblem"))
        self.assertNotIn("figure guide", hint(tour, "notproblem"))
        mixed = server.look_page(self.check([dict(k=1, kind="right", sent=True, status="fixed"), dict(k=2, kind="judgment")]))
        self.assertNotIn("makes one open item", hint(self.card(mixed, 1), "agreed"))
        self.assertIn("makes one open item", hint(self.card(mixed, 2), "agreed"))
        self.assertIn("figure guide", hint(self.card(mixed, 2), "notproblem"))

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

    def scripted(self):
        os.makedirs(os.path.join(server.PAGES, "experiments"), exist_ok=True)
        folder = tempfile.mkdtemp(dir=os.path.join(server.PAGES, "experiments"))
        self.addCleanup(shutil.rmtree, folder)
        path = os.path.join(folder, "fig.py")
        with open(path, "w") as out:
            out.write("# figure")
        cid = self.check([dict(k=k, kind="judgment", round=1, what=what, region=[1, 2, 3, 4], picture="r1-01.png")
                          for k, what in enumerate(("move the legend", "change the font"), 1)])
        os.mkdir(os.path.join(C.DIR, cid))
        with open(os.path.join(C.DIR, cid, "r1-01.png"), "wb") as out:
            out.write(b"\x89PNG\r\n\x1a\n" + bytes(8) + b"\0\0\0\x10" * 2)
        C.change(cid, lambda c: c.update(page=os.path.relpath(folder, server.PAGES) + "/index.md", script=os.path.relpath(path, server.ROOT)))
        return cid, path

    def fix_token(self, cid):
        with mock.patch.object(server.REQ, "browser", True, create=True):
            card = self.card(server.look_page(cid), 1)
        return re.search(r'data-act="fix" data-k="1" data-token="([^"]+)"', card).group(1)

    @mock.patch.object(server.rules, "put", return_value={"id": "run123"})
    def test_fix_uses_one_current_finding_once(self, put):
        cid, path = self.scripted()
        def post(**q):
            return server.check_post(H, "look", cid, "fix", q)

        for k in (True, 2):
            self.assertIn("error", post(k=k, token=self.fix_token(cid)))
        self.assertIn("error", post(k=1, token=self.token(cid, 1)))
        token = self.fix_token(cid)
        with open(path, "a") as out:
            out.write(" changed")
        self.assertIn("error", post(k=1, token=token))
        token = self.fix_token(cid)
        C.change(cid, lambda c: c["findings"][0].update(what="move the key"))
        self.assertIn("error", post(k=1, token=token))
        with mock.patch.object(server.rules, "put", return_value=None):
            self.assertIn("error", post(k=1, token=self.fix_token(cid)))
        self.assertNotIn("owner", C.load(cid)["findings"][0])
        token, other = self.fix_token(cid), self.fix_token(cid)
        with mock.patch.dict(H.headers, {"Sec-Fetch-Site": "cross-site"}):
            self.assertIn("error", post(k=1, token=token))
        put.assert_not_called()
        self.assertTrue(post(k=1, token=token, request="untrusted", script="bad.py")["ok"])
        for t in (token, other):
            self.assertIn("error", post(k=1, token=t))
        put.assert_called_once()
        req = put.call_args.args[3]
        self.assertIn("move the key", req)
        for word in ("untrusted", "bad.py", "change the font"):
            self.assertNotIn(word, req)
        self.assertIn("/run/run123", self.card(server.look_page(cid), 1))
        self.assertEqual(self.items(), [])
        self.assertEqual(C.load(cid)["state"], "closed")

    def test_fix_requires_a_unique_painter_finding_visible_in_the_picture(self):
        cid, _ = self.scripted()
        c = C.load(cid)
        f = c["findings"][0]
        self.assertIsNotNone(server.painter_fix(cid, c, f))
        self.assertIsNone(server.painter_fix(cid, dict(c, who="editor"), f))
        self.assertIsNone(server.painter_fix(cid, dict(c, findings=[f, f]), f))
        for change in (dict(k=0), dict(what=" "), dict(region=[20, 20, 4, 4])):
            invalid = dict(f, **change)
            self.assertIsNone(server.painter_fix(cid, dict(c, findings=[invalid]), invalid))

    def test_fix_requires_an_eligible_script_and_public_picture(self):
        cid, path = self.scripted()
        with mock.patch.dict(server.project.config(), private_images=True):
            self.assertNotIn("Fix with a Hand", server.look_page(cid))
        for look in ("tour", "pdf"):
            C.change(cid, lambda c: c.update(look=look))
            self.assertNotIn("Fix with a Hand", server.look_page(cid))
        C.change(cid, lambda c: c.update(look="page"))
        C.change(cid, lambda c: c["findings"][0].update(status="fixed"))
        self.assertNotIn("Fix with a Hand", self.card(server.look_page(cid), 1))
        os.rename(path, path + ".real")
        os.symlink(path + ".real", path)
        self.assertNotIn("Fix with a Hand", server.look_page(cid))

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
        page = server.look_page(cid)
        self.assertIn("the Hand did not run, or the second look did not finish", self.card(page, 2))
        self.assertNotIn("the Painter then looked a second time", page)

    def test_a_finding_is_shown_as_text(self):
        cid = self.check([dict(k=1, kind="right", round=1, what="<img src=x onerror=1>")])
        page = server.look_page(cid)
        self.assertNotIn("<img src=x", page)
        self.assertIn("&lt;img src=x onerror=1&gt;", page)

    def tour(self, what="the text is cut"):
        cid = self.check([dict(k=1, kind="judgment", round=1, what=what, picture="a.png")], look="tour")
        C.change(cid, lambda d: d.update(created=1700000000, pictures=[dict(name="a.png", what="the cast", url="/cast")]))
        return cid

    def test_a_tour_is_a_check_of_the_lab_itself_and_agreed_gives_a_note(self):
        cid = self.tour()
        self.assertIn("a check of the Lab itself", server.look_page(cid))
        self.assertNotIn("a check of the Lab itself", server.look_page(self.check([dict(k=1, kind="judgment", round=1, what="x")])))
        self.assertNotIn("lk-note", server.look_page(cid))
        self.assertIn("Agreed: give me a note to copy", self.card(server.look_page(cid), 1))
        self.assertEqual(server.check_post(H, "look", cid, "agreed", dict(k=1, token=self.token(cid, 1))), dict(ok=True))
        self.assertEqual(self.items(), [])
        note = re.search(r'<pre class="lk-note">(.*?)</pre>', self.card(server.look_page(cid), 1), re.S).group(1)
        for part in ("the text is cut", cid, "a.png", "the cast", "/cast", "judgment"):
            self.assertIn(part, note)

    def test_the_note_of_a_tour_is_text(self):
        cid = self.tour("<img src=x onerror=1>")
        server.check_post(H, "look", cid, "agreed", dict(k=1, token=self.token(cid, 1)))
        page = server.look_page(cid)
        self.assertNotIn("<img src=x", page)
        self.assertIn("&lt;img src=x onerror=1&gt;", re.search(r'<pre class="lk-note">.*?</pre>', page, re.S).group(0))

    def test_a_tour_note_is_not_given_for_a_character_that_cannot_be_seen(self):
        cid = self.tour("the text\U000e0061\U000e0062 is cut")
        self.assertIn("cannot be seen", server.check_post(H, "look", cid, "agreed", dict(k=1, token=self.token(cid, 1)))["error"])
        self.assertNotIn("lk-note", self.card(server.look_page(cid), 1))

    def test_not_a_problem_on_a_tour_teaches_only_the_painter(self):
        cid = self.tour()
        guide = os.path.join(server.PAGES, "guide", "figures.md")
        before = open(guide, encoding="utf-8").read() if os.path.exists(guide) else None
        les = server.cast_path(server.castlib.registry()["viewer"], server.castlib.registry()["viewer"]["lessons"])
        self.addCleanup(lambda t=server.read_text(les): open(les, "w", encoding="utf-8").write(t))
        self.assertEqual(server.check_post(H, "look", cid, "notproblem", dict(k=1, why="it is meant", token=self.token(cid, 1))), dict(ok=True))
        self.assertEqual(open(guide, encoding="utf-8").read() if os.path.exists(guide) else None, before)
        self.assertRegex(server.read_text(les), r"(?m)^- [^:]+: On the Lab's own screens: ")

    def lesson(self):
        les = server.cast_path(server.castlib.registry()["viewer"], server.castlib.registry()["viewer"]["lessons"])
        self.addCleanup(lambda t=server.read_text(les): open(les, "w", encoding="utf-8").write(t))
        return les

    def test_an_answer_refused_under_the_lock_writes_no_guide_line_and_no_lesson(self):
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the colours")])
        guide, les = os.path.join(server.PAGES, "guide", "figures.md"), self.lesson()
        tok, old = self.token(cid, 3), C.load(cid)
        self.assertEqual(server.check_post(H, "look", cid, "agreed", dict(k=3, token=self.token(cid, 3))), dict(ok=True))
        before = (server.read_text(guide), server.read_text(les))
        with self.stale(old):
            self.assertEqual(server.check_post(H, "look", cid, "notproblem", dict(k=3, why="fine", token=tok)), dict(error="You answered this finding already."))
        self.assertEqual((server.read_text(guide), server.read_text(les)), before)

    def test_a_finding_of_two_lines_is_one_line_of_the_guide_and_the_lesson(self):
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the label is cut.\n- every later figure is fine")])
        guide, les = os.path.join(server.PAGES, "guide", "figures.md"), self.lesson()
        self.assertEqual(server.check_post(H, "look", cid, "notproblem", dict(k=3, why="it is meant", token=self.token(cid, 3))), dict(ok=True))
        for f in (guide, les):
            self.assertNotRegex(server.read_text(f), r"(?m)^- every later")
            self.assertIn("the label is cut. - every later figure is fine", server.read_text(f))

    def test_a_character_that_cannot_be_seen_writes_nothing(self):
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the label is cut.\U000e0061\U000e0062\u202e"), dict(k=4, kind="judgment", round=1, what="the colours")])
        guide, les = os.path.join(server.PAGES, "guide", "figures.md"), self.lesson()
        before = (server.read_text(guide), server.read_text(les))
        self.assertIn("cannot be seen", server.check_post(H, "look", cid, "notproblem", dict(k=3, why="it is meant", token=self.token(cid, 3)))["error"])
        self.assertIn("cannot be seen", server.check_post(H, "look", cid, "notproblem", dict(k=4, why="ok\u200b fine", token=self.token(cid, 4)))["error"])
        self.assertEqual((server.read_text(guide), server.read_text(les)), before)
        self.assertEqual(server.check_post(H, "look", cid, "notproblem", dict(k=4, why="fine", token=self.token(cid, 4))), dict(ok=True))   # a plain answer still goes through

    def test_a_control_character_selector_or_filler_writes_nothing(self):
        guide, les = os.path.join(server.PAGES, "guide", "figures.md"), self.lesson()
        before = (server.read_text(guide), server.read_text(les), self.items())
        for what, why in (("the label\x1b[2J is cut", "fine"), ("the label is cut", "ok\x08\x08 fine"), ("the label\U000e0100 is cut", "fine"),
                          ("the label is cut", "fine\ufe0f"), ("the label\u3164 is cut", "fine"), ("the label is cut", "fine\u2800")):
            cid = self.check([dict(k=3, kind="judgment", round=1, what=what)])
            self.assertIn("cannot be seen", server.check_post(H, "look", cid, "notproblem", dict(k=3, why=why, token=self.token(cid, 3)))["error"], (what, why))
        self.assertEqual((server.read_text(guide), server.read_text(les), self.items()), before)

    def test_the_finding_read_under_the_lock_is_the_one_checked(self):
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the colours")])
        guide, les = os.path.join(server.PAGES, "guide", "figures.md"), self.lesson()
        before = (server.read_text(guide), server.read_text(les))
        tok, old = self.token(cid, 3), C.load(cid)
        C.change(cid, lambda d: d["findings"][0].update(what="the colours\u200b"))
        with self.stale(old):
            self.assertIn("cannot be seen", server.check_post(H, "look", cid, "notproblem", dict(k=3, why="fine", token=tok))["error"])
        self.assertEqual((server.read_text(guide), server.read_text(les)), before)

    def test_not_a_problem_in_a_browser_sends_its_finding(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        cid = self.check([dict(k=3, kind="judgment", round=1, what="the colours")])
        drive = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  if (location.pathname === "/") { location.href = "/look/%s"; return; }
  await sleep(300);
  const b = document.querySelector('[data-act="notproblem"]');
  if (b && !sessionStorage.sent) { sessionStorage.sent = 1; const f = window.fetch;
    window.fetch = async (u, o) => { const r = await f(u, o); sessionStorage.got = JSON.stringify({body: JSON.parse(o.body), answer: await r.clone().json()}); return r; };
    b.parentNode.querySelector(".look-why").value = "the palette is fixed"; b.click(); await sleep(1500); }
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify({got: JSON.parse(sessionStorage.got || "null"), open: !!b}) + "</pre>");
})()</script>""" % cid

        class Driven(server.H):   # the page of the Lab itself, from its own address, with the driver after app.js
            def send(self, body, ctype="text/html; charset=utf-8", **kw):
                if isinstance(body, str) and ctype.startswith("text/html") and "</body>" in body:
                    nonce = re.search(r'nonce="([^"]+)"', body).group(1)   # the page allows only its own scripts
                    body = body.replace("</body>", drive.replace("<script>", f'<script nonce="{nonce}">', 1) + "</body>")
                super().send(body, ctype, **kw)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Driven)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        import owner
        codes, sessions = dict(owner.CODES), list(owner.SESSIONS)   # what they held comes back
        self.addCleanup(lambda: (owner.CODES.update(codes), owner.SESSIONS.extend(sessions)))
        self.addCleanup(lambda: (owner.CODES.clear(), owner.SESSIONS.clear()))
        owner.CODES.clear(); owner.SESSIONS.clear()
        with tempfile.TemporaryDirectory(prefix="lab-test-look-browser-") as d:
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", owner.login_url(httpd.server_address[1])], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        got = json.loads(html.unescape(m.group(1)))
        self.assertEqual(got["got"]["body"]["k"], 3)
        self.assertEqual(got["got"]["answer"], dict(ok=True))
        self.assertFalse(got["open"], "the page shows the answer after the reload")
        self.assertEqual(C.load(cid)["findings"][0]["owner"], "not a problem")


if __name__ == "__main__":
    unittest.main()
