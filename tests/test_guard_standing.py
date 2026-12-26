"""Tests of app/guard.py: briefs, lessons, cast.json, lab.json and the files Claude Code and Codex load as the
project's instructions are changed by the owner only, never with an agent's editing tools, in any profile.

    python3 -m unittest discover -s tests -p 'test_guard_standing.py'

guard.py imports no Lab module, so these tests run it directly as a subprocess, as tests/test_guard.py does. The hooks
run a copy of guard.py made outside the project; so do these tests.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.TemporaryDirectory(prefix="lab-test-guard-standing-")
os.environ.setdefault("XDG_STATE_HOME", os.path.join(TMP.name, "state"))   # the guard's folder of the owner: never the real home (kept when a module before this one set it)
ROOT = os.path.join(TMP.name, "proj")
LAB = os.path.join(ROOT, "lab")
GUARD = os.path.join(TMP.name, "run", "guard_run.py")   # as guard_install copies it
os.makedirs(os.path.dirname(GUARD))
shutil.copy(os.path.join(APP, "app", "guard.py"), GUARD)

for d in ("pages/guide/lessons", "pages/guide/briefs", "pages/reviews/briefs", "pages/experiments"):
    os.makedirs(os.path.join(LAB, d))
for rel, text in (("lab.json", "{}"), ("cast.json", '{"cast": []}'), ("pages/guide/lessons/worker.md", "- a lesson\n"),
                  ("pages/guide/briefs/librarian.md", "brief\n"), ("pages/guide/writer.md", "writer\n")):
    with open(os.path.join(LAB, rel), "w", encoding="utf-8") as f:
        f.write(text)
os.symlink(os.path.join(LAB, "pages", "guide", "lessons", "worker.md"), os.path.join(LAB, "pages", "experiments", "link.md"))
HOME = os.path.join(TMP.name, "home")   # the guard's home, so that no real configuration is named
os.makedirs(HOME)


def run_guard(tool, inp, profile="open", **extra):
    payload = dict({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": inp, "cwd": ROOT}, **extra)
    env = {k: v for k, v in os.environ.items() if k != "XDG_CONFIG_HOME"}
    proc = subprocess.run([sys.executable, GUARD, ROOT, "lab", os.path.join(TMP.name, "notes", "notes.jsonl"), profile],
                          input=json.dumps(payload), text=True, capture_output=True, env=dict(env, HOME=HOME))
    return proc.returncode, proc.stderr


def write(path):
    return {"file_path": path, "content": "x"}


class Standing(unittest.TestCase):
    def refused(self, tool, inp, profile="open", **extra):
        code, err = run_guard(tool, inp, profile, **extra)
        self.assertEqual(code, 2, (tool, inp, profile))
        self.assertIn("owner", err)
        return err

    def test_another_case_through_either_field(self):
        for path in ("lab/CAST.JSON", "lab/pages/guide/LESSONS/worker.md", "Lab/Pages/Reviews/Briefs/x.md"):
            self.refused("Write", write(path))
            self.refused("NotebookEdit", {"notebook_path": path, "new_source": "x"})

    def test_second_field_is_read(self):
        self.refused("NotebookEdit", {"file_path": "lab/pages/experiments/a.ipynb", "notebook_path": "lab/pages/guide/lessons/worker.md", "new_source": "x"})

    def test_lessons_in_every_profile_and_for_a_helper(self):
        for tool in ("Write", "Edit", "MultiEdit"):
            self.refused(tool, write("lab/pages/guide/lessons/worker.md"))
        self.refused("Write", write("lab/pages/guide/lessons/worker.md"), "archmage")
        self.refused("Write", write("lab/pages/guide/lessons/worker.md"), "archmage", agent_id="a1", agent_type="hand")

    def test_dot_dot_and_link(self):
        self.refused("Write", write("lab/pages/experiments/../guide/briefs/librarian.md"))
        self.refused("Edit", {"file_path": "lab/pages/experiments/link.md", "old_string": "a", "new_string": "b"})

    def test_named_files(self):
        for path in ("lab/pages/guide/writer.md", "lab/lab.json", "CLAUDE.md", GUARD, os.path.join(os.path.dirname(GUARD), "GUARD_RUN.PY")):
            self.refused("Write", write(path))

    def test_settings_files_in_every_tool_key_and_case(self):
        for path in (".claude/settings.json", ".claude/settings.local.json", ".CLAUDE/Settings.JSON", ".claude/SETTINGS.LOCAL.json"):
            for tool in ("Write", "Edit", "MultiEdit"):
                self.refused(tool, {"file_path": path, "content": "x"})
            self.refused("NotebookEdit", {"notebook_path": path, "new_source": "x"})

    def test_the_owners_own_claude_settings(self):   # the user file of Claude Code, beside the project's
        for name in ("settings.json", "settings.local.json", "SETTINGS.json"):
            for tool in ("Write", "Edit", "MultiEdit"):
                self.refused(tool, {"file_path": os.path.join(HOME, ".claude", name), "content": "x"})
                self.refused(tool, {"file_path": os.path.join(HOME, ".CLAUDE", name), "content": "x"}, "archmage", agent_id="a1", agent_type="hand")
        self.assertEqual(run_guard("Write", write(os.path.join(HOME, ".claude", "notes.md")))[0], 0)
        for path in ("~/.claude/settings.json", "~/.claude/settings.local.json", "~/.ssh/config", "~/.ssh/config.d/x.conf"):   # ~ as the tools expand it; ssh reads its config at every connection
            self.refused("Write", write(path))
        self.assertEqual(run_guard("Write", write("~/.ssh/notes.md"))[0], 0)

    def test_what_the_agents_load_from_the_project(self):   # agents, commands and hooks of Claude Code, the servers it starts, the settings of Codex
        for path in (".claude/agents/hand.md", ".claude/agents/new.md", ".Claude/skills/x/SKILL.md", ".claude/hooks/x.sh", ".mcp.json", ".MCP.json", " .mcp.json", ".codex/config.toml", "lab/../.codex/x"):
            self.refused("Write", write(path))
            self.refused("Edit", write(path), "archmage", agent_id="a1", agent_type="hand")
        for line in ("echo x > .claude/agents/hand.md", "cp a .mcp.json", "sed -i s/a/b/ .codex/config.toml", "cd \"$X\"; tee settings.json", "cd \"$X\"; echo x > .claude/agents/hand.md"):
            self.refused("Bash", {"command": line})
        for line in ("cat .claude/agents/hand.md", "grep -rn x .codex", "cd \"$X\"; echo x > notes.md", "cd \"$X\"; mkdir -p agents && rm out/*.log"):   # a folder the cd may have led to is no reason to refuse any new name
            self.assertEqual(run_guard("Bash", {"command": line})[0], 0, line)

    def test_files_that_do_not_exist_yet(self):
        for path in ("lab/CLAUDE.block.md", ".claude/rules/x.md", ".claude/CLAUDE.md", "CLAUDE.local.md", "AGENTS.md"):
            self.assertFalse(os.path.exists(os.path.join(ROOT, path)))
            self.refused("Write", write(path))

    def test_advisor_check_reviews(self):
        self.refused("Write", write("lab/pages/reviews/briefs/x.md"), "librarian-check")
        self.assertEqual(run_guard("Write", write("lab/pages/reviews/x.md"), "librarian-check")[0], 0)

    def test_what_still_passes(self):
        self.assertEqual(run_guard("Edit", {"file_path": "lab/pages/experiments/e.md", "old_string": "a", "new_string": "b"})[0], 0)
        self.assertEqual(run_guard("Read", {"file_path": "lab/pages/guide/briefs/librarian.md"}, "librarian")[0], 0)


if __name__ == "__main__":
    unittest.main()
