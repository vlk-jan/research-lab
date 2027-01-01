"""Security tests for session-bound approval tokens:
- Unauthenticated page loads (even with spoofed browser headers) receive no usable approval tokens.
- Authenticated owner sessions receive tokens bound to their session digest and redeem them normally.
- A token issued to session A cannot be redeemed by session B or an unauthenticated caller, and failed
  cross-session attempts do not consume session A's token.
- Sign-out clears the HttpOnly cookie and revokes all tokens bound to that session.
"""
import atexit
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:
    TMP = tempfile.mkdtemp(prefix="lab-test-session-tokens-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"],
                   check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import owner  # noqa: E402
import server  # noqa: E402


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


class SessionBoundApprovalTokens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        owner.CODES.clear()
        owner.SESSIONS.clear()
        server.APPROVE_TOKENS.clear()
        server.TOKEN_OWNERS.clear()
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"})
        p.start()
        self.addCleanup(p.stop)
        for obj, name in ((server.commitlib, "do_commit"), (server.commitlib, "do_push")):
            m = mock.patch.object(obj, name, return_value={"ok": True})
            m.start()
            self.addCleanup(m.stop)

    def req(self, path, body=None, headers=None):
        h = dict(headers or {})
        data = None
        if body is not None:
            h.setdefault("Content-Type", "application/json")
            data = json.dumps(body).encode()
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=h)
        try:
            resp = urllib.request.build_opener(Stay).open(r)
        except urllib.error.HTTPError as e:
            resp = e
        return resp.status, resp.headers, resp.read().decode("utf-8", "replace")

    def login_session(self):
        path = owner.login_url(self.port).split(str(self.port), 1)[1]
        code, hdrs, _ = self.req(path, headers={
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-Dest": "document",
            "User-Agent": "Mozilla/5.0",
        })
        self.assertEqual(code, 302)
        loc = hdrs.get("Location") or ""
        self.assertTrue(loc.startswith("/#owner="), loc)
        secret = loc.split("=", 1)[1]
        cookie = hdrs.get("Set-Cookie") or ""
        return secret, cookie

    def test_login_sets_httponly_samesite_strict_cookie(self):
        secret, cookie = self.login_session()
        self.assertIn(f"lab_owner={secret}", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertIn("Path=/", cookie)

    def test_unauthenticated_spoofed_browser_get_receives_no_usable_token(self):
        session_a, _ = self.login_session()
        spoofed = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Site": "none",
        }
        code, _, html = self.req("/commit", headers=spoofed)
        self.assertEqual(code, 200)
        m = re.search(r'id="cm-form" data-token="([^"]*)" data-once="([^"]*)"', html)
        self.assertTrue(m, "commit form rendered")
        self.assertEqual(m.group(2), "", "unauthenticated GET must not receive an approval token")
        self.assertEqual(server.APPROVE_TOKENS, {})
        # Same check with Sec-Fetch-Site: same-origin and bogus cookie
        spoofed["Sec-Fetch-Site"] = "same-origin"
        spoofed["Cookie"] = "lab_owner=not-a-valid-session"
        code, _, html = self.req("/commit", headers=spoofed)
        self.assertEqual(code, 200)
        m = re.search(r'id="cm-form" data-token="([^"]*)" data-once="([^"]*)"', html)
        self.assertEqual(m.group(2), "")
        self.assertEqual(server.APPROVE_TOKENS, {})
        # Empty token cannot be redeemed even by a valid session
        pcode, _, pbody = self.req(
            "/api/commit",
            body=dict(files=["a"], message="m", token=m.group(1), once=""),
            headers={"Sec-Fetch-Site": "same-origin", "X-Lab-Owner": session_a},
        )
        self.assertEqual(pcode, 403, pbody)

    def test_authenticated_session_receives_and_redeems_bound_token(self):
        session_a, _ = self.login_session()
        digest_a = hashlib.sha256(session_a.encode()).hexdigest()
        code, _, html = self.req("/commit", headers={
            "User-Agent": "Mozilla/5.0",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Site": "same-origin",
            "Cookie": f"lab_owner={session_a}",
        })
        self.assertEqual(code, 200)
        m = re.search(r'id="cm-form" data-token="([^"]*)" data-once="([^"]+)"', html)
        self.assertTrue(m, "authenticated GET must receive a non-empty approval token")
        fp, tok = m.group(1), m.group(2)
        self.assertEqual(server.TOKEN_OWNERS.get(tok), digest_a)
        # Redeem normally with matching session
        pcode, _, pbody = self.req(
            "/api/commit",
            body=dict(files=["a"], message="m", token=fp, once=tok),
            headers={"Sec-Fetch-Site": "same-origin", "X-Lab-Owner": session_a},
        )
        self.assertEqual(pcode, 200, pbody)
        # One-time use: replay is refused
        pcode2, _, _ = self.req(
            "/api/commit",
            body=dict(files=["a"], message="m", token=fp, once=tok),
            headers={"Sec-Fetch-Site": "same-origin", "X-Lab-Owner": session_a},
        )
        self.assertEqual(pcode2, 403)

    def test_token_bound_to_session_a_cannot_be_redeemed_by_session_b_or_unauth(self):
        session_a, _ = self.login_session()
        session_b, _ = self.login_session()
        code, _, html = self.req("/commit", headers={
            "User-Agent": "Mozilla/5.0",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Site": "none",
            "Cookie": f"lab_owner={session_a}",
        })
        self.assertEqual(code, 200)
        m = re.search(r'id="cm-form" data-token="([^"]*)" data-once="([^"]+)"', html)
        self.assertTrue(m)
        fp, tok_a = m.group(1), m.group(2)
        # Unauthenticated caller cannot redeem
        code_unauth, _, _ = self.req(
            "/api/commit",
            body=dict(files=["a"], message="m", token=fp, once=tok_a),
            headers={"Sec-Fetch-Site": "same-origin"},
        )
        self.assertEqual(code_unauth, 403)
        # Session B cannot redeem Session A's token
        code_b, _, body_b = self.req(
            "/api/commit",
            body=dict(files=["a"], message="m", token=fp, once=tok_a),
            headers={"Sec-Fetch-Site": "same-origin", "X-Lab-Owner": session_b},
        )
        self.assertEqual(code_b, 403, body_b)
        self.assertIn("Load the page again", body_b)
        # Session B's failed attempt did not consume Session A's token: Session A can still redeem it
        code_a, _, body_a = self.req(
            "/api/commit",
            body=dict(files=["a"], message="m", token=fp, once=tok_a),
            headers={"Sec-Fetch-Site": "same-origin", "X-Lab-Owner": session_a},
        )
        self.assertEqual(code_a, 200, body_a)

    def test_cookie_alone_cannot_authorize_post(self):
        session_a, _ = self.login_session()
        code, _, html = self.req("/commit", headers={
            "User-Agent": "Mozilla/5.0",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Site": "none",
            "Cookie": f"lab_owner={session_a}",
        })
        m = re.search(r'id="cm-form" data-token="([^"]*)" data-once="([^"]+)"', html)
        self.assertTrue(m)
        pcode, _, _ = self.req(
            "/api/commit",
            body=dict(files=["a"], message="m", token=m.group(1), once=m.group(2)),
            headers={"Sec-Fetch-Site": "same-origin", "Cookie": f"lab_owner={session_a}"},
        )
        self.assertEqual(pcode, 403)

    def test_logout_clears_cookie_and_revokes_bound_tokens(self):
        session_a, _ = self.login_session()
        code, _, html = self.req("/commit", headers={
            "User-Agent": "Mozilla/5.0",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Site": "none",
            "Cookie": f"lab_owner={session_a}",
        })
        m = re.search(r'id="cm-form" data-token="([^"]*)" data-once="([^"]+)"', html)
        self.assertTrue(m)
        tok_a = m.group(2)
        self.assertIn(tok_a, server.APPROVE_TOKENS)
        lcode, lhdrs, lbody = self.req(
            "/api/logout",
            body={},
            headers={"Sec-Fetch-Site": "same-origin", "X-Lab-Owner": session_a},
        )
        self.assertEqual(lcode, 200, lbody)
        self.assertIn("lab_owner=;", lhdrs.get("Set-Cookie") or "")
        self.assertIn("Max-Age=0", lhdrs.get("Set-Cookie") or "")
        self.assertNotIn(tok_a, server.APPROVE_TOKENS)
        self.assertNotIn(tok_a, server.TOKEN_OWNERS)

    def test_owner_cookie_endpoint_requires_valid_session(self):
        session_a, _ = self.login_session()
        # Unauthenticated / wrong secret / cross-site all refused
        for hdrs in (
            {"Sec-Fetch-Site": "same-origin"},
            {"Sec-Fetch-Site": "same-origin", "X-Lab-Owner": "wrong"},
            {"Sec-Fetch-Site": "cross-site", "X-Lab-Owner": session_a},
        ):
            code, rhdrs, _ = self.req("/api/owner/cookie", body={}, headers=hdrs)
            self.assertEqual(code, 403)
            self.assertIsNone(rhdrs.get("Set-Cookie"))
        # Valid session sets the HttpOnly SameSite=Strict cookie
        code, rhdrs, body = self.req(
            "/api/owner/cookie",
            body={},
            headers={"Sec-Fetch-Site": "same-origin", "X-Lab-Owner": session_a},
        )
        self.assertEqual(code, 200, body)
        self.assertIn(f"lab_owner={session_a}", rhdrs.get("Set-Cookie") or "")
        self.assertIn("HttpOnly", rhdrs.get("Set-Cookie") or "")
        self.assertIn("SameSite=Strict", rhdrs.get("Set-Cookie") or "")

    def test_session_isolation_in_reuse_and_eviction(self):
        s_a, _ = self.login_session()
        s_b, _ = self.login_session()
        d_a = hashlib.sha256(s_a.encode()).hexdigest()
        d_b = hashlib.sha256(s_b.encode()).hexdigest()
        tok_a = server.token_add("chat:1", reuse=True, owner=d_a)
        tok_b = server.token_add("chat:1", reuse=True, owner=d_b)
        self.assertNotEqual(tok_a, tok_b)
        self.assertEqual(server.token_add("chat:1", reuse=True, owner=d_a), tok_a)
        self.assertEqual(server.token_add("chat:1", reuse=True, owner=d_b), tok_b)
        # Flooding by session A does not evict session B's token
        for _ in range(server.TOKENS_PER_KEY + 5):
            server.token_add("chat:1", owner=d_a)
        self.assertIsNone(server.token_take(tok_b, owner=d_a))
        self.assertEqual(server.token_take(tok_b, owner=d_b)[0], "chat:1")


if __name__ == "__main__":
    unittest.main()
