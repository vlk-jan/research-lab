"""Tests for Phase 2 automatic provider fallback on usage limit and safe page import.

    PYTHONPATH=tests python3 -m unittest tests/test_fallback_and_import.py
"""
import atexit
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))

if "project" not in sys.modules:
    TMP = tempfile.mkdtemp(prefix="lab-test-fallback-import-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run(
        [sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"],
        check=True,
        capture_output=True,
    )
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import cast  # noqa: E402
import page_import  # noqa: E402
import project  # noqa: E402
import usage_resume  # noqa: E402


class UsageLimitFallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lab-fb-state-")
        self.addCleanup(self.tmp.cleanup)
        self.state_dir = self.tmp.name
        self.kept_config = open(project.CONFIG, encoding="utf-8").read()
        self.kept_reg = open(cast.REGISTRY, encoding="utf-8").read()

        self.bin_dir = os.path.join(self.tmp.name, "bin")
        os.makedirs(self.bin_dir)
        for name in ("claude", "codex"):
            p = os.path.join(self.bin_dir, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write(f"#!{sys.executable}\nimport sys\nsys.exit(0)\n")
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)

        for patcher in (
            mock.patch.object(project, "STATE", self.state_dir),
            mock.patch.dict(os.environ, {"PATH": self.bin_dir + os.pathsep + "/usr/bin" + os.pathsep + "/bin"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        cast._CODEX.update(t=0, problem=None)
        project._CACHE["mtime"] = None

    def tearDown(self):
        cast.write_atomic(project.CONFIG, self.kept_config)
        cast.write_atomic(cast.REGISTRY, self.kept_reg)
        project._CACHE["mtime"] = None
        cast._CODEX.update(t=0, problem=None)

    def _set_config(self, **updates):
        raw = json.load(open(project.CONFIG, encoding="utf-8"))
        raw.update(updates)
        cast.write_atomic(project.CONFIG, json.dumps(raw))
        project._CACHE["mtime"] = None

    def test_usage_paused_tolerates_missing_corrupt_and_symlink(self):
        self.assertFalse(cast.usage_paused("claude"))

        path = os.path.join(self.state_dir, usage_resume.STATE_FILE)
        with open(path, "w", encoding="utf-8") as f:
            f.write("{corrupt json")
        self.assertFalse(cast.usage_paused("claude"))

        with open(path, "w", encoding="utf-8") as f:
            json.dump(["not", "a", "dict"], f)
        self.assertFalse(cast.usage_paused("claude"))

        os.unlink(path)
        victim = os.path.join(self.state_dir, "victim.json")
        with open(victim, "w", encoding="utf-8") as f:
            json.dump({"claude": {"reset_at": time.time() + 3600}}, f)
        os.symlink(victim, path)
        self.assertFalse(cast.usage_paused("claude"))

    def test_a_pause_never_outlasts_the_longest_cooldown(self):
        now, week = time.time(), usage_resume.MAX_COOLDOWN
        for entry, lasts in ((dict(reset_at=now + 900 * 86400, recorded_at=now), True), (dict(reset_at=now + 900 * 86400, recorded_at=now - week - 1), False),
                             (dict(reset_at=now + 900 * 86400, recorded_at=now + 800 * 86400), True), (dict(reset_at=now + 900 * 86400), True)):
            with open(os.path.join(self.state_dir, usage_resume.STATE_FILE), "w", encoding="utf-8") as f:
                json.dump({"claude": entry}, f)
            os.utime(f.name, (now, now))
            self.assertEqual(cast.usage_paused("claude", now=now), lasts, entry)
            until = usage_resume.blocked_until(self.state_dir, "claude", now=now)
            self.assertEqual(until is not None, lasts, entry)
            self.assertLessEqual(usage_resume.reported(self.state_dir, now)["claude"]["reset_at"], now + week)
            self.assertEqual(usage_resume.clear_expired(self.state_dir, now=now), [] if lasts else ["claude"])

    def test_a_pause_without_a_usable_record_time_ends_too(self):
        now, day = time.time(), 86400
        path = os.path.join(self.state_dir, usage_resume.STATE_FILE)
        for entry in ({}, dict(recorded_at="today"), dict(recorded_at=now + 2 * day), dict(recorded_at=now + 800 * day)):
            for field in ("reset_at", "until"):
                with self.subTest(entry=entry, field=field):
                    with open(path, "w", encoding="utf-8") as f:
                        json.dump({"claude": dict(entry, **{field: now + 900 * day})}, f)
                    for later, paused in ((0, True), (6 * day, True), (8 * day, False)):   # the file is never written again
                        self.assertEqual(cast.usage_paused("claude", now=now + later), paused)
                        self.assertEqual(usage_resume.blocked_until(self.state_dir, "claude", now=now + later) is not None, paused)
        usage_resume.record(self.state_dir, "chatgpt", now + 60, now=now)   # a write for another provider does not start it anew
        os.utime(path, (now + 5 * day,) * 2)
        self.assertFalse(cast.usage_paused("claude", now=now + 8 * day))
        self.assertIsNone(usage_resume.blocked_until(self.state_dir, "claude", now=now + 8 * day))

    def test_a_pause_from_a_clock_set_back_since_is_dropped(self):
        now = time.time()
        usage_resume.record(self.state_dir, "claude", now + 401 * 86400, now=now + 400 * 86400)
        os.utime(os.path.join(self.state_dir, usage_resume.STATE_FILE), (now + 400 * 86400,) * 2)
        self.assertFalse(cast.usage_paused("claude", now=now))
        self.assertIsNone(usage_resume.blocked_until(self.state_dir, "claude", now=now))
        self.assertEqual(usage_resume.clear_expired(self.state_dir, now=now), ["claude"])

    def test_family_now_switches_to_healthy_fallback_when_primary_paused_and_returns_after_expiry(self):
        c = {"id": "herald", "family": "claude", "fallback": "chatgpt", "settings": {"model": "claude-opus-5-6"}}
        now = time.time()
        usage_resume.record(self.state_dir, "claude", now + 600, reason="5-hour limit", now=now)

        self.assertTrue(cast.usage_paused("claude", now=now))
        self.assertFalse(cast.usage_paused("chatgpt", now=now))

        fam, settings = cast.family_now(c)
        self.assertEqual(fam, "chatgpt")
        self.assertEqual(settings, {})

        # Once the pause expires, family_now returns to primary with its settings
        usage_resume.record(self.state_dir, "claude", now - 10, reason="expired", now=now - 100)
        self.assertFalse(cast.usage_paused("claude", now=now))
        fam2, settings2 = cast.family_now(c)
        self.assertEqual(fam2, "claude")
        self.assertEqual(settings2, {"model": "claude-opus-5-6"})

    def test_family_now_stays_on_primary_when_fallback_is_also_paused(self):
        c = {"id": "herald", "family": "claude", "fallback": "chatgpt", "settings": {"model": "claude-opus-5-6"}}
        now = time.time()
        usage_resume.record(self.state_dir, "claude", now + 600, reason="claude limit", now=now)
        usage_resume.record(self.state_dir, "chatgpt", now + 900, reason="codex limit", now=now)

        fam, settings = cast.family_now(c)
        self.assertEqual(fam, "claude")
        self.assertEqual(settings, {"model": "claude-opus-5-6"})

    def test_family_now_stays_on_primary_when_fallback_has_problem(self):
        c = {"id": "herald", "family": "claude", "fallback": "chatgpt", "settings": {"model": "claude-opus-5-6"}}
        now = time.time()
        usage_resume.record(self.state_dir, "claude", now + 600, reason="claude limit", now=now)

        with mock.patch.object(cast, "family_problem", side_effect=lambda f, **kw: "Codex missing" if f == "chatgpt" else None):
            fam, settings = cast.family_now(c)
        self.assertEqual(fam, "claude")
        self.assertEqual(settings, {"model": "claude-opus-5-6"})

    def test_family_now_respects_private_true_and_private_images(self):
        c = {"id": "herald", "family": "claude", "fallback": "chatgpt", "settings": {"model": "claude-opus-5-6"}}
        now = time.time()
        usage_resume.record(self.state_dir, "claude", now + 600, reason="claude limit", now=now)

        self._set_config(private=True)
        fam, settings = cast.family_now(c)
        self.assertEqual(fam, "claude")
        self.assertEqual(settings, {"model": "claude-opus-5-6"})

        self._set_config(private=False, private_images=True)
        fam2, _ = cast.family_now(c)
        self.assertEqual(fam2, "claude")

    def test_second_model_switches_when_paused_and_returns_when_expired(self):
        self._set_config(private=False, second_model={"family": "chatgpt", "model": "gpt-x", "fallback": "claude"})
        now = time.time()
        usage_resume.record(self.state_dir, "chatgpt", now + 600, reason="429 rate limit", now=now)

        sm = cast.second_model()
        self.assertEqual(sm["family"], "claude")
        self.assertEqual(sm["model"], project.CLAUDE_MODEL)

        usage_resume.record(self.state_dir, "chatgpt", now - 5, reason="expired", now=now - 60)
        sm2 = cast.second_model()
        self.assertEqual(sm2["family"], "chatgpt")
        self.assertEqual(sm2["model"], "gpt-x")


class SafePageImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lab-page-import-")
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "proj")
        self.lab = os.path.join(self.root, "lab")
        self.pages = os.path.join(self.lab, "pages")
        self.src_dir = os.path.join(self.tmp.name, "incoming")
        os.makedirs(self.pages)
        os.makedirs(self.src_dir)
        with open(os.path.join(self.lab, "lab.json"), "w", encoding="utf-8") as f:
            json.dump({"project": "ImportTest", "private_words": ["SecretCodename", "Dvořák"]}, f)
        with open(os.path.join(self.lab, "cast.json"), "w", encoding="utf-8") as f:
            json.dump({"cast": []}, f)
        # An existing valid page for relative link checks
        with open(os.path.join(self.pages, "existing.md"), "w", encoding="utf-8") as f:
            f.write("# Existing\n")

    def _make_src(self, name, content):
        p = os.path.join(self.src_dir, name)
        mode = "wb" if isinstance(content, bytes) else "w"
        kw = {} if isinstance(content, bytes) else {"encoding": "utf-8"}
        with open(p, mode, **kw) as f:
            f.write(content)
        return p

    def test_imports_clean_md_and_txt_and_refuses_overwrite_without_flag(self):
        src = self._make_src("note.md", "# Title\n\nSee [existing](../existing.md) and [web](https://example.com).\n")
        res = page_import.import_page(src, "notes/imported.md", root=self.root, labrel="lab")
        self.assertEqual(res["dest"], os.path.join(os.path.realpath(self.pages), "notes", "imported.md"))
        self.assertEqual(res["warnings"], [])
        self.assertGreater(res["bytes"], 0)
        self.assertIn("# Title", open(res["dest"], encoding="utf-8").read())

        # Overwrite refused by default
        src2 = self._make_src("note2.txt", "# Replaced\n")
        with self.assertRaises(FileExistsError):
            page_import.import_page(src2, "notes/imported.md", root=self.root, labrel="lab")

        # Overwrite succeeds when overwrite=True
        res2 = page_import.import_page(src2, "notes/imported.md", root=self.root, labrel="lab", overwrite=True)
        self.assertEqual(open(res2["dest"], encoding="utf-8").read(), "# Replaced\n")

    def test_concurrent_creation_preserves_the_other_page(self):
        src = self._make_src("new.md", "incoming")
        dest = os.path.join(self.pages, "new.md")

        def create(*args):
            with open(dest, "w") as f:
                f.write("other writer")

        with mock.patch.object(page_import, "_check_links", side_effect=create), self.assertRaises(FileExistsError):
            page_import.import_page(src, "new.md", root=self.root, labrel="lab")
        with open(dest) as f:
            self.assertEqual(f.read(), "other writer")

    def test_strict_import_checks_encoded_words_and_requires_valid_settings(self):
        src = self._make_src("new.md", "Dvo%C5%99%C3%A1k")
        cfg = os.path.join(self.lab, "lab.json")
        for raw in (json.dumps({"private_words": ["Dvořák"]}), '{"private_words":["x"],"private_words":[]}', "[]", None):
            if raw is None:
                os.unlink(cfg)
            else:
                with open(cfg, "w") as f:
                    f.write(raw)
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                page_import.import_page(src, "new.md", root=self.root, labrel="lab", strict_private=True)
            self.assertFalse(os.path.exists(os.path.join(self.pages, "new.md")))

    def test_refuses_traversal_absolute_standing_and_bad_extensions(self):
        src = self._make_src("ok.md", "# Hello\n")
        bad_dests = [
            "../escape.md",
            "notes/../../escape.md",
            "/tmp/abs.md",
            "~/home.md",
            ".hidden/file.md",
            "notes/file.txt",
            "guide/writer.md",
            "guide/lessons/herald.md",
            "guide/briefs/herald.md",
            "reviews/briefs/referee.md",
        ]
        for dest in bad_dests:
            with self.subTest(dest=dest):
                with self.assertRaises(ValueError):
                    page_import.import_page(src, dest, root=self.root, labrel="lab")

        # Bad source extension
        py_src = self._make_src("bad.py", "print(1)\n")
        with self.assertRaises(ValueError):
            page_import.import_page(py_src, "notes/bad.md", root=self.root, labrel="lab")

        # Oversized source
        big_src = self._make_src("big.md", b"a" * (page_import.MAX_BYTES + 1))
        with self.assertRaises(ValueError):
            page_import.import_page(big_src, "notes/big.md", root=self.root, labrel="lab")

    def test_refuses_symlinked_source_and_symlinked_destination(self):
        real_src = self._make_src("real.md", "# Real\n")
        link_src = os.path.join(self.src_dir, "link.md")
        os.symlink(real_src, link_src)
        with self.assertRaises(ValueError):
            page_import.import_page(link_src, "notes/from_link.md", root=self.root, labrel="lab")

        # Symlinked destination file
        outside = os.path.join(self.tmp.name, "outside.md")
        with open(outside, "w", encoding="utf-8") as f:
            f.write("original")
        link_dest = os.path.join(self.pages, "linked.md")
        os.symlink(outside, link_dest)
        with self.assertRaises(ValueError):
            page_import.import_page(real_src, "linked.md", root=self.root, labrel="lab", overwrite=True)
        self.assertEqual(open(outside, encoding="utf-8").read(), "original")

        # Symlinked destination parent folder
        outside_dir = os.path.join(self.tmp.name, "outside_dir")
        os.makedirs(outside_dir)
        os.symlink(outside_dir, os.path.join(self.pages, "linked_dir"))
        with self.assertRaises(ValueError):
            page_import.import_page(real_src, "linked_dir/sub.md", root=self.root, labrel="lab")

    def test_sanitizes_control_chars_and_dangerous_html_and_reports_links_and_private_words(self):
        body = (
            "# Report\x00\x07\n\n"
            "<script>alert(1)</script>"
            '<iframe src="https://evil.example"></iframe>'
            "Safe paragraph mentioning Dvorak and SecretCodename.\n\n"
            "Bad link: [passwd](../../etc/passwd)\n"
            "Broken link: [missing](nope.md)\n"
            "Good link: [ok](existing.md)\n"
        )
        src = self._make_src("dirty.md", body)
        res = page_import.import_page(src, "dirty.md", root=self.root, labrel="lab")
        written = open(res["dest"], encoding="utf-8").read()

        self.assertNotIn("\x00", written)
        self.assertNotIn("\x07", written)
        self.assertNotIn("<script", written.lower())
        self.assertNotIn("<iframe", written.lower())
        self.assertIn("Safe paragraph", written)

        joined = "\n".join(res["warnings"])
        self.assertIn("control character", joined)
        self.assertIn("script", joined)
        self.assertIn("iframe", joined)
        self.assertIn("escaping link target", joined)
        self.assertIn("../../etc/passwd", joined)
        self.assertIn("broken relative link target", joined)
        self.assertIn("nope.md", joined)
        self.assertIn("SecretCodename", joined)
        self.assertIn("Dvořák", joined)

        # strict_private=True refuses without writing
        with self.assertRaises(ValueError) as ctx:
            page_import.import_page(src, "strict_blocked.md", root=self.root, labrel="lab", strict_private=True)
        self.assertIn("strict-private", str(ctx.exception))
        self.assertFalse(os.path.exists(os.path.join(self.pages, "strict_blocked.md")))

    def test_cli_import_page(self):
        src = self._make_src("cli.md", "# CLI Import\n\nContains SecretCodename.\n")
        env = {k: v for k, v in os.environ.items() if k != "LAB_DIR"}

        # Succeeds with warning via --lab
        r = subprocess.run(
            [sys.executable, os.path.join(APP, "lab.py"), "import-page", src, "notes/cli.md", "--lab", self.lab],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Imported", r.stdout)
        self.assertIn("WARNING:", r.stdout)
        self.assertIn("SecretCodename", r.stdout)
        self.assertTrue(os.path.isfile(os.path.join(self.pages, "notes", "cli.md")))

        # Fails without --overwrite
        r2 = subprocess.run(
            [sys.executable, os.path.join(APP, "lab.py"), "import-page", src, "notes/cli.md"],
            capture_output=True,
            text=True,
            env=dict(env, LAB_DIR=self.lab),
        )
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("already exists", r2.stderr)

        # Fails with --strict-private even with --overwrite
        r3 = subprocess.run(
            [sys.executable, os.path.join(APP, "lab.py"), "import-page", src, "notes/cli.md", "--overwrite", "--strict-private"],
            capture_output=True,
            text=True,
            env=dict(env, LAB_DIR=self.lab),
        )
        self.assertNotEqual(r3.returncode, 0)
        self.assertIn("strict-private", r3.stderr)

        # Succeeds with --overwrite (without --strict-private)
        r4 = subprocess.run(
            [sys.executable, os.path.join(APP, "lab.py"), "import-page", src, "notes/cli.md", "--overwrite"],
            capture_output=True,
            text=True,
            env=dict(env, LAB_DIR=self.lab),
        )
        self.assertEqual(r4.returncode, 0, r4.stderr)


if __name__ == "__main__":
    unittest.main()
