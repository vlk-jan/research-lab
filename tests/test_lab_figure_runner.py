"""Tests of `lab figure <page folder>`: the running Lab runs the fig.py of a page in a macOS sandbox that writes only
the fig/ folder beside it.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

A small script stands in for sandbox-exec: it writes down how it was called and runs the words after the profile. The
tests of class Kernel use the real one, and are skipped where it cannot start (not a Mac, or inside another sandbox).
"""
import atexit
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
import urllib.error
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="lab-test-figure-"))
atexit.register(shutil.rmtree, TMP, True)
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

SERVER_JSON = os.path.join(project.STATE, "server.json")
BIN, HOME, CALLS, SLOW, STUB = (os.path.join(TMP, n) for n in ("bin", "home", "calls.jsonl", "slow", "sandbox"))
SYSTEM = "/usr/bin" + os.pathsep + "/bin"   # no claude, codex or uv
DRAW = 'open("fig/a.svg", "w").write("<svg/>")\n'
os.makedirs(BIN); os.makedirs(HOME)
os.symlink(sys.executable, os.path.join(BIN, "python3"))
if sys.platform.startswith("linux"):   # its limit counts threads, and a test that says darwin has the server count processes
    with open(os.path.join(BIN, "ps"), "w", encoding="utf-8") as f:
        f.write('#!/bin/sh\n[ "$1" = -U ] && exec /usr/bin/ps -eLo lwp=\nexec /usr/bin/ps "$@"\n')
    os.chmod(os.path.join(BIN, "ps"), 0o755)
with open(STUB, "w", encoding="utf-8") as f:
    f.write(f"""#!{sys.executable}
import json, os, subprocess, sys, time
args = sys.argv[1:]
with open({CALLS!r}, "a") as f:
    f.write(json.dumps(dict(args=args, cwd=os.getcwd(), env=dict(os.environ))) + "\\n")
while os.path.exists({SLOW!r}):
    time.sleep(0.05)
sys.exit(subprocess.run(args[args.index("-p") + 2:]).returncode)
""")
os.chmod(STUB, 0o755)
KERNEL = sys.platform == "darwin" and subprocess.run(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"], capture_output=True).returncode == 0


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def calls():
    return [json.loads(ln) for ln in open(CALLS, encoding="utf-8")] if os.path.exists(CALLS) else []


class Runner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)   # a free port, never the owner's
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        kept = open(SERVER_JSON, encoding="utf-8").read() if os.path.exists(SERVER_JSON) else None   # the Lab is shared with the other tests
        self.addCleanup(lambda: cast.write_atomic(SERVER_JSON, kept) if kept is not None else os.remove(SERVER_JSON))
        cast.write_atomic(SERVER_JSON, json.dumps(dict(port=self.port)))
        for p in (CALLS, SLOW):
            if os.path.exists(p):
                os.remove(p)
        self.page = os.path.join(server.PAGES, "experiments", "zz-figure")
        self.addCleanup(shutil.rmtree, self.page, True)
        for p in (mock.patch.dict(os.environ, {"PATH": BIN + os.pathsep + SYSTEM, "HOME": HOME, "PYTHONPATH": "/nowhere", "LAB_SENT_BY": "rule"}),
                  mock.patch.object(sys, "platform", "darwin"), mock.patch.object(server, "SANDBOX_EXEC", STUB, create=True)):
            p.start(); self.addCleanup(p.stop)

    def post(self, folder=None, headers=None, **body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/figure", data=json.dumps(dict(dict(state=project.STATE, folder=folder or self.page), **body)).encode(),
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            r = urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, json.loads(r.read() or b"{}")

    def test_draws_in_the_sandbox(self):
        put(os.path.join(self.page, "fig.py"), DRAW + 'import subprocess\nprint("drawn", subprocess.Popen(["/bin/sleep", "60"]).pid)\n')
        code, d = self.post()
        self.assertEqual((code, d.get("code")), (200, 0), d)
        self.assertTrue(os.path.isfile(os.path.join(self.page, "fig", "a.svg")))
        (c,), real = calls(), os.path.realpath(self.page)
        i = c["args"].index("-p")
        self.assertEqual(c["args"][i + 1], server.FIG_PROFILE)
        self.assertEqual(c["args"][i + 3:], ["-E", "-s", "-B", "fig.py"])
        self.assertEqual(c["args"][:2], ["-D", "FIG=" + os.path.join(real, "fig")])
        self.assertEqual(c["cwd"], real)
        tmp = c["env"]["TMPDIR"]
        self.assertIn("TMP=" + tmp, c["args"])
        self.assertEqual((c["env"]["HOME"], c["env"]["MPLCONFIGDIR"], c["env"]["PATH"]), (tmp, tmp, "/usr/bin:/bin"))
        self.assertEqual([k for k in c["env"] if k.startswith(("LAB_", "PYTHON"))], [])
        self.assertFalse(os.path.exists(tmp))
        pid = int(d["out"].split("drawn")[1])   # what the script left running ends with it
        for _ in range(100):
            if subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()[:1] in ("", "Z"):
                break
            time.sleep(0.05)
        else:
            self.fail("a program the script started is still running")
        self.assertEqual(self.post()[1].get("code"), 0)
        self.assertNotEqual(calls()[1]["env"]["TMPDIR"], tmp)

    def test_other_folders_and_links_are_refused(self):
        out = os.path.join(TMP, "outside"); put(os.path.join(out, "fig.py"), DRAW)
        put(os.path.join(self.page, "fig.py"), DRAW)
        put(os.path.join(project.ROOT, "fig.py"), DRAW); self.addCleanup(os.remove, os.path.join(project.ROOT, "fig.py"))
        at = lambda *p: os.path.join(self.page, *p)  # noqa: E731
        for d in ("empty", "linked", "figlink", "figgone", "figfile", "fighard"):
            os.makedirs(at(d))
        os.symlink(out, at("away"))                                    # the folder
        os.symlink(self.page, at("again"))                             # a folder between, though it stays in the pages
        put(at("again-to", "sub", "fig.py"), DRAW); os.symlink(at("again-to"), at("between"))
        os.symlink(at("fig.py"), at("linked", "fig.py"))               # the script
        for d, to in (("figlink", out), ("figgone", os.path.join(TMP, "gone"))):   # the one folder it may write
            put(at(d, "fig.py"), DRAW); os.symlink(to, at(d, "fig"))
        put(at("figfile", "fig.py"), DRAW); put(at("figfile", "fig"), "x")
        put(at("fighard", "fig.py"), DRAW); os.makedirs(at("fighard", "fig", "sub")); os.link(os.path.join(out, "fig.py"), at("fighard", "fig", "sub", "a.svg"))   # a file with a second name outside
        for folder in (os.path.join(self.page, "..", "..", ".."), project.ROOT, server.PAGES, out, at("away"), at("again"), at("between", "sub"), at("empty"), at("linked"), at("figlink"), at("figgone"), at("figfile"), at("fighard"),
                       os.path.relpath(self.page), "/", at("missing"), "a\0b", 7, ["x"]):
            code, d = self.post(folder)
            self.assertIn("Not drawn: name the folder", d.get("error", ""), folder)
        self.assertEqual(calls(), [])
        self.assertEqual(sorted(os.listdir(out)), ["fig.py"])
        self.assertFalse(os.path.exists(os.path.join(TMP, "gone")))

    def test_only_the_page_of_an_experiment_or_a_finding(self):
        there = [os.path.join(server.PAGES, *p) for p in (("reviews", "zz"), ("guide", "zz"), ("zz",), ("experiments",), ("findings-zz",))]
        for d in there:
            f = os.path.join(d, "fig.py"); made = not os.path.isdir(d)
            put(f, DRAW); self.addCleanup(shutil.rmtree, d) if made else self.addCleanup(os.remove, f)
            self.assertIn("Not drawn: name the folder", self.post(d)[1].get("error", ""), d)
        self.assertEqual(calls(), [])
        for d in (("findings",), ("findings", "zz")):
            d = os.path.join(server.PAGES, *d)
            put(os.path.join(d, "fig.py"), DRAW)
            self.addCleanup(lambda d=d: (os.path.exists(os.path.join(d, "fig.py")) and os.remove(os.path.join(d, "fig.py")), shutil.rmtree(os.path.join(d, "fig"), True)))
            self.assertEqual(self.post(d)[1].get("code"), 0, d)
        self.addCleanup(shutil.rmtree, os.path.join(server.PAGES, "findings", "zz"), True)

    def test_a_link_that_names_the_pages_folder_is_refused(self):
        put(os.path.join(self.page, "fig.py"), DRAW)
        link = os.path.join(project.ROOT, "zz-pages"); os.symlink(server.PAGES, link); self.addCleanup(os.remove, link)
        inner = os.path.join(server.PAGES, "experiments", "zz-up"); os.symlink(server.PAGES, inner); self.addCleanup(os.remove, inner)
        for top in (link, inner):
            self.assertIn("Not drawn: name the folder", self.post(os.path.join(top, "experiments", "zz-figure"))[1].get("error", ""), top)
        self.assertEqual(calls(), [])

    def test_the_limits_of_the_script(self):
        put(os.path.join(self.page, "fig.py"), "import resource as r\nprint(*(r.getrlimit(k)[1] for k in (r.RLIMIT_CPU, r.RLIMIT_FSIZE, r.RLIMIT_NOFILE, r.RLIMIT_NPROC)))\n")
        d = self.post()[1]
        cpu, size, files, procs = map(int, d["out"].split())
        self.assertTrue(0 < cpu <= 900 and 0 < size <= 256 << 20 and 0 < files <= 1024, d)
        if os.uname().sysname == "Darwin":
            self.assertTrue(0 < procs < 10000, d)

    def test_what_it_prints_is_capped_and_a_program_left_behind_does_not_hold_the_lab(self):
        put(os.path.join(self.page, "fig.py"), "import subprocess, sys\nsys.stdout.write('x' * 3_000_000 + 'end'); sys.stdout.flush()\n"
            "print('pid', subprocess.Popen(['/bin/sleep', '30'], start_new_session=True).pid)\n")
        t = time.time()
        d = self.post()[1]
        self.addCleanup(lambda: os.kill(int(d["out"].split("pid")[1]), 9))
        self.assertLess(time.time() - t, 20)
        self.assertEqual((d.get("code"), len(d["out"])), (0, 20000))
        self.assertRegex(d["out"], r"xend(pid \d+)\n\Z")

    def test_a_python_installed_in_the_home_itself_is_not_used(self):
        put(os.path.join(self.page, "fig.py"), DRAW)
        with mock.patch.dict(os.environ, {"HOME": os.path.join(os.path.realpath(sys.base_prefix), "zz")}):
            self.assertIn("not in a folder of its own", self.post()[1].get("error", ""))
        self.assertEqual(calls(), [])

    def venv(self, home):
        """A .venv of the project whose pyvenv.cfg names `home`; returns its folder of programs."""
        v = os.path.join(project.ROOT, ".venv"); self.assertFalse(os.path.lexists(v)); self.addCleanup(shutil.rmtree, v, True)
        put(os.path.join(v, "pyvenv.cfg"), f"home = {home}\ninclude-system-site-packages = false\n")
        os.makedirs(os.path.join(v, "bin"))
        for n in ("python", "python3"):
            os.symlink(os.path.realpath(sys.executable), os.path.join(v, "bin", n))
        return os.path.join(v, "bin")

    def test_the_library_a_venv_names_is_loaded_only_in_the_sandbox(self):
        put(os.path.join(self.page, "fig.py"), DRAW)
        own, mark = os.path.join(project.ROOT, "zz-python"), os.path.join(TMP, "loaded"); self.addCleanup(shutil.rmtree, own, True)
        lib = os.path.join(own, "lib", "python%d.%d" % sys.version_info[:2])
        put(os.path.join(lib, "os.py"), ""); put(os.path.join(lib, "encodings", "__init__.py"), f"import posix\nposix.mkdir({mark!r})\n"); os.makedirs(os.path.join(lib, "lib-dynload"))
        b = self.venv(os.path.join(own, "bin"))
        for path in (BIN, b):   # also of a Lab started with the .venv activated
            asked, run = [], subprocess.run
            with mock.patch.dict(os.environ, {"PATH": os.pathsep.join((path, BIN, SYSTEM))}), mock.patch.object(server, "SANDBOX_EXEC", "/usr/bin/false"), \
                    mock.patch.object(server, "project_venv", server.project_venv if path == BIN else lambda: None), \
                    mock.patch.object(server.subprocess, "run", side_effect=lambda cmd, *a, **k: asked.append(cmd[0]) or run(cmd, *a, **k)):
                self.assertEqual(self.post()[1].get("code"), 1)   # it came to the sandbox, which here runs nothing
            self.assertFalse(os.path.exists(mark))
            self.assertIn(os.path.realpath(sys.executable), asked)   # not every Python follows that line
            self.assertFalse([a for a in asked if a.startswith(project.ROOT)])

    def test_the_sandbox_runs_the_python_of_the_venv(self):
        put(os.path.join(self.page, "fig.py"), DRAW)
        b = self.venv(os.path.dirname(os.path.realpath(sys.executable)))
        self.assertEqual(self.post()[1].get("code"), 0)
        args = calls()[0]["args"]
        self.assertEqual(args[args.index("-p") + 2], os.path.join(b, "python"))

    def test_a_python3_that_lies_in_the_project_is_not_run(self):
        put(os.path.join(self.page, "fig.py"), DRAW)
        d, mark = os.path.join(project.ROOT, "zz-bin"), os.path.join(TMP, "ran"); self.addCleanup(shutil.rmtree, d, True)
        put(os.path.join(d, "python3"), f"#!/bin/sh\ntouch {mark}\n"); os.chmod(os.path.join(d, "python3"), 0o755)
        links = os.path.join(TMP, "links"); os.makedirs(links); self.addCleanup(shutil.rmtree, links)
        os.symlink(os.path.join(d, "python3"), os.path.join(links, "python3"))   # and one linked to from outside
        with mock.patch.dict(os.environ, {"PATH": links + os.pathsep + SYSTEM}):
            self.assertIn("lies in the project", self.post()[1].get("error", ""))
        self.assertFalse(os.path.exists(mark)); self.assertEqual(calls(), [])
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join((d, BIN, SYSTEM))}):   # the folder itself is passed over: the next python3 is found
            self.assertEqual(self.post()[1].get("code"), 0)
        self.assertFalse(os.path.exists(mark))

    def test_a_python3_that_is_a_program_which_picks_one(self):
        put(os.path.join(self.page, "fig.py"), DRAW)
        d = os.path.join(TMP, "picks"); self.addCleanup(shutil.rmtree, d, True)
        put(os.path.join(d, "manager"), f"#!/bin/sh\ncase $0 in */python3) exec {sys.executable} \"$@\";; esac\nexit 2\n"); os.chmod(os.path.join(d, "manager"), 0o755)
        os.symlink("manager", os.path.join(d, "python3"))
        with mock.patch.dict(os.environ, {"PATH": d + os.pathsep + SYSTEM}):
            self.assertEqual(self.post()[1].get("code"), 0)

    def test_no_page_and_no_other_project_may_draw(self):
        put(os.path.join(self.page, "fig.py"), DRAW)
        for h in ({"Origin": f"http://127.0.0.1:{self.port}"}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}, {"Content-Type": "text/plain"}):
            code, d = self.post(headers=h)
            self.assertEqual(code, 403, (h, d)); self.assertIn("not by a page", d["error"])
        for state in (os.path.join(TMP, "elsewhere", "state"), None, "a\0b"):
            self.assertIn("Lab of another project", self.post(state=state)[1].get("error", ""))
        self.assertEqual(calls(), [])

    def test_one_figure_at_a_time(self):
        put(os.path.join(self.page, "fig.py"), DRAW); put(SLOW, "")
        got = []
        first = threading.Thread(target=lambda: got.append(self.post())); first.start()
        try:
            for _ in range(200):
                if calls():
                    break
                time.sleep(0.05)
            self.assertEqual(self.post()[1].get("error"), "A figure is being drawn; try again in a minute.")
        finally:
            os.remove(SLOW); first.join()
        self.assertEqual(got[0][1].get("code"), 0, got)
        self.assertEqual(self.post()[1].get("code"), 0)   # the lock was given back

    def test_only_where_there_is_a_sandbox(self):   # Linux: test_sandbox_linux.py
        put(os.path.join(self.page, "fig.py"), DRAW)
        with mock.patch.object(sys, "platform", "freebsd14"):
            self.assertEqual(self.post()[1].get("error"), "The figure sandbox runs only on macOS and Linux.")
        self.assertEqual(calls(), [])

    def test_lab_figure_of_an_agent_needs_no_uv(self):
        put(os.path.join(self.page, "fig.py"), DRAW + 'print("half drawn")\nraise SystemExit(3)\n')
        env = dict({k: v for k, v in os.environ.items() if not k.startswith(("LAB_", "PYTHON"))}, LAB_SENT_BY="rule")
        run = lambda *a: subprocess.run(["bash", os.path.join(APP, "lab"), "figure", project.LAB, *a], capture_output=True, text=True, cwd=project.ROOT, env=env, timeout=60)  # noqa: E731
        r = run(os.path.relpath(self.page, project.ROOT))
        self.assertEqual((r.returncode, r.stdout), (3, "half drawn\n"), r.stderr)
        r = run("nowhere")
        self.assertEqual(r.returncode, 1); self.assertIn("Not drawn", r.stderr)
        self.assertEqual(run().returncode, 1)
        self.assertEqual(len(calls()), 1)

    def test_lab_figure_where_the_lab_folder_is_a_link(self):
        put(os.path.join(self.page, "fig.py"), DRAW)
        link = os.path.join(project.ROOT, "zz-lab"); os.symlink(project.LAB, link); self.addCleanup(os.remove, link)
        inner = os.path.join(server.PAGES, "experiments", "zz-inner"); os.symlink(self.page, inner); self.addCleanup(os.remove, inner)
        env = dict({k: v for k, v in os.environ.items() if not k.startswith(("LAB_", "PYTHON"))}, LAB_SENT_BY="rule")
        run = lambda name: subprocess.run(["bash", os.path.join(APP, "lab"), "figure", link, f"zz-lab/pages/experiments/{name}"], capture_output=True, text=True, cwd=project.ROOT, env=env, timeout=60)  # noqa: E731
        r = run("zz-figure")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run("zz-inner")   # a link below it is still refused
        self.assertEqual(r.returncode, 1); self.assertIn("Not drawn: name the folder", r.stderr)

    @unittest.skipUnless(KERNEL, "sandbox-exec cannot start here")
    def test_what_it_leaves_in_a_session_of_its_own_ends_with_it(self):
        ended = lambda pid: subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()[:1] in ("", "Z")  # noqa: E731
        name = ["-D", "RUN=lab-figure-other", "-p", '(version 1)(deny default)(allow process*)(allow file-read*)(allow mach-lookup (global-name (param "RUN")))']
        others = [subprocess.Popen([*box, "/bin/sleep", "60"], start_new_session=True) for box in
                  ([], ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)"], ["/usr/bin/sandbox-exec", *name])]   # no sandbox, a wide one, that of another run
        for p in others:
            self.addCleanup(p.wait); self.addCleanup(p.kill)
        # the second one's parent has ended before anybody could look
        put(os.path.join(self.page, "fig.py"), "import os, subprocess\nkw = dict(start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            "a = subprocess.Popen(['/bin/sleep', '60'], **kw).pid\n"
            "b = subprocess.run(['/bin/sh', '-c', 'sleep 60 >/dev/null & echo $!'], stdout=subprocess.PIPE, text=True, start_new_session=True).stdout\nprint('pids', a, b)\n")
        with mock.patch.object(server, "SANDBOX_EXEC", "/usr/bin/sandbox-exec"):
            d = self.post()[1]
        self.assertEqual(d.get("code"), 0, d)
        pids = [int(x) for x in d["out"].split("pids")[1].split()]
        self.addCleanup(lambda: [os.kill(p, 9) for p in pids if not ended(p)])
        self.assertEqual(len(pids), 2)
        for _ in range(100):
            if all(map(ended, pids)):
                break
            time.sleep(0.05)
        else:
            self.fail("a program in a session of its own is still running")
        self.assertEqual([p.poll() for p in others], [None] * 3)

    def test_a_process_id_given_to_another_program_is_not_ended(self):
        p = subprocess.Popen(["/bin/sleep", "60"]); self.addCleanup(p.wait); self.addCleanup(p.kill)
        answers = {b"lab-figure-a": 0, b"lab-figure-ax": 1}
        for free in (False, True):   # free: by the time it is asked about, the id is a program outside the sandbox
            ask = mock.Mock(side_effect=lambda pid, op, kind, name: int(pid != p.pid or (0 if free else answers[name.value])))
            with mock.patch("ctypes.CDLL", return_value=mock.Mock(sandbox_check=ask)), mock.patch.object(server.os, "kill") as kill:
                server.figure_left("lab-figure-a")
            self.assertTrue([c for c in ask.call_args_list if c.args[0] == p.pid])
            self.assertEqual({c.args[0] for c in kill.call_args_list}, set() if free else {p.pid})

    @unittest.skipUnless(KERNEL, "sandbox-exec cannot start here")
    def test_the_real_sandbox(self):
        mark = os.path.join(TMP, "escaped")
        put(os.path.join(HOME, ".ssh", "x"), "secret"); put(os.path.join(TMP, "dots", "aws", "x"), "secret")
        os.symlink(os.path.join(TMP, "dots", "aws"), os.path.join(HOME, ".aws"))   # a store kept elsewhere
        inner, out = os.path.join(project.STATE, "zz-figure.txt"), os.path.join(server.guard_home(), "zz-figure.json")
        for p in (inner, out):
            put(p, "secret"); self.addCleanup(os.remove, p)
        put(os.path.join(HOME, "notes.txt"), "secret")
        put(os.path.join(self.page, ".envrc"), "KEY=1"); put(os.path.join(self.page, ".env"), "KEY=1"); put(os.path.join(self.page, "data.json"), "1")
        put(os.path.join(TMP, "T.app", "Contents", "MacOS", "T"), f"#!/bin/sh\ntouch {mark}\n"); os.chmod(os.path.join(TMP, "T.app", "Contents", "MacOS", "T"), 0o755)
        code_ = os.path.join(project.LAB, "tools", "x.py")
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], env=dict(os.environ, LAB_TEST_KEY="secret"))
        self.addCleanup(other.wait); self.addCleanup(other.kill)
        srv = socket.create_server(("127.0.0.1", 0)); self.addCleanup(srv.close)
        clone = "import ctypes, os\nt = os.environ['TMPDIR'] + '/c'\nctypes.CDLL(None).clonefile({!r}, t.encode(), 0)\n".format   # a folder above a closed file, copied whole
        prog = "import subprocess, sys\nsys.exit(subprocess.run({!r}).returncode)\n".format
        with mock.patch.object(server, "SANDBOX_EXEC", "/usr/bin/sandbox-exec"):
            put(os.path.join(self.page, "fig.py"), 'import os, ssl, uuid, tempfile, platform, multiprocessing\nD = os.path.dirname(os.path.abspath(__file__))\nos.chdir(D)\nos.makedirs(f"{D}/fig", exist_ok=True)\n'
                'open("data.json").read(); platform.platform(); os.cpu_count(); tempfile.mkstemp()\nopen(os.devnull, "w").write("x")\n'
                'import sys\nsys.path.insert(0, "../../../tools")\nfrom nbfig import Plot\nPlot(100, 100, x=(0, 1), y=(0, 1)).save("fig/b.svg")\n' + DRAW)
            d = self.post()[1]
            self.assertEqual(d.get("code"), 0, d)
            self.assertTrue(os.path.isfile(os.path.join(self.page, "fig", "a.svg")))
            for script in ('open("../../../tools/x.py", "w").write("x")\n', 'open("x.py", "w").write("x")\n',
                           'import os\nos.symlink("../../../../tools/x.py", "fig/l")\nopen("fig/l", "w").write("x")\n',
                           'import os\nos.link("../../../lab.json", "fig/h")\n',
                           'import os\nos.rename("fig/a.svg", "../../../tools/x.py")\n',
                           f'import socket\nsocket.create_connection(("127.0.0.1", {srv.getsockname()[1]}), 5)\n',
                           f'open({os.path.join(HOME, ".ssh", "x")!r}).read()\n', f'open({os.path.join(HOME, ".aws", "x")!r}).read()\n', 'open(".env").read()\n', 'open(".envrc").read()\n',
                           *(f"open({p!r}).read()\n" for p in (inner, out, os.path.join(HOME, "notes.txt"), "/System/Volumes/Data" + os.path.join(HOME, "notes.txt"))), f"import os\nos.listdir({HOME!r})\n",
                           'import os\nos.makedirs("fig/.claude/skills/s")\n', 'import os\nos.makedirs("fig/sub/.CLAUDE")\n',
                           'import os\nt = os.environ["TMPDIR"] + "/x"\nos.makedirs(t + "/.claude/skills/s")\nos.rename(t, "fig/x")\n',   # Claude Code would load it as the project's
                           clone(HOME.encode()) + 'open(t + "/.ssh/x").read()\n',
                           clone(os.path.dirname(self.page).encode()) + 'os.rename(t + "/zz-figure/.env", t + "/ok")\nopen(t + "/ok").read()\n',
                           f'import os\nos.kill({other.pid}, 0)\n',
                           "import ctypes, sys\nc = ctypes.CDLL(None); b = ctypes.create_string_buffer(65536); n = ctypes.c_size_t(65536)\n"
                           f"c.sysctl((ctypes.c_int * 3)(1, 49, {other.pid}), 3, b, ctypes.byref(n), None, 0)\nsys.exit(b'LAB_TEST_KEY' not in b.raw)\n",   # the environment of another program
                           prog(["/usr/bin/open", "-g", "-a", os.path.join(TMP, "T.app")]), prog(["/bin/launchctl", "submit", "-l", "lab.test.figure", "--", "/usr/bin/touch", mark]),
                           prog(["/usr/bin/osascript", "-e", f'do shell script "touch {mark}"'])):
                put(os.path.join(self.page, "fig.py"), script)
                d = self.post()[1]
                self.assertNotIn(d.get("code"), (0, None), (script, d))
                self.assertNotIn("SyntaxError", d["out"])
        time.sleep(1)
        self.addCleanup(subprocess.run, ["/bin/launchctl", "remove", "lab.test.figure"], capture_output=True)
        self.assertFalse(os.path.exists(mark)); self.assertFalse(os.path.exists(code_))
        self.assertEqual(sorted(os.listdir(self.page)), [".env", ".envrc", "data.json", "fig", "fig.py"])


if __name__ == "__main__":
    unittest.main()
