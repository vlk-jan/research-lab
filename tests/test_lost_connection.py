"""Tests that a browser which closes its connection leaves no traceback in the Lab's terminal, and that a real error
in a handler still does.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import io
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from contextlib import redirect_stderr
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-closed-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402


class StatusPolling(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_failed_poll_retries_and_clears_the_warning_after_recovery(self):
        with open(os.path.join(APP, "app", "assets", "app.js")) as f:
            js = f.read()
        load = js[js.index("let LOAD_T"):js.index('all(".bar [data-open]', js.index("let LOAD_T"))]
        script = """
const assert = require("node:assert/strict"), stale = {hidden:true}, $ = () => stale, pressed = () => null;
let S, retry, calls = 0;
const setTimeout = fn => retry = fn, clearTimeout = () => { retry = null; };
async function fetch() {
  if (++calls === 1) throw Error("offline");
  if (calls === 2) return {ok:false};
  return {ok:true, json:async () => ({now:1})};
}
function render() { assert.equal(S.now, 1); }
""" + load + """
(async () => {
  await load(false);
  assert.equal(stale.hidden, false);
  await retry();
  assert.equal(stale.hidden, false);
  await retry();
  assert.equal(stale.hidden, true);
  assert.equal(calls, 3);
})();
"""
        subprocess.run(["node", "-e", script], check=True)


class ClosedConnection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)   # a free port, never the owner's
        cls.port = cls.httpd.server_address[1]
        cls.done = threading.Event()   # set when the server has finished a connection, after any error was printed
        shutdown_request = cls.httpd.shutdown_request
        cls.httpd.shutdown_request = lambda r: (shutdown_request(r), cls.done.set())
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def ask(self, reset, path="/nope"):
        """Send a GET; close with a reset at once, or read until the server closes. Returns what was read."""
        self.done.clear()
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        data = b""
        if reset:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        else:
            s.settimeout(5)
            while (c := s.recv(4096)):
                data += c
        s.close()
        self.assertTrue(self.done.wait(5))   # the handler thread answers after its wait
        return data

    def test_closed_browser_leaves_no_traceback(self):
        real = server.H.do_GET
        def slow(h):
            time.sleep(0.2)
            real(h)
        err = io.StringIO()
        with mock.patch.object(server.H, "do_GET", slow), redirect_stderr(err):
            self.ask(reset=True)
        self.assertNotIn("Traceback", err.getvalue())

    def test_real_error_still_prints_a_traceback(self):
        def bad(h):
            raise ValueError("boom-in-handler")
        err = io.StringIO()
        with mock.patch.object(server.H, "do_GET", bad), redirect_stderr(err):
            self.ask(reset=False)
        self.assertIn("boom-in-handler", err.getvalue())

    def test_route_error_still_answers_500(self):
        with mock.patch.object(server, "dashboard", side_effect=ValueError("boom-in-route")):
            r = self.ask(reset=False, path="/")
        self.assertTrue(r.startswith(b"HTTP/1.0 500"))
        self.assertIn(b"boom-in-route", r)

    def test_closed_connection_in_a_route_builds_no_error_page(self):
        codes = []
        real = server.H.send
        def send(h, body, ctype="text/html; charset=utf-8", code=200, keep=0):
            codes.append(code)
            if len(codes) == 1:
                raise BrokenPipeError()
            return real(h, body, ctype, code, keep)
        err = io.StringIO()
        with mock.patch.object(server.H, "send", send), redirect_stderr(err):
            self.ask(reset=False, path="/nope")
        self.assertEqual(codes, [404])
        self.assertNotIn("Traceback", err.getvalue())


if __name__ == "__main__":
    unittest.main()
