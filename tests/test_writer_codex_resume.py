"""Offline tests for PV-5: Writer Codex session persistence, resume, isolation, and fallback; and for LT-10: an edited
instruction reaches the Claude conversation of the Writer or an advisor.

    PYTHONPATH=tests python3 -W ignore::ResourceWarning -m unittest tests/test_writer_codex_resume.py

Uses fake `codex` and `claude` executables on PATH; never calls a real model or binds a socket.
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
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))

TMP = tempfile.mkdtemp(prefix="lab-test-codex-resume-")
atexit.register(shutil.rmtree, TMP, True)
if "project" not in sys.modules:
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"],
                   check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import cast  # noqa: E402
import chat_pick  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")

BIN = os.path.join(TMP, "bin")
CALLS = os.path.join(TMP, "calls.jsonl")
CTRL = os.path.join(TMP, "ctrl.json")
NO_TOOLS = "/usr/bin" + os.pathsep + "/bin"

CODEX_STUB = f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
if args[:2] == ["login", "status"]:
    sys.exit(0)
prompt = sys.stdin.read()
ctrl = json.load(open({CTRL!r}, encoding="utf-8")) if os.path.exists({CTRL!r}) else {{}}
is_resume = "resume" in args
resume_id = args[args.index("-o") + 2] if is_resume and "-o" in args and args.index("-o") + 2 < len(args) else None
with open({CALLS!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(dict(
        name="codex",
        args=args,
        prompt=prompt,
        is_resume=is_resume,
        resume_id=resume_id,
        meta_key=os.environ.get("METACENTRUM_API_KEY"),
    )) + "\\n")
if ctrl.get("hang"):
    import time
    print(json.dumps(dict(type="turn.started")), flush=True)
    time.sleep(60)
if is_resume and ctrl.get("flip_private_on_resume"):
    p = {project.CONFIG!r}
    d = dict(json.load(open(p, encoding="utf-8")), private=True)
    open(p, "w", encoding="utf-8").write(json.dumps(d))
if is_resume and ctrl.get("fail_resume"):
    print(json.dumps(dict(type="error", message=ctrl.get("resume_error", "session expired"))))
    sys.exit(1)
if not is_resume and ctrl.get("fail_fresh"):
    print(json.dumps(dict(type="turn.failed", error=dict(message=ctrl.get("fresh_error", "backend down")))))
    sys.exit(1)
out_path = args[args.index("-o") + 1]
with open(out_path, "w", encoding="utf-8") as f:
    f.write(ctrl.get("codex_answer", "Codex answer."))
sid = ctrl.get("session_id")
if sid is not None and not is_resume:
    event_key = ctrl.get("session_key", "thread_id")
    if event_key == "thread_id":
        print(json.dumps(dict(type="thread.started", thread_id=sid)))
    else:
        print(json.dumps(dict(type="session.started", session_id=sid)))
elif is_resume and ctrl.get("emit_resume_id", True) and resume_id:
    print(json.dumps(dict(type="thread.started", thread_id=resume_id)))
print(json.dumps(dict(type="turn.completed", usage=dict(input_tokens=200, output_tokens=40))))
"""

CLAUDE_STUB = f"""#!{sys.executable}
import json, os, subprocess, sys
args = sys.argv[1:]
if "--settings" in args:
    cfg = json.load(open(args[args.index("--settings") + 1], encoding="utf-8"))
    for hook in cfg.get("hooks", {{}}).get("SessionStart", []):
        for h in hook.get("hooks", []):
            subprocess.run(h["command"], shell=True, input='{{"hook_event_name": "SessionStart"}}', text=True)
ctrl = json.load(open({CTRL!r}, encoding="utf-8")) if os.path.exists({CTRL!r}) else {{}}
prompt = args[args.index("-p") + 1] if "-p" in args else ""
with open({CALLS!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(dict(name="claude", args=args, prompt=prompt)) + "\\n")
answer = ctrl.get("claude_answer", "Claude answer.")
if ctrl.get("claude_silent"):
    sys.exit(1)
print(json.dumps(dict(type="system", subtype="init", model="claude-test")))
print(json.dumps(dict(type="result", is_error=bool(ctrl.get("claude_fails")), result=answer, total_cost_usd=ctrl.get("cost"), modelUsage={{"claude-test": dict(inputTokens=100, outputTokens=20)}})))
"""


def calls():
    return [json.loads(ln) for ln in open(CALLS, encoding="utf-8")] if os.path.exists(CALLS) else []


class CodexSessionIdTests(unittest.TestCase):
    def test_codex_session_id_parser(self):
        self.assertEqual(
            cast.codex_session_id(
                'not json\n{"type":"thread.started","thread_id":"0194abcd-1234-5678-9abc-def012345678"}\n{"type":"turn.completed"}\n'
            ),
            "0194abcd-1234-5678-9abc-def012345678",
        )
        self.assertEqual(
            cast.codex_session_id('{"type":"session.started","session_id":"sess_42"}\n'),
            "sess_42",
        )
        # Dash-prefixed or whitespace-containing ids are rejected so they can never be parsed as CLI flags.
        self.assertIsNone(cast.codex_session_id('{"type":"thread.started","thread_id":"--dangerously-bypass"}\n'))
        self.assertIsNone(cast.codex_session_id('{"type":"thread.started","thread_id":"bad id"}\n'))
        self.assertIsNone(cast.codex_session_id('{"type":"turn.completed"}\n'))


class WriterCodexResumeTests(unittest.TestCase):
    def setUp(self):
        self._kept = {
            p: open(p, encoding="utf-8").read() if os.path.exists(p) else None
            for p in (server.adv_file("writer"), cast.log_path("writer"), cast.REGISTRY, project.CONFIG, chat_pick.path())
        }
        self.addCleanup(self._restore)
        shutil.rmtree(BIN, ignore_errors=True)
        os.makedirs(BIN, exist_ok=True)
        for name, body in (("codex", CODEX_STUB), ("claude", CLAUDE_STUB)):
            p = os.path.join(BIN, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write(body)
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        for p in (CALLS, CTRL, server.adv_file("writer"), cast.log_path("writer"), chat_pick.path()):
            if os.path.exists(p):
                os.remove(p)

        os.makedirs(os.path.join(TMP, "home"), exist_ok=True)
        env_patch = mock.patch.dict(os.environ, {
            "PATH": BIN + os.pathsep + NO_TOOLS,
            "LAB_DIR": project.LAB,
            "HOME": os.path.join(TMP, "home"),
            "METACENTRUM_API_KEY": "meta-secret-key",
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

        cast._CODEX.update(t=0, problem=None)
        self.addCleanup(cast._CODEX.update, t=0, problem=None)

        models_patch = mock.patch.object(server, "codex_models", return_value=["gpt-x", "gpt-y"])
        models_patch.start()
        self.addCleanup(models_patch.stop)

        self._set_writer("claude", model="claude-own", effort="low")
        self._set_private(False)
        self.tid = server.adv_new("writer", "About: a page", quote="MARKED PASSAGE")["id"]
        self.addCleanup(server.ADV_RUNS.pop, self.tid, None)

    def _restore(self):
        for p, text in self._kept.items():
            if text is not None:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text)
            elif os.path.exists(p):
                os.remove(p)
        project._CACHE["mtime"] = None

    def _set_writer(self, family, **settings):
        data = json.load(open(cast.REGISTRY, encoding="utf-8"))
        w = next(c for c in data["cast"] if c["id"] == "writer")
        w["family"] = family
        w["settings"] = settings
        cast.write_atomic(cast.REGISTRY, json.dumps(data))

    def _set_private(self, flag):
        cfg = json.load(open(project.CONFIG, encoding="utf-8"))
        cfg["private"] = flag
        cast.write_atomic(project.CONFIG, json.dumps(cfg))
        project._CACHE["mtime"] = None

    def _ctrl(self, **kw):
        with open(CTRL, "w", encoding="utf-8") as f:
            json.dump(kw, f)

    def _pick(self, family, **more):
        pick = None if family is None else dict(family=family, **more)
        res = server.adv_post("writer", "pick", dict(thread=self.tid, pick=pick), session=True)
        self.assertTrue(res.get("ok"), res)

    def _thread(self):
        return server.adv_thread(server.adv_state("writer"), self.tid)

    def _stored(self):
        return chat_pick.mine("writer/" + self.tid)

    def _send(self, text, **ctrl):
        if ctrl:
            self._ctrl(**ctrl)
        n = len(calls())
        v = server.adv_thread_view("writer", self.tid)
        res = server.adv_post("writer", "send", dict(thread=self.tid, text=text, pick=v["pick"], family=v["model"]["family"]), session=True)
        self.assertTrue(res.get("ok"), res)
        deadline = time.time() + 30
        while server.adv_busy(self.tid):
            self.assertLess(time.time(), deadline, "Writer turn timed out")
            time.sleep(0.02)
        return self._thread()["chat"][-1], calls()[n:]

    def test_first_codex_turn_captures_thread_id_and_records_codex_seen(self):
        self._pick("chatgpt", model="gpt-x", effort="high")
        m1, c1 = self._send("First question?", codex_answer="First answer.", session_id="codex-gpt-1")
        self.assertEqual(len(c1), 1)
        self.assertFalse(c1[0]["is_resume"])
        self.assertNotIn("--ephemeral", c1[0]["args"])
        for flag in ("-s", "read-only", "mcp_servers={}", "project_doc_max_bytes=0", "-m", "gpt-x", 'model_reasoning_effort="high"'):
            self.assertIn(flag, c1[0]["args"])
        self.assertEqual((m1["text"], m1["family"], m1["model"]), ("First answer.", "chatgpt", "gpt-x"))
        self.assertNotIn("handoff", m1)

        # Persisted on both the thread record and chat_pick's private store.
        self.assertEqual(self._thread().get("codex_sessions"), {"chatgpt": "codex-gpt-1"})
        self.assertEqual(self._thread().get("codex_seen"), {"chatgpt": 2})
        self.assertEqual(self._stored().get("codex_sessions"), {"chatgpt": "codex-gpt-1"})
        self.assertEqual(self._stored().get("codex_seen"), {"chatgpt": 2})

        # Consecutive Codex turn resumes the same session with only the new user message.
        m2, c2 = self._send("Second question?", codex_answer="Second answer.")
        self.assertEqual(len(c2), 1)
        self.assertTrue(c2[0]["is_resume"])
        self.assertEqual(c2[0]["resume_id"], "codex-gpt-1")
        for flag in ("-s", "read-only", "resume", "mcp_servers={}", "project_doc_max_bytes=0", "-m", "gpt-x", 'model_reasoning_effort="high"'):
            self.assertIn(flag, c2[0]["args"])
        self.assertEqual(c2[0]["prompt"], "Second question?")
        self.assertNotIn("First question?", c2[0]["prompt"])
        self.assertNotIn("First answer.", c2[0]["prompt"])
        self.assertNotIn("handoff", m2)
        self.assertEqual(self._thread().get("codex_seen"), {"chatgpt": 4})

    def test_changed_lessons_refresh_the_writer_before_resuming_again(self):
        self._pick("chatgpt")
        self._send("Earlier question", codex_answer="Earlier answer", session_id="before")
        lessons = os.path.join(project.ROOT, cast.registry()["writer"]["lessons"])
        self._kept[lessons] = None
        if os.path.exists(lessons):
            with open(lessons, encoding="utf-8") as f:
                self._kept[lessons] = f.read()
        cast.write_atomic(lessons, "- Use the marker KOLIBRI.\n")
        _, fresh = self._send("What changed?", codex_answer="Fresh answer", session_id="after")
        self.assertFalse(fresh[0]["is_resume"])
        self.assertIn("Earlier answer", fresh[0]["prompt"])
        self.assertEqual(fresh[0]["prompt"].count("Use the marker KOLIBRI."), 1)
        _, resumed = self._send("One more", codex_answer="OK")
        self.assertEqual(resumed[0]["resume_id"], "after")
        self.assertEqual(resumed[0]["prompt"], "One more")
        cast.write_atomic(lessons, "")
        _, cleared = self._send("Last question", codex_answer="Done", session_id="cleared")
        self.assertFalse(cleared[0]["is_resume"])
        self.assertNotIn("Use the marker KOLIBRI.", cleared[0]["prompt"])

    def _edit(self, rel, text):
        """The owner edits a file of the Lab; it is put back after the test."""
        path = os.path.join(project.ROOT, rel)
        if path not in self._kept:
            self._kept[path] = open(path, encoding="utf-8").read() if os.path.exists(path) else None
        cast.write_atomic(path, text)

    @staticmethod
    def _flag(call, name):
        return call["args"][call["args"].index(name) + 1]

    def test_changed_lessons_begin_a_new_claude_session_of_the_writer(self):
        _, (first,) = self._send("Earlier question", claude_answer="Earlier answer", cost=1.0)
        _, (same,) = self._send("Second question", claude_answer="Second answer", cost=1.5)
        self.assertEqual(self._flag(same, "--resume"), self._flag(first, "--session-id"))
        for rel, text in ((cast.registry()["writer"]["lessons"], "- Use the marker KOLIBRI.\n"), (os.path.join(project.LABREL, "pages", "guide", "writing.md"), "Write the marker KOLIBRI.\n")):
            with self.subTest(rel=rel):
                before = self._thread()["session"]
                self._edit(rel, text)
                m, (fresh,) = self._send("What changed?", claude_answer="Fresh answer", cost=0.5)
                self.assertNotIn("--resume", fresh["args"])
                self.assertEqual(self._flag(fresh, "--session-id"), self._thread()["session"])
                self.assertNotEqual(before, self._thread()["session"])
                self.assertIn("marker KOLIBRI", self._flag(fresh, "--append-system-prompt"))
                for w in ("The whole conversation", "Earlier question", "Earlier answer", "Second answer", "What changed?"):
                    self.assertIn(w, fresh["prompt"])
                self.assertEqual(fresh["prompt"].count("MARKED PASSAGE"), 1)
                self.assertRegex(m["handoff"], r"given (\d+) of \1 earlier messages as text")
                self.assertEqual(cast.log_read("writer")[-1]["cost_usd"], 0.5, "the new session counts from nothing")
                _, (resumed,) = self._send("One more", claude_answer="OK", cost=0.7)
                self.assertEqual((self._flag(resumed, "--resume"), resumed["prompt"]), (self._flag(fresh, "--session-id"), "One more"))

    def test_an_edit_made_while_the_writer_was_on_chatgpt_reaches_claude(self):
        self._send("Q1 on Claude", claude_answer="A1 from Claude")
        self._edit(cast.registry()["writer"]["lessons"], "- Use the marker KOLIBRI.\n")
        self._pick("chatgpt")
        self._send("Q2 on ChatGPT", codex_answer="A2 from ChatGPT", session_id="one")
        self._pick("claude")
        _, (back,) = self._send("Q3 on Claude", claude_answer="A3")
        self.assertIn("--session-id", back["args"])
        for w in ("A1 from Claude", "A2 from ChatGPT"):
            self.assertIn(w, back["prompt"])

    def test_a_new_claude_session_that_did_not_answer_is_not_resumed(self):
        _, (first,) = self._send("Earlier question", claude_answer="Earlier answer")
        self._edit(cast.registry()["writer"]["lessons"], "- Use the marker KOLIBRI.\n")
        for how in (dict(claude_fails=True, claude_answer="overloaded"), dict(claude_silent=True)):
            m, (failed,) = self._send("Try", **how)
            self.assertTrue(m.get("error"))
            self.assertEqual(self._thread()["session"], self._flag(first, "--session-id"))
        _, (again,) = self._send("Once more", claude_answer="Done")
        self.assertIn("Earlier answer", again["prompt"])
        self.assertEqual(len({self._flag(c, "--session-id") for c in (first, failed, again)}), 3)
        self.assertEqual(self._thread()["session"], self._flag(again, "--session-id"))

    def test_changed_lessons_begin_a_new_claude_session_of_an_advisor(self):
        for p in (server.adv_file("proof"), cast.log_path("proof")):
            self._kept[p] = open(p, encoding="utf-8").read() if os.path.exists(p) else None
        tid = server.adv_new("proof", "A thread", page="index.md", quote="MARKED PASSAGE")["id"]
        self.addCleanup(server.ADV_RUNS.pop, tid, None)

        def send(text):
            n = len(calls())
            self._ctrl(claude_answer="Answer to " + text)
            self.assertTrue(server.adv_post("proof", "send", dict(thread=tid, text=text), session=True).get("ok"))
            deadline = time.time() + 30
            while server.adv_busy(tid):
                self.assertLess(time.time(), deadline, "the turn timed out")
                time.sleep(0.02)
            call, = calls()[n:]
            return call
        first, second = send("one"), send("two")
        self.assertEqual((self._flag(second, "--resume"), second["prompt"]), (self._flag(first, "--session-id"), "two"))
        self._edit(cast.registry()["proof"]["lessons"], "- Use the marker KOLIBRI.\n")
        fresh = send("three")
        self.assertNotIn("--resume", fresh["args"])
        self.assertIn("marker KOLIBRI", self._flag(fresh, "--append-system-prompt"))
        for w in ("The owner of the project writes to you", "Answer to one", "Answer to two", "three"):
            self.assertIn(w, fresh["prompt"])
        self.assertEqual(fresh["prompt"].count("MARKED PASSAGE"), 1)
        last = send("four")
        self.assertEqual((self._flag(last, "--resume"), last["prompt"]), (self._flag(fresh, "--session-id"), "four"))
        # a thread of before the fingerprint was kept goes on as it is
        chat_pick.put("proof/" + tid, claude_brief=None)
        self._edit(cast.registry()["proof"]["lessons"], "")
        self.assertIn("--resume", send("five")["args"])

    def test_switch_to_claude_and_back_to_codex_resumes_with_only_unseen_turns(self):
        self._pick("chatgpt", model="gpt-x")
        self._send("Q1 on ChatGPT", codex_answer="A1 from ChatGPT", session_id="codex-gpt-1")

        self._pick("claude")
        m2, c2 = self._send("Q2 on Claude", claude_answer="A2 from Claude")
        self.assertEqual((len(c2), c2[0]["name"], m2["family"]), (1, "claude", "claude"))
        self.assertIn("Q1 on ChatGPT", c2[0]["prompt"])
        self.assertIn("A1 from ChatGPT", c2[0]["prompt"])

        self._pick("chatgpt", model="gpt-x")
        m3, c3 = self._send("Q3 back on ChatGPT", codex_answer="A3 from ChatGPT")
        self.assertEqual(len(c3), 1)
        self.assertTrue(c3[0]["is_resume"])
        self.assertEqual(c3[0]["resume_id"], "codex-gpt-1")
        self.assertIn("since your last answer", c3[0]["prompt"])
        self.assertIn("Q2 on Claude", c3[0]["prompt"])
        self.assertIn("A2 from Claude", c3[0]["prompt"])
        self.assertIn("Q3 back on ChatGPT", c3[0]["prompt"])
        self.assertNotIn("Q1 on ChatGPT", c3[0]["prompt"])
        self.assertNotIn("A1 from ChatGPT", c3[0]["prompt"])
        self.assertEqual(m3.get("handoff"), "caught up on 2 messages")
        self.assertEqual(self._thread().get("codex_sessions"), {"chatgpt": "codex-gpt-1"})
        self.assertEqual(self._thread().get("codex_seen"), {"chatgpt": 6})

        # Returning to Claude again only sends the ChatGPT turn it missed.
        self._pick("claude")
        m4, c4 = self._send("Q4 back on Claude", claude_answer="A4 from Claude")
        self.assertIn("Q3 back on ChatGPT", c4[0]["prompt"])
        self.assertIn("A3 from ChatGPT", c4[0]["prompt"])
        self.assertNotIn("Q1 on ChatGPT", c4[0]["prompt"])
        self.assertNotIn("Q2 on Claude", c4[0]["prompt"])
        self.assertEqual(m4.get("handoff"), "caught up on 2 messages")

    def test_chatgpt_and_metacentrum_sessions_do_not_cross_contaminate(self):
        self._pick("chatgpt", model="gpt-x")
        _, c1 = self._send("Q1 chatgpt", codex_answer="A1 chatgpt", session_id="sess-chatgpt-1")
        self.assertFalse(c1[0]["is_resume"])
        self.assertIsNone(c1[0]["meta_key"])

        self._pick("metacentrum")
        m2, c2 = self._send("Q2 meta", codex_answer="A2 meta", session_id="sess-meta-1", session_key="session_id")
        self.assertEqual(len(c2), 1)
        self.assertFalse(c2[0]["is_resume"])
        self.assertNotIn("sess-chatgpt-1", c2[0]["args"])
        self.assertIn('model_provider="metacentrum"', c2[0]["args"])
        self.assertEqual(c2[0]["meta_key"], "meta-secret-key")
        self.assertIn("Q1 chatgpt", c2[0]["prompt"])
        self.assertIn("A1 chatgpt", c2[0]["prompt"])
        self.assertEqual(m2.get("handoff"), "given 2 of 2 earlier messages as text")
        self.assertEqual(self._thread().get("codex_sessions"), {"chatgpt": "sess-chatgpt-1", "metacentrum": "sess-meta-1"})
        self.assertEqual(self._thread().get("codex_seen"), {"chatgpt": 2, "metacentrum": 4})

        # Back to ChatGPT: resumes sess-chatgpt-1 (never sess-meta-1), catches up only on MetaCentrum turn.
        self._pick("chatgpt", model="gpt-x")
        m3, c3 = self._send("Q3 chatgpt", codex_answer="A3 chatgpt")
        self.assertTrue(c3[0]["is_resume"])
        self.assertEqual(c3[0]["resume_id"], "sess-chatgpt-1")
        self.assertNotIn('model_provider="metacentrum"', c3[0]["args"])
        self.assertIsNone(c3[0]["meta_key"])
        self.assertIn("Q2 meta", c3[0]["prompt"])
        self.assertIn("A2 meta", c3[0]["prompt"])
        self.assertNotIn("Q1 chatgpt", c3[0]["prompt"])
        self.assertEqual(m3.get("handoff"), "caught up on 2 messages")

        # Back to MetaCentrum: resumes sess-meta-1 (never sess-chatgpt-1), catches up only on ChatGPT turn 3.
        self._pick("metacentrum")
        m4, c4 = self._send("Q4 meta", codex_answer="A4 meta")
        self.assertTrue(c4[0]["is_resume"])
        self.assertEqual(c4[0]["resume_id"], "sess-meta-1")
        self.assertIn('model_provider="metacentrum"', c4[0]["args"])
        self.assertIn("Q3 chatgpt", c4[0]["prompt"])
        self.assertIn("A3 chatgpt", c4[0]["prompt"])
        self.assertNotIn("Q1 chatgpt", c4[0]["prompt"])
        self.assertNotIn("Q2 meta", c4[0]["prompt"])
        self.assertEqual(m4.get("handoff"), "caught up on 2 messages")
        self.assertEqual(self._thread().get("codex_seen"), {"chatgpt": 6, "metacentrum": 8})

    def test_failed_codex_resume_falls_back_once_to_fresh_exec_with_full_handoff(self):
        self._pick("chatgpt", model="gpt-x", effort="medium")
        self._send("Q1 initial", codex_answer="A1 initial", session_id="codex-old-1")
        self._pick("claude")
        self._send("Q2 claude", claude_answer="A2 claude")

        self._pick("chatgpt", model="gpt-x", effort="medium")
        m3, c3 = self._send("Q3 after expiry", fail_resume=True, resume_error="session not found",
                            codex_answer="A3 recovered", session_id="codex-new-2")
        self.assertEqual(len(c3), 2)
        # First attempt: resume old session with only unseen turns.
        self.assertTrue(c3[0]["is_resume"])
        self.assertEqual(c3[0]["resume_id"], "codex-old-1")
        self.assertIn("Q2 claude", c3[0]["prompt"])
        self.assertNotIn("Q1 initial", c3[0]["prompt"])
        # Second attempt (single fallback): fresh codex exec with full conversation handoff.
        self.assertFalse(c3[1]["is_resume"])
        for w in ("The whole conversation", "MARKED PASSAGE", "Q1 initial", "A1 initial", "Q2 claude", "A2 claude", "Q3 after expiry"):
            self.assertIn(w, c3[1]["prompt"])
        self.assertEqual(m3["text"], "A3 recovered")
        self.assertNotIn("error", m3)
        self.assertEqual(m3.get("handoff"), "given 4 of 4 earlier messages as text")
        # User message was not duplicated; stored session updated to codex-new-2.
        user_msgs = [m["text"] for m in self._thread()["chat"] if m["role"] == "you"]
        self.assertEqual(user_msgs, ["Q1 initial", "Q2 claude", "Q3 after expiry"])
        self.assertEqual(self._thread().get("codex_sessions"), {"chatgpt": "codex-new-2"})
        self.assertEqual(self._thread().get("codex_seen"), {"chatgpt": 6})
        self.assertEqual(self._stored().get("codex_sessions"), {"chatgpt": "codex-new-2"})

        # Subsequent turn resumes the new session cleanly in a single call.
        m4, c4 = self._send("Q4 on new session", codex_answer="A4 on new")
        self.assertEqual(len(c4), 1)
        self.assertTrue(c4[0]["is_resume"])
        self.assertEqual(c4[0]["resume_id"], "codex-new-2")
        self.assertEqual(m4["text"], "A4 on new")

    def test_failed_resume_and_failed_fallback_clears_dead_session(self):
        self._pick("chatgpt", model="gpt-x")
        self._send("Q1", codex_answer="A1", session_id="codex-dead-1")

        m2, c2 = self._send("Q2", fail_resume=True, fail_fresh=True, fresh_error="service down")
        self.assertEqual(len(c2), 2)
        self.assertTrue(c2[0]["is_resume"])
        self.assertFalse(c2[1]["is_resume"])
        self.assertTrue(m2.get("error"))
        self.assertIn("service down", m2["text"])
        self.assertIsNone(self._thread().get("codex_sessions"))
        self.assertIsNone(self._stored().get("codex_sessions"))

        # Next turn does not retry the dead session.
        m3, c3 = self._send("Q3", codex_answer="A3", session_id="codex-fresh-3")
        self.assertEqual(len(c3), 1)
        self.assertFalse(c3[0]["is_resume"])
        self.assertEqual(m3["text"], "A3")
        self.assertEqual(self._thread().get("codex_sessions"), {"chatgpt": "codex-fresh-3"})

    def test_a_turn_ended_by_a_limit_of_the_lab_is_not_sent_again(self):
        self._pick("chatgpt", model="gpt-x")
        self._send("Q1", codex_answer="A1", session_id="codex-1")
        for key in ("turn_stall_minutes", "turn_limit_minutes"):
            with self.subTest(key=key), mock.patch.object(project, "config", return_value=dict(project.config(), **{key: 0.05})), mock.patch.object(server, "news_add"):
                m, c = self._send("Q2", hang=True)
            self.assertEqual(len(c), 1)   # no second call with the whole conversation
            self.assertTrue(m["error"])
            self.assertIn(key, m["text"])
            self.assertFalse(server.adv_busy(self.tid))
        m, c = self._send("Q3", codex_answer="A3")   # the session stays, as after a Stop
        self.assertEqual((m["text"], len(c), c[0]["resume_id"]), ("A3", 1, "codex-1"))

    def test_private_project_switch_never_resumes_prior_codex_session(self):
        self._pick("chatgpt", model="gpt-x")
        self._send("Q1 public", codex_answer="A1 public", session_id="codex-pub-1")
        self.assertEqual(self._stored().get("codex_sessions"), {"chatgpt": "codex-pub-1"})

        # Flip to private: chatgpt is refused, and Claude clears stored Codex sessions.
        self._set_private(True)
        m2, c2 = self._send("Q2 private refused", codex_answer="never")
        self.assertTrue(m2.get("error"))
        self.assertIn("This project is private", m2["text"])
        self.assertEqual(c2, [])
        self.assertIsNone(self._stored().get("codex_sessions"))

        self._pick("claude")
        m3, c3 = self._send("Q3 private claude", claude_answer="A3 private")
        self.assertEqual((len(c3), c3[0]["name"], m3["text"]), (1, "claude", "A3 private"))

        # Switching back to public must start a fresh Codex session, never resuming codex-pub-1.
        self._set_private(False)
        self._pick("chatgpt", model="gpt-x")
        m4, c4 = self._send("Q4 public again", codex_answer="A4 public again", session_id="codex-pub-2")
        self.assertEqual(len(c4), 1)
        self.assertFalse(c4[0]["is_resume"])
        self.assertNotIn("codex-pub-1", c4[0]["args"])
        self.assertEqual(m4["text"], "A4 public again")
        self.assertEqual(self._thread().get("codex_sessions"), {"chatgpt": "codex-pub-2"})

    def test_private_enabled_during_failed_resume_blocks_fallback(self):
        self._pick("chatgpt", model="gpt-x")
        self._send("Q1", codex_answer="A1", session_id="codex-priv-race")

        m2, c2 = self._send("Q2", fail_resume=True, flip_private_on_resume=True, codex_answer="never")
        self.assertEqual(len(c2), 1)
        self.assertTrue(c2[0]["is_resume"])
        self.assertTrue(m2.get("error"))
        self.assertIn("This project is private", m2["text"])
        self.assertIsNone(self._stored().get("codex_sessions"))

    def test_agent_tampering_with_writer_json_cannot_inject_codex_session(self):
        server.adv_change(
            "writer",
            lambda d: server.adv_thread(d, self.tid).update(
                codex_sessions={"chatgpt": "injected-session"},
                codex_seen={"chatgpt": 99},
            ),
        )
        self._pick("chatgpt", model="gpt-x")
        m1, c1 = self._send("Q1 clean", codex_answer="A1 clean", session_id="codex-real-1")
        self.assertEqual(len(c1), 1)
        self.assertFalse(c1[0]["is_resume"])
        self.assertNotIn("injected-session", c1[0]["args"])
        self.assertEqual(m1["text"], "A1 clean")
        self.assertEqual(self._thread().get("codex_sessions"), {"chatgpt": "codex-real-1"})
        self.assertEqual(self._stored().get("codex_sessions"), {"chatgpt": "codex-real-1"})


if __name__ == "__main__":
    unittest.main()
