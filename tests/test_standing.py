"""Tests of tools/standing.py: what each character is always sent, a hidden character in it, and a lesson added twice.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-standing-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402
import standing  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

ZW = "\u200b"


class Standing(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        self.kept = {}

    def keep(self, full):
        """Put the file back as it was at the end of the test."""
        if full not in self.kept:
            self.kept[full] = open(full, encoding="utf-8").read() if os.path.exists(full) else None
            self.addCleanup(lambda: cast.write_atomic(full, self.kept[full]) if self.kept[full] is not None else os.remove(full))
        return full

    def entry(self, cid, **change):
        self.keep(cast.REGISTRY)
        data = json.load(open(cast.REGISTRY, encoding="utf-8"))
        for c in data["cast"]:
            if c["id"] == cid:
                c.update(change)
        cast.write_atomic(cast.REGISTRY, json.dumps(data))

    def check(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            bad = server.check()
        return bad, out.getvalue().splitlines()

    def names(self, cid):
        return [os.path.relpath(p, project.ROOT).replace(os.sep, "/") for p, _ in standing.files(cid)]

    def test_fresh_project_is_quiet(self):
        self.assertEqual(standing.problems(), [])

    def test_hidden_character_in_lessons_is_counted(self):
        rel = cast.registry()["herald"]["lessons"]
        full = self.keep(os.path.join(project.ROOT, rel))
        before, _ = self.check()
        with open(full, "a", encoding="utf-8") as f:
            f.write(f"- 1.1.2026: Say it plainly{ZW}.\n")
        n = len(open(full, encoding="utf-8").read().splitlines())
        bad, lines = self.check()
        self.assertEqual(bad, before + 1)
        self.assertTrue(any(rel in ln and f":{n}:" in ln and "U+200B" in ln for ln in lines), lines)

    def test_white_space_is_seen_and_a_control_character_is_not(self):
        self.assertEqual(standing.hidden("a\tb\r\n\x0cc"), [])
        self.assertEqual(standing.hidden("a\x1bb\nc\ufe0f\U000e0100\u115f\uffa0"), [(1, "U+001B"), (2, "U+FE0F"), (2, "U+E0100"), (2, "U+115F"), (2, "U+FFA0")])
        for ch in "\u180b\u180f\u034f\u17b4\u17b5\u2065\U000e0080\U000e01f0\x1f\x0b\x1c\x1d\x1e\x85":
            self.assertEqual(len(standing.hidden("a" + ch + "b")), 1, hex(ord(ch)))

    def test_emoji_joiners_are_not_an_excuse_for_hidden_instructions(self):
        self.assertEqual(standing.hidden("co\u00adoperate ❤️ 👩🏽‍💻 🏳️‍🌈 👨‍👨‍👧‍👦"), [])
        for s in ("a\u200db", "a\u200d💻", "👩\u200db", "👩\u200d", "👩\U000e0061", "x\ufeff", "x\u200e", "x\ufe0f"):
            self.assertEqual(len(standing.hidden(s)), 1, repr(s))
        rel = cast.registry()["herald"]["lessons"]
        full = self.keep(os.path.join(project.ROOT, rel))
        with open(full, "w", encoding="utf-8") as f:
            f.write("\ufeff❤️\n\ufeff")
        self.assertEqual([x.split(": the character")[0] for x in standing.problems() if rel in x], [f"HIDDEN {rel}:2"])

    def test_heavy_brief_is_a_note(self):
        full = self.keep(os.path.join(project.ROOT, cast.registry()["owl"]["instruction"]))
        before, _ = self.check()
        with open(full, "a", encoding="utf-8") as f:
            f.write("x" * standing.LIMIT)
        bad, lines = self.check()
        self.assertEqual(bad, before)
        self.assertEqual(len([ln for ln in lines if ln.startswith("NOTE") and "owl" in ln and "characters" in ln]), 1, lines)

    def test_lesson_twice_and_hidden_are_refused(self):
        full = self.keep(os.path.join(project.ROOT, cast.registry()["owl"]["lessons"]))
        with open(full, "a", encoding="utf-8") as f:
            f.write("\n- 3.4.2025: Name the source.\n")
        text = open(full, encoding="utf-8").read()
        for lesson in ("Name the source.", f"Name the{ZW} figure."):
            self.assertIn("error", server.cast_post("owl", "lesson", dict(add=lesson)))
            self.assertEqual(open(full, encoding="utf-8").read(), text)

    def test_voice_briefs_used_even_when_not_listed_in_the_cast(self):
        self.entry("herald", family="gemini", instruction="custom.md", also=[])
        self.entry("writer", family="claude", also=[])
        for cid, name in (("herald", "what-matters.md"), ("herald", "briefs/herald.md"), ("writer", "briefs/writer_chat.md")):
            path = self.keep(os.path.join(project.PAGES, "guide", name))
            cast.write_atomic(path, "Hidden" + ZW)
            rel = os.path.relpath(path, project.ROOT)
            self.assertEqual(self.names(cid).count(rel), 1)
            self.assertTrue(any(f"HIDDEN {rel}:1:" in line for line in standing.problems()))
        self.entry("writer", also=[dict(path="custom/writer_chat.md")])
        self.assertNotIn(project.LABREL + "/pages/guide/briefs/writer_chat.md", self.names("writer"))

    def test_herald_on_fallback(self):
        agents = self.keep(os.path.join(project.ROOT, "AGENTS.md"))
        cast.write_atomic(agents, "Agents.\n")
        self.entry("herald", family="claude", fallback="chatgpt")
        self.assertNotIn("AGENTS.md", self.names("herald"))
        self.assertNotIn("CLAUDE.md", self.names("herald"))
        with mock.patch.object(cast, "family_problem", lambda f, **kw: "no claude" if f == "claude" else None):
            got = self.names("herald")
        self.assertIn("AGENTS.md", got)
        self.assertNotIn("CLAUDE.md", got)

    def test_claude_runs_count_project_instructions_even_with_ignored_or_empty_family(self):
        agents = self.keep(os.path.join(project.ROOT, "AGENTS.md"))
        cast.write_atomic(agents, "Agents.\n")
        for cid, family in (("main", "chatgpt"), ("steward", "metacentrum"), ("referee", None)):
            with self.subTest(cid=cid):
                self.entry(cid, family=family)
                names = self.names(cid)
                self.assertIn("CLAUDE.md", names)
                self.assertNotIn("AGENTS.md", names)

    def test_referee_on_chatgpt_body_only(self):
        self.entry("referee", family="chatgpt")
        agent = cast.registry()["referee"]["agent"]
        got = standing.files("referee")
        self.assertEqual(self.names("referee"), [agent])
        self.assertFalse(got[0][1].startswith("---"))
        self.assertIn("CLAUDE.md", self.names("audit"))
        self.assertIn(project.LABREL + "/pages/reviews/briefs/common.md", self.names("audit"))

    def test_a_file_outside_the_project_is_not_read(self):
        out = tempfile.mkdtemp(prefix="lab-test-standing-out-"); self.addCleanup(shutil.rmtree, out, True)
        far = os.path.join(out, "secret.md")
        with open(far, "w", encoding="utf-8") as f:
            f.write(f"A secret{ZW}.\n" + "x" * standing.LIMIT)
        link = os.path.join(project.PAGES, "guide", "briefs", "far.md")
        os.symlink(far, link); self.addCleanup(os.remove, link)
        before = [p for p, _ in standing.files("owl")]
        for path in (far, os.path.relpath(far, project.ROOT), os.path.relpath(link, project.ROOT)):   # an absolute path, a way out with .., a link
            self.entry("owl", also=[dict(path=path)])
            self.assertEqual([p for p, _ in standing.files("owl")], before, path)
            self.assertEqual(standing.problems(), [], path)

    def test_a_pipe_in_place_of_instructions_does_not_stall_the_check(self):
        pipe = os.path.join(project.ROOT, "pipe.md")
        os.mkfifo(pipe)
        self.addCleanup(os.unlink, pipe)
        command = "import standing, sys; assert standing.read(sys.argv[1]) is None"
        subprocess.run([sys.executable, "-c", command, pipe], cwd=os.path.join(APP, "tools"), timeout=3, check=True)

    def test_bad_cast_paths_do_not_hide_other_instructions(self):
        self.entry("referee", family="chatgpt", agent=None)
        self.entry("owl", instruction=42, also=[None, dict(path=["invalid"])])
        rel = cast.registry()["owl"]["lessons"]
        full = self.keep(os.path.join(project.ROOT, rel))
        cast.write_atomic(full, "Remember" + ZW)
        self.assertEqual(self.names("referee"), [])
        lines = standing.problems()
        self.assertIn(f"CAST {project.LABREL}/cast.json: owl has invalid instruction paths", lines)
        self.assertTrue(any(f"HIDDEN {rel}:1:" in line for line in lines))

    def test_unknown_family_gives_a_row(self):
        self.entry("owl", family="gemini")
        self.assertTrue(self.names("owl"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            standing.main()
        self.assertIn("owl", out.getvalue())


if __name__ == "__main__":
    unittest.main()
