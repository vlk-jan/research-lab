"""Tests of app/guard.py, the PreToolUse and SessionStart hook that refuses git writes and checks tool calls.

    python3 -m unittest discover -s tests -p 'test_guard.py'

guard.py imports no Lab module, so these tests run it directly as a subprocess against a fresh temporary folder
containing only minimal lab/lab.json and lab/cast.json files.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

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

    def test_private_words_are_kept_out_of_the_web_calls_of_every_agent(self):
        horses = ("WebSearch", {"query": "prikladny horses"})
        words = ["Příklad", "My project"]
        calls = [(words, tool, inp, True) for tool, inp in (("WebSearch", {"query": "the work of PRIKLAD"}), ("WebSearch", {"query": "my_project tracking"}), ("WebFetch", {"url": "https://example.org/p%C5%99%C3%ADklad", "prompt": "p"}),
                                                            ("WebFetch", {"url": "https://example.org/", "prompt": "is My-Project named"}))]
        calls += [(words, *horses, False), ("Příklad", *horses, True)]   # a list that is not one lets nothing out
        runs = [(p, None) for p in (*PROFILES, "reader")]   # each run itself, then the helpers inside a turn, a job or a rule run
        runs += [(p, who) for p in ("archmage", "open") for who in ("hand", "my-worker", "review-code", "Explore", "general-purpose", "searcher", "web-fetch")] + [("librarian", "searcher")]
        web = ("archmage", "open", "librarian", "librarian-check")   # the others have no web at all
        try:
            for words, tool, inp, bad in calls:
                with open(os.path.join(ROOT, "lab", "lab.json"), "w", encoding="utf-8") as f:
                    json.dump({"private_words": words}, f)
                for profile, who in runs:
                    with self.subTest(words=words, profile=profile, who=who, tool=tool, inp=inp):
                        code, err, notes = run_guard(dict(hook_event_name="PreToolUse", tool_name=tool, tool_input=inp, cwd=ROOT, **(dict(agent_id="a1", agent_type=who) if who else {})), profile)
                        self.assertEqual(code, 2 if bad or profile not in web else 0, err)
                        if bad:
                            self.assertIn("private word", err); self.assertEqual((notes[0].get("private"), notes[0].get("agent")), (True, who))
        finally:
            setup_root()

    def test_invalid_json_on_stdin_is_refused(self):
        code, stderr, notes = run_guard("not json", "archmage")
        # The message pins the 2 to the unreadable input, not to a rule further down.
        self.assertEqual(code, 2)
        self.assertIn("could not read this call", stderr)
        self.assertEqual(notes, [])


class AdvisorsInTheArchmagesTurn(unittest.TestCase):   # an advisor sent as a reviewer, a Searcher and web-fetch keep the advisors' rules there
    def ask(self, tool, inp, who, profile="archmage"):
        root = os.path.join(TMP.name, "advised")
        if not os.path.isdir(root):
            os.makedirs(os.path.join(root, "lab", "pages", "reviews")); os.makedirs(os.path.join(root, "src"))
            for rel, text in (("lab/lab.json", '{"private_words": ["zebrafish"]}'), ("lab/cast.json", '{"cast": []}'), ("src/a.py", "x\n")):
                with open(os.path.join(root, rel), "w", encoding="utf-8") as f:
                    f.write(text)
        with mock.patch.dict(globals(), ROOT=root):
            return run_guard(dict(hook_event_name="PreToolUse", tool_name=tool, tool_input=inp, cwd=root, agent_id="a1", agent_type=who), profile)

    def test_what_leaves_the_machine_and_what_is_read(self):
        for profile in ("archmage", "open"):   # open: he may do the work himself
            for who in ("review-citations", "searcher", "web-fetch"):
                for tool, inp in (("WebSearch", {"query": "zebrafish tracking"}), ("WebFetch", {"url": "https://example.org/%7Aebrafish", "prompt": "p"})):
                    code, err, notes = self.ask(tool, inp, who, profile)
                    self.assertEqual((code, notes[0].get("private"), notes[0].get("agent")), (2, True, who), err)
                self.assertEqual(self.ask("WebSearch", {"query": "horse tracking"}, who, profile)[0], 0)
            self.assertEqual(self.ask("Agent", {"subagent_type": "searcher", "prompt": "find zebrafish"}, "review-citations", profile)[0], 2)
            self.assertEqual(self.ask("Agent", {"subagent_type": "searcher", "prompt": "find horses"}, "review-citations", profile)[0], 0)
            for who in ("review-citations", "review-proof", "review-skeptic", "searcher", "web-fetch"):
                for tool, inp in (("Read", {"file_path": "/etc/hosts"}), ("Read", {"file_path": "~/x"}), ("Glob", {"pattern": "../*"}), ("Write", {"file_path": "src/a.py", "content": "x"}),
                                  ("Agent", {"subagent_type": "hand", "prompt": "x"}), ("Bash", {"command": "python3 src/a.py"}), ("Bash", {"command": "cat /etc/hosts"})):
                    self.assertEqual(self.ask(tool, inp, who, profile)[0], 2, (who, tool, inp))
                self.assertEqual(self.ask("Read", {"file_path": "src/a.py"}, who, profile)[0], 0)
                self.assertEqual(self.ask("SubagentHandback", {}, who, profile)[0], 0)   # how it hands its report back
        for who in ("review-proof", "review-skeptic"):
            self.assertEqual(self.ask("WebSearch", {"query": "horses"}, who)[0], 2)

    def test_the_check_goes_on_and_the_others_are_as_before(self):
        for who in ("review-citations", "review-proof", "review-skeptic"):
            for tool, inp in (("Write", {"file_path": "lab/pages/reviews/r.md", "content": "x"}), ("Bash", {"command": "date +%F"}), ("Bash", {"command": "python3 lab/tools/work.py list"}), ("Bash", {"command": "git log"})):
                self.assertEqual(self.ask(tool, inp, who)[0], 0, (who, tool, inp))
        for tool, inp in (("Read", {"file_path": "/etc/hosts"}), ("Write", {"file_path": "src/a.py", "content": "x"}), ("Bash", {"command": "python3 src/a.py"})):
            self.assertEqual(self.ask(tool, inp, "hand")[0], 0)


class VenvForOpenRuns(unittest.TestCase):
    """A session of profile open gets the project's venv in the shell commands Claude Code runs (CLAUDE_ENV_FILE); no other profile does."""
    VENV = os.path.join(ROOT, ".venv")

    def setUp(self):
        self.addCleanup(self.clean)
        self.clean()

    def clean(self):
        if os.path.islink(self.VENV):
            os.remove(self.VENV)
        else:
            shutil.rmtree(self.VENV, ignore_errors=True)

    def make(self, where=None):
        where = where or self.VENV
        os.makedirs(os.path.join(where, "bin"))
        open(os.path.join(where, "pyvenv.cfg"), "w").close()
        py = os.path.join(where, "bin", "python")
        os.symlink(sys.executable, py)   # a link to an interpreter outside, as venv makes it

    def session(self, profile):
        with tempfile.TemporaryDirectory(dir=TMP.name) as folder:
            envfile = os.path.join(folder, "env.sh")
            subprocess.run([sys.executable, GUARD, ROOT, "lab", os.path.join(folder, "n.jsonl"), profile], input=json.dumps({"hook_event_name": "SessionStart"}),
                           text=True, capture_output=True, env=dict(os.environ, CLAUDE_ENV_FILE=envfile))
            return open(envfile).read() if os.path.exists(envfile) else ""

    def test_open_gets_the_two_exports(self):
        self.make()
        text = self.session("open")
        self.assertIn(f"export VIRTUAL_ENV={shlex.quote(self.VENV)}\n", text)
        self.assertIn(f"export PATH={shlex.quote(os.path.join(self.VENV, 'bin'))}:\"$PATH\"\n", text)

    def test_no_other_profile_gets_it(self):
        self.make()
        for profile in PROFILES:
            if profile != "open":
                with self.subTest(profile=profile):
                    self.assertEqual(self.session(profile), "")

    def test_a_venv_that_is_not_healthy_is_ignored(self):
        outside = tempfile.mkdtemp(dir=TMP.name)
        self.make(outside)
        os.symlink(outside, self.VENV)   # the whole folder is a link out of the project
        self.assertEqual(self.session("open"), "")
        os.remove(self.VENV)
        os.makedirs(self.VENV)
        os.symlink(os.path.join(outside, "bin"), os.path.join(self.VENV, "bin"))   # only bin is
        self.assertEqual(self.session("open"), "")
        os.remove(os.path.join(self.VENV, "bin"))
        os.makedirs(os.path.join(self.VENV, "bin"))   # no python in it
        self.assertEqual(self.session("open"), "")
        for name in ("python", "python3"):   # a script, or a program that lies in the project
            for put in (lambda f: open(f, "w").write("#!/bin/sh\ntrue\n"), lambda f: shutil.copy(sys.executable, f)):
                self.clean(); self.make()
                f = os.path.join(self.VENV, "bin", name)
                if os.path.lexists(f):
                    os.remove(f)
                put(f); os.chmod(f, 0o755)
                self.assertEqual(self.session("open"), "")

    def test_no_env_file_is_no_error(self):
        self.make()
        r = subprocess.run([sys.executable, GUARD, ROOT, "lab", os.path.join(TMP.name, "n.jsonl"), "open"], input=json.dumps({"hook_event_name": "SessionStart"}),
                           text=True, capture_output=True, env={k: v for k, v in os.environ.items() if k != "CLAUDE_ENV_FILE"})
        self.assertEqual(r.returncode, 0)


def tearDownModule():
    TMP.cleanup()


if __name__ == "__main__":
    unittest.main()
