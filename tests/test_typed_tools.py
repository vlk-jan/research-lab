"""Tests for MT-3 (guard rules for mcp__lab__* typed tools) and offline MT-2 (reviewer declarations, check, opt-in --mcp-config)."""
import atexit
import contextlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(TESTS_DIR)
for _p in (TESTS_DIR, os.path.join(APP, "tools"), os.path.join(APP, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
if "project" not in sys.modules:   # tools read LAB_DIR once: share one temp Lab across test modules
    TMP = tempfile.mkdtemp(prefix="lab-test-typed-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"],
                   check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import cast  # noqa: E402
import guard  # noqa: E402
import labmcp  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import send  # noqa: E402
import server  # noqa: E402
import tool_schema  # noqa: E402
import work  # noqa: E402
from test_tool_schema import SAMPLES  # noqa: E402

PROFILES = ("archmage", "open", "steward", "librarian", "librarian-check",
            "arithmancer", "arithmancer-check", "duelist", "duelist-check", "reader")
ABSENT = object()   # a call whose server is not named at all


class TypedToolsGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="lab-typed-guard-"))
        self.enterContext(mock.patch.object(guard, "signal"))
        self.enterContext(mock.patch.object(guard, "TOOLS", guard.TOOLS.copy()))
        self.enterContext(mock.patch.dict(os.environ, LAB_HAND_SCRATCH=""))
        self._n = 0

    def judged(self, tool_name, tool_input, profile="archmage", **extra):
        self._n += 1
        notes = os.path.join(self.tmp, f"notes_{self._n}.jsonl")
        if tool_name.startswith("mcp__"):   # as Claude Code names a server of --mcp-config; ABSENT leaves the field out
            extra.setdefault("mcp_server", dict(name=tool_name.split("__")[1], source="dynamic"))
            if extra["mcp_server"] is ABSENT:
                del extra["mcp_server"]
        payload = dict(hook_event_name="PreToolUse", tool_name=tool_name, tool_input=tool_input, cwd=project.ROOT, **extra)
        with mock.patch.object(sys, "argv", ["guard.py", project.ROOT, project.LABREL, notes, profile, APP]), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = guard.main()
        entries = [json.loads(ln) for ln in open(notes, encoding="utf-8") if ln.strip()] if os.path.exists(notes) else []
        return code != 0, err.getvalue(), entries

    def test_lab_tools_and_profiles_match_schema_and_labmcp(self):
        self.assertEqual(set(guard.LAB_TOOLS), set(tool_schema.TOOLS))
        for profile in (*PROFILES, "nobody"):
            expected = labmcp.allowed_tools(profile=profile)
            actual = {n for n in tool_schema.TOOLS if guard.typed("mcp__lab__" + n, profile)}
            self.assertEqual(actual, expected, profile)

    def test_unknown_and_rogue_mcp_tools_refused_in_every_profile(self):
        bad_tools = (
            "mcp__other__x", "mcp__other__work", "mcp__LAB__work",
            "mcp__lab__bogus", "mcp__lab__work_list", "mcp__lab__commit_propose",
            "mcp__lab__experiment_launch", "mcp__lab__", "mcp__lab__work ",
        )
        bad_sources = (
            dict(name="lab", source="project"),
            dict(name="lab", source="user"),
            dict(name="lab", source="agent"),
            dict(name="lab"),   # missing source
            dict(name="other", source="dynamic"),
            "lab",
            None,
        )
        valid_work = dict(status="start", name="check")
        for profile in (*PROFILES, "nobody"):
            for extra in ({}, dict(agent_id="a1", agent_type="hand")):
                for tool in bad_tools:
                    bad, err, notes = self.judged(tool, {}, profile, **extra)
                    self.assertTrue(bad, (tool, profile, extra))
                    self.assertEqual([n["blocked"] for n in notes], [tool])
                for src in bad_sources:
                    bad, err, notes = self.judged("mcp__lab__work", valid_work, profile, mcp_server=src, **extra)
                    self.assertTrue(bad, (src, profile, extra))
                    self.assertIn("dynamic", err)
                # Rogue server on unknown tool name as well (e.g. mcp__lab__work_list)
                bad, _, _ = self.judged("mcp__lab__work_list", {}, profile, mcp_server=dict(name="lab"), **extra)
                self.assertTrue(bad, (profile, extra))

    def test_a_call_that_does_not_name_its_server_is_refused(self):
        for profile in ("open", "archmage"):
            bad, err, _ = self.judged("mcp__lab__work", dict(status="start", name="x"), profile)
            self.assertFalse(bad, (profile, err))
            bad, err, notes = self.judged("mcp__lab__work", dict(status="start", name="x"), profile, mcp_server=ABSENT)
            self.assertTrue(bad, profile)
            self.assertIn("dynamic", err)
            self.assertEqual([n["blocked"] for n in notes], ["mcp__lab__work"])

    def test_profile_allowlists_and_helpers_enforced(self):
        # Tools outside each profile's allowlist are refused
        for profile in PROFILES:
            allowed = labmcp.allowed_tools(profile=profile)
            for name, (args, _) in SAMPLES.items():
                if name == "work" and profile == "archmage":
                    args = dict(status="start", name="x")
                bad, err, notes = self.judged("mcp__lab__" + name, args, profile, mcp_server=dict(name="lab", source="dynamic"))
                if name in allowed:
                    self.assertFalse(bad, (name, profile, err))
                else:
                    self.assertTrue(bad, (name, profile))
                    self.assertEqual([n["blocked"] for n in notes], ["mcp__lab__" + name])
        # Searcher and web-fetch helpers get NO typed tools even in open or archmage
        for helper in ("searcher", "web-fetch"):
            for profile in ("open", "archmage", "librarian"):
                bad, _, _ = self.judged("mcp__lab__work", dict(status="start", name="x"), profile, agent_id="a1", agent_type=helper)
                self.assertTrue(bad, (helper, profile))
        # A reviewer helper inside an archmage session is restricted to the intersection of both profiles
        bad, _, _ = self.judged("mcp__lab__library_check", {}, "archmage", agent_id="a1", agent_type="review-citations")
        self.assertTrue(bad)
        bad, err, _ = self.judged("mcp__lab__work", dict(status="start", name="x"), "archmage", agent_id="a1", agent_type="review-citations")
        self.assertFalse(bad, err)
        # A reviewer helper inside an open session keeps its own advisor-check allowlist
        bad, _, _ = self.judged("mcp__lab__experiment_settle", dict(experiment="e"), "open", agent_id="a1", agent_type="review-citations")
        self.assertTrue(bad)
        bad, err, _ = self.judged("mcp__lab__library_check", {}, "open", agent_id="a1", agent_type="review-citations")
        self.assertFalse(bad, err)

    def test_schema_path_and_malformed_payload_checks(self):
        # Malformed tool_input
        for bad_inp in ("x", ["x"], None):
            bad, _, _ = self.judged("mcp__lab__work", bad_inp, "open")
            self.assertTrue(bad, bad_inp)
        # Missing required fields / unknown fields / leading dash / bad enum
        for tool, inp in (
            ("mcp__lab__work", dict(status="done")),   # missing name
            ("mcp__lab__work", dict(status="bogus", name="x")),   # invalid enum
            ("mcp__lab__work", dict(status="done", name="x", extra="y")),   # unknown field
            ("mcp__lab__work", dict(status="done", name="-flag")),   # leading dash
            ("mcp__lab__experiment_flag_close", dict(flag="add", state="fixed", reason="r")),   # subcommand collision
            ("mcp__lab__machine_log", dict(machine="box1", experiment="exp1", path="../secret.txt")),   # unsafe remote path
        ):
            bad, err, _ = self.judged(tool, inp, "open")
            self.assertTrue(bad, (tool, inp, err))
        # Path traversal and symlink escape
        outside = os.path.join(self.tmp, "outside.md")
        with open(outside, "w", encoding="utf-8") as fh:
            fh.write("secret")
        link_name = "escape_link_typed_test.md"
        link_path = os.path.join(project.ROOT, link_name)
        if os.path.lexists(link_path):
            os.remove(link_path)
        os.symlink(outside, link_path)
        self.addCleanup(lambda: os.path.lexists(link_path) and os.remove(link_path))
        for bad_path in ("../outside.md", "/etc/passwd", link_name):
            bad, err, _ = self.judged("mcp__lab__work", dict(status="done", name="x", page=bad_path), "open")
            self.assertTrue(bad, (bad_path, err))
            bad, err, _ = self.judged("mcp__lab__write", {"task": "summarize", "from": [bad_path]}, "archmage")
            self.assertTrue(bad, (bad_path, err))

    def test_work_ruling_and_git_rules_enforced(self):
        # Invalid ruling combinations refused by tool_schema.problem
        bad, err, _ = self.judged("mcp__lab__work", dict(status="done", name="x", ruling="not yet"), "open")
        self.assertTrue(bad); self.assertIn("blocking", err)
        bad, _, _ = self.judged("mcp__lab__work", dict(status="done", name="x", ruling="fine", blocking=["p"]), "open")
        self.assertTrue(bad)
        # Launch ruling refused for non-referee helpers and non-open profiles
        bad, err, _ = self.judged("mcp__lab__work", dict(status="done", name="x", ruling="may launch"), "open", agent_id="a1", agent_type="review-speed")
        self.assertTrue(bad); self.assertIn("referee", err)
        bad, _, _ = self.judged("mcp__lab__work", dict(status="done", name="x", ruling="may launch"), "librarian-check")
        self.assertTrue(bad)
        # Shared turn (archmage) cannot attribute a review ruling
        bad, err, _ = self.judged("mcp__lab__work", dict(status="done", name="x", ruling="fine"), "archmage")
        self.assertTrue(bad); self.assertIn("shared turn", err)
        # Referee helper or open rule run may issue a valid launch ruling
        bad, err, _ = self.judged("mcp__lab__work", dict(status="done", name="x", ruling="may launch"), "open", agent_id="a1", agent_type="review-referee")
        self.assertFalse(bad, err)
        bad, err, _ = self.judged("mcp__lab__work", dict(status="done", name="x", ruling="not yet", blocking=["fix bar"]), "open")
        self.assertFalse(bad, err)
        # Git steps inside typed tool arguments are still caught by git_refusal in every profile allowing work
        for profile in ("archmage", "open", "steward", "librarian", "arithmancer", "duelist"):
            bad, err, notes = self.judged("mcp__lab__work", dict(status="done", name="x", note="run `git push`"), profile)
            self.assertTrue(bad, profile)
            self.assertIn("only the owner commits", err)
            self.assertIs(notes[0].get("git"), True)

    def test_refusal_names_allowed_typed_tools_for_profile(self):
        for profile in ("archmage", "steward", "librarian", "arithmancer", "duelist"):
            expected = labmcp.allowed_tools(profile=profile)
            # Refusal of a disallowed Bash command names the allowed typed tools
            bad, err, _ = self.judged("Bash", dict(command="make"), profile)
            self.assertTrue(bad, profile)
            self.assertEqual(set(re.findall(r"mcp__lab__(\w+)", err)), expected, profile)
            # Refusal of a disallowed MCP tool also names the allowed typed tools
            bad, err, _ = self.judged("mcp__lab__experiment_settle", dict(experiment="e"), profile)
            self.assertTrue(bad, profile)
            self.assertIn("Typed tools on the list for this run:", err)
            listed = err.split("Typed tools on the list for this run:", 1)[1]
            self.assertEqual(set(re.findall(r"mcp__lab__(\w+)", listed)), expected, profile)
        # Helper inside archmage turn sees only the intersection
        bad, err, _ = self.judged("Bash", dict(command="make"), "archmage", agent_id="a1", agent_type="review-citations")
        self.assertTrue(bad)
        self.assertEqual(set(re.findall(r"mcp__lab__(\w+)", err)), {"work", "ask"})


class OfflineMT2Wiring(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="lab-mt2-"))
        self.user_settings = os.path.join(self.tmp, "user-settings.json")
        with open(self.user_settings, "w", encoding="utf-8") as fh:
            json.dump({}, fh)
        self.enterContext(mock.patch.object(server.castlib, "USER_SETTINGS", self.user_settings))
        self.enterContext(mock.patch.object(server, "guard_home", return_value=self.tmp))
        self.enterContext(mock.patch.object(server, "guard_install", lambda: None))
        self.enterContext(mock.patch.dict(server.GUARD_HOOK, path=os.path.join(APP, "app", "guard.py")))

    def test_arch_guard_keeps_mcp_config_off_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LAB_ENABLE_TYPED_TOOLS", None)
            args, notes = server.arch_guard("mt2off", "archmage")
            self.addCleanup(server.drop_notes, notes)
            self.assertNotIn("--mcp-config", args)
            self.assertIn("--strict-mcp-config", args)
            self.assertFalse(os.path.exists(server.mcp_file(notes)))
            settings = json.load(open(args[args.index("--settings") + 1], encoding="utf-8"))
            self.assertNotIn("enableArtifact", settings)

    def test_arch_guard_writes_0600_mcp_config_when_enabled_and_drop_notes_cleans_it(self):
        with mock.patch.dict(os.environ, {"LAB_ENABLE_TYPED_TOOLS": "1"}):
            for profile in ("archmage", "steward", "librarian", "open"):
                args, notes = server.arch_guard(f"mt2_{profile}", profile)
                self.assertIn("--mcp-config", args)
                self.assertIn("--strict-mcp-config", args)
                mp = args[args.index("--mcp-config") + 1]
                self.assertEqual(mp, server.mcp_file(notes))
                self.assertTrue(os.path.isfile(mp))
                self.assertEqual(stat.S_IMODE(os.stat(mp).st_mode), 0o600)
                cfg = json.load(open(mp, encoding="utf-8"))
                self.assertEqual(set(cfg["mcpServers"]), {"lab"})
                srv_args = cfg["mcpServers"]["lab"]["args"]
                self.assertIn("--profile", srv_args)
                self.assertEqual(srv_args[srv_args.index("--profile") + 1], profile)
                tools_csv = srv_args[srv_args.index("--tools") + 1]
                self.assertEqual(set(tools_csv.split(",")), set(labmcp.allowed_tools(profile=profile)))
                settings = json.load(open(args[args.index("--settings") + 1], encoding="utf-8"))
                self.assertIs(settings["enableArtifact"], False)
                server.drop_notes(notes)
                self.assertFalse(os.path.exists(mp))
                self.assertFalse(os.path.exists(notes.removesuffix(".jsonl") + ".settings.json"))
            # Reader profile gets no MCP config even when enabled
            args, notes = server.arch_guard("mt2_reader", "reader")
            self.addCleanup(server.drop_notes, notes)
            self.assertNotIn("--mcp-config", args)
            self.assertFalse(os.path.exists(server.mcp_file(notes)))
            settings = json.load(open(args[args.index("--settings") + 1], encoding="utf-8"))
            self.assertIs(settings["enableArtifact"], False)

    def test_reviewer_templates_and_check_note(self):
        folder = os.path.join(APP, "template", "agents")
        for fname in os.listdir(folder):
            if not fname.endswith(".md"):
                continue
            text = open(os.path.join(folder, fname), encoding="utf-8").read()
            self.assertEqual("mcp__lab__*" in text, fname.startswith("review-"), fname)
        c = cast.registry()["speed"]
        path = os.path.join(project.ROOT, ".claude", "agents", c["subagent"] + ".md")
        orig = open(path, encoding="utf-8").read()
        self.addCleanup(cast.write_atomic, path, orig)

        def notes():
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.bad = server.check()
            return [ln for ln in buf.getvalue().splitlines() if "mcp__lab__" in ln]

        # Ensure baseline has mcp__lab__* (temp proj initialized from current template)
        self.assertEqual(notes(), [])
        base_bad = self.bad
        # Removing mcp__lab__* from an edited reviewer produces a NOTE (not counted as a problem)
        cast.write_atomic(path, orig.replace(", mcp__lab__*", ""))
        got = notes()
        self.assertEqual(len(got), 1, got)
        self.assertTrue(got[0].startswith("NOTE "))
        self.assertIn(f".claude/agents/{c['subagent']}.md", got[0])
        self.assertEqual(self.bad, base_bad)
        # Removing tools: entirely means the reviewer inherits all tools -> no note
        cast.write_atomic(path, "\n".join(ln for ln in orig.splitlines() if not ln.startswith("tools:")))
        self.assertEqual(notes(), [])


class TypedToolsOnlyMode(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="lab-typed-only-"))
        self.enterContext(mock.patch.object(guard, "signal"))
        self.enterContext(mock.patch.object(guard, "TOOLS", guard.TOOLS.copy()))
        self.enterContext(mock.patch.dict(os.environ, LAB_HAND_SCRATCH=""))
        self._n = 0

    def judged(self, tool_name, tool_input, profile="archmage", app_arg=APP, **extra):
        self._n += 1
        notes = os.path.join(self.tmp, f"notes_{self._n}.jsonl")
        if tool_name.startswith("mcp__"):   # as Claude Code names a server of --mcp-config; ABSENT leaves the field out
            extra.setdefault("mcp_server", dict(name=tool_name.split("__")[1], source="dynamic"))
            if extra["mcp_server"] is ABSENT:
                del extra["mcp_server"]
        payload = dict(hook_event_name="PreToolUse", tool_name=tool_name, tool_input=tool_input, cwd=project.ROOT, **extra)
        argv = ["guard.py", project.ROOT, project.LABREL, notes, profile]
        if app_arg is not None:
            argv.append(app_arg)
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = guard.main()
        entries = [json.loads(ln) for ln in open(notes, encoding="utf-8") if ln.strip()] if os.path.exists(notes) else []
        return code != 0, err.getvalue(), entries

    def test_unset_typed_tools_only_preserves_shell_calls(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LAB_TYPED_TOOLS_ONLY", None)
            cases = (
                ("archmage", f"python3 {project.LABREL}/tools/work.py list"),
                ("archmage", f"python3 {project.LABREL}/tools/line.py list"),
                ("steward", f"python3 {project.LABREL}/tools/work.py list"),
                ("steward", f"python3 {project.LABREL}/tools/line.py list"),
                ("librarian", f"python3 {project.LABREL}/tools/work.py list"),
                ("librarian", f"python3 {project.LABREL}/tools/discuss.py list"),
                ("arithmancer", f"python3 {project.LABREL}/tools/discuss.py list"),
                ("duelist", f"python3 {project.LABREL}/tools/discuss.py list"),
            )
            for profile, cmd in cases:
                bad, err, _ = self.judged("Bash", dict(command=cmd), profile)
                self.assertFalse(bad, (profile, cmd, err))

    def test_typed_tools_only_refuses_covered_shell_calls_with_exact_mcp_name(self):
        refused_cases = (
            ("archmage", f"python3 {project.LABREL}/tools/work.py list", "mcp__lab__work"),
            ("archmage", f"python3 {project.LABREL}/tools/line.py list", "mcp__lab__line_list"),
            ("archmage", f"python3 {project.LABREL}/tools/send.py list", "mcp__lab__send_list"),
            ("archmage", f"python3 {project.LABREL}/tools/experiment.py status exp1", "mcp__lab__experiment_status"),
            ("archmage", f"python3 {project.LABREL}/tools/ask.py librarian 'check this'", "mcp__lab__ask"),
            ("archmage", f"python3 {project.LABREL}/tools/write.py 'summarize'", "mcp__lab__write"),
            ("steward", f"python3 {project.LABREL}/tools/work.py list", "mcp__lab__work"),
            ("steward", f"python3 {project.LABREL}/tools/chatelaine.py list", "mcp__lab__chatelaine_list"),
            ("steward", f"python3 {project.LABREL}/tools/chatelaine.py check", "mcp__lab__chatelaine_check"),
            ("steward", f"python3 {project.LABREL}/tools/line.py list", "mcp__lab__line_list"),
            ("steward", f"python3 {project.LABREL}/tools/experiment.py status exp1", "mcp__lab__experiment_status"),
            ("steward", f"python3 {project.LABREL}/tools/experiment.py approved exp1", "mcp__lab__experiment_approved"),
            ("steward", f"python3 {project.LABREL}/tools/experiment.py flag list", "mcp__lab__experiment_flag_list"),
            ("librarian", f"python3 {project.LABREL}/tools/discuss.py list", "mcp__lab__discuss_list"),
            ("librarian", f"python3 {project.LABREL}/tools/library.py check", "mcp__lab__library_check"),
            ("librarian-check", f"python3 {project.LABREL}/tools/discuss.py list", "mcp__lab__discuss_list"),
            ("arithmancer", f"python3 {project.LABREL}/tools/notation.py list", "mcp__lab__notation_list"),
            ("arithmancer-check", f"python3 {project.LABREL}/tools/edit.py equation c1", "mcp__lab__edit_equation"),
            ("duelist", f"python3 {project.LABREL}/tools/propose.py list", "mcp__lab__propose_list"),
            ("duelist-check", f"python3 {project.LABREL}/tools/discuss.py list", "mcp__lab__discuss_list"),
        )
        with mock.patch.dict(os.environ, {"LAB_TYPED_TOOLS_ONLY": "1"}):
            for profile, cmd, expected_tool in refused_cases:
                bad, err, notes = self.judged("Bash", dict(command=cmd), profile)
                self.assertTrue(bad, (profile, cmd))
                self.assertIn(expected_tool, err, (profile, cmd, err))
                self.assertIn("LAB_TYPED_TOOLS_ONLY=1", err, (profile, cmd, err))
                self.assertEqual([n["blocked"] for n in notes], ["Bash"])
            # Typed MCP calls themselves still pass when LAB_TYPED_TOOLS_ONLY=1
            for profile, tool, args in (
                ("archmage", "mcp__lab__line_list", {}),
                ("steward", "mcp__lab__chatelaine_list", {}),
                ("librarian", "mcp__lab__discuss_list", {}),
                ("arithmancer", "mcp__lab__work", dict(status="start", name="x")),
            ):
                bad, err, _ = self.judged(tool, args, profile, mcp_server=dict(name="lab", source="dynamic"))
                self.assertFalse(bad, (profile, tool, err))
            # Standalone fallback without app arg still enforces LAB_TYPED_TOOLS_ONLY=1
            bad, err, _ = self.judged("Bash", dict(command=f"python3 {project.LABREL}/tools/line.py list"), "archmage", app_arg=None)
            self.assertTrue(bad)
            self.assertIn("mcp__lab__line_list", err)

    def test_typed_tools_only_allows_uncovered_verbs_git_and_open_hands(self):
        allowed_cases = (
            ("archmage", "git status", {}),
            ("archmage", "ls", {}),
            ("archmage", f"python3 {project.LABREL}/tools/experiment.py score exp1 --partial 'interrupted'", {}),
            ("steward", "git status", {}),
            ("steward", f"python3 {project.LABREL}/tools/commit.py status", {}),
            ("librarian", "git status", {}),
            ("open", f"python3 {project.LABREL}/tools/work.py list", {}),
            ("open", f"python3 {project.LABREL}/tools/experiment.py ready", {}),
            ("archmage", f"python3 {project.LABREL}/tools/work.py list", dict(agent_id="h1", agent_type="hand")),
            ("archmage", f"python3 {project.LABREL}/tools/experiment.py ready", dict(agent_id="h1", agent_type="hand")),
        )
        with mock.patch.dict(os.environ, {"LAB_TYPED_TOOLS_ONLY": "1"}):
            for profile, cmd, extra in allowed_cases:
                bad, err, _ = self.judged("Bash", dict(command=cmd), profile, **extra)
                self.assertFalse(bad, (profile, cmd, extra, err))
            # Disallowed uncovered verb still hits existing guard rules, not typed-tool mode
            bad, err, _ = self.judged("Bash", dict(command=f"python3 {project.LABREL}/tools/experiment.py ready"), "archmage")
            self.assertTrue(bad)
            self.assertNotIn("LAB_TYPED_TOOLS_ONLY=1", err)

    def test_shell_to_typed_helper_and_coverage_parity(self):
        # 100% parity across tool_schema.TOOLS, labmcp.TOOLS, and guard.LAB_TOOLS
        self.assertEqual(set(tool_schema.TOOLS), set(labmcp.TOOLS))
        self.assertEqual(set(tool_schema.TOOLS), set(guard.LAB_TOOLS))
        self.assertEqual(labmcp.coverage_problems(guard), [])
        assigned = set().union(*labmcp.PROFILES.values())
        self.assertEqual(assigned, set(tool_schema.TOOLS))
        # shell_to_typed mappings
        self.assertEqual(labmcp.shell_to_typed("work.py", "start", "archmage"), "mcp__lab__work")
        self.assertEqual(labmcp.shell_to_typed(f"{project.LABREL}/tools/discuss.py", "list", "librarian"), "mcp__lab__discuss_list")
        self.assertIsNone(labmcp.shell_to_typed("discuss.py", "list", "archmage"))
        self.assertEqual(labmcp.shell_to_typed("line.py", "close-proposal", "archmage"), "mcp__lab__line_close_proposal")
        self.assertEqual(labmcp.shell_to_typed("experiment.py", "flag list", "steward"), "mcp__lab__experiment_flag_list")
        self.assertEqual(labmcp.shell_to_typed("experiment.py", ["flag", "list"], "steward"), "mcp__lab__experiment_flag_list")
        self.assertIsNone(labmcp.shell_to_typed("experiment.py", ["flag", "add"], "steward"))
        self.assertEqual(labmcp.shell_to_typed("experiment.py", ["flag", "f1", "fixed", "done"], "open"), "mcp__lab__experiment_flag_close")
        self.assertIsNone(labmcp.shell_to_typed("experiment.py", "ready", "archmage"))
        self.assertIsNone(labmcp.shell_to_typed("commit.py", "status", "steward"))
        self.assertEqual(labmcp.shell_to_typed("algebra.py", "equal", "arithmancer"), "mcp__lab__algebra_check")
        self.assertIsNone(labmcp.shell_to_typed("algebra.py", "equal", "open"))
        self.assertEqual(labmcp.shell_to_typed("machine.py", ["box1", "--log", "exp1", "out.log"], "open"), "mcp__lab__machine_log")
        self.assertEqual(labmcp.shell_to_typed("machine.py", ["box1", "--fetch", "exp1", "out.log"], "open"), "mcp__lab__machine_fetch")
        self.assertEqual(labmcp.shell_to_typed("machine.py", ["box1"], "open"), "mcp__lab__machine_status")
        # server.check() notes LAB_TYPED_TOOLS_ONLY=1 without LAB_ENABLE_TYPED_TOOLS=1
        with mock.patch.dict(os.environ, {"LAB_TYPED_TOOLS_ONLY": "1"}, clear=False):
            os.environ.pop("LAB_ENABLE_TYPED_TOOLS", None)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                server.check()
            self.assertIn("LAB_TYPED_TOOLS_ONLY=1 is set without LAB_ENABLE_TYPED_TOOLS=1", buf.getvalue())


NOT_STARTED, STOPPED = "typed tools did not start", "typed tools stopped during the run"
# a Claude Code that loads the check, says how the servers of the run stand, calls one typed tool and then works for a while
FAKE = f"""#!{sys.executable}
import json, os, subprocess, sys, time
args = sys.argv[1:]
cmd = json.load(open(args[args.index("--settings") + 1]))["hooks"]["SessionStart"][0]["hooks"][0]["command"]
subprocess.run(cmd, shell=True, input=json.dumps(dict(hook_event_name="SessionStart")), text=True)
say = lambda **ev: print(json.dumps(ev), flush=True)
for rows in json.loads(os.environ["FAKE_SERVERS"]):   # null: an event without the list
    say(type="system", subtype="init", model="claude-fake-1", **({{}} if rows is None else dict(mcp_servers=rows)))
if os.environ.get("FAKE_RULING"):   # a reviewer that gives its ruling before the Lab has looked at its events
    sys.path.insert(0, {os.path.join(APP, "tools")!r})
    import cast, work
    row = dict(run=cast.new_run(), who="maintainability", name="Review", started=time.time(), ended=time.time(), status="done", ruling=os.environ["FAKE_RULING"], rule_run=os.environ["LAB_RULE_RUN"])
    cast.log_put(cast.record(**row))
    with work.updating() as items:
        work.save([*items, row])
for n, answer in enumerate(json.loads(os.environ["FAKE_ANSWERS"])):
    say(type="assistant", message=dict(content=[dict(type="tool_use", id=f"t{{n}}", name="mcp__lab__work", input={{}})]))
    say(type="user", message=dict(content=[dict(type="tool_result", tool_use_id=f"t{{n}}", is_error=answer != "ok", content=answer)]))
if not os.environ.get("FAKE_NO_STEP"):
    say(type="assistant", message=dict(content=[]))
time.sleep(float(os.environ["FAKE_SLEEP"]))
say(type="result", is_error=bool(os.environ.get("FAKE_ERROR")), result=os.environ.get("FAKE_ERROR", "done"))
"""


class TypedToolsServerThatFails(unittest.TestCase):
    """A run whose server of typed tools did not start, or ended, says so where the run is recorded."""

    def setUp(self):
        self.bin = self.enterContext(tempfile.TemporaryDirectory(prefix="lab-typed-bin-"))
        with open(os.path.join(self.bin, "claude"), "w", encoding="utf-8") as f:
            f.write(FAKE)
        os.chmod(f.name, 0o755)
        self.enterContext(mock.patch.object(server.castlib, "USER_SETTINGS", os.path.join(self.bin, "no-user-settings.json")))
        self.enterContext(mock.patch.dict(os.environ, {"PATH": self.bin + ":/usr/bin:/bin", "LAB_ENABLE_TYPED_TOOLS": "1"}))   # no real claude
        os.environ.pop("LAB_RULE_STUB", None)
        for name in ("FAKE_RULING", "FAKE_NO_STEP", "FAKE_ERROR"):
            os.environ.pop(name, None)

    def servers(self, *rows, sleep="0", answers=(), inits=None):
        os.environ.update(FAKE_SERVERS=json.dumps([[dict(name=n, status=s) for n, s in rows]] if inits is None else inits), FAKE_SLEEP=sleep, FAKE_ANSWERS=json.dumps(answers))

    def turn(self):
        args, notes = server.arch_guard("typed-turn", "archmage")
        self.addCleanup(server.drop_notes, notes)
        return server.claude_follow(["claude", "-p", "hi", *args], dict(os.environ), dict(partial=""), server.Trace("t", time.time()), notes, "UNARMED")

    def test_a_turn_without_its_server_ends_with_a_sentence(self):
        for rows in ([("lab", "failed")], [], [("other", "connected")]):
            self.servers(*rows, sleep="30")
            t0 = time.time()
            got = self.turn()
            self.assertIn(NOT_STARTED, got["err"] or "", rows)
            self.assertEqual(got["model"], "claude-fake-1")   # the session began: the next message resumes it
            self.assertLess(time.time() - t0, 20)
        self.servers(("lab", "connected"))
        got = self.turn()
        self.assertEqual((got["err"], got["answer"]), (None, "done"))

    LAB = staticmethod(lambda status: [dict(name="lab", status=status)])
    UNSAID = ([], [None], ["connected"], [{"lab": "connected"}], [[["lab", "connected"]]], [[dict(name="lab")]])   # no first event, or one that does not list the server

    def test_nothing_is_accepted_before_the_server_is_listed_as_connected(self):
        both = mock.patch.object(project, "config", return_value=dict(project.config(), turn_stall_minutes=1, turn_limit_minutes=2))
        for no_step in ("", "1"):   # a first step; a result with no step before it
            os.environ["FAKE_NO_STEP"] = no_step
            for inits in (*self.UNSAID, [self.LAB("failed")], [self.LAB("pending")], [self.LAB("failed"), self.LAB("connected")]):
                self.servers(inits=inits)
                for limits in (contextlib.nullcontext(), both):
                    with self.subTest(no_step=no_step, inits=inits, limits=limits), limits:
                        got = self.turn()
                        self.assertIn(NOT_STARTED, got["err"] or "")
                        self.assertEqual((got["answer"], got.get("overdue")), ("", None))
            for inits in ([self.LAB("connected")], [self.LAB("pending"), self.LAB("connected")]):   # it came before the first step
                self.servers(inits=inits)
                with both:
                    got = self.turn()
                self.assertEqual((got["err"], got["answer"]), (None, "done"))

    def test_the_limits_of_a_turn_still_end_one_whose_server_is_not_said(self):
        os.environ["FAKE_NO_STEP"] = "1"
        for name in ("turn_stall_minutes", "turn_limit_minutes"):
            self.servers(("lab", "failed"), sleep="30")
            with mock.patch.object(project, "config", return_value=dict(project.config(), **{name: 1 / 60})), mock.patch.object(server, "news_add"):
                got = self.turn()
            self.assertIn(name, got["err"])
            self.assertTrue(got["overdue"])

    def test_an_error_of_the_run_itself_is_not_hidden(self):
        os.environ.update(FAKE_NO_STEP="1", FAKE_ERROR="No conversation found with session ID")
        self.servers(inits=[])
        self.assertEqual(self.turn()["err"], "No conversation found with session ID")

    def test_a_run_that_was_given_no_typed_tools_is_not_stopped(self):
        os.environ.pop("LAB_ENABLE_TYPED_TOOLS")
        self.servers()
        self.assertIsNone(self.turn()["err"])

    def rule(self, **kw):
        item = dict(dict(id=cast.new_run(), who="maintainability", request="Review x.", because="a test", page=None, limit_s=120, no_retry=True), **kw)
        kept = {}
        for path in (rules.FILE, work.PATH, cast.log_path("maintainability")):
            kept[path] = None
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    kept[path] = f.read()

        def put_back():   # the Lab is shared with other modules
            for path, text in kept.items():
                if text is not None:
                    cast.write_atomic(path, text)
                elif os.path.exists(path):
                    os.remove(path)
            for name in os.listdir(server.RULE_DIR):
                if name.startswith(item["id"] + "."):
                    os.remove(os.path.join(server.RULE_DIR, name))
        self.addCleanup(put_back)
        server.rule_follow(item)
        self.assertEqual([n for n in os.listdir(server.guard_home()) if item["id"] in n], [])
        return next(r for r in cast.log_read("maintainability") if r.get("rule_run") == item["id"])

    def test_a_review_without_its_server_is_not_counted(self):
        for sleep in ("30", "0"):   # stopped as soon as it is seen; and one that ended before it was looked at
            self.servers(("lab", "failed"), sleep=sleep)
            t0 = time.time()
            rec = self.rule()
            self.assertLess(time.time() - t0, 20)
            self.assertEqual((rec["status"], rec.get("ruling")), ("failed", None))
            self.assertIn(NOT_STARTED, rec["result"])
        self.servers(("lab", "connected"))
        self.assertNotIn("typed tools", self.rule()["result"])

    def test_a_ruling_given_without_the_server_is_taken_back(self):
        os.environ["FAKE_RULING"] = "may launch"
        for inits, sleep in (([self.LAB("failed")], "30"), ([self.LAB("failed")], "0"), ([self.LAB("pending")], "0"), *((u, "0") for u in self.UNSAID[:2])):
            self.servers(inits=inits, sleep=sleep)
            os.environ["FAKE_NO_STEP"] = "" if sleep == "30" else "1"
            rec = self.rule()
            self.assertEqual((rec["status"], rec["ruling"]), ("failed", None))
            self.assertIn(NOT_STARTED, rec["result"])
            self.assertEqual([(w["status"], w["ruling"]) for w in work.load() if w.get("rule_run") == rec["rule_run"]], [("failed", None)])
        os.environ["FAKE_ERROR"] = "it broke"   # no first event, and the result is an error: the ruling does not stand either
        self.servers(inits=[])
        rec = self.rule()
        self.assertEqual((rec["status"], rec["ruling"]), ("failed", None))
        self.assertIn("it broke", rec["result"])
        del os.environ["FAKE_ERROR"]
        self.servers(("lab", "connected"))
        rec = self.rule()
        self.assertEqual((rec["status"], rec["ruling"]), ("done", "may launch"))

    def test_a_ruling_given_without_the_server_is_taken_back_before_a_wait_for_the_usage_limit(self):
        os.environ["FAKE_RULING"] = "may launch"
        self.servers(("lab", "failed"))
        with mock.patch.object(server.usage_resume, "is_usage_limit", return_value=True), mock.patch.object(server, "usage_pause", return_value=(time.time() + 60, True)):
            rec = self.rule(no_retry=False)
        self.assertEqual((rec["status"], rec["ruling"]), ("failed", None))

    def test_a_server_that_ends_during_the_run_is_named(self):
        gone = "MCP error -32000: Connection closed"
        self.servers(("lab", "connected"), answers=["ok", gone])
        self.assertIn(STOPPED, self.rule()["result"])
        for answers in ([gone, "ok"], ["ok", "ssh: Connection closed by 10.0.0.1"]):   # it came back; the error of a command
            self.servers(("lab", "connected"), answers=answers)
            self.assertNotIn("typed tools", self.rule()["result"])

    def test_a_job_says_so_beside_its_report(self):
        gone = "<tool_use_error>Error: No such tool available: mcp__lab__work</tool_use_error>"
        os.makedirs(send.DIR, exist_ok=True)
        before = rules.load()
        self.addCleanup(rules.change, lambda items: items.__setitem__(slice(None), before))
        for jid, answers, lost in (("jtypedgone1", ["ok", gone], True), ("jtypednone1", [gone], False)):   # never there: a tool its list does not have
            path = os.path.join(send.DIR, jid + ".jsonl")
            with open(path, "w", encoding="utf-8") as f:
                for n, answer in enumerate(answers):
                    print(json.dumps(dict(type="assistant", message=dict(content=[dict(type="tool_use", id=f"t{n}", name="mcp__lab__work", input={})]))), file=f)
                    print(json.dumps(dict(type="user", message=dict(content=[dict(type="tool_result", tool_use_id=f"t{n}", is_error=answer != "ok", content=answer)]))), file=f)
                print(json.dumps(dict(type="result", is_error=False, result="The work is done.")), file=f)
            self.addCleanup(lambda p: os.path.exists(p) and os.remove(p), path)
            self.addCleanup(lambda p: os.path.exists(p) and os.remove(p), send.report_file(jid))
            item = dict(id=jid, kind="job", who="worker", name="A job", request="Do x.", status="running", started=time.time())
            rules.change(lambda items: items.append(dict(item)))
            server.job_close(item, path, False, None)
            got = next(i for i in rules.load() if i["id"] == jid)
            self.assertEqual((got["status"], STOPPED in str(got["note"])), ("done", lost))

    def test_check_names_a_server_that_cannot_start(self):
        def said():
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.bad = server.check()
            return [ln for ln in out.getvalue().splitlines() if ln.startswith("TYPED TOOLS")]
        self.assertEqual(said(), [])
        good = self.bad
        broken = os.path.join(self.bin, "labmcp.py")
        with open(broken, "w", encoding="utf-8") as f:
            f.write("import no_such_module_of_the_lab\n")
        with mock.patch.dict(server.LABMCP_HOOK, path=broken):
            line, = said()
            self.assertIn("cannot start", line)
            self.assertIn("no_such_module_of_the_lab", line)
            self.assertEqual(self.bad, good + 1)
            os.environ.pop("LAB_ENABLE_TYPED_TOOLS")   # off: no run is given the server
            self.assertEqual(said(), [])


if __name__ == "__main__":
    unittest.main()
