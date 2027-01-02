"""Owner sessions across restarts, using an isolated state directory and no listener."""
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from test_owner import server
import owner
import pair


class Restart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch.dict(os.environ, XDG_STATE_HOME=os.path.realpath(tmp.name)),
                      mock.patch.object(sys, "platform", "darwin"), mock.patch.object(server, "settings_file", return_value={}),
                      mock.patch.object(owner, "CODES", {}), mock.patch.object(owner, "SESSIONS", []),
                      mock.patch.object(owner, "SAVED", {}), mock.patch.object(owner, "SESSION_FILE", None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.assertIsNone(owner.restore())
        self.path = Path(owner.SESSION_FILE)

    def sign_in(self):
        h = mock.Mock()
        owner.login(h, owner.login_url(8000).split("/")[-1])
        location = h.send_header.call_args_list[0].args[1]
        return mock.Mock(headers={"X-Lab-Owner": location.split("=")[1], "Sec-Fetch-Site": "same-origin"})

    def test_restart_expiry_and_logout(self):
        h = self.sign_in()
        secret = h.headers["X-Lab-Owner"]
        raw = self.path.read_text()
        self.assertNotIn(secret, raw)
        self.assertEqual(list(json.loads(raw)), [hashlib.sha256(secret.encode()).hexdigest()])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertIsNone(owner.restore())
        self.assertIsNone(owner.refusal(h, "/api/commit"))
        self.assertTrue(owner.refusal(mock.Mock(headers=dict(h.headers, **{"X-Lab-Owner": "wrong"})), "/api/commit"))
        with mock.patch.object(time, "time", return_value=time.time() + 31 * 86400):
            self.assertTrue(owner.refusal(h, "/api/commit"))
            owner.restore()
            self.assertTrue(owner.refusal(h, "/api/commit"))
        owner.restore()
        self.assertTrue(owner.logout(h)["ok"])
        self.assertFalse(json.loads(self.path.read_text()))
        owner.restore()
        self.assertTrue(owner.refusal(h, "/api/commit"))

    def test_sign_out_route_requires_owner_and_revokes_only_that_browser(self):
        def post(headers):
            h = object.__new__(server.H)
            h.path = "/api/logout"
            h.server = mock.Mock(server_address=("127.0.0.1", 8000))
            h.headers = {"Host": "127.0.0.1:8000", "Content-Length": "2", **headers}
            h.rfile = io.BytesIO(b"{}")
            def send(s, mime, code=200, headers=None):
                if code == 200:
                    self.assertIn(("Set-Cookie", owner.clear_cookie_header()), headers)
                return code, json.loads(s)
            h.send = send
            return h.do_POST()
        first, second = self.sign_in(), self.sign_in()
        self.assertEqual(post({})[0], 403)
        self.assertEqual(post(first.headers), (200, {"ok": True}))
        owner.restore()
        self.assertEqual(post(first.headers)[0], 403)
        self.assertIsNone(owner.refusal(second, "/api/commit"))

    def test_restoring_a_session_does_not_restore_an_approval(self):
        import seal
        with mock.patch.object(seal, "KEY", None), mock.patch.object(seal, "CLICKS", {}), mock.patch.object(seal, "SAW", {}), mock.patch.object(seal.experiment, "sealed"):
            seal.start()
            ap = {"seal": seal.sign("test", {})}
            self.assertTrue(seal.approved("test", ap))
            h = self.sign_in()
            seal.start()
            owner.restore()
            self.assertIsNone(owner.refusal(h, "/api/commit"))
            self.assertFalse(seal.approved("test", ap))

    def test_only_ten_browsers(self):
        first, *rest = [self.sign_in() for _ in range(11)]
        owner.restore()
        self.assertTrue(owner.refusal(first, "/api/commit"))
        self.assertTrue(all(owner.refusal(h, "/api/commit") is None for h in rest))

    def damage(self):
        """Each way the kept file can be bad, with the words that name it. What was there before lies beside it meanwhile."""
        good = self.path.with_suffix(".old")
        for how, said in ((lambda: (self.path.write_bytes(good.read_bytes()), self.path.chmod(0o644)), "open to other accounts"),
                          (lambda: self.path.symlink_to(good), "is a link"),
                          (lambda: self.path.hardlink_to(good), "more than one name"),
                          (lambda: (self.path.write_text("invalid"), self.path.chmod(0o600)), "damaged"),
                          (lambda: (self.path.write_bytes(b"\xff"), self.path.chmod(0o600)), "damaged"),
                          (lambda: (self.path.write_text("[" * 8000), self.path.chmod(0o600)), "damaged"),
                          (lambda: (self.path.write_text("[]"), self.path.chmod(0o600)), "damaged")):
            self.path.rename(good)
            how()
            yield said
            self.path.unlink(missing_ok=True)
            good.rename(self.path)

    def test_a_bad_file_is_named_at_the_start_and_in_doctor_and_replaced_at_the_next(self):
        import lab
        h = self.sign_in()
        for said in self.damage():
            warning = owner.restore()
            self.assertIn(str(self.path), warning); self.assertIn(said, warning)
            self.assertTrue(owner.refusal(h, "/api/commit"))
            for run in ("the Lab runs on the other file", "no Lab runs"):
                rows = []
                lab.doctor_devices(lambda *a: rows.append(a))
                self.assertIn(str(self.path), rows[0][2], run); self.assertIn(said, rows[0][2], run)
                self.path.with_name(owner.LIVE).unlink(missing_ok=True)
            self.assertTrue(owner.restore())
            new = self.sign_in()
            self.assertIsNone(owner.restore())   # not "until restart" for ever
            for x in (h, new):
                self.assertTrue(owner.refusal(x, "/api/commit"))
            self.assertIsNone(owner.refusal(self.sign_in(), "/api/commit"))
            self.assertEqual(owner.session_file(), str(self.path))

    def test_a_bad_file_left_by_a_run_without_the_sandbox_is_cleared(self):
        h = self.sign_in()
        for _ in self.damage():
            with mock.patch.object(server, "sandbox_profile", return_value={}):
                kept = self.path.rename(self.path.with_suffix(".bad"))
                self.assertTrue(owner.restore())
                kept.rename(self.path)   # written during that run
            self.assertIsNone(owner.restore())
            self.assertEqual(self.path.read_text(), "{}")
            self.assertTrue(owner.refusal(h, "/api/commit"))

    def test_no_sign_in_overwrites_a_file_that_cannot_be_read(self):
        h = self.sign_in()
        for said in self.damage():
            raw = self.path.read_bytes()
            new = mock.Mock(headers={})
            owner.login(new, owner.login_url(8000).split("/")[-1])
            self.assertEqual(new.send.call_args.kwargs["code"], 503)
            self.assertIn(said, json.loads(new.send.call_args.args[0])["error"])
            new.send_response.assert_not_called()
            self.assertEqual(self.path.read_bytes(), raw)
        self.assertIsNone(owner.refusal(h, "/api/commit"))   # the good file is back, and nobody was signed out

    def test_no_sandbox_or_linked_parent_cannot_restore(self):
        h = self.sign_in()
        with mock.patch.object(server, "sandbox_profile", return_value={}):
            self.assertTrue(owner.restore())
            self.assertTrue(owner.refusal(h, "/api/commit"))
        home = self.path.parent
        target = home.rename(home.with_suffix(".old"))
        home.symlink_to(target, target_is_directory=True)
        self.assertTrue(owner.restore())
        self.assertTrue(owner.refusal(h, "/api/commit"))

    def test_revoked_by_another_process_while_the_lab_runs(self):
        first, second = self.sign_in(), self.sign_in()
        gone = hashlib.sha256(first.headers["X-Lab-Owner"].encode()).hexdigest()
        with mock.patch.object(owner, "SAVED", {}), mock.patch.object(owner, "SESSION_FILE", None):   # `lab devices` has none of the server's memory
            path = owner.session_file()
            self.assertEqual(len(owner.devices(path)), 2)
            self.assertEqual(owner.revoke(path, "00000000"), [])
            self.assertEqual(owner.revoke(path, gone[:8]), [gone])
        self.assertTrue(owner.refusal(first, "/api/commit"))
        self.assertIsNone(owner.refusal(second, "/api/commit"))
        self.sign_in()   # written from the server's memory, which must not bring the browser back
        owner.restore()
        self.assertTrue(owner.refusal(first, "/api/commit"))
        self.assertEqual(len(owner.devices(owner.session_file())), 2)

    def test_a_lock_held_by_an_agent_stops_no_request(self):
        h = self.sign_in()
        fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)   # all that the agents' sandbox leaves open
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        said = []
        with mock.patch.object(time, "time", return_value=time.time() + 7200):   # last seen is due
            t = threading.Thread(target=lambda: said.append(owner.refusal(h, "/api/commit")), daemon=True)
            t.start(); t.join(5)
        self.assertEqual(said, [None])

    def test_a_busy_lock_skips_last_seen_and_holds_up_no_other_request(self):
        first, second = self.sign_in(), self.sign_in()
        code, raw, failed, out = owner.login_url(8000).split("/")[-1], self.path.read_text(), mock.Mock(), []
        with pair._locked(self.path.parent), mock.patch.object(pair, "LOCK_WAIT_S", 1):
            acts = [threading.Thread(target=owner.login, args=(failed, code)), threading.Thread(target=lambda: out.append(owner.logout(first)))]
            for t in acts:
                t.start()
            time.sleep(0.2)   # both wait for the lock now
            t0 = time.monotonic()
            with mock.patch.object(time, "time", return_value=time.time() + 7200):
                self.assertIsNone(owner.refusal(second, "/api/commit"))
            self.assertLess(time.monotonic() - t0, 0.4)
            for t in acts:
                t.join(5)
        self.assertEqual(failed.send.call_args.kwargs["code"], 503)
        self.assertIn("error", out[0])
        self.assertEqual(self.path.read_text(), raw)
        self.assertTrue(owner.logout(first)["ok"])
        self.assertTrue(owner.refusal(first, "/api/commit"))

    def test_what_is_kept_of_a_browser(self):
        h = mock.Mock(headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; <b>\x1b[2J) Gecko/20100101 Firefox/140.0"})
        owner.login(h, owner.login_url(8000).split("/")[-1])
        secret = h.send_header.call_args_list[0].args[1].split("=")[1]
        now = time.time()
        d, = owner.devices(owner.session_file())
        self.assertEqual((d["label"], d["id"]), ("Firefox on Linux", hashlib.sha256(secret.encode()).hexdigest()[:8]))
        self.assertAlmostEqual(d["paired"], now, delta=5)
        self.assertEqual(d["seen"], d["paired"])
        with mock.patch.object(time, "time", return_value=now + 2 * 86400):
            self.assertTrue(owner.secret_digest(secret))
            self.assertEqual(owner.devices(owner.session_file())[0]["seen"], now + 2 * 86400)
        self.assertNotIn(secret, self.path.read_text())
        self.assertEqual(owner.browser_name(None), "Browser on an unknown system")

    def test_sign_ins_of_an_older_version_stay(self):
        secret, now = "older", time.time()
        self.path.write_text(json.dumps({hashlib.sha256(b"older").hexdigest(): now + 86400}))
        self.path.chmod(0o600)
        self.assertIsNone(owner.restore())
        self.assertTrue(owner.secret_digest(secret))
        self.assertEqual(owner.devices(owner.session_file())[0]["label"], "Browser")

    def test_without_the_sandbox_browsers_are_listed_and_revoked_until_the_restart(self):
        kept = self.sign_in()
        with mock.patch.object(server, "sandbox_profile", return_value={}):
            self.assertTrue(owner.restore())
            self.assertFalse(self.path.exists())
            first, second = self.sign_in(), self.sign_in()
            (one, _), path = owner.devices(owner.session_file()), owner.session_file()
            self.assertNotEqual(path, str(self.path))
            self.assertNotIn("Max-Age", owner.cookie_header("x"))
            owner.revoke(path, one["id"])
            self.assertTrue(owner.refusal(first, "/api/commit"))
            self.assertIsNone(owner.refusal(second, "/api/commit"))
            with mock.patch.object(time, "time", return_value=time.time() + 100 * 86400):
                self.assertIsNone(owner.refusal(second, "/api/commit"))   # as before: until the restart
            self.path.write_text(json.dumps({hashlib.sha256(second.headers["X-Lab-Owner"].encode()).hexdigest(): time.time() + 86400}))   # as an agent could; one who leaves the other file there gains nothing
            self.path.chmod(0o600)
        self.assertIsNone(owner.restore())
        for h in (kept, first, second):
            self.assertTrue(owner.refusal(h, "/api/commit"))
        self.assertEqual(owner.session_file(), str(self.path))

    def test_known_limit_an_agent_without_the_sandbox_can_forge_a_sign_in_for_later(self):
        """Not a protection: what README says of a run without the sandbox. The agent has the account's rights, so it can also remove the mark of that run."""
        secret, now = "forged", time.time()
        with mock.patch.object(server, "sandbox_profile", return_value={}):
            warning = owner.restore()
            self.path.write_text(json.dumps({hashlib.sha256(secret.encode()).hexdigest(): dict(exp=now + 86400, label="Firefox on Linux", paired=now, seen=now)}))
            self.path.chmod(0o600)
            self.path.with_name(owner.LIVE).unlink()
        self.assertIsNone(owner.restore())
        self.assertTrue(owner.secret_digest(secret))
        self.assertEqual(len(owner.devices(owner.session_file())), 1)   # `lab devices` shows it
        # so the start of that run tells the owner what to remove, and that ends it
        for word in (owner.KEPT, pair.FILE, server.guard_root()):
            self.assertIn(word, warning)
        self.path.unlink()
        self.assertIsNone(owner.restore())
        self.assertIsNone(owner.secret_digest(secret))

    def test_every_start_without_the_sandbox_tells_what_to_remove_after_it(self):
        with mock.patch.object(server, "sandbox_profile", return_value={}):
            self.assertIn(owner.KEPT, owner.restore())
            with pair._locked(self.path.parent), mock.patch.object(pair, "LOCK_WAIT_S", 0):
                self.assertIn(owner.KEPT, owner.restore())
        with mock.patch.object(server, "settings_file", return_value={"sandbox": {"excludedCommands": ["tool"]}}):
            self.assertIn(owner.KEPT, owner.restore())

    def test_a_file_that_is_gone_or_broken_signs_nobody_in(self):
        h = self.sign_in()
        self.path.write_text("broken")
        self.assertTrue(owner.refusal(h, "/api/commit"))
        self.path.unlink()
        self.assertTrue(owner.refusal(h, "/api/commit"))
        self.assertIsNone(owner.refusal(self.sign_in(), "/api/commit"))

    def test_linux_keeps_sign_ins_only_where_the_sandbox_starts(self):
        for works in (True, False):
            with mock.patch.object(sys, "platform", "linux"), mock.patch.dict(server.SANDBOX_WORKED, ok=works), mock.patch.object(server, "sandbox_missing", return_value="bwrap is not installed here"):
                self.assertEqual(owner.restore() is None, works)
                h = self.sign_in()
                self.assertIsNone(owner.refusal(h, "/api/commit"))
                self.assertEqual(self.path.exists(), works)
                owner.restore()
                self.assertEqual(owner.refusal(h, "/api/commit") is None, works)
            self.path.unlink(missing_ok=True)

    def test_disabled_with_an_unprotected_directory(self):
        for setting in ({"excludedCommands": ["tool"]}, {"filesystem": {"allowWrite": [str(self.path.parent)]}}):
            with mock.patch.object(server, "settings_file", return_value={"sandbox": setting}):
                self.assertTrue(owner.restore())
                self.sign_in()
                self.assertFalse(self.path.exists())
