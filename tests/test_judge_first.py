"""Tests of the launch rules: the Judge rules first, the owner approves the bars and the cost once, the Lab's Hand
answers a "not yet" for at most three rounds a day, and one line of state.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no Claude Code is started)

Each test works in a Lab folder of its own, made with `lab init` in a temporary project. The tools are imported
with LAB_DIR pointing at a Lab made for this module; rulings of the Judge are recorded through tools/work.py, as
the Judge records them, with its row written as the running Lab writes one (who may ask the Lab: test_run_log.py).
"""
import atexit
import json
import warnings
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if "project" in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    import project
    LAB, PROJECT = project.LAB, project.ROOT
else:
    TMP = tempfile.mkdtemp(prefix="lab-test-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    PROJECT = os.path.join(TMP, "proj")
    os.makedirs(PROJECT)
    subprocess.run(["git", "init", "-q", PROJECT], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", PROJECT, "--name", "Test"], check=True, capture_output=True)
    LAB = os.path.join(PROJECT, "lab")
    os.environ["LAB_DIR"] = LAB
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home
for k in ("LAB_SENT_BY", "LAB_RULE_RUN", "LAB_TURN", "LAB_JOB", "LAB_BECAUSE", "LAB_SUMMON"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.join(APP, "tools"))

import experiment as X  # noqa: E402
import rules  # noqa: E402

NAME = "2026-12-17-test-run"
PAGE = f"experiments/{NAME}/index.md"
BARS = """- B1: the error is below 0.1; it holds when the mean over 10 cases is below 0.1.
- B2: the run takes under 10 minutes."""
SETUP = """- script: run.py
- machine request: ws-alpha, 4 cores pinned with taskset
- cases: 10
- seeds: 1 to 10
- training length: none
- precision: double
- expected length: about 10 minutes
- output: results/test.json"""
WORK = os.path.join(APP, "tools", "work.py")
KEEP = [sys.executable, "-c", f"import sys; sys.path.insert(0, {os.path.dirname(WORK)!r}); import cast, work; "
        "work.main(sys.argv[1:], keep=lambda new: cast.log_change(new['who'], new['run'], lambda old: cast.log_merge(old, new), add=True))"]
SEND = os.path.join(APP, "tools", "send.py")


def write_page(bars=BARS, setup=SETUP, old=True):
    path = os.path.join(LAB, "pages", PAGE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# A test run\n\n## Question\n\nDoes it work?\n\n## Bars\n\n{bars}\n\n## Setup\n\n{setup}\n")
    if old:   # the page has been still for a while (the server asks the Judge again only then)
        t = time.time() - 600
        os.utime(path, (t, t))


def judge(ruling, blocking=(), to_fix=(), check=True):
    """Record a ruling of the Judge before a launch, as he does it."""
    cmd = [*KEEP, "done", "Protocol check", "--who", "referee", "--page", PAGE, "--ruling", ruling, "--reason", "checked"]
    for b in blocking:
        cmd += ["--blocking", b]
    for n in to_fix:
        cmd += ["--to-fix", n]
    subprocess.run([*KEEP, "start", "Protocol check", "--who", "referee", "--page", PAGE], capture_output=True, env=dict(os.environ))
    r = subprocess.run(cmd, capture_output=True, text=True, env=dict(os.environ))
    if check:
        assert r.returncode == 0, r.stderr
    time.sleep(0.01)
    return r


def ready(*extra, argv=("echo", "run")):
    return X.make_ready(NAME, list(argv), where=extra[0] if extra else "ws-alpha", minutes=extra[1] if len(extra) > 1 else 10)


def open_items():
    try:
        return [w for w in json.load(open(os.path.join(LAB, "state", "work.json"))) if w.get("ended") is None and w.get("status") == "waiting"]
    except (OSError, ValueError):
        return []


def finish_rule_runs():
    rules.change(lambda items: [i.update(status="done", ended=time.time()) for i in items if i.get("status") in ("waiting", "running")])


class Base(unittest.TestCase):
    def setUp(self):
        st = os.path.join(LAB, "state")
        for f in ("experiments.json", "rules.json", "work.json"):
            p = os.path.join(st, f)
            if os.path.exists(p):
                os.remove(p)
        shutil.rmtree(os.path.join(st, "log"), ignore_errors=True)
        write_page()

    def ruled_may_launch(self):
        ready()
        judge("may launch")
        X.settle(NAME)


class StateRecovery(Base):
    def test_bad_history_never_becomes_a_new_empty_history(self):
        for raw in (b'{"launch":', b'[]', b'{"a": {}, "a": {}}', b'{"a":{"t":NaN}}', b'\xff'):
            with self.subTest(raw=raw):
                with open(X.FILE, "wb") as f:
                    f.write(raw)
                self.assertEqual(X.load(), {})
                update = mock.Mock()
                with self.assertRaises(ValueError):
                    X.change(update)
                update.assert_not_called()
                with open(X.FILE, "rb") as f:
                    self.assertEqual(f.read(), raw)
        X.save({NAME: {"history": [{"ended": 1}]}})
        X.change(lambda d: d[NAME].update(ended=2))
        self.assertEqual(X.load()[NAME]["history"], [{"ended": 1}])

    def test_state_read_errors_and_special_files_stop_updates(self):
        X.save({NAME: {"ended": 1}})
        with mock.patch.object(X.json, "load", side_effect=OSError("read failed")):
            with self.assertRaises(OSError):
                X.change(lambda d: d.clear())
        self.assertEqual(X.load()[NAME]["ended"], 1)
        os.unlink(X.FILE)
        for link in (os.symlink, os.link, lambda _, path: os.mkfifo(path)):
            link(os.path.join(LAB, "pages", PAGE), X.FILE)
            try:
                with self.assertRaises((ValueError, OSError)):
                    X.change(lambda d: d.clear())
            finally:
                os.unlink(X.FILE)


class ApprovalBinding(Base):
    """(a) an approval survives a Setup-only edit and is cancelled by an edit of the Bars or of the cost."""

    def test_setup_only_edit_keeps_approval(self):
        self.ruled_may_launch()
        self.assertIsNone(X.approve(NAME))
        self.assertTrue(X.status(NAME)["seen"])
        write_page(setup=SETUP.replace("- output: results/test.json", "- output: results/test.json (corrected: written at 14:02, not 14:20)"))
        st = X.status(NAME)
        self.assertTrue(st["seen"], "a Setup-only edit must not cancel the approval")
        self.assertFalse(st["judge_ok"], "a Setup edit needs a new ruling")
        self.assertEqual(X.state_line(st), "waiting for the Judge")
        X.settle(NAME)   # the server asks the Judge again by itself
        self.assertTrue(any(i["who"] == "referee" and i["status"] == "waiting" for i in rules.load()))
        finish_rule_runs()
        judge("may launch")
        st = X.status(NAME)
        self.assertEqual(X.missing(st)[0], [])
        self.assertEqual(X.state_line(st), "starting")
        self.assertFalse(any(w["name"].startswith("Approval") for w in open_items()), "no new approval asked for")

    def test_bars_edit_cancels_and_says_what_changed(self):
        self.ruled_may_launch()
        X.approve(NAME)
        write_page(bars=BARS.replace("below 0.1", "below 0.2"))
        st = X.status(NAME)
        self.assertIsNone(st["seen"])
        self.assertTrue(any("0.1" in d and "0.2" in d for d in st["differs"]), st["differs"])
        X.settle(NAME)
        X.settle(NAME)
        cancelled = [w for w in open_items() if w["name"] == f"Approval cancelled: {NAME}"]
        self.assertEqual(len(cancelled), 1, "one item, raised once")
        self.assertIn("a bar changed", cancelled[0]["note"])
        self.assertIn("0.2", cancelled[0]["note"])

    def test_cost_edit_cancels(self):
        self.ruled_may_launch()
        X.approve(NAME)
        write_page(setup=SETUP.replace("4 cores", "16 cores"))
        st = X.status(NAME)
        self.assertIsNone(st["seen"])
        self.assertIn("cores in the machine request: 4 → 16", st["differs"])
        X.settle(NAME)
        self.assertIn("the cost changed", [w for w in open_items() if w["name"].startswith("Approval cancelled")][0]["note"])

    def test_minutes_given_to_ready_are_cost(self):
        self.ruled_may_launch()
        X.approve(NAME)
        ready("ws-alpha", 10)
        self.assertTrue(X.status(NAME)["seen"], "the same machine and minutes keep it")
        ready("ws-alpha", 30)
        st = X.status(NAME)
        self.assertIsNone(st["seen"])
        self.assertIn("expected minutes: 10 → 30", st["differs"])

    def test_legacy_approval_without_cost(self):
        """An approval stored before this rule (bars and setup text, no cost) holds while the bars and the Setup's
        machine lines are the same. (With no start command: such an approval covers no command.)"""
        ready(argv=())
        judge("may launch")
        st = X.status(NAME)
        X.change(lambda d: d.setdefault(NAME, {}).update(approval=dict(bars_hash=st["marks"]["bars_hash"], setup_hash="old", t=time.time(), bars=st["bars_text"], setup=SETUP, cmd=None)))
        self.assertTrue(X.status(NAME)["seen"])
        write_page(setup=SETUP + "\n- note: a sentence added later")
        self.assertTrue(X.status(NAME)["seen"])
        write_page(setup=SETUP.replace("4 cores pinned with taskset", "4 cores pinned with taskset (cores 16 to 19). Checked with uptime at 14:00"))
        self.assertTrue(X.status(NAME)["seen"], "a remark added to the machine line is not a change of the request")
        write_page(setup=SETUP.replace("ws-alpha", "ws-beta"))
        st = X.status(NAME)
        self.assertIsNone(st["seen"])
        self.assertIn("machine named in the machine request: ws-alpha → ws-beta", st["differs"])


CHEAP_SETUP = SETUP.replace("- machine request: ws-alpha, 4 cores pinned with taskset",
                            "- machine request: rci, partition cpufast, 1 node, 32 cores\n- memory: 64 GB\n- time limit: 2 hours")


class CheaperKeepsApproval(Base):
    """A request that only gets cheaper keeps the owner's approval; anything else cancels it."""

    def approved(self, minutes=70):
        write_page(setup=CHEAP_SETUP)
        ready("rci", minutes)
        judge("may launch")
        X.settle(NAME)
        self.assertIsNone(X.approve(NAME))
        self.assertTrue(X.status(NAME)["seen"])

    def test_only_lower_keeps_approval(self):
        self.approved()
        write_page(setup=CHEAP_SETUP.replace("64 GB", "16 GB").replace("32 cores", "16 cores").replace("2 hours", "1 hours"))
        ready("rci", 50)
        st = X.status(NAME)
        self.assertTrue(st["seen"], st["differs"])
        self.assertFalse(st["needs_approval"])
        low = st["seen"]["lowered"]
        for x in ("memory 64 → 16 GB", "cores 32 → 16", "time limit 2 → 1 h", "expected minutes 70 → 50"):
            self.assertIn(x, low)
        X.settle(NAME)
        self.assertFalse([w for w in open_items() if w["name"].startswith("Approval cancelled")])
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py"), "status", NAME], capture_output=True, text=True, env=dict(os.environ))
        self.assertIn("memory 64 → 16 GB", r.stdout)
        self.assertIn("still covers it", r.stdout)

    def test_one_up_one_down_cancels(self):
        """The case of 17.12.2026: cores 32 → 16, but the time limit 2 → 3 h and the expected minutes 70 → 110."""
        self.approved()
        write_page(setup=CHEAP_SETUP.replace("32 cores", "16 cores").replace("2 hours", "3 hours"))
        ready("rci", 110)
        st = X.status(NAME)
        self.assertIsNone(st["seen"])
        self.assertIn("time limit (hours) in the machine request: 2 → 3", st["differs"])
        self.assertIn("expected minutes: 70 → 110", st["differs"])
        self.assertIn("cores in the machine request: 32 → 16", st["differs"], "the full list of changes is shown")
        X.settle(NAME)
        self.assertIn("the cost changed", [w for w in open_items() if w["name"].startswith("Approval cancelled")][0]["note"])

    def test_unreadable_cancels(self):
        self.approved()
        write_page(setup=CHEAP_SETUP.replace("- memory: 64 GB", "- memory: as much as the node has"))
        st = X.status(NAME)
        self.assertIsNone(st["seen"], "memory read on one side only")
        self.assertIn("memory (GB) in the machine request: 64 → (not given)", st["differs"])

    def test_machine_change_cancels(self):
        self.approved()
        ready("ws-alpha", 70)
        self.assertIsNone(X.status(NAME)["seen"])
        self.approved()
        write_page(setup=CHEAP_SETUP.replace("cpufast", "cpu").replace("32 cores", "16 cores"))
        st = X.status(NAME)
        self.assertIsNone(st["seen"], "another partition cancels, even with fewer cores")
        self.assertIn("partition in the machine request: cpufast → cpu", st["differs"])

    def test_bars_change_cancels_even_with_cheaper_cost(self):
        self.approved()
        write_page(bars=BARS.replace("below 0.1", "below 0.2"), setup=CHEAP_SETUP.replace("64 GB", "16 GB"))
        st = X.status(NAME)
        self.assertIsNone(st["seen"])
        self.assertTrue(any("0.1" in d and "0.2" in d for d in st["differs"]), st["differs"])
        self.assertIn("memory (GB) in the machine request: 64 → 16", st["differs"])
        X.settle(NAME)
        self.assertIn("a bar changed", [w for w in open_items() if w["name"].startswith("Approval cancelled")][0]["note"])

    def test_fixer_may_lower_not_raise(self):
        write_page(setup=CHEAP_SETUP)
        ready("rci", 70)
        judge("not yet", blocking=["64 GB of memory is four times what the run needs; ask for 16 GB"])
        X.settle(NAME)
        req = [i for i in rules.load() if i.get("because") == X.RULE_FIX and i["status"] == "waiting"][0]["request"]
        self.assertIn("may only lower", req)
        write_page(setup=CHEAP_SETUP.replace("64 GB", "16 GB") + "\n- memory lowered: 64 → 16 GB, as the Judge asked")
        finish_rule_runs()
        did = X.settle(NAME)
        self.assertIn("cost lowered by the Hand: memory 64 → 16 GB", did)
        self.assertIsNone(X.status(NAME)["stuck"])
        judge("not yet", blocking=["the time limit is too short"])
        X.settle(NAME)
        write_page(setup=CHEAP_SETUP.replace("64 GB", "16 GB").replace("2 hours", "4 hours"))
        finish_rule_runs()
        self.assertIn("stuck: cost changed by the Hand", X.settle(NAME))
        self.assertIn("time limit (hours) in the machine request: 2 → 4", X.status(NAME)["stuck"]["text"])


class CommandBound(Base):
    """An approval covers the exact start command it was given with: another command is shown to the owner again,
    the same one starts without a second click."""

    def setUp(self):
        super().setUp()
        sys.path.insert(0, os.path.join(APP, "app"))
        import server
        from unittest import mock
        self.server = server
        server.EXP_PROCS.pop(NAME, None)   # a start of an earlier test
        real = subprocess.Popen

        def start(*a, **k):   # the Lab's start of a command (and the background flag scan) starts nothing; git and the tools still run
            return mock.Mock(pid=4242, wait=lambda: time.sleep(3600)) if k.get("start_new_session") else real(*a, **k)
        po = mock.patch.object(server.subprocess, "Popen", side_effect=start); self.po = po.start(); self.addCleanup(po.stop)

    def starts(self):
        return [c.args[0] for c in self.po.call_args_list if c.kwargs.get("start_new_session") and "flagscan" not in c.args[0]]

    def approved(self, argv=("echo", "run")):
        ready(argv=argv)
        judge("may launch")
        X.settle(NAME)
        self.assertIsNone(X.approve(NAME))

    def relaunch(self, *cmd):
        self.server.EXP_PROCS.pop(NAME, None)
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py"), "relaunch", NAME, "--", *cmd], capture_output=True, text=True, env=dict(os.environ), cwd=PROJECT)
        self.assertEqual(r.returncode, 0, r.stderr)

    def offered_again(self):
        st = X.status(NAME)
        self.assertIsNone(st["seen"])
        self.assertTrue(st["offer"] and st["cmd_changed"], st)
        self.assertTrue(any(d.startswith("start command:") and "echo other" in d for d in st["differs"]), st["differs"])
        self.assertIn('id="exp-approve"', "".join(self.server.exp_header(NAME)))

    def test_another_command_after_the_approval_waits(self):
        for argv in ((), ("echo", "run")):   # approved with no command (the launch held), or with another one
            with self.subTest(argv=argv):
                X.change(lambda d: d.pop(NAME, None))
                self.approved(argv)
                ready(argv=("echo", "other"))
                self.server.exp_tick()
                self.assertEqual(self.starts(), [])
                self.offered_again()

    def test_same_words_through_a_shell_are_told_apart(self):
        self.approved()
        ready(argv=("echo run",))
        st = X.status(NAME)
        self.assertIn("start command: echo run → echo run (now through bash -c)", st["differs"])
        head = "".join(self.server.exp_header(NAME))
        self.assertIn("the cost or the start command changed", head)
        self.assertIn("Start command (through bash -c)", head)

    def test_relaunch_with_another_command_waits(self):
        self.approved()
        self.assertTrue(self.server.lab_launch(NAME))
        self.relaunch("echo", "other")
        self.assertFalse(self.server.lab_launch(NAME))
        self.assertEqual(self.starts(), [["echo", "run"]])
        self.offered_again()

    def test_same_command_starts_without_a_second_click(self):
        self.approved()
        self.assertTrue(self.server.lab_launch(NAME))
        self.relaunch("echo", "run")
        self.assertTrue(self.server.lab_launch(NAME))
        self.assertEqual(self.starts(), [["echo", "run"]] * 2)
        self.assertLess(abs(X.load()[NAME]["launch"]["pid_t"] - time.time()), 60)   # when the process began: a server started later tells it by that

    def test_relaunch_header_starts_its_own_line(self):
        import labjobs
        self.approved()
        self.assertTrue(self.server.lab_launch(NAME))
        with open(X.run_log(NAME), "a", encoding="utf-8") as f:
            f.write("Submitted batch job 11\nall sent")   # the first command's output ends without a newline
        self.relaunch("echo", "run")
        self.assertTrue(self.server.lab_launch(NAME))
        with open(X.run_log(NAME), "a", encoding="utf-8") as f:
            f.write("Submitted batch job 13\n")
        self.assertEqual(labjobs.job_in_log(open(X.run_log(NAME), encoding="utf-8").read()), ["13"])

    def test_cheaper_with_the_same_command_keeps_it(self):
        write_page(setup=CHEAP_SETUP)
        ready("rci", 70)
        judge("may launch")
        self.assertIsNone(X.approve(NAME))
        write_page(setup=CHEAP_SETUP.replace("64 GB", "16 GB"))
        ready("rci", 50)
        judge("may launch")
        self.assertTrue(X.status(NAME)["seen"])
        self.assertTrue(self.server.lab_launch(NAME))
        self.assertEqual(self.starts(), [["echo", "run"]])


class JudgeFirst(Base):
    """(b) no approval is offered before "may launch"."""

    def test_stopping_the_judge_waits_until_an_explicit_request(self):
        sys.path.insert(0, os.path.join(APP, "app"))
        import server
        ready()
        rid = next(i["id"] for i in rules.load() if i["because"] == X.RULE_BEFORE)
        self.assertIsNone(server.rule_stop(rid))
        for _ in range(2):
            self.assertNotIn("judge queued", X.settle(NAME))
        self.assertFalse(X.status(NAME)["judge_ok"])
        self.assertFalse(X.status(NAME)["offer"])
        self.assertFalse([i for i in rules.load() if i["status"] == "waiting"])
        ready()
        self.assertEqual(len([i for i in rules.load() if i["status"] == "waiting" and i["because"] == X.RULE_BEFORE]), 1)

    def test_not_offered_before_ruling(self):
        ready()
        st = X.status(NAME)
        self.assertTrue(st["needs_approval"])
        self.assertFalse(st["offer"])
        self.assertEqual(X.state_line(st), "waiting for the Judge")
        X.settle(NAME)
        self.assertFalse([w for w in open_items() if w["name"].startswith("Approval")])
        self.assertIn("Judge", X.approve(NAME))   # refused, in words
        judge("not yet", blocking=["bar B1 does not say how the mean is taken"])
        X.settle(NAME)
        self.assertFalse(X.status(NAME)["offer"])
        self.assertFalse([w for w in open_items() if w["name"].startswith("Approval")])

    def test_offered_after_may_launch(self):
        ready()
        judge("may launch")
        st = X.status(NAME)
        self.assertTrue(st["offer"])
        self.assertEqual(X.state_line(st), "waiting for your approval")
        X.settle(NAME)
        X.settle(NAME)
        items = [w for w in open_items() if w["name"] == f"Approval: {NAME}"]
        self.assertEqual(len(items), 1)
        self.assertIn("ready for your approval", items[0]["note"])
        self.assertIsNone(X.approve(NAME))
        self.assertFalse([w for w in open_items() if w["name"] == f"Approval: {NAME}"])


class NotesOnly(Base):
    """(c) a ruling with only notes is "may launch"; "not yet" needs a blocking point."""

    def test_notes_only_is_may_launch(self):
        ready()
        judge("may launch", to_fix=["the time of the script edit is written as 16:37; the file says 16:38", "say which machine made the reference numbers"])
        st = X.status(NAME)
        self.assertTrue(st["judge_ok"])
        self.assertEqual([x["text"] for x in st["judge_notes"]][:1], ["the time of the script edit is written as 16:37; the file says 16:38"])
        X.settle(NAME)
        self.assertEqual(len(X.load()[NAME]["judge_notes"]), 2, "kept with the experiment")
        X.approve(NAME)
        X.launch_record(NAME, X.status(NAME), where="ws-alpha", minutes=10)
        self.assertEqual(len(X.load()[NAME]["launch"]["judge_notes"]), 2)
        self.assertIn("16:38", X.ask("audit", NAME), "the Tracker is told to check each note")

    def test_not_yet_without_blocking_is_refused(self):
        ready()
        r = judge("not yet", to_fix=["a wording"], check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("blocking point", r.stderr)
        self.assertIsNone(X.status(NAME)["judge"])

    def test_may_launch_with_blocking_is_refused(self):
        ready()
        r = judge("may launch", blocking=["bar B2 has no number"], check=False)
        self.assertNotEqual(r.returncode, 0)


class FixerLoop(Base):
    """(d) on "not yet" a Hand answers, for at most three rounds a day; then one item says "stuck"."""

    @mock.patch.object(X, "today", lambda: "2026-01-02")   # the rounds of "today" must not depend on the clock
    def test_three_rounds_then_stuck(self):
        ready()
        for n in (1, 2, 3):
            judge("not yet", blocking=[f"point {n}"])
            did = X.settle(NAME)
            self.assertIn(f"round {n} queued", did)
            fx = [i for i in rules.load() if i.get("because") == X.RULE_FIX and i["status"] == "waiting"]
            self.assertEqual(len(fx), 1)
            self.assertIn(f"point {n}", fx[0]["request"])
            self.assertIn("ready " + NAME + " --again", fx[0]["request"])
            self.assertEqual(X.state_line(X.status(NAME)), f"the Hand is answering the Judge (round {n} of 3)")
            self.assertEqual(X.settle(NAME), [], "one fixer at a time")
            finish_rule_runs()
            X.settle(NAME)   # the round ended with the bars and the cost unchanged: nothing to say
        judge("not yet", blocking=["point 4"])
        self.assertIn("stuck", X.settle(NAME))
        X.settle(NAME)
        st = X.status(NAME)
        self.assertTrue(X.state_line(st).startswith("stuck: The Judge still rules"))
        self.assertIn("point 4", X.state_line(st))
        self.assertEqual(len([w for w in open_items() if w["name"] == f"Stuck: {NAME}"]), 1, "one item for the owner")
        self.assertFalse([i for i in rules.load() if i.get("because") == X.RULE_FIX and i["status"] == "waiting"])

    def test_hand_says_stuck(self):
        ready()
        judge("not yet", blocking=["bar B2 cannot be met in 10 minutes on 4 cores"])
        X.settle(NAME)
        finish_rule_runs()
        X.stuck_set(NAME, "Bar B2 can only be met with more cores, which changes the cost.")
        self.assertEqual(X.state_line(X.status(NAME)), "stuck: Bar B2 can only be met with more cores, which changes the cost.")
        self.assertEqual(X.settle(NAME), [])
        judge("may launch")
        X.settle(NAME)
        st = X.status(NAME)
        self.assertIsNone(st["stuck"])
        self.assertFalse([w for w in open_items() if w["name"].startswith("Stuck")])

    def test_hand_that_changes_a_bar_is_stopped(self):
        ready()
        judge("not yet", blocking=["point"])
        X.settle(NAME)
        write_page(bars=BARS.replace("10 minutes", "20 minutes"))
        finish_rule_runs()
        self.assertIn("stuck: bars changed by the Hand", X.settle(NAME))

    def test_no_round_while_the_archmage_sent_a_hand(self):
        ready()
        rules.change(lambda items: items.append(dict(id="j1", kind="job", who="worker", name="fix " + NAME, page=PAGE, request="...", status="running", queued=time.time())))
        judge("not yet", blocking=["point"])
        self.assertEqual(X.settle(NAME), [])
        self.assertEqual(X.state_line(X.status(NAME)), "being prepared")

    def test_old_not_yet_starts_no_round(self):
        ready()
        judge("not yet", blocking=["point"])
        log = os.path.join(LAB, "state", "log", "referee.jsonl")
        recs = [json.loads(x) for x in open(log)]
        recs[-1]["ended"] -= X.FIX_FRESH_S + 60
        with open(log, "w") as f:
            f.write("".join(json.dumps(r) + "\n" for r in recs))
        self.assertEqual(X.settle(NAME), [])
        self.assertEqual(X.state_line(X.status(NAME)), "being prepared")

    def test_send_refuses_while_a_round_runs(self):
        ready()
        judge("not yet", blocking=["point"])
        X.settle(NAME)
        r = subprocess.run([sys.executable, SEND, "hand", "Fix the page", f"Answer the Judge on {NAME}: fix the bars text and declare it ready.", "--page", NAME],
                           capture_output=True, text=True, env=dict(os.environ))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("one Hand works on an experiment at a time", r.stderr)


class StateLine(Base):
    """(e) the one line of state, for each state."""

    def test_each_state(self):
        sl = lambda: X.state_line(X.status(NAME))  # noqa: E731
        self.assertEqual(sl(), "being prepared")
        ready()
        self.assertEqual(sl(), "waiting for the Judge")
        judge("not yet", blocking=["point"])
        self.assertEqual(sl(), "the Hand is answering the Judge (round 1 of 3)")
        X.settle(NAME)
        self.assertEqual(sl(), "the Hand is answering the Judge (round 1 of 3)")
        finish_rule_runs()
        ready()
        judge("may launch")
        self.assertEqual(sl(), "waiting for your approval")
        X.approve(NAME)
        self.assertEqual(sl(), "starting")
        X.launch_record(NAME, X.status(NAME), where="ws-alpha", minutes=10)
        self.assertRegex(sl(), r"^running until (\d\d?\.\d\d?\.\d{4} )?\d\d:\d\d$")   # the date too when the end falls on the next day
        X.end_record(NAME)
        self.assertEqual(sl(), "ended, being scored")
        X.change(lambda d: d[NAME].update(scored=time.time()))
        self.assertEqual(sl(), "scored")

    def test_stuck_and_status_prints_it_first(self):
        ready()
        X.stuck_set(NAME, "A bar needs a change.")
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py"), "status", NAME], capture_output=True, text=True, env=dict(os.environ), cwd=PROJECT)
        self.assertEqual(r.stdout.splitlines()[0], "stuck: A bar needs a change.")


class Withdraw(Base):
    """(f) `withdraw` takes a page out of the queue; a later `ready` brings it back for a new ruling and approval."""

    def run_tool(self, *args, env=None):
        return subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py"), *args], capture_output=True, text=True, env=dict(os.environ, **(env or {})), cwd=PROJECT)

    def test_withdraw_clears_offer_and_items(self):
        ready()
        judge("may launch")
        X.settle(NAME)
        self.assertTrue([w for w in open_items() if w["name"] == f"Approval: {NAME}"])
        X.stuck_set(NAME, "A bar needs a change.")
        self.assertTrue([w for w in open_items() if w["name"] == f"Stuck: {NAME}"])
        r = self.run_tool("withdraw", NAME, "superseded by another page; not run")
        self.assertEqual(r.returncode, 0, r.stderr)
        st = X.status(NAME)
        self.assertFalse(st["pending"])
        self.assertFalse(st["offer"])
        self.assertFalse(st["needs_approval"])
        self.assertEqual(X.state_line(st), "withdrawn: superseded by another page; not run")
        self.assertFalse([w for w in open_items() if NAME in w["name"]], "every item of the page is closed")
        self.assertIsNone(X.load()[NAME].get("ready"))
        self.assertEqual(X.load()[NAME]["withdrawn"]["ready"]["argv"], ["echo", "run"], "the ready record is kept with the withdrawal")
        self.assertEqual(X.settle(NAME), [])
        self.assertFalse(X.item_needed("Approval", NAME))
        r = self.run_tool("status", NAME)
        self.assertEqual(r.stdout.splitlines()[0], "withdrawn: superseded by another page; not run")
        self.assertIn("withdrawn:     at", r.stdout)
        r = self.run_tool("withdraw", NAME, "again")
        self.assertEqual(r.returncode, 0)
        self.assertIn("already withdrawn", r.stdout)

    def test_withdraw_stops_waiting_rounds(self):
        ready()
        judge("not yet", blocking=["point"])
        self.assertIn("round 1 queued", X.settle(NAME))
        self.assertTrue([i for i in rules.load() if i.get("because") == X.RULE_FIX and i["status"] == "waiting"])
        words, ok = X.withdraw(NAME, "not needed")
        self.assertTrue(ok)
        self.assertFalse([i for i in rules.load() if i.get("page") == PAGE and i["status"] in ("waiting", "running")])
        judge("not yet", blocking=["point 2"])
        self.assertEqual(X.settle(NAME), [], "no further round")
        r = self.run_tool("ready", NAME, "--again", env=dict(LAB_BECAUSE=X.RULE_FIX, LAB_SENT_BY="rule"))
        self.assertNotEqual(r.returncode, 0, "the fixer cannot bring it back")
        self.assertTrue(X.status(NAME)["withdrawn"])

    def test_approval_given_before_cannot_launch(self):
        self.ruled_may_launch()
        self.assertIsNone(X.approve(NAME))
        self.assertEqual(X.state_line(X.status(NAME)), "starting")
        X.withdraw(NAME, "withdrawn")
        st = X.status(NAME)
        self.assertFalse(st["pending"], "the server starts only a pending ready record")
        self.assertIsNone(st["seen"])
        r = self.run_tool("launch", NAME, "--where", "ws-alpha")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("withdrawn", r.stderr)
        self.assertFalse(X.load()[NAME].get("launch"))
        r = self.run_tool("relaunch", NAME)
        self.assertNotEqual(r.returncode, 0)
        ready()
        st = X.status(NAME)
        self.assertTrue(st["pending"])
        self.assertIsNone(st["seen"], "the approval given before the withdrawal does not count")
        self.assertFalse(st["judge_ok"], "nor does the ruling")
        self.assertTrue(X.missing(st)[0])
        self.assertTrue(X.missing(st)[1])

    def test_ready_afterwards_waits_for_the_judge(self):
        self.ruled_may_launch()
        X.approve(NAME)
        X.withdraw(NAME, "withdrawn")
        finish_rule_runs()
        r = self.run_tool("ready", NAME, "--again")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("brings it back", r.stdout)
        st = X.status(NAME)
        self.assertIsNone(st["withdrawn"])
        self.assertEqual(X.state_line(st), "waiting for the Judge")
        self.assertTrue(any(i["who"] == "referee" and i["status"] == "waiting" and i["page"] == PAGE for i in rules.load()), "the Judge is asked again")
        self.assertEqual(len(X.load()[NAME]["withdrawals"]), 1)
        judge("may launch")
        st = X.status(NAME)
        self.assertEqual(X.state_line(st), "waiting for your approval", "a new approval is needed")
        self.assertIsNone(X.approve(NAME))
        self.assertEqual(X.state_line(X.status(NAME)), "starting")

    def test_withdrawn_page_with_a_placeholder_scored_section(self):
        """A page whose Scored section says "Not yet run." is not taken for one scored before the record."""
        path = os.path.join(LAB, "pages", PAGE)
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n## Scored\n\nNot yet run.\n")
        ready()
        X.withdraw(NAME, "the investigation was concluded")
        st = X.status(NAME)
        self.assertFalse(st["older"])
        self.assertEqual(X.state_line(st), "withdrawn: the investigation was concluded")

    def test_planned_page_is_not_scored(self):
        """A planned page says "Not run yet." under Results and Scored: it was not scored, before the record or after."""
        path = os.path.join(LAB, "pages", PAGE)
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n## Results\n\nNot run yet.\n\n## Scored\n\nNot run yet.\n")
        st = X.status(NAME)
        self.assertFalse(st["older"] or st["scored_on_page"])
        self.assertEqual(X.state_line(st), "being prepared")
        with open(path, "a", encoding="utf-8") as f:
            f.write("- **B1**: holds.\n")   # a section that reports something still counts
        self.assertEqual(X.state_line(X.status(NAME)), "scored")

    def test_refuses_a_running_or_scored_page(self):
        self.ruled_may_launch()
        X.approve(NAME)
        X.launch_record(NAME, X.status(NAME), where="ws-alpha", minutes=10)
        words, ok = X.withdraw(NAME, "x")
        self.assertFalse(ok)
        self.assertIn("running", words)
        X.end_record(NAME)
        X.change(lambda d: d[NAME].update(scored=time.time()))
        self.assertFalse(X.withdraw(NAME, "x")[1])


if __name__ == "__main__":
    unittest.main()
