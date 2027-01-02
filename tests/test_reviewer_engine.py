"""Tests of tools/engine_run.py: a reviewer's answer in the review schema is recorded as work.py and commit.py would,
and a reviewer whose family is not Claude runs through it with Codex.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

Small scripts named `claude` and `codex` stand in for the two command lines, in a folder put first on PATH.
"""
import json
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-engine-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import commit  # noqa: E402
import engine_run  # noqa: E402
import logbook  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings
import work  # noqa: E402

ITEM = dict(id="r1", who="referee", page="experiments/engine-test/index.md")


def answer(**kw):
    a = {k: "" for k in engine_run.REVIEW_SCHEMA["required"]}
    a.update(blocking=[], to_fix=[], findings=[])
    a.update(name="Engine review", ruling="not yet", reason="The bars have no numbers.", verdict="Fix the bars first.",
             effect="The bars name no number, so the result cannot be judged.", todo="Give each bar a number.", level="result",
             blocking=["Each bar needs a number."], say="Not yet: the bars need numbers.", report_file="reviews/engine-test.md", report="# Engine review\n\nThe bars.\n")
    a.update(kw)
    return a


def serve(test):   # the running Lab, which writes the log
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start(); test.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
    port = mock.patch.dict(server.SERVER, port=httpd.server_address[1]); port.start(); test.addCleanup(port.stop)


class RecordAnswer(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"LAB_DIR": project.LAB, "LAB_SENT_BY": "rule", "LAB_RULE_RUN": "r1"}); env.start(); self.addCleanup(env.stop)
        serve(self)
        self.run_as("referee"); self.addCleanup(logbook.drop, "r1")
        self.kept = {p: open(p, "rb").read() for p in self.state()}
        self.addCleanup(self.restore)
        self.report = os.path.join(project.PAGES, "reviews", "engine-test.md")
        self.addCleanup(lambda: os.path.exists(self.report) and os.remove(self.report))

    def run_as(self, who):   # the rule run r1 is of this reviewer
        os.environ.update(logbook.give("r1", "rule", who, sent_by="rule", rule_run="r1"))

    def state(self):
        return [os.path.join(d, f) for d, _, fs in os.walk(project.STATE) for f in fs]

    def restore(self):   # the Lab is shared with the other test modules: every file of its state as it was
        for p in self.state():
            if p not in self.kept:
                os.remove(p)
        for p, b in self.kept.items():
            with open(p, "wb") as f:
                f.write(b)

    def entry(self, name="Engine review"):
        return next((w for w in work.load() if w["name"] == name and w.get("rule_run") == "r1"), None)

    def test_not_yet_recorded(self):
        self.assertIsNone(engine_run.record("referee", ITEM, answer()))
        w = self.entry()
        self.assertEqual((w["ruling"], w["status"], w["blocking"], w["link"]), ("not yet", "done", ["Each bar needs a number."], "/reviews/engine-test.md"))
        self.assertEqual(open(self.report, encoding="utf-8").read(), "# Engine review\n\nThe bars.\n")

    def files(self):   # every file of the pages and the state, with its bytes: a refused answer leaves them as they were
        return {os.path.join(d, f): open(os.path.join(d, f), "rb").read() for top in (project.PAGES, project.STATE) for d, _, fs in os.walk(top) for f in fs}

    def refused(self, cid, item, a):
        before = self.files()
        err = engine_run.record(cid, item, a)
        self.assertIsInstance(err, str)
        self.assertEqual(self.files(), before)

    def test_answer_checked_whole(self):
        f = dict(title="t", where="a.py:1", size="hour", results="no", what="w", fix="", copies=False)

        def b(**kw):   # a Builder's answer that would be recorded, but for kw
            return answer(**dict(dict(ruling="flag", blocking=[]), **kw))
        for bad in ([], dict(b(), extra=""), dict(b(), report=7), b(report_file=None), b(blocking="fix"), b(level="high"),
                    b(findings=[dict(f, copies="false")]), b(findings=[{k: v for k, v in f.items() if k != "where"}]),
                    b(findings=[f] * (engine_run.MAX_ITEMS + 1)), b(say="x" * (engine_run.MAX_TEXT + 1)), b(report="x" * (engine_run.MAX_REPORT + 1)),
                    b(report_file=""), b(report=""), b(say="a\0b"), b(reason="a\x1bb"), b(name="   "), b(findings=[dict(f, title="   ")]), b(findings=[dict(f, what="")]),
                    b(ruling=""), b(ruling="not yet"), b(ruling="flag", to_fix=["x"]), b(effect="")):
            with self.subTest(bad=str(bad)[:80]):
                self.refused("maintainability", ITEM, bad)
        with self.subTest("findings of another than the Builder"):
            self.refused("referee", ITEM, answer(findings=[f]))
        with self.subTest("the Judge without a ruling"):
            self.refused("referee", ITEM, answer(ruling="", blocking=[]))
        with self.subTest("another reviewer without a ruling"):
            self.refused("speed", ITEM, answer(ruling="", blocking=[]))
        with self.subTest("a ruling of the Judge from another"):
            self.refused("speed", ITEM, answer())
        with self.subTest("\"may launch\" with a blocking point"):
            self.refused("referee", ITEM, answer(ruling="may launch"))

    def test_report_only_new_in_reviews_or_experiment(self):
        old = os.path.join(project.PAGES, "reviews", "engine-old.md")
        with open(old, "w", encoding="utf-8") as f:
            f.write("old\n")
        self.addCleanup(os.remove, old)
        os.symlink(old, os.path.join(project.PAGES, "reviews", "engine-link.md")); self.addCleanup(os.remove, os.path.join(project.PAGES, "reviews", "engine-link.md"))
        for rel in ("../outside.md", ITEM["page"], "experiments/engine-test/sub/a.md", "experiments/other/a.md", "reviews/briefs/referee.md", "reviews/index.md", "experiments/engine-test/short.md",
                    "reviews/engine-old.md", "reviews/engine-link.md", "reviews/engine-link.md/", "reviews/.md", "reviews/a\n.md", "reviews/a\0.md",
                    os.path.join(project.PAGES, "reviews", "abs.md"), "findings/f.md", "reviews/a.txt"):
            with self.subTest(rel=rel):
                self.refused("referee", ITEM, answer(report_file=rel))
        with self.subTest("experiments/<folder> only for an experiment page"):
            self.refused("referee", dict(ITEM, page="open-items.md"), answer(report_file="experiments/engine-test/a.md"))
        with self.subTest("a case variant of a file that is there"):   # the same file where names ignore case, so refused everywhere
            ino = os.stat(old).st_ino
            self.refused("referee", ITEM, answer(report_file="reviews/ENGINE-OLD.md", blocking=[]))
            self.assertEqual(os.stat(old).st_ino, ino)
        with self.subTest("a Builder's report that is there"):
            self.refused("maintainability", ITEM, answer(report_file="reviews/engine-old.md", ruling="flag", blocking=[],
                                                         findings=[dict(title="t", where="a.py:1", size="hour", results="no", what="w", fix="", copies=False)]))

    def test_tools_run_as_the_rule_run(self):
        self.refused("referee", dict(ITEM, id=None), answer())
        with mock.patch.dict(os.environ, {"LAB_RULE_RUN": "other", "LAB_SUMMON": "referee", "LAB_TURN": "t9"}):
            del os.environ["LAB_SENT_BY"]
            self.assertIsNone(engine_run.record("referee", ITEM, answer(name="Env review")))
        w = self.entry("Env review")
        self.assertEqual((w["sent_by"], w.get("turn")), ("rule", None))

    def test_work_refusal_returned(self):
        self.run_as("maintainability")
        fs = [dict(title="t", where="a.py:1", size="hour", results="no", what="w", fix="", copies=False)]
        # with 40 runs in the history the finding pushes the oldest out: the refusal puts the history back byte for byte
        commit.builder_change(lambda d: d.update({"old%d" % i: dict(t=i + 1, findings=[]) for i in range(40)}))
        real = engine_run.run
        with mock.patch.object(engine_run, "run", lambda argv, env=None: "work.py refused" if argv[0].endswith("work.py") else real(argv, env)):
            for _ in range(2):   # a refusal leaves nothing behind, so a retry adds nothing twice
                before = self.files()
                err = engine_run.record("maintainability", ITEM, answer(name="Refused review", ruling="flag", blocking=[], findings=fs))
                self.assertIn("Nothing was recorded.", err)
                self.assertEqual(self.files(), before)
                self.assertIsNone(self.entry("Refused review"))

    def test_a_run_the_lab_does_not_know_records_nothing(self):
        logbook.drop("r1")
        before = self.files()
        self.assertIn("Nothing was recorded.", engine_run.record("referee", ITEM, answer(name="Unknown review")))
        self.assertEqual(self.files(), before)

    def test_log_missing_returned(self):
        if os.geteuid() == 0:
            self.skipTest("root writes into a read-only folder")
        log = os.path.join(project.STATE, "log")
        os.makedirs(log, exist_ok=True); os.chmod(log, 0o555); self.addCleanup(os.chmod, log, 0o755)
        self.assertIn("Nothing was recorded.", engine_run.record("referee", ITEM, answer(name="Unlogged review")))
        self.assertIsNone(self.entry("Unlogged review"))

    def test_findings_under_run(self):
        fs = [dict(title="-x looks like a flag", where="src/a.py:3", size="hour", results="yes", what="A copy of b.", fix="", copies=True),
              dict(title="Second", where="src/b.py:9", size="large", results="no", what="Slow loop.", fix="Vectorize it.", copies=False)]
        self.addCleanup(lambda: commit.builder_change(lambda d: d.pop("r1", None)))
        self.run_as("maintainability")
        self.assertIsNone(engine_run.record("maintainability", ITEM, answer(name="Builder review", ruling="flag", blocking=[], findings=fs,
                                                                            report_file="", report="")))
        got = commit.findings_of("r1")
        self.assertEqual([(f["title"], f["results"], f["fix"], f["copies"]) for f in got],
                         [("-x looks like a flag", True, None, True), ("Second", False, "Vectorize it.", False)])


BIN = os.path.join(os.path.dirname(project.ROOT), "test-engine-bin")   # beside the project: no program in it is found by name
CALLS, ANSWER = os.path.join(BIN, "calls.jsonl"), os.path.join(BIN, "answer.json")
STUB = f"""#!{sys.executable}
import json, os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
if args[:2] == ["login", "status"]:
    sys.exit(0)
with open({CALLS!r}, "a") as f:
    f.write(json.dumps(dict(name=name, args=args, key=os.environ.get("METACENTRUM_API_KEY"), env=sorted(os.environ))) + "\\n")
if name == "codex":
    open(args[args.index("-o") + 1], "w").write(open({ANSWER!r}).read())
    print(json.dumps(dict(type="turn.completed", usage=dict(input_tokens=10, output_tokens=5))))
"""


class OnCodex(unittest.TestCase):
    state, restore = RecordAnswer.state, RecordAnswer.restore

    def setUp(self):
        self.kept = {p: open(p, "rb").read() for p in self.state() + [project.CONFIG, cast.REGISTRY]}
        self.addCleanup(self.restore)
        self.addCleanup(lambda: project._CACHE.update(mtime=None))
        shutil.rmtree(BIN, ignore_errors=True); os.makedirs(BIN); self.addCleanup(shutil.rmtree, BIN, True)
        for name in ("claude", "codex"):
            with open(os.path.join(BIN, name), "w") as f:
                f.write(STUB)
            os.chmod(os.path.join(BIN, name), 0o755)
        env = mock.patch.dict(os.environ, {"PATH": BIN + os.pathsep + "/usr/bin" + os.pathsep + "/bin", "LAB_DIR": project.LAB, "CLAUDE_CODE_X": "1"})
        env.start(); self.addCleanup(env.stop)
        for k in ("LAB_RULE_STUB", "METACENTRUM_API_KEY", "LAB_SENT_BY", "LAB_RULE_RUN"):
            os.environ.pop(k, None)
        cast._CODEX.update(t=0, problem=None); self.addCleanup(cast._CODEX.update, t=0, problem=None)
        serve(self)

    def family(self, cid, family):
        data = json.load(open(cast.REGISTRY, encoding="utf-8"))
        for c in data["cast"]:
            if c["id"] == cid:
                c["family"] = family
        cast.write_atomic(cast.REGISTRY, json.dumps(data))

    def run_rule(self, cid, a):
        with open(ANSWER, "w") as f:
            json.dump(a, f)
        item = dict(id=cast.new_run(), who=cid, request="Check experiments/engine-test.", because="a test", page=ITEM["page"], limit_s=60, status="running", started=time.time())
        rules.change(lambda items: items.append(dict(item)))
        server.rule_follow(item)
        calls = [json.loads(ln) for ln in open(CALLS)] if os.path.exists(CALLS) else []
        return next(i for i in rules.load() if i["id"] == item["id"]), calls

    def test_may_launch_on_chatgpt(self):
        self.family("referee", "chatgpt"); os.environ["METACENTRUM_API_KEY"] = "k"
        it, calls = self.run_rule("referee", answer(name="Codex review", ruling="may launch", blocking=[], report_file="", report=""))
        self.assertEqual(it["status"], "done", it.get("note"))
        self.assertEqual([c["name"] for c in calls], ["codex"])
        args = calls[0]["args"]
        self.assertEqual(args[args.index("-s") + 1], "read-only")
        self.assertIn("mcp_servers={}", args); self.assertIn("project_doc_max_bytes=0", args)   # no MCP server outside the sandbox, no AGENTS.md
        self.assertFalse([x for x in args if "danger" in x or "bypass" in x or x == "--full-auto"])
        self.assertFalse([k for k in calls[0]["env"] if k.startswith("CLAUDE") or k in ("METACENTRUM_API_KEY", "LAB_CALLER")])   # what the Lab gives a reviewer, no more: the key is for MetaCentrum only, the secret of the run for the Lab's tools
        self.assertNotIn('model_provider="metacentrum"', args)
        self.assertIn("Check experiments/engine-test.", args[-1])
        w = next(w for w in work.load() if w.get("rule_run") == it["id"])
        self.assertEqual((w["name"], w["ruling"]), ("Codex review", "may launch"))
        # Codex does not say which model it chose: the run is named by its family
        self.assertEqual(next(r for r in cast.log_read("referee") if r.get("rule_run") == it["id"])["model"], "chatgpt")

    def test_duplicate_ruling_cannot_authorize_launch(self):
        self.family("referee", "chatgpt")
        with open(os.path.join(BIN, "codex"), "a") as f:
            f.write("""path = args[args.index("-o") + 1]
text = open(path).read()
open(path, "w").write('{"ruling":"not yet",' + text[1:])
""")
        it, _ = self.run_rule("referee", answer(ruling="may launch", blocking=[], report_file="", report=""))
        self.assertEqual(it["status"], "failed")
        self.assertFalse(any(w.get("rule_run") == it["id"] for w in work.load()))

    def test_nonzero_exit_cannot_record_a_valid_launch_ruling(self):
        self.family("referee", "chatgpt")
        with open(os.path.join(BIN, "codex"), "a") as f:
            f.write('print(json.dumps(dict(type="turn.failed", error=dict(message="interrupted"))))\nsys.exit(1)\n')
        it, calls = self.run_rule("referee", answer(ruling="may launch", blocking=[], report_file="", report=""))
        self.assertEqual([c["name"] for c in calls], ["codex"])
        self.assertEqual(it["status"], "failed")
        self.assertFalse(any(w.get("rule_run") == it["id"] for w in work.load()))

    def test_not_yet_without_blocking_fails_and_retries(self):
        self.family("referee", "chatgpt")
        it, calls = self.run_rule("referee", answer(blocking=[], report_file="", report=""))
        self.assertEqual(it["status"], "failed")
        self.assertEqual([c["name"] for c in calls], ["codex"])
        self.assertEqual([i["retry_of"] for i in rules.load() if i.get("retry_of")], [it["id"]])

    def test_only_the_error_of_the_provider_is_read_for_a_usage_limit(self):
        U = server.usage_resume
        self.addCleanup(lambda: [os.path.exists(p) and os.remove(p) for p in (os.path.join(server.STATE, f) for f in (U.STATE_FILE, U.LOCK_FILE))])
        self.family("referee", "chatgpt")
        old = os.path.join(project.PAGES, "reviews", "rate-limit.md")
        with open(old, "w", encoding="utf-8") as f:
            f.write("old\n")
        self.addCleanup(os.remove, old)
        it, _ = self.run_rule("referee", answer(blocking=["x"], report_file="reviews/rate-limit.md"))   # a name the model chose, refused by the Lab
        self.assertIn("rate-limit.md", it["note"])
        self.assertEqual((it["status"], U.reported(server.STATE)), ("failed", {}))
        self.assertEqual([i["retry_of"] for i in rules.load() if i.get("retry_of")], [it["id"]])
        with open(os.path.join(BIN, "codex"), "a") as f:
            f.write('print(json.dumps(dict(type="turn.failed", error=dict(message="You\'ve hit your usage limit. Try again in 2 hours."))))\nsys.exit(1)\n')
        it, _ = self.run_rule("referee", answer())
        self.assertEqual((it["status"], it["usage_family"], list(U.active(server.STATE))), ("waiting", "chatgpt", ["chatgpt"]))

    def test_a_limit_pauses_the_family_the_run_started_on(self):
        """The family is paused, or its pause ends, while the run goes on: a family worked out at its end would be the other one."""
        U = server.usage_resume
        clear = lambda: [os.path.exists(p) and os.remove(p) for p in (os.path.join(server.STATE, f) for f in (U.STATE_FILE, U.LOCK_FILE))]  # noqa: E731
        self.addCleanup(clear)
        os.environ["METACENTRUM_API_KEY"] = "k"
        data = json.load(open(cast.REGISTRY, encoding="utf-8"))
        next(c for c in data["cast"] if c["id"] == "referee").update(family="chatgpt", fallback="metacentrum")
        cast.write_atomic(cast.REGISTRY, json.dumps(data))
        with open(os.path.join(BIN, "codex"), "a") as f:
            f.write('print(json.dumps(dict(type="turn.failed", error=dict(message="You\'ve hit your usage limit. Try again in 2 hours."))))\nsys.exit(1)\n')
        close = server.rule_close
        for ran, before, meanwhile in (("chatgpt", clear, lambda: U.record(server.STATE, "chatgpt", time.time() + 60)),
                                       ("metacentrum", lambda: U.record(server.STATE, "chatgpt", time.time() + 60), clear)):
            def closing(*a):
                meanwhile()
                self.assertNotEqual(cast.family_now(cast.registry()["referee"])[0], ran)
                close(*a)
            with self.subTest(ran=ran), mock.patch.object(server, "rule_close", closing):
                before()
                it, _ = self.run_rule("referee", answer())
                self.assertEqual((it["status"], list(U.active(server.STATE))), ("waiting", [ran]))
                self.assertEqual(it["run_family"], ran)   # in the queue too, for a server that takes the run up after a restart
                if ran == "chatgpt":   # his own family: the run goes to the fallback at once (the next test)
                    self.assertNotIn("usage_family", it)
                else:
                    self.assertEqual(it["usage_family"], ran)
                    self.assertGreater(it["not_before"], time.time() + 3600)

    def test_a_limit_starts_the_run_once_on_the_fallback(self):
        U = server.usage_resume
        clear = lambda: [os.path.exists(p) and os.remove(p) for p in (os.path.join(server.STATE, f) for f in (U.STATE_FILE, U.LOCK_FILE))]  # noqa: E731
        clear(); self.addCleanup(clear)
        os.environ["METACENTRUM_API_KEY"] = "k"
        rules.change(lambda items: items.clear())
        reg = json.load(open(cast.REGISTRY, encoding="utf-8"))
        referee = next(c for c in reg["cast"] if c["id"] == "referee")

        def setting(**kw):
            referee.update(family="chatgpt", **kw)
            cast.write_atomic(cast.REGISTRY, json.dumps(reg))
        with open(os.path.join(BIN, "codex"), "a") as f:   # only ChatGPT is over its limit
            f.write('if not any("metacentrum" in a for a in args) or os.environ.get("BOTH_LIMITED"):\n'
                    '    print(json.dumps(dict(type="turn.failed", error=dict(message="You\'ve hit your usage limit. Try again in 2 hours."))))\n    sys.exit(1)\n')

        def tick(**config):
            """What the next look of the queue starts, run to its end."""
            with mock.patch.object(server, "rule_follow") as follow, mock.patch.dict(server.RULE_LIVE, clear=True), \
                    mock.patch.object(project, "config", return_value=dict(project.config(), **config)):
                server.rules_tick()
                for t in list(server.RULE_LIVE.values()):
                    t.join(10)
            for call in follow.call_args_list:
                server.rule_follow(call.args[0])
            return len(follow.call_args_list)
        good = answer(ruling="may launch", blocking=[], report_file="", report="")
        for fallback in (None, "claude"):   # no other family to go to: the run waits for its own, as a rule run never moves to Claude
            with self.subTest(fallback=fallback):
                setting(fallback=fallback)
                it, _ = self.run_rule("referee", good)
                self.assertEqual((it["status"], it["usage_family"], it["usage_resumes"]), ("waiting", "chatgpt", 1))
                self.assertGreater(it["not_before"], time.time() + 3600)
                clear(); rules.change(lambda items: items.clear())
        setting(fallback="metacentrum")
        it, _ = self.run_rule("referee", good)
        self.assertEqual((it["status"], it["usage_resumes"]), ("waiting", 1))   # it counts as one of its holds
        self.assertLessEqual(it["not_before"], time.time())
        self.assertIn("MetaCentrum", it["note"])
        with mock.patch.object(server.budget, "status", return_value=dict(reached=True, spent=2, limit=1)):
            self.assertEqual(tick(daily_budget=1), 0)   # the daily budget holds it like any other run
        self.assertEqual(tick(), 1)
        done, = rules.load()
        self.assertEqual((done["id"], done["status"], done["run_family"]), (it["id"], "done", "metacentrum"))
        self.assertIsNone(done["note"])
        # the fallback is over its limit too, and then the own family again: no second move, the run waits
        clear(); rules.change(lambda items: items.clear())
        with mock.patch.dict(os.environ, BOTH_LIMITED="1"):
            it, _ = self.run_rule("referee", good)
            self.assertEqual(tick(), 1)
            it, = rules.load()
            self.assertEqual((it["status"], it["usage_family"], it["usage_resumes"]), ("waiting", "metacentrum", 2))
            self.assertGreater(it["not_before"], time.time() + 3600)
            clear()
            rules.change(lambda items: items[0].update(status="running", started=time.time()))
            server.rule_follow(rules.load()[0])
        it, = rules.load()
        self.assertEqual((it["status"], it["usage_family"], it["usage_resumes"]), ("waiting", "chatgpt", 3))
        self.assertGreater(it["not_before"], time.time() + 3600)
        # the cap of the holds still ends it, also with a fallback that is free
        clear()
        rules.change(lambda items: (items[0].update(status="running", started=time.time()), items[0].pop("usage_fallback", None)))
        with mock.patch.object(server, "work_tool"):
            server.rule_follow(rules.load()[0])
        self.assertEqual(rules.load()[0]["status"], "failed")

    def test_private_project_never_runs_codex(self):
        self.family("referee", "chatgpt")
        raw = json.load(open(project.CONFIG, encoding="utf-8")); raw["private"] = True
        cast.write_atomic(project.CONFIG, json.dumps(raw)); project._CACHE["mtime"] = None
        it, calls = self.run_rule("referee", answer(ruling="may launch", blocking=[], report_file="", report=""))
        self.assertEqual(it["status"], "failed")
        self.assertIn("private", it["note"])
        self.assertEqual(calls, [])

    def test_private_images_start_nothing(self):
        self.family("referee", "chatgpt")
        raw = json.load(open(project.CONFIG, encoding="utf-8")); raw["private_images"] = True
        cast.write_atomic(project.CONFIG, json.dumps(raw)); project._CACHE["mtime"] = None
        it, calls = self.run_rule("referee", answer(ruling="may launch", blocking=[], report_file="", report=""))   # the server refuses before the command
        self.assertEqual(it["status"], "failed"); self.assertIn("private images", it["note"])
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "engine_run.py"), "chatgpt", "referee", it["id"]], capture_output=True, text=True)   # and the command itself
        self.assertEqual(r.returncode, 1); self.assertIn(project.IMAGES, r.stdout)
        self.assertFalse(os.path.exists(CALLS))

    def test_the_family_the_server_chose_is_the_one_that_runs(self):
        self.family("referee", "metacentrum"); os.environ["METACENTRUM_API_KEY"] = "k"
        data = json.load(open(cast.REGISTRY, encoding="utf-8"))
        next(c for c in data["cast"] if c["id"] == "referee")["settings"] = dict(model="meta-x")
        cast.write_atomic(cast.REGISTRY, json.dumps(data))
        with open(ANSWER, "w") as f:
            json.dump(answer(ruling="may launch", blocking=[], report_file="", report=""), f)
        item = dict(id=cast.new_run(), who="referee", request="Check.", page=ITEM["page"], status="running", started=time.time())
        rules.change(lambda items: items.append(dict(item)))
        for family, model in (("metacentrum", True), ("chatgpt", False)):   # as its own family, and as another one: no provider, model or key of the first
            subprocess.run([sys.executable, os.path.join(APP, "tools", "engine_run.py"), family, "referee", item["id"]], capture_output=True, text=True,
                           env=dict(os.environ, LAB_SENT_BY="rule", LAB_RULE_RUN=item["id"]))
            c = [json.loads(ln) for ln in open(CALLS)][-1]
            self.assertEqual(('model_provider="metacentrum"' in c["args"], "meta-x" in c["args"], c["key"]), (model, model, "k" if model else None))

    def test_unknown_family_refused(self):
        for fam in (False, 0, "gtp"):   # only a missing or empty family means Claude
            with self.subTest(family=fam):
                self.family("referee", fam)
                it, calls = self.run_rule("referee", answer(ruling="may launch", blocking=[], report_file="", report=""))
                self.assertEqual(it["status"], "failed")
                self.assertIn("is not one the Lab knows", it["note"])
                self.assertEqual(calls, [])

    def test_metacentrum_gets_its_key(self):
        self.family("referee", "metacentrum"); os.environ["METACENTRUM_API_KEY"] = "k"
        it, calls = self.run_rule("referee", answer(ruling="may launch", blocking=[], report_file="", report=""))
        self.assertEqual(it["status"], "done", it.get("note"))
        self.assertEqual(calls[0]["key"], "k")
        self.assertIn('model_provider="metacentrum"', calls[0]["args"])
        self.assertEqual(next(r for r in cast.log_read("referee") if r.get("rule_run") == it["id"])["model"], "metacentrum")

    def test_others_stay_on_claude(self):
        self.family("editor", "chatgpt"); self.family("speed", "chatgpt"); self.family("resources", "metacentrum")
        data = json.load(open(cast.REGISTRY, encoding="utf-8"))
        for c in data["cast"]:
            c.pop("family", None) if c["id"] == "referee" else None
        cast.write_atomic(cast.REGISTRY, json.dumps(data))
        reg = cast.registry()
        for item, cid in ((dict(id="j1", who="referee", request="x"), "referee"), (dict(id="j2", who="speed", request="x", kind="job"), "speed"),
                          (dict(id="j3", who="editor", request="x"), "editor"), (dict(id="j4", who="speed", request="x"), "speed"),
                          (dict(id="j5", who="resources", request="x"), "resources")):   # the end estimate, flags and cards need the Lab's tools
            with self.subTest(cid=cid, kind=item.get("kind")):
                self.assertEqual(server.rule_cmd(item, reg[cid])[0], "claude")
                self.assertTrue(server.rule_notes(item, reg[cid]))


if __name__ == "__main__":
    unittest.main()
