"""`lab init` and `lab update` ship the Lab's skills (template/skills/ to .claude/skills/): a skill the project edited, or
made itself under the same name, is kept; and a skill's text runs no command when it is loaded, in any run of the Lab.

    python3 -m unittest discover -s tests -p 'test_template_skills.py'
"""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
import lab

EXPECTED_SKILLS = (
    "citation-and-library",
    "commit-proposal",
    "experiment-protocol",
    "figure-craft",
    "investigation-map",
    "lab-commit",
)
SHOWN = ".claude/skills/lab-commit/SKILL.md"


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class Skills(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "proj"); os.mkdir(self.root)
        self.path, self.manifest = os.path.join(self.root, SHOWN), os.path.join(self.root, "lab", "template.json")

    def lab(self, what):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            getattr(lab, "cmd_" + what)(SimpleNamespace(root=self.root, dir="lab", name="Test", force=False, take=None))
        return out.getvalue()

    def marks(self):
        return json.loads(read(self.manifest))["files"]

    def test_init_writes_the_skills(self):
        self.lab("init")
        installed = sorted(
            n for n in os.listdir(os.path.join(self.root, ".claude", "skills"))
            if os.path.isfile(os.path.join(self.root, ".claude", "skills", n, "SKILL.md"))
        )
        self.assertEqual(installed, list(EXPECTED_SKILLS))
        marks = self.marks()
        for name in EXPECTED_SKILLS:
            shown = f".claude/skills/{name}/SKILL.md"
            text = read(os.path.join(self.root, shown))
            self.assertTrue(text.startswith(f"---\nname: {name}\ndescription: "), name)
            self.assertNotIn("{{", text, name)
            self.assertIn(shown, marks)
        self.assertIn("lab/tools/commit.py propose", read(self.path))
        self.assertFalse(os.path.exists(os.path.join(self.root, "lab", "skills")))

    def test_update_refreshes_an_unedited_skill_and_keeps_an_edited_one(self):
        self.lab("init")
        new, old = read(self.path), read(self.path) + "\nOld template line.\n"
        put(self.path, old)
        put(self.manifest, json.dumps(dict(files=dict(self.marks(), **{SHOWN: lab.mark(old)}))))   # as an older template left it
        self.assertIn(f"{SHOWN}: refreshed", self.lab("update"))
        self.assertEqual(read(self.path), new)
        put(self.path, new + "\nMy own rule.\n")
        self.assertIn(f"{SHOWN}: left as it is; edited in the project", self.lab("update"))
        self.assertEqual(read(self.path), new + "\nMy own rule.\n")

    def test_the_first_update_of_an_older_lab_installs_the_skill_and_keeps_the_projects_own(self):
        self.lab("init")
        skill_keys = {f".claude/skills/{name}/SKILL.md" for name in EXPECTED_SKILLS}
        files = {k: v for k, v in self.marks().items() if k not in skill_keys}   # a Lab made before the template had skills
        put(self.manifest, json.dumps(dict(files=files)))
        for shown in skill_keys:
            os.remove(os.path.join(self.root, shown))
        out = self.lab("update")
        for shown in sorted(skill_keys):
            self.assertIn(f"{shown}: installed", out)
            self.assertTrue(os.path.isfile(os.path.join(self.root, shown)), shown)
        put(self.manifest, json.dumps(dict(files=files))); put(self.path, "my own skill of that name\n")
        for _ in range(2):
            self.assertIn(f"{SHOWN}: left as it is; edited in the project", self.lab("update"))
            self.assertEqual(read(self.path), "my own skill of that name\n")

    def test_shipped_skills_have_a_matching_name_and_description(self):
        skills = os.path.join(lab.TEMPLATE, "skills")
        found = sorted(n for n in os.listdir(skills) if os.path.isdir(os.path.join(skills, n)))
        self.assertEqual(found, list(EXPECTED_SKILLS))
        for name in found:
            with self.subTest(name=name):
                self.assertRegex(name, r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
                self.assertLessEqual(len(name), 64)
                header = read(os.path.join(skills, name, "SKILL.md")).split("---\n", 2)
                self.assertEqual(len(header), 3)
                self.assertEqual(header[0], "")
                self.assertIn("name: " + name, header[1].splitlines())
                self.assertRegex(header[1], r"(?m)^description: \S[^\n]{0,1023}$")

    def test_the_skills_hold_no_command_that_runs_when_they_are_loaded(self):
        found = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(lab.TEMPLATE, "skills")) for f in fs]
        self.assertEqual(len(found), len(EXPECTED_SKILLS))
        for p in found:
            self.assertIsNone(re.search(r"!`|```!|^(?:allowed-tools|hooks):", read(p), re.M), p)

    def test_no_paragraph_is_duplicated_between_briefs_and_skills(self):
        def paragraphs(path):
            text = read(path).replace("\r\n", "\n")
            if text.startswith("---\n"):
                parts = text.split("---\n", 2)
                if len(parts) == 3:
                    text = parts[2]
            text = re.sub(r"^#{1,6}[ \t]+.*$", "\n", text, flags=re.M)
            return {" ".join(p.split()) for p in re.split(r"\n[ \t]*\n", text) if p.strip()}

        briefs_dir = os.path.join(lab.TEMPLATE, "pages", "guide", "briefs")
        brief_paras = {
            f: paragraphs(os.path.join(briefs_dir, f))
            for f in sorted(os.listdir(briefs_dir))
            if f.endswith(".md")
        }
        for name in EXPECTED_SKILLS:
            skill_paras = paragraphs(os.path.join(lab.TEMPLATE, "skills", name, "SKILL.md"))
            for brief, bparas in brief_paras.items():
                self.assertEqual(skill_paras & bparas, set(), f"{name} duplicates a paragraph from {brief}")

    def test_init_with_shipped_skills_passes_lab_check(self):
        self.lab("init")
        r = subprocess.run(
            [sys.executable, os.path.join(APP, "lab.py"), "check", os.path.join(self.root, "lab")],
            capture_output=True,
            text=True,
            env={k: v for k, v in os.environ.items() if k != "LAB_DIR"},
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for name in EXPECTED_SKILLS:
            self.assertIn(f"SKILL {name}, from the project's .claude/skills", r.stdout)
        self.assertNotIn("repeats a paragraph", r.stdout)

    def test_the_reviewers_may_load_a_skill(self):
        agents = os.path.join(lab.TEMPLATE, "agents")
        for n in sorted(os.listdir(agents)):
            tools = re.search(r"^tools: (.*)$", read(os.path.join(agents, n)), re.M)
            if tools:
                self.assertEqual("Skill" in tools.group(1).split(", "), n.startswith("review-"), n)   # a Searcher reads the web and gets none


if __name__ == "__main__":
    unittest.main()
