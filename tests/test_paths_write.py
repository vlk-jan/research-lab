"""Tests that the Lab writes a page or a state file only inside the project or its Lab folder: a key of lines.json with
a way out, or a folder of pages/ replaced by a link to a folder outside, makes the owner's click write nothing there,
and the click says why in a plain sentence. The honest clicks still write, also through a link that stays inside.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-write-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import chatelaine  # noqa: E402
import line  # noqa: E402
import notation  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402

TEXT = "outside, and it stays so.\n"


class PathsWrite(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude
        p = mock.patch.object(server, "tell", lambda *a, **k: None); p.start(); self.addCleanup(p.stop)
        self.out = tempfile.mkdtemp(prefix="outside-", dir=os.path.dirname(project.ROOT))   # beside the project
        self.addCleanup(shutil.rmtree, self.out, True)
        for n in ("index.md", "figures.md", "notation.md", "2026-12-01.md"):
            with open(os.path.join(self.out, n), "w", encoding="utf-8") as f:
                f.write(TEXT)
        kept = open(line.FILE, encoding="utf-8").read() if os.path.exists(line.FILE) else None
        self.addCleanup(lambda: cast.write_atomic(line.FILE, kept) if kept is not None else os.path.exists(line.FILE) and os.remove(line.FILE))

    def unchanged(self):
        for n in ("index.md", "figures.md", "notation.md", "2026-12-01.md"):
            self.assertEqual(open(os.path.join(self.out, n), encoding="utf-8").read(), TEXT, n)
        self.assertEqual(sorted(os.listdir(self.out)), ["2026-12-01.md", "figures.md", "index.md", "notation.md"])

    def linked(self, rel):
        """pages/<rel> replaced by a link to the folder outside, put back afterwards."""
        full = os.path.join(project.PAGES, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if os.path.exists(full):
            os.rename(full, full + ".kept")
            self.addCleanup(os.rename, full + ".kept", full)
        os.symlink(self.out, full)
        self.addCleanup(os.remove, full)

    def suggested(self, lid, pages):
        def put(d):
            d["lines"].append(dict(id=lid, title=lid.title(), question="q?", state="proposed", findings=None, findings_note=None, created="2026-12-01", opened=None, closed=None,
                                   proposed_by="archmage", proposed_t=time.time(), why=None, close_proposal=None))
            for name in pages:
                d["proposed"][name] = dict(line=lid, also=None, by="archmage", t=time.time(), why=None)
        line.change(put)

    # ---- the investigations: a key of lines.json, or a link under pages/experiments
    def test_a_key_with_dots_confirms_nothing(self):
        self.suggested("wa-dots", [os.path.relpath(self.out, os.path.join(project.PAGES, "experiments"))])
        before = open(line.FILE, encoding="utf-8").read()
        r = server.line_post(None, "wa-dots", "confirm", {})
        self.assertIn("is not a folder under", r.get("error") or "")
        self.assertEqual(open(line.FILE, encoding="utf-8").read(), before)
        self.unchanged()

    def test_a_linked_page_is_not_written(self):
        self.linked("experiments/wa-link")
        self.suggested("wa-link", ["wa-link"])
        self.assertIn("is not a folder under", server.line_post(None, "wa-link", "confirm", {}).get("error") or "")
        with open(os.path.join(self.out, "index.md"), "w", encoding="utf-8") as f:   # a page that names the line: rename and merge would write its rows
            f.write("# X\n\nLine: [Wa-Link](/line/wa-link)\n" + TEXT)
        self.assertNotIn("wa-link", line.experiments())
        self.assertEqual(server.line_post(None, "wa-link", "rename", {"title": "Renamed"}), dict(ok=True))
        self.suggested("wa-keep", [])
        line.merge("wa-keep", "wa-link", why="a test")
        self.assertEqual(open(os.path.join(self.out, "index.md"), encoding="utf-8").read(), "# X\n\nLine: [Wa-Link](/line/wa-link)\n" + TEXT)

    def test_an_honest_confirm_writes_the_row(self):
        d = os.path.join(project.PAGES, "experiments", "wa-honest")
        os.makedirs(d); self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "index.md"), "w", encoding="utf-8") as f:
            f.write("# Honest\n\n## Setup\n")
        self.suggested("wa-honest", ["wa-honest"])
        self.assertEqual(server.line_post(None, "wa-honest", "confirm", {}), dict(ok=True))
        self.assertIn("Line: [Wa-Honest](/line/wa-honest)", open(os.path.join(d, "index.md"), encoding="utf-8").read())

    # ---- the Painter's "Not a problem", the notation page and the daily log, with their folder a link outside
    def look(self):
        c = server.checklib.new("look", who="viewer", look="figure", page=None, target=None, because="a test", specs=[], script=None, pictures=[], state="closed",
                                findings=[dict(k=1, what="the axis has no unit")])
        self.addCleanup(lambda: (os.remove(server.checklib.path(c["id"])), shutil.rmtree(os.path.join(server.checklib.DIR, c["id"]), True)))
        return c

    def test_a_linked_guide_takes_no_verdict(self):
        self.linked("guide")
        c = self.look()
        with mock.patch.object(server.castlib, "registry", return_value={}):
            self.assertIn("outside the pages folder", server.look_verdict(c["id"], 1, "not a problem", "intentional").get("error") or "")
        self.assertIsNone(server.checklib.load(c["id"])["findings"][0].get("owner"))
        self.unchanged()

    def test_an_honest_verdict_is_written(self):
        guide = os.path.join(project.PAGES, "guide", "figures.md")
        kept = notation.read(guide)
        self.addCleanup(lambda: cast.write_atomic(guide, kept) if kept is not None else os.remove(guide))
        c = self.look()
        with mock.patch.object(server.castlib, "registry", return_value={}):
            self.assertEqual(server.look_verdict(c["id"], 1, "not a problem", "intentional"), dict(ok=True))
        self.assertIn("intentional", open(guide, encoding="utf-8").read())

    def test_a_linked_notation_page_is_not_written(self):
        self.linked("guide")
        rec = dict(id=notation.new_id(), kind="set", t=time.time(), who="proof", title="write test", why="a test", base_hash=notation.sha(TEXT), base_text=TEXT,
                   proposed_text=TEXT + "PWNED\n", state="waiting", thread=None, replaced=None, decided=None, applied=None, undone=None, notes=[], pages=[], listed=[], counts={})
        notation.save(rec)
        self.addCleanup(os.remove, notation.path_of(rec["id"]))
        self.assertIn("leads outside the project", notation.apply(rec["id"]).get("error") or "")
        self.assertEqual(notation.load(rec["id"])["state"], "waiting")
        self.assertIn("outside the pages folder", server.notation_adopt(dict(latex="x", meaning="m"), "a test")["error"])
        self.unchanged()

    def test_a_linked_log_folder_is_not_written(self):
        self.linked("log")
        out = os.path.join(project.STATE, "drafts", "log-2026-12-01.md")
        self.addCleanup(lambda: os.path.exists(out) and os.remove(out))
        with mock.patch.object(chatelaine, "write_facts", return_value=(dict(something_happened=True), "f.json", os.path.join(project.STATE, "f.md"))):
            self.assertEqual(chatelaine.write_log("2026-12-01", [sys.executable, "-c", f"open({out!r}, 'w').write('# 1.12.2026')"])[0], None)
        self.unchanged()

    def test_honest_log_and_notation_still_write(self):
        day, out = "2026-12-02", os.path.join(project.STATE, "drafts", "log-2026-12-02.md")
        page = os.path.join(project.PAGES, "log", f"{day}.md")
        self.addCleanup(lambda: [os.path.exists(p) and os.remove(p) for p in (out, page)])
        with mock.patch.object(chatelaine, "write_facts", return_value=(dict(something_happened=True, experiments_scored=[dict(name="demo", partial=True)]), "f.json", os.path.join(project.STATE, "f.md"))):
            self.assertEqual(chatelaine.write_log(day, [sys.executable, "-c", f"open({out!r}, 'w').write('# 2.12.2026')"])[0], page)
        with open(page, encoding="utf-8") as f:
            self.assertIn("**Partial results** · [demo](/experiments/demo/index.md)", f.read())
        live = notation.read(notation.NOTATION)
        self.addCleanup(lambda: cast.write_atomic(notation.NOTATION, live) if live is not None else os.remove(notation.NOTATION))
        server.notation_adopt(dict(latex="y_{w}", meaning="honest"), "a test")
        self.assertIn("y_{w}", notation.read(notation.NOTATION))

    # ---- the pages folders replaced by a link to the project's .git/hooks
    def hooked(self, rel):
        hooks = os.path.join(project.ROOT, ".git", "hooks")
        before = sorted(os.listdir(hooks))
        full = os.path.join(project.PAGES, rel)
        if os.path.exists(full):
            os.rename(full, full + ".kept")
            self.addCleanup(os.rename, full + ".kept", full)
        os.symlink(hooks, full)
        self.addCleanup(os.remove, full)
        return lambda: self.assertEqual(sorted(os.listdir(hooks)), before)

    def test_a_guide_linked_to_git_hooks_takes_no_verdict(self):
        same = self.hooked("guide")
        c = self.look()
        with mock.patch.object(server.castlib, "registry", return_value={}):
            self.assertIn("error", server.look_verdict(c["id"], 1, "not a problem", "intentional"))
        self.assertIsNone(server.checklib.load(c["id"])["findings"][0].get("owner"))
        same()

    def test_a_notation_page_linked_to_git_hooks_is_not_written(self):
        same = self.hooked("guide")
        self.assertIn("error", server.notation_adopt(dict(latex="x", meaning="m"), "a test"))
        same()

    def test_a_log_folder_linked_to_git_hooks_is_not_written(self):
        same = self.hooked("log")
        out = os.path.join(project.STATE, "drafts", "log-2026-12-03.md")
        self.addCleanup(lambda: os.path.exists(out) and os.remove(out))
        with mock.patch.object(chatelaine, "write_facts", return_value=(dict(something_happened=True), "f.json", os.path.join(project.STATE, "f.md"))):
            self.assertEqual(chatelaine.write_log("2026-12-03", [sys.executable, "-c", f"open({out!r}, 'w').write('# 3.12.2026')"])[0], None)
        same()

    # ---- the shared writer itself
    def test_the_writer_refuses_outside_and_allows_inside(self):
        for path in (os.path.join(self.out, "x.md"), os.path.join(project.PAGES, "..", "..", os.path.relpath(self.out, project.ROOT), "x.md")):
            self.assertRaises(PermissionError, cast.write_atomic, path, "PWNED")
        ln = os.path.join(project.STATE, "wa-file-link.md")
        os.symlink(os.path.join(self.out, "index.md"), ln); self.addCleanup(os.remove, ln)
        self.assertRaises(PermissionError, cast.write_atomic, ln, "PWNED")
        self.unchanged()
        inner = os.path.join(project.PAGES, "wa-real")   # pages/ holds a link to another folder of the pages
        os.makedirs(inner); self.addCleanup(shutil.rmtree, inner, True)
        os.symlink(inner, os.path.join(project.PAGES, "wa-inner")); self.addCleanup(os.remove, os.path.join(project.PAGES, "wa-inner"))
        cast.write_atomic(os.path.join(project.PAGES, "wa-inner", "a.md"), "ok\n")
        self.assertEqual(open(os.path.join(inner, "a.md"), encoding="utf-8").read(), "ok\n")
        src = os.path.join(project.ROOT, "wa-src")   # a page's folder that leads elsewhere in the project is refused; the project itself is written
        os.makedirs(src); self.addCleanup(shutil.rmtree, src, True)
        os.symlink(src, os.path.join(project.PAGES, "wa-src")); self.addCleanup(os.remove, os.path.join(project.PAGES, "wa-src"))
        self.assertRaises(PermissionError, cast.write_atomic, os.path.join(project.PAGES, "wa-src", "a.md"), "PWNED")
        cast.write_atomic(os.path.join(src, "b.md"), "ok\n")
        self.assertEqual(os.listdir(src), ["b.md"])
        for g in (".git", ".GIT"):   # a .git in any letter case
            self.assertRaises(PermissionError, cast.write_atomic, os.path.join(project.ROOT, g, "hooks", "pre-commit"), "PWNED")
        esc = os.path.join(project.PAGES, "wa-esc")   # pages/wa-esc leads to the top of the project: no spelling of it writes lab.json
        os.symlink(project.ROOT, esc); self.addCleanup(os.remove, esc)
        via = os.path.join(self.out, "via")   # the project reached through a linked parent folder
        os.symlink(project.ROOT, via); self.addCleanup(os.remove, via)
        spellings = [os.path.join(esc, project.LABREL, "lab.json"), os.path.join(via, project.LABREL, "pages", "wa-esc", project.LABREL, "lab.json")]
        upper = os.path.join(project.LAB, "Pages")
        if os.path.exists(upper) and os.path.samefile(upper, project.PAGES):   # a volume that ignores letter case
            spellings.append(os.path.join(upper, "wa-esc", project.LABREL, "lab.json"))
        for path in spellings:
            self.assertFalse(project.writable(path), path)
        self.assertTrue(project.writable(os.path.join(project.PAGES, "wa-ok.md")))
        cast.write_atomic(os.path.join(via, project.LABREL, "pages", "wa-via.md"), "ok\n")
        self.addCleanup(os.remove, os.path.join(project.PAGES, "wa-via.md"))
        self.assertEqual(open(os.path.join(project.PAGES, "wa-via.md"), encoding="utf-8").read(), "ok\n")
        with mock.patch.object(project, "ROOT", project.LAB):   # a Lab folder that is the top of the repository
            cast.write_atomic(os.path.join(project.STATE, "wa-root.json"), json.dumps({}))
            self.addCleanup(os.remove, os.path.join(project.STATE, "wa-root.json"))
            self.assertRaises(PermissionError, cast.write_atomic, os.path.join(self.out, "x.md"), "PWNED")

    def test_a_link_then_dotdot_writes_nothing_outside(self):
        sub = os.path.join(self.out, "sub"); os.makedirs(sub)
        hooks = os.path.join(project.ROOT, ".git", "hooks", "wa-sub"); os.makedirs(hooks); self.addCleanup(shutil.rmtree, hooks, True)
        for name, to in (("wa-up-out", sub), ("wa-up-git", hooks)):   # the system follows the link before the ..
            ln = os.path.join(project.PAGES, name)
            os.symlink(to, ln); self.addCleanup(os.remove, ln)
            path = os.path.join(ln, "..", "wa-pwned.md")
            self.assertFalse(project.writable(path), path)
            self.assertRaises(PermissionError, cast.write_atomic, path, "PWNED")
        self.assertFalse(os.path.exists(os.path.join(self.out, "wa-pwned.md")))
        self.assertFalse(os.path.exists(os.path.join(project.ROOT, ".git", "hooks", "wa-pwned.md")))
        self.assertFalse(os.path.exists(os.path.join(project.PAGES, "wa-pwned.md")))
        for path in (os.path.join(project.PAGES, ".", "wa-dot.md"), project.PAGES + os.sep + os.sep + "wa-dot.md"):   # the honest forms still write
            self.assertTrue(project.writable(path), path)
            cast.write_atomic(path, "ok\n")
        self.addCleanup(os.remove, os.path.join(project.PAGES, "wa-dot.md"))
        self.assertEqual(open(os.path.join(project.PAGES, "wa-dot.md"), encoding="utf-8").read(), "ok\n")


if __name__ == "__main__":
    unittest.main()
