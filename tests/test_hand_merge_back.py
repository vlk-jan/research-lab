"""Tests of how the edits of a Hand that worked in its own checkout reach the project (worktrees.merge_back, server.job_close).

    python3 -m unittest discover -s tests -p 'test_hand_merge_back.py'        (no model is called)
"""
import json
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

import test_worktrees as tw
from test_run_log import server
import rules  # noqa: E402
import worktrees  # noqa: E402

LONG = "".join(f"line {n}\n" for n in range(1, 31))


def read(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return f.read()


def write(text, *path):
    os.makedirs(os.path.dirname(os.path.join(*path)), exist_ok=True)
    with open(os.path.join(*path), "w", encoding="utf-8") as f:
        f.write(text)


class Stop(BaseException):
    """The Lab is killed here."""


class MergeBack(unittest.TestCase):
    _write_cfg = tw.WorktreeWiringTests._write_cfg

    def setUp(self):
        tw.WorktreeWiringTests.setUp(self)
        self.root = os.path.realpath(self.root)
        self.enterContext(mock.patch.multiple(server, ROOT=self.root, LABREL="lab", OWN=(self.root,)))
        self.enterContext(mock.patch.object(server, "arch_wake"))
        self._write_cfg({"project": "WTTest", "hand_worktrees": True})
        write(LONG, self.root, "long.txt")
        write("old\n", self.root, "docs", "gone.md")
        write("rules\n", self.root, "CLAUDE.md")
        write("lab/state/\n__pycache__/\n*.out\n", self.root, ".gitignore")
        tw._git(self.root, "add", "-A")
        tw._git(self.root, "commit", "-m", "more files")
        self.item = dict(id="j0000100", kind="job", who="worker", name="edit", status="running", started=time.time())
        self.path = server.hand_worktree_prepare(self.item)
        rules.change(lambda items: items.append(dict(self.item)))

    def merge(self, **kw):
        return worktrees.merge_back(self.root, self.item["id"], server.hand_edit_refusal, **kw)

    def close(self, item=None, **result):
        out = os.path.join(self.jobs_dir, self.item["id"] + ".jsonl")
        write(json.dumps({"type": "result", "subtype": "success", "result": "did it", **result}) + "\n", out)
        server.job_close(item or self.item, out, False, None)
        return next(i for i in rules.load() if i["id"] == self.item["id"]), read(self.jobs_dir, self.item["id"] + ".md")

    def tree(self):
        """Every file of the project outside .git and the Lab's state, with its text."""
        out = {}
        for folder, folders, names in os.walk(self.root):
            folders[:] = [x for x in folders if x not in (".git", ".lab-work", "state")]
            for n in names:
                with open(os.path.join(folder, n), "rb") as f:
                    out[os.path.relpath(f.name, self.root)] = f.read()
        return out


class Closing(MergeBack):
    """What happens as a job ends."""
    def test_edits_reach_the_project_uncommitted_and_the_checkout_goes(self):
        write("x = 2\n", self.path, "code.py")
        write("new\n", self.path, "docs", "deep", "new.md")
        os.remove(os.path.join(self.path, "docs", "gone.md"))
        os.chmod(os.path.join(self.path, "README.md"), 0o755)
        head, index = tw._git(self.root, "rev-parse", "HEAD"), tw._git(self.root, "ls-files", "-s")
        rec, report = self.close()
        self.assertEqual((read(self.root, "code.py"), read(self.root, "docs", "deep", "new.md")), ("x = 2\n", "new\n"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "docs", "gone.md")))
        self.assertTrue(os.access(os.path.join(self.root, "README.md"), os.X_OK))
        self.assertEqual((tw._git(self.root, "rev-parse", "HEAD"), tw._git(self.root, "ls-files", "-s")), (head, index))   # the owner commits
        self.assertFalse(os.path.exists(self.path))
        self.assertTrue(rec["worktree_removed"] and rec["worktree_merge"]["merged"])
        self.assertIn("They are not committed: README.md, code.py, docs/deep/new.md, docs/gone.md.", report)
        self.assertEqual([x for x in server.needs_view() if x["key"].startswith("m|")], [])

    def test_a_conflict_changes_nothing_and_the_owner_is_told_how_to_apply_it(self):
        write(LONG.replace("line 5\n", "line five\n").replace("line 25\n", "line 25, the Hand\n"), self.path, "long.txt")
        write("x = 2\n", self.path, "code.py")
        write(LONG.replace("line 25\n", "line 25, the owner\n"), self.root, "long.txt")
        before = self.tree()
        rec, report = self.close()
        self.assertEqual(self.tree(), before)
        self.assertEqual(read(self.path, "code.py"), "x = 2\n")
        self.assertFalse(rec["worktree_removed"] or rec["worktree_merge"]["merged"])
        for said in (self.path, "does not apply cleanly", "long.txt", rec["worktree_merge"]["command"]):
            self.assertIn(said, report)
        need = next(x for x in server.needs_view() if x["key"] == "m|" + self.item["id"])
        self.assertEqual(need["link"], "/run/" + self.item["id"])
        self.assertIn("does not apply cleanly", need["what"])
        subprocess.run(rec["worktree_merge"]["command"], shell=True, capture_output=True)   # what the owner is told to run
        self.assertEqual(read(self.root, "code.py"), "x = 2\n")
        self.assertEqual(read(self.root, "long.txt"), LONG.replace("line 5\n", "line five\n").replace("line 25\n", "line 25, the owner\n"))
        self.assertIn("line 25, the Hand", read(self.root, "long.txt.rej"))
        worktrees.remove(self.root, self.item["id"], force=True)
        self.assertEqual([x for x in server.needs_view() if x["key"].startswith("m|")], [])

    def test_a_protected_file_in_the_diff_holds_all_of_it(self):
        for name in ("CLAUDE.md", "docs/AGENTS.md", ".claude/settings.json", "sub/.claude/skills/x/SKILL.md", ".mcp.json", "lab/lab.json", "lab/cast.json", "lab/tools/work.py",
                     "lab/pages/guide/briefs/hand.md", "lab/schedules.json", ".venv/bin/python", ".lab-work/other/code.py", ".LAB-WORK/other/code.py", "claude.md"):
            with self.subTest(name=name):
                write("changed by a Hand\n", self.path, name)
                write("x = 2\n", self.path, "code.py")
                before = self.tree()
                got = self.merge()
                self.assertFalse(got["merged"])
                self.assertIn(name.casefold(), got["why"].casefold())   # on a volume that ignores letter case it is CLAUDE.md
                self.assertEqual(self.tree(), before)
                tw._git(self.path, "clean", "-fdq"); tw._git(self.path, "checkout", "-q", "--", ".")
        os.remove(os.path.join(self.path, "CLAUDE.md"))
        rec, report = self.close()
        self.assertEqual(read(self.root, "CLAUDE.md"), "rules\n")
        self.assertIn("CLAUDE.md is a standing instruction of the Lab", report)
        self.assertTrue(os.path.isdir(self.path))

    def test_ignored_files_and_commits_keep_the_checkout(self):
        write("x = 2\n", self.path, "code.py")
        write("numbers\n", self.path, "run.out")
        rec, report = self.close()
        self.assertEqual(read(self.root, "code.py"), "x = 2\n")
        self.assertFalse(os.path.exists(os.path.join(self.root, "run.out")))
        self.assertEqual(read(self.path, "run.out"), "numbers\n")
        self.assertIn("were not brought over: run.out", report)
        os.remove(os.path.join(self.path, "run.out"))
        self.assertEqual(server.worktrees_reconcile()["removed"], [self.item["id"]])   # the project has the rest

    def test_committed_edits_are_brought_back_too(self):
        write("x = 2\n", self.path, "code.py")
        tw._git(self.path, "commit", "-qam", "A commit in the checkout")
        write("more\n", self.path, "README.md")
        rec, report = self.close()
        self.assertEqual((read(self.root, "code.py"), read(self.root, "README.md")), ("x = 2\n", "more\n"))
        self.assertTrue(os.path.isdir(self.path))   # its commit is nowhere else
        self.assertIn("The checkout is kept at", report)

    def test_only_a_finished_job_with_the_setting_on(self):
        write("x = 2\n", self.path, "code.py")
        rec, report = self.close(is_error=True, result="broke")
        self.assertEqual(rec["status"], "failed")
        self.assertIn("the job did not finish (failed)", report)
        self.assertEqual(read(self.root, "code.py"), "x = 1\n")
        self._write_cfg({"project": "WTTest"})
        rec, report = self.close()
        self.assertIn("hand_worktrees is off", report)
        self.assertEqual(read(self.root, "code.py"), "x = 1\n")
        subprocess.run(rec["worktree_merge"]["command"], shell=True, check=True, capture_output=True)
        self.assertEqual(read(self.root, "code.py"), "x = 2\n")

    def test_closing_again_after_a_stop_at_any_step(self):
        write("x = 2\n", self.path, "code.py")
        write("new\n", self.path, "new.md")
        for target, name, there in ((worktrees, "remove", True), (server.joblib, "report_file", False)):   # before the checkout goes, and after
            with mock.patch.object(target, name, side_effect=Stop), self.assertRaises(Stop):
                self.close()
            self.assertEqual(os.path.isdir(self.path), there)
        rec, report = self.close(next(i for i in rules.load() if i["id"] == self.item["id"]))   # as the next server takes it up
        self.assertEqual(rec["status"], "done")
        self.assertTrue(rec["worktree_merge"]["merged"] and rec["worktree_removed"], report)
        self.assertNotIn("could not verify", report)
        self.assertEqual((read(self.root, "code.py"), read(self.root, "new.md")), ("x = 2\n", "new\n"))


class Merging(MergeBack):
    """worktrees.merge_back on its own."""
    def test_edits_of_both_in_one_file_are_kept(self):
        write(LONG.replace("line 5\n", "line five\n"), self.path, "long.txt")
        write(LONG.replace("line 25\n", "the owner's\n"), self.root, "long.txt")
        os.chmod(os.path.join(self.root, "long.txt"), 0o600)
        self.assertTrue(self.merge()["merged"])
        self.assertEqual(read(self.root, "long.txt"), LONG.replace("line 5\n", "line five\n").replace("line 25\n", "the owner's\n"))
        self.assertEqual(os.stat(os.path.join(self.root, "long.txt")).st_mode & 0o777, 0o600)

    def test_a_change_of_the_executable_bit_opens_a_file_to_nobody(self):
        full = os.path.join(self.root, "code.py")
        for n, (old, hand, new) in enumerate(((0o600, 0o755, 0o700), (0o640, 0o755, 0o750), (0o664, 0o755, 0o775), (0o700, 0o644, 0o600), (0o750, 0o644, 0o640), (0o711, 0o644, 0o600))):
            with self.subTest(old=oct(old)):
                write("x = 1\n", self.root, "code.py")
                os.chmod(full, 0o755 if old & 0o100 else 0o644)
                tw._git(self.root, "add", "code.py"); tw._git(self.root, "commit", "-q", "--allow-empty", "-m", "mode")
                os.chmod(full, old)
                path = worktrees.create(self.root, f"mode-{n}")["path"]
                write("x = 2\n", path, "code.py")
                os.chmod(os.path.join(path, "code.py"), hand)
                self.assertTrue(worktrees.merge_back(self.root, f"mode-{n}", server.hand_edit_refusal)["merged"])
                self.assertEqual((read(full), oct(os.stat(full).st_mode & 0o777)), ("x = 2\n", oct(new)))

    def test_a_new_file_never_replaces_one_that_git_does_not_track(self):
        for name in ("notes.txt", "kept.out"):   # untracked and ignored in the project
            write("the owner's\n", self.root, name)
        write("the Hand's\n", self.path, "notes.txt")
        self.assertFalse(self.merge()["merged"])
        os.remove(os.path.join(self.path, "notes.txt"))
        write("the Hand's\n", self.path, "kept.out")
        tw._git(self.path, "add", "-f", "kept.out"); tw._git(self.path, "commit", "-qm", "An ignored file")
        self.assertFalse(self.merge()["merged"])
        self.assertEqual((read(self.root, "notes.txt"), read(self.root, "kept.out")), ("the owner's\n",) * 2)

    def test_a_deletion_of_a_file_the_owner_edited_is_a_conflict(self):
        os.remove(os.path.join(self.path, "code.py"))
        write("x = 3\n", self.root, "code.py")
        self.assertFalse(self.merge()["merged"])
        self.assertEqual(read(self.root, "code.py"), "x = 3\n")

    def test_what_the_project_already_has_is_no_conflict(self):
        for top in (self.path, self.root):
            write("x = 2\n", top, "code.py")
            write("same\n", top, "same.txt")
        write("more\n", self.path, "README.md")
        self.assertTrue(self.merge()["merged"])
        self.assertEqual((read(self.root, "code.py"), read(self.root, "README.md")), ("x = 2\n", "more\n"))

    def test_binary_files_and_odd_names(self):
        for name in ("a b.bin", ":(top)x", "-n", "tab\there", "žluťoučký.bin"):
            with open(os.path.join(self.path, name), "wb") as f:
                f.write(bytes(range(256)))
        self.assertTrue(self.merge()["merged"])
        for name in ("a b.bin", ":(top)x", "-n", "tab\there", "žluťoučký.bin"):
            with open(os.path.join(self.root, name), "rb") as f:
                self.assertEqual(f.read(), bytes(range(256)))

    def test_links_and_nested_repositories_stay(self):
        outside = os.path.join(self.tmp.name, "outside")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(self.path, "way"))
        self.assertIn("way is a link", self.merge()["why"])
        os.remove(os.path.join(self.path, "way"))
        write("x\n", self.path, "inner", "a")
        tw._git(os.path.join(self.path, "inner"), "init", "-q"); tw._git(os.path.join(self.path, "inner"), "add", "a"); tw._git(os.path.join(self.path, "inner"), "commit", "-qm", "inner")
        self.assertIn("inner is a link or a repository", self.merge()["why"])
        self.assertFalse(os.path.lexists(os.path.join(self.root, "way")) or os.path.lexists(os.path.join(self.root, "inner")))

    def test_a_repository_that_only_the_project_has_is_left_alone(self):
        write("x = 2\n", self.path, "code.py")
        write("new\n", self.path, "sub", "deep", "new.txt")
        for kind in ("folder", "file"):   # a repository; a linked checkout or a submodule
            for ignored in ("", "sub/\n"):
                with self.subTest(kind=kind, ignored=ignored):
                    shutil.rmtree(os.path.join(self.root, "sub"), ignore_errors=True)
                    write(ignored, self.root, ".gitignore")
                    write("x = 1\n", self.root, "code.py")
                    write("x\n", self.root, "sub", "deep", "there.txt")   # the nearest folder has no .git of its own
                    write("gitdir: /elsewhere\n", self.root, "sub", *((".git", "HEAD") if kind == "folder" else (".git",)))
                    before = self.tree()
                    got = self.merge()
                    self.assertEqual((got["merged"], self.tree()), (False, before))
                    self.assertIn("sub/deep/new.txt is in a Git repository of its own", got["why"])

    def test_a_folder_that_is_a_link_or_a_file_in_the_project(self):
        outside = os.path.join(self.tmp.name, "outside")
        os.makedirs(outside)
        write("new\n", self.path, "results", "new.md")
        os.symlink(outside, os.path.join(self.root, "results"))
        self.assertIn("results/new.md", self.merge()["why"])
        self.assertEqual(os.listdir(outside), [])
        os.remove(os.path.join(self.root, "results"))
        write("a file\n", self.root, "results")
        self.assertIn("results/new.md", self.merge()["why"])
        self.assertEqual(read(self.root, "results"), "a file\n")
        os.remove(os.path.join(self.root, "results"))
        os.makedirs(os.path.join(self.root, "results", "new.md"))
        self.assertIn("does not fit", self.merge()["why"])

    def test_a_file_taken_out_of_git_is_not_deleted_in_the_project(self):
        tw._git(self.path, "rm", "-q", "--cached", "code.py")
        write("code.py\n", self.path, ".gitignore")
        tw._git(self.path, "add", ".gitignore"); tw._git(self.path, "commit", "-qm", "Untrack it")
        self.assertIn("taken out of Git", self.merge()["why"])
        self.assertEqual(read(self.root, "code.py"), "x = 1\n")

    def hide(self, flag):
        """The only edit of the checkout, one that its own index hides."""
        tw._git(self.path, "update-index", flag, "code.py")
        write("x = 2\n", self.path, "code.py")
        self.assertEqual(tw._git(self.path, "status", "--porcelain"), "")

    def test_an_edit_hidden_from_git_status_is_seen(self, flag="--assume-unchanged"):
        self.hide(flag)
        rec, report = self.close()
        self.assertEqual(read(self.root, "code.py"), "x = 2\n")
        self.assertEqual((rec["worktree_diff"]["changed_paths"], rec["worktree_merge"]["paths"]), (["code.py"], ["code.py"]))
        self.assertIn("code.py", rec["worktree_diff"]["stat"])
        self.assertIn("They are not committed: code.py.", report)
        self.assertTrue(rec["worktree_removed"])

    def test_an_edit_hidden_as_outside_the_checkout_is_seen(self):
        self.test_an_edit_hidden_from_git_status_is_seen("--skip-worktree")

    def test_a_hidden_edit_that_is_not_brought_back_keeps_the_checkout(self):
        self._write_cfg({"project": "WTTest"})
        for flag in ("--assume-unchanged", "--skip-worktree"):
            with self.subTest(flag=flag):
                self.hide(flag)
                self.assertTrue(worktrees.list_active(self.root)[0]["dirty"])
                with self.assertRaises(RuntimeError):
                    worktrees.remove(self.root, self.item["id"])
                self.assertEqual(worktrees.cleanup_stale(self.root, ())["kept_dirty"], [self.item["id"]])
                rec, report = self.close()
                self.assertIn("hand_worktrees is off", report)
                self.assertEqual((read(self.path, "code.py"), read(self.root, "code.py")), ("x = 2\n", "x = 1\n"))
                tw._git(self.path, "update-index", flag.replace("--", "--no-"), "code.py"); tw._git(self.path, "checkout", "-q", "--", "code.py")

    def test_what_only_the_index_of_the_checkout_holds_keeps_it(self):
        write("x = 2\n", self.path, "code.py")
        tw._git(self.path, "add", "code.py")
        write("x = 1\n", self.path, "code.py")
        self.assertTrue(worktrees.diff_summary(self.path)["dirty"])
        write("more\n", self.path, "README.md")
        rec, report = self.close()
        self.assertEqual(read(self.root, "README.md"), "more\n")
        self.assertFalse(rec["worktree_removed"])
        self.assertEqual(tw._git(self.path, "show", ":code.py"), "x = 2")

    def test_force_staged_ignored_file_keeps_the_checkout(self):
        write("numbers\n", self.path, "run.out")   # ignored, and staged by force: no status calls it ignored
        tw._git(self.path, "add", "-f", "run.out")
        write("more\n", self.path, "README.md")
        rec, report = self.close()
        self.assertEqual(read(self.root, "README.md"), "more\n")
        self.assertEqual(read(self.path, "run.out"), "numbers\n")
        self.assertIn("were not brought over: run.out", report)

    def test_a_sparse_checkout_without_edits_is_clean(self):
        tw._git(self.path, "sparse-checkout", "set", "lab")
        self.assertFalse(os.path.exists(os.path.join(self.path, "docs")))
        self.assertFalse(worktrees.diff_summary(self.path)["dirty"])
        self.assertFalse(worktrees.list_active(self.root)[0]["dirty"])

    def interrupt(self, n):
        """A merge-back that is stopped before it puts the n-th file in its place."""
        real, left = worktrees._put, [n]

        def put(*args):
            left[0] -= 1
            if left[0] == 0:
                raise Stop()
            return real(*args)
        with mock.patch.object(worktrees, "_put", put), self.assertRaises(Stop):
            self.merge()

    def edits(self):
        write("x = 2\n", self.path, "code.py")
        write(LONG.replace("line 5\n", "line five\n"), self.path, "long.txt")
        write("new\n", self.path, "new.md")
        write(LONG.replace("line 25\n", "the owner's\n"), self.root, "long.txt")

    def test_an_interrupted_merge_back_goes_on_and_a_replay_changes_nothing(self):
        self.edits()
        for n in (1, 2, 2):   # stopped before code.py, then before long.txt, then before new.md
            self.interrupt(n)
        self.assertEqual(read(self.root, "code.py"), "x = 2\n")
        self.assertFalse(os.path.exists(os.path.join(self.root, "new.md")))
        self.assertTrue(self.merge(hold="the job did not finish")["merged"])   # one that has begun is finished
        want = self.tree()
        self.assertEqual(want["long.txt"].decode(), LONG.replace("line 5\n", "line five\n").replace("line 25\n", "the owner's\n"))
        self.assertEqual(want["new.md"], b"new\n")
        self.assertTrue(self.merge()["merged"])
        self.assertEqual(self.tree(), want)
        write("x = 3, the owner's, later\n", self.root, "code.py")
        self.assertTrue(self.merge()["merged"])   # a replay does not undo what came after
        self.assertEqual(read(self.root, "code.py"), "x = 3, the owner's, later\n")
        self.assertTrue(worktrees.remove(self.root, self.item["id"]))

    def test_an_interrupted_merge_back_stops_where_the_project_changed_since(self):
        self.edits()
        self.interrupt(2)
        write("the owner's own\n", self.root, "new.md")
        before = self.tree()
        rec, report = self.close()
        self.assertEqual(self.tree(), before)
        self.assertEqual(rec["worktree_merge"]["done"], ["code.py"])
        self.assertIn("new.md changed in the project since", report)
        self.assertIn("already changed: code.py", report)
        self.assertNotIn(":(literal)code.py", rec["worktree_merge"]["command"])
        self.assertTrue(os.path.isdir(self.path))

    def while_it_works(self, act):
        """A merge-back with `act` done after it read the project's files and before it changes the first one."""
        real = worktrees._git_bytes

        def git(cwd, *args, **kw):
            if args[0] == "checkout-index":
                act()
            return real(cwd, *args, **kw)
        with mock.patch.object(worktrees, "_git_bytes", git):
            return self.merge()

    def test_a_save_of_the_owner_while_it_works_is_kept(self):
        write("x = 2\n", self.path, "code.py")
        write("new\n", self.path, "new.md")
        write("more\n", self.path, "README.md")
        os.remove(os.path.join(self.path, "docs", "gone.md"))
        before = self.tree()
        for name in ("code.py", "new.md", "docs/gone.md"):   # one the Hand edited, wrote and deleted
            with self.subTest(name=name):
                got = self.while_it_works(lambda: write("x = 9\n", self.root, name))
                self.assertFalse(got["merged"])
                self.assertIn(name + " changed in the project", got["why"])
                self.assertEqual((got["done"], self.tree()), ([], dict(before, **{name: b"x = 9\n"})))
                if name in before:
                    write(before[name].decode(), self.root, name)
                else:
                    os.remove(os.path.join(self.root, name))
        self.assertTrue(self.merge()["merged"])   # nothing was changed, so it can begin anew

    def test_a_save_of_the_owner_after_the_first_file_stops_the_rest(self):
        self.edits()
        real = os.replace

        def replace(a, b, **kw):
            real(a, b, **kw)
            if "lab-merge-" in a:
                write("the owner's own\n", self.root, "long.txt")
        with mock.patch.object(worktrees.os, "replace", replace):
            got = self.merge()
        self.assertEqual((got["merged"], got["done"]), (False, ["code.py"]))
        self.assertIn("long.txt changed in the project", got["why"])
        self.assertEqual(read(self.root, "long.txt"), "the owner's own\n")
        self.assertFalse(os.path.exists(os.path.join(self.root, "new.md")))

    def test_a_folder_that_becomes_a_link_while_it_works(self):
        write("x = 2\n", self.path, "code.py")
        write("new\n", self.path, "docs", "new.md")
        outside = os.path.join(self.tmp.name, "outside")

        def act():
            os.rename(os.path.join(self.root, "docs"), outside)
            os.symlink(outside, os.path.join(self.root, "docs"))
        got = self.while_it_works(act)
        self.assertIn("docs/new.md", got["why"])
        self.assertEqual((got["merged"], got["done"], os.listdir(outside)), (False, [], ["gone.md"]))
        self.assertEqual(read(self.root, "code.py"), "x = 1\n")

    def test_an_edit_after_the_merge_back_keeps_the_checkout(self):
        write("x = 2\n", self.path, "code.py")
        self.assertTrue(self.merge()["merged"])
        write("x = 4\n", self.path, "code.py")
        with self.assertRaises(RuntimeError):
            worktrees.remove(self.root, self.item["id"])
        self.assertEqual(server.worktrees_reconcile()["kept_active"], [self.item["id"]])


if __name__ == "__main__":
    unittest.main()
