"""Partial results require an explicit request for one ended run."""
import os
import sys
import time
from unittest import mock

from test_seal import J, NAME, X, server
import owner


class Partial(J.Base):
    def setUp(self):
        super().setUp()
        now = time.time()
        self.t = now - 60
        self.ln = dict(t=self.t, by="lab", job="42", where="rci", followed=True, exit_t=now - 50, exit=0,
                       job_ended=now - 40, jobs_ended={"42": {"failed": 1, "completed": 9}}, job_states={"failed": 1, "completed": 9})
        X.change(lambda d: d.update({NAME: dict(launch=self.ln, ended=now - 40, stopped="its job did not complete")}))
        for table in (owner.PARTIAL, server.EXP_PROCS):
            patch = mock.patch.dict(table, clear=True)
            patch.start()
            self.addCleanup(patch.stop)

    def cli(self, reason):
        with mock.patch.object(sys, "argv", ["experiment.py", "score", NAME, "--partial", reason]):
            X.main()

    def test_snapshot_mismatch_requires_explicit_partial_scoring_after_completion(self):
        def completed(d):
            d[NAME].pop("stopped")
            d[NAME]["launch"].update(job_states={"completed": 1}, jobs_ended={"42": {"completed": 1}},
                                     record={"approved_tree": "a" * 40, "rci_snapshot": {"tree": "b" * 40}})
        X.change(completed)
        issue = "reported RCI snapshot differs"
        self.assertIn(issue, X.state_line(X.status(NAME)))
        self.assertIn(issue, X.record_scoring(NAME))
        self.assertIsNone(X.queue_scoring(NAME, 0, self.t))
        self.assertFalse(X.may_score(X.load()[NAME], self.t))
        me = self.request("Use only the separately checked metrics")
        self.assertEqual(owner.score_report(me, dict(score=NAME, launch=self.t, surprises=[])), {"ok": True})
        self.assertIn(issue, X.say(X.status(NAME)))
        self.assertIn(issue, "".join(server.exp_header(NAME)))

    def test_matching_or_unreported_snapshot_preserves_scoring(self):
        for report in ({}, {"prefix": "0123456789"}, {"tree": "a" * 40}):
            launch = dict(self.ln, job_states={"completed": 1}, jobs_ended={"42": {"completed": 1}},
                          record={"approved_tree": "a" * 40, "rci_snapshot": report})
            self.assertTrue(X.may_score(dict(launch=launch, ended=time.time()), self.t))

    def test_owner(self):
        X.change(lambda d: d[NAME]["launch"].update(missing_tasks={"42": {"failed": ["42_7"]}}))
        self.assertIn("42: 1 failed (42_7)", "".join(server.exp_header(NAME)))
        status = X.say(X.status(NAME))
        self.assertIn("Incomplete jobs: 42: 1 failed (42_7)", status)
        self.assertNotIn("Partial result:", status)
        self.assertIsNotNone(X.record_scoring(NAME))
        self.assertFalse(X.may_score(X.load()[NAME], self.t))
        me = self.request("One <case> failed")
        self.assertEqual(owner.score_report(me, dict(score=NAME, launch=self.t, surprises=[])), {"ok": True})
        self.assertEqual(X.status(NAME)["partial"], "One <case> failed")
        self.assertEqual(X.say(X.status(NAME)).count("42: 1 failed (42_7)"), 1)
        h = "".join(server.exp_header(NAME))
        self.assertIn("One &lt;case&gt; failed", h)
        self.assertIn("42: 1 failed (42_7)", h)
        self.assertNotIn('id="exp-partial"', h)

    def test_multi_job_partial_score_is_not_summarized_as_fully_scored(self):
        X.change(lambda d: d[NAME]["launch"].update(jobs=["42", "43"], jobs_ended={"42": {"completed": 9}, "43": {"failed": 1}},
                                                    missing_tasks={"43": {"failed": ["43_1"]}}))
        me = self.request("Missing one task")
        self.assertEqual(owner.score_report(me, dict(score=NAME, launch=self.t, surprises=[])), {"ok": True})
        self.assertEqual(X.say(X.status(NAME)).splitlines()[0], "partial result")
        page = "".join(server.exp_header(NAME))
        self.assertIn('<span class="xt-badge ran"><i></i><b>Partial result</b>', page)
        self.assertIn("43: 1 failed (43_1)", page)

    def test_failed_start_and_missing_tasks_stay_visible_after_partial_scoring(self):
        X.change(lambda d: d[NAME]["launch"].update(exit=7, missing_tasks={"42": {"failed": ["42_7"]}}))
        detail = "42: 1 failed (42_7); start command exited with code 7"
        self.assertIn(detail, "".join(server.exp_header(NAME)))
        me = self.request("Use the available cases")
        self.assertEqual(owner.score_report(me, dict(score=NAME, launch=self.t, surprises=[])), {"ok": True})
        self.assertIn(detail, "".join(server.exp_header(NAME)))
        self.assertIn(detail, X.say(X.status(NAME)))

    def test_earlier_attempt_keeps_partial_warning_and_task_ids(self):
        old = dict(self.ln, t=self.t - 600, exit_t=self.t - 590, job_ended=self.t - 580,
                   missing_tasks={"42": {"failed": ["42_7"]}})
        history = [dict(launch=old, ended=self.t - 580, scored=self.t - 570, partial="One <case> failed")]
        X.change(lambda d: d[NAME].update(history=history))
        page = "".join(server.exp_header(NAME))
        self.assertIn('<p class="exp-note warn">Attempt 1:', page)
        self.assertIn("partial result: One &lt;case&gt; failed (42: 1 failed (42_7))", page)
        self.assertIn("partial result: One <case> failed (42: 1 failed (42_7))", X.say(X.status(NAME)))

    def test_partial_outcome_stays_visible_after_audit(self):
        scored = time.time() - 10
        review = dict(page=J.PAGE, who="audit", ended=scored + 1, ruling="fine")
        index = f"| 2026-12-17 | [Sweep]({NAME}/index.md) | Nine <runs> completed. |"
        warning = server.pill_raw("warn", "Partial result")
        line = dict(id="l1", title="Test", state="open", question="Why?")
        lines = dict(lines=[line], proposed={})
        for partial, indexed in ((True, False), (True, True), (False, False), (False, True)):
            X.change(lambda d: d[NAME].update(scored=scored, partial="One <case> failed" if partial else None))
            files = {os.path.join(server.PAGES, J.PAGE): "# Sweep\n\nNine <runs> completed.\n",
                     os.path.join(server.PAGES, "experiments", "index.md"): index if indexed else ""}
            with self.subTest(partial=partial, indexed=indexed), mock.patch.dict(server._EXPX, key=None), \
                    mock.patch.object(server, "read_text", side_effect=lambda path: files.get(path, "")), \
                    mock.patch.object(server.castlib, "registry", return_value={"audit": dict(kind="reviewer")}), \
                    mock.patch.object(server.castlib, "review_log", return_value=[review]), \
                    mock.patch.object(server.lines, "load", return_value=lines), \
                    mock.patch.object(server.lines, "experiments", return_value=[NAME]):
                e = server.exp_index()[NAME]
                self.assertEqual((e["state"], e["audit"]), ("audited", "ok"))
                self.assertEqual(e["outcome"], ("Partial result · " if partial else "") + "Nine <runs> completed.")
                if indexed:
                    html = server.experiment_rows(server.outcome_html)[0][3]
                    self.assertEqual(html.count(warning), int(partial))
                    self.assertIn("Nine &lt;runs&gt; completed.", html)
                row = server.nav_row(e, "")
                self.assertEqual(warning in row, partial)
                self.assertEqual("One &lt;case&gt; failed" in row, partial)
                self.assertIn('<span class="t">Sweep</span>', row)
                with mock.patch.object(server, "exp_index", return_value={NAME: dict(e, line="l1")}), \
                        mock.patch.object(server, "inv_read", return_value=None), \
                        mock.patch.object(server, "shell", side_effect=lambda title, url, body, *a, **kw: body):
                    page = server.line_page("l1")
                self.assertEqual(page.count(warning), int(partial))
                self.assertIn("Nine &lt;runs&gt; completed.", page)
                self.assertIn("audited", page)

    def test_map_short_answer_keeps_partial_warning(self):
        e = dict(state="audited", partial="One case failed")
        with mock.patch.object(server.os.path, "isfile", return_value=True), \
                mock.patch.object(server, "read_text", return_value="## The answer\nYes. Nine runs completed."):
            self.assertEqual(server.inv_answer(NAME, {NAME: e}), "Partial result · Yes. Nine runs completed.")

    def test_cli_requires_the_running_labs_authorization(self):
        import logbook
        import runlog
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(SystemExit, "experiment page"):
            self.cli("One failed")
        self.assertFalse(X.status(NAME)["scored"])
        with mock.patch.dict(server.ARCH_RUN, turn="score-test", trace=[]), mock.patch.dict(server.SERVER, port=8000):
            env = logbook.give("score-test", "turn", "main")
            self.addCleanup(logbook.drop, "score-test")

            def answer(path, q, headers, at):
                self.assertEqual((path, at), ("/api/log", 8000))
                return logbook.post(q, headers["X-Lab-Caller"])

            with mock.patch.object(runlog.ask, "call", side_effect=answer):
                with mock.patch.dict(os.environ, LAB_CALLER="score-test.invalid", LAB_PORT="8000"), self.assertRaises(SystemExit):
                    self.cli("One failed")
                self.assertFalse(X.status(NAME)["scored"])
                with mock.patch.dict(os.environ, env):
                    self.cli("One failed")
        self.assertEqual(X.status(NAME)["partial"], "One failed")

    def test_refusals(self):
        for state in ("queued", "running", "pending", "suspended", "RUNNING", "completing"):
            ln = dict(self.ln, job_states={state: 1})
            self.assertTrue(X.partial_problem(dict(launch=ln, ended=1), "end checked"))
        for rec in (dict(launch=self.ln), dict(launch=dict(self.ln, exit_t=None), ended=1),
                    dict(launch=dict(self.ln, job_ended=None), ended=1), dict(launch=self.ln, ended=1, attempts=dict(open=True))):
            self.assertTrue(X.partial_problem(rec, "end checked"))
        with self.assertRaises(SystemExit):
            self.cli("   ")
        with mock.patch.dict(os.environ, LAB_SENT_BY="rule", LAB_RULE_RUN="job"), self.assertRaises(SystemExit):
            self.cli("one failure")
        self.assertFalse(X.status(NAME)["scored"])

    def test_checked_end(self):
        for extra in (dict(owner_stop={"label": "rci"}), dict(job_states={"state unknown": 1})):
            rec = dict(launch=dict(self.ln, **extra), ended=1)
            self.assertTrue(X.partial_problem(rec, "use nine cases"))
            self.assertIsNone(X.partial_problem(rec, "End checked, use nine cases"))

    def test_old_record_without_job_end(self):
        ln = dict(t=time.time() - 15 * 86400, job="42", where="rci")
        rec = dict(launch=ln, ended=1)
        with mock.patch.object(X, "on_machine", return_value=True):
            self.assertTrue(X.partial_problem(rec, "use nine cases"))
            self.assertIsNone(X.partial_problem(rec, "End checked, use nine cases"))
            self.assertIn("42: end unknown", X.incomplete(ln))
            ln["followed"] = True
            self.assertTrue(X.partial_problem(rec, "End checked, use nine cases"))

    def request(self, reason="one failed"):
        self.assertIn('id="exp-partial"', "".join(server.exp_header(NAME)))
        with mock.patch.object(server, "approve_refusal", return_value="Refused"):
            self.assertIn("error", owner.partial_score(None, NAME, {"reason": reason}))
        with mock.patch.object(server, "approve_refusal", return_value=None):
            self.assertEqual(owner.partial_score(None, NAME, {"reason": reason}), {"ok": True})
        item = next(i for i in server.rules.load() if i.get("because") == X.RULE_PARTIAL)
        return dict(id=item["id"], kind="rule", who="worker", because=X.RULE_PARTIAL)

    def test_one_time_same_origin_token(self):
        handler = mock.Mock(headers={"Sec-Fetch-Site": "cross-site"})
        token = lambda: server.token_add(f"partial:{NAME}:{self.t}")  # noqa: E731
        q = dict(reason="one failed", token=token())
        with mock.patch.object(server, "peer_pid", return_value=None):
            self.assertIn("error", owner.partial_score(handler, NAME, q))
            handler.headers["Sec-Fetch-Site"] = "same-origin"
            self.assertIn("error", owner.partial_score(handler, NAME, q))
            q.update(token=token())
            self.assertEqual(owner.partial_score(handler, NAME, q), {"ok": True})
            self.assertIn("token", owner.partial_score(handler, NAME, q)["error"])

    def test_only_a_fresh_click_retries_a_failed_hand(self):
        old = self.request()
        handler = mock.Mock(headers={"Sec-Fetch-Site": "same-origin"})

        def click():
            q = dict(reason="retry after failure", token=server.token_add(f"partial:{NAME}:{self.t}"))
            with mock.patch.object(server, "peer_pid", return_value=None):
                return owner.partial_score(handler, NAME, q)

        self.assertIn("error", click())
        server.rules.change(lambda items: items[0].update(status="running", started=time.time()))
        self.assertIn("error", click())
        server.rules.change(lambda items: items[0].update(status="failed", ended=time.time()))
        self.assertIsNone(server.rule_retry(server.rules.load()[0], "failed"))
        with mock.patch.dict(server.RULE_LIVE, {old["id"]: mock.Mock()}):
            self.assertIn("error", click())
        self.assertEqual(click(), {"ok": True})
        self.assertIn("error", click())
        failed, retry = server.rules.load()
        self.assertEqual((failed["status"], retry["status"]), ("failed", "waiting"))
        self.assertNotEqual(failed["id"], retry["id"])
        q = dict(score=NAME, launch=self.t, surprises=[])
        self.assertIn("error", owner.score_report(old, q))
        self.assertEqual(owner.score_report(dict(old, id=retry["id"]), q), {"ok": True})
        self.assertEqual(X.status(NAME)["partial"], "retry after failure")
        self.assertIn("error", click())

    def test_timeout_retry_does_not_change_automatic_scoring(self):
        old = self.request()
        server.rules.change(lambda items: items[0].update(status="ran out of time", started=self.t, ended=time.time()))
        self.assertIsNone(server.rules.put("worker", X.RULE_PARTIAL, f"experiments/{NAME}/index.md", "repeat", launch=self.t))
        with mock.patch.object(server, "approve_refusal", return_value=None):
            self.assertEqual(owner.partial_score(None, NAME, {"reason": "retry"}), {"ok": True})
        self.assertNotIn(old["id"], owner.PARTIAL)

    def test_live_command_blocks_a_stale_end_record(self):
        server.EXP_PROCS[NAME] = mock.Mock()
        with mock.patch.object(server, "approve_refusal", return_value=None):
            self.assertIn("still running", owner.partial_score(None, NAME, {"reason": "one failed"})["error"])
        q = dict(score=NAME, launch=self.t, surprises=[], partial="one failed")
        self.assertIn("still running", owner.score_report(dict(kind="turn", who="main", id="turn"), q)["error"])
        self.assertFalse(X.status(NAME)["scored"])

    def test_explicit_worker(self):
        me = self.request()
        q = dict(score=NAME, launch=self.t, surprises=[])
        self.assertIn("error", owner.score_report(me, dict(q, partial="another reason")))
        self.assertIn("error", owner.score_report(dict(me, id="unknown"), q))
        self.assertEqual(owner.score_report(me, q), {"ok": True})
        self.assertEqual(X.status(NAME)["partial"], "one failed")
        self.assertIn("error", owner.score_report(me, q))

    def test_replaced(self):
        me = self.request()
        X.change(lambda d: d[NAME]["launch"].update(t=time.time()))
        self.assertIn("error", owner.score_report(me, dict(score=NAME, launch=self.t, surprises=[])))
        self.assertFalse(X.status(NAME)["scored"])

    def test_archmage(self):
        q = dict(score=NAME, launch=self.t, surprises=[], partial="one failed")
        self.assertIn("error", owner.score_report(dict(kind="job", who="worker", id="hand"), q))
        self.assertEqual(owner.score_report(dict(kind="turn", who="main", id="turn"), q), {"ok": True})
