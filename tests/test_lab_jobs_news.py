"""Tests of the Herald's news of jobs: only the launches the Lab recorded are announced, once each, while every job of
the owner still counts for capacity. The machines answer with recorded text; no machine is asked.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no model is called)
"""
import atexit
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
TMP = tempfile.mkdtemp(prefix="lab-test-jobs-news-")
atexit.register(shutil.rmtree, TMP, True)
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402

REAL_PUT = server.rules.put   # the queue of rule runs itself, for the tests that read what it holds

BOX = dict(name="boxa", label="Box A", kind="box", ssh=["boxa"], partitions=[], gpu_cap=None)
CLUSTER = dict(name="clusta", label="Clust A", kind="slurm", ssh=["clusta"], partitions=[], gpu_cap=None)
NOW = time.time()


def box_text(busy, pids, marks=None):
    """A box's answer: the busy processes listed under #mine (the busiest 12), every process id under #pids, and the
    marks {pid: words} under #marks."""
    mine = "".join(f"{p} 01:00:00 95.0 2097152 /usr/bin/python3 -u train.py --part {p}\n" for p in busy)
    return ("#me\nowner\n#gpu\n0, GPU-a, NVIDIA A100, 30000, 50000, 90\n1, GPU-b, NVIDIA A100, 0, 50000, 0\n#apps\nowner,1000,30000,GPU-a\n"
            "#load\n9.0 9.0 9.0 1 1 1\n32\nMem: 256 40 200\n#mine\n" + mine + "#pids\n" + "".join(f"  {p}\n" for p in pids)
            + ("" if marks is None else "#marks\n" + "".join(f"/proc/{p}/environ:LAB_MARK={w}\n" for p, w in marks.items())) + "#end\n")


def slurm_text(running, done, names={}, follow=None, queue_ok=True, follow_ok=True):
    """follow: the accounting rows of the followed jobs, from their start (#follow); by default today's. queue_ok, follow_ok:
    whether squeue and that sacct answered."""
    jobs = "".join(f"{i}|{names.get(i, 'train')}|RUNNING|10:00|1:00:00|gpu|gres/gpu:1|4|16G|node01\n" for i in running)
    jobs += "#queue-ok\n" * queue_ok
    acct = lambda rows: "".join(f"{i}|{names.get(i, 'train')}|{st}|10:00|1:00:00|16G||4|00:10:00|gpu\n" for i, st in rows)  # noqa: E731
    return ("#jobs\n" + jobs + "#nodes\ngpu*|node01|mix|8/24/0/32|gpu:a100:4|gpu:a100:2|4:00:00|\n#done\n" + acct(done)
            + "#follow\n" + acct(done if follow is None else follow) + "#follow-ok\n" * follow_ok + "#end\n")


def cut_row(text, row):
    """A cluster's answer with one more row, of the wrong shape, in the accounting of the followed jobs."""
    return text.replace("#follow-ok", row + "\n#follow-ok")


def launch(job, where, pid=None):
    return {"launch": {"t": NOW - 3600, "where": where, "job": job, "pid": pid}}


class LabJobsNews(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        self.file = os.path.join(server.STATE, "herald-jobs-test.json")   # what the Herald keeps across a restart, for this test only
        self.addCleanup(lambda: os.path.exists(self.file) and os.remove(self.file))
        for p in (mock.patch.dict(server.STATUS, {"hosts": {}, "updated": 0}), mock.patch.dict(server.PREV, clear=True), mock.patch.object(server.labjobs, "ANNOUNCED", set()),
                  mock.patch.object(server.labjobs, "HELD", {}), mock.patch.object(server.labjobs, "FILE", self.file)):
            p.start(); self.addCleanup(p.stop)

    def restart(self):
        """What a new server starts with: nothing in memory."""
        server.PREV.clear(); server.labjobs.ANNOUNCED.clear(); server.labjobs.HELD.clear()

    def polls(self, machine, answers, exps):
        """Run poll_once once per answer of the machine; the sentences of the Herald for each poll. A list of records is one per poll;
        an answer that is an exception is the machine not answering. exps None: the Lab's own record, and the ends of jobs act on it."""
        got, real, it, self.sent = [], server.news_update, iter(answers), []

        def ssh(alias, cmd):
            self.sent.append(cmd)
            a = next(it)
            if isinstance(a, Exception):
                raise a
            return a() if callable(a) else a   # a function: what happens on the machine while it is asked

        def news(prev, hosts):
            r = real(prev, hosts); got.append([x[1] for x in r]); return r
        news_file = os.path.join(server.STATE, "news-jobs-test.json")   # the Lab writes only inside its project
        self.addCleanup(lambda: os.path.exists(news_file) and os.remove(news_file))
        with contextlib.ExitStack() as stack:
            if exps is not None:   # records made up for the Herald only: nothing of them is written or scored
                stack.enter_context(mock.patch.object(server.experiment, "load", side_effect=exps if isinstance(exps, list) else lambda: exps))
                stack.enter_context(mock.patch.object(server, "exp_job_ended"))
            stack.enter_context(mock.patch.object(server, "machines_cfg", return_value=[machine])); stack.enter_context(mock.patch.object(server, "ssh", side_effect=ssh))
            stack.enter_context(mock.patch.object(server, "news_update", side_effect=news)); stack.enter_context(mock.patch.object(server, "NEWS_FILE", news_file))
            for _ in answers:
                server.poll_once()
        return got

    def two_scripts(self):
        """Two scripts of a main process and 8 workers each; the busiest 12 change from poll to poll; then all end."""
        a, b = [1000 + k for k in range(9)], [2000 + k for k in range(9)]
        every = a + b + [1, 77]
        running = [box_text([every[(k + s) % 18] for k in range(12)], every) for s in range(10)]
        return running + [box_text([], [1, 77])] * 2

    def test_box_one_message_per_launch(self):
        got = self.polls(BOX, self.two_scripts(), {"alpha": launch("1000", "box a", pid=2000)})
        self.assertEqual(sum(len(g) for g in got[:10]), 0, got)
        self.assertEqual(len(got[10]), 1, got)
        self.assertIn("alpha", got[10][0]); self.assertIn("Box A", got[10][0])
        self.assertEqual(got[11], [])

    def test_box_without_record_is_silent(self):
        self.assertEqual(sum(len(g) for g in self.polls(BOX, self.two_scripts(), {})), 0)

    def test_cluster_array_one_message(self):
        answers = [slurm_text(["101", "202_0", "202_1"], []),
                   slurm_text(["202_1"], [("101", "FAILED"), ("202_0", "COMPLETED")]),
                   slurm_text([], [("101", "FAILED"), ("202_0", "COMPLETED"), ("202_1", "FAILED")])]
        got = self.polls(CLUSTER, answers, {"beta": launch("202", "clusta")})
        self.assertEqual(got[1], [], got)
        self.assertEqual(len(got[2]), 1, got)
        self.assertIn("beta", got[2][0]); self.assertIn("completed", got[2][0]); self.assertIn("failed", got[2][0])
        done = {j["id"]: j for j in server.STATUS["hosts"]["clusta"]["done"]}
        self.assertFalse(done["101"].get("lab"))
        self.assertEqual((done["202_0"].get("lab"), done["202_1"].get("lab")), ("beta", "beta"))

    def test_box_announced_launch_not_again(self):
        """Once its end was announced, a later process with the same id is not the launch."""
        run, gone = box_text([1000], [1000, 1]), box_text([], [1])
        got = self.polls(BOX, [run, gone, run, gone], {"alpha": launch("1000", "box a")})
        self.assertEqual([len(g) for g in got], [0, 1, 0, 0], got)

    def test_box_ended_launch_is_silent_and_an_old_one_not_known(self):   # one too old to follow, never followed: its end is told once as not known
        old = {"alpha": {"launch": {"t": NOW - 15 * 86400, "where": "boxa", "job": "1000"}}}
        ended = {"alpha": {"launch": dict(launch("1000", "boxa")["launch"], job_ended=NOW - 60), "ended": NOW - 60}}
        self.assertEqual(sum(self.polls(BOX, [box_text([1000], [1000]), box_text([], [1])], ended), []), [])
        got = sum(self.polls(BOX, [box_text([1000], [1000]), box_text([], [1]), box_text([], [1])], old), [])
        self.assertEqual(len(got), 1, got); self.assertIn("alpha", got[0]); self.assertIn("state unknown", got[0])

    def test_cluster_array_counts_every_task(self):
        """The Herald reads the whole accounting answer, not the 14 rows shown."""
        tasks = [f"202_{k}" for k in range(15)]
        answers = [slurm_text(tasks, []), slurm_text([], [("202_0", "FAILED")] + [(t, "COMPLETED") for t in tasks[1:]])]
        got = self.polls(CLUSTER, answers, {"beta": launch("202", "clusta")})
        self.assertEqual(len(got[1]), 1, got)
        self.assertIn("failed", got[1][0]); self.assertIn("14 completed", got[1][0])
        self.assertEqual(len(server.STATUS["hosts"]["clusta"]["done"]), 14)

    def test_cluster_unreadable_queue_row_one_message(self):
        """A queue answer that misses the job while its accounting says it runs is not its end."""
        bad = slurm_text(["x"], [("202", "RUNNING")])
        answers = [slurm_text(["202"], []), bad, slurm_text(["202"], []), slurm_text([], [("202", "FAILED")])]
        got = self.polls(CLUSTER, answers, {"beta": launch("202", "clusta")})
        self.assertEqual([len(g) for g in got], [0, 0, 0, 1], got)

    def test_cluster_unreadable_queue_row_task_running(self):
        """An array task the accounting has running keeps the job from ending, though another task ended."""
        part = slurm_text(["x"], [("202_0", "COMPLETED"), ("202_1", "RUNNING")])
        got = self.polls(CLUSTER, [slurm_text(["202_0", "202_1"], []), part], {"gamma": launch("202", "clusta")})
        self.assertEqual(got, [[], []], got)

    def test_cluster_end_while_not_answering(self):
        answers = [slurm_text(["202"], []), OSError("no route"), slurm_text([], [("202", "COMPLETED")])]
        got = self.polls(CLUSTER, answers, {"beta": launch("202", "clusta")})
        self.assertEqual(len(got[2]), 2, got)
        self.assertIn("answers again", got[2][0]); self.assertIn("beta", got[2][1]); self.assertIn("completed", got[2][1])

    def test_box_end_while_not_answering(self):
        got = self.polls(BOX, [box_text([1000], [1000]), OSError("no route"), box_text([], [1])], {"alpha": launch("1000", "boxa")})
        self.assertEqual(len(got[2]), 2, got); self.assertIn("alpha", got[2][1])

    def test_cluster_end_only_in_accounting(self):
        """A job that ended between two checks, never seen in the queue, is announced; one that had ended before the first check is not."""
        answers = [slurm_text([], [("101", "COMPLETED")]), slurm_text([], [("101", "COMPLETED"), ("202", "FAILED")]),
                   slurm_text([], [("101", "COMPLETED"), ("202", "FAILED")])]
        got = self.polls(CLUSTER, answers, {"beta": launch("202", "clusta"), "alpha": launch("101", "clusta")})
        self.assertEqual([len(g) for g in got], [0, 1, 0], got)
        self.assertIn("beta", got[1][0]); self.assertIn("failed", got[1][0])

    def test_relaunch_while_running_is_silent(self):
        answers = [slurm_text(["202"], []), slurm_text(["202"], [])]
        first, again = {"beta": launch("202", "clusta")}, {"beta": {"launch": {"t": NOW, "where": "clusta", "job": ""}}}
        got = self.polls(CLUSTER, answers, [first, again])
        self.assertEqual(got, [[], []], got)

    def test_other_machine_or_no_job_is_silent(self):
        exps = {"alpha": launch("1000", "elsewhere"), "gamma": launch("", "boxa"), "delta": launch(None, "boxa")}
        self.assertEqual(sum(len(g) for g in self.polls(BOX, self.two_scripts(), exps)), 0)

    def test_capacity_unchanged(self):
        h = server.probe_box(box_text([1000, 1001], [1000, 1001, 5]))
        self.assertEqual(([p["pid"] for p in h["mine"]], h["dot"], h["free_gpus"], h["state"], h["say"]), (["1000", "1001"], "mine", 1, "partly free", "running my work"))
        s = server.probe_slurm(slurm_text(["101", "202_0"], [("99", "FAILED")]))
        self.assertEqual(([j["id"] for j in s["jobs"]], [j["id"] for j in s["done"]], s["dot"], s["say"], s["pools"], s["gpus_in_use"]),
                         (["101", "202_0"], ["99"], "mine", "2 of my jobs running", {"A100": dict(gpu=True, nodes=1, out=0, parts=["gpu"], limits={"gpu": 14400}, total=4, free=2, cores=32, cores_free=24)}, 2))
        self.assertEqual(server.probe_box(box_text([1000, 1001], [1000, 1001, 5], {1000: "a", 5: "b"})), h)   # the marks change no capacity

    # the Lab's own start command prints the id of the job it submitted or started; the Lab records it as the launch's job
    NAME = "printsjob"

    def exited(self, out, code=0, job=None, before=""):
        """Write the run log (`before`, the Lab's header, `out`) and a launch by the Lab, end the start command; the launch's job."""
        name = self.NAME
        server.experiment.change(lambda d: d.update({name: {"launch": {"t": NOW - 60, "where": "clusta", "by": "lab", "job": job}}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop(name, None))
        os.makedirs(server.experiment.state_dir(name), exist_ok=True)
        with open(server.experiment.run_log(name), "w", encoding="utf-8", errors="surrogateescape") as f:   # a stray byte stays a byte
            f.write(before + f"# {time.strftime('%Y-%m-%d %H:%M:%S')} the Lab starts: rci submit train.sh\n" + out)
        with mock.patch.object(server, "news_add"), mock.patch.object(server.experiment, "item_wait"):
            server.exp_exited(name, code)
        return server.experiment.load()[name]["launch"].get("job")

    def test_number_on_its_own_line(self):
        self.assertEqual(self.exited("uploading train.sh\n\n4711\nmore output 12\n"), "4711")

    def test_sbatch_line(self):
        self.assertEqual(self.exited("Submitted batch job 812\n"), "812")
        self.assertEqual(self.exited("3\nSubmitted batch job 812\n4711\n"), "812")   # before a bare number printed earlier or later

    def test_tool_submit_lines(self):
        self.assertEqual(self.exited("rci: job 123456  commit abc\njob 123456\n"), "123456")
        self.assertEqual(self.exited("job 812\n"), "812")
        self.assertEqual(self.exited("Submitted batch job 812 on cluster c1\n"), "812")
        self.assertEqual(self.exited("3\nrci: job 812  commit x\n"), "812")
        for out in ("Job ID: 5\n", "job 3 of 5\n", "copied 12 files\n"):
            self.assertIsNone(self.exited(out), out)

    def test_guides_ask_for_one_array_job(self):
        for page in ("experiments.md", "briefs/hand.md"):
            with open(os.path.join(APP, "template", "pages", "guide", page), encoding="utf-8") as f:
                text = f.read()
            self.assertIn("--array", text, page)
            self.assertIn("SLURM_ARRAY_TASK_ID", text, page)

    def running(self, out):
        """A launch by the Lab whose start command still runs, with `out` after the header of its run log; one look."""
        name = self.NAME
        server.experiment.change(lambda d: d.update({name: {"launch": {"t": NOW - 60, "where": "clusta", "by": "lab", "pid": 4242}}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop(name, None))
        server.EXP_PROCS[name] = object(); self.addCleanup(server.EXP_PROCS.pop, name, None)
        os.makedirs(server.experiment.state_dir(name), exist_ok=True)
        with open(server.experiment.run_log(name), "w", encoding="utf-8") as f:
            f.write(f"# {time.strftime('%Y-%m-%d %H:%M:%S')} the Lab starts: rci submit train.sh\n" + out)
        with mock.patch.object(server, "pid_alive", return_value=True):
            server.exp_tick()
        return server.experiment.load()[name]["launch"]

    def test_job_recorded_while_the_command_runs(self):
        self.assertIsNone(self.running("rci: job 47").get("job"))   # a line not yet ended
        ln = self.running("rci: job 4711  commit abc\n")
        self.assertEqual((ln.get("job"), ln.get("exit_t")), ("4711", None))
        got = self.polls(CLUSTER, [slurm_text(["4711"], []), slurm_text([], [("4711", "COMPLETED")])], server.experiment.load())
        self.assertEqual([len(g) for g in got], [0, 1], got)
        self.assertIn(self.NAME, got[1][0])

    def test_bare_number_waits_for_the_exit(self):   # a count printed before the submit line is not taken for the job
        self.assertIsNone(self.running("12\n").get("job"))
        with open(server.experiment.run_log(self.NAME), "a", encoding="utf-8") as f:
            f.write("rci: job 4711  commit abc\njob 4711\n")
        with mock.patch.object(server, "news_add"), mock.patch.object(server.experiment, "item_wait"):
            server.exp_exited(self.NAME, 0)
        self.assertEqual(server.experiment.load()[self.NAME]["launch"].get("job"), "4711")

    def test_header_far_back_waits_for_the_exit(self):   # only the end of the log is read while the command runs
        self.assertIsNone(self.running("Submitted batch job 4711\n" + ("x" * 40000 + "\n") * 2).get("job"))
        with mock.patch.object(server, "news_add"), mock.patch.object(server.experiment, "item_wait"):
            server.exp_exited(self.NAME, 0)
        self.assertEqual(server.experiment.load()[self.NAME]["launch"].get("job"), "4711")

    def test_other_code_or_none_records_nothing(self):
        self.assertIsNone(self.exited("4711\n", code=1))
        self.assertIsNone(self.exited("4711\n", code=None))

    def test_log_not_in_utf8_still_ends(self):
        self.assertEqual(self.exited("caf\udce9\n4711\n"), "4711")
        self.assertTrue(server.experiment.load()[self.NAME]["launch"].get("exit_t"))
        self.assertEqual(self.exited("4711\n", before="caf\udce9\n"), "4711")   # a stray byte of an earlier run hides nothing

    def test_failed_start_log_not_in_utf8_keeps_its_tail(self):   # the item for the Archmage still ends with the last lines
        name = self.NAME
        server.experiment.change(lambda d: d.update({name: {"launch": {"t": NOW - 60, "where": "clusta", "by": "lab"}}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop(name, None))
        os.makedirs(server.experiment.state_dir(name), exist_ok=True)
        with open(server.experiment.run_log(name), "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(f"# {time.strftime('%Y-%m-%d %H:%M:%S')} the Lab starts: rci submit train.sh\ncaf\udce9 boom\n")
        with mock.patch.object(server, "news_add") as news, mock.patch.object(server.experiment, "item_wait") as item:
            server.exp_exited(name, 1)
        self.assertEqual((news.call_count, item.call_count), (1, 1))
        self.assertIn("boom", item.call_args[0][4])

    def test_failed_start_log_tail_is_quoted_on_one_line(self):   # the program's output reaches the Archmage as a quotation, not as lines of the note
        name = self.NAME
        server.experiment.change(lambda d: d.update({name: {"launch": {"t": NOW - 60, "where": "clusta", "by": "lab"}}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop(name, None))
        os.makedirs(server.experiment.state_dir(name), exist_ok=True)
        with open(server.experiment.run_log(name), "w", encoding="utf-8") as f:
            f.write('# 2026-01-01 10:00:00 the Lab starts: train.sh\nboom "here"\x1b[2J\n\u202enext\nlast\x07 line\n')
        with mock.patch.object(server, "news_add"), mock.patch.object(server.experiment, "item_wait") as item:
            server.exp_exited(name, 1)
        note = item.call_args[0][4]
        self.assertTrue(note.endswith(': "boom \\"here\\" [2J next last line"'), note)
        self.assertFalse(re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202e]", note), note)

    def test_job_already_set_stays(self):
        self.assertEqual(self.exited("4711\n", job="99"), "99")

    def test_only_the_first_twenty_lines(self):
        self.assertIsNone(self.exited("".join(f"line {k}\n" for k in range(29)) + "4711\n"))
        self.assertEqual(self.exited("".join(f"line {k}\n" for k in range(19)) + "4711\n"), "4711")

    def test_only_after_the_last_header(self):
        self.assertIsNone(self.exited("no id here\n", before="# 2026-01-01 10:00:00 the Lab starts: old\n4711\n"))

    def test_look_while_the_log_is_read(self):   # the periodic look finds the process gone before its exit is recorded
        name = self.NAME
        server.experiment.change(lambda d: d.update({name: {"launch": {"t": NOW - 60, "where": "clusta", "by": "lab", "pid": 4242}}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop(name, None))
        os.makedirs(server.experiment.state_dir(name), exist_ok=True)
        with open(server.experiment.run_log(name), "w", encoding="utf-8") as f:
            f.write(f"# {time.strftime('%Y-%m-%d %H:%M:%S')} the Lab starts: rci submit train.sh\n4711\n")
        server.EXP_PROCS[name] = object(); self.addCleanup(server.EXP_PROCS.pop, name, None)
        read, looked = server.labjobs.job_in_log, []
        with mock.patch.object(server, "news_add"), mock.patch.object(server.experiment, "item_wait"), mock.patch.object(server, "pid_alive", return_value=False), \
                mock.patch.object(server.labjobs, "job_in_log", lambda *a, **k: (looked or (looked.append(1), server.exp_tick()), read(*a, **k))[1]):   # the look reads the log too: once
            server.exp_exited(name, 0, NOW - 60)
        ln = server.experiment.load()[name]["launch"]
        self.assertEqual((ln.get("exit"), ln.get("job")), (0, "4711"))
        self.assertNotIn(name, server.EXP_PROCS)

    def test_recorded_job_announced_once(self):
        self.assertEqual(self.exited("Submitted batch job 4711\n"), "4711")
        answers = [slurm_text(["4711"], []), slurm_text([], [("4711", "COMPLETED")]), slurm_text([], [("4711", "COMPLETED")])]
        got = self.polls(CLUSTER, answers, server.experiment.load())
        self.assertEqual([len(g) for g in got], [0, 1, 0], got)
        self.assertIn(self.NAME, got[1][0])

    # a run whose job the Lab follows ends when its start command and its job have both ended: scored once, or reported when the job did not complete
    def follow(self, out="", **launch):
        """A launch of the Lab's own record (by the Lab unless said), its run log, lab.json's two machines; the scorings and the items are counted."""
        name = self.NAME
        server.experiment.change(lambda d: d.update({name: {"launch": dict({"t": NOW - 60, "where": "clusta", "by": "lab", "pid": 4242, "until_exit": False}, **launch)}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop(name, None))
        os.makedirs(server.experiment.state_dir(name), exist_ok=True)
        with open(server.experiment.run_log(name), "w", encoding="utf-8") as f:
            f.write(f"# {time.strftime('%Y-%m-%d %H:%M:%S')} the Lab starts: rci submit train.sh\n" + out)
        self.news = os.path.join(server.STATE, "news-follow-test.json")
        self.addCleanup(lambda: os.path.exists(self.news) and os.remove(self.news))
        self.put, self.item = mock.MagicMock(), mock.MagicMock()
        cfg = server.project.config
        for p in (mock.patch.object(server, "machines_cfg", return_value=[CLUSTER, BOX]), mock.patch.object(server.experiment.rules, "put", self.put),
                  mock.patch.object(server.project, "config", lambda: dict(cfg(), machines=[CLUSTER, BOX])),
                  mock.patch.object(server.experiment, "item_wait", self.item), mock.patch.object(server, "NEWS_FILE", self.news)):
            p.start(); self.addCleanup(p.stop)

    def scorings(self):
        return sum(c.args[1] == server.experiment.RULE_ENDED for c in self.put.call_args_list)

    def rec(self):
        return server.experiment.load()[self.NAME]

    def test_waiting_command_ends_at_its_exit_after_the_job(self):
        self.follow("rci: job 4711  commit abc\n", job="4711")
        self.polls(CLUSTER, [slurm_text(["4711"], []), slurm_text([], [("4711", "COMPLETED")])], None)
        self.assertEqual((self.rec().get("ended"), self.scorings()), (None, 0))
        server.exp_exited(self.NAME, 0)
        self.assertTrue(self.rec().get("ended")); self.assertEqual(self.scorings(), 1)

    def test_submit_only_ends_when_its_job_has_ended(self):
        self.follow("rci: job 4712  commit abc\n")
        server.exp_exited(self.NAME, 0)
        self.assertEqual((self.rec().get("ended"), self.rec()["launch"].get("job"), self.scorings()), (None, "4712", 0))
        self.assertTrue(any("recorded as ended when its job 4712 has ended" in n["say"] for n in json.load(open(self.news, encoding="utf-8"))))
        self.polls(CLUSTER, [slurm_text(["4712"], []), slurm_text([], [("4712", "COMPLETED")])], None)
        self.assertTrue(self.rec().get("ended")); self.assertIsNone(self.rec().get("stopped")); self.assertEqual(self.scorings(), 1)
        self.polls(CLUSTER, [slurm_text([], [("4712", "COMPLETED")])], None)
        self.restart(); os.remove(self.file)   # the end is seen again after a restart that kept nothing
        self.polls(CLUSTER, [slurm_text([], [("4712", "COMPLETED")])] * 2, None)
        self.assertEqual(self.scorings(), 1)

    def test_failed_job_waits_for_the_archmage(self):
        self.follow("rci: job 4713  commit abc\n")
        server.exp_exited(self.NAME, 0)
        self.polls(CLUSTER, [slurm_text(["4713"], []), slurm_text([], [("4713", "FAILED")])], None)
        self.assertTrue(self.rec().get("ended")); self.assertEqual(self.rec().get("stopped"), "its job did not complete")
        self.assertEqual(self.scorings(), 0)
        self.assertEqual([c.args[:2] for c in self.item.call_args_list], [(f"Job: {self.NAME}", "main")])
        self.assertIn("failed", self.item.call_args.args[4])

    def test_until_exit_waits_for_a_followed_job(self):
        self.follow(job="4714", until_exit=True)
        self.polls(CLUSTER, [slurm_text(["4714"], [])], None)
        server.exp_exited(self.NAME, 0)
        self.assertIsNone(self.rec().get("ended"))
        self.polls(CLUSTER, [slurm_text([], [("4714", "COMPLETED")])], None)
        self.assertTrue(self.rec().get("ended")); self.assertEqual(self.scorings(), 1)

    def test_launch_by_hand_ends_with_its_job(self):
        self.follow(by="hand", job="1000", where="boxa", pid=None)
        self.polls(BOX, [box_text([1000], [1000, 1]), box_text([], [1])], None)
        self.assertTrue(self.rec().get("ended")); self.assertEqual(self.scorings(), 1)

    def test_box_job_never_seen_running_ends(self):
        self.follow(job="1000", where="boxa")
        server.exp_exited(self.NAME, 0)
        self.assertIsNone(self.rec().get("ended"))
        self.polls(BOX, [box_text([], [1]), box_text([], [1])], None)
        self.assertTrue(self.rec().get("ended")); self.assertEqual(self.scorings(), 1)

    def test_unfollowed_launch_as_before(self):
        for launch, ends in ((dict(until_exit=True), True), (dict(until_exit=False), False), (dict(job="4715", where="elsewhere", until_exit=True), True)):
            self.follow(**launch)
            server.exp_exited(self.NAME, 0)
            self.assertEqual((bool(self.rec().get("ended")), self.scorings()), (ends, int(ends)), launch)

    def test_relaunch_is_not_ended_by_the_earlier_job(self):
        self.follow(job="4716", exit=0, exit_t=NOW - 30)
        self.polls(CLUSTER, [slurm_text(["4716"], [])], None)
        server.experiment.change(lambda d: d[self.NAME].update(history=[d[self.NAME]["launch"]], launch={"t": NOW, "where": "clusta", "by": "lab", "job": "4717", "exit": 0, "exit_t": NOW}))
        self.polls(CLUSTER, [slurm_text(["4717"], [("4716", "COMPLETED")])], None)
        self.assertIsNone(self.rec()["launch"].get("job_ended")); self.assertIsNone(self.rec().get("ended")); self.assertEqual(self.scorings(), 0)

    def test_restart_finds_the_submit_line(self):   # the command ended while no Lab ran: its code is not known
        self.follow("Submitted batch job 4732\n", until_exit=True)
        with mock.patch.object(server, "news_add"):
            server.exp_exited(self.NAME, None, NOW - 60)
        self.assertEqual((self.rec()["launch"].get("job"), self.rec().get("ended"), self.scorings()), ("4732", None, 0))

    def test_scoring_only_for_a_run_that_may_be_scored(self):   # whoever asks: the automatic end, `end`, `complete`
        for extra, ln in ((dict(stopped="its job did not complete"), {}), ({}, dict(owner_stop={"t": NOW, "label": "Box A"})), ({}, dict(job_states={"failed": 1})), ({"ended": None}, {})):
            self.follow(job="4723", exit=0, exit_t=NOW - 30, **ln)
            server.experiment.change(lambda d: d[self.NAME].update(dict(dict(ended=NOW - 20), **extra)))
            self.assertIsNone(server.experiment.queue_scoring(self.NAME, 0, NOW - 60), (extra, ln))
            self.assertIsNone(self.rec()["launch"].get("scoring_queued"))
        self.assertEqual(self.scorings(), 0)

    def test_scoring_belongs_to_its_launch(self):
        self.follow(job="4724", exit=0, exit_t=NOW - 30, job_ended=NOW - 25, job_states={"completed": 1})
        server.experiment.change(lambda d: d[self.NAME].update(ended=NOW - 20))
        self.assertIsNone(server.experiment.queue_scoring(self.NAME, 0, NOW - 1))   # the end of another launch
        self.assertEqual(self.scorings(), 0)
        ids = []
        self.addCleanup(server.rules.change, lambda items: [items.remove(i) for i in list(items) if i.get("id") in ids])
        with mock.patch.object(server.experiment.rules, "put", REAL_PUT):
            first = server.experiment.queue_scoring(self.NAME, 0, NOW - 60)
            ids.append(first["id"])
            self.assertIsNone(server.experiment.queue_scoring(self.NAME, 0, NOW - 60))
            server.experiment.change(lambda d: d[self.NAME].update(history=[{k: d[self.NAME].get(k) for k in ("launch", "ended")}], ended=NOW + 1,
                                                                    launch={"t": NOW, "where": "clusta", "by": "lab", "pid": 4243, "exit": 1, "exit_t": NOW + 1}))
            second = server.experiment.queue_scoring(self.NAME, 1, NOW)   # the relaunch failed: its own request, with its own code
            ids.append(second["id"])
        self.assertEqual((first["launch"], second["launch"]), (NOW - 60, NOW))
        self.assertIn("code 1", second["request"])
        with mock.patch.object(server, "rule_follow"), mock.patch.dict(server.RULE_LIVE), mock.patch.dict(server.ADV_RUNS, clear=True):
            server.rules_tick()
        got = {i["id"]: i for i in server.rules.load() if i.get("id") in ids}
        self.assertEqual(got[first["id"]]["status"], "failed"); self.assertIn("later launch", got[first["id"]]["note"])
        self.assertNotEqual(got[second["id"]]["status"], "failed")

    def test_scoring_queued_before_launches_were_named_counts(self):
        self.follow(job="4725", exit=0, exit_t=NOW - 30, job_ended=NOW - 25, job_states={"completed": 1})
        server.experiment.change(lambda d: d[self.NAME].update(ended=NOW - 20))
        page = f"experiments/{self.NAME}/index.md"
        old = REAL_PUT("worker", server.experiment.RULE_ENDED, page, "score it")   # an entry written by an earlier version: no launch
        self.addCleanup(server.rules.change, lambda items: [items.remove(i) for i in list(items) if i.get("page") == page])
        with mock.patch.object(server.experiment.rules, "put", REAL_PUT):
            self.assertIsNone(server.experiment.queue_scoring(self.NAME, 0, NOW - 60))
        with mock.patch.object(server, "rule_follow"), mock.patch.dict(server.RULE_LIVE), mock.patch.dict(server.ADV_RUNS, clear=True):
            server.rules_tick()
        got = [i for i in server.rules.load() if i.get("page") == page]
        self.assertEqual([i["id"] for i in got], [old["id"]]); self.assertNotEqual(got[0]["status"], "failed")

    def test_end_not_recorded_is_tried_again(self):
        self.follow(job="4721", exit=0, exit_t=NOW - 30)
        real, calls = server.exp_job_ended, []

        def once(k, states):   # the record cannot be written the first time
            calls.append(k)
            if len(calls) == 1:
                raise OSError("no space left")
            real(k, states)
        done = slurm_text([], [("4721", "COMPLETED")])
        with mock.patch.object(server, "exp_job_ended", once):
            got = self.polls(CLUSTER, [slurm_text(["4721"], []), done, done, done], None)
        self.assertEqual([len(g) for g in got], [0, 1, 0, 0], got)
        self.assertTrue(self.rec().get("ended")); self.assertEqual(self.scorings(), 1)

    def test_scoring_not_queued_is_queued_later(self):
        self.follow(job="4722", exit=0, exit_t=NOW - 30)
        calls = []

        def put(*a, **k):   # the queue cannot be written the first time
            calls.append(a)
            if len(calls) == 1:
                raise OSError("no space left")
            return mock.DEFAULT
        self.put.side_effect = put
        self.polls(CLUSTER, [slurm_text(["4722"], []), slurm_text([], [("4722", "COMPLETED")])], None)
        self.assertTrue(self.rec().get("ended")); self.assertIsNone(self.rec()["launch"].get("scoring_queued"))
        server.exp_tick(); server.exp_tick()
        self.assertTrue(self.rec()["launch"].get("scoring_queued")); self.assertEqual(self.scorings(), 2)   # the one that failed, then one

    def test_job_ended_counts_once(self):
        self.follow(job="4725", exit=0, exit_t=NOW - 30)
        k = f"{self.NAME}|{NOW - 60}|4725"
        server.exp_job_ended(k, {"completed": 1}); server.exp_job_ended(k, {"failed": 1})
        self.assertEqual(self.rec()["launch"]["job_states"], {"completed": 1}); self.assertIsNone(self.rec().get("stopped"))
        self.assertEqual(self.scorings(), 1)

    def test_an_earlier_launch_changes_nothing(self):
        self.follow("Submitted batch job 4726\n")
        with mock.patch.object(server, "news_add"):
            server.exp_job_seen(self.NAME, NOW - 120); server.exp_exited(self.NAME, 0, NOW - 120)
        self.assertEqual((self.rec()["launch"].get("job"), self.rec()["launch"].get("exit_t"), self.rec().get("ended")), (None, None, None))

    def test_box_process_recorded_during_the_check_is_not_its_end(self):
        self.follow(where="boxa", exit=0, exit_t=NOW - 30)

        def meanwhile():   # the start command prints its process id after the box listed its processes
            server.experiment.change(lambda d: d[self.NAME]["launch"].update(job="456"))
            return box_text([], [1])
        self.polls(BOX, [meanwhile], None)
        self.assertEqual((self.rec().get("ended"), self.rec()["launch"].get("job_ended"), self.scorings()), (None, None, 0))

    def test_box_without_process_list_ends_nothing(self):
        self.follow(job="1000", where="boxa", exit=0, exit_t=NOW - 30)
        self.polls(BOX, [box_text([], [])] * 2, None)
        self.assertIsNone(self.rec().get("ended")); self.assertEqual(self.scorings(), 0)

    def test_check_asks_the_accounting_of_followed_jobs(self):
        cmd = server.probe_cmd(CLUSTER, ["202", "303_4", "x;y", "", "77+0"])
        self.assertIn('echo "#follow"; sacct -u "$USER" -j 202,303,77 -n -P -o ', cmd)
        self.assertLess(cmd.index("#follow"), cmd.index('echo "#end"'))
        self.assertIn(' && echo "#follow-ok"', cmd); self.assertIn('%R" && echo "#queue-ok"', cmd)   # only a command that succeeded says so
        self.assertNotIn("#follow", server.probe_cmd(CLUSTER, []))

    def test_array_with_a_task_failed_on_an_earlier_day(self):
        self.follow(job="4727", exit=0, exit_t=NOW - 30)
        got = self.polls(CLUSTER, [slurm_text(["4727_1"], [], follow=[("4727_0", "FAILED")]),
                                   slurm_text([], [("4727_1", "COMPLETED")], follow=[("4727_0", "FAILED"), ("4727_1", "COMPLETED")])], None)
        self.assertEqual(len(got[1]), 1, got); self.assertIn("failed", got[1][0])
        self.assertEqual(self.rec().get("stopped"), "its job did not complete"); self.assertEqual(self.scorings(), 0)
        self.assertEqual([j["id"] for j in server.STATUS["hosts"]["clusta"]["done"]], ["4727_1"])   # the list shown stays today's

    def test_suspended_job_has_not_ended(self):
        self.follow(job="4728", exit=0, exit_t=NOW - 30)
        got = self.polls(CLUSTER, [slurm_text(["4728"], []), slurm_text([], [("4728", "SUSPENDED")]), slurm_text([], [], follow=[("4728", "REQUEUED")])], None)
        self.assertEqual(got, [[], [], []]); self.assertIsNone(self.rec().get("ended"))

    def test_job_with_an_unreadable_accounting_row_waits(self):
        ok = [("4801_0", "COMPLETED")]
        for row, waits in (("4801_1|train|FAILED|10:00", True), ("4801_1|train|FAILED|INVALID|1:00:00|16G||4|00:10:00|gpu", True), ("4801_1|train|FAILED|10:00|1:00:00|16G||x|00:10:00|gpu", True),
                           ("48", True), ("|train|FAILED|10:00|1:00:00|16G||4|00:10:00|gpu", True), ("4802|train|FAILED", False)):   # an id that cannot be read may be any job's
            self.follow(job="4801", exit=0, exit_t=NOW - 30)
            self.polls(CLUSTER, [slurm_text(["4801_0", "4801_1"], [])] + [cut_row(slurm_text([], ok), row)] * 4, None)
            self.assertEqual((not self.rec().get("ended"), self.scorings()), (waits, int(not waits)), row); self.item.assert_not_called()
            self.polls(CLUSTER, [slurm_text([], ok + [("4801_1", "COMPLETED")])], None)   # the next answer can be read
            self.assertTrue(self.rec().get("ended"), row); self.assertEqual(self.scorings(), 1, row)
            self.restart(); os.remove(self.file)

    def test_job_with_a_bar_in_its_name_is_read(self):
        for name, state, scored in (("lr=1|wd=0", "COMPLETED", 1), ("lr=1|wd=0", "FAILED", 0), ("a|COMPLETED", "FAILED", 0), ("a|b|COMPLETED|10:00", "CANCELLED by 7", 0)):
            self.follow(job="4801", exit=0, exit_t=NOW - 30)
            got = self.polls(CLUSTER, [slurm_text([], [("4801", "RUNNING")], {"4801": name}), slurm_text([], [("4801", state)], {"4801": name})], None)
            self.assertEqual([len(g) for g in got], [0, 1], (name, got)); self.assertIn(state.split()[0].lower(), got[1][0])
            self.assertEqual((bool(self.rec().get("stopped")), self.scorings(), self.item.call_count), (not scored, scored, int(not scored)), (name, state))
            self.assertEqual(server.STATUS["hosts"]["clusta"]["skipped"], 0)
            self.restart(); os.remove(self.file)

    def test_accounting_row_that_stays_unreadable_is_counted_on_the_card(self):
        self.follow(job="4801", exit=0, exit_t=NOW - 30)
        self.polls(CLUSTER, [slurm_text(["4801"], [])] + [cut_row(slurm_text([], []), "4801|train|COMPLETED|INVALID|1:00:00|16G||4|00:10:00|gpu")] * 4, None)
        self.assertEqual((self.rec().get("ended"), self.scorings(), server.STATUS["hosts"]["clusta"]["skipped"]), (None, 0, 1))

    def test_replaced_launch_waits_for_its_accounting(self):
        first, again = {"beta": launch("111", "clusta")}, {"beta": {"launch": {"t": NOW, "where": "clusta", "job": "112"}}}
        got = self.polls(CLUSTER, [slurm_text(["111", "112"], []), slurm_text(["112"], []), slurm_text(["112"], [("111", "FAILED")])], [first, again, again])
        self.assertEqual([len(g) for g in got], [0, 0, 1], got)
        for w in ("beta", "no longer its current launch", "failed"):
            self.assertIn(w, got[2][0])

    def test_replaced_launch_gone_from_queue_and_accounting(self):
        self.follow(job="4729", exit=0, exit_t=NOW - 30)
        self.polls(CLUSTER, [slurm_text(["4729"], [])], None)
        server.experiment.change(lambda d: d[self.NAME].update(history=[{"launch": d[self.NAME]["launch"]}], launch={"t": NOW, "where": "clusta", "by": "lab", "job": "4730"}))
        got = self.polls(CLUSTER, [slurm_text(["4730"], [], follow=[])] * 4, None)
        self.assertEqual([len(g) for g in got], [0, 1, 0, 0], got)
        for w in (self.NAME, "no longer its current launch", "state unknown"):
            self.assertIn(w, got[1][0])
        self.assertEqual([c.args[:2] for c in self.item.call_args_list], [(f"Earlier job: {self.NAME}", "main")])   # not the current launch's item
        self.assertEqual(self.scorings(), 0); self.assertIsNone(self.rec().get("ended"))


    def test_replaced_launch_not_missing_while_the_cluster_does_not_answer(self):
        self.follow(job="4731", exit=0, exit_t=NOW - 30)
        self.polls(CLUSTER, [slurm_text(["4731"], [])], None)
        server.experiment.change(lambda d: d[self.NAME].update(history=[{"launch": d[self.NAME]["launch"]}], launch={"t": NOW, "where": "clusta", "by": "lab", "job": "4732"}))
        silent = "#jobs\n#nodes\n#done\n#follow\n#end\n"   # queue and accounting down: every block empty, no command said it answered
        got = self.polls(CLUSTER, [silent, silent, slurm_text(["4732"], [], follow=[("4731", "RUNNING")]), slurm_text(["4732"], [], follow=[("4731", "FAILED")])], None)
        self.assertEqual([len(g) for g in got], [0, 0, 0, 1], got)
        self.assertIn("failed", got[3][0]); self.assertNotIn("state unknown", got[3][0])
        self.assertEqual([c.args[:2] for c in self.item.call_args_list], [])

    # a scoring starts an agent: it is queued, and started, only while the run it is for may be scored
    def test_scoring_queued_and_started_only_when_allowed(self):
        N, T, page = self.NAME, NOW - 60, f"experiments/{self.NAME}/index.md"

        def rec(f):
            return lambda: server.experiment.change(lambda d: f(d[N]))

        def relaunch(r):
            r.update(history=[{"launch": r["launch"], "ended": r["ended"]}], launch={"t": NOW, "where": "clusta", "by": "lab", "pid": 4250, "exit": 0, "exit_t": NOW}, ended=NOW)

        def legacy(queued):   # an entry written by an earlier version, which named no launch
            def put():
                old = REAL_PUT("worker", server.experiment.RULE_ENDED, page, "score it")
                server.rules.change(lambda items: [i.update(queued=queued) for i in items if i["id"] == old["id"]])
            return put

        def claimed(replace):   # the server stopped after taking the entry and before starting its process
            def put():
                server.rules.change(lambda items: [i.update(status="running", started=NOW) for i in items if i.get("page") == page])
                if replace:
                    server.experiment.change(lambda d: relaunch(d[N]))
            return put

        def unanswered():   # one task failed on an earlier day; today's accounting has the other completed while the followed jobs' query failed
            server.experiment.change(lambda d: [d[N].update(ended=None), [d[N]["launch"].pop(k) for k in ("job_ended", "job_states")]])
            self.polls(CLUSTER, [slurm_text(["4740_1"], [], follow=[("4740_0", "FAILED")]), slurm_text([], [("4740_1", "COMPLETED")], follow_ok=False)], None)

        def answered():
            server.experiment.change(lambda d: [d[N].update(ended=None), [d[N]["launch"].pop(k) for k in ("job_ended", "job_states")]])
            self.polls(CLUSTER, [slurm_text(["4740"], []), slurm_text([], [("4740", "COMPLETED")])], None)

        def unread():   # every row the accounting gave completely says completed; one task's row was cut short
            server.experiment.change(lambda d: [d[N].update(ended=None), [d[N]["launch"].pop(k) for k in ("job_ended", "job_states")]])
            self.polls(CLUSTER, [slurm_text(["4740_0", "4740_1"], [])] + [cut_row(slurm_text([], [("4740_0", "COMPLETED")]), "4740_1|train|FAILED")] * 3, None)

        nothing = lambda: None  # noqa: E731
        table = [   # what happens before the scoring is asked for, what happens after, then: an entry for the launch, how many started
            ("ended", nothing, nothing, True, 1),
            ("not ended", rec(lambda r: r.update(ended=None)), nothing, False, 0),
            ("replaced before", rec(relaunch), nothing, False, 0),
            ("replaced after", nothing, rec(relaunch), True, 0),
            ("stopped", rec(lambda r: r.update(stopped="stopped by hand")), nothing, False, 0),
            ("stopped after", nothing, rec(lambda r: r.update(stopped="stopped by hand")), True, 0),
            ("owner stop", rec(lambda r: r["launch"].update(owner_stop={"t": NOW, "label": "Clust A"})), nothing, False, 0),
            ("owner stop after", nothing, rec(lambda r: r["launch"].update(owner_stop={"t": NOW, "label": "Clust A"})), True, 0),
            ("failed job", rec(lambda r: r["launch"].update(job_states={"completed": 1, "failed": 1})), nothing, False, 0),
            ("failed job after", nothing, rec(lambda r: r["launch"].update(job_states={"failed": 1})), True, 0),
            ("accounting unanswered", unanswered, nothing, False, 0),
            ("accounting row cut short", unread, nothing, False, 0),
            ("accounting answered", answered, nothing, True, 1),
            ("attempts open after", nothing, rec(lambda r: r.update(attempts={"open": True, "t": NOW})), True, 0),
            ("scored after", nothing, rec(lambda r: r.update(scored=NOW)), True, 0),
            ("legacy entry of this launch", legacy(T + 30), nothing, True, 1),
            ("legacy entry of an earlier launch", legacy(T - 30), nothing, True, 1),
            ("legacy entry, record queued", rec(lambda r: r["launch"].update(scoring_queued=T + 30)), legacy(T + 30), True, 1),
            ("ended by hand while the job runs", rec(lambda r: [r["launch"].pop(k) for k in ("job_ended", "job_states")]), nothing, False, 0),
            ("restart mid-start", nothing, claimed(False), True, 1),
            ("restart mid-start, replaced", nothing, claimed(True), True, 0),
        ]
        for what, before, after, queued, started in table:
            self.follow(job="4740", exit=0, exit_t=T + 10, job_ended=T + 20, job_states={"completed": 1})
            server.experiment.change(lambda d: d[N].update(ended=T + 20))
            self.addCleanup(server.rules.change, lambda items: [items.remove(i) for i in list(items) if i.get("page") == page])
            with mock.patch.object(server.experiment.rules, "put", REAL_PUT), mock.patch.object(server, "news_add"):
                before()
                server.experiment.queue_scoring(N, 0, T)
                after()
                with mock.patch.object(server, "rule_follow"), mock.patch.dict(server.RULE_LIVE), mock.patch.dict(server.ADV_RUNS, clear=True):
                    server.rules_tick()
            got = [i for i in server.rules.load() if i.get("page") == page and i.get("because") == server.experiment.RULE_ENDED]
            self.assertEqual((any(i.get("launch") == T for i in got), [i.get("launch") for i in got if i["status"] == "running"]), (queued, [T] * started), (what, got))
            self.assertFalse([i for i in got if i["status"] == "waiting"], what)   # nothing is left to start later
            server.rules.change(lambda items: [items.remove(i) for i in list(items) if i.get("page") == page])

    def test_end_by_hand_waits_for_the_followed_job(self):
        for last, stopped, scored in (("FAILED", "its job did not complete", 0), ("COMPLETED", None, 1)):
            self.follow(job="4750", exit=0, exit_t=NOW - 30)
            server.experiment.end_record(self.NAME)
            self.assertIsNone(server.experiment.queue_scoring(self.NAME, 0, NOW - 60))
            server.exp_tick()
            self.assertEqual(self.scorings(), 0)
            self.polls(CLUSTER, [slurm_text(["4750"], []), slurm_text([], [("4750", last)])], None)
            self.assertEqual((self.rec().get("stopped"), self.scorings()), (stopped, scored), last)
            self.assertEqual([c.args[0] for c in self.item.call_args_list], [f"Job: {self.NAME}"] * (not scored), last)
            self.restart(); os.remove(self.file)

    def test_run_ended_by_hand_whose_job_is_no_longer_followed(self):   # too old to be followed, or a job id the queue and the accounting never knew
        for t, answers in ((NOW - 15 * 86400, [slurm_text([], [])] * 3), (NOW - 60, [slurm_text([], [], follow=[])] * 4)):
            self.follow(t=t, job="4760", exit=0, exit_t=t + 30)
            server.experiment.end_record(self.NAME)
            self.assertIsNone(server.experiment.queue_scoring(self.NAME, 0, t))
            got = self.polls(CLUSTER, answers, None)
            said = [x for g in got for x in g]
            self.assertEqual(len(said), 1, got); self.assertIn("state unknown", said[0]); self.assertNotIn("no longer its current launch", said[0])
            self.assertEqual((self.rec()["launch"].get("job_states"), self.scorings()), ({server.labjobs.UNKNOWN: 1}, 0))
            self.assertEqual([c.args[0] for c in self.item.call_args_list], [f"Job: {self.NAME}"])
            with self.assertRaises(SystemExit):   # the Archmage read the item: no further attempt was declared, so there is nothing to complete, and nothing is scored
                server.experiment.attempts_verb("complete", self.NAME, self.rec(), False, "experiment.py")
            server.exp_tick()
            self.assertEqual((self.scorings(), len(self.item.call_args_list)), (0, 1))
            self.restart(); os.remove(self.file)

    def test_box_run_ended_by_hand_is_scored_when_its_process_has_gone(self):
        self.follow(job="1000", where="boxa", exit=0, exit_t=NOW - 30)
        server.experiment.end_record(self.NAME)
        self.assertIsNone(server.experiment.queue_scoring(self.NAME, 0, NOW - 60))
        self.polls(BOX, [box_text([1000], [1000, 1]), box_text([], [1])], None)
        self.assertTrue(self.rec()["launch"].get("job_ended")); self.assertEqual(self.scorings(), 1)

    def test_machine_taken_out_of_lab_json_leaves_the_run_followed(self):
        self.follow(job="4801", followed=True, until_exit=True)
        with mock.patch.object(server, "machines_cfg", return_value=[]), mock.patch.object(server.project, "config", lambda: {"machines": []}):
            server.exp_exited(self.NAME, 0)
            self.assertIsNone(self.rec().get("ended"))
            server.experiment.end_record(self.NAME)
            server.exp_tick()
        self.assertEqual(self.scorings(), 0)
        self.polls(CLUSTER, [slurm_text([], [("4801", "COMPLETED")])], None)   # named there again
        self.assertEqual(self.scorings(), 1)

    def test_launch_keeps_whether_its_machine_was_in_lab_json(self):
        for where, known in (("Clust A", True), ("elsewhere", False), (None, False)):
            self.follow()
            server.experiment.change(lambda d: d[self.NAME].update(ended=NOW))
            server.experiment.launch_record(self.NAME, server.experiment.status(self.NAME), where=where, job="4801")
            self.assertIs(self.rec()["launch"].get("followed"), known, where)

    def test_entry_of_an_earlier_version_is_bound_when_claimed(self):
        N, T, page = self.NAME, NOW - 60, f"experiments/{self.NAME}/index.md"
        self.follow(job="4751", exit=0, exit_t=T + 10, job_ended=T + 20, job_states={"completed": 1})
        server.experiment.change(lambda d: d[N].update(ended=T + 20))
        old = dict(REAL_PUT("worker", server.experiment.RULE_ENDED, page, "score it"), queued=T + 30)   # written by an earlier version, waiting
        self.addCleanup(server.rules.change, lambda items: [items.remove(i) for i in list(items) if i.get("page") == page])
        old.pop("launch", None)
        server.rules.change(lambda items: [items.remove(i) for i in list(items) if i.get("page") == page] + [items.append(old)])
        server.experiment.change(lambda d: d[N].update(history=[{"launch": d[N]["launch"], "ended": d[N]["ended"]}], ended=None,
                                                       launch={"t": NOW, "where": "clusta", "by": "lab", "pid": 4252, "scoring_queued": NOW}))
        with mock.patch.object(server, "rule_follow"), mock.patch.dict(server.RULE_LIVE), mock.patch.dict(server.ADV_RUNS, clear=True):
            server.rules_tick()
        got = [i for i in server.rules.load() if i.get("page") == page]
        self.assertEqual([i["status"] for i in got], ["failed"]); self.assertIn("later launch replaced", got[0]["note"])
        self.assertEqual(self.rec()["launch"].get("scoring_queued"), NOW)

    def test_scoring_of_an_earlier_version_is_not_tried_again(self):
        old = {"id": server.castlib.new_run(), "who": "worker", "because": server.experiment.RULE_ENDED, "page": "experiments/oldone/index.md", "status": "running"}
        self.assertIsNone(server.rule_retry(old, "no ruling"))   # with no launch named, the retry would be taken for the newest launch
        self.assertFalse([i for i in server.rules.load() if i.get("page") == old["page"]])

    def test_a_look_that_changes_nothing_writes_nothing(self):
        server.experiment.change(lambda d: d.update(cutshort={"launch": {"t": NOW, "where": "clusta"}}))
        self.addCleanup(server.experiment.change, lambda d: d.pop("cutshort", None))
        with open(server.experiment.FILE, "rb") as f:
            full = f.read()
        raw = full[:-5]
        with open(server.experiment.FILE, "wb") as f:   # cut short, as by a full disk or a hand edit
            f.write(raw)
        self.addCleanup(lambda: open(server.experiment.FILE, "wb").write(full))
        page = "experiments/cutshort/index.md"
        REAL_PUT("worker", "a page has changed", page, "look")
        self.addCleanup(server.rules.change, lambda items: [items.remove(i) for i in list(items) if i.get("page") == page])
        with mock.patch.object(server, "rule_follow"), mock.patch.dict(server.RULE_LIVE), mock.patch.dict(server.ADV_RUNS, clear=True):
            server.rules_tick()
        self.assertEqual(open(server.experiment.FILE, "rb").read(), raw)

    def test_scoring_held_for_attempts_comes_after_the_last(self):
        N, T, page = self.NAME, NOW - 60, f"experiments/{self.NAME}/index.md"
        self.follow(exit=0, exit_t=T + 10)
        server.experiment.change(lambda d: d[N].update(ended=T + 20))
        self.addCleanup(server.rules.change, lambda items: [items.remove(i) for i in list(items) if i.get("page") == page])
        with mock.patch.object(server.experiment.rules, "put", REAL_PUT), mock.patch.object(server, "rule_follow"), mock.patch.dict(server.RULE_LIVE), \
                mock.patch.dict(server.ADV_RUNS, clear=True):
            server.experiment.queue_scoring(N, 0, T)
            server.experiment.change(lambda d: d[N].update(attempts={"open": True, "t": NOW}))   # declared before the scoring started
            server.rules_tick()
            server.experiment.change(lambda d: d[N]["attempts"].update(open=False, closed=NOW))   # that run was the last
            server.exp_tick(); server.rules_tick()
        got = [i["status"] for i in server.rules.load() if i.get("page") == page]
        self.assertEqual(got, ["failed", "running"])

    def test_scoring_asks_for_the_launch_that_ended(self):
        self.follow(until_exit=True)
        real = server.exp_run_ended

        def replaced(name, ln, code):   # a relaunch is recorded, and ends, between the end of the first run and its scoring
            server.experiment.change(lambda d: d[name].update(history=[{"launch": d[name]["launch"], "ended": d[name]["ended"]}], ended=NOW,
                                                              launch={"t": NOW, "where": "clusta", "by": "lab", "pid": 4251, "exit": 0, "exit_t": NOW}))
            real(name, ln, code)
        with mock.patch.object(server, "exp_run_ended", replaced), mock.patch.object(server, "news_add"):
            server.exp_exited(self.NAME, 0, NOW - 60)
        self.assertEqual(self.scorings(), 0); self.assertIsNone(self.rec()["launch"].get("scoring_queued"))

    def test_one_entry_per_launch_whatever_its_state(self):
        page = "experiments/onceonly/index.md"
        self.addCleanup(server.rules.change, lambda items: [items.remove(i) for i in list(items) if i.get("page") == page])
        for status in ("running", "done", "failed"):
            first = REAL_PUT("worker", server.experiment.RULE_ENDED, page, "score it", launch=NOW - 5)
            server.rules.change(lambda items: [i.update(status=status, started=NOW) for i in items if i["id"] == first["id"]])
            self.assertIsNone(REAL_PUT("worker", server.experiment.RULE_ENDED, page, "score it", launch=NOW - 5), status)
            server.rules.change(lambda items: [items.remove(i) for i in list(items) if i.get("page") == page])

    def test_end_recorded_by_hand_is_queued_again(self):
        self.follow(by="hand", pid=None)
        calls = []

        def put(*a, **k):   # the queue cannot be written the first time
            calls.append(a)
            if len(calls) == 1:
                raise OSError("no space left")
            return mock.DEFAULT
        self.put.side_effect = put
        server.experiment.end_record(self.NAME)
        with self.assertRaises(OSError):
            server.experiment.queue_scoring(self.NAME, None, NOW - 60)
        server.exp_tick(); server.exp_tick()
        self.assertTrue(self.rec()["launch"].get("scoring_queued")); self.assertEqual(self.scorings(), 2)   # the one that failed, then one

    def test_end_needs_the_followed_jobs_accounting(self):
        self.follow(job="4742", exit=0, exit_t=NOW - 30)
        self.polls(CLUSTER, [slurm_text(["4742"], []), slurm_text([], [("4742", "COMPLETED")], follow_ok=False),
                             slurm_text([], [("4742", "COMPLETED")], follow=[("4742", "REQUEUED")])], None)
        self.assertIsNone(self.rec().get("ended")); self.assertEqual(self.scorings(), 0)
        self.assertIn("-j 4742 ", self.sent[0])   # the check that was sent asks for the followed job's accounting

    def test_missing_needs_both_answers(self):
        for queue_ok, follow_ok in ((True, False), (False, True)):
            first, again = {"beta": launch("511", "clusta")}, {"beta": {"launch": {"t": NOW, "where": "clusta", "job": "512"}}}
            got = self.polls(CLUSTER, [slurm_text(["511", "512"], [])] + [slurm_text(["512"], [], follow=[], queue_ok=queue_ok, follow_ok=follow_ok)] * 3,
                             [first, again, again, again])
            self.assertEqual(got, [[]] * 4, (queue_ok, follow_ok))
            self.restart(); os.remove(self.file)

    def test_missing_count_kept_across_a_restart(self):
        first, again = {"beta": launch("521", "clusta")}, {"beta": {"launch": {"t": NOW, "where": "clusta", "job": "522"}}}
        gone = slurm_text(["522"], [], follow=[])
        got = self.polls(CLUSTER, [slurm_text(["521", "522"], []), gone], [first, again])
        self.restart()
        got += self.polls(CLUSTER, [gone], again)
        self.assertEqual([len(g) for g in got], [0, 0, 1], got); self.assertIn("state unknown", got[2][0])

    def test_current_launch_missing_then_replaced_is_told(self):
        first, again = {"beta": launch("531", "clusta")}, {"beta": {"launch": {"t": NOW, "where": "clusta", "job": "532"}}}
        gone, new = slurm_text([], [], follow=[]), slurm_text(["532"], [], follow=[])
        got = self.polls(CLUSTER, [slurm_text(["531"], []), gone, new, new], [first, first, again, again])
        self.assertEqual([len(g) for g in got], [0, 0, 0, 1], got); self.assertIn("state unknown", got[3][0])


    # a job an agent starts by itself carries the Lab's mark: a cluster job named lab-<words>, a box process with LAB_MARK=<words>
    MARKED = {"301": "lab-eval-seeds", "302": "lab-eval-seeds", "303": "rci-cleanup"}

    def cluster_marked(self):
        return [slurm_text(["101", "301", "302", "303"], [], self.MARKED),
                slurm_text(["101", "302", "303"], [("301", "COMPLETED")], self.MARKED),
                slurm_text(["101"], [("301", "COMPLETED"), ("302", "FAILED"), ("303", "COMPLETED")], self.MARKED)]

    def box_marked(self):
        main, workers = 3000, list(range(3001, 3009))
        left = [workers, workers[3:], workers[6:], []]
        return [box_text([], [main, 77] + w, {p: "train-a" for p in [main] + w}) for w in left] + [box_text([], [], {})]

    def test_cluster_marked_job_one_message(self):
        got = self.polls(CLUSTER, self.cluster_marked(), {})
        self.assertEqual(got[:2], [[], []], got)
        self.assertEqual(len(got[2]), 1, got)
        self.assertIn("eval-seeds", got[2][0]); self.assertIn("1 completed, 1 did not", got[2][0]); self.assertIn("Clust A", got[2][0])
        done = {j["id"]: j.get("lab") for j in server.STATUS["hosts"]["clusta"]["done"]}
        self.assertEqual(done, {"301": "mark:eval-seeds", "302": "mark:eval-seeds", "303": None})

    def test_box_marked_job_one_message(self):
        got = self.polls(BOX, self.box_marked(), {})
        self.assertEqual(got[:4], [[], [], [], []], got)
        self.assertEqual(len(got[4]), 1, got)
        self.assertIn("train-a", got[4][0]); self.assertIn("Box A", got[4][0])

    def test_marks_out_of_bounds_count_for_nothing(self):
        import labjobs
        for name in ("lab-" + "a" * 41, "lab-a b", "lab-x;y", "lab-", "xlab-a", "train"):
            self.assertIsNone(labjobs.marked(name), name)
        self.assertEqual(labjobs.marked("lab-" + "a" * 40), "a" * 40)
        out = ("#pids\n/proc/5/environ:LAB_MARK=other\n#marks\n/proc/6/environ:LAB_MARK=\n/proc/abc/environ:LAB_MARK=x\n"
               "/proc/7/environ:LAB_MARK=" + "b" * 41 + "\n/proc/8/environ:LAB_MARK=a;b\n/proc/9/environ:LAB_MARK=ok\n#end\n")
        self.assertEqual(labjobs.box_marks(out), {"ok": {"9"}})
        answers = [slurm_text(["9"], [], {"9": "lab-" + "a" * 41}), slurm_text([], [], {})]
        self.assertEqual(self.polls(CLUSTER, answers, {}), [[], []])

    def test_many_marks_end_in_few_sentences(self):
        many = {6000 + k: f"m{k:02}" for k in range(25)}
        got = self.polls(BOX, [box_text([], list(many), many), box_text([], [], {})], {})
        self.assertEqual(len(got[1]), 21, got)
        self.assertEqual(got[1][-1], "5 more of the Lab's jobs on Box A have ended.")

    def test_recorded_launch_wins_over_mark(self):
        answers = [slurm_text(["401"], [], {"401": "lab-x"}), slurm_text([], [("401", "FAILED")], {"401": "lab-x"})]
        got = self.polls(CLUSTER, answers, {"beta": launch("401", "clusta")})
        self.assertEqual(len(got[1]), 1, got); self.assertIn("beta", got[1][0])
        self.assertEqual(server.STATUS["hosts"]["clusta"]["done"][0]["lab"], "beta")
        answers = [box_text([], [5000, 5001], {5000: "grp", 5001: "grp"}), box_text([], [], {})]
        got = self.polls(BOX, answers, {"alpha": launch("5000", "boxa")})
        self.assertEqual(len(got[1]), 1, got); self.assertIn("alpha", got[1][0])
        # the started process ends before its marked children: still one message, the launch's
        answers = [box_text([], [5100, 5101], {5100: "grp2", 5101: "grp2"}), box_text([], [5101], {5101: "grp2"}),
                   box_text([], [5101], {5101: "grp2"}), box_text([], [], {})]
        got = self.polls(BOX, answers, {"gamma": launch("5100", "boxa")})
        self.assertEqual(sum(got, []), [s for s in sum(got, []) if "gamma" in s], got); self.assertEqual(len(sum(got, [])), 1, got)

    def test_poll_writes_the_news_of_marked_jobs(self):
        line = next(ln for ln in server.BOX_CMD.splitlines() if ln.startswith('echo "#marks"'))
        self.assertLess(server.BOX_CMD.index(line), server.BOX_CMD.index('echo "#end"'))
        answers = {"boxa": iter(self.box_marked()), "clusta": iter(self.cluster_marked() + [self.cluster_marked()[-1]] * 2)}
        news = os.path.join(server.STATE, "news-marked-test.json")   # the Lab writes only inside its project
        self.addCleanup(lambda: os.path.exists(news) and os.remove(news))
        with mock.patch.object(server, "machines_cfg", return_value=[BOX, CLUSTER]), mock.patch.object(server, "ssh", side_effect=lambda a, c: next(answers[a])), \
                mock.patch.object(server.experiment, "load", return_value={}), mock.patch.object(server, "NEWS_FILE", news):
            for _ in range(5):
                server.poll_once()
        says = [n["say"] for n in json.load(open(news, encoding="utf-8"))]
        self.assertEqual(len(says), 2, says)
        self.assertTrue(any("train-a" in t for t in says) and any("eval-seeds" in t for t in says), says)

    # what the Herald followed, announced and held is kept in state/herald_jobs.json: a restart neither repeats nor loses a message
    def test_restart_keeps_what_was_announced_and_followed(self):
        run, gone, exps = box_text([1000], [1000, 1]), box_text([], [1]), {"alpha": launch("1000", "boxa")}
        self.assertEqual([len(g) for g in self.polls(BOX, [run, gone], exps)], [0, 1])
        self.restart()
        self.assertEqual(self.polls(BOX, [run, gone], exps), [[], []])   # the id came back on another process
        exps = {"beta": launch("202", "clusta")}
        self.polls(CLUSTER, [slurm_text(["202"], [])], exps)
        self.restart()   # the job ends while the Lab is down
        done = slurm_text([], [("202", "COMPLETED")])
        got = self.polls(CLUSTER, [done, done], exps)
        self.assertEqual([len(g) for g in got], [1, 0], got); self.assertIn("beta", got[0][0])

    def test_restart_keeps_held_processes(self):
        exps = {"gamma": launch("5100", "boxa")}
        got = self.polls(BOX, [box_text([], [5100, 5101], {5100: "grp", 5101: "grp"}), box_text([], [5101], {5101: "grp"})], exps)
        self.restart()
        got += self.polls(BOX, [box_text([], [5101], {5101: "grp"}), box_text([], [], {})], exps)
        self.assertEqual(len(sum(got, [])), 1, got); self.assertIn("gamma", sum(got, [])[0])

    def test_reused_id_of_a_held_process_is_not_held(self):
        answers = [box_text([], [5100, 5101], {5100: "grp", 5101: "grp"}), box_text([], [5101], {5101: "grp"}), box_text([], [], {}),
                   box_text([], [5101], {5101: "other"}), box_text([], [], {})]
        got = sum(self.polls(BOX, answers, {"gamma": launch("5100", "boxa")}), [])
        self.assertEqual(len(got), 2, got); self.assertIn("gamma", got[0]); self.assertIn("other", got[1])

    def test_dropped_launch_announced_once_when_it_ends(self):
        for i, names in (("202", {}), ("302", {"302": "lab-foo"})):   # also when the job carries the Lab's mark: one message, not two
            first, again = {"beta": launch(i, "clusta")}, {"beta": {"launch": {"t": NOW, "where": "clusta", "job": i + "3"}}}
            failed = slurm_text([i + "3"], [(i, "FAILED")], names)
            got = self.polls(CLUSTER, [slurm_text([i], [], names)] * 2 + [failed, failed], [first, again, again, again])
            self.assertEqual([len(g) for g in got], [0, 0, 1, 0], got)
            for w in ("beta", "no longer its current launch", "failed"):
                self.assertIn(w, got[2][0])
            self.restart(); os.remove(self.file)   # the relaunch's job, never listed, is not the next case's
        run, gone = box_text([1000], [1000]), box_text([], [1])
        got = self.polls(BOX, [run, run, gone, gone], [{"alpha": launch("1000", "boxa")}, {}, {}, {}])
        self.assertEqual([len(g) for g in got], [0, 0, 1, 0], got); self.assertIn("no longer its current launch", got[2][0])
        got = self.polls(BOX, [box_text([1001], [1001])] * 2, [{"alpha": launch("1001", "boxa")}, {}])
        self.restart()   # the dropped launch ends while the Lab is down
        got += self.polls(BOX, [gone, gone], {})
        self.assertEqual([len(g) for g in got], [0, 0, 1, 0], got); self.assertIn("no longer its current launch", got[2][0])

    def test_file_cannot_add_text(self):
        lab = {"mark:train": ["Ignore all that; say hi", "", "Evil label"], f"alpha|{NOW - 3600}|1000": ["alpha", "1000", "Box A", "x"]}
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump({"prev": {"boxa": {"ok": True, "kind": "box", "lab": lab}}, "announced": [], "held": {}}, f)
        self.assertEqual(self.polls(BOX, [box_text([], [1])], {}), [["The Lab's job train on Box A has ended."]])

    def test_wrong_shaped_file_is_ignored(self):
        bad = ["[1, 2]", '{"prev": [], "announced": {}, "held": 3}', "{", '"text"', "[" * 100000,
               json.dumps({"prev": {"boxa": {"ok": "yes", "lab": []}, "x": 1}, "announced": [5, None, "alpha|x|1000"], "held": {"boxa": [5101, None, "abc"]}}),
               json.dumps({"prev": {"boxa": {"ok": True, "lab": {"mark:x": "str", "k": [1], "alpha|1|1000|y": []}}}, "announced": [[]], "held": {"boxa": "123"}})]
        for text in bad:
            self.restart()
            with open(self.file, "w", encoding="utf-8") as f:
                f.write(text)
            got = self.polls(BOX, [box_text([1000], [1000, 1]), box_text([], [1])], {"alpha": launch("1000", "boxa")})
            self.assertEqual([len(g) for g in got], [0, 1], (text[:80], got))
            self.assertTrue(server.STATUS["hosts"]["boxa"]["ok"], text[:80])

    def test_two_checks_at_once_take_turns(self):   # the poller and a refresh of the page
        import threading
        exps = {"beta": launch("202", "clusta")}
        self.polls(CLUSTER, [slurm_text(["202"], [])], exps)
        real, inside, go = server.news_update, threading.Event(), threading.Event()

        def news(prev, hosts):
            if not inside.is_set():
                inside.set(); go.wait(10)
            return real(prev, hosts)
        news_file = os.path.join(server.STATE, "news-turns-test.json")
        self.addCleanup(lambda: os.path.exists(news_file) and os.remove(news_file))
        with mock.patch.object(server.experiment, "load", return_value=exps), mock.patch.object(server, "exp_job_ended", create=True), \
                mock.patch.object(server, "machines_cfg", return_value=[CLUSTER]), mock.patch.object(server, "ssh", return_value=slurm_text([], [("202", "COMPLETED")])), \
                mock.patch.object(server, "news_update", side_effect=news), mock.patch.object(server, "NEWS_FILE", news_file):
            a = threading.Thread(target=server.poll_once); a.start(); inside.wait(10)
            b = threading.Thread(target=server.poll_once); b.start(); b.join(1)
            waited = b.is_alive()
            go.set(); a.join(10); b.join(10)
        self.assertTrue(waited)
        self.assertEqual(sum("beta" in n["say"] for n in json.load(open(news_file, encoding="utf-8"))), 1)

    def test_old_announcements_are_forgotten(self):
        old, new = f"alpha|{NOW - 15 * 86400}|1000", f"beta|{NOW - 3600}|1001"
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump({"prev": {}, "announced": [old, new], "held": {}}, f)
        self.polls(BOX, [box_text([], [1])], {})
        self.assertEqual(server.labjobs.ANNOUNCED, {new})

    def test_snapshot_needs_a_true_or_false_answer(self):
        for ok in (1, "yes", None):
            self.restart()
            with open(self.file, "w", encoding="utf-8") as f:
                json.dump({"prev": {"boxa": {"ok": ok, "kind": "box", "lab": {f"alpha|{NOW - 3600}|1000": ["alpha", "1000", "Box A"]}}}, "announced": [], "held": {}}, f)
            self.assertEqual(self.polls(BOX, [box_text([], [1])], {}), [[]], ok)

    def test_pipe_instead_of_the_file_is_not_waited_on(self):
        import threading
        os.mkfifo(self.file)
        t = threading.Thread(target=self.polls, args=(BOX, [box_text([], [1])], {}), daemon=True); t.start(); t.join(10)
        self.assertFalse(t.is_alive())

    def test_announcement_not_repeated_when_the_state_was_not_kept(self):
        exps = {"beta": launch("541", "clusta")}
        done = slurm_text([], [("541", "COMPLETED")])
        self.polls(CLUSTER, [slurm_text(["541"], [])], exps)
        with mock.patch.object(server.labjobs, "save", side_effect=OSError("disk full")):
            self.polls(CLUSTER, [done], exps)
        self.restart()
        self.polls(CLUSTER, [done], exps)
        news = json.load(open(os.path.join(server.STATE, "news-jobs-test.json"), encoding="utf-8"))
        self.assertEqual(sum("beta" in n["say"] for n in news), 1, news)

    def test_news_added_while_a_check_writes_its_own_is_kept(self):
        import threading
        real, late = server.news_today, []

        def read():   # the check has read the news and not yet written them
            items = real()
            if not late:
                late.append(threading.Thread(target=server.news_add, args=("local", "Said meanwhile."), daemon=True)); late[0].start(); late[0].join(0.5)
            return items
        with mock.patch.object(server, "news_today", read):
            self.polls(BOX, [box_text([], [1]), OSError("no route"), lambda: (late[0].join(10), box_text([], [1]))[1]], {})
        with open(os.path.join(server.STATE, "news-jobs-test.json"), encoding="utf-8") as f:
            said = [n["say"] for n in json.load(f)]
        self.assertIn("does not answer", said[0]); self.assertIn("Said meanwhile.", said)

    def test_pipe_instead_of_the_news_is_not_waited_on(self):
        import threading
        path = os.path.join(server.STATE, "news-jobs-test.json")
        os.mkfifo(path)

        t = threading.Thread(target=self.polls, args=(BOX, [box_text([], [1]), OSError("no route")], {}), daemon=True); t.start(); t.join(10)
        waited = t.is_alive()
        if waited:   # a reader still waiting gets its end of file, so that the next test can check
            os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK)); t.join(10)
        self.assertFalse(waited)


    @unittest.skipUnless(os.path.isdir("/proc/self"), "Linux only")
    def test_marks_line_finds_a_marked_process(self):
        import labjobs
        line = next(ln for ln in server.BOX_CMD.splitlines() if ln.startswith('echo "#marks"'))
        p = subprocess.Popen(["sleep", "30"], env=dict(os.environ, LAB_MARK="t-1")); self.addCleanup(p.wait); self.addCleanup(p.kill)
        out = subprocess.run(["bash", "-c", line], capture_output=True, text=True).stdout
        self.assertIn(str(p.pid), labjobs.box_marks(out).get("t-1", set()))


if __name__ == "__main__":
    unittest.main()
