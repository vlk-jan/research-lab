"""Offline role checks for typed command examples. Only the guard sees the command lines."""
import contextlib
import io
import json
import os
import shlex
import sys
import tempfile
import unittest
from unittest import mock

from test_tool_schema import APP, SAMPLES, project, tool_schema
import guard

COMMON = {"work", "ask", "discuss_add", "discuss_list", "discuss_done"}
ADVISORS = {
    "librarian": COMMON | {"library_check", "library_found"},
    "arithmancer": COMMON | {"edit_finding", "edit_equation", "edit_symbol", "notation_check", "notation_propose", "notation_list", "notation_show", "algebra_check"},
    "duelist": COMMON | {"propose_experiment", "propose_list"},
}
EXPECTED = {
    "archmage": {"work", "ask", "write", "send_hand", "send_continue", "send_list", "send_status", "line_list",
                 "line_propose", "line_assign", "line_close_proposal", "line_merge", "experiment_status"},
    "steward": {"work", "chatelaine_check", "chatelaine_list", "line_list", "experiment_status", "experiment_approved", "experiment_flag_list"},
    "open": set(SAMPLES) - {"algebra_check"},
    "reader": set(),
    "unknown": set(),
    **{who + mode: tools for who, tools in ADVISORS.items() for mode in ("", "-check")},
}


class ToolProfiles(unittest.TestCase):
    def setUp(self):
        self.notes = os.path.join(self.enterContext(tempfile.TemporaryDirectory()), "notes.jsonl")
        # A guard hook normally owns its process and arms a timer to exit it.
        self.enterContext(mock.patch.object(guard, "signal"))
        self.enterContext(mock.patch.object(guard, "TOOLS", guard.TOOLS.copy()))
        self.enterContext(mock.patch.dict(os.environ, LAB_HAND_SCRATCH=""))
        self.calls = {}
        for name, (args, _) in SAMPLES.items():
            if name == "algebra_check":
                self.calls[name] = dict(hook_event_name="PreToolUse", tool_name="mcp__lab__algebra_check",
                                        tool_input=args, cwd=project.ROOT, mcp_server=dict(name="lab", source="dynamic"))
            else:
                words, _ = tool_schema.command_input(name, args, kind="rule", who="speed")
                command = shlex.join(["python3", os.path.join(project.LABREL, "tools", words[0]), *words[1:]])
                self.calls[name] = dict(hook_event_name="PreToolUse", tool_name="Bash", tool_input=dict(command=command), cwd=project.ROOT)

    def accepted(self, profile, names=None, **helper):
        allowed = set()
        with mock.patch.object(sys, "argv", ["guard.py", project.ROOT, project.LABREL, self.notes, profile, APP]):
            for name in self.calls if names is None else names:
                call = self.calls[name]
                with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(dict(call, **helper)))), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                    code = guard.main()
                self.assertIn(code, (0, 2), (name, err.getvalue()))
                if code == 0:
                    allowed.add(name)
        return allowed

    def test_role_commands(self):
        for profile, expected in EXPECTED.items():
            with self.subTest(profile=profile):
                self.assertEqual(self.accepted(profile), expected)

    def test_helper_commands(self):
        # A helper can only be offered commands available to its parent session.
        archmage = self.accepted("archmage")
        for agent, role in guard.ADVISES.items():
            with self.subTest(agent=agent):
                expected = set() if agent in ("searcher", "web-fetch") else EXPECTED[role]
                helper = dict(agent_id="a1", agent_type=agent)
                self.assertEqual(self.accepted("open", **helper), EXPECTED["open"] & expected)
                self.assertEqual(self.accepted("archmage", archmage, **helper), EXPECTED["archmage"] & expected)
