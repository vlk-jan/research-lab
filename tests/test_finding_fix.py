"""A Hand for one authenticated blocking point. Exercise the POST without opening a socket."""
import io
import json
import os
import re
import sys
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
import test_judge_first as J  # noqa: E402
import server  # noqa: E402
import logbook  # noqa: E402
import owner  # noqa: E402

X = server.experiment


class FindingFix(J.Base):
    def setUp(self):
        super().setUp()
        J.ready()
        me = dict(kind="rule", id="judge", rule_run="judge", who="referee", t=1)
        row = dict(run="abcdef123456", who="referee", started=2, status="done", name="Review", page=J.PAGE,
                   ruling="not yet", blocking=["first <point>", "second point", "hidden\u200bpoint"], to_fix=["extra note"])
        self.enterContext(mock.patch.dict(logbook.JUDGE_POINTS, clear=True))
        self.enterContext(mock.patch.object(owner, "SESSIONS", ["session"]))
        self.enterContext(mock.patch.object(server.REQ, "browser", True, create=True))
        with mock.patch.object(logbook, "caller", return_value=me):
            self.assertEqual(logbook.post(dict(state=server.STATE, row=row), "key"), dict(ok=True))

    def tokens(self):
        head = "".join(server.exp_header(J.NAME))
        self.assertNotIn("first <point>", head)
        return re.findall(r'data-fix-point="[0-9]+"[^>]*data-token="([^"]+)"', head)

    def click(self, token, point=0, session="session", site="same-origin", origin="http://localhost:8000", **body):
        h = server.H.__new__(server.H)
        h.path = f"/api/experiment/{J.NAME}/fix-point/{point}"
        h.server = mock.Mock(server_address=("127.0.0.1", 8000))
        data = json.dumps(dict(token=token, **body)).encode()
        h.headers = {"Host": "localhost:8000", "Origin": origin, "Sec-Fetch-Site": site,
                     "Content-Length": str(len(data)), "X-Lab-Owner": session}
        h.rfile = io.BytesIO(data)
        h.send = mock.Mock()
        h.do_POST()
        return h.send.call_args.kwargs.get("code", 200)

    def test_scoped_round(self):
        a, b = self.tokens()
        self.assertEqual(self.click(b, 1, allow=True, note="forged", request="forged"), 200)
        runs = [r for r in X.rules.load() if r["who"] == "worker"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["because"], X.RULE_FIX)
        self.assertEqual(runs[0]["round"], 1)
        self.assertEqual(owner.fix_rounds(X, J.NAME)[0]["run"], runs[0]["id"])
        request = runs[0]["request"]
        self.assertIn("second point", request)
        self.assertIn("Fix only blocking point 2", request)
        self.assertIn("Change no bar", request)
        for text in ("first <point>", "extra note", "forged"):
            self.assertNotIn(text, request)
        self.assertNotIn("allow", owner.fix_rounds(X, J.NAME)[0])
        self.assertFalse(X.load()[J.NAME].get("approval"))
        J.finish_rule_runs()
        self.assertEqual(self.click(b, 1), 403)
        self.assertEqual(self.click(a), 403)

    def test_guards(self):
        a, b = self.tokens()
        for kw in (dict(session=""), dict(site="cross-site"), dict(origin="http://localhost:8001"), dict(point=1), {}):
            self.assertEqual(self.click(a, **kw), 403)
        self.assertEqual(self.click("", 1), 403)
        self.assertEqual(self.click(b, 2), 403)
        self.assertFalse(owner.fix_rounds(X, J.NAME))

    def test_stale_and_unverified(self):
        a, b = self.tokens()
        with open(os.path.join(J.LAB, "pages", J.PAGE), "a") as f:
            f.write("\n## Other\nChanged\n")
        self.assertEqual(self.click(a), 403)
        server.castlib.log_change("referee", "abcdef123456", lambda row: dict(row, blocking=["forged", "second point"]))
        self.assertFalse(self.tokens())
        self.assertEqual(self.click(b, 1), 403)
        self.assertFalse(owner.fix_rounds(X, J.NAME))

    def test_changed_while_claiming_round(self):
        a, _ = self.tokens()
        change = X.change

        def edit_first(fn):
            change(lambda d: d[J.NAME]["ready"].update(minutes=42))
            return change(fn)

        with mock.patch.object(X, "change", edit_first):
            self.assertEqual(self.click(a), 403)
        self.assertFalse(owner.fix_rounds(X, J.NAME))

    def test_full_round_token_is_separate(self):
        head = "".join(server.exp_header(J.NAME))
        token = re.search(r'id="exp-fix"[^>]*data-token="([^"]+)"', head).group(1)
        self.assertEqual(self.click(token), 403)
        self.assertFalse(owner.fix_rounds(X, J.NAME))

    def test_ruling_inherits_page_from_authenticated_start(self):
        me = dict(kind="rule", id="another", rule_run="another", who="referee", t=1)
        base = dict(run="abcdef123457", who="referee", started=2, name="Review")
        with mock.patch.object(logbook, "caller", return_value=me):
            for row in (dict(base, status="running", page=J.PAGE), dict(base, status="done", ruling="not yet", blocking=["new point"])):
                self.assertEqual(logbook.post(dict(state=server.STATE, row=row), "key"), dict(ok=True))
        tokens = self.tokens()
        self.assertEqual(len(tokens), 1)
        self.assertEqual(self.click(tokens[0]), 200)

    def test_failed_queue_preserves_stuck_and_releases_round_for_fresh_click(self):
        X.stuck_set(J.NAME, "needs a decision")
        before = X.status(J.NAME)["stuck"]
        for refusal in (None, OSError("disk full")):
            token = self.tokens()[0]
            with mock.patch.object(X.rules, "put", return_value=None, side_effect=refusal):
                self.assertEqual(self.click(token), 403)
            self.assertEqual(self.click(token), 403)
            self.assertFalse(owner.fix_rounds(X, J.NAME))
            self.assertEqual(X.status(J.NAME)["stuck"], before)
            self.assertTrue(any(w["name"] == f"Stuck: {J.NAME}" for w in J.open_items()))
        self.assertEqual(self.click(self.tokens()[0]), 200)
        self.assertIsNone(X.status(J.NAME)["stuck"])
        self.assertEqual(len(owner.fix_rounds(X, J.NAME)), 1)

    def test_rollback_does_not_replace_later_edits(self):
        newer = dict(day=X.today(), t=99, n=2, run="other")

        def refuse(*a, **kw):
            def edit(d):
                f = d[J.NAME]["fixer"]
                f["rounds"].append(newer)
                f["stuck"] = dict(text="new issue")
                d[J.NAME]["ready"]["minutes"] = 42
            X.change(edit)
            return None

        token = self.tokens()[0]
        with mock.patch.object(X.rules, "put", refuse):
            self.assertEqual(self.click(token), 403)
        self.assertEqual(owner.fix_rounds(X, J.NAME), [newer])
        self.assertEqual(X.status(J.NAME)["stuck"]["text"], "new issue")
        self.assertEqual(X.load()[J.NAME]["ready"]["minutes"], 42)

    def test_success_only_updates_its_own_round(self):
        X.stuck_set(J.NAME, "original")
        put = X.rules.put
        newer = dict(day=X.today(), t=99, n=2, run="other")

        def enqueue(*a, **kw):
            item = put(*a, **kw)

            def edit(d):
                f = d[J.NAME]["fixer"]
                f["rounds"].append(newer)
                f["stuck"] = dict(text="new issue")
            X.change(edit)
            return item

        token = self.tokens()[0]
        with mock.patch.object(X.rules, "put", enqueue):
            self.assertEqual(self.click(token), 200)
        first, last = owner.fix_rounds(X, J.NAME)
        self.assertEqual(last, newer)
        self.assertEqual(first["run"], X.status(J.NAME)["fixer_live"]["id"])
        self.assertEqual(X.status(J.NAME)["stuck"]["text"], "new issue")

    def test_prior_rollback_during_enqueue_keeps_successful_round_and_grant(self):
        older = dict(day=X.today(), t=99, n=1, by="owner")
        X.change(lambda d: d[J.NAME].setdefault("fixer", {}).update(rounds=[older]))
        put = X.rules.put

        def enqueue(*a, **kw):
            item = put(*a, **kw)
            X.change(lambda d: d[J.NAME]["fixer"]["rounds"].remove(older))
            return item

        with (mock.patch.object(server, "approve_refusal", return_value=None), mock.patch.dict(X.allowed, clear=True),
              mock.patch.object(X.rules, "put", enqueue)):
            self.assertTrue(owner.fix_round(None, J.NAME, dict(note="lower the time", allow=True))["ok"])
            remaining, = owner.fix_rounds(X, J.NAME)
            self.assertEqual(remaining["run"], X.status(J.NAME)["fixer_live"]["id"])
            self.assertEqual(X.allowed[J.NAME], remaining["t"])

    def test_no_permission_or_approval_change_on_full_round_failure(self):
        X.change(lambda d: d[J.NAME].update(approval_cut=123, offered="old"))
        with (mock.patch.object(server, "approve_refusal", return_value=None), mock.patch.dict(X.allowed, clear=True),
              mock.patch.object(X.rules, "put", side_effect=OSError("disk full"))):
            self.assertIn("error", owner.fix_round(None, J.NAME, dict(note="lower the time", allow=True)))
            self.assertNotIn(J.NAME, X.allowed)
        self.assertFalse(owner.fix_rounds(X, J.NAME))
        self.assertEqual(X.load()[J.NAME]["approval_cut"], 123)
        self.assertEqual(X.load()[J.NAME]["offered"], "old")

    def test_no_memory_no_button(self):
        a, _ = self.tokens()
        logbook.JUDGE_POINTS.clear()
        self.assertFalse(self.tokens())
        self.assertIn("Verification expires on restart", "".join(server.exp_header(J.NAME)))
        self.assertEqual(self.click(a), 403)
