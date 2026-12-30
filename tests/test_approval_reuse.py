"""Approval reuse in the running server, with no network or real launches."""
from unittest import mock

from test_seal import J, NAME, X, seal, server


class Reuse(J.Base):
    def setUp(self):
        super().setUp()
        seal.start()
        self.addCleanup(setattr, seal, "KEY", None)
        self.addCleanup(setattr, X, "sealed", None)
        for patch in (mock.patch.dict(server.EXP_PROCS, clear=True), mock.patch.object(X, "provenance", return_value={}),
                      mock.patch.object(server.threading, "Thread")):
            patch.start()
            self.addCleanup(patch.stop)
        self.declare()
        J.judge("may launch")
        self.assertIsNone(X.approve(NAME, seal=seal.sign))

    def declare(self, again=False, minutes=10, where="dasenka"):
        X.make_ready(NAME, ["echo", "run"], where=where, minutes=minutes, relaunch=again, until_exit=True)

    def launch(self):
        with mock.patch.object(server.subprocess, "Popen", return_value=mock.Mock(pid=123)):
            return server.lab_launch(NAME)

    def end(self):
        with mock.patch.object(X, "queue_scoring"):
            server.exp_exited(NAME, 1, X.load()[NAME]["launch"]["t"])

    def test_three_relaunches_after_failure(self):
        self.assertTrue(self.launch())
        self.assertIn("3 starts left", "".join(server.exp_header(NAME)))
        for _ in range(3):
            self.end()
            self.declare(True, 9)
            self.assertTrue(self.launch())
        self.end()
        self.declare(True)
        self.assertFalse(self.launch())

    def test_wait_for_exit(self):
        self.assertTrue(self.launch())
        self.declare(True)
        X.change(lambda d: d[NAME].update(ended=1))
        self.assertFalse(self.launch())
        server.EXP_PROCS.clear()
        self.assertFalse(self.launch())

    def test_only_observed_job_ends_allow_reuse(self):
        self.assertTrue(self.launch())
        ln = X.load()[NAME]["launch"]
        click = seal.CLICKS[NAME]
        seal.observe(NAME, ln, submitted=["11", "12"])
        X.change(lambda d: d[NAME].update(ended=1))
        self.end()
        self.assertFalse(click.get("finished"))
        seal.observe(NAME, ln, job="11", states={"completed": 1})
        seal.observe(NAME, ln, job="12", states={"state unknown": 1})
        self.assertFalse(click.get("finished"))
        seal.observe(NAME, ln, job="12", states={"failed": 1})
        self.assertEqual(click["finished"], ln["t"])

    def test_more_minutes(self):
        self.declare(minutes=11)
        self.assertFalse(self.launch())

    def test_another_machine(self):
        self.declare(where="other")
        self.assertFalse(self.launch())

    def test_cheaper(self):
        self.declare(minutes=5)
        self.assertTrue(self.launch())

    def test_restart(self):
        self.assertTrue(self.launch())
        self.end()
        self.declare(True)
        seal.start()
        self.assertFalse(self.launch())

    def test_corrected_setup_needs_the_live_judge(self):
        J.write_page(setup=J.SETUP.replace("results/test.json", "results/other.json"))
        self.declare()
        J.judge("may launch")
        self.assertTrue(X.status(NAME)["judge_ok"])
        self.assertFalse(self.launch())

    def test_withdrawal_link_tracks_the_existing_control(self):
        def check(offered):
            rows = server.exp_index()
            with mock.patch.object(X, "load", side_effect=AssertionError("the rows already know")):
                panel = server.nav_html("/", rows)
            self.assertEqual('data-withdraw="1"' in panel, offered)
            self.assertEqual('id="exp-withdraw"' in "".join(server.exp_header(NAME)), offered)
        check(True)
        click = seal.CLICKS[NAME]
        click["left"] = 0
        check(False)
        click["left"] = 1
        check(True)
        X.approval_cut(NAME, click["ap"]["t"])
        check(False)

    def test_withdraw(self):
        import owner
        with mock.patch.object(server, "approve_refusal", return_value=None):
            self.assertTrue(owner.withdraw_approval(None, NAME, {})["ok"])
        self.assertFalse(self.launch())

    def test_corrected_setup_with_authenticated_judge(self):
        import logbook
        J.write_page(setup=J.SETUP.replace("results/test.json", "results/other.json"))
        self.declare()
        row = dict(name="Check", who="referee", started=J.time.time(), page=J.PAGE, run="123456789abc", ruling="may launch", status="done")
        caller = dict(who="referee", kind="rule", t=row["started"], id="a")
        with mock.patch.object(logbook, "caller", return_value=caller):
            self.assertEqual(logbook.post(dict(state=server.STATE, row=row), "key"), {"ok": True})
        self.assertTrue(self.launch())
