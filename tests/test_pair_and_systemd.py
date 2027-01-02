"""Tests for Phase 4 foundations: one-time pairing (app/pair.py, POST /api/pair/redeem, lab pair)
and systemd --user unit generation (app/deploy.py, lab systemd).
"""
import argparse
import atexit
import contextlib
import email.parser
import fcntl
import hashlib
import http.client
import io
import json
import os
import pathlib
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))
sys.path.insert(0, APP)

if "project" not in sys.modules:
    TMP = tempfile.mkdtemp(prefix="lab-test-pair-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run(
        [sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "PairTest"],
        check=True,
        capture_output=True,
    )
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import deploy  # noqa: E402
import lab  # noqa: E402
import owner  # noqa: E402
import pair  # noqa: E402
import server  # noqa: E402
import worktrees  # noqa: E402


class PairUnitTests(unittest.TestCase):
    def setUp(self):
        self.state_dir = tempfile.mkdtemp(prefix="lab-pair-unit-")
        self.addCleanup(shutil.rmtree, self.state_dir, True)
        pair.reset_rate_limit()

    def test_create_stores_only_sha256_hash_and_mode_600(self):
        code = pair.create_code(self.state_dir, ttl_s=300, now=1000.0)
        self.assertRegex(code, r"^[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}$")

        path = os.path.join(self.state_dir, pair.FILE)
        st = os.lstat(path)
        self.assertTrue(stat.S_ISREG(st.st_mode))
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)

        raw = open(path, encoding="utf-8").read()
        self.assertNotIn(code, raw)
        self.assertNotIn(code.lower(), raw)
        self.assertNotIn(code.replace("-", ""), raw)

        expected_hash = hashlib.sha256(code.encode("ascii")).hexdigest()
        data = json.loads(raw)
        self.assertEqual(len(data["codes"]), 1)
        self.assertEqual(data["codes"][0]["hash"], expected_hash)
        self.assertEqual(data["codes"][0]["exp"], 1300.0)

    def test_redeem_once_and_reject_replay(self):
        code = pair.create_code(self.state_dir, ttl_s=300, now=1000.0)
        # Accepts trimmed / lowercase form on first redemption
        self.assertTrue(pair.redeem(self.state_dir, f"  {code.lower()} \n", now=1100.0))
        # Replay must fail
        self.assertFalse(pair.redeem(self.state_dir, code, now=1101.0))
        # File should now have 0 codes
        data = json.loads(open(os.path.join(self.state_dir, pair.FILE), encoding="utf-8").read())
        self.assertEqual(data["codes"], [])

    def test_mint_and_redeem_hold_the_same_process_lock_across_replacement(self):
        # A concurrent lab pair must not save its stale copy after the server consumes a code.
        def busy():
            with self.assertRaises(BlockingIOError), pair._locked(self.state_dir, wait=0):
                pass

        def locked(fn):
            return lambda *args: (busy(), fn(*args))[1]

        with mock.patch.object(pair, "_read_entries", locked(pair._read_entries)), \
                mock.patch.object(pair, "_write_entries", locked(pair._write_entries)):
            code = pair.create_code(self.state_dir)
            self.assertTrue(pair.redeem(self.state_dir, code))
        with pair._locked(self.state_dir, wait=0):
            pass

    def test_a_lock_an_agent_can_take_with_read_access_holds_up_nothing(self):
        fd = os.open(self.state_dir, os.O_RDONLY | os.O_DIRECTORY)   # all that the agents' sandbox leaves open
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        made = []
        t = threading.Thread(target=lambda: made.append(pair.create_code(self.state_dir)), daemon=True)
        t.start(); t.join(5)
        self.assertEqual(len(made), 1)
        self.assertEqual(stat.S_IMODE(os.lstat(os.path.join(self.state_dir, pair.LOCK)).st_mode), 0o200)
        if os.getuid():   # flock needs no more than an open file, so the lock file must not open for reading
            with self.assertRaises(PermissionError):
                os.open(os.path.join(self.state_dir, pair.LOCK), os.O_RDONLY)

    def test_the_wait_for_a_busy_lock_ends(self):
        code = pair.create_code(self.state_dir)
        with pair._locked(self.state_dir), mock.patch.object(pair, "LOCK_WAIT_S", 0.2):
            with self.assertRaises(BlockingIOError):
                pair.create_code(self.state_dir)
            with self.assertRaises(BlockingIOError):   # not "invalid code"
                pair.redeem(self.state_dir, code)
        self.assertTrue(pair.redeem(self.state_dir, code))

    def test_a_lock_file_that_is_not_the_labs_own_is_refused(self):
        path = os.path.join(self.state_dir, pair.LOCK)
        other = os.path.join(self.state_dir, "other")
        open(other, "w").close()
        os.chmod(other, 0o200)
        for make in (lambda: os.symlink(other, path), lambda: os.link(other, path), lambda: os.mkfifo(path, 0o200), lambda: (os.link(other, path), os.remove(other), os.chmod(path, 0o600))):
            make()
            with self.assertRaises(OSError), pair._locked(self.state_dir):
                pass
            os.remove(path)

    def test_reject_expired_unknown_and_malformed_codes(self):
        code = pair.create_code(self.state_dir, ttl_s=60, now=1000.0)
        # Unknown code
        self.assertFalse(pair.redeem(self.state_dir, "0000-0000-0000-0000", now=1010.0))
        # Malformed codes
        for bad in ("", None, 1234, "ABCD-EFGH-1234-5678", "ABCD1234567890EF", "AAAA-BBBB-CCCC-DDDD\nX"):
            self.assertFalse(pair.redeem(self.state_dir, bad, now=1010.0), repr(bad))
        # Expired code (exp == now is expired)
        self.assertFalse(pair.redeem(self.state_dir, code, now=1060.0))
        self.assertFalse(pair.redeem(self.state_dir, code, now=1061.0))

    def test_active_code_cap_enforced(self):
        codes = [pair.create_code(self.state_dir, ttl_s=300, now=1000.0 + i) for i in range(7)]
        data = json.loads(open(os.path.join(self.state_dir, pair.FILE), encoding="utf-8").read())
        self.assertEqual(len(data["codes"]), pair.MAX_CODES)
        # Oldest two evicted
        self.assertFalse(pair.redeem(self.state_dir, codes[0], now=1010.0))
        self.assertFalse(pair.redeem(self.state_dir, codes[1], now=1010.0))
        # Newest five all redeemable once
        for c in codes[2:]:
            self.assertTrue(pair.redeem(self.state_dir, c, now=1010.0))
            self.assertFalse(pair.redeem(self.state_dir, c, now=1010.0))

    def test_reject_symlinks(self):
        target = os.path.join(self.state_dir, "outside.json")
        with open(target, "w", encoding="utf-8") as f:
            f.write('{"codes": []}\n')
        link = os.path.join(self.state_dir, pair.FILE)
        os.symlink(target, link)

        with self.assertRaises(OSError):
            pair.create_code(self.state_dir, ttl_s=300, now=1000.0)
        self.assertFalse(pair.redeem(self.state_dir, "AAAA-BBBB-CCCC-DDDD", now=1000.0))

        # Symlinked state_dir also rejected
        dir_link = os.path.join(self.state_dir, "dir_link")
        real_sub = os.path.join(self.state_dir, "real_sub")
        os.makedirs(real_sub)
        os.symlink(real_sub, dir_link)
        with self.assertRaises(OSError):
            pair.create_code(dir_link, ttl_s=300, now=1000.0)
        self.assertFalse(pair.redeem(dir_link, "AAAA-BBBB-CCCC-DDDD", now=1000.0))

    def test_cmd_pair_mints_redeemable_code(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            lab.cmd_pair(argparse.Namespace(lab=server.project.LAB, ttl=120))
        text = out.getvalue()
        m = re.search(r"([0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4})", text)
        self.assertTrue(m, text)
        self.assertIn(f"http://127.0.0.1:{server.project.config()['port']}/pair", text)
        self.assertTrue(pair.redeem(server.guard_home(), m.group(1)))
        self.assertFalse(pair.redeem(server.guard_home(), m.group(1)))


class PairHttpTests(unittest.TestCase):
    port = 8000

    def setUp(self):
        owner.CODES.clear()
        owner.SESSIONS.clear()
        pair.reset_rate_limit()
        tmp = self.enterContext(tempfile.TemporaryDirectory())   # by its real path: a guard folder behind a link redeems nothing
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=os.path.realpath(tmp)))

    def post(self, path, body, *, owner_secret=None, site="same-origin"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        hdr_lines = [
            f"Host: 127.0.0.1:{self.port}",
            "Content-Type: application/json",
            f"Content-Length: {len(raw)}",
        ]
        if site is not None:
            hdr_lines.append(f"Sec-Fetch-Site: {site}")
        if owner_secret is not None:
            hdr_lines.append(f"X-Lab-Owner: {owner_secret}")

        h = object.__new__(server.H)
        h.rfile = io.BytesIO(raw)
        h.wfile = io.BytesIO()
        h.headers = email.parser.Parser().parsestr("\r\n".join(hdr_lines) + "\r\n\r\n")
        h.path = path
        h.command = "POST"
        h.request_version = "HTTP/1.1"
        h.requestline = f"POST {path} HTTP/1.1"
        h.client_address = ("127.0.0.1", 50000)
        h.server = types.SimpleNamespace(server_address=("127.0.0.1", self.port))
        h._headers_buffer = []
        h.close_connection = True
        h.do_POST()

        wire = h.wfile.getvalue()
        head, _, resp_body = wire.partition(b"\r\n\r\n")
        head_lines = head.decode("iso-8859-1").split("\r\n")
        status = int(head_lines[0].split(" ", 2)[1])
        headers = {}
        for ln in head_lines[1:]:
            k, sep, v = ln.partition(":")
            if sep:
                headers[k.strip()] = v.strip()
        return status, headers, resp_body.decode("utf-8", "replace")

    def test_redeem_issues_working_owner_session_and_rejects_replay(self):
        code = pair.create_code(server.guard_home(), ttl_s=300)
        status, headers, body = self.post("/api/pair/redeem", {"code": code})
        self.assertEqual(status, 200, body)
        data = json.loads(body)
        self.assertTrue(data.get("ok"))
        secret = data.get("owner")
        self.assertIsInstance(secret, str)
        self.assertGreaterEqual(len(secret), 20)

        cookie = headers.get("Set-Cookie") or ""
        self.assertIn(f"{owner.COOKIE}={secret}", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertEqual(headers.get("Cache-Control"), "no-store")

        # Returned session secret works on an owner-only endpoint
        st2, _, body2 = self.post("/api/owner/cookie", {}, owner_secret=secret)
        self.assertEqual(st2, 200, body2)
        self.assertEqual(json.loads(body2), {"ok": True})

        # Replay of the same code is rejected with 403
        st3, _, body3 = self.post("/api/pair/redeem", {"code": code})
        self.assertEqual(st3, 403, body3)

    def test_redeem_refuses_a_guard_folder_that_is_not_private(self):
        code = pair.create_code(server.guard_home(), ttl_s=300)
        home, real = server.guard_home(), os.environ["XDG_STATE_HOME"]
        loose = os.path.join(home, pair.FILE)
        os.chmod(loose, 0o622)   # another account could have written the code
        self.assertEqual(self.post("/api/pair/redeem", {"code": code})[0], 403)
        os.chmod(loose, 0o600)
        os.symlink(real, real + "-link")
        self.addCleanup(os.remove, real + "-link")
        within = os.path.join(server.ROOT, "state-in-project")
        self.addCleanup(shutil.rmtree, within, True)
        shutil.copytree(real, within, ignore=shutil.ignore_patterns(pair.LOCK))   # it opens for writing only
        for folder in (real + "-link", within):
            with mock.patch.dict(os.environ, XDG_STATE_HOME=folder):
                status, _, body = self.post("/api/pair/redeem", {"code": code})
            self.assertEqual(status, 403, folder)
            self.assertIn("private folder", body)
        self.assertEqual(owner.SESSIONS, [])
        self.assertEqual(self.post("/api/pair/redeem", {"code": code})[0], 200)   # a refusal spent nothing

    def test_a_busy_lock_spends_neither_the_code_nor_an_attempt(self):
        code = pair.create_code(server.guard_home(), ttl_s=300)
        with pair._locked(server.guard_home()), mock.patch.object(pair, "LOCK_WAIT_S", 0.05):
            for _ in range(pair.MAX_ATTEMPTS + 1):
                status, _, body = self.post("/api/pair/redeem", {"code": code})
                self.assertEqual(status, 503, body)
        self.assertEqual(self.post("/api/pair/redeem", {"code": code})[0], 200)

    def test_paired_devices_restart_and_revoke_independently(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=os.path.realpath(tmp)))
        self.enterContext(mock.patch.multiple(owner, SAVED={}, SESSIONS=[], CODES={}, SESSION_FILE=None))
        self.enterContext(mock.patch.object(server, "settings_file", return_value={}))
        self.enterContext(mock.patch.object(sys, "platform", "darwin"))
        self.assertIsNone(owner.restore())
        devices = []
        for _ in range(2):
            code = pair.create_code(server.guard_home(), ttl_s=300)
            status, _, body = self.post("/api/pair/redeem", {"code": code})
            self.assertEqual(status, 200)
            devices.append(json.loads(body)["owner"])
        self.assertIsNone(owner.restore())
        self.assertEqual(self.post("/api/pair/redeem", {"code": code})[0], 403)
        self.assertEqual(self.post("/api/logout", {}, owner_secret=devices[0])[0], 200)
        self.assertIsNone(owner.restore())
        for secret, expected in zip(devices, (403, 200)):
            self.assertEqual(self.post("/api/owner/cookie", {}, owner_secret=secret)[0], expected)
        with mock.patch.object(sys, "platform", "linux"), mock.patch.dict(server.SANDBOX_WORKED, ok=True):
            self.assertIsNone(owner.restore())
        self.assertIsNotNone(owner.secret_digest(devices[1]))

    def test_pairing_does_not_overwrite_a_damaged_file_of_sign_ins(self):
        self.enterContext(mock.patch.multiple(owner, SAVED={}, SESSIONS=[], CODES={}, SESSION_FILE=os.path.join(server.guard_home(), owner.KEPT)))
        with open(owner.SESSION_FILE, "w", encoding="utf-8") as f:
            f.write("damaged")
        os.chmod(owner.SESSION_FILE, 0o600)
        status, headers, body = self.post("/api/pair/redeem", {"code": pair.create_code(server.guard_home())})
        self.assertEqual(status, 503, body)
        self.assertIn(owner.SESSION_FILE, json.loads(body)["error"])
        self.assertNotIn("Set-Cookie", headers)
        with open(owner.SESSION_FILE, encoding="utf-8") as f:
            self.assertEqual(f.read(), "damaged")

    def test_wrong_code_rejected_and_rate_limited(self):
        valid = pair.create_code(server.guard_home(), ttl_s=300)
        # Cross-site request is rejected before consuming the code
        st_cs, _, _ = self.post("/api/pair/redeem", {"code": valid}, site="cross-site")
        self.assertEqual(st_cs, 403)

        # Repeated wrong attempts return 403 until MAX_ATTEMPTS is reached
        for _ in range(pair.MAX_ATTEMPTS):
            st, _, _ = self.post("/api/pair/redeem", {"code": "0000-0000-0000-0000"})
            self.assertEqual(st, 403)

        # Once locked out, even a valid code is rejected with 429 and not consumed
        st_rl, _, body_rl = self.post("/api/pair/redeem", {"code": valid})
        self.assertEqual(st_rl, 429, body_rl)

        # After rate limit resets, the unconsumed valid code still works
        pair.reset_rate_limit()
        st_ok, _, body_ok = self.post("/api/pair/redeem", {"code": valid})
        self.assertEqual(st_ok, 200, body_ok)


class PairPageTests(unittest.TestCase):
    """The page /pair over a real connection, as a browser uses it."""
    def setUp(self):
        owner.SESSIONS.clear()
        pair.reset_rate_limit()
        tmp = self.enterContext(tempfile.TemporaryDirectory())   # by its real path, as in PairHttpTests
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=os.path.realpath(tmp)))
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        self.port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close(), thread.join(10)))

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        self.addCleanup(c.close)
        if body is not None:
            headers.update({"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin", "Origin": f"http://127.0.0.1:{self.port}"})
        c.request(method, path, None if body is None else json.dumps(body), headers)
        resp = c.getresponse()
        return resp.status, resp.headers, resp.read().decode("utf-8")

    def test_page_signs_a_browser_in_once(self):
        status, headers, page = self.ask("GET", "/pair")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        nonce = re.search(r"script-src 'nonce-([^']+)'", headers["Content-Security-Policy"]).group(1)
        self.assertEqual(re.findall(r"<script[^>]*>", page), [f'<script nonce="{nonce}">'])
        self.assertNotRegex(page, r"<[^>]+\son[a-z]+=")   # no inline handler: the policy would not run it
        endpoint = re.search(r'fetch\("([^"]+)"', page).group(1)

        code = pair.create_code(server.guard_home(), ttl_s=300)
        self.assertEqual(self.ask("POST", "/api/owner/cookie", {})[0], 403)
        status, _, body = self.ask("POST", endpoint, {"code": code})
        self.assertEqual(status, 200, body)
        secret = json.loads(body)["owner"]
        self.assertRegex(secret, r"^[A-Za-z0-9_-]+$")   # what the script of every page takes from /#owner=, the way left without storage
        self.assertEqual(self.ask("POST", "/api/owner/cookie", {}, **{"X-Lab-Owner": secret})[0], 200)
        self.assertEqual(self.ask("POST", endpoint, {"code": code})[0], 403)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_page_keeps_the_secret_out_of_the_address(self):
        """An address stays in the history and in the navigation entry; the secret goes where app.js reads it."""
        script = re.search(r"<script[^>]*>(.*)</script>", self.ask("GET", "/pair")[2], re.S).group(1)
        js = pathlib.Path(APP, "app", "assets", "app.js").read_text(encoding="utf-8")
        self.assertIn('localStorage.getItem("lab-owner")', js)
        subprocess.run(["node", "-e", """
const assert = require("node:assert/strict");
let submit, full = false, stored = {}, went = [];
const part = {"[role=status]": {}, button: {}, input: {value: "abcd 1234-ABCD1234"}};
const form = {addEventListener: (_, fn) => submit = fn, querySelector: s => part[s]};
const document = {querySelector: () => form}, location = {replace: url => went.push(url)};
const fetch = async (url, o) => { assert.equal(JSON.parse(o.body).code, "abcd-1234-ABCD-1234"); return {json: async () => ({ok: true, owner: "s3cret"})}; };
Object.defineProperty(globalThis, "localStorage", {value: {setItem(k, v) { if (full) throw new Error("no storage"); stored[k] = v; }}});
""" + script + """
(async () => {
  const e = {target: form, preventDefault() {}};
  await submit(e);
  assert.deepEqual([went, stored], [["/"], {"lab-owner": "s3cret"}]);
  full = true; await submit(e);
  assert.deepEqual(went, ["/", "/#owner=s3cret"]);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""], check=True, timeout=60)


class DeviceTests(unittest.TestCase):
    """`lab serve`, `lab pair` and `lab devices` as processes of their own, and a browser's requests over real connections."""
    def setUp(self):
        self.tmp = os.path.realpath(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = os.path.join(self.tmp, "project")
        for d in ("project", "home", "bin"):
            os.mkdir(os.path.join(self.tmp, d))
        self.env = dict(HOME=os.path.join(self.tmp, "home"), XDG_STATE_HOME=os.path.join(self.tmp, "state"), PATH="/usr/bin:/bin", LANG="en_US.UTF-8")   # no real claude on the PATH
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.lab("init", self.root, "--name", "Test")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.folder = os.path.join(self.root, "lab")

    def lab(self, *args, code=0, **env):
        r = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), *args], capture_output=True, text=True, timeout=120, env=dict(self.env, **env))
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def serve(self):
        mark = os.path.join(self.folder, "state", "server.json")
        with contextlib.suppress(FileNotFoundError):
            os.remove(mark)
        log = os.path.join(self.tmp, "serve.log")
        with open(log, "w", encoding="utf-8") as f:
            p = subprocess.Popen([sys.executable, os.path.join(APP, "lab.py"), "serve", self.folder, "--port", str(self.port)], env=self.env, cwd=self.root, stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True)
        self.addCleanup(p.wait)
        self.addCleanup(subprocess.run, ["/bin/kill", "-9", f"-{p.pid}"], capture_output=True)
        for _ in range(600):
            if os.path.exists(mark) or p.poll() is not None:
                break
            time.sleep(0.1)
        with open(log, encoding="utf-8") as f:
            self.assertIsNone(p.poll(), f.read())
        return p

    def post(self, path, body, secret=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        self.addCleanup(c.close)
        headers = {"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin", "Origin": f"http://127.0.0.1:{self.port}", "User-Agent": "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/140.0 Safari/537.36"}
        c.request("POST", path, json.dumps(body), dict(headers, **({"X-Lab-Owner": secret} if secret else {})))
        r = c.getresponse()
        return r.status, json.loads(r.read())

    def pair(self):
        code = re.search(r"(?:[0-9A-F]{4}-){3}[0-9A-F]{4}", self.lab("pair", self.folder)).group()
        status, d = self.post("/api/pair/redeem", {"code": code})
        self.assertEqual(status, 200, d)
        return d["owner"]

    def signed_in(self, secret):
        return self.post("/api/owner/cookie", {}, secret)[0] == 200

    @unittest.skipIf(sys.platform != "darwin" and server.sandbox_missing("bwrap", "socat"), "no sandbox starts here, so no sign-in outlasts the server")
    def test_pair_restart_and_revoke(self):
        p = self.serve()
        first, second, third = (self.pair() for _ in range(3))
        p.terminate()
        p.wait(60)
        self.serve()
        self.assertTrue(all(self.signed_in(s) for s in (first, second, third)))
        said = self.lab("devices", self.folder)
        ids = [hashlib.sha256(s.encode()).hexdigest()[:8] for s in (first, second, third)]
        for i in ids:
            self.assertRegex(said, rf"{i}  Chrome on Mac +signed in \d{{4}}-\d\d-\d\d \d\d:\d\d, last seen \d{{4}}-")
        self.assertNotIn(first, said)

        self.assertIn("Signed out: Chrome on Mac", self.lab("devices", self.folder, "revoke", ids[0]))
        self.assertEqual([self.signed_in(s) for s in (first, second, third)], [False, True, True])   # at once, by the server that runs
        self.assertIn("No signed-in browser", self.lab("devices", self.folder, "revoke", ids[0], code=1))
        self.assertIn("Usage", self.lab("devices", self.folder, "revoke", code=1))
        self.assertIn("Only the owner", self.lab("devices", self.folder, "revoke", ids[1], code=1, LAB_SENT_BY="worker"))

        self.assertEqual(self.post("/api/devices/revoke", {"device": ids[1]})[0], 403)
        self.assertEqual(self.post("/api/devices/revoke", {"device": ids[1]}, first)[0], 403)
        page = self.post("/api/settings/read", {}, third)[1]["editor"]
        self.assertIn(f'data-device="{ids[1]}"', page)
        self.assertNotIn(f'data-device="{ids[2]}"', page)   # this browser has "Sign out"
        self.assertEqual(self.post("/api/devices/revoke", {"device": ids[1]}, third), (200, {"ok": True}))
        self.assertIn("error", self.post("/api/devices/revoke", {"device": ""}, third)[1])   # every digest begins with it
        self.assertEqual([self.signed_in(s) for s in (first, second, third)], [False, False, True])


class SystemdUnitTests(unittest.TestCase):
    ENV = {"PATH": "/home/me/.local/bin:/usr/bin:/bin"}

    def test_systemd_unit_runs_the_launcher_and_is_escaped(self):
        unit = deploy.systemd_unit(
            "/srv/my project/demo",
            labrel="lab",
            env=self.ENV,
            port=8123,
            name="demo-lab",
        )
        self.assertIn("[Unit]", unit)
        self.assertIn("Description=Research Lab (demo-lab) on 127.0.0.1", unit)
        self.assertIn("[Service]", unit)
        self.assertIn("WorkingDirectory=/srv/my project/demo", unit.splitlines())
        self.assertIn("ExecStart=/bin/bash ", unit)
        self.assertNotIn(sys.executable, unit)
        self.assertIn("Environment=PATH=/home/me/.local/bin:/usr/bin:/bin", unit.splitlines())
        self.assertNotIn("XDG_STATE_HOME", unit)
        self.assertIn('serve "/srv/my project/demo/lab" --port 8123', unit)
        self.assertIn("Restart=on-failure", unit)
        self.assertIn("RestartSec=5", unit)
        self.assertIn("NoNewPrivileges=yes", unit)
        self.assertIn("KillMode=process", unit.splitlines())
        for name in ("PrivateTmp", "ProtectSystem", "ReadWritePaths", "StateDirectory"):   # a user manager may refuse them, or the provider CLIs cannot write their homes
            self.assertNotRegex(unit, rf"(?m)^{name}=")
        head = unit.partition("[Service]")[0].splitlines()   # [Unit] is where systemd reads them
        self.assertIn("StartLimitIntervalSec=300", head)
        self.assertIn("StartLimitBurst=5", head)
        self.assertIn("[Install]", unit)
        self.assertIn("WantedBy=default.target", unit)

    def test_systemd_unit_escapes_percent_specifiers(self):
        unit = deploy.systemd_unit("/srv/100%proj", env={"PATH": "/opt/50% off:/bin", "XDG_STATE_HOME": "/srv/state"}, name="lab%1")
        self.assertIn("Description=Research Lab (lab%%1) on 127.0.0.1", unit)
        self.assertIn("WorkingDirectory=/srv/100%%proj", unit)
        self.assertIn('Environment="PATH=/opt/50%% off:/bin"', unit.splitlines())
        self.assertIn("Environment=XDG_STATE_HOME=/srv/state", unit.splitlines())

    def test_project_paths_are_literal_in_each_directive(self):
        lines = deploy.systemd_unit("/srv/${USER} project").splitlines()
        self.assertIn("WorkingDirectory=/srv/${USER} project", lines)
        self.assertIn('serve "/srv/$${USER} project/lab"', next(s for s in lines if s.startswith("ExecStart=")))
        for suffix in (" ", "\\"):
            self.assertIn(f"WorkingDirectory=/srv/a{suffix}/", deploy.systemd_unit("/srv/a" + suffix).splitlines())

    def test_systemd_unit_rejects_newline_and_control_injection(self):
        for bad_root in ("/srv/proj\nExecStart=/bin/sh", "/srv/proj\r\nX=1", "/srv/proj\x00x", ""):
            with self.assertRaises(ValueError, msg=repr(bad_root)):
                deploy.systemd_unit(bad_root)
        for bad_name in ("ok\nExecStart=/bin/sh", "ok\rX", "a/b", "../x", ""):
            with self.assertRaises(ValueError, msg=repr(bad_name)):
                deploy.systemd_unit("/srv/proj", name=bad_name)
        for bad_labrel in ("../outside", "/abs", "lab\nExecStart=/bin/sh", ""):
            with self.assertRaises(ValueError, msg=repr(bad_labrel)):
                deploy.systemd_unit("/srv/proj", labrel=bad_labrel)
        for bad_env in ({"PATH": "/bin\nRestart=no"}, {"PATH": ""}, {}, {"PATH": "/bin", "XDG_STATE_HOME": "/x\nRestart=no"}):
            with self.assertRaises(ValueError, msg=repr(bad_env)):
                deploy.systemd_unit("/srv/proj", env=bad_env)
        for bad_port in (80, 0, 70000, True, "8000"):
            with self.assertRaises(ValueError, msg=repr(bad_port)):
                deploy.systemd_unit("/srv/proj", port=bad_port)

    @unittest.skipUnless(shutil.which("uv"), "the launcher needs uv")
    def test_exec_start_can_import_the_server(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            lab.cmd_systemd(argparse.Namespace(lab=server.project.LAB, out=None, name=None, port=None))
        lines = out.getvalue().splitlines()
        args = shlex.split(next(ln for ln in lines if ln.startswith("ExecStart=")).partition("=")[2])
        env = dict(shlex.split(ln.partition("=")[2])[0].split("=", 1) for ln in lines if ln.startswith("Environment="))
        self.assertEqual(args[2], "serve")
        args[2] = "check"   # imports the server and its packages, and starts nothing
        r = subprocess.run(args, env=dict(env, HOME=os.path.expanduser("~")), cwd="/", capture_output=True, text=True, timeout=300)
        self.assertIn("pages checked", r.stdout, r.stderr)

    @unittest.skipUnless(shutil.which("uv"), "the launcher needs uv")
    def test_the_process_of_the_unit_is_the_server(self):
        tmp = os.path.realpath(self.enterContext(tempfile.TemporaryDirectory()))
        uv, root, home = shutil.which("uv"), os.path.join(tmp, "project"), os.path.join(tmp, "home")
        for d in ("project", "home", "bin"):
            os.mkdir(os.path.join(tmp, d))
        os.symlink(uv, os.path.join(tmp, "bin", "uv"))   # uv alone: no real claude on the PATH
        subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", root, "--name", "Test"], check=True, capture_output=True, env=dict(os.environ, HOME=home))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        lines = deploy.systemd_unit(root, env={"PATH": os.path.join(tmp, "bin") + ":/usr/bin:/bin", "XDG_STATE_HOME": os.path.join(tmp, "state")}, port=port).splitlines()
        env = dict(shlex.split(ln.partition("=")[2])[0].split("=", 1) for ln in lines if ln.startswith("Environment="))
        for name, words in (("UV_CACHE_DIR", ["cache", "dir"]), ("UV_PYTHON_INSTALL_DIR", ["python", "dir"])):   # what uv has already, for the empty home
            env[name] = subprocess.run([uv, *words], check=True, capture_output=True, text=True).stdout.strip()
        args = shlex.split(next(ln for ln in lines if ln.startswith("ExecStart=")).partition("=")[2])
        state, log = os.path.join(root, "lab", "state"), os.path.join(tmp, "serve.log")
        with open(log, "w", encoding="utf-8") as f:
            p = subprocess.Popen(args, env=dict(env, HOME=home), cwd=root, stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True)
        self.addCleanup(p.wait)
        self.addCleanup(subprocess.run, ["/bin/kill", "-9", f"-{p.pid}"], capture_output=True)   # whatever is left of it, when the test fails
        for _ in range(1200):
            if os.path.exists(os.path.join(state, "server.json")) or p.poll() is not None:
                break
            time.sleep(0.1)
        with open(log, encoding="utf-8") as f:
            self.assertIsNone(p.poll(), f.read())
        with open(os.path.join(state, "server.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["pid"], p.pid)   # the server itself, with no uv or bash above it
        p.terminate()   # as KillMode=process does: this one process and no other
        p.wait(60)
        worktrees.probe_serve_lock(state)   # raises while a server left behind still holds it
        with socket.socket() as s:
            self.assertNotEqual(s.connect_ex(("127.0.0.1", port)), 0)

    def test_lab_systemd_cli_stdout_and_out_file(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            lab.cmd_systemd(argparse.Namespace(lab=server.project.LAB, out=None, name="myunit", port=8090))
        rendered = out.getvalue()
        self.assertIn("Description=Research Lab (myunit) on 127.0.0.1", rendered)
        self.assertIn("NoNewPrivileges=yes", rendered)
        self.assertIn("--port 8090", rendered)

        tmp_dir = tempfile.mkdtemp(prefix="lab-systemd-cli-")
        self.addCleanup(shutil.rmtree, tmp_dir, True)
        dest = os.path.join(tmp_dir, "research-lab-myunit.service")
        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2):
            lab.cmd_systemd(argparse.Namespace(lab=server.project.LAB, out=dest, name="myunit", port=None))
        self.assertTrue(os.path.isfile(dest))
        self.assertIn("KillMode=process", open(dest, encoding="utf-8").read())
        self.assertIn("systemctl --user daemon-reload", out2.getvalue())

        # Refuses overwriting a symlink
        link = os.path.join(tmp_dir, "link.service")
        os.symlink(dest, link)
        with self.assertRaises(SystemExit):
            lab.cmd_systemd(argparse.Namespace(lab=server.project.LAB, out=link, name="myunit", port=None))


class DoctorServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=self.tmp))

    def rows(self, clis=(), path="/nowhere"):
        got = {}
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(lab.subprocess, "run", return_value=mock.Mock(returncode=0, stderr="")), \
                mock.patch.object(server, "child_env", return_value={"PATH": path}):
            lab.doctor_service(lambda ok, what, note: got.__setitem__(what, (ok, note)), clis)
        return got

    def test_looks_on_the_path_of_the_unit(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        for name in ("uv", "claude"):
            with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n")
            os.chmod(os.path.join(tmp, name), 0o755)
        got = self.rows(("claude", "codex"), tmp)
        self.assertEqual({k: v[0] for k, v in got.items()},
                         {"uv": True, "git": False, "ssh": False, "claude": True, "codex": False, "launcher": True, "guard folder": True, "state folder": True})

    def test_guard_folder_that_cannot_be_locked(self):
        with mock.patch.object(pair.fcntl, "flock", side_effect=OSError("no locks available")):
            self.assertEqual(self.rows()["guard folder"], (False, "no locks available"))

    def test_guard_folder_that_pairing_refuses(self):
        os.symlink(self.tmp, self.tmp + "-link")
        self.addCleanup(os.remove, self.tmp + "-link")
        with mock.patch.dict(os.environ, XDG_STATE_HOME=self.tmp + "-link"):
            ok, note = self.rows()["guard folder"]
        self.assertFalse(ok)
        self.assertIn("Set XDG_STATE_HOME", note)

    def test_state_folder_that_cannot_be_locked(self):
        flock = fcntl.flock

        def refuse(fd, how):   # the guard folder has a lock file that stays, the state folder a temporary one without a name
            if not os.fstat(fd if isinstance(fd, int) else fd.fileno()).st_nlink:
                raise OSError("no locks available")
            return flock(fd, how)
        with mock.patch.object(fcntl, "flock", side_effect=refuse):
            got = self.rows()
        self.assertTrue(got["guard folder"][0])
        self.assertEqual(got["state folder"], (False, "no locks available"))

    def test_signed_in_browsers_and_a_stale_one(self):
        def said():
            out = []
            lab.doctor_devices(lambda *a: out.append(a))
            (ok, what, note), = out
            self.assertEqual((ok, what), (None, "signed-in browsers"))
            return note
        self.assertEqual(said(), "0")
        now, path = time.time(), owner.session_file()
        owner.write_sessions(path, {c * 64: dict(exp=None, label="Firefox on Linux", paired=now - 200 * 86400, seen=now - days * 86400) for c, days in (("a", 89), ("b", 91))})
        self.assertEqual(said(), "2; not seen for 90 days: Firefox on Linux (bbbbbbbb). Sign it out with  lab devices revoke <id>")
        os.chmod(path, 0o644)
        self.assertIn("cannot be read", said())

    def test_rci_is_found_in_the_local_bin(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        os.makedirs(os.path.join(home, ".local", "bin"))
        path = os.path.join(home, ".local", "bin", "rci")
        with open(path, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n# RCI_EXPECT_TREE\n")
        os.chmod(path, 0o755)
        cfg = dict(server.project.config(), machines=[dict(name="c", kind="slurm", ssh=[])])
        out = io.StringIO()
        with mock.patch.dict(os.environ, HOME=home, PATH="/usr/bin:/bin"), mock.patch.object(server.project, "config", return_value=cfg), \
                mock.patch.object(lab, "doctor_service"), contextlib.redirect_stdout(out):
            lab.cmd_doctor(argparse.Namespace(lab=server.project.LAB))
        self.assertIn(path + " — RCI_EXPECT_TREE detected in launcher source; not on PATH", out.getvalue())

    def test_names_the_private_folder_of_a_project_that_moved(self):
        here = server.guard_home()   # this project's, with its path written in it
        gone = os.path.join(self.tmp, "research-lab", "notes", "0" * 16)
        os.makedirs(gone)
        with open(os.path.join(gone, "project"), "w", encoding="utf-8") as f:
            f.write(os.path.join(self.tmp, "old-name"))
        out = io.StringIO()
        with mock.patch.object(lab, "doctor_service"), contextlib.redirect_stdout(out):
            lab.cmd_doctor(argparse.Namespace(lab=server.project.LAB))
        lines = [x for x in out.getvalue().splitlines() if "old private folder" in x]
        self.assertEqual(len(lines), 1, out.getvalue())
        self.assertIn(gone, lines[0]); self.assertIn(os.path.join(self.tmp, "old-name"), lines[0]); self.assertIn(here, lines[0])


if __name__ == "__main__":
    unittest.main()
