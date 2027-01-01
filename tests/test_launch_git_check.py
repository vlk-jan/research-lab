"""Tests of what the approval box says about git: the uncommitted files a launch names, and the commits not pushed.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no model is called)

The Lab and the helpers are those of test_judge_first.py; git is asked in a repository of this module's own, so that
nothing is committed in the project the other modules share.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # a sibling test module, whichever way the tests are run
import test_judge_first as J  # noqa: E402

sys.path.insert(0, os.path.join(J.APP, "app"))
import server  # noqa: E402

C = server.commitlib
SHORT = os.path.dirname(J.PAGE) + "/short.md"
SETUP = re.sub(r"request: \w+", "request: clx", J.SETUP)


class GitCheck(J.Base):
    def setUp(self):
        super().setUp()
        tmp = tempfile.mkdtemp(prefix="lab-test-git-"); self.addCleanup(shutil.rmtree, tmp, True)
        self.repo = os.path.join(tmp, "proj")
        state = os.path.join(J.LAB, "state", "commit-git-check.json")   # written only inside the project
        for f in (state, state + ".lock"):
            self.addCleanup(lambda f=f: os.path.exists(f) and os.remove(f))
        for p in (mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}),   # no real claude
                  mock.patch.object(C, "ROOT", self.repo), mock.patch.object(C, "FILE", state), mock.patch.object(C, "came_up")):
            p.start(); self.addCleanup(p.stop)
        subprocess.run(["git", "init", "-q", "--bare", os.path.join(tmp, "remote.git")], check=True)
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        for f in ("run.py", "lib/util.py", "other.txt"):
            self.write(f, "x = 1\n")
        self.commit()
        self.git("remote", "add", "origin", os.path.join(tmp, "remote.git"))
        self.git("push", "-q", "-u", "origin", "HEAD")

    def git(self, *a):
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.org", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *a],
                       check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A"); self.git("commit", "-q", "-m", "x")

    def write(self, rel, text="x = 2\n"):
        os.makedirs(os.path.dirname(os.path.join(self.repo, rel)), exist_ok=True)
        with open(os.path.join(self.repo, rel), "w") as f:
            f.write(text)

    def offer(self, where="local", argv=("echo", "run"), setup=SETUP):
        J.write_page(setup=setup)
        J.ready(where, argv=argv)
        J.judge("may launch")
        J.X.settle(J.NAME)

    def box(self, *a, **kw):
        self.offer(*a, **kw)
        h = "".join(server.exp_header(J.NAME))
        self.assertIn('id="exp-approve"', h)
        return h

    def note(self, h):
        return h[h.index('<div class="exp-git">'):h.index('id="exp-approve"')]

    def test_a_changed_script_of_the_setup_is_listed(self):
        self.write("run.py")
        h = self.box()
        self.assertIn("<li>run.py</li>", self.note(h))
        self.assertIn('href="/commit"', self.note(h))
        self.assertIn(">Approve and start anyway</button>", h)
        self.assertNotIn("not pushed", h)
        self.assertIn(">Approve anyway: it may launch</button>", self.box(argv=()))

    def test_only_bars_and_setup_typeset_math_in_approval(self):
        h = self.box(setup=SETUP + r" (precision \(x^2\))")
        box = h.split('<div class="exp-ask">', 1)[1]
        self.assertIn('<h4>Bars</h4><div class="exp-shown" data-math>', box)
        self.assertIn('<h4>Setup</h4><div class="exp-shown" data-math>', box)
        self.assertIn(r"\(x^2\)", box)
        self.assertIn('<pre class="exp-cmd">echo run</pre>', box)
        visible = box.split('<details class="small">', 1)[0]
        self.assertEqual(visible.count("data-math"), 2)
        for text in ('id="exp-approve"', "up to three relaunches", "Imported files and shell expansions"):
            self.assertIn(text, visible)

    def test_rci_approval_describes_the_local_snapshot(self):
        self.write("run.py")
        self.commit()
        self.write("run.py", "print(3)")
        h = self.box("rci", ["rci", "submit", "run.py"])
        self.assertIn("RCI snapshots the working tree", h)
        self.assertIn("Git-ignored inputs", h)
        self.assertIn("<li>run.py</li>", self.note(h))
        self.assertNotIn("uses what is pushed", h)
        self.assertNotIn("Only files named directly", h)

    def test_a_clean_tree_shows_nothing(self):
        h = self.box()
        self.assertNotIn("exp-git", h)
        self.assertNotIn("Commit first", h)
        self.assertIn(">I approve the bars and the cost: start it</button>", h)
        self.assertNotIn("exp-git", self.box("clx"))   # pushed, so nothing to say for a run elsewhere either

    def test_a_file_nothing_names_is_only_counted(self):
        self.write("other.txt")
        n = self.note(self.box())
        self.assertIn("1 other changed file ", n)
        self.assertNotIn("other.txt", n)

    def test_fragments_of_command_words_are_only_counted(self):
        for name in ("py", "run", "un.py", "run.py", "nested/run.py"):
            self.write(name)
        r = C.launch_check("python scripts/run.py", False)
        self.assertEqual((sorted(r["files"]), r["others"]), (["nested/run.py", "run.py"], 3))

    def test_a_long_list_is_cut_and_the_rest_counted(self):
        for i in range(23):
            self.write(f"d{i}/run.py")
        n = self.note(self.box())
        self.assertEqual(n.count("<li>"), 20)
        self.assertIn("and 3 other changed files ", n)

    def test_the_script_a_command_names_comes_before_others_of_its_name(self):
        for i in range(24):
            self.write(f"a{i:02}/run.py")
        self.write("z/run.py")
        for i in range(24):
            self.write(f"b/part{i:02}.txt")
        for argv in (("python", "z/run.py"), ("cd " + self.repo + "; python ./z/run.py --fast",), ("python", self.repo + "/z/run.py")):
            with self.subTest(argv=argv):
                n = self.note(self.box(argv=argv))
                self.assertEqual((n.index("<li>"), n.count("<li>")), (n.index("<li>z/run.py</li>"), 20))
        p, why = C.propose("msg", include=["b"])
        self.assertTrue(p, why)
        n = self.note(self.box(argv=("python", "z/run.py")))
        self.assertEqual((n.index("<li>"), n.count("<li>b/part")), (n.index("<li>z/run.py</li>"), 19))   # then the proposal, then files of the same name
        self.assertNotIn("<li>a00/run.py</li>", n)

    def test_a_path_named_whole_comes_before_the_end_of_a_longer_one(self):
        for i in range(20):
            self.write(f"a{i:02}/run.py")
        self.write("z/run.py")
        others = " ".join(f"dir/a{i:02}/run.py" for i in range(20))
        for cmd in ("python z/run.py", "python ./z//run.py", "python a/../z/run.py", f"python {self.repo}/z/run.py", f"python {os.path.realpath(self.repo)}/./z/run.py", "python --cfg=z/run.py"):
            with self.subTest(cmd=cmd):
                r = C.launch_check(others + "\n" + cmd, False)
                self.assertEqual((r["files"][0], len(r["files"]), r["others"]), ("z/run.py", 20, 1))
        self.assertEqual(C.launch_check("python run.py\npython /cluster/proj/z/run.py", False)["files"][0], "z/run.py")   # the project's place on another machine: before files that only share the name

    def test_letter_case_counts_as_the_volume_takes_it(self):
        self.write("Tools/Go.py"); self.write("deep/GO.py")
        for folds, listed in ((True, ["Tools/Go.py", "deep/GO.py"]), (False, [])):
            with self.subTest(folds=folds), mock.patch.object(C.commit_queue, "folds", return_value=folds):
                r = C.launch_check("python tools/go.py", False)
                self.assertEqual((r["files"], r["others"]), (listed, 2 - len(listed)))

    def test_git_that_fails_a_detached_head_and_no_upstream_are_told_apart(self):
        real = C.git
        for verb, got in (("symbolic-ref", (124, b"", b"")), ("symbolic-ref", (1, b"", b"[Errno 2] no git")), ("config", (124, b"", b"")), ("rev-parse", (124, b"", b"")), ("config", (3, b"", b"fatal: bad config\nmore"))):
            with self.subTest(verb=verb, got=got), mock.patch.object(C, "git", side_effect=lambda *a, **kw: got if a[0] == verb else real(*a, **kw)):
                n = self.note(self.box("clx"))
                self.assertIn("The Lab could not read git status: git did not answer", n)
                self.assertNotIn("no upstream", n); self.assertNotIn("no branch", n)
                self.assertIn("git did not answer", C.push_state()["error"])
        self.git("checkout", "-q", "--detach")
        n = self.note(self.box("clx"))
        self.assertIn("on no branch", n); self.assertNotIn("no upstream", n)

    def test_the_whole_check_has_one_time_limit(self):
        now, asked, real = [100.0], [], C.git

        def git(*a, timeout=60, **kw):
            asked.append((a[0], timeout)); now[0] += 3
            return real(*a, **kw)
        with mock.patch.object(C, "git", git), mock.patch.object(C.time, "monotonic", lambda: now[0]):
            C.launch_check("x", True)
        self.assertEqual([t for _, t in asked], [10, 7, 4, 1, 0, 0], asked)

    def test_the_files_of_the_waiting_proposal_are_listed(self):
        self.write("lib/util.py")
        p, why = C.propose("msg", include=["lib/util.py"])
        self.assertTrue(p, why)
        self.write("config/second.yaml")
        p, why = C.propose("second", include=["config"], after=True)
        self.assertTrue(p, why)
        n = self.note(self.box())
        self.assertIn("<li>lib/util.py</li>", n)
        self.assertIn("<li>config/second.yaml</li>", n)
        self.assertIn("A commit proposal waits", n)

    def test_proposal_without_named_files_leaves_unrelated_changes_in_others(self):
        self.write("other.txt")
        p, why = C.propose("msg")
        self.assertTrue(p, why)
        result = C.launch_check("", False)
        self.assertTrue(result["proposal"])
        self.assertEqual(result["files"], [])
        self.assertGreaterEqual(result["others"], 1)

    def test_a_name_no_file_can_have_in_the_proposal_keeps_the_button(self):
        with open(C.FILE, "w") as f:
            json.dump({"proposal": {"t": 1.0, "message": "m", "include": ["\ud800/x"]}}, f)
        self.assertIn("A commit proposal waits", self.note(self.box()))

    def test_commits_not_pushed_count_for_a_run_elsewhere(self):
        self.write("run.py"); self.commit()
        n = self.note(self.box("clx"))
        self.assertIn("1 commit on this branch is not pushed", n)
        self.assertIn("the run on clx", n)
        for here in ("local", "Laptop", None):
            self.assertNotIn("exp-git", self.box(here))
        self.git("branch", "--unset-upstream")
        self.assertIn("no upstream", self.note(self.box("clx")))

    def test_local_tracking_branch_cannot_confirm_a_remote_launch(self):
        self.git("branch", "local-base")
        self.git("branch", "--set-upstream-to=local-base")
        for ahead in (False, True):
            with self.subTest(ahead=ahead):
                if ahead:
                    self.write("run.py"); self.commit()
                h = self.box("clx")
                note = self.note(h)
                self.assertIn("tracks a local branch", note)
                self.assertIn("the run on clx", note)
                self.assertNotIn("not pushed", note)
                self.assertIn("Approve and start anyway", h)
                self.assertNotIn("exp-git", self.box("local"))

    def test_shell_escapes_in_a_command_name_the_changed_input(self):
        path = "data/owner's split.csv"
        self.write(path)
        for command in (r"python train.py --split=data/owner\'s\ split.csv",
                        """python train.py --split 'data/owner'"'"'s split.csv'"""):
            with self.subTest(command=command):
                h = self.box(argv=("sh", "-c", command), setup=SETUP + "\n- owner's data")
                self.assertIn(f"<li>{server.E(path)}</li>", self.note(h))

    def test_a_literal_argument_with_an_apostrophe_names_the_changed_file(self):
        path = "data/owner's split.csv"
        self.write(path)
        h = self.box(argv=("python", "train.py", "--split", path))
        self.assertIn(f"<li>{server.E(path)}</li>", self.note(h))

    def test_a_file_name_is_escaped(self):
        self.write("a<b>.py")
        h = self.box(setup=SETUP + "\n- helper: a<b>.py")
        self.assertIn("<li>a&lt;b&gt;.py</li>", self.note(h))
        self.assertNotIn("a<b>.py", h)

    def test_git_that_does_not_answer_is_said_and_holds_nothing(self):
        for got, words in (((124, b"", b""), "git did not answer."), ((128, b"", b"fatal: <bad>\nmore"), "git did not answer: fatal: &lt;bad&gt;.")):
            with mock.patch.object(C, "git", return_value=got):
                n = self.note(self.box("clx"))
            self.assertIn("The Lab could not read git status: " + words, n)
            self.assertNotIn("no upstream", n)

    def test_the_note_stays_in_the_box_of_a_short_page(self):
        self.write("run.py")
        p = os.path.join(J.LAB, "pages", SHORT)
        with open(p, "w", encoding="utf-8") as f:
            f.write("# The short page\n\n## The question\n\nDoes it work?\n")
        self.addCleanup(os.remove, p)
        for argv in ((), ("echo", "run")):
            with self.subTest(argv=argv):
                self.offer(argv=argv)
                body = server.exp_combined(J.PAGE, SHORT)[1]
                a = body.index('id="approve-box"')
                box = body[a:server.close_of(body, body.rindex("<div", 0, a), "div")]
                self.assertEqual(body.count('<div class="exp-git">'), 1)
                self.assertIn("<li>run.py</li>", self.note(box))
                self.assertEqual(len(re.findall("the error is below 0.1", body)), 1)   # the bars are still shown once


if __name__ == "__main__":
    unittest.main()
