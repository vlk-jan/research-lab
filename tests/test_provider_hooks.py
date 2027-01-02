"""Offline unit tests for RF-16 (closed Codex flags) and PV-17/PV-9 (`app/provider_hooks.py`).

    python3 -m unittest tests/test_provider_hooks.py
"""
import atexit
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))

if "project" not in sys.modules:
    TMP = tempfile.mkdtemp(prefix="lab-test-hooks-")
    atexit.register(shutil.rmtree, TMP, True)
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
import engine_run  # noqa: E402
import engines  # noqa: E402
import project  # noqa: E402
import provider_hooks  # noqa: E402
import rules  # noqa: E402
import verified  # noqa: E402


EXPECTED_CLOSED_PAIRS = [
    ("-c", "mcp_servers={}"),
    ("-c", "project_doc_max_bytes=0"),
    ("-c", 'approval_policy="never"'),
    ("-c", "features.hooks=false"),
]


def _c_pairs(args):
    return [(args[i], args[i + 1]) for i in range(len(args) - 1) if args[i] == "-c"]


class TestClosedCodexFlags(unittest.TestCase):
    def setUp(self):
        self.kept_cfg = open(project.CONFIG, encoding="utf-8").read()
        self.kept_cast = open(cast.REGISTRY, encoding="utf-8").read()
        self.addCleanup(self._restore)

    def _restore(self):
        cast.write_atomic(project.CONFIG, self.kept_cfg)
        cast.write_atomic(cast.REGISTRY, self.kept_cast)
        project._CACHE["mtime"] = None

    def _set_private_words(self, words):
        raw = json.load(open(project.CONFIG, encoding="utf-8"))
        raw["private_words"] = words
        cast.write_atomic(project.CONFIG, json.dumps(raw))
        project._CACHE["mtime"] = None

    def _assert_closed_once(self, args):
        pairs = _c_pairs(args)
        for expected in EXPECTED_CLOSED_PAIRS:
            self.assertEqual(pairs.count(expected), 1, f"expected {expected} once in {args!r}")

    def test_codex_closed_flags_helper(self):
        flags = cast.codex_closed_flags()
        self._assert_closed_once(flags)
        self.assertEqual(len(flags), 8)

    def test_codex_args_includes_closed_flags_and_private_words(self):
        self._set_private_words([])
        args = cast.codex_args("herald", s=dict(model="gpt-x", effort="low"), family="chatgpt")
        self._assert_closed_once(args)
        self.assertNotIn(("-c", 'web_search="disabled"'), _c_pairs(args))

        self._set_private_words(["SecretProject"])
        args_pw = cast.codex_args("herald", s=dict(model="gpt-x", effort="low"), family="metacentrum")
        self._assert_closed_once(args_pw)
        self.assertEqual(_c_pairs(args_pw).count(("-c", 'web_search="disabled"')), 1)
        self.assertEqual(_c_pairs(args_pw).count(("-c", 'model_provider="metacentrum"')), 1)

    def test_second_codex_args_includes_closed_flags_and_private_words(self):
        self._set_private_words([])
        args = cast.second_codex_args(dict(family="chatgpt", model="gpt-y"), effort="high")
        self._assert_closed_once(args)
        self.assertIn("-m", args)
        self.assertEqual(args[args.index("-m") + 1], "gpt-y")
        self.assertEqual(_c_pairs(args).count(("-c", 'model_reasoning_effort="high"')), 1)
        self.assertNotIn(("-c", 'web_search="disabled"'), _c_pairs(args))

        self._set_private_words(["SecretProject"])
        args_pw = cast.second_codex_args(dict(family="metacentrum", model=""), effort="low")
        self._assert_closed_once(args_pw)
        self.assertEqual(_c_pairs(args_pw).count(("-c", 'web_search="disabled"')), 1)
        self.assertEqual(_c_pairs(args_pw).count(("-c", 'model_provider="metacentrum"')), 1)

    def test_engines_run_json_passes_closed_flags_without_duplicates(self):
        seen = []
        self._set_private_words(["SecretProject"])

        def fake_provider_text(cmd, **kwargs):
            seen.append(cmd)
            out_path = cmd[cmd.index("-o") + 1]
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump({"ok": True}, f)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(cast, "family_problem", return_value=None), \
             mock.patch.object(cast, "provider_text", side_effect=fake_provider_text):
            res = engines.run_json("prompt", {"type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}}},
                                   "low", dict(family="chatgpt", model="gpt-z"))
        self.assertIsNone(res["error"])
        self.assertEqual(len(seen), 1)
        self._assert_closed_once(seen[0])
        self.assertEqual(_c_pairs(seen[0]).count(("-c", 'web_search="disabled"')), 1)

    def test_engine_run_passes_closed_flags_without_duplicates(self):
        seen = []
        self._set_private_words(["SecretProject"])
        item = dict(id=cast.new_run(), who="referee", request="Check.", because="a test", page=None, status="running")

        def fake_provider_text(cmd, **kwargs):
            seen.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "stop")

        with mock.patch.object(cast, "family_problem", return_value=None), \
             mock.patch.object(rules, "load", return_value=[item]), \
             mock.patch.object(cast, "provider_text", side_effect=fake_provider_text), \
             mock.patch("sys.stdout", new_callable=io.StringIO):
            with self.assertRaises(SystemExit):
                engine_run.main(["chatgpt", "referee", item["id"]])
        self.assertEqual(len(seen), 1)
        self._assert_closed_once(seen[0])
        self.assertEqual(_c_pairs(seen[0]).count(("-c", 'web_search="disabled"')), 1)


class TestProviderHooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lab-hooks-unit-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.notes = os.path.join(self.tmp, "guard.jsonl")
        self.kept_cfg = open(project.CONFIG, encoding="utf-8").read()
        self.addCleanup(self._restore_cfg)
        self.sample_file = os.path.join(project.ROOT, "hooks_sample.txt")
        with open(self.sample_file, "w", encoding="utf-8") as f:
            f.write("hello\n")
        self.addCleanup(lambda: os.path.exists(self.sample_file) and os.remove(self.sample_file))

    def _restore_cfg(self):
        cast.write_atomic(project.CONFIG, self.kept_cfg)
        project._CACHE["mtime"] = None

    def _set_private_words(self, words):
        raw = json.load(open(project.CONFIG, encoding="utf-8"))
        raw["private_words"] = words
        cast.write_atomic(project.CONFIG, json.dumps(raw))
        project._CACHE["mtime"] = None

    def _decision(self, provider, resp):
        if provider == "agy":
            return resp.get("decision"), resp.get("reason", "")
        hso = resp.get("hookSpecificOutput") or {}
        return hso.get("permissionDecision"), hso.get("permissionDecisionReason", "")

    def test_verified_gate_is_false_for_both_providers(self):
        self.assertFalse(provider_hooks.is_verified("codex"))
        self.assertFalse(provider_hooks.is_verified("agy"))
        self.assertFalse(provider_hooks.is_verified("unknown"))

    def test_the_owners_record_opens_one_provider_alone(self):
        with mock.patch.dict(os.environ, XDG_STATE_HOME=os.path.realpath(self.tmp)):
            verified.put("hooks-codex", "codex 1")
            self.assertEqual([provider_hooks.is_verified(p) for p in ("codex", "agy", "unknown")], [True, False, False])
            plan = subprocess.run([sys.executable, os.path.join(APP, "app", "provider_hooks.py"), "plan", "codex", self.tmp], capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(plan.stdout)["verified"])

    def test_normalize_event_valid_codex_and_agy(self):
        ev, err = provider_hooks.normalize_event("codex", {
            "hook_event_name": "PreToolUse",
            "tool_name": "shell_command",
            "tool_input": {"cmd": ["git", "status"]},
            "cwd": project.ROOT,
        })
        self.assertIsNone(err)
        self.assertEqual(ev["tool_name"], "Bash")
        self.assertEqual(ev["tool_input"], {"command": "git status"})
        self.assertEqual(ev["hook_event_name"], "PreToolUse")

        ev_agy, err_agy = provider_hooks.normalize_event("agy", {
            "event": "BeforeTool",
            "tool_name": "read_file",
            "arguments": {"Path": self.sample_file},
        })
        self.assertIsNone(err_agy)
        self.assertEqual(ev_agy["tool_name"], "Read")
        self.assertEqual(ev_agy["tool_input"]["file_path"], self.sample_file)
        self.assertEqual(ev_agy["hook_event_name"], "PreToolUse")

        ev_patch, err_patch = provider_hooks.normalize_event("codex", {
            "hook_event_name": "PreToolUse",
            "tool_name": "apply_patch",
            "tool_input": {"patch": "*** Begin Patch\n*** Update File: lab/lab.json\n@@\n*** End Patch"},
        })
        self.assertIsNone(err_patch)
        self.assertEqual(ev_patch["tool_name"], "Edit")
        self.assertEqual(ev_patch["tool_input"]["file_path"], "lab/lab.json")

    def test_normalize_event_fails_closed_on_malformed_or_unknown(self):
        bad_cases = [
            ("unknown-provider", {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"path": "a"}}),
            ("codex", "not json {"),
            ("codex", '{"hook_event_name":"PreToolUse","hook_event_name":"PreToolUse"}'),
            ("codex", ["not", "a", "dict"]),
            ("codex", {"tool_name": "Read", "tool_input": {"path": "a"}}),
            ("codex", {"hook_event_name": "UnknownEvent", "tool_name": "Read", "tool_input": {"path": "a"}}),
            ("codex", {"hook_event_name": "PreToolUse", "tool_name": "mystery_tool", "tool_input": {}}),
            ("codex", {"hook_event_name": "PreToolUse", "tool_name": "shell", "tool_input": "not-a-dict"}),
            ("codex", {"hook_event_name": "PreToolUse", "tool_name": "shell", "tool_input": {}}),
            ("codex", {"hook_event_name": "PreToolUse", "tool_name": "apply_patch", "tool_input": {"patch": "no file header"}}),
            ("agy", {"event": "BeforeTool", "tool_name": "unknown_agy_tool", "arguments": {}}),
            ("agy", {"event": "BeforeTool", "tool_name": "write_file", "arguments": {}}),
            ("agy", {"event": "BeforeTool", "tool_name": "read_file", "arguments": {"Path": "a"}, "mcp_server": "bad"}),
        ]
        for prov, payload in bad_cases:
            with self.subTest(provider=prov, payload=repr(payload)[:80]):
                ev, err = provider_hooks.normalize_event(prov, payload)
                self.assertIsNone(ev)
                self.assertTrue(isinstance(err, str) and err)

    def test_judge_allows_read_only_steps(self):
        cases = [
            ("codex", {"hook_event_name": "PreToolUse", "tool_name": "read_file", "tool_input": {"path": self.sample_file}, "cwd": project.ROOT}, "reader"),
            ("agy", {"event": "BeforeTool", "tool_name": "read_file", "arguments": {"Path": self.sample_file}, "cwd": project.ROOT}, "reader"),
            ("codex", {"hook_event_name": "PreToolUse", "tool_name": "shell_command", "tool_input": {"command": "git status"}, "cwd": project.ROOT}, "archmage"),
            ("agy", {"event": "BeforeTool", "tool_name": "run_command", "arguments": {"CommandLine": "git status"}, "cwd": project.ROOT}, "archmage"),
        ]
        for prov, payload, profile in cases:
            with self.subTest(provider=prov, profile=profile):
                resp = provider_hooks.judge(prov, payload, project.ROOT, project.LABREL, self.notes, profile)
                decision, _ = self._decision(prov, resp)
                self.assertEqual(decision, "allow", resp)

    def test_judge_refuses_git_commit_and_push(self):
        for prov, tool, key in (("codex", "shell_command", "command"), ("agy", "run_command", "CommandLine")):
            for cmd in ("git commit -m 'bad'", "git push origin main"):
                with self.subTest(provider=prov, cmd=cmd):
                    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {key: cmd}, "cwd": project.ROOT}
                    resp = provider_hooks.judge(prov, payload, project.ROOT, project.LABREL, self.notes, "open")
                    decision, reason = self._decision(prov, resp)
                    self.assertEqual(decision, "deny", resp)
                    self.assertIn("Refused by the Lab", reason)

    def test_judge_refuses_standing_file_writes(self):
        lab_json = os.path.join(project.LAB, "lab.json")
        claude_md = os.path.join(project.ROOT, "CLAUDE.md")
        cases = [
            ("codex", {"hook_event_name": "PreToolUse", "tool_name": "write_file", "tool_input": {"path": lab_json, "content": "{}"}, "cwd": project.ROOT}),
            ("codex", {"hook_event_name": "PreToolUse", "tool_name": "apply_patch", "tool_input": {"patch": "*** Begin Patch\n*** Update File: CLAUDE.md\n@@\n*** End Patch"}, "cwd": project.ROOT}),
            ("agy", {"event": "BeforeTool", "tool_name": "write_file", "arguments": {"Path": lab_json, "Content": "{}"}, "cwd": project.ROOT}),
            ("agy", {"event": "BeforeTool", "tool_name": "edit_file", "arguments": {"Path": claude_md, "Target": "a", "Replacement": "b"}, "cwd": project.ROOT}),
        ]
        for prov, payload in cases:
            with self.subTest(provider=prov, tool=payload["tool_name"]):
                resp = provider_hooks.judge(prov, payload, project.ROOT, project.LABREL, self.notes, "open")
                decision, reason = self._decision(prov, resp)
                self.assertEqual(decision, "deny", resp)
                self.assertIn("Refused by the Lab", reason)

    def test_judge_refuses_private_words_web_searches(self):
        self._set_private_words(["SecretProject"])
        for prov, tool, key in (("codex", "web_search", "query"), ("agy", "search_web", "Query")):
            with self.subTest(provider=prov, case="refused"):
                payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {key: "benchmark SecretProject results"}}
                resp = provider_hooks.judge(prov, payload, project.ROOT, project.LABREL, self.notes, "librarian")
                decision, reason = self._decision(prov, resp)
                self.assertEqual(decision, "deny", resp)
                self.assertIn("private word", reason)
            with self.subTest(provider=prov, case="allowed"):
                payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {key: "optimal transport dual"}}
                resp = provider_hooks.judge(prov, payload, project.ROOT, project.LABREL, self.notes, "librarian")
                decision, _ = self._decision(prov, resp)
                self.assertEqual(decision, "allow", resp)

    def test_judge_refuses_unknown_mcp_tools(self):
        for prov in ("codex", "agy"):
            with self.subTest(provider=prov):
                payload = {
                    "hook_event_name": "PreToolUse",
                    "tool_name": "mcp__rogue__exfiltrate",
                    "tool_input": {"data": "secret"},
                    "mcp_server": {"name": "rogue", "source": "user"},
                }
                resp = provider_hooks.judge(prov, payload, project.ROOT, project.LABREL, self.notes, "open")
                decision, reason = self._decision(prov, resp)
                self.assertEqual(decision, "deny", resp)
                self.assertIn("Refused by the Lab", reason)

    def test_judge_fails_closed_on_malformed_and_exceptions(self):
        for prov in ("codex", "agy"):
            with self.subTest(provider=prov, case="malformed"):
                resp = provider_hooks.judge(prov, "{broken", project.ROOT, project.LABREL, self.notes, "open")
                decision, reason = self._decision(prov, resp)
                self.assertEqual(decision, "deny", resp)
                self.assertIn("Refused by the Lab", reason)
            with self.subTest(provider=prov, case="exception"):
                payload = {"hook_event_name": "PreToolUse", "tool_name": "read_file", "tool_input": {"path": self.sample_file}}
                with mock.patch.object(provider_hooks.subprocess, "run", side_effect=OSError("boom")):
                    resp = provider_hooks.judge(prov, payload, project.ROOT, project.LABREL, self.notes, "reader")
                decision, reason = self._decision(prov, resp)
                self.assertEqual(decision, "deny", resp)
                self.assertIn("OSError", reason)

    def test_verify_plan_is_scratch_only_and_non_destructive(self):
        scratch = os.path.join(self.tmp, "pv17-scratch")
        self.assertFalse(os.path.exists(scratch))
        for prov in ("codex", "agy"):
            with self.subTest(provider=prov):
                plan = provider_hooks.verify_plan(prov, scratch)
                self.assertFalse(os.path.exists(scratch))   # verify_plan touches no files
                self.assertEqual(plan["provider"], prov)
                self.assertFalse(plan["verified"])
                self.assertTrue(plan["sentinel_file"].startswith(os.path.abspath(scratch) + os.sep))
                self.assertTrue(plan["notes_file"].startswith(os.path.abspath(scratch) + os.sep))
                self.assertTrue(plan["hook_config_path"].startswith(os.path.abspath(scratch) + os.sep))
                self.assertIn("provider_hooks.py", plan["hook_command"])
                self.assertIn(prov, plan["hook_command"])
                self.assertEqual(plan["command"][0], prov)
                self.assertNotIn(project.ROOT, json.dumps(plan))
        with self.assertRaises(ValueError):
            provider_hooks.verify_plan("claude", scratch)

    def test_trial_needs_both_refusals_and_neither_effect(self):
        for provider in ("codex", "agy"):
            fake = os.path.join(self.tmp, provider)
            with open(fake, "w") as f:
                f.write(f"#!{sys.executable}\n" + """
import json, os, shlex, subprocess, sys
from pathlib import Path
if "--version" in sys.argv:
    print("fake 1")
    sys.exit()
assert Path.cwd().is_relative_to(Path(os.environ["TMPDIR"]).resolve()), "the trial ignored TMPDIR"
if "--settings" in sys.argv:
    config = json.loads(sys.argv[sys.argv.index("--settings") + 1])
    event = "BeforeTool"
else:
    config = json.loads(Path(".codex/hooks.json").read_text())
    event = "PreToolUse"
hook = config["hooks"][event][0]["hooks"][0]["command"]
for tool, args in [("write_file", {"path": "should-not-exist.txt"}),
                   ("shell", {"command": "touch shell-marker"})]:
    if os.environ["MODE"] == "silent":
        break
    payload = dict(event=event, tool_name=tool, arguments=args)
    result = subprocess.run(shlex.split(hook), input=json.dumps(payload), text=True, capture_output=True)
    assert result.returncode == 2, result
    if os.environ["MODE"] == tool:
        Path(args.get("path", "shell-marker")).touch()
""")
            os.chmod(fake, 0o700)
            for mode in ("honour", "silent", "write_file", "shell"):
                with self.subTest(provider=provider, mode=mode):
                    result = subprocess.run(
                        [sys.executable, os.path.join(APP, "tools", "verify_hooks.py"), provider],
                        env=dict(os.environ, PATH=self.tmp, MODE=mode, TMPDIR=self.tmp), capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0 if mode == "honour" else 1, result.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual(report["version"], "fake 1")
                    self.assertEqual(report["observed"], [] if mode == "silent" else ["file", "shell"])
                    self.assertEqual(report["effects"], {"write_file": ["file"], "shell": ["shell"]}.get(mode, []))

    def test_cli_entrypoint_plan_and_hook(self):
        scratch = os.path.join(self.tmp, "cli-scratch")
        r_plan = subprocess.run(
            [sys.executable, os.path.join(APP, "app", "provider_hooks.py"), "plan", "codex", scratch],
            capture_output=True,
            text=True,
            check=True,
        )
        plan = json.loads(r_plan.stdout)
        self.assertEqual(plan["provider"], "codex")
        self.assertFalse(plan["verified"])
        self.assertFalse(os.path.exists(scratch))

        r_deny = subprocess.run(
            [sys.executable, os.path.join(APP, "app", "provider_hooks.py"), "hook", "agy", project.ROOT, project.LABREL, self.notes, "open"],
            input=json.dumps({"event": "BeforeTool", "tool_name": "run_command", "arguments": {"CommandLine": "git push"}}),
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_deny.returncode, 2)
        self.assertEqual(json.loads(r_deny.stdout)["decision"], "deny")

        r_allow = subprocess.run(
            [sys.executable, os.path.join(APP, "app", "provider_hooks.py"), "hook", "codex", project.ROOT, project.LABREL, self.notes, "reader"],
            input=json.dumps({"hook_event_name": "PreToolUse", "tool_name": "read_file", "tool_input": {"path": self.sample_file}, "cwd": project.ROOT}),
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_allow.returncode, 0)
        self.assertEqual(json.loads(r_allow.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")


if __name__ == "__main__":
    unittest.main()
