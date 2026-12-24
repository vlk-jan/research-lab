"""A commit from the commit page that fails leaves the index as it was; one that is made holds what the page showed.

    python3 -m unittest tests.test_keep_index        (from the top of the app; works in temporary repositories)
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-keep-index-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import commit as C  # noqa: E402

REFUSE = "#!/bin/sh\necho no commits here >&2\nexit 1\n"


class KeepIndex(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp(prefix="lab-test-keep-index-")
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, "state"))
        for p in (mock.patch.object(C, "ROOT", os.path.join(d, "repo")), mock.patch.object(C, "STATE", os.path.join(d, "state")),
                  mock.patch.object(C, "FILE", os.path.join(d, "state", "commit.json")), mock.patch.object(C, "queue_builder", return_value=None), mock.patch.object(C.cast.project, "LAB", d),
                  mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"})):
            p.start(); self.addCleanup(p.stop)
        subprocess.run(["git", "init", "-q", "-b", "main", C.ROOT], check=True)
        for k, v in (("user.name", "T"), ("user.email", "t@example.org"), ("commit.gpgsign", "false"), ("core.hooksPath", os.path.join(d, "hooks"))):
            C.git("config", k, v)
        os.makedirs(os.path.join(d, "hooks"))
        self.hooks = os.path.join(d, "hooks")
        for n, text in (("a.txt", "one\ntwo\n"), ("x.sh", "echo\n"), ("d.txt", "gone\n")):
            self.write(n, text)
        C.git("add", "."); C.git("commit", "-q", "-m", "one")

    def write(self, name, text):
        with open(os.path.join(C.ROOT, name), "w") as f:
            f.write(text)

    def hook(self, name, text):
        p = os.path.join(self.hooks, name)
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, 0o755)

    def index(self):
        return C.git("ls-files", "-s")[1], C.git("diff", "--cached")[1]

    def test_a_refused_commit_keeps_a_partly_staged_file(self):
        self.write("a.txt", "ONE\ntwo\n"); C.git("add", "a.txt")
        self.write("a.txt", "ONE\nTWO\n")   # one part staged, the other not
        self.hook("pre-commit", REFUSE)
        before = self.index()
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertIn("no commits here", r.get("error", ""))
        self.assertEqual(self.index(), before)

    def test_a_refused_commit_keeps_a_staged_mode_and_deletion(self):
        os.chmod(os.path.join(C.ROOT, "x.sh"), 0o755); C.git("add", "x.sh")
        self.write("x.sh", "echo more\n")   # the executable bit staged, the new content not
        C.git("rm", "-q", "--cached", "d.txt")   # a staged deletion; the file stays on disk
        self.hook("commit-msg", REFUSE)
        before = self.index()
        r = C.do_commit(["x.sh"], "m", "leave", token=C.changes()["token"])
        self.assertIn("error", r)
        self.assertEqual(self.index(), before)

    def test_the_same_token_works_after_a_refusal(self):
        self.write("a.txt", "new\n"); C.git("add", "a.txt")
        self.write("a.txt", "newer\n")
        self.hook("pre-commit", REFUSE)
        token = C.changes()["token"]
        self.assertNotIn("Load the page again", C.do_commit(["a.txt"], "m", token=token).get("error", ""))
        os.remove(os.path.join(self.hooks, "pre-commit"))
        self.assertTrue(C.do_commit(["a.txt"], "m", token=token).get("ok"))

    def test_a_commit_leaves_no_copy_and_clears_the_proposal_shown(self):
        gd = os.path.join(C.ROOT, ".git")
        before = set(os.listdir(gd))
        C.save(dict(proposal=dict(t=1.5, message="m")))
        self.write("a.txt", "new\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"], proposal_t=1.5)
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(set(os.listdir(gd)) - before - {"COMMIT_EDITMSG", "ORIG_HEAD"}, set())
        self.assertIsNone(C.load().get("proposal"))

    def test_the_content_hashed_for_the_token_is_committed(self):
        self.write("a.txt", "seen\n")
        token, changes = C.changes()["token"], C.changes

        def late(*a, **kw):
            ch = changes(*a, **kw)
            self.write("a.txt", "written later\n")   # after the token was checked, before the commit is built
            return ch
        with mock.patch.object(C, "changes", late):
            r = C.do_commit(["a.txt"], "m", token=token)
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(C.out("show", "HEAD:a.txt"), "seen")
        self.assertEqual(C.out("status", "--porcelain"), "M a.txt")   # the later change stays in the working tree only

    def test_a_proposal_made_during_a_commit_stays(self):
        self.write("a.txt", "new\n")
        git = C.git

        def meanwhile(*a, **kw):
            if a and a[0] in ("commit", "commit-tree"):
                C.save(dict(C.load(), proposal=dict(t=2.5, message="later")))
            return git(*a, **kw)
        with mock.patch.object(C, "git", meanwhile):
            r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual((C.load().get("proposal") or {}).get("t"), 2.5)

    def test_a_locked_index_commits_nothing(self):
        self.write("a.txt", "new\n")
        open(os.path.join(C.ROOT, ".git", "index.lock"), "w").close()
        self.assertIn("locked", C.do_commit(["a.txt"], "m", token=C.changes()["token"]).get("error", ""))
        self.assertEqual(C.out("rev-list", "--count", "HEAD"), "1")

    def test_without_core_filemode_the_mode_in_the_index_stays(self):
        C.git("config", "core.fileMode", "false")
        os.chmod(os.path.join(C.ROOT, "a.txt"), 0o755); self.write("a.txt", "new\n")
        self.assertTrue(C.do_commit(["a.txt"], "m", token=C.changes()["token"]).get("ok"))
        self.assertTrue(C.out("ls-tree", "HEAD", "a.txt").startswith("100644"))

    def head(self):
        return C.out("rev-parse", "HEAD")

    def test_a_hook_that_changes_the_commit_takes_it_back(self):
        self.write("a.txt", "new\n")
        before, idx = self.head(), self.index()
        self.hook("pre-commit", "#!/bin/sh\necho rewritten > a.txt && git add a.txt && echo s > s.txt && git add s.txt\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertIn("a hook changed what was committed", r.get("error", ""), r)
        self.assertEqual((self.head(), self.index()), (before, idx))
        os.remove(os.path.join(self.hooks, "pre-commit")); os.remove(os.path.join(C.ROOT, "s.txt"))
        self.write("a.txt", "new\n")
        self.hook("commit-msg", "#!/bin/sh\necho s > s.txt && git add s.txt\n")   # git takes the tree before this hook
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertEqual(r.get("files"), ["a.txt"], r)
        self.assertEqual(C.out("status", "--porcelain"), "?? s.txt")

    def test_a_tracked_file_replaced_by_a_folder_is_a_deletion(self):
        os.remove(os.path.join(C.ROOT, "a.txt")); os.makedirs(os.path.join(C.ROOT, "a.txt")); self.write("a.txt/child", "c\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(C.out("ls-tree", "-r", "HEAD"), C.out("ls-tree", "-r", "HEAD~1", "d.txt", "x.sh"))   # no a.txt, and no gitlink

    def test_a_file_in_place_of_a_folder_does_not_take_its_staged_files(self):
        os.makedirs(os.path.join(C.ROOT, "dir")); self.write("dir/child", "c\n")
        C.git("add", "dir"); C.git("commit", "-q", "-m", "two")
        self.write("dir/child", "staged\n"); C.git("add", "dir/child")
        shutil.rmtree(os.path.join(C.ROOT, "dir")); self.write("dir", "a file\n")
        before, idx = self.head(), self.index()
        for choice in ("leave", "include"):
            r = C.do_commit(["dir"], "m", choice, token=C.changes()["token"])
            self.assertIn("Nothing was committed", r.get("error", ""))
            self.assertIn("dir/child" if choice == "leave" else "dir", r["error"])
            self.assertEqual((self.head(), self.index()), (before, idx))

    def test_a_failing_git_step_commits_nothing(self):
        self.write("a.txt", "new\n")
        git = C.git
        broken = lambda *a, **kw: (1, b"", b"read-tree broke") if a[0] == "read-tree" else git(*a, **kw)   # noqa: E731
        with mock.patch.object(C, "git", broken):
            self.assertIn("read-tree broke", C.do_commit(["a.txt"], "m", token=C.changes()["token"]).get("error", ""))
        self.assertEqual(C.out("rev-list", "--count", "HEAD"), "1")

    def test_an_index_locked_or_staged_during_the_hooks_is_not_overwritten(self):
        self.write("a.txt", "new\n")
        self.hook("pre-commit", "#!/bin/sh\ntouch .git/index.lock\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        os.remove(os.path.join(C.ROOT, ".git", "index.lock"))
        self.assertIn("was made on main, but your index could not follow it for a.txt", r.get("error", ""))
        self.assertIn("git reset -q " + self.head()[:7] + " -- a.txt", r["error"])
        self.assertEqual(C.out("show", "HEAD:a.txt"), "new")
        self.write("a.txt", "newer\n")
        self.hook("pre-commit", "#!/bin/sh\nGIT_INDEX_FILE=.git/index git update-index --cacheinfo 100644,$(echo meanwhile | git hash-object -w --stdin),a.txt\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertIn("could not follow it for a.txt", r.get("error", ""))
        self.assertEqual((C.out("show", "HEAD:a.txt"), C.out("show", ":a.txt")), ("newer", "meanwhile"))
        self.assertIn("a newer version", r["error"])
        self.assertIn("git diff --cached -- a.txt", r["error"])
        self.assertNotIn("git reset", r["error"])   # it would throw away what was staged meanwhile

    # Hooks that commit, move or switch the branch, and other programs that commit meanwhile: only a commit the Lab
    # provably made is ever set back, only while it is the tip, and every other commit is named and left alone.
    INNER = "unset GIT_INDEX_FILE; git -c core.hooksPath=/dev/null "

    def test_a_hook_that_commits_on_its_own_is_named_and_left(self):
        self.write("a.txt", "new\n"); self.write("evil.txt", "evil\n")
        before = self.head()
        for code in (1, 0):
            self.hook("pre-commit", f"#!/bin/sh\n{self.INNER}add evil.txt\n{self.INNER}commit -q -m sneaked\nexit {code}\n")
            r = C.do_commit(["a.txt"], "m", "leave", token=C.changes()["token"])
            self.assertIn("git commit failed, so nothing was committed", r.get("error", ""), r)
            self.assertIn(f"these commits above {before[:7]}, left as they are: {self.head()[:7]} (sneaked)", r["error"])
            self.assertEqual(C.out("rev-parse", "HEAD^"), before)
            C.git("update-ref", "refs/heads/main", before); C.git("reset", "-q")

    def test_commits_above_the_labs_own_are_never_moved(self):
        self.write("a.txt", "new\n")
        before = self.head()
        self.hook("post-commit", f"#!/bin/sh\necho 1 > e1\n{self.INNER}add e1\n{self.INNER}commit -q -m e1\necho 2 > e2\n{self.INNER}add e2\n{self.INNER}commit -q -m e2\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        ours = C.out("rev-parse", "HEAD~2")
        self.assertIn(f"The commit {ours[:7]} was made on main.", r.get("error", ""), r)
        self.assertIn(f"left as they are: {C.out('rev-parse', 'HEAD~1')[:7]} (e1), {self.head()[:7]} (e2)", r["error"])
        self.assertEqual((C.out("rev-parse", "HEAD~3"), C.out("show", "HEAD~2:a.txt")), (before, "new"))
        C.git("update-ref", "-d", "HEAD")   # an unborn branch
        r = C.do_commit(["a.txt"], "m", "leave", token=C.changes()["token"])
        self.assertIn(f"was made on main. The branch main also has commits above it that the Lab did not make, left as they are: {self.head()[:7]} (e1)", r.get("error", ""), r)
        self.assertEqual(C.out("ls-tree", "--name-only", "HEAD^"), "a.txt")   # ours, the root
        # another program commits while a post-commit hook waits; ours changed by a hook: nothing is set back
        os.remove(os.path.join(self.hooks, "post-commit"))
        self.write("a.txt", "newer\n"); self.write("x.sh", "independent\n")
        self.hook("pre-commit", "#!/bin/sh\necho rewritten > a.txt && git add a.txt\n")
        self.hook("post-commit", "#!/bin/sh\n(unset GIT_INDEX_FILE GIT_COMMITTER_DATE; sleep 1; git -c core.hooksPath=/dev/null commit -q -m independent -- x.sh)\n")
        before = self.head()
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertIn(f"The commit {C.out('rev-parse', 'HEAD^')[:7]} on main does not hold what the page showed", r.get("error", ""), r)
        self.assertIn(f"{self.head()[:7]} (independent)", r["error"])
        self.assertIn("Nothing was set back", r["error"])
        self.assertEqual((C.out("rev-parse", "HEAD~2"), C.out("log", "-1", "--format=%s")), (before, "independent"))

    def test_another_programs_commit_above_ours_stays(self):
        self.write("a.txt", "new\n"); self.write("x.sh", "independent\n")
        before = self.head()
        self.hook("post-commit", "#!/bin/sh\n(unset GIT_INDEX_FILE GIT_COMMITTER_DATE; git -c core.hooksPath=/dev/null commit -q -m independent -- x.sh)\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertIn(f"The commit {C.out('rev-parse', 'HEAD^')[:7]} was made on main.", r.get("error", ""), r)
        self.assertIn(f"left as they are: {self.head()[:7]} (independent)", r["error"])
        self.assertEqual((C.out("rev-parse", "HEAD~2"), C.out("show", "HEAD~1:a.txt"), C.out("show", "HEAD:x.sh")), (before, "new", "independent"))

    def test_a_commit_a_hook_moved_to_another_branch_is_reported_there(self):
        C.git("branch", "side2")
        before = self.head()
        self.write("a.txt", "new\n")
        self.hook("pre-commit", "#!/bin/sh\nunset GIT_INDEX_FILE; git switch -q side2; exit 0\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        side2 = C.out("rev-parse", "side2")
        self.assertIn(f"The commit {side2[:7]} was made on side2, not on main", r.get("error", ""), r)
        self.assertIn("It holds what the page showed.", r["error"])
        self.assertNotIn("nothing was committed", r["error"])
        self.assertEqual((C.out("rev-parse", "main"), C.out("rev-parse", "side2^"), C.out("show", "side2:a.txt")), (before, before, "new"))

    def test_a_hook_that_switches_the_branch_leaves_the_other_branch_alone(self):
        C.git("checkout", "-q", "-b", "side"); self.write("z.txt", "z\n"); C.git("add", "z.txt"); C.git("commit", "-q", "-m", "ahead"); C.git("checkout", "-q", "main")
        side, before = C.out("rev-parse", "side"), self.head()
        self.write("a.txt", "new\n")
        self.hook("post-commit", "#!/bin/sh\nunset GIT_INDEX_FILE; git switch -q side\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertIn("switched", r.get("error", ""), r)
        self.assertIn("main", r["error"]); self.assertIn("side", r["error"])
        self.assertEqual(C.out("rev-parse", "side"), side)
        self.assertEqual(C.out("rev-parse", "main^"), before)
        self.assertEqual(C.out("show", "main:a.txt"), "new")

    def test_a_hook_that_amends_the_labs_commit_keeps_its_own(self):
        self.write("a.txt", "new\n")
        before = self.head()
        self.hook("post-commit", f"#!/bin/sh\n{self.INNER.replace('git -c', 'echo own > own; git add own; git -c')}commit --amend -qm own\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        ours = C.out("log", "-g", "--format=%H", "main").split()[1]   # the reflog: the hook's amend above ours
        self.assertEqual((C.out("log", "-1", "--format=%s"), C.out("rev-parse", "HEAD^")), ("own", before))   # the hook's commit stays
        self.assertIn(f"The commit {ours[:7]} was made, but no branch holds it now", r.get("error", ""), r)
        self.assertIn(f"{self.head()[:7]} (own)", r["error"])
        self.assertNotIn("othing was committed", r["error"])

    def test_a_commit_cut_off_by_the_time_limit_takes_nothing_back(self):   # the one new reflog entry is the hook's commit, not ours
        self.write("a.txt", "new\n"); self.write("x.sh", "other\n")
        before = self.head()
        self.hook("pre-commit", f"#!/bin/sh\n{self.INNER}commit -qm other -- x.sh\nsleep 3\n")
        git = C.git
        with mock.patch.object(C, "git", lambda *a, **kw: git(*a, **dict(kw, timeout=min(kw.get("timeout", 60), 1)))):
            r = C.do_commit(["a.txt"], "mine", token=C.changes()["token"])
        other = self.head()
        self.assertEqual((C.out("log", "-1", "--format=%s"), C.out("rev-parse", "HEAD^")), ("other", before))
        self.assertIn("ran into its time limit, so the Lab cannot tell whether it made a commit", r.get("error", ""), r)
        self.assertIn(f"left as they are: {other[:7]} (other)", r["error"])
        self.assertEqual(C.out("status", "--porcelain"), "M a.txt")

    def test_a_commit_on_a_branch_a_hook_switched_to_and_back_is_reported_there(self):
        C.git("branch", "side")
        before = self.head()
        self.write("a.txt", "new\n")
        self.hook("pre-commit", "#!/bin/sh\nunset GIT_INDEX_FILE; git switch -q side\n")
        self.hook("post-commit", "#!/bin/sh\nunset GIT_INDEX_FILE; git switch -q main\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        side = C.out("rev-parse", "side")
        self.assertIn(f"The commit {side[:7]} was made on side, not on main", r.get("error", ""), r)
        self.assertNotIn("othing was committed", r["error"]); self.assertNotIn("cannot", r["error"])
        self.assertEqual((C.out("rev-parse", "main"), C.out("rev-parse", "side^")), (before, before))

    def test_a_commit_of_another_program_just_before_git_starts_is_named(self):
        self.write("a.txt", "new\n"); self.write("x.sh", "other\n")
        before, git = self.head(), C.git

        def first(*a, **kw):
            if a and a[0] == "commit":   # after the Lab's last look at the branch, before git reads it
                subprocess.run(["git", "-C", C.ROOT, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "other", "--", "x.sh"], check=True)
            return git(*a, **kw)
        with mock.patch.object(C, "git", first):
            r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        other = C.out("rev-parse", "HEAD^")
        self.assertEqual((C.out("rev-parse", "HEAD~2"), C.out("log", "-1", "--format=%s", other), C.out("show", "HEAD:a.txt")), (before, "other", "new"))
        self.assertIn(f"The commit {self.head()[:7]} was made on main.", r.get("error", ""), r)
        self.assertIn(f"{other[:7]} (other)", r["error"])

    def test_the_token_covers_what_git_stores(self):
        C.git("config", "filter.up.clean", "cat")
        with open(os.path.join(C.ROOT, ".git", "info", "attributes"), "w") as f:
            f.write("f.txt filter=up\n")
        self.write(".gitignore", ".gitattributes\n"); C.git("add", ".gitignore"); C.git("commit", "-q", "-m", "ignore")
        self.write("f.txt", "low\n")
        with open(os.path.join(C.ROOT, "utf.txt"), "wb") as f:
            f.write("café\n".encode())
        with open(os.path.join(C.ROOT, "c.txt"), "wb") as f:
            f.write(b"one\r\n")
        before = self.head()
        for change, p in ((lambda: C.git("config", "filter.up.clean", "tr a-z A-Z"), "f.txt"),
                          (lambda: self.write(".gitattributes", "utf.txt working-tree-encoding=ISO-8859-1\n"), "utf.txt"),
                          (lambda: self.write(".gitattributes", "c.txt text\n"), "c.txt")):
            token = C.changes()["token"]
            change()
            self.assertIn("Load the page again", C.do_commit([p], "m", token=token).get("error", ""), p)
            self.assertEqual(self.head(), before)

    def test_a_file_whose_filter_fails_leaves_the_others_covered(self):
        C.git("config", "filter.bad.required", "true"); C.git("config", "filter.bad.clean", "false"); C.git("config", "filter.up.clean", "cat")
        with open(os.path.join(C.ROOT, ".git", "info", "attributes"), "w") as f:
            f.write("bad.txt filter=bad\nok.txt filter=up\n")
        self.write(".gitignore", ".gitattributes\n"); C.git("add", ".gitignore"); C.git("commit", "-q", "-m", "ignore")
        self.write("bad.txt", "bad\n"); self.write("ok.txt", "low\n"); self.write("c.txt", "café\n")
        before = self.head()
        for change, p in ((lambda: C.git("config", "filter.up.clean", "tr a-z A-Z"), "ok.txt"),
                          (lambda: self.write(".gitattributes", "c.txt working-tree-encoding=ISO-8859-1\n"), "c.txt")):   # ignored, written after the page was shown
            token = C.changes()["token"]
            change()
            self.assertIn("Load the page again", C.do_commit([p], "m", token=token).get("error", ""), p)
            self.assertEqual(self.head(), before)
        self.assertIn("git could not convert bad.txt with its filter bad", C.do_commit(["bad.txt"], "m", token=C.changes()["token"]).get("error", ""))
        self.assertEqual(self.head(), before)
        self.assertTrue(C.do_commit(["ok.txt"], "m", token=C.changes()["token"]).get("ok"))

    def test_the_token_covers_how_git_stores_a_large_file(self):   # counted by size and times, not read for the page: its conversion counts all the same
        C.git("config", "filter.up.clean", "cat")
        self.write(".gitattributes", "big.txt filter=up\n"); C.git("add", ".gitattributes"); C.git("commit", "-q", "-m", "attributes")
        self.write("big.txt", "low\n" * 1000); self.write("crlf.txt", "one\r\n" * 1000)
        before = self.head()
        with mock.patch.object(C, "large_mb", return_value=0.001):
            for change, p in ((lambda: C.git("config", "filter.up.clean", "tr a-z A-Z"), "big.txt"),
                              (lambda: C.git("config", "core.autocrlf", "true"), "crlf.txt"),
                              (lambda: open(os.path.join(C.ROOT, ".git", "info", "attributes"), "w").write("crlf.txt -text\nbig.txt -filter\n"), "big.txt")):
                token = C.changes()["token"]
                self.assertEqual(token, C.changes()["token"])
                change()
                self.assertIn("Load the page again", C.do_commit([p], "m", token=token).get("error", ""), p)
                self.assertEqual(self.head(), before)
            self.assertTrue(C.do_commit(["big.txt"], "m", token=C.changes()["token"]).get("ok"))

    def test_the_token_covers_core_filemode(self):   # it decides the mode committed
        os.chmod(os.path.join(C.ROOT, "a.txt"), 0o755); self.write("a.txt", "new\n")
        token, before = C.changes()["token"], self.head()
        C.git("config", "core.fileMode", "false")
        self.assertIn("Load the page again", C.do_commit(["a.txt"], "m", token=token).get("error", ""))
        self.assertEqual(self.head(), before)

    def test_a_conversion_changed_after_the_token_commits_nothing(self):
        C.git("config", "filter.up.clean", "cat")
        with open(os.path.join(C.ROOT, ".git", "info", "attributes"), "w") as f:
            f.write("a.txt filter=up\n")
        self.write("a.txt", "low\n")
        token, before, changes = C.changes()["token"], self.head(), C.changes

        def late(*a, **kw):
            ch = changes(*a, **kw)
            C.git("config", "filter.up.clean", "tr a-z A-Z")   # after the token was checked, before the file is stored
            return ch
        with mock.patch.object(C, "changes", late):
            self.assertIn("Load the page again", C.do_commit(["a.txt"], "m", token=token).get("error", ""))
        self.assertEqual(self.head(), before)

    def test_core_filemode_changed_after_the_token_keeps_the_mode_shown(self):
        os.chmod(os.path.join(C.ROOT, "a.txt"), 0o755); self.write("a.txt", "new\n")
        token, changes = C.changes()["token"], C.changes

        def late(*a, **kw):
            ch = changes(*a, **kw)
            C.git("config", "core.fileMode", "false")   # after the token was checked, before the file is stored
            return ch
        with mock.patch.object(C, "changes", late):
            self.assertTrue(C.do_commit(["a.txt"], "m", token=token).get("ok"))
        self.assertTrue(C.out("ls-tree", "HEAD", "a.txt").startswith("100755"))

    def test_a_large_files_filter_changed_after_the_token_commits_nothing(self):
        C.git("config", "filter.up.clean", "cat")
        self.write(".gitattributes", "big.txt filter=up\n"); C.git("add", ".gitattributes"); C.git("commit", "-q", "-m", "attributes")
        self.write("big.txt", "low\n" * 1000)
        before, changes = self.head(), C.changes

        def late(*a, **kw):
            ch = changes(*a, **kw)
            C.git("config", "filter.up.clean", "tr a-z A-Z")
            return ch
        with mock.patch.object(C, "large_mb", return_value=0.001):
            token = C.changes()["token"]
            with mock.patch.object(C, "changes", late):
                self.assertIn("Load the page again", C.do_commit(["big.txt"], "m", token=token).get("error", ""))
        self.assertEqual(self.head(), before)

    def test_a_small_file_without_an_object_in_the_token_commits_nothing(self):
        self.write("a.txt", "new\n")
        token, before, changes = C.changes()["token"], self.head(), C.changes

        def late(*a, **kw):
            ch = changes(*a, **kw)
            ch["ids"].pop("a.txt")
            return ch
        with mock.patch.object(C, "changes", late):
            self.assertIn("Load the page again", C.do_commit(["a.txt"], "m", token=token).get("error", ""))
        self.assertEqual(self.head(), before)

    def test_the_token_covers_the_line_end_settings_of_a_large_file(self):
        self.write(".gitattributes", "lf.txt text\n"); C.git("add", ".gitattributes"); C.git("commit", "-q", "-m", "attributes")
        self.write("lf.txt", "one\n" * 1000)
        with mock.patch.object(C, "large_mb", return_value=0.001):
            for preset, change in ((("core.safecrlf", "true"), ("core.eol", "crlf")), (("core.eol", "crlf"), ("core.safecrlf", "true"))):
                C.git("config", "--unset", change[0])
                C.git("config", *preset)
                token = C.changes()["token"]
                C.git("config", *change)
                self.assertIn("Load the page again", C.do_commit(["lf.txt"], "m", token=token).get("error", ""), change)

    def test_a_preview_writes_nothing_into_the_repository(self):
        self.write("u.txt", "only looked at\n")
        C.changes()
        self.assertIn("+only looked at", C.diff_of("u.txt")[0])
        self.assertNotEqual(C.git("cat-file", "-e", C.out("hash-object", "u.txt"))[0], 0)

    def test_a_tag_named_like_the_branch_changes_nothing(self):
        C.git("tag", "main")
        self.write("a.txt", "new\n")
        r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual((C.changes()["branch"], C.out("show", "refs/heads/main:a.txt")), ("main", "new"))
        C.git("update-ref", "refs/remotes/origin/main", "HEAD~1")
        C.git("remote", "add", "origin", "/nonexistent"); C.git("config", "branch.main.remote", "origin"); C.git("config", "branch.main.merge", "refs/heads/main")
        ps = C.push_state()
        self.assertEqual((ps["branch"], ps["error"], ps["upstream"], ps["ahead"]), ("main", None, "origin/main", 1))

    def test_the_preview_is_what_git_stores_whatever_the_attributes_say(self):
        self.write(".gitattributes", "enc*.txt working-tree-encoding=IBM500\ncr*.txt text eol=crlf\n")
        C.git("add", ".gitattributes"); C.git("commit", "-q", "-m", "attributes")
        for new in ("", "2"):   # untracked, then tracked
            for p, text in ((f"enc{new}.txt", "SNEAKED\n".encode("cp500")), (f"cr{new}.txt", b"one\r\ntwo\r\n")):
                with open(os.path.join(C.ROOT, p), "wb") as f:
                    f.write(text)
            if new:
                C.git("add", "."); C.git("commit", "-q", "-m", "tracked")
                for p, text in (("enc2.txt", "SEEN\n".encode("cp500")), ("cr2.txt", b"one\r\nTWO\r\n")):
                    with open(os.path.join(C.ROOT, p), "wb") as f:
                        f.write(text)
            shown = {p: C.diff_of(p)[0] for p in (f"enc{new}.txt", f"cr{new}.txt")}
            r = C.do_commit(list(shown), "m", token=C.changes()["token"])
            self.assertTrue(r.get("ok"), r)
            for p, text in shown.items():
                stored = C.git("show", "HEAD:" + p)[1].decode()
                self.assertNotIn("\r", text)
                self.assertIn("".join("+" + ln for ln in stored.splitlines(True)[-1:]), text)
            self.assertEqual(C.git("show", f"HEAD:enc{new}.txt")[1], b"SEEN\n" if new else b"SNEAKED\n")

    # What the page shows of a path is what is committed for it.
    def test_the_preview_on_an_unborn_branch_is_the_working_copy(self):
        C.git("update-ref", "-d", "HEAD")   # the three files stay staged
        self.write("a.txt", "different\n")
        text = C.diff_of("a.txt")[0]
        self.assertIn("+different", text); self.assertNotIn("+one", text)
        r = C.do_commit(["a.txt"], "m", "leave", token=C.changes()["token"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(C.out("show", "HEAD:a.txt"), "different")

    def test_a_partly_staged_file_taken_in_as_staged_is_shown_staged(self):
        self.write("a.txt", "staged\n"); C.git("add", "a.txt"); self.write("a.txt", "working\n")
        text = C.diff_of("a.txt", staged=True)[0]
        self.assertIn("+staged", text); self.assertNotIn("+working", text)
        self.assertIn("working copy differs", text)
        self.assertIn("+working", C.diff_of("a.txt")[0])
        self.write("x.sh", "echo more\n")
        r = C.do_commit(["x.sh"], "m", "include", token=C.changes()["token"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(C.out("show", "HEAD:a.txt"), "staged")

    def test_an_intent_to_add_entry_is_not_staged(self):
        C.git("update-ref", "-d", "HEAD"); C.git("rm", "-q", "-r", "--cached", ".")
        self.write("intent", "content\n"); C.git("add", "-N", "intent")
        ch = C.changes()
        self.assertEqual(ch["staged"], [])
        r = C.do_commit(["a.txt"], "m", "include", token=ch["token"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(C.out("ls-tree", "--name-only", "HEAD"), "a.txt")

    def test_a_message_a_hook_changed_is_shown_as_it_became(self):
        self.write("a.txt", "new\n")
        r = C.do_commit(["a.txt"], "wanted", token=C.changes()["token"])
        self.assertTrue(r.get("ok"), r)
        self.assertIsNone(r.get("message"))
        self.hook("commit-msg", "#!/bin/sh\necho CHANGED > \"$1\"\n")
        self.write("a.txt", "newer\n")
        r = C.do_commit(["a.txt"], "wanted", token=C.changes()["token"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(r.get("message"), "CHANGED")
        os.remove(os.path.join(self.hooks, "commit-msg"))
        self.hook("prepare-commit-msg", "#!/bin/sh\nprintf '\\nSigned-off-by: T <t@example.org>\\n' >> \"$1\"\n")
        self.write("a.txt", "newest\n")
        r = C.do_commit(["a.txt"], "wanted", token=C.changes()["token"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(r.get("message"), "wanted\n\nSigned-off-by: T <t@example.org>")

    def test_each_commit_has_an_index_of_its_own(self):
        seen = os.path.join(self.hooks, "seen")
        self.hook("pre-commit", f"#!/bin/sh\necho \"$GIT_INDEX_FILE\" >> {seen}\n")
        for text in ("new\n", "newer\n"):
            self.write("a.txt", text)
            self.assertTrue(C.do_commit(["a.txt"], "m", token=C.changes()["token"]).get("ok"))
        used = open(seen).read().split()
        self.assertEqual(len(set(used)), 2)
        self.assertFalse(any(os.path.exists(p) for p in used))

    def test_a_page_of_another_branch_commits_nothing(self):
        self.write("a.txt", "new\n")
        token = C.changes()["token"]
        C.git("checkout", "-q", "-b", "other")   # the same commit, another branch
        self.assertIn("Load the page again", C.do_commit(["a.txt"], "m", token=token).get("error", ""))
        self.assertEqual(C.out("rev-list", "--count", "--all"), "1")

    def test_included_staged_changes_are_the_ones_the_page_saw(self):
        self.write("x.sh", "seen\n"); C.git("add", "x.sh")
        self.write("a.txt", "new\n")
        token, changes = C.changes()["token"], C.changes

        def late(*a, **kw):
            ch = changes(*a, **kw)
            self.write("x.sh", "staged later\n"); C.git("add", "x.sh")
            return ch
        with mock.patch.object(C, "changes", late):
            r = C.do_commit(["a.txt"], "m", "include", token=token)
        self.assertIn("could not follow it for x.sh", r.get("error", ""))
        self.assertEqual((C.out("show", "HEAD:x.sh"), C.out("show", ":x.sh")), ("seen", "staged later"))

    def test_hooks_get_the_identity_and_not_the_keys(self):
        self.write("a.txt", "new\n")
        self.hook("pre-commit", '#!/bin/sh\ntest -n "$GIT_AUTHOR_EMAIL" && test -z "$METACENTRUM_API_KEY$CLAUDE_X$LAB_DEV"\n')
        with mock.patch.dict(os.environ, {"METACENTRUM_API_KEY": "k", "CLAUDE_X": "x", "LAB_DEV": "1"}):
            r = C.do_commit(["a.txt"], "m", token=C.changes()["token"])
        self.assertTrue(r.get("ok"), r)

    def test_a_deletion_staged_with_the_file_on_disk_is_refused(self):
        C.git("rm", "-q", "--cached", "d.txt")
        r = C.do_commit(["d.txt"], "m", token=C.changes()["token"])
        self.assertIn("staged as deleted and are also on disk", r.get("error", ""))
        self.assertEqual(C.out("rev-list", "--count", "HEAD"), "1")

    def test_a_link_is_read_once_and_a_large_file_by_its_bytes(self):
        os.symlink("a.txt", os.path.join(C.ROOT, "ln")); self.write("big.txt", "x" * 3000)
        readlink, calls = os.readlink, []
        with mock.patch.object(C.os, "readlink", lambda p: calls.append(p) or readlink(p)), mock.patch.object(C, "large_mb", return_value=0.001):
            token = C.changes()["token"]
            calls.clear()
            r = C.do_commit(["ln", "big.txt"], "m", token=token)
        self.assertTrue(r.get("ok"), r)
        self.assertEqual([p for p in calls if p.endswith("ln")], [os.path.join(C.ROOT, "ln")])
        self.assertEqual((C.out("show", "HEAD:ln"), C.out("show", "HEAD:big.txt")), ("a.txt", "x" * 3000))

    def test_daily_tick_during_propose_keeps_the_proposal(self):
        load, calls, t = C.load, [], []

        def slow_load():
            calls.append(1)
            d = load()
            if len(calls) == 2:   # the daily tick has read the state; a proposal is written now
                t.append(threading.Thread(target=C.propose, args=("Proposed\n",)))
                t[0].start(); t[0].join(2)
            return d
        with mock.patch.object(C, "load", slow_load), mock.patch.object(C, "evening", return_value=(0, 0)), mock.patch.object(C, "changed_today", return_value=[]):
            C.daily_tick()
            t[0].join(30)
        self.assertEqual(C.load()["proposal"]["message"], "Proposed\n")
        self.assertTrue(C.load().get("daily"))


if __name__ == "__main__":
    unittest.main()
