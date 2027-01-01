"""One owner click grants optional folder access only on the SSH host the page showed."""
import io
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from email.message import Message
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_judge_first as J  # noqa: E402

APP = Path(J.APP) / "app"
sys.path.insert(0, str(APP))
import logbook  # noqa: E402
import remote_read  # noqa: E402
import owner  # noqa: E402
import seal  # noqa: E402
import server  # noqa: E402


class RemoteFolderUI(J.Base):
    def setUp(self):
        super().setUp()
        self.machine = dict(name="workbox", label="Test", kind="box", ssh=["test-host"])
        git = dict(error="", files=[], others=0, ahead=0, upstream=True, proposal=False)
        for patch in (mock.patch.object(server, "machines_cfg", return_value=[self.machine]),
                      mock.patch.object(server.commitlib, "launch_check", return_value=git),
                      mock.patch.object(server.REQ, "browser", True, create=True),
                      mock.patch.object(server, "APPROVE_TOKENS", {}),
                      mock.patch.object(seal, "KEY", b"test"), mock.patch.object(seal, "CLICKS", {}),
                      mock.patch.object(seal, "SAW", {})):
            patch.start()
            self.addCleanup(patch.stop)
        J.ready("workbox")
        J.judge("may launch")
        J.X.settle(J.NAME)

    def page(self):
        return "".join(server.exp_header(J.NAME))

    def request(self):
        page = self.page()
        self.assertIn("Remote folder on <code>test-host</code>", page)
        self.assertIn("Automatic relaunches do not inherit access", page)
        field = re.search(r'<input [^>]*id="exp-remote-folder"[^>]*>', page)[0]
        self.assertNotIn("value=", field)
        self.assertIn('autocomplete="off"', field)
        attrs = dict(re.findall(r'data-(\w+)="([^"]*)"', re.search(r'<button [^>]*id="exp-approve"[^>]*>', page)[0]))
        return dict(cmd=attrs["cmd"], shown=attrs["shown"], token=attrs["token"], bars_hash=attrs["bars"],
                    cost_hash=attrs["cost"], remote_folder="/runs/one", remote_mark=re.search(r'data-mark="([^"]+)"', field)[1])

    def owner_post(self, action, payload):
        raw = json.dumps(payload).encode()
        h = mock.Mock(path=f"/api/experiment/{J.NAME}/{action}", rfile=io.BytesIO(raw),
                      headers={"Content-Length": str(len(raw)), "Sec-Fetch-Site": "same-origin", "X-Lab-Owner": "test"})
        h.send.side_effect = lambda body, *a, **kw: json.loads(body)
        with mock.patch.object(owner, "SESSIONS", ["test"]), mock.patch.object(server, "peer_pid", return_value=None):
            return server.H.do_POST(h)

    def post(self, payload):
        with mock.patch.object(server, "lab_launch", return_value=True) as launch:
            result = self.owner_post("approve", payload)
        self.assertEqual(launch.called, result.get("ok", False))
        return result

    def approved_launch(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        folder = root / "run"
        folder.mkdir()
        (folder / "train.log").write_text("old\n" + "ok\n" * 100)
        (folder / "data.bin").write_bytes(b"\x00\xff")
        stub = root / "ssh"
        stub.write_text(f"""#!{sys.executable}
import os, shlex, sys
assert sys.argv[-2] == "test-host"
with open({str(root / 'calls')!r}, "a") as out:
    print("read", file=out)
os.execv(sys.executable, [sys.executable, *shlex.split(sys.argv[-1])[1:]])
""")
        stub.chmod(0o700)
        for patch in (mock.patch.object(remote_read, "SSH", str(stub)),
                      mock.patch.object(server, "guard_home", return_value=str(root)),
                      mock.patch.object(server, "ssh", side_effect=AssertionError("unexpected SSH")),
                      mock.patch.dict(server.EXP_PROCS, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(setattr, J.X, "sealed", J.X.sealed)
        seal.start()
        payload = dict(self.request(), remote_folder=str(folder))
        with mock.patch.object(J.X, "provenance", return_value={}), mock.patch.object(server.threading, "Thread"):
            self.assertEqual(self.owner_post("approve", payload), {"ok": True})
        proc = server.EXP_PROCS[J.NAME]
        self.assertEqual(proc.wait(timeout=5), 0)
        self.assertEqual(J.X.load()[J.NAME]["launch"]["pid"], proc.pid)

        return root

    def test_scoring_hand_reads_approved_results(self):
        root = self.approved_launch()
        (root / "run" / "scores.csv").write_text("score\n42\n")
        with mock.patch.dict(server.SERVER, port=8000):
            env = logbook.give("scoring", "rule", "worker", sent_by="rule", because=J.X.RULE_PARTIAL, rule_run="scoring")
        self.addCleanup(logbook.drop, "scoring")

        def guard(tool, **args):
            payload = dict(hook_event_name="PreToolUse", tool_name=tool, tool_input=args, cwd=J.PROJECT, agent_type="hand")
            proc = subprocess.run([sys.executable, server.GUARD, J.PROJECT, server.LABREL, root / "notes", "open", J.APP],
                                  cwd=J.PROJECT, input=json.dumps(payload), text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)

        def answer(req, timeout):
            self.assertEqual(req.full_url, "http://127.0.0.1:8000/api/log")
            headers = Message()
            for k, v in req.header_items():
                headers[k] = v
            headers["Content-Length"] = str(len(req.data))
            h = mock.Mock(path=req.selector, rfile=io.BytesIO(req.data), headers=headers)
            h.send.side_effect = lambda body, *a, **kw: io.BytesIO(body.encode())
            with mock.patch.object(server, "peer_same_user", return_value=True):
                return server.H.do_POST(h)

        def machine(flag, path):
            cli = Path(J.LAB) / "tools" / "machine.py"
            argv = [str(cli), self.machine["name"], flag, J.NAME, path]
            guard("Bash", command=" ".join(["python3", str(cli.relative_to(J.PROJECT)), *argv[1:]]))
            with mock.patch.dict(os.environ, env), mock.patch.object(urllib.request, "urlopen", side_effect=answer), \
                    mock.patch.object(sys, "path", [str(cli.parent), *sys.path]), mock.patch.object(sys, "argv", argv), \
                    mock.patch.dict(sys.modules), mock.patch.object(sys, "stdout", io.StringIO()) as out:
                sys.modules.pop("_lab", None)
                runpy.run_path(str(cli), run_name="__main__")
                return json.loads(out.getvalue())

        self.assertEqual(machine("--log", "train.log"), {"log": "ok\n" * 100})
        result = machine("--fetch", "scores.csv")
        dest = Path(J.LAB) / "state" / "fetched" / J.NAME / "scores.csv"
        self.assertEqual(result["fetched"], str(dest.relative_to(J.PROJECT)))
        self.addCleanup(dest.unlink)
        guard("Read", file_path=str(dest))
        self.assertEqual(dest.read_text(), "score\n42\n")
        with self.assertRaisesRegex(SystemExit, "Could not read or save") as error:
            machine("--fetch", "missing.csv")
        self.assertNotIn(str(root), str(error.exception))
        self.assertFalse((dest.parent / "missing.csv").exists())

    def test_remote_roundtrip(self):
        root = self.approved_launch()
        query = dict(state=server.STATE, machine=self.machine["name"], experiment=J.NAME)
        log = dict(query, log="train.log")
        key = logbook.give("roundtrip", "job", "hand")["LAB_CALLER"]
        self.addCleanup(logbook.drop, "roundtrip")
        for wrong in (dict(machine=self.machine["label"]), dict(machine=self.machine["ssh"][0]),
                      dict(experiment="other-run"), dict(log=str(root / "run" / "train.log"))):
            self.assertIn("error", logbook.post(dict(log, **wrong), key))
        self.assertFalse((root / "calls").exists())
        self.assertEqual(logbook.post(log, key), {"log": "ok\n" * 100})
        result = logbook.post(dict(query, fetch="data.bin"), key)
        dest = Path(J.LAB) / "state" / "fetched" / J.NAME / "data.bin"
        self.assertEqual(result, dict(fetched=str(dest.relative_to(J.PROJECT)), bytes=2))
        self.addCleanup(dest.unlink)
        self.assertEqual(dest.read_bytes(), b"\x00\xff")

        logbook.drop("roundtrip")
        self.assertIn("error", logbook.post(log, key))
        key = logbook.give("roundtrip", "job", "hand")["LAB_CALLER"]
        token = re.search(r'id="exp-withdraw"[^>]*data-token="([^"]+)"', self.page())[1]
        self.assertEqual(self.owner_post("withdraw", dict(token=token)), {"ok": True})
        self.assertIsNotNone(logbook.caller(key))
        for request in (log, dict(query, fetch="other.bin")):
            self.assertIn("No approved remote folder", logbook.post(request, key)["error"])
        self.assertEqual((root / "calls").read_text().splitlines(), ["read", "read"])

    def test_explicit_folder_and_replay(self):
        payload = self.request()
        self.assertTrue(self.post(payload)["ok"])
        self.assertIn("/runs/one", seal.CLICKS[J.NAME]["remote_pending"])
        self.assertIn("error", self.post(payload))

    def test_blank_is_no_grant(self):
        self.assertTrue(self.post(dict(self.request(), remote_folder=""))["ok"])
        self.assertNotIn("remote_pending", seal.CLICKS[J.NAME])

    def test_invalid_folder_cannot_launch_even_if_browser_validation_is_skipped(self):
        for folder in (None, "/run/../secret", ["/run"]):
            self.assertIn("error", self.post(dict(self.request(), remote_folder=folder)))
        self.assertFalse(seal.CLICKS)

    def test_missing_machine_and_changes_fail_closed(self):
        self.assertIn("error", self.post(dict(self.request(), remote_mark="changed")))
        payload = self.request()
        self.machine["ssh"] = ["other-host"]
        self.assertIn("error", self.post(payload))
        self.machine["ssh"] = []
        self.assertNotIn('id="exp-remote-folder"', self.page())
        self.assertFalse(seal.CLICKS)


@unittest.skipUnless(shutil.which("node"), "needs node")
class FolderClick(unittest.TestCase):
    def test_uncertain_launch_actions_require_a_refresh_before_retry(self):
        js = (APP / "assets/app.js").read_text()
        handler = js[js.index("// ---- an experiment page: the button"):js.index('document.addEventListener("click"', js.index('if ($("exp-approve"))'))]
        script = """
        const assert = require("node:assert/strict"), controls = {}, msg = {classList:{add(){}}};
        const $ = id => controls[id], location = {reload(){reloads++;}};
        let requests = 0, reloads = 0;
        for (const action of ["approve","force","withdraw","partial"]) {
          controls["exp-"+action] = {dataset:{name:"run",token:"once"},parentNode:{querySelector:()=>msg},
            addEventListener(_, fn){this.click = () => fn({currentTarget:this});}};
        }
        controls["exp-partial-reason"] = {reportValidity:()=>true,value:"unfinished"};
        async function fetch() {
          requests++;
          if (requests % 2) throw Error("offline");
          return {ok:false,json:async()=>({error:"Expired approval"})};
        }
        """ + handler + """
        (async () => {
          for (const b of Object.values(controls).filter(b=>b.click)) {
            await b.click();
            assert.match(b.textContent, /reload/i);
            assert.equal(b.disabled, false);
            await b.click();
          }
          assert.equal(requests, 4);
          assert.equal(reloads, 4);
        })().catch(e=>{console.error(e);process.exitCode=1;});
        """
        subprocess.run(["node", "-e", script], check=True)

    def test_only_send_valid_explicit_paths(self):
        js = (APP / "assets/app.js").read_text()
        handler = js[js.index('async function submitExperiment'):js.index('for (const [action, button] of [["force"')]
        script = """
        let click, field;
        const sent = [], b = {dataset: {name: "run", token: "once"}, closest: () => b,
          addEventListener: (_, fn) => click = fn, parentNode: {querySelector: () => ({})}};
        const $ = id => id === "exp-approve" ? b : field;
        const location = {reload() {}};
        const fetch = async (_, opts) => { sent.push(JSON.parse(opts.body)); return {ok:true, json: async () => ({ok:true})}; };
        """ + handler + """
        (async () => {
          await click({currentTarget: b});
          field = {dataset: {mark: "host"}, closest: () => b, setCustomValidity(s) {this.msg = s;}, reportValidity() {return !this.msg;}};
          for (const value of ["", "/", "../other", "/run/../secret", "/.ssh", "/run//two", "/run/", "/" + "a".repeat(256), "/run/a-1"]) {
            b.disabled = false; field.value = value;
            await click({currentTarget: b});
          }
          console.log(JSON.stringify(sent));
        })();
        """
        sent = json.loads(subprocess.check_output(["node", "-e", script], text=True))
        self.assertEqual(sent, [dict(token="once"), dict(token="once", remote_mark="host", remote_folder=""),
                                dict(token="once", remote_mark="host", remote_folder="/run/a-1")])
