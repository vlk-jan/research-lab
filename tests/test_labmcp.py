"""Tests for the offline stdio MCP server (app/labmcp.py) backed by app/tool_schema.py."""
import atexit
import hashlib
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(TESTS_DIR)
for _p in (TESTS_DIR, os.path.join(APP, "tools"), os.path.join(APP, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
if "project" not in sys.modules:   # tools read LAB_DIR once: share one temp Lab across test modules
    TMP = tempfile.mkdtemp(prefix="lab-test-labmcp-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"],
                   check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import discuss  # noqa: E402
import labmcp  # noqa: E402
import project  # noqa: E402
import tool_schema  # noqa: E402
from test_tool_profiles import EXPECTED as PROFILE_EXPECTED  # noqa: E402

LABMCP_PATH = os.path.join(APP, "app", "labmcp.py")


def make_caller(rid="r-mcp-1", kind="rule", who="speed", sent_by="rule", **extra):
    """Create an authenticated caller record in guard_home() and return (env_patch, record_path)."""
    home = labmcp._guard_home()
    os.makedirs(home, mode=0o700, exist_ok=True)
    secret = secrets.token_urlsafe(24)
    record_path = os.path.join(home, f"caller_{rid}.json")
    if os.path.lexists(record_path):
        os.remove(record_path)
    payload = dict(extra, kind=kind, who=who, sent_by=sent_by, t=1.0,
                   mark=hashlib.sha256(secret.encode()).hexdigest())
    with open(record_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    return dict(LAB_CALLER=f"{rid}.{secret}", LAB_DIR=project.LAB, XDG_STATE_HOME=os.environ["XDG_STATE_HOME"]), record_path


def send_rpc(proc, msg):
    raw = msg if isinstance(msg, str) else json.dumps(msg)
    proc.stdin.write(raw + "\n")
    proc.stdin.flush()


def recv_rpc(proc):
    line = proc.stdout.readline()
    assert line, f"server exited early: {proc.stderr.read()}"
    return json.loads(line)


class LabMcpInProcess(unittest.TestCase):
    def test_queue_lock_rejects_links_and_pipes_without_changing_the_target(self):
        with tempfile.TemporaryDirectory(dir=project.ROOT) as folder:
            queue = os.path.join(folder, "rules.json")
            target = os.path.join(folder, "original")
            with open(target, "w") as f:
                f.write("keep")
            with mock.patch.object(labmcp.rules, "FILE", queue):
                for create in (os.symlink, os.link, lambda _, path: os.mkfifo(path)):
                    create(target, queue + ".lock")
                    with self.assertRaises(OSError):
                        labmcp.rules.change(lambda items: items.append({}))
                    os.unlink(queue + ".lock")
                    self.assertFalse(os.path.exists(queue))
                with open(target) as f:
                    self.assertEqual(f.read(), "keep")
                labmcp.rules.change(lambda items: items.append({"id": "ok"}))
                self.assertEqual(labmcp.rules.load(), [{"id": "ok"}])

    def setUp(self):
        self.env_patch, self.record_path = make_caller(rid="r-inproc", kind="rule", who="speed")
        self.addCleanup(lambda: os.path.lexists(self.record_path) and os.remove(self.record_path))
        self.enterContext(mock.patch.dict(os.environ, self.env_patch))

    def test_profiles_match_guard_expectations(self):
        for profile, expected in PROFILE_EXPECTED.items():
            with self.subTest(profile=profile):
                self.assertEqual(labmcp.allowed_tools(profile=profile), frozenset(expected))
        self.assertEqual(labmcp.allowed_tools(), frozenset())
        self.assertEqual(labmcp.allowed_tools(profile="no-such-profile"), frozenset())
        # --tools can narrow a profile, never widen it.
        self.assertEqual(labmcp.allowed_tools(profile="steward", tools=["line_list", "write"]), frozenset({"line_list"}))
        self.assertEqual(labmcp.allowed_tools(tools=["line_list", "experiment_launch"]), frozenset({"line_list"}))

    def test_initialize_ping_and_tools_list(self):
        allowed = labmcp.allowed_tools(profile="steward")
        init = labmcp.handle(dict(jsonrpc="2.0", id=0, method="initialize",
                                  params=dict(protocolVersion="2025-06-18")), allowed)
        self.assertEqual(init["id"], 0)
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(init["result"]["capabilities"], dict(tools={}))
        self.assertIsNone(labmcp.handle(dict(jsonrpc="2.0", method="notifications/initialized"), allowed))
        self.assertEqual(labmcp.handle(dict(jsonrpc="2.0", id=1, method="ping"), allowed)["result"], {})

        listed = labmcp.handle(dict(jsonrpc="2.0", id=2, method="tools/list"), allowed)["result"]["tools"]
        self.assertEqual({t["name"] for t in listed}, set(PROFILE_EXPECTED["steward"]))
        for entry in listed:
            self.assertEqual(entry["inputSchema"], tool_schema.input_schema(entry["name"]))
            self.assertIs(entry["inputSchema"]["additionalProperties"], False)
            self.assertFalse({"who", "by", "sent_by", "sent-by"} & set(entry["inputSchema"]["properties"]))

    def test_serve_in_process_handles_malformed_and_valid_lines(self):
        allowed = labmcp.allowed_tools(tools=["line_list"])
        requests = "\n".join([
            "not json",
            "[1, 2]",
            json.dumps(dict(jsonrpc="2.0", method="notifications/initialized")),
            json.dumps(dict(jsonrpc="2.0", id=1, method="ping")),
            json.dumps(dict(jsonrpc="2.0", id=2, method="unknown/method")),
            json.dumps(dict(jsonrpc="2.0", id=3, method="tools/call", params="bad")),
            json.dumps(dict(jsonrpc="2.0", id=4, method="tools/list")),
        ]) + "\n"
        out = io.BytesIO()
        labmcp.serve(io.BytesIO(requests.encode("utf-8")), out, allowed)
        replies = [json.loads(line) for line in out.getvalue().decode("utf-8").splitlines()]
        self.assertEqual([r.get("id") for r in replies], [None, None, 1, 2, 3, 4])
        self.assertEqual(replies[0]["error"]["code"], -32700)
        self.assertEqual(replies[1]["error"]["code"], -32600)
        self.assertEqual(replies[2]["result"], {})
        self.assertEqual(replies[3]["error"]["code"], -32601)
        self.assertEqual(replies[4]["error"]["code"], -32602)
        self.assertEqual([t["name"] for t in replies[5]["result"]["tools"]], ["line_list"])

    def test_invalid_envelopes_never_dispatch_a_tool(self):
        requests = [
            '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"work","name":"line_list"}}',
            '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"arguments":{"job":"a","job":"b"}}}',
            '{"jsonrpc":"2.0","id":NaN,"method":"tools/call"}',
            '{"jsonrpc":"1.0","id":3,"method":"tools/call"}',
            '{"jsonrpc":"2.0","id":true,"method":"tools/call"}',
            '{"jsonrpc":"2.0","id":4,"method":"ping"}',
        ]
        out = io.BytesIO()
        with mock.patch.object(labmcp, "call") as call:
            labmcp.serve(io.BytesIO("\n".join(requests).encode()), out, {"line_list"})
            call.assert_not_called()
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(sorted(r["error"]["code"] for r in replies if "error" in r),
                         [-32700] * 3 + [-32600] * 2)
        self.assertIn(dict(jsonrpc="2.0", id=4, result={}), replies)

    def test_tool_env_strips_sensitive_variables(self):
        dirty = dict(
            METACENTRUM_API_KEY="secret-key",
            PYTHONPATH="/tmp/evil",
            PYTHONSTARTUP="/tmp/evil.py",
            LAB_WRITE_DIRECT="1",
            LAB_WRITER_FALLBACK="1",
            CLAUDE_CODE_USE_BEDROCK="1",
            LAB_DEV="1",
            LAB_HAND_SCRATCH="/tmp/scratch",
        )
        with mock.patch.dict(os.environ, dirty):
            env = labmcp.tool_env(dict(kind="rule", who="speed", sent_by="rule"))
        for key in dirty:
            self.assertNotIn(key, env)
        self.assertEqual(env["LAB_DIR"], project.LAB)
        self.assertEqual(env["LAB_SENT_BY"], "rule")
        self.assertEqual(env["LAB_CALLER"], self.env_patch["LAB_CALLER"])

    def test_machine_tools_route_to_machine_py_with_validation(self):
        allowed = labmcp.allowed_tools(profile="open")
        fake = subprocess.CompletedProcess(["machine.py"], 0, '{"ok": true}\n', "")
        with mock.patch.object(labmcp.subprocess, "run", return_value=fake) as run_mock:
            failed, out, _ = labmcp.call("machine_log", dict(machine="box", experiment="sweep", path="logs/run.txt"), allowed)
        self.assertFalse(failed)
        self.assertIn('"ok": true', out)
        argv = run_mock.call_args.args[0]
        self.assertEqual(argv[1:], [os.path.join(labmcp.COMMANDS, "machine.py"), "box", "--log", "sweep", "logs/run.txt"])
        self.assertIs(run_mock.call_args.kwargs["shell"], False)

        for bad_path in ("../secret", "/etc/passwd", "dir/.env", "dir/AGENTS.md", "logs/credentials.txt"):
            failed, out, _ = labmcp.call("machine_fetch", dict(machine="cluster", experiment="sweep", path=bad_path), allowed)
            self.assertTrue(failed, bad_path)
            self.assertIn("Refused:", out)

    def test_config_helper_and_server_wiring_stays_off(self):
        cfg = labmcp.config("/usr/bin/python3", ["line_list", "write", "experiment_launch"], profile="steward",
                            env=dict(LAB_DIR="/tmp/lab"))
        entry = cfg["mcpServers"]["lab"]
        self.assertEqual(entry["command"], "/usr/bin/python3")
        self.assertEqual(entry["args"], ["-I", os.path.abspath(LABMCP_PATH), "--profile", "steward", "--tools", "line_list"])
        self.assertEqual(entry["env"], dict(LAB_DIR="/tmp/lab"))
        import server
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LAB_ENABLE_TYPED_TOOLS", None)
            with tempfile.TemporaryDirectory(prefix="lab-mcp-off-") as tmp:
                user_settings = os.path.join(tmp, "user-settings.json")
                with open(user_settings, "w", encoding="utf-8") as fh:
                    json.dump({}, fh)
                with mock.patch.object(server.castlib, "USER_SETTINGS", user_settings), \
                        mock.patch.object(server, "guard_home", return_value=tmp), \
                        mock.patch.object(server, "guard_install", lambda: None), \
                        mock.patch.dict(server.GUARD_HOOK, path=os.path.join(APP, "app", "guard.py")):
                    args, notes = server.arch_guard("mcpoff1", "archmage")
                    try:
                        self.assertNotIn("--mcp-config", args)
                        self.assertIn("--strict-mcp-config", args)
                    finally:
                        server.drop_notes(notes)


class LabMcpSubprocess(unittest.TestCase):
    def start_server(self, env_patch, *extra_args):
        env = dict(os.environ, **env_patch)
        proc = subprocess.Popen(
            [sys.executable, "-I", LABMCP_PATH, *extra_args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.addCleanup(self._close_proc, proc)
        return proc

    @staticmethod
    def _close_proc(proc):
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            if stream and not stream.closed:
                stream.close()

    def test_stdio_lifecycle_real_tools_and_error_resilience(self):
        env_patch, rec_path = make_caller(rid="r-sub-1", kind="rule", who="duelist", sent_by="rule")
        self.addCleanup(lambda: os.path.lexists(rec_path) and os.remove(rec_path))
        proc = self.start_server(env_patch, "--profile", "duelist")

        # 1. initialize, notification (no response), ping, tools/list
        send_rpc(proc, dict(jsonrpc="2.0", id=1, method="initialize", params=dict(protocolVersion="2025-11-25")))
        init = recv_rpc(proc)
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")

        send_rpc(proc, dict(jsonrpc="2.0", method="notifications/initialized"))
        send_rpc(proc, dict(jsonrpc="2.0", id=2, method="ping"))
        self.assertEqual(recv_rpc(proc), dict(jsonrpc="2.0", id=2, result={}))

        send_rpc(proc, dict(jsonrpc="2.0", id=3, method="tools/list"))
        listed = {t["name"] for t in recv_rpc(proc)["result"]["tools"]}
        self.assertEqual(listed, set(PROFILE_EXPECTED["duelist"]))

        # 2. Real Lab tool end-to-end: discuss_add & discuss_list
        send_rpc(proc, dict(jsonrpc="2.0", id=4, method="tools/call",
                            params=dict(name="discuss_add", arguments=dict(advisor="duelist", title="Seed check", about="Check seed variance."))))
        added = recv_rpc(proc)["result"]
        self.assertFalse(added["isError"], added)
        self.assertEqual([(i["title"], i["by"]) for i in discuss.load() if i["title"] == "Seed check"],
                         [("Seed check", "duelist")])

        send_rpc(proc, dict(jsonrpc="2.0", id=5, method="tools/call",
                            params=dict(name="discuss_list", arguments=dict(advisor="duelist"))))
        listed_items = recv_rpc(proc)["result"]
        self.assertFalse(listed_items["isError"], listed_items)
        self.assertIn("Seed check", listed_items["content"][0]["text"])

        # 3. Disallowed tool (outside duelist profile) & unknown tool fail closed cleanly
        for rid, name, args, expected in (
            (6, "line_list", {}, "not allowed"),
            (7, "experiment_launch", {}, "Unknown tool"),
            (8, "discuss_add", dict(advisor="duelist", title="X", about="Y", by="archmage"), "no field by"),
            (9, "discuss_add", dict(advisor="duelist", title="X", about="Y", who="referee"), "no field who"),
            (10, "discuss_add", dict(advisor="duelist", title="-dash", about="Y"), "dash"),
        ):
            send_rpc(proc, dict(jsonrpc="2.0", id=rid, method="tools/call", params=dict(name=name, arguments=args)))
            res = recv_rpc(proc)["result"]
            self.assertTrue(res["isError"], (name, res))
            self.assertIn(expected, res["content"][0]["text"])

        # 4. Path traversal & symlink outside project fail closed
        away = tempfile.mkdtemp(prefix="lab-test-mcp-away-")
        self.addCleanup(shutil.rmtree, away)
        with tempfile.TemporaryDirectory(dir=project.PAGES) as folder:
            os.symlink(away, os.path.join(folder, "escape"))
            sym_path = os.path.basename(folder) + "/escape/notes.md"
            for rid, bad_page in ((11, "../outside.md"), (12, sym_path)):
                send_rpc(proc, dict(jsonrpc="2.0", id=rid, method="tools/call",
                                    params=dict(name="discuss_add", arguments=dict(advisor="duelist", title="Bad", about="Path", page=bad_page))))
                res = recv_rpc(proc)["result"]
                self.assertTrue(res["isError"], (bad_page, res))
                self.assertIn("path", res["content"][0]["text"])

        # 5. Malformed JSON-RPC does not crash server
        send_rpc(proc, "{bad json")
        err = recv_rpc(proc)
        self.assertEqual(err["error"]["code"], -32700)

        # 6. Tool non-zero exit returns isError: true and server stays alive
        send_rpc(proc, dict(jsonrpc="2.0", id=13, method="tools/call",
                            params=dict(name="discuss_done", arguments=dict(item="nonexistent99"))))
        nz = recv_rpc(proc)["result"]
        self.assertTrue(nz["isError"], nz)

        send_rpc(proc, dict(jsonrpc="2.0", id=14, method="ping"))
        self.assertEqual(recv_rpc(proc), dict(jsonrpc="2.0", id=14, result={}))

        # 7. Caller revocation stops subsequent calls
        os.remove(rec_path)
        send_rpc(proc, dict(jsonrpc="2.0", id=15, method="tools/call",
                            params=dict(name="discuss_list", arguments=dict(advisor="duelist"))))
        revoked = recv_rpc(proc)["result"]
        self.assertTrue(revoked["isError"], revoked)
        self.assertIn("over", revoked["content"][0]["text"])

    def test_line_list_and_experiment_status_end_to_end(self):
        env_patch, rec_path = make_caller(rid="r-sub-2", kind="rule", who="steward", sent_by="rule")
        self.addCleanup(lambda: os.path.lexists(rec_path) and os.remove(rec_path))
        proc = self.start_server(env_patch, "--profile", "steward")

        send_rpc(proc, dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="line_list", arguments={})))
        res = recv_rpc(proc)["result"]
        self.assertFalse(res["isError"], res)

        # Missing experiment returns non-zero exit -> isError: true, server stays alive.
        send_rpc(proc, dict(jsonrpc="2.0", id=2, method="tools/call",
                            params=dict(name="experiment_status", arguments=dict(experiment="no-such-exp"))))
        exp_res = recv_rpc(proc)["result"]
        self.assertTrue(exp_res["isError"], exp_res)

        send_rpc(proc, dict(jsonrpc="2.0", id=3, method="tools/call", params=dict(name="line_list", arguments={})))
        self.assertFalse(recv_rpc(proc)["result"]["isError"])

    def test_a_caller_named_on_the_command_line_is_not_served(self):
        # Who calls is told by the secret of the run only: nobody may say "I am the referee".
        env = {k: v for k, v in os.environ.items() if k != "LAB_CALLER"}
        env.update(LAB_DIR=project.LAB, XDG_STATE_HOME=os.environ["XDG_STATE_HOME"])
        ask = json.dumps(dict(jsonrpc="2.0", id=1, method="tools/list")) + "\n"
        for named in (["--kind", "rule", "--who", "referee"], ["--kind", "rule", "--who", "referee", "--sent-by", "rule"]):
            r = subprocess.run([sys.executable, "-I", LABMCP_PATH, "--profile", "open", *named],
                               input=ask, capture_output=True, text=True, env=env, timeout=10)
            self.assertNotEqual(r.returncode, 0, named)
            self.assertEqual(r.stdout, "", named)

    def test_shared_turn_cannot_forge_ruling_and_missing_caller_exits(self):
        # Missing or invalid LAB_CALLER fails closed at startup.
        for bad_env in (dict(LAB_CALLER=""), dict(LAB_CALLER="r-missing.wrong")):
            env = {k: v for k, v in os.environ.items() if k != "LAB_CALLER"}
            env.update(LAB_DIR=project.LAB, XDG_STATE_HOME=os.environ["XDG_STATE_HOME"], **bad_env)
            r = subprocess.run([sys.executable, "-I", LABMCP_PATH, "--profile", "steward"],
                               input="", capture_output=True, text=True, env=env, timeout=10)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("LAB_CALLER", r.stderr)

        # Shared turn cannot issue a ruling.
        env_patch, rec_path = make_caller(rid="t-turn-1", kind="turn", who="main", sent_by="archmage")
        self.addCleanup(lambda: os.path.lexists(rec_path) and os.remove(rec_path))
        proc = self.start_server(env_patch, "--profile", "archmage")
        send_rpc(proc, dict(jsonrpc="2.0", id=1, method="tools/call",
                            params=dict(name="work", arguments=dict(status="done", name="Review", ruling="fine", reason="ok"))))
        res = recv_rpc(proc)["result"]
        self.assertTrue(res["isError"], res)
        self.assertIn("ruling", res["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
