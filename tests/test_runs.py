"""Tests of the check that a run of Claude Code loaded the Lab's guard: a rule run or a turn of the chat whose guard
did not switch on is stopped before its first step.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no model is called)

A small script named `claude`, in a folder put first on PATH, stands in for Claude Code. With FAKE_ARM=1 it runs the
SessionStart hook it is given in --settings, as Claude Code does; then it prints a first step, waits FAKE_SLEEP
seconds and prints a result. Without the hook the guard never writes "armed", so the run must be stopped.
"""
import atexit
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
TMP = tempfile.mkdtemp(prefix="lab-test-runs-")
atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one may use a Lab made here
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import runview  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings
import work  # noqa: E402

BIN = os.path.join(TMP, "bin")
# every line is flushed: a rule run writes to a file and a chat turn reads a pipe, so a held line would come only at the end
FAKE = f"""#!{sys.executable}
import json, os, subprocess, sys, time
args = sys.argv[1:]
if os.environ.get("FAKE_ARM") == "1" and "--settings" in args:
    cmd = json.load(open(args[args.index("--settings") + 1]))["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    subprocess.run(cmd, shell=True, input=json.dumps(dict(hook_event_name="SessionStart")), text=True)   # it ends with "|| exit 2": a shell
print(json.dumps(dict(type="system", subtype="init", model="claude-fake-1")), flush=True)
if os.environ.get("FAKE_LIMITS"):
    print(os.environ["FAKE_LIMITS"], flush=True)
if os.environ.get("FAKE_CHILD") == "1":   # a step that started a program of its own: it holds the pipe too
    open(os.environ["FAKE_CHILD_PID"], "w").write(str(subprocess.Popen(["sleep", "60"]).pid))
    print(json.dumps(dict(type="system", subtype="init")), flush=True)
    time.sleep(60)
print(json.dumps(dict(type="assistant", message=dict(content=[]))), flush=True)
time.sleep(float(os.environ.get("FAKE_SLEEP", "30")))
print(json.dumps(dict(type="result", is_error=False, result="done")), flush=True)
sys.exit(int(os.environ.get("FAKE_CHAT_EXIT", "0")))
"""
UNARMED = "could not be switched on"
RUNS = os.path.join(project.STATE, "runs")
FOLLOW = server.claude_follow   # the real one, where a class stands in for it


class Runs(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(BIN, ignore_errors=True); os.makedirs(BIN)
        p = os.path.join(BIN, "claude")
        with open(p, "w", encoding="utf-8") as f:
            f.write(FAKE)
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        env = mock.patch.dict(os.environ, {"PATH": BIN + os.pathsep + "/usr/bin" + os.pathsep + "/bin"})
        env.start(); self.addCleanup(env.stop)
        os.environ.pop("LAB_RULE_STUB", None)

    def rule(self, arm, sleep="30"):
        os.environ.update(FAKE_ARM=arm, FAKE_SLEEP=sleep)
        item = dict(id=cast.new_run(), who="maintainability", request="Review x.", because="a test", page=None, limit_s=120, no_retry=True)
        kept = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in (rules.FILE, work.PATH, cast.log_path("maintainability"))}

        def put_back():   # the run writes its record, its end in the queues and its output: the Lab is shared with other modules
            for p, text in kept.items():
                if text is not None:
                    cast.write_atomic(p, text)
                elif os.path.exists(p):
                    os.remove(p)
            for f in os.listdir(server.RULE_DIR):
                if f.startswith(item["id"] + "."):
                    os.remove(os.path.join(server.RULE_DIR, f))
        self.addCleanup(put_back)
        t0 = time.time()
        server.rule_follow(item)
        self.left = [f for f in os.listdir(server.guard_home()) if item["id"] in f]   # its notes and its settings are removed
        rec = next(r for r in cast.log_read("maintainability") if r.get("rule_run") == item["id"])
        return time.time() - t0, str(rec.get("result"))

    def test_an_unarmed_rule_run_is_stopped(self):
        took, result = self.rule("0")
        self.assertLess(took, 25)
        self.assertIn(UNARMED, result)

    def test_an_armed_rule_run_goes_on(self):
        took, result = self.rule("1", "2")
        self.assertNotIn(UNARMED, result)
        self.assertIn("its last message was: done", result)   # the fake ran its hook, its first step and its sleep to the end
        self.assertGreaterEqual(took, 2)
        self.assertEqual(self.left, [])

    def test_an_unarmed_chat_turn_is_stopped(self):
        os.environ.update(FAKE_ARM="0")
        t0 = time.time()
        got = server.claude_follow(["claude", "-p", "hi"], dict(os.environ), dict(partial=""), server.Trace("t", time.time()),
                                   os.path.join(project.STATE, "guard_absent.jsonl"), "UNARMED")
        self.assertLess(time.time() - t0, 15)
        self.assertEqual(got["err"], "UNARMED")

    def test_the_run_holds_its_turn_while_it_goes(self):
        os.environ.update(FAKE_ARM="0", FAKE_SLEEP="1")
        run, seen = dict(partial=""), []
        th = threading.Thread(target=server.claude_follow, args=(["claude", "-p", "hi"], dict(os.environ), run, server.Trace("t9", time.time()), None, "UNARMED"), daemon=True)
        th.start()
        for _ in range(100):
            if run.get("proc"):
                seen.append(run.get("turn"))
                break
            time.sleep(0.05)
        th.join(20)
        self.assertEqual(seen, ["t9"])
        self.assertIsNone(run.get("turn"))

    def test_the_run_holds_its_model_while_it_goes(self):
        os.environ.update(FAKE_ARM="0", FAKE_SLEEP="1")
        run, got, seen = dict(partial=""), {}, []
        th = threading.Thread(target=lambda: got.update(server.claude_follow(["claude", "-p", "hi"], dict(os.environ), run, server.Trace("t", time.time()), None, "UNARMED")), daemon=True)
        th.start()
        for _ in range(100):
            if run.get("model"):
                seen.append(run["model"])
                break
            time.sleep(0.05)
        th.join(20)
        self.assertEqual(seen, ["claude-fake-1"])
        self.assertEqual(got["model"], "claude-fake-1")
        self.assertIsNone(run.get("model"))   # the next turn in the same dict does not show this one's model


class Stop(unittest.TestCase):
    setUp = Runs.setUp

    def reviewer(self, who="viewer"):
        tmp = tempfile.TemporaryDirectory(dir=project.STATE)
        self.addCleanup(tmp.cleanup)
        for obj, key, name in ((rules, "FILE", "rules.json"), (server, "RULE_DIR", "rules"), (cast, "LOG_DIR", "log"),
                               (work, "PATH", "work.json"), (server.checklib, "DIR", "checks")):
            patch = mock.patch.object(obj, key, os.path.join(tmp.name, name))
            patch.start()
            self.addCleanup(patch.stop)
        item = rules.put(who, "a test", None, "Review the toy figure.")
        self.addCleanup(server.JOB_STOP.pop, item["id"], None)
        return item

    def test_stopped_reviewer_and_child_end_without_retry_or_alert(self):
        item = self.reviewer()
        pidf = os.path.join(TMP, "review-child.pid")
        os.environ.update(FAKE_ARM="1", FAKE_CHILD="1", FAKE_CHILD_PID=pidf)
        item.update(status="running", started=time.time())
        rules.change(lambda items: items[0].update(item))
        th = threading.Thread(target=server.rule_follow, args=(item,), daemon=True)
        th.start()
        self.addCleanup(th.join, 15)
        self.addCleanup(lambda: th.is_alive() and rules.load()[0].get("pid") and server.stop_group(rules.load()[0]["pid"]))
        for _ in range(100):
            if os.path.isfile(pidf) and open(pidf).read().strip():
                break
            time.sleep(0.1)
        child = int(open(pidf).read())
        self.assertIsNone(server.rule_stop(item["id"]))
        th.join(15)
        self.assertFalse(th.is_alive())
        self.assertRaises(ProcessLookupError, os.kill, child, 0)
        stopped, = rules.load()
        self.assertEqual((stopped["status"], stopped["note"]), ("stopped", "stopped by the owner"))
        self.assertEqual(cast.log_read("viewer")[-1]["status"], "stopped")
        self.assertEqual(work.load(), [])
        self.assertIsNotNone(server.rule_stop(item["id"]))

    def test_waiting_check_does_not_apply_partial_findings_or_block_a_new_request(self):
        item = self.reviewer()
        c = server.checklib.new("look", who="viewer", target="toy.png", round=1, rounds=[dict(n=1, rule_run=item["id"])])
        self.assertIsNone(server.rule_stop(item["id"]))
        self.assertEqual(rules.load()[0]["status"], "stopped")
        with mock.patch.object(server.threading.Thread, "start") as launch:
            server.checks_tick()
            server.checks_tick()
            launch.assert_not_called()
        self.assertEqual(server.checklib.load(c["id"])["state"], "stopped")
        self.assertIsNone(server.open_check("look", target="toy.png"))
        self.assertIsNotNone(rules.put("viewer", "a test", None, "Check it again."))

    def test_only_reviewers_can_be_stopped_by_the_rule_route(self):
        item = self.reviewer("worker")
        self.assertIsNotNone(server.rule_stop(item["id"]))
        rules.change(lambda items: items[0].update(who="viewer", kind="job"))
        self.assertIsNotNone(server.rule_stop(item["id"]))
        self.assertEqual(rules.load()[0]["status"], "waiting")

    def test_review_stop_before_launch_starts_no_program(self):
        item = self.reviewer()
        item.update(status="running", started=time.time())
        rules.change(lambda items: items[0].update(item))
        self.assertIsNone(server.rule_stop(item["id"]))
        with mock.patch.object(server.subprocess, "Popen") as start:
            server.rule_follow(item)
            start.assert_not_called()
        self.assertEqual(rules.load()[0]["status"], "stopped")

    def test_late_ruling_after_stop_counts_for_neither_launch_nor_notifications(self):
        item = self.reviewer("referee")
        item.update(status="running", started=time.time())
        rules.change(lambda items: items[0].update(item))
        self.assertIsNone(server.rule_stop(item["id"]))
        rec = cast.record(run=cast.new_run(), who="referee", rule_run=item["id"], name="Judge", status="done", started=time.time(),
                          ended=time.time(), ruling="may launch", reason="fine")
        cast.log_put(rec)
        work.save([dict(rec, link="/report", say="Read this")])
        server.rule_follow(item)
        log, = cast.log_read("referee")
        w, = work.load()
        self.assertEqual((log["status"], log["ruling"], w["status"], w["link"], w["say"]), ("stopped", None, "stopped", None, None))

    def test_an_adopted_review_never_signals_a_process_by_pid(self):
        import logbook
        item = self.reviewer()
        item.update(status="running", started=time.time() - 300, pid=4242, limit_s=30)
        rules.change(lambda items: items[0].update(item))
        self.assertIn("cannot verify", server.rule_stop(item["id"]))
        self.assertNotIn("stop", rules.load()[0])
        env = logbook.give(item["id"], "rule", item["who"], rule_run=item["id"])
        self.addCleanup(logbook.drop, item["id"])
        with mock.patch.object(server, "pid_state", return_value=True), mock.patch.object(server, "stop_group") as stop:
            server.rule_follow(rules.load()[0], adopt=True)
        stop.assert_not_called()
        ended, = rules.load()
        self.assertEqual(ended["status"], "ran out of time")
        self.assertIn("no signal was sent", ended["note"])
        self.assertIsNone(logbook.caller(env["LAB_CALLER"]))
        row = dict(run=cast.new_run(), who=item["who"], name="Review", status="done", started=time.time(), ruling="fine")
        self.assertIn("error", logbook.post(dict(state=project.STATE, row=row), env["LAB_CALLER"]))

        check = server.checklib.new("look", who="viewer", target="toy.png", round=1, rounds=[dict(n=1, rule_run=item["id"])])
        with mock.patch.object(server.threading.Thread, "start") as launch:
            server.checks_tick()
            launch.assert_not_called()
        self.assertEqual(server.checklib.load(check["id"])["state"], "failed")

    def test_a_review_in_flight_cannot_report_after_revocation(self):
        import logbook
        item = self.reviewer()
        env = logbook.give(item["id"], "rule", item["who"], rule_run=item["id"])
        self.addCleanup(logbook.drop, item["id"])
        row = dict(run=cast.new_run(), who=item["who"], name="Review", status="done", started=time.time(), ruling="fine")
        with mock.patch.object(logbook, "problem", side_effect=lambda r: logbook.drop(item["id"])):
            result = logbook.post(dict(state=project.STATE, row=row), env["LAB_CALLER"])
        self.assertIn("no longer accepts", result["error"])
        self.assertFalse(cast.log_read(item["who"]))

    def test_restart_never_relaunches_a_reviewer_with_a_missing_pid(self):
        import logbook
        item = self.reviewer()
        for pid, stop in ((None, None), (None, "the owner"), (4242, "the owner")):
            with self.subTest(pid=pid, stop=stop):
                rid = cast.new_run()
                current = dict(item, id=rid, status="running", started=time.time(), pid=pid, stop=stop)
                rules.change(lambda items: items.__setitem__(slice(None), [dict(current)]))
                env = logbook.give(rid, "rule", item["who"], rule_run=rid)
                self.addCleanup(logbook.drop, rid)
                server.revoke_interrupted_reviews()
                self.assertIsNone(logbook.caller(env["LAB_CALLER"]))
                with mock.patch.object(server.threading.Thread, "start", autospec=True, side_effect=lambda t: t.run()), \
                        mock.patch.object(server, "pid_state") as probe, mock.patch.object(server, "rule_cmd") as launch:
                    server.rules_tick()
                    server.rules_tick()
                probe.assert_not_called()
                launch.assert_not_called()
                self.assertIsNone(logbook.caller(env["LAB_CALLER"]))
                closed, = rules.load()
                self.assertEqual(closed["status"], "failed")
                self.assertTrue(closed["review_unverified"])

    def test_a_command_that_cannot_be_built_ends_the_run_as_failed(self):
        item = self.reviewer()
        item.update(status="running", started=time.time())
        rules.change(lambda items: items[0].update(item))
        with mock.patch.object(server, "rule_cmd", side_effect=TypeError("unexpected keyword")), mock.patch.object(server, "rule_retry", return_value=None):
            server.rule_follow(rules.load()[0])
        ended, = rules.load()
        self.assertEqual(ended["status"], "failed")
        self.assertIn("did not finish: TypeError('unexpected keyword')", ended["note"])

    def test_a_persisted_stop_cannot_target_an_adopted_process(self):
        item = self.reviewer()
        item.update(status="running", started=time.time(), pid=4242, stop="the owner")
        rules.change(lambda items: items[0].update(item))
        with mock.patch.object(server, "pid_state", side_effect=[None, True, False]), mock.patch.object(server.time, "sleep"), \
                mock.patch.object(server, "stop_group") as stop:
            server.rule_follow(rules.load()[0], adopt=True)
        stop.assert_not_called()
        ended, = rules.load()
        self.assertEqual(ended["status"], "failed")
        self.assertIn("could not be confirmed", ended["note"])

    def test_stop_needs_a_signal_and_confirmed_group_exit(self):
        item = self.reviewer()
        for signal_sent, timed_out, group_gone in ((False, False, True), (True, True, True), (True, False, False)):
            with self.subTest(signal_sent=signal_sent, timed_out=timed_out, group_gone=group_gone):
                current = dict(item, id=cast.new_run(), status="running", started=time.time())
                rules.change(lambda items: items.__setitem__(slice(None), [dict(current)]))
                proc = mock.Mock(pid=4242, returncode=None)
                proc.poll.side_effect = lambda: server.rule_stop(current["id"])
                proc.wait.side_effect = subprocess.TimeoutExpired("claude", 10) if timed_out else None
                with mock.patch.object(server, "rule_cmd", return_value=["claude"]), mock.patch.object(server, "rule_notes", return_value=None), \
                        mock.patch.object(server.subprocess, "Popen", return_value=proc), mock.patch.object(server, "stop_group", return_value=signal_sent) as stop, \
                        mock.patch.object(server, "group_ended", return_value=group_gone):
                    server.rule_follow(current)
                stop.assert_called_once_with(4242)
                ended, = rules.load()
                self.assertEqual(ended["status"], "failed")
                self.assertIn("could not be confirmed", ended["note"])

    def test_morning_briefing_waits_for_the_latest_review_attempt(self):
        day = server.chat.today()
        state = dict(morning=dict(day=day, run="one", t=time.time() - 7200), evening=dict(day=day))
        queue = [dict(id="one", status="failed", retried="two"), dict(id="two", status="waiting")]
        with mock.patch.object(server.chat, "load", return_value=state), mock.patch.object(server.rules, "load", return_value=queue), \
                mock.patch.dict(server.CHAT_BUSY, briefing=False), mock.patch.object(server.threading.Thread, "start") as start:
            for status in ("waiting", "running", "stopped"):
                queue[-1].update(status=status)
                server.chat_tick()
                start.assert_not_called()
            queue[-1].update(status="done")
            server.chat_tick()
            start.assert_called_once()

    def test_stop_ends_the_turn_and_what_it_started(self):
        pidf = os.path.join(TMP, "child.pid")
        os.environ.update(FAKE_CHILD="1", FAKE_CHILD_PID=pidf)
        t = server.adv_new("writer", "a test")
        run = server.ADV_RUNS[t["id"]] = dict(busy=True, partial="", proc=None, stopped=False)
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        self.addCleanup(server.adv_change, "writer", lambda d: d.update(threads=[x for x in d["threads"] if x["id"] != t["id"]]))
        th = threading.Thread(target=server.claude_follow, args=(["claude", "-p", "hi"], dict(os.environ), run, server.Trace("t", time.time()), None, "UNARMED"), daemon=True)
        th.start()
        self.addCleanup(th.join, 20)
        self.addCleanup(lambda: run["proc"] and server.stop_group(run["proc"].pid))   # also when an assertion below fails
        for _ in range(100):
            if run["proc"] and os.path.exists(pidf) and open(pidf).read():
                break
            time.sleep(0.1)
        child = int(open(pidf).read())
        self.assertEqual(server.adv_post("writer", "stop", dict(thread=t["id"], turn="t")), dict(ok=True))
        th.join(20)
        self.assertFalse(th.is_alive())
        for _ in range(100):
            if not server.pid_alive(child):
                break
            time.sleep(0.1)
        self.assertFalse(server.pid_alive(child))

    def test_a_program_that_ignores_the_first_signal_goes_too(self):
        ready = os.path.join(TMP, "ignores.ready")
        code = f"import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); open({ready!r}, 'w').write('1'); time.sleep(60)"
        p = subprocess.Popen(["sh", "-c", f"{sys.executable} -c \"{code}\" & echo $! > {ready}.pid; wait"], start_new_session=True)
        self.addCleanup(lambda: subprocess.run(["kill", "-9", f"-{p.pid}"], capture_output=True))
        threading.Thread(target=p.wait, daemon=True).start()   # the leader is collected as soon as it ends, as a chat turn's is
        for _ in range(100):
            if os.path.exists(ready) and os.path.exists(ready + ".pid") and open(ready + ".pid").read().strip():
                break
            time.sleep(0.1)
        child = int(open(ready + ".pid").read())
        server.stop_group(p.pid)
        for _ in range(50):
            if not server.pid_alive(child):
                break
            time.sleep(0.1)
        self.assertFalse(server.pid_alive(child))

    def test_a_stop_before_the_process_started_is_kept(self):
        os.environ.update(FAKE_ARM="1", FAKE_SLEEP="30")
        t0 = time.time()
        run = dict(partial="", stopped=True)
        server.claude_follow(["claude", "-p", "hi"], dict(os.environ), run, server.Trace("t", time.time()), None, "UNARMED")
        self.assertLess(time.time() - t0, 15)
        self.assertIsNotNone(run.get("proc"))   # it was started, not refused before
        self.assertIsNotNone(run["proc"].returncode)
        self.assertRaises(OSError, os.killpg, run["proc"].pid, 0)   # nothing of its group is left

    def test_a_job_stopped_before_its_pid_was_known_is_stopped(self):
        p = mock.patch.object(server, "arch_inbox", lambda: None)   # no turn of the Archmage for the ended job
        p.start(); self.addCleanup(p.stop)
        os.environ.update(FAKE_ARM="1", FAKE_SLEEP="30")
        change = server.rules.change
        for before in (True, False):
            item = dict(id=cast.new_run(), kind="job", who="maintainability", request="Do x.", page=None, limit_s=120, status="running", started=time.time(), queued=time.time(), pid=None)
            change(lambda items: items.append(dict(item)))
            if before:   # Stop came after the queue took it, before it was started
                server.JOB_STOP[item["id"]] = "the owner"
                server.rule_follow(item)
            else:   # Stop came while its pid was being written: job_stop saw no pid
                def publish(fn, rid=item["id"]):
                    out = change(fn)
                    server.JOB_STOP.setdefault(rid, "the owner")
                    return out
                with mock.patch.object(server.rules, "change", publish):
                    t0 = time.time()
                    server.rule_follow(item)
                self.assertLess(time.time() - t0, 15)
            got = server.joblib.find(item["id"])
            self.assertEqual((got["status"], got["note"]), ("stopped", "stopped by the owner"))
            self.assertEqual(bool(got.get("pid")), not before)
            if got.get("pid"):
                self.assertRaises(OSError, os.killpg, got["pid"], 0)


class WorkList(unittest.TestCase):
    """The writers of state/work.json in the server and in tools/library.py, beside a work.py of another process."""
    def writers(self):
        """(what, the entry it finds in the list, the call, whether the call itself tells the failure to its caller)"""
        item = dict(Stop.reviewer(self, "referee"), status="running", started=time.time(), no_retry=True)
        job = dict(id="j00000a1", kind="job", who="worker", name="A job", status="running", queued=time.time(), started=time.time())
        rules.change(lambda items: items.__setitem__(slice(None), [item, job]))
        for p in (mock.patch.object(server.joblib, "DIR", os.path.dirname(work.PATH)), mock.patch.object(server, "arch_wake")):
            p.start(); self.addCleanup(p.stop)
        out = os.path.join(server.RULE_DIR, "run.jsonl")
        os.makedirs(server.RULE_DIR)
        c = server.castlib.registry()["referee"]

        def close():   # he opened his record of the run and did not close it
            cast.log_put(cast.record(run="r1", who="referee", rule_run=item["id"], name="Mine", status="running", started=time.time()))
            server.rule_close(item, c, out, False, "crashed")

        def found():
            import runpy
            with mock.patch.object(sys, "argv", ["library.py", "found", "A work, 2020", "--does", "the same"]), mock.patch("runlog.send"), mock.patch("builtins.print"):
                runpy.run_path(os.path.join(APP, "tools", "library.py"), run_name="__main__")
        mine = dict(name="Mine", status="running", started=1, ended=None)
        yield "work_put", dict(mine, run="r1"), lambda: server.work_put(dict(run="r1", status="done", ended=2)), False
        yield "job_close", dict(mine, job=job["id"]), lambda: server.job_close(job, out, False, "crashed"), False
        yield "rule_close", dict(mine, run="r1"), close, False
        yield "discard_review", dict(mine, rule_run=item["id"]), lambda: server.discard_review(item, c, {}, 2, "stopped", "stopped by the owner"), False
        yield "library.py", dict(mine, ended=2), found, True

    def test_an_update_of_another_writer_between_the_read_and_the_save_is_kept(self):
        read, me = cast.read_state, threading.get_ident()
        for what, entry, call, _ in self.writers():
            others = []

            def other(name):
                with work.updating() as items:
                    items.append(dict(name=name, status="running", started=1, ended=None))
                    work.save(items)

            def read_state(path, kind):
                got = read(path, kind)
                if path == work.PATH and threading.get_ident() == me:   # the other writer comes now: it is done at once, or waits for the lock
                    others.append(threading.Thread(target=other, args=(f"other {len(others)}",), daemon=True))
                    others[-1].start(); others[-1].join(0.5)
                return got
            with self.subTest(what):
                work.save([entry])
                with mock.patch.object(cast, "read_state", read_state):
                    call()
                    for t in others:
                        t.join(10)
                items = work.load()
                self.assertTrue(others)
                self.assertEqual({w["name"] for w in items if w["name"].startswith("other")}, {f"other {n}" for n in range(len(others))})
                self.assertIsNotNone(items[0]["ended"])
                self.assertEqual(len(items), 1 + len(others) + (what == "library.py"))

    def test_a_damaged_list_is_left_as_it_is_and_said(self):
        for what, _, call, raises in self.writers():
            for damaged in ('[{"name": "Kept", "sta', '{"name": "Kept"}'):
                with self.subTest(what, damaged=damaged):
                    with open(work.PATH, "w") as f:
                        f.write(damaged)
                    with mock.patch("builtins.print") as said:
                        try:
                            call()
                        except ValueError:
                            self.assertTrue(raises)
                        else:
                            self.assertFalse(raises)
                    with open(work.PATH) as f:
                        self.assertEqual(f.read(), damaged)
                    if not raises:
                        self.assertIn("state/work.json was not changed", str(said.mock_calls))
        self.assertEqual([i["status"] for i in rules.load()], ["failed", "failed"])   # the runs are closed all the same

    def test_a_review_never_opened_is_put_into_the_list_or_the_failure_is_said(self):
        item = dict(Stop.reviewer(self, "referee"), status="running", started=time.time(), no_retry=True)
        os.makedirs(server.RULE_DIR)
        out, c = os.path.join(server.RULE_DIR, "run.jsonl"), server.castlib.registry()["referee"]
        for damaged in (None, '[{"name": "Kept", "sta'):
            item["id"] = cast.new_run()
            rules.change(lambda items: items.__setitem__(slice(None), [item]))
            with self.subTest(damaged=damaged), mock.patch("builtins.print") as said:
                if damaged:
                    with open(work.PATH, "w") as f:
                        f.write(damaged)
                server.rule_close(item, c, out, False, "crashed")
                self.assertEqual(rules.load()[0]["status"], "failed")
                if damaged:
                    with open(work.PATH) as f:
                        self.assertEqual(f.read(), damaged)
                    self.assertIn("work: ", str(said.mock_calls))
                else:
                    self.assertEqual([(w["who"], w["status"], w["note"]) for w in work.load()], [("referee", "failed", "did not finish: crashed")])


class Archmage(unittest.TestCase):
    def setUp(self):
        old = open(server.ARCH_FILE, encoding="utf-8").read() if os.path.exists(server.ARCH_FILE) else None
        run = dict(server.ARCH_RUN)
        def restore():
            server.ARCH_RUN.clear(); server.ARCH_RUN.update(run)
            if old is None:
                if os.path.exists(server.ARCH_FILE):
                    os.remove(server.ARCH_FILE)
            else:
                cast.write_atomic(server.ARCH_FILE, old)
        self.addCleanup(restore)
        p = mock.patch.object(server, "arch_run", lambda *a: None)   # no real turn: it would overwrite the file
        p.start(); self.addCleanup(p.stop)

    def test_an_unreadable_chat_is_refused_and_kept(self):
        for bad in ("{broken", '{"chat": [{}]}', '{"chat": null}', '{"chat": [], "waiting": [{}]}', '{"chat": [{"role": "archmage", "text": null}]}', '{"chat": [], "waiting": null}'):   # not JSON, or not the shape of a chat
            with self.subTest(bad):
                cast.write_atomic(server.ARCH_FILE, bad)
                with self.assertRaises(ValueError):
                    server.arch_message("hi")
                self.assertIn("archmage.json", server.arch_start("hi") or "")
                server.arch_inbox()
                self.assertFalse(server.ARCH_RUN["busy"])
                self.assertTrue(server.arch_view()["chat"][-1]["error"])
                self.assertEqual(open(server.ARCH_FILE, encoding="utf-8").read(), bad)
                self.assertEqual(server.arch_refused(), 0)

    def test_the_view_of_an_unreadable_chat_says_why(self):
        cast.write_atomic(server.ARCH_FILE, "{broken")
        v = server.arch_view()
        self.assertTrue(v["chat"][-1]["error"])
        self.assertIn("archmage.json", v["chat"][-1]["text"])
        self.assertEqual((v["busy"], v["waiting"]), (False, []))

    def test_the_inbox_waits_while_the_chat_is_unreadable(self):
        cast.write_atomic(server.ARCH_FILE, "{broken")
        server.arch_inbox()
        self.assertFalse(server.ARCH_RUN["busy"])

    def test_a_saved_chat_reads_back(self):
        server.arch_save(dict(session="s", started=True, chat=[dict(role="owner", text="hi")]))
        self.assertEqual(server.arch_state()["chat"], [dict(role="owner", text="hi")])


class ChatModel(unittest.TestCase):
    """A saved answer names the model that wrote it. The real arch_run and adv_run, with the turn itself stood in for."""
    def setUp(self):
        Runs.setUp(self)
        files = (server.ARCH_FILE, work.PATH, cast.log_path("main"), server.adv_file(server.WRITER), cast.log_path(server.WRITER))
        kept, run = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in files}, dict(server.ARCH_RUN)

        def put_back():
            server.ARCH_RUN.clear(); server.ARCH_RUN.update(run)
            for p, text in kept.items():
                if text is not None:
                    cast.write_atomic(p, text)
                elif os.path.exists(p):
                    os.remove(p)
        self.addCleanup(put_back)
        got = dict(answer="hello", err=None, model="claude-fake-1", tin=None, tout=None, cost=None)
        for p in (mock.patch.object(server, "claude_follow", return_value=got), mock.patch.object(server, "arch_inbox", lambda: None)):
            p.start(); self.addCleanup(p.stop)

    def test_a_saved_answer_holds_its_model(self):
        server.ARCH_RUN.update(busy=True)
        server.arch_run("hi")
        self.assertEqual(server.arch_state()["chat"][-1].get("model"), "claude-fake-1")
        t = server.adv_new(server.WRITER, "a test")
        server.ADV_RUNS[t["id"]] = dict(busy=True, who=server.WRITER, activity="", partial="", proc=None, since=0, stopped=False, trace=[], refused=0)
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        server.adv_run(server.WRITER, t["id"], "hi", "you")
        self.assertEqual(server.adv_thread(server.adv_state(server.WRITER), t["id"])["chat"][-1].get("model"), "claude-fake-1")

    def test_a_history_names_the_model(self):
        reg = cast.registry()
        self.assertIn("claude-fake-1", server.run_html(reg["main"], dict(run="r1", name="Chat", status="done", started=time.time(), seconds=3, model="claude-fake-1")))
        self.assertIn("&lt;i&gt;", server.run_html(reg["main"], dict(run="r1", name="Chat", status="done", started=time.time(), model="<i>")))   # a name from a stream is text
        self.assertIn("claude-fake-1", server.msg_html(dict(run="r1", importance="now", t=time.time(), headline="x"), {"r1": dict(seconds=3, model="claude-fake-1")}, reg))
        self.assertIn("claude-fake-1", server.paper_msgs(dict(chat=[dict(role="advisor", text="hi", t=time.time(), model="claude-fake-1")]), False))

    def test_a_model_that_is_not_text_does_not_break_a_page(self):
        # the log is written by the agents too
        self.assertIn("12345", server.run_html(cast.registry()["main"], dict(run="bad1", who="main", name="Chat", status="done", started=time.time(), model=12345)))
        self.assertIn("12345", server.msg_html(dict(run="r1", importance="now", t=time.time(), headline="x"), {"r1": dict(model=12345)}, cast.registry()))
        self.assertIn("12345", server.paper_msgs(dict(chat=[dict(role="advisor", text="hi", t=time.time(), model=12345)]), False))


class Kept(unittest.TestCase):
    """The stream of every turn stays in state/runs/<turn>.jsonl."""
    def setUp(self):
        Runs.setUp(self)
        os.environ.update(FAKE_ARM="0", FAKE_SLEEP="0")
        shutil.rmtree(RUNS, True); self.addCleanup(shutil.rmtree, RUNS, True)

    def turn(self, turn="t1"):
        return server.claude_follow(["claude", "-p", "hi"], dict(os.environ), dict(partial=""), server.Trace(turn, time.time()), None, "UNARMED")

    def old(self, folder, n):
        os.makedirs(folder, exist_ok=True)
        for i in range(n):
            p = os.path.join(folder, f"old{i}.jsonl")
            open(p, "w").close(); os.utime(p, (1e9 + i, 1e9 + i))

    def test_failed_exit_overrides_a_successful_stream_result(self):
        os.environ["FAKE_CHAT_EXIT"] = "9"
        got = self.turn()
        self.assertEqual(got["answer"], "")
        self.assertIn("status 9", got["err"])
        self.assertEqual(got["model"], "claude-fake-1")

    def test_only_live_structured_usage_reaches_the_provider_menu(self):
        import chat_pick
        resets = int(time.time()) + 3600
        info = dict(rateLimitType="five_hour", utilization=0.25, resetsAt=resets, other="private")
        events = [info, dict(info, utilization=0.32), dict(info, rateLimitType="seven_day", utilization=1),
                  dict(info, rateLimitType=[]), dict(info, resetsAt=resets * 1000), None]
        os.environ["FAKE_LIMITS"] = "\n".join(json.dumps(dict(type="rate_limit_event", rate_limit_info=x)) for x in events)
        with mock.patch.dict(server.CLAUDE_LIMITS, clear=True), mock.patch.object(cast, "family_problem", return_value=None), \
                mock.patch.object(chat_pick, "models", return_value=[]):
            self.assertEqual(self.turn()["answer"], "done")
            rows = {f["id"]: f["limits"] for f in chat_pick.choices("main")["families"]}
            self.assertEqual(rows.pop("claude"), [dict(label="5 hours", remaining=68, resets=resets),
                                                   dict(label="Weekly", remaining=0, resets=resets)])
            self.assertFalse(any(rows.values()))
            server.claude_limit(dict(info, utilization=True))
            self.assertEqual(len(server.claude_limits()), 1)
            with mock.patch.object(time, "time", return_value=resets):
                self.assertEqual(server.claude_limits(), [])

    def test_reset_must_fit_the_reported_window(self):
        now = 1800000000
        with mock.patch.dict(server.CLAUDE_LIMITS, clear=True), mock.patch.object(time, "time", return_value=now):
            for window, hours in (("five_hour", 5), ("seven_day", 168), ("seven_day_sonnet", 168), ("seven_day_opus", 168)):
                info = dict(rateLimitType=window, utilization=0.25, resetsAt=now + hours * 3600)
                server.claude_limit(info)
                server.claude_limit(dict(info, utilization=1, resetsAt=info["resetsAt"] + 3600))
                self.assertEqual(server.CLAUDE_LIMITS[window]["remaining"], 75, window)
                server.claude_limit(dict(info, utilization=0.9999))
                self.assertGreater(server.CLAUDE_LIMITS[window]["remaining"], 0)

    def test_saved_rule_events_cannot_replace_live_chat_usage(self):
        info = dict(rateLimitType="five_hour", utilization=0.25, resetsAt=int(time.time()) + 3600)
        with mock.patch.dict(server.CLAUDE_LIMITS, clear=True), mock.patch.dict(server.JOB_LIVE, clear=True), tempfile.TemporaryDirectory(dir=project.STATE) as folder:
            server.claude_limit(info)
            stream = os.path.join(folder, "rule.jsonl")
            with open(stream, "w") as f:
                print(json.dumps(dict(type="rate_limit_event", rate_limit_info=dict(info, utilization=1))), file=f)
                print(json.dumps(dict(type="result", result="done")), file=f)
            server.job_watch("r1", stream)
            self.assertEqual(server.rule_output(stream)["answer"], "done")
            self.assertEqual(server.claude_limits()[0]["remaining"], 75)

    def test_the_stream_of_a_turn_is_kept(self):
        self.assertEqual(self.turn()["answer"], "done")
        with open(os.path.join(RUNS, "t1.jsonl"), encoding="utf-8") as f:
            events = [json.loads(ln) for ln in f]
        self.assertEqual([e["type"] for e in events], ["system", "assistant", "result"])
        self.assertIsNotNone(runview.stamp(events[1]))

    def test_events_of_another_form_cost_only_their_own_step(self):
        evs = [json.dumps(e) for e in (dict(type="assistant", timestamp=123, message="x"), dict(type="user", message=["x"]), dict(type="assistant", message=dict(content=["x", dict(type="text", text=5), dict(type="tool_use", name=7, input="x")])),
                                       dict(type="system", subtype="task_started", task_id=[]), dict(type="system", subtype="task_notification", task_id={}),
                                       dict(type="assistant", message=dict(content=[dict(type="text", text="half")])), dict(type="result", result="three pears", usage="x", total_cost_usd="x"))]
        evs.insert(0, '{"type": "assistant", "message": ' + "[" * 100000 + "]" * 100000 + "}")
        with open(os.path.join(BIN, "claude"), "w", encoding="utf-8") as f:
            f.write(f"#!{sys.executable}\nprint({chr(10).join(evs)!r})\n")
        got = self.turn()
        with open(os.path.join(RUNS, "t1.jsonl"), encoding="utf-8") as f:
            self.assertEqual(next(f).strip(), evs[0])
            self.assertEqual(json.loads(next(f))["timestamp"], 123)
            self.assertIsNotNone(runview.stamp(json.loads(next(f))))
        self.assertEqual((got["answer"], got["err"], got["tin"], got["cost"]), ("three pears", None, None, None))

    def test_the_newest_sixty_that_ended_are_kept(self):
        self.old(RUNS, 61)
        self.turn()
        self.assertEqual(set(os.listdir(RUNS)), {"t1.jsonl"} | {f"old{i}.jsonl" for i in range(1, 61)})

    def test_the_streams_of_what_still_goes_are_never_removed(self):
        self.old(RUNS, 70)
        with mock.patch.dict(server.ARCH_RUN, busy=True, log="old0"), mock.patch.dict(server.ADV_RUNS, x=dict(busy=True, log="old1"), y=dict(busy=False, log="old2")):
            self.turn()
        self.assertEqual(set(os.listdir(RUNS)), {"t1.jsonl", "old0.jsonl", "old1.jsonl"} | {f"old{i}.jsonl" for i in range(10, 70)})

    def test_what_is_no_regular_file_is_neither_counted_nor_removed(self):
        self.old(RUNS, 60)
        os.mkdir(os.path.join(RUNS, "a.jsonl")); os.utime(os.path.join(RUNS, "a.jsonl"), (1, 1))
        os.symlink("nowhere", os.path.join(RUNS, "b.jsonl"))
        self.turn()
        self.assertEqual(set(os.listdir(RUNS)), {"t1.jsonl", "a.jsonl", "b.jsonl"} | {f"old{i}.jsonl" for i in range(60)})

    def test_turns_that_start_at_once_leave_sixty_that_ended(self):
        self.old(RUNS, 90)
        logs = []
        ths = [threading.Thread(target=lambda n=n: logs.append(server.turn_log(f"t{n}"))) for n in range(8)]
        with mock.patch.dict(server.ADV_RUNS, {f"x{n}": dict(busy=True, log=f"t{n}") for n in range(8)}):
            [t.start() for t in ths]; [t.join(30) for t in ths]
        self.assertNotIn(None, logs); [f.close() for f in logs]
        self.assertEqual(set(os.listdir(RUNS)), {f"t{n}.jsonl" for n in range(8)} | {f"old{i}.jsonl" for i in range(30, 90)})

    def test_a_stream_is_for_this_account_only_and_goes_through_no_link(self):
        out = os.path.join(TMP, "their.txt")
        with open(out, "w") as f:
            f.write("theirs")
        self.addCleanup(os.remove, out)
        os.makedirs(RUNS)
        for n, link in enumerate((os.symlink, os.link)):
            p = os.path.join(RUNS, f"t{n}.jsonl")
            link(out, p)
            self.assertEqual(self.turn(f"t{n}")["answer"], "done")
            self.assertEqual((stat.S_IMODE(os.lstat(p).st_mode), os.path.islink(p)), (0o600, False))
            with open(out) as f:
                self.assertEqual(f.read(), "theirs")

    def test_a_job_that_ends_prunes_only_jobs_that_ended_and_still_wakes_the_archmage(self):
        d = server.joblib.DIR
        shutil.rmtree(d, True); self.addCleanup(shutil.rmtree, d, True)
        kept = open(rules.FILE, encoding="utf-8").read() if os.path.exists(rules.FILE) else None
        self.addCleanup(lambda: cast.write_atomic(rules.FILE, kept) if kept is not None else os.path.exists(rules.FILE) and os.remove(rules.FILE))
        self.old(d, 70)
        os.rename(os.path.join(d, "old0.jsonl"), os.path.join(d, "j0000001.jsonl"))   # goes, and has written nothing for long
        with open(os.path.join(d, "old1.jsonl.err"), "w"):
            pass
        for f in ("a.jsonl", "j0000002.jsonl.err"):
            os.mkdir(os.path.join(d, f)); os.utime(os.path.join(d, f), (1, 1))
        now = time.time()
        cast.write_atomic(rules.FILE, json.dumps([dict(id=f"j000000{n}", kind="job", who="worker", name="x", status="running", queued=now, started=now) for n in (1, 2)]))
        out = os.path.join(d, "j0000002.jsonl")
        with open(out, "w") as f:
            f.write(json.dumps(dict(type="result", result="done")) + "\n")
        with mock.patch.object(server, "arch_inbox") as woken:
            server.job_close(server.joblib.find("j0000002"), out, False, None)
        self.assertTrue(woken.called)
        self.assertEqual({f for f in os.listdir(d) if f.startswith(("old", "j0")) and "2" != f[7:8]}, {"j0000001.jsonl"} | {f"old{i}.jsonl" for i in range(11, 70)})

    def test_streams_that_other_accounts_could_read_are_closed_to_them(self):
        self.old(RUNS, 2); out = os.path.join(TMP, "theirs"); self.addCleanup(os.remove, out)
        with open(out, "w"), open(os.path.join(RUNS, "old1.jsonl.err"), "w"):
            pass
        os.symlink(out, os.path.join(RUNS, "l.jsonl")); os.symlink(out, os.path.join(RUNS, "old0.jsonl.err")); os.link(out, os.path.join(RUNS, "h.jsonl"))
        own = [os.path.join(RUNS, f) for f in ("old0.jsonl", "old1.jsonl", "old1.jsonl.err")]
        for f in (out, *own):
            os.chmod(f, 0o644)
        server.prune_streams(RUNS, 60)
        self.assertEqual([stat.S_IMODE(os.stat(f).st_mode) for f in (out, *own)], [0o644, 0o600, 0o600, 0o600])   # what a link or a second name leads to stays

    def test_the_streams_of_a_rule_run_are_for_this_account_only(self):
        os.environ.update(FAKE_ARM="1")
        seen, wait = [], server.job_watch
        def watch(rid, out):
            seen.append([stat.S_IMODE(os.stat(f).st_mode) for f in (out, out + ".err")]); wait(rid, out)
        with mock.patch.object(server, "job_watch", watch):
            Runs.rule(self, "1", "1")
        self.assertEqual(seen[0], [0o600, 0o600])

    def test_the_oldest_failed_rule_runs_go_past_a_folder_of_that_name(self):
        shutil.rmtree(server.RULE_DIR, True); self.old(server.RULE_DIR, 0)
        self.addCleanup(lambda: [shutil.rmtree(p) if os.path.isdir(p) else os.remove(p) for f in os.listdir(server.RULE_DIR) for p in [os.path.join(server.RULE_DIR, f)] if f.startswith(("a.", "old"))])
        for i in range(30):
            for s in ("", ".err"):
                p = os.path.join(server.RULE_DIR, f"old{i:02}.failed.jsonl{s}")
                open(p, "w").close(); os.utime(p, (1e9 + i, 1e9 + i))
        os.mkdir(os.path.join(server.RULE_DIR, "a.failed.jsonl")); os.utime(os.path.join(server.RULE_DIR, "a.failed.jsonl"), (1, 1))
        Runs.rule(self, "0")
        self.assertEqual({f for f in os.listdir(server.RULE_DIR) if f.startswith("old")}, {f"old{i:02}.failed.jsonl{s}" for i in range(11, 30) for s in ("", ".err")})

    def test_a_link_in_place_of_the_folder_is_not_followed(self):
        out = os.path.join(TMP, "elsewhere"); self.old(out, 61)
        os.symlink(out, RUNS); self.addCleanup(os.remove, RUNS)
        self.assertEqual(self.turn()["answer"], "done")
        self.assertEqual(len(os.listdir(out)), 61)

    def test_a_turn_goes_on_when_its_stream_cannot_be_written(self):
        class Full:
            def write(self, b):
                raise OSError("no space left")
            def close(self):
                pass
        with mock.patch.object(server, "turn_log", return_value=Full()):
            self.assertEqual((self.turn()["answer"], self.turn()["err"]), ("done", None))
        open(RUNS, "w").close(); self.addCleanup(os.remove, RUNS)   # a file where the folder should be
        self.assertEqual(self.turn()["answer"], "done")


class TurnPage(unittest.TestCase):
    """The page /run/<turn> of a turn of the Archmage or of an advisor, while it goes and afterwards."""
    def setUp(self):
        ChatModel.setUp(self)
        p = mock.patch.object(server, "claude_follow", FOLLOW); p.start(); self.addCleanup(p.stop)
        shutil.rmtree(RUNS, True); self.addCleanup(shutil.rmtree, RUNS, True)
        os.environ.update(FAKE_ARM="1", FAKE_SLEEP="2")

    def follow(self, run, target, *args):
        """(turn, what its page shows while the turn goes)"""
        th = threading.Thread(target=target, args=args, daemon=True); th.start(); self.addCleanup(th.join, 30)
        turn = live = None
        for _ in range(300):
            turn = turn or run.get("turn")
            live = turn and runview.parts(turn)
            if live and live["at"] != "0":
                break
            time.sleep(0.05)
        th.join(30)
        return turn, live

    def check(self, turn, live, request):
        self.assertEqual((live["live"], live["state"], live["request"]), (True, "running", request))
        d = runview.parts(turn)
        self.assertEqual((d["live"], d["state"], d["request"]), (False, "done", request))
        self.assertIn("claude-fake-1", d["head"]); self.assertIn("answered", d["log"])
        os.remove(os.path.join(RUNS, turn + ".jsonl"))
        self.assertIn("No events are kept", runview.parts(turn)["log"])

    def test_a_turn_of_the_archmage(self):
        server.arch_save(dict(session=None, started=False, chat=[]))
        server.ARCH_RUN.update(busy=True, since=time.time())
        self.check(*self.follow(server.ARCH_RUN, server.arch_run, "do <b>x"), "do <b>x")

    def test_a_turn_of_an_advisor(self):
        t = server.adv_new(server.WRITER, "a <b>x test")
        run = server.ADV_RUNS[t["id"]] = dict(busy=True, who=server.WRITER, activity="", partial="", proc=None, since=time.time(), stopped=False, trace=[], refused=0)
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        self.check(*self.follow(run, server.adv_run, server.WRITER, t["id"], "do <b>x", "you"), "do <b>x")

    def test_a_turn_is_live_until_its_reply_is_saved(self):   # its process has ended: the open page must go on asking
        server.arch_save(dict(session="s", started=True, chat=[dict(role="you", text="one"), dict(role="you", text="two")]))
        server.ARCH_RUN.update(busy=True, since=time.time(), turn=None, log="aa11")
        d = runview.parts("aa11")
        self.assertEqual((d["live"], d["request"]), (True, "one\n\ntwo"))   # waiting messages are delivered together

    def test_how_a_turn_ended(self):
        server.arch_save(dict(session="s", started=True, chat=[dict(role="you", text="a"), dict(role="archmage", text="I could not finish: <i>no", error=True, turn="bb11", t="x"),
                                                               dict(role="you", text="b"), dict(role="archmage", text="Stopped.", stopped=True, turn="bb12", t=time.time())]))
        server.ARCH_RUN.update(busy=False)
        self.assertEqual([(d["state"], d["request"]) for d in map(runview.parts, ("bb11", "bb12"))], [("failed", "a"), ("stopped", "b")])
        self.assertIn("&lt;i&gt;no", runview.parts("bb11")["head"])
        self.assertIsNone(runview.parts("bb13"))

    def test_a_reply_saved_while_the_page_asks_is_not_missed(self):   # the open page would stop asking
        old = dict(session="s", started=True, chat=[dict(role="you", text="a")])
        server.arch_save(old); server.ARCH_RUN.update(busy=True, since=time.time(), turn=None, log="ee11")

        def read():   # the chat as it was a moment before the reply was saved
            server.arch_save(dict(old, chat=old["chat"] + [dict(role="archmage", text="b", turn="ee11", t=time.time())])); server.ARCH_RUN.update(busy=False)
            return old
        with mock.patch.object(server, "arch_state", read):
            self.assertTrue(runview.parts("ee11")["live"])
        self.assertEqual(runview.parts("ee11")["state"], "done")
        t = server.adv_new(server.WRITER, "a test")
        server.ADV_RUNS[t["id"]] = dict(busy=True, who=server.WRITER, since=time.time(), log="ee12"); self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        state = server.adv_state

        def read_adv(cid):
            d = state(cid)
            server.ADV_RUNS[t["id"]]["busy"] = False
            return d
        with mock.patch.object(server, "adv_state", read_adv):
            self.assertTrue(runview.parts("ee12")["live"])

    def test_a_turn_no_chat_holds_is_not_shown(self):   # after New conversation
        server.arch_save(dict(session=None, started=False, chat=[])); server.ARCH_RUN.update(busy=False)
        os.makedirs(RUNS)
        with open(os.path.join(RUNS, "cc11.jsonl"), "w") as f:
            f.write(json.dumps(dict(type="assistant", message=dict(content=[dict(type="text", text="kept <b>words")]))) + "\n")
        self.assertIsNone(runview.parts("cc11"))
        os.symlink("cc11.jsonl", os.path.join(RUNS, "cc12.jsonl"))
        self.assertIsNone(runview.parts("cc12"))

    def test_no_model_is_named_before_the_events_name_one(self):
        server.arch_save(dict(session="s", started=True, chat=[dict(role="you", text="a")]))
        server.ARCH_RUN.update(busy=True, since=time.time(), model=None, log="dd11")
        with mock.patch.object(server, "agent_model", return_value="inherit"):
            self.assertNotIn("inherit", runview.parts("dd11")["head"])


if __name__ == "__main__":
    unittest.main()
