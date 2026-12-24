"""Several proposed commits wait in order: each commit on the page brings up the next, at the new head.

    python3 -m unittest tests.test_queued_commits        (from the top of the app; works in temporary repositories)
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
    TMP = tempfile.mkdtemp(prefix="lab-test-queued-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

C = server.commitlib
QB = C.queue_builder   # the real one, before a test replaces it


class QueuedCommits(unittest.TestCase):
    def setUp(self):
        d = self.d = tempfile.mkdtemp(prefix="lab-test-queued-")
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, "state"))
        self.wait = mock.MagicMock()
        for p in (mock.patch.object(C, "ROOT", os.path.join(d, "repo")), mock.patch.object(C, "STATE", os.path.join(d, "state")),
                  mock.patch.object(C, "FILE", os.path.join(d, "state", "commit.json")), mock.patch.object(C, "queue_builder", return_value=None), mock.patch.object(C.cast.project, "LAB", d),
                  mock.patch.object(C, "item_wait", self.wait), mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"})):
            p.start(); self.addCleanup(p.stop)
        subprocess.run(["git", "init", "-q", "-b", "main", C.ROOT], check=True)
        for k, v in (("user.name", "T"), ("user.email", "t@example.org"), ("commit.gpgsign", "false"), ("core.hooksPath", os.path.join(d, "hooks"))):
            C.git("config", k, v)
        for n, text in (("a.txt", "one\n"), ("x.sh", "echo\n")):
            self.write(n, text)
        C.git("add", "."); C.git("commit", "-q", "-m", "one")
        self.write("a.txt", "ONE\n"); self.write("x.sh", "echo more\n")

    def write(self, name, text):
        with open(os.path.join(C.ROOT, name), "w") as f:
            f.write(text)

    def two(self):
        a, _ = C.propose("Change a\n\nWhy a.", include=["a.txt"])
        b, _ = C.propose("Change x\n\nWhy x.", include=["x.sh"], after=True)
        return a, b

    def test_a_second_proposal_waits_behind_the_first(self):
        self.two()
        d = C.load()
        self.assertEqual(d["proposal"]["message"], "Change a\n\nWhy a.")
        self.assertEqual([e["message"] for e in d["next"]], ["Change x\n\nWhy x."])

    def test_a_commit_brings_up_the_next_at_the_new_head(self):
        a, _ = self.two()
        self.wait.reset_mock()
        r = C.do_commit(["a.txt"], a["message"], token=C.changes()["token"], proposal_t=a["t"])
        self.assertTrue(r.get("ok"), r)
        d = C.load()
        self.assertEqual(d["proposal"]["message"], "Change x\n\nWhy x.")
        self.assertEqual(d["proposal"]["head"], C.out("rev-parse", "HEAD"))
        self.assertEqual(d.get("next") or [], [])
        self.assertEqual(r["files"], ["a.txt"])
        self.wait.assert_called_once()
        self.assertIn("Change x", str(self.wait.call_args))
        html = server.commit_page()
        html = html.decode() if isinstance(html, bytes) else str(html)
        self.assertNotIn("The branch has moved", html)

    def test_a_series_is_refused_when_files_overlap_or_are_not_named(self):
        self.two()
        for include in (["a.txt"], ["x.sh"]):
            p, why = C.propose("Again", include=include, after=True)
            self.assertIsNone(p)
            self.assertIn("put that file into one commit", why)
        p, why = C.propose("None named", after=True)
        self.assertIsNone(p)
        C.propose("Everything")   # a plain proposal with no files named ticks all of them
        p, why = C.propose("Change x", include=["x.sh"], after=True)
        self.assertIsNone(p)
        self.assertEqual(C.load()["proposal"]["message"], "Everything")

    def test_an_eleventh_proposal_is_refused(self):
        for i in range(10):
            self.write(f"f{i}.txt", "new\n")
            p, why = C.propose(f"F{i}", include=[f"f{i}.txt"], after=i > 0)
            self.assertIsNotNone(p, why)
        self.write("f10.txt", "new\n")
        p, why = C.propose("F10", include=["f10.txt"], after=True)
        self.assertIsNone(p)
        self.assertEqual(len(C.load()["next"]), 9)

    def test_a_plain_proposal_withdraws_the_whole_series(self):
        self.two()
        C.propose("Other", include=["a.txt"])
        d = C.load()
        self.assertEqual(d["proposal"]["message"], "Other")
        self.assertNotIn("next", d)
        self.assertEqual([w["message"] for w in d["withdrawn"]], ["Change a\n\nWhy a.", "Change x\n\nWhy x."])

    def test_clear_withdraws_the_whole_series(self):
        self.two()
        with mock.patch.object(C, "item_close"):
            C.clear()
        d = C.load()
        self.assertNotIn("proposal", d)
        self.assertNotIn("next", d)
        self.assertEqual([w["message"] for w in d["withdrawn"]], ["Change a\n\nWhy a.", "Change x\n\nWhy x."])

    def test_commits_of_the_wrong_type_never_hide_the_commit(self):
        a, b = self.two()
        d = C.load(); d["commits"] = "oops"; C.save(d)
        r = C.do_commit(["a.txt"], a["message"], token=C.changes()["token"], proposal_t=a["t"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual([c["hash"] for c in C.load()["commits"]], [r["hash"]])
        self.assertEqual(C.load()["proposal"]["message"], b["message"])
        with mock.patch.object(C.commit_queue, "advance", side_effect=OSError("disk full")):   # the bookkeeping fails: the commit is still said
            r = C.do_commit(["x.sh"], b["message"], token=C.changes()["token"], proposal_t=b["t"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(r["files"], ["x.sh"])
        self.assertIn("disk full", r["note"])

    def test_the_page_shows_the_subject_git_gives(self):
        for i, msg in enumerate(("Looks innocent\u2028SECOND PART", "A\u2029B", "A\x85B", "A\x0bB", "A\x0cB", "A\rB\r\rbody", "A\r\nB", "A\x1eB\n\nbody")):
            self.write("a.txt", f"v{i}\n")
            C.propose(msg, include=["a.txt"])
            p = C.commit_queue.read(C.load())["proposal"]
            self.assertFalse(set(p["message"]) & set("\r\u2028\u2029\x85\x0b\x0c\x1e"), repr(msg))
            r = C.do_commit(["a.txt"], p["message"], token=C.changes()["token"], proposal_t=p["t"])
            self.assertTrue(r.get("ok"), r)
            self.assertEqual(C.commit_queue.subject(p["message"]), C.out("log", "-1", "--format=%s"), repr(msg))

    def test_an_entry_that_cannot_be_read_is_not_shown_or_used(self):
        a, _ = self.two()
        d = C.load(); d["next"].insert(0, dict(t=1, message=5, include=["x.sh"])); d["next"].append("junk"); C.save(d)
        html = server.commit_page()
        html = html.decode() if isinstance(html, bytes) else str(html)
        self.assertIn("Next in line (1)", html)
        self.assertIn("Why x.", html)
        self.assertIn("2 entries of the waiting list cannot be read", html)
        r = C.do_commit(["a.txt"], a["message"], token=C.changes()["token"], proposal_t=a["t"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(C.load()["proposal"]["message"], "Change x\n\nWhy x.")

    def test_the_builder_reads_each_proposal_when_it_comes_up(self):
        for n in ("a.py", "b.py", "c.py"):
            self.write(n, "x = 1\n")
        with mock.patch.object(C, "queue_builder", QB), mock.patch.object(C.rules, "FILE", os.path.join(self.d, "state", "rules.json")):
            C.propose("A", include=["a.py"])
            C.propose("B", include=["b.py"], after=True)
            C.propose("C", include=["c.py"], after=True)
            for name in ("a.py", "b.py", "c.py"):   # no worker takes from the queue: each proposal's run still waits when the next comes up
                p = C.load()["proposal"]
                run = next(i for i in C.rules.load() if i["id"] == p["builder_run"])
                self.assertEqual([x for x in ("a.py", "b.py", "c.py") if "- " + x + "\n" in run["request"]], [name])
                C.came_up(dict(p))   # the same proposal asked again is not doubled
                r = C.do_commit([name], p["message"], token=C.changes()["token"], proposal_t=p["t"])
                self.assertTrue(r.get("ok"), r)
            runs = [i for i in C.rules.load() if i["status"] == "waiting"]
            self.assertEqual([[x for x in ("a.py", "b.py", "c.py") if "- " + x + "\n" in i["request"]] for i in runs], [["a.py"], ["b.py"], ["c.py"]])

    def test_a_proposal_that_replaces_another_takes_over_its_run(self):
        for n in ("a.py", "b.py"):
            self.write(n, "x = 1\n")
        with mock.patch.object(C, "queue_builder", QB), mock.patch.object(C.rules, "FILE", os.path.join(self.d, "state", "rules.json")):
            C.propose("A", include=["a.py"])
            C.propose("A2", include=["b.py"])
            runs = [i for i in C.rules.load() if i["status"] == "waiting"]
            self.assertEqual([[x for x in ("a.py", "b.py") if "- " + x + "\n" in i["request"]] for i in runs], [["b.py"]])
            self.assertEqual(C.load()["proposal"]["builder_run"], runs[0]["id"])

    def test_a_replacement_with_no_code_file_withdraws_the_waiting_run(self):   # the real queue of rule runs, and no worker that takes from it
        self.write("a.py", "x = 1\n")
        with mock.patch.object(C, "queue_builder", QB), mock.patch.object(C.rules, "FILE", os.path.join(self.d, "state", "rules.json")):
            C.propose("Code", include=["a.py"])
            old = C.load()["proposal"]["builder_run"]
            C.propose("Text", include=["a.txt"])
            self.assertEqual([(i["id"], i["status"]) for i in C.rules.load()], [(old, "stopped")])
            self.assertIsNone(C.load()["proposal"]["builder_run"])

    def test_a_message_is_cleaned_before_it_is_stored(self):
        p, _ = C.propose("Hello\0there\r\n\nwhy", include=["a.txt"])
        self.assertEqual(p["message"], "Hello there\n\nwhy")
        self.assertEqual(C.load()["proposal"]["message"], p["message"])
        self.assertEqual(self.wait.call_args[0][0], p["message"])
        p, why = C.propose("\0\x01\n", include=["a.txt"])
        self.assertIsNone(p)
        self.assertIn("empty", why)
        self.assertEqual(C.load()["proposal"]["message"], "Hello there\n\nwhy")

    def test_clear_withdraws_the_builders_waiting_run(self):   # the real queue of rule runs, and no worker that takes from it
        for n in ("a.py", "b.py", "c.py"):
            self.write(n, "x = 1\n")
        with mock.patch.object(C, "queue_builder", QB), mock.patch.object(C.rules, "FILE", os.path.join(self.d, "state", "rules.json")), mock.patch.object(C, "item_close"):
            C.propose("A", include=["a.py"])
            C.propose("B", include=["b.py"], after=True)
            old = C.load()["proposal"]["builder_run"]
            C.clear()
            self.assertEqual([(i["id"], i["status"], i["stop"]) for i in C.rules.load()], [(old, "stopped", "withdraw")])
            C.propose("C", include=["c.py"])
            runs = [i for i in C.rules.load() if i["status"] == "waiting"]
            self.assertEqual([[x for x in ("a.py", "b.py", "c.py") if "- " + x + "\n" in i["request"]] for i in runs], [["c.py"]])
            self.assertEqual(C.load()["proposal"]["builder_run"], runs[0]["id"])
            C.rules.change(lambda items: [i.update(status="running") for i in items if i["id"] == runs[0]["id"]])   # one that has started is left to end
            C.clear()
            self.assertEqual([i["status"] for i in C.rules.load() if i["id"] == runs[0]["id"]], ["running"])

    def test_other_spellings_of_one_file_overlap_and_tick_it(self):
        os.makedirs(os.path.join(C.ROOT, "sub")); os.symlink("sub", os.path.join(C.ROOT, "sublink"))
        self.assertEqual(C.commit_queue.norm("sublink/"), "sub/")   # named as a folder: the link is the folder it reaches
        self.assertTrue(C.commit_queue.overlap("sub/f.py", C.commit_queue.norm("sublink/")))
        self.write("sub/b.txt", "b\n")
        C.propose("A", include=["./a.txt", "sub//b.txt"])
        self.assertEqual(C.load()["proposal"]["include"], ["a.txt", "sub/b.txt"])
        spellings = [["a.txt"], ["sub/./b.txt"], ["sublink/b.txt"], ["sub/"]] + ([["A.txt"]] if C.commit_queue.folds(C.ROOT) else [])
        for include in spellings:
            p, why = C.propose("Again", include=include, after=True)
            self.assertIsNone(p, include)
            self.assertIn("put that file into one commit", why)
        for bad in ("../a.txt", os.path.join(C.ROOT, "a.txt"), ".", "sub/../.."):
            p, why = C.propose("Bad", include=[bad], after=True)
            self.assertIsNone(p, bad)
            self.assertIn("from the top of the repository", why)
        ch = C.changes()
        C.apply_include(ch, C.load()["proposal"]["include"])
        self.assertEqual(sorted(f["path"] for f in ch["files"] if f["tick"]), ["a.txt", "sub/b.txt"])

    def test_values_of_the_wrong_type_never_stop_the_page(self):
        a, _ = self.two()
        bad = [dict(by=["x"]), dict(by=5), dict(group=5), dict(t=1e30), dict(t=float("nan")), dict(t=float("inf")), dict(t=10 ** 400), dict(t=True), dict(include="x.sh"), dict(include=[5]), dict(message=None)]
        for change in bad:
            C.save(dict(proposal=a, next=[dict(dict(t=a["t"] + 1, message="X", include=["x.sh"]), **change)]))
            d = C.load(); C.commit_queue.advance(d, "0" * 40); C.save(d)   # promoted as after a commit, then shown
            str(server.commit_page())
        for d in (dict(proposal="junk"), dict(proposal=dict(a, head=5)), dict(proposal=dict(a, builder_files=7, builder_run=[1])), dict(last_commit=dict(hash=5)), dict(last_commit="x"),
                  dict(proposal=a, next=[dict(t=a["t"] + i, message=f"N{i}", include=[f"n{i}"]) for i in range(500)])):
            C.save(d)
            html = str(server.commit_page())
        self.assertIn(f"Next in line ({C.commit_queue.LIMIT - 1})", html)
        self.assertEqual(len(C.commit_queue.read(C.load())["next"]), C.commit_queue.LIMIT - 1)
        self.assertNotIn("waiting list cannot be read", html)   # cut by the limit is not unreadable
        self.assertIn(f"{500 - (C.commit_queue.LIMIT - 1)} more proposals were written behind these", html)   # and the page says how many it cut
        C.save(dict(proposal=a, next=[dict(t=1e30, message="X", include=["x.sh"])]))
        self.assertIn("1 entry of the waiting list cannot be read", str(server.commit_page()))
        for t in (10 ** 400, float("inf"), float("nan"), 0, -1, 1e10, True, "5"):   # also a whole number too large for a float: no time, and the one reader says so without raising
            C.save(dict(proposal=dict(a, t=t), next=[dict(t=t, message="X", include=["x.sh"])]))
            r = C.commit_queue.read(C.load())
            self.assertEqual((r["proposal"], r["next"], r["unread"]), (None, [], 1), repr(t)[:20])
            str(server.commit_page())
        self.assertEqual(C.commit_queue.fit(dict(a, t=5))["t"], 5)
        for d in (dict(last_commit=dict(hash="\0")), dict(last_commit=dict(hash="--all")), dict(commits=[dict(hash="\0")]), dict(withdrawn=1), dict(proposed_days=1),
                  dict(proposed_days=[{}, 5]), dict(daily=1), dict(daily=dict(day=[1], run=[1]))):   # each key in one shape from the one reader, for every caller
            C.save(dict(d, proposal=a))
            str(server.commit_page())
            with mock.patch.object(C, "item_close"):
                C.clear()
            C.save(dict(d, proposal=a))
            self.assertIsNotNone(C.propose("Again", include=["a.txt"])[0], d)
            C.save(d)
            with mock.patch.object(sys, "argv", ["commit.py", "findings"]), mock.patch("sys.stdout"):
                C.main()
            with mock.patch.object(C, "evening", return_value=(0, 0)):
                self.assertIsNotNone(C.daily_tick(), d)
        C.save(dict(proposal="junk"))
        r = C.do_commit(["a.txt"], "M", token=C.changes()["token"], proposal_t="junk")
        self.assertTrue(r.get("ok"), r)

    def test_status_lists_the_ones_that_wait(self):
        self.two()
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["commit.py", "status"]), redirect_stdout(out):
            C.main()
        self.assertIn("A proposal waits: “Change a”", out.getvalue())
        self.assertIn("2. after it: “Change x”", out.getvalue())
        self.assertNotIn("left out", out.getvalue())
        d = C.load()
        C.save(dict(d, next=d["next"] + [dict(d["next"][0], include=[f"n{i}"]) for i in range(C.commit_queue.LIMIT - 1)]))   # written by hand, one too many
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["commit.py", "status"]), redirect_stdout(out):
            C.main()
        self.assertIn("1 more proposal was written behind these, beyond the 9 that can wait at once: it is left out", out.getvalue())


if __name__ == "__main__":
    unittest.main()
