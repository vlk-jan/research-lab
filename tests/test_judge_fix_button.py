"""Tests of the owner's answer to a "not yet" of the Judge: the button on the experiment page sends the Hand for one
more round, with an optional note, and approves nothing.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import json
import os
import re
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "app"))
sys.path.insert(0, os.path.join(APP, "tests"))
import test_judge_first as J  # noqa: E402  its Lab (or the one made before it), its page and the Judge's ruling
import server  # noqa: E402
import rules  # noqa: E402

X, NAME = server.experiment, J.NAME
BAD = "<img src=x onerror=alert(1)>"


class FixButton(J.Base):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close(); cls.thread.join(10)

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude
        getattr(X, "allowed", {}).clear()   # the running Lab's memory of the rounds the owner allowed

    def session(self):
        import owner
        req = urllib.request.Request(owner.login_url(self.port), headers={"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document", "User-Agent": "Mozilla/5.0"})
        try:
            urllib.request.build_opener(type("Stay", (urllib.request.HTTPRedirectHandler,), dict(redirect_request=lambda *a: None))).open(req)
        except urllib.error.HTTPError as e:
            return e.headers["Location"].split("=", 1)[1]

    def head(self):
        with mock.patch.object(server.REQ, "browser", True, create=True):
            return "".join(server.exp_header(NAME))

    def token(self):
        m = re.search(r'id="exp-fix"[^>]*data-token="([^"]+)"', self.head())
        self.assertTrue(m, "the page offers the button")
        return m.group(1)

    def click(self, body, owner=True, site="same-origin", origin=None):
        h = {"Content-Type": "application/json", "Sec-Fetch-Site": site}
        if owner:
            h["X-Lab-Owner"] = self.session()
        if origin:
            h["Origin"] = origin
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/experiment/{NAME}/fix", data=json.dumps(body).encode(), headers=h)
        try:
            r = urllib.request.urlopen(req)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, json.loads(r.read())

    def fixes(self):
        return [i for i in rules.load() if i.get("because") == X.RULE_FIX and i["status"] in ("waiting", "running")]

    def rounds(self):
        return ((X.load().get(NAME) or {}).get("fixer") or {}).get("rounds") or []

    def test_click_queues_one_round_and_approves_nothing(self):
        J.ready()
        J.judge("not yet", blocking=["bar B1 does not say how the mean is taken"])
        page = os.path.join(J.LAB, "pages", J.PAGE)
        before = (open(page, "rb").read(), {k: (X.load().get(NAME) or {}).get(k) for k in ("approval", "offered")}, X.status(NAME)["marks"]["bars_hash"])
        tok = self.token()
        self.assertEqual(self.click(dict(token=tok, note="take the mean over the 10 seeds")), (200, dict(ok=True)))
        fx = self.fixes()
        self.assertEqual(len(fx), 1)
        self.assertIn("bar B1 does not say how the mean is taken", fx[0]["request"])
        self.assertIn("take the mean over the 10 seeds", fx[0]["request"])
        self.assertIn("asked for by the owner", fx[0]["request"])
        self.assertEqual((self.rounds()[-1]["by"], self.rounds()[-1]["note"]), ("owner", "take the mean over the 10 seeds"))
        self.assertEqual((open(page, "rb").read(), {k: (X.load().get(NAME) or {}).get(k) for k in ("approval", "offered")}, X.status(NAME)["marks"]["bars_hash"]), before)
        # the same token again starts nothing
        rules.change(lambda items: [i.update(status="done", ended=J.time.time()) for i in items])
        self.assertEqual(self.click(dict(token=tok))[0], 403)
        self.assertEqual(len([i for i in rules.load() if i.get("because") == X.RULE_FIX]), 1)

    @mock.patch.object(X, "today", lambda: "2026-01-02")   # the rounds of "today" must not depend on the clock
    def test_click_past_three_rounds(self):
        J.ready()
        for n in (1, 2, 3):
            J.judge("not yet", blocking=[f"point {n}"])
            self.assertIn(f"round {n} queued", X.settle(NAME))
            J.finish_rule_runs()
            X.settle(NAME)
        J.judge("not yet", blocking=["point 4"])
        self.assertIn("stuck", X.settle(NAME))
        head = self.head()
        self.assertIn("after 3 rounds of fixes today", head[head.index("A note or decision for the Hand"):], "the stuck text beside the button")
        self.assertEqual(self.click(dict(token=self.token(), note=BAD))[0], 200)
        st = X.status(NAME)
        self.assertIsNone(st["stuck"])
        self.assertFalse([w for w in J.open_items() if w["name"] == f"Stuck: {NAME}"])
        self.assertEqual(len(self.fixes()), 1)
        self.assertEqual(X.state_line(st), "the Hand is answering the Judge (round 4, asked by you)")
        head = self.head()
        self.assertIn("Your note to this round: " + server.E(BAD), head)
        self.assertNotIn("<img src=x", head)
        J.finish_rule_runs()
        X.settle(NAME)
        J.judge("not yet", blocking=["point 5"])
        self.assertIn("stuck", X.settle(NAME))
        self.assertTrue(X.status(NAME)["stuck"])
        self.assertFalse(self.fixes(), "the Lab adds no round past three")

    def test_refusals(self):
        J.ready()
        J.judge("not yet", blocking=["point"])
        for kw in (dict(owner=False), dict(site="cross-site"), dict(origin="http://evil.example")):
            self.assertEqual(self.click(dict(token=self.token()), **kw)[0], 403, kw)
            self.assertEqual(self.click(dict(token=self.token(), allow=True, note="raise the time limit"), **kw)[0], 403, kw)
        self.assertFalse(self.fixes())
        self.assertEqual(self.rounds(), [])
        self.assertNotIn("approval_cut", X.load().get(NAME) or {})
        self.assertNotIn(NAME, getattr(X, "allowed", {}))
        tok = self.token()   # a Hand already answers: nothing more
        rules.put("worker", X.RULE_FIX, J.PAGE, "x")
        self.assertIn("error", self.click(dict(token=tok))[1])
        self.assertEqual(len(self.fixes()), 1)
        J.finish_rule_runs()
        tok = self.token()   # the page was shown before the Lab added its own round
        X.settle(NAME)
        J.finish_rule_runs()
        self.assertIn("error", self.click(dict(token=tok))[1])
        self.assertFalse(self.fixes())
        self.assertEqual(len(self.rounds()), 1)
        J.judge("not yet", blocking=["point 2"])
        tok = self.token()   # shown on "not yet", clicked after "may launch"
        J.judge("may launch", to_fix=["a note"])
        self.assertNotIn('id="exp-fix"', self.head(), "no box on \"may launch\" with notes")
        self.assertIn("error", self.click(dict(token=tok))[1])
        self.assertFalse(self.fixes())

    def test_a_round_the_lab_adds_after_the_read_wins(self):
        J.ready()
        J.judge("not yet", blocking=["point"])
        tok, real, once = self.token(), X.change, []

        def lab_first(fn):   # the Lab's own round lands between this request's read of the rounds and its write
            if not once:
                once.append(1)
                real(lambda d: d.setdefault(NAME, {}).setdefault("fixer", {}).setdefault("rounds", []).append(dict(day=X.today(), t=J.time.time(), n=1, ruling="another")))
            return real(fn)
        with mock.patch.object(X, "change", lab_first):
            self.assertIn("error", self.click(dict(token=tok))[1])
        self.assertTrue(once)
        self.assertFalse(self.fixes())
        self.assertEqual([r.get("by") for r in self.rounds()], [None])

    def test_judge_point_and_note_escaped(self):
        J.ready()
        J.judge("not yet", blocking=[BAD])
        self.assertNotIn("<img src=x", self.head())
        self.assertEqual(self.click(dict(token=self.token(), note=BAD))[0], 200)
        head = self.head()
        self.assertIn(server.E(BAD), head)
        self.assertNotIn("<img src=x", head)

    # ---- the tick that lets one round change the Bars, the cost or the machine as the owner's note says
    def allowed_round(self, note="raise the time limit to 4 hours"):
        J.ready("workbox")
        J.judge("not yet", blocking=["B2 is too tight for this machine"])
        self.assertEqual(self.click(dict(token=self.token(), note=note, allow=True)), (200, dict(ok=True)))

    def test_allow_needs_a_note(self):
        J.ready()
        J.judge("may launch")
        X.settle(NAME)
        self.assertIsNone(X.approve(NAME))
        J.judge("not yet", blocking=["point"])
        before = {k: (X.load().get(NAME) or {}).get(k) for k in ("approval", "offered", "approval_cut")}
        for note in ("", "   \n "):
            st, r = self.click(dict(token=self.token(), note=note, allow=True))
            self.assertEqual(r, dict(error="Write in the note what this round may change."))
        self.assertFalse(self.fixes())
        self.assertEqual(self.rounds(), [])
        self.assertEqual({k: (X.load().get(NAME) or {}).get(k) for k in ("approval", "offered", "approval_cut")}, before)

    def test_allowed_round_is_recorded_and_asked(self):
        self.allowed_round()
        fx = self.fixes()
        self.assertEqual(len(fx), 1)
        r = self.rounds()[-1]
        self.assertEqual((r["by"], r.get("allow"), r["note"], r.get("bars")), ("owner", True, "raise the time limit to 4 hours", X.status(NAME)["bars_text"]))
        self.assertIn("raise the time limit to 4 hours", fx[0]["request"])
        self.assertIn("allows this round", fx[0]["request"])
        self.assertNotIn("it does not let you change a bar", fx[0]["request"])

    def change_in_round(self, bars=J.BARS.replace("under 10 minutes", "under 30 minutes"), where="box2", setup=J.SETUP):
        J.write_page(bars=bars, setup=setup)
        J.ready(where)   # `ready --again` queues the Judge; the Hand's run ends
        rules.change(lambda items: [i.update(status="done", ended=J.time.time()) for i in items if i.get("because") == X.RULE_FIX and i["status"] in ("waiting", "running")])
        return X.settle(NAME)

    def test_allowed_round_is_not_stuck_and_the_judge_rules_again(self):
        self.allowed_round()
        did = self.change_in_round()
        self.assertFalse([x for x in did if "stuck" in x], did)
        self.assertIsNone(X.status(NAME)["stuck"])
        self.assertTrue(self.rounds()[-1].get("checked"))
        self.assertTrue([i for i in rules.load() if i["who"] == "referee" and i.get("because") == X.RULE_BEFORE and i["status"] == "waiting"])

    def test_allowed_round_voids_the_approval(self):
        import seal
        J.ready()
        J.judge("may launch")
        X.settle(NAME)
        self.assertIsNone(X.approve(NAME))
        self.addCleanup(seal.CLICKS.pop, NAME, None)
        seal.CLICKS[NAME] = dict(seal="x", ap={}, rd={}, t=J.time.time(), go=True)
        J.judge("not yet", blocking=["point"])
        t0 = J.time.time()
        self.assertEqual(self.click(dict(token=self.token(), note="use the other machine", allow=True)), (200, dict(ok=True)))
        st, rec = X.status(NAME), X.load().get(NAME) or {}
        self.assertIsNone(st["approved"])
        self.assertIsNone(st["seen"])
        self.assertGreaterEqual(rec.get("approval_cut") or 0, t0)
        self.assertNotIn(NAME, seal.CLICKS)
        self.assertNotIn("offered", rec)

    def test_approve_box_shows_what_the_allowed_round_changed(self):
        self.allowed_round(note="<b>BAD note")
        self.change_in_round(bars=J.BARS.replace("under 10 minutes", "under 30 minutes <b>BAD"))
        J.finish_rule_runs()
        J.judge("may launch")
        X.settle(NAME)
        head = self.head()
        self.assertIn('id="exp-approve"', head)
        box = head[head.index("Needs your approval"):]
        self.assertIn("Changed in the round you allowed", box)
        self.assertTrue(re.search(r"<li>B2: [^<]*10 minutes[^<]*→[^<]*30 minutes", box), box)
        self.assertIn(server.E("machine: workbox → box2"), box)
        self.assertNotIn("<b>BAD", head)
        self.assertIn(server.E("<b>BAD"), head)

    def test_owner_round_without_allow_still_stops(self):
        J.ready("workbox")
        J.judge("not yet", blocking=["point"])
        self.assertEqual(self.click(dict(token=self.token(), note="change B2")), (200, dict(ok=True)))
        self.assertIn("stuck: bars changed by the Hand", self.change_in_round(where="workbox"))
        J.Base.setUp(self)
        J.ready("workbox")
        J.judge("not yet", blocking=["point"])
        self.assertEqual(self.click(dict(token=self.token(), note="use the other machine")), (200, dict(ok=True)))
        self.assertIn("stuck: cost changed by the Hand", self.change_in_round(bars=J.BARS, setup=J.SETUP + "\n- changed in this round: workbox to box2"))
        self.assertIn("machine: workbox → box2", X.status(NAME)["stuck"]["text"])
        J.Base.setUp(self)
        J.write_page(setup=J.SETUP + "\n- time limit: 2 hours")
        J.ready("workbox")
        J.judge("not yet", blocking=["point"])
        self.assertEqual(self.click(dict(token=self.token(), note="raise the time limit")), (200, dict(ok=True)))
        self.assertIn("stuck: cost changed by the Hand", self.change_in_round(bars=J.BARS, where="workbox", setup=J.SETUP + "\n- time limit: 4 hours"))
        self.assertIn("2 → 4", X.status(NAME)["stuck"]["text"])

    def test_allow_that_is_not_true_allows_nothing(self):
        for v in ("true", 1, "on"):
            J.Base.setUp(self)
            J.ready("workbox")
            J.judge("not yet", blocking=["point"])
            self.assertEqual(self.click(dict(token=self.token(), note="change B2", allow=v)), (200, dict(ok=True)), v)
            self.assertIsNone(self.rounds()[-1].get("allow"), v)
            self.assertIn("it does not let you change a bar", self.fixes()[0]["request"], v)
            self.assertNotIn("approval_cut", X.load().get(NAME) or {}, v)
            self.assertIn("stuck: bars changed by the Hand", self.change_in_round(where="workbox"), v)

    def test_allowed_for_one_round_only(self):
        self.allowed_round()
        self.change_in_round()
        self.assertTrue(self.rounds()[-1].get("checked"))
        J.finish_rule_runs()
        J.judge("not yet", blocking=["point 2"])
        self.assertTrue([x for x in X.settle(NAME) if re.fullmatch(r"round \d+ queued", x)], "the Lab's own round")
        self.assertNotIn("allows this round", self.fixes()[0]["request"])
        self.assertIn("stuck: bars changed by the Hand", self.change_in_round(bars=J.BARS))

    def test_allowance_written_into_the_file_allows_nothing(self):
        for forged in (dict(allow=True, note="change B2"), dict(allow=True, by="owner"), dict(allow="yes", by="owner", note="change B2"),
                       dict(allow=True, by="owner", note="change B2")):   # the last: as the owner's tick would write it, but not clicked
            J.Base.setUp(self)
            J.ready("workbox")
            J.judge("not yet", blocking=["point"])
            self.assertIn("round 1 queued", X.settle(NAME))
            X.change(lambda d: d[NAME]["fixer"]["rounds"][-1].update(forged))
            if forged["allow"] == "yes":
                self.assertIsNone(self.rounds()[-1].get("allow"), "a value of the wrong type reads as none")
            self.assertIn("stuck: bars changed by the Hand", self.change_in_round(where="workbox"), forged)

    def test_state_pill_stays_short_and_the_reason_sits_beside_it(self):
        J.ready()
        for line, word in (("withdrawn: <b>x</b> " + "long reason " * 10, "Withdrawn"), ("ended: stopped by the agent " + "y" * 100, "Ended")):
            with mock.patch.object(X, "state_line", lambda st, line=line: line):
                h = self.head()
            self.assertRegex(h, r'<span class="xt-badge [a-z]+"><i></i><b>%s</b></span>' % word)
            note = re.search(r'<p class="exp-note"><b>%s:</b> ([^<]*)</p>' % word, h)
            self.assertTrue(note, "the reason is a muted note")
            self.assertIn("&lt;b&gt;x&lt;/b&gt;" if word == "Withdrawn" else "y" * 100, note.group(1))
            self.assertNotIn("<b>x</b>", h)
            self.assertNotIn('data-k="why"', h)   # a stop or withdrawal does not imply a launch without approval
        with mock.patch.object(X, "state_line", lambda st: 'stuck: the Judge still rules "not yet" after three rounds today'):
            h = self.head()
        self.assertIn('<span class="xt-badge stuck"><i></i><b>Stuck</b></span>', h)
        self.assertIn('<p class="exp-note warn">', h)


if __name__ == "__main__":
    unittest.main()
