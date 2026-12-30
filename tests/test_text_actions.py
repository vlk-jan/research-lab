"""The text the owner saw is the only text Apply or Undo may write."""
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

from test_paths_inside import server, project
import edit
import owner


class TextActions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=project.STATE)
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch.object(server.checklib, "DIR", tmp.name), mock.patch.object(server.REQ, "browser", True, create=True),
                      mock.patch.object(server, "APPROVE_TOKENS", {}), mock.patch.object(owner, "SESSIONS", ["browser"]),
                      mock.patch.object(server, "watch_seen"), mock.patch.object(server, "shell", side_effect=lambda title, path, body, **kw: body)):
            patch.start()
            self.addCleanup(patch.stop)
        self.path = Path(project.ROOT, "AGENTS.md")
        saved = self.path.read_bytes() if self.path.exists() else None
        self.addCleanup(lambda: self.path.unlink(missing_ok=True) if saved is None else self.path.write_bytes(saved))
        self.path.write_text("Old rule.\n")
        with mock.patch("builtins.print"):
            edit.propose(mock.Mock(target="agents", old="Old rule.", new="New rule.", why="Shorter"))
        self.cid = server.checklib.all_checks("text")[0]["id"]

    def token(self, act="apply"):
        page = server.text_page(self.cid)
        return re.search(f'data-act="{act}"[^>]*data-token="([^"]+)"', page)[1]

    def click(self, token, act="apply", session="browser", site="same-origin"):
        h = object.__new__(server.H)
        h.path = f"/api/check/text/{self.cid}/{act}"
        h.server = mock.Mock(server_address=("127.0.0.1", 8000))
        data = json.dumps(dict(token=token, k=1 if act == "undo" else None)).encode()
        h.headers = {"Host": "127.0.0.1:8000", "Content-Length": str(len(data)), "X-Lab-Owner": session, "Sec-Fetch-Site": site}
        h.rfile = io.BytesIO(data)
        h.send = lambda s, mime, code=200: (code, json.loads(s))
        return h.do_POST()

    def test_owner_only_once_then_undo(self):
        self.assertEqual(self.path.read_text(), "Old rule.\n")
        self.assertIn("/text/" + self.cid, [i["link"] for i in server.needs_view()])
        self.assertIsNone(server.check_file(server.checklib.load(self.cid)))
        token = self.token()
        for result in (self.click(token, session="wrong"), self.click(token, site="cross-site"), self.click("")):
            self.assertEqual(result[0], 403)
        self.assertEqual(self.click(token), (200, {"ok": True}))
        self.assertNotIn("/text/" + self.cid, [i["link"] for i in server.needs_view()])
        self.assertEqual(self.path.read_text(), "New rule.\n")
        self.assertEqual(self.click(token)[0], 403)
        self.assertEqual(self.click(self.token("undo"), "undo"), (200, {"ok": True}))
        self.assertEqual(self.path.read_text(), "Old rule.\n")

    def test_edits_to_proposal_file_or_undo_invalidate_click(self):
        token = self.token()
        server.checklib.change(self.cid, lambda c: c["proposed"][0].update(after="Different."))
        self.assertEqual(self.click(token)[0], 403)
        token = self.token()
        self.path.write_text("More.\nOld rule.\n")
        self.assertEqual(self.click(token)[0], 403)
        self.assertEqual(self.click(self.token())[1], {"ok": True})
        token = self.token("undo")
        server.checklib.change(self.cid, lambda c: c["applied"][0].update(before_ctx="Other."))
        self.assertEqual(self.click(token, "undo")[0], 403)
        self.assertEqual(self.path.read_text(), "More.\nDifferent.\n")

    def test_invalid_undo_history_cannot_leave_a_half_applied_edit(self):
        token = self.token()
        server.checklib.change(self.cid, lambda c: c.update(applied="bad history"))
        self.assertEqual(self.click(token)[0], 403)
        self.assertEqual(self.path.read_text(), "Old rule.\n")
        self.assertNotIn('data-act="apply"', server.text_page(self.cid))

    def test_claude_heading_only_and_guarded_direct_edit(self):
        from test_guard_program import run_guard
        command = "python3 lab/tools/edit.py propose claude --old 'old rule' --new 'new rule' --why 'clearer'"
        self.assertEqual(run_guard("Bash", {"command": command})[0], 0)
        self.assertEqual(run_guard("Bash", {"command": "echo x >> AGENTS.md"})[0], 2)
        path = Path(project.ROOT, "CLAUDE.md")
        saved = path.read_text()
        self.addCleanup(path.write_text, saved)
        with mock.patch("builtins.print"):
            edit.propose(mock.Mock(target="claude", old=saved.splitlines()[0], new="# Different heading", why="Clearer"))
        self.cid = next(c["id"] for c in server.checklib.all_checks("text") if c["target"] == "CLAUDE.md")
        self.assertEqual(self.click(self.token())[1], {"ok": True})
        self.assertEqual(path.read_text(), "# Different heading" + saved[saved.index("\n"):])
        self.assertEqual(self.click(self.token("undo"), "undo")[1], {"ok": True})
        self.assertEqual(path.read_text(), saved)

    def test_regular_text_review_needs_its_own_fresh_token(self):
        path = Path(project.ROOT, "test-review.txt")
        self.addCleanup(path.unlink, missing_ok=True)
        path.write_text(self.path.read_text())
        token = self.token()
        server.checklib.change(self.cid, lambda c: c.update(standing=False, target=path.name))
        self.assertEqual(self.click(token)[0], 403)
        token = self.token()
        key, stamp = server.APPROVE_TOKENS[token]
        server.APPROVE_TOKENS[token] = (key, stamp - 86401)
        self.assertEqual(self.click(token)[0], 403)
        self.assertEqual(self.click(self.token())[1], {"ok": True})
        self.assertEqual(path.read_text(), "New rule.\n")

    def test_closed_targets_and_managed_block(self):
        token = self.token()
        for name in ("../outside", "/etc/hosts", ".git/config", ".venv/file", "lab/lab.json", "lab/cast.json",
                     "lab/pages/guide/lessons/editor.md", "lab/pages/guide/briefs/hand.md", "other.md"):
            server.checklib.change(self.cid, lambda c: c.update(target=name))
            self.assertNotIn('data-act="apply"', server.text_page(self.cid))
        server.checklib.change(self.cid, lambda c: c.update(target="CLAUDE.md"))
        saved = Path(project.ROOT, "CLAUDE.md").read_text()
        server.checklib.change(self.cid, lambda c: c["proposed"][0].update(before="research-lab:start"))
        self.assertNotIn('data-act="apply"', server.text_page(self.cid))
        self.assertEqual(self.click(token)[0], 403)
        self.assertEqual(Path(project.ROOT, "CLAUDE.md").read_text(), saved)

    def test_linked_target_refused(self):
        token = self.token()
        other = Path(server.checklib.DIR, "other")
        self.path.rename(other)
        self.path.symlink_to(other)
        self.addCleanup(self.path.unlink)
        self.assertEqual(self.click(token)[0], 403)
        self.assertNotIn('data-act="apply"', server.text_page(self.cid))
        self.assertEqual(other.read_text(), "Old rule.\n")
