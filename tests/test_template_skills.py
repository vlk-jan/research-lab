"""`lab init` and `lab update` ship the Lab's skills (template/skills/ to .claude/skills/): a skill the project edited, or
made itself under the same name, is kept; and a skill's text runs no command when it is loaded, in any run of the Lab.

    python3 -m unittest discover -s tests -p 'test_template_skills.py'
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from types import SimpleNamespace

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
import lab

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
        text = read(self.path)
        self.assertTrue(text.startswith("---\nname: lab-commit\ndescription: "))
        self.assertIn("lab/tools/commit.py propose", text)
        self.assertNotIn("{{", text)
        self.assertIn(SHOWN, self.marks())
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
        files = {k: v for k, v in self.marks().items() if k != SHOWN}   # a Lab made before the template had skills
        put(self.manifest, json.dumps(dict(files=files))); os.remove(self.path)
        self.assertIn(f"{SHOWN}: installed", self.lab("update"))
        put(self.manifest, json.dumps(dict(files=files))); put(self.path, "my own skill of that name\n")
        for _ in range(2):
            self.assertIn(f"{SHOWN}: left as it is; edited in the project", self.lab("update"))
            self.assertEqual(read(self.path), "my own skill of that name\n")

    def test_shipped_skills_have_a_matching_name_and_description(self):
        skills = os.path.join(lab.TEMPLATE, "skills")
        for name in os.listdir(skills):
            if not os.path.isdir(os.path.join(skills, name)):
                continue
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
        self.assertTrue(found)
        for p in found:
            self.assertIsNone(re.search(r"!`|```!|^(?:allowed-tools|hooks):", read(p), re.M), p)

    def test_the_reviewers_may_load_a_skill(self):
        agents = os.path.join(lab.TEMPLATE, "agents")
        for n in sorted(os.listdir(agents)):
            tools = re.search(r"^tools: (.*)$", read(os.path.join(agents, n)), re.M)
            if tools:
                self.assertEqual("Skill" in tools.group(1).split(", "), n.startswith("review-"), n)   # a Searcher reads the web and gets none


if __name__ == "__main__":
    unittest.main()
