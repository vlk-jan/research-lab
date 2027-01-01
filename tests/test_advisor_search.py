"""Tests for RF-81: advisor/reader reads of this project's own Claude tool-results
and ordinary Glob/Grep search patterns in projects with large .venv/.git/node_modules trees.

    python3 -m unittest discover -s tests -p 'test_advisor_search.py'
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(APP, "app", "guard.py")
ADVISOR_PROFILES = ("librarian", "arithmancer", "duelist", "librarian-check", "arithmancer-check", "duelist-check", "steward")
READ_PROFILES = ADVISOR_PROFILES + ("reader",)


def encode_project(path):
    return re.sub(r"[^A-Za-z0-9-]", "-", os.path.normpath(os.path.abspath(path)))


def run_guard(root, home, tool, inp, profile="librarian", cwd=None):
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": inp,
        "cwd": cwd or root,
    }
    env = dict(os.environ, HOME=home)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(root)) as folder:
        notes = os.path.join(folder, "notes.jsonl")
        proc = subprocess.run(
            [sys.executable, GUARD, root, "lab", notes, profile],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            env=env,
        )
        return proc.returncode, proc.stderr


class AdvisorToolResults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="lab-test-advisor-tr-")
        cls.root = os.path.join(cls.tmp.name, "my_proj.1")
        cls.other_root = os.path.join(cls.tmp.name, "other_proj")
        cls.home = os.path.join(cls.tmp.name, "home")
        cls.outside = os.path.join(cls.tmp.name, "outside")
        os.makedirs(os.path.join(cls.root, "lab"), exist_ok=True)
        os.makedirs(cls.other_root, exist_ok=True)
        os.makedirs(cls.outside, exist_ok=True)
        for name, text in (("lab.json", "{}"), ("cast.json", '{"cast": []}')):
            with open(os.path.join(cls.root, "lab", name), "w", encoding="utf-8") as f:
                f.write(text)
        with open(os.path.join(cls.root, "a.py"), "w", encoding="utf-8") as f:
            f.write("x = 1\n")
        with open(os.path.join(cls.outside, "secret.txt"), "w", encoding="utf-8") as f:
            f.write("top secret\n")

        cls.projects = os.path.join(cls.home, ".claude", "projects")
        cls.own_enc = encode_project(cls.root)
        cls.other_enc = encode_project(cls.other_root)

        # Own project's Claude folders
        cls.own_proj_dir = os.path.join(cls.projects, cls.own_enc)
        cls.sess_dir = os.path.join(cls.own_proj_dir, "sess-1234")
        cls.tr_dir = os.path.join(cls.sess_dir, "tool-results")
        cls.tr_sub = os.path.join(cls.tr_dir, "nested")
        cls.subagent_tr = os.path.join(cls.sess_dir, "subagents", "agent-1", "tool-results")
        cls.mem_dir = os.path.join(cls.own_proj_dir, "memory")
        cls.mem_tr_dir = os.path.join(cls.mem_dir, "tool-results")
        for d in (cls.tr_sub, cls.subagent_tr, cls.mem_tr_dir):
            os.makedirs(d, exist_ok=True)

        cls.tr_file = os.path.join(cls.tr_dir, "toolu_01abc.txt")
        cls.tr_nested_file = os.path.join(cls.tr_sub, "out.txt")
        cls.subagent_tr_file = os.path.join(cls.subagent_tr, "toolu_02def.txt")
        cls.transcript_file = os.path.join(cls.sess_dir, "sess-1234.jsonl")
        cls.proj_transcript = os.path.join(cls.own_proj_dir, "root.jsonl")
        cls.memory_file = os.path.join(cls.mem_dir, "MEMORY.md")
        cls.memory_tr_file = os.path.join(cls.mem_tr_dir, "fake.txt")
        for path, text in (
            (cls.tr_file, "line 1\nline 2\n"),
            (cls.tr_nested_file, "nested\n"),
            (cls.subagent_tr_file, "subagent output\n"),
            (cls.transcript_file, '{"type":"user"}\n'),
            (cls.proj_transcript, '{"type":"user"}\n'),
            (cls.memory_file, "# memory\n"),
            (cls.memory_tr_file, "sneaky\n"),
        ):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)

        # Symlinks inside tool-results and in ancestors
        cls.tr_symlink_out = os.path.join(cls.tr_dir, "leak.txt")
        os.symlink(os.path.join(cls.outside, "secret.txt"), cls.tr_symlink_out)
        cls.tr_symlink_in = os.path.join(cls.tr_dir, "self_link.txt")
        os.symlink(cls.tr_file, cls.tr_symlink_in)
        cls.tr_symlink_dir = os.path.join(cls.tr_dir, "linkdir")
        os.symlink(cls.outside, cls.tr_symlink_dir)

        cls.symlinked_tr = os.path.join(cls.own_proj_dir, "sess-link", "tool-results")
        os.makedirs(os.path.dirname(cls.symlinked_tr), exist_ok=True)
        os.symlink(cls.outside, cls.symlinked_tr)

        # Another project's tool-results
        cls.other_tr_dir = os.path.join(cls.projects, cls.other_enc, "sess-9999", "tool-results")
        os.makedirs(cls.other_tr_dir, exist_ok=True)
        cls.other_tr_file = os.path.join(cls.other_tr_dir, "toolu_other.txt")
        with open(cls.other_tr_file, "w", encoding="utf-8") as f:
            f.write("other project output\n")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ask(self, tool, inp, profile="librarian"):
        return run_guard(self.root, self.home, tool, inp, profile=profile)

    def test_read_own_tool_results_allowed_for_advisors_and_reader(self):
        tilde_path = f"~/.claude/projects/{self.own_enc}/sess-1234/tool-results/toolu_01abc.txt"
        for profile in READ_PROFILES:
            for path in (self.tr_file, self.tr_nested_file, self.subagent_tr_file, tilde_path):
                with self.subTest(profile=profile, path=path):
                    code, err = self.ask("Read", {"file_path": path}, profile)
                    self.assertEqual(code, 0, err)

    def test_bash_advisor_head_cat_grep_on_own_tool_results_allowed(self):
        for profile in ("librarian", "arithmancer", "duelist", "steward"):
            for cmd in (
                f"head -n 20 {self.tr_file}",
                f"cat {self.tr_file}",
                f"grep line {self.tr_file}",
                f"grep -n line {self.subagent_tr_file}",
            ):
                with self.subTest(profile=profile, cmd=cmd):
                    code, err = self.ask("Bash", {"command": cmd}, profile)
                    self.assertEqual(code, 0, err)

    def test_parent_folder_transcripts_and_memory_strictly_refused(self):
        bad_paths = (
            self.transcript_file,
            self.proj_transcript,
            self.memory_file,
            self.memory_tr_file,
            self.tr_dir,
            self.tr_dir + os.sep,
            self.sess_dir,
            self.own_proj_dir,
        )
        for profile in ("librarian", "arithmancer", "duelist", "reader"):
            for path in bad_paths:
                with self.subTest(profile=profile, path=path):
                    code, _ = self.ask("Read", {"file_path": path}, profile)
                    self.assertEqual(code, 2, (profile, path))
        for path in bad_paths:
            for cmd in (f"cat {path}", f"head {path}", f"grep x {path}"):
                with self.subTest(cmd=cmd):
                    code, _ = self.ask("Bash", {"command": cmd}, "librarian")
                    self.assertEqual(code, 2, cmd)

    def test_other_project_tool_results_strictly_refused(self):
        for profile in ("librarian", "arithmancer", "duelist", "reader"):
            code, _ = self.ask("Read", {"file_path": self.other_tr_file}, profile)
            self.assertEqual(code, 2, profile)
        for cmd in (f"cat {self.other_tr_file}", f"head -n 5 {self.other_tr_file}", f"grep other {self.other_tr_file}"):
            code, _ = self.ask("Bash", {"command": cmd}, "librarian")
            self.assertEqual(code, 2, cmd)

    def test_symlinks_and_dotdot_traversal_strictly_refused(self):
        bad_paths = (
            self.tr_symlink_out,
            self.tr_symlink_in,
            os.path.join(self.tr_symlink_dir, "secret.txt"),
            os.path.join(self.symlinked_tr, "secret.txt"),
            os.path.join(self.tr_dir, "..", "sess-1234.jsonl"),
            os.path.join(self.tr_sub, "..", "toolu_01abc.txt"),
            os.path.join(self.tr_dir, "..", "..", "memory", "MEMORY.md"),
            os.path.join(self.tr_dir, "*"),
        )
        for profile in ("librarian", "arithmancer", "duelist", "reader"):
            for path in bad_paths:
                with self.subTest(profile=profile, path=path):
                    code, _ = self.ask("Read", {"file_path": path}, profile)
                    self.assertEqual(code, 2, (profile, path))
        for path in bad_paths:
            for cmd in (f"cat {path}", f"head {path}", f"grep x {path}"):
                with self.subTest(cmd=cmd):
                    code, _ = self.ask("Bash", {"command": cmd}, "librarian")
                    self.assertEqual(code, 2, cmd)
        # grep -R (follows symlinks) stays refused even on own tool-results
        self.assertEqual(self.ask("Bash", {"command": f"grep -R line {self.tr_file}"}, "librarian")[0], 2)
        # non-allowed bash commands on tool-results stay refused
        for cmd in (f"ls {self.tr_file}", f"find {self.tr_file}", f"tail {self.tr_file}"):
            self.assertEqual(self.ask("Bash", {"command": cmd}, "librarian")[0], 2, cmd)

    def test_writes_to_tool_results_strictly_refused(self):
        for profile in ("librarian", "arithmancer", "duelist", "reader", "open"):
            for tool, inp in (
                ("Write", {"file_path": self.tr_file, "content": "hacked"}),
                ("Edit", {"file_path": self.tr_file, "old_string": "line 1", "new_string": "x"}),
                ("NotebookEdit", {"notebook_path": self.tr_file, "new_source": "x"}),
                ("Bash", {"command": f"echo hacked > {self.tr_file}"}),
                ("Bash", {"command": f"rm {self.tr_file}"}),
            ):
                with self.subTest(profile=profile, tool=tool, inp=inp):
                    code, _ = self.ask(tool, inp, profile)
                    self.assertEqual(code, 2, (profile, tool, inp))


class AdvisorSearchLargeDirs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="lab-test-advisor-search-")
        cls.root = os.path.join(cls.tmp.name, "proj")
        cls.home = os.path.join(cls.tmp.name, "home")
        cls.outside = os.path.join(cls.tmp.name, "outside")
        cls.outside_py = os.path.join(cls.tmp.name, "outside_py")
        os.makedirs(os.path.join(cls.root, "lab"), exist_ok=True)
        os.makedirs(os.path.join(cls.root, "src"), exist_ok=True)
        os.makedirs(cls.outside, exist_ok=True)
        os.makedirs(cls.outside_py, exist_ok=True)
        for name, text in (("lab.json", "{}"), ("cast.json", '{"cast": []}')):
            with open(os.path.join(cls.root, "lab", name), "w", encoding="utf-8") as f:
                f.write(text)
        for rel in ("a.py", "b.md", "src/main.py", "src/notes.md"):
            with open(os.path.join(cls.root, rel), "w", encoding="utf-8") as f:
                f.write("x\n")
        with open(os.path.join(cls.outside, "x"), "w", encoding="utf-8") as f:
            f.write("secret\n")
        with open(os.path.join(cls.outside_py, "secret.py"), "w", encoding="utf-8") as f:
            f.write("secret = 1\n")

        # Populate .venv, .git, and node_modules with >5000 files combined (no outside symlinks)
        for d, count, ext in ((".venv/lib", 5100, ".py"), (".git/objects", 200, ".obj"), ("node_modules/pkg", 200, ".js")):
            full = os.path.join(cls.root, d)
            os.makedirs(full, exist_ok=True)
            for i in range(count):
                open(os.path.join(full, f"f{i}{ext}"), "w").close()

        # A symlink to outside inside root (not in skipped dirs)
        os.symlink(cls.outside, os.path.join(cls.root, "secret"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ask(self, tool, inp, profile="librarian", root=None):
        return run_guard(root or self.root, self.home, tool, inp, profile=profile)

    def test_ordinary_patterns_skip_large_safe_venv_git_node_modules(self):
        for profile in ("librarian", "arithmancer", "duelist", "reader"):
            for tool, inp in (
                ("Glob", {"pattern": "**/*.py"}),
                ("Glob", {"pattern": "**/*.md"}),
                ("Glob", {"pattern": "*.{py,md}"}),
                ("Grep", {"pattern": "x", "glob": "**/*.py"}),
                ("Grep", {"pattern": "x", "glob": "*.{py,md}"}),
                ("Glob", {"pattern": "{lab,src}/*.py"}),
            ):
                with self.subTest(profile=profile, tool=tool, inp=inp):
                    code, err = self.ask(tool, inp, profile)
                    self.assertEqual(code, 0, err)

    def test_brace_and_symlink_safety_still_enforced(self):
        bad_patterns = (
            "{../x,*.py}",
            "{/etc/*,a}",
            "[s]ecret/x",
            "secret/x",
            "**/x",
            "{lab,secret}/x",
            "{lab,[s]ecret}/x",
            "**/*.{py,md}",
            "*/*.{py,md}",
        )
        for profile in ("librarian", "arithmancer", "duelist", "reader"):
            for pat in bad_patterns:
                with self.subTest(profile=profile, pat=pat):
                    self.assertEqual(self.ask("Glob", {"pattern": pat}, profile)[0], 2, (profile, pat))
                    self.assertEqual(self.ask("Grep", {"pattern": "x", "glob": pat}, profile)[0], 2, (profile, pat))

    def test_symlinked_venv_or_outside_link_inside_venv_is_refused(self):
        # Case 1: .venv itself is a symlink to outside
        with tempfile.TemporaryDirectory(dir=self.tmp.name) as p1:
            os.makedirs(os.path.join(p1, "lab"))
            for name, text in (("lab.json", "{}"), ("cast.json", '{"cast": []}')):
                with open(os.path.join(p1, "lab", name), "w", encoding="utf-8") as f:
                    f.write(text)
            os.symlink(self.outside_py, os.path.join(p1, ".venv"))
            for profile in ("librarian", "reader"):
                self.assertEqual(self.ask("Glob", {"pattern": "**/*.py"}, profile, root=p1)[0], 2)

        # Case 2: .venv is a real directory containing a symlink leading outside
        with tempfile.TemporaryDirectory(dir=self.tmp.name) as p2:
            os.makedirs(os.path.join(p2, "lab"))
            os.makedirs(os.path.join(p2, ".venv", "sub"))
            for name, text in (("lab.json", "{}"), ("cast.json", '{"cast": []}')):
                with open(os.path.join(p2, "lab", name), "w", encoding="utf-8") as f:
                    f.write(text)
            os.symlink(os.path.join(self.outside_py, "secret.py"), os.path.join(p2, ".venv", "sub", "leak.py"))
            for profile in ("librarian", "reader"):
                self.assertEqual(self.ask("Glob", {"pattern": "**/*.py"}, profile, root=p2)[0], 2)

        # Case 3: node_modules is a real directory containing a symlinked dir leading outside
        with tempfile.TemporaryDirectory(dir=self.tmp.name) as p3:
            os.makedirs(os.path.join(p3, "lab"))
            os.makedirs(os.path.join(p3, "node_modules"))
            for name, text in (("lab.json", "{}"), ("cast.json", '{"cast": []}')):
                with open(os.path.join(p3, "lab", name), "w", encoding="utf-8") as f:
                    f.write(text)
            os.symlink(self.outside_py, os.path.join(p3, "node_modules", "evil"))
            for profile in ("librarian", "reader"):
                self.assertEqual(self.ask("Glob", {"pattern": "**/*.py"}, profile, root=p3)[0], 2)


if __name__ == "__main__":
    unittest.main()
