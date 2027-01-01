"""Unit tests for per-Hand git worktree isolation and single-instance serve.lock (app/worktrees.py)."""
import os
import subprocess
import sys
import tempfile
import time
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "app"))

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
        claude_dir = os.path.join(self.root, ".claude")
        os.makedirs(claude_dir)
        os.symlink(outside, os.path.join(claude_dir, "worktrees"))

        with self.assertRaises(ValueError):
            worktrees.base_dir(self.root)
        with self.assertRaises(ValueError):
            worktrees.create(self.root, "job-1")
        with self.assertRaises(ValueError):
            worktrees.list_active(self.root)
        with self.assertRaises(ValueError):
            worktrees.remove(self.root, "job-1")

    def test_refuses_symlinked_claude_dir(self):
        outside = os.path.join(self.tmp.name, "outside-claude")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(self.root, ".claude"))

        with self.assertRaises(ValueError):
            worktrees.base_dir(self.root)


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
            self.assertIsNone(srv1.poll(), "first server exited unexpectedly")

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


if __name__ == "__main__":
    unittest.main()
