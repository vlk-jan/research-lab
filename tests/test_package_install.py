"""The server's package click, with a stub installer and a temporary project only."""
import io
import json
import os
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from test_second_model import server as sv
import owner
import package_web as pkg
import work


EXECUTE = pkg.execute


class Install(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(dir=sv.ROOT))
        self.root = Path(folder).resolve()
        self.v = self.root / ".venv"
        (self.v / "bin").mkdir(parents=True)
        (self.v / "lib").mkdir()
        (self.v / "bin/python").symlink_to(Path(sys.executable).resolve())
        (self.v / "pyvenv.cfg").write_text("home = /usr/bin\n")
        self.enterContext(patch.object(sv, "ROOT", str(self.root)))
        outside = self.enterContext(tempfile.TemporaryDirectory(dir=self.root.parent))
        self.enterContext(patch.object(sv, "guard_home", return_value=str(Path(outside).resolve())))
        self.enterContext(patch.object(owner, "SESSIONS", ["valid"]))
        self.enterContext(patch.object(sv, "APPROVE_TOKENS", {}))
        self.enterContext(patch.object(work, "PATH", str(self.root / "work.json")))
        self.enterContext(patch.object(sv, "needs_load", return_value={}))
        self.enterContext(patch.object(sv, "EXP_PROCS", {}))
        self.enterContext(patch.object(pkg, "BINARIES", [str(Path(sys.executable).resolve())]))
        self.enterContext(patch.object(pkg, "PYTHONS", [str(Path(sys.executable).resolve().parent)]))
        self.stub = self.enterContext(patch.object(pkg, "execute", return_value=(True, "Installed sample")))
        self.row = dict(name="Package request: sample==1.2 other", note="missing imports", started=1234, ended=None, run="abcd", who="worker", status="waiting")
        work.save([self.row])

    def post(self, action, session="valid", site="same-origin", **kw):
        raw = json.dumps(kw).encode()
        h = Mock(path="/api/packages/" + action, rfile=io.BytesIO(raw),
                 headers={"Content-Length": str(len(raw)), "X-Lab-Owner": session, "Sec-Fetch-Site": site})
        sv.H.do_POST(h)
        return json.loads(h.send.call_args.args[0])

    def grant(self):
        request = next(x["package_id"] for x in sv.needs_view() if x.get("packages"))
        return dict(request=request, token=self.post("token", request=request)["token"])

    def test_owner_only_once_and_only_the_command_shown(self):
        with patch.dict(os.environ, {"UV_CONFIG_FILE": "/bad", "PYTHONPATH": "/evil", "PIP_INDEX_URL": "bad", "TOKEN": "secret"}):
            q = self.grant()
            for kw in (dict(session=""), dict(site="none")):
                for act in ("token", "install"):
                    self.assertIn("error", self.post(act, **q, **kw))
            self.stub.assert_not_called()
            self.assertTrue(self.post("install", **q, specs=["--evil"], cwd="/bad")["ok"])
            self.assertIn("error", self.post("install", **q))
            self.assertIn("error", self.post("token", request=q["request"]))
        self.stub.assert_called_once()
        cmd, cwd, env = self.stub.call_args.args
        self.assertEqual(cmd[0], pkg.BINARIES[0])
        self.assertEqual(cmd[-3:], ["--", "sample==1.2", "other"])
        self.assertEqual(cmd[cmd.index("--python") + 1], str(self.v / "bin/python"))
        for flag in ("--no-deps", "--no-config", "--no-cache", "--no-python-downloads", "--only-binary", ":all:", "https://pypi.org/simple"):
            self.assertIn(flag, cmd)
        self.assertFalse({"UV_CONFIG_FILE", "PIP_INDEX_URL", "PYTHONPATH", "TOKEN"}.intersection(env))
        self.assertEqual(env["HOME"], cwd)
        self.assertNotEqual(cwd, str(self.root))
        self.assertEqual(work.load()[0]["status"], "done")
        self.assertIn("Installed sample", work.load()[0]["result"])
        import package_request
        with patch("sys.stdout", new_callable=io.StringIO) as out:
            package_request.main(["--status", "--who", "worker"])
            self.assertIn("Installed sample", out.getvalue())

    def test_stale_forms_and_expired_tokens(self):
        for change in (dict(name="Package request: elsewhere"), dict(note="replacement"), dict(run="new"),
                       dict(status="done"), dict(who="main"), dict(name="Package request: /tmp/x")):
            work.save([self.row])
            q = self.grant()
            work.save([dict(self.row, **change)])
            self.assertIn("error", self.post("install", **q))
        work.save([self.row])
        q = self.grant()
        (self.root / "pyproject.toml").write_text('[project]\ndependencies=["sample"]')
        self.assertIn("error", self.post("install", **q))
        q = self.grant()
        sv.APPROVE_TOKENS[q["token"]] = (sv.APPROVE_TOKENS[q["token"]][0], 0)
        self.assertIn("error", self.post("install", **q))
        self.stub.assert_not_called()

    def test_failure_leaves_visible_wait_and_preserves_a_concurrent_edit(self):
        self.stub.return_value = (False, "No wheel")
        self.assertIn("No wheel", self.post("install", **self.grant())["error"])
        self.assertEqual(work.load()[0]["status"], "waiting")
        self.assertIn("No wheel", next(x["package_output"] for x in sv.needs_view() if x.get("packages")))
        self.stub.side_effect = lambda *a: work.save([dict(self.row, note="changed")]) or (True, "done")
        self.assertIn("error", self.post("install", **self.grant()))
        self.assertEqual(work.load()[0]["note"], "changed")
        self.assertEqual(work.load()[0]["status"], "waiting")

    def test_unsafe_targets_are_refused(self):
        for f in (self.v, self.v / "bin", self.v / "lib", self.v / "pyvenv.cfg"):
            mode = f.stat().st_mode
            f.chmod(mode | 0o020)
            self.assertIn("error", self.post("install", **self.grant()))
            f.chmod(mode)
        (self.v / "lib/linked").symlink_to(self.root)
        self.assertIn("error", self.post("install", **self.grant()))
        (self.v / "lib/linked").unlink()
        (self.v / "bin/python").unlink()
        (self.root / "python").symlink_to(Path(sys.executable).resolve())
        (self.v / "bin/python").symlink_to(self.root / "python")
        self.assertIn("error", self.post("install", **self.grant()))
        self.stub.assert_not_called()

    def test_previous_server_launch_must_have_exited(self):
        launch = dict(by="lab", pid=54321, pid_t=42)
        with patch.object(sv.experiment, "load", return_value={"sample": dict(launch=launch)}):
            for state in (True, None, False):
                with patch.object(sv, "pid_state", return_value=state) as alive:
                    result = self.post("install", **self.grant())
                    alive.assert_called_once_with(54321, "LAB_EXPERIMENT=sample", 42)
                if state is False:
                    self.assertTrue(result["ok"])
                else:
                    self.assertIn("error", result)
                    self.stub.assert_not_called()
        self.stub.assert_called_once()

    def test_stale_work_update_cannot_overwrite_an_install_attempt(self):
        for change in (dict(status="done", ended=42, package_output="Installed"), dict(package_output="Install failed")):
            work.save([self.row])
            replacement = dict(self.row, **change)
            with self.assertRaisesRegex(SystemExit, "work entry changed"):
                work.main(["wait", self.row["name"], "--note", "late"], keep=lambda _: work.save([replacement]))
            self.assertEqual(work.load(), [replacement])

    def test_first_work_entry_creates_state_and_rejects_a_directory_link(self):
        path = self.root / "state/work.json"
        with patch.object(work, "PATH", str(path)):
            work.main(["wait", "first", "--no-log"], keep=self.fail)
            self.assertEqual(work.load()[0]["name"], "first")
            path.parent.rename(self.root / "other")
            path.parent.symlink_to(self.root / "other")
            with self.assertRaises(OSError):
                work.main(["wait", "second", "--no-log"], keep=self.fail)
            self.assertEqual(len(json.loads((self.root / "other/work.json").read_text())), 1)

    def test_no_competing_start_or_second_install(self):
        with patch.dict(sv.EXP_PROCS, running=True):
            self.assertIn("error", self.post("install", **self.grant()))
        self.stub.assert_not_called()
        def installing(*args):
            def check():
                if sv.EXP_LOCK.acquire(blocking=False):
                    sv.EXP_LOCK.release()
                    return False
                return True
            results = []
            thread = threading.Thread(target=lambda: results.append(check()))
            thread.start()
            thread.join()
            self.assertEqual(results, [True])
            self.assertIn("error", self.post("install", **self.grant()))
            return True, "ok"
        self.stub.side_effect = installing
        self.assertTrue(self.post("install", **self.grant())["ok"])
        self.stub.assert_called_once()

    def test_bounded_output(self):
        ok, output = EXECUTE([sys.executable, "-I", "-c", "print('x'*200000+'END')"], str(self.root), {})
        self.assertTrue(ok)
        self.assertLessEqual(len(output), 4096)
        self.assertIn("END", output)

    def test_dismissed_entry_cannot_install_and_unrelated_edits_survive(self):
        grant = self.grant()
        key = "w|" + sv.item_key(self.row)
        with patch.object(sv, "needs_load", return_value={"dismissed": {key: 1}}):
            self.assertIn("error", self.post("install", **grant))
        self.stub.assert_not_called()
        other = dict(self.row, name="Different work", run="different")
        self.stub.side_effect = lambda *a: work.save([self.row, other]) or (True, "ok")
        self.assertTrue(self.post("install", **self.grant())["ok"])
        self.assertEqual(work.load()[1], other)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_click_sends_only_bound_request_and_preserves_agent_marker(self):
        src = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        start = src.index("let PACKAGE_BUSY")
        script = """
const assert = require("node:assert/strict"); let click, inside = true, presses = 0, calls = [];
const document = {addEventListener:(name, fn) => click = fn}, mine = () => !inside;
const renderDrawer = () => {}, load = () => {}, pressed = () => presses++ > 0;
const fetch = async (url, opts) => {
  calls.push([url, JSON.parse(opts.body),opts.agent]);
  return {ok:true, json:async () => ({token:"nonce",output:"installed"})};
};
const b = {dataset:{install:"signed"}}, e = {target:{closest: () => b}};
""" + src[start:src.index('document.addEventListener("click"', src.index('document.addEventListener("click"', start) + 1)] + """
(async () => {
  await click(e); assert.equal(calls.length, 0); inside = false;
  await click(e); assert.equal(PACKAGE_MESSAGE,"installed");
  assert.deepEqual(calls, [["/api/packages/token",{request:"signed"},false],
                           ["/api/packages/install",{request:"signed",token:"nonce"},false]]);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", script], check=True)
