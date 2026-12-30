"""One owner click grants optional folder access only on the SSH host the page showed."""
import io
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_judge_first as J  # noqa: E402

APP = Path(J.APP) / "app"
sys.path.insert(0, str(APP))
import owner  # noqa: E402
import seal  # noqa: E402
import server  # noqa: E402


class RemoteFolderUI(J.Base):
    def setUp(self):
        super().setUp()
        self.machine = dict(name="dasenka", label="Test", kind="box", ssh=["test-host"])
        git = dict(error="", files=[], others=0, ahead=0, upstream=True, proposal=False)
        for patch in (mock.patch.object(server, "machines_cfg", return_value=[self.machine]),
                      mock.patch.object(server.commitlib, "launch_check", return_value=git),
                      mock.patch.object(server.REQ, "browser", True, create=True),
                      mock.patch.object(server, "APPROVE_TOKENS", {}),
                      mock.patch.object(seal, "KEY", b"test"), mock.patch.object(seal, "CLICKS", {}),
                      mock.patch.object(seal, "SAW", {})):
            patch.start()
            self.addCleanup(patch.stop)
        self.ruled_may_launch()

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

    def post(self, payload):
        raw = json.dumps(payload).encode()
        h = mock.Mock(path=f"/api/experiment/{J.NAME}/approve", rfile=io.BytesIO(raw),
                      headers={"Content-Length": str(len(raw)), "Sec-Fetch-Site": "same-origin"})
        h.send.side_effect = lambda body, *a, **kw: json.loads(body)
        with mock.patch.object(owner, "refusal", return_value=None), mock.patch.object(server, "peer_pid", return_value=None), \
                mock.patch.object(server, "lab_launch", return_value=True) as launch:
            result = server.H.do_POST(h)
        self.assertEqual(launch.called, result.get("ok", False))
        return result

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
    def test_only_send_valid_explicit_paths(self):
        js = (APP / "assets/app.js").read_text()
        handler = js[js.index('if ($("exp-approve"))'):js.index('for (const [action, button] of [["force"')]
        script = """
        let click, field;
        const sent = [], b = {dataset: {name: "run", token: "once"}, closest: () => b,
          addEventListener: (_, fn) => click = fn, parentNode: {querySelector: () => ({})}};
        const $ = id => id === "exp-approve" ? b : field;
        const location = {reload() {}};
        const fetch = async (_, opts) => { sent.push(JSON.parse(opts.body)); return {json: async () => ({})}; };
        """ + handler + """
        (async () => {
          await click({currentTarget: b});
          field = {dataset: {mark: "host"}, closest: () => b, setCustomValidity(s) {this.msg = s;}, reportValidity() {return !this.msg;}};
          for (const value of ["", "/", "../other", "/run/../secret", "/.ssh", "/run//two", "/run/", "/" + "a".repeat(256), "/run/a-1"]) {
            field.value = value;
            await click({currentTarget: b});
          }
          console.log(JSON.stringify(sent));
        })();
        """
        sent = json.loads(subprocess.check_output(["node", "-e", script], text=True))
        self.assertEqual(sent, [dict(token="once"), dict(token="once", remote_mark="host", remote_folder=""),
                                dict(token="once", remote_mark="host", remote_folder="/run/a-1")])
