"""A confirmed folder follows one Lab launch. No shell, machine or model is started."""
from unittest import mock

from test_seal import J, NAME, X, seal, server
import remote_launch as remote

MACHINE = dict(name="workbox", label="Box", kind="box", ssh=["box", "backup"])
FOLDER = "/local/research/run-01"


class RemoteLaunch(J.Base):
    def setUp(self):
        super().setUp()
        seal.start()
        self.addCleanup(setattr, seal, "KEY", None)
        self.addCleanup(setattr, X, "sealed", None)
        self.addCleanup(seal.CLICKS.clear)
        for patch in (mock.patch.dict(server.EXP_PROCS, clear=True), mock.patch.object(X, "provenance", return_value={}),
                      mock.patch.object(server.threading, "Thread"), mock.patch.object(server, "machines_cfg", return_value=[MACHINE]),
                      mock.patch.object(server, "ssh", side_effect=AssertionError("unexpected machine access"))):
            patch.start()
            self.addCleanup(patch.stop)
        X.make_ready(NAME, ["echo", "run"], where="workbox", minutes=10, until_exit=True)
        J.judge("may launch")
        st = X.status(NAME)
        self.rd = st["ready"]
        self.marks = dict(st["marks"], cmd=X.cost_mark(self.rd["argv"]), shown=X.shown_mark(st))
        alias, self.mark = remote.destination(self.rd)
        self.assertEqual(alias, "box")

    def approve(self, folder=FOLDER):
        return remote.approve(NAME, self.marks, self.rd, folder, self.mark)

    def start(self):
        with mock.patch.object(server.subprocess, "Popen", return_value=mock.Mock(pid=123)):
            self.assertTrue(server.lab_launch(NAME))

    def test_bad_path_or_changed_host_never_approves(self):
        for path in (None, {}, [], "/", "here", "/.private", "/a/..", "/a//b", "/a/", "/a/./b", "/a/-o", "/a\nb", "/a;b", "/a b", "/" + "a" * 256):
            self.assertTrue(self.approve(path), path)
        for machine in (dict(MACHINE, ssh=["backup", "box"]), dict(MACHINE, kind="slurm"), dict(MACHINE, name="other")):
            with mock.patch.object(server, "machines_cfg", return_value=[machine]):
                self.assertTrue(self.approve())
        self.assertFalse(seal.CLICKS)
        self.assertFalse(X.load()[NAME].get("approval"))

    def test_no_folder_no_grant(self):
        self.assertIsNone(self.approve(""))
        self.start()
        self.assertIsNone(remote.lookup(NAME, MACHINE))

    def test_machine_route_uses_the_folder_of_the_current_start(self):
        import remote_read
        query = dict(state=server.STATE, machine=MACHINE["name"], experiment=NAME, log="logs/out.txt")
        self.assertIsNone(self.approve())
        with mock.patch.object(remote_read.logbook, "caller", return_value={"id": "run"}), mock.patch.object(remote_read, "_receive", return_value=b"ready") as read:
            self.assertIn("error", server.machine_read(query))
            read.assert_not_called()
            self.start()
            self.assertEqual(server.machine_read(query), {"log": "ready"})
            seal.CLICKS.clear()
            self.assertIn("error", server.machine_read(query))
            read.assert_called_once_with("box", FOLDER, "logs/out.txt", "log")

    def test_forced_cli_record_revokes_even_if_the_old_record_returns(self):
        self.assertIsNone(self.approve())
        self.start()
        before = X.load()
        self.assertEqual(remote.lookup(NAME, MACHINE), FOLDER)
        X.end_record(NAME)
        self.assertIsNot(X.launch_record(NAME, X.status(NAME), force="owner override"), False)
        X.save(before)
        self.assertIsNone(remote.lookup(NAME, MACHINE))
        with open(X.remote_marker(NAME), "xb"):
            pass
        self.assertIsNone(remote.lookup(NAME, MACHINE))

    def test_owner_can_see_what_withdrawal_revokes_without_repeating_the_path(self):
        self.assertIsNone(self.approve())
        self.start()
        page = "".join(server.exp_header(NAME))
        self.assertIn("Withdraw also revokes remote file access", page)
        self.assertNotIn(FOLDER, page)
        remote.invalidate(NAME)
        self.assertNotIn("revokes remote file access", "".join(server.exp_header(NAME)))

    def test_only_the_actual_launch_and_approved_machine(self):
        self.assertIsNone(self.approve())
        self.assertIsNone(remote.lookup(NAME, MACHINE))
        self.start()
        self.assertEqual(remote.lookup(NAME, MACHINE), FOLDER)
        self.assertIsNone(remote.lookup(NAME, dict(MACHINE, ssh=["other"])))
        self.assertIsNone(remote.lookup("other", MACHINE))
        with mock.patch.object(server, "machines_cfg", return_value=[dict(MACHINE, ssh=["another"])]):
            self.assertIsNone(remote.lookup(NAME, MACHINE))
        rec = X.load()[NAME]
        self.assertNotIn(FOLDER, str(rec))
        for bad in ("edited", dict(rec, launch=["edited"])):
            with mock.patch.object(X, "load", return_value={NAME: bad}):
                self.assertIsNone(remote.lookup(NAME, MACHINE))
        self.assertEqual(remote.lookup(NAME, MACHINE, with_launch=True), (FOLDER, rec["launch"]["t"]))
        for key, value in (("t", 3), ("pid", 4), ("pid_t", 5), ("by", "hand"), ("command", "other"), ("where", "elsewhere")):
            with mock.patch.object(X, "load", return_value={NAME: dict(rec, launch=dict(rec["launch"], **{key: value}))}):
                self.assertIsNone(remote.lookup(NAME, MACHINE), key)
        X.change(lambda d: d[NAME]["launch"].update(job="123", remote_folder="/another"))
        self.assertEqual(remote.lookup(NAME, MACHINE), FOLDER)
        seal.start()
        self.assertIsNone(remote.lookup(NAME, MACHINE))

    def test_superseding_a_grant_revokes_access_even_if_old_state_returns(self):
        self.assertIsNone(self.approve())
        self.start()
        self.assertEqual(remote.lookup(NAME, MACHINE), FOLDER)
        remote.invalidate(NAME)
        self.assertIsNone(remote.lookup(NAME, MACHINE))

    def test_failed_start_gives_no_grant(self):
        self.assertIsNone(self.approve())
        with mock.patch.object(X, "item_wait"), mock.patch.object(server.subprocess, "Popen", side_effect=OSError("could not start")):
            self.assertFalse(server.lab_launch(NAME))
        self.assertIsNone(remote.lookup(NAME, MACHINE))

    def test_relaunch_cannot_replay_the_grant(self):
        self.assertIsNone(self.approve())
        self.start()
        previous = X.load()
        server.exp_exited(NAME, 1, previous[NAME]["launch"]["t"])
        self.assertEqual(remote.lookup(NAME, MACHINE), FOLDER)
        X.make_ready(NAME, ["echo", "run"], where="workbox", minutes=10, relaunch=True, until_exit=True)
        self.start()
        self.assertIsNone(remote.lookup(NAME, MACHINE))
        with mock.patch.object(X, "load", return_value=previous):
            self.assertIsNone(remote.lookup(NAME, MACHINE))
