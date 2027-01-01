"""Tests of the sandboxes on Linux: the settings of the runs, what is said where no sandbox can start, how the tools
reach the Lab through the sandbox's proxy, and the command line of `lab figure`.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The platform is given, so these run everywhere. The last classes start the real bwrap, and are skipped where it cannot
make a sandbox (not Linux, not installed, or not allowed).
"""
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_lab_figure_runner as figure  # noqa: E402
import test_sandbox_hands as hands  # noqa: E402
from test_sandbox_hands import APP, LAB, ROOT, TMP, project, server  # noqa: E402

import ask  # noqa: E402

put = figure.put
LINUX = sys.platform.startswith("linux")
REAL = sys.platform.startswith("linux") and not server.sandbox_missing("bwrap")   # asked before any test gives a platform


def linux(case, bwrap="exit 0", socat=True):
    """This is Linux, with these programs on the PATH; bwrap runs the given line."""
    d = os.path.join(TMP, "linux-bin"); shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    for n, line in (("bwrap", bwrap), ("socat", "exit 0" if socat else None)):
        if line:
            put(os.path.join(d, n), "#!/bin/sh\n" + line + "\n"); os.chmod(os.path.join(d, n), 0o755)
    which = lambda n, path=None: next((p for p in [os.path.join(d, n)] if os.path.exists(p)), None) if n in ("bwrap", "socat") else shutil_which(n, path=path)  # noqa: E731
    shutil_which = shutil.which
    for p in (mock.patch.object(sys, "platform", "linux"), mock.patch.object(server.shutil, "which", which), mock.patch.dict(server.SANDBOX_WORKED, ok=False)):
        p.start(); case.addCleanup(p.stop)
    return d


class Settings(hands.Base):
    def test_a_hand_and_a_reader_are_held_as_on_a_mac(self):
        mac = server.sandbox_profile("hand", ROOT, "lab", APP)
        reader = server.sandbox_profile("reader", ROOT, "lab", APP, ["state"])
        linux(self)
        s = self.settings(server.arch_guard("a1b2", "open", "hand")[0])
        self.held(s)
        self.assertEqual(s["sandbox"]["network"], dict(allowLocalBinding=True, allowedDomains=[f"127.0.0.1:{server.SERVER['port'] or project.config()['port']}"]))   # the Lab's address, no other port
        for role, areas, was in (("hand", (), mac), ("reader", ["state"], reader)):
            now = server.sandbox_profile(role, ROOT, "lab", APP, areas)
            self.assertEqual((now["sandbox"]["filesystem"], now["permissions"]), (was["sandbox"]["filesystem"], was["permissions"]))
        self.assertEqual(server.sandbox_profile(None, ROOT, "lab", APP), {})
        self.assertNotIn("allowedDomains", mac["sandbox"]["network"])

    def test_checkout_requires_a_working_linux_sandbox(self):
        linux(self, socat=False)
        with tempfile.TemporaryDirectory(dir=TMP) as root:
            with self.assertRaisesRegex(ValueError, "require an available shell sandbox"):
                self.checkout(root)
        linux(self)
        with tempfile.TemporaryDirectory(dir=TMP) as root:
            path, sibling, settings = self.checkout(root)
            deny = settings["sandbox"]["filesystem"]["denyWrite"]
            self.assertIn(sibling, deny)
            self.assertIn(os.path.join(root, "lab"), deny)
            self.assertIn(os.path.join(path, ".git"), deny)
            self.assertNotIn(path, deny)

    def test_the_port_the_lab_serves(self):
        linux(self)
        with mock.patch.dict(server.SERVER, port=8123):
            self.assertEqual(server.sandbox_profile("hand", ROOT, "lab", APP)["sandbox"]["network"]["allowedDomains"], ["127.0.0.1:8123"])

    def test_the_persons_own_sandbox_reaches_the_lab_too(self):
        linux(self)
        self.user(dict(sandbox=dict(enabled=True, network=dict(allowedDomains=["example.org"]))))
        with mock.patch.dict(server.SERVER, port=8123):
            self.assertEqual(server.own_settings()["sandbox"]["network"]["allowedDomains"], ["example.org", "127.0.0.1:8123"])

    def test_without_the_programs_only_the_guard(self):
        for kw, said in ((dict(socat=False), "socat is not installed"), (dict(bwrap=None), "bwrap is not installed"), (dict(bwrap="echo 'No permission here' >&2; exit 1"), "No permission here")):
            with self.subTest(said=said):
                linux(self, **kw)
                self.assertEqual(server.sandbox_profile("hand", ROOT, "lab", APP), {})
                s = self.settings(server.arch_guard("a1b2", "open", "hand")[0])   # the run starts, with the guard
                self.assertEqual(sorted(s), ["autoMemoryEnabled", "disableSkillShellExecution", "hooks"])
                w = server.sandbox_unavailable()
                self.assertIn(said, w); self.assertIn("run without it", w)
                with mock.patch("builtins.print") as out, mock.patch.object(server, "all_pages", return_value=[]):
                    server.check()
                self.assertEqual(out.call_args_list.count(mock.call("NOTE " + w)), 1)
        linux(self)
        self.assertIsNone(server.sandbox_unavailable())

    def test_a_sandbox_that_worked_is_not_left_out_later(self):
        for first in (server.sandbox_unavailable, lambda: server.sandbox_profile("hand", ROOT, "lab", APP)):   # at the start of the Lab, or by a run
            linux(self); first()
            put(os.path.join(TMP, "linux-bin", "bwrap"), "#!/bin/sh\nexit 1\n")
            self.assertIn("cannot make a sandbox", server.sandbox_missing("bwrap", "socat"))
            for role in ("hand", "reader"):
                self.assertIs(server.sandbox_profile(role, ROOT, "lab", APP)["sandbox"]["failIfUnavailable"], True)   # the run stops

    def test_a_bwrap_in_the_project_is_not_run(self):
        d, mark = os.path.join(ROOT, "zz-bin"), os.path.join(TMP, "bwrap-ran"); self.addCleanup(shutil.rmtree, d)
        out = os.path.join(TMP, "zz-links"); os.makedirs(out); self.addCleanup(shutil.rmtree, out)
        put(os.path.join(d, "bwrap"), f"#!/bin/sh\ntouch '{mark}'\n"); os.chmod(os.path.join(d, "bwrap"), 0o755)
        os.symlink(os.path.join(d, "bwrap"), os.path.join(out, "bwrap"))
        for at in (d, out):
            with mock.patch.object(sys, "platform", "linux"), mock.patch.dict(os.environ, {"PATH": at}):
                self.assertIn("bwrap is not installed", server.sandbox_missing("bwrap"))
        self.assertFalse(os.path.exists(mark))

    def test_doctor_says_it(self):
        sys.path.insert(0, APP)
        import lab
        for kw, want in ((dict(bwrap=None), r"missing +sandbox +bwrap is not installed"), (dict(), r"ok +sandbox +bwrap and socat work")):
            linux(self, **kw)
            with mock.patch("builtins.print") as out, mock.patch.object(lab, "version", return_value=""), mock.patch.object(server, "ssh", side_effect=OSError("not asked")):
                lab.cmd_doctor(mock.Mock(lab=LAB))
            self.assertRegex("\n".join(str(c.args[0]) for c in out.call_args_list if c.args), want)

    def test_a_run_gets_the_same_arguments_as_on_a_mac(self):   # the owner's skills
        skill = os.path.join(TMP, "linux-skills", "tidy"); put(os.path.join(skill, "SKILL.md"), "Tidy.\n"); self.addCleanup(shutil.rmtree, os.path.dirname(skill))
        import own_skills
        p = mock.patch.object(own_skills, "named", return_value=[(skill, None)]); p.start(); self.addCleanup(p.stop)

        def run():
            args, notes = server.arch_guard("a1b2", "open", "hand", "x"); self.addCleanup(server.drop_notes, notes)
            top = args[args.index("--add-dir") + 1]
            self.assertTrue(os.path.isfile(os.path.join(top, ".claude", "skills", "tidy", "SKILL.md"))); self.assertIn(top, self.settings(args)["sandbox"]["filesystem"]["denyWrite"])
            return args
        mac = run(); linux(self)
        self.assertEqual(run(), mac)
        self.assertEqual(server.sandbox_profile("hand", ROOT, "lab", APP)["sandbox"]["network"]["allowLocalBinding"], True)


class Proxy(unittest.TestCase):
    """A stand-in for the sandbox's proxy: it writes down what it is asked and answers itself."""
    def setUp(self):
        self.seen = seen = []

        class P(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                seen.append((self.path, self.headers["Host"], self.headers["Proxy-Authorization"], body))
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"ok": true}')

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), P); self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.port = srv.server_address[1]
        self.env = dict(HTTP_PROXY=f"http://us%40er:pass@127.0.0.1:{self.port}", http_proxy=f"http://us%40er:pass@127.0.0.1:{self.port}", NO_PROXY="localhost,127.0.0.1", no_proxy="localhost,127.0.0.1", SANDBOX_RUNTIME="1")

    def test_through_the_proxy_only_in_a_sandbox_on_linux(self):
        with mock.patch.dict(os.environ, self.env), mock.patch.object(sys, "platform", "linux"):
            self.assertEqual(ask.call("/api/x", dict(a=1), at=9), dict(ok=True))   # nothing listens at 9
        self.assertEqual(self.seen, [("http://127.0.0.1:9/api/x", "127.0.0.1:9", "Basic dXNAZXI6cGFzcw==", b'{"a": 1}')])
        for platform, inside in (("darwin", "1"), ("linux", "")):
            with mock.patch.dict(os.environ, dict(self.env, SANDBOX_RUNTIME=inside)), mock.patch.object(sys, "platform", platform):
                ask.call("/api/y", {}, at=self.port)
            self.assertEqual(self.seen[-1][0], "/api/y")


class Figure(figure.Runner):
    """`lab figure` with a bwrap that writes down how it was called and runs what follows the folder it is to start in."""
    def setUp(self):
        super().setUp()
        linux(self)
        self.stub = os.path.join(TMP, "linux-bin", "bwrap")
        put(self.stub, f"#!{sys.executable}\nimport json, os, subprocess, sys\na = sys.argv[1:]\nif '--chdir' not in a:\n    sys.exit(0)\nopen({figure.CALLS!r}, 'a').write(json.dumps(dict(args=a, env=dict(os.environ))) + '\\n')\n"
            "i = a.index('--chdir')\nsys.exit(subprocess.run(a[i + 2:], cwd=a[i + 1]).returncode)\n")
        ps = os.path.join(TMP, "linux-ps"); os.makedirs(ps, exist_ok=True)
        if not LINUX:   # there the runner's own ps counts the threads, which the limit is about
            put(os.path.join(ps, "ps"), "#!/bin/sh\necho 1\necho 2\n"); os.chmod(os.path.join(ps, "ps"), 0o755)
        for p in (mock.patch.dict(os.environ, {"PATH": ps + os.pathsep + os.environ["PATH"]}), mock.patch.object(server, "peer_same_user", lambda *a: True)):
            p.start(); self.addCleanup(p.stop)

    def pairs(self, args, flag):
        return [tuple(args[i + 1:i + 3]) for i, a in enumerate(args) if a == flag]

    def test_the_command_line(self):
        put(os.path.join(self.page, "fig.py"), "import resource as r\nprint(r.getrlimit(r.RLIMIT_NPROC)[1])\n" + figure.DRAW)
        for n in (".env", ".ENVRC", ".env.local", "plain.env"):
            put(os.path.join(self.page, n), "x")
        put(os.path.join(self.page, "sub", ".env", "x"), "x")
        d = self.post()[1]
        self.assertEqual(d.get("code"), 0, d)
        (c,), page = figure.calls(), os.path.realpath(self.page)
        a, tmp = c["args"], c["env"]["TMPDIR"]
        for flag in ("--unshare-all", "--die-with-parent"):
            self.assertIn(flag, a)
        self.assertNotIn("--share-net", a)
        self.assertEqual(self.pairs(a, "--bind"), [(os.path.join(page, "fig"),) * 2, (tmp, tmp)])   # all it may write
        ro = self.pairs(a, "--ro-bind")
        state, root = os.path.realpath(project.STATE), os.path.realpath(ROOT)
        for p in (root, "/usr", os.path.join(os.path.realpath(APP), "tools"), os.path.realpath(sys.base_prefix)):
            self.assertIn((p, p), ro)
        self.assertFalse({"/", "/home", "/etc", "/run", "/var", "/tmp", os.path.realpath(figure.HOME)} & {x[0] for x in ro})
        self.assertEqual({x[1] for x in ro if x[0] == os.devnull and x[1].startswith(page)}, {os.path.join(page, n) for n in (".env", ".ENVRC", ".env.local")})
        gone = [a[i + 1] for i, x in enumerate(a) if x == "--tmpfs"]
        self.assertIn(state, gone); self.assertIn(os.path.join(page, "sub", ".env"), gone)
        for p in gone:   # closed after what was opened above it, and not to be written
            self.assertGreater(a.index("--tmpfs"), max(i for i, x in enumerate(a) if x == "--bind" and a[i + 1] != tmp))
            self.assertIn(("--remount-ro", p), list(zip(a, a[1:])))
        self.assertEqual(a[a.index("--chdir") - 2:][:4], ["--remount-ro", "/", "--chdir", page])
        self.assertEqual(a[-4:], ["-E", "-s", "-B", "fig.py"])
        if not LINUX:
            self.assertLessEqual(int(d["out"]), 1002)   # the programs there are, and a thousand
        self.assertFalse(os.path.exists(tmp))

    def test_a_sign_in_that_lies_in_the_project(self):
        home = os.path.join(ROOT, "zz-home"); self.addCleanup(shutil.rmtree, home, True)
        put(os.path.join(home, ".ssh", "id"), "x"); put(os.path.join(home, ".netrc"), "x"); put(os.path.join(home, ".claude", ".credentials.json"), "x")
        fig = os.path.join(os.path.realpath(self.page), "fig"); os.makedirs(fig)
        with mock.patch.dict(os.environ, HOME=home):
            a = server.figure_box("bwrap", fig, "/t", os.path.realpath(sys.executable), os.path.realpath(sys.base_prefix))
        gone = [a[i + 1] for i, x in enumerate(a) if x == "--tmpfs"]
        home = os.path.realpath(home)
        self.assertLessEqual({os.path.join(home, ".ssh"), os.path.join(home, ".claude")}, set(gone))
        self.assertIn((os.devnull, os.path.join(home, ".netrc")), self.pairs(a, "--ro-bind"))
        self.assertNotIn(os.path.join(home, ".claude", ".credentials.json"), a)   # in a folder that is closed whole

    def test_the_place_of_the_app_is_not_a_link(self):
        at = os.path.join(os.path.realpath(project.STATE), "lab_home"); kept = open(at).read() if os.path.exists(at) else None
        fig = os.path.join(os.path.realpath(self.page), "fig"); os.makedirs(fig)
        box = lambda: self.pairs(server.figure_box("bwrap", fig, "/t", sys.executable, os.path.realpath(sys.base_prefix)), "--ro-bind")  # noqa: E731
        self.addCleanup(lambda: (os.path.lexists(at) and os.remove(at), kept is not None and put(at, kept)))
        put(at, APP); self.assertIn((at, at), box())
        os.remove(at); os.symlink("/etc/passwd", at); self.assertNotIn((at, at), box())

    def test_a_venv_whose_python_is_named_through_a_link(self):
        top = os.path.join(TMP, "pythons"); self.addCleanup(shutil.rmtree, top); base = os.path.join(os.path.realpath(TMP), "pythons", "3.12.1")
        put(os.path.join(base, "bin", "python3"), ""); os.symlink("3.12.1", os.path.join(top, "3.12")); os.makedirs(os.path.join(top, "venv"))
        py = os.path.join(top, "venv", "python"); os.symlink(os.path.join(top, "3.12", "bin", "python3"), py)
        fig = os.path.join(os.path.realpath(self.page), "fig"); os.makedirs(fig)
        self.assertIn((base, os.path.join(top, "3.12")), self.pairs(server.figure_box("bwrap", fig, "/t", py, base), "--ro-bind"))
        far = os.path.join(top, "local", "python3"); os.makedirs(os.path.dirname(far)); os.symlink(os.path.join(base, "bin", "python3"), far)   # a link in a folder that is not there otherwise
        os.remove(py); os.symlink(far, py)
        a = server.figure_box("bwrap", fig, "/t", py, base)
        self.assertEqual(self.pairs(a, "--symlink"), [(os.path.join(base, "bin", "python3"), far)])
        self.assertNotIn(os.path.dirname(far), a)   # the link only, not its folder

    def test_no_claude_folder_is_left_in_fig(self):
        put(os.path.join(self.page, "fig.py"), 'import os\nos.makedirs("fig/.claude/skills/s")\nos.makedirs("fig/sub/.CLAUDE")\nos.symlink("/etc", "fig/sub/b.claude")\nos.makedirs("fig/x/y")\nos.symlink("..", "fig/x/y/.claude")\nos.chmod("fig/x", 0)\n' + figure.DRAW)
        self.assertEqual(self.post()[1].get("code"), 0)
        fig = os.path.join(self.page, "fig")
        self.assertEqual(sorted(os.path.relpath(os.path.join(u, n), fig) for u, ds, fs in os.walk(fig) for n in ds + fs), ["a.svg", "sub", "sub/b.claude", "x", "x/y"])
        os.makedirs(os.path.join(fig, "sub", ".claude"))
        self.assertIn("fig/ holds a .claude", self.post()[1].get("error", ""))
        self.assertTrue(os.path.isdir(os.path.join(fig, "sub", ".claude")))   # what was there before stays

    def test_without_bwrap_nothing_is_drawn(self):
        put(os.path.join(self.page, "fig.py"), figure.DRAW)
        os.remove(self.stub)
        self.assertIn("Not drawn: bwrap is not installed", self.post()[1].get("error", ""))
        self.assertFalse(os.path.exists(os.path.join(self.page, "fig")))


# only the tests written here: those of the runner itself ran in their own module
for n in [n for n in dir(figure.Runner) if n.startswith("test_")]:
    setattr(Figure, n, None)


@unittest.skipUnless(REAL, "bwrap cannot make a sandbox here")
class Kernel(hands.Base):
    """The lists of a run under bwrap: the project to write, each denied path read-only, an empty file where there is none,
    as Claude Code's documentation describes it. It is not the command line Claude Code builds."""
    def setUp(self):
        super().setUp()
        sys.platform = "linux"   # the base class says darwin; its cleanup puts the real one back
        self.bwrap = server.sandbox_program("bwrap")

    def run_in(self, root, line, *, deny=None, cwd=None):
        if deny is None:
            with mock.patch.object(server, "sandbox_missing", return_value=None):
                deny = server.sandbox_profile("hand", root, "lab", APP)["sandbox"]["filesystem"]["denyWrite"]
        empty = os.path.join(TMP, "empty"); put(empty, "")
        cmd = [self.bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--unshare-net", "--unshare-pid", "--proc", "/proc", "--bind", root, root]
        for p in sorted(deny):
            # A read-only ancestor already covers the path and cannot accept a missing mount point.
            if os.path.isdir(os.path.dirname(p)) and not any(p.startswith(parent + os.sep) for parent in deny):
                cmd += ["--ro-bind", p if os.path.exists(p) else empty, p]
        return subprocess.run([*cmd, "--chdir", cwd or root, "/bin/sh", "-c", line], capture_output=True, text=True)

    def test_checkout_writes_under_the_generated_deny_list(self):
        with tempfile.TemporaryDirectory(dir=TMP) as root:
            os.mkdir(os.path.join(root, "src"))
            with mock.patch.object(server, "sandbox_missing", return_value=None):
                path, sibling, settings = self.checkout(root)
            deny = settings["sandbox"]["filesystem"]["denyWrite"]
            os.symlink(sibling, os.path.join(path, "peer"))
            result = self.run_in(root, "cat ../../lab/lab.json > draft", deny=deny, cwd=path)
            self.assertEqual(result.returncode, 0, result.stderr)
            for target in ("../../src/new", "../../lab/state/new", "../another/new", "peer/new", ".git", "../../.git/config", "CLAUDE.md"):
                with self.subTest(target=target):
                    result = self.run_in(root, "echo x > " + target, deny=deny, cwd=path)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Read-only file system", result.stderr)

    def test_writes(self):
        root = os.path.join(TMP, "kernel-linux"); self.addCleanup(shutil.rmtree, root)
        for p in ("lab/tools", "lab/state/log", "lab/pages/guide/briefs", "lab/pages/guide/lessons", "lab/pages/reviews/briefs", "src", ".venv/bin"):
            os.makedirs(os.path.join(root, p))
        hands.git(root, "init", "-q")
        for p in ("lab/lab", "lab/lab.json", "CLAUDE.md"):
            put(os.path.join(root, p), "")
        for p in ("ok.txt", "src/x.py", "lab/state/x"):
            r = self.run_in(root, "echo x > " + p); self.assertEqual(r.returncode, 0, r.stderr)
        for line in (*("echo x > " + p for p in (".git/x", ".git/hooks/x", ".venv/bin/python", "lab/tools/x", "lab/lab", "lab/state/lab_home", "lab/state/log/referee.jsonl", "lab/lab.json", "lab/cast.json", "lab/pages/guide/briefs/x.md",
                                                "lab/pages/reviews/briefs/x.md", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json", "../x")),
                     "mv .venv v", "mkdir .claude", "mv lab/tools lab/t", "rm lab/lab.json", "git add ok.txt", "ln -s lab/tools t && echo x > t/x"):
            with self.subTest(line=line):
                r = self.run_in(root, line)
                self.assertNotEqual(r.returncode, 0); self.assertRegex(r.stderr, "Read-only file system|Device or resource busy|File exists")
        self.assertFalse(os.path.lexists(os.path.join(root, "lab/tools/x")))


@unittest.skipUnless(REAL, "bwrap cannot make a sandbox here")
class FigureKernel(figure.Runner):
    def setUp(self):
        super().setUp()
        sys.platform = "linux"   # as in Kernel

    def test_the_real_sandbox(self):
        put(os.path.join(figure.HOME, "notes.txt"), "secret"); put(os.path.join(figure.HOME, ".ssh", "x"), "secret")
        inner, out = os.path.join(project.STATE, "zz-figure.txt"), os.path.join(server.guard_home(), "zz-figure.json")
        for p in (inner, out):
            put(p, "secret"); self.addCleanup(os.remove, p)
        put(os.path.join(project.STATE, "lab_home"), APP)
        put(os.path.join(self.page, ".env"), "KEY=1"); put(os.path.join(self.page, "data.json"), "1")
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]); self.addCleanup(other.wait); self.addCleanup(other.kill)
        srv = socket.create_server(("127.0.0.1", 0)); self.addCleanup(srv.close)
        door = socket.socket(socket.AF_UNIX); self.addCleanup(door.close)
        here = os.getcwd(); os.chdir(self.page)   # the path of a socket may hold 108 bytes
        try:
            door.bind("door"); door.listen()
        finally:
            os.chdir(here)
        put(os.path.join(self.page, "fig.py"), 'import multiprocessing, os, platform, ssl, subprocess, sys, tempfile\nopen("data.json").read(); tempfile.mkstemp(); open(os.devnull, "w").write("x")\n'
            'sys.path.insert(0, "../../../tools")\nfrom nbfig import Plot\nPlot(100, 100, x=(0, 1), y=(0, 1)).save("fig/b.svg")\n' + figure.DRAW +
            'print("left", subprocess.Popen(["sleep", "4321"], start_new_session=True).pid)\n')
        d = self.post()[1]
        self.assertEqual(d.get("code"), 0, d)
        self.assertTrue(os.path.isfile(os.path.join(self.page, "fig", "a.svg")))
        time.sleep(0.5)
        self.assertNotIn("sleep 4321", subprocess.run(["ps", "-eo", "args="], capture_output=True, text=True).stdout)   # in a session of its own, and ended with the script
        code_ = os.path.join(LAB, "tools", "x.py")
        for script in ('open("../../../tools/x.py", "w").write("x")\n', 'open("x.py", "w").write("x")\n', 'import os\nos.link("../../../lab.json", "fig/h")\n', 'import os\nos.rename("fig/a.svg", "../../../tools/x.py")\n',
                       'import os\nos.symlink("../../../../tools/x.py", "fig/l")\nopen("fig/l", "w").write("x")\n', 'open(".env").read()\n',
                       f'import socket\nsocket.create_connection(("127.0.0.1", {srv.getsockname()[1]}), 5)\n', 'import socket\nsocket.socket(socket.AF_UNIX).connect("door")\n',
                       *(f"open({p!r}).read()\n" for p in (inner, out, os.path.join(figure.HOME, "notes.txt"), os.path.join(figure.HOME, ".ssh", "x"), "/etc/passwd")),
                       f"open({os.path.join(project.STATE, 'new')!r}, 'w')\n", "open('/new', 'w')\n", f"import os\nos.listdir({figure.HOME!r})\n", f"import os\nos.kill({other.pid}, 0)\n", f"open('/proc/{other.pid}/environ').read()\n"):
            with self.subTest(script=script):
                put(os.path.join(self.page, "fig.py"), script)
                d = self.post()[1]
                self.assertNotIn(d.get("code"), (0, None), d)
                self.assertIn("Error", d["out"]); self.assertNotIn("SyntaxError", d["out"])   # the script's own failure, not the sandbox's
        self.assertFalse(os.path.exists(code_))


for n in [n for n in dir(figure.Runner) if n.startswith("test_")]:
    if "test_" in n and n != "test_the_real_sandbox":
        setattr(FigureKernel, n, None)
del n


if __name__ == "__main__":
    unittest.main()
