"""The commit page ticks the files a proposal names with --include, also inside a folder git has never tracked.

    python3 -m unittest tests.test_proposal_include        (from the top of the app; works in a temporary project)
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-include-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402
import work  # noqa: E402

C = server.commitlib
NEW = ("incl/a.py", "incl/ab.py", "incl/sub/b.py", "incl/c.py", "incl/w.npz", "incl-other.py")


class ProposalInclude(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        qb = mock.patch.object(C, "queue_builder", return_value=None); qb.start(); self.addCleanup(qb.stop)
        kept = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in (C.FILE, work.PATH)}
        before = C.out("rev-parse", "-q", "--verify", "HEAD")

        def undo():
            C.git("update-ref", "-d", "HEAD") if not before else C.git("reset", "-q", "--soft", before)
            C.git("rm", "-r", "-q", "-f", "--cached", "--ignore-unmatch", "incl", "incl-other.py")
            shutil.rmtree(os.path.join(C.ROOT, "incl"), True)
            if os.path.exists(os.path.join(C.ROOT, "incl-other.py")):
                os.remove(os.path.join(C.ROOT, "incl-other.py"))
            for p, text in kept.items():
                if text is None:
                    os.path.exists(p) and os.remove(p)
                else:
                    with open(p, "w", encoding="utf-8") as f:
                        f.write(text)
        self.addCleanup(undo)
        for rel in NEW:
            full = os.path.join(C.ROOT, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write("x = 1\n")

    def ticks(self, include):
        ch = C.changes()
        C.apply_include(ch, include)
        return {f["path"]: f["tick"] for f in ch["files"] if f["path"] in NEW}

    def test_marks_explain_file_warnings_and_builder_findings(self):
        C.propose("Review files", include=["incl/a.py"])
        with mock.patch.object(C, "large_mb", return_value=17), mock.patch.dict(C.SIZES, {"hour": "short <fix>"}):
            page = server.commit_page()
            if isinstance(page, bytes):
                page = page.decode()
            key = page.split('id="mk-key" popover', 1)[1].split("</div>", 1)[0]
            self.assertIn('data-marks="page" hidden><strong>Commit files', key)
            self.assertIn("larger than 17 MB", key)
            self.assertIn("new folder", key)
            for size in C.SIZES.values():
                self.assertIn(server.pill_raw("mid", size), key)
            for answer, cls in (("yes", "warn"), ("no", "good")):
                self.assertIn(server.pill_raw(cls, "could change results: " + answer), key)
            self.assertNotIn("Builder findings", server.marks_popup({"commit"})[1])

    def test_include_ticks_files_in_a_new_folder(self):
        # the list as one quoted "$(cat list)", as a Hand passes it
        p, _ = C.propose("Add incl\n\nWhy.", include=["incl/a.py\nincl/sub/\nincl/w.npz\n"])
        self.assertEqual(p["include"], ["incl/a.py", "incl/sub/", "incl/w.npz"])
        want = {"incl/a.py": True, "incl/ab.py": False, "incl/sub/b.py": True, "incl/c.py": False, "incl/w.npz": False, "incl-other.py": False}
        self.assertEqual(self.ticks(p["include"]), want)   # the data file stays unticked though it is named
        self.assertEqual({f["folder"] for f in C.changes()["files"] if f["path"].startswith("incl/")}, {"incl"})   # the amber folder mark stays

        html = server.commit_page()
        html = html.decode() if isinstance(html, bytes) else str(html)
        for path, on in want.items():
            self.assertEqual(f'value="{path}" checked' in html, on, path)
        self.assertIn("<details open><summary>the files</summary>", html)
        token = C.changes()["token"]
        self.assertIn(f'data-token="{token}"', html)   # ticking changes nothing the token covers

        who = {k: "Test" for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME")}
        who.update({k: "t@example.org" for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL")})
        with mock.patch.dict(os.environ, who):
            r = C.do_commit(["incl/a.py", "incl/c.py"], "Two of them", "leave", token)   # one ticked by hand inside the new folder
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(sorted(r["files"]), ["incl/a.py", "incl/c.py"])

    def test_a_file_name_with_a_newline_is_one_file(self):
        odd = "incl/foo\nbar.py"
        for rel in ("incl/foo", "incl/bar.py", odd):
            with open(os.path.join(C.ROOT, rel), "w") as f:
                f.write("x = 1\n")
        p, _ = C.propose("Add odd\n\nWhy.", include=[odd])
        self.assertEqual(p["include"], [odd])
        ch = C.changes()
        C.apply_include(ch, p["include"])
        self.assertEqual({f["path"]: f["tick"] for f in ch["files"] if f["path"] in ("incl/foo", "incl/bar.py", odd)}, {"incl/foo": False, "incl/bar.py": False, odd: True})

    def test_a_deleted_file_with_a_newline_in_its_name_is_one_path(self):
        odd = "incl/left\nright"
        for rel in ("incl/left", "incl/right", odd):
            with open(os.path.join(C.ROOT, rel), "w") as f:
                f.write("x = 1\n")
        who = {k: "Test" for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME")}
        who.update({k: "t@example.org" for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL")})
        with mock.patch.dict(os.environ, who):
            self.assertEqual(C.git("add", "--", "incl/left", "incl/right", odd)[0], 0)
            self.assertEqual(C.git("commit", "-q", "-m", "odd")[0], 0)
        os.remove(os.path.join(C.ROOT, odd))
        for rel in ("incl/left", "incl/right"):
            with open(os.path.join(C.ROOT, rel), "w") as f:
                f.write("x = 2\n")
        p, _ = C.propose("Drop odd\n\nWhy.", include=[odd])
        self.assertEqual(p["include"], [odd])   # the deleted name is known to git: not split into left and right
        ch = C.changes()
        C.apply_include(ch, p["include"])
        self.assertEqual({f["path"]: f["tick"] for f in ch["files"] if f["path"] in ("incl/left", "incl/right", odd)}, {"incl/left": False, "incl/right": False, odd: True})
        p, _ = C.propose("Both\n\nWhy.", include=["incl/left\nincl/right"])   # a real list still splits
        self.assertEqual(p["include"], ["incl/left", "incl/right"])

    def test_a_deleted_folder_with_a_newline_in_its_name_is_one_path(self):
        odd = "incl/left\nright"
        os.makedirs(os.path.join(C.ROOT, odd))
        for rel in ("incl/left", "incl/right", odd + "/x.py"):
            with open(os.path.join(C.ROOT, rel), "w") as f:
                f.write("x = 1\n")
        who = {k: "Test" for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME")}
        who.update({k: "t@example.org" for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL")})
        with mock.patch.dict(os.environ, who):
            self.assertEqual(C.git("add", "--", "incl/left", "incl/right", odd)[0], 0)
            self.assertEqual(C.git("commit", "-q", "-m", "odd")[0], 0)
        shutil.rmtree(os.path.join(C.ROOT, odd))
        for rel in ("incl/left", "incl/right"):
            with open(os.path.join(C.ROOT, rel), "w") as f:
                f.write("x = 2\n")
        for name in (odd, odd + "/"):
            p, _ = C.propose("Drop odd\n\nWhy.", include=[name])
            self.assertEqual(p["include"], [name])

    def test_a_list_with_no_usable_entry_ticks_nothing_and_says_so(self):
        C.propose("Add incl\n\nWhy.", include=["incl/a.py"])
        for bad in ([5, None], ["nothing/here.py"]):
            d = C.load(); d["proposal"]["include"] = bad; C.save(d)
            html = server.commit_page()
            html = html.decode() if isinstance(html, bytes) else str(html)
            self.assertNotIn(" checked>", html)
            self.assertIn("The proposal named no file that exists, so none is ticked.", html)

    def test_a_name_ticks_only_a_listed_file_by_its_whole_path(self):
        none = dict.fromkeys(NEW, False)
        for include in (["incl/a"], ["incl/a.p"], ["inc"], ["../incl/a.py"], ["incl/../incl/a.py"], [os.path.join(C.ROOT, "incl/a.py")], ["/incl/a.py"], [""], ["/"], ["."]):
            self.assertEqual(self.ticks(include), none, include)
        self.assertEqual(self.ticks(["incl/"])["incl/ab.py"], True)
        C.git("init", "-q", os.path.join(C.ROOT, "incl", "inner"))   # a repository cloned into the new folder is one entry, never ticked
        ch = C.changes()
        C.apply_include(ch, ["incl/"])
        self.assertEqual([f["tick"] for f in ch["files"] if f["path"] == "incl/inner/"], [False])

    def test_a_link_is_never_ticked_by_a_proposal_and_a_bad_entry_is_ignored(self):
        os.symlink("/etc/passwd", os.path.join(C.ROOT, "incl", "ref"))
        ch = C.changes()
        C.apply_include(ch, ["incl/"])
        ref = [f for f in ch["files"] if f["path"] == "incl/ref"][0]
        self.assertEqual((ref["tick"], ref["marks"]), (False, ["symbolic link"]))
        ch = C.changes()
        C.apply_include(ch, [None, 3, ["incl/a.py"], "incl/a.py"])   # entries that are no strings are left out
        self.assertEqual([f["tick"] for f in ch["files"] if f["path"] in ("incl/a.py", "incl/c.py")], [True, False])
        C.propose("Add incl\n\nWhy.", include=["incl/a.py"])
        d = C.load(); d["proposal"]["include"] = [None, 7, "incl/a.py"]; C.save(d)
        html = server.commit_page()
        html = html.decode() if isinstance(html, bytes) else str(html)
        self.assertIn('value="incl/a.py" checked', html)


if __name__ == "__main__":
    unittest.main()
