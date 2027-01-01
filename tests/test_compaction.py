"""Tests for LT-6: Claude Code compaction markers in Archmage and advisor chats.

    python3 -m unittest tests/test_compaction.py        (no real model is called)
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
TMP = tempfile.mkdtemp(prefix="lab-test-compaction-")
atexit.register(shutil.rmtree, TMP, True)
if "project" not in sys.modules:
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run(
        [sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"],
        check=True,
        capture_output=True,
    )
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import cast  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402
import work  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")

BIN = os.path.join(TMP, "bin")
FAKE = f"""#!{sys.executable}
import json, os, subprocess, sys
args = sys.argv[1:]
if "--settings" in args:
    cmd = json.load(open(args[args.index("--settings") + 1]))["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    subprocess.run(cmd, shell=True, input=json.dumps(dict(hook_event_name="SessionStart")), text=True)
for ln in os.environ.get("FAKE_EVENTS", "").splitlines():
    if ln.strip():
        print(ln, flush=True)
"""


class CompactionMarkers(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(BIN, ignore_errors=True)
        os.makedirs(BIN)
        p = os.path.join(BIN, "claude")
        with open(p, "w", encoding="utf-8") as f:
            f.write(FAKE)
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        env = mock.patch.dict(os.environ, {"PATH": BIN + os.pathsep + "/usr/bin" + os.pathsep + "/bin"})
        env.start()
        self.addCleanup(env.stop)

        files = (
            server.ARCH_FILE,
            work.PATH,
            cast.log_path("main"),
            server.adv_file(server.LIBRARIAN),
            cast.log_path(server.LIBRARIAN),
        )
        kept = {path: open(path, encoding="utf-8").read() if os.path.exists(path) else None for path in files}
        arch_run = dict(server.ARCH_RUN)

        def restore():
            server.ARCH_RUN.clear()
            server.ARCH_RUN.update(arch_run)
            for path, text in kept.items():
                if text is not None:
                    cast.write_atomic(path, text)
                elif os.path.exists(path):
                    os.remove(path)

        self.addCleanup(restore)
        wake = mock.patch.object(server, "arch_inbox", lambda: None)
        wake.start()
        self.addCleanup(wake.stop)

    def _emit(self, events):
        os.environ["FAKE_EVENTS"] = "\n".join(json.dumps(ev) for ev in events)

    def test_fill_without_compaction_ignores_helper_usage_and_partial_answers(self):
        events = [
            dict(type="assistant", message=dict(content=[dict(type="text", text="Main reply")],
                                                usage=dict(input_tokens=20, cache_read_input_tokens=15, cache_creation_input_tokens=5))),
            dict(type="assistant", message=dict(content=[])),
        ]
        for helper in (dict(agent_id="a"), dict(parent_tool_use_id="t")):
            events.extend([
                dict(type="system", subtype="init", model="helper-model", **helper),
                dict(type="assistant", message=dict(content=[dict(type="text", text="Helper")], usage=dict(input_tokens=900)), **helper),
                dict(type="system", subtype="compact_boundary", compact_metadata=dict(pre_tokens=900), **helper),
                dict(type="result", result="Helper result", **helper),
            ])
        self._emit(events)
        server.arch_save(dict(session=None, started=False, chat=[]))
        server.ARCH_RUN.update(busy=True, since=time.time(), partial="", activity="", trace=[], refused=0, stopped=False)
        server.arch_run("Keep going.")
        reply = server.arch_state()["chat"][-1]
        self.assertEqual(reply["text"], "Main reply")
        self.assertNotIn("model", reply)
        self.assertEqual(reply["fill"], 40)
        self.assertNotIn("compactions", reply)

    def test_archmage_records_compaction_and_fullness(self):
        self._emit([
            dict(type="system", subtype="init", model="claude-fake-1"),
            dict(
                type="assistant",
                message=dict(
                    content=[dict(type="text", text="working")],
                    usage=dict(input_tokens=120000, cache_read_input_tokens=22000, cache_creation_input_tokens=0),
                ),
            ),
            dict(
                type="system",
                subtype="compact_boundary",
                compact_metadata=dict(trigger="auto", pre_tokens=142000),
            ),
            dict(type="assistant", message=dict(content=[], usage=dict(input_tokens=4000))),
            dict(
                type="result",
                is_error=False,
                result="All done after compaction.",
                modelUsage={"claude-fake-1": dict(inputTokens=150000, outputTokens=500, contextWindow=200000)},
            ),
        ])
        server.arch_save(dict(session=None, started=False, chat=[]))
        server.ARCH_RUN.update(busy=True, since=time.time(), partial="", activity="", trace=[], refused=0, stopped=False)
        server.arch_run("Keep going.")

        # Persisted in archmage.json and readable after reload
        saved = server.arch_state()
        reply = saved["chat"][-1]
        self.assertEqual(reply["role"], "archmage")
        self.assertEqual(reply["text"], "All done after compaction.")
        self.assertEqual(reply["fill"], 4000)
        self.assertEqual(len(reply.get("compactions") or []), 1)
        c = reply["compactions"][0]
        self.assertEqual(c["pre_tokens"], 142000)
        self.assertEqual(c["trigger"], "auto")
        self.assertEqual(c["context_window"], 200000)
        self.assertEqual(c["fullness"], 71)
        self.assertEqual(c["peak_tokens"], 142000)
        self.assertIsInstance(c["at"], (int, float))

        # Exposed cleanly in arch_view for UI rendering
        view = server.arch_view()
        vc = view["chat"][-1]["compactions"]
        self.assertEqual(len(vc), 1)
        self.assertEqual(vc[0]["label"], "Context compacted (142k tokens, 71% full)")
        self.assertEqual(view["run_compactions"], [])

    def test_advisor_records_compaction_and_exposes_in_view(self):
        self._emit([
            dict(type="system", subtype="init", model="claude-fake-1"),
            dict(type="assistant", message=dict(content=[], usage=dict(input_tokens=1300))),
            dict(
                type="system",
                subtype="compact_boundary",
                compact_metadata=dict(trigger="auto", pre_tokens=142000),
            ),
            dict(type="result", is_error=False, result="Summarized the papers."),
        ])
        t = server.adv_new(server.LIBRARIAN, "Compaction test")
        server.ADV_RUNS[t["id"]] = dict(
            busy=True, who=server.LIBRARIAN, activity="", partial="", proc=None, since=time.time(), stopped=False, trace=[], refused=0
        )
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        server.adv_run(server.LIBRARIAN, t["id"], "Check the citations.", "you")

        # Persisted in advisor thread file
        reloaded = server.adv_thread(server.adv_state(server.LIBRARIAN), t["id"])
        reply = reloaded["chat"][-1]
        self.assertEqual(reply["text"], "Summarized the papers.")
        self.assertEqual(reply["fill"], 1300)
        self.assertEqual(len(reply.get("compactions") or []), 1)
        self.assertEqual(reply["compactions"][0]["pre_tokens"], 142000)
        self.assertEqual(reply["compactions"][0]["trigger"], "auto")

        # Exposed in adv_thread_view and paper_msgs
        view = server.adv_thread_view(server.LIBRARIAN, t["id"])
        vc = view["chat"][-1]["compactions"]
        self.assertEqual(len(vc), 1)
        self.assertEqual(vc[0]["label"], "Context compacted (142k tokens)")
        html = server.paper_msgs(reloaded, False)
        self.assertIn('class="compact-mark"', html)
        self.assertIn("Context compacted (142k tokens)", html)

    def test_compaction_never_borrows_a_helper_context_window(self):
        helper = dict(contextWindow=1000000)
        main = dict(contextWindow=200000)
        result = dict(modelUsage={"helper": helper, "main": main})
        self.assertEqual(server.claude_context_window(result, "main"), 200000)
        self.assertIsNone(server.claude_context_window(result))
        self.assertEqual(server.claude_context_window(dict(modelUsage={"main": main})), 200000)
        for usage in ({"helper": helper}, {"helper": helper, "main": dict(contextWindow=False)}):
            with self.subTest(usage=usage):
                self._emit([
                    dict(type="system", subtype="init", model="main"),
                    dict(type="system", subtype="compact_boundary", compact_metadata=dict(pre_tokens=142000)),
                    dict(type="result", result="Done", modelUsage=usage),
                ])
                got = server.claude_follow(["claude", "-p", "hi"], dict(os.environ), dict(partial=""),
                                           server.Trace("tc1", time.time()), None, "UNARMED")
                marker, = server.compaction_views(got["compactions"])
                self.assertNotIn("context_window", marker)
                self.assertEqual(marker["label"], "Context compacted (142k tokens)")

    def test_malformed_and_partial_compact_boundary_handled_gracefully(self):
        self._emit([
            dict(type="system", subtype="init", model="claude-fake-1"),
            dict(type="system", subtype="compact_boundary"),
            dict(type="system", subtype="compact_boundary", compact_metadata="not-a-dict"),
            dict(type="system", subtype="compact_boundary", compact_metadata=dict(pre_tokens="142k", trigger=["bad"])),
            dict(type="system", subtype="compact_boundary", compact_metadata=dict(pre_tokens=True, trigger="manual")),
            dict(type="system", subtype="compact_boundary", compact_metadata=dict(pre_tokens=-50, trigger="auto")),
            dict(type="result", is_error=False, result="Still answered cleanly."),
        ])
        run = dict(partial="")
        got = server.claude_follow(
            ["claude", "-p", "hi"],
            dict(os.environ),
            run,
            server.Trace("tc1", time.time()),
            None,
            "UNARMED",
        )
        self.assertEqual(got["answer"], "Still answered cleanly.")
        self.assertIsNone(got["err"])
        self.assertNotIn("fill", got)
        self.assertIsNone(run.get("compactions"))
        self.assertEqual(len(got["compactions"]), 5)
        for c in got["compactions"]:
            self.assertNotIn("pre_tokens", c)
            self.assertIn("at", c)
        self.assertEqual(server.compaction_label(got["compactions"][0]), "Context compacted")
        self.assertEqual(server.compaction_label(got["compactions"][3]), "Context compacted (manual)")

    def test_older_conversation_without_compactions_loads_cleanly(self):
        server.arch_save(dict(
            session="11111111-1111-1111-1111-111111111111",
            started=True,
            chat=[
                dict(role="you", text="Old question", t=1700000000),
                dict(role="archmage", text="Old answer", t=1700000010, model="claude-old"),
            ],
        ))
        view = server.arch_view()
        self.assertEqual(len(view["chat"]), 2)
        self.assertNotIn("compactions", view["chat"][-1])

        t = server.adv_new(server.LIBRARIAN, "Legacy thread")
        server.adv_change(
            server.LIBRARIAN,
            lambda d: server.adv_thread(d, t["id"])["chat"].extend([
                dict(role="you", text="Legacy q", t=1700000000),
                dict(role="advisor", text="Legacy a", t=1700000010),
            ]),
        )
        aview = server.adv_thread_view(server.LIBRARIAN, t["id"])
        self.assertEqual(len(aview["chat"]), 2)
        self.assertNotIn("compactions", aview["chat"][-1])

    def test_agent_written_malformed_compactions_sanitized_and_escaped(self):
        server.arch_save(dict(
            session="11111111-1111-1111-1111-111111111111",
            started=True,
            chat=[
                dict(role="you", text="Hi", t=1700000000),
                dict(
                    role="archmage",
                    text="Reply",
                    t=1700000010,
                    compactions=["bad", dict(at="nope", pre_tokens="<i>1</i>", trigger="<script>x</script>"), dict(at=1700000005, pre_tokens=1500000)],
                ),
            ],
        ))
        view = server.arch_view()
        vc = view["chat"][-1]["compactions"]
        self.assertEqual(len(vc), 2)
        self.assertEqual(vc[0]["label"], "Context compacted")
        self.assertEqual(vc[1]["label"], "Context compacted (1.5M tokens)")

        html = server.compact_mark_html([dict(at=1700000005, pre_tokens=500, trigger="manual")])
        self.assertIn("Context compacted (500 tokens, manual)", html)
        self.assertNotIn("<script>", server.compact_mark_html(view["chat"][-1]["compactions"]))

        # Advisor state also strips invalid non-list compactions
        t = server.adv_new(server.LIBRARIAN, "Sanitize test")
        server.adv_change(
            server.LIBRARIAN,
            lambda d: server.adv_thread(d, t["id"])["chat"].append(
                dict(role="advisor", text="Reply", t=1700000010, compactions="broken")
            ),
        )
        reloaded = server.adv_thread(server.adv_state(server.LIBRARIAN), t["id"])
        self.assertNotIn("compactions", reloaded["chat"][-1])


if __name__ == "__main__":
    unittest.main()
