"""Tests of the sandbox of the runs in which a Hand works, on macOS: what its shell commands may not write, and where
the profile goes.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

A small script named `claude` stands in for the command line: it writes down its arguments and the settings file it was
given. The last class runs commands under the lists with sandbox-exec, in a throwaway project; it is skipped elsewhere.
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="lab-test-sandbox-"))
atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one may use a Lab made here
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(TMP, "missing.json")
ROOT, LAB = project.ROOT, project.LAB
BIN, CALLS = os.path.join(TMP, "bin"), os.path.join(TMP, "calls.jsonl")
STUB = f"""#!{sys.executable}
import json, subprocess, sys
args = sys.argv[1:]
s = json.load(open(args[args.index("--settings") + 1]))
subprocess.run(s["hooks"]["SessionStart"][0]["hooks"][0]["command"], shell=True, input='{{"hook_event_name": "SessionStart"}}', text=True)
open({CALLS!r}, "a").write(json.dumps(s) + "\\n")
print(json.dumps(dict(type="result", is_error=False, result="Done.")))
"""


def git(folder, *a):
    subprocess.run(["git", "-C", folder, "-c", "user.name=T", "-c", "user.email=t@example.org", *a], check=True, capture_output=True)


class Base(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(BIN, ignore_errors=True); os.makedirs(BIN)
        with open(os.path.join(BIN, "claude"), "w", encoding="utf-8") as f:
            f.write(STUB)
        os.chmod(os.path.join(BIN, "claude"), 0o755)
        if os.path.exists(CALLS):
            os.remove(CALLS)
        self.file = os.path.join(TMP, "user-settings.json")
        if os.path.exists(self.file):
            os.remove(self.file)
        for p in (mock.patch.dict(os.environ, {"PATH": BIN + ":/usr/bin:/bin", "HOME": os.path.join(TMP, "home")}), mock.patch.object(server.castlib, "USER_SETTINGS", self.file),
                  mock.patch.object(sys, "platform", "darwin")):
            p.start(); self.addCleanup(p.stop)
        # The guard may have been imported under a previous fixture's HOME.
        self.enterContext(mock.patch.object(server.guard_module(), "CLAUDE_PROJECTS", os.path.expanduser("~/.claude/projects")))
        import chat_pick
        chats = self.enterContext(tempfile.TemporaryDirectory(dir=TMP))
        self.enterContext(mock.patch.object(chat_pick, "path", return_value=os.path.join(chats, "chats.json")))
        os.environ.pop("LAB_RULE_STUB", None); os.environ.pop("LAB_RULE_MODEL", None)

    def user(self, data):
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def settings(self, cmd):
        with open(cmd[cmd.index("--settings") + 1], encoding="utf-8") as f:
            return json.load(f)

    def checkout(self, root):
        import worktrees
        git(root, "init", "-q")
        git(root, "commit", "--allow-empty", "-qm", "Start")
        os.makedirs(os.path.join(root, "lab", "state"))
        with open(os.path.join(root, "lab", "lab.json"), "w") as f:
            json.dump({}, f)
        item = dict(id=cast.new_run(), who="worker", request="check", kind="job")
        path = worktrees.create(root, item["id"])["path"]
        sibling = worktrees.create(root, "another")["path"]
        with mock.patch.multiple(server, ROOT=root, LABREL="lab"):
            settings = self.settings(server.rule_cmd(item, cast.registry()["worker"], checkout=path))
        return path, sibling, settings

    def held(self, s):
        """The profile of a Hand is in the settings s."""
        self.assertIn(server.GUARD_HOOK["path"], s["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        sb = s["sandbox"]
        self.assertEqual((sb["enabled"], sb["failIfUnavailable"], sb["allowUnsandboxedCommands"], sb["autoAllowBashIfSandboxed"]), (True, True, False, False))
        self.assertIs(sb["network"]["allowLocalBinding"], True)
        self.assertIs(sb["filesystem"]["disabled"], False)
        deny = sb["filesystem"]["denyWrite"]
        self.assertIn(os.path.expanduser("~/.claude/projects"), deny)
        for p in (".git", ".claude", ".mcp.json", ".codex", ".venv", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md"):
            self.assertIn(os.path.join(ROOT, p), deny)
        for p in ("tools", "lab", "state/lab_home", "state/log", "lab.json", "cast.json", "CLAUDE.block.md", "pages/guide/briefs", "pages/guide/lessons", "pages/guide/writer.md", "pages/reviews/briefs"):
            self.assertIn(os.path.join(LAB, p), deny)
        for p in (".claude", ".claude/**"):   # at any depth: Claude Code reads both as patterns on a Mac
            for d in (ROOT, os.path.realpath(tempfile.gettempdir()), os.path.realpath(f"/tmp/claude-{os.getuid()}")):   # the temporary folders too: a folder made there can be renamed into the project
                self.assertIn(os.path.join(d, "**", p), deny)
        self.assertFalse({ROOT, LAB, os.path.join(LAB, "state")} & set(deny))   # his work and the Lab's tools write there
        self.assertNotIn(".cache/uv", json.dumps(sb))
        for r in ("Read(~/.codex/**)", "Read(~/.config/gh/**)", "Read(~/.ssh/**)", "Read(~/.aws/**)", "Read(~/.netrc)", "Read(~/.git-credentials)", "Read(~/.claude.json)", "Read(~/.claude/.credentials.json)",
                  "Read(~/.npmrc)", "Read(~/.pypirc)", "Read(**/.env)", "Read(**/.env.*)", "Read(//**/.env)", "Read(//**/.env.*)", "Read(**/.envrc)", "Read(//**/.envrc)"):
            self.assertIn(r, s["permissions"]["deny"])
        self.assertFalse({"Read(~/.claude)", "Read(~/.claude/**)"} & set(s["permissions"]["deny"]))   # Claude Code's own shells read there


class Arguments(Base):
    """What an agent may have written (a request, a session, a model) is never an option of the command line."""
    def test_a_turn_of_the_archmage(self):
        cmds, state = [], dict(session=str(uuid.uuid4()), started=True, chat=[], waiting=[])

        import chat_pick

        def turn(text, *, session=state["session"], transcript=state["session"]):
            chat_pick.put("session/main", session=session, started=True)
            class Stop(Exception):
                pass
            with mock.patch.object(server, "arch_state", return_value=dict(state, session=transcript)), mock.patch.object(server, "arch_save"), mock.patch.object(server, "arch_work"), \
                    mock.patch.object(server, "claude_follow", side_effect=lambda cmd, *a: cmds.append(cmd) or (_ for _ in ()).throw(Stop())), self.assertRaises((Stop, ValueError)):
                server.arch_run(text)
            return cmds.pop() if cmds else None
        self.assertEqual(turn("hello - there")[2], "hello - there")
        self.assertEqual(turn("--invented-option=x")[2], " --invented-option=x")
        cmd = turn("hi", transcript="--not-an-option")
        self.assertEqual(cmd[cmd.index("--resume") + 1], state["session"])
        for bad in ("--invented-option", "-x", "../x", ["x"]):
            self.assertIsNone(turn("hi", session=bad), bad)
        reg = cast.registry()
        for model, given in (("sonnet[1m]", True), ("zone.vendor/model-1:0", True), ("model-1@20260101", True), ("--invented-option", False), (":x", False), ("/x", False), ("a b", False)):
            with mock.patch.object(server.castlib, "registry", return_value=dict(reg, main=dict(reg["main"], settings=dict(model=model)))):
                self.assertEqual(model in turn("hi"), given)


    def test_checkout_bounds_editing_and_shell_writes(self):
        import worktrees
        with tempfile.TemporaryDirectory(dir=TMP) as root:
            path, sibling, settings = self.checkout(root)
            deny = settings["sandbox"]["filesystem"]["denyWrite"]
            self.assertIn(sibling, deny)
            self.assertIn(os.path.join(root, "lab"), deny)
            self.assertIn(os.path.join(path, ".git"), deny)
            self.assertNotIn(path, deny)
            command = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
            os.symlink(root, os.path.join(path, "back"))
            # A second Hand and links can appear after the first Hand's sandbox list was built.
            later = worktrees.create(root, "later")["path"]
            os.symlink(later, os.path.join(path, "peer"))
            with open(os.path.join(later, "draft"), "w") as f:
                f.write("second Hand")
            os.link(os.path.join(later, "draft"), os.path.join(path, "alias"))
            with open(os.path.join(path, "draft"), "w") as f:
                f.write("first Hand")
            for target in ("draft", "back/draft", "../another/draft", ".git", "../../lab/state/draft", "../../draft",
                           "CLAUDE.md", "../later/new", "peer/new", "alias"):
                for name, inp in (("Write", dict(file_path=target)), ("Bash", dict(command="echo ok > " + target))):
                    with self.subTest(target=target, name=name):
                        call = dict(tool_name=name, tool_input=inp, cwd=path, agent_type="hand")
                        got = subprocess.run(command, shell=True, cwd=path, input=json.dumps(call), text=True, capture_output=True)
                        self.assertEqual(got.returncode, 0 if target == "draft" else 2, got.stderr)
            os.rename(path, path + "-saved")
            call = dict(tool_name="Write", tool_input=dict(file_path="draft"), cwd=path, agent_type="hand")
            for replacement in ("missing", "link", "directory"):
                if replacement == "link":
                    os.symlink(sibling, path)
                elif replacement == "directory":
                    os.unlink(path)
                    os.mkdir(path)
                with self.subTest(replacement=replacement):
                    got = subprocess.run(command, shell=True, cwd=path + "-saved", input=json.dumps(call), text=True, capture_output=True)
                    self.assertEqual(got.returncode, 2)
                    self.assertIn("checkout changed", got.stderr)

    def test_a_rule_run(self):
        c, item = cast.registry()["worker"], dict(id=cast.new_run(), who="worker", request="check - this", kind="job", session=str(uuid.uuid4()))
        self.assertEqual(server.rule_cmd(item, c)[2], "check - this")
        self.assertEqual(server.rule_cmd(dict(item, request="--invented-option=x"), c)[2], " --invented-option=x")
        self.assertIn("zone.vendor/model-1@2:0", server.rule_cmd(dict(item, model="zone.vendor/model-1@2:0"), c))   # as cloud providers write them
        for bad in (dict(session="--invented-option"), dict(session="../x"), dict(session=["x"]), dict(model="--invented-option"), dict(model="a b"), dict(model=["x"])):
            for resume in (True, False):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    server.rule_cmd(dict(item, resume=resume, **bad), c)

    def test_a_thread_of_an_advisor(self):
        for who in ("skeptic", server.WRITER):
            t = server.adv_new(who, "t")
            self.addCleanup(server.adv_change, who, lambda d, tid=t["id"]: d["threads"].remove(server.adv_thread(d, tid)))
            server.ADV_RUNS[t["id"]] = dict(busy=True, who=who, activity="", partial="", proc=None, stopped=False, trace=[], refused=0)
            self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
            got = dict(answer="Done.", err=None, model=None, tin=None, tout=None, cost=None)
            with mock.patch.object(server, "adv_prompt", return_value="--invented-option=x"), mock.patch.object(server, "claude_follow", return_value=got) as follow:
                server.adv_run(who, t["id"], "x", "you")
                self.assertEqual(follow.call_args[0][0][2], " --invented-option=x")
                server.adv_change(who, lambda d, tid=t["id"]: server.adv_thread(d, tid).update(session="--invented-option"))
                with self.assertRaises(ValueError):
                    server.adv_run(who, t["id"], "x", "you")
                self.assertEqual(follow.call_count, 1)


class Runs(Base):
    def turn(self):
        with mock.patch.object(server, "arch_save"), mock.patch.object(server, "arch_work"), mock.patch.object(server, "arch_inbox"):
            server.arch_run("hello")
        return json.loads(open(CALLS, encoding="utf-8").read().splitlines()[-1])

    def test_a_turn_of_the_archmage(self):
        s = self.turn()
        self.held(s)
        self.assertIn(" archmage ", s["hooks"]["PreToolUse"][0]["hooks"][0]["command"])

    def test_a_turn_in_which_he_may_work_himself(self):
        reg = cast.registry()
        reg = dict(reg, main=dict(reg["main"], settings=dict(reg["main"].get("settings") or {}, may_work=True)))
        with mock.patch.object(server.castlib, "registry", return_value=reg):
            s = self.turn()
        self.held(s)
        self.assertIn(" open ", s["hooks"]["PreToolUse"][0]["hooks"][0]["command"])

    def test_a_job_and_the_scoring_hand(self):
        c = cast.registry()["worker"]
        for item in (dict(id=cast.new_run(), who="worker", request="x", kind="job", session=str(uuid.uuid4())), dict(id=cast.new_run(), who="worker", request="score")):
            self.held(self.settings(server.rule_cmd(item, c)))
        self.held(self.settings(server.rule_cmd(dict(id=cast.new_run(), who="example", request="check"), dict(c, id="example", subagent="example"))))   # a worker of the owner's own

    def test_the_persons_sandbox_is_kept_and_cannot_loosen_it(self):
        self.user(dict(permissions=dict(deny=["Read(~/.example-keys/**)"]),
                       sandbox=dict(enabled=True, failIfUnavailable=False, allowUnsandboxedCommands=True, excludedCommands=["/opt/example/tool"],
                                    filesystem=dict(disabled=True, denyRead=["~/.example-secret"], denyWrite=["~/.example-own"]))))
        s = self.settings(server.arch_guard("a1b2", "open", "hand")[0])
        self.held(s)
        self.assertIn("Read(~/.example-keys/**)", s["permissions"]["deny"])
        self.assertEqual(s["sandbox"]["filesystem"]["denyRead"], ["~/.example-secret"])
        self.assertIn("~/.example-own", s["sandbox"]["filesystem"]["denyWrite"])
        self.assertEqual(s["sandbox"]["excludedCommands"], ["/opt/example/tool"])
        self.user(dict(sandbox=dict(enabled=False)))   # off in his file: on for a Hand
        self.held(self.settings(server.arch_guard("a1b2", "open", "hand")[0]))

    def test_a_setting_of_a_wrong_kind_starts_no_hand(self):
        for sb in (dict(failIfUnavailable={}), dict(filesystem=dict(denyWrite={})), dict(filesystem=dict(disabled=[]))):   # settings_merge keeps an object or a list
            self.user(dict(sandbox=dict(sb, enabled=True)))
            with self.subTest(sandbox=sb), self.assertRaises(ValueError) as e:
                server.arch_guard("a1b2", "open", "hand")
            self.assertIn("settings.json", str(e.exception))


class Profile(Base):
    def deny(self, root, app=APP):
        return server.sandbox_profile("hand", root, "lab", app)["sandbox"]["filesystem"]["denyWrite"]

    def test_the_app_folder(self):
        root = os.path.join(TMP, "one")
        is_project = lambda v: mock.patch.object(project, "config", return_value=dict(lab_is_project=v))  # noqa: E731
        for on in (False, True):   # a folder of the project stays the app's, as for the guard
            with is_project(on):
                d = self.deny(root, os.path.join(root, "app-copy"))
                self.assertIn(os.path.join(root, "app-copy"), d)
                self.assertIn(os.path.join(root, "lab", "tools"), d)
        for on in (False, True):   # the project is the app itself
            with is_project(on):
                d = self.deny(root, root)
                self.assertEqual(root in d, not on)
                self.assertEqual(os.path.join(os.path.realpath(tempfile.gettempdir()), "**", ".claude") in d, not on)   # its own tests make projects there
                self.assertIn(os.path.join(root, "lab", "tools"), d)

    def test_only_a_hand_and_not_elsewhere(self):   # Linux: test_sandbox_linux.py
        self.assertEqual(server.sandbox_profile(None, ROOT, "lab", APP), {})
        with mock.patch.object(sys, "platform", "freebsd14"):
            self.assertEqual(server.sandbox_profile("hand", ROOT, "lab", APP), {})

    def test_a_linked_worktree(self):
        main, tree = os.path.join(TMP, "main"), os.path.join(TMP, "tree")
        os.makedirs(main); git(main, "init", "-q"); git(main, "commit", "-q", "--allow-empty", "-m", "x"); git(main, "worktree", "add", "-q", tree)
        self.addCleanup(shutil.rmtree, main); self.addCleanup(shutil.rmtree, tree)
        d = self.deny(tree)
        self.assertIn(os.path.join(tree, ".git"), d)
        self.assertIn(os.path.join(main, ".git"), d)
        with mock.patch.object(server.commitlib, "git", return_value=(124, b"", b"")), self.assertRaises(ValueError):   # its repository is not known: nothing starts
            self.deny(tree)

    def test_real_paths(self):
        root, other = os.path.join(TMP, "linked"), os.path.join(TMP, "elsewhere")
        os.makedirs(root); os.makedirs(other); self.addCleanup(shutil.rmtree, root); self.addCleanup(shutil.rmtree, other)
        os.symlink(other, os.path.join(root, ".claude"))
        d = self.deny(root)
        self.assertIn(os.path.join(root, ".claude"), d); self.assertIn(other, d)

    def test_a_linked_venv(self):
        root, other = os.path.join(TMP, "venv-linked"), os.path.join(TMP, "venv-elsewhere")
        os.makedirs(root); os.makedirs(other); self.addCleanup(shutil.rmtree, root); self.addCleanup(shutil.rmtree, other)
        os.symlink(other, os.path.join(root, ".venv"))
        self.assertLessEqual({os.path.join(root, ".venv"), other}, set(self.deny(root)))

    def test_a_folder_the_sandbox_would_read_as_a_pattern(self):
        for name in ("a[b", "a]b", "a*", "a?"):
            root = os.path.join(TMP, "plain")
            for args in ((os.path.join(TMP, name), "lab", APP), (root, name, APP), (root, "lab", os.path.join(root, name))):   # the project, the Lab's folder, the app's
                with self.subTest(args=args), self.assertRaisesRegex(ValueError, "pattern"):
                    server.sandbox_profile("hand", *args)
        main, tree = os.path.join(TMP, "main[old]"), os.path.join(TMP, "tree-old")   # the repository of a linked worktree
        os.makedirs(main); git(main, "init", "-q"); git(main, "commit", "-q", "--allow-empty", "-m", "x"); git(main, "worktree", "add", "-q", tree)
        self.addCleanup(shutil.rmtree, main); self.addCleanup(shutil.rmtree, tree)
        with self.assertRaisesRegex(ValueError, "pattern"):
            self.deny(tree)


SANDBOX = "/usr/bin/sandbox-exec"
CAN = sys.platform == "darwin" and os.path.exists(SANDBOX) and subprocess.run([SANDBOX, "-p", "(version 1)(allow default)", "/usr/bin/true"], capture_output=True).returncode == 0


@unittest.skipUnless(CAN, "macOS's sandbox-exec cannot run here")
class Kernel(Base):
    """The lists under the kernel's sandbox, with a small profile that allows writes in the project only. It is not the one
    Claude Code builds: the lists do not hold a rename of a folder above a denied path (`mv lab l2`), which rests on Claude Code's own rules."""

    def run_in(self, root, line, *, fs=None, cwd=None):
        if fs is None:
            fs = server.sandbox_profile("hand", root, "lab", APP)["sandbox"]["filesystem"]
        paths = lambda ps: " ".join(f"(subpath {json.dumps(p)})" for p in ps)  # noqa: E731
        sb = f'(version 1)(allow default)(deny file-write*)(allow file-write* (literal "/dev/null") {paths([root])})(deny file-write* {paths(fs["denyWrite"])})'
        return subprocess.run([SANDBOX, "-p", sb, "/bin/sh", "-c", line], cwd=cwd or root, capture_output=True, text=True)

    def refused(self, root, line, **kwargs):
        with self.subTest(line=line):
            r = self.run_in(root, line, **kwargs)
            self.assertNotEqual(r.returncode, 0); self.assertIn("Operation not permitted", r.stderr)

    def test_checkout_writes_under_the_generated_deny_list(self):
        with tempfile.TemporaryDirectory(dir=TMP) as root:
            os.mkdir(os.path.join(root, "src"))
            path, sibling, settings = self.checkout(root)
            fs = settings["sandbox"]["filesystem"]
            # Allow the whole project first so the generated denials must protect its other entries.
            os.symlink(sibling, os.path.join(path, "peer"))
            result = self.run_in(root, "cat ../../lab/lab.json > draft", fs=fs, cwd=path)
            self.assertEqual(result.returncode, 0, result.stderr)
            for target in ("../../src/new", "../../lab/state/new", "../another/new", "peer/new", ".git", "../../.git/config", "CLAUDE.md"):
                self.refused(root, "echo x > " + target, fs=fs, cwd=path)

    def test_writes(self):
        root = os.path.join(TMP, "kernel"); self.addCleanup(shutil.rmtree, root)
        for p in ("lab/tools", "lab/state/log", "lab/pages/guide/briefs", "lab/pages/guide/lessons", "lab/pages/reviews/briefs", "lab/pages/experiments", "src", ".venv/bin", ".venv/lib"):
            os.makedirs(os.path.join(root, p))
        git(root, "init", "-q")
        for p in ("lab/lab", "lab/lab.json", "CLAUDE.md"):
            open(os.path.join(root, p), "w").close()
        for p in ("ok.txt", "src/x.py", "lab/state/x", "lab/pages/experiments/x.md"):
            r = self.run_in(root, "echo x > " + p)
            self.assertEqual(r.returncode, 0, r.stderr)
        for p in (".git/x", ".git/hooks/x", ".venv/bin/python", ".venv/pyvenv.cfg", ".venv/lib/x.pth", "lab/tools/x", "lab/lab", "lab/state/lab_home", "lab/state/log/referee.jsonl", "lab/lab.json", "lab/cast.json", "lab/CLAUDE.block.md", "lab/pages/guide/briefs/x.md",
                  "lab/pages/guide/lessons/x.md", "lab/pages/guide/writer.md", "lab/pages/reviews/briefs/x.md", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json", "../x"):
            self.refused(root, "echo x > " + p)
        for line in ("mv .venv v", "mkdir .claude", "mkdir .codex", "mv lab/tools lab/t", "rm lab/lab.json", "git add ok.txt", "ln -s lab/tools t && echo x > t/x",
                     "/usr/bin/perl -e 'open(F, \">\", join(\"/\", \"lab\", \"tools\", \"x\")) or die $!'"):   # a path no reading of the line shows
            self.refused(root, line)
        self.assertFalse(os.path.lexists(os.path.join(root, "lab/tools/x")))

    def test_a_linked_worktree(self):
        main, tree = os.path.join(TMP, "kmain"), os.path.join(TMP, "ktree")
        self.addCleanup(shutil.rmtree, main); self.addCleanup(shutil.rmtree, tree)
        os.makedirs(main); git(main, "init", "-q"); git(main, "commit", "-q", "--allow-empty", "-m", "x"); git(main, "worktree", "add", "-q", tree)
        self.assertEqual(self.run_in(tree, "touch ok.txt").returncode, 0)
        self.refused(tree, "echo x > .git")
        self.refused(tree, f"touch '{main}/.git/x'")


if __name__ == "__main__":
    unittest.main()
