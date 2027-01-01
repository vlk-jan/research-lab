"""Tests of the calls that can run on Claude instead of Codex: the Herald (her family in cast.json), and the reading
check for flags and the second derivation of equations (second_model in lab.json).

    python3 -m unittest discover -s tests        (from the top of the app; no server, no model is called)

Small scripts named `claude` and `codex` stand in for the two command lines, in a folder that is put first on PATH.
Each writes down how it was called, and answers with the file named in STUB_ANSWER.
"""
import atexit
import contextlib
import io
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
TMP = tempfile.mkdtemp(prefix="lab-test-second-")
atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one may use a Lab made here
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cards  # noqa: E402
import cast  # noqa: E402
import chatelaine  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

BIN = os.path.join(TMP, "bin")
CALLS, ANSWER = os.path.join(TMP, "calls.jsonl"), os.path.join(TMP, "answer")
STUB = f"""#!{sys.executable}
import json, os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
if args[:2] == ["login", "status"]:
    sys.exit(0)
text = sys.stdin.read() if name == "claude" or args[-1] == "-" else args[-1]
if "--settings" in args:   # the guard's hook: the session starts, as in Claude Code
    import subprocess
    subprocess.run(json.load(open(args[args.index("--settings") + 1]))["hooks"]["SessionStart"][0]["hooks"][0]["command"], shell=True, input='{{"hook_event_name": "SessionStart"}}', text=True)
with open({CALLS!r}, "a") as f:
    f.write(json.dumps(dict(name=name, args=args, cwd=os.getcwd(), files=os.listdir("."), prompt=text, nested="CLAUDECODE" in os.environ, lab_dir="LAB_DIR" in os.environ, pwd=os.environ.get("PWD"), key="METACENTRUM_API_KEY" in os.environ)) + "\\n")
answer = open({ANSWER!r}).read()
if name == "codex":
    open(args[args.index("-o") + 1], "w").write(answer)
else:
    print(answer)
"""


def answer(obj=None, **more):
    """What the stand-in for claude prints: the JSON of `claude -p --output-format json`."""
    ev = dict(type="result", is_error=False, result=json.dumps(obj), modelUsage={"claude-test": dict(inputTokens=10, cacheReadInputTokens=5, cacheCreationInputTokens=1, outputTokens=7)})
    if obj is not None:
        ev["structured_output"] = obj
    ev.update(more)
    write(json.dumps(ev))


def write(text):
    with open(ANSWER, "w", encoding="utf-8") as f:
        f.write(text)


def calls():
    return [json.loads(ln) for ln in open(CALLS, encoding="utf-8")] if os.path.exists(CALLS) else []


def second(value):
    raw = json.load(open(project.CONFIG, encoding="utf-8"))
    raw.pop("second_model", None)
    if value is not None:
        raw["second_model"] = value
    cast.write_atomic(project.CONFIG, json.dumps(raw))
    project._CACHE["mtime"] = None


def private(value):
    raw = json.load(open(project.CONFIG, encoding="utf-8"))
    raw["private"] = value
    cast.write_atomic(project.CONFIG, json.dumps(raw))
    project._CACHE["mtime"] = None


def private_words(value):
    raw = json.load(open(project.CONFIG, encoding="utf-8"))
    cast.write_atomic(project.CONFIG, json.dumps(dict(raw, private_words=value)))
    project._CACHE["mtime"] = None


def herald(family, cid="herald", **settings):
    data = json.load(open(cast.REGISTRY, encoding="utf-8"))
    for c in data["cast"]:
        if c["id"] == cid:
            c["family"] = family
            if family is None:
                c.pop("family")
            c["settings"] = dict(c["settings"], **settings)
    cast.write_atomic(cast.REGISTRY, json.dumps(data))


def fallback(cid, family):
    data = json.load(open(cast.REGISTRY, encoding="utf-8"))
    for c in data["cast"]:
        if c["id"] == cid:
            c["fallback"] = family
    cast.write_atomic(cast.REGISTRY, json.dumps(data))


class Base(unittest.TestCase):
    def setUp(self):
        # A briefing in the shared project redirects later dashboard tests.
        briefings = tempfile.TemporaryDirectory(dir=project.STATE)
        self.addCleanup(briefings.cleanup)
        directory = mock.patch.object(chatelaine, "BRIEF_DIR", briefings.name)
        directory.start(); self.addCleanup(directory.stop)
        self.kept = {p: open(p, encoding="utf-8").read() for p in (project.CONFIG, cast.REGISTRY)}
        pauses = os.path.join(server.STATE, server.usage_resume.STATE_FILE)   # a limit said here pauses the provider for no other test
        self.addCleanup(lambda: os.path.exists(pauses) and os.remove(pauses))
        shutil.rmtree(BIN, ignore_errors=True); os.makedirs(BIN)
        for name in ("claude", "codex"):
            p = os.path.join(BIN, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write(STUB)
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        for p in (CALLS, ANSWER, server.HERALD_FILE, cast.log_path("herald"), cast.log_path("proof")):
            if os.path.exists(p):
                os.remove(p)
        path = mock.patch.dict(os.environ, {"PATH": BIN + os.pathsep + "/usr/bin" + os.pathsep + "/bin", "CLAUDECODE": "1", "HOME": os.path.join(TMP, "home")})   # a Writer started here reads no real settings file
        path.start(); self.addCleanup(path.stop)
        cast._CODEX.update(t=0, problem=None)
        server.HERALD_TRIES.clear(); server.HERALD_RUN["told"] = False

    def tearDown(self):
        for p, text in self.kept.items():
            cast.write_atomic(p, text)
        project._CACHE["mtime"] = None
        cast._CODEX.update(t=0, problem=None)

    def linked_out(self, full):
        """full put in as a link to a file beside the project; the file it was is back afterwards."""
        out = tempfile.mkdtemp(prefix="outside-", dir=os.path.dirname(project.ROOT)); self.addCleanup(shutil.rmtree, out, True)
        with open(os.path.join(out, "secret.md"), "w", encoding="utf-8") as f:
            f.write("OUTSIDE-SECRET-WORDS\n")
        if os.path.exists(full):
            os.replace(full, full + ".kept"); self.addCleanup(os.replace, full + ".kept", full)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        os.symlink(os.path.join(out, "secret.md"), full); self.addCleanup(os.remove, full)

    def without(self, name):
        os.remove(os.path.join(BIN, name))
        p = mock.patch.object(cast.shutil, "which", lambda n, *a, **k: None if n == name else os.path.join(BIN, n))
        p.start(); self.addCleanup(p.stop)
        os.environ["PATH"] = BIN


class Herald(Base):
    def setUp(self):
        super().setUp()
        now = time.time()
        self.msgs = [dict(name=n, who="worker", started=now + i, ended=now + i, status="done", say=f"message {n}") for i, n in enumerate(("one", "two", "three"))]
        self.keys = [server.item_key(w) for w in self.msgs]
        for name, value in (("news_today", []), ("work_file", self.msgs)):
            p = mock.patch.object(server, name, lambda value=value: value)
            p.start(); self.addCleanup(p.stop)

    def item(self, k, **kw):
        return dict(dict(key=self.keys[k], importance="later", headline="H", text="T", needs_you=False), **kw)

    def test_valid_items_are_kept_and_the_others_passed_on(self):
        herald("claude", model="claude-some-model", effort="low")
        bad = self.item(1, importance="urgent")
        answer(dict(items=[self.item(0, importance="now"), bad]))   # the second is not valid, the third is missing
        server.herald_once()
        d = server.herald_load()
        self.assertEqual(list(d), [self.keys[0]])
        self.assertEqual((d[self.keys[0]]["importance"], d[self.keys[0]]["headline"]), ("now", "H"))
        server.herald_once()   # asked once more, then passed on as they are
        d = server.herald_load()
        self.assertEqual(set(d), set(self.keys))
        for k in self.keys[1:]:
            self.assertTrue(d[k]["unjudged"])
        self.assertEqual(d[self.keys[1]]["text"], "message two")
        c = calls()[0]
        self.assertEqual((c["name"], c["cwd"], c["nested"]), ("claude", project.ROOT, False))
        a = c["args"]
        self.assertEqual((a[a.index("--model") + 1], a[a.index("--effort") + 1], a[a.index("--tools") + 1], a[a.index("--permission-mode") + 1]), ("claude-some-model", "low", "Read,Grep,Glob", "dontAsk"))
        self.assertIn("--no-session-persistence", a)
        self.assertIn("message one", c["prompt"])
        rec = cast.log_read("herald")[0]
        self.assertEqual((rec["model"], rec["tokens_in"], rec["tokens_out"], rec["status"]), ("claude-test", 16, 7, "done"))
        self.assertFalse(any(x["name"] == "codex" for x in calls()))

    def test_a_page_of_what_matters_linked_out_is_not_sent(self):
        self.linked_out(os.path.join(project.PAGES, "guide", "what-matters.md"))
        herald("claude")
        answer(dict(items=[self.item(k) for k in range(3)]))
        server.herald_once()
        self.assertIn("message one", calls()[0]["prompt"])
        self.assertNotIn("OUTSIDE-SECRET", calls()[0]["prompt"])

    def test_the_briefing_sends_no_page_linked_out(self):
        for rel in ("what-matters.md", os.path.join("briefs", "herald.md")):
            self.linked_out(os.path.join(project.PAGES, "guide", rel))
        herald("claude")
        answer(result="## Today\n\nNothing waits.")
        with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None):
            path, by = chatelaine.write_briefing()
        os.remove(path)
        self.assertEqual(by, "herald")
        self.assertNotIn("OUTSIDE-SECRET", calls()[0]["prompt"])

    def test_default_model(self):
        herald("claude", model="")
        answer(dict(items=[self.item(k) for k in range(3)]))
        server.herald_once()
        a = calls()[0]["args"]
        self.assertEqual(a[a.index("--model") + 1], "claude-opus-5-6")

    def test_an_answer_that_is_not_json_or_an_error_loses_nothing(self):
        herald("claude")
        for text in ("no JSON here", json.dumps(dict(type="result", is_error=True, result="usage limit reached"))):
            write(text)
            server.herald_once()
        d = server.herald_load()
        self.assertEqual(set(d), set(self.keys))
        self.assertTrue(all(x["unjudged"] for x in d.values()))
        self.assertIn("usage limit reached", cast.log_read("herald")[-1]["result"])

    def test_an_error_of_her_provider_is_told_once_and_a_limit_pauses_it(self):
        def news():
            return [c.args[1] for c in add.call_args_list]
        with mock.patch.object(server, "news_add") as add:
            herald("chatgpt")
            fallback("herald", None)
            cast._CODEX.update(t=time.time(), problem=None)
            failed = subprocess.CompletedProcess([], 1, json.dumps(dict(type="turn.failed", error=dict(message="You've hit your usage limit. Try again in 2 hours."))), "")
            with mock.patch.object(cast, "provider_text", return_value=failed):
                server.herald_once()
                server.HERALD_TRIES.clear()
                server.herald_once()
            self.assertEqual(len(news()), 1)
            self.assertIn("usage limit", news()[0])
            self.assertEqual(list(server.usage_resume.active(server.STATE)), ["chatgpt"])
            self.assertIn("usage limit", cast.log_read("herald")[-1]["result"])
            herald("claude")
            answer(dict(items=[self.item(0)]))
            server.HERALD_TRIES.clear()
            server.herald_once()   # she answers: the next outage is told again
            with mock.patch.object(cast, "claude_json", side_effect=subprocess.TimeoutExpired(["claude", "SECRET usage limit"], 300)):
                server.HERALD_TRIES.clear()
                server.herald_once()
            self.assertEqual(len(news()), 2)
            self.assertNotIn("SECRET", news()[1])
            self.assertEqual(list(server.usage_resume.active(server.STATE)), ["chatgpt"])

    def test_without_claude_all_are_passed_on_at_once(self):
        herald("claude")
        self.without("claude")
        server.herald_once()
        d = server.herald_load()
        self.assertEqual(set(d), set(self.keys))
        self.assertTrue(all(x["unjudged"] for x in d.values()))
        self.assertEqual(calls(), [])

    def test_the_provider_chosen_on_her_page_judges_and_writes_the_briefing(self):
        herald("chatgpt", model="gpt-x")
        choose = lambda family: server.cast_post("herald", "settings", dict(was=cast.registry()["herald"]["family"], family=family))  # noqa: E731
        self.assertTrue(choose("claude").get("ok"))
        answer(dict(items=[self.item(k) for k in range(3)]))
        server.herald_once()
        answer(result="## Today\n\nNothing waits.")
        with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None):
            path, by = chatelaine.write_briefing()
        os.remove(path)
        self.assertEqual((by, [c["name"] for c in calls()]), ("herald", ["claude", "claude"]))
        private(True)
        before = open(cast.REGISTRY, encoding="utf-8").read()
        self.assertIn("only Claude", choose("chatgpt").get("error", ""))
        self.assertEqual(open(cast.REGISTRY, encoding="utf-8").read(), before)
        private(False); private_words(["secret"])   # a list of words refuses no provider
        self.assertTrue(choose("chatgpt").get("ok"))

    def test_family_chatgpt_still_calls_codex(self):
        herald("chatgpt")
        write(json.dumps(dict(items=[self.item(k) for k in range(3)])))
        server.herald_once()
        self.assertEqual([c["name"] for c in calls()], ["codex"])
        self.assertEqual(set(server.herald_load()), set(self.keys))

    def test_an_unknown_family_sends_nothing(self):
        herald("typo")
        server.herald_once()
        self.assertEqual(calls(), [])
        d = server.herald_load()
        self.assertEqual(set(d), set(self.keys))
        self.assertTrue(all(x["unjudged"] for x in d.values()))

    def test_settings_without_a_provider_use_codex(self):
        for cid in ("owl", "writer", "herald"):
            with self.subTest(cid=cid):
                herald(None, cid=cid)
                form = server.settings_html(cast.registry()[cid])
                self.assertIn('value="chatgpt" selected', form)
                self.assertIn("default of Codex", form)
                self.assertIn("Codex does not list", server.cast_post(cid, "settings", dict(model="unknown"))["error"])

    def test_without_a_family_codex_is_called(self):
        herald(None)
        write(json.dumps(dict(items=[self.item(k) for k in range(3)])))
        server.herald_once()
        self.assertEqual([c["name"] for c in calls()], ["codex"])

    def test_the_briefing_follows_her_family(self):
        herald("claude")
        answer(result="## Today\n\nNothing waits.")
        with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None):
            path, by = chatelaine.write_briefing()
        self.assertEqual((by, [c["name"] for c in calls()]), ("herald", ["claude"]))
        self.assertIn("Nothing waits.", open(path, encoding="utf-8").read())
        self.assertNotIn("--json-schema", calls()[0]["args"])
        os.remove(path)

    def test_without_codex_the_herald_falls_back_to_claude_with_its_default_model(self):
        herald("chatgpt", model="gpt-x"); fallback("herald", "claude")
        write(json.dumps(dict(items=[self.item(k) for k in range(3)])))
        server.herald_once()
        self.assertEqual([c["name"] for c in calls()], ["codex"])   # Codex can be used: her own family
        os.remove(CALLS); os.remove(server.HERALD_FILE)
        self.without("codex"); cast._CODEX.update(t=0)   # Codex's answer is otherwise kept for a minute
        answer(dict(items=[self.item(k) for k in range(3)]))
        server.herald_once()
        a = calls()[0]["args"]
        self.assertEqual(([c["name"] for c in calls()], a[a.index("--model") + 1]), (["claude"], "claude-opus-5-6"))

    def test_a_private_project_never_falls_back_to_chatgpt(self):
        private(True)
        herald("claude"); fallback("herald", "chatgpt")
        self.without("claude")
        self.assertEqual(cast.family_now(cast.registry()["herald"])[0], "claude")   # she stays on Claude, which cannot be used
        write(json.dumps(dict(items=[self.item(k) for k in range(3)])))
        server.herald_once()
        self.assertEqual(calls(), [])
        self.assertTrue(all(x["unjudged"] for x in server.herald_load().values()))

    def nothing_starts(self, says):
        """The owl, the Herald, the Writer tool and the briefing each refuse, saying `says`, and start nothing."""
        text, error = server.ask_owl("", "", "What is this?", [])
        self.assertIsNone(text); self.assertIn(says, error)
        server.herald_once()
        self.assertTrue(all(x["unjudged"] for x in server.herald_load().values()))
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet"], capture_output=True, text=True, env=dict(os.environ, LAB_DIR=project.LAB))
        self.assertNotEqual(r.returncode, 0); self.assertIn(says, r.stderr)
        with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None), mock.patch.object(chatelaine, "briefing_plain", lambda f, why: why):
            path, by = chatelaine.write_briefing()
        self.assertEqual(by, "plain"); self.assertIn(says, open(path, encoding="utf-8").read())
        self.assertEqual(calls(), [])
        os.remove(server.HERALD_FILE)

    def test_a_family_that_is_not_a_name_is_refused_and_not_taken_as_chatgpt(self):
        for bad in (False, 0, [], {}):
            for cid in ("herald", "owl", "writer"):
                herald(bad, cid=cid)
            self.nothing_starts(repr(bad))

    def test_a_cast_json_that_cannot_be_read_sends_nothing(self):
        write(json.dumps(dict(items=[])))
        cast.write_atomic(cast.REGISTRY, "{ not json")
        self.nothing_starts("cast.json")
        for by in ("opus", "chatgpt"):
            r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet", "--by", by], capture_output=True, text=True, env=dict(os.environ, LAB_DIR=project.LAB))
            self.assertNotEqual(r.returncode, 0); self.assertIn("cast.json", r.stderr)
        self.assertEqual(calls(), [])

    def test_the_family_is_read_once_for_a_call(self):
        first, then = ("chatgpt", dict(model="gpt-first")), ("claude", dict(model="claude-then"))
        write(json.dumps(dict(items=[self.item(k) for k in range(3)])))
        with mock.patch.object(cast, "family_now", side_effect=[first] + [then] * 9):
            server.herald_once()
        with mock.patch.object(cast, "family_now", side_effect=[first] + [then] * 9):
            server.ask_owl("", "", "What is this?", [])
        self.assertEqual([c["name"] for c in calls()], ["codex", "codex"])
        for c in calls():
            self.assertEqual(c["args"][c["args"].index("-m") + 1], "gpt-first")
        self.assertEqual((cast.log_read("herald")[-1]["model"], cast.log_read("owl")[-1]["model"]), ("gpt-first", "gpt-first"))

    def test_private_words_do_not_stop_a_fallback_to_chatgpt(self):
        herald("claude"); fallback("herald", "chatgpt")
        self.without("claude")
        for words in (["Doe"], "Doe", False, 0, None, "", {}, []):   # nor does a list that is not one: it stops web calls only
            with self.subTest(words=words):
                private_words(words)
                write(json.dumps(dict(items=[self.item(k) for k in range(3)])))
                server.herald_once()
                self.assertEqual([c["name"] for c in calls()], ["codex"])
                os.remove(server.HERALD_FILE); os.remove(CALLS)

    def test_doctor_counts_a_default_family_and_a_fallback(self):
        data = json.load(open(cast.REGISTRY, encoding="utf-8"))
        for c in data["cast"]:
            c["family"] = "claude"
        cast.write_atomic(cast.REGISTRY, json.dumps(data))
        second(dict(family="claude"))
        doctor = lambda: subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "doctor", project.LAB], capture_output=True, text=True).stdout  # noqa: E731
        self.assertIn("not used: every character", doctor())
        fallback("owl", "chatgpt")
        self.assertIn("used by The owl (only as a fallback)", doctor())
        fallback("owl", None); herald(None, cid="owl")
        self.assertIn("used by The owl", doctor())
        herald("", cid="owl")
        self.assertIn("used by The owl", doctor())
        fallback("owl", "claude"); os.remove(os.path.join(BIN, "codex"))
        self.assertIn("The owl (on its fallback, Claude", doctor())

    def test_her_page_offers_claude_models_and_saves(self):
        herald("claude", model="")
        c = cast.registry()["herald"]
        form = server.settings_html(c)
        self.assertIn('value="claude-opus-5-6"', form)
        self.assertNotIn("Codex", form[form.index("</select></label>"):] + server.model_words(c, []))   # after the provider, which names every one
        self.assertIn("claude-opus-5-6", server.model_words(c, []))
        self.assertTrue(server.cast_post("herald", "settings", dict(model="claude-haiku-5-5", effort="low")).get("ok"))
        self.assertEqual(cast.registry()["herald"]["settings"]["model"], "claude-haiku-5-5")
        self.assertEqual([c["args"] for c in calls() if c["args"] != ["debug", "models"]], [])   # the list of providers asks for names only

    def test_the_figure_of_the_cast_says_who_runs_on_what(self):
        reg = {k: dict(family="claude") for k in ("owl", "writer", "herald")}
        fig = server.diagram(reg)
        self.assertNotIn("ChatGPT", fig); self.assertNotIn("_CLS", fig); self.assertNotIn("_RX", fig)
        reg["herald"]["family"] = "chatgpt"
        self.assertIn("Round boxes run through Codex", server.diagram(reg))
        self.assertEqual(server.diagram(reg).count('class="gpt"'), 1)

    def test_metacentrum_runs_codex_with_its_provider_and_key(self):
        herald("metacentrum"); os.environ["METACENTRUM_API_KEY"] = "k"
        write(json.dumps(dict(items=[self.item(k) for k in range(3)])))
        server.herald_once()
        c = calls()[0]
        self.assertEqual((c["name"], c["key"]), ("codex", True))
        self.assertIn('model_provider="metacentrum"', c["args"])
        self.assertTrue(server.cast_client()["herald"]["gpt"])
        reg = {k: dict(family="claude") for k in ("owl", "writer")}; reg["herald"] = dict(family="metacentrum")
        self.assertEqual(server.diagram(reg).count('class="gpt"'), 1)

    def test_metacentrum_without_the_key_passes_items_on_unjudged(self):
        herald("metacentrum"); fallback("herald", None); os.environ.pop("METACENTRUM_API_KEY", None)
        server.herald_once()
        self.assertEqual(calls(), [])
        self.assertEqual(set(server.herald_load()), set(self.keys))
        self.assertTrue(all(x["unjudged"] for x in server.herald_load().values()))
        self.assertIn("METACENTRUM_API_KEY", cast.family_problem("metacentrum"))

    def test_a_fallback_to_metacentrum_gets_the_provider(self):
        herald("claude"); fallback("herald", "metacentrum"); os.environ["METACENTRUM_API_KEY"] = "k"
        self.without("claude")
        write(json.dumps(dict(items=[self.item(k) for k in range(3)])))
        server.herald_once()
        self.assertEqual([c["name"] for c in calls()], ["codex"])
        self.assertIn('model_provider="metacentrum"', calls()[0]["args"])

    def test_private_words_do_not_stop_a_fallback_to_metacentrum(self):
        herald("claude"); fallback("herald", "metacentrum"); os.environ["METACENTRUM_API_KEY"] = "k"
        self.without("claude"); private_words(["Doe"])
        write(json.dumps(dict(items=[self.item(k) for k in range(3)])))
        server.herald_once()
        self.assertEqual([c["name"] for c in calls()], ["codex"])
        self.assertIn('model_provider="metacentrum"', calls()[0]["args"])
        self.assertFalse(any(x.get("unjudged") for x in server.herald_load().values()))

    def test_the_page_names_the_family_that_runs(self):
        herald("chatgpt", model="gpt-x"); fallback("herald", "claude"); private_words(["Doe"])
        now = server.model_now(cast.registry()["herald"])
        self.assertEqual((now["family"], now["model"], bool(now["fallback"])), ("chatgpt", "gpt-x", False))
        self.assertIn("ChatGPT, through the Codex command line: gpt-x", server.model_words(cast.registry()["herald"], []))
        self.assertNotIn("privacy settings", server.settings_html(cast.registry()["herald"]))
        if os.path.exists(CALLS): os.remove(CALLS)
        private(True)
        now = server.model_now(cast.registry()["herald"])
        self.assertEqual((now["family"], now["fallback"], calls()), ("claude", True, []))
        fallback("herald", None)   # none named: Claude all the same
        now = server.model_now(cast.registry()["herald"])
        self.assertEqual((now["family"], now["fallback"], calls()), ("claude", True, []))
        self.assertIn("Claude, through the claude command line: claude-opus-5-6", server.model_words(cast.registry()["herald"], []))

    def test_with_private_words_every_call_goes_to_the_family_that_was_set(self):
        raw = json.load(open(project.CONFIG, encoding="utf-8")); os.environ["METACENTRUM_API_KEY"] = "k"
        for words in (["Doe"], "Doe"):   # a list that is not one stops web calls only
            for family in ("chatgpt", "metacentrum"):
                with self.subTest(words=words, family=family):
                    cast.write_atomic(project.CONFIG, json.dumps(dict(raw, private_words=words, second_model=dict(family=family, fallback="claude")))); project._CACHE["mtime"] = None
                    for cid in ("herald", "owl", "writer"):
                        herald(family, cid=cid, model="gpt-x"); fallback(cid, "claude")
                    write(json.dumps(dict(items=[self.item(k) for k in range(3)])))
                    server.herald_once()
                    self.assertFalse(any(x.get("unjudged") for x in server.herald_load().values())); os.remove(server.HERALD_FILE)
                    write("The text of Doe.")
                    self.assertEqual(server.ask_owl("", "", "What did Doe do?", []), ("The text of Doe.", None))
                    r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet"], capture_output=True, text=True, env=dict(os.environ, LAB_DIR=project.LAB))
                    self.assertEqual((r.returncode, r.stdout.strip()), (0, "The text of Doe."), r.stderr)
                    with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None):
                        self.assertEqual(chatelaine.write_briefing()[1], "herald")
                    write(json.dumps(dict(applies=[])))
                    self.assertIsNone(server.second_json("Q", cards.SCHEMA, "low", cast.second_model())[3])
                    self.assertEqual([(c["name"], 'model_provider="metacentrum"' in c["args"]) for c in calls()], [("codex", family == "metacentrum")] * 5)
                    os.remove(CALLS)

    def test_with_private_words_codex_runs_without_its_own_web_search(self):
        import engines
        os.environ["METACENTRUM_API_KEY"] = "k"
        for words, off in (([], False), (["Doe"], True), ("Doe", True)):   # a list that is not one may have held words
            private_words(words)
            for family in ("chatgpt", "metacentrum"):
                with self.subTest(words=words, family=family):
                    herald(family)
                    args = cast.codex_args("herald")
                    self.assertEqual([a for k, a in zip(args, args[1:]) if k == "-c" and "web_search" in a], ['web_search="disabled"'] * off)
                    write(json.dumps(dict(applies=[])))
                    engines.run_json("Q", cards.SCHEMA, "low", dict(family=family, model=""))
                    args = calls()[-1]["args"]
                    self.assertEqual([a for k, a in zip(args, args[1:]) if k == "-c" and "web_search" in a], ['web_search="disabled"'] * off)

    def test_private_words_stop_a_web_search_and_not_a_provider(self):
        import guard
        for words, query, got in ((["Doe"], "the work of Doe", "refuse"), (["Doe"], "optimal transport", "allow"), ("Doe", "optimal transport", "refuse")):   # with a list that is not one no web call passes
            with self.subTest(words=words, query=query):
                private_words(words)
                self.assertEqual(guard.web(dict(query=query), project.ROOT, project.LABREL)[0], got)
                self.assertEqual([cast.forbidden(f) for f in cast.FAMILIES], [None] * len(cast.FAMILIES))

    def test_a_forbidden_family_without_a_fallback_runs_on_claude_and_never_on_codex(self):
        raw = json.load(open(project.CONFIG, encoding="utf-8")); os.environ["METACENTRUM_API_KEY"] = "k"
        judged = dict(items=[self.item(k) for k in range(3)])
        for more in (dict(private=True), dict(private=True, private_words=["Doe"])):
            for family, fb in (("chatgpt", None), ("metacentrum", None), (None, None), ("chatgpt", "metacentrum")):   # the last names one that is forbidden too
                with self.subTest(more=more, family=family, fallback=fb):
                    cast.write_atomic(project.CONFIG, json.dumps(dict(raw, **more, second_model=dict({"family": family or "chatgpt"}, **({"fallback": fb} if fb else {}))))); project._CACHE["mtime"] = None
                    for cid in ("herald", "owl", "writer"):
                        herald(family, cid=cid, model="gpt-x"); fallback(cid, fb)
                    answer(judged)
                    server.herald_once()
                    self.assertFalse(any(x.get("unjudged") for x in server.herald_load().values())); os.remove(server.HERALD_FILE)
                    answer(None, result="Text.")
                    self.assertEqual(server.ask_owl("", "", "What is this?", []), ("Text.", None))
                    r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet"], capture_output=True, text=True, env=dict(os.environ, LAB_DIR=project.LAB))
                    self.assertEqual((r.returncode, r.stdout.strip()), (0, "Text."), r.stderr)
                    with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None):
                        self.assertEqual(chatelaine.write_briefing()[1], "herald")
                    second_now = cast.second_model()   # the reading check and the second derivation
                    answer(dict(applies=[]))
                    self.assertIsNone(server.second_json("Q", cards.SCHEMA, "low", second_now)[3])
                    self.assertEqual([(c["name"], "gpt-x" in c["args"]) for c in calls()], [("claude", False)] * 5)
                    os.remove(CALLS)

    def test_private_images_and_a_broken_entry_still_refuse(self):
        private(True)
        for bad in ("typo", False):
            self.assertEqual(cast.family_now(dict(id="owl", family="chatgpt", fallback=bad))[0], "claude")
            self.assertEqual(cast.family_now(dict(id="owl", family=bad))[0], bad)
        self.assertEqual(cast.family_now(dict(id="owl", family="typo", fallback="claude"))[0], "typo")   # an unknown family is not one the settings forbid: its fallback does not hide it
        with mock.patch.dict(cast.project.config(), private_images=True):
            self.assertEqual(cast.family_now(dict(id="owl", family="chatgpt"))[0], "chatgpt")
            self.assertEqual(cast.family_problem("claude"), project.IMAGES)

    def test_without_claude_the_refusal_names_claude_and_not_the_forbidden_family(self):
        self.without("claude"); private(True)
        herald("chatgpt", cid="owl"); fallback("owl", None); second(dict(family="chatgpt"))
        self.assertIn("claude command line is not installed", server.ask_owl("", "", "What is this?", [])[1])
        self.assertEqual(cast.second_model()["family"], "claude")
        self.assertEqual(calls(), [])

    def test_in_a_private_project_no_page_asks_codex_for_its_models(self):
        private(True)
        server.CODEX_MODELS.update(t=0); self.addCleanup(server.CODEX_MODELS.update, t=0, items=[])
        for cid in ("herald", "owl", "writer"):
            herald("chatgpt", cid=cid, model="gpt-stored")
            self.assertIn("runs on Claude with its default model", server.settings_html(cast.registry()[cid]))
            self.assertIn("error", server.cast_post(cid, "settings", dict(model="gpt-new", effort="low")))
            self.assertTrue(server.cast_post(cid, "settings", dict(model="gpt-stored", effort="low")).get("ok"))
        self.assertEqual(calls(), [])

    def test_private_images_are_said_as_they_are(self):
        raw = json.load(open(project.CONFIG, encoding="utf-8"))
        cast.write_atomic(project.CONFIG, json.dumps(dict(raw, private_images=True))); project._CACHE["mtime"] = None
        herald("chatgpt")
        said = server.settings_html(cast.registry()["herald"])
        self.assertIn("calls no model for it", said); self.assertNotIn("runs on Claude", said)
        out = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "doctor", project.LAB], capture_output=True, text=True).stdout
        self.assertIn("calls no model for it", out); self.assertNotIn("private_words", out); self.assertNotIn("only Claude is used", out)

    def test_a_reviewer_on_chatgpt_is_not_moved_to_claude(self):
        import engines
        private(True)
        cmd = engines.rule_cmd(dict(id="r1"), dict(id="skeptic", kind="reviewer", family="chatgpt"))
        self.assertEqual(cmd[2:4], ["chatgpt", "skeptic"])   # engine_run asks family_problem, which refuses it
        self.assertIn("This project is private", cast.family_problem("chatgpt"))
        r = dict(cast.registry()["skeptic"], family="chatgpt")
        self.assertIn("ChatGPT, through the Codex command line", server.model_words(r, []))
        self.assertIn("is not called while it is on this provider", server.settings_html(r))

    def test_doctor_checks_codex_also_with_private_words(self):
        private_words(["Doe"]); herald("metacentrum")
        out = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "doctor", project.LAB], capture_output=True, text=True).stdout
        self.assertIn("signed in; used by", out); self.assertIn("METACENTRUM_API_KEY", out); self.assertNotIn("private_words", out)

    def test_settings_without_their_family_are_refused(self):
        with self.assertRaises(ValueError):   # the provider would be lost and the text go to OpenAI
            cast.codex_args("herald", s={})
        self.assertIn('model_provider="metacentrum"', cast.codex_args("herald", s={}, family="metacentrum"))
        self.assertNotIn('model_provider="metacentrum"', cast.codex_args("herald", s={}, family="chatgpt"))

    def test_a_private_project_sends_nothing_to_metacentrum(self):
        private(True); os.environ["METACENTRUM_API_KEY"] = "k"
        herald("metacentrum"); fallback("herald", None); answer(dict(items=[self.item(k) for k in range(3)]))
        server.herald_once()
        herald("claude"); fallback("herald", "metacentrum"); self.without("claude"); os.remove(server.HERALD_FILE)
        server.herald_once()
        self.assertEqual([c["name"] for c in calls()], ["claude"])   # hers when she was on MetaCentrum
        self.assertEqual(set(server.herald_load()), set(self.keys))
        self.assertTrue(all(x["unjudged"] for x in server.herald_load().values()))

    def test_a_private_project_sends_nothing_to_codex(self):
        private(True)
        for cid in ("herald", "owl"):
            herald("chatgpt", cid=cid); fallback(cid, None)
        answer(dict(items=[self.item(k) for k in range(3)]))
        server.herald_once()
        d = server.herald_load()
        self.assertEqual(set(d), set(self.keys)); self.assertFalse(any(x.get("unjudged") for x in d.values()))
        answer(None, result="It loops.")
        self.assertEqual(server.ask_owl("", "", "What is this?", [])[0], "It loops.")
        self.assertEqual([c["name"] for c in calls()], ["claude", "claude"]); os.remove(CALLS)
        server.CODEX_MODELS.update(t=0)
        self.assertEqual(server.codex_models(), [])
        herald("chatgpt", model="gpt-stored")   # the stored model is saved again although Codex was not asked for its list
        self.assertTrue(server.cast_post("herald", "settings", dict(model="gpt-stored", effort="low")).get("ok"))
        self.assertIn("runs on Claude with its default model", server.settings_html(cast.registry()["herald"]))
        self.assertEqual(calls(), [])
        herald("metacentrum", cid="owl")
        r = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "doctor", project.LAB], capture_output=True, text=True)
        self.assertIn("not used: this project is private", r.stdout); self.assertNotIn("used by", r.stdout); self.assertNotIn("METACENTRUM_API_KEY", r.stdout)
        self.assertNotIn("codex", [c["name"] for c in calls()])


class Unknown(Base):
    def test_the_owl_refuses(self):
        herald("typo", cid="owl")
        text, error = server.ask_owl("", "", "What is this?", [])
        self.assertIsNone(text)
        self.assertIn("typo", error)
        self.assertEqual(calls(), [])

    def test_the_writer_refuses(self):
        herald("gemini", cid="writer")
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet"], capture_output=True, text=True,
                           env=dict(os.environ, LAB_DIR=project.LAB))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("gemini", r.stderr); self.assertIn("Nothing was written", r.stderr)
        self.assertEqual(calls(), [])

    def test_the_writer_refuses_chatgpt_in_a_private_project(self):
        private(True)
        herald("claude", cid="writer")
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet", "--by", "chatgpt"], capture_output=True, text=True,
                           env=dict(os.environ, LAB_DIR=project.LAB))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("private", r.stderr)
        self.assertEqual(calls(), [])

    def test_lab_check_names_it(self):
        herald("typo")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            bad = server.check()
        self.assertGreaterEqual(bad, 1)
        self.assertEqual(len([ln for ln in out.getvalue().splitlines() if "herald" in ln and "'typo'" in ln]), 1)

    def test_lab_check_names_a_bad_fallback(self):
        fallback("herald", "typo"); fallback("owl", "chatgpt"); herald("chatgpt", cid="owl")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            server.check()
        self.assertEqual(len([ln for ln in out.getvalue().splitlines() if "fallback" in ln and ("herald" in ln or "owl" in ln)]), 2)

    def test_a_family_the_runner_does_not_support_is_not_offered(self):
        server.CODEX_MODELS.update(t=time.time(), items=["gpt-new"]); self.addCleanup(server.CODEX_MODELS.update, t=0, items=[])

        def said():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                server.check()
            return [ln for ln in out.getvalue().splitlines() if "no effect" in ln]
        herald("chatgpt", cid="main", model="")
        c = cast.registry()["main"]
        form = server.settings_html(c)
        self.assertIn('name="permission_mode"', form); self.assertIn('data-was="chatgpt"', form)
        self.assertNotIn("default of Codex", form); self.assertIn("has no effect", form)
        self.assertNotIn("Codex", server.model_words(c, []))
        self.assertIn("error", server.cast_post("main", "settings", dict(was="chatgpt", model="gpt-new")))
        self.assertTrue(server.cast_post("main", "settings", dict(was="chatgpt", model="opus")).get("ok"))
        self.assertEqual((cast.registry()["main"]["family"], cast.registry()["main"]["settings"]["model"]), ("chatgpt", "opus"))
        self.assertEqual([ln.startswith("NOTE ") and "main: family 'chatgpt'" in ln for ln in said()], [True])
        herald(None, cid="main")
        self.assertNotIn("no effect", server.settings_html(cast.registry()["main"]))
        self.assertEqual(said(), [])
        herald("chatgpt", cid="maintainability")
        form = server.settings_html(cast.registry()["maintainability"])
        self.assertIn("default of Codex", form); self.assertNotIn("no effect", form)
        self.assertTrue(server.cast_post("maintainability", "settings", dict(model="gpt-new", effort="low")).get("ok"))
        self.assertEqual(said(), [])
        herald("chatgpt", cid="skeptic")   # an advisor whose rule runs alone follow the family
        self.assertIn("run on Claude", server.settings_html(cast.registry()["skeptic"]))

    def test_lab_check_knows_metacentrum(self):
        herald("metacentrum"); fallback("herald", "chatgpt")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            server.check()
        self.assertNotIn("herald", out.getvalue())


class ReadingCase(Base):
    FLAGS = [dict(id="fam-1", what="a slow loop", recognize="a loop over all cases")]

    def setUp(self):
        super().setUp()
        self.script = os.path.join(project.ROOT, "second_model_script.py")
        with open(self.script, "w", encoding="utf-8") as f:
            f.write("for case in cases:\n    run(case)\n")
        self.addCleanup(os.remove, self.script)

    def read(self):
        return cards.by_reading("second_model_script.py", self.FLAGS)


class Reading(ReadingCase):
    def test_on_claude(self):
        second(dict(family="claude"))
        answer(dict(applies=[dict(id="fam-1", why="line 1  loops"), dict(id="other", why="x"), dict(id="fam-1")]))
        self.assertEqual(self.read(), ({"fam-1": "line 1 loops"}, None))
        c = calls()[0]; a = c["args"]
        self.assertEqual((c["name"], a[a.index("--model") + 1], a[a.index("--effort") + 1], a[a.index("--tools") + 1]), ("claude", "claude-opus-5-6", "low", ""))
        self.assertEqual(c["files"], [])
        self.assertIn("run(case)", c["prompt"])

    def test_failures_are_said_in_the_note(self):
        second(dict(family="claude"))
        write("nothing")
        got, note = self.read()
        self.assertEqual(got, {}); self.assertIn("gave no answer", note)
        answer(dict(wrong=1))
        got, note = self.read()
        self.assertEqual(got, {}); self.assertIn("form", note)
        self.without("claude")
        got, note = self.read()
        self.assertEqual(got, {}); self.assertIn("left out: The claude command line is not installed", note)

    def test_without_the_key_codex_is_called(self):
        second(None)
        write(json.dumps(dict(applies=[dict(id="fam-1", why="it loops")])))
        self.assertEqual(self.read(), ({"fam-1": "it loops"}, None))
        self.assertEqual([c["name"] for c in calls()], ["codex"])
        self.assertNotIn("-m", calls()[0]["args"])

    def test_on_metacentrum(self):
        second(dict(family="metacentrum")); os.environ["METACENTRUM_API_KEY"] = "k"
        write(json.dumps(dict(applies=[dict(id="fam-1", why="it loops")])))
        self.assertEqual(self.read(), ({"fam-1": "it loops"}, None))
        self.assertIn('model_provider="metacentrum"', calls()[0]["args"])
        private(True); answer(dict(applies=[]))
        self.assertEqual(self.read(), ({}, None)); self.assertEqual([c["name"] for c in calls()], ["codex", "claude"])

    def test_with_private_words_the_family_that_was_set_reads(self):
        private_words(["Doe"]); os.environ["METACENTRUM_API_KEY"] = "k"
        write(json.dumps(dict(applies=[dict(id="fam-1", why="it loops")])))
        for family in ("chatgpt", "metacentrum"):
            for more in ({}, dict(fallback="claude")):
                second(dict(more, family=family))
                self.assertEqual(self.read(), ({"fam-1": "it loops"}, None))
        self.assertEqual([c["name"] for c in calls()], ["codex"] * 4)

    def test_a_private_project_reads_with_claude_only(self):
        private(True); answer(dict(applies=[dict(id="fam-1", why="it loops")]))
        for value in (None, "claude"):   # absent, and not valid: both mean ChatGPT
            second(value)
            self.assertEqual(self.read(), ({"fam-1": "it loops"}, None))
        self.assertEqual([c["name"] for c in calls()], ["claude", "claude"])

    def test_a_lab_json_that_cannot_be_read_counts_as_private(self):
        private(True); second(None)
        kept = project.CONFIG + ".kept"
        for spoil, mend in ((lambda: os.rename(project.CONFIG, kept), lambda: os.rename(kept, project.CONFIG)),   # renamed away
                            (lambda: os.chmod(project.CONFIG, 0), lambda: os.chmod(project.CONFIG, 0o644)),          # not readable
                            (lambda: (os.rename(project.CONFIG, kept), os.mkdir(project.CONFIG)), lambda: (os.rmdir(project.CONFIG), os.rename(kept, project.CONFIG)))):   # a folder in its place
            spoil()
            try:
                project._CACHE["mtime"] = None
                got, note = self.read()
                self.assertEqual(got, {}); self.assertIn("private", note)
                self.assertTrue(project.config()["private"]); self.assertTrue(project.config()["private_images"]); self.assertIn("lab.json", project.config()["problems"][0])
            finally:
                mend()
        self.assertEqual(calls(), [])

    def test_a_rewrite_within_one_tick_is_seen(self):
        private(False); self.assertFalse(project.config()["private"])
        t = os.stat(project.CONFIG).st_mtime_ns
        raw = json.load(open(project.CONFIG, encoding="utf-8")); raw["private"] = True
        cast.write_atomic(project.CONFIG, json.dumps(raw)); os.utime(project.CONFIG, ns=(t, t))
        self.assertTrue(project.config()["private"])


class DerivationCase(Base):
    def setUp(self):
        super().setUp()
        self.file = os.path.join(project.ROOT, "second_model_report.tex")
        with open(self.file, "w", encoding="utf-8") as f:
            f.write("Let $a = 1$ and $b = a + a$. Then\n\\[ b = 2 \\]\nand the end.\n")
        self.addCleanup(os.remove, self.file)
        self.c = server.checklib.new("proof", who="proof", target="second_model_report.tex", page=None, scope="file", because="a test", report=True,
                                     equations=[dict(k=1, label="(1)", written="b = 2", derived="b = 2", agrees=True, note="")], symbols=[], second=[], rounds=[dict(closed=time.time())])

    def run_it(self):
        server.second_derivation(self.c["id"])
        return server.checklib.load(self.c["id"])


class Derivation(DerivationCase):
    def test_on_claude(self):
        second(dict(family="claude", model="claude-some-model"))
        answer(dict(derived="\\[b = 2\\]", agrees=True, reason="a + a"))
        c = self.run_it()
        self.assertEqual([(r["k"], r["derived"], r["agrees"], r["tokens_in"]) for r in c["second"]], [(1, "b = 2", True, 16)])
        self.assertEqual((c["state"], c["second_by"]), ("closed", "Claude (claude-some-model)"))
        k = calls()[0]; a = k["args"]
        self.assertEqual((k["name"], k["files"], a[a.index("--tools") + 1], a[a.index("--effort") + 1]), ("claude", [], "", "high"))
        self.assertNotIn("the end", k["prompt"])
        rec = cast.log_read("proof")[-1]
        self.assertNotIn("ChatGPT", json.dumps(rec)); self.assertIn("claude-some-model", rec["model"])
        page = server.proof_page(c["id"])
        self.assertIn("Claude (claude-some-model)", page); self.assertIn("weaker check", page); self.assertNotIn("ChatGPT", page)

    def test_a_notation_page_linked_out_is_not_sent(self):
        self.linked_out(server.NOTATION)
        second(dict(family="claude", model="claude-some-model"))
        answer(dict(derived="\\[b = 2\\]", agrees=True, reason="a + a"))
        self.assertEqual(self.run_it()["second"][0]["derived"], "b = 2")
        self.assertIn("b = a + a", calls()[0]["prompt"])
        self.assertNotIn("OUTSIDE-SECRET", calls()[0]["prompt"])

    def test_a_failure_is_said_in_words(self):
        second(dict(family="claude"))
        write(json.dumps(dict(type="result", is_error=True, result="over the limit")))
        c = self.run_it()
        self.assertEqual(c["second"][0]["error"], "Claude (claude-opus-5-6) gave no answer: over the limit")
        self.assertEqual(c["state"], "closed")

    def test_without_claude_it_is_left_out(self):
        second(dict(family="claude"))
        self.without("claude")
        c = self.run_it()
        self.assertIn("skipped: The claude command line is not installed", c["second_skipped"])

    def test_without_the_key_codex_is_called(self):
        second(None)
        write(json.dumps(dict(derived="b = 2", agrees=True, reason="r")))
        c = self.run_it()
        self.assertEqual([k["name"] for k in calls()], ["codex"])
        self.assertEqual(c["second_by"], "the ChatGPT model")
        self.assertIn("ChatGPT", cast.log_read("proof")[-1]["model"])

    def test_on_metacentrum(self):
        second(dict(family="metacentrum")); os.environ["METACENTRUM_API_KEY"] = "k"
        write(json.dumps(dict(derived="b = 2", agrees=True, reason="r")))
        c = self.run_it()
        self.assertIn('model_provider="metacentrum"', calls()[0]["args"])
        self.assertIn("MetaCentrum", c["second_by"])
        self.assertIn("MetaCentrum", cast.log_read("proof")[-1]["model"])

    def test_a_private_project_derives_with_claude_only(self):
        private(True); answer(dict(derived="b = 2", agrees=True, reason="r"))
        for value in (None, "claude"):
            second(value)
            self.c = server.checklib.new("proof", **{k: v for k, v in self.c.items() if k not in ("id", "kind", "created")})   # a fresh record for each case
            self.assertEqual(self.run_it()["second_by"], "Claude (claude-opus-5-6)")
        self.assertEqual({c["name"] for c in calls()}, {"claude"})

    def five(self):
        self.c = server.checklib.new("proof", **{k: v for k, v in self.c.items() if k not in ("id", "kind", "created")})
        server.checklib.change(self.c["id"], lambda d: d.update(equations=[dict(d["equations"][0], k=k) for k in range(1, 6)]))

    def test_a_model_changed_during_the_batch_does_not_take_its_rest(self):
        second(None)
        write(json.dumps(dict(derived="b = 2", agrees=True, reason="r")))
        self.five()
        server.checklib.change(self.c["id"], lambda d: d.update(state="second"))
        entered, gate = threading.Semaphore(0), threading.Event()
        with mock.patch.object(subprocess.Popen, "communicate", held(entered, gate)):
            t = threading.Thread(target=server.second_derivation, args=(self.c["id"],)); t.start()
            self.assertTrue(entered.acquire(timeout=5) and entered.acquire(timeout=5))
            second(dict(family="claude", model="claude-other"))
            page = server.proof_page(self.c["id"])   # the status names the model that runs, not the one set now
            self.assertIn("the ChatGPT model derives the equations again", page); self.assertNotIn("claude-other", page)
            gate.set(); t.join(10)
        c = server.checklib.load(self.c["id"])
        self.assertEqual([k["name"] for k in calls()], ["codex"] * 5)
        self.assertEqual((len(c["second"]), c["second_by"]), (5, "the ChatGPT model"))
        self.assertIn("ChatGPT", cast.log_read("proof")[-1]["model"])

    def test_the_setting_is_read_once(self):
        second(None)
        write(json.dumps(dict(derived="b = 2", agrees=True, reason="r")))
        real = cast.second_model

        def then_claude():   # the setting changes just after the batch has read it
            s = real(); second(dict(family="claude", model="claude-other"))
            return s
        with mock.patch.object(cast, "second_model", then_claude):
            c = self.run_it()
        self.assertEqual([k["name"] for k in calls()], ["codex"])
        self.assertEqual(c["second_by"], "the ChatGPT model")
        self.assertIn("ChatGPT", cast.log_read("proof")[-1]["model"])
        self.assertNotIn("claude-other", server.proof_page(c["id"]))

    def test_a_call_that_raises_still_gives_its_row(self):
        second(dict(family="claude"))
        self.five()
        n = [0]

        def flaky(*a, **k):
            n[0] += 1
            if n[0] == 1:
                raise RuntimeError("broken")
            return dict(answer=dict(derived="b = 2", agrees=True, reason="r"), error=None, model="m", tokens_in=1, tokens_out=1)
        with mock.patch.object(cast, "claude_json", flaky):
            server.second_derivation(self.c["id"])
        rows = server.checklib.load(self.c["id"])["second"]
        self.assertEqual(sorted(r["k"] for r in rows), [1, 2, 3, 4, 5])
        self.assertEqual([r["error"] for r in rows if r.get("error")], ["Claude (claude-opus-5-6) gave no answer: RuntimeError('broken')"])


def held(entered, gate):
    """Hold each started Codex request after its final privacy check."""
    real = subprocess.Popen.communicate

    def run(proc, *a, **k):
        if proc.args[:2] == ["codex", "exec"]:
            entered.release(); gate.wait(10)
        return real(proc, *a, **k)
    return run


class Engines(Base):
    def batch(self, n, **k):
        """n calls of run_json in threads, each with the setting as it was when the batch began; their results and what they raised."""
        import engines
        out, raised, s = [], [], cast.second_model()

        def one():
            try:
                out.append(engines.run_json("p", server.SECOND_SCHEMA, "low", s, **k))
            except Exception as e:  # noqa: BLE001
                raised.append(e)
        threads = [threading.Thread(target=one) for _ in range(n)]
        for t in threads:
            t.start()
        return threads, out, raised

    def test_two_at_once_and_a_project_made_private_stops_the_queued(self):
        second(None)
        write(json.dumps(dict(derived="b = 2", agrees=True, reason="r")))
        entered, gate = threading.Semaphore(0), threading.Event()
        with mock.patch.object(subprocess.Popen, "communicate", held(entered, gate)):
            threads, out, raised = self.batch(4)
            self.assertTrue(entered.acquire(timeout=5) and entered.acquire(timeout=5))
            self.assertFalse(entered.acquire(timeout=0.3))   # the other two wait for a slot
            private(True)
            gate.set()
            for t in threads:
                t.join(10)
        self.assertEqual(raised, [])
        self.assertEqual(sorted(a["answer"] is not None for a in out), [False, False, True, True])
        self.assertTrue(all("private" in a["error"] for a in out if a["answer"] is None))
        self.assertEqual([c["name"] for c in calls()], ["codex", "codex"])

    def test_a_call_that_times_out_frees_its_slot(self):
        second(None)
        p = os.path.join(BIN, "codex")
        with open(p, "w", encoding="utf-8") as f:
            f.write(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
        cast._CODEX.update(t=time.time(), problem=None)   # signed in, without asking the stand-in
        t0 = time.time()
        threads, out, raised = self.batch(3, timeout=0.5)
        for t in threads:
            t.join(10)
        self.assertEqual(raised, [])
        self.assertEqual([a["error"] for a in out], ["no answer within 0.5 seconds"] * 3)
        self.assertLess(time.time() - t0, 5)

    def test_codex_runs_in_the_empty_folder_with_the_prompt_on_standard_input(self):
        import engines
        second(None)
        write(json.dumps(dict(derived="b = 2", agrees=True, reason="r")))
        prompt = "équation ∑ " * 25000   # above 200 KB, not ASCII
        with mock.patch.dict(os.environ, {"LAB_DIR": project.LAB, "METACENTRUM_API_KEY": "k"}):
            a = engines.run_json(prompt, server.SECOND_SCHEMA, "low", cast.second_model())
            engines.run_json(prompt, server.SECOND_SCHEMA, "low", dict(family="metacentrum", model=""))
        self.assertEqual(a["answer"]["derived"], "b = 2")
        for c, key in zip(calls(), (False, True)):   # the key reaches Codex for the MetaCentrum family only
            self.assertTrue(os.path.basename(c["cwd"]).startswith("lab-second-")); self.assertEqual(c["files"], ["schema.json"])
            self.assertEqual((c["lab_dir"], c["pwd"], c["key"]), (False, None, key))
            self.assertEqual(c["prompt"], prompt); self.assertEqual(c["args"][-1], "-")
            self.assertEqual('model_provider="metacentrum"' in c["args"], key)
        self.assertEqual(len(calls()), 2)

    def test_bad_usage_does_not_hide_codex_results_or_errors(self):
        def event(count):
            return json.dumps(dict(type="turn.completed", usage=dict(input_tokens=count, output_tokens=3)))
        broken = ["[" * 2000, *(event(n) for n in (False, -1, 0.5, {}, "?", None))]
        self.assertEqual(cast.codex_usage("\n".join(broken)), (None, None))
        stream = "\n".join([event(12), *broken, event(0), '{"type":"turn.failed","message":"interrupted"}'])
        self.assertEqual(cast.codex_usage(stream), (12, 6))
        self.assertEqual(cast.codex_error(stream), "interrupted")

    def test_failed_codex_discards_valid_json_but_keeps_usage(self):
        import engines
        write(json.dumps(dict(derived="b = 2", agrees=True, reason="r")))
        with open(os.path.join(BIN, "codex"), "a") as f:
            f.write('print(json.dumps(dict(type="turn.completed", usage=dict(input_tokens=12, output_tokens=3))))\n'
                    'print(json.dumps(dict(type="turn.failed", error=dict(message="interrupted"))))\nsys.exit(1)\n')
        with mock.patch.dict(os.environ, {"METACENTRUM_API_KEY": "k"}):
            for family in ("chatgpt", "metacentrum"):
                result = engines.run_json("p", server.SECOND_SCHEMA, "low", dict(family=family, model=""))
                self.assertIsNone(result["answer"])
                self.assertEqual(result["error"], "interrupted")
                self.assertEqual((result["tokens_in"], result["tokens_out"]), (12, 3))

    def test_second_model_notice_names_only_the_selected_provider(self):
        import engines
        private_words(["Příklad"])
        write(json.dumps(dict(derived="b = 2", agrees=True, reason="r")))
        with tempfile.TemporaryDirectory(dir=project.ROOT) as state, mock.patch.object(cast, "STATE", state), mock.patch.object(server, "STATE", state), \
                mock.patch.dict(os.environ, {"METACENTRUM_API_KEY": "k"}):
            def ask(family, prompt="Priklad"):
                return engines.run_json(prompt, server.SECOND_SCHEMA, "low", dict(family=family, model=""))

            ask("chatgpt", "ordinary")
            private(True)
            self.assertTrue(ask("chatgpt")["error"])
            ask("claude")
            self.assertEqual(server.private_notices(), [])
            private(False)
            with mock.patch.object(cast, "provider_start", side_effect=OSError("could not start")):
                for family in ("chatgpt", "metacentrum"):
                    self.assertTrue(ask(family)["error"])
            self.assertEqual(server.private_notices(), [])
            for family in ("chatgpt", "metacentrum"):
                self.assertIsNone(ask(family)["error"])
            notices = server.private_notices()
            self.assertCountEqual([(n["who"], n["provider"]) for n in notices],
                                  [("second-model", "ChatGPT"), ("second-model", "MetaCentrum")])
            self.assertNotIn("priklad", str(notices).lower())
            self.assertTrue(all(os.path.getsize(os.path.join(state, n)) == 0 for n in os.listdir(state) if n.startswith("notice-")))

    def test_an_unknown_family_calls_nothing(self):
        import engines
        a = engines.run_json("p", server.SECOND_SCHEMA, "low", dict(family="typo", model=""))
        self.assertIsNone(a["answer"]); self.assertIn("typo", a["error"])
        self.assertEqual(calls(), [])

    def test_the_second_model_falls_back(self):
        second(dict(family="chatgpt", model="gpt-x", fallback="claude"))
        self.without("codex")
        self.assertEqual(cast.second_model(), dict(family="claude", model="claude-opus-5-6"))
        answer(dict(applies=[]))
        import engines
        engines.run_json("p", dict(type="object"), "low", cast.second_model())   # as its callers do: the model read once, then passed
        a = calls()[0]["args"]
        self.assertEqual(([c["name"] for c in calls()], a[a.index("--model") + 1]), (["claude"], "claude-opus-5-6"))


class Voices(Base):
    def test_agent_writer_explicit_provider(self):
        q = dict(state=project.STATE, task="Write.", quiet=True)
        with mock.patch.object(server, "writer_deny", return_value=[]):
            herald("chatgpt", cid="writer"); fallback("writer", "chatgtp")
            answer(result="A sentence.")
            self.assertEqual(server.writer_post(dict(q, by="opus"))["out"].strip(), "A sentence.")
            self.assertEqual([c["name"] for c in calls()], ["claude"])
            herald("claude", cid="writer"); fallback("writer", "chatgpt")
            self.assertIn("leave out --by", server.writer_post(dict(q, by="chatgpt"))["error"])
            write(json.dumps(dict(type="result", is_error=True, result="Usage limit reached")))
            self.assertNotEqual(server.writer_post(dict(q, by="opus"))["code"], 0)
            self.assertEqual([c["name"] for c in calls()], ["claude", "claude"])

    def test_prompt_notice_follows_the_provider_without_naming_the_word(self):
        state = tempfile.mkdtemp(dir=project.ROOT)
        self.addCleanup(shutil.rmtree, state)
        for mod in (server, cast):
            patch = mock.patch.object(mod, "STATE", state)
            patch.start(); self.addCleanup(patch.stop)
        private_words(["Příklad"])
        herald("claude", cid="owl"); answer(result="Hello.")
        server.ask_owl("", "", "PRIKLAD", [])
        self.assertEqual(server.private_notices(), [])
        herald("chatgpt", cid="owl"); write("Hello.")
        server.ask_owl("", "", "another question", [])
        with mock.patch.object(cast, "provider_start", side_effect=cast.ProviderBlocked("blocked at launch")):
            server.ask_owl("", "", "PRIKLAD", [])
            self.assertTrue(server.writer_codex("system", "PRIKLAD", "chatgpt", {}, {}, "turn")["err"])
        self.assertEqual(server.private_notices(), [])
        server.ask_owl("", "", "PRIKLAD", [])
        notice, = server.private_notices()
        self.assertEqual((notice["who"], notice["provider"]), ("owl", "ChatGPT"))
        self.assertNotIn("priklad", str(notice).lower())
        self.assertEqual([c["name"] for c in calls()], ["claude", "codex", "codex"])

    def test_writer_caller_is_known_only_by_the_server(self):
        import logbook
        herald("chatgpt", cid="writer")
        write("One line.")
        q = dict(state=project.STATE, task="Write one line.", quiet=True, origin={"LAB_SENT_BY": "you"})
        before = len(cast.log_read("writer"))
        with mock.patch.object(server, "writer_deny", return_value=[]):
            self.assertEqual(server.writer_post(q)["out"].strip(), "One line.")
            env = logbook.give("123456789abc", "job", "worker", sent_by="archmage", turn="t1")
            self.addCleanup(logbook.drop, "123456789abc")
            self.assertEqual(server.writer_post(q, env["LAB_CALLER"])["out"].strip(), "One line.")
        rows = cast.log_read("writer")[before:]
        self.assertEqual([(r["via"], r.get("sent_by"), r.get("turn")) for r in rows],
                         [("unvouched", None, None), ("job:123456789abc", "archmage", "t1")])

    def test_terminal_writer_keeps_text_without_the_lab(self):
        herald("chatgpt", cid="writer")
        write("One line.")
        before = cast.log_read("writer")
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet"], capture_output=True, text=True,
                           env=dict(os.environ, LAB_DIR=project.LAB, LAB_WRITE_DIRECT="1"))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "One line."))
        self.assertIn("log not written", r.stderr)
        self.assertEqual(cast.log_read("writer"), before)

    def test_briefing_without_a_lab_keeps_the_text(self):
        herald("chatgpt")
        write("Briefing text.")
        with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None), mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            path, by = chatelaine.write_briefing()
        self.addCleanup(os.remove, path)
        self.assertEqual(open(path, encoding="utf-8").read().strip(), "Briefing text.")
        self.assertIn("log not written", err.getvalue())
        self.assertEqual(cast.log_read("herald"), [])

    def test_agent_briefing_sends_one_row(self):
        import logbook
        herald("chatgpt")
        write("Briefing text.")
        env = logbook.give("123456789abc", "job", "worker", sent_by="archmage")
        self.addCleanup(logbook.drop, "123456789abc")
        def route(path, body, headers, at):
            self.assertEqual((path, at), ("/api/log", 12345))
            return logbook.post(body, headers["X-Lab-Caller"])
        with mock.patch.dict(os.environ, dict(env, LAB_PORT="12345")), mock.patch("ask.call", route), mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None):
            path, by = chatelaine.write_briefing()
        os.remove(path)
        self.assertEqual([r["via"] for r in cast.log_read("herald")], ["job:123456789abc"])

    def test_claude_never_gets_the_metacentrum_key(self):
        os.environ["METACENTRUM_API_KEY"] = "k"
        self.assertFalse("METACENTRUM_API_KEY" in server.child_env())   # assertNotIn would print the environment
        answer(dict(applies=[]))
        cast.claude_json("p", dict(type="object"))
        self.assertEqual((calls()[0]["name"], calls()[0]["key"]), ("claude", False))

    def test_every_voice_on_metacentrum_gets_the_provider(self):
        os.environ["METACENTRUM_API_KEY"] = "k"
        for cid in ("herald", "owl", "writer"):
            herald("metacentrum", cid=cid)
        write("One line.")
        self.assertEqual(server.ask_owl("", "", "What is this?", []), ("One line.", None))
        with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None):
            path, by = chatelaine.write_briefing()
        os.remove(path)
        r = server.writer_run(["Write one line.", "--quiet"], server.writer_env())
        self.assertEqual((by, r.returncode, r.stdout.strip()), ("herald", 0, "One line."), r.stderr)
        self.assertEqual([(c["name"], 'model_provider="metacentrum"' in c["args"], c["key"]) for c in calls()], [("codex", True, True)] * 3)
        self.assertIn("(written by metacentrum)", r.stderr)   # no model is named: the run is not called ChatGPT's
        self.assertEqual(cast.log_read("writer")[-1]["model"], "metacentrum")

    def test_codex_on_chatgpt_never_gets_the_metacentrum_key(self):
        os.environ["METACENTRUM_API_KEY"] = "k"
        for cid in ("herald", "owl", "writer"):
            herald("chatgpt", cid=cid)
        write("One line.")
        self.assertEqual(server.ask_owl("", "", "What is this?", []), ("One line.", None))
        with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None):
            path, by = chatelaine.write_briefing()
        os.remove(path)
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet"], capture_output=True, text=True,
                           env=dict(os.environ, LAB_DIR=project.LAB))
        self.assertEqual((by, r.returncode, r.stdout.strip()), ("herald", 0, "One line."), r.stderr)
        with mock.patch.object(server, "news_today", lambda: []), mock.patch.object(server, "work_file", lambda: [dict(name="one", who="worker", started=1, ended=1, status="done", say="m")]):
            server.herald_once()
        self.assertEqual([(c["name"], 'model_provider="metacentrum"' in c["args"], c["key"]) for c in calls()], [("codex", False, False)] * 4)
        self.assertIn("(written by chatgpt)", r.stderr)
        herald("claude", cid="writer")   # a Claude Writer asked to write through Codex: ChatGPT, without the key
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet", "--by", "chatgpt"], capture_output=True, text=True,
                           env=dict(os.environ, LAB_DIR=project.LAB))
        self.assertEqual((r.returncode, calls()[-1]["name"], calls()[-1]["key"]), (0, "codex", False), r.stderr)

    def test_a_run_on_the_default_model_of_codex_is_named_by_its_family(self):
        """Codex does not say which model it chose: a run whose settings name none is recorded under the family it went
        to, as the Writer's is, and a history prints that; a model that is named stays the name."""
        os.environ["METACENTRUM_API_KEY"] = "k"
        for family in ("chatgpt", "metacentrum"):
            for cid in ("herald", "owl"):
                herald(family, cid=cid, model="")
            write("One line.")
            self.assertEqual(server.ask_owl("", "", "What is this?", []), ("One line.", None))
            with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None):
                os.remove(chatelaine.write_briefing(direct=True)[0])
            with mock.patch.object(server, "news_today", lambda: []), mock.patch.object(server, "work_file", lambda: [dict(name=family, who="worker", started=1, ended=1, status="done", say="m")]):
                server.herald_once()
            self.assertEqual([(r["name"], r["model"]) for r in cast.log_read("owl")[-1:] + cast.log_read("herald")[-2:]], [("Question", family), ("Morning briefing", family), ("Judging", family)])
            self.assertIn(" · " + family, server.run_html(cast.registry()["owl"], cast.log_read("owl")[-1]))
        herald("chatgpt", cid="owl", model="gpt-x")
        server.ask_owl("", "", "What is this?", [])
        self.assertEqual(cast.log_read("owl")[-1]["model"], "gpt-x")

    def test_the_writer_asked_for_chatgpt_leaves_metacentrum(self):
        os.environ["METACENTRUM_API_KEY"] = "k"
        herald("metacentrum", cid="writer", model="meta-x")
        write("One line.")
        for by in ([], ["--by", "chatgpt"]):   # his own family by default; ChatGPT when the command line says so
            r = server.writer_run(["Write one line.", "--quiet", *by], server.writer_env())
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([('model_provider="metacentrum"' in c["args"], "meta-x" in c["args"], c["key"]) for c in calls()], [(True, True, True), (False, False, False)])
        self.assertEqual([x["model"] for x in cast.log_read("writer")[-2:]], ["meta-x", "chatgpt"])
        herald("chatgpt", cid="writer", model="gpt-x")   # the other direction: a ChatGPT Writer asked for Claude
        answer(None, result="One line.")
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet", "--by", "opus"], capture_output=True, text=True,
                           env=dict(os.environ, LAB_DIR=project.LAB))
        self.assertEqual((r.returncode, calls()[-1]["name"], calls()[-1]["key"]), (0, "claude", False), r.stderr)
        self.assertEqual(calls()[-1]["args"][calls()[-1]["args"].index("--model") + 1], "opus")

    def test_the_writer_on_metacentrum_stops_without_the_key(self):
        os.environ.pop("METACENTRUM_API_KEY", None)
        herald("metacentrum", cid="writer"); fallback("writer", None)
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet"], capture_output=True, text=True,
                           env=dict(os.environ, LAB_DIR=project.LAB))
        self.assertNotEqual(r.returncode, 0)   # the problem of the family that writes is asked, not ChatGPT's
        self.assertIn("METACENTRUM_API_KEY", r.stderr); self.assertIn("Nothing was written", r.stderr)
        self.assertEqual(calls(), [])

    def test_no_probe_browser_or_other_writer_sees_the_metacentrum_key(self):
        os.environ["METACENTRUM_API_KEY"] = "k"
        rec = f"#!{sys.executable}\nimport json, os, sys\nopen({CALLS!r}, 'a').write(json.dumps(dict(name=os.path.basename(sys.argv[0]), args=sys.argv[1:], key='METACENTRUM_API_KEY' in os.environ)) + '\\n')\nprint(json.dumps(dict(models=[])))\n"
        for name in ("codex", "claude", "chromium", "write.py"):
            p = os.path.join(BIN, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write(rec)
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        cast.codex_problem(fresh=True)
        server.CODEX_MODELS.update(t=0); server.codex_models()
        with mock.patch.object(server, "chromium", lambda: os.path.join(BIN, "chromium")):
            server.shoot("http://localhost/", os.path.join(TMP, "none.png"), 10, 10); server.page_height("http://localhost/", 10)
        subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "doctor", project.LAB], capture_output=True, text=True)
        c = dict(target=os.path.relpath(os.path.join(server.PAGES, "page.md"), server.ROOT), passages=[dict(k=1)], apply=True)   # a check that applies its fixes changes a page of the Lab only
        with mock.patch.multiple(server, WRITE_TOOL=os.path.join(BIN, "write.py"), read_text=lambda p: "x", passage_now=lambda *a: "x",
                                 writer_sources=lambda f: ("t", []), writer_task=lambda *a: "task"), \
                mock.patch.multiple(server.checklib, DIR=TMP, load=lambda cid: c, change=lambda *a: None, scope_of=lambda *a: (0, 1)):
            herald("chatgpt", cid="writer"); server.text_writer("c1")
            herald("metacentrum", cid="writer"); server.text_writer("c1")   # only a Writer on MetaCentrum is handed the key
        got = [(x["name"], x["args"][:2], x["key"]) for x in calls()]
        self.assertEqual({n for n, a, k in got}, {"codex", "claude", "chromium", "write.py"})
        self.assertFalse([g for g in got[:-1] if g[2]], got)
        self.assertEqual((got[-1][0], got[-1][2]), ("write.py", True))

    def test_the_owl_calls_claude_safely(self):
        herald("claude", cid="owl")
        write(json.dumps(dict(type="result", is_error=False, result="It loops.", modelUsage={"claude-test": dict(inputTokens=10, outputTokens=7)})))
        self.assertEqual(server.ask_owl("", "", "What is this?", []), ("It loops.", None))
        c = calls()[0]; a = c["args"]
        self.assertEqual((a[a.index("--tools") + 1], c["cwd"], a[a.index("--model") + 1]), ("Read,Grep,Glob", os.path.realpath(project.ROOT), "opus"))
        self.assertIn("--safe-mode", a); self.assertIn("What is this?", c["prompt"]); self.assertFalse([x for x in a if "What is this?" in x])
        self.assertEqual([(r["model"], r["tokens_in"], r["tokens_out"]) for r in cast.log_read("owl")][-1], ("claude-test", 10, 7))

    def test_the_owl_names_a_usage_limit(self):
        herald("claude", cid="owl")
        write(json.dumps(dict(type="result", is_error=True, result="Usage limit reached")))
        self.assertIn("over its usage limit", server.ask_owl("", "", "Q?", [])[1])
        for ev in (dict(is_error=True, result=""), dict(is_error=False, result="")):   # an empty answer: the reason is on standard error
            done = subprocess.CompletedProcess([], 1, json.dumps(dict(type="result", **ev)), "noise\nUsage limit reached\n")
            with mock.patch.object(cast, "provider_text", return_value=done):
                self.assertIn("Usage limit reached", server.ask_owl("", "", "Q?", [])[1])

    def test_the_writer_calls_claude_safely(self):
        herald("claude", cid="writer")
        write(json.dumps(dict(type="result", is_error=False, result="One line.", modelUsage={"claude-test": dict(inputTokens=10, outputTokens=7)})))
        r = server.writer_run(["Write one line.", "--quiet"], server.writer_env())
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "One line."), r.stderr)
        c = calls()[0]; a = c["args"]
        self.assertIn("--safe-mode", a); self.assertEqual(a[a.index("--model") + 1], "opus")
        self.assertIn("Write one line.", c["prompt"]); self.assertEqual(c["cwd"], os.path.realpath(project.ROOT))
        self.assertEqual((a[a.index("--tools") + 1], a[a.index("--allowed-tools") + 1]), ("Read,Grep,Glob", "Read,Grep,Glob"))
        self.assertIn("--no-session-persistence", a)
        self.assertEqual([(m["model"], m["tokens_in"], m["tokens_out"]) for m in cast.log_read("writer")][-1], ("claude-test", 10, 7))


class Config(unittest.TestCase):
    def check(self, **raw):
        value, problems = project.check_config(raw)
        return value["second_model"], problems

    def test_values(self):
        self.assertEqual(self.check(), (dict(family="chatgpt", model=""), []))
        self.assertEqual(self.check(second_model=dict(family="claude")), (dict(family="claude", model="claude-opus-5-6"), []))
        self.assertEqual(self.check(second_model=dict(family="chatgpt", model="gpt-x")), (dict(family="chatgpt", model="gpt-x"), []))
        self.assertEqual(project.check_config([])[0]["second_model"], dict(family="chatgpt", model=""))
        self.assertEqual(self.check(second_model=dict(family="metacentrum", fallback="chatgpt")), (dict(family="metacentrum", model="", fallback="chatgpt"), []))

    def test_problems_are_named(self):
        for bad in ("claude", None, dict(model="x"), dict(family="other")):
            got, problems = self.check(second_model=bad)
            self.assertEqual((got["family"], len(problems)), ("chatgpt", 1))
        got, problems = self.check(second_model=dict(family="claude", model="--bad name"))
        self.assertEqual((got, len(problems)), (dict(family="claude", model="claude-opus-5-6"), 1))

    def test_a_fallback_is_kept_and_a_bad_one_dropped(self):
        self.assertEqual(self.check(second_model=dict(family="chatgpt", fallback="claude")), (dict(family="chatgpt", model="", fallback="claude"), []))
        for bad in ("typo", "chatgpt", 1):
            got, problems = self.check(second_model=dict(family="chatgpt", fallback=bad))
            self.assertEqual((got, len(problems)), (dict(family="chatgpt", model=""), 1))

    def test_private_words_present_must_be_a_list_of_words(self):
        self.assertEqual(project.check_config(dict(private_words=[]))[1], [])
        for bad in (False, 0, None, "", {}, [""]):
            value, problems = project.check_config(dict(private_words=bad))
            self.assertEqual((value["private_words"], len(problems)), ([], 1), repr(bad))

    def test_private(self):
        self.assertEqual(project.check_config({})[0]["private"], False)
        self.assertEqual(project.check_config([])[0]["private"], True)
        value, problems = project.check_config(dict(private=True))
        self.assertEqual((value["private"], problems), (True, []))
        value, problems = project.check_config(dict(private="yes"))   # not a bool: a problem, and taken as private
        self.assertEqual((value["private"], len(problems)), (True, 1))

    def test_private_images(self):
        self.assertEqual(project.check_config({})[0]["private_images"], False)
        self.assertEqual(project.check_config({})[1], [])
        for bad in (True, "yes"):
            value, problems = project.check_config(dict(private_images=bad))
            self.assertEqual((value["private_images"], len(problems)), (True, 1))
        self.assertTrue(project.check_config([])[0]["private_images"])
        for key in ("privateImages", "private_image", "private-images", "PRIVATE"):   # a misspelt key leaves nothing open
            value, problems = project.check_config({key: False})
            self.assertEqual((value["private"], value["private_images"], len(problems)), (True, True, 1))
        value, problems = project.check_config(dict(colour="slate"))   # any other unknown key is named only
        self.assertEqual((value["private_images"], len(problems)), (False, 1))
        template = json.load(open(os.path.join(APP, "template", "lab.json"), encoding="utf-8"))
        self.assertEqual(project.check_config(template)[1], [])
        self.assertEqual(project.check_config(dict(lab_is_project=True))[1], [])   # the guard reads it (app/guard.py); the README tells the owner to set it


class Images(Base):
    def mark(self):
        raw = json.load(open(project.CONFIG, encoding="utf-8")); raw["private_images"] = True
        cast.write_atomic(project.CONFIG, json.dumps(raw)); project._CACHE["mtime"] = None

    def test_a_project_with_private_images_does_not_start(self):
        self.mark()
        with mock.patch.object(server, "ThreadingHTTPServer", side_effect=AssertionError("bound")), self.assertRaises(SystemExit) as c:   # fails fast if the guard is gone
            server.serve(0)
        self.assertIn("private images", str(c.exception))

    def test_a_lab_json_that_cannot_be_trusted_is_named_before_the_refusal(self):
        for text in ('{"private_images": true, "private_images": false, "private": true, "private": false}', "[]", "{not json"):
            with self.subTest(text=text):
                cast.write_atomic(project.CONFIG, text); project._CACHE["mtime"] = None
                self.assertTrue(project.config()["private"]); self.assertTrue(project.config()["private_images"])
                with mock.patch.object(server, "ThreadingHTTPServer", side_effect=AssertionError("bound")), self.assertRaises(SystemExit) as c:
                    server.serve(0)
                said = str(c.exception)
                self.assertLess(said.index("lab.json: "), said.index(project.IMAGES))

    def test_nothing_calls_a_model(self):
        answer(dict(derived="x", agrees=True, reason="r"))
        self.mark()
        with open(os.path.join(project.ROOT, "images_script.py"), "w", encoding="utf-8") as f:
            f.write("run()\n")
        self.addCleanup(os.remove, os.path.join(project.ROOT, "images_script.py"))
        os.environ["METACENTRUM_API_KEY"] = "k"
        for family in cast.FAMILIES:
            with self.subTest(family=family):
                for cid in ("herald", "owl", "writer"):
                    herald(family, cid=cid)
                second(dict(family=family)); self.mark()
                r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet"], capture_output=True, text=True,
                                   env=dict(os.environ, LAB_DIR=project.LAB))
                self.assertNotEqual(r.returncode, 0); self.assertIn(project.IMAGES, r.stderr)
                self.assertIn(project.IMAGES, server.ask_owl("", "", "What is this?", [])[1])
                with mock.patch.object(server, "news_today", lambda: []), mock.patch.object(server, "work_file", lambda: [dict(name="one", who="worker", started=1, ended=1, status="done", say="m")]):
                    server.herald_once()
                self.assertTrue(all(x["unjudged"] for x in server.herald_load().values()))
                with mock.patch.object(chatelaine, "briefing_facts", lambda: {}), mock.patch.object(chatelaine, "change", lambda fn: None), \
                        mock.patch.object(chatelaine, "briefing_plain", lambda f, why: why):
                    path, by = chatelaine.write_briefing()
                self.assertEqual(by, "plain"); self.assertIn(project.IMAGES, open(path, encoding="utf-8").read()); os.remove(path)
                self.assertIn(project.IMAGES, cards.by_reading("images_script.py", Reading.FLAGS)[1])
                import engines
                self.assertEqual(engines.run_json("p", {"type": "object"}, "low", cast.second_model())["error"], project.IMAGES)
                self.assertEqual(cast.claude_json("p")["error"], project.IMAGES)
        self.assertEqual(calls(), [])

    def test_the_running_server_starts_no_run(self):
        self.mark()   # set while the server runs: each start asks again
        got = server.claude_follow(["claude", "-p", "hi"], dict(os.environ), dict(partial=""), server.Trace("t", time.time()), None, "UNARMED")   # the turns of the Archmage and the advisors
        self.assertEqual(got["err"], project.IMAGES)
        self.assertIsNone(server.look_start("pdf", "a test", target="report.pdf"))
        c = server.checklib.new("look", state="pictures", look="figure", target="x.png", because="a test", who="viewer", pictures=[],   # written straight into the state folder
                                specs=[dict(kind="image", ref="x.png", what="x"), dict(kind="page", ref="/x", what="x")])
        self.addCleanup(os.remove, server.checklib.path(c["id"]))
        with mock.patch.object(server, "shoot", side_effect=AssertionError("shot")), mock.patch.object(server, "page_height", side_effect=AssertionError("measured")), \
                mock.patch.object(server.shutil, "copyfile", side_effect=AssertionError("copied")), mock.patch.object(server.rules, "put", side_effect=AssertionError("queued")):
            server.look_round_start(c["id"], 1)   # the step checks_tick takes for a check in the state "pictures"
        got = server.checklib.load(c["id"])
        self.assertEqual((got["state"], got["pictures"], got["rounds"]), ("failed", [], [])); self.assertIn(project.IMAGES, got["note"])
        self.assertFalse(os.path.isdir(os.path.join(server.checklib.DIR, c["id"])))
        server.CODEX_MODELS.update(t=0)   # the list of Codex's models on a settings page: Codex is not asked
        self.assertEqual(server.codex_models(), [])
        item = dict(id=cast.new_run(), who="maintainability", request="Review x.", because="a test", page=None, limit_s=120, no_retry=True)
        kept = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in (server.rules.FILE, cast.log_path("maintainability"))}
        try:
            with mock.patch.dict(os.environ, LAB_RULE_STUB="claude"), mock.patch.object(server, "tell", lambda *a, **k: None):
                server.rule_follow(item)
            rec = next(r for r in cast.log_read("maintainability") if r.get("rule_run") == item["id"])
            self.assertIn("private images", str(rec.get("result")))
        finally:
            for p, text in kept.items():
                if text is not None:
                    cast.write_atomic(p, text)
                elif os.path.exists(p):
                    os.remove(p)
        self.assertEqual(calls(), [])


if __name__ == "__main__":
    unittest.main()
