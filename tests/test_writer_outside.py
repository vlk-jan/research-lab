"""Only bounded named sources from an owner's read list. No real providers."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_second_model import server as sv
import project
import write
import cast


class OutsideSources(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.notes = self.home / "notes"
        self.notes.mkdir(mode=0o700)
        self.file = self.notes / "sample.md"
        self.file.write_text("test data for the draft")
        self.allowed = dict(read=[str(self.notes)], write=[])
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}))
        self.enterContext(patch.object(cast, "USER_SETTINGS", str(self.home / ".claude/settings.json")))
        self.enterContext(patch.object(sv, "writer_deny", return_value=[]))
        config = Path(project.CONFIG)
        self.addCleanup(cast.write_atomic, str(config), config.read_text())
        self.addCleanup(project._CACHE.update, mtime=None)
        self.change(self.allowed)

    def change(self, value):
        cfg = json.loads(Path(project.CONFIG).read_text())
        cfg["outside_folders"] = value
        cast.write_atomic(project.CONFIG, json.dumps(cfg))
        project._CACHE["mtime"] = None

    def test_strict_read_list_only(self):
        cfg, issues = project.check_config(dict(outside_folders=self.allowed))
        self.assertEqual(issues, [])
        self.assertEqual(cfg["outside_folders"], self.allowed)
        empty = dict(read=[], write=[])
        self.assertEqual(project.check_config({})[0]["outside_folders"], empty)
        link = self.home / "link"
        link.symlink_to(self.notes)
        hidden = self.home / ".ssh"
        hidden.mkdir()
        for value in (None, [], {"extra":[]}, {"read":True}, {"write":[str(self.notes)]},
                      *({"read":[str(x)]} for x in (self.home, "/", link, hidden, self.home / "missing", project.ROOT,
                                                        project.APP, Path(project.ROOT).parent, str(self.notes) + "/../notes"))):
            with self.subTest(value=value):
                cfg, issues = project.check_config({"outside_folders":value})
                self.assertTrue(any("outside_folders" in issue for issue in issues))
                self.assertEqual(cfg["outside_folders"], empty)

    def test_only_named_regular_owner_text(self):
        self.assertEqual(write.outside_text(str(self.file), []), self.file.read_text())
        self.assertIsNone(write.listed(str(self.notes / ".." / "other.md")))
        self.assertIsNone(write.listed(str(self.notes / ".hidden" / "other.md")))
        self.assertFalse(project.writable(str(self.file)))
        other = self.home / "notes-more"
        other.mkdir()
        (other / "foo.txt").write_text("outside")
        (self.notes / "link").symlink_to(other)
        (self.notes / "inside.md").symlink_to(self.file)
        (self.notes / ".hidden.md").write_text("hidden")
        (self.notes / "auth.md").write_text("sensitive")
        (self.notes / "payload.txt").write_bytes(b"binary\0text")
        (self.notes / "big.md").write_bytes(b"a" * 70000)
        (self.notes / "cred.txt").write_text("password: sample-only")
        (self.notes / "danger.md").write_text("danger")
        (self.notes / "danger.md").chmod(0o666)
        os.mkfifo(self.notes / "pipe.md")
        os.link(other / "foo.txt", self.notes / "hard.md")
        for path in (other / "foo.txt", self.notes / "link/foo.txt", self.notes / "../notes/sample.md", self.notes,
                     *(self.notes / name for name in ("inside.md", ".hidden.md", "auth.md", "payload.txt", "big.md", "cred.txt", "danger.md", "pipe.md", "hard.md"))):
            with self.subTest(path=path), self.assertRaises(ValueError):
                write.outside_text(str(path), [])
        for deny in ("Read", "Read(**/sample.md)", f"Read(/{self.file})", "Read(~/notes/**)"):
            with self.subTest(deny=deny), self.assertRaises(ValueError):
                write.outside_text(str(self.file), [deny])
        self.change({})
        with self.assertRaises(ValueError):
            write.outside_text(str(self.file), [])

    def test_unvouched_broker_cannot_request_outside_files(self):
        q = dict(state=project.STATE, task="Summarize", src=[str(self.file)])
        with patch.object(sv, "writer_run", side_effect=AssertionError), patch("logbook.caller", return_value=None):
            self.assertIn("error", sv.writer_post(q))

    def test_stdin_not_argv_and_no_outside_output(self):
        paper = self.notes / "example"
        paper.mkdir(mode=0o700)
        source = paper / "main.tex"
        source.write_text("test data for the draft")
        cfg = json.loads(Path(project.CONFIG).read_text())
        cfg.update(papers_dir=str(self.notes), outside_folders={})
        cast.write_atomic(project.CONFIG, json.dumps(cfg))
        project._CACHE["mtime"] = None
        self.assertEqual(project.papers_dir_path(), str(self.notes))

        # A Codex fixture with no other provider on PATH.
        exe = self.home / "codex"
        exe.write_text(f"#!{sys.executable}\n" + r"""
import sys
from pathlib import Path
if sys.argv[1:3] == ["login", "status"]: sys.exit(0)
assert sys.argv[-1] == "-"
assert "test data for the draft" not in repr(sys.argv)
assert "test data for the draft" in sys.stdin.read()
Path(sys.argv[sys.argv.index("-o") + 1]).write_text("Draft.")
""")
        exe.chmod(0o700)
        env = dict(PATH=str(self.home) + ":/usr/bin:/bin", HOME=str(self.home), LAB_DIR=project.LAB)
        cmd = [sys.executable, write.__file__, "--quiet", "--by", "chatgpt", "Summarize", "--from", str(source)]
        with tempfile.TemporaryFile() as log:
            env["LAB_WRITER_ROW"] = str(log.fileno())
            refused = subprocess.run(cmd, env=env, cwd=project.ROOT, capture_output=True, text=True, timeout=10, pass_fds=(log.fileno(),))
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("outside the project", refused.stderr)
            self.change(dict(read=[str(paper)], write=[]))
            rd = subprocess.run(cmd, env=env, cwd=project.ROOT, capture_output=True, text=True, timeout=10, pass_fds=(log.fileno(),))
        self.assertEqual(rd.returncode, 0, rd.stderr)
        self.assertIn("Draft.", rd.stdout)
        out = self.notes / "new.md"
        rd = subprocess.run(cmd + ["--out", str(out)], env=env, cwd=project.ROOT, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(rd.returncode, 0)
        self.assertFalse(out.exists())

    def test_final_recheck_catches_a_new_deny_a_replacement_and_revocation(self):
        with patch.object(subprocess, "Popen", side_effect=AssertionError):
            _, verify = write.outside_snapshot([str(self.file)], [])
            Path(cast.USER_SETTINGS).parent.mkdir()
            Path(cast.USER_SETTINGS).write_text(json.dumps({"permissions":{"deny":["Read(**/sample.md)"]}}))
            with self.assertRaises(cast.ProviderBlocked):
                cast.provider_start("claude", ["unused"], before_start=verify)
            Path(cast.USER_SETTINGS).unlink()
            self.file.write_text("changed")
            with self.assertRaises(cast.ProviderBlocked):
                cast.provider_start("chatgpt", ["unused"], before_start=verify)
            _, verify = write.outside_snapshot([str(self.file)], [])
            self.change({})
            with self.assertRaises(cast.ProviderBlocked):
                cast.provider_start("claude", ["unused"], before_start=verify)

    def test_verified_caller_and_no_automatic_replay(self):
        q = dict(state=project.STATE, task="Summarize", src=[str(self.file)])
        with patch.object(sv, "writer_run", return_value=subprocess.CompletedProcess([], 0, "Draft", "")) as run, \
                patch("logbook.caller", return_value=dict(id="id", kind="job", who="worker")), patch.object(sv, "writer_env", return_value={}):
            self.assertEqual(sv.writer_post(q, "verified")["out"], "Draft")
            self.assertEqual(run.call_args.args[1]["LAB_WRITER_OUTSIDE"], "1")
        with tempfile.TemporaryDirectory(dir=project.STATE) as state, patch.object(sv, "STATE", state), \
                patch.object(write, "SOURCES", os.path.join(state, "writer_sources.json")):
            out = Path(state, "drafts", "draft.md")
            out.parent.mkdir()
            out.write_text("Unique draft.")
            write.keep_sources(str(out), "Task", [str(self.file)])
            self.assertEqual(sv.writer_sources("Unique draft."), ("Task", []))
            Path(write.SOURCES).write_text(json.dumps({str(out):dict(task="Task", sources=[str(self.file)])}))
            self.assertEqual(sv.writer_sources("Unique draft."), ("Task", []))

    def test_sandbox_read_denials(self):
        path = Path(cast.USER_SETTINGS)
        path.parent.mkdir()
        _, verify = write.outside_snapshot([str(self.file)], [])
        bracketed = self.notes / "results[1]"
        bracketed.mkdir()
        alias = self.home / "alias"
        alias.symlink_to(bracketed)
        for deny in ([str(alias)], [str(self.file)], [str(self.notes)], ["~/notes"], ["**/*.md"], None, "invalid"):
            with self.subTest(deny=deny):
                path.write_text(json.dumps(dict(sandbox=dict(filesystem=dict(denyRead=deny)))))
                with self.assertRaises(ValueError):
                    write.attachments([str(self.file)], [])
                with self.assertRaises(cast.ProviderBlocked):
                    verify()
        path.write_text(json.dumps(dict(sandbox=dict(filesystem=dict(denyRead=[str(self.notes)+"more"])))))
        verify()

    def test_broker_client_does_not_need_outside_metadata(self):
        with patch.dict(os.environ, dict(LAB_SENT_BY="worker", LAB_WRITE_DIRECT="", LAB_CALLER="verified", LAB_PORT="1234")), \
                patch.object(sys, "argv", [write.__file__, "Task", "--from", str(self.file)]), \
                patch.object(project, "config", side_effect=AssertionError), \
                patch("ask.call", return_value=dict(out="Draft", err="", code=0)) as call, \
                self.assertRaises(SystemExit) as result:
            runpy.run_path(write.__file__, run_name="__main__")
        self.assertEqual(result.exception.code, 0)
        self.assertEqual(call.call_args.args[1]["src"], [str(self.file)])
        self.assertEqual(call.call_args.kwargs["headers"]["X-Lab-Caller"], "verified")

    def test_shared_or_linked_lab_config_grants_nothing(self):
        with tempfile.TemporaryDirectory() as state:
            path = Path(state, "lab.json")
            path.symlink_to(project.CONFIG)
            with patch.object(project, "CONFIG", str(path)), patch.object(project, "_CACHE", {"mtime":None}):
                self.assertEqual(project.config()["outside_folders"]["read"], [])
                path.unlink()
                path.write_text(json.dumps({"outside_folders":self.allowed}))
                path.chmod(0o666)
                self.assertEqual(project.config()["outside_folders"]["read"], [])
