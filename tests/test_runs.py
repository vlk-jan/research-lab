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
if os.environ.get("FAKE_CHILD") == "1":   # a step that started a program of its own: it holds the pipe too
    open(os.environ["FAKE_CHILD_PID"], "w").write(str(subprocess.Popen(["sleep", "60"]).pid))
    print(json.dumps(dict(type="system", subtype="init")), flush=True)
    time.sleep(60)
print(json.dumps(dict(type="assistant", message=dict(content=[]))), flush=True)
time.sleep(float(os.environ.get("FAKE_SLEEP", "30")))
print(json.dumps(dict(type="result", is_error=False, result="done")), flush=True)
"""
UNARMED = "could not be switched on"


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
        self.assertEqual(server.adv_post("writer", "stop", dict(thread=t["id"])), dict(ok=True))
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


if __name__ == "__main__":
    unittest.main()
