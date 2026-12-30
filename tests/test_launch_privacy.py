"""A late privacy change blocks new processes. A running provider does not block the settings form."""
import fcntl
import json
import os
import subprocess
import threading
import unittest
from unittest import mock

from test_run_log import cast, project, server


class Launch(unittest.TestCase):
    def setUp(self):
        from test_settings_store import Settings
        self.settings = Settings()
        self.addCleanup(self.settings.doCleanups)
        self.settings.setUp()

    def make_private(self):
        q = dict(marks=self.settings.form()["marks"], lab=dict(private=True), cast={})
        self.assertNotIn("error", self.settings.save(q))
        return []

    def test_writer_cannot_start_after_settings_changed_while_preparing_arguments(self):
        with mock.patch.object(cast, "codex_args", side_effect=lambda *a, **kw: self.make_private()), \
                mock.patch.object(subprocess, "Popen") as start:
            got = server.writer_codex("system", "question", "chatgpt", {}, {}, "turn")
        self.assertIn("private", got["err"])
        self.assertIsNone(got["model"])
        start.assert_not_called()

    def test_auto_memory_is_disabled_only_for_the_claude_child(self):
        env = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "0", "LAB_ROLE": "reader"}
        with mock.patch.object(subprocess, "Popen") as start:
            cast.provider_start("claude", ["stub"], env=env)
            self.assertEqual(start.call_args.kwargs["env"], dict(env, CLAUDE_CODE_DISABLE_AUTO_MEMORY="1"))
            self.assertEqual(env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"], "0")
            cast.provider_start("chatgpt", ["stub"], env={})
            self.assertEqual(start.call_args.kwargs["env"], {})

    def test_images_or_interrupted_publication_block_every_provider(self):
        with mock.patch.object(subprocess, "Popen") as start:
            for marker in (False, True):
                self.settings.lab.write_text(json.dumps({"private_images": not marker}))
                if marker:
                    (self.settings.state / project.PENDING).touch()
                for family in cast.FAMILIES:
                    with self.assertRaises(cast.ProviderBlocked):
                        cast.provider_start(family, ["stub"])
            start.assert_not_called()

    def test_settings_publication_wins_before_launch(self):
        original = cast.fcntl.flock
        entered = threading.Event()
        stopped = []
        def lock(fd, operation):
            if operation == fcntl.LOCK_SH:
                entered.set()
            return original(fd, operation)
        def launch():
            try:
                cast.provider_start("gemini", ["stub"])
            except cast.ProviderBlocked as exc:
                stopped.append(str(exc))
        fd = os.open(project.LAB, os.O_RDONLY | os.O_DIRECTORY)
        with mock.patch.object(subprocess, "Popen") as start, mock.patch.object(cast.fcntl, "flock", side_effect=lock):
            try:
                original(fd, fcntl.LOCK_EX)
                worker = threading.Thread(target=launch, daemon=True)
                worker.start()
                self.assertTrue(entered.wait(2))
                with project.SETTINGS_LOCK:
                    self.settings.lab.write_text('{"private":true}')
            finally:
                os.close(fd)
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertIn("private", stopped[0])
            start.assert_not_called()

    def test_start_is_serialized_but_provider_wait_is_not(self):
        proc = mock.MagicMock(returncode=0)
        proc.__enter__.return_value = proc
        def start(*args, **kwargs):
            fd = os.open(project.LAB, os.O_RDONLY | os.O_DIRECTORY)
            try:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)
            return proc
        def communicate(prompt, timeout):
            finished = []
            worker = threading.Thread(target=lambda: finished.append(self.make_private()), daemon=True)
            worker.start()
            worker.join(3)
            self.assertEqual(finished, [[]])
            return "answer", ""
        proc.communicate.side_effect = communicate
        with mock.patch.object(subprocess, "Popen", side_effect=start):
            result = cast.provider_text(["stub"], family="chatgpt", prompt="question", env={})
        self.assertEqual(result.stdout, "answer")
        self.assertTrue(project.config()["private"])

    def test_timeout_kills_and_reaps_the_child(self):
        proc = mock.MagicMock()
        proc.__enter__.return_value = proc
        proc.communicate.side_effect = subprocess.TimeoutExpired(["stub"], 1)
        with mock.patch.object(subprocess, "Popen", return_value=proc), self.assertRaises(subprocess.TimeoutExpired):
            cast.provider_text(["stub"], family="claude", timeout=1, env={})
        proc.kill.assert_called_once()
        proc.__exit__.assert_called_once()
