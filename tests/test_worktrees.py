"""Unit tests for per-Hand git worktree isolation and single-instance serve.lock (app/worktrees.py)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from test_run_log import APP, project, server
import events  # noqa: E402
import jobkeep  # noqa: E402
import rules  # noqa: E402
import send as joblib  # noqa: E402
import work as worklib  # noqa: E402
import worktrees  # noqa: E402


def _git(cwd, *args):
    env = dict(
        os.environ,
        LC_ALL="C",
        GIT_TERMINAL_PROMPT="0",
        GIT_AUTHOR_NAME="Lab Test",
        GIT_AUTHOR_EMAIL="lab@example.test",
        GIT_COMMITTER_NAME="Lab Test",
        GIT_COMMITTER_EMAIL="lab@example.test",
    )
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {r.stderr or r.stdout}")
    return r.stdout.strip()


def _init_repo(root):
    _git(root, "init", "-b", "main")
    with open(os.path.join(root, "README.md"), "w", encoding="utf-8") as f:
        f.write("hello\n")
    with open(os.path.join(root, "code.py"), "w", encoding="utf-8") as f:
        f.write("x = 1\n")
    _git(root, "add", "README.md", "code.py")
    _git(root, "commit", "-m", "initial")
    return _git(root, "rev-parse", "HEAD")


class WorktreeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.root)
        self.head = _init_repo(self.root)

    def test_cleanup_keeps_foreign_worktrees_commits_and_ignored_outputs(self):
        committed = worktrees.create(self.root, "committed")["path"]
        _git(committed, "commit", "--allow-empty", "-m", "Keep this detached commit")
        generated = worktrees.create(self.root, "generated")["path"]
        with open(os.path.join(self.root, ".git", "info", "exclude"), "a") as f:
            f.write("\nresult.bin\n")
        with open(os.path.join(generated, "result.bin"), "w") as f:
            f.write("output")
        foreign = os.path.join(worktrees.base_dir(self.root), "foreign")
        _git(self.root, "worktree", "add", "--detach", foreign, "HEAD")
        locked = worktrees.create(self.root, "locked")["path"]
        _git(self.root, "worktree", "lock", locked)
        worktrees.create(self.root, "unused")
        self.assertEqual(worktrees.cleanup_stale(self.root, [])["removed"], ["unused"])
        for path in (foreign, committed, generated, locked):
            self.assertTrue(os.path.isdir(path))
        for path in (committed, generated):
            self.assertTrue(worktrees.diff_summary(path)["dirty"])
            with self.assertRaises(RuntimeError):
                worktrees.remove(self.root, os.path.basename(path))

    def test_create_isolate_diff_list_and_remove(self):
        meta = worktrees.create(self.root, "hand-01")
        wt_path = meta["path"]
        self.assertEqual(meta["job_id"], "hand-01")
        self.assertEqual(meta["head"], self.head)
        self.assertTrue(meta["detached"])
        self.assertTrue(wt_path.startswith(worktrees.base_dir(self.root) + os.sep))

        # Initially clean in list_active and diff_summary
        active = worktrees.list_active(self.root)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["job_id"], "hand-01")
        self.assertEqual(active[0]["head"], self.head)
        self.assertTrue(active[0]["detached"])
        self.assertIsNone(active[0]["branch"])
        self.assertFalse(active[0]["dirty"])

        ds_clean = worktrees.diff_summary(wt_path)
        self.assertFalse(ds_clean["dirty"])
        self.assertEqual(ds_clean["changed_paths"], [])

        # Edit a tracked file and add an untracked file inside the worktree
        with open(os.path.join(wt_path, "code.py"), "w", encoding="utf-8") as f:
            f.write("x = 42\n")
        with open(os.path.join(wt_path, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("scratch\n")

        # Parent checkout is completely unaffected
        with open(os.path.join(self.root, "code.py"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "x = 1\n")
        self.assertFalse(os.path.exists(os.path.join(self.root, "notes.txt")))
        self.assertEqual(_git(self.root, "status", "--porcelain", "--untracked-files=no"), "")
        self.assertEqual(_git(self.root, "diff"), "")

        # list_active and diff_summary reflect the dirty state read-only
        active = worktrees.list_active(self.root)
        self.assertTrue(active[0]["dirty"])
        ds = worktrees.diff_summary(wt_path)
        self.assertTrue(ds["dirty"])
        self.assertEqual(sorted(ds["changed_paths"]), ["code.py", "notes.txt"])
        self.assertIn("code.py", ds["stat"])

        # remove(force=False) refuses dirty worktree; force=True removes and prunes
        with self.assertRaises(RuntimeError):
            worktrees.remove(self.root, "hand-01", force=False)
        self.assertTrue(os.path.isdir(wt_path))

        self.assertTrue(worktrees.remove(self.root, "hand-01", force=True))
        self.assertFalse(os.path.exists(wt_path))
        self.assertEqual(worktrees.list_active(self.root), [])
        # Removing a non-existent job_id is a clean no-op returning False
        self.assertFalse(worktrees.remove(self.root, "hand-01"))

    def test_cleanup_stale_preserves_dirty_and_active(self):
        wt_active = worktrees.create(self.root, "job-active")
        wt_clean_orphan = worktrees.create(self.root, "job-clean-orphan")
        wt_dirty_orphan = worktrees.create(self.root, "job-dirty-orphan")

        with open(os.path.join(wt_dirty_orphan["path"], "code.py"), "w", encoding="utf-8") as f:
            f.write("x = 999\n")

        res = worktrees.cleanup_stale(self.root, active_ids={"job-active"})
        self.assertEqual(res["removed"], ["job-clean-orphan"])
        self.assertEqual(res["kept_dirty"], ["job-dirty-orphan"])
        self.assertEqual(res["kept_active"], ["job-active"])

        self.assertFalse(os.path.exists(wt_clean_orphan["path"]))
        self.assertTrue(os.path.isdir(wt_active["path"]))
        self.assertTrue(os.path.isdir(wt_dirty_orphan["path"]))
        self.assertEqual([w["job_id"] for w in worktrees.list_active(self.root)], ["job-active", "job-dirty-orphan"])

    def test_recovery_and_cleanup_refuse_a_siblings_git_pointer(self):
        first = worktrees.create(self.root, "first")["path"]
        second = worktrees.create(self.root, "second")["path"]
        with open(os.path.join(second, ".git")) as source, open(os.path.join(first, ".git"), "w") as target:
            target.write(source.read())
        with self.assertRaises(ValueError):
            worktrees.existing(self.root, "first", first)
        with self.assertRaises(RuntimeError):
            worktrees.remove(self.root, "first", force=True)
        self.assertEqual(worktrees.cleanup_stale(self.root, ["second"])["removed"], [])
        self.assertTrue(os.path.isdir(first))
        self.assertEqual(worktrees.existing(self.root, "second"), second)

    def test_refuses_bad_job_ids_and_refs(self):
        for bad in ("../escape", "/abs", "-flag", ".hidden", "a..b", "a/b", "", "x" * 65, "bad id"):
            with self.subTest(job_id=bad):
                with self.assertRaises(ValueError):
                    worktrees.create(self.root, bad)
                with self.assertRaises(ValueError):
                    worktrees.remove(self.root, bad)
        with self.assertRaises(ValueError):
            worktrees.create(self.root, "good-1", base_ref="--detach")

    def test_refuses_symlinked_worktrees_dir(self):
        outside = os.path.join(self.tmp.name, "outside")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(self.root, ".lab-work"))

        with self.assertRaises(ValueError):
            worktrees.base_dir(self.root)
        with self.assertRaises(ValueError):
            worktrees.create(self.root, "job-1")
        with self.assertRaises(ValueError):
            worktrees.list_active(self.root)
        with self.assertRaises(ValueError):
            worktrees.remove(self.root, "job-1")

    def test_never_overwrite_an_existing_ignore_file_or_create_a_visible_checkout(self):
        base = worktrees.base_dir(self.root)
        os.mkdir(base)
        with open(os.path.join(base, ".gitignore"), "w") as f:
            f.write("!visible\n")
        with self.assertRaisesRegex(ValueError, "ignored"):
            worktrees.create(self.root, "visible")
        self.assertFalse(os.path.exists(os.path.join(base, "visible")))

    def test_legacy_checkout_moves_on_retry_without_losing_edits(self):
        path = worktrees.create(self.root, "old")["path"]
        legacy = os.path.join(os.path.realpath(self.root), ".claude", "worktrees", "old")
        os.makedirs(os.path.dirname(legacy))
        _git(self.root, "worktree", "move", path, legacy)
        with open(os.path.join(legacy, "draft"), "w") as f:
            f.write("first attempt")
        self.assertEqual(worktrees.existing(self.root, "old", legacy), path)
        self.assertEqual(worktrees.existing(self.root, "old", legacy), path)
        with open(os.path.join(path, "draft")) as f:
            self.assertEqual(f.read(), "first attempt")
        self.assertFalse(_git(self.root, "status", "--porcelain").strip())


class ServeLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(self.tmp.name, "state")

    def test_exclusive_lock_blocks_second_and_allows_after_release(self):
        # probe_serve_lock does not create state/serve.lock if absent
        worktrees.probe_serve_lock(self.state)
        self.assertFalse(os.path.exists(os.path.join(self.state, "serve.lock")))

        lock1 = worktrees.acquire_serve_lock(self.state)
        self.addCleanup(lock1.release)
        self.assertEqual(lock1.pid, os.getpid())
        with open(lock1.path, encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), str(os.getpid()))

        # Second concurrent acquisition fails cleanly naming the running PID
        with self.assertRaises(worktrees.ServeLockError) as ctx:
            worktrees.acquire_serve_lock(self.state)
        self.assertIn(str(os.getpid()), str(ctx.exception))
        self.assertEqual(ctx.exception.pid, os.getpid())

        # probe_serve_lock also detects the held lock naming the running PID
        with self.assertRaises(worktrees.ServeLockError) as pctx:
            worktrees.probe_serve_lock(self.state)
        self.assertIn(str(os.getpid()), str(pctx.exception))

        # Releasing allows a subsequent lock (and context manager releases cleanly)
        lock1.release()
        with worktrees.acquire_serve_lock(self.state) as lock2:
            self.assertEqual(lock2.pid, os.getpid())
            with self.assertRaises(worktrees.ServeLockError):
                worktrees.acquire_serve_lock(self.state)

        # After context exit, lock can be acquired again
        lock3 = worktrees.acquire_serve_lock(self.state)
        lock3.release()

    def test_another_process_reports_the_lock_holder(self):
        with worktrees.acquire_serve_lock(self.state):
            child = subprocess.run([sys.executable, "-c", """
import worktrees, sys
try:
    worktrees.probe_serve_lock(sys.argv[1])
except worktrees.ServeLockError as exc:
    print(exc.pid)
""", self.state], cwd=os.path.join(APP, "app"), capture_output=True, text=True, timeout=5, check=True)
            self.assertEqual(child.stdout.strip(), str(os.getpid()))

    def test_refuses_pipes_and_hard_links_without_truncating_the_target(self):
        os.makedirs(self.state, exist_ok=True)
        path = os.path.join(self.state, "serve.lock")
        target = os.path.join(self.state, "other")
        with open(target, "w") as f:
            f.write("keep")
        os.mkfifo(path)
        for link in (False, True):
            if link:
                os.unlink(path)
                os.link(target, path)
            for check in (worktrees.probe_serve_lock, worktrees.acquire_serve_lock):
                with self.assertRaises(OSError):
                    check(self.state)
        with open(target) as f:
            self.assertEqual(f.read(), "keep")

    def test_refuses_symlinked_serve_lock(self):
        os.makedirs(self.state, exist_ok=True)
        target = os.path.join(self.tmp.name, "real.lock")
        with open(target, "w", encoding="utf-8") as f:
            f.write("99999\n")
        os.symlink(target, os.path.join(self.state, "serve.lock"))

        with self.assertRaises(OSError):
            worktrees.acquire_serve_lock(self.state)
        with self.assertRaises(OSError):
            worktrees.probe_serve_lock(self.state)

    def test_second_lab_serve_process_rejected_with_running_pid(self):
        root = os.path.join(self.tmp.name, "project")
        os.makedirs(root)
        env = dict(
            os.environ,
            PATH="/usr/bin:/bin",
            XDG_STATE_HOME=os.path.join(self.tmp.name, "xdg"),
            HOME=os.path.join(self.tmp.name, "home"),
        )
        env.pop("LAB_DIR", None)
        env.pop("RESEARCH_LAB_HOME", None)
        subprocess.run(
            [sys.executable, os.path.join(APP, "lab.py"), "init", root, "--name", "LockTest"],
            check=True,
            capture_output=True,
            env=env,
        )
        lab = os.path.join(root, "lab")
        srv1 = subprocess.Popen(
            [sys.executable, os.path.join(APP, "lab.py"), "serve", lab, "--port", "0"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        try:
            server_json = os.path.join(lab, "state", "server.json")
            for _ in range(200):
                if os.path.exists(server_json) or srv1.poll() is not None:
                    break
                time.sleep(0.05)
            if srv1.poll() is not None:
                self.fail("first server exited unexpectedly: " + srv1.communicate()[1])

            # A second lab serve on the same project (even with a different port) must fail naming srv1.pid
            srv2 = subprocess.run(
                [sys.executable, os.path.join(APP, "lab.py"), "serve", lab, "--port", "0"],
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
            )
            self.assertNotEqual(srv2.returncode, 0)
            self.assertIn(str(srv1.pid), srv2.stderr)
        finally:
            srv1.terminate()
            try:
                srv1.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                srv1.kill()
                srv1.communicate()
                raise

        # After clean shutdown of srv1, serve.lock is released and can be acquired immediately
        with worktrees.acquire_serve_lock(os.path.join(lab, "state")) as lk:
            self.assertEqual(lk.pid, os.getpid())


class WorktreeWiringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.root)
        self.head = _init_repo(self.root)
        self.lab = os.path.join(self.root, "lab")
        self.state = os.path.join(self.lab, "state")
        os.makedirs(self.state, exist_ok=True)
        self.lab_json = os.path.join(self.lab, "lab.json")
        self._write_cfg({"project": "WTTest"})

        self.rules_file = os.path.join(self.state, "rules.json")
        self.jobs_dir = os.path.join(self.state, "jobs")
        patches = [
            mock.patch.multiple(
                project,
                LAB=self.lab,
                ROOT=self.root,
                STATE=self.state,
                CONFIG=self.lab_json,
                PAGES=os.path.join(self.lab, "pages"),
                _CACHE=dict(mtime=None, value=None),
            ),
            mock.patch.multiple(
                server,
                ROOT=self.root,
                STATE=self.state,
                RULE_LIVE={},
            ),
            mock.patch.multiple(rules, FILE=self.rules_file, STATE=self.state),
            mock.patch.multiple(joblib, DIR=self.jobs_dir, STATE=self.state),
            mock.patch.multiple(jobkeep, DIR=self.jobs_dir),
            mock.patch.object(worklib, "PATH", os.path.join(self.state, "work.json")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _write_cfg(self, data):
        with open(self.lab_json, "w", encoding="utf-8") as f:
            json.dump(data, f)
        project._CACHE["mtime"] = None

    def test_hand_worktrees_config_validation(self):
        self.assertIn("hand_worktrees", project.KEYS)

        cfg, problems = project.check_config({})
        self.assertFalse(cfg["hand_worktrees"])
        self.assertEqual(problems, [])

        cfg, problems = project.check_config({"hand_worktrees": True})
        self.assertTrue(cfg["hand_worktrees"])
        self.assertEqual(problems, [])

        for bad in ("yes", 1, 0, None, []):
            with self.subTest(bad=bad):
                cfg, problems = project.check_config({"hand_worktrees": bad})
                self.assertFalse(cfg["hand_worktrees"])
                self.assertTrue(any("hand_worktrees" in p for p in problems), problems)

        cfg, problems = project.check_config("not-a-dict")
        self.assertFalse(cfg["hand_worktrees"])
        self.assertTrue(problems)

    def test_hand_worktree_prepare_opt_in_and_opt_out(self):
        # Default (hand_worktrees: false) skips worktree creation
        item_off = {"id": "j0000001", "kind": "job", "who": "worker"}
        self.assertIsNone(server.hand_worktree_prepare(item_off))
        self.assertNotIn("worktree", item_off)
        self.assertEqual(worktrees.list_active(self.root), [])

        # Opt-in (hand_worktrees: true) creates worktree for Hand jobs
        self._write_cfg({"project": "WTTest", "hand_worktrees": True})
        item_on = {"id": "j0000002", "kind": "job", "who": "worker"}
        wt_path = server.hand_worktree_prepare(item_on)
        self.assertIsNotNone(wt_path)
        self.assertEqual(item_on["worktree"], wt_path)
        self.assertTrue(os.path.isdir(wt_path))

        # Also accepts dict shape with job=True and who="worker"
        item_job_flag = {"id": "j0000003", "job": True, "who": "worker"}
        wt_path2 = server.hand_worktree_prepare(item_job_flag)
        self.assertIsNotNone(wt_path2)
        self.assertEqual(item_job_flag["worktree"], wt_path2)

        # Reviewer job is not a Hand job -> skipped
        item_rev = {"id": "j0000004", "kind": "job", "who": "referee"}
        self.assertIsNone(server.hand_worktree_prepare(item_rev))
        self.assertNotIn("worktree", item_rev)

        # Non-git ROOT -> skipped
        nongit = os.path.join(self.tmp.name, "nongit")
        os.makedirs(nongit)
        with mock.patch.object(server, "ROOT", nongit):
            item_ng = {"id": "j0000005", "kind": "job", "who": "worker"}
            self.assertIsNone(server.hand_worktree_prepare(item_ng))
            self.assertNotIn("worktree", item_ng)

    def test_retry_reuses_only_its_original_managed_checkout(self):
        self._write_cfg({"hand_worktrees": True})
        item = dict(id="j0000008", kind="job", who="worker")
        path = worktrees.create(self.root, item["id"])["path"]  # crash before the queue saved the path
        edited = os.path.join(path, "draft")
        with open(edited, "w") as f:
            f.write("first attempt")
        self.assertEqual(server.hand_worktree_prepare(item), path)
        self.assertEqual(server.hand_worktree_prepare(dict(item)), path)
        with self.assertRaises(ValueError):
            server.hand_worktree_prepare(dict(item, worktree=self.root))
        with self.assertRaises(ValueError):
            server.hand_worktree_prepare(dict(item, id="j0000009"))
        with open(edited) as f:
            self.assertEqual(f.read(), "first attempt")
        _git(self.root, "worktree", "lock", path)
        with self.assertRaises(ValueError):
            server.hand_worktree_prepare(item)
        _git(self.root, "worktree", "unlock", path)
        _git(path, "update-ref", "-d", worktrees.START)
        with self.assertRaises(ValueError):
            server.hand_worktree_prepare(item)

    def test_missing_worktree_is_not_replaced_or_redirected_to_root(self):
        self._write_cfg({"hand_worktrees": True})
        item = dict(id="j0000009", kind="job", who="worker")
        path = server.hand_worktree_prepare(item)
        worktrees.remove(self.root, item["id"])
        with self.assertRaises(ValueError):
            server.hand_worktree_prepare(item)
        self.assertFalse(os.path.exists(path))

    def test_rule_follow_uses_worktree_cwd_and_shared_lab_dir(self):
        self._write_cfg({"project": "WTTest", "hand_worktrees": True})
        item = {
            "id": "j0000010",
            "kind": "job",
            "who": "worker",
            "name": "wt-run",
            "request": "check cwd",
            "status": "running",
            "started": time.time(),
            "limit_s": 60,
        }
        rules.change(lambda items: items.append(dict(item)))
        captured = {}

        class FakeProc:
            pid = 424242
            def poll(self):
                return 0
            def wait(self, timeout=None):
                return 0

        def fake_start(family, cmd, *, cwd=None, env=None, stdout=None, **kw):
            captured["cwd"] = cwd
            captured["lab_dir"] = (env or {}).get("LAB_DIR")
            if stdout:
                stdout.write(json.dumps({"type": "result", "subtype": "success", "result": "ok"}) + "\n")
                stdout.flush()
            return FakeProc()

        with mock.patch.dict(os.environ, {"LAB_RULE_STUB": "true"}), \
                mock.patch.object(server.castlib, "provider_start", side_effect=fake_start), \
                mock.patch.object(server, "arch_wake"):
            server.rule_follow(item, adopt=False)

        self.assertIn("worktree", item)
        self.assertEqual(captured["cwd"], item["worktree"])
        self.assertEqual(captured["lab_dir"], self.lab)
        # Clean worktree was automatically removed on job_close
        self.assertFalse(os.path.exists(item["worktree"]))

        # A stale queue entry must not direct a retry or the closing diff into another folder.
        item["worktree"] = self.root
        with mock.patch.dict(os.environ, {"LAB_RULE_STUB": "true"}), \
                mock.patch.object(server.castlib, "provider_start") as start, \
                mock.patch.object(worktrees, "diff_summary") as diff, mock.patch.object(server, "arch_wake"):
            server.rule_follow(item)
        start.assert_not_called()
        diff.assert_not_called()

    def test_job_close_diff_summary_cleans_clean_and_preserves_dirty(self):
        self._write_cfg({"project": "WTTest", "hand_worktrees": True})
        os.makedirs(self.jobs_dir, exist_ok=True)

        # 1. Clean Hand job worktree -> removed on close
        clean_item = {"id": "j0000020", "kind": "job", "who": "worker", "name": "clean-job", "started": time.time()}
        clean_wt = server.hand_worktree_prepare(clean_item)
        rules.change(lambda items: items.append(dict(clean_item, status="running")))
        clean_out = os.path.join(self.jobs_dir, "j0000020.jsonl")
        with open(clean_out, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "result", "subtype": "success", "result": "all clean"}) + "\n")

        with mock.patch.object(server, "arch_wake"):
            server.job_close(clean_item, clean_out, False, None)

        self.assertFalse(os.path.exists(clean_wt))
        clean_rec = next(i for i in rules.load() if i["id"] == "j0000020")
        self.assertTrue(clean_rec["worktree_removed"])
        self.assertFalse(clean_rec["worktree_diff"]["dirty"])

        # 2. Dirty Hand job worktree that does not apply to the project -> preserved on close with diff_summary recorded (test_hand_merge_back.py has the one that does)
        dirty_item = {"id": "j0000021", "kind": "job", "who": "worker", "name": "dirty-job", "started": time.time()}
        dirty_wt = server.hand_worktree_prepare(dirty_item)
        with open(os.path.join(dirty_wt, "code.py"), "w", encoding="utf-8") as f:
            f.write("x = 123\n")
        with open(os.path.join(self.root, "code.py"), "w", encoding="utf-8") as f:
            f.write("x = 9\n")
        rules.change(lambda items: items.append(dict(dirty_item, status="running")))
        dirty_out = os.path.join(self.jobs_dir, "j0000021.jsonl")
        with open(dirty_out, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "result", "subtype": "success", "result": "edited code"}) + "\n")

        with mock.patch.object(server, "arch_wake"):
            server.job_close(dirty_item, dirty_out, False, None)

        self.assertTrue(os.path.isdir(dirty_wt))
        dirty_rec = next(i for i in rules.load() if i["id"] == "j0000021")
        self.assertFalse(dirty_rec["worktree_removed"])
        self.assertTrue(dirty_rec["worktree_diff"]["dirty"])
        self.assertIn("code.py", dirty_rec["worktree_diff"]["changed_paths"])
        with open(joblib.report_file("j0000021"), encoding="utf-8") as f:
            rep_text = f.read()
        self.assertIn("Worktree preserved", rep_text)
        self.assertIn("code.py", rep_text)

        # Verify job_closed events carry worktree_diff and worktree_removed
        evts = events.tail(self.state, kind="job_closed", limit=10)
        by_id = {e["id"]: e for e in evts}
        self.assertTrue(by_id["j0000020"]["worktree_removed"])
        self.assertFalse(by_id["j0000020"]["worktree_diff"]["dirty"])
        self.assertFalse(by_id["j0000021"]["worktree_removed"])
        self.assertTrue(by_id["j0000021"]["worktree_diff"]["dirty"])

    def test_worktrees_reconcile_preserves_checkouts_when_queue_is_unreadable(self):
        with mock.patch.object(rules, "FILE", os.path.join(self.root, "damaged.json")):
            with open(rules.FILE, "w") as f:
                f.write("[")
            with mock.patch.object(worktrees, "cleanup_stale") as cleanup:
                self.assertIn("error", server.worktrees_reconcile())
                cleanup.assert_not_called()

    def test_worktrees_reconcile_prunes_clean_orphans_only(self):
        wt_active = worktrees.create(self.root, "j0000030")
        wt_clean_orphan = worktrees.create(self.root, "j0000031")
        wt_dirty_orphan = worktrees.create(self.root, "j0000032")
        with open(os.path.join(wt_dirty_orphan["path"], "code.py"), "w", encoding="utf-8") as f:
            f.write("x = 777\n")

        rules.change(lambda items: items.extend([
            {"id": "j0000030", "kind": "job", "who": "worker", "status": "running"},
            {"id": "j0000031", "kind": "job", "who": "worker", "status": "done"},
        ]))

        res = server.worktrees_reconcile()
        self.assertEqual(res["removed"], ["j0000031"])
        self.assertEqual(res["kept_dirty"], ["j0000032"])
        self.assertEqual(res["kept_active"], ["j0000030"])
        self.assertFalse(os.path.exists(wt_clean_orphan["path"]))
        self.assertTrue(os.path.isdir(wt_active["path"]))
        self.assertTrue(os.path.isdir(wt_dirty_orphan["path"]))


if __name__ == "__main__":
    unittest.main()
