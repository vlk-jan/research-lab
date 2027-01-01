"""Tests of write.py called by an agent of the Lab: it asks the running Lab, which runs the Writer as its own child,
with the person's sign-in; from a terminal write.py runs the Writer itself.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

A small script named `codex` stands in for the command line, on the server's PATH only. It writes down how it was
called and what its environment says of the Lab, and answers "Draft text.". The tests of the usage limit add a script
named `claude`; each fails with the message in its file under LIMITS when there is one.
"""
import atexit
import http.client
import io
import json
import os
import runpy
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
TMP = tempfile.mkdtemp(prefix="lab-test-writer-")
atexit.register(shutil.rmtree, TMP, True)
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

WRITE = os.path.join(APP, "tools", "write.py")
BIN, CALLS, SLOW = os.path.join(TMP, "bin"), os.path.join(TMP, "calls.jsonl"), os.path.join(TMP, "slow")
LIMITS = {n: os.path.join(TMP, n + "-says") for n in ("codex", "claude")}
CODEX_LIMIT, CLAUDE_LIMIT = "You've hit your usage limit. Upgrade to Pro, or try again at 2:07 PM.", "You've hit your limit · resets 2pm"
SERVER_JSON = os.path.join(project.STATE, "server.json")
SOURCES = os.path.join(project.LAB, "state", "writer_sources.json")
PAUSES = os.path.join(server.STATE, server.usage_resume.STATE_FILE)
STUB = f"""#!{sys.executable}
import json, os, sys, time
args = sys.argv[1:]
if args[:2] == ["login", "status"]:
    sys.exit(0)
if os.path.exists({SLOW!r}):
    time.sleep(3)
with open({CALLS!r}, "a") as f:
    f.write(json.dumps(dict(name="codex", args=args, direct=os.environ.get("LAB_WRITE_DIRECT"), sent_by=os.environ.get("LAB_SENT_BY"))) + "\\n")
if os.path.exists({LIMITS["codex"]!r}):
    print(json.dumps(dict(type="turn.failed", error=dict(message=open({LIMITS["codex"]!r}, encoding="utf-8").read()))))
    sys.exit(1)
open(args[args.index("-o") + 1], "w").write("Draft text.")
"""
CLAUDE = f"""#!{sys.executable}
import json, os, subprocess, sys
args, prompt = sys.argv[1:], sys.stdin.read()
subprocess.run(json.load(open(args[args.index("--settings") + 1]))["hooks"]["SessionStart"][0]["hooks"][0]["command"], shell=True, input='{{"hook_event_name": "SessionStart"}}', text=True)
with open({CALLS!r}, "a") as f:
    f.write(json.dumps(dict(name="claude", args=args)) + "\\n")
bad = os.path.exists({LIMITS["claude"]!r})
print(json.dumps(dict(type="result", is_error=bad, result=open({LIMITS["claude"]!r}, encoding="utf-8").read() if bad else "Claude text.")))
"""
NO_CODEX = "/usr/bin" + os.pathsep + "/bin"


def calls():
    return [json.loads(ln) for ln in open(CALLS, encoding="utf-8")] if os.path.exists(CALLS) else []


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def env(path, **more):
    """The environment of a caller: none of the Lab's agent variables of whoever runs the tests, and a home of its own,
    so that no settings file of the developer is read."""
    os.makedirs(os.path.join(TMP, "home"), exist_ok=True)
    return dict({k: v for k, v in os.environ.items() if not k.startswith("LAB_")}, LAB_DIR=project.LAB, PATH=path, HOME=os.path.join(TMP, "home"), **more)


class Broker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)   # a free port, never the owner's
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        kept = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in (SERVER_JSON, SOURCES, PAUSES, cast.log_path("writer"), cast.REGISTRY, project.CONFIG, server.NEWS_FILE)}   # the Lab is shared with the other tests
        self.addCleanup(lambda: [cast.write_atomic(p, t) if t is not None else os.path.exists(p) and os.remove(p) for p, t in kept.items()])
        self.addCleanup(project._CACHE.update, mtime=None)
        shutil.rmtree(BIN, ignore_errors=True); os.makedirs(BIN)
        p = os.path.join(BIN, "codex")
        with open(p, "w", encoding="utf-8") as f:
            f.write(STUB)
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        for p in (CALLS, SLOW, *LIMITS.values()):
            if os.path.exists(p):
                os.remove(p)
        cast.write_atomic(SERVER_JSON, json.dumps(dict(port=self.port)))
        path = mock.patch.dict(os.environ, {"PATH": BIN + os.pathsep + NO_CODEX, "LAB_DIR": project.LAB}); path.start(); self.addCleanup(path.stop)   # the server's PATH: the stand-in
        cast._CODEX.update(t=0, problem=None); self.addCleanup(cast._CODEX.update, t=0, problem=None)

    def post(self, body, headers=None, path="/api/writer"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(dict(dict(state=project.STATE), **body)).encode(), headers={"Content-Type": "application/json", **(headers or {})})
        try:
            r = urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, json.loads(r.read() or b"{}")

    def test_agent_writes_through_the_lab(self):
        import logbook
        known = logbook.give("123456789abc", "job", "worker", sent_by="archmage", turn="t1")
        self.addCleanup(logbook.drop, "123456789abc")
        known["LAB_PORT"] = str(self.port)
        out = os.path.join(project.ROOT, "drafts", "broker.md")
        self.addCleanup(lambda: os.path.exists(out) and os.remove(out))
        r = subprocess.run([sys.executable, WRITE, "--by", "chatgpt", "--quiet", "Write a sentence.", "--out", out], capture_output=True, text=True, cwd=project.ROOT,
                           env=env(NO_CODEX, LAB_SENT_BY="archmage", LAB_TURN="t1", **known), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(open(out, encoding="utf-8").read().strip(), "Draft text.")
        self.assertEqual([(c["direct"], c["sent_by"]) for c in calls()], [("1", "archmage")])
        self.assertIn(os.path.realpath(out), json.load(open(SOURCES, encoding="utf-8")))
        rec = [json.loads(ln) for ln in open(cast.log_path("writer"), encoding="utf-8")][-1]
        self.assertEqual((rec.get("sent_by"), rec.get("turn")), ("archmage", "t1"))

    def test_child_keeps_the_path_check(self):
        code, d = self.post(dict(task="Write.", src=["../outside.md"], by="chatgpt", quiet=True))
        self.assertEqual((code, d.get("code")), (200, 1), d)
        self.assertIn("lies outside the project", d["err"])
        self.assertEqual(calls(), [])

    def test_task_stays_text(self):
        code, d = self.post(dict(task="Write. --by opus", by="chatgpt", quiet=True))
        self.assertEqual((code, d.get("code")), (200, 0), d)
        self.assertEqual(d["out"].strip(), "Draft text.")
        self.assertIn("--by opus", calls()[-1]["args"][-1])   # the prompt holds it, and codex wrote

    def test_no_page_may_ask(self):
        for h in ({"Origin": f"http://127.0.0.1:{self.port}"}, {"Sec-Fetch-Site": "same-origin"}):
            code, d = self.post(dict(task="Write.", by="chatgpt", quiet=True), h)
            self.assertEqual(code, 403, h)
        self.assertEqual(calls(), [])

    def test_fields_are_checked(self):
        for body in (dict(task="Write.", effort="max"), dict(task="Write.", src="x"), dict(task="Write.", src=["-x"]), dict(task="Write.", origin={"PATH": "/tmp"}),
                     dict(task=""), dict(task="Write.", words=True), dict(task="Write.", origin={"LAB_TURN": "a;b"})):
            code, d = self.post(dict(body, by="chatgpt", quiet=True))
            self.assertIn("Not written", d.get("error", ""), body)
        self.assertEqual(calls(), [])

    def test_a_new_project_writer_falls_back_to_claude(self):
        for cid in ("writer", "owl", "herald"):
            self.assertEqual(next(c for c in json.load(open(os.path.join(APP, "template", "cast.json"), encoding="utf-8"))["cast"] if c["id"] == cid).get("fallback"), "claude", cid)
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            try:
                server.check()
            except SystemExit:   # it exits with the count of problems, which other tests may have left
                pass
        self.assertNotIn("cast.json: writer", out.getvalue())

    def test_an_agent_can_always_ask_for_claude(self):
        self.limited("chatgpt", "claude", {})
        code, d = self.post(dict(task="Write.", by="opus", quiet=True))   # the project's Writer is on ChatGPT
        self.assertEqual((code, d["code"], d["out"].strip()), (200, 0, "Claude text."))
        self.assertEqual([c["name"] for c in calls()], ["claude"])

    def test_explicit_claude_ignores_the_codex_model_and_effort(self):
        self.limited("chatgpt", "claude", {}, settings={"model": "--invalid", "effort": "high"})
        _, rejected = self.post(dict(task="Write.", quiet=True))
        self.assertIn("is not the name of a model", rejected["err"])
        _, draft = self.post(dict(task="Write.", by="opus", quiet=True))
        self.assertEqual(draft["out"].strip(), "Claude text.", draft)
        call, = calls()
        self.assertEqual(call["name"], "claude")
        self.assertNotIn("--effort", call["args"])
        self.assertNotIn("--invalid", call["args"])
        _, draft = self.post(dict(task="Write.", by="opus", effort="low", quiet=True))
        self.assertEqual(draft["code"], 0, draft)
        args = calls()[-1]["args"]
        self.assertEqual(args[args.index("--effort") + 1], "low")

    def test_retry_uses_the_fallback_providers_defaults(self):
        self.limited("claude", "chatgpt", {"claude": CLAUDE_LIMIT}, settings={"model": "opus", "effort": "high"})
        _, draft = self.post(dict(task="Write.", quiet=True))
        self.assertEqual(draft["out"].strip(), "Draft text.", draft)
        first, retry = calls()
        self.assertIn("--effort", first["args"])
        self.assertNotIn("-m", retry["args"])
        self.assertNotIn('model_reasoning_effort="high"', retry["args"])

    def limited(self, family, fallback, says, *, settings=None, **config):
        """The Writer on this family with this fallback, both command lines installed, and what each says instead of writing."""
        data = json.load(open(cast.REGISTRY, encoding="utf-8"))
        w = next(c for c in data["cast"] if c["id"] == "writer")
        w.update(family=family, fallback=fallback, settings=settings or {})
        cast.write_atomic(cast.REGISTRY, json.dumps(data))
        self.config(**config)
        p = os.path.join(BIN, "claude")
        with open(p, "w", encoding="utf-8") as f:
            f.write(CLAUDE)
        os.chmod(p, 0o755)
        for n, text in says.items():
            with open(LIMITS[n], "w", encoding="utf-8") as f:
                f.write(text)
        for p in (server.NEWS_FILE, cast.log_path("writer"), CALLS, PAUSES):
            if os.path.exists(p):
                os.remove(p)
        os.makedirs(os.path.join(TMP, "home"), exist_ok=True)
        home = mock.patch.dict(os.environ, {"HOME": os.path.join(TMP, "home")}); home.start(); self.addCleanup(home.stop)   # the Writer on Claude reads no settings of the developer

    def config(self, **more):
        cast.write_atomic(project.CONFIG, json.dumps(dict(json.load(open(project.CONFIG, encoding="utf-8")), **more))); project._CACHE["mtime"] = None

    def one_call(self, name, says):
        """A request that fails after one call of this command line, with its own message and no news."""
        code, d = self.post(dict(task="Write.", quiet=True))
        self.assertEqual((code, d.get("code")), (200, 1), d)
        self.assertIn(says, d["err"]); self.assertNotIn("fallback", d["err"])
        self.assertEqual([c["name"] for c in calls()], [name])
        self.assertEqual(server.news_today(), [])

    def test_a_usage_limit_is_written_once_on_the_fallback(self):
        self.limited("chatgpt", "claude", dict(codex=CODEX_LIMIT))
        code, d = self.post(dict(task="Write.", quiet=True))
        self.assertEqual((code, d.get("code")), (200, 0), d)
        self.assertEqual(d["out"].strip(), "Claude text.")
        self.assertIn("fallback", d["err"].splitlines()[0]); self.assertIn(CODEX_LIMIT, d["err"].splitlines()[0])
        self.assertEqual([c["name"] for c in calls()], ["codex", "claude"])
        say = server.news_today()[-1]["say"]
        self.assertIn("usage limit", say); self.assertIn("Claude", say)
        self.assertEqual([(r["status"], r["model"]) for r in cast.log_read("writer")], [("failed", "chatgpt"), ("done", "opus")])

    def test_failed_codex_output_is_never_a_finished_draft(self):
        for reason, explicit, retry in ((CODEX_LIMIT, None, True), (CODEX_LIMIT, "chatgpt", False), ("stream disconnected", None, False)):
            with self.subTest(reason=reason, by=explicit):
                self.limited("chatgpt", "claude", dict(codex=reason))
                with open(os.path.join(BIN, "codex"), "w", encoding="utf-8") as f:
                    f.write(STUB.replace("    sys.exit(1)", '    open(args[args.index("-o") + 1], "w").write("Partial draft.")\n    sys.exit(1)'))
                code, d = self.post(dict(task="Write.", by=explicit, quiet=True))
                self.assertEqual((code, d["code"], d["out"].strip()), (200, 0, "Claude text.") if retry else (200, 1, ""))
                self.assertIn(reason, d["err"])
                self.assertEqual([c["name"] for c in calls()], ["codex", "claude"] if retry else ["codex"])
                self.assertEqual([r["status"] for r in cast.log_read("writer")], ["failed", "done"] if retry else ["failed"])
                self.assertEqual(len(server.news_today()), int(retry))

    def test_codex_limit_report_as_plain_error_text(self):
        self.limited("chatgpt", "claude", dict(codex=CODEX_LIMIT))
        with open(os.path.join(BIN, "codex"), "w", encoding="utf-8") as f:
            f.write(STUB.split("    print(json.dumps(dict(type=")[0] + f"""
    os.remove(args[args.index("-o") + 1])
    print(json.dumps(dict(type="turn.failed", error={CODEX_LIMIT!r})))
    sys.exit(1)
""")
        _, d = self.post(dict(task="Write.", quiet=True))
        self.assertEqual((d["code"], d["out"].strip()), (0, "Claude text."), d)
        self.assertIn(CODEX_LIMIT, d["err"])
        self.assertEqual([c["name"] for c in calls()], ["codex", "claude"])

    def test_a_limit_of_claude_is_written_on_chatgpt_where_nothing_forbids_it(self):
        self.limited("claude", "chatgpt", dict(claude=CLAUDE_LIMIT))
        code, d = self.post(dict(task="Write.", quiet=True))
        self.assertEqual((d.get("code"), d.get("out", "").strip()), (0, "Draft text."), d)
        self.assertEqual([c["name"] for c in calls()], ["claude", "codex"])

    def test_a_rewrite_for_the_scribe_takes_the_fallback_too(self):
        self.limited("chatgpt", "claude", dict(codex=CODEX_LIMIT))
        d = os.path.join(project.ROOT, "example-checks")
        self.addCleanup(shutil.rmtree, d, True)
        c = dict(target=os.path.relpath(os.path.join(server.PAGES, "index.md"), project.ROOT), passages=[dict(k=1)], apply=True)
        with mock.patch.multiple(server, passage_now=lambda *a: "x", writer_sources=lambda f: ("t", []), writer_task=lambda *a: "Rewrite.", check_open_round=mock.DEFAULT, text_request=mock.DEFAULT), \
                mock.patch.multiple(server.checklib, DIR=d, load=lambda cid: c, change=lambda cid, fn: fn(c), scope_of=lambda *a: (0, 1)):
            server.text_writer("c1")
        self.assertEqual(c["passages"][0].get("rewrite"), "Claude text.", c)
        self.assertEqual(open(os.path.join(d, "c1", "rewrite-1.md"), encoding="utf-8").read().strip(), "Claude text.")

    def test_what_a_usage_limit_looks_like(self):
        for says in (CODEX_LIMIT, CLAUDE_LIMIT, "Usage limit reached", "5-hour limit reached", "Weekly limit reached", "Rate limit reached for the model",
                     "You've hit your session limit · resets 3:45pm", "You've hit your weekly limit", "You've hit your Opus limit", "You've hit your Sonnet limit", "Opus limit reached",
                     "Quota exceeded. Check your plan and billing details.", "You exceeded your current quota"):
            self.assertTrue(server.usage_resume.is_usage_limit(says), says)
        for says in ("stream disconnected", "Context limit reached", "Token limit reached", "Output token limit reached", "You've hit your context limit", "You exceeded your current context"):
            self.assertFalse(server.usage_resume.is_usage_limit(says), says)

    def test_a_limit_pauses_the_provider_that_reported_it(self):
        for family, fallback, says, by, paused in (
                ("chatgpt", "claude", dict(codex=CODEX_LIMIT), None, ["chatgpt"]),
                ("chatgpt", None, dict(codex=CODEX_LIMIT), None, ["chatgpt"]),
                ("claude", "chatgpt", dict(claude=CLAUDE_LIMIT), None, ["claude"]),
                ("chatgpt", "claude", dict(codex=CODEX_LIMIT, claude=CLAUDE_LIMIT), None, ["chatgpt", "claude"]),
                ("chatgpt", None, dict(claude=CLAUDE_LIMIT), "opus", ["claude"]),
                ("chatgpt", "claude", dict(codex="stream disconnected"), None, [])):
            with self.subTest(family=family, fallback=fallback, says=says, by=by):
                self.limited(family, fallback, says)
                self.post(dict(task="Write.", quiet=True, **(dict(by=by) if by else {})))
                self.assertEqual(sorted(server.usage_resume.active(server.STATE)), paused)
                for p in LIMITS.values():
                    if os.path.exists(p):
                        os.remove(p)

    def test_both_at_their_limit_is_one_call_each(self):
        self.limited("chatgpt", "claude", dict(codex=CODEX_LIMIT, claude=CLAUDE_LIMIT))
        code, d = self.post(dict(task="Write.", quiet=True))
        self.assertEqual((code, d.get("code")), (200, 1), d)
        self.assertIn(CLAUDE_LIMIT, d["err"])
        self.assertEqual([c["name"] for c in calls()], ["codex", "claude"])
        self.assertEqual(len(server.news_today()), 1)
        say = server.news_today()[0]["say"]
        self.assertIn("Claude fallback failed", say)
        self.assertIn(say, d["err"])
        self.assertNotIn(CLAUDE_LIMIT, say)   # keep the second provider's diagnostics with the caller

    def test_fallback_timeout_reports_both_outcomes_without_retrying(self):
        self.limited("chatgpt", "claude", dict(codex=CODEX_LIMIT))
        real = subprocess.run

        def run(cmd, **kw):
            if "--by" in cmd:
                raise subprocess.TimeoutExpired(cmd, 1000)
            return real(cmd, **kw)

        with mock.patch.object(server.subprocess, "run", run):
            _, d = self.post(dict(task="Write.", quiet=True))
        self.assertEqual((d["code"], d["out"]), (1, ""))
        self.assertIn(CODEX_LIMIT, d["err"])
        self.assertIn("Claude fallback timed out", d["err"])
        self.assertEqual([n["say"] for n in server.news_today()], [d["err"].strip()])

    def test_unavailable_news_keeps_the_fallback_draft(self):
        self.limited("chatgpt", "claude", dict(codex=CODEX_LIMIT))
        with mock.patch.object(server, "news_add", side_effect=OSError("disk full")):
            r = server.writer_run(["--quiet", "Write."], server.writer_env())
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "Claude text."))
        self.assertIn("could not update News", r.stderr)
        self.assertIn("Claude fallback succeeded", r.stderr)

    def test_a_setting_made_before_the_second_call_forbids_chatgpt(self):
        real = subprocess.run
        self.limited("claude", "chatgpt", dict(claude=CLAUDE_LIMIT), private=False)

        def run(cmd, **kw):
            if "--by" in cmd:   # the Lab has allowed the fallback; its call starts now
                self.config(private=True)
            return real(cmd, **kw)
        with mock.patch.object(server.subprocess, "run", run):
            code, d = self.post(dict(task="Write.", quiet=True))
        self.assertEqual((code, d.get("code")), (200, 1), d)
        self.assertIn("Nothing was written", d["err"])
        self.assertEqual([c["name"] for c in calls()], ["claude"])

    def test_a_private_project_stops_chatgpt_asked_for_by_name_and_not_claude(self):
        self.limited("claude", "chatgpt", {}, private=True)
        write = lambda by: subprocess.run([sys.executable, WRITE, "--by", by, "--quiet", "Write."], capture_output=True, text=True, cwd=project.ROOT, env=env(BIN + os.pathsep + NO_CODEX), timeout=120)  # noqa: E731
        r = write("chatgpt")
        self.assertEqual((r.returncode, r.stdout, calls()), (1, "", []))
        self.assertIn("This project is private: only Claude is used.", r.stderr)
        self.assertEqual(write("opus").stdout.strip(), "Claude text.")

    def test_in_a_private_project_an_agent_writes_with_claude_with_or_without_a_fallback(self):
        for family in ("chatgpt", "metacentrum", None):
            with self.subTest(family=family):
                for fallback, by in (("claude", None), (None, None), (None, "opus")):
                    self.limited(family, fallback, {}, private=True)
                    code, d = self.post(dict(task="Write.", quiet=True, by=by))
                    self.assertEqual((d.get("code"), d.get("out", "").strip(), [c["name"] for c in calls()]), (0, "Claude text.", ["claude"]), d)
                self.assertIn("leave out --by", self.post(dict(task="Write.", quiet=True, by="chatgpt"))[1].get("error", ""))
                self.assertEqual(len(calls()), 1)

    def test_with_private_words_chatgpt_writes_when_it_is_his_family_or_asked_for_by_name(self):
        for words in (["Doe"], "Doe", None):   # a list that is not one stops web calls only
            with self.subTest(words=words):
                for by in (None, "chatgpt"):
                    self.limited("chatgpt", "claude", {}, private_words=words)
                    code, d = self.post(dict(task="Write.", quiet=True, by=by))
                    self.assertEqual((d.get("code"), d.get("out", "").strip(), [c["name"] for c in calls()]), (0, "Draft text.", ["codex"]), d)
                self.limited("claude", None, {}, private_words=words)
                r = subprocess.run([sys.executable, WRITE, "--by", "chatgpt", "--quiet", "Write."], capture_output=True, text=True, cwd=project.ROOT, env=env(BIN + os.pathsep + NO_CODEX), timeout=120)
                self.assertEqual((r.returncode, r.stdout.strip(), [c["name"] for c in calls()]), (0, "Draft text.", ["codex"]), r.stderr)

    def test_a_refusal_tells_an_agent_to_tell_the_owner(self):
        self.limited("metacentrum", None, {})   # no key, and no fallback
        for more, sees in (({}, False), (dict(LAB_SENT_BY="archmage", LAB_WRITE_DIRECT="1"), True)):
            r = subprocess.run([sys.executable, WRITE, "--quiet", "Write."], capture_output=True, text=True, cwd=project.ROOT, env=env(BIN + os.pathsep + NO_CODEX, **more), timeout=120)
            self.assertEqual((r.returncode, "tell the owner" in r.stderr), (1, sees), r.stderr); self.assertIn("METACENTRUM_API_KEY", r.stderr)
        self.config(private=True)
        r = subprocess.run([sys.executable, WRITE, "--quiet", "--by", "chatgpt", "Write."], capture_output=True, text=True, cwd=project.ROOT, env=env(BIN + os.pathsep + NO_CODEX, LAB_SENT_BY="archmage", LAB_WRITE_DIRECT="1"), timeout=120)
        self.assertIn("tell the owner", r.stderr); self.assertIn("This project is private", r.stderr); self.assertNotIn("cast.json", r.stderr)
        self.config(private=False)
        with mock.patch.object(server, "writer_deny", side_effect=ValueError("settings.json cannot be read, so no agent starts. Correct the file or remove it.")):
            said = self.post(dict(task="Write.", quiet=True))[1]["error"]
        self.assertIn("tell the owner", said); self.assertNotIn("Correct the file", said)
        agent = lambda: subprocess.run([sys.executable, WRITE, "--quiet", "Write."], capture_output=True, text=True, cwd=project.ROOT, env=env(BIN + os.pathsep + NO_CODEX, LAB_SENT_BY="archmage", LAB_WRITE_DIRECT="1"), timeout=120).stderr  # noqa: E731
        reg = json.load(open(cast.REGISTRY, encoding="utf-8")); w = next(c for c in reg["cast"] if c["id"] == "writer")
        for more, words in ((dict(family="gemini"), "The family 'gemini' runs only as the second model"), (dict(family="claude", settings=dict(model="--x")), "is not the name of a model")):
            cast.write_atomic(cast.REGISTRY, json.dumps(dict(reg, cast=[dict(c, **more) if c is w else c for c in reg["cast"]])))
            said = agent(); self.assertIn(words, said); self.assertIn("tell the owner", said)
        self.assertEqual(calls(), [])

    def test_a_project_made_private_while_write_py_prepares_stops_the_call(self):
        self.limited("chatgpt", None, {}, private=False)
        with open(os.path.join(BIN, "codex"), "w", encoding="utf-8") as f:   # the settings change while Codex is asked whether it is signed in
            f.write(STUB.replace("    sys.exit(0)\n", f"    p = {project.CONFIG!r}; d = dict(json.load(open(p)), private=True); open(p, 'w').write(json.dumps(d))\n    sys.exit(0)\n", 1))
        code, d = self.post(dict(task="Write.", quiet=True))
        self.assertEqual((d.get("code"), calls()), (1, []), d)
        self.assertIn("This project is private", d["err"])

    def test_a_project_made_private_right_before_the_call_stops_it_too(self):
        self.limited("chatgpt", None, {}, private=False)
        ran = []

        def run(cmd, **kw):   # the settings change while the list of work is told
            ran.append(cmd[0])
            self.config(private=True)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(sys, "argv", [WRITE, "Write."]), mock.patch.object(subprocess, "run", run), mock.patch.object(cast, "codex_problem", return_value=None):
            for more, words in (({}, "This project is private"), (dict(LAB_SENT_BY="archmage", LAB_WRITE_DIRECT="1"), "tell the owner"), (dict(LAB_SENT_BY="archmage", LAB_WRITE_DIRECT="1", LAB_WRITER_FALLBACK="1"), "may no longer be used. An agent cannot")):
                self.config(private=False)
                with mock.patch.dict(os.environ, more), self.assertRaises(SystemExit) as e:
                    runpy.run_path(WRITE, run_name="__main__")
                self.assertIn(words, str(e.exception.code)); self.assertNotIn("codex", ran)

    def test_a_limit_without_a_fallback_ends_the_call(self):
        self.limited("chatgpt", None, dict(codex=CODEX_LIMIT))
        self.one_call("codex", CODEX_LIMIT)

    def test_a_private_project_is_not_written_on_chatgpt_at_a_limit(self):
        self.limited("claude", "chatgpt", dict(claude=CLAUDE_LIMIT), private=True)
        self.one_call("claude", CLAUDE_LIMIT)

    def test_with_private_words_chatgpt_writes_at_a_limit(self):
        for words in (["Doe"], "Doe", None):   # a list that is not one stops web calls only
            with self.subTest(words=words):
                self.limited("claude", "chatgpt", dict(claude=CLAUDE_LIMIT), private_words=words)
                code, d = self.post(dict(task="Write.", quiet=True))
                self.assertEqual((d.get("code"), d.get("out", "").strip(), [c["name"] for c in calls()]), (0, "Draft text.", ["claude", "codex"]), d)

    def test_a_project_made_private_during_the_call_is_not_written_on_chatgpt(self):
        self.limited("claude", "chatgpt", {})
        ran = []

        def run(cmd, **kw):
            ran.append(cmd); self.config(private=True)
            return subprocess.CompletedProcess(cmd, 1, "", "The Writer (Claude) returned nothing: " + CLAUDE_LIMIT)
        with mock.patch.object(server.subprocess, "run", run):
            self.assertEqual(server.writer_run(["Write."], {}).returncode, 1)
        self.assertEqual(len(ran), 1)

    def test_a_log_error_is_not_a_provider_usage_limit(self):
        self.limited("chatgpt", "claude", dict(codex="stream disconnected"))
        with mock.patch.object(cast, "log_put", side_effect=OSError("disk usage limit reached")):
            self.one_call("codex", "stream disconnected")

    def test_another_failure_is_not_written_again(self):
        self.limited("chatgpt", "claude", dict(codex="stream disconnected"))
        self.one_call("codex", "stream disconnected")

    def test_a_limit_on_the_fallback_does_not_go_back(self):
        self.limited("chatgpt", "claude", dict(claude=CLAUDE_LIMIT))
        os.remove(os.path.join(BIN, "codex"))   # so he is on his fallback already
        self.one_call("claude", CLAUDE_LIMIT)
        os.remove(CALLS); os.remove(PAUSES)
        cast._CODEX.update(t=time.time(), problem=None)   # the server still has the answer from before
        self.one_call("claude", CLAUDE_LIMIT)

    def test_a_project_made_private_while_codex_is_asked_forbids_chatgpt(self):
        self.limited("claude", "chatgpt", {})
        with mock.patch.object(cast, "codex_problem", lambda: self.config(private_words=["Doe"])):
            self.assertEqual(cast.usable_fallback(dict(family="claude", fallback="chatgpt")), "chatgpt")
        with mock.patch.object(cast, "codex_problem", lambda: self.config(private=True)):
            self.assertIsNone(cast.usable_fallback(dict(family="claude", fallback="chatgpt")))

    def test_a_refusal_that_only_names_a_limit_is_not_written_again(self):
        self.limited("chatgpt", "claude", {})
        code, d = self.post(dict(task="Write.", src=["usage limit/.env"], quiet=True))
        self.assertEqual((d.get("code"), calls(), server.news_today()), (1, [], []), d)
        self.assertNotIn("fallback", d["err"])

    def test_a_file_name_that_reads_like_an_answer_is_not_one(self):
        for name in ("The Writer returned nothing: usage limit/.env", "returned nothing: usage limit/.env", "x\nThe Writer returned nothing: usage limit/.env"):
            with self.subTest(name):
                self.limited("chatgpt", "claude", {})
                code, d = self.post(dict(task="Write.", src=[name], quiet=True))
                self.assertEqual((d.get("code"), calls(), server.news_today()), (1, [], []), d)
                self.assertNotIn("fallback", d["err"])

    def test_another_project_is_refused(self):
        code, d = self.post(dict(task="Write.", by="chatgpt", quiet=True, state=os.path.join(TMP, "elsewhere", "state")))
        self.assertIn("Lab of another project", d.get("error", ""))
        self.assertEqual(calls(), [])

    def test_only_json_is_taken(self):
        for ctype in ("text/plain", "application/x-www-form-urlencoded", None):   # http.client, unlike urllib, sends no type of its own
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
            c.request("POST", "/api/writer", body=json.dumps(dict(task="Write.", by="chatgpt", quiet=True, state=project.STATE)), headers={"Content-Type": ctype} if ctype else {})
            r = c.getresponse(); d = json.loads(r.read() or b"{}"); c.close()
            self.assertEqual(r.status, 403, ctype)
            self.assertIn("not by a page", d.get("error", ""), ctype)
        self.assertEqual(calls(), [])

    def test_a_secret_is_not_a_source(self):
        user = os.path.join(TMP, "user-settings.json")
        with open(user, "w", encoding="utf-8") as f:
            json.dump(dict(permissions=dict(deny=["Read(example-notes/**)", "Read(*.key)"])), f)
        p = mock.patch.object(server.castlib, "USER_SETTINGS", user); p.start(); self.addCleanup(p.stop)
        own = os.path.join(project.ROOT, ".claude", "settings.json")
        self.assertFalse(os.path.exists(own))
        os.makedirs(os.path.dirname(own), exist_ok=True)
        with open(own, "w", encoding="utf-8") as f:
            json.dump(dict(permissions=dict(deny=["Read(/example-data/**)"])), f)
        self.addCleanup(os.remove, own)
        for src in (".env", "sub/.ENV.local", "example-notes/a.md", "sub/example-notes/a.md", "sub/example.key", "example-data/c.csv", "./example-data/x/../d.csv"):
            code, d = self.post(dict(task="Write.", src=[src], quiet=True))
            self.assertEqual((code, d.get("code")), (200, 1), (src, d))
            self.assertIn("deny rule", d["err"], src)
        self.assertEqual(calls(), [])
        code, d = self.post(dict(task="Write.", src=["drafts/example.md"], quiet=True))
        self.assertEqual(d.get("code"), 0, d)

    def test_a_rule_with_braces_or_a_set_and_a_folder_are_refused(self):
        user = os.path.join(TMP, "user-settings.json")
        with open(user, "w", encoding="utf-8") as f:
            json.dump(dict(permissions=dict(deny=["Read(*.{pem,example})", "Read(*.{zz,{key,crt}})", "Read(example-keys/[k]ey.txt)", "Read(example-b/[!a]x.txt)", "Read(example-c/[a-c]x.txt)"])), f)
        p = mock.patch.object(server.castlib, "USER_SETTINGS", user); p.start(); self.addCleanup(p.stop)
        for src in ("a.pem", "sub/b.EXAMPLE", "a.key", "sub/b.crt", "example-keys/key.txt", "example-b/bx.txt", "example-c/bx.txt"):
            code, d = self.post(dict(task="Write.", src=[src], quiet=True))
            self.assertEqual((code, d.get("code")), (200, 1), (src, d))
            self.assertIn("deny rule", d["err"], src)
        folder = os.path.join(project.ROOT, "example-folder")
        os.makedirs(folder); self.addCleanup(shutil.rmtree, folder)
        open(os.path.join(folder, "a.pem"), "w").close()
        code, d = self.post(dict(task="Write.", src=["example-folder"], quiet=True))
        self.assertEqual((code, d.get("code")), (200, 1), d)
        self.assertIn("a folder", d["err"])
        self.assertEqual(calls(), [])
        for src in ("a.txt", "example-keys/kex.txt", "example-b/ax.txt", "example-c/dx.txt", "example-folder/b.md"):   # what the rules do not name still goes
            code, d = self.post(dict(task="Write.", src=[src], quiet=True))
            self.assertEqual(d.get("code"), 0, (src, d))

    def test_the_writer_on_claude_reads_under_the_deny_rules(self):
        with mock.patch.dict(os.environ, {"LAB_WRITER_DENY": json.dumps(["Read(//example/**)"])}), mock.patch.object(server.subprocess, "run", side_effect=OSError("stop")) as run:
            self.assertRaises(OSError, server.writer_post, dict(task="Write.", state=project.STATE))
        self.assertEqual(json.loads(run.call_args.kwargs["env"]["LAB_WRITER_DENY"]), [])   # the Lab's own reading, not the caller's
        seen = []

        def run(cmd, **kw):
            f = cmd[cmd.index("--settings") + 1]   # a file of the owner's own: every account sees a command line
            seen.append((stat.S_IMODE(os.stat(os.path.dirname(f)).st_mode), stat.S_IMODE(os.stat(f).st_mode), json.load(open(f)))); raise OSError("stop")
        with mock.patch.object(cast, "provider_text", run):
            cast.claude_json("p", read=True, deny=["Read(//example/**)"])
        self.assertEqual((seen[0][0] & 0o077, seen[0][1] & 0o077), (0, 0))   # the folder and the file
        self.assertEqual(seen[0][2]["permissions"], dict(deny=["Read(//example/**)"]))

    def test_only_the_row_of_this_connection_counts(self):
        table = os.path.join(TMP, "tcp-rows")
        row = "   0: {} 0100007F:1F40 {} 00000000:00000000 00:00000000 00000000  {}        0 4242 1 0 20 4 30 10 -1\n"
        me, lab = ("127.0.0.1", 0x9C40), ("127.0.0.1", 0x1F40)
        with mock.patch.object(server, "NET_TCP", (table,)):
            # the owner's row of the same two ports on another address, or one that has ended, is another connection
            for local, st in (("0200007F:9C40", "01"), ("0100007F:9C40", "06")):
                with open(table, "w") as f:
                    f.write("  sl  local_address rem_address   st\n" + row.format(local, st, os.getuid()) + row.format("0100007F:9C40", "01", os.getuid() + 1))
                self.assertFalse(server.peer_same_user(me, lab), (local, st))
            # this connection's row: established, or closed on the client's side after its request; also from another loopback address
            for client, local, st in ((me, "0100007F:9C40", "01"), (me, "0100007F:9C40", "04"), (me, "0100007F:9C40", "05"), (("127.0.0.2", 0x9C40), "0200007F:9C40", "01")):
                with open(table, "w") as f:
                    f.write("  sl  local_address rem_address   st\n" + row.format(local, st, os.getuid()))
                self.assertTrue(server.peer_same_user(client, lab), (client, st))
                self.assertTrue(server.peer_row(row.format(local, st, os.getuid()).split(), client, lab))   # what peer_pid looks for too
                with open(table, "w") as f:
                    f.write("  sl  local_address rem_address   st\n" + row.format(local, st, os.getuid() + 1))
                self.assertFalse(server.peer_same_user(client, lab), (client, st))
            # a client that closed its socket right after sending: its row is left with no owner, and that is refused
            with open(table, "w") as f:
                f.write("  sl  local_address rem_address   st\n" + row.format("0100007F:9C40", "05", os.getuid()).replace(" 4242 ", " 0 "))
            with mock.patch.object(server, "OWN", server.OWN + (TMP,)):   # peer_pid reads its table only where the Lab reads
                self.assertEqual(server.peer_pid(me, lab), -1)
            handler = mock.Mock(client_address=me, server=mock.Mock(server_address=lab), headers={"Sec-Fetch-Site": "same-origin"})
            with mock.patch.object(server, "OWN", server.OWN + (TMP,)), mock.patch.object(sys, "platform", "linux"), mock.patch.object(server, "token_take", return_value=("x", time.time())):
                self.assertIn("closed its connection", server.approve_refusal(handler, "x", "t") or "")
        six = "   0: 0000000000000000FFFF00000200007F:9C40 0000000000000000FFFF00000100007F:1F40 01 00000000:00000000 00:00000000 00000000  0 0 4242 1"
        self.assertTrue(server.peer_row(six.split(), ("127.0.0.2", 0x9C40), lab))   # the same in tcp6

    def test_writer_calls_have_a_limit(self):
        open(SLOW, "w").close()
        real = project.config
        limit = mock.patch.object(project, "config", lambda: dict(real(), run_limit=1)); limit.start(); self.addCleanup(limit.stop)
        first = threading.Thread(target=self.post, args=(dict(task="Write.", by="chatgpt", quiet=True),)); first.start()
        for _ in range(100):
            if server.WRITERS["n"]:
                break
            time.sleep(0.05)
        code, d = self.post(dict(task="Write.", by="chatgpt", quiet=True))
        first.join()
        self.assertIn("1 Writer calls are going at once", d.get("error", ""))
        self.assertEqual(len(calls()), 1)

    def test_no_lab_no_writer(self):
        cast.write_atomic(SERVER_JSON, json.dumps(dict(port=free_port())))
        r = subprocess.run([sys.executable, WRITE, "--by", "chatgpt", "--quiet", "Write."], capture_output=True, text=True, cwd=project.ROOT,
                           env=env(BIN + os.pathsep + NO_CODEX, LAB_SENT_BY="archmage"), timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("This tool asks through the running Lab", r.stderr)
        self.assertIn("tell the owner", r.stderr); self.assertNotIn("lab serve", r.stderr)   # an agent cannot start it
        self.assertEqual(calls(), [])

    def test_terminal_runs_the_writer_itself(self):
        r = subprocess.run([sys.executable, WRITE, "--by", "chatgpt", "--quiet", "Write."], capture_output=True, text=True, cwd=project.ROOT,
                           env=env(BIN + os.pathsep + NO_CODEX), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Draft text.", r.stdout)
        self.assertEqual([(c["direct"], c["sent_by"]) for c in calls()], [(None, None)])

    def test_other_account_is_refused(self):
        table = os.path.join(TMP, "tcp")

        def ask(uid, path="/api/writer"):
            here = free_port()
            with open(table, "w") as f:
                f.write("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
                        f"   0: 0100007F:{here:04X} 0100007F:{self.port:04X} 01 00000000:00000000 00:00000000 00000000  {uid}        0 4242 1 0 20 4 30 10 -1\n")
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30, source_address=("127.0.0.1", here))
            c.request("POST", path, body=json.dumps(dict(task="")), headers={"Content-Type": "application/json"})
            r = c.getresponse(); d = json.loads(r.read() or b"{}"); c.close()
            return r.status, d
        with mock.patch.object(server, "NET_TCP", (table,)), mock.patch.object(sys, "platform", "linux"):
            code, d = ask(os.getuid() + 1)
            self.assertEqual(code, 403, d); self.assertIn("another account", d["error"])
            code, d = ask(os.getuid() + 1, "/api/pagecheck")
            self.assertEqual(code, 403, d); self.assertIn("another account", d["error"])
            code, d = ask(os.getuid())
            self.assertEqual(code, 200, d); self.assertIn("Not written", d["error"])   # the gate passed; the empty task is refused next
        self.assertEqual(calls(), [])

    def broken_page(self):
        page = os.path.join(server.PAGES, "findings", "zz-pagecheck.md")
        os.makedirs(os.path.dirname(page), exist_ok=True)
        self.addCleanup(os.remove, page)
        with open(page, "w", encoding="utf-8") as f:
            f.write("# z\n\n[a](missing-pagecheck.md)\n")

    def test_page_check_through_the_lab(self):
        self.broken_page()
        code, d = self.post({}, path="/api/pagecheck")
        self.assertEqual((code, d.get("code")), (200, 1), d)
        self.assertIn("BROKEN LINK in findings/zz-pagecheck.md", d["out"])

    def test_agent_lab_check_needs_no_uv(self):
        self.broken_page()
        py = os.path.join(TMP, "py")   # a python3 and no uv: the system Python an agent's sandbox has
        os.makedirs(py, exist_ok=True)
        if not os.path.exists(os.path.join(py, "python3")):
            os.symlink(sys.executable, os.path.join(py, "python3"))
        r = subprocess.run(["bash", os.path.join(APP, "lab"), "check", project.LAB], capture_output=True, text=True, cwd=project.ROOT,
                           env=env(py + os.pathsep + NO_CODEX, LAB_SENT_BY="rule"), timeout=660)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("BROKEN LINK in findings/zz-pagecheck.md", r.stdout)
        with open(os.path.join(py, "uv"), "w") as f:   # a uv that only says it ran, whatever uv this machine has
            f.write("#!/bin/sh\nexit 3\n")
        os.chmod(os.path.join(py, "uv"), 0o755)
        self.addCleanup(os.remove, os.path.join(py, "uv"))
        r = subprocess.run(["bash", os.path.join(APP, "lab"), "check", project.LAB], capture_output=True, text=True, cwd=project.ROOT, env=env(py + os.pathsep + NO_CODEX), timeout=60)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)   # from a terminal the script still goes through uv
        self.assertNotIn("BROKEN LINK", r.stdout)

    def test_one_page_check_at_a_time(self):
        import concurrent.futures
        going, waiting = threading.Event(), threading.Event()
        lock = server.PAGECHECK

        def acquire(**kwargs):
            if going.is_set():
                waiting.set()
            return lock.acquire(**kwargs)

        def slow(cmd, *a, **k):
            going.set()
            self.assertTrue(waiting.wait(5))
            return subprocess.CompletedProcess(cmd, 0, "0 problems\n", "")

        with mock.patch.object(server, "PAGECHECK", acquire=acquire, release=lock.release), mock.patch.object(server.subprocess, "run", slow), concurrent.futures.ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.post, {}, path="/api/pagecheck")
            self.assertTrue(going.wait(5))
            second = pool.submit(self.post, {}, path="/api/pagecheck")
            for check in (first, second):
                self.assertEqual(check.result(), (200, {"code": 0, "out": "0 problems\n"}))
        with mock.patch.object(server, "PAGECHECK") as busy:
            busy.acquire.return_value = False
            self.assertIn("A page check is running", self.post({}, path="/api/pagecheck")[1]["error"])
            busy.acquire.assert_called_once_with(timeout=50)

    def test_page_check_of_another_project_or_not_json_is_refused(self):
        code, d = self.post(dict(state=os.path.join(TMP, "elsewhere", "state")), path="/api/pagecheck")
        self.assertIn("Lab of another project", d.get("error", ""))
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/pagecheck", data=json.dumps(dict(state=project.STATE)).encode(), headers={"Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=60)
        self.assertEqual(e.exception.code, 403)

    def test_a_link_out_of_the_pages_is_broken(self):
        self.assertTrue(os.path.exists("/etc/hosts"))
        self.assertFalse(server.link_ok("index.md", "%2e%2e/" * 15 + "etc/hosts"))   # whether a file outside is there is not told
        self.assertFalse(server.link_ok("index.md", "../" * 15 + "etc/hosts"))
        self.assertTrue(server.link_ok("index.md", "index.md"))
        self.assertTrue(server.link_ok("index.md", "assets/app.js"))   # a file that comes with the app
        code = os.path.join(project.LAB, "app")   # named as the app's own folder, linked to the pages' assets: no way into the app's code
        self.assertFalse(os.path.lexists(code))
        os.symlink(os.path.join(server.PAGES, "assets"), code); self.addCleanup(os.remove, code)
        self.assertTrue(os.path.exists(os.path.join(server.APP, "app", "guard.py")))
        self.assertFalse(server.link_ok("index.md", "../app/guard.py"))

    def test_no_page_may_check(self):
        for h in ({"Origin": f"http://127.0.0.1:{self.port}"}, {"Sec-Fetch-Site": "same-origin"}):
            code, d = self.post({}, h, path="/api/pagecheck")
            self.assertEqual(code, 403, (h, d))


if __name__ == "__main__":
    unittest.main()
