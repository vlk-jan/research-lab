"""Tests of app/stop_check.py, the Stop, SubagentStop and PostToolUse hook of a run.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The hook is run as a subprocess, with the command that server.arch_guard writes into the settings of a run. A small
server on this computer stands in for the running Lab's page check on Stop; PostToolUse runs in-process without a server.
"""
import atexit
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="lab-test-stop-"))
atexit.register(shutil.rmtree, TMP, True)
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402

NOTE = dict(verdict="Let it finish.", effect="The result stands.", todo="Nothing.", level="fine")


def hooks(profile, role="reader", **kw):
    """The hooks of a run under this profile, and its notes file."""
    before, server.castlib.USER_SETTINGS = server.castlib.USER_SETTINGS, os.path.join(TMP, "missing.json")
    try:
        cmd, notes = server.arch_guard(str(uuid.uuid4()), profile, role, **kw)
    finally:
        server.castlib.USER_SETTINGS = before
    with open(cmd[cmd.index("--settings") + 1], encoding="utf-8") as f:
        return json.load(f)["hooks"], notes


class Stop(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude
        self.rid = uuid.uuid4().hex[:12]
        h, self.notes = hooks("open")
        self.addCleanup(server.drop_notes, self.notes)
        self.command = h["Stop"][0]["hooks"][0]["command"]
        self.assertEqual(h["SubagentStop"], h["Stop"])
        self.post_command = h["PostToolUse"][0]["hooks"][0]["command"]
        self.assertEqual(h["PostToolUse"][0]["matcher"], "Write|Edit")
        self.assertEqual(h["PostToolUse"][0]["hooks"][0]["timeout"], 5)

    def run_hook(self, agent, event="Stop", env=(), command=None, stdin=None, **more):
        d = {**dict(hook_event_name=event, stop_hook_active=False), **(dict(agent_type=agent) if agent else {}), **more}
        r = subprocess.run(command or self.command, shell=True, input=json.dumps(d) if stdin is None else stdin, capture_output=True, text=True,
                           timeout=60, env={**os.environ, "LAB_CALLER": f"{self.rid}.secret", **dict(env)})
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return None
        out = json.loads(r.stdout)
        self.assertEqual(out["decision"], "block")
        return out["reason"]

    def run_post(self, file_path=None, tool="Write", command=None, stdin=None, **more):
        inp = dict(file_path=file_path) if file_path is not None else {}
        d = {**dict(hook_event_name="PostToolUse", tool_name=tool, tool_input=inp), **more}
        r = subprocess.run(command or self.post_command, shell=True, input=json.dumps(d) if stdin is None else stdin, capture_output=True, text=True,
                           timeout=30, env={**os.environ})
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return None
        out = json.loads(r.stdout)
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PostToolUse")
        return hso["additionalContext"]

    def row(self, who, **kw):
        kw = dict(dict(status="done", ended=2.0, ruling="fine", owner_note=NOTE, via=f"rule:{self.rid}"), **kw)
        cast.log_put(cast.record(run=uuid.uuid4().hex[:12], who=who, name="Review", started=1.0, **kw))

    def test_missing_ruling_is_named_once(self):
        reason = self.run_hook("review-maintainability")
        self.assertIn("ruling", reason)
        self.assertIn("whole final report again", reason)
        self.assertIsNone(self.run_hook("review-maintainability", stop_hook_active=True))
        self.assertIsNone(self.run_hook("review-maintainability", background_tasks=[dict(id="b1")]))   # it only waits

    def test_helper_of_a_turn(self):
        self.assertIn("ruling", self.run_hook("review-speed", "SubagentStop", agent_id="a1"))
        self.row("speed", via=f"turn:{self.rid}")
        self.assertIsNone(self.run_hook("review-speed", "SubagentStop", agent_id="a1"))

    def test_complete_run_ends_at_once(self):
        self.row("maintainability")
        self.assertIsNone(self.run_hook("review-maintainability"))

    def test_entry_without_ruling_or_note(self):
        self.row("maintainability", ruling=None, owner_note=None)
        self.assertIn("ruling", self.run_hook("review-maintainability"))
        self.row("maintainability", owner_note=None)
        self.assertIn("same --ruling, --reason and --page", self.run_hook("review-maintainability"))

    def test_failed_entry_and_stewards_entry_need_no_ruling(self):
        self.row("maintainability", status="failed", ruling=None, owner_note=None)
        self.assertIsNone(self.run_hook("review-maintainability"))
        self.row("steward", ruling=None, owner_note=None)
        self.assertIsNone(self.run_hook("review-steward"))

    def test_the_librarians_notes(self):
        self.row("citations")
        folder = os.path.join(project.PAGES, "library")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "bad.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# A note\n")
        self.addCleanup(os.remove, path)
        self.assertIn("library/bad.md", self.run_hook("review-citations"))

    def test_a_hand_that_changed_pages(self):
        asked = []

        class Lab(http.server.BaseHTTPRequestHandler):
            def do_POST(h):
                asked.append(h.path)
                h.rfile.read(int(h.headers["Content-Length"]))
                body = json.dumps(dict(code=1, out="BROKEN LINK in stop-new.md: /nowhere\nBROKEN LINK in stop-old.md: /nowhere\n")).encode()
                h.send_response(200); h.send_header("Content-Length", str(len(body))); h.end_headers(); h.wfile.write(body)

            def log_message(h, *a):
                pass
        lab = http.server.HTTPServer(("127.0.0.1", 0), Lab)
        threading.Thread(target=lab.serve_forever, daemon=True).start()
        self.addCleanup(lab.server_close); self.addCleanup(lab.shutdown)
        env = dict(LAB_PORT=str(lab.server_address[1]))
        old, new = (os.path.join(project.PAGES, n) for n in ("stop-old.md", "stop-new.md"))
        for p in (old, new):
            with open(p, "w", encoding="utf-8") as f:
                f.write("[gone](/nowhere)\n")
            self.addCleanup(os.remove, p)
            os.utime(p, (1, 1))   # written before the run; every other page is older than the run's settings
        self.assertIsNone(self.run_hook("hand", env=env))
        self.assertEqual(asked, [])   # no page changed: the check is not run
        os.utime(new)
        reason = self.run_hook("hand", env=env)
        self.assertIn("stop-new.md", reason)
        self.assertNotIn("stop-old.md", reason)

    def test_a_broken_check_ends_the_run(self):
        self.assertIsNone(self.run_hook("review-maintainability", stdin="no json"))
        self.assertIsNone(self.run_hook("review-maintainability", env=dict(LAB_CALLER="../x.y")))
        os.utime(self.notes.removesuffix(".jsonl") + ".settings.json", (1, 1))
        self.assertIsNone(self.run_hook("hand", env=dict(LAB_PORT="1")))   # no Lab answers
        self.assertIsNone(self.run_hook("review-maintainability", command=self.command.replace("stop_check.py", "gone.py")))

    def test_others_are_not_held(self):
        for agent in (None, "searcher", "Explore"):   # no agent: the Archmage's own turn
            self.assertIsNone(self.run_hook(agent))
        for profile in ("librarian", "arithmancer", "duelist", "reader"):   # a chat with an advisor or the Writer
            h, notes = hooks(profile)
            server.drop_notes(notes)
            self.assertNotIn("Stop", h)
            self.assertNotIn("SubagentStop", h)
            if profile == "librarian":   # writes library pages
                self.assertIn("PostToolUse", h)
            else:
                self.assertNotIn("PostToolUse", h)
        for profile in ("archmage", "steward", "librarian-check", "arithmancer-check", "duelist-check"):
            h, notes = hooks(profile)
            server.drop_notes(notes)
            self.assertIn("Stop", h)
            self.assertIn("PostToolUse", h)

    # ------------------------------------------------------------------ HK-2: PostToolUse page check on Write and Edit
    def test_post_broken_link_named_at_once(self):
        path = os.path.join(project.PAGES, "post-broken.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Page\n\nSee [missing](does-not-exist.md).\n")
        self.addCleanup(os.remove, path)
        ctx = self.run_post(path)
        self.assertIsNotNone(ctx)
        self.assertIn("BROKEN LINK", ctx)
        self.assertIn("does-not-exist.md", ctx)

    def test_post_svg_as_plain_picture_named(self):
        svg = os.path.join(project.PAGES, "x.svg")
        with open(svg, "w", encoding="utf-8") as f:
            f.write("<svg xmlns=\"http://www.w3.org/2000/svg\">\n<rect width=\"10\" height=\"10\"/>\n</svg>\n")
        self.addCleanup(os.remove, svg)
        path = os.path.join(project.PAGES, "post-svg.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Page\n\n![](x.svg)\n")
        self.addCleanup(os.remove, path)
        ctx = self.run_post(path, tool="Edit")
        self.assertIsNotNone(ctx)
        self.assertIn("BROKEN FIGURE", ctx)
        self.assertIn("x.svg", ctx)

    def test_post_clean_page_silent(self):
        svg = os.path.join(project.PAGES, "good.svg")
        with open(svg, "w", encoding="utf-8") as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>')
        self.addCleanup(os.remove, svg)
        path = os.path.join(project.PAGES, "post-clean.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Clean page\n\nSee [Home](index.md).\n\n![Good figure](good.svg)\n")
        self.addCleanup(os.remove, path)
        self.assertIsNone(self.run_post(path))

    def test_post_note_outside_library_folder_named(self):
        sub = os.path.join(project.PAGES, "library", "nested")
        os.makedirs(sub, exist_ok=True)
        path = os.path.join(sub, "doe2025-test.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Nested note\n")
        self.addCleanup(shutil.rmtree, sub, True)
        ctx = self.run_post(path)
        self.assertIsNotNone(ctx)
        self.assertIn("subfolder", ctx)

    def test_post_large_file_silent(self):
        path = os.path.join(project.PAGES, "post-huge.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("[gone](missing.md)\n" + "a" * (1024 * 1024 + 100))
        self.addCleanup(os.remove, path)
        self.assertIsNone(self.run_post(path))

    def test_post_symlink_outside_pages_silent(self):
        outside = os.path.join(TMP, "outside.md")
        with open(outside, "w", encoding="utf-8") as f:
            f.write("[gone](missing.md)\n")
        link = os.path.join(project.PAGES, "post-escape.md")
        os.symlink(outside, link)
        self.addCleanup(os.remove, link)
        self.assertIsNone(self.run_post(link))

    def test_post_non_page_file_silent(self):
        code = os.path.join(project.ROOT, "script.py")
        with open(code, "w", encoding="utf-8") as f:
            f.write("print('hi')\n")
        self.addCleanup(os.remove, code)
        self.assertIsNone(self.run_post(code))
        txt = os.path.join(project.PAGES, "notes.txt")
        with open(txt, "w", encoding="utf-8") as f:
            f.write("[gone](missing.md)\n")
        self.addCleanup(os.remove, txt)
        self.assertIsNone(self.run_post(txt))
        self.assertIsNone(self.run_post(os.path.join(project.PAGES, "no-such-page.md")))

    # ------------------------------------------------------------------ a Hand that works in a checkout of its own
    def in_checkout(self):
        """(the pages folder of a checkout, the commands of its two hooks)"""
        checkout = os.path.realpath(self.enterContext(tempfile.TemporaryDirectory(dir=project.ROOT)))
        pages = os.path.join(checkout, project.LABREL, "pages")
        os.makedirs(pages)
        with mock.patch.object(server, "sandbox_profile", return_value=dict(sandbox=dict(enabled=True, failIfUnavailable=True, filesystem=dict(disabled=False, denyWrite=[])))):
            h, self.notes = hooks("open", "hand", checkout=checkout)
        self.addCleanup(server.drop_notes, self.notes)
        return pages, h["PostToolUse"][0]["hooks"][0]["command"], h["Stop"][0]["hooks"][0]["command"]

    def write(self, text, *path):
        os.makedirs(os.path.dirname(os.path.join(*path)), exist_ok=True)
        with open(os.path.join(*path), "w", encoding="utf-8") as f:
            f.write(text)
        return os.path.join(*path)

    def test_post_sees_a_page_written_in_a_checkout(self):
        pages, post, _ = self.in_checkout()
        svg = "<svg xmlns='http://www.w3.org/2000/svg'/>"
        for folder, name in ((pages, "beside.md"), (project.PAGES, "post-shared.md"), (pages, "fig/here.svg"), (project.PAGES, "post-fig/there.svg")):   # what the checkout lacks may stand uncommitted in the project
            self.addCleanup(os.remove, self.write(svg, folder, name)) if folder == project.PAGES else self.write(svg, folder, name)
        page = self.write("[a](beside.md) [b](/post-shared.md)\n\n![x](fig/here.svg)\n\n![y](post-fig/there.svg)\n", pages, "new.md")
        self.assertIsNone(self.run_post(page, command=post))
        self.write("[gone](no-such-page.md) [out](../../../lab.json)\n", pages, "new.md")
        for path in (page, os.path.relpath(page, project.ROOT)):
            said = self.run_post(path, command=post, cwd=project.ROOT)
            self.assertIn("BROKEN LINK in new.md: no-such-page.md", said)
            self.assertIn("BROKEN LINK in new.md: ../../../lab.json", said)
        self.assertIn("subfolder", self.run_post(self.write("# Note\n", pages, "library", "deep", "doe2025-x.md"), command=post))
        self.assertIn("library/doe2025-x.md: no section", self.run_post(self.write("# Note\n", pages, "library", "doe2025-x.md"), command=post))
        self.assertIsNone(self.run_post(page))   # a run without that checkout

    def test_a_hand_that_changed_pages_in_a_checkout(self):
        pages, _, stop = self.in_checkout()
        for name, t in (("old.md", 1), ("new.md", None)):
            path = self.write("[gone](no-such-page.md)\n", pages, name)
            if t:
                os.utime(path, (t, t))
        reason = self.run_hook("hand", command=stop, env=dict(LAB_PORT="1"))   # the running Lab checks the project's pages only, so it is not asked
        self.assertIn("BROKEN LINK in new.md: no-such-page.md", reason)
        self.assertNotIn("old.md", reason)
        self.write("fine\n", pages, "new.md")
        self.assertIsNone(self.run_hook("hand", command=stop))

    def test_post_broken_check_fails_open(self):
        self.assertIsNone(self.run_post(stdin="no json"))
        self.assertIsNone(self.run_post(tool_input="not-a-dict"))
        self.assertIsNone(self.run_post(os.path.join(project.PAGES, "index.md"), command=self.post_command.replace("stop_check.py", "gone.py")))


if __name__ == "__main__":
    unittest.main()
