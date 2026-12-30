"""Test of the model the Writer's chat runs on: that of his page, with the command line of its family.
And of model_now, the model and effort a character's next run gets: the same as in the command that starts it.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import os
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
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-models-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings


class Stop(Exception):
    pass


class WriterModel(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def argv(self, family, settings):
        """The command the Writer's chat would run for a Writer of this family and these settings."""
        reg = dict(cast.registry())
        reg[server.WRITER] = dict(reg[server.WRITER], family=family, settings=settings)
        t = server.adv_new(server.WRITER)
        self.addCleanup(server.adv_change, server.WRITER, lambda d: d.update(threads=[x for x in d["threads"] if x["id"] != t["id"]]))
        server.ADV_RUNS[t["id"]] = dict(busy=True, who=server.WRITER, activity="", partial="", proc=None, since=0, stopped=False, trace=[], refused=0)
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        self.addCleanup(self.close_runs, t["id"])   # adv_run logged a running Writer and was interrupted before it could end it
        with mock.patch.object(cast, "registry", return_value=reg), mock.patch.object(*((server, "claude_follow") if family == "claude" else (server.subprocess, "Popen")), side_effect=Stop) as start, \
                mock.patch.object(cast, "family_problem", return_value=None):
            with self.assertRaises(Stop):
                server.adv_run(server.WRITER, t["id"], "hello", "you")
        return start.call_args[0][0]

    def close_runs(self, tid, who=server.WRITER):
        for r in cast.log_read(who):
            if r.get("thread") == tid and r.get("status") == "running":
                cast.log_change(who, r["run"], lambda old: dict(old, status="done", ended=old["started"]))

    def model(self, cmd):
        return cmd[cmd.index("--model") + 1]

    def test_claude_writer_keeps_his_model(self):
        cmd = self.argv("claude", dict(model="sonnet", effort="high"))
        self.assertEqual(self.model(cmd), "sonnet")
        self.assertIn("--effort", cmd)


def agent(test, line):
    """An agent definition with this model line (or none), removed after the test; its path from the top of the project."""
    rel = f".claude/agents/test-models-{len(line)}.md"
    os.makedirs(os.path.join(project.ROOT, ".claude", "agents"), exist_ok=True)
    cast.write_atomic(os.path.join(project.ROOT, rel), "---\nname: test-models\n" + line + "---\nRead.\n")
    test.addCleanup(os.remove, os.path.join(project.ROOT, rel))
    return rel


class ModelNow(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        self.reg = cast.registry()

    def now(self, cid, recs=None, **kw):
        m = server.model_now(dict(self.reg[cid], **kw), recs)
        return m["engine"], m["model"], m["effort"]

    def test_archmage(self):
        self.assertEqual(self.now("main", settings=dict(model="sonnet")), ("claude", "sonnet", None))
        m = server.model_now(dict(self.reg["main"], settings={}), [dict(model="claude-x", ended=5), dict(model=None)])
        self.assertEqual((m["model"], m["default"], m["last"], m["last_t"]), (None, "Claude Code's default", "claude-x", 5))

    def test_unsupported_effort_rejects_the_whole_form(self):
        with mock.patch.object(cast, "set_settings") as save, mock.patch.object(cast, "write_atomic") as write:
            result = server.cast_post("citations", "settings", dict(effort="high", agent_model="haiku", may_interrupt=False))
            self.assertIn("no effort setting", result["error"])
            save.assert_not_called()
            write.assert_not_called()

    def test_character_effort_can_follow_the_provider_default(self):
        for family in ("claude", "gemini", "chatgpt", "metacentrum"):
            owl = dict(self.reg["owl"], family=family, settings={})
            with self.subTest(family=family), mock.patch.object(cast, "registry", return_value={"owl": owl}), \
                    mock.patch("chat_pick.choices", return_value={"families": []}), mock.patch.object(server, "codex_models", return_value=[]), \
                    mock.patch.object(cast, "set_settings", return_value=True) as save:
                self.assertIn('<select name="effort"><option value="" selected>Provider default</option>', server.settings_html(owl))
                self.assertTrue(server.cast_post("owl", "settings", dict(effort=""))["ok"])
                self.assertEqual(save.call_args.args[1], dict(effort=""))
                self.assertIn("error", server.cast_post("owl", "settings", dict(effort="max")))
                save.assert_called_once()

    def test_archmage_effort_and_logged_model_choices(self):
        c = dict(self.reg["main"], settings=dict(effort="xhigh", model="opus"))
        recs = [dict(model=m, ended=5) for m in ("opus", "claude-x", "<unsafe>", "claude-x")]
        form = server.settings_html(c, recs)
        for m in (*cast.CLAUDE_MODELS, "claude-x"):
            self.assertEqual(form.count(f'<option value="{m}">'), 1)
        self.assertNotIn("<unsafe>", form)
        self.assertIn('<option value="xhigh" selected>', form)
        self.assertIn(f"opus, thinking effort xhigh. The last run used claude-x at {server.f_when(5)}.", server.model_words(c, recs))
        with mock.patch.object(cast, "set_settings", return_value=True) as save:
            for effort in ("max", ""):
                self.assertTrue(server.cast_post("main", "settings", dict(effort=effort))["ok"])
                self.assertEqual(save.call_args.args[1], dict(effort=effort))
            self.assertIn("error", server.cast_post("main", "settings", dict(effort="oops")))
            self.assertEqual(save.call_count, 2)

    def test_reviewer_rule_and_advisor_chat_use_different_defaults(self):
        c = dict(self.reg["skeptic"], family="chatgpt", settings=dict(model="gpt-x"), agent=agent(self, "model: sonnet\n"))
        self.assertIn("gpt-x", server.model_words(c, []))
        self.assertEqual(server.model_now(c, chat=True)["model"], "sonnet")

    def test_job_models_use_the_member_that_will_run(self):
        reg = dict(worker=dict(agent=agent(self, "model: opus\n")), speed=dict(agent=agent(self, "model: haiku\n")))
        link = os.path.join(project.ROOT, ".claude", "agents", "linked.md")
        os.symlink(os.path.join(APP, "README.md"), link)
        self.addCleanup(os.remove, link)
        reg["linked"] = dict(agent=os.path.relpath(link, project.ROOT))
        jobs = [dict(id=str(n), who=who, status="waiting", model="sonnet" if n == 0 else None)
                for n, who in enumerate(("worker", "worker", "speed", "linked", "missing"))]
        with mock.patch.object(cast, "registry", return_value=reg), mock.patch.object(server.joblib, "jobs", return_value=jobs):
            self.assertEqual([j["model"] for j in server.jobs_view()], ["sonnet", "opus", "haiku", None, None])

    def test_advisor(self):
        self.assertEqual(self.now("proof", agent=agent(self, "model: sonnet\n")), ("claude", "sonnet", None))
        m = server.model_now(dict(self.reg["proof"], agent=agent(self, "")))
        self.assertEqual((m["model"], m["default"]), (None, "Claude Code's default"))

    def test_writer_on_each_family(self):
        for family, model, tool in (("claude", "sonnet", "claude"), ("chatgpt", "gpt-x", "codex"), ("metacentrum", "gpt-x", "codex")):
            s = dict(model=model, effort="high")
            self.assertEqual(self.now("writer", family=family, settings=s), (tool, model, "high"), family)

    def test_herald_on_claude_without_a_model(self):
        self.assertEqual(self.now("herald", family="claude", settings=dict(model="", effort="low")), ("claude", project.CLAUDE_MODEL, "low"))

    def test_owl_on_chatgpt_with_a_model(self):
        m = server.model_now(dict(self.reg["owl"], family="chatgpt", fallback=None, settings=dict(model="gpt-x", effort="medium")))
        self.assertEqual((m["engine"], m["family"], m["model"], m["effort"], m["fallback"]), ("codex", "chatgpt", "gpt-x", "medium", False))

    def test_fallback(self):
        c = dict(self.reg["writer"], family="chatgpt", fallback="claude", settings=dict(model="gpt-x", effort="high"))
        with mock.patch.object(cast, "family_problem", side_effect=lambda f, **kw: "no Codex" if f == "chatgpt" else None) as asked:
            with mock.patch.dict(cast._CODEX, t=time.time()):   # Codex answered a moment ago
                m = server.model_now(c)
                self.assertEqual((m["engine"], m["family"], m["model"], m["effort"], m["fallback"]), ("claude", "claude", "opus", None, True))
            asked.reset_mock()
            with mock.patch.dict(cast._CODEX, t=0):   # not asked yet: the card does not ask it
                m = server.model_now(c)
            asked.assert_not_called()
        self.assertEqual((m["engine"], m["model"], m["fallback"]), ("codex", "gpt-x", None))
        with mock.patch.object(project, "config", return_value=dict(project.config(), private=True)), mock.patch.dict(cast._CODEX, t=0), \
                mock.patch.object(cast, "claude_problem", return_value=None):
            m = server.model_now(c)   # a private project never asks Codex, so the card can ask family_now
        self.assertEqual((m["family"], m["model"], m["fallback"]), ("claude", "opus", True))

    def test_a_broken_entry_says_unknown(self):
        for kw in (dict(settings="x"), dict(family=["x"]), dict(family="gemini"), dict(family=False), dict(family=0)):   # false or 0 is not a missing family
            m = server.model_now(dict(self.reg["writer"], fallback=None, **kw))
            self.assertEqual((m["model"], m["default"], m["fallback"]), (None, "unknown", False), kw)
        m = server.model_now(dict(self.reg["proof"], agent="../x.md"))
        self.assertEqual((m["model"], m["default"]), (None, "unknown"))
        for c in ({}, dict(name="x"), "writer", None):   # not a character
            m = server.model_now(c)
            self.assertEqual((m["model"], m["default"]), (None, "unknown"), c)

    def test_a_model_in_the_log_that_is_not_text(self):
        m = server.model_now(dict(self.reg["main"], settings={}), [dict(model="claude-x"), dict(model=12345)])
        self.assertEqual(m["last"], "claude-x")
        with mock.patch.object(cast, "log_read", return_value=[dict(model=12345, ended=5)]):
            self.assertIn("Claude Code&#x27;s default", server.cast_index())

    def test_a_characters_page_takes_a_model_that_is_not_text(self):
        """/cast/<id> says the model in words: one in the log or in the settings that is not text must not break the page."""
        for bad in (12345, True, 1.5, ["m"], {"m": 1}):
            with mock.patch.object(cast, "log_read", return_value=[dict(run="r1", model="claude-x", ended=4), dict(run="r2", model=bad, ended=5)]):
                self.assertIn(f"The last run used claude-x at {server.f_when(4)}.", server.cast_page("main"), repr(bad))
                for cid in self.reg:
                    self.assertIn("<h1>", server.cast_page(cid), (cid, bad))
            reg = {cid: dict(c, settings=dict(c.get("settings") or {}, model=bad)) for cid, c in self.reg.items()}
            with mock.patch.object(cast, "registry", return_value=reg):
                for cid in reg:
                    self.assertIn("<h1>", server.cast_page(cid), (cid, bad))

    def test_a_family_that_stands_for_an_unnamed_model_is_not_shown_as_the_last_model(self):
        c = dict(self.reg["owl"], family="chatgpt", settings={})
        with mock.patch.object(cast, "registry", return_value=dict(self.reg, owl=c)), mock.patch.object(cast, "log_read", return_value=[dict(model="chatgpt", ended=5)]):
            self.assertNotIn("at the last run", server.cast_index())
        with mock.patch.object(cast, "registry", return_value=dict(self.reg, owl=c)), mock.patch.object(cast, "log_read", return_value=[dict(model="gpt-x", ended=5)]):
            self.assertIn("(gpt-x at the last run)", server.cast_index())

    def test_the_card_shows_it_escaped(self):
        reg = dict(self.reg, writer=dict(self.reg["writer"], family="claude", settings=dict(model="<i>x</i>", effort="high")))
        with mock.patch.object(cast, "registry", return_value=reg):
            page = server.cast_index()
        self.assertIn("&lt;i&gt;x&lt;/i&gt;, effort high", page)
        self.assertNotIn("<i>x</i>", page)


class ModelNowIsWhatRuns(unittest.TestCase):
    """The model the card shows is the one in the command that starts the run."""
    setUp, argv, close_runs = WriterModel.setUp, WriterModel.argv, WriterModel.close_runs

    def flag(self, cmd, name):
        return cmd[cmd.index(name) + 1] if name in cmd else None

    def test_archmage(self):
        for model in ("sonnet", ""):
            reg = dict(cast.registry()); reg["main"] = dict(reg["main"], settings=dict(reg["main"].get("settings") or {}, model=model))
            with mock.patch.object(cast, "registry", return_value=reg), mock.patch.object(server, "arch_save"), mock.patch.object(server, "arch_work"), \
                    mock.patch.object(server, "claude_follow", side_effect=Stop) as follow:
                with self.assertRaises(Stop):
                    server.arch_run("hello")
            self.assertEqual(self.flag(follow.call_args[0][0], "--model"), server.model_now(reg["main"])["model"])

    def test_archmage_effort_is_overridden_by_the_conversation(self):
        reg = cast.registry()
        for default, pick, expected in (("xhigh", {}, "xhigh"), ("xhigh", {"effort": "low"}, "low"), ("bad", {}, None)):
            reg["main"] = dict(reg["main"], settings=dict(effort=default))
            with mock.patch.object(cast, "registry", return_value=reg), mock.patch.object(server, "arch_save"), mock.patch.object(server, "arch_work"), \
                    mock.patch.object(server, "claude_follow", side_effect=Stop) as follow, self.assertRaises(Stop):
                server.arch_run("hello", pick=pick)
            self.assertEqual(self.flag(follow.call_args.args[0], "--effort"), expected)

    def test_advisor_thread_and_rule_run(self):
        for line in ("model: sonnet\n", ""):
            reg = dict(cast.registry()); reg["proof"] = dict(reg["proof"], agent=agent(self, line))
            t = server.adv_new("proof")
            self.addCleanup(server.adv_change, "proof", lambda d, t=t: d.update(threads=[x for x in d["threads"] if x["id"] != t["id"]]))
            server.ADV_RUNS[t["id"]] = dict(busy=True, who="proof", activity="", partial="", proc=None, since=0, stopped=False, trace=[], refused=0)
            self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
            self.addCleanup(self.close_runs, t["id"], "proof")   # as for the Writer: the interrupted run is not left running in her log
            with mock.patch.object(cast, "registry", return_value=reg), mock.patch.object(server, "claude_follow", side_effect=Stop) as follow:
                with self.assertRaises(Stop):
                    server.adv_run("proof", t["id"], "hello", "you")
            want = server.model_now(reg["proof"])["model"]
            self.assertEqual(self.flag(follow.call_args[0][0], "--model"), want)
            with mock.patch.dict(os.environ):
                os.environ.pop("LAB_RULE_STUB", None); os.environ.pop("LAB_RULE_MODEL", None)
                self.assertEqual(self.flag(server.rule_cmd(dict(id="testmodels", who="proof", request="check"), reg["proof"]), "--model"), server.model_now(reg["proof"])["model"])

    def test_writer_thread_on_each_family(self):
        for family in ("claude", "chatgpt", "metacentrum"):
            s = dict(model="sonnet" if family == "claude" else "gpt-x", effort="high")
            cmd, want = self.argv(family, s), server.model_now(dict(cast.registry()[server.WRITER], family=family, settings=s))
            if family == "claude":
                self.assertEqual((self.flag(cmd, "--model"), self.flag(cmd, "--effort")), (want["model"], want["effort"]))
            else:
                self.assertEqual(self.flag(cmd, "-m"), want["model"])
                self.assertIn(f'model_reasoning_effort="{want["effort"]}"', cmd)
                self.assertEqual('model_provider="metacentrum"' in cmd, family == "metacentrum")

    def test_owl(self):
        for family, s in (("claude", dict(model="", effort="low")), ("chatgpt", dict(model="gpt-x", effort="medium"))):
            reg = dict(cast.registry()); reg["owl"] = dict(reg["owl"], family=family, settings=s)
            want = server.model_now(reg["owl"])
            with mock.patch.object(cast, "registry", return_value=reg), mock.patch.object(cast, "family_problem", return_value=None), mock.patch.object(cast, "log_put"), \
                    mock.patch.object(cast, "claude_json", side_effect=Stop) as cl, mock.patch.object(cast, "provider_text", side_effect=Stop) as run:
                with self.assertRaises(Stop):
                    server.ask_owl("", "", "why?", [])
            if family == "claude":
                self.assertEqual(cl.call_args[0][2:4], (want["model"], want["effort"]))
            else:
                cmd = run.call_args[0][0]
                self.assertEqual(self.flag(cmd, "-m"), want["model"])
                self.assertIn(f'model_reasoning_effort="{want["effort"]}"', cmd)


class ChatShowsNextModel(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        self.reg = cast.registry()

    def thread(self, cid, **kw):
        reg = dict(self.reg, **{cid: dict(self.reg[cid], **kw)})
        t = server.adv_new(cid)
        self.addCleanup(server.adv_change, cid, lambda d: d.update(threads=[x for x in d["threads"] if x["id"] != t["id"]]))
        with mock.patch.object(cast, "registry", return_value=reg):
            return server.adv_thread_view(cid, t["id"])["model"]

    def test_archmage_follows_the_setting(self):
        for s, want in ((dict(model="sonnet", effort="high"), "sonnet"), ({}, None)):
            reg = dict(self.reg, main=dict(self.reg["main"], settings=s))
            with mock.patch.object(cast, "registry", return_value=reg):
                m = server.arch_view()["model"]
            self.assertEqual(m["model"], want)
        self.assertEqual(m["default"], "Claude Code's default")

    def test_advisor_follows_the_agent_file(self):
        self.assertEqual(self.thread("proof", agent=agent(self, "model: sonnet\n"))["model"], "sonnet")
        self.assertIsNone(self.thread("proof", agent=agent(self, ""))["model"])

    def test_writer_chat_follows_his_page(self):
        m = self.thread("writer", family="chatgpt", settings=dict(model="gpt-x", effort="high"))
        self.assertEqual((m["engine"], m["model"]), ("codex", "gpt-x"))


if __name__ == "__main__":
    unittest.main()
