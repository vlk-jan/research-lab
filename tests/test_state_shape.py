"""Tests that a state file of the wrong shape takes no page down: news.json, herald.json, needs.json, work.json and a
conversation of an advisor, each written as valid JSON of the wrong shape, at the top and at every key the pages
read. No page answers 500, and one pass of the Herald and of the machines' check raises nothing.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
import shutil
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
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-shape-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402

WRONG = (1, "x", ["wrong"], {"k": 1}, None, True, 1e20, 10**400)
ADV = server.LIBRARIAN


def files():
    """{name under state/: (what an outside reviewer wrote, a file of the right shape, where its entries are)}."""
    now = time.time()
    work = [dict(name="Check", who="worker", status="failed", where="m", started=now - 60, ended=now, say="s", note="n", link="/index.md", page="index.md",
                 run="r1", rule_run="q1", sent_by="rule", because="b", task="figure", job="j1", turn="t1", asked="a", ruling="return"),
            dict(name="Other", who="worker", status="waiting", started=now - 30, ended=None, note="n", page="index.md")]
    news = [dict(name="News", kind="news", who="herald", where="m", status="done", started=now, ended=now, say="s", link="/index.md", note="n")]
    herald = {"h1": dict(key="h1", t=now, importance="now", headline="H", text="T", needs_you=True, held=False, unjudged=False, source="herald", link="/index.md",
                         page="index.md", raw="r", run="r2", verdict="useful", verdict_note="n")}
    needs = dict(dismissed={"w|x|1": now}, handed={"w|y|1": dict(handed=now, title="t", who="worker", what="w", t=now)})
    adv = dict(threads=[dict(id="t1", title="T", kind="consult", by="terminal", chat=[dict(role="user", text="q", t=now)], updated=now, created=now,
                             depth="shelf", paper="library/x.md", page="index.md", archived=False, started=False, preface="p", quote="q", session="s1",
                             discuss="d1", usage=dict(tin=1, tout=2, cost=0.5))])
    th = dict(adv["threads"][0])
    placed = dict(status="placed", t=now, undone=now, page="index.md", before="a", after="b", before_ctx="a", after_ctx="b", warn=["w"], why="y")
    writer = dict(threads=[dict(th, kind="owner", chat=[dict(role="advisor", text="```rewrite\npage: index.md\n--- old\na\n--- new\nb\n```", t=now, opened=False,
                                                              refused=0, rewrites={"0": placed})])])
    return {"news.json": ([1], news, lambda d: d),
            "herald.json": ({"k": 1}, herald, lambda d: d.values()),
            "needs.json": ({"dismissed": 123}, needs, lambda d: [d["handed"]["w|y|1"], d]),
            "work.json": ([{"name": [], "status": "done", "ended": 1}], work, lambda d: d),
            f"advisors/{ADV}.json": (dict(threads=[dict(th, depth=123), dict(th, id="t2", paper=["x"]), dict(th, id="t3", page=["x"])]), adv, lambda d: d["threads"]),
            f"advisors/{server.WRITER}.json": (dict(threads=[dict(writer["threads"][0], chat=[dict(writer["threads"][0]["chat"][0], rewrites="bad")])]), writer,
                                               lambda d: d["threads"] + [m for t in d["threads"] for m in t["chat"]] + [m["rewrites"]["0"] for t in d["threads"] for m in t["chat"]])}


def cases():
    """For each file: the reviewer's input, each wrong value at the top, and each wrong value at each key of each entry."""
    for name, (reviewer, good, entries) in files().items():
        yield name, "the reviewer's input", reviewer
        for v in WRONG:
            yield name, f"{v!r} at the top", v
        keys = sorted({k for e in entries(good) for k in e})
        for k in keys:
            for v in WRONG:
                d = json.loads(json.dumps(good))
                for e in entries(d):
                    if k in e:
                        e[k] = v
                yield name, f"{v!r} at {k}", d


class Shape(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude or codex
        for name in files():   # the Lab is shared with the other modules: every file touched is given back as it was
            f = os.path.join(server.STATE, name)
            if os.path.exists(f):
                old = open(f, "rb").read()
                self.addCleanup(lambda f=f, old=old: open(f, "wb").write(old))
            else:
                self.addCleanup(lambda f=f: os.path.exists(f) and os.remove(f))
        for p in (mock.patch.object(server.castlib, "family_problem", lambda family, **kw: "not in a test"),   # the Herald passes messages on as they are
                  mock.patch.object(server, "machines_cfg", lambda: []),
                  mock.patch.object(server, "news_update", lambda prev, hosts: [("m", "fresh news", None)]),
                  mock.patch.dict(server.HERALD_TRIES),
                  mock.patch.object(server.lines, "load", lambda: {"lines": [dict(id="l1", state="open", title="L", question="Q", created="2026-01-02", findings="index.md")], "proposed": {}})):
            p.start(); self.addCleanup(p.stop)

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}") as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_no_page_falls(self):
        self.assertIn(ADV, server.castlib.advisors())
        if not os.path.isdir(os.path.join(server.STATE, "advisors")):
            os.makedirs(os.path.join(server.STATE, "advisors")); self.addCleanup(shutil.rmtree, os.path.join(server.STATE, "advisors"), True)
        for name, what, value in cases():
            with self.subTest(file=name, value=what):
                with open(os.path.join(server.STATE, name), "w") as f:
                    json.dump(value, f)
                for url in ("/api/status", "/cast/herald", f"/cast/{ADV}", "/library/index.md", "/line/l1", f"/api/advisor/{ADV}/thread/t1", f"/api/advisor/{server.WRITER}/thread/t1"):
                    self.assertNotEqual(self.get(url), 500, url)
                for cid in (ADV, server.WRITER):   # what the advisor is next asked, and the session it is asked in
                    for t in server.adv_state(cid)["threads"]:
                        server.adv_prompt(cid, t, "q")
                        if cid == server.WRITER:   # undo reads a placed change's page and text
                            server.rw_act(t["id"], 0, 0, "undo")
                        self.assertTrue(server.rules.ID.fullmatch(t["session"]))
                        self.assertTrue(all(server.rules.num(v) == v for v in (t["usage"] or {}).values()))   # a run's share of the cost is counted from it
                server.herald_once()
                if name == "news.json":   # the machines' check catches what fails, so what it wrote is looked at
                    with open(os.path.join(server.STATE, name), "w") as f:
                        json.dump(value, f)
                    server.poll_once()
                    self.assertIn("fresh news", [n.get("say") for n in server.news_today()])

    def test_a_region_that_is_no_region_keeps_the_look_page(self):   # the Painter's check file is written by an agent too
        C, inf = server.checklib, float("inf")
        for region in ([inf, 0, 1, 1], dict(x=inf, y=0, w=1, h=1), [10 ** 400, 0, 1, 1], "9" * 400 + " 0 1 1", [float("nan"), 0, 1, 1], "word", [1, 2], 5):
            with self.subTest(region=repr(region)[:30]):
                c = C.new("look", who="viewer", look="figure", page=None, target=None, because="a test", specs=[], script=None, state="closed",
                          pictures=[dict(name="a.png", path="a.png", what="")], findings=[dict(k=1, kind="right", picture="a.png", region=region, what="w")])
                self.addCleanup(lambda c=c: (os.remove(C.path(c["id"])), shutil.rmtree(os.path.join(C.DIR, c["id"]), True)))
                self.assertIsNone(server.look_region(region, (100, 100)))
                self.assertEqual(self.get(f"/look/{c['id']}"), 200)

    def test_a_trace_that_is_no_list_of_rows_is_dropped(self):   # the browser filters the rows of a trace
        os.makedirs(os.path.join(server.STATE, "advisors"), exist_ok=True)
        path = os.path.join(server.STATE, "advisors", f"{ADV}.json")
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        row, read = dict(k="refused", who="worker"), dict(k="read", what=["a.md"])
        for trace in ("bad", [None, 5, "x", row], None, {"k": 1}, [dict(k="read", what="a.md"), dict(k="read", what=5), row]):   # the rows of a read are a list
            with self.subTest(trace=repr(trace)):
                with open(path, "w") as f:
                    json.dump(dict(threads=[dict(id="t1", title="T", kind="open", chat=[dict(role="advisor", text="a", trace=trace)])]), f)
                m = server.adv_state(ADV)["threads"][0]["chat"][0]
                self.assertEqual(m.get("trace", []), [row] if isinstance(trace, list) else [])
        with open(path, "w") as f:
            json.dump(dict(threads=[dict(id="t1", title="T", kind="open", chat=[dict(role="advisor", text="a", trace=[read, row])])]), f)
        self.assertEqual(server.adv_state(ADV)["threads"][0]["chat"][0]["trace"], [read, row])

    def test_f_when_takes_any_time(self):
        for v in WRONG:
            server.f_when(v)


class ReplacedWhileRead(unittest.TestCase):
    """A reader without the lock opens a state file just as write_atomic replaces it: the file it holds has no link left."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=server.STATE); self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "s.json")
        server.castlib.write_atomic(self.path, '{"n": 0}')

    def replaced(self, times=1):
        """os.open, where the first `times` opens of the state file are each followed by a replacement of it."""
        real, left = os.open, [times]

        def opened(path, *a, **kw):
            fd = real(path, *a, **kw)
            if path == self.path and left[0]:
                left[0] -= 1
                server.castlib.write_atomic(self.path, '{"new": {}}')
            return fd
        return mock.patch.object(os, "open", opened)

    def test_the_new_file_is_read(self):
        with self.replaced():
            self.assertEqual(server.castlib.read_state(self.path, dict), {"new": {}})
        with mock.patch.object(server.experiment, "FILE", self.path), self.replaced():   # {} would be no experiments at all
            self.assertEqual(list(server.experiment.load()), ["new"])

    def test_the_tries_are_bounded_and_links_stay_refused(self):
        with self.replaced(1000), self.assertRaises(ValueError):
            server.castlib.read_state(self.path, dict)
        os.link(self.path, self.path + ".hard")
        with self.assertRaises(ValueError):
            server.castlib.read_state(self.path, dict)
        os.symlink(self.path, self.path + ".soft")
        with self.assertRaises(OSError):
            server.castlib.read_state(self.path + ".soft", dict)
        os.mkfifo(self.path + ".pipe")
        with self.assertRaises(ValueError):
            server.castlib.read_state(self.path + ".pipe", dict)

    def test_reads_beside_a_busy_writer(self):
        done = threading.Event()

        def write():
            while not done.is_set():
                server.castlib.write_atomic(self.path, '{"n": 1}')
        writer = threading.Thread(target=write); writer.start()
        try:
            end = time.time() + 0.5
            while time.time() < end:
                self.assertIn("n", server.castlib.read_state(self.path, dict))
        finally:
            done.set(); writer.join()


if __name__ == "__main__":
    unittest.main()
