"""Tests of what a box's card counts: a display card and the cards named in lab.json are left out, and a line of the
machine's answer that cannot be read is counted instead of making the box unreachable. The answers are recorded text.

    python3 -m unittest discover -s tests        (from the top of the app; no machine is asked)
"""
import atexit
import json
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
TMP = tempfile.mkdtemp(prefix="lab-test-machines-report-")
atexit.register(shutil.rmtree, TMP, True)
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import project  # noqa: E402
import server  # noqa: E402


def box(gpus, apps="", load="1.0 1.0 1.0 1 1 1\n32\nMem: 256 40 200\n"):
    return "#me\nowner\n#gpu\n" + gpus + "#apps\n" + apps + "#load\n" + load + "#mine\n#pids\n#end\n"


# four compute cards busy at 90 %, and a display card at index 3
BUSY = "".join(f"{i}, GPU-{i}, NVIDIA A100, 30000, 50000, 90\n" for i in (0, 1, 2)) + "3, GPU-3, NVIDIA DGX Display, 100, 4096, 0\n4, GPU-4, NVIDIA A100, 30000, 50000, 90\n"
IDLE = BUSY.replace("30000", "0").replace(", 90\n", ", 0\n")


class BoxCard(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def test_display_card_is_left_out(self):
        h = server.probe_box(box(BUSY, "other,7,100,GPU-3\nother,8,30000,GPU-0\n"))
        self.assertEqual(([g["index"] for g in h["gpus"]], h["free_gpus"], h["say"], h["state"]), ([0, 1, 2, 4], 0, "busy with other people's work", "busy"))

    def test_named_card_is_left_out(self):
        h = server.probe_box(box(IDLE), ignore=(4,))
        self.assertEqual([g["index"] for g in h["gpus"]], [0, 1, 2])   # the display card is out too
        self.assertEqual((h["state"], h["dot"], h["free_gpus"]), ("free", "free", 3))

    def test_unreadable_lines_are_counted(self):
        h = server.probe_box(box("0, GPU-0, NVIDIA A100, [N/A], 50000, 90\n1, GPU-1, NVIDIA A100\n2, GPU-2, NVIDIA A100, 0, 50000, 0\n"))
        self.assertEqual(([g["index"] for g in h["gpus"]], h["skipped"]), ([2], 2))
        h = server.probe_box(box("3, GPU-3, NVIDIA DGX Display, [N/A], [N/A], [N/A]\n"))   # a display card is left out before its numbers are read
        self.assertEqual((h["gpus"], h["skipped"]), ([], 0))
        h = server.probe_box(box("0, GPU-0, NVIDIA A100, 0, 50000, 0\n", "owner,1,[N/A],GPU-0\nowner,1,2\n"))
        self.assertEqual((len(h["gpus"]), h["gpus"][0]["users"], h["skipped"]), (1, [], 2))

    def test_numbers_that_are_not_finite_or_not_ascii_are_unreadable(self):
        for bad in ("nan", "inf", "1e400", "\u00b2", "\u0661"):
            h = server.probe_box(box(f"0, GPU-0, NVIDIA A100, {bad}, 50000, 0\n1, GPU-1, NVIDIA A100, 0, 50000, 0\n"), ignore=(5,))
            self.assertEqual(([g["index"] for g in h["gpus"]], h["skipped"]), ([1], 1), bad)
            h = server.probe_box(box(f"{bad}, GPU-0, NVIDIA A100, 0, 50000, 0\n1, GPU-1, NVIDIA A100, 0, 50000, 0\n"), ignore=(5,))
            self.assertEqual(([g["index"] for g in h["gpus"]], h["skipped"]), ([1], 1), bad)
            h = server.probe_box(box("0, GPU-0, NVIDIA A100, 0, 50000, 0\n", f"owner,1,{bad},GPU-0\n"))
            self.assertEqual((h["gpus"][0]["users"], h["skipped"]), ([], 1), bad)
            json.dumps(h, allow_nan=False)

    def test_named_card_that_cannot_be_read_is_not_counted(self):
        h = server.probe_box(box("4, GPU-4, NVIDIA A100, [N/A], [N/A], [N/A]\n0, GPU-0, NVIDIA A100, 0, 50000, 0\n"), ignore=(4,))
        self.assertEqual(([g["index"] for g in h["gpus"]], h["skipped"]), ([0], 0))
        for bad in ("nan", "\u00b2"):
            h = server.probe_box(box(f"4, GPU-4, NVIDIA A100, {bad}, 50000, 0\n3, GPU-3, NVIDIA DGX Display, {bad}, 4096, 0\n0, GPU-0, NVIDIA A100, 0, 50000, 0\n"), ignore=(4,))
            self.assertEqual(([g["index"] for g in h["gpus"]], h["skipped"]), ([0], 0), bad)

    def test_an_answer_with_no_readable_gpu_line_is_an_error(self):
        with self.assertRaises(RuntimeError):
            server.probe_box(box("Failed to initialize NVML: Driver/library version mismatch\n"))

    def test_config_checks_ignore_gpus(self):
        for bad in ("2", True, [True], [-1], [64], ["1"], [1.5]):
            cfg, problems = project.check_config(dict(machines=[dict(name="boxa", kind="box", ignore_gpus=bad)]))
            self.assertEqual((cfg["machines"][0]["ignore_gpus"], len(problems)), ([], 1), bad)
        cfg, problems = project.check_config(dict(machines=[dict(name="boxa", kind="box", ignore_gpus=[0, 63])]))
        self.assertEqual((cfg["machines"][0]["ignore_gpus"], problems), ([0, 63], []))
        self.assertEqual(project.check_config(dict(machines=[dict(name="boxa", kind="box")]))[0]["machines"][0]["ignore_gpus"], [])

    def test_capacity_without_a_display_card_is_unchanged(self):
        h = server.probe_box(box("0, GPU-a, NVIDIA A100, 30000, 50000, 90\n1, GPU-b, NVIDIA A100, 0, 50000, 0\n", "owner,1000,30000,GPU-a\n", "9.0 9.0 9.0 1 1 1\n32\nMem: 256 40 200\n"))
        self.assertEqual(([g["index"] for g in h["gpus"]], h["dot"], h["say"], h["free_gpus"]), ([0, 1], "mine", "running my work", 1))


if __name__ == "__main__":
    unittest.main()
