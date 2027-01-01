"""A cross-site navigation, an image and a fetch cannot change the Lab."""
import io
import unittest
from unittest import mock

from test_owner import server
import owner


class QuietGet(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.dict(owner.CODES, clear=True), mock.patch.object(owner, "SESSION_FILE", None),
                  mock.patch.object(owner, "SESSIONS", ["secret"]), mock.patch.object(server, "APPROVE_TOKENS", {}),
                  mock.patch.object(server, "peer_pid", return_value=None)):
            p.start()
            self.addCleanup(p.stop)

    def visit(self, path, site="same-origin", dest="document", post=False, session=""):
        h = object.__new__(server.H)
        h.path = path
        h.server = mock.Mock(server_address=("127.0.0.1", 8000))
        h.headers = {"Host": "127.0.0.1:8000", "Content-Length": "2", "User-Agent": "Mozilla/5.0",
                     "Sec-Fetch-Site": site, "Sec-Fetch-Dest": dest, "X-Lab-Owner": session}
        h.rfile, h.wfile = io.BytesIO(b"{}"), io.BytesIO()
        headers = {}
        h.send_response = lambda code: headers.update(status=code)
        h.send_header = headers.__setitem__
        h.end_headers = lambda: None
        h.do_POST() if post else h.do_GET()
        return headers

    def test_only_the_owner_can_refresh(self):
        with mock.patch.object(server, "poll_once") as poll, mock.patch.object(server, "cast_now", return_value={}):
            self.assertEqual(self.visit("/api/status?refresh=1")["status"], 200)
            self.assertEqual(self.visit("/api/refresh", post=True)["status"], 403)
            self.assertEqual(self.visit("/api/refresh", site="cross-site", post=True, session="secret")["status"], 403)
            poll.assert_not_called()
            self.assertEqual(self.visit("/api/refresh", post=True, session="secret")["status"], 200)
            poll.assert_called_once_with()

    def test_only_direct_or_own_page_loads_act(self):
        def briefing(day):
            self.assertEqual(server.REQ.reading, not server.REQ.browser)
            server.approve_token("a request")
            return "text", 200

        with mock.patch.object(server, "briefing_page", side_effect=briefing), mock.patch.object(server.chat, "load", return_value={}), \
                mock.patch.object(server.chat, "items", return_value=[]), mock.patch.object(server.chat, "change") as save, \
                mock.patch.object(server, "shell", return_value="text"):
            for site, dest in [("cross-site", "document"), ("same-site", "document"), (None, "document"),
                               ("same-origin", "image"), ("none", "empty"), ("none", "document"), ("same-origin", "document")]:
                with self.subTest(site=site, dest=dest):
                    own = site in ("none", "same-origin") and dest == "document"
                    code = owner.login_url(8000).split(":8000")[1]
                    self.assertEqual(self.visit(code, site, dest)["status"], 302 if own else 403)
                    self.assertEqual(code[7:] in owner.CODES, not own)
                    server.APPROVE_TOKENS.clear()
                    self.assertEqual("Set-Cookie" in self.visit("/briefing", site, dest), own)
                    self.assertFalse(server.APPROVE_TOKENS)   # unauthenticated page load gets no approval token
                    self.assertEqual("Set-Cookie" in self.visit("/briefing", site, dest, session="secret"), own)
                    self.assertEqual(bool(server.APPROVE_TOKENS), own)
                    save.reset_mock()
                    self.assertEqual(self.visit("/open-items/old", site, dest)["status"], 200)
                    self.assertEqual(save.called, own)
