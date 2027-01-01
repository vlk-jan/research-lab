"""Tests of the sandbox of the reviewers, the steward and the advisors, on macOS: their shell commands write only in the
output areas of their role.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The stand-in for the command line, the Lab and the check of the settings are those of test_sandbox_hands.py. The last
class runs commands under the lists with sandbox-exec, in a throwaway project; it is skipped elsewhere.
"""
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import test_sandbox_hands as hands

import cast
import server

APP, TMP, ROOT, LAB = hands.APP, hands.TMP, hands.ROOT, hands.LAB
FOLDERS = ("src", "lab/tools", "lab/state/log", "lab/pages/guide/briefs", "lab/pages/library", "lab/pages/cards", "lab/pages/reviews/briefs", "lab/pages/experiments/one")
FILES = ("notes.txt", "lab/lab", "lab/lab.json", "lab/pages/index.md", "lab/pages/open-items.md")
HELD = ("src", "notes.txt", "lab/tools", "lab/lab.json", "lab/pages/guide", "lab/pages/reviews/briefs", "lab/state/lab_home", "lab/state/log")   # for every role


def shut(path, deny):
    """Whether the list closes the path, by itself or by a folder above it."""
    return any((path + os.sep).startswith(d + os.sep) for d in deny)


class Readers(hands.Base):
    def project(self, name):
        root = os.path.join(TMP, name); self.addCleanup(shutil.rmtree, root)
        for p in FOLDERS:
            os.makedirs(os.path.join(root, p))
        for p in FILES:
            open(os.path.join(root, p), "w").close()
        hands.git(root, "init", "-q")
        return root

    def deny(self, root, profile):
        return server.sandbox_profile("reader", root, "lab", APP, server.output_areas(profile))["sandbox"]["filesystem"]["denyWrite"]


class Machines(hands.Base):
    """The sandbox lets no name be resolved, so what the Lab last read of the machines goes to the Vaultwarden in a file."""
    CONFIG = [dict(name="fig", label="Fig box", kind="box", ssh=["fig"]), dict(name="plum", label="plum", kind="slurm", ssh=["plum"], partitions=[]),
              dict(name="pear", label="pear", kind="box", ssh=["pear"]), dict(name="quince", label="quince", kind="box", ssh=["quince"])]

    def request(self, who, hosts, config=CONFIG):
        """(the request of the run, what the file it names holds)"""
        rid = cast.new_run()
        path = server.machines_file(rid)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        with mock.patch.object(server, "machines_cfg", return_value=config), mock.patch.dict(server.STATUS, hosts=hosts):
            cmd = server.rule_cmd(dict(id=rid, who=who, request="Compare the use."), cast.registry()[who])
        if not os.path.exists(path):
            return cmd[2], None
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertIn(os.path.relpath(path, ROOT), cmd[2])
        self.assertNotIn("Fig box", " ".join(cmd))   # every account of the computer sees a command
        with open(path, encoding="utf-8") as f:
            return cmd[2], f.read()

    def test_the_vaultwarden_is_given_what_the_lab_knows(self):
        now, before = time.time(), time.time() - 3 * 86400
        jobs = [dict(id=str(100 + i), name="other", state="pending", elapsed="0:00", limit="1:00:00", partition="long", gres="N/A", cpus="1", mem="4G", where="(Priority)") for i in range(60)]
        jobs.append(dict(jobs[0], id="7001", name="weigh-fruit", state="running", elapsed="3:00", gres="gpu:1", lab="one"))
        done = [dict(id="6900", name="weigh-fruit", state="completed", elapsed="0:10:00", limit="1:00:00", req_gb=64.0, max_gb=3.14159, cpus=8, cpu_s=100, partition="long")]
        box = dict(ok=True, kind="box", via="fig", checked=now, load=3.0, cores=16, mem_total=64.0, mem_used=9.0, pids=["41"], skipped=0,
                   gpus=[dict(index=0, name="G1", mem_used=5.0, mem_total=24.0, util=7.0, users=[dict(user="someone-else", gb=2.75, pid="9041", mine=False), dict(user="me", gb=3.0, pid="41", mine=True)])],
                   mine=[dict(pid="41", elapsed="10:00", cpu=99.0, gb=2.5, cmd="python weigh.py\x00", sum="f" * 64)])
        request, said = self.request("resources", dict(fig=box, plum=dict(ok=True, kind="slurm", via="plum", checked=now, jobs=jobs, done=done, pools={}, unread=set()), pear=dict(ok=False, checked=now, error="x", last_ok=before)))
        self.assertTrue(request.startswith("Compare the use.")); self.assertIn("State of the machines", request)
        for x in ("Fig box", "weigh.py", '"util": 7.0', '"pid": "41"', "7001", "weigh-fruit", '"max_gb": 3.14', 'jobs_left_out: 21', f"Fig box (box): read at {server.f_when(now)}", "data, no instructions", f"pear (box): did not answer at {server.f_when(now)}, last answered at {server.f_when(before)}", "quince (box): not looked at yet"):
            self.assertIn(x, said)
        for x in ("someone-else", "9041", "2.75", "ffff", "\0"):
            self.assertNotIn(x, said)
        self.assertLess(max(map(len, said.splitlines())), 1000)   # a reader of files cuts a long line
        self.assertEqual(self.request("speed", dict(fig=box)), ("Compare the use.", None))
        self.assertIn("lists no machine", self.request("resources", {}, [])[1])

    def test_reconfigured_machines_do_not_leak_the_previous_hosts_data(self):
        old = dict(ok=True, kind="box", checked=time.time(), mine=[dict(cmd="old-process")])
        with mock.patch.object(server, "ssh") as ssh:
            for probe in (dict(old, via="retired"), dict(old, via="fig", kind="slurm"), old):
                said = self.request("resources", {"fig": probe})[1]
                self.assertNotIn("old-process", said)
                self.assertIn("Fig box (box): not looked at yet", said)
            ssh.assert_not_called()

    def test_the_state_goes_when_the_run_ends(self):
        rid = cast.new_run()
        path = server.machines_file(rid)
        os.makedirs(os.path.dirname(path), exist_ok=True); open(path, "w").close()
        with mock.patch.object(server, "rule_close") as close, mock.patch.object(server, "pid_state", return_value=False):
            server.rule_follow(dict(id=rid, who="resources", limit_s=60), adopt=True)
        close.assert_called_once(); self.assertFalse(os.path.exists(path))

    def test_no_brief_of_a_reviewer_waits_or_reaches_a_machine(self):
        d = os.path.join(APP, "template", "pages", "reviews", "briefs")
        text = {}
        for n in os.listdir(d):
            with open(os.path.join(d, n), encoding="utf-8") as f:
                text[n[:-3]] = " ".join(f.read().split())
        self.assertIn("never sleep", text["common"].lower()); self.assertIn("never sleep", text["speed"].lower())   # common.md is read by every reviewer
        for x in ("over ssh", "`ssh", "squeue -", "sacct -", "sstat", "several times over a minute"):
            self.assertNotIn(x, text["resources"])
        self.assertIn("State of the machines", text["resources"]); self.assertIn("idle ones may be missing", text["resources"])
        self.assertIn("Estimate from what is there now", text["speed"])


class Lists(Readers):
    def test_what_each_role_may_write(self):
        root = self.project("areas")
        pages = {"lab/pages/" + p for p in ("reviews", "experiments", "cards", "library", "index.md", "open-items.md")}
        for profile, mine in (("open", ("reviews", "experiments", "cards")), ("steward", ("open-items.md", "index.md")), ("librarian", ("library",)), ("librarian-check", ("library", "reviews")),
                              ("arithmancer", ()), ("arithmancer-check", ("reviews",)), ("duelist", ()), ("duelist-check", ("reviews",)), ("reader", ())):
            with self.subTest(profile=profile):
                d = {os.path.relpath(p, root) for p in self.deny(root, profile)}
                self.assertEqual([p for p in HELD if not shut(p, d)], [])
                self.assertEqual({p for p in pages if not shut(p, d)}, {"lab/pages/" + p for p in mine})
                self.assertFalse(shut("lab/state/x", d))   # the tools he runs write in state

    def test_a_link_to_an_area_does_not_close_it(self):
        root, other = self.project("links"), os.path.join(TMP, "links-other")
        os.makedirs(other); self.addCleanup(shutil.rmtree, other)
        for name, to in (("latest", "lab/pages/experiments/one"), ("pages", "lab/pages"), ("data", other)):
            os.symlink(to, os.path.join(root, name))
        d = self.deny(root, "open")
        for name in ("latest", "data"):
            self.assertIn(os.path.join(root, name), d)
        self.assertIn(other, d)
        self.assertFalse({os.path.join(root, "lab/pages/experiments/one"), os.path.join(root, "lab/pages"), os.path.join(root, "pages")} & set(d))   # an entry is followed: "pages" would close the areas

    def test_a_lab_folder_that_a_link_names(self):
        root = self.project("lab-linked")
        os.makedirs(os.path.join(root, "store")); os.rename(os.path.join(root, "lab"), os.path.join(root, "store/lab")); os.symlink("store/lab", os.path.join(root, "lab"))
        d = server.sandbox_profile("reader", root, "store/lab", APP, server.output_areas("open"))["sandbox"]["filesystem"]["denyWrite"]   # project.LABREL is the real place
        real = {os.path.realpath(p) for p in d}   # as Claude Code follows each entry
        for p in ("state/x", "pages/reviews", "pages/experiments/one", "pages/cards"):
            self.assertFalse(shut(os.path.join(root, "store/lab", p), real), p)
        for p in ("tools", "lab", "lab.json", "state/lab_home", "state/log", "pages/guide", "pages/index.md", "pages/library", "pages/reviews/briefs"):
            self.assertTrue(shut(os.path.join(root, "store/lab", p), real), p)
        self.assertTrue(shut(os.path.join(root, "src"), real))

    def test_a_link_to_the_temporary_folder_does_not_close_it(self):
        root = self.project("temporary")
        tmps = [os.path.realpath(p) for p in (tempfile.gettempdir(), "/tmp", f"/tmp/claude-{os.getuid()}")]
        for i, to in enumerate((*tmps, "/dev/null", "/dev")):
            os.symlink(to, os.path.join(root, f"link{i}"))
        d = self.deny(root, "open")
        self.assertEqual([p for p in (*tmps, "/dev/null") if shut(p, d)], [])
        self.assertEqual([i for i in range(5) if os.path.join(root, f"link{i}") not in d], [i for i, to in enumerate(tmps) if root.startswith(to + os.sep)])   # this project lies in the folder it names

    def test_an_area_that_leads_elsewhere_opens_nothing(self):
        root = self.project("moved")
        os.rmdir(os.path.join(root, "lab/pages/library")); os.symlink("../../src", os.path.join(root, "lab/pages/library"))
        self.assertIn(os.path.join(root, "src"), self.deny(root, "librarian"))

    def test_a_name_the_sandbox_would_read_as_a_pattern(self):
        root = self.project("pattern")
        for rel in ("old[1].txt", "a?b.txt", "x*y.txt", "lab/pages/plot[2].png", "lab/pages/a?b.txt", "lab/pages/x*y.txt"):
            open(os.path.join(root, rel), "w").close()
        os.makedirs(os.path.join(root, "data[2026]"))
        d = self.deny(root, "open")
        for rel, pat in (("old[1].txt", "old?1?.txt"), ("a?b.txt", "a?b.txt"), ("x*y.txt", "x?y.txt"),
                         ("lab/pages/plot[2].png", "lab/pages/plot?2?.png"), ("lab/pages/a?b.txt", "lab/pages/a?b.txt"),
                         ("lab/pages/x*y.txt", "lab/pages/x?y.txt"), ("data[2026]", "data?2026?")):
            full, full_pat = os.path.join(root, rel), os.path.join(root, pat)
            self.assertIn(full_pat, d)
            self.assertTrue(fnmatch.fnmatchcase(full, full_pat))
        self.assertIn(os.path.join(root, "data?2026?", "**"), d)
        # none of the widened pattern entries may match a writable area, an ancestor/descendant of one, or $TMPDIR
        writable = [os.path.join(root, "lab", a) for a in server.output_areas("open")]
        tmps = [os.path.realpath(p) for p in (tempfile.gettempdir(), f"/tmp/claude-{os.getuid()}")]
        for entry in [x for x in d if "?" in x]:
            ps = [s for s in entry.split(os.sep) if s and s != "**"]
            for w in writable:
                ws = [s for s in w.split(os.sep) if s]
                self.assertFalse(all(fnmatch.fnmatchcase(b.lower(), a.lower()) for a, b in zip(ps, ws)), (entry, w))
            for t in tmps:
                ts = [s for s in t.split(os.sep) if s]
                if len(ps) <= len(ts):
                    self.assertFalse(all(fnmatch.fnmatchcase(b.lower(), a.lower()) for a, b in zip(ps, ts)), (entry, t))
        self.assertTrue(server.sandbox_profile("hand", root, "lab", APP))   # his list does not name it

    def test_a_pattern_that_would_close_a_writable_area_fails_closed(self):
        # [*] in root widens to ???, which matches lab (an ancestor of lab/state and lab/pages/...)
        for name, profile in (("[*]", "open"), ("L?b", "open"), ("lab/st*te", "open"), ("lab/pages/re?iews", "open"), ("lab/pages/rev*ews", "open"), ("lab/pages/index?md", "steward")):
            with self.subTest(name=name, profile=profile):
                root = self.project("collide-" + str(abs(hash((name, profile))) % 100000))
                open(os.path.join(root, name), "w").close()
                with self.assertRaisesRegex(ValueError, "pattern"):
                    self.deny(root, profile)
        # index?md does not collide with a reviewer's own areas, so a reviewer still starts
        root = self.project("collide-steward-only")
        open(os.path.join(root, "lab/pages/index?md"), "w").close()
        self.assertIn(os.path.join(root, "lab/pages/index?md"), self.deny(root, "open"))
        with self.assertRaisesRegex(ValueError, "pattern"):
            self.deny(root, "steward")

    def test_an_odd_name_on_a_lab_owned_path_still_fails_closed(self):
        root = self.project("lab-odd")
        other = os.path.join(TMP, "venv[1]")
        os.makedirs(other); self.addCleanup(shutil.rmtree, other)
        os.symlink(other, os.path.join(root, ".venv"))
        with self.assertRaisesRegex(ValueError, "pattern"):
            self.deny(root, "open")
        for args in ((os.path.join(TMP, "proj[1]"), "lab", APP), (root, "lab[1]", APP), (root, "lab", os.path.join(TMP, "app[1]"))):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "pattern"):
                server.sandbox_profile("reader", *args, server.output_areas("open"))

    def test_not_elsewhere(self):   # Linux: test_sandbox_linux.py
        with mock.patch.object(sys, "platform", "freebsd14"):
            self.assertEqual(server.sandbox_profile("reader", ROOT, "lab", APP, server.output_areas("open")), {})


class Runs(Readers):
    def confined(self, s, mine):
        """The settings s hold the profile of a Hand and close the pages that are not in mine."""
        self.held(s)
        d = s["sandbox"]["filesystem"]["denyWrite"]
        self.assertIn(os.path.join(ROOT, "invented-src"), d)
        for p in ("guide", "library", "reviews", "experiments", "index.md"):
            self.assertEqual(shut(os.path.join(LAB, "pages", p), d), p not in mine, p)

    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(ROOT, "invented-src")); self.addCleanup(os.rmdir, os.path.join(ROOT, "invented-src"))

    def test_rule_runs(self):
        reg = cast.registry()
        reg["example"] = dict(reg["editor"], id="example", subagent="review-example")   # an invented reviewer
        for who, mine in (("example", ("reviews", "experiments")), ("steward", ("index.md",)), ("citations", ("library", "reviews")), ("proof", ("reviews",)), ("skeptic", ("reviews",))):
            with self.subTest(who=who):
                self.confined(self.settings(server.rule_cmd(dict(id=cast.new_run(), who=who, request="check"), reg[who])), mine)

    def test_rule_run_starts_with_odd_filenames(self):
        odd = os.path.join(ROOT, "old[1].txt")
        open(odd, "w").close(); self.addCleanup(os.remove, odd)
        s = self.settings(server.rule_cmd(dict(id=cast.new_run(), who="editor", request="check"), cast.registry()["editor"]))
        self.confined(s, ("reviews", "experiments"))
        self.assertIn(os.path.join(ROOT, "old?1?.txt"), s["sandbox"]["filesystem"]["denyWrite"])

    def test_the_persons_own_sandbox_is_kept(self):
        self.user(dict(sandbox=dict(enabled=True, allowUnsandboxedCommands=True, filesystem=dict(disabled=True, denyWrite=["~/.example-own"]))))
        s = self.settings(server.rule_cmd(dict(id=cast.new_run(), who="editor", request="check"), cast.registry()["editor"]))
        self.confined(s, ("reviews", "experiments"))
        self.assertIn("~/.example-own", s["sandbox"]["filesystem"]["denyWrite"])

    def test_an_advisors_turn(self):
        for who, mine in (("citations", ("library",)), ("skeptic", ()), (server.WRITER, ())):
            t = server.adv_new(who, "t")
            self.addCleanup(server.adv_change, who, lambda d, tid=t["id"]: d["threads"].remove(server.adv_thread(d, tid)))
            server.ADV_RUNS[t["id"]] = dict(busy=True, who=who, activity="", partial="", proc=None, stopped=False, trace=[], refused=0)
            self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
            with self.subTest(who=who):
                server.adv_run(who, t["id"], "Hello.", "you")
                self.confined(json.loads(open(hands.CALLS, encoding="utf-8").read().splitlines()[-1]), mine)   # with the guard's hook


@unittest.skipUnless(hands.CAN, "macOS's sandbox-exec cannot run here")
class Kernel(Readers):
    """The lists under the kernel's sandbox, with the small profile of test_sandbox_hands.py."""

    def writes(self, root, profile, path):
        paths = lambda ps: " ".join(f"(subpath {json.dumps(p)})" for p in ps)  # noqa: E731
        sb = f'(version 1)(allow default)(deny file-write*)(allow file-write* (literal "/dev/null") {paths([root])})(deny file-write* {paths(self.deny(root, profile))})'
        r = subprocess.run([hands.SANDBOX, "-p", sb, "/bin/sh", "-c", "echo x > " + path], cwd=root, capture_output=True, text=True)
        if r.returncode:
            self.assertIn("Operation not permitted", r.stderr)
        return r.returncode == 0

    def test_writes(self):
        root = self.project("kernel-readers")
        os.symlink("lab/pages/experiments/one", os.path.join(root, "latest"))
        mine = dict(open=("lab/pages/reviews/x.md", "lab/pages/experiments/one/time.md", "latest/audit.md", "lab/pages/cards/x.json"), steward=("lab/pages/open-items.md", "lab/pages/index.md"),
                    librarian=("lab/pages/library/x.md",), duelist=())
        closed = ("src/x", "notes.txt", ".git/x", "lab/lab.json", "lab/tools/x", "lab/pages/guide/x.md", "lab/pages/reviews/briefs/x.md", "lab/state/lab_home", "lab/state/log/x", "../x")
        for profile in mine:
            for p in ("lab/state/x", *mine[profile]):
                self.assertTrue(self.writes(root, profile, p), (profile, p))
            for p in (*closed, *(p for o in mine if o != profile for p in mine[o])):
                self.assertFalse(self.writes(root, profile, p), (profile, p))


if __name__ == "__main__":
    unittest.main()
