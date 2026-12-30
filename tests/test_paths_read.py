"""Tests that a page reads a file named in a state file, a log or cast.json only inside the pages folder: a path an
agent wrote with a way out (.. segments, a link) puts nothing of a file outside into a page, and the page is still shown.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import os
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
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-read-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import project  # noqa: E402
import server  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

C = server.checklib
SECRET = "# Secret title\n\nThe secret words stay here. They name experiments/paths-x and library/paths-note.\n\n## The answer\n\nsecret\n\n## Reading\n\nsecret\n"


class PathsRead(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude
        self.out = tempfile.mkdtemp(prefix="outside-", dir=os.path.dirname(project.ROOT))   # beside the project
        self.addCleanup(shutil.rmtree, self.out, True)
        self.secret = os.path.join(self.out, "secret.md")
        with open(self.secret, "w", encoding="utf-8") as f:
            f.write(SECRET)
        self.up = os.path.relpath(self.secret, project.PAGES)   # ../../outside-.../secret.md, as a page under pages/

    def link(self, rel, to):
        full = os.path.join(project.PAGES, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        os.symlink(to, full); self.addCleanup(os.remove, full)
        return full

    def test_a_report_outside_gives_no_sentence(self):
        leak = self.link("paths-leak.md", self.secret)
        for path in (os.path.join(project.PAGES, self.up), leak):
            self.assertEqual(server.first_sentence_md(path), "")
            self.assertNotIn("Secret title", server.title_of(path))
        honest = os.path.join(project.PAGES, "paths-honest.md")
        with open(honest, "w", encoding="utf-8") as f:
            f.write("# A report\n\nIt holds. More.\n")
        self.addCleanup(os.remove, honest)
        self.assertEqual(server.first_sentence_md(honest), "It holds.")

    def test_a_duelist_report_outside_is_not_listed(self):
        with mock.patch.object(server.castlib, "registry", return_value={"skeptic": {}}), \
                mock.patch.object(server.castlib, "log_read", return_value=[dict(link="/" + self.up, result="")]):
            self.assertEqual(server.duelist_reports(["paths-x"]), [])

    def test_a_short_page_linked_outside_is_read_as_empty(self):
        self.link("paths-short.md", self.secret)
        self.assertEqual(len(server.short_warnings("paths-short.md")), 1)   # neither shape: nothing of the file

    def test_a_findings_page_outside_links_no_note(self):
        with mock.patch.object(server.lines, "load", return_value=dict(lines=[dict(id="q1", findings=self.up)])), mock.patch.object(server, "exp_index", return_value={}):
            self.assertEqual(server.lib_questions([dict(key="paths-note", text="")]), {"paths-note": []})

    def test_a_scored_name_outside_starts_no_check(self):
        os.rename(self.secret, os.path.join(self.out, "index.md"))
        name = os.path.relpath(self.out, os.path.join(project.PAGES, "experiments"))
        started, seen = [], os.path.join(project.STATE, "paths-seen.json")   # the Lab writes its record only inside the project
        self.addCleanup(lambda: os.path.exists(seen) and os.remove(seen))
        with mock.patch.object(server.experiment, "load", return_value={name: dict(scored=5)}), mock.patch.object(server, "work_file", return_value=[]), \
                mock.patch.object(server, "seen_load", return_value=dict(scored={}, hands=[])), mock.patch.object(server, "CHECK_SEEN", seen), \
                mock.patch.object(server, "text_start", side_effect=lambda *a, **k: started.append(a)):
            server.moments_tick()
        self.assertEqual(started, [])

    def test_a_look_page_measures_only_its_own_pictures(self):
        with open(os.path.join(self.out, "a.png"), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + (4321).to_bytes(4, "big") + (1234).to_bytes(4, "big"))
        c = C.new("look", who="viewer", look="figure", page=None, target=None, because="a test", specs=[], script=None, state="closed",
                  pictures=[dict(name="a.png", path=os.path.join(self.out, "a.png"), what="")], findings=[dict(k=1, kind="right", picture="a.png", region=[1, 1, 9, 9], what="w")])
        self.addCleanup(lambda: (os.remove(C.path(c["id"])), shutil.rmtree(os.path.join(C.DIR, c["id"]), True)))
        page = server.look_page(c["id"])
        self.assertNotIn("4321", page)
        self.assertIn("The picture a.png is not kept.", page)

    def test_a_placed_rewording_is_written_where_it_was_checked(self):
        self.link("paths-dir", self.out)   # a folder put in as a link after the check
        p = dict(page="paths-dir/secret.md", old="secret", new="open", ok=True, inside=True)
        with mock.patch.object(server, "adv_state", return_value={}), mock.patch.object(server, "adv_thread", return_value=dict(chat=[dict(role="writer", text="t")])), \
                mock.patch.object(server, "rewrites", return_value=[p]), mock.patch.object(server, "adv_change", lambda *a: None), mock.patch.object(server, "rw_record", lambda *a: None), \
                mock.patch.object(server, "rw_refusal", return_value=(None, SECRET, "secret", SECRET.index("secret"))):
            got = server.rw_act("t1", 0, 0, "place")
        self.assertIn("error", got)
        self.assertEqual(open(self.secret, encoding="utf-8").read(), SECRET)

    def test_the_tools_read_no_file_outside(self):
        import edit
        import experiment
        script = os.path.join(self.out, "run.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write("import secretmodule\n")
        self.assertEqual(experiment.script_modules(os.path.relpath(script, project.ROOT)), [])
        self.assertIsNone(experiment.page_text(self.up))
        for page in ("experiments/../index.md", "experiments/./index.md"):   # a page of the Lab, but not by the folder name of an experiment
            self.assertTrue(os.path.isfile(os.path.join(project.PAGES, page)), page)
            self.assertIsNone(experiment.page_text(page), page)
        self.assertIsNotNone(experiment.page_text("experiments/index.md"))
        with self.assertRaises(SystemExit):
            edit.file_text(dict(target=os.path.relpath(self.secret, project.ROOT)))


    def test_a_page_or_state_file_linked_out_reads_as_missing(self):
        chat = server.chat
        day = chat.today()
        os.makedirs(chat.BRIEF_DIR, exist_ok=True)
        brief = os.path.join(chat.BRIEF_DIR, day + ".md")
        os.symlink(self.secret, brief); self.addCleanup(os.remove, brief)
        page, code = server.briefing_page(day)
        self.assertEqual(code, 200)
        self.assertNotIn("secret words", page)
        if os.path.exists(chat.PAGE):
            os.replace(chat.PAGE, chat.PAGE + ".kept"); self.addCleanup(os.replace, chat.PAGE + ".kept", chat.PAGE)
        os.symlink(self.secret, chat.PAGE); self.addCleanup(os.remove, chat.PAGE)
        self.assertNotIn("secret words", str(server.open_items_page()))
        self.assertEqual(chat.read_page(), "")
        writing = os.path.join(project.PAGES, "guide", "writing.md")   # the Writer's chat reads it into his frame
        if os.path.exists(writing):
            os.replace(writing, writing + ".kept"); self.addCleanup(os.replace, writing + ".kept", writing)
        os.symlink(self.secret, writing); self.addCleanup(os.remove, writing)
        self.assertEqual(server.read_text(writing), "")

    def test_a_page_that_is_a_pipe_is_not_waited_on(self):
        import contextlib, io, threading   # noqa: E401
        d = os.path.join(project.PAGES, "paths-pipe"); os.makedirs(d); self.addCleanup(shutil.rmtree, d, True)
        os.mkfifo(os.path.join(d, "hang.md"))
        got, out = {}, io.StringIO()

        def reads():   # in a thread of its own: a reader that waited on the pipe would never come back
            got["text"] = server.read_text(os.path.join(d, "hang.md"))
            try:
                server.render_md("paths-pipe/hang.md")
            except OSError as e:
                got["page"] = e
            got["search"] = server.search("hang")
            with contextlib.redirect_stdout(out):
                got["check"] = server.check()
        t = threading.Thread(target=reads, daemon=True); t.start(); t.join(60)
        self.assertFalse(t.is_alive(), "a reader waits on the pipe")
        self.assertEqual(got["text"], "")
        self.assertIn("page", got)
        self.assertIn("FAIL paths-pipe/hang.md: OSError('not a regular file')", out.getvalue())
        self.assertTrue(got["check"])

    def test_a_link_that_stays_inside_the_project_still_reads(self):
        there = tempfile.mkdtemp(prefix="paths-there-", dir=project.ROOT); self.addCleanup(shutil.rmtree, there, True)
        with open(os.path.join(there, "note.md"), "w", encoding="utf-8") as f:
            f.write("# Linked\n\nIt reads. More.\n")
        self.link("paths-linked", there)   # a page folder linked to another place in the project
        full = os.path.join(project.PAGES, "paths-linked", "note.md")
        self.assertIn("It reads.", server.read_text(full))
        self.assertTrue(server.read_text(os.path.join(server.APP, "template", "pages", "index.md")))   # the app's own files

    def test_a_lab_at_the_top_of_its_project_reads_its_pages(self):
        top = tempfile.mkdtemp(prefix="paths-top-", dir=self.out)
        subprocess.run(["git", "init", "-q", top], check=True)
        os.makedirs(os.path.join(top, "pages"))
        with open(os.path.join(top, "pages", "a.md"), "w", encoding="utf-8") as f:
            f.write("honest words\n")
        os.symlink(self.secret, os.path.join(top, "pages", "b.md"))
        code = "import os, server; print(server.read_text(os.path.join(server.PAGES, 'a.md')).strip() + '|' + server.read_text(os.path.join(server.PAGES, 'b.md')))"
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=APP,
                           env=dict(os.environ, LAB_DIR=top, PYTHONPATH=os.pathsep.join([os.path.join(APP, "tools"), os.path.join(APP, "app")])))
        self.assertEqual(r.stdout.strip().splitlines()[-1:], ["honest words|"], r.stderr[-2000:])


class PagesOverHttp(unittest.TestCase):
    """A bad file among the pages (a pipe, no UTF-8 text, a link put in after the check) costs only its own page."""
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude
        self.out = tempfile.mkdtemp(prefix="outside-", dir=os.path.dirname(project.ROOT)); self.addCleanup(shutil.rmtree, self.out, True)
        self.secret = os.path.join(self.out, "secret.md")
        with open(self.secret, "w", encoding="utf-8") as f:
            f.write(SECRET)
        self.put("http-real.md", b"# Real\n\nThe real page.\n")

    def put(self, rel, data):
        full = os.path.join(project.PAGES, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
        self.addCleanup(lambda: os.path.lexists(full) and os.remove(full))
        return full

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}", timeout=1) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_a_pipe_in_the_library_holds_no_page(self):
        full = os.path.join(project.PAGES, "library", "http-hold.md")
        os.makedirs(os.path.dirname(full), exist_ok=True); os.mkfifo(full); self.addCleanup(os.remove, full)
        code, body = self.get("/http-real.md")
        self.assertEqual(code, 200); self.assertIn("The real page.", body)
        self.assertEqual(self.get("/library/http-hold.md")[0], 404)

    def test_a_page_with_no_utf8_text_costs_only_itself(self):
        for rel in ("library/http-bin.md", "findings/http-bin.md", "http-bin.md"):
            with self.subTest(rel=rel):
                self.put(rel, b"# \xff\xfe bad\n\x00\x01binary\n")
                code, body = self.get("/http-real.md")
                self.assertEqual(code, 200); self.assertIn("The real page.", body)
                self.assertEqual(self.get("/" + rel)[0], 404)
                self.assertIn("http-bin", server.title_of(os.path.join(project.PAGES, rel)))   # the navigation names it by its file
                with mock.patch.object(server, "render_md", side_effect=RuntimeError("boom")):   # the error page still renders
                    code, body = self.get("/http-real.md")
                self.assertEqual(code, 500); self.assertIn("boom", body)
                os.remove(os.path.join(project.PAGES, rel))

    def test_a_link_put_in_after_the_check_is_not_read(self):
        full = self.put("http-swap.md", b"# Honest\n\nhonest words\n")
        real = server.in_pages

        def swap(rel):   # the page passes the check, then becomes a link out before it is read
            got = real(rel)
            if rel == "http-swap.md":
                os.remove(full); os.symlink(self.secret, full)
            return got
        with mock.patch.object(server, "in_pages", swap):
            code, body = self.get("/http-swap.md")
        self.assertEqual(code, 404); self.assertNotIn("secret", body)


if __name__ == "__main__":
    unittest.main()
