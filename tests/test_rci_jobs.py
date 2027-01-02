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
import time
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
            "assert os.environ['RCI_EXPECT_TREE'] == sys.argv[3]\n"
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
            "print('9999|COMPLETED|0:0|unrelated')\n"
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

    def test_reported_snapshot_resolves_only_one_unambiguous_commit(self):
        commit = self._git("rev-parse", "HEAD")
        tree = self._git("rev-parse", "HEAD^{tree}")
        report = f"rci: job 123  commit {commit[:10]}  snapshot /home/test/.rci/runs/a  cleanup 124\n"
        self.assertEqual(bound.reported_snapshot(self.repo, report + "123\n", ["123"]),
                         dict(job="123", prefix=commit[:10], commit=commit, tree=tree))
        self.assertEqual(bound.reported_snapshot(self.repo, report.replace(commit[:10], tree[:10]), ["123"]),
                         dict(job="123", prefix=tree[:10]))
        for output, ids in ((report * 2, ["123"]), (report, ["123", "124"]), (report, ["124"]),
                            (report.split("snapshot")[0], ["123"]), (report.replace(commit[:10], "HEAD"), ["123"])):
            self.assertIsNone(bound.reported_snapshot(self.repo, output, ids))

    def test_snapshot_script_uses_only_regular_files_from_the_bound_tree(self):
        path = os.path.join(self.repo, "job.batch")
        with open(path, "w") as f:
            f.write("  #SBATCH -p cpu\n")
        os.symlink("job.batch", path + ".link")
        tree = bound.git_tree(self.repo)
        with open(path, "w") as f:
            f.write("changed")
        argv = ["rci", "submit"]
        self.assertEqual(bound.snapshot_script(self.repo, tree, argv + ["job.batch"]), "  #SBATCH -p cpu\n")
        for bad in ("job.batch.link", "../job.batch", "*.batch", "missing"):
            self.assertEqual(bound.snapshot_script(self.repo, tree, argv + [bad]), "")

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

    def test_git_tree_sees_an_edit_in_the_second_the_index_was_written(self):
        self._git("config", "core.trustctime", "false")
        path, trees = os.path.join(self.repo, "train.py"), []
        for text in ("print('v3')\n", "print('v4')\n"):   # the same size
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            os.utime(path, (1e9, 1e9))
            if not trees:
                self._git("add", "train.py")
                os.utime(os.path.join(self.repo, ".git", "index"), (1e9, 1e9))
            trees.append(bound.git_tree(self.repo))
        self.assertNotEqual(*trees)

    def test_approval_counts_untracked_inputs_even_when_status_hides_them(self):
        self._git("config", "status.showUntrackedFiles", "no")
        before = bound.git_tree(self.repo)
        with open(os.path.join(self.repo, "parameters.json"), "w") as f:
            f.write("{}")
        self.assertEqual(self._git("status", "--porcelain"), "")
        self.assertNotEqual(bound.git_tree(self.repo), before)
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

    def test_bind_never_replaces_a_damaged_history(self):
        path = os.path.join(self.state_dir, "bound.json")
        os.makedirs(self.state_dir, exist_ok=True)
        for raw in (b'{"exp-0": {"tree":', b"[]", b'{"a": {}, "a": {}}', b"\xff", b""):
            with self.subTest(raw=raw):
                with open(path, "wb") as f:
                    f.write(raw)
                with self.assertRaisesRegex(OSError, "bound.json"):
                    bound.bind(self.state_dir, "exp-1", argv=["echo"], machine="rci", tree="a" * 40, key=b"key")
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), raw)

    def test_probe_limits_use_effective_options_and_array_concurrency(self):
        script = "#!/bin/bash\n#SBATCH -p gpu -t04:00:00 --gres=gpu:a100:1\ntrain\n#SBATCH -G8"

        def problems(*opts):
            return bound.probe_problems(["rci", "submit", *opts, "train.batch", "--gpus=8"], script, partitions=["gpu"])

        self.assertEqual(problems("-a0-99%1"), [])
        self.assertEqual(problems("-a1-199:2%1", "-t240"), [])
        self.assertEqual(problems("-N1", "-n2", "-a1-49,70%1", "-t240:00"), [])
        for option in ("-t0", "-t04:00:01", "-t241", "-a1-101%1", "-a0-99%2", "-a0-1", "-a0-2%0",
                       "-a3-1", "-a1-100:0", "-a0-999999999", "-n101", "-N2", "-G1", "--gres=gpu:h200:1",
                       "--gres=gpu:2", "--gres=gpu:1,gpu:1", "--gpus-per-socket=1", "-pother", "--exclusive",
                       "--unknown=3", "--ntasks-per-node=100", "-N1-2"):
            with self.subTest(option=option):
                self.assertTrue(problems(option))

    def test_probe_rejects_unverifiable_requests(self):
        cmd = ["rci", "submit", "-p", "cpu", "-t5", "train.batch"]
        for script in ("", None, "#SBATCH --unknown\ntrain", "#SBATCH --time='\ntrain", "#SBATCH hetjob\ntrain",
                       "#SBATCH -t1 -t2\ntrain", "#SBATCH --gpus-per-task=1 -n2\ntrain"):
            with self.subTest(script=script):
                self.assertTrue(bound.probe_problems(cmd, script, partitions=["cpu"]))
        for argv in (" ".join(cmd), ["sbatch", "job"], cmd[:-1], cmd[:-1] + ["../job"], ["rci", "submit", "job"]):
            self.assertTrue(bound.probe_problems(argv, "train", partitions=["cpu"]))
        self.assertTrue(bound.probe_problems(cmd, "train", partitions=[]))
        self.assertEqual(bound.probe_problems(cmd, "train", partitions=["cpu"]), [])
        self.assertEqual(bound.probe_problems(["rci", "submit", "-ph200", "-t5", "-Gh200:1", "job"], "train", partitions=["h200"]), [])

    def test_probe_caps_end_at_script_and_first_executable_line(self):
        script = """#!/bin/bash
# training
#SBATCH -a 0-19%4 --gpus-per-node=a100:2
#SBATCH -N2 -n 8

python train.py
#SBATCH --gpus=1 --time=1
"""
        cmd = "/opt/bin/rci submit -J train --array=1-7:2%2 'job file.batch' --gpus=9 -t5"
        self.assertEqual(bound.batch_script(cmd), "job file.batch")
        caps = bound.probe_caps(cmd, script)
        self.assertEqual(caps["array"], "1-7:2%2")
        self.assertEqual(caps["gpus_per_node"], "a100:2")
        self.assertEqual((caps["nodes"], caps["ntasks"]), ("2", "8"))
        self.assertIsNone(caps.get("gpus"))
        self.assertIsNone(caps["time"])
        self.assertEqual(bound.probe_caps("sbatch -G4 -- job.sh -G1")["gpus"], "4")
        self.assertIsNone(bound.batch_script("sbatch --wrap 'echo run.sh'"))
        self.assertIsNone(bound.batch_script("sbatch --unknown data.sh job.sh"))
        self.assertTrue(bound.export_problem(["--unknown", "value", "--export=NONE", "job.sh"]))
        self.assertIsNone(bound.probe_caps("python run.py -t10")["time"])
        self.assertEqual(bound.probe_caps("sbatch --cpus-per-task=² job.sh")["cpus_per_task"], "²")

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

    def test_doctor_inspects_launchers_without_running_them(self):
        import lab as lab_cli
        path = os.path.join(self.tmp, "rci")
        self.assertIn("not installed", lab_cli.rci_note(None))
        self.assertIn("unable to inspect", lab_cli.rci_note(path))
        with open(path, "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        self.assertIn("Update rci-config", lab_cli.rci_note(path))
        with open(path, "a") as f:
            f.write("echo $RCI_EXPECT_TREE\n")
        self.assertIn("RCI_EXPECT_TREE detected", lab_cli.rci_note(path))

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
            mock.patch.object(lab_cli, "use_lab", return_value=self.lab), mock.patch.object(lab_cli, "doctor_devices"),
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
                "server": mock.Mock(sandbox_missing=lambda *a: None, portraits=lambda: ({}, {}), guard_root=lambda: os.path.join(self.tmp, "no-private-folder")),
            }),
            mock.patch.object(lab_cli.shutil, "which", side_effect=lambda name: "/usr/local/bin/rci" if name == "rci" else None),
            mock.patch.object(lab_cli, "doctor_service"),
            contextlib.redirect_stdout(out),
        ):
            lab_cli.cmd_doctor(args)
        text = out.getvalue()
        self.assertIn("note     rci", text)
        self.assertIn("/usr/local/bin/rci", text)


class TestBoundServerWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tests_dir = os.path.join(APP, "tests")
        if tests_dir not in sys.path:
            sys.path.insert(0, tests_dir)
        import test_judge_first as J  # noqa: E402
        import seal  # noqa: E402
        import server  # noqa: E402

        cls.J = J
        cls.X = J.X
        cls.seal = seal
        cls.server = server

    def setUp(self):
        J, server, seal = self.J, self.server, self.seal
        st = os.path.join(J.LAB, "state")
        for f in ("experiments.json", "rules.json", "work.json", bound.FILE_NAME):
            p = os.path.join(st, f)
            if os.path.exists(p):
                os.remove(p)
        shutil.rmtree(os.path.join(st, "log"), ignore_errors=True)
        J.write_page()
        seal.start()
        self.addCleanup(self._cleanup_state)

    def _cleanup_state(self):
        self.seal.KEY = None
        self.X.sealed = None
        p = os.path.join(self.server.STATE, bound.FILE_NAME)
        if os.path.exists(p):
            os.remove(p)

    def test_bound_check_matches_and_detects_dirty_tree_argv_machine(self):
        tmp = tempfile.mkdtemp(prefix="bound-check-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        repo = os.path.join(tmp, "repo")
        state = os.path.join(tmp, "state")
        os.makedirs(repo, exist_ok=True)
        os.makedirs(state, exist_ok=True)
        subprocess.run(["git", "-C", repo, "init", "-q"], check=True)
        subprocess.run(["git", "-C", repo, "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", repo, "config", "user.name", "Test"], check=True)
        train_py = os.path.join(repo, "train.py")
        with open(train_py, "w", encoding="utf-8") as f:
            f.write("print('v1')\n")
        subprocess.run(["git", "-C", repo, "add", "train.py"], check=True)
        subprocess.run(["git", "-C", repo, "commit", "-q", "-m", "init"], check=True)

        argv = ["rci", "submit", "run.sh"]
        machine = "rci"
        with (
            mock.patch.object(self.server, "ROOT", repo),
            mock.patch.object(self.server, "STATE", state),
        ):
            self.assertFalse(self.server.bound_check("exp-1", argv, machine))
            self.assertTrue(self.server.bound_check("exp-1", ["echo", "run"], machine))

            tree = bound.git_tree(repo)
            self.seal.CLICKS["exp-1"] = {"tree": tree}
            bound.bind(state, "exp-1", argv=argv, machine=machine, tree=tree, key=self.seal.KEY)
            self.assertTrue(self.server.bound_check("exp-1", argv, machine))

            # Dirty working tree -> fails
            with open(train_py, "w", encoding="utf-8") as f:
                f.write("print('v2')\n")
            self.assertFalse(self.server.bound_check("exp-1", argv, machine))

            # Restored working tree -> passes again
            with open(train_py, "w", encoding="utf-8") as f:
                f.write("print('v1')\n")
            self.assertTrue(self.server.bound_check("exp-1", argv, machine))

            # Changed argv or machine -> fails
            self.assertFalse(self.server.bound_check("exp-1", ["rci", "submit", "other.sh"], machine))
            self.assertFalse(self.server.bound_check("exp-1", argv, "other-box"))

    def test_caps_summary_only_reads_the_batch_file(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(self.server, "ROOT", root):
            for name, directive in [("job.batch", "--array=1-8%2 -Ga100:2"), ("data.sh", "--time=1")]:
                with open(os.path.join(root, name), "w") as f:
                    f.write("#SBATCH " + directive + "\n")
            caps = self.server._probe_launch_caps(dict(argv=["rci", "submit", "job.batch", "data.sh", "-t1"]))
            self.assertEqual(caps, {"array": "1-8%2", "gpus": "a100:2"})
            summary = self.server._caps_summary(caps)
            self.assertIn("1-8%2", summary)
            self.assertIn("a100:2", summary)

    def test_exp_header_surfaces_sbatch_and_argv_caps(self):
        J, X, server = self.J, self.X, self.server
        script_path = os.path.join(J.PROJECT, "run_slurm.sh")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(
                "#!/bin/bash\n"
                "#SBATCH --partition=gpufast\n"
                "#SBATCH -t 02:00:00\n"
                "#SBATCH --gres=gpu:1\n"
                "#SBATCH --cpus-per-task=8\n"
                "#SBATCH --mem=32G\n"
                "python3 run.py\n"
            )
        self.addCleanup(lambda: os.path.exists(script_path) and os.remove(script_path))

        X.make_ready(J.NAME, ["rci", "submit", "--time=04:00:00", "run_slurm.sh"], where="rci", minutes=240)
        J.judge("may launch")
        X.settle(J.NAME)

        with mock.patch.object(server.REQ, "browser", True, create=True):
            head, _rec = server.exp_header(J.NAME)
        self.assertIn('id="exp-approve"', head)
        self.assertIn("Slurm caps:", head)
        self.assertIn("partition gpufast", head)
        self.assertIn("time 04:00:00", head)
        self.assertIn("gres gpu:1", head)
        self.assertIn("cpus 8", head)
        self.assertIn("mem 32G", head)

    def test_exp_header_warns_when_code_tree_changed_since_approval(self):
        J, X, server, seal = self.J, self.X, self.server, self.seal
        probe_file = os.path.join(J.PROJECT, "bound_probe.py")
        with open(probe_file, "w", encoding="utf-8") as f:
            f.write("x = 1\n")
        self.addCleanup(lambda: os.path.exists(probe_file) and os.remove(probe_file))

        J.ready()
        J.judge("may launch")
        X.settle(J.NAME)
        self.assertIsNone(X.approve(J.NAME, seal=seal.sign))
        tree = bound.git_tree(J.PROJECT)
        bound.bind(server.STATE, J.NAME, argv=["echo", "run"], machine="ws-alpha", tree=tree, key=seal.KEY)

        with mock.patch.object(server.REQ, "browser", True, create=True):
            head_clean, _ = server.exp_header(J.NAME)
        self.assertNotIn("Code tree changed since approval", head_clean)

        with open(probe_file, "w", encoding="utf-8") as f:
            f.write("x = 2\n")
        with mock.patch.object(server.REQ, "browser", True, create=True):
            head_dirty, _ = server.exp_header(J.NAME)
        self.assertIn("Code tree changed since approval", head_dirty)

    def call_approve(self, launch=mock.Mock(return_value=False)):
        """The owner's click. launch stands in for the start it makes; None lets the real one run."""
        J, X, server = self.J, self.X, self.server
        st = X.status(J.NAME)
        cmd = X.cost_mark(st["ready"]["argv"])
        shown = server.shown_mark(st)
        payload = json.dumps({
            "token": "ok",
            "cmd": cmd,
            "shown": shown,
            "bars_hash": st["marks"]["bars_hash"],
            "cost_hash": st["marks"]["cost_hash"],
        }).encode("utf-8")
        sent = []
        handler = mock.Mock()
        handler.headers = {"Content-Length": str(len(payload)), "Sec-Fetch-Site": "same-origin"}
        handler.rfile = io.BytesIO(payload)
        handler.client_address = ("127.0.0.1", 12345)
        handler.send = lambda body, ct, code=200, headers=None: sent.append((code, json.loads(body)))
        import owner as owner_mod
        with (
            mock.patch.object(server, "approve_refusal", return_value=None),
            mock.patch.object(server, "lab_launch", launch or server.lab_launch),
        ):
            server.H._do_POST(handler, f"/api/experiment/{J.NAME}/approve", owner_mod)
        return sent[-1]

    def test_rci_binding_failure_revokes_the_click(self):
        J, X, server = self.J, self.X, self.server
        J.ready("rci", argv=["rci", "submit", "train.sh"])
        J.judge("may launch")
        X.settle(J.NAME)
        with mock.patch.object(bound, "bind", side_effect=OSError("disk full")):
            self.assertIn("error", self.call_approve()[1])
        self.assertNotIn(J.NAME, self.seal.CLICKS)
        self.assertIsNone(X.status(J.NAME)["seen"])

    def test_damaged_binding_history_is_kept_and_named(self):
        J, X, server = self.J, self.X, self.server
        path = os.path.join(server.STATE, bound.FILE_NAME)
        with open(path, "w") as f:
            f.write('{"older": {')
        J.ready("rci", argv=["rci", "submit", "train.sh"])
        J.judge("may launch")
        X.settle(J.NAME)
        self.assertIn("state/bound.json", self.call_approve()[1]["error"])
        self.assertNotIn(J.NAME, self.seal.CLICKS)
        with open(path) as f:
            self.assertEqual(f.read(), '{"older": {')
        with mock.patch.object(server, "all_pages", return_value=[]), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertTrue(server.check())
        self.assertRegex(out.getvalue(), r"STATE \S*state/bound\.json: .*Restore a valid file")

    def test_deleted_binding_stops_a_deferred_start(self):
        J, X, server = self.J, self.X, self.server
        J.ready("rci", argv=["rci", "submit", "train.sh"])
        J.judge("may launch")
        X.settle(J.NAME)
        self.assertEqual(self.call_approve(), (200, {"ok": True}))
        os.remove(os.path.join(server.STATE, bound.FILE_NAME))
        with mock.patch.object(X, "launch_record", return_value=False) as record:
            self.assertFalse(server.lab_launch(J.NAME))
            record.assert_not_called()
        self.assertNotIn(J.NAME, self.seal.CLICKS)
        self.assertIsNone(X.status(J.NAME)["seen"])

    def test_rci_script_export_respects_cli_override(self):
        script = "#!/bin/bash\n#SBATCH --export=NONE\ntrain\n"
        self.assertTrue(bound.export_problem(["job.batch"], script))
        self.assertIsNone(bound.export_problem(["--export=ALL", "job.batch"], script))
        self.assertIsNone(bound.export_problem(["job.batch"], "train\n#SBATCH --export=NONE"))

    def test_rci_export_must_keep_snapshot_metadata(self):
        for args in (["--export=ALL"], ["--export", "ALL,MODE=test"], ["--", "--export=data"], ["-J", "train", "run.sh", "--export=data"]):
            self.assertIsNone(bound.export_problem(args))
        for args in (["--export=NONE"], ["--export", "MODE=ALL"], ["--export"], ["--export=NONE", "--export=ALL"],
                     ["--wrap", "echo ok", "--export=NONE"], ["-o", "logs/out", "--export=NONE", "train.sh"]):
            self.assertTrue(bound.export_problem(args))
        J, X = self.J, self.X
        J.ready("rci", argv=["rci", "submit", "--export=NONE", "train.sh"])
        J.judge("may launch")
        X.settle(J.NAME)
        self.assertIn("RCI_SNAPSHOT", self.call_approve()[1]["error"])
        self.assertNotIn(J.NAME, self.seal.CLICKS)

    def test_probe_limits_are_advisory_and_recorded_from_the_approved_tree(self):
        J, X, server = self.J, self.X, self.server
        path = os.path.join(J.PROJECT, "probe98.batch")
        with open(path, "w") as f:
            f.write("#!/bin/bash\n#SBATCH -p cpu -t 10\necho ok\n")
        self.addCleanup(os.remove, path)
        J.ready("rci", argv=["rci", "submit", "probe98.batch"])
        J.judge("may launch")
        X.settle(J.NAME)
        machine = dict(name="rci", label="Cluster", kind="slurm", partitions=["cpu"], ssh=["rci"])
        with mock.patch.object(server, "machines_cfg", return_value=[machine]), \
                mock.patch.object(server.REQ, "browser", True, create=True), mock.patch.object(server, "emit_event") as event:
            self.assertNotIn("Probe limits", server.exp_header(J.NAME)[0])
            machine["probe_partitions"] = ["cpu"]
            self.assertIn("Within the configured limits", server.exp_header(J.NAME)[0])
            machine["probe_partitions"] = ["gpu"]
            self.assertIn("Select one partition", server.exp_header(J.NAME)[0])
            self.assertEqual(self.call_approve(), (200, {"ok": True}))
            event.assert_any_call("probe_checked", name=J.NAME, tree=self.seal.CLICKS[J.NAME]["tree"],
                                  problems=["Select one partition explicitly allowed for probes."])

    def cluster(self):
        """A Lab whose machine `rci` is a cluster, and the launcher on PATH: as ~/rci-config's `rci submit`, without the cluster."""
        import project
        bin_dir = tempfile.mkdtemp(prefix="fake-rci-")
        self.addCleanup(shutil.rmtree, bin_dir, True)
        _make_executable(bin_dir, "rci", """#!/bin/bash
set -euo pipefail
[ "$1" = submit ]
idx=$(mktemp); cp "$(git rev-parse --git-path index)" "$idx" 2>/dev/null || rm "$idx"
GIT_INDEX_FILE=$idx git add -A; tree=$(GIT_INDEX_FILE=$idx git write-tree); rm -f "$idx"
sha=$(git commit-tree "$tree" -m "rci snapshot")
if [ -n "${RCI_EXPECT_TREE:-}" ] && [ "$tree" != "$RCI_EXPECT_TREE" ]; then
    echo "rci: snapshot differs from the approved Git tree; submission stopped" >&2; exit 1
fi
printf '%s\\n' "${RCI_EXPECT_TREE:-}" "$@" >"$(dirname "$0")/seen"
echo "rci: job 4711  commit ${sha:0:10}  snapshot /home/u/.rci/runs/proj-${sha:0:8}  cleanup 4712" >&2
echo 4711
""")
        machine = dict(name="rci", label="Cluster", kind="slurm", ssh=["rci"], partitions=[], gpu_cap=None)
        who = {f"GIT_{role}_{k}": v for role in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "Test"), ("EMAIL", "test@example.org"))}
        for p in (mock.patch.object(project, "config", return_value=dict(project.config(), machines=[machine])),
                  mock.patch.dict(os.environ, who, PATH=bin_dir + os.pathsep + "/usr/bin:/bin"), mock.patch.object(self.server, "news_add")):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("RCI_EXPECT_TREE", None)
        return os.path.join(bin_dir, "seen")

    def quota_cluster(self):
        """cluster(), asked over a fake ssh that runs the command here; the home quota command of its machine prints the file returned."""
        import project
        server = self.server
        bin_dir = os.path.dirname(self.cluster())
        _make_executable(bin_dir, "ssh", '#!/bin/bash\nexec bash -c "${@: -1}"\n')
        _make_executable(bin_dir, "timeout", '#!/bin/bash\nshift; exec "$@"\n')   # coreutils, which a cluster has and this computer may not
        quota = os.path.join(bin_dir, "quota")
        cfg, problems = project.check_config(dict(machines=[dict(name="rci", label="Cluster", kind="slurm", home_quota=dict(command=f"cat '{quota}'"))]))
        self.assertEqual(problems, [])
        project.config.return_value["machines"] = cfg["machines"]
        for p in (mock.patch.dict(server.STATUS, hosts={}), mock.patch.dict(server.PREV, clear=True)):
            p.start()
            self.addCleanup(p.stop)

        def say(text):
            with open(quota, "w") as f:
                f.write(text)
            server.poll_once()
        return say

    def test_a_full_home_holds_the_launch_and_an_unreadable_quota_only_warns(self):
        J, X, server = self.J, self.X, self.server
        quota = self.quota_cluster()
        quota("95 100\n")
        for argv in (["rci", "submit", "train.sh"], ["rci submit train.sh"]):
            with self.subTest(argv=argv):
                self.setUp()
                quota("95 100\n")
                J.ready("rci", argv=argv)
                J.judge("may launch")
                X.settle(J.NAME)
                self.assertEqual(self.call_approve(launch=None), (200, {"ok": True}))
                self.assertIsNone(X.load()[J.NAME].get("launch"))
                self.assertEqual(self.seal.CLICKS[J.NAME]["left"], 4)   # the click is kept
                self.assertRegex(X.state_line(X.status(J.NAME)), r"^held: the home folder on Cluster is 95% full")
                self.assertIn("the home folder on Cluster is 95% full", server.exp_header(J.NAME)[0])
                told = [c.args[1] for c in server.news_add.call_args_list if "95% full" in c.args[1]]
                self.assertFalse(server.lab_launch(J.NAME))   # the next look
                self.assertEqual(len(told), len([c for c in server.news_add.call_args_list if "95% full" in c.args[1]]))   # told once
                quota("50 100\n")
                self.assertTrue(server.lab_launch(J.NAME))
                self.wait_for_exit()
                self.assertNotIn("held", X.load()[J.NAME])
                with open(X.run_log(J.NAME)) as f:
                    self.assertNotIn("home quota", f.read())
                server.news_add.reset_mock()
        for text in ("", "quota: cannot reach the server\n", "12 0\n", "nan 100\n"):
            with self.subTest(text=text):
                self.setUp()
                quota(text)
                self.approve_and_launch(["rci", "submit", "train.sh"])
                with open(X.run_log(J.NAME)) as f:
                    self.assertIn("# note: the home quota on Cluster could not be read before this start", f.read())
                self.assertTrue(any("the home quota on Cluster could not be read" in c.args[1] for c in server.news_add.call_args_list))
                server.news_add.reset_mock()

    def test_a_full_home_holds_a_forced_launch_and_says_so(self):
        import owner
        J, X, server = self.J, self.X, self.server
        self.quota_cluster()("99.6 100\n")
        J.ready("rci", argv=["rci", "submit", "train.sh"])
        X.change(lambda d: d[J.NAME]["ready"].update(force=dict(reason="deadline", t=time.time())))
        with mock.patch.object(server, "approve_refusal", return_value=None):
            r = owner.force_allow(None, J.NAME, dict(cmd=X.force_mark(X.load()[J.NAME]["ready"])))
        self.assertIn("the home folder on Cluster is 99% full", r["error"])
        self.assertIsNone(X.load()[J.NAME].get("launch"))

    def test_the_home_quota_is_checked_only_for_its_cluster_and_while_recent(self):
        server = self.server
        quota = self.quota_cluster()
        quota("95 100\n")
        st = dict(command="python x.py", cost=dict(request=dict(machines=["cluster"])))
        self.assertIn("95% full", server.home_quota("RCI", st)[0])
        self.assertIn("95% full", server.home_quota(None, st)[0])   # named in the Setup alone
        self.assertIn("95% full", server.home_quota("local", dict(st, command="sbatch a.sh"))[0])
        self.assertIn("95% full", server.home_quota("local", st)[0])   # the Setup asks for it all the same
        server.STATUS["hosts"]["rci"]["checked"] -= 3 * server.POLL_S
        self.assertEqual(server.home_quota("rci", st)[0], "")
        self.assertIn("could not be read", server.home_quota("rci", st)[1])
        server.machines_cfg()[0]["home_quota"] = None
        self.assertEqual(server.home_quota("rci", st), ("", ""))
        self.assertNotIn("#home", server.probe_cmd(server.machines_cfg()[0]))

    def test_a_submit_that_names_no_cluster_waits_for_the_home_it_lands_in(self):
        import project
        J, X, server = self.J, self.X, self.server
        quota = self.quota_cluster()
        quota("99 100\n")
        first = server.machines_cfg()[0]
        two = [first, dict(first, name="meta", label="Meta", ssh=["meta"], home_quota=dict(first["home_quota"], command="echo 10 100"))]
        box = dict(name="dasenka", label="Dasenka", kind="box", ssh=[])
        for name, text in (("outer.sh", '#!/bin/bash\nbash "$(dirname "$0")/inner.sh"\n'), ("inner.sh", "rci submit train.sh\n"), ("top.py", 'run(["bash", "outer.sh"])\n'),
                           ("plain.sh", "# bash inner.sh\npython x.py\n"), ("loop.sh", "bash loop.sh\n")):
            path = os.path.join(J.PROJECT, name)
            with open(path, "w") as f:
                f.write(text)
            self.addCleanup(os.remove, path)
        on = lambda *names: dict(request=dict(machines=list(names)))  # noqa: E731
        project.config.return_value["machines"] = [*two, box]
        with mock.patch.object(server, "ssh", side_effect=lambda alias, cmd: subprocess.run(["bash", "-c", cmd], capture_output=True, text=True).stdout):
            server.poll_once()
        for where, command, cost, want in (("local", "rci submit a.sh", {}, True), ("dasenka", "sbatch a.sh", {}, True), (None, "sbatch a.sh", {}, True),
                                           ("local", "sbatch a.sh", on("cluster"), True), ("local", "sbatch a.sh", on("meta"), False), ("local", "sbatch a.sh", on("meta", "rci"), True),
                                           ("local", "python x.py", on("rci"), True), ("elsewhere", "python x.py", on("rci"), True), ("dasenka", "python x.py", on("dasenka", "rci"), False),
                                           ("local", "bash inner.sh", {}, True), ("local", "bash outer.sh", {}, True), ("local", "python top.py", {}, True), ("local", "bash -c 'bash outer.sh'", {}, True),
                                           ("local", "bash plain.sh", {}, False), ("local", "bash loop.sh", {}, False), ("local", "python x.py", {}, False), ("Meta", "rci submit a.sh", {}, False), ("rci", "x", {}, True)):
            with self.subTest(where=where, command=command, cost=cost):
                self.assertEqual("the home folder on Cluster is 99% full" in server.home_quota(where, dict(command=command, cost=cost))[0], want)
        server.STATUS["hosts"]["rci"]["home"] = None
        self.assertEqual(server.home_quota("local", dict(command="bash outer.sh", cost={})), ("", "the home quota on Cluster could not be read before this start"))
        project.config.return_value["machines"] = [first]   # one cluster, two levels of wrappers, through the click
        quota("99 100\n")
        J.ready("local", argv=["bash", "outer.sh"])
        J.judge("may launch")
        X.settle(J.NAME)
        self.assertEqual(self.call_approve(launch=None), (200, {"ok": True}))
        self.assertIsNone(X.load()[J.NAME].get("launch"))
        self.assertRegex(X.state_line(X.status(J.NAME)), "^held: the home folder on Cluster is 99% full")
        first["home_quota"] = None
        with mock.patch.object(X, "slurm_target") as look:   # nothing is even looked at
            self.assertEqual(server.home_quota("local", dict(command="bash outer.sh", cost={})), ("", ""))
            look.assert_not_called()

    def probe_cluster(self, **machine):
        """quota_cluster() with probes allowed on its partition cpu, and a fake squeue; queue(*rows) makes its rows the last answer."""
        import chat_pick
        forget = lambda: os.path.lexists(chat_pick.path()) and os.remove(chat_pick.path())  # noqa: E731  the probes of another test
        forget()
        self.addCleanup(forget)
        asked = mock.patch.object(self.server, "PROBE_ASK_S", 0, create=True)   # an answer of this fake queue is asked for when it is given
        asked.start()
        self.addCleanup(asked.stop)
        self.quota_cluster()("10 100\n")
        bin_dir = os.environ["PATH"].split(os.pathsep)[0]
        rows = os.path.join(bin_dir, "rows")
        _make_executable(bin_dir, "squeue", f"#!/bin/bash\ncat '{rows}'\n")
        self.server.machines_cfg()[0].update(dict(probe_partitions=["cpu"]), **machine)
        for name, directives in (("probe.batch", "-p cpu -t 10"), ("gpu.batch", "-p cpu -t 10 -G 1"), ("long.batch", "-p cpu -t 300")):
            path = os.path.join(self.J.PROJECT, name)
            with open(path, "w") as f:
                f.write(f"#!/bin/bash\n#SBATCH {directives}\necho ok\n")
            self.addCleanup(os.remove, path)

        def queue(*jobs):
            with open(rows, "w") as f:
                f.write("".join(f"{i}|probe|{state}|0:00|10:00|cpu|1;gres/gpu:{gpus}|1|4G|n1\n" for i, state, gpus in jobs))
            self.server.poll_once()
        queue()
        return queue

    def offer_probe(self, script="probe.batch"):
        J, X = self.J, self.X
        X.make_ready(J.NAME, ["rci", "submit", script], where="rci", minutes=10, until_exit=True, probe=True)
        J.judge("may launch")
        X.settle(J.NAME)

    def open_probes(self, *jobs, ended=None):
        """Other pages whose last run is a probe on the cluster, with these job ids."""
        launches = {f"other-{i}": dict(launch=dict(t=5, by="lab", where="Cluster", probe=True, job=job, jobs=[job]), ended=ended) for i, job in enumerate(jobs)}
        self.X.change(lambda d: d.update(launches))
        self.addCleanup(self.X.change, lambda d: [d.pop(k, None) for k in launches])

    def test_a_probe_within_the_limits_starts_and_is_told(self):
        J, X, server = self.J, self.X, self.server
        self.probe_cluster()
        self.offer_probe()
        self.assertIn("declared a probe", server.exp_header(J.NAME)[0])
        self.assertFalse(server.lab_launch(J.NAME))   # within every limit, and still not without the owner's click
        self.assertEqual(self.call_approve(launch=None), (200, {"ok": True}))
        self.wait_for_exit()
        ln = X.load()[J.NAME]["launch"]
        self.assertTrue(ln["probe"])
        self.assertEqual(ln["job"], "4711")
        self.assertTrue(any(f"started the probe {J.NAME}" in c.args[1] for c in server.news_add.call_args_list))
        self.assertIn("It is a probe", server.exp_header(J.NAME)[1])

    def test_a_probe_over_a_limit_never_starts(self):
        J, X, server = self.J, self.X, self.server
        self.probe_cluster()
        self.offer_probe("long.batch")
        self.assertIn("at most 240 minutes", server.exp_header(J.NAME)[0])
        self.assertIn("at most 240 minutes", self.call_approve(launch=None)[1]["error"])
        self.assertNotIn(J.NAME, self.seal.CLICKS)
        self.assertIsNone(X.load()[J.NAME].get("launch"))
        for argv, machine, want in ((["rci submit probe.batch"], {}, "separate words"), (["rci", "submit", "probe.batch"], dict(probe_partitions=[]), "probe_partitions"),
                                    (["rci", "submit", "--array=0-100", "probe.batch"], {}, "100 tasks"), (["rci", "submit", "-G2", "probe.batch"], {}, "one GPU")):
            with self.subTest(argv=argv, machine=machine), mock.patch.dict(server.machines_cfg()[0], machine):
                self.assertIn(want, server.probe_hold(dict(argv=argv, where="rci", probe=True)))

    def test_a_forced_probe_keeps_its_limits(self):
        import owner
        J, X, server = self.J, self.X, self.server
        self.probe_cluster()
        self.offer_probe("long.batch")
        X.change(lambda d: d[J.NAME]["ready"].update(force=dict(reason="deadline", t=time.time())))
        with mock.patch.object(server, "approve_refusal", return_value=None):
            r = owner.force_allow(None, J.NAME, dict(cmd=X.force_mark(X.load()[J.NAME]["ready"])))
        self.assertIn("at most 240 minutes", r["error"])
        self.assertIsNone(X.load()[J.NAME].get("launch"))
        self.assertFalse(server.lab_launch(J.NAME, hand=dict(job="9")))

    def rule(self, ruling="may launch"):
        """A ruling of the Judge, stored with the marks the running Lab stores (app/logbook.py)."""
        import cast
        self.J.judge(ruling)
        cast.log_change("referee", cast.log_read("referee")[-1]["run"], lambda r: dict(r, **self.X.marks_of(self.J.PAGE)))

    def test_a_forced_click_ends_when_the_ready_record_changes(self):
        import owner
        J, X, server = self.J, self.X, self.server
        self.probe_cluster()
        self.offer_probe("long.batch")
        X.change(lambda d: d[J.NAME]["ready"].update(force=dict(reason="deadline", t=time.time())))
        shown = X.load()[J.NAME]["ready"]
        click = X.force_mark(shown)
        for field, value in (("probe", None), ("where", "local"), ("until_exit", False), ("relaunch", True), ("minutes", 300)):
            with self.subTest(field=field):
                X.change(lambda d: d[J.NAME].update(ready={k: v for k, v in dict(shown, **{field: value}).items() if v is not None}))
                with mock.patch.object(server, "approve_refusal", return_value=None):
                    self.assertEqual(owner.force_allow(None, J.NAME, dict(cmd=click)), dict(error=server.CMD_CHANGED))
                self.assertFalse(server.lab_launch(J.NAME, (X.cost_mark(shown["argv"]), click)))
                self.assertIsNone(X.load()[J.NAME].get("launch"))
        self.assertEqual(X.force_mark(dict(shown, reading="done", flags=[dict(id="f1")])), click)   # what the reading check writes

    def test_a_ruling_and_a_click_end_when_the_probe_flag_or_the_machine_changes(self):
        J, X, server = self.J, self.X, self.server
        self.probe_cluster()
        self.offer_probe()
        shown = X.load()[J.NAME]["ready"]
        for field, value in (("probe", None), ("where", "local")):
            with self.subTest(field=field):
                X.change(lambda d: d[J.NAME].update(ready=shown))
                self.rule()
                self.assertTrue(X.status(J.NAME)["judge_ok"])
                self.assertIsNone(X.approve(J.NAME, seal=self.seal.sign))
                X.change(lambda d: d[J.NAME].update(ready={k: v for k, v in dict(shown, **{field: value}).items() if v is not None}))
                st = X.status(J.NAME)
                self.assertFalse(st["judge_ok"] or st["judge_here"] or st["offer"])
                self.assertIn("the machine or the probe declaration changed", " ".join(X.missing(st)[0]))
                self.assertFalse(server.lab_launch(J.NAME))
                J.finish_rule_runs()
                self.assertIn("judge queued", X.settle(J.NAME))
                self.rule()   # the click was for the other record
                self.assertFalse(server.lab_launch(J.NAME))
                self.assertIsNone(X.load()[J.NAME].get("launch"))
        # a Lab without these gates keeps a ruling as before
        server.machines_cfg()[0].update(probe_partitions=[], home_quota=None)
        self.assertNotIn("gates", X.marks_of(J.PAGE))
        self.assertTrue(X.status(J.NAME)["judge_ok"])

    def test_a_refused_promote_leaves_its_open_item(self):
        J, X = self.J, self.X

        def tool(*args):
            with mock.patch.object(sys, "argv", ["experiment.py", *args]), contextlib.redirect_stdout(io.StringIO()):
                X.main()
        probe = dict(launch=dict(t=time.time() - 60, by="lab", where="rci", probe=True), ended=time.time())
        X.change(lambda d: d.update({J.NAME: dict(probe, ready=dict(t=1, done=True, probe=True, argv=["rci", "submit", "probe.batch"]))}))
        X.queue_scoring(J.NAME, 0, probe["launch"]["t"])
        waits = lambda: [w for w in J.open_items() if w["name"] == f"Probe: {J.NAME}"]  # noqa: E731
        self.assertTrue(waits())
        full = ("--", "rci", "submit", "long.batch")
        with self.assertRaisesRegex(SystemExit, "no command after"):
            tool("promote", J.NAME, "--again", *full)
        self.assertTrue(waits())
        J.write_page(setup="- script: run.py")
        with self.assertRaisesRegex(SystemExit, "Complete the page first"):
            tool("promote", J.NAME, *full)
        self.assertTrue(waits())
        J.write_page()
        with mock.patch.object(X, "make_ready", side_effect=OSError("disk full")), self.assertRaises(OSError):
            tool("promote", J.NAME, *full)
        self.assertTrue(waits())
        tool("promote", J.NAME, *full)
        self.assertFalse(waits())

    def test_at_most_three_probes_run_at_once(self):
        J, X, server = self.J, self.X, self.server
        queue = self.probe_cluster()
        self.offer_probe()
        self.open_probes("1", "2", "3")
        self.assertIn("3 probes", self.call_approve(launch=None)[1]["error"])
        self.open_probes("1", "2", "3", ended=9)   # recorded as ended, by hand or by a later launch, while the queue still has one
        self.assertEqual(server.probe_hold(X.load()[J.NAME]["ready"]), "")
        queue(("1", "RUNNING", 0), ("2_[0-3]", "PENDING", 0), ("3", "RUNNING", 0))
        self.assertIn("3 probes", server.probe_hold(X.load()[J.NAME]["ready"]))
        X.change(lambda d: d["other-0"].update(launch=None, history=[dict(launch=d["other-0"]["launch"], ended=9)]))
        self.assertIn("3 probes", server.probe_hold(X.load()[J.NAME]["ready"]))
        queue(("2_[0-3]", "PENDING", 0), ("3", "RUNNING", 0))
        self.assertEqual(server.probe_hold(X.load()[J.NAME]["ready"]), "")
        server.STATUS["hosts"]["rci"]["checked"] -= 3 * server.POLL_S
        self.assertIn("cannot be counted", server.probe_hold(X.load()[J.NAME]["ready"]))

    def start_probe(self, script="probe.batch"):
        self.offer_probe(script)
        self.assertEqual(self.call_approve(launch=None), (200, {"ok": True}))
        self.wait_for_exit()
        return self.X.load()[self.J.NAME]["launch"]

    def test_a_probe_counts_until_the_queue_drops_it_whatever_the_project_says(self):
        J, X, server = self.J, self.X, self.server
        queue = self.probe_cluster(gpu_cap=2)
        ln = self.start_probe("gpu.batch")
        running, gpu = X.load()[J.NAME], dict(argv=["rci", "submit", "gpu.batch"], where="rci", probe=True)
        self.open_probes("1", "2")
        rows = ("1", "RUNNING", 0), ("2", "RUNNING", 0)
        queue(*rows, ("4711", "RUNNING", 1))
        plain = {k: v for k, v in ln.items() if k != "probe"}
        for what, rec in (("no flag", dict(running, launch=plain)), ("ended", dict(running, ended=9, launch=dict(ln, job=None, jobs=[]))), ("another launch", dict(running, launch=dict(plain, t=9, where="local"))), ("gone", None)):
            with self.subTest(what=what):
                X.change(lambda d: d.pop(J.NAME, None) if rec is None else d.update({J.NAME: rec}))
                self.assertIn("3 probes", server.probe_hold(dict(gpu, argv=["rci", "submit", "probe.batch"])))
        self.seal.start()   # a restart forgets every click, and no probe
        queue(*rows, ("4711", "PENDING", 1), ("50", "RUNNING", 1))
        self.assertIn("GPU cap", server.probe_hold(gpu))
        self.assertIn("3 probes", server.probe_hold(dict(gpu, argv=["rci", "submit", "probe.batch"])))
        queue(*rows, ("broken", "RUNNING", 1))   # not a complete answer
        self.assertIn("cannot be counted", server.probe_hold(dict(gpu, argv=["rci", "submit", "probe.batch"])))
        queue(*rows)
        self.assertEqual(server.probe_hold(gpu), "")
        with mock.patch.object(server, "PROBE_ASK_S", 20):   # that answer may have been asked for before the job was submitted
            self.assertIn("3 probes", server.probe_hold(gpu))

    def test_a_probe_whose_job_id_is_not_known_counts_as_any_new_short_job(self):
        import chat_pick
        J, X, server = self.J, self.X, self.server
        queue = self.probe_cluster()
        queue(("50", "RUNNING", 1))
        with mock.patch.object(server.labjobs, "job_in_log", return_value=[]):   # its log was emptied
            self.start_probe()
        X.change(lambda d: (d[J.NAME].update(ended=9), d[J.NAME]["launch"].update(job="1", jobs=["1"]), d.update(other=dict(launch=dict(t=5, where="rci", job="4711"), ended=9))))   # nor do ids an agent wrote settle it
        m, count = server.machines_cfg()[0], lambda: len(server._open_probes(m, server.STATUS["hosts"]["rci"]))  # noqa: E731
        queue(("50", "RUNNING", 1), ("4711", "RUNNING", 0))
        self.assertEqual(count(), 1)
        queue(("50", "RUNNING", 1))
        self.assertEqual(count(), 0)
        key = next(k for k in chat_pick.read() if k.startswith("probe/"))
        queue(("50", "RUNNING", 1), ("4711", "RUNNING", 0))
        chat_pick.put(key, code=1)   # rci refused it and named no job: nothing was submitted
        self.assertEqual(count(), 0)

    def test_the_protected_list_of_probes_is_kept_short_and_needed(self):
        import chat_pick
        J, X, server = self.J, self.X, self.server
        queue = self.probe_cluster()
        chat_pick.put("main", pick=dict(family="claude"))
        chat_pick.put("probe/old/5", machine="rci", t=5, jobs=["9"], exit=6, code=0, queue=[])
        chat_pick.put("probe/live/5", machine="rci", t=5, jobs=["8"], exit=6, code=0, queue=[])
        queue(("8", "RUNNING", 0))
        ln = self.start_probe()
        kept = chat_pick.read()
        self.assertEqual(sorted(kept), ["main", "probe/" + J.NAME + "/" + repr(ln["t"]), "probe/live/5"])
        self.assertEqual({k: kept[f"probe/{J.NAME}/{ln['t']!r}"][k] for k in ("machine", "t", "jobs", "code", "queue")}, dict(machine="rci", t=ln["t"], jobs=["4711"], code=0, queue=["8"]))
        queue()
        with open(chat_pick.path(), "w") as f:
            f.write("{")
        ready = dict(argv=["rci", "submit", "probe.batch"], where="rci", probe=True)
        self.assertIn("cannot be counted", server.probe_hold(ready))
        server._probe_assessment(ready)   # the page is shown all the same

    def test_a_probe_that_cannot_be_kept_does_not_start(self):
        import chat_pick
        J, X, server = self.J, self.X, self.server
        self.probe_cluster()
        self.offer_probe()
        with mock.patch.object(chat_pick, "put_many", side_effect=OSError("disk full")):
            self.call_approve(launch=None)
        self.assertFalse(os.path.exists(os.path.join(os.environ["PATH"].split(os.pathsep)[0], "seen")))   # rci was not called
        self.assertIsNone(X.load()[J.NAME].get("launch"))
        self.assertTrue(server.lab_launch(J.NAME))   # the click is kept
        self.wait_for_exit()

    def test_a_forced_probe_is_kept_too(self):
        import chat_pick
        import owner
        J, X, server = self.J, self.X, self.server
        self.probe_cluster()
        self.offer_probe()
        X.change(lambda d: d[J.NAME]["ready"].update(force=dict(reason="deadline", t=time.time())))
        with mock.patch.object(server, "approve_refusal", return_value=None):
            self.assertEqual(owner.force_allow(None, J.NAME, dict(cmd=X.force_mark(X.load()[J.NAME]["ready"]))), dict(ok=True))
        self.wait_for_exit()
        self.assertEqual([v["jobs"] for k, v in chat_pick.read().items() if k.startswith("probe/")], [["4711"]])

    def test_waiting_probes_count_against_the_gpu_cap(self):
        queue = self.probe_cluster(gpu_cap=2)
        gpu, cpu = (dict(argv=["rci", "submit", s], where="rci", probe=True) for s in ("gpu.batch", "probe.batch"))
        queue(("50", "RUNNING", 1))
        self.assertEqual(self.server.probe_hold(gpu), "")
        self.open_probes("1")   # submitted, not running yet
        self.assertIn("GPU cap", self.server.probe_hold(gpu))
        self.assertEqual(self.server.probe_hold(cpu), "")
        queue(("50", "PENDING", 1), ("1", "RUNNING", 1))   # running now: counted once
        self.assertEqual(self.server.probe_hold(gpu), "")

    def test_a_relaunched_probe_waits_for_a_free_place(self):
        J, X, server = self.J, self.X, self.server
        queue = self.probe_cluster()
        self.offer_probe()
        self.assertEqual(self.call_approve(launch=None), (200, {"ok": True}))
        self.wait_for_exit()
        server.exp_job_ended(f"{J.NAME}|{X.load()[J.NAME]['launch']['t']}|4711", {"completed": 1})
        queue()
        self.open_probes("1", "2", "3")
        with mock.patch.object(sys, "argv", ["experiment.py", "relaunch", J.NAME, "--", "rci", "submit", "probe.batch"]), contextlib.redirect_stdout(io.StringIO()):
            X.main()
        self.assertTrue(X.load()[J.NAME]["ready"]["probe"])   # a probe stays one
        self.assertFalse(server.lab_launch(J.NAME))
        self.assertRegex(X.state_line(X.status(J.NAME)), "^held: 3 probes")
        self.open_probes("1", "2", "3", ended=9)
        self.assertTrue(server.lab_launch(J.NAME))
        self.wait_for_exit()

    def test_a_probe_is_not_scored_and_its_full_run_needs_a_new_ruling_and_click(self):
        J, X, server = self.J, self.X, self.server

        def tool(*args):
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["experiment.py", *args]), contextlib.redirect_stdout(out):
                X.main()
            return out.getvalue()
        queue = self.probe_cluster()
        with self.assertRaisesRegex(SystemExit, "not a probe"):
            tool("promote", J.NAME, "--", "rci", "submit", "long.batch")
        with self.assertRaisesRegex(SystemExit, "needs the command"):
            tool("ready", J.NAME, "--probe", "--where", "rci")
        tool("ready", J.NAME, "--probe", "--where", "rci", "--minutes", "10", "--", "rci", "submit", "probe.batch")
        tool("ready", J.NAME, "--again")
        self.assertTrue(X.load()[J.NAME]["ready"]["probe"])
        J.judge("may launch")
        X.settle(J.NAME)
        with self.assertRaisesRegex(SystemExit, "only the Lab starts"):
            tool("launch", J.NAME, "--job", "5")
        self.assertEqual(self.call_approve(launch=None), (200, {"ok": True}))
        self.wait_for_exit()
        with self.assertRaisesRegex(SystemExit, "recorded as running"):
            tool("promote", J.NAME, "--", "rci", "submit", "long.batch")
        server.exp_job_ended(f"{J.NAME}|{X.load()[J.NAME]['launch']['t']}|4711", {"completed": 1})
        queue()
        st = X.status(J.NAME)
        self.assertEqual(X.state_line(st), "ended: a probe, which is not scored")
        self.assertIn("a probe", X.record_scoring(J.NAME))
        self.assertTrue(X.partial_problem(X.load()[J.NAME], "end checked"))
        self.assertEqual([i for i in X.rules.load() if i.get("because") == X.RULE_ENDED], [])
        self.assertTrue([w for w in J.open_items() if w["name"] == f"Probe: {J.NAME}"])

        said = tool("promote", J.NAME, "--where", "rci", "--minutes", "300", "--", "rci", "submit", "probe.batch")   # even the same command
        self.assertIn("The probe ran", said)
        self.assertFalse([w for w in J.open_items() if w["name"] == f"Probe: {J.NAME}"])
        st = X.status(J.NAME)
        self.assertNotIn("probe", st["ready"])
        self.assertIsNone(st["judge"])   # the Judge ruled on the probe
        self.assertIsNone(st["seen"])
        self.assertFalse(server.lab_launch(J.NAME))
        J.judge("may launch")
        self.assertFalse(server.lab_launch(J.NAME))   # the owner clicked for the probe
        X.settle(J.NAME)
        self.assertEqual(self.call_approve(launch=None), (200, {"ok": True}))
        self.wait_for_exit()
        rec = X.load()[J.NAME]
        self.assertFalse(rec["launch"].get("probe"))
        self.assertTrue(rec["history"][0]["launch"]["probe"])
        self.assertIn("a probe, not scored", X.say(X.status(J.NAME)))

    def wait_for_exit(self):
        for _ in range(200):
            if self.J.NAME not in self.server.EXP_PROCS:
                break
            time.sleep(0.05)
        self.assertNotIn(self.J.NAME, self.server.EXP_PROCS)

    def approve_and_launch(self, argv, where="rci"):
        """The owner's click and the start it makes, until the command has ended; (the approval page, the launch recorded)."""
        J, X, server = self.J, self.X, self.server
        J.ready(where, argv=argv)
        J.judge("may launch")
        X.settle(J.NAME)
        page = server.exp_header(J.NAME)[0]
        self.assertEqual(self.call_approve(launch=None), (200, {"ok": True}))
        self.wait_for_exit()
        self.assertIsNotNone(X.load()[J.NAME].get("launch"), "the click started nothing")
        return page, X.load()[J.NAME]["launch"]

    def test_a_submit_runs_end_to_end_from_the_approved_tree(self):
        seen = self.cluster()
        page, ln = self.approve_and_launch(["rci", "submit", "train.sh"])
        tree = self.seal.CLICKS[self.J.NAME]["tree"]
        with open(seen) as f:
            self.assertEqual(f.read().splitlines(), [tree, "submit", "train.sh"])
        self.assertEqual((ln["by"], ln["where"], ln["command"], ln["exit"], ln["job"], ln["jobs"], ln["followed"]),
                         ("lab", "rci", "rci submit train.sh", 0, "4711", ["4711"], True))
        record = ln["record"]
        self.assertEqual(record["approved_tree"], tree)
        self.assertEqual((record["rci_snapshot"]["job"], record["rci_snapshot"]["tree"]), ("4711", tree))
        self.assertIsNone(self.X.load()[self.J.NAME]["ended"])   # its job still runs
        self.assertNotIn("tree_unbound", record)
        self.assertNotIn("not bound", page)
        self.assertIn("Matches the approved tree", self.server.launch_page(self.J.NAME)[0])
        self.assertNotIn("not bound", self.X.scoring_ask(self.J.NAME))

    def test_a_slurm_launch_without_a_bound_tree_is_shown_and_recorded(self):
        J, X, server = self.J, self.X, self.server
        seen = self.cluster()
        wrapper = os.path.join(J.PROJECT, "wrap.sh")
        with open(wrapper, "w") as f:
            f.write("rci submit train.sh\n")
        self.addCleanup(os.remove, wrapper)
        for argv in (["rci submit train.sh"], ["bash", "wrap.sh"]):
            with self.subTest(argv=argv):
                self.setUp()
                page, ln = self.approve_and_launch(argv)
                self.assertIn("not bound to a Git tree", page)
                with open(seen) as f:
                    self.assertEqual(f.read().splitlines(), ["", "submit", "train.sh"])
                self.assertEqual(ln["job"], "4711")   # warned of, never refused
                self.assertNotIn("approved_tree", ln["record"])
                self.assertIn("not a direct rci submit", ln["record"]["tree_unbound"])
                self.assertIn("not bound to an approved Git tree", server.exp_header(J.NAME)[1])
                self.assertIn("not bound", server.launch_page(J.NAME)[0])
                self.assertIn("not bound to an approved Git tree", X.scoring_ask(J.NAME))

    def test_a_slurm_launch_by_hand_or_forced_records_that_no_tree_was_bound(self):
        J, X, server = self.J, self.X, self.server
        self.cluster()
        X.make_ready(J.NAME, None, where="Cluster", minutes=10)
        J.judge("may launch")
        X.settle(J.NAME)
        self.assertIn("not bound to a Git tree", server.exp_header(J.NAME)[0])
        self.assertIsNone(X.approve(J.NAME, seal=self.seal.sign))
        self.assertTrue(server.lab_launch(J.NAME, hand=dict(job="812")))
        ln = X.load()[J.NAME]["launch"]
        self.assertEqual((ln["by"], ln["job"], ln["record"]["tree_unbound"]), ("hand", "812", "the launch was made by hand"))

        self.setUp()
        J.ready("rci", argv=["rci", "submit", "train.sh"])
        X.change(lambda d: d[J.NAME]["ready"].update(force=dict(reason="deadline", t=time.time())))
        self.assertIn("not bound to a Git tree", server.exp_header(J.NAME)[0])
        rd = X.load()[J.NAME]["ready"]
        with mock.patch.object(server, "subprocess", wraps=subprocess) as proc:
            proc.Popen.side_effect = OSError("offline")
            server.lab_launch(J.NAME, (X.cost_mark(rd["argv"]), X.force_mark(rd)))
        self.assertEqual(X.load()[J.NAME]["launch"]["record"]["tree_unbound"], "the launch was forced")

    def test_a_launch_by_hand_with_its_command_is_recorded_as_not_bound(self):
        J, X, server = self.J, self.X, self.server
        self.cluster()
        J.ready("rci", argv=["rci", "submit", "train.sh"])   # bound only when the Lab starts it
        J.judge("may launch")
        X.settle(J.NAME)
        self.assertEqual(self.call_approve(), (200, {"ok": True}))
        self.assertTrue(server.lab_launch(J.NAME, hand=dict(job="812", argv=["rci", "submit", "train.sh"])))
        self.assertEqual(X.load()[J.NAME]["launch"]["record"]["tree_unbound"], "the launch was made by hand")
        self.assertIn("not bound to an approved Git tree", server.exp_header(J.NAME)[1])

        self.setUp()   # `experiment.py launch --force "<reason>" -- <command>`: recorded without the running Lab
        with mock.patch.object(sys, "argv", ["experiment.py", "launch", J.NAME, "--force", "deadline", "--job", "813", "--", "bash", "wrap.sh"]), \
                mock.patch.object(X, "machine_names", return_value=["rci"]), contextlib.redirect_stdout(io.StringIO()):
            J.write_page(setup=J.SETUP.replace("ws-alpha", "rci"))   # the machine is named in the Setup alone
            X.main()
        self.assertEqual(X.load()[J.NAME]["launch"]["record"]["tree_unbound"], "the launch was forced")

    def test_a_forced_shell_string_or_wrapper_is_shown_and_recorded(self):
        J, X, server = self.J, self.X, self.server
        self.cluster()
        for argv in (["rci submit train.sh"], ["bash", "wrap.sh"]):
            with self.subTest(argv=argv):
                self.setUp()
                J.ready("rci", argv=argv)
                X.change(lambda d: d[J.NAME]["ready"].update(force=dict(reason="deadline", t=time.time())))
                self.assertIn("not bound to a Git tree", server.exp_header(J.NAME)[0])
                rd = X.load()[J.NAME]["ready"]
                with mock.patch.object(server, "subprocess", wraps=subprocess) as proc:
                    proc.Popen.side_effect = OSError("offline")
                    server.lab_launch(J.NAME, (X.cost_mark(rd["argv"]), X.force_mark(rd)))
                self.assertEqual(X.load()[J.NAME]["launch"]["record"]["tree_unbound"], "the launch was forced")

    def test_a_wrapper_started_without_naming_the_cluster_is_shown_and_recorded(self):
        J, X, server = self.J, self.X, self.server
        seen = self.cluster()
        for name, text in (("wrap.sh", "#!/bin/bash\nrci submit train.sh\n"), ("wrap.py", 'import subprocess\nsubprocess.run(["rci", "submit", "train.sh"], check=True)\n')):
            path = os.path.join(J.PROJECT, name)
            with open(path, "w") as f:
                f.write(text)
            self.addCleanup(os.remove, path)
        for argv in (["bash", "wrap.sh"], ["bash wrap.sh"], [sys.executable, "wrap.py"]):
            with self.subTest(argv=argv):
                self.setUp()
                page, ln = self.approve_and_launch(argv, where="local")
                with open(seen) as f:
                    self.assertEqual(f.read().splitlines(), ["", "submit", "train.sh"])
                self.assertIn("not bound to a Git tree", page)
                self.assertIn("not a direct rci submit", ln["record"]["tree_unbound"])

    def test_a_submit_hidden_from_the_command_is_recorded_when_its_log_names_the_job(self):
        J, X, server = self.J, self.X, self.server
        self.cluster()
        for name, text in (("outer.sh", "bash inner.sh\n"), ("inner.sh", "rci submit train.sh\n")):
            path = os.path.join(J.PROJECT, name)
            with open(path, "w") as f:
                f.write(text)
            self.addCleanup(os.remove, path)
        page, ln = self.approve_and_launch(["bash", "outer.sh"], where="local")
        self.assertNotIn("not bound", page)   # nothing says so before it ran
        self.assertIn("submitted a job to Slurm", ln["record"]["tree_unbound"])
        self.assertIn("not bound to an approved Git tree", server.exp_header(J.NAME)[1])

        self.setUp()   # also while the start command still runs
        J.ready("local")
        X.change(lambda d: d[J.NAME].update(launch=dict(t=5, by="lab", where="local", record={})))
        os.makedirs(X.state_dir(J.NAME), exist_ok=True)
        with open(X.run_log(J.NAME), "w") as f:
            f.write("# 2027-01-02 10:00:00 the Lab starts: bash outer.sh\nSubmitted batch job 77\n")
        server.exp_job_seen(J.NAME, 5)
        self.assertIn("submitted a job to Slurm", X.load()[J.NAME]["launch"]["record"]["tree_unbound"])

    def test_a_dependency_without_cancel_on_failure_is_warned_of(self):
        cli = ["rci", "submit", "--dependency=afterok:41"]
        for command, script, want in ((" ".join(cli), "", True), ("rci submit -d afterok:41 a.sh", "", True), ("sbatch -dsingleton a.sh", "", True),
                                      ('j=$(rci submit a.sh); rci submit --dependency="afterok:$j" b.sh', "", True), ("rci submit a.sh", "#SBATCH --dependency=afterok:41\n", True),
                                      ("rci submit --dependency=afterok:41 --kill-on-invalid-dep=yes a.sh", "", False), (" ".join(cli), "#SBATCH --kill-on-invalid-dep=yes\n", False),
                                      ("rci submit --dependency=afterok:41 --kill-on-invalid-dep=no a.sh", "#SBATCH --kill-on-invalid-dep=yes\n", True),
                                      ("rci submit -p gpu a.sh", "echo --dependency\n", False), ("python run.py -d data", "", False)):
            self.assertEqual(bool(bound.dependency_problem(command, script)), want, (command, script))
        J, X, server = self.J, self.X, self.server
        for extra, want in (([], True), (["--kill-on-invalid-dep=yes"], False)):
            self.setUp()
            J.ready("rci", argv=[*cli, *extra, "train.sh"])
            J.judge("may launch")
            X.settle(J.NAME)
            page = server.exp_header(J.NAME)[0]
            self.assertIn('id="exp-approve"', page)
            self.assertEqual("Add --kill-on-invalid-dep=yes" in page, want)

    def test_only_launches_aimed_at_slurm_are_marked(self):
        self.cluster()
        for where, command, want in (("rci", "python x.py", True), ("CLUSTER", "", True), ("dasenka", "python x.py", False), ("local", "sbatch -p gpu a.sh", True),
                                     ("local", "cd x && /opt/bin/rci  submit a.sh", True), ("local", "python make_sbatch.py run.sbatch", False), (None, None, False),
                                     ("local", "srun -p gpu python x.py", True), ("local", "salloc -N1 bash x.sh", True), ("local", "rci -v submit a.sh", True), ("local", "python rci.py submit", False)):
            self.assertEqual(self.X.slurm_target(where, command), want, (where, command))
        setup = dict(request=dict(machines=["rci"]))   # the machine is named in the Setup alone
        self.assertTrue(self.X.slurm_target(None, "python x.py", setup))
        self.assertFalse(self.X.slurm_target("local", "python x.py", setup))

    def test_only_a_script_that_submits_marks_its_start(self):
        self.cluster()
        for name, text, want in (("a.sh", "# sbatch is not used here\npython x.py\n", False), ("a.sh", "set -e\nid=$(sbatch --parsable j.batch)\n", True), ("a", "#!/bin/sh\nssh login sbatch j.batch\n", True),
                                 ("a.py", '"""Usage: sbatch train.sh"""\nprint(1)\n', False), ("a.py", "run(['/usr/bin/sbatch', 'j.batch'])\n", True), ("a.py", 'os.system("rci submit j.batch")\n', True),
                                 ("a.batch", "#SBATCH -p gpu\nsrun python x.py\n", True), ("a.bin", "\0sbatch\n", False)):
            path = os.path.join(self.J.PROJECT, name)
            with open(path, "w") as f:
                f.write(text)
            try:
                self.assertEqual(self.X.slurm_target("local", f"./{name} --fast"), want, (name, text))
            finally:
                os.remove(path)

    def test_submit_receives_only_the_approved_tree(self):
        J, X, server = self.J, self.X, self.server
        argv = ["rci", "submit", "train.sh"]
        J.ready("rci", argv=argv)
        J.judge("may launch")
        X.settle(J.NAME)
        self.assertEqual(self.call_approve(), (200, {"ok": True}))
        expected = self.seal.CLICKS[J.NAME]["tree"]
        with mock.patch.dict(os.environ, RCI_EXPECT_TREE="stale"), mock.patch.object(server, "subprocess", wraps=subprocess) as proc:
            proc.Popen.side_effect = OSError("offline")
            self.assertFalse(server.lab_launch(J.NAME))
        self.assertEqual(proc.Popen.call_args.args[0], argv)
        self.assertEqual(proc.Popen.call_args.kwargs["env"]["RCI_EXPECT_TREE"], expected)
        self.assertEqual(X.load()[J.NAME]["launch"]["record"]["approved_tree"], expected)

    def test_rci_launch_requires_the_original_tree_before_recording(self):
        J, X, server = self.J, self.X, self.server
        argv = ["/opt/bin/rci", "submit", "train.sh"]
        J.ready("rci", argv=argv)
        J.judge("may launch")
        X.settle(J.NAME)
        self.assertEqual(self.call_approve(), (200, {"ok": True}))
        with mock.patch.object(X, "launch_record", return_value=False) as record:
            self.assertFalse(server.lab_launch(J.NAME))
            record.assert_called_once()
        with open(os.path.join(J.PROJECT, "another.py"), "w") as f:
            f.write("changed")
        self.addCleanup(os.remove, os.path.join(J.PROJECT, "another.py"))
        # A valid sidecar for different code cannot replace the tree tied to this click.
        bound.bind(server.STATE, J.NAME, argv=argv, machine="rci", tree=bound.git_tree(J.PROJECT), key=self.seal.KEY)
        with mock.patch.object(X, "launch_record", return_value=False) as record:
            self.assertFalse(server.lab_launch(J.NAME))
            record.assert_not_called()
        self.assertNotIn(J.NAME, self.seal.CLICKS)
        self.assertIsNone(X.status(J.NAME)["seen"])

    def test_approve_route_binds_tree_and_tolerates_non_git(self):
        J, X, server, seal = self.J, self.X, self.server, self.seal

        J.ready()
        J.judge("may launch")
        X.settle(J.NAME)
        code, body = self.call_approve()
        self.assertEqual((code, body), (200, {"ok": True}))
        self.assertTrue(os.path.isfile(os.path.join(server.STATE, bound.FILE_NAME)))
        self.assertTrue(server.bound_check(J.NAME, ["echo", "run"], "ws-alpha"))

        # Non-git project (git_tree fails) must still succeed best-effort.
        os.remove(os.path.join(server.STATE, bound.FILE_NAME))
        self.setUp()
        J.ready()
        J.judge("may launch")
        X.settle(J.NAME)
        with mock.patch.object(bound, "git_tree", side_effect=RuntimeError("not a git repo")):
            code2, body2 = self.call_approve()
        self.assertEqual((code2, body2), (200, {"ok": True}))
        self.assertFalse(os.path.exists(os.path.join(server.STATE, bound.FILE_NAME)))


if __name__ == "__main__":
    unittest.main()
