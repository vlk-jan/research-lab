"""Tests of the mark of a scored experiment: a tick when the Tracker audited it and no reviewer left a point open, a
triangle (naming who and how many) when any reviewer's flag or return is still open, a dot when it is not audited and
nothing is open. An agent can settle a ruling that has no note.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The Lab is the one the other modules share; every file touched is given back as it was. The index of experiments is
never reset between steps, so the steps also prove that it is computed again when a note or a check changes.
"""
import atexit
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-open-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import server  # noqa: E402
import cast  # noqa: E402
import checks  # noqa: E402
import experiment  # noqa: E402
import ownernote  # noqa: E402

NAME = "2026-12-20-probe-run"
PAGE = f"experiments/{NAME}/index.md"
NOTE = dict(verdict="Speed is off.", effect="The run took twice as long.", todo="Nothing.", level="result")


class OpenPoints(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude or codex
        for f in [experiment.FILE, ownernote.side_path(server.STATE)] + [cast.log_path(c) for c in ("audit", "referee", "viewer", "skeptic")]:
            old = open(f, "rb").read() if os.path.exists(f) else None
            self.addCleanup(lambda f=f, old=old: open(f, "wb").write(old) if old is not None else os.path.exists(f) and os.remove(f))
            if old is not None:
                os.remove(f)
        folder = os.path.join(server.PAGES, "experiments", NAME)
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        open(os.path.join(folder, "index.md"), "w", encoding="utf-8").write("# Probe run\n")
        self.t = time.time()
        experiment.save({NAME: dict(launch=dict(t=self.t - 60, exit=0), ended=self.t - 30, scored=self.t)})
        self.n = 0

    def rule(self, who, ruling, note=None, link=None):
        self.n += 1
        run = f"{who}-{self.n}"
        rec = dict(who=who, run=run, page=PAGE, started=self.t + self.n, ended=self.t + self.n + 1, ruling=ruling, status="done")
        if note:
            rec["owner_note"] = dict(NOTE, **note)
        if link:
            rec["link"] = link
        cast.log_put(rec)
        return run

    def e(self):
        return server.exp_index()[NAME]

    def title(self):
        return html.unescape(re.search(r'title="([^"]*)"', server.nav_row(self.e(), "/")).group(1))

    def look(self, findings, state="closed"):
        c = checks.new("look", who="viewer", look="figure", page=PAGE, target=None, because="a test", specs=[], script=None, state=state, pictures=[], findings=findings)
        self.addCleanup(lambda: os.path.exists(checks.path(c["id"])) and os.remove(checks.path(c["id"])))
        return c["id"]

    def test_outside_reviews_are_text_only(self):
        import logbook
        import work
        with tempfile.TemporaryDirectory(dir=server.STATE) as tmp, mock.patch.object(cast, "LOG_DIR", tmp), \
                mock.patch.object(work, "PATH", os.path.join(tmp, "work.json")), \
                mock.patch("runlog.send", side_effect=lambda **body: logbook.post(dict(state=server.STATE, **body), None)):
            self.rule("audit", "flag")
            before = self.title()
            for word in ("fine", "flag", "return", "not yet", "may launch"):
                who = "referee" if word in experiment.BEFORE else "audit"
                args = ["Outside", "--who", who, "--page", PAGE]
                work.main(["start", *args])
                more = ["--blocking", "No setup"] if word == "not yet" else []
                work.main(["done", *args, "--ruling", word, "--reason", "<test>", *more])
                self.assertEqual(self.title(), before)
                self.assertIsNone(experiment.status(NAME)["judge"])
                self.assertEqual(len(experiment.reviews(PAGE)), 1)
                self.assertTrue(cast.log_read(who)[-1]["ended"])
                self.assertNotIn("ruling", work.load()[-1])
                self.assertEqual(work.load()[-1]["status"], "done")
                page = server.exp_header(NAME)[0]
                self.assertIn("Review not started by the Lab", page)
                self.assertIn(word + " · &lt;test&gt;", page)
            self.rule("audit", "fine")
            self.assertEqual(self.e()["state"], "audited")

    def test_outside_review_cannot_notify_or_approve(self):
        import logbook
        import seal
        import work
        with tempfile.TemporaryDirectory(dir=server.STATE) as tmp, mock.patch.object(cast, "LOG_DIR", tmp), \
                mock.patch.object(work, "PATH", os.path.join(tmp, "work.json")), \
                mock.patch("runlog.send", side_effect=lambda **body: logbook.post(dict(state=server.STATE, **body), None)), \
                mock.patch.dict(seal.CLICKS, {NAME: dict(t=self.t)}):
            args = ["Outside", "--who", "referee", "--page", PAGE]
            work.main(["start", *args, "--link", "/report.md", "--say", "Check now"])
            work.main(["done", *args, "--ruling", "may launch", "--reason", "Important", "--say", "Launch now"])
            row, = work.load()
            self.assertTrue(row["ended"])
            self.assertFalse(row.get("say") or row.get("link"))
            self.assertIn("not started by the Lab", row["note"])
            self.assertIn("Review not started by the Lab", server.run_html(cast.registry()["referee"], cast.log_read("referee")[-1]))
            self.assertNotIn("ruling", seal.CLICKS[NAME])
            self.assertFalse(experiment.status(NAME)["judge_ok"])
            with mock.patch.object(server, "news_today", return_value=[]), mock.patch.object(server, "work_file", work.load), \
                    mock.patch.object(cast, "family_now", return_value=("claude", {})), mock.patch.object(cast, "family_problem", side_effect=AssertionError):
                server.herald_once()

    def test_history_does_not_attribute_other_runs_to_an_outside_review(self):
        import runview
        reg = cast.registry()
        record = dict(run="review", rule_run="other", status="done", started=self.t, blocked=1,
                      result="Unverified result", link="/report.md")
        with mock.patch.object(runview, "history_id", return_value="other") as steps:
            for marker in (dict(outside=True), dict(via="unvouched")):
                row = server.run_html(reg["referee"], dict(record, **marker))
                self.assertIn("Review not started by the Lab", row)
                for text in ("Unverified result", "/report.md", "/run/other", "Lab refused"):
                    self.assertNotIn(text, row)
            steps.assert_not_called()
            self.assertIn("Unverified result", server.run_html(reg["worker"], dict(record, via="unvouched")))

    def test_marked_rows_do_not_count_even_if_they_hold_ruling_fields(self):
        with tempfile.TemporaryDirectory(dir=server.STATE) as tmp, mock.patch.object(cast, "LOG_DIR", tmp):
            self.rule("audit", "fine")
            self.assertEqual(self.e()["state"], "audited")
            for mark in (dict(outside=True), dict(via="unvouched")):
                for who, word in (("audit", "flag"), ("referee", "may launch"), ("speed", "return")):
                    fake = dict(who=who, run=cast.new_run(), page=PAGE, started=self.t + 5, ended=self.t + 6, status="done",
                                rule_run="r-outside", ruling=word, reason="Fix cpu-1", **mark)
                    cast.log_put(fake)
                    self.assertFalse(server.open_points([fake]))
                    self.assertFalse(server.run_ruling(who, "r-outside"))
                self.assertEqual(self.e()["state"], "audited")
                self.assertEqual(experiment.audit_marks()[NAME], "ok")
                self.assertIsNone(experiment.status(NAME)["judge"])
            with mock.patch.object(experiment, "load", return_value={NAME: dict(launch=dict(t=self.t, minutes=5))}), \
                    mock.patch.object(server, "arch_start") as wake, mock.patch.object(experiment, "change"):
                server.exp_returns()
                wake.assert_not_called()
                flag = dict(id="cpu-1", family="cpu", state="open", saving_min=10, fix_min=2)
                with mock.patch.object(experiment.cards, "all_flags", return_value=[flag]):
                    self.assertFalse(experiment.flag_histories()["cpu-1"]["due"])
                    base = dict(who="speed", page=PAGE, started=self.t + 5, ended=self.t + 6, status="done", result="Fix cpu-1")
                    cast.log_put(dict(base, run=cast.new_run(), via="job:worker"))
                    self.assertFalse(experiment.flag_histories()["cpu-1"]["due"])
                    cast.log_put(dict(base, run=cast.new_run(), ruling="flag"))   # a real review from before via
                    self.assertTrue(experiment.flag_histories()["cpu-1"]["due"])

    def test_audit_marks_follow_completion_order(self):
        for started, ended, ruling in [(1, 4, "flag"), (2, 3, "fine")]:
            cast.log_put(dict(who="audit", run=cast.new_run(), page=PAGE, started=self.t + started, ended=self.t + ended, ruling=ruling, status="done"))
        self.assertEqual(experiment.status(NAME)["audit"]["ruling"], "flag")
        self.assertEqual(experiment.audit_marks()[NAME], "bad")

    def test_navigation_breaks_tied_completion_times_like_the_page_and_audit_links(self):
        for started, ruling in [(2, "fine"), (1, "flag")]:
            cast.log_put(dict(who="audit", run=cast.new_run(), page=PAGE, started=self.t + started,
                              ended=self.t + 3, ruling=ruling, status="done"))
        self.assertEqual(experiment.status(NAME)["audit"]["ruling"], "fine")
        self.assertEqual(self.e()["audit"], experiment.audit_marks()[NAME])
        self.assertEqual(self.e()["state"], "audited")
        self.assertEqual(self.e()["open"], [])

    def test_unlogged_rulings_cannot_be_announced_after_restart(self):
        import ask
        import work
        with tempfile.TemporaryDirectory(dir=server.STATE) as tmp, mock.patch.object(work, "PATH", os.path.join(tmp, "work.json")), \
                mock.patch("runlog.send", side_effect=ask.Offline("offline")), mock.patch.object(work.time, "monotonic", side_effect=[0, 30]):
            args = ["done", "Terminal", "--who", "speed", "--page", PAGE, "--ruling", "return", "--link", "/bad.md", "--say", "Stop"]
            with self.assertRaises(SystemExit):
                work.main(args)
            work.main([*args, "--no-log"])
            for row in work.load():
                self.assertTrue(row["ended"])
                self.assertFalse(row.get("say") or row.get("link") or row.get("ruling"))
            server.tell("proof", "Proof", "Read both equations", ruling="return", link="/proof/a")
            self.assertEqual(work.load()[-1].get("say"), "Read both equations")

    def test_outside_text_cannot_expose_another_file(self):
        import logbook
        with tempfile.TemporaryDirectory(dir=server.STATE) as tmp, mock.patch.object(cast, "LOG_DIR", tmp):
            target = os.path.join(tmp, "private")
            with open(target, "w") as file:
                file.write("not a review")
            path = logbook.outside_path(PAGE, "audit", False)
            os.makedirs(os.path.dirname(path))
            for link in (os.symlink, os.link):
                link(target, path)
                self.assertEqual(logbook.outside_text(PAGE, "audit", False), "")
                os.unlink(path)

    def test_hand_review_cannot_close_a_different_run(self):
        import logbook
        with tempfile.TemporaryDirectory(dir=server.STATE) as tmp, mock.patch.object(cast, "LOG_DIR", tmp), \
                mock.patch.object(logbook, "caller", return_value=dict(kind="job", who="worker", id="hand")):
            row = dict(run=cast.new_run(), name="Outside", who="viewer", page=PAGE, started=self.t, status="done", ruling="flag")
            q = dict(state=server.STATE, row=row)
            self.assertEqual(logbook.post(q, "secret"), dict(outside=True))
            self.assertIn("Review not started by the Lab", server.exp_header(NAME)[0])
            self.assertFalse(experiment.reviews(PAGE))
            cast.log_put(dict(row, via="rule:other", status="running", ruling=None))
            self.assertIn("error", logbook.post(q, "secret"))
            self.assertEqual(cast.log_read("viewer")[0]["status"], "running")

    def test_the_tracker_alone_audits(self):
        self.rule("audit", "fine")
        self.assertEqual(self.e()["state"], "audited")

    def test_a_judge_flag_left_open_is_a_triangle_until_its_note_is_settled(self):
        self.rule("audit", "fine")
        run = self.rule("referee", "flag", dict(level="result"))
        self.assertEqual(self.e()["state"], "problems")
        self.assertIn("the Judge: 1 point", self.title())
        self.assertNotIn("not yet audited", self.title())
        ownernote.set_level(run, "fine")
        self.assertEqual(self.e()["state"], "audited")

    def settle(self, run, token, level="fine", session="test", site="same-origin"):
        import owner
        body = json.dumps(dict(who="referee", run=run, level=level, token=token)).encode()
        h = mock.Mock(path=f"/api/experiment/{NAME}/settle", rfile=io.BytesIO(body))
        h.headers = {"Content-Length": str(len(body)), "X-Lab-Owner": session, "Sec-Fetch-Site": site}
        with mock.patch.object(owner, "SESSIONS", ["test"]):
            server.H.do_POST(h)
        return json.loads(h.send.call_args.args[0])

    def point_token(self, run):
        with mock.patch.object(server.REQ, "browser", True, create=True):
            page = server.exp_header(NAME)[0]
        return re.search(rf'data-who="referee" data-name="{NAME}" data-run="{run}" data-token="([^"]+)"', page)[1]

    def test_discuss_an_open_advisor_point_without_sending_or_settling(self):
        import owner
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=server.STATE))
        self.enterContext(mock.patch.object(server, "ADV_DIR", tmp))
        self.enterContext(mock.patch.object(server.REQ, "browser", True, create=True))
        self.enterContext(mock.patch.object(owner, "SESSIONS", ["test"]))
        start = self.enterContext(mock.patch.object(server, "adv_start", side_effect=AssertionError))
        self.rule("referee", "flag")
        run = self.rule("skeptic", "flag", dict(level="result"))

        def token():
            page = server.exp_header(NAME)[0]
            self.assertEqual(page.count("Discuss with the Duelist"), 1)
            self.assertNotIn("Discuss with the Judge", page)
            return re.search(r'data-point-token="([^"]+)"', page)[1]

        def post(tok, who="skeptic", session="test", site="same-origin", **kw):
            body = json.dumps(dict(dict(name=NAME, run=run, token=tok, quote="made up"), **kw)).encode()
            h = mock.Mock(path=f"/api/advisor/{who}/point", rfile=io.BytesIO(body))
            h.headers = {"Content-Length": str(len(body)), "X-Lab-Owner": session, "Sec-Fetch-Site": site}
            server.H.do_POST(h)
            return json.loads(h.send.call_args.args[0])

        for kw in (dict(session=""), dict(site="cross-site"), dict(who="proof"), dict(name="another"), dict(run="missing")):
            self.assertIn("error", post(token(), **kw))
        self.assertFalse(server.adv_state("skeptic")["threads"])
        tok = token()
        first = post(tok)
        self.assertIn("error", post(tok))
        self.assertEqual(post(first["token"])["thread"], first["thread"])
        thread = server.adv_thread(server.adv_state("skeptic"), first["thread"])
        self.assertEqual((thread["kind"], thread["chat"]), ("owner", []))
        self.assertIn(NOTE["verdict"], thread["quote"])
        self.assertNotIn("made up", thread["quote"])
        self.assertEqual(self.e()["state"], "problems")
        stale = token()
        cast.log_change("skeptic", run, lambda old: dict(old, reason="changed"))
        self.assertIn("error", post(stale))
        stale = token()
        self.rule("skeptic", "fine")
        self.assertIn("error", post(stale))
        start.assert_not_called()

    def tracker(self):
        run = cast.new_run()
        cast.log_put(dict(who="audit", run=run, page=PAGE, started=self.t + 1, ended=self.t + 2, via="rule:" + cast.new_run(),
                          status="done", ruling="flag", reason="Check the units.", owner_note=NOTE))
        return run

    def test_only_a_current_unique_open_tracker_ruling_can_be_discussed(self):
        run = self.tracker()
        st = experiment.status(NAME)
        r = st["audit"]
        self.assertIn("Tracker", server.audit_topic(NAME, run)[1])
        with mock.patch.object(cast, "log_read", return_value=[r, dict(r, outside=True)]):
            self.assertIsNone(server.audit_topic(NAME, run, st))
        for change in (dict(outside=True), dict(via="unvouched"), dict(via=None), dict(status="failed"),
                       dict(ended=self.t - 1), dict(thread="t"), dict(owner_note=dict(NOTE, level="next")),
                       dict(reason="hidden\u200b"), dict(ruling="fine"), dict(page="experiments/else/index.md")):
            row = dict(r, **change)
            self.assertIsNone(server.audit_topic(NAME, run, dict(st, audit=row, reviews=[row])), change)
        for change in (dict(scored=None), dict(exists=False), dict(audit=None), dict(reviews=[r, r])):
            self.assertIsNone(server.audit_topic(NAME, run, dict(st, **change)))
        with mock.patch.object(server.project, "config", return_value={"private_images": True}):
            self.assertIsNone(server.audit_topic(NAME, run))
        with mock.patch.object(server.REQ, "browser", True, create=True):
            self.assertIn("Discuss with the Tracker", server.exp_header(NAME)[0])
            cast.log_change("audit", run, lambda old: dict(old, ruling="return"))
            self.assertIn("Discuss with the Tracker", server.exp_header(NAME)[0])
            self.rule("audit", "fine")
            self.assertNotIn("Discuss with the Tracker", server.exp_header(NAME)[0])
            self.assertIsNone(server.audit_topic(NAME, run))

    def test_tracker_discussion_cannot_start_a_fix_or_rerun(self):
        import owner
        run = self.tracker()
        self.enterContext(mock.patch.object(server.REQ, "browser", True, create=True))
        self.enterContext(mock.patch.object(owner, "SESSIONS", ["test"]))
        queue = self.enterContext(mock.patch.object(server.rules, "put"))
        before = experiment.load()
        for action in ("fix", "fix-point/0", "review/audit", "partial"):
            token = re.search(r'data-point-token="([^"]+)"', server.exp_header(NAME)[0])[1]
            body = json.dumps(dict(token=token, who="audit", run=run, reason="Check units")).encode()
            h = mock.Mock(path=f"/api/experiment/{NAME}/{action}", rfile=io.BytesIO(body),
                          headers={"Content-Length": str(len(body)), "X-Lab-Owner": "test", "Sec-Fetch-Site": "same-origin"})
            server.H.do_POST(h)
            self.assertEqual(h.send.call_args.kwargs.get("code"), 403, action)
        queue.assert_not_called()
        self.assertEqual(experiment.load(), before)
        self.assertEqual(server.open_points(experiment.reviews(PAGE)), {"audit": 1})

    def test_tracker_open_and_send_are_bound_to_the_shown_note_and_score(self):
        import owner
        run = self.tracker()
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=server.STATE))
        self.enterContext(mock.patch.object(server, "ADV_DIR", tmp))
        self.enterContext(mock.patch.object(server, "ADV_RUNS", {}))
        self.enterContext(mock.patch.object(server.REQ, "browser", True, create=True))
        self.enterContext(mock.patch.object(owner, "SESSIONS", ["test"]))
        worker = self.enterContext(mock.patch.object(server.threading, "Thread"))

        def token():
            return re.search(r'data-point-token="([^"]+)"', server.exp_header(NAME)[0])[1]

        def post(tok, act="point", session="test", site="same-origin", **kw):
            body = json.dumps(dict(dict(name=NAME, run=run, token=tok, quote="made up"), **kw)).encode()
            h = mock.Mock(path=f"/api/advisor/audit/{act}", rfile=io.BytesIO(body))
            h.headers = {"Content-Length": str(len(body)), "X-Lab-Owner": session, "Sec-Fetch-Site": site}
            server.H.do_POST(h)
            return json.loads(h.send.call_args.args[0])

        for kw in (dict(session=""), dict(site="cross-site"), dict(name="../invalid"), dict(run="missing"),
                   dict(act="new"), dict(act="ask"), dict(gemini=True)):
            self.assertIn("error", post(token(), **kw))
        self.assertFalse(server.adv_state("audit")["threads"])
        tok = token()
        first = post(tok)
        tid = first["thread"]
        self.assertIn("error", post(tok))
        self.assertEqual(post(first["token"])["thread"], tid)
        t = server.adv_thread(server.adv_state("audit"), tid)
        self.assertEqual(t["chat"], [])
        self.assertIn(NOTE["verdict"], t["quote"])
        self.assertIn("Check the units.", t["quote"])
        self.assertNotIn("made up", t["quote"])
        view = server.adv_thread_view("audit", tid, clicks=True)
        send = view["send_token"]
        stale = token()
        cast.log_change("audit", run, lambda old: dict(old, owner_note=dict(NOTE, todo="Compare raw samples.")))
        self.assertIn("error", post(stale))
        self.assertIn("error", post(view["hand_token"], "draft", thread=tid))
        self.assertIn("error", post(send, "send", thread=tid, text="Why?"))
        self.assertNotIn("send_token", server.adv_thread_view("audit", tid, clicks=True))
        tid2 = post(token())["thread"]
        self.assertNotEqual(tid, tid2)
        send = server.adv_thread_view("audit", tid2, clicks=True)["send_token"]
        experiment.save({NAME: dict(scored=self.t + 0.1)})
        self.assertIn("error", post(send, "send", thread=tid2, text="Why?"))
        worker.assert_not_called()
        tid3 = post(token())["thread"]
        send = server.adv_thread_view("audit", tid3, clicks=True)["send_token"]
        self.assertTrue(post(send, "send", thread=tid3, text="Why?")["ok"])
        worker.return_value.start.assert_called_once()
        self.assertEqual(server.open_points(experiment.reviews(PAGE)), {"audit": 1})

    def test_settlement_is_bound_to_the_owner_page_and_current_ruling(self):
        run = self.rule("referee", "flag", dict(level="result"))
        tok = self.point_token(run)
        self.assertIn("error", self.settle(run, tok, session=""))
        self.assertIn("error", self.settle(run, tok, site="cross-site"))
        self.assertIn("error", self.settle("missing", self.point_token(run)))
        self.assertIn("error", self.settle(run, self.point_token(run), level="result"))
        self.assertEqual(self.e()["state"], "problems")
        self.assertEqual(self.settle(run, tok), {"ok": True})
        self.assertIn("error", self.settle(run, tok))
        self.assertEqual(self.e()["state"], "scored")
        self.assertIn("Settled by you", server.exp_header(NAME)[0])
        later = self.rule("referee", "flag")
        self.assertEqual(self.e()["state"], "problems")
        stale = self.point_token(later)
        self.rule("referee", "return")
        self.assertIn("error", self.settle(later, stale))

    def test_settlement_rejects_an_edited_point_on_both_pages(self):
        import papers_web
        run = self.rule("referee", "flag", NOTE)
        experiment_token = self.point_token(run)
        with mock.patch.object(server.REQ, "browser", True, create=True):
            body = papers_web._open_reviews([(NAME, "/" + PAGE, "Run")])
        paper_token = re.search(r'data-token="([^"]+)"', body)[1]
        cast.log_change("referee", run, lambda old: dict(old, owner_note=dict(NOTE, verdict="Check the revised measurements.")))
        for token in (experiment_token, paper_token):
            self.assertIn("error", self.settle(run, token))
        self.assertEqual(self.e()["state"], "problems")
        self.assertTrue(self.settle(run, self.point_token(run))["ok"])

    def test_settlement_identifies_the_point_even_without_a_prior_note(self):
        for note, point in ((NOTE, NOTE["verdict"]), (None, "Check &lt;units&gt;")):
            run = self.rule("referee", "flag", note)
            cast.log_change("referee", run, lambda old: dict(old, reason="Check <units>"))
            self.assertTrue(self.settle(run, self.point_token(run))["ok"])
            when = server.eu_when(cast.log_read("referee")[-1]["level_time"])
            self.assertIn(f"{point} · Settled by you on {when} · {ownernote.LEVELS['fine']}", server.exp_header(NAME)[0])

    def test_same_run_in_another_log_is_not_settled(self):
        run = self.rule("referee", "flag")
        cast.log_put(dict(cast.log_read("referee")[0], who="audit", owner_note=NOTE))
        with self.assertRaisesRegex(SystemExit, "More than one review"):
            ownernote.set_level(run, "fine")
        self.assertTrue(self.settle(run, self.point_token(run))["ok"])
        self.assertEqual(cast.log_read("audit")[0]["owner_note"]["level"], "result")
        self.assertEqual(cast.log_read("referee")[0]["owner_note"]["level"], "fine")

    def test_settle_for_next_time_without_a_note_and_keep_painter_answers_separate(self):
        run = self.rule("referee", "return")
        self.rule("viewer", "flag")
        self.assertTrue(self.settle(run, self.point_token(run), level="next")["ok"])
        self.assertEqual(cast.log_read("referee")[-1]["owner_note"]["level"], "next")
        self.assertIn("Settled by you", server.exp_header(NAME)[0])
        with mock.patch.object(server.REQ, "browser", True, create=True):
            self.assertNotIn('class="sr-settle"', server.exp_header(NAME)[0])

    def test_a_flag_for_next_time_is_not_open(self):
        self.rule("audit", "fine")
        self.rule("referee", "flag", dict(level="next"))
        self.assertEqual(self.e()["state"], "audited")

    def test_a_later_ruling_of_the_same_reviewer_settles(self):
        self.rule("audit", "fine")
        self.rule("referee", "flag", dict(level="result"))
        self.assertEqual(self.e()["state"], "problems")
        self.rule("referee", "fine")
        self.assertEqual(self.e()["state"], "audited")

    def test_not_audited_and_a_point_open(self):
        self.rule("referee", "flag", dict(level="result"))
        self.assertEqual(self.e()["state"], "problems")
        self.assertIn("not yet audited", self.title())

    def test_not_audited_and_nothing_open_is_a_dot(self):
        self.rule("referee", "fine")
        self.assertEqual(self.e()["state"], "scored")

    def test_a_link_to_the_painter_keeps_owner_actions_on_the_review_only(self):
        cid = self.look([dict(k=1, kind="judgment", round=1, what="x")])
        link = f"/look/{cid}"
        before = checks.load(cid)
        self.rule("viewer", "return", link=link)
        run = self.rule("referee", "flag", link=link)
        self.rule("skeptic", "flag", link=link)
        cast.log_change("audit", self.tracker(), lambda r: dict(r, link=link))
        with mock.patch.object(server.REQ, "browser", True, create=True):
            body = server.exp_header(NAME)[0]
        self.assertEqual(body.count('class="sr-settle"'), 3)
        self.assertNotIn('class="sr-settle" data-who="viewer"', body)
        self.assertIn("Discuss with the Duelist", body)
        self.assertIn("Discuss with the Tracker", body)
        self.assertTrue(self.settle(run, self.point_token(run))["ok"])
        self.assertEqual(checks.load(cid), before)
        self.assertEqual(server.open_points(experiment.reviews(PAGE)), {"viewer": 1, "skeptic": 1, "audit": 1})

    def test_only_the_painters_own_check_on_this_page_replaces_a_ruling(self):
        cid = self.look([dict(k=1, kind="judgment", round=1, what="x", owner="agreed")])
        self.rule("audit", "fine")
        self.rule("referee", "flag", link=f"/look/{cid}")
        self.assertIn("the Judge: 1 point", self.title())
        self.rule("referee", "fine")
        self.rule("viewer", "return", link=f"/look/{cid}")
        self.assertEqual(self.e()["state"], "audited")
        checks.change(cid, lambda c: c.update(page="experiments/other/index.md"))
        self.assertIn("the Painter: 1 point", self.title())

    def test_the_painter_counts_findings_the_owner_has_not_answered(self):
        f1 = dict(k=1, kind="fix", round=1, sent=True, status="still fails", what="x")
        f2 = dict(k=2, kind="fix", round=2, of=1, status="still fails", what="x")
        cid = self.look([f1, f2])
        self.rule("audit", "fine")
        self.rule("viewer", "return", dict(level="result"), link=f"/look/{cid}")
        self.assertIn("the Painter: 1 point", self.title())   # the round-2 copy is the same problem
        self.assertNotIn("2 points", self.title())
        checks.change(cid, lambda c: c["findings"][0].update(owner="not a problem"))
        self.assertEqual(self.e()["state"], "audited")

    def test_two_findings_and_both_answers_settle(self):
        cid = self.look([dict(k=1, kind="judgment", round=1, what="x"), dict(k=2, kind="judgment", round=1, what="y")])
        self.rule("audit", "fine")
        self.rule("viewer", "return", dict(level="result"), link=f"/look/{cid}")
        self.assertIn("the Painter: 2 points", self.title())
        checks.change(cid, lambda c: c["findings"][0].update(owner="agreed"))
        checks.change(cid, lambda c: c["findings"][1].update(owner="not a problem"))
        self.assertEqual(self.e()["state"], "audited")

    def test_a_finding_in_an_open_check_counts(self):
        cid = self.look([dict(k=1, kind="fix", round=1, sent=True, what="x")], state="hand")
        self.rule("audit", "fine")
        self.rule("viewer", "return", link=f"/look/{cid}")
        self.assertIn("the Painter: 1 point", self.title())

    def test_a_note_in_the_side_store_settles(self):
        run = self.rule("referee", "flag")
        self.rule("audit", "fine")
        self.assertEqual(self.e()["state"], "problems")
        cast.write_atomic(ownernote.side_path(server.STATE), json.dumps({"notes": {run: dict(NOTE, level="fine")}}))
        self.assertEqual(self.e()["state"], "audited")

    def test_a_ruling_without_a_note_is_open_and_an_agent_can_settle_it(self):
        run = self.rule("skeptic", "return")
        self.rule("audit", "fine")
        self.assertEqual(self.e()["state"], "problems")
        where, note = ownernote.set_level(run, "fine")
        self.assertEqual(where, "the side store")
        self.assertEqual(ownernote.problems(note), [])
        self.assertEqual(self.e()["state"], "audited")

    def test_investigation_keeps_open_points_visible_after_audit(self):
        self.rule("referee", "flag", dict(level="result"))
        chip = dict(st="open", label="Test", note="", exps=[NAME])
        chart = dict(rows=[dict(n="1", ask="Why?", when="", chips=[chip])], lanes=[])
        for audited in (False, True):
            if audited:
                self.rule("audit", "fine")
            experiments = {NAME: dict(self.e(), line="l1")}
            with mock.patch.object(server, "exp_index", return_value=experiments), \
                    mock.patch.object(server.lines, "load", return_value={"lines": [dict(id="l1", title="Test", state="open", question="Why?")]}), \
                    mock.patch.object(server, "inv_read", return_value=None), \
                    mock.patch.object(server, "shell", side_effect=lambda title, url, body, *a, **kw: body):
                table, opened = server.line_page("l1").split("<h2>What is open</h2>")
            detail = "the Judge: 1 point" + ("" if audited else "; not yet audited")
            for part in (opened, table, server.inv_map_html(chart, experiments)):
                self.assertIn(detail, part)
                self.assertEqual("not yet audited" in part, not audited)

    def test_now_keeps_a_run_scored_today_with_a_point_open(self):
        self.rule("audit", "fine")
        self.rule("referee", "flag", dict(level="result"))
        now = re.search(r'id="nav-now".*?</section>', server.nav_html("/"), re.S)
        self.assertIn(f"/{PAGE}", now.group(0) if now else "")

    def test_a_name_in_the_registry_is_escaped(self):
        reg = {k: dict(v) for k, v in cast.registry().items()}
        reg["referee"]["name"] = "<img src=x>"
        self.rule("referee", "flag", dict(level="result"))
        with mock.patch.object(server.castlib, "registry", lambda: reg):
            server._EXPX["key"] = None
            row = server.nav_row(self.e(), "/")
        self.assertIn("&lt;img", row)
        self.assertNotIn("<img", row)

    def test_steps_key_on_the_full_and_short_page(self):
        self.rule("audit", "flag", dict(level="result"))
        short = os.path.dirname(PAGE) + "/short.md"
        with open(os.path.join(server.PAGES, short), "w", encoding="utf-8") as f:
            f.write("# Short page\n")
        for combined in (False, True):
            out = {}
            body = server.exp_combined(PAGE, short, out)[1] if combined else server.exp_page(PAGE, server.render_md(PAGE)[0], out)
            self.assertIn('class="sr-t warn', body)
            self.assertNotIn("sr-lg", body)
            self.assertEqual(out["marks"], {"steps", "reviews"})
            page = server.shell("Test", "/" + PAGE, body, page_marks=out["marks"])
            sidebar = re.search(r'<aside class="side".*?</aside>', page, re.S)[0]
            self.assertNotIn('data-marks="page"', sidebar)
            self.assertNotIn('data-marks="bar"', sidebar)
            self.assertIn('popovertarget="page-key"', page)
            key = re.search(r'<div id="page-key" popover.*?</div>', page, re.S).group(0)
            for cls in server.SR_STEP_WORDS:
                self.assertIn(f'class="sr-h {cls}"', key)
            for cls in ("good", "warn", "next", "bad", "failed", "never", "notyet", "info"):
                self.assertIn(f'class="sr-t {cls}"', key)
            labels = server.sr_review_marks()
            for level, cls in server.SR_LEVEL_MARK.items():
                self.assertIn(ownernote.LEVELS[level], labels[cls])
            for ruling, cls in server.RULING_CLS.items():
                self.assertIn(ruling, labels[cls])
                self.assertIn(server.E(labels[cls]), key)

    def test_only_real_review_tags_enable_the_review_key(self):
        out = {}
        with mock.patch.object(server, "sr_reviews", return_value=[]):
            server.exp_page(PAGE, server.render_md(PAGE)[0], out)
        self.assertEqual(out["marks"], {"steps"})
        key = server.marks_popup(out["marks"])[1]
        self.assertIn("Experiment steps", key)
        self.assertNotIn("Review marks", key)
        out = {}
        server.exp_page("elsewhere.md", '<div class="sr-t warn"></div>', out)
        self.assertNotIn("marks", out)
        server.exp_header("bad name!", out)
        self.assertNotIn("marks", out)

    def test_the_marks_have_a_key_made_from_the_same_table(self):
        page = server.shell("Test", "/" + PAGE, "")
        self.assertNotIn('<details class="mk-key"', page)
        bar = re.search(r'<header class="bar">.*?</header>', page, re.S).group(0)
        self.assertNotIn('popovertarget="mk-key"', bar)
        self.assertIn('popovertarget="mk-key"', re.search(r'<aside class="side".*?</aside>', page, re.S)[0])
        key = re.search(r'<div id="mk-key" popover.*?</div>', page, re.S).group(0)
        with mock.patch.object(server, "exp_index", return_value={}):
            self.assertNotIn('popovertarget="mk-key"', server.shell("Test", "/", ""))
        for k, w in server.STATE_WORDS.items():
            self.assertIn(f"m-{'scored' if k == 'older' else k}", key)
            self.assertIn(server.E(w), key)

    def test_every_state_but_older_has_a_mark(self):
        self.assertEqual(set(server.STATE_WORDS) - {"older"} - set(server.MARK), set())


if __name__ == "__main__":
    unittest.main()
