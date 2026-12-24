"""Tests of app/guard.py, the PreToolUse and SessionStart hook that refuses git writes and checks tool calls.

    python3 -m unittest discover -s tests -p 'test_guard.py'

guard.py imports no Lab module, so these tests run it directly as a subprocess against a fresh temporary folder
containing only minimal lab/lab.json and lab/cast.json files.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(APP, "app", "guard.py")
PROFILES = ("archmage", "open", "librarian", "librarian-check", "arithmancer", "arithmancer-check", "duelist", "duelist-check", "steward")
TMP = tempfile.TemporaryDirectory(prefix="lab-test-guard-")
ROOT = os.path.join(TMP.name, "proj")


def setup_root():
    lab = os.path.join(ROOT, "lab")
    os.makedirs(lab, exist_ok=True)
    with open(os.path.join(lab, "lab.json"), "w", encoding="utf-8") as f:
        f.write("{}")
    with open(os.path.join(lab, "cast.json"), "w", encoding="utf-8") as f:
        f.write('{"cast": []}')


setup_root()


def bash(cmd, agent=None):
    """Build a Claude Code PreToolUse payload for a Bash tool call."""
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "cwd": ROOT,
    }
    if agent is not None:
        # guard.py checks agent_id for helper status and records agent_type in the note.
        payload["agent_id"] = "agent-1"
        payload["agent_type"] = agent
    return payload


def read_notes(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def run_guard(payload, profile="archmage"):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    # Give each invocation its own notes file so checks see only what that call wrote.
    with tempfile.TemporaryDirectory(dir=TMP.name) as folder:
        notes_path = os.path.join(folder, "notes.jsonl")
        proc = subprocess.run(
            [sys.executable, GUARD, ROOT, "lab", notes_path, profile],
            input=text,
            text=True,
            capture_output=True,
        )
        return proc.returncode, proc.stderr, read_notes(notes_path)


class Guard(unittest.TestCase):
    def test_git_writes_are_refused_in_every_profile(self):
        cmds = (
            "git commit -m x",
            "git push",
            "git add .",
            "git reset --hard",
            "bash -c 'git push origin main'",
            "git -C . commit -m x",
        )
        for profile in PROFILES:
            for cmd in cmds:
                with self.subTest(profile=profile, cmd=cmd):
                    code, stderr, notes = run_guard(bash(cmd), profile)
                    self.assertEqual(code, 2)
                    self.assertIn("only the owner commits", stderr)
                    self.assertEqual(len(notes), 1)
                    self.assertIs(notes[0].get("git"), True)

    def test_an_empty_word_is_a_word(self):   # it takes nothing after it, so the command that follows is read as one
        for line in ('echo ""; git push', "true ''\ngit push", 'test -n "" || git push', 'echo "" | git push', 'echo ""; sh -c "git push"'):
            self.assertEqual(run_guard({"tool_name": "Bash", "tool_input": {"command": line}}, "open")[0], 2, line)
        for line in ('echo ""; ls', 'echo "" > z.txt', 'grep "" z.txt | head'):
            self.assertEqual(run_guard({"tool_name": "Bash", "tool_input": {"command": line}}, "open")[0], 0, line)

    def test_force_forms_of_git_are_refused(self):
        cmds = (
            "git push --force",
            "git branch -D x",
            "git branch --force x",
            "git checkout -f",
            "git switch --force x",
            "git tag -f x",
        )
        # The git check runs before any profile, so every profile refuses each form the same way.
        for profile in PROFILES:
            for cmd in cmds:
                with self.subTest(profile=profile, cmd=cmd):
                    code, stderr, notes = run_guard(bash(cmd), profile)
                    self.assertEqual(code, 2)
                    self.assertIn("only the owner commits", stderr)
                    self.assertEqual(len(notes), 1)
                    self.assertIs(notes[0].get("git"), True)

    def test_archmage_helper_may_run_make_but_not_git_push(self):
        code, stderr, notes = run_guard(bash("git push", agent="hand"), "archmage")
        self.assertEqual(code, 2)
        self.assertIn("only the owner commits", stderr)
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0].get("agent"), "hand")
        self.assertIs(notes[0].get("git"), True)

        code, _, notes = run_guard(bash("make", agent="hand"), "archmage")
        self.assertEqual(code, 0)
        self.assertEqual(notes, [])

    def test_read_only_git_commands_are_allowed_without_a_note(self):
        for profile in PROFILES:
            for cmd in ("git status", "git log"):
                with self.subTest(profile=profile, cmd=cmd):
                    code, _, notes = run_guard(bash(cmd), profile)
                    self.assertEqual(code, 0)
                    self.assertEqual(notes, [])

    def test_session_start_arms_the_guard(self):
        code, _, notes = run_guard({"hook_event_name": "SessionStart"}, "archmage")
        self.assertEqual(code, 0)
        self.assertEqual(len(notes), 1)
        self.assertIs(notes[0].get("armed"), True)

    def test_a_project_with_private_images_refuses_every_step(self):
        p = os.path.join(ROOT, "lab", "lab.json")
        try:
            for text in ('{"private_images": true}', '{"private_images": true, "private_images": false}', '{"privateImages": true}', "[]", "not json"):
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text)
                for profile in PROFILES:
                    with self.subTest(text=text, profile=profile):
                        code, stderr, notes = run_guard(bash("ls"), profile)
                        self.assertEqual(code, 2); self.assertIn("private images", stderr); self.assertEqual(len(notes), 1)
        finally:
            setup_root()

    def test_private_words_that_are_not_a_list_of_words_refuse_a_web_search(self):
        """lab doctor says no web search of an advisor is let through until private_words is a list of words: the guard keeps that."""
        p = os.path.join(ROOT, "lab", "lab.json")
        search = {"hook_event_name": "PreToolUse", "tool_name": "WebSearch", "tool_input": {"query": "optimal transport survey"}, "cwd": ROOT}
        try:
            for words, code in (([], 0), (None, 0), (["Doe"], 0), (False, 2), (0, 2), ("null", 2), ("", 2), ({}, 2), ([""], 2), ([" "], 2), ([1], 2), ("Doe", 2)):
                with open(p, "w", encoding="utf-8") as f:   # None: the key is missing, which alone means no words; "null": the key holds null
                    f.write("{}" if words is None else '{"private_words": null}' if words == "null" else json.dumps({"private_words": words}))
                with self.subTest(words=words):
                    got, stderr, _ = run_guard(search, "librarian")
                    self.assertEqual(got, code, stderr)
                    if code:
                        self.assertIn("private words", stderr)
            with open(p, "w", encoding="utf-8") as f:   # a list of words still refuses only the search that holds one
                json.dump({"private_words": ["Doe"]}, f)
            got, stderr, _ = run_guard(dict(search, tool_input={"query": "the work of Doe"}), "librarian")
            self.assertEqual(got, 2); self.assertIn("Doe", stderr)
        finally:
            setup_root()

    def test_invalid_json_on_stdin_is_refused(self):
        code, stderr, notes = run_guard("not json", "archmage")
        # The message pins the 2 to the unreadable input, not to a rule further down.
        self.assertEqual(code, 2)
        self.assertIn("could not read this call", stderr)
        self.assertEqual(notes, [])


def tearDownModule():
    TMP.cleanup()


if __name__ == "__main__":
    unittest.main()
