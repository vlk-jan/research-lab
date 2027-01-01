"""Offline unit tests for Phase 1b: tools/jobs.py, app/bound.py, and rci guard/doctor hooks.

Uses a fake `rci` executable on PATH and temporary git repos — never contacts any real cluster.
"""
import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "app"))
sys.path.insert(0, os.path.join(APP, "tools"))

import bound  # noqa: E402
import guard  # noqa: E402
import jobs  # noqa: E402


def _make_executable(folder, name, body):
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    os.chmod(path, 0o755)
    return path


class TestJobsSubmitAndReconcile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rci-jobs-test-")
        self.bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin_dir, exist_ok=True)
        self.log_file = os.path.join(self.tmp, "rci-args.json")
        self.env = {
            "PATH": self.bin_dir + os.pathsep + "/usr/bin:/bin",
            "RCI_LOG": self.log_file,
        }

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _install_fake_rci(self, py_body):
        script = f"#!{sys.executable}\nimport json, os, sys\n{py_body}\n"
        return _make_executable(self.bin_dir, "rci", script)

    def test_submit_parses_job_id_and_passes_expect_tree(self):
        self._install_fake_rci(
            "open(os.environ['RCI_LOG'], 'w').write(json.dumps(sys.argv[1:]))\n"
            "print('Submitted batch job 1234567')\n"
        )
        tree = "a" * 40
        res = jobs.submit(["sbatch", "run.sh"], root=self.tmp, expect_tree=tree, env=self.env)
        self.assertTrue(res["ok"])
        self.assertEqual(res["job_id"], "1234567")
        self.assertEqual(res["code"], 0)
        self.assertIn("1234567", res["out"])
        recorded = json.loads(open(self.log_file, encoding="utf-8").read())
        self.assertEqual(recorded, ["submit", "--expect-tree", tree, "sbatch", "run.sh"])

    def test_submit_parses_parsable_job_id_and_avoids_double_rci(self):
        self._install_fake_rci(
            "open(os.environ['RCI_LOG'], 'w').write(json.dumps(sys.argv[1:]))\n"
            "print('987654;rci')\n"
        )
        tree = "b" * 40
        res = jobs.submit(["rci", "submit", "train.sh"], root=self.tmp, expect_tree=tree, env=self.env)
        self.assertTrue(res["ok"])
        self.assertEqual(res["job_id"], "987654")
        recorded = json.loads(open(self.log_file, encoding="utf-8").read())
        self.assertEqual(recorded, ["submit", "--expect-tree", tree, "train.sh"])

    def test_submit_failure_and_missing_rci(self):
        self._install_fake_rci("sys.stderr.write('tree mismatch\\n')\nsys.exit(2)\n")
        res = jobs.submit(["run.sh"], root=self.tmp, expect_tree="c" * 40, env=self.env)
        self.assertFalse(res["ok"])
        self.assertIsNone(res["job_id"])
        self.assertEqual(res["code"], 2)
        self.assertIn("tree mismatch", res["err"])

        missing_env = {"PATH": os.path.join(self.tmp, "empty-bin")}
        os.makedirs(missing_env["PATH"], exist_ok=True)
        res2 = jobs.submit(["run.sh"], root=self.tmp, env=missing_env)
        self.assertFalse(res2["ok"])
        self.assertIsNone(res2["job_id"])
        self.assertEqual(res2["code"], -1)

    def test_reconcile_parses_sacct_and_hides_rci_cleanup(self):
        self._install_fake_rci(
            "open(os.environ['RCI_LOG'], 'w').write(json.dumps(sys.argv[1:]))\n"
            "print('1001|COMPLETED|0:0|train-exp1')\n"
            "print('1002|RUNNING|0:0|eval-exp1')\n"
            "print('1003|COMPLETED|0:0|rci-cleanup')\n"
            "print('1004|COMPLETED|0:0|rci-cleanup-1001')\n"
            "print('1005|CANCELLED by 1000|0:15|aborted')\n"
        )
        got = jobs.reconcile(["1001", "1002", "1003", "1004", "1005"], env=self.env)
        recorded = json.loads(open(self.log_file, encoding="utf-8").read())
        self.assertEqual(
            recorded,
            [
                "--",
                "sacct",
                "-X",
                "-j",
                "1001,1002,1003,1004,1005",
                "--parsable2",
                "--noheader",
                "--format=JobIDRaw,State,ExitCode,JobName",
            ],
        )
        self.assertEqual(set(got.keys()), {"1001", "1002", "1005"})
        self.assertEqual(got["1001"], {"state": "completed", "exit_code": "0:0", "name": "train-exp1"})
        self.assertEqual(got["1002"], {"state": "running", "exit_code": "0:0", "name": "eval-exp1"})
        self.assertEqual(got["1005"], {"state": "cancelled", "exit_code": "0:15", "name": "aborted"})

    def test_reconcile_unreachable_exit_255_and_timeout_and_missing(self):
        self._install_fake_rci("sys.stderr.write('ssh: connect to host rci: Network is unreachable\\n')\nsys.exit(255)\n")
        got = jobs.reconcile(["2001", "2002"], env=self.env)
        self.assertEqual(got["2001"]["state"], "unknown")
        self.assertEqual(got["2002"]["state"], "unknown")

        self._install_fake_rci("import time\ntime.sleep(5)\n")
        got_timeout = jobs.reconcile(["2001"], env=self.env, timeout=0.2)
        self.assertEqual(got_timeout["2001"]["state"], "unknown")

        empty_dir = os.path.join(self.tmp, "no-bins")
        os.makedirs(empty_dir, exist_ok=True)
        got_missing = jobs.reconcile(["2001"], env={"PATH": empty_dir})
        self.assertEqual(got_missing["2001"]["state"], "unknown")

    def test_reconcile_direct_sacct_fallback(self):
        _make_executable(
            self.bin_dir,
            "sacct",
            f"#!{sys.executable}\nprint('3001|FAILED|1:0|myjob')\nprint('3002|COMPLETED|0:0|rci-cleanup')\n",
        )
        got = jobs.reconcile(["3001", "3002"], env={"PATH": self.bin_dir})
        self.assertEqual(got, {"3001": {"state": "failed", "exit_code": "1:0", "name": "myjob"}})


class TestBound(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bound-test-")
        self.state_dir = os.path.join(self.tmp, "state")
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo, exist_ok=True)
        self._git("init", "-q")
        self._git("config", "user.email", "test@example.com")
        self._git("config", "user.name", "Test")
        with open(os.path.join(self.repo, "train.py"), "w", encoding="utf-8") as f:
            f.write("print('v1')\n")
        self._git("add", "train.py")
        self._git("commit", "-q", "-m", "initial")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _git(self, *args):
        r = subprocess.run(
            ["git", "-C", self.repo, *args],
            check=True,
            capture_output=True,
            text=True,
        )
        return r.stdout.strip()

    def test_git_tree_ignores_commit_id_and_tracks_working_edits(self):
        head_commit = self._git("rev-parse", "HEAD")
        t1 = bound.git_tree(self.repo)
        self.assertNotEqual(t1, head_commit)
        self.assertEqual(t1, self._git("rev-parse", "HEAD^{tree}"))

        # A new commit over the same tree (via commit-tree) changes commit id, not tree hash.
        new_commit = self._git("commit-tree", t1, "-p", head_commit, "-m", "same tree")
        self._git("update-ref", "HEAD", new_commit)
        self.assertNotEqual(self._git("rev-parse", "HEAD"), head_commit)
        self.assertEqual(bound.git_tree(self.repo), t1)

        # Unstaged edit changes git_tree without mutating the real git index.
        with open(os.path.join(self.repo, "train.py"), "w", encoding="utf-8") as f:
            f.write("print('v2')\n")
        t2 = bound.git_tree(self.repo)
        self.assertNotEqual(t2, t1)
        self.assertEqual(self._git("diff", "--cached", "--name-only"), "")

    def test_bind_and_verify_detects_tampering_and_mismatches(self):
        key = b"secret-server-key-32-bytes-long!"
        tree = bound.git_tree(self.repo)
        argv = ["sbatch", "--partition", "gpu", "run.sh"]
        machine = "rci"

        entry = bound.bind(self.state_dir, "exp-1", argv=argv, machine=machine, tree=tree, key=key)
        self.assertIn("mac", entry)
        self.assertTrue(bound.verify(self.state_dir, "exp-1", argv=argv, machine=machine, tree=tree, key=key))

        # Changed argv, machine, tree, exp_name, or key must fail verification.
        self.assertFalse(bound.verify(self.state_dir, "exp-1", argv=["sbatch", "other.sh"], machine=machine, tree=tree, key=key))
        self.assertFalse(bound.verify(self.state_dir, "exp-1", argv=argv, machine="other-box", tree=tree, key=key))
        self.assertFalse(bound.verify(self.state_dir, "exp-1", argv=argv, machine=machine, tree="0" * 40, key=key))
        self.assertFalse(bound.verify(self.state_dir, "exp-2", argv=argv, machine=machine, tree=tree, key=key))
        self.assertFalse(bound.verify(self.state_dir, "exp-1", argv=argv, machine=machine, tree=tree, key=b"wrong-key"))

        # Tampering with bound.json must fail verification.
        bound_path = os.path.join(self.state_dir, "bound.json")
        raw = json.loads(open(bound_path, encoding="utf-8").read())
        raw["exp-1"]["mac"] = "0" * 64
        with open(bound_path, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        self.assertFalse(bound.verify(self.state_dir, "exp-1", argv=argv, machine=machine, tree=tree, key=key))

        # Forged copy under a different exp_name must fail verification.
        bound.bind(self.state_dir, "exp-1", argv=argv, machine=machine, tree=tree, key=key)
        raw = json.loads(open(bound_path, encoding="utf-8").read())
        raw["exp-forged"] = dict(raw["exp-1"])
        with open(bound_path, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        self.assertFalse(bound.verify(self.state_dir, "exp-forged", argv=argv, machine=machine, tree=tree, key=key))

    def test_bind_and_verify_refuse_symlink(self):
        key = b"secret-key"
        real_file = os.path.join(self.tmp, "outside.json")
        with open(real_file, "w", encoding="utf-8") as f:
            f.write("{}")
        os.makedirs(self.state_dir, exist_ok=True)
        link_path = os.path.join(self.state_dir, "bound.json")
        os.symlink(real_file, link_path)

        with self.assertRaises(OSError):
            bound.bind(self.state_dir, "exp-1", argv=["echo", "hi"], machine="rci", tree="a" * 40, key=key)
        self.assertFalse(bound.verify(self.state_dir, "exp-1", argv=["echo", "hi"], machine="rci", tree="a" * 40, key=key))

    def test_probe_caps_parses_argv_and_sbatch(self):
        script = """#!/bin/bash
#SBATCH --partition=gpufast
#SBATCH -t 02:00:00
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=32G
python train.py
"""
        caps_script = bound.probe_caps([], script_text=script)
        self.assertEqual(
            caps_script,
            {
                "partition": "gpufast",
                "time": "02:00:00",
                "gres": "gpu:1",
                "cpus_per_task": 8,
                "mem": "32G",
            },
        )

        # CLI argv overrides #SBATCH directives.
        argv = ["rci", "submit", "-p", "gpu", "--time=04:30:00", "--gres", "gpu:2", "-c16", "--mem=64G", "run.sh"]
        caps_override = bound.probe_caps(argv, script_text=script)
        self.assertEqual(
            caps_override,
            {
                "partition": "gpu",
                "time": "04:30:00",
                "gres": "gpu:2",
                "cpus_per_task": 16,
                "mem": "64G",
            },
        )


class TestRciGuardAndDoctor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rci-guard-test-")
        self.lab = os.path.join(self.tmp, "lab")
        os.makedirs(os.path.join(self.lab, "state"), exist_ok=True)
        with open(os.path.join(self.lab, "lab.json"), "w", encoding="utf-8") as f:
            json.dump({"project": "Test", "machines": []}, f)
        with open(os.path.join(self.lab, "cast.json"), "w", encoding="utf-8") as f:
            json.dump({"cast": []}, f)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _check_open_bash(self, cmd):
        d = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.tmp}
        why = guard.git_refusal(d, self.tmp)
        if why:
            return why
        return guard.program_refusal(d, self.tmp, "lab", os.path.join(self.lab, "state", "notes"), APP)

    def test_guard_refuses_rci_remote_git_push_and_protected_writes(self):
        self.assertIsNotNone(self._check_open_bash("rci -- git push"))
        self.assertIsNotNone(self._check_open_bash("rci -- 'git push origin main'"))
        self.assertIsNotNone(self._check_open_bash("rci -- rm -rf lab/lab.json"))
        self.assertIsNotNone(self._check_open_bash("rci -- 'rm -rf lab/lab.json'"))

    def test_guard_allows_safe_readonly_rci(self):
        self.assertIsNone(self._check_open_bash("rci status"))
        self.assertIsNone(self._check_open_bash("rci -- squeue -u me"))

    def test_doctor_reports_rci_note_when_slurm_configured(self):
        import lab as lab_cli

        out = io.StringIO()
        args = types.SimpleNamespace(lab=self.lab)
        fake_cfg = {
            "project": "Test",
            "port": 8000,
            "problems": [],
            "private": True,
            "private_images": False,
            "second_model": {"family": "claude"},
            "machines": [{"name": "rci", "kind": "slurm", "ssh": []}],
        }
        with (
            mock.patch.object(lab_cli, "use_lab", return_value=self.lab),
            mock.patch.dict(sys.modules, {
                "cast": mock.Mock(
                    CODEX_FAMILIES=("chatgpt", "metacentrum"),
                    registry=lambda: {},
                    forbidden=lambda f: None,
                    project=mock.Mock(config=lambda: fake_cfg),
                ),
                "papers_web": mock.Mock(tex_program=lambda t: None),
                "agy": mock.Mock(problem=lambda: None, version=lambda: ""),
                "engines": mock.Mock(families=lambda c: ()),
                "project": mock.Mock(config=lambda: fake_cfg, LAB=self.lab, ROOT=self.tmp, PAGES=os.path.join(self.lab, "pages")),
                "server": mock.Mock(sandbox_missing=lambda *a: None, portraits=lambda: ({}, {})),
            }),
            mock.patch.object(lab_cli.shutil, "which", side_effect=lambda name: "/usr/local/bin/rci" if name == "rci" else None),
            contextlib.redirect_stdout(out),
        ):
            lab_cli.cmd_doctor(args)
        text = out.getvalue()
        self.assertIn("note     rci", text)
        self.assertIn("/usr/local/bin/rci", text)


if __name__ == "__main__":
    unittest.main()
