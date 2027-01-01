"""Tests of RF-83: the running Lab starts the reading check for open flags before a launch.

    python3 -m unittest tests/test_reading_check.py

Uses fake `codex` and `claude` scripts on PATH; never calls a real model.
"""
import atexit
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if "project" in sys.modules:   # shared Lab when run in one process with other test modules
    import project
    LAB, PROJECT = project.LAB, project.ROOT
else:
    TMP = tempfile.mkdtemp(prefix="lab-test-reading-")
    atexit.register(shutil.rmtree, TMP, True)
    PROJECT = os.path.join(TMP, "proj")
    os.makedirs(PROJECT)
    subprocess.run(["git", "init", "-q", PROJECT], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", PROJECT, "--name", "Test"], check=True, capture_output=True)
    LAB = os.path.join(PROJECT, "lab")
    os.environ["LAB_DIR"] = LAB
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

for k in ("LAB_SENT_BY", "LAB_RULE_RUN", "LAB_TURN", "LAB_JOB", "LAB_BECAUSE", "LAB_SUMMON", "LAB_CALLER", "LAB_PORT"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))

import cards  # noqa: E402
import cast  # noqa: E402
import experiment as X  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import server  # noqa: E402

NAME = "2026-12-31-reading-check"
PAGE = f"experiments/{NAME}/index.md"
BARS = """- B1: the error is below 0.1; it holds when the mean over 10 cases is below 0.1.
- B2: the run takes under 10 minutes."""
SETUP = """- script: run.py
- machine request: workbox, 4 cores pinned with taskset
- cases: 10
- seeds: 1 to 10
- training length: none
- precision: double
- expected length: about 10 minutes
- output: results/test.json"""
EXP_TOOL = os.path.join(APP, "tools", "experiment.py")

FAKE_CLI = f"""#!{sys.executable}
import json, os, sys, time
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
if args[:2] == ["login", "status"]:
    sys.exit(0)
text = sys.stdin.read() if name == "claude" or (args and args[-1] == "-") else (args[-1] if args else "")
calls_file = os.environ["FAKE_CALLS"]
with open(calls_file, "a", encoding="utf-8") as f:
    f.write(json.dumps(dict(name=name, args=args, prompt=text)) + "\\n")
gate = os.environ.get("FAKE_GATE")
if gate:
    deadline = time.time() + 10
    while os.path.exists(gate) and time.time() < deadline:
        time.sleep(0.02)
mode = os.environ.get("FAKE_MODE", "ok")
if mode == "fail":
    sys.stderr.write("provider error: auth unavailable\\n")
    sys.exit(1)
if mode == "sleep":
    time.sleep(float(os.environ.get("FAKE_SLEEP", "5")))
answer = open(os.environ["FAKE_ANSWER"], encoding="utf-8").read()
if name == "codex":
    open(args[args.index("-o") + 1], "w", encoding="utf-8").write(answer)
else:
    print(answer)
"""


def write_page(bars=BARS, setup=SETUP):
    path = os.path.join(LAB, "pages", PAGE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# A reading check run\n\n## Question\n\nDoes it work?\n\n## Bars\n\n{bars}\n\n## Setup\n\n{setup}\n")
    t = time.time() - 600
    os.utime(path, (t, t))


def wait_until(pred, timeout=5.0, step=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(step)
    return pred()


class ReadingCheck(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="lab-reading-stub-")
        self.addCleanup(shutil.rmtree, self.work, True)
        self.bin = os.path.join(self.work, "bin")
        os.makedirs(self.bin)
        for cli in ("codex", "claude"):
            p = os.path.join(self.bin, cli)
            with open(p, "w", encoding="utf-8") as f:
                f.write(FAKE_CLI)
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        self.calls_file = os.path.join(self.work, "calls.jsonl")
        self.answer_file = os.path.join(self.work, "answer.json")
        self.write_answer({"applies": []})

        st = os.path.join(LAB, "state")
        for f in ("experiments.json", "rules.json", "work.json", "rules_alive"):
            p = os.path.join(st, f)
            if os.path.exists(p):
                os.remove(p)
        shutil.rmtree(os.path.join(st, "log"), ignore_errors=True)
        shutil.rmtree(cards.DIR, ignore_errors=True)
        with server.EXP_SCANS_LOCK:
            server.EXP_SCANS.clear()

        self.script = os.path.join(PROJECT, "run.py")
        with open(self.script, "w", encoding="utf-8") as f:
            f.write("for i in range(10):\n    print(i)\n")
        self.addCleanup(lambda: os.path.exists(self.script) and os.remove(self.script))
        write_page()

        self.flag = cards.flag_add("bench", "speed", "recomputes inside loop", "earlier run",
                                   "a loop that recomputes work per case", 15)
        self.addCleanup(lambda: shutil.rmtree(cards.DIR, ignore_errors=True))
        self.addCleanup(self._clear_scans)

        self.kept_config = open(project.CONFIG, encoding="utf-8").read()
        self.addCleanup(self._restore_config)
        cfg = json.loads(self.kept_config)
        cfg.pop("second_model", None)
        cfg["private"] = False
        cast.write_atomic(project.CONFIG, json.dumps(cfg))
        project._CACHE["mtime"] = None
        cast._CODEX.update(t=0, problem=None)

        env = {
            "PATH": self.bin + os.pathsep + "/usr/bin" + os.pathsep + "/bin",
            "FAKE_CALLS": self.calls_file,
            "FAKE_ANSWER": self.answer_file,
            "FAKE_MODE": "ok",
            "HOME": os.path.join(self.work, "home"),
        }
        self.env_patch = mock.patch.dict(os.environ, env)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        for k in ("LAB_CALLER", "LAB_PORT", "FAKE_GATE", "FAKE_SLEEP"):
            os.environ.pop(k, None)

    def _clear_scans(self):
        wait_until(lambda: not server.EXP_SCANS, timeout=2.0)
        with server.EXP_SCANS_LOCK:
            server.EXP_SCANS.clear()

    def _restore_config(self):
        cast.write_atomic(project.CONFIG, self.kept_config)
        project._CACHE["mtime"] = None
        cast._CODEX.update(t=0, problem=None)

    def write_answer(self, obj):
        with open(self.answer_file, "w", encoding="utf-8") as f:
            f.write(json.dumps(obj))

    def calls(self):
        if not os.path.exists(self.calls_file):
            return []
        with open(self.calls_file, encoding="utf-8") as f:
            return [json.loads(ln) for ln in f if ln.strip()]

    def make_pending_ready(self, relaunch=False):
        with mock.patch.dict(os.environ, {"LAB_CALLER": "run1.secret", "LAB_PORT": "12345"}):
            X.make_ready(NAME, ["echo", "run"], where="workbox", minutes=10, relaunch=relaunch)
        rd = X.load()[NAME]["ready"]
        self.assertEqual(rd["reading"], "pending")
        return rd

    def test_one_request_runs_once_across_ten_ticks_and_restart(self):
        self.write_answer({"applies": [{"id": self.flag["id"], "why": "line 1 loops over cases"}]})
        gate = os.path.join(self.work, "gate")
        open(gate, "w").close()
        os.environ["FAKE_GATE"] = gate
        self.make_pending_ready()

        # 10 exp_tick calls while the reading check is in-flight must start it only once.
        for _ in range(10):
            server.exp_tick()
        self.assertTrue(wait_until(lambda: len(self.calls()) == 1), "provider call should start in background")
        for _ in range(5):
            server.exp_tick()
        self.assertEqual(len(self.calls()), 1)

        os.remove(gate)
        self.assertTrue(wait_until(lambda: X.load()[NAME]["ready"]["reading"] != "pending" and not server.EXP_SCANS))
        rd = X.load()[NAME]["ready"]
        self.assertEqual(rd["reading"], "done")
        self.assertEqual([(f["id"], f["how"]) for f in rd["flags"]], [(self.flag["id"], "reading")])
        self.assertEqual(len(self.calls()), 1)

        # Simulated restart: in-memory tracking cleared, but recorded result prevents re-running.
        with server.EXP_SCANS_LOCK:
            server.EXP_SCANS.clear()
        for _ in range(5):
            server.exp_tick()
        time.sleep(0.1)
        self.assertEqual(len(self.calls()), 1)

        # Interrupted attempt before recording: pending record runs once after restart.
        os.environ.pop("FAKE_GATE", None)
        X.change(lambda d: d[NAME]["ready"].update(reading="pending", flags=[]))
        for _ in range(5):
            server.exp_tick()
        self.assertTrue(wait_until(lambda: X.load()[NAME]["ready"]["reading"] == "done" and not server.EXP_SCANS))
        self.assertEqual(len(self.calls()), 2)

        # A relaunch request with pending reading also runs once.
        self.make_pending_ready(relaunch=True)
        for _ in range(5):
            server.exp_tick()
        self.assertTrue(wait_until(lambda: X.load()[NAME]["ready"]["reading"] == "done" and not server.EXP_SCANS))
        self.assertEqual(len(self.calls()), 3)

    def test_script_outside_project_triggers_no_provider_call(self):
        outside_dir = tempfile.mkdtemp(prefix="lab-outside-", dir=os.path.dirname(PROJECT))
        self.addCleanup(shutil.rmtree, outside_dir, True)
        outside = os.path.join(outside_dir, "secret.py")
        with open(outside, "w", encoding="utf-8") as f:
            f.write("SECRET = 'do not send'\n")
        link = os.path.join(PROJECT, "link_outside.py")
        os.symlink(outside, link)
        self.addCleanup(lambda: os.path.lexists(link) and os.remove(link))

        cases = [
            (os.path.relpath(outside, PROJECT), "the script is not a file of the project"),
            (outside, "the script is not a file of the project"),
            ("link_outside.py", "the script is not a file of the project"),
            ("", "the Setup names no script that is a file of the project"),
        ]
        for i, (bad_script, expected_note) in enumerate(cases, 1):
            with self.subTest(script=bad_script):
                X.save({NAME: dict(ready=dict(t=1000.0 + i, argv=["echo", "run"], where="workbox", minutes=10,
                                              script=bad_script, flags=[], reading="pending", done=False,
                                              bars_hash="a", setup_hash="b"))})
                server.exp_tick()
                self.assertEqual(X.load()[NAME]["ready"]["reading"], expected_note)
                self.assertEqual(server.EXP_SCANS, set())
        self.assertEqual(self.calls(), [])

    def test_failure_leaves_warning_and_does_not_block_exp_tick(self):
        os.environ["FAKE_MODE"] = "fail"
        self.make_pending_ready()

        t0 = time.monotonic()
        server.exp_tick()
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertTrue(wait_until(lambda: X.load()[NAME]["ready"]["reading"] != "pending" and not server.EXP_SCANS))

        reading = X.load()[NAME]["ready"]["reading"]
        self.assertTrue(reading.startswith("the reading check gave no answer:"), reading)
        head = "".join(server.exp_header(NAME))
        self.assertIn("Looking for flags by reading the script: " + reading + ". Flags were looked for in the code only.", head)
        self.assertEqual(len(self.calls()), 1)

    def test_timeout_leaves_warning_and_does_not_block_exp_tick(self):
        os.environ["FAKE_MODE"] = "sleep"
        os.environ["FAKE_SLEEP"] = "3"
        self.make_pending_ready()

        orig = cards.by_reading
        with mock.patch.object(cards, "by_reading", side_effect=lambda s, fl, timeout=150: orig(s, fl, timeout=0.3)):
            t0 = time.monotonic()
            server.exp_tick()
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.25, "exp_tick must not block on a slow reading check")
            self.assertTrue(wait_until(lambda: X.load()[NAME]["ready"]["reading"] != "pending" and not server.EXP_SCANS, timeout=3.0))

        reading = X.load()[NAME]["ready"]["reading"]
        self.assertEqual(reading, "the reading check gave no answer: no answer within 0.3 seconds")
        head = "".join(server.exp_header(NAME))
        self.assertIn("Looking for flags by reading the script: the reading check gave no answer: no answer within 0.3 seconds. Flags were looked for in the code only.", head)
        self.assertEqual(len(self.calls()), 1)

        # Must not re-run after recording timeout.
        server.exp_tick()
        time.sleep(0.05)
        self.assertEqual(len(self.calls()), 1)

    def test_ready_skips_local_flagscan_under_running_lab_and_starts_without_lab(self):
        # 1. Under a running Lab (LAB_CALLER + LAB_PORT): ready leaves reading="pending" and spawns no local flagscan.
        env_lab = dict(os.environ, LAB_DIR=LAB, LAB_CALLER="run1.secret", LAB_PORT="12345")
        r = subprocess.run([sys.executable, EXP_TOOL, "ready", NAME, "--where", "workbox", "--minutes", "10", "--", "echo", "run"],
                           capture_output=True, text=True, env=env_lab, cwd=PROJECT)
        self.assertEqual(r.returncode, 0, r.stderr)
        time.sleep(0.25)
        self.assertEqual(X.load()[NAME]["ready"]["reading"], "pending")
        self.assertEqual(self.calls(), [], "ready under a running Lab must not spawn local flagscan")

        # The server's exp_tick then runs the reading check once.
        server.exp_tick()
        self.assertTrue(wait_until(lambda: X.load()[NAME]["ready"]["reading"] == "done" and not server.EXP_SCANS))
        self.assertEqual(len(self.calls()), 1)

        # 2. Without a running Lab (no LAB_CALLER/LAB_PORT, no rules_alive): ready still spawns local flagscan.
        env_term = {k: v for k, v in os.environ.items() if k not in ("LAB_CALLER", "LAB_PORT")}
        env_term["LAB_DIR"] = LAB
        r = subprocess.run([sys.executable, EXP_TOOL, "ready", NAME, "--where", "workbox", "--minutes", "10", "--", "echo", "run"],
                           capture_output=True, text=True, env=env_term, cwd=PROJECT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(wait_until(lambda: X.load()[NAME]["ready"]["reading"] == "done", timeout=5.0),
                        f"local flagscan did not finish: {X.load()[NAME]['ready']}")
        self.assertEqual(len(self.calls()), 2)


if __name__ == "__main__":
    unittest.main()
