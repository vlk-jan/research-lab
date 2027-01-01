"""Run the fixed remote reader in a local subprocess. Never contact an SSH server."""
import json
import shlex
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from test_lab_jobs_news import server
import logbook
import project
import remote_launch
import remote_read


class RemoteRead(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "remote"
        self.folder.mkdir()
        self.state = self.root / "nested/lab/state"
        self.state.mkdir(parents=True)
        (self.state / "experiments.json.lock").touch()
        self.calls = self.root / "calls"
        self.stub = self.root / "ssh"
        self.stub.write_text(f"""#!{sys.executable}
import json, os, shlex, sys
with open({str(self.calls)!r}, 'a') as out:
    print(json.dumps(sys.argv[1:]), file=out)
args = shlex.split(sys.argv[-1])
os.execv(sys.executable, [sys.executable, *args[1:]])
""")
        self.stub.chmod(0o700)
        self.machine = dict(name="cluster", kind="slurm", ssh=["first", "second"])
        self.req = dict(state=server.STATE, machine="cluster", experiment="test-1")
        self.grant = (str(self.folder), 12)
        for obj, attr, value in (
            (logbook, "caller", mock.Mock(side_effect=lambda key: {"id": "run"} if key == "active" else None)),
            (remote_read.experiment, "FILE", str(self.state / "experiments.json")),
            (remote_read, "SSH", str(self.stub)), (project, "ROOT", str(self.root)),
            (project, "LABREL", "nested/lab"), (server, "machines_cfg", lambda: [self.machine]),
            (remote_launch, "lookup", mock.Mock(return_value=self.grant)),
        ):
            patch = mock.patch.object(obj, attr, value)
            patch.start()
            self.addCleanup(patch.stop)

    def read(self, **kwargs):
        return server.machine_read({**self.req, **kwargs}, "active")

    def test_fixed_command_log_and_binary_fetch(self):
        (self.folder / "logs").mkdir()
        (self.folder / "logs/train").write_text("extra\n" + "ok\n" * 100)
        self.assertEqual(self.read(log="logs/train"), {"log": "ok\n" * 100})
        (self.folder / "data.bin").write_bytes(b"\0\xff")
        result = self.read(fetch="data.bin")
        self.assertEqual(result, dict(fetched="nested/lab/state/fetched/test-1/data.bin", bytes=2))
        dest = self.root / result["fetched"]
        (self.folder / "data.bin").write_bytes(b"other")
        self.assertIn("already exists", self.read(fetch="data.bin")["error"])
        self.assertEqual(dest.read_bytes(), b"\0\xff")
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(call == calls[0] for call in calls))
        self.assertEqual(calls[0][-2:], ["first", remote_read.COMMAND])
        self.assertNotIn(str(self.folder), calls[0][-1])

    def test_fetch_keeps_the_relative_path(self):
        for fold in ("fold1", "fold2"):
            (self.folder / fold).mkdir()
            (self.folder / fold / "metrics.json").write_text(fold)
            self.assertEqual(self.read(fetch=fold + "/metrics.json"),
                             dict(fetched=f"nested/lab/state/fetched/test-1/{fold}/metrics.json", bytes=5))
        dest = self.state / "fetched/test-1"
        self.assertEqual([(dest / fold / "metrics.json").read_text() for fold in ("fold1", "fold2")], ["fold1", "fold2"])
        self.assertIn("already exists", self.read(fetch="fold1/metrics.json")["error"])
        # A link planted in the destination is never followed.
        (self.folder / "fold3").mkdir()
        (self.folder / "fold3/metrics.json").write_text("new")
        outside = self.root / "outside"
        outside.mkdir()
        (dest / "fold3").symlink_to(outside)
        self.assertIn("error", self.read(fetch="fold3/metrics.json"))
        self.assertEqual(list(outside.iterdir()), [])
        self.assertIn("error", self.read(fetch="fold1/../fold4"))

    def test_log_warns_when_text_preview_cannot_represent_the_result(self):
        path = self.folder / "result"
        for data in (b"partial\xff\n", b"a\0b"):
            path.write_bytes(data)
            result = self.read(log="result")
            self.assertIn("--fetch", result["warning"])
            self.assertEqual(result["log"], data.decode("utf-8", "replace"))
        path.write_text("valid \ufffd\n")
        self.assertEqual(self.read(log="result"), {"log": "valid \ufffd\n"})

    def test_no_contact(self):
        self.assertIn("error", logbook.post(dict(self.req, log="file"), ""))
        for bad in ("", None, [], "/etc/passwd", "x//file", "./file", "../x", "-o", "x/-o", "a;id", "x\n",
                    "AGENTS.md", "sub/claude.MD", "id_rsa", "key.pem", ".env", "x/.git/config"):
            self.assertIn("error", self.read(fetch=bad), bad)
        for fields in (dict(machine="other"), dict(job="42"), dict(fetch="file"), dict(experiment="../b")):
            self.assertIn("error", self.read(log="file", **fields))
        remote_launch.lookup.return_value = None
        self.assertIn("error", self.read(log="file"))
        remote_launch.lookup.return_value = self.grant
        self.machine["ssh"][0] = "-oProxyCommand=bad"
        self.assertIn("error", self.read(log="file"))
        self.assertFalse(self.calls.exists())

    def test_refuse_links_and_special_files(self):
        import os
        outside = self.root / "outside"
        outside.write_text("private")
        (self.folder / "link").symlink_to(outside)
        (self.folder / "sub").symlink_to(self.root)
        os.link(outside, self.folder / "hard")
        os.mkfifo(self.folder / "fifo")
        for path in ("link", "sub/outside", "hard", "fifo"):
            self.assertIn("error", self.read(log=path))
        (self.folder / "regular").write_text("data")
        (self.root / "alias").symlink_to(self.root)
        remote_launch.lookup.return_value = (str(self.root / "alias/remote"), 12)
        self.assertIn("error", self.read(log="regular"))

    def test_ended_caller_cannot_receive_a_result(self):
        for kind in ("log", "fetch"):
            with mock.patch.object(remote_read, "_receive", return_value=b"data") as receive:
                logbook.caller.side_effect = [{"id": "run"}, None]
                self.assertIn("error", self.read(**{kind: "out"}))
                receive.assert_called_once()
        self.assertFalse((self.state / "fetched").exists())

    def test_cli_launch_in_progress_prevents_publication(self):
        import fcntl
        with open(self.state / "experiments.json.lock", "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with mock.patch.object(remote_read, "_receive", return_value=b"data"):
                self.assertIn("error", self.read(fetch="result"))
        self.assertFalse((self.state / "fetched").exists())

    def test_local_link_and_stale_grant(self):
        (self.folder / "result").write_text("data")
        remote_launch.lookup.side_effect = [self.grant, (str(self.folder), 13)]
        self.assertIn("error", self.read(fetch="result"))
        self.assertFalse((self.state / "fetched").exists())
        remote_launch.lookup.side_effect = None
        (self.state / "fetched").symlink_to(self.root)
        self.assertIn("error", self.read(fetch="result"))
        self.assertFalse((self.root / "test-1").exists())

    def test_reads_end_at_the_observed_log_size_and_reject_partial_fetches(self):
        path = self.folder / "result"
        for mode, kind in (("ab", "log"), ("wb", "fetch"), ("ab", "fetch"), ("r+b", "fetch")):
            path.write_bytes(b"x" * 65536)
            # Change the file after the remote reader measures it, before it reads.
            reader = remote_read.READER.replace("info = os.fstat(fd)", f"""info = os.fstat(fd)
with open({str(path)!r}, {mode!r}) as out:
    out.write(b'new')
os.utime({str(path)!r}, (1, 1))""")
            with mock.patch.object(remote_read, "COMMAND", "/usr/bin/python3 -I -S -B -c " + shlex.quote(reader)):
                result = self.read(**{kind: "result"})
            if kind == "log":
                self.assertEqual(result, {"log": "x" * 65536})
            else:
                self.assertIn("error", result)
                self.assertFalse((self.state / "fetched").exists())

    def test_limits_and_broken_transport(self):
        (self.folder / "big").write_bytes(b"x" * (4 * 1024 * 1024 + 1))
        self.assertIn("error", self.read(fetch="big"))
        self.assertEqual(self.read(log="big"), {"log": "x" * 65536})
        for code in ("print('noise')", "print('x' * 1000000)", "import time; time.sleep(3)"):
            self.stub.write_text(f"#!{sys.executable}\n" + code)
            with mock.patch.object(remote_read, "TIMEOUT", .4):
                self.assertIn("error", self.read(log="big"))
        self.assertFalse((self.state / "fetched").exists())
