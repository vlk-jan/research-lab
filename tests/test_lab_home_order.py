"""The project's wrappers run the app that state/lab_home names; RESEARCH_LAB_HOME counts only when that file names none."""
import os, shutil, subprocess, sys, tempfile, unittest

TEMPLATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "template")


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class LabHomeOrder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.lab = os.path.join(self.root, "lab")
        for rel in ("lab", "tools/_lab.py", "tools/work.py"):
            os.makedirs(os.path.dirname(os.path.join(self.lab, rel)), exist_ok=True)
            shutil.copy(os.path.join(TEMPLATE, rel), os.path.join(self.lab, rel))
        for name in "AB":   # two copies of the app, each saying which one ran
            write(os.path.join(self.root, name, "tools", "work.py"), f"print('{name}')\n")
            write(os.path.join(self.root, name, "lab"), f"#!/bin/bash\necho {name}\n")
            os.chmod(os.path.join(self.root, name, "lab"), 0o755)
        self.home = os.path.join(self.lab, "state", "lab_home")
        write(self.home, os.path.join(self.root, "A") + "\n")

    def out(self, *cmd):
        env = dict(os.environ, RESEARCH_LAB_HOME=os.path.join(self.root, "B"))
        p = subprocess.run(cmd, cwd=self.root, env=env, capture_output=True, text=True)
        return p.stdout.strip() or p.stderr

    def tool(self):
        return self.out(sys.executable, "lab/tools/work.py")

    def launcher(self):
        return self.out("bash", "lab/lab", "check")

    def test_tool_runs_the_app_the_file_names(self):
        self.assertEqual(self.tool(), "A")

    def test_launcher_runs_the_app_the_file_names(self):
        self.assertEqual(self.launcher(), "A")

    def test_variable_is_used_when_the_file_names_no_app(self):
        write(self.home, os.path.join(self.root, "moved") + "\n")
        self.assertEqual((self.tool(), self.launcher()), ("B", "B"))
        os.remove(self.home)
        self.assertEqual((self.tool(), self.launcher()), ("B", "B"))


if __name__ == "__main__":
    unittest.main()
