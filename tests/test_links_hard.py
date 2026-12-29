"""Tests that `lab check` and the start of the server name files with more than one hard link, and stop nothing for them.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import os, queue, shutil, socket, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "app"))
import hardlinks  # noqa: E402

BOTH = "'lab/cast.json', 'lab/pages/reviews/copy.txt': one file with 2 names"


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="lab-test-hard-")); self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root, self.lab = os.path.join(self.tmp, "project"), os.path.join(self.tmp, "project", "lab")
        os.makedirs(self.root)
        # no real claude on PATH, and neither the owner's home nor his state folder
        self.env = dict(os.environ, PATH="/usr/bin:/bin", XDG_STATE_HOME=os.path.join(self.tmp, "xdg"), HOME=os.path.join(self.tmp, "home"))
        self.env.pop("LAB_DIR", None); self.env.pop("RESEARCH_LAB_HOME", None)
        subprocess.run(["git", "init", "-q", self.root], check=True, env=self.env)
        self.run_lab("init", self.root, "--name", "Test")

    def run_lab(self, *args, check=True):
        return subprocess.run([sys.executable, os.path.join(APP, "lab.py"), *args], check=check, capture_output=True, text=True, env=self.env).stdout

    def link(self, src, *dst):
        os.link(src, os.path.join(self.lab, "pages", *dst))

    def test_an_ordinary_project_gives_no_line(self):
        out = self.run_lab("check", self.lab)
        self.assertNotIn("one file with", out); self.assertNotIn("hard link", out)
        self.assertIn(", 0 problems", out)

    def test_check_names_both_names_and_what_to_do_and_counts_no_problem(self):
        self.link(os.path.join(self.lab, "cast.json"), "reviews", "copy.txt")
        out = self.run_lab("check", self.lab)   # check=True: it stops nothing
        self.assertIn("NOTE hard link: " + BOTH, out)
        self.assertIn("cp -p FILE FILE.new && mv FILE.new FILE", out)
        self.assertIn(", 0 problems", out)

    def test_a_page_with_a_second_name_is_named_and_is_a_page_that_cannot_be_read(self):
        self.link(os.path.join(self.lab, "cast.json"), "reviews", "copy.md")
        out = self.run_lab("check", self.lab, check=False)   # no page shows such a file (server.read_inside)
        self.assertIn("NOTE hard link: " + BOTH.replace("copy.txt", "copy.md"), out)
        self.assertIn("FAIL reviews/copy.md: ", out); self.assertIn(", 1 problem", out)

    def test_a_guarded_file_whose_other_name_lies_elsewhere_is_named(self):
        for n, p in enumerate((os.path.join(self.root, "CLAUDE.md"), os.path.join(self.lab, "tools", "ask.py"), os.path.join(self.root, ".git", "config"))):
            os.link(p, os.path.join(self.root, f"other{n}"))
        out = self.run_lab("check", self.lab)
        for p in ("CLAUDE.md", "lab/tools/ask.py", ".git/config"):
            self.assertIn(f"NOTE hard link: '{p}': one file with 2 names, 1 of them not in the folders looked at", out)

    def test_check_names_a_kept_copy_of_the_guard(self):
        d = os.path.join(self.tmp, "xdg", "research-lab", "guard", "0" * 64); os.makedirs(d)
        p = os.path.join(d, "guard_run.py"); open(p, "w").close(); os.link(p, os.path.join(self.root, "other"))
        self.assertIn(f"NOTE hard link: '{p}': one file with 2 names", self.run_lab("check", self.lab))

    def test_a_link_is_not_followed(self):
        far = os.path.join(self.tmp, "far"); os.makedirs(far)
        open(os.path.join(far, "a"), "w").close(); os.link(os.path.join(far, "a"), os.path.join(far, "b"))
        os.symlink(far, os.path.join(self.lab, "pages", "reviews", "far"))
        os.symlink("..", os.path.join(self.lab, "pages", "reviews", "loop"))
        shutil.rmtree(os.path.join(self.lab, "pages", "cards"), True); os.symlink(far, os.path.join(self.lab, "pages", "cards"))   # an area that is itself a link out of the project
        out = self.run_lab("check", self.lab, check=False)   # the pages of that area are gone, which is a problem of its own
        self.assertIn("pages checked", out); self.assertNotIn("hard link", out)

    def test_the_start_names_it_and_the_lab_runs(self):
        self.link(os.path.join(self.lab, "cast.json"), "reviews", "copy.txt")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
        p = subprocess.Popen([sys.executable, os.path.join(APP, "lab.py"), "serve", self.lab, "--port", str(port)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=self.env)
        lines, got = queue.Queue(), ""
        threading.Thread(target=lambda: [lines.put(x) for x in p.stdout], daemon=True).start()
        try:
            end = time.time() + 60
            while time.time() < end and not (BOTH in got and "Research Lab for" in got):
                try:
                    got += lines.get(timeout=0.5)
                except queue.Empty:
                    if p.poll() is not None:
                        break
            self.assertIn("hard link: " + BOTH, got); self.assertIn("Research Lab for", got)
            self.assertIsNone(p.poll())
        finally:
            p.kill(); p.wait(60); p.stdout.close()


class Look(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp(prefix="lab-test-hard-")); self.addCleanup(shutil.rmtree, self.d, True)

    def test_it_says_when_it_stops_early(self):
        with mock.patch.object(hardlinks, "SECONDS", -1):
            self.assertIn("stopped", "\n".join(hardlinks.look([self.d], self.d)))

    def test_a_name_stays_on_its_line(self):
        a = os.path.join(self.d, "a\nNOTE b\x1b[2J"); open(a, "w").close(); os.link(a, os.path.join(self.d, "c"))
        out = hardlinks.look([self.d], self.d)
        self.assertFalse([x for x in out if "\n" in x or "\x1b" in x]); self.assertIn("NOTE b", out[0])

    def test_a_long_list_is_cut_and_says_so(self):
        for n in range(hardlinks.SHOWN + 3):
            a = os.path.join(self.d, f"a{n}"); open(a, "w").close(); os.link(a, os.path.join(self.d, f"b{n}"))
        out = hardlinks.look([self.d], self.d)
        self.assertEqual(sum("one file with" in x for x in out), hardlinks.SHOWN); self.assertTrue(any("3 more" in x for x in out))

    def test_a_path_under_a_file_is_not_there(self):
        open(os.path.join(self.d, "a"), "w").close()
        self.assertEqual(hardlinks.look([os.path.join(self.d, "a", "b")], self.d), [])

    @unittest.skipIf(os.getuid() == 0, "root reads every folder")
    def test_a_folder_it_cannot_read_is_named(self):
        shut = os.path.join(self.d, "shut"); os.mkdir(shut, 0); self.addCleanup(os.chmod, shut, 0o700)
        self.assertIn("'shut' could not be read", "\n".join(hardlinks.look([self.d], self.d)))


if __name__ == "__main__":
    unittest.main()
