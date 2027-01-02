"""Tests that the owner's buttons and the raw files the Lab serves stay inside the project: a path an agent wrote into
a state file or cast.json, or a link put in after the check, makes a click write, show or send nothing outside, and
the click says why in a plain sentence.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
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
    TMP = tempfile.mkdtemp(prefix="lab-test-click-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import notation  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402

C = server.checklib
SECRET = "the secret words stay here.\n"
OUT = "The file of this check lies outside the project or is one that only the owner changes, so nothing was changed."


class PathsClick(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude
        p = mock.patch.object(server, "tell", lambda *a, **k: None); p.start(); self.addCleanup(p.stop)
        self.out = tempfile.mkdtemp(prefix="outside-", dir=os.path.dirname(project.ROOT))   # beside the project
        self.addCleanup(shutil.rmtree, self.out, True)
        self.secret = os.path.join(self.out, "secret.txt")
        with open(self.secret, "w", encoding="utf-8") as f:
            f.write(SECRET)
        self.rel = os.path.relpath(self.secret, project.ROOT)   # ../outside-.../secret.txt

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}") as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def unchanged(self):
        self.assertEqual(open(self.secret, encoding="utf-8").read(), SECRET)
        self.assertEqual(sorted(os.listdir(self.out)), ["secret.txt"])

    def check(self, kind, **kw):
        c = C.new(kind, **kw)
        self.addCleanup(lambda: (os.remove(C.path(c["id"])), shutil.rmtree(os.path.join(C.DIR, c["id"]), True)))
        return c

    def text(self, **kw):
        return self.check("text", **dict(dict(who="editor", target=self.rel, page=None, scope="file", because="a test", apply=False, tex=False, passages=[], findings=[], state="closed",
                          applied=[dict(k=1, kind="mechanical", ref=1, before="PWNED", after="secret", before_ctx="the PWNED words", after_ctx="the secret words", t=1)],
                          proposed=[dict(before="the secret words", after="the PWNED words")], rounds=[], round=1), **kw))

    # ---- the Scribe's buttons
    def test_text_buttons_change_and_show_nothing_outside(self):
        c = self.text()
        self.assertEqual(server.text_actions.save(c["id"], "undo", 1, None), dict(error=OUT))
        self.assertEqual(server.text_actions.save(c["id"], "apply", None, None), dict(error=OUT))
        self.unchanged()
        status, body = self.get(f"/text/{c['id']}")
        self.assertEqual(status, 200)
        self.assertNotIn(b"secret words", body)
        self.assertIn(OUT.encode(), body)
        for t in ("/etc/hosts", f"{project.LABREL}/pages/../../{self.rel}"):   # an absolute path, dot segments
            c = self.text(target=t)
            self.assertEqual(server.text_actions.save(c["id"], "undo", 1, None), dict(error=OUT))
            self.assertEqual(server.text_actions.save(c["id"], "apply", None, None), dict(error=OUT))
        self.unchanged()

    def test_honest_text_buttons_still_work(self):
        f = os.path.join(project.ROOT, "click-report.tex")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(SECRET)
        self.addCleanup(os.remove, f)
        c = self.text(target="click-report.tex")
        self.assertIn(b"the PWNED words", self.get(f"/text/{c['id']}")[1])
        self.assertEqual(server.text_actions.save(c["id"], "undo", 1, None), dict(ok=True))
        self.assertEqual(open(f, encoding="utf-8").read(), "the PWNED words stay here.\n")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(SECRET)
        self.assertEqual(server.text_actions.save(c["id"], "apply", None, None), dict(ok=True))
        self.assertEqual(open(f, encoding="utf-8").read(), "the PWNED words stay here.\n")

    # ---- the notation page's change sets
    def change_set(self, **kw):
        live = notation.read(notation.NOTATION)
        rec = dict(id=notation.new_id(), kind="set", t=time.time(), who="proof", title="click test", why="a test", base_hash=notation.sha(live), base_text=live,
                   proposed_text=(live or "") + "\nCLICK\n", state="waiting", thread=None, replaced=None, decided=None, applied=None, undone=None, notes=[], pages=[], listed=[], counts={})
        rec.update(kw)
        notation.save(rec)
        self.addCleanup(os.remove, notation.path_of(rec["id"]))
        if live is not None:
            self.addCleanup(lambda: notation.cast.write_atomic(notation.NOTATION, live))
        return rec

    def test_agree_writes_nothing_for_a_page_outside(self):
        n = os.path.join(self.out, "n.md")
        with open(n, "w", encoding="utf-8") as f:
            f.write("the notation\n")
        out_rel = os.path.relpath(n, project.PAGES)
        live = notation.read(notation.NOTATION)
        for rel in (out_rel, n, f"guide/../../{os.path.relpath(n, project.LAB)}", f"{out_rel[:-3]}.txt", 5):
            rec = self.change_set(pages=[dict(rel=rel, sha=notation.sha("the notation\n"), new_text="PWNED\n")])
            r = notation.apply(rec["id"])
            self.assertTrue(r.get("error") and r.get("outdated"), r)
            self.assertEqual(open(n, encoding="utf-8").read(), "the notation\n")
            self.assertEqual(notation.read(notation.NOTATION), live)
            got = notation.load(rec["id"])
            self.assertEqual(got["state"], "outdated")
            self.assertIn("outside the pages", got["decided"]["why"])

    def test_undo_writes_nothing_outside(self):
        rel = os.path.relpath(os.path.join(self.out, "n.md"), project.PAGES)   # missing, so its hash is the hash of ""
        rec = self.change_set(state="agreed", applied=dict(t=1, backups={rel: "PWNED\n"}, after={rel: notation.sha("")}))
        self.assertTrue(notation.undo_refusal(rec))
        self.assertTrue(notation.undo(rec["id"]).get("error"))
        self.assertFalse(notation.load(rec["id"]).get("undone"))
        self.unchanged()

    def test_honest_agree_and_undo_still_work(self):
        live = notation.read(notation.NOTATION)
        page = os.path.join(project.PAGES, "click-n.md")
        with open(page, "w", encoding="utf-8") as f:
            f.write("old\n")
        self.addCleanup(os.remove, page)
        rec = self.change_set(pages=[dict(rel="click-n.md", sha=notation.sha("old\n"), new_text="new\n")])
        self.assertEqual(notation.apply(rec["id"]), dict(ok=True))
        self.assertEqual(open(page, encoding="utf-8").read(), "new\n")
        self.assertEqual(notation.undo(rec["id"]), dict(ok=True))
        self.assertEqual(open(page, encoding="utf-8").read(), "old\n")
        self.assertEqual(notation.read(notation.NOTATION), live)

    # ---- the Painter's "Not a problem"
    def verdict(self, lessons):
        guide = os.path.join(project.PAGES, "guide", "figures.md")
        kept = notation.read(guide)
        self.addCleanup(lambda: server.castlib.write_atomic(guide, kept) if kept is not None else os.remove(guide))
        c = self.check("look", who="viewer", look="figure", page=None, target=None, because="a test", specs=[], script=None, pictures=[], state="closed",
                       findings=[dict(k=1, what="the axis has no unit")])
        viewer = dict(server.castlib.registry().get("viewer") or {}, lessons=lessons)
        with mock.patch.object(server.castlib, "registry", return_value={"viewer": viewer}):
            r = server.look_verdict(c["id"], 1, "not a problem", "click-why")
        self.assertIn("click-why", open(guide, encoding="utf-8").read())
        return r

    def test_a_lesson_outside_is_not_written(self):
        for lessons in (os.path.relpath(os.path.join(self.out, "l.md"), project.ROOT), os.path.join(self.out, "l.md"), f"{project.LABREL}/state/l.md", ["x"]):
            r = self.verdict(lessons)
            self.assertTrue(r.get("ok"))
            self.assertIn("cast.json", r.get("note") or "")
            self.unchanged()
        self.assertFalse(os.path.exists(os.path.join(project.STATE, "l.md")))

    def test_what_cannot_be_read_is_not_written_over(self):
        """A file with a second name (a copy of the project made of hard links) reads as empty: a click that adds to it would lose the rest."""
        reg = server.castlib.registry()
        who = next(cid for cid, x in reg.items() if x.get("agent") and x["agent"] == x.get("instruction"))   # his instruction is the text below a header
        lessons, agent, guide = (os.path.join(project.ROOT, p) for p in (reg["viewer"]["lessons"], reg[who]["agent"], f"{project.LABREL}/pages/guide/figures.md"))
        texts = {lessons: "# Lessons\n\n- a pear\n", agent: "---\nname: hand\n---\n\nThe text.\n", guide: "# Figures\n\nThe text.\n", notation.NOTATION: "# Notation\n\nThe text.\n"}
        for i, (f, text) in enumerate(texts.items()):
            kept = notation.read(f)
            self.addCleanup(lambda f=f, kept=kept: server.castlib.write_atomic(f, kept) if kept is not None else os.path.exists(f) and os.remove(f))
            server.castlib.write_atomic(f, text)
            os.link(f, os.path.join(self.out, f"twin{i}"))
        c = self.check("look", who="viewer", look="figure", page=None, target=None, because="a test", specs=[], script=None, pictures=[], state="closed", findings=[dict(k=1, what="the axis has no unit")])
        clicks = (lambda: server.cast_post("viewer", "lesson", dict(add="A plum.")), lambda: server.cast_post(who, "instruction", dict(which=0, text="Other.")),
                  lambda: server.look_verdict(c["id"], 1, "not a problem", "click-why"), lambda: server.notation_adopt(dict(latex="x", meaning="m"), "a test"))
        for click in clicks:
            self.assertIn("cannot be read", click().get("error") or "")
        self.assertIsNone(C.load(c["id"])["findings"][0].get("owner"))
        for f, text in texts.items():
            with open(f, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), text)
        os.remove(os.path.join(self.out, "twin2"))   # the guide alone can be read again: the lesson still is not written over
        r = server.look_verdict(c["id"], 1, "not a problem", "click-why")
        self.assertTrue(r.get("ok")); self.assertIn("cannot be read", r.get("note") or "")
        with open(lessons, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), texts[lessons])
        for n in ("twin0", "twin1", "twin3"):
            os.remove(os.path.join(self.out, n))
        for click in (clicks[0], clicks[1], clicks[3]):
            self.assertIsNone((click() or {}).get("error"))
        for f, text in texts.items():
            with open(f, encoding="utf-8") as fh:
                self.assertIn(text.split("\n")[1] if f == agent else text.rstrip("\n"), fh.read())

    def test_an_honest_lesson_is_written(self):
        rel = f"{project.LABREL}/pages/guide/lessons/click-viewer.md"
        full = os.path.join(project.ROOT, rel)
        self.addCleanup(lambda: os.path.exists(full) and os.remove(full))
        self.assertEqual(self.verdict(rel), dict(ok=True))
        self.assertIn("click-why", open(full, encoding="utf-8").read())

    # ---- a raw file and a paper's PDF: a link put in after the check is not followed
    def swap(self, target, to):
        """server.inside, which turns target into a link to `to` just after a path in it has been checked."""
        real = server.inside

        def patched(path, base):
            ok = real(path, base)
            if (path == target or path.startswith(target + os.sep)) and not os.path.islink(target):
                (shutil.rmtree if os.path.isdir(target) else os.remove)(target)
                os.symlink(to, target)
            return ok
        return mock.patch.object(server, "inside", patched)

    def paper(self):
        papers = os.path.join(project.ROOT, "papers")
        if not os.path.isdir(papers):
            self.addCleanup(shutil.rmtree, papers, True)
        d = os.path.join(papers, "clickp")
        os.makedirs(d); self.addCleanup(shutil.rmtree, d, True)
        for n in ("main.tex", "main.pdf"):
            with open(os.path.join(d, n), "w") as f:
                f.write("%PDF honest" if n == "main.pdf" else "x")
        return os.path.join(d, "main.pdf")

    def test_raw_files_and_pdfs_send_nothing_outside(self):
        with open(os.path.join(self.out, "a.pdf"), "w") as f:
            f.write("%PDF secret words")
        pdf = self.paper()
        page = os.path.join(project.PAGES, "click-raw.txt")
        with open(page, "w") as f:
            f.write("honest")
        self.addCleanup(lambda: os.path.lexists(page) and os.remove(page))
        sub = os.path.join(project.PAGES, "click-dir")   # a link higher up than the file
        os.makedirs(sub)
        with open(os.path.join(sub, "secret.txt"), "w") as f:
            f.write("honest")
        self.addCleanup(lambda: os.remove(sub) if os.path.islink(sub) else shutil.rmtree(sub, True))
        for url, target, to in (("/paper/clickp/main.pdf", pdf, os.path.join(self.out, "a.pdf")), ("/click-raw.txt", page, self.secret), ("/click-dir/secret.txt", sub, self.out)):
            with self.subTest(url=url), self.swap(target, to):
                status, body = self.get(url)
                self.assertEqual(status, 404)
                self.assertNotIn(b"secret words", body)
        for url in ("/paper/clickp/main.pdf", "/click-raw.txt"):   # a link that is there before the check
            self.assertEqual(self.get(url)[0], 404)

    def test_a_page_that_is_a_pipe_is_no_page(self):
        d = os.path.join(project.PAGES, "click-pipe"); os.makedirs(d); self.addCleanup(shutil.rmtree, d, True)
        os.mkfifo(os.path.join(d, "hang.md")); os.mkfifo(os.path.join(d, "index.md"))
        for url in ("/click-pipe/hang.md", "/click-pipe/", "/search?q=hang"):
            with self.subTest(url=url):
                try:   # a server that waited on the pipe would not answer
                    status = urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{url}", timeout=30).status
                except urllib.error.HTTPError as e:
                    status = e.code
                self.assertEqual(status, 200 if "search" in url else 404)

    def test_honest_raw_file_and_pdf_are_served(self):
        self.paper()
        self.assertEqual(self.get("/paper/clickp/main.pdf"), (200, b"%PDF honest"))
        page = os.path.join(project.PAGES, "click-honest.txt")
        with open(page, "w") as f:
            f.write("honest")
        self.addCleanup(os.remove, page)
        self.assertEqual(self.get("/click-honest.txt"), (200, b"honest"))

    def test_a_portrait_a_check_picture_and_a_launch_diff_send_nothing_outside(self):
        cast = server.CAST_OWN
        if not os.path.isdir(cast):
            os.makedirs(cast); self.addCleanup(shutil.rmtree, cast, True)
        png = os.path.join(C.DIR, "clickpng"); os.makedirs(png); self.addCleanup(shutil.rmtree, png, True)
        exp = server.experiment.state_dir("clickexp"); os.makedirs(exp); self.addCleanup(shutil.rmtree, exp, True)
        cases = (("/assets/cast/clickface-128.webp", os.path.join(cast, "clickface-128.webp")), ("/checks/clickpng/a.png", os.path.join(png, "a.png")),
                 ("/launch/clickexp/diff?file=launch-1.diff", os.path.join(exp, "launch-1.diff")))
        for url, f in cases:
            with open(f, "w") as fh:
                fh.write("honest")
            self.addCleanup(lambda f=f: os.path.lexists(f) and os.remove(f))
        server._PORTRAITS["t"] = 0; server.portraits()   # the portrait is listed while it is an honest file
        for url, f in cases:
            with self.subTest(url=url):
                self.assertEqual(self.get(url), (200, b"honest"))
                with self.swap(f, self.secret):   # a link put in just after the check
                    status, body = self.get(url)
                self.assertEqual(status, 404)
                self.assertNotIn(b"secret words", body)
                os.remove(f); os.symlink(self.secret, f)   # the portrait swapped after the listing, or a link in place
                status, body = self.get(url)
                self.assertEqual(status, 404)
                self.assertNotIn(b"secret words", body)
        server._PORTRAITS["t"] = 0
        head = b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + b"\0\0\0\x07\0\0\0\x05"   # a look page sizes the pictures a check file names
        for d in (png, self.out):
            with open(os.path.join(d, "b.png"), "wb") as fh:
                fh.write(head)
        self.assertEqual(server.png_size(os.path.join(png, "b.png")), (7, 5))
        self.assertIsNone(server.png_size(os.path.join(png, os.path.relpath(os.path.join(self.out, "b.png"), png))))
        os.mkfifo(os.path.join(png, "c.png"))
        self.assertIsNone(server.png_size(os.path.join(png, "c.png")))   # a pipe is not waited on

    def test_a_folder_of_portraits_check_pictures_or_launch_diffs_linked_out_sends_nothing(self):
        for name in ("clickface-128.webp", "a.png", "launch-1.diff"):   # outside, under the names the three routes ask for
            os.makedirs(os.path.join(self.out, "clickpng"), exist_ok=True)
            for d in (self.out, os.path.join(self.out, "clickpng")):
                with open(os.path.join(d, name), "w") as f:
                    f.write(SECRET)

        def linked(folder, to):   # the folder itself becomes a link; what was there comes back afterwards
            os.makedirs(os.path.dirname(folder), exist_ok=True)
            if os.path.lexists(folder):
                os.rename(folder, folder + ".kept"); self.addCleanup(os.rename, folder + ".kept", folder)
            os.symlink(to, folder); self.addCleanup(lambda: os.path.islink(folder) and os.remove(folder))
        linked(server.CAST_OWN, self.out)
        linked(server.experiment.state_dir("clickexp"), self.out)
        linked(os.path.join(C.DIR, "clickpng"), self.out)
        server._PORTRAITS["t"] = 0; self.addCleanup(server._PORTRAITS.update, t=0)
        for url in ("/assets/cast/clickface-128.webp", "/launch/clickexp/diff?file=launch-1.diff", "/checks/clickpng/a.png"):
            with self.subTest(url=url):
                status, body = self.get(url)
                self.assertEqual(status, 404)
                self.assertNotIn(b"secret words", body)
        os.remove(os.path.join(C.DIR, "clickpng"))
        linked(C.DIR, self.out)   # the folder of all checks
        status, body = self.get("/checks/clickpng/a.png")
        self.assertEqual(status, 404)
        self.assertNotIn(b"secret words", body)
        self.assertIsNone(server.png_size(os.path.join(C.DIR, "clickpng", "a.png")))



if __name__ == "__main__":
    unittest.main()
