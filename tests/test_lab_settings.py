"""Tests of the settings a run of Claude Code started by the Lab loads: the project's and the Lab's own, not the person's
~/.claude/settings.json, of which only the deny and ask rules and a sandbox that is on are carried over, held on.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The person's settings file is an invented one in a temporary folder; server.castlib.USER_SETTINGS is pointed at it.
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
TMP = tempfile.mkdtemp(prefix="lab-test-settings-")
atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one may use a Lab made here
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import server  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(TMP, "missing.json")
USER = dict(
    hooks=dict(PreToolUse=[dict(matcher="*", hooks=[dict(type="command", command="/opt/example/rewrite.sh")])]),
    statusLine=dict(type="command", command="/opt/example/status.sh"), enabledPlugins={"example@market": True}, env=dict(EXAMPLE="1"),
    permissions=dict(allow=["Bash(*)"], deny=["Read(~/.example-keys/**)", "Read(/rel-to-source)", "Read(//example-abs/**)", "Bash(example-cmd *)", "Read(**/.example-env)"], ask=["Bash(example-push *)", "Edit(/example-own)"]),
    sandbox=dict(enabled=True, excludedCommands=["exampletool *"], filesystem=dict(denyRead=["~/.example-secret", ".example-rel"]),
                 network=dict(allowedDomains=["example.org"])))


class Settings(unittest.TestCase):
    def test_check_reports_damaged_experiment_state_without_rewriting_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "experiments.json")
            with open(path, "w") as f:
                f.write("{")
            with mock.patch.object(server.experiment, "FILE", path), mock.patch("builtins.print") as out, \
                    mock.patch.object(server, "all_pages", return_value=[]):
                self.assertTrue(server.check())
            self.assertTrue(any("state/experiments.json" in str(call) for call in out.call_args_list))
            with open(path) as f:
                self.assertEqual(f.read(), "{")

    def setUp(self):
        env = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin", "HOME": os.path.join(TMP, "home")})   # no real claude, no real home
        env.start(); self.addCleanup(env.stop)
        os.environ.pop("LAB_RULE_STUB", None); os.environ.pop("LAB_RULE_MODEL", None)
        self.file = os.path.join(TMP, "user-settings.json")
        p = mock.patch.object(server.castlib, "USER_SETTINGS", self.file); p.start(); self.addCleanup(p.stop)

    def user(self, data):
        with open(self.file, "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def settings(self, cmd):
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "project,local")
        self.assertEqual(cmd.count("--settings"), 1)
        f = cmd[cmd.index("--settings") + 1]   # a file of the owner's own, not the command line, which every account can see
        self.assertTrue(f.startswith(server.guard_home() + os.sep), f)
        self.assertEqual(os.stat(f).st_mode & 0o777, 0o600)
        with open(f, encoding="utf-8") as fh:
            return json.load(fh)

    def test_only_the_deny_rules_and_the_sandbox_held_on(self):
        self.user(USER)
        s = self.settings(server.arch_guard("a1b2", "open")[0])
        self.assertEqual(len(s["hooks"]["PreToolUse"]), 1)
        self.assertIn(server.GUARD_HOOK["path"], s["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        self.assertNotIn("rewrite.sh", json.dumps(s))
        for k in ("statusLine", "enabledPlugins", "env"):
            self.assertNotIn(k, s)
        # "/x" is relative to the file it came from, ~/.claude/settings.json
        self.assertEqual(s["permissions"], dict(deny=["Read(~/.example-keys/**)", "Read(~/.claude/rel-to-source)", "Read(//example-abs/**)", "Bash(example-cmd *)", "Read(**/.example-env)"],
                                                ask=["Bash(example-push *)", "Edit(~/.claude/example-own)"]))
        sb = s["sandbox"]
        self.assertIs(sb["enabled"], True)
        self.assertNotIn("failIfUnavailable", sb)   # absent stays absent: where the sandbox cannot start, it would stop every agent
        self.assertIs(sb["allowUnsandboxedCommands"], False)
        self.assertEqual(sb["network"], dict(allowedDomains=["example.org"], allowLocalBinding=True))
        self.assertEqual(sb["excludedCommands"], ["exampletool *"])
        self.assertEqual(sb["filesystem"], dict(denyRead=["~/.example-secret", "~/.claude/.example-rel"]))

    def test_a_guard_that_is_not_whole_is_never_handed_out(self):
        broken = os.path.join(TMP, "broken_guard.py")
        with open(broken, "w", encoding="utf-8") as f:
            f.write("raise ValueError\n")
        with mock.patch.dict(server._GUARD, clear=True), mock.patch.object(server, "GUARD", broken):
            self.assertRaises(ValueError, server.guard_module)
            self.assertNotIn("mod", server._GUARD)   # another thread would be given it

    def test_a_retry_outside_the_sandbox_stays_refused(self):
        p = mock.patch.object(sys, "platform", "darwin"); p.start(); self.addCleanup(p.stop)
        self.user(dict(sandbox=dict(enabled=True, allowUnsandboxedCommands=True, failIfUnavailable=False, network="x", filesystem=["/"])))
        sb = self.settings(server.arch_guard("a1b2", "open")[0])["sandbox"]
        self.assertEqual((sb["allowUnsandboxedCommands"], sb["failIfUnavailable"], sb["network"], sb["filesystem"]), (False, False, dict(allowLocalBinding=True), {}))

    def test_fail_if_unavailable_is_the_persons(self):
        self.user(dict(sandbox=dict(enabled=True, failIfUnavailable=True, allowUnsandboxedCommands=True)))
        sb = self.settings(server.arch_guard("a1b2", "open")[0])["sandbox"]
        self.assertEqual((sb["failIfUnavailable"], sb["allowUnsandboxedCommands"]), (True, False))

    def test_a_sandbox_that_cannot_start_is_said(self):
        which = lambda missing: lambda p, path=None: None if p in missing else "/usr/bin/true"   # a bwrap that works  # noqa: E731
        self.user(dict(sandbox=dict(enabled=True)))
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(server.shutil, "which", which({"socat"})):
            w = server.sandbox_unavailable()
            self.assertIn("socat is not installed", w)
            self.assertIn("run without it", w)
            with mock.patch("builtins.print") as out, mock.patch.object(server, "all_pages", return_value=[]):
                server.check()
            self.assertIn(mock.call("NOTE " + w), out.call_args_list)
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(server.shutil, "which", which({"bwrap", "socat"})):
            self.assertIn("bwrap and socat are not installed", server.sandbox_unavailable())
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(server.shutil, "which", which(set())):
            self.assertIsNone(server.sandbox_unavailable())
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(server.shutil, "which", which({"bwrap", "socat"})):
            self.assertIsNone(server.sandbox_unavailable())
        self.user(dict(sandbox=dict(enabled=True, failIfUnavailable=True)))
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(server.shutil, "which", which({"bwrap"})):
            self.assertIn("stops", server.sandbox_unavailable())
        self.user(dict(sandbox=dict(enabled=False)))
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(server.shutil, "which", which({"bwrap", "socat"})):
            self.assertIn("Claude Code's sandbox cannot start on this computer: bwrap and socat are not installed", server.sandbox_unavailable())   # the Lab would turn it on

    def test_no_sandbox_when_it_is_not_on(self):
        for sb in (None, dict(enabled=False, excludedCommands=["x"]), dict(enabled="true")):
            self.user(dict(permissions=dict(deny=["Read(~/.example-keys/**)"]), **(dict(sandbox=sb) if sb else {})))
            s = self.settings(server.arch_guard("a1b2", "open")[0])
            self.assertNotIn("sandbox", s)
            self.assertEqual(s["permissions"], dict(deny=["Read(~/.example-keys/**)"]))

    def test_a_missing_file_gives_only_the_guard(self):
        if os.path.exists(self.file):
            os.remove(self.file)
        self.assertEqual(sorted(self.settings(server.arch_guard("a1b2", "open")[0])), ["autoMemoryEnabled", "disableSkillShellExecution", "hooks"])

    def test_no_skill_runs_a_command_when_it_is_loaded(self):   # in every run, whatever his own file says
        self.user(dict(autoMemoryEnabled=True, disableSkillShellExecution=False))
        for profile, role in (("archmage", "hand"), ("open", "hand"), ("open", "reader"), ("open", None), ("steward", "reader"), ("reader", "reader"), *((p + c, "reader") for p in server.ADV_PROFILE.values() for c in ("", "-check"))):
            settings = self.settings(server.arch_guard("a1b2", profile, role)[0])
            self.assertIs(settings["disableSkillShellExecution"], True, profile)
            self.assertIs(settings["autoMemoryEnabled"], False, profile)

    def test_a_file_that_cannot_be_read_starts_no_agent(self):
        # its rules would be lost: the run is refused, with the file named
        for data in ("{not json", '{"permissions": {"deny": ["Read(./x)"]},}', "// a comment\n{}", "[1, 2]", "[" * 100000 + "]" * 100000, b"\xff{}"):   # deeply nested: RecursionError
            with self.subTest(data=data[:20]):
                if isinstance(data, bytes):
                    open(self.file, "wb").write(data)
                else:
                    self.user(data)
                with self.assertRaises(ValueError) as e:
                    server.arch_guard("a1b2", "open")
                self.assertIn(self.file, str(e.exception))
                self.assertIn(self.file, server.sandbox_unavailable())   # said at start and by lab check too
        os.remove(self.file); os.mkdir(self.file); self.addCleanup(os.rmdir, self.file)
        with self.assertRaises(ValueError):
            server.arch_guard("a1b2", "open")

    def test_a_constant_or_a_pipe_starts_no_agent(self):
        for data in ('{"permissions": {"deny": [NaN]}}', '{"a": Infinity}', '{"a": -Infinity}'):   # not JSON, though Python reads them
            with self.subTest(data=data):
                self.user(data)
                with self.assertRaises(ValueError) as e:
                    server.arch_guard("a1b2", "open")
                self.assertIn(self.file, str(e.exception))
        os.remove(self.file); os.mkfifo(self.file); self.addCleanup(os.remove, self.file)
        got = []

        def start():
            try:
                server.arch_guard("a1b2", "open")
            except ValueError as e:
                got.append(str(e))
        t = threading.Thread(target=start, daemon=True); t.start(); t.join(10)
        waits = t.is_alive()
        if waits:   # let it go
            os.close(os.open(self.file, os.O_WRONLY | os.O_NONBLOCK))
        self.assertFalse(waits)
        self.assertIn(self.file, got[0])
        os.remove(self.file); os.symlink("/dev/zero", self.file)   # a device that never ends is not read either
        got.clear()
        t = threading.Thread(target=start, daemon=True); t.start(); t.join(10)
        self.assertFalse(t.is_alive())
        self.assertIn(self.file, got[0])

    def test_claude_json_starts_nothing_on_a_file_that_cannot_be_read(self):
        local = os.path.join(TMP, "user-settings.local.json")
        self.addCleanup(lambda: os.path.exists(local) and os.remove(local))
        for main, other in (("{not json", None), ('{"a": NaN}', None), ("{}", "{")):
            self.user(main)
            if other:
                open(local, "w").write(other)
            with self.subTest(main=main, local=other), mock.patch.object(cast, "provider_text") as run:
                for read in (True, False):   # the owl, the Herald and the Writer on Claude start through it
                    self.assertIn(local if other else self.file, cast.claude_json("p", read=read)["error"] or "")
                run.assert_not_called()
        self.user(USER); os.remove(local)
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": os.path.join(TMP, "other-config")}), mock.patch.object(cast, "provider_text", side_effect=OSError("stop")) as run:
            cast.claude_json("p")
        self.assertNotIn("CLAUDE_CONFIG_DIR", run.call_args.kwargs["env"])   # the child reads the files read above, not another folder's
        made, real = [], cast.tempfile.mkdtemp
        with mock.patch.object(cast.tempfile, "mkdtemp", lambda **kw: made.append(real(**kw)) or made[-1]), mock.patch.object(cast.json, "dump", side_effect=OSError("full")):
            self.assertIn("full", cast.claude_json("p", read=True)["error"])   # a settings file that cannot be written: an answer, and no folder left
        self.assertFalse(os.path.exists(made[0]))

    def test_a_turn_that_fails_leaves_no_settings_file(self):
        self.user(USER)
        made, real = [], server.arch_guard

        def guard(*a):
            r = real(*a); made.append(r[0]); return r

        class Stop(Exception):
            pass
        import logbook
        issued = self.enterContext(mock.patch.object(logbook, "give", wraps=logbook.give))
        with mock.patch.object(server.castlib, "new_run", side_effect=Stop), mock.patch.object(server, "arch_guard", guard):
            with self.assertRaises(Stop):
                server.arch_run("hello")
        self.assertFalse(made)   # a turn id is allocated before the guard writes its settings
        for fails in (mock.patch.object(server, "arch_work", side_effect=Stop), mock.patch.object(server, "claude_follow", side_effect=Stop)):
            with mock.patch.object(server, "arch_guard", guard), mock.patch.object(server, "arch_save"), fails:
                with self.assertRaises(Stop):
                    server.arch_run("hello")
            self.assertFalse(os.path.exists(made[-1][made[-1].index("--settings") + 1]))
        self.assertEqual(len(made), 2)
        t = server.adv_new(server.WRITER, "t")
        self.addCleanup(server.adv_change, server.WRITER, lambda d: d["threads"].remove(server.adv_thread(d, t["id"])))
        server.ADV_RUNS[t["id"]] = dict(busy=True, who=server.WRITER, activity="", partial="", proc=None, stopped=False, trace=[], refused=0)
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        for fails in (mock.patch.object(server, "claude_follow", side_effect=Stop), mock.patch.object(server, "Trace", side_effect=Stop)):
            with mock.patch.object(server, "arch_guard", guard), mock.patch.object(cast, "claude_problem", return_value=None), fails:   # his fallback: there is no Codex here
                with self.assertRaises(Stop):
                    server.adv_run(server.WRITER, t["id"], "Hello.", "you")
            self.assertFalse(os.path.exists(made[-1][made[-1].index("--settings") + 1]))
        self.assertEqual(len(made), 4)
        self.assertEqual(issued.call_count, 4)
        for call in issued.call_args_list:
            self.assertFalse(os.path.exists(logbook.path(call.args[0])))

    def test_a_file_with_a_byte_order_mark_is_read(self):
        with open(self.file, "w", encoding="utf-8-sig") as f:
            json.dump(dict(permissions=dict(deny=["Read(~/.example-keys/**)"])), f)
        self.assertEqual(self.settings(server.arch_guard("a1b2", "open")[0])["permissions"], dict(deny=["Read(~/.example-keys/**)"]))

    def test_the_local_file_cannot_blank_the_rules(self):
        local = os.path.join(TMP, "user-settings.local.json")
        self.addCleanup(lambda: os.path.exists(local) and os.remove(local))
        self.user(dict(permissions=dict(deny=["Read(~/.example-keys/**)"], disableBypassPermissionsMode="disable"), sandbox=dict(enabled=True, failIfUnavailable=True)))
        for other in (dict(permissions=None, sandbox=False), dict(permissions="x", sandbox=None), dict(permissions=dict(deny="x"), sandbox=[])):
            with open(local, "w", encoding="utf-8") as f:
                json.dump(other, f)
            s = self.settings(server.arch_guard("a1b2", "open")[0])
            self.assertEqual(s["permissions"], dict(deny=["Read(~/.example-keys/**)"], disableBypassPermissionsMode="disable"), other)
            self.assertEqual((s["sandbox"]["enabled"], s["sandbox"]["failIfUnavailable"]), (True, True), other)

    def test_the_local_file_beside_it_is_carried_too(self):
        local = os.path.join(TMP, "user-settings.local.json")
        self.addCleanup(lambda: os.path.exists(local) and os.remove(local))
        self.user(dict(permissions=dict(deny=["Read(~/.example-keys/**)"], ask=["Bash(example-push *)"]), sandbox=dict(enabled=True, failIfUnavailable=True, filesystem=dict(denyRead=["~/.a"]))))
        with open(local, "w", encoding="utf-8") as f:
            json.dump(dict(permissions=dict(deny=["Read(~/.example-other/**)", "Read(~/.example-keys/**)"], disableBypassPermissionsMode="disable"),
                           sandbox=dict(enabled=False, failIfUnavailable=False, filesystem=dict(denyRead=["~/.b"]))), f)
        s = self.settings(server.arch_guard("a1b2", "open")[0])
        self.assertEqual(s["permissions"], dict(deny=["Read(~/.example-keys/**)", "Read(~/.example-other/**)"], ask=["Bash(example-push *)"], disableBypassPermissionsMode="disable"))
        self.assertEqual((s["sandbox"]["enabled"], s["sandbox"]["failIfUnavailable"], s["sandbox"]["filesystem"]), (True, True, dict(denyRead=["~/.a", "~/.b"])))   # the stricter of the two
        os.remove(self.file)   # the local file alone
        self.assertEqual(self.settings(server.arch_guard("a1b2", "open")[0])["permissions"]["deny"], ["Read(~/.example-other/**)", "Read(~/.example-keys/**)"])
        with open(local, "w", encoding="utf-8") as f:
            f.write("{")
        with self.assertRaises(ValueError) as e:
            server.arch_guard("a1b2", "open")
        self.assertIn(local, str(e.exception))

    def test_a_bare_excluded_command_leaves_the_venv_off(self):
        venv = os.path.join(server.ROOT, ".venv")
        self.assertFalse(os.path.lexists(venv))
        os.makedirs(os.path.join(venv, "bin")); self.addCleanup(shutil.rmtree, venv, True)
        open(os.path.join(venv, "pyvenv.cfg"), "w").close()
        os.symlink(sys.executable, os.path.join(venv, "bin", "python"))

        def exports(excluded):
            self.user(dict(sandbox=dict(enabled=True, excludedCommands=excluded)))
            hook = self.settings(server.arch_guard("a1b2", "open")[0])["hooks"]["SessionStart"][0]["hooks"][0]["command"]
            envfile = os.path.join(TMP, "env.sh")
            if os.path.exists(envfile):
                os.remove(envfile)
            r = subprocess.run(["bash", "-c", hook], input=json.dumps({"hook_event_name": "SessionStart"}), text=True, capture_output=True, env=dict(os.environ, CLAUDE_ENV_FILE=envfile))
            self.assertEqual(r.returncode, 0, r.stderr)
            return open(envfile).read() if os.path.exists(envfile) else ""
        # any entry: a program named by its path may still run one by name (/usr/bin/env:*, /bin/bash, /usr/bin/make)
        for bare in (["exampletool *"], ["/opt/example/bin/tool", "exampletool"], ["exampletool"], [" exampletool --x"], ["/usr/bin/env exampletool"], ["/usr/bin/timeout 5 exampletool"],
                     ["/usr/bin/env:*"], ["/bin/bash"], ["/usr/bin/make"], ["/opt/example/bin/tool *"], ["/opt/example/bin/tool", "/usr/bin/other"], "exampletool"):
            with self.subTest(excluded=bare):
                self.assertEqual(exports(bare), "")
        for full in ([], None):
            with self.subTest(excluded=full):
                self.assertIn("export VIRTUAL_ENV=", exports(full))
        self.user(dict(sandbox=dict(enabled=False, excludedCommands=["/opt/example/bin/tool"])))   # an entry with the person's sandbox off: the project may turn it on
        hook = self.settings(server.arch_guard("a1b2", "open")[0])["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertTrue(hook.endswith(" novenv || exit 2"), hook)
        # the project's own files are loaded too, and their exclusions merge with the person's
        os.makedirs(os.path.join(server.ROOT, ".claude"), exist_ok=True)
        for n in ("settings.json", "settings.local.json"):
            f = os.path.join(server.ROOT, ".claude", n)
            self.assertFalse(os.path.lexists(f))
            try:
                for data in (dict(sandbox=dict(enabled=True, excludedCommands=["/usr/bin/git"])), "{,", "[]"):   # one that cannot be read may hold any
                    with open(f, "w", encoding="utf-8") as out:
                        out.write(data if isinstance(data, str) else json.dumps(data))
                    with self.subTest(project=n, data=data):
                        self.assertEqual(exports([]), "")
            finally:
                os.remove(f)

    def test_every_starter_carries_the_flags(self):
        self.user(USER)
        reg = cast.registry()
        for item in (dict(id=cast.new_run(), who="maintainability", request="check"), dict(id=cast.new_run(), who="worker", request="x", kind="job", session=str(uuid.uuid4()))):
            self.assertIn("allowLocalBinding", json.dumps(self.settings(server.rule_cmd(item, reg[item["who"]]))))

        class Stop(Exception):
            pass
        seen = []

        def follow(cmd, *a):   # the settings file goes with the turn
            seen.append(self.settings(cmd)); raise Stop
        with mock.patch.object(server, "arch_save"), mock.patch.object(server, "arch_work"), mock.patch.object(server, "claude_follow", side_effect=follow):
            with self.assertRaises(Stop):
                server.arch_run("hello")
        self.assertIn("allowLocalBinding", json.dumps(seen[0]))


if __name__ == "__main__":
    unittest.main()
