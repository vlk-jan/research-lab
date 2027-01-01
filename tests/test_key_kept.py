"""Tests that the MetaCentrum key, taken out of the server's environment at its start, reaches no program the server
starts (the project's Python, git, an experiment's command, ssh, ps, ImageMagick, pdftoppm, a reviewer on ChatGPT)
and reaches Codex on MetaCentrum only: the Writer, a reviewer, the Herald, the briefing and the second derivation.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # also when run alone as tests.test_key_kept
from test_judge_first import APP, NAME, PAGE, PROJECT, Base, X, judge, ready, rules

import cast  # noqa: E402
import test_second_model as second  # noqa: E402

sys.path.insert(0, os.path.join(APP, "app"))
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

GIT = shutil.which("git")


def read(path):
    with open(path) as f:
        return f.read()


def stand_in(path, then=""):
    """A program that notes whether it saw the key, then (optionally) does what the real one does."""
    with open(path, "w") as f:
        f.write(f'#!/bin/sh\necho "{os.path.basename(path)} ${{METACENTRUM_API_KEY:-none}}" >> "$SEEN"\n{then}\n')
    os.chmod(path, 0o755)


def start(test):
    """The key in the environment the server starts from, taken out by its start (server.serve, stopped before it
    listens); the environment and cast.KEY are given back after the test."""
    p = mock.patch.dict(os.environ, {"METACENTRUM_API_KEY": "k"}); p.start(); test.addCleanup(p.stop)
    k = mock.patch.object(cast, "KEY", None); k.start(); test.addCleanup(k.stop)
    with mock.patch.object(server, "ThreadingHTTPServer", side_effect=OSError("not listening in a test")), test.assertRaises(OSError):
        server.serve(1)
    test.assertFalse("METACENTRUM_API_KEY" in os.environ or cast.KEY != "k")   # assertNotIn would print the environment


class KeyKept(Base):
    def setUp(self):
        super().setUp()
        d = tempfile.mkdtemp(prefix="lab-test-key-")
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, "bin"))
        stand_in(os.path.join(d, "bin", "git"), f'exec "{GIT}" "$@"')
        stand_in(os.path.join(d, "run"))
        venv = os.path.join(PROJECT, ".venv")
        self.addCleanup(shutil.rmtree, venv, True)
        os.makedirs(os.path.join(venv, "bin"))
        stand_in(os.path.join(d, "python"), "echo '{\"python\": \"3\", \"packages\": {}}'")
        os.symlink(os.path.join(d, "python"), os.path.join(venv, "bin", "python"))   # an interpreter outside the project, as venv links it
        open(os.path.join(PROJECT, "run.py"), "w").close()   # the script of the Setup, whose package versions are read
        self.addCleanup(os.remove, os.path.join(PROJECT, "run.py"))
        self.seen, self.run = os.path.join(d, "seen"), os.path.join(d, "run")
        # no real claude on PATH; git is the stand-in
        p = mock.patch.dict(os.environ, {"PATH": os.path.join(d, "bin") + ":/usr/bin:/bin", "SEEN": self.seen, "METACENTRUM_API_KEY": "k"})
        p.start(); self.addCleanup(p.stop)
        start(self)
        self.server = server
        server.EXP_PROCS.pop(NAME, None); self.addCleanup(server.EXP_PROCS.pop, NAME, None)

    def test_a_launch_passes_no_key(self):
        ready(argv=(self.run,))
        judge("may launch")
        X.settle(NAME)
        self.assertIsNone(X.approve(NAME))
        self.assertTrue(self.server.lab_launch(NAME))
        for _ in range(100):   # the command runs in its own session
            if os.path.exists(self.seen) and "run " in read(self.seen):
                break
            time.sleep(0.05)
        lines = read(self.seen).splitlines()
        self.assertEqual({ln.split()[0] for ln in lines}, {"git", "python", "run"})
        self.assertEqual([ln for ln in lines if ln.split()[1] != "none"], [])

    def test_lab_init_passes_no_key_to_git(self):
        d = tempfile.mkdtemp(prefix="lab-test-key-init-")
        self.addCleanup(shutil.rmtree, d, True)
        r = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", d, "--name", "Test"], capture_output=True, text=True, env=dict(os.environ, METACENTRUM_API_KEY="k"))   # the owner's shell holds it
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(set(read(self.seen).splitlines()), {"git none"})

    def test_lab_portraits_passes_no_key_to_imagemagick(self):
        d = tempfile.mkdtemp(prefix="lab-test-key-portraits-")
        self.addCleanup(shutil.rmtree, d, True)
        open(os.path.join(d, "owl.png"), "w").close()
        stand_in(os.path.join(os.environ["PATH"].split(":")[0], "magick"), 'echo "64 64"; for a; do :; done; case "$a" in *.webp) : > "$a";; esac')   # the size it is asked for, then the file it is asked to write
        import portraits
        with mock.patch.dict(os.environ, {"METACENTRUM_API_KEY": "k"}):   # a tool run from the owner's shell, which holds the key
            lines, bad = portraits.make(d, os.path.join(d, "out"))
        self.assertEqual((bad, os.listdir(os.path.join(d, "out"))), (0, ["owl-64.webp"]), lines)
        self.assertEqual(read(self.seen).splitlines(), ["magick none"] * 2)

    @unittest.skipIf(os.path.isdir("/proc"), "with /proc, lab open starts no program")
    def test_lab_open_passes_no_key_to_ps_and_lsof(self):
        d = tempfile.mkdtemp(prefix="lab-test-key-open-")
        self.addCleanup(shutil.rmtree, d, True)
        r = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", d, "--name", "Test"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        os.remove(self.seen)
        other = subprocess.Popen(["/bin/sleep", "30"])   # a live process that is no Lab server: lab open looks at it and signals nothing
        self.addCleanup(lambda: (other.kill(), other.wait()))
        os.makedirs(os.path.join(d, "lab", "state"), exist_ok=True)
        with open(os.path.join(d, "lab", "state", "server.json"), "w") as f:
            json.dump(dict(pid=other.pid, started=time.time(), open_signal="SIGUSR1"), f)
        bin_ = os.environ["PATH"].split(":")[0]
        stand_in(os.path.join(bin_, "ps"), f'case "$*" in *lstart*) echo "S {time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime())}";; *) echo "sleep 30";; esac')
        stand_in(os.path.join(bin_, "lsof"))
        r = subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "open", os.path.join(d, "lab")], capture_output=True, text=True, env=dict(os.environ, METACENTRUM_API_KEY="k"))
        self.assertIn("No Lab server is running", r.stderr)
        self.assertIsNone(other.poll())
        self.assertEqual(read(self.seen).splitlines(), ["git none", "ps none", "ps none", "lsof none"])   # git: where the project is; ps: is the process alive, then what it is

    def test_codex_env_keeps_it_for_metacentrum_only(self):
        self.assertEqual(cast.codex_env("metacentrum").get("METACENTRUM_API_KEY"), "k")
        self.assertNotIn("METACENTRUM_API_KEY", cast.codex_env("chatgpt"))


class StartedServer(second.Base):
    def setUp(self):
        super().setUp()
        start(self)
        rec = f"#!{sys.executable}\nimport json, os, sys\nopen({second.CALLS!r}, 'a').write(json.dumps(dict(name=os.path.basename(sys.argv[0]), args=sys.argv[1:], key='METACENTRUM_API_KEY' in os.environ)) + '\\n')\n"
        for name in ("ssh", "ps", "magick", "pdftoppm", "write.py", "engine_run.py"):
            with open(os.path.join(second.BIN, name), "w") as f:
                f.write(rec)
            os.chmod(os.path.join(second.BIN, name), 0o755)

    def review(self, family):
        second.herald(family, cid="referee")
        item = dict(id=cast.new_run(), who="referee", request="Check.", page=PAGE, limit_s=20, status="running", started=time.time())
        rules.change(lambda items: items.append(dict(item)))
        with mock.patch.object(server, "rule_cmd", lambda item, c, **kw: [sys.executable, os.path.join(second.BIN, "engine_run.py"), cast.family_now(c)[0]]):
            server.rule_follow(item)

    def writer(self):
        c = dict(target=os.path.relpath(os.path.join(server.PAGES, "page.md"), server.ROOT), passages=[dict(k=1)], apply=True)
        with mock.patch.multiple(server, WRITE_TOOL=os.path.join(second.BIN, "write.py"), read_text=lambda p: "x", passage_now=lambda *a: "x",
                                 writer_sources=lambda f: ("t", []), writer_task=lambda *a: "task"), \
                mock.patch.multiple(server.checklib, DIR=second.TMP, load=lambda cid: c, change=lambda *a: None, scope_of=lambda *a: (0, 1)):
            server.text_writer("c1")

    def test_codex_on_metacentrum_gets_it(self):
        import engines
        for cid in ("herald", "writer"):
            second.herald("metacentrum", cid=cid)
        second.write(json.dumps(dict(items=[], derived="b = 2", agrees=True, reason="r")))
        with mock.patch.object(server, "news_today", lambda: []), mock.patch.object(server, "work_file", lambda: [dict(name="one", who="worker", started=1, ended=1, status="done", say="m")]):
            server.herald_once()
        with mock.patch.object(second.chatelaine, "briefing_facts", lambda: {}), mock.patch.object(second.chatelaine, "change", lambda fn: None):
            os.remove(second.chatelaine.write_briefing()[0])
        with mock.patch.object(second.chatelaine, "write_facts", lambda day: (dict(something_happened=True), "", "")), self.assertRaises(RuntimeError):   # the stand-in writes no page
            second.chatelaine.write_log("2026-01-01", writer_cmd=[os.path.join(second.BIN, "write.py")])
        engines.run_json("p", server.SECOND_SCHEMA, "low", dict(family="metacentrum", model=""))
        self.writer()
        self.review("metacentrum")
        got = [(c["name"], c["key"]) for c in second.calls()]
        self.assertEqual(got, [("codex", True)] * 2 + [("write.py", True), ("codex", True), ("write.py", True), ("engine_run.py", True)])

    def test_no_other_child_gets_it(self):
        second.herald("chatgpt", cid="writer")
        with self.assertRaises(RuntimeError):
            server.ssh("somewhere", "true")
        server.pid_alive(os.getpid(), since=time.time())   # ps where there is no /proc
        specs = [dict(kind="image", ref="x.jpg", what="i"), dict(kind="pdf", ref="x.pdf", what="p")]
        with mock.patch.multiple(server.checklib, DIR=second.TMP, load=lambda cid: dict(specs=specs), change=lambda *a: None):
            server.take_pictures("pics", 1)
        self.writer()
        self.review("chatgpt")
        got = [(c["name"], c["key"]) for c in second.calls()]
        self.assertEqual(got, [(n, False) for n in ("ssh", *(() if os.path.isdir("/proc") else ("ps",)), "magick", "pdftoppm", "write.py", "engine_run.py")])
