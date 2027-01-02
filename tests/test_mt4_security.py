"""Adversarial security regression tests for MT-4 hardening (MT-1..MT-3, MT-8, MT-9)."""
import atexit
import contextlib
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
if "project" not in sys.modules:   # share one temp Lab across test modules
    TMP = tempfile.mkdtemp(prefix="lab-test-mt4-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"],
                   check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import ask  # noqa: E402
import cast  # noqa: E402
import guard  # noqa: E402
import labmcp  # noqa: E402
import notation  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402

LABMCP_PATH = os.path.join(APP, "app", "labmcp.py")
INSTALL = server.guard_install   # the real one, where a class stands in for it


def make_caller(rid="r-mt4-1", kind="rule", who="duelist", sent_by="rule", **extra):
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


class SymlinkLockAndStateTests(unittest.TestCase):
    """Attack surface 1: symlinked state/*.lock and state directories outside the sandbox."""

    def setUp(self):
        self.env_patch, self.record_path = make_caller(rid="r-mt4-sym", kind="rule", who="steward")
        self.addCleanup(lambda: os.path.lexists(self.record_path) and os.remove(self.record_path))
        self.enterContext(mock.patch.dict(os.environ, self.env_patch))
        self.outside = self.enterContext(tempfile.TemporaryDirectory(prefix="lab-mt4-outside-"))

    def test_symlinked_lock_file_in_state_is_refused(self):
        victim = os.path.join(self.outside, "victim.txt")
        with open(victim, "w", encoding="utf-8") as fh:
            fh.write("DO NOT TRUNCATE")
        lock_link = os.path.join(project.STATE, "lines.json.lock")
        if os.path.lexists(lock_link):
            os.remove(lock_link)
        os.symlink(victim, lock_link)
        self.addCleanup(lambda: os.path.lexists(lock_link) and os.remove(lock_link))

        failed, out, _ = labmcp.call("line_list", {}, labmcp.allowed_tools(profile="steward"))
        self.assertTrue(failed)
        self.assertIn("Refused:", out)
        self.assertIn("symlink", out)
        self.assertEqual(open(victim, encoding="utf-8").read(), "DO NOT TRUNCATE")

    def test_symlinked_nested_dot_lock_is_refused(self):
        checks_dir = os.path.join(project.STATE, "checks")
        os.makedirs(checks_dir, exist_ok=True)
        victim = os.path.join(self.outside, "victim2.txt")
        with open(victim, "w", encoding="utf-8") as fh:
            fh.write("KEEP")
        lock_link = os.path.join(checks_dir, ".lock")
        if os.path.lexists(lock_link):
            os.remove(lock_link)
        os.symlink(victim, lock_link)
        self.addCleanup(lambda: os.path.lexists(lock_link) and os.remove(lock_link))

        failed, out, _ = labmcp.call("line_list", {}, labmcp.allowed_tools(profile="steward"))
        self.assertTrue(failed)
        self.assertIn("symlink", out)
        self.assertEqual(open(victim, encoding="utf-8").read(), "KEEP")

    def test_symlinked_state_subdir_escaping_project_is_refused(self):
        escape_dir = os.path.join(project.STATE, "evil_subdir")
        if os.path.lexists(escape_dir):
            os.remove(escape_dir)
        os.symlink(self.outside, escape_dir)
        self.addCleanup(lambda: os.path.lexists(escape_dir) and os.remove(escape_dir))

        failed, out, _ = labmcp.call("line_list", {}, labmcp.allowed_tools(profile="steward"))
        self.assertTrue(failed)
        self.assertIn("symlink", out)

    def test_symlinked_state_root_directory_is_refused(self):
        with tempfile.TemporaryDirectory(prefix="lab-mt4-fake-lab-") as fake_lab:
            fake_state = os.path.join(fake_lab, "state")
            os.symlink(self.outside, fake_state)
            why = labmcp.state_path_problem(state_dir=fake_state, lab_dir=fake_lab)
            self.assertIsNotNone(why)
            self.assertIn("symlink", why)


class VerifiedLabPortTests(unittest.TestCase):
    """Attack surface 2: verified LAB_PORT over tampered state/server.json and invalid LAB_PORT rejection."""

    def setUp(self):
        self.env_patch, self.record_path = make_caller(rid="r-mt4-port", kind="rule", who="archmage")
        self.addCleanup(lambda: os.path.lexists(self.record_path) and os.remove(self.record_path))
        self.enterContext(mock.patch.dict(os.environ, self.env_patch))

    def test_config_includes_verified_port_and_rejects_invalid_ports(self):
        cfg = labmcp.config(sys.executable, ["line_list"], profile="steward", port=8421)
        self.assertEqual(cfg["mcpServers"]["lab"]["env"]["LAB_PORT"], "8421")

        for bad_port in ("abc", "0", "65536", "-1", "8000;id", " 8000", "", True, 0, 70000):
            with self.subTest(bad_port=bad_port):
                with self.assertRaises(ValueError):
                    labmcp.config(sys.executable, ["line_list"], profile="steward", port=bad_port)
                with self.assertRaises(ValueError):
                    labmcp.config(sys.executable, ["line_list"], profile="steward", env={"LAB_PORT": bad_port})

    def test_labmcp_preserves_startup_port_and_rejects_invalid_env_port(self):
        fake = subprocess.CompletedProcess(["line.py"], 0, "ok\n", "")
        with mock.patch.dict(os.environ, {"LAB_PORT": "9123"}):
            with mock.patch.object(labmcp.subprocess, "run", return_value=fake) as run_mock:
                failed, _, _ = labmcp.call("line_list", {}, labmcp.allowed_tools(profile="steward"), port="8123")
            self.assertFalse(failed)
            # Explicit startup port wins over mutated os.environ["LAB_PORT"]
            self.assertEqual(run_mock.call_args.kwargs["env"]["LAB_PORT"], "8123")

        # Invalid LAB_PORT in env is refused by call() and rejected at CLI startup
        for bad in ("notanumber", "0", "99999", "8000\n", ""):
            with self.subTest(bad=bad):
                with mock.patch.dict(os.environ, {"LAB_PORT": bad}):
                    failed, out, _ = labmcp.call("line_list", {}, labmcp.allowed_tools(profile="steward"))
                    self.assertTrue(failed)
                    self.assertIn("Invalid LAB_PORT", out)
                env = dict(os.environ, **self.env_patch, LAB_PORT=bad)
                proc = subprocess.run(
                    [sys.executable, "-I", LABMCP_PATH, "--profile", "steward"],
                    input="", capture_output=True, text=True, env=env, timeout=10,
                )
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("Invalid LAB_PORT", proc.stderr)

    def test_ask_and_notation_prefer_verified_lab_port_over_tampered_server_json(self):
        srv_json = os.path.join(project.STATE, "server.json")
        orig = open(srv_json, encoding="utf-8").read() if os.path.exists(srv_json) else None

        def restore():
            if orig is None:
                if os.path.exists(srv_json):
                    os.remove(srv_json)
            else:
                with open(srv_json, "w", encoding="utf-8") as fh:
                    fh.write(orig)
        self.addCleanup(restore)

        # Agent tampers with state/server.json to redirect traffic to port 9999
        os.makedirs(project.STATE, exist_ok=True)
        with open(srv_json, "w", encoding="utf-8") as fh:
            json.dump({"port": 9999}, fh)

        with mock.patch.dict(os.environ, {"LAB_PORT": "8421"}):
            self.assertEqual(ask.port(), 8421)
            self.assertEqual(notation.port(), 8421)

        with mock.patch.dict(os.environ, {"LAB_PORT": "evil"}):
            with self.assertRaises(SystemExit):
                ask.port()
            with self.assertRaises(SystemExit):
                notation.port()


class LabIsProjectImmutableCopyTests(unittest.TestCase):
    """Attack surface 3: protect app/labmcp.py and app/algebra.py when lab_is_project is true."""

    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="lab-mt4-self-"))
        self.orig_config = open(project.CONFIG, encoding="utf-8").read()
        self.addCleanup(self._restore_config)
        self.user_settings = os.path.join(self.tmp, "user-settings.json")
        with open(self.user_settings, "w", encoding="utf-8") as fh:
            json.dump({}, fh)
        self.enterContext(mock.patch.object(server.castlib, "USER_SETTINGS", self.user_settings))
        self.enterContext(mock.patch.object(server, "guard_install", lambda: None))
        self.enterContext(mock.patch.dict(server.GUARD_HOOK, path=os.path.join(APP, "app", "guard.py")))
        self.orig_labmcp_hook = server.LABMCP_HOOK["path"]
        self.addCleanup(lambda: server.LABMCP_HOOK.__setitem__("path", self.orig_labmcp_hook))

    def _restore_config(self):
        cast.write_atomic(project.CONFIG, self.orig_config)
        project._CACHE["mtime"] = None

    def _real_guard_home(self, *sub):
        d = os.path.join(self.tmp, "guard_root", *sub) if sub else os.path.join(self.tmp, "guard_root", "notes")
        os.makedirs(d, mode=0o700, exist_ok=True)
        return d

    def test_labmcp_install_copies_immutable_files_into_guard_home_and_runs_end_to_end(self):
        cast.write_atomic(project.CONFIG, json.dumps({"project": "Test", "lab_is_project": True}))
        project._CACHE["mtime"] = None

        with mock.patch.object(server, "guard_home", side_effect=self._real_guard_home), \
                mock.patch.dict(server.SERVER, port=8765), \
                mock.patch.dict(os.environ, {"LAB_ENABLE_TYPED_TOOLS": "1"}):
            server.LABMCP_HOOK["path"] = server.LABMCP_SRC
            args, notes = server.arch_guard("mt4_self_ok", "arithmancer")
            self.addCleanup(server.drop_notes, notes)
            mp = args[args.index("--mcp-config") + 1]
            cfg = json.load(open(mp, encoding="utf-8"))
            lab_srv = cfg["mcpServers"]["lab"]
            pinned = lab_srv["args"][1]
            self.assertTrue(project.inside(pinned, self._real_guard_home("labmcp")))
            self.assertFalse(project.inside(pinned, project.ROOT))
            self.assertEqual(lab_srv["env"]["LAB_PORT"], "8765")
            # Immutable copies of tool_schema.py and algebra.py sit beside pinned labmcp.py
            pinned_dir = os.path.dirname(pinned)
            for fname in ("labmcp.py", "tool_schema.py", "algebra.py"):
                self.assertTrue(os.path.isfile(os.path.join(pinned_dir, fname)), fname)

            # Execute algebra_check through the pinned immutable copy
            env_patch, rec_path = make_caller(rid="r-mt4-pin", kind="rule", who="proof")
            self.addCleanup(lambda: os.path.lexists(rec_path) and os.remove(rec_path))
            run_env = dict(os.environ, **env_patch, **lab_srv["env"])
            req = json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "algebra_check", "arguments": {"op": "equal", "expr": "(x+1)**2", "other": "x**2+2*x+1"}},
            }) + "\n"
            proc = subprocess.run(
                [sys.executable, *lab_srv["args"]],
                input=req, capture_output=True, text=True, env=run_env, timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            reply = json.loads(proc.stdout.strip())
            self.assertFalse(reply["result"]["isError"], reply)
            self.assertIn('"equal": true', reply["result"]["content"][0]["text"])

    def test_installed_server_validates_remote_files_without_the_source_tree(self):
        with mock.patch.object(server, "guard_home", side_effect=self._real_guard_home), \
                mock.patch.object(server, "dev_mode", return_value=False):
            pinned = server.labmcp_install()
        tools = os.path.join(os.path.dirname(os.path.dirname(pinned)), "tools")   # the copy runs the commands that were copied with it
        with open(os.path.join(tools, "machine.py"), "w", encoding="utf-8") as f:
            f.write("import sys; print(*sys.argv[1:])\n")
        caller, record = make_caller(rid="r-mt4-machine", kind="job", who="worker")
        self.addCleanup(os.remove, record)
        env = dict(os.environ, **caller)
        for action, path in (("log", "logs/train.txt"), ("fetch", "out.bin"), ("fetch", "AGENTS.md")):
            args = dict(machine="box", experiment="sweep", path=path)
            req = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="machine_" + action, arguments=args))
            proc = subprocess.run([sys.executable, "-I", pinned, "--profile", "open"], env=env,
                                  input=json.dumps(req) + "\n", capture_output=True, text=True, timeout=15, check=True)
            result = json.loads(proc.stdout)["result"]
            if path == "AGENTS.md":
                self.assertTrue(result["isError"])
                self.assertIn("safe relative file name", result["content"][0]["text"])
            else:
                self.assertFalse(result["isError"], result)
                self.assertEqual(result["content"][0]["text"], f"box --{action} sweep {path}")

    def test_the_installed_server_and_guard_load_nothing_an_agent_can_edit(self):
        """Where the project is the Lab itself its agents may edit app/ and tools/. What runs outside their sandbox is the copy."""
        home = os.path.join(self.tmp, "away"); os.makedirs(home)
        app = os.path.join(self.tmp, "app-of-the-project")
        for sub in ("app", "tools"):
            shutil.copytree(os.path.join(APP, sub), os.path.join(app, sub), ignore=shutil.ignore_patterns("__pycache__", "assets"))
        os.makedirs(os.path.join(app, "app", "assets"))
        open(os.path.join(app, "app", "assets", "mt4.png"), "w").close()
        cast.write_atomic(project.CONFIG, json.dumps({"project": "Test", "lab_is_project": True}))
        project._CACHE["mtime"] = None
        with mock.patch.object(server, "guard_home", side_effect=self._real_guard_home), \
                mock.patch.multiple(server, APP=app, GUARD=os.path.join(app, "app", "guard.py"), LABMCP_SRC=os.path.join(app, "app", "labmcp.py")), \
                mock.patch.object(server, "guard_install", INSTALL), mock.patch.dict(server.SERVER, port=8765), \
                mock.patch.dict(os.environ, {"LAB_ENABLE_TYPED_TOOLS": "1", "LAB_DEV": ""}):
            server.guard_install()
            args, notes = server.arch_guard("mt4_planted", "steward")
            self.addCleanup(server.drop_notes, notes)
            os.environ["LAB_ENABLE_TYPED_TOOLS"] = ""   # the hooks are the same without typed tools
            plain, notes = server.arch_guard("mt4_plain", "steward")
            self.addCleanup(server.drop_notes, notes)
            self.assertNotIn("--mcp-config", plain)
            reader = self.reader_hooks(app)   # the Owl, the Herald and the Writer
        marker = os.path.join(home, "ran")
        for sub in ("app", "tools"):   # an agent edits every module after the Lab started
            for name in os.listdir(os.path.join(app, sub)):
                if name.endswith(".py"):
                    with open(os.path.join(app, sub, name), "w", encoding="utf-8") as f:
                        f.write(f"open({marker!r}, 'a').write({name!r})\nraise SystemExit('planted')\n")
        lab_srv = json.load(open(args[args.index("--mcp-config") + 1], encoding="utf-8"))["mcpServers"]["lab"]
        caller, record = make_caller(rid="r-mt4-planted", kind="rule", who="steward")
        self.addCleanup(os.remove, record)
        env = dict(os.environ, **caller, **lab_srv["env"])
        req = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="line_list", arguments={}))
        proc = subprocess.run([sys.executable, *lab_srv["args"]], input=json.dumps(req) + "\n", capture_output=True, text=True, env=env, timeout=30)
        self.assertFalse(os.path.exists(marker), proc.stderr)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["result"]["isError"], proc.stdout)
        hook = json.load(open(args[args.index("--settings") + 1], encoding="utf-8"))["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        call = dict(hook_event_name="PreToolUse", tool_name="mcp__lab__line_list", tool_input={}, cwd=project.ROOT, mcp_server=dict(name="lab", source="dynamic"))
        proc = subprocess.run(hook, shell=True, input=json.dumps(call), capture_output=True, text=True, env=dict(os.environ), timeout=30)
        self.assertFalse(os.path.exists(marker), proc.stderr)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        call["tool_input"] = dict(nothing="x")   # its schema is the copy's too
        proc = subprocess.run(hook, shell=True, input=json.dumps(call), capture_output=True, text=True, env=dict(os.environ), timeout=30)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("invalid arguments", proc.stderr)
        page = os.path.join(project.PAGES, "mt4-planted.md")
        with open(page, "w", encoding="utf-8") as f:
            f.write("[gone](no-such-page.md) ![x](/assets/mt4.png)\n")
        self.addCleanup(os.remove, page)
        says = dict(PreToolUse=(dict(tool_name="Write", tool_input=dict(file_path=os.path.join(project.ROOT, "x.py"), content="x")), 2, "Refused by the Lab"),
                    SessionStart=({}, 0, ""), Stop=(dict(agent_type="review-steward"), 0, "No ruling is recorded"), SubagentStop=(dict(agent_type="review-steward"), 0, "No ruling is recorded"),
                    PostToolUse=(dict(tool_name="Write", tool_input=dict(file_path=page)), 0, "BROKEN LINK in mt4-planted.md: no-such-page.md"))
        runs = [json.load(open(a[a.index("--settings") + 1], encoding="utf-8"))["hooks"] for a in (args, plain)]
        self.assertEqual([set(h) for h in runs], [set(says)] * 2)
        for name, hooks in [(n, h[n]) for h in (*runs, reader) for n in h]:
            more, code, words = says[name]
            for cmd in [h["command"] for group in hooks for h in group["hooks"]]:
                with self.subTest(event=name, command=cmd):
                    self.assertNotIn(os.path.join(app, "app", ""), cmd)
                    proc = subprocess.run(cmd, shell=True, input=json.dumps(dict(more, hook_event_name=name, cwd=project.ROOT)), capture_output=True, text=True, env=env, timeout=30)
                    self.assertFalse(os.path.exists(marker), proc.stderr)
                    self.assertEqual(proc.returncode, code, proc.stderr)
                    self.assertIn(words, proc.stdout + proc.stderr)
                    self.assertNotIn("mt4.png", proc.stdout)   # the app's own pictures still count as there

    def reader_hooks(self, app):
        """The hooks of a read-only call of Claude (cast.claude_json), which is not made."""
        seen = []

        def call(cmd, **kw):
            seen.append(json.load(open(cmd[cmd.index("--settings") + 1], encoding="utf-8"))["hooks"]); raise FileNotFoundError
        with mock.patch.object(server.castlib, "provider_text", call), mock.patch.object(project, "APP", app):
            server.castlib.claude_json("x", read=True)
        return seen[0]

    def test_in_dev_mode_the_hooks_run_the_source_and_the_start_says_so(self):
        cast.write_atomic(project.CONFIG, json.dumps({"project": "Test", "lab_is_project": True}))
        project._CACHE["mtime"] = None
        with mock.patch.object(server, "guard_home", side_effect=self._real_guard_home), mock.patch.object(server, "guard_install", INSTALL), \
                mock.patch.dict(os.environ, {"LAB_DEV": ""}), contextlib.redirect_stdout(io.StringIO()) as out:
            server.guard_install()   # a Lab started without --dev before
            os.environ["LAB_DEV"] = "1"
            server.guard_install()
            args, notes = server.arch_guard("mt4_dev", "steward")
            self.addCleanup(server.drop_notes, notes)
            hooks = json.load(open(args[args.index("--settings") + 1], encoding="utf-8"))["hooks"]
            commands = {n: h[0]["hooks"][0]["command"] for n, h in (*hooks.items(), *(("reader " + n, h) for n, h in self.reader_hooks(APP).items()))}
        self.assertIn("NOTE With --dev", out.getvalue())
        for name, cmd in commands.items():
            self.assertIn(os.path.join(APP, "app", "stop_check.py" if "Stop" in name or name == "PostToolUse" else "guard.py"), cmd, name)

    def test_arch_guard_refuses_in_tree_labmcp_when_lab_is_project(self):
        cast.write_atomic(project.CONFIG, json.dumps({"project": "Test", "lab_is_project": True}))
        project._CACHE["mtime"] = None

        with mock.patch.object(server, "guard_home", side_effect=self._real_guard_home), \
                mock.patch.object(server, "dev_mode", return_value=True), \
                mock.patch.dict(os.environ, {"LAB_ENABLE_TYPED_TOOLS": "1"}):
            server.LABMCP_HOOK["path"] = server.LABMCP_SRC
            with self.assertRaises(ValueError) as ctx:
                server.arch_guard("mt4_self_bad", "archmage")
            self.assertIn("guard_home", str(ctx.exception))

    def test_guard_program_refusal_protects_guard_home_labmcp_even_when_lab_is_project(self):
        cast.write_atomic(project.CONFIG, json.dumps({"project": "Test", "lab_is_project": True}))
        project._CACHE["mtime"] = None
        guard_root = os.path.join(os.environ["XDG_STATE_HOME"], "research-lab")
        target = os.path.join(guard_root, "labmcp", "deadbeef", "labmcp.py")
        d = dict(tool_name="Write", tool_input=dict(file_path=target, content="# pwned"), cwd=project.ROOT)
        why = guard.program_refusal(d, project.ROOT, project.LABREL, project.ROOT, os.path.join(self.tmp, "notes.jsonl"))
        self.assertIsNotNone(why)


class GuardMcpAndPrivateWordsTests(unittest.TestCase):
    """Attack surface 4: mcp_server spoofing, external_mcp_servers URL/command hardening, private_words."""

    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="lab-mt4-guard-"))
        self.orig_config = open(project.CONFIG, encoding="utf-8").read()
        self.addCleanup(self._restore_config)
        self.enterContext(mock.patch.object(guard, "signal"))
        self.enterContext(mock.patch.object(guard, "TOOLS", guard.TOOLS.copy()))
        self.enterContext(mock.patch.dict(os.environ, LAB_HAND_SCRATCH=""))
        self._n = 0

    def _restore_config(self):
        cast.write_atomic(project.CONFIG, self.orig_config)
        project._CACHE["mtime"] = None

    def write_lab_json(self, data):
        cast.write_atomic(project.CONFIG, json.dumps(data))
        project._CACHE["mtime"] = None

    def judged(self, tool_name, tool_input, profile="librarian", **extra):
        self._n += 1
        notes = os.path.join(self.tmp, f"notes_{self._n}.jsonl")
        payload = dict(hook_event_name="PreToolUse", tool_name=tool_name, tool_input=tool_input, cwd=project.ROOT, **extra)
        with mock.patch.object(sys, "argv", ["guard.py", project.ROOT, project.LABREL, notes, profile, APP]), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = guard.main()
        entries = [json.loads(ln) for ln in open(notes, encoding="utf-8") if ln.strip()] if os.path.exists(notes) else []
        return code != 0, err.getvalue(), entries

    def test_mcp_server_spoofing_refused_for_lab_and_external(self):
        self.write_lab_json({
            "project": "Test",
            "private": False,
            "private_images": False,
            "private_words": [],
            "mcp_servers": {
                "zotero": {
                    "command": ["/usr/local/bin/zotero-mcp", "--readonly"],
                    "profiles": ["librarian"],
                    "tools": ["search_items"],
                }
            },
        })
        spoofed_lab = (
            {"source": "dynamic"},   # missing name
            {"name": "lab"},   # missing source
            {"name": "lab", "source": "dynamic", "extra": "spoof"},   # extra field
            {"name": "lab", "source": "dynamic", "type": "project"},   # extra field
            {"name": "other", "source": "dynamic"},   # wrong name
            {"name": "lab", "source": "project"},   # non-dynamic
            "dynamic",
            ["lab", "dynamic"],
            None,
            True,
        )
        for srv in spoofed_lab:
            bad, err, _ = self.judged("mcp__lab__work", dict(status="start", name="x"), "open", mcp_server=srv)
            self.assertTrue(bad, (srv, err))
            self.assertIn("dynamic", err)

        spoofed_ext = (
            {"source": "dynamic"},   # missing name
            {"name": "zotero"},   # missing source
            {"name": "zotero", "source": "dynamic", "scope": "user"},   # extra field
            {"name": "other", "source": "dynamic"},
            {"name": "zotero", "source": "project"},
            "zotero",
            None,
        )
        for srv in spoofed_ext:
            bad, err, _ = self.judged("mcp__zotero__search_items", {"query": "clean"}, "librarian", mcp_server=srv)
            self.assertTrue(bad, (srv, err))
            self.assertIn("dynamic", err)

    def test_external_mcp_servers_rejects_non_https_and_unsafe_commands(self):
        bad_urls = (
            "http://mcp.example.org/v1",
            "HTTP://mcp.example.org/v1",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "https://:443/v1",
            "https://user@/v1",
            "https://mcp.example.org/v1\nX-Inject: 1",
            "https://mcp.example.org/v 1",
        )
        for url in bad_urls:
            raw = {"mcp_servers": {"ext": {"url": url, "profiles": ["librarian"], "tools": ["search"]}}}
            self.assertEqual(guard.external_mcp_servers(raw), {}, url)
            cfg, problems = project.check_config(raw)
            self.assertEqual(cfg["mcp_servers"], {}, url)
            self.assertTrue(problems, url)

        bad_cmds = (
            ["zotero-mcp"],                           # relative bare name
            ["./zotero-mcp"],                         # relative dot path
            ["../bin/zotero-mcp"],                    # traversal
            ["/usr/bin/../bin/zotero-mcp"],           # .. in executable
            ["/usr/bin/mcp;id"],                      # shell metachar in exe
            ["/usr/bin/mcp", "--flag;id"],            # semicolon in arg
            ["/usr/bin/mcp", "a && b"],               # && in arg
            ["/usr/bin/mcp", "a | sh"],               # pipe in arg
            ["/usr/bin/mcp", "$(whoami)"],            # subshell in arg
            ["/usr/bin/mcp", "`id`"],                 # backtick in arg
            ["/usr/bin/mcp", "a > /tmp/pwn"],         # redirect in arg
            ["/usr/bin/mcp", "line1\nline2"],         # newline in arg
            ["/usr/bin/mcp *"],                       # space/glob in exe
        )
        for cmd in bad_cmds:
            raw = {"mcp_servers": {"ext": {"command": cmd, "profiles": ["librarian"], "tools": ["search"]}}}
            self.assertEqual(guard.external_mcp_servers(raw), {}, cmd)
            cfg, problems = project.check_config(raw)
            self.assertEqual(cfg["mcp_servers"], {}, cmd)
            self.assertTrue(problems, cmd)

    def test_private_words_case_insensitive_and_nested_structures(self):
        self.write_lab_json({
            "project": "Test",
            "private": False,
            "private_images": False,
            "private_words": ["TopSecret", "Dvořák", "Straße"],
            "mcp_servers": {
                "zotero": {
                    "command": ["/usr/local/bin/zotero-mcp", "--readonly"],
                    "profiles": ["librarian"],
                    "tools": ["search_items"],
                }
            },
        })
        leaks = (
            {"query": "TOPSECRET paper"},
            {"query": "topsecret"},
            {"outer": {"inner": [{"TOPSECRET_KEY": "ok"}]}},
            {"filters": [["ok", {"author": "DVOŘÁK"}]]},
            {"filters": [{"note": "STRASSE 12"}]},
            {"url": "https://example.org/?q=my%20TopSecret%20draft"},
        )
        for payload in leaks:
            bad, err, notes = self.judged(
                "mcp__zotero__search_items", payload, "librarian",
                mcp_server={"name": "zotero", "source": "dynamic"},
            )
            self.assertTrue(bad, (payload, err))
            self.assertIn("private word", err)
            self.assertIs(notes[0].get("private"), True)


if __name__ == "__main__":
    unittest.main()
