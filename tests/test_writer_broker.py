"""Tests of write.py called by an agent of the Lab: it asks the running Lab, which runs the Writer as its own child,
with the person's sign-in; from a terminal write.py runs the Writer itself.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

A small script named `codex` stands in for the command line, on the server's PATH only. It writes down how it was
called and what its environment says of the Lab, and answers "Draft text.".
"""
import atexit
import http.client
import json
import os
import shutil
import socket
import stat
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
TMP = tempfile.mkdtemp(prefix="lab-test-writer-")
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

WRITE = os.path.join(APP, "tools", "write.py")
BIN, CALLS, SLOW = os.path.join(TMP, "bin"), os.path.join(TMP, "calls.jsonl"), os.path.join(TMP, "slow")
SERVER_JSON = os.path.join(project.STATE, "server.json")
SOURCES = os.path.join(project.LAB, "state", "writer_sources.json")
STUB = f"""#!{sys.executable}
import json, os, sys, time
args = sys.argv[1:]
if args[:2] == ["login", "status"]:
    sys.exit(0)
if os.path.exists({SLOW!r}):
    time.sleep(3)
with open({CALLS!r}, "a") as f:
    f.write(json.dumps(dict(args=args, direct=os.environ.get("LAB_WRITE_DIRECT"), sent_by=os.environ.get("LAB_SENT_BY"))) + "\\n")
open(args[args.index("-o") + 1], "w").write("Draft text.")
"""
NO_CODEX = "/usr/bin" + os.pathsep + "/bin"


def calls():
    return [json.loads(ln) for ln in open(CALLS, encoding="utf-8")] if os.path.exists(CALLS) else []


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def env(path, **more):
    """The environment of a caller: none of the Lab's agent variables of whoever runs the tests, and a home of its own,
    so that no settings file of the developer is read."""
    os.makedirs(os.path.join(TMP, "home"), exist_ok=True)
    return dict({k: v for k, v in os.environ.items() if not k.startswith("LAB_")}, LAB_DIR=project.LAB, PATH=path, HOME=os.path.join(TMP, "home"), **more)


class Broker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)   # a free port, never the owner's
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        kept = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in (SERVER_JSON, SOURCES, cast.log_path("writer"), cast.REGISTRY)}   # the Lab is shared with the other tests
        self.addCleanup(lambda: [cast.write_atomic(p, t) if t is not None else os.path.exists(p) and os.remove(p) for p, t in kept.items()])
        shutil.rmtree(BIN, ignore_errors=True); os.makedirs(BIN)
        p = os.path.join(BIN, "codex")
        with open(p, "w", encoding="utf-8") as f:
            f.write(STUB)
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        for p in (CALLS, SLOW):
            if os.path.exists(p):
                os.remove(p)
        cast.write_atomic(SERVER_JSON, json.dumps(dict(port=self.port)))
        path = mock.patch.dict(os.environ, {"PATH": BIN + os.pathsep + NO_CODEX, "LAB_DIR": project.LAB}); path.start(); self.addCleanup(path.stop)   # the server's PATH: the stand-in
        cast._CODEX.update(t=0, problem=None); self.addCleanup(cast._CODEX.update, t=0, problem=None)

    def post(self, body, headers=None, path="/api/writer"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(dict(dict(state=project.STATE), **body)).encode(), headers={"Content-Type": "application/json", **(headers or {})})
        try:
            r = urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, json.loads(r.read() or b"{}")

    def test_agent_writes_through_the_lab(self):
        out = os.path.join(project.ROOT, "drafts", "broker.md")
        self.addCleanup(lambda: os.path.exists(out) and os.remove(out))
        r = subprocess.run([sys.executable, WRITE, "--by", "chatgpt", "--quiet", "Write a sentence.", "--out", out], capture_output=True, text=True, cwd=project.ROOT,
                           env=env(NO_CODEX, LAB_SENT_BY="archmage", LAB_TURN="t1"), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(open(out, encoding="utf-8").read().strip(), "Draft text.")
        self.assertEqual([(c["direct"], c["sent_by"]) for c in calls()], [("1", "archmage")])
        self.assertIn(os.path.realpath(out), json.load(open(SOURCES, encoding="utf-8")))
        rec = [json.loads(ln) for ln in open(cast.log_path("writer"), encoding="utf-8")][-1]
        self.assertEqual((rec.get("sent_by"), rec.get("turn")), ("archmage", "t1"))

    def test_child_keeps_the_path_check(self):
        code, d = self.post(dict(task="Write.", src=["../outside.md"], by="chatgpt", quiet=True))
        self.assertEqual((code, d.get("code")), (200, 1), d)
        self.assertIn("lies outside the project", d["err"])
        self.assertEqual(calls(), [])

    def test_task_stays_text(self):
        code, d = self.post(dict(task="Write. --by opus", by="chatgpt", quiet=True))
        self.assertEqual((code, d.get("code")), (200, 0), d)
        self.assertEqual(d["out"].strip(), "Draft text.")
        self.assertIn("--by opus", calls()[-1]["args"][-1])   # the prompt holds it, and codex wrote

    def test_no_page_may_ask(self):
        for h in ({"Origin": f"http://127.0.0.1:{self.port}"}, {"Sec-Fetch-Site": "same-origin"}):
            code, d = self.post(dict(task="Write.", by="chatgpt", quiet=True), h)
            self.assertEqual(code, 403, h)
        self.assertEqual(calls(), [])

    def test_fields_are_checked(self):
        for body in (dict(task="Write.", effort="max"), dict(task="Write.", src="x"), dict(task="Write.", src=["-x"]), dict(task="Write.", origin={"PATH": "/tmp"}),
                     dict(task=""), dict(task="Write.", words=True), dict(task="Write.", origin={"LAB_TURN": "a;b"})):
            code, d = self.post(dict(body, by="chatgpt", quiet=True))
            self.assertIn("Not written", d.get("error", ""), body)
        self.assertEqual(calls(), [])

    def test_only_the_writer_of_the_project_writes(self):
        code, d = self.post(dict(task="Write.", by="opus", quiet=True))   # the project's Writer is on ChatGPT
        self.assertIn("Not written", d.get("error", ""))
        code, d = self.post(dict(task="Write.", quiet=True))
        self.assertEqual((code, d.get("code")), (200, 0), d)
        self.assertEqual(len(calls()), 1)

    def test_another_project_is_refused(self):
        code, d = self.post(dict(task="Write.", by="chatgpt", quiet=True, state=os.path.join(TMP, "elsewhere", "state")))
        self.assertIn("Lab of another project", d.get("error", ""))
        self.assertEqual(calls(), [])

    def test_only_json_is_taken(self):
        for ctype in ("text/plain", "application/x-www-form-urlencoded", None):   # http.client, unlike urllib, sends no type of its own
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
            c.request("POST", "/api/writer", body=json.dumps(dict(task="Write.", by="chatgpt", quiet=True, state=project.STATE)), headers={"Content-Type": ctype} if ctype else {})
            r = c.getresponse(); d = json.loads(r.read() or b"{}"); c.close()
            self.assertEqual(r.status, 403, ctype)
            self.assertIn("not by a page", d.get("error", ""), ctype)
        self.assertEqual(calls(), [])

    def test_a_secret_is_not_a_source(self):
        user = os.path.join(TMP, "user-settings.json")
        with open(user, "w", encoding="utf-8") as f:
            json.dump(dict(permissions=dict(deny=["Read(example-notes/**)", "Read(*.key)"])), f)
        p = mock.patch.object(server.castlib, "USER_SETTINGS", user); p.start(); self.addCleanup(p.stop)
        own = os.path.join(project.ROOT, ".claude", "settings.json")
        self.assertFalse(os.path.exists(own))
        os.makedirs(os.path.dirname(own), exist_ok=True)
        with open(own, "w", encoding="utf-8") as f:
            json.dump(dict(permissions=dict(deny=["Read(/example-data/**)"])), f)
        self.addCleanup(os.remove, own)
        for src in (".env", "sub/.ENV.local", "example-notes/a.md", "sub/example-notes/a.md", "sub/example.key", "example-data/c.csv", "./example-data/x/../d.csv"):
            code, d = self.post(dict(task="Write.", src=[src], quiet=True))
            self.assertEqual((code, d.get("code")), (200, 1), (src, d))
            self.assertIn("deny rule", d["err"], src)
        self.assertEqual(calls(), [])
        code, d = self.post(dict(task="Write.", src=["drafts/example.md"], quiet=True))
        self.assertEqual(d.get("code"), 0, d)

    def test_a_rule_with_braces_or_a_set_and_a_folder_are_refused(self):
        user = os.path.join(TMP, "user-settings.json")
        with open(user, "w", encoding="utf-8") as f:
            json.dump(dict(permissions=dict(deny=["Read(*.{pem,example})", "Read(*.{zz,{key,crt}})", "Read(example-keys/[k]ey.txt)", "Read(example-b/[!a]x.txt)", "Read(example-c/[a-c]x.txt)"])), f)
        p = mock.patch.object(server.castlib, "USER_SETTINGS", user); p.start(); self.addCleanup(p.stop)
        for src in ("a.pem", "sub/b.EXAMPLE", "a.key", "sub/b.crt", "example-keys/key.txt", "example-b/bx.txt", "example-c/bx.txt"):
            code, d = self.post(dict(task="Write.", src=[src], quiet=True))
            self.assertEqual((code, d.get("code")), (200, 1), (src, d))
            self.assertIn("deny rule", d["err"], src)
        folder = os.path.join(project.ROOT, "example-folder")
        os.makedirs(folder); self.addCleanup(shutil.rmtree, folder)
        open(os.path.join(folder, "a.pem"), "w").close()
        code, d = self.post(dict(task="Write.", src=["example-folder"], quiet=True))
        self.assertEqual((code, d.get("code")), (200, 1), d)
        self.assertIn("a folder", d["err"])
        self.assertEqual(calls(), [])
        for src in ("a.txt", "example-keys/kex.txt", "example-b/ax.txt", "example-c/dx.txt", "example-folder/b.md"):   # what the rules do not name still goes
            code, d = self.post(dict(task="Write.", src=[src], quiet=True))
            self.assertEqual(d.get("code"), 0, (src, d))

    def test_the_writer_on_claude_reads_under_the_deny_rules(self):
        with mock.patch.dict(os.environ, {"LAB_WRITER_DENY": json.dumps(["Read(//example/**)"])}), mock.patch.object(server.subprocess, "run", side_effect=OSError("stop")) as run:
            self.assertRaises(OSError, server.writer_post, dict(task="Write.", state=project.STATE))
        self.assertEqual(json.loads(run.call_args.kwargs["env"]["LAB_WRITER_DENY"]), [])   # the Lab's own reading, not the caller's
        seen = []

        def run(cmd, **kw):
            f = cmd[cmd.index("--settings") + 1]   # a file of the owner's own: every account sees a command line
            seen.append((stat.S_IMODE(os.stat(os.path.dirname(f)).st_mode), stat.S_IMODE(os.stat(f).st_mode), json.load(open(f)))); raise OSError("stop")
        with mock.patch.object(cast.subprocess, "run", run):
            cast.claude_json("p", read=True, deny=["Read(//example/**)"])
        self.assertEqual((seen[0][0] & 0o077, seen[0][1] & 0o077), (0, 0))   # the folder and the file
        self.assertEqual(seen[0][2]["permissions"], dict(deny=["Read(//example/**)"]))

    def test_only_the_row_of_this_connection_counts(self):
        table = os.path.join(TMP, "tcp-rows")
        row = "   0: {} 0100007F:1F40 {} 00000000:00000000 00:00000000 00000000  {}        0 4242 1 0 20 4 30 10 -1\n"
        me, lab = ("127.0.0.1", 0x9C40), ("127.0.0.1", 0x1F40)
        with mock.patch.object(server, "NET_TCP", (table,)):
            # the owner's row of the same two ports on another address, or one that has ended, is another connection
            for local, st in (("0200007F:9C40", "01"), ("0100007F:9C40", "06")):
                with open(table, "w") as f:
                    f.write("  sl  local_address rem_address   st\n" + row.format(local, st, os.getuid()) + row.format("0100007F:9C40", "01", os.getuid() + 1))
                self.assertFalse(server.peer_same_user(me, lab), (local, st))
            # this connection's row: established, or closed on the client's side after its request; also from another loopback address
            for client, local, st in ((me, "0100007F:9C40", "01"), (me, "0100007F:9C40", "04"), (me, "0100007F:9C40", "05"), (("127.0.0.2", 0x9C40), "0200007F:9C40", "01")):
                with open(table, "w") as f:
                    f.write("  sl  local_address rem_address   st\n" + row.format(local, st, os.getuid()))
                self.assertTrue(server.peer_same_user(client, lab), (client, st))
                self.assertTrue(server.peer_row(row.format(local, st, os.getuid()).split(), client, lab))   # what peer_pid looks for too
                with open(table, "w") as f:
                    f.write("  sl  local_address rem_address   st\n" + row.format(local, st, os.getuid() + 1))
                self.assertFalse(server.peer_same_user(client, lab), (client, st))
            # a client that closed its socket right after sending: its row is left with no owner, and that is refused
            with open(table, "w") as f:
                f.write("  sl  local_address rem_address   st\n" + row.format("0100007F:9C40", "05", os.getuid()).replace(" 4242 ", " 0 "))
            with mock.patch.object(server, "OWN", server.OWN + (TMP,)):   # peer_pid reads its table only where the Lab reads
                self.assertEqual(server.peer_pid(me, lab), -1)
            handler = mock.Mock(client_address=me, server=mock.Mock(server_address=lab), headers={"Sec-Fetch-Site": "same-origin"})
            with mock.patch.object(server, "OWN", server.OWN + (TMP,)), mock.patch.object(sys, "platform", "linux"), mock.patch.object(server, "token_take", return_value=("x", time.time())):
                self.assertIn("closed its connection", server.approve_refusal(handler, "x", "t") or "")
        six = "   0: 0000000000000000FFFF00000200007F:9C40 0000000000000000FFFF00000100007F:1F40 01 00000000:00000000 00:00000000 00000000  0 0 4242 1"
        self.assertTrue(server.peer_row(six.split(), ("127.0.0.2", 0x9C40), lab))   # the same in tcp6

    def test_writer_calls_have_a_limit(self):
        open(SLOW, "w").close()
        real = project.config
        limit = mock.patch.object(project, "config", lambda: dict(real(), run_limit=1)); limit.start(); self.addCleanup(limit.stop)
        first = threading.Thread(target=self.post, args=(dict(task="Write.", by="chatgpt", quiet=True),)); first.start()
        for _ in range(100):
            if server.WRITERS["n"]:
                break
            time.sleep(0.05)
        code, d = self.post(dict(task="Write.", by="chatgpt", quiet=True))
        first.join()
        self.assertIn("1 Writer calls are going at once", d.get("error", ""))
        self.assertEqual(len(calls()), 1)

    def test_no_lab_no_writer(self):
        cast.write_atomic(SERVER_JSON, json.dumps(dict(port=free_port())))
        r = subprocess.run([sys.executable, WRITE, "--by", "chatgpt", "--quiet", "Write."], capture_output=True, text=True, cwd=project.ROOT,
                           env=env(BIN + os.pathsep + NO_CODEX, LAB_SENT_BY="archmage"), timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("This tool asks through the running Lab", r.stderr)
        self.assertIn("tell the owner", r.stderr); self.assertNotIn("lab serve", r.stderr)   # an agent cannot start it
        self.assertEqual(calls(), [])

    def test_terminal_runs_the_writer_itself(self):
        r = subprocess.run([sys.executable, WRITE, "--by", "chatgpt", "--quiet", "Write."], capture_output=True, text=True, cwd=project.ROOT,
                           env=env(BIN + os.pathsep + NO_CODEX), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Draft text.", r.stdout)
        self.assertEqual([(c["direct"], c["sent_by"]) for c in calls()], [(None, None)])

    def test_other_account_is_refused(self):
        table = os.path.join(TMP, "tcp")

        def ask(uid, path="/api/writer"):
            here = free_port()
            with open(table, "w") as f:
                f.write("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
                        f"   0: 0100007F:{here:04X} 0100007F:{self.port:04X} 01 00000000:00000000 00:00000000 00000000  {uid}        0 4242 1 0 20 4 30 10 -1\n")
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30, source_address=("127.0.0.1", here))
            c.request("POST", path, body=json.dumps(dict(task="")), headers={"Content-Type": "application/json"})
            r = c.getresponse(); d = json.loads(r.read() or b"{}"); c.close()
            return r.status, d
        with mock.patch.object(server, "NET_TCP", (table,)), mock.patch.object(sys, "platform", "linux"):
            code, d = ask(os.getuid() + 1)
            self.assertEqual(code, 403, d); self.assertIn("another account", d["error"])
            code, d = ask(os.getuid() + 1, "/api/pagecheck")
            self.assertEqual(code, 403, d); self.assertIn("another account", d["error"])
            code, d = ask(os.getuid())
            self.assertEqual(code, 200, d); self.assertIn("Not written", d["error"])   # the gate passed; the empty task is refused next
        self.assertEqual(calls(), [])

    def broken_page(self):
        page = os.path.join(server.PAGES, "findings", "zz-pagecheck.md")
        os.makedirs(os.path.dirname(page), exist_ok=True)
        self.addCleanup(os.remove, page)
        with open(page, "w", encoding="utf-8") as f:
            f.write("# z\n\n[a](missing-pagecheck.md)\n")

    def test_page_check_through_the_lab(self):
        self.broken_page()
        code, d = self.post({}, path="/api/pagecheck")
        self.assertEqual((code, d.get("code")), (200, 1), d)
        self.assertIn("BROKEN LINK in findings/zz-pagecheck.md", d["out"])

    def test_agent_lab_check_needs_no_uv(self):
        self.broken_page()
        py = os.path.join(TMP, "py")   # a python3 and no uv: the system Python an agent's sandbox has
        os.makedirs(py, exist_ok=True)
        if not os.path.exists(os.path.join(py, "python3")):
            os.symlink(sys.executable, os.path.join(py, "python3"))
        r = subprocess.run(["bash", os.path.join(APP, "lab"), "check", project.LAB], capture_output=True, text=True, cwd=project.ROOT,
                           env=env(py + os.pathsep + NO_CODEX, LAB_SENT_BY="rule"), timeout=660)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("BROKEN LINK in findings/zz-pagecheck.md", r.stdout)
        with open(os.path.join(py, "uv"), "w") as f:   # a uv that only says it ran, whatever uv this machine has
            f.write("#!/bin/sh\nexit 3\n")
        os.chmod(os.path.join(py, "uv"), 0o755)
        self.addCleanup(os.remove, os.path.join(py, "uv"))
        r = subprocess.run(["bash", os.path.join(APP, "lab"), "check", project.LAB], capture_output=True, text=True, cwd=project.ROOT, env=env(py + os.pathsep + NO_CODEX), timeout=60)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)   # from a terminal the script still goes through uv
        self.assertNotIn("BROKEN LINK", r.stdout)

    def test_one_page_check_at_a_time(self):
        real, going, done = subprocess.run, threading.Event(), threading.Event()

        def slow(cmd, *a, **k):
            if "check" not in cmd:
                return real(cmd, *a, **k)
            going.set(); done.wait(30)
            return subprocess.CompletedProcess(cmd, 0, "0 problems\n", "")
        with mock.patch.object(server.subprocess, "run", slow):
            first = threading.Thread(target=self.post, args=({},), kwargs=dict(path="/api/pagecheck")); first.start()
            self.assertTrue(going.wait(30))
            code, d = self.post({}, path="/api/pagecheck")
            done.set(); first.join()
        self.assertEqual(d.get("error"), "A page check is running; try again in a minute.")

    def test_page_check_of_another_project_or_not_json_is_refused(self):
        code, d = self.post(dict(state=os.path.join(TMP, "elsewhere", "state")), path="/api/pagecheck")
        self.assertIn("Lab of another project", d.get("error", ""))
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/pagecheck", data=json.dumps(dict(state=project.STATE)).encode(), headers={"Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=60)
        self.assertEqual(e.exception.code, 403)

    def test_a_link_out_of_the_pages_is_broken(self):
        self.assertTrue(os.path.exists("/etc/hosts"))
        self.assertFalse(server.link_ok("index.md", "%2e%2e/" * 15 + "etc/hosts"))   # whether a file outside is there is not told
        self.assertFalse(server.link_ok("index.md", "../" * 15 + "etc/hosts"))
        self.assertTrue(server.link_ok("index.md", "index.md"))
        self.assertTrue(server.link_ok("index.md", "assets/app.js"))   # a file that comes with the app
        code = os.path.join(project.LAB, "app")   # named as the app's own folder, linked to the pages' assets: no way into the app's code
        self.assertFalse(os.path.lexists(code))
        os.symlink(os.path.join(server.PAGES, "assets"), code); self.addCleanup(os.remove, code)
        self.assertTrue(os.path.exists(os.path.join(server.APP, "app", "guard.py")))
        self.assertFalse(server.link_ok("index.md", "../app/guard.py"))

    def test_no_page_may_check(self):
        for h in ({"Origin": f"http://127.0.0.1:{self.port}"}, {"Sec-Fetch-Site": "same-origin"}):
            code, d = self.post({}, h, path="/api/pagecheck")
            self.assertEqual(code, 403, (h, d))


if __name__ == "__main__":
    unittest.main()
