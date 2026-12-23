"""lab.py update: the project's own CLAUDE block, when it has one, replaces the template's."""
import os, subprocess, sys, tempfile, unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(*args):
    return subprocess.run([sys.executable, os.path.join(APP, "lab.py"), *args], check=True, capture_output=True, text=True).stdout


class ProjectBlock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        run("init", self.root, "--name", "Test")
        self.md = os.path.join(self.root, "CLAUDE.md")
        self.own = os.path.join(self.root, "lab", "CLAUDE.block.md")

    def tearDown(self):
        self.tmp.cleanup()

    def test_project_block_is_used(self):
        text = open(self.md, encoding="utf-8").read()
        open(self.md, "w", encoding="utf-8").write("before\n\n" + text + "\nafter\n")
        open(self.own, "w", encoding="utf-8").write("Own rules for {{PROJECT}} in {{LAB}}.\n")
        out = run("update", self.root)
        new = open(self.md, encoding="utf-8").read()
        self.assertIn("Own rules for Test in lab.", new)
        self.assertTrue(new.startswith("before\n\n") and new.endswith("\nafter\n"))
        self.assertIn(self.own, out)

    def test_template_without_project_block(self):
        fresh = open(self.md, encoding="utf-8").read()
        open(self.md, "w", encoding="utf-8").write(fresh.replace("<!-- research-lab:end -->", "stale rules\n<!-- research-lab:end -->"))
        out = run("update", self.root)
        self.assertEqual(open(self.md, encoding="utf-8").read(), fresh)
        self.assertNotIn(self.own, out)

    def test_project_block_with_marker_lines_is_refused(self):
        open(self.own, "w", encoding="utf-8").write(open(self.md, encoding="utf-8").read())
        before = open(self.md, encoding="utf-8").read()
        r = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "update", self.root], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("marker lines", r.stderr)
        self.assertEqual(open(self.md, encoding="utf-8").read(), before)

    def test_refused_block_changes_nothing(self):
        open(self.own, "w", encoding="utf-8").write(open(self.md, encoding="utf-8").read())
        figures, manifest = os.path.join(self.root, "lab", "pages", "guide", "figures.md"), os.path.join(self.root, "lab", "template.json")
        open(figures, "w", encoding="utf-8").write("mine\n")
        before = [open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in (figures, manifest)]
        r = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "update", self.root, "--take", "pages/guide/figures.md"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual([open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in (figures, manifest)], before)


if __name__ == "__main__":
    unittest.main()
