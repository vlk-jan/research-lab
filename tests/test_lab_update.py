"""lab.py update: the project's own CLAUDE block, when it has one, replaces the template's."""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
import lab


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

    def test_read_errors_are_not_missing_files(self):
        with mock.patch("builtins.open", side_effect=PermissionError("unreadable")), mock.patch.object(lab, "write") as write:
            with self.assertRaises(PermissionError):
                lab.gitignore(self.root, "lab")
            write.assert_not_called()

    def test_name_is_escaped_only_in_json(self):
        name = 'Robot "A" \\ ČVUT'
        run("init", self.root, "--force", "--name", name)
        self.assertEqual(lab.project_name(os.path.join(self.root, "lab"), ""), name)
        self.assertIn(name, lab.read(os.path.join(self.root, "lab", "pages", "index.md")))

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


class AgentFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        run("init", self.root, "--name", "Test")
        agents = os.path.join(self.root, ".claude", "agents")
        names = [n for n in sorted(os.listdir(agents)) if n.endswith(".md")]
        self.path = os.path.join(agents, names[0])
        self.shown = ".claude/agents/" + names[0]
        self.manifest = os.path.join(self.root, "lab", "template.json")
        self.template = open(self.path, encoding="utf-8").read()
        cast = json.load(open(os.path.join(self.root, "lab", "cast.json"), encoding="utf-8"))["cast"]
        self.assertNotIn(self.shown, [c.get("instruction") for c in cast])

    def tearDown(self):
        self.tmp.cleanup()

    def test_edited_file_is_left(self):
        open(self.path, "w", encoding="utf-8").write(self.template + "\nMy own rule.\n")
        out = run("update", self.root)
        self.assertIn("My own rule.", open(self.path, encoding="utf-8").read())
        self.assertIn(f"{self.shown}: left as it is; edited in the project", out)

    def test_model_line_in_the_body_is_an_edit(self):
        text = self.template + "model: example for reference\n"
        open(self.path, "w", encoding="utf-8").write(text)
        out = run("update", self.root)
        self.assertEqual(open(self.path, encoding="utf-8").read(), text)
        self.assertIn(f"{self.shown}: left as it is; edited in the project", out)

    def test_model_chosen_on_the_page_is_kept(self):
        for line in ("model: haiku\n", ""):    # another model, and inherit (no line)
            text = self.template.replace("model: opus\n", line)
            open(self.path, "w", encoding="utf-8").write(text)
            out = run("update", self.root)
            self.assertIn(f"{self.shown}: up to date", out)
            self.assertEqual(open(self.path, encoding="utf-8").read(), text)

    def test_model_chosen_on_the_page_is_kept_through_a_refresh(self):
        old = self.template.replace("model: opus", "model: haiku") + "\nOld template line.\n"
        open(self.path, "w", encoding="utf-8").write(old)
        files = json.load(open(self.manifest, encoding="utf-8"))["files"]
        files[self.shown] = lab.mark(old)
        json.dump(dict(files=files), open(self.manifest, "w", encoding="utf-8"))
        out = run("update", self.root)
        self.assertIn(f"{self.shown}: refreshed", out)
        self.assertEqual(open(self.path, encoding="utf-8").read(), self.template.replace("model: opus", "model: haiku"))

    def test_file_kept_by_init_is_left_by_update(self):
        files = json.load(open(self.manifest, encoding="utf-8"))["files"]
        del files[self.shown]
        json.dump(dict(files=files), open(self.manifest, "w", encoding="utf-8"))
        open(self.path, "w", encoding="utf-8").write(self.template + "\nMy own rule.\n")
        run("init", self.root, "--name", "Test")
        out = run("update", self.root)
        self.assertIn("My own rule.", open(self.path, encoding="utf-8").read())
        self.assertIn(f"{self.shown}: left as it is; edited in the project", out)

    def test_broken_record_stops_update(self):
        open(self.manifest, "w", encoding="utf-8").write("<<<<<<< HEAD\n{}\n=======\n{}\n>>>>>>> other\n")
        open(self.path, "w", encoding="utf-8").write(self.template + "\nMy own rule.\n")
        before = open(self.manifest, encoding="utf-8").read()
        p = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "update", self.root], capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("template.json cannot be read", p.stderr)
        self.assertEqual(open(self.manifest, encoding="utf-8").read(), before)
        self.assertIn("My own rule.", open(self.path, encoding="utf-8").read())

    def test_unedited_file_with_stale_mark_is_refreshed(self):
        old = self.template + "\nOld template line.\n"
        open(self.path, "w", encoding="utf-8").write(old)
        files = json.load(open(self.manifest, encoding="utf-8"))["files"]
        files[self.shown] = lab.mark(old)
        json.dump(dict(files=files), open(self.manifest, "w", encoding="utf-8"))
        out = run("update", self.root)
        self.assertEqual(open(self.path, encoding="utf-8").read(), self.template)
        self.assertIn(f"{self.shown}: refreshed", out)


if __name__ == "__main__":
    unittest.main()
