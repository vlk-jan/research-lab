"""Tests of the seal of the owner's approval: in the running Lab an approval counts only when its approve route wrote
it; one written into state/experiments.json by a script starts nothing.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "app"))
sys.path.insert(0, os.path.join(APP, "tests"))   # its sibling, also under `python -m unittest tests.test_seal`
import test_judge_first as J  # noqa: E402  its Lab (or the one made before it), its page and the Judge's ruling
import server  # noqa: E402
import seal  # noqa: E402
import rules  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

X, NAME = server.experiment, J.NAME
LAUNCH = server.lab_launch   # the real one: route(launch=False) patches it
CLOSE = server.rule_close
LINE = "not recorded by the running Lab"


class Seal(J.Base):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.tmp = tempfile.mkdtemp(prefix="seal-test-")
        cls.stub = os.path.join(cls.tmp, "judge.py")   # stands in for the Judge's run: records "may launch" through work.py, as he does
        with open(cls.stub, "w", encoding="utf-8") as f:
            f.write("import subprocess, sys\nw, page = sys.argv[1], sys.argv[3]\n"
                    "for verb, more in ((\"start\", []), (\"done\", [\"--ruling\", \"may launch\", \"--reason\", \"checked\"])):\n"
                    "    subprocess.run([sys.executable, w, verb, \"Protocol check\", \"--who\", \"referee\", \"--page\", page] + more, check=True, capture_output=True)\n")

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close(); cls.thread.join(10)
        shutil.rmtree(cls.tmp, True)

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude
        port = mock.patch.dict(server.SERVER, port=self.port); port.start(); self.addCleanup(port.stop)   # the Judge's stand-in reports to this server
        real, go, done = subprocess.Popen, threading.Event(), threading.Semaphore(0)
        start = lambda *a, **k: mock.Mock(pid=4242, wait=lambda: go.wait() and 0) if self.command(k) else real(*a, **k)  # noqa: E731  the start command starts nothing and runs until the test ends; git, the tools and the Judge's stand-in run
        po = mock.patch.object(server.subprocess, "Popen", side_effect=start); self.po = po.start(); self.addCleanup(po.stop)
        pt = mock.patch.dict(server.EXP_PROCS, clear=True); pt.start(); self.addCleanup(pt.stop)
        exited = server.exp_exited
        pe = mock.patch.object(server, "exp_exited", side_effect=lambda n, c, *t: (exited(n, c, *t), done.release())); pe.start(); self.addCleanup(pe.stop)
        self.addCleanup(lambda: go.set() or [done.acquire(timeout=10) for _ in self.starts()])   # each started command ends, and its end is written, before the next test
        seal.start()   # the check on, as `serve` switches it on
        self.addCleanup(self.off)

    def off(self):
        seal.KEY, X.sealed = None, None

    @staticmethod
    def command(k):   # an experiment's start command, not a run of the Judge
        return k.get("start_new_session") and "LAB_RULE_RUN" not in (k.get("env") or {})

    def starts(self):
        return [c.args[0] for c in self.po.call_args_list if self.command(c.kwargs)]

    def judge_run(self, page=J.PAGE, close=True):
        """A run of the Judge that this server starts by its rule, ruling "may launch" through work.py with the
        environment the server gives him. close=False: the server has not closed it yet; returns what closes it."""
        it = rules.put("referee", X.RULE_BEFORE, page, "check") or next(i for i in rules.load() if i["status"] == "waiting" and i["page"] == page and i["who"] == "referee")
        rules.change(lambda items: [i.update(status="running", started=J.time.time()) for i in items if i["id"] == it["id"]])
        held = []
        with mock.patch.dict(os.environ, LAB_RULE_STUB=f"{sys.executable} {self.stub} {J.WORK}"), mock.patch.object(server, "rule_close", side_effect=lambda *a: held.append(a)):
            server.rule_follow(dict(it, status="running"))
        self.assertEqual(len(held), 1)
        if close:
            CLOSE(*held[0])
        return lambda: CLOSE(*held[0])

    def route(self, name=NAME, launch=True):
        """The owner's click on the approve button, as a browser on the Lab's page sends it."""
        s, st = self.session(), X.status(name)
        cmd = X.cost_mark(st["ready"]["argv"]) if st["ready"]["argv"] else ""
        shown = server.shown_mark(st)
        with mock.patch.object(server.REQ, "browser", True, create=True):
            tok = server.approve_token((f"{name}:{cmd}" if cmd else name) + "|" + shown)
        self.assertEqual(self.post(name, s, dict(token=tok, cmd=cmd, shown=shown, bars_hash=st["marks"]["bars_hash"], cost_hash=st["marks"]["cost_hash"]), launch), dict(ok=True))

    def session(self):
        import owner
        req = urllib.request.Request(owner.login_url(self.port))
        try:
            urllib.request.build_opener(type("Stay", (urllib.request.HTTPRedirectHandler,), dict(redirect_request=lambda *a: None))).open(req)
        except urllib.error.HTTPError as e:
            return e.headers["Location"].split("=", 1)[1]

    def post(self, name, s, body, launch=True):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/experiment/{name}/approve", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin", "X-Lab-Owner": s})
        with contextlib.ExitStack() as es:
            if not launch:
                es.enter_context(mock.patch.object(server, "lab_launch", return_value=False))
            return json.loads(urllib.request.urlopen(req).read())

    def head(self, name=NAME):
        with mock.patch.object(server.REQ, "browser", True, create=True):
            return "".join(server.exp_header(name))

    def test_route_approval_launches(self):
        self.ruled_may_launch()
        self.route()
        self.assertEqual(self.starts(), [["echo", "run"]])

    def test_written_approval_does_not_launch(self):
        self.ruled_may_launch()
        self.assertIsNone(X.approve(NAME))   # as a script would
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(self.starts(), [])
        h = self.head()
        self.assertIn('id="exp-approve"', h)
        self.assertIn(LINE, h)
        self.assertIn("approval", X.load()[NAME])   # nothing is deleted
        self.off()   # a tool, in a process of its own
        self.assertFalse(X.status(NAME)["seen"])
        with open(X.run_log(NAME), encoding="utf-8") as f:
            self.assertIn("click", f.read())

    def test_changed_after_signing_does_not_count(self):
        def command():
            X.change(lambda d: (d[NAME]["ready"].update(argv=["echo", "other"]), d[NAME]["approval"].update(argv_mark=X.cost_mark(["echo", "other"]))))

        def bars():
            J.write_page(bars=J.BARS + "\n- B3: one more.")
            J.judge("may launch")
            X.change(lambda d: d[NAME]["approval"].update(bars_hash=X.marks_of(J.PAGE)["bars_hash"]))

        def cost():   # the hours inside `cost` go up, `cost_hash` stays
            J.write_page(setup=J.SETUP.replace("about 10 minutes", "about 300 minutes"))
            J.judge("may launch")
            c = X.status(NAME)["cost"]
            X.change(lambda d: d[NAME]["approval"].update(cost=c))

        def setup():   # no `cost`: it is read from the Setup kept with the approval
            J.write_page(setup=J.SETUP.replace("about 10 minutes", "about 300 minutes"))
            J.judge("may launch")
            X.change(lambda d: (d[NAME]["approval"].pop("cost"), d[NAME]["approval"].update(setup=X.status(NAME)["setup_text"])))

        def where():   # given with no machine named; without `cost` the old comparison skips the machine
            X.make_ready(NAME, ["echo", "run"], where="bigmachine", minutes=99999)
            X.change(lambda d: d[NAME]["approval"].pop("cost"))
        for forge in (command, bars, cost, setup, where):
            with self.subTest(forge.__name__):
                J.Base.setUp(self); server.EXP_PROCS.clear(); self.po.reset_mock()
                self.ruled_may_launch()
                if forge is where:
                    X.make_ready(NAME, ["echo", "run"])
                self.route(launch=False)
                forge()
                self.assertFalse(server.lab_launch(NAME))
                self.assertEqual(self.starts(), [])

    def test_restart_cuts_a_waiting_approval(self):
        self.ruled_may_launch()
        self.route(launch=False)
        seal.start()   # a new key, as a restart makes
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(self.starts(), [])
        self.assertIn(LINE, self.head())
        self.off()
        self.assertFalse(X.status(NAME)["seen"])
        self.assertIn("approval", X.load()[NAME])

    def test_mark_of_another_experiment(self):
        self.ruled_may_launch()
        self.route(launch=False)
        ap = X.load()[NAME]["approval"]
        self.assertTrue(seal.approved(NAME, ap))
        self.assertFalse(seal.approved("2026-12-17-other", ap))

    def test_combined_page_shows_the_line(self):
        short = os.path.join(J.LAB, "pages", "experiments", NAME, server.SHORT_FILE)
        with open(short, "w", encoding="utf-8") as f:
            f.write("# A test run\n\n## The question\n\nDoes it work?\n")
        self.addCleanup(os.remove, short)
        self.ruled_may_launch()
        X.approve(NAME)
        self.assertFalse(server.lab_launch(NAME))
        with mock.patch.object(server.REQ, "browser", True, create=True):
            body = server.exp_combined(J.PAGE, f"experiments/{NAME}/{server.SHORT_FILE}")[1]
        self.assertIn(LINE, body)
        self.assertIn('id="approve-box"', body)

    def test_launch_between_write_and_return(self):
        self.ruled_may_launch()
        real, seen = X.change, []

        def change(fn):   # the next look of the Lab comes right after the approval is written
            out = real(fn)
            if "approval" in (X.load().get(NAME) or {}) and not seen:
                seen.append(None)   # once: the launch writes too
                seen[0] = LAUNCH(NAME)
            return out
        with mock.patch.object(X, "change", change):
            self.route(launch=False)
        self.assertEqual(seen, [True])
        self.assertNotIn("approval_cut", X.load()[NAME])

    def repeat(self):
        """A page that repeats the approved one, with the same bars, cost and command, and a ruling of its own
        written into the referee's log."""
        other = "2026-12-17-test-again"
        path = os.path.join(J.LAB, "pages", "experiments", other, "index.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copy(os.path.join(J.LAB, "pages", J.PAGE), path)
        with open(path, "r+", encoding="utf-8") as f:
            t = f.read().replace("## Question", f"Repeats: {NAME}\n\n## Question", 1); f.seek(0); f.write(t)
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        self.addCleanup(X.change, lambda d: d.pop(other, None))
        self.addCleanup(shutil.rmtree, X.state_dir(other), True)
        self.ruled_may_launch()
        self.route(launch=False)
        X.make_ready(other, ["echo", "run"], where="dasenka", minutes=10)
        with mock.patch.object(J, "PAGE", f"experiments/{other}/index.md"):
            J.judge("may launch")
        self.assertEqual(X.status(other)["approved_on"], NAME)
        return other

    def test_repeat_needs_a_click(self):   # one click, one launch: the approval of the page it repeats starts nothing here
        other = self.repeat()
        self.assertFalse(server.lab_launch(other))
        self.assertIn("approval_cut", X.load()[other])
        X.settle(other)
        self.route(other)
        self.assertEqual(self.starts(), [["echo", "run"]])

    def test_repeat_with_a_written_ruling(self):
        other = self.repeat()
        J.finish_rule_runs()   # no run of the Judge is left that could bring a ruling
        self.assertFalse(server.lab_launch(other))
        self.assertEqual(self.starts(), [])
        self.assertFalse(X.status(other)["seen"])

    def test_withdrawn_does_not_come_back(self):
        self.ruled_may_launch()
        self.route(launch=False)
        X.withdraw(NAME, "not now")
        server.exp_tick()   # the Lab's next look

        def undo(d):   # as if it had never been withdrawn
            w = d[NAME].pop("withdrawn")
            d[NAME].pop("withdrawals", None)
            d[NAME].update(ready=w["ready"], approval=w["approval"])
        X.change(undo)
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(self.starts(), [])

    def test_used_once(self):
        self.ruled_may_launch()
        self.route()
        server.EXP_PROCS.pop(NAME)
        X.change(lambda d: (d[NAME]["ready"].update(done=False), d[NAME].update(ended=1.0)))
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(len(self.starts()), 1)

    def test_relaunch_needs_a_click(self):   # the same page again, with no new ruling: the click was used
        self.ruled_may_launch()
        self.route()
        server.EXP_PROCS.pop(NAME)
        X.end_record(NAME)
        X.make_ready(NAME, ["echo", "run"], where="dasenka", minutes=10, relaunch=True)
        J.finish_rule_runs()   # the Judge queued by the first `ready` has been and gone
        self.assertFalse(server.lab_launch(NAME))
        self.assertIn("approval_cut", X.load()[NAME])
        X.settle(NAME)
        self.route()
        self.assertEqual(len(self.starts()), 2)

    def test_old_page_approves_nothing_newer(self):   # the button of a page shown before a corrected Setup, another ruling or another `ready`
        def setup():
            J.write_page(setup=J.SETUP.replace("- output: results/test.json", "- output: results/other.json"))
            J.ready()
            self.judge_run()

        def ruling():
            self.judge_run()

        def ready():
            J.ready()
            J.judge("may launch")
        for change in (setup, ruling, ready):
            with self.subTest(change.__name__):
                J.Base.setUp(self); server.EXP_PROCS.clear(); self.po.reset_mock()
                J.ready()
                self.judge_run()
                X.settle(NAME)
                h = self.head()   # the page as the owner opened it
                body = {k: re.search(f'data-{k}="([^"]*)"', h).group(1) for k in ("cmd", "shown", "token", "bars", "cost")}
                J.finish_rule_runs()
                change()
                X.settle(NAME)
                got = self.post(NAME, self.session(), dict(body, bars_hash=body["bars"], cost_hash=body["cost"]))
                self.assertIn("Load the page again", got.get("error", ""))
                self.assertEqual(self.starts(), [])
                self.assertNotIn("approval", X.load()[NAME])
        self.route()   # the page loaded again
        self.assertEqual(self.starts(), [["echo", "run"]])

    def test_setup_changed_after_the_click(self):   # ruled on again by a run of the Judge this server started: still a new click
        self.ruled_may_launch()
        self.route(launch=False)
        J.finish_rule_runs()
        J.write_page(setup=J.SETUP.replace("- output: results/test.json", "- output: results/other.json"))
        J.ready()
        self.judge_run()
        self.assertFalse(server.lab_launch(NAME))
        self.assertIn("approval_cut", X.load()[NAME])
        X.settle(NAME)
        self.route()
        self.assertEqual(self.starts(), [["echo", "run"]])

    def test_cheaper_after_the_click_asks_again(self):
        J.write_page(setup=J.CHEAP_SETUP)
        J.ready("rci", 70)
        J.judge("may launch")
        X.settle(NAME)
        self.route(launch=False)
        J.finish_rule_runs()
        J.write_page(setup=J.CHEAP_SETUP.replace("64 GB", "16 GB"))
        J.ready("rci", 50)
        self.judge_run()
        self.assertFalse(server.lab_launch(NAME))
        self.assertIn("approval_cut", X.load()[NAME])
        X.settle(NAME)
        self.route()
        self.assertEqual(X.load()[NAME]["launch"]["minutes"], 50)   # the lower cost of the file

    def test_dearer_after_the_click_asks_again(self):
        J.write_page(setup=J.CHEAP_SETUP)
        J.ready("rci", 70)
        J.judge("may launch")
        X.settle(NAME)
        self.route(launch=False)
        J.finish_rule_runs()
        J.write_page(setup=J.CHEAP_SETUP.replace("64 GB", "128 GB"))
        J.ready("rci", 50)
        self.judge_run()
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(self.starts(), [])
        X.settle(NAME)
        self.route()
        self.assertEqual(self.starts(), [["echo", "run"]])

    def test_flags_cleared_after_the_click(self):
        self.ruled_may_launch()
        X.change(lambda d: d[NAME]["ready"].update(reading="pending"))
        self.route(launch=False)
        X.change(lambda d: d[NAME]["ready"].update(reading="done", flags=[]))
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(self.starts(), [])

    def test_texts_are_sealed(self):
        self.ruled_may_launch()
        self.route(launch=False)
        X.change(lambda d: d[NAME]["approval"].update(bars="- B1: anything goes."))
        self.assertFalse(seal.approved(NAME, X.load()[NAME]["approval"]))

    def test_restart_without_a_command(self):
        X.make_ready(NAME, None, where="dasenka", minutes=10)
        J.judge("may launch")
        X.settle(NAME)
        self.route(launch=False)
        seal.start()
        server.exp_tick()
        rec = X.load()[NAME]
        self.assertIn("approval_cut", rec)
        self.assertIn("offered", rec)   # offered again in the same look
        self.assertTrue(any(w["name"] == X.item_name(NAME) for w in J.open_items()))
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py"), "launch", NAME], capture_output=True, text=True, env=dict(os.environ, LAB_DIR=J.LAB))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("waits for the owner's click on the page", r.stderr)
        self.assertNotIn("launch", X.load()[NAME])

    def test_launched_page_keeps_its_approval(self):
        self.ruled_may_launch()
        self.route()
        seal.start()
        self.assertTrue(X.status(NAME)["seen"])
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py"), "approved", NAME], capture_output=True, text=True, env=dict(os.environ, LAB_DIR=J.LAB))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("as the owner approved them", r.stdout)

    def test_check_without_the_switch(self):
        self.ruled_may_launch()
        X.approve(NAME)
        self.off()
        with contextlib.redirect_stdout(io.StringIO()):
            server.check()
        self.assertTrue(X.status(NAME)["seen"])
        self.assertNotIn("approval_cut", X.load()[NAME])

    def test_settle_keeps_the_mark(self):
        self.ruled_may_launch()
        self.route(launch=False)
        X.change(lambda d: d[NAME]["approval"].update(cancelled_for="x", cancelled_t=1.0))
        self.assertTrue(seal.approved(NAME, X.load()[NAME]["approval"]))


    # ---- what an agent that writes every file of the project can try
    def test_used_click_with_a_changed_record(self):
        self.ruled_may_launch()
        self.route()
        server.EXP_PROCS.pop(NAME)
        X.change(lambda d: (d[NAME].update(ended=J.time.time()), d[NAME]["ready"].update(done=False, t=d[NAME]["ready"]["t"] + 1.0, until_exit=False)))
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(len(self.starts()), 1)

    def test_pending_reading_backdated(self):
        self.ruled_may_launch()
        X.change(lambda d: d[NAME]["ready"].update(reading="pending"))
        self.route()
        self.assertEqual(self.starts(), [])
        X.change(lambda d: d[NAME]["ready"].update(t=d[NAME]["ready"]["t"] - 400))
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(self.starts(), [])
        X.change(lambda d: d[NAME]["ready"].update(t=d[NAME]["ready"]["t"] + 400))
        seal.SAW[NAME] = (X.load()[NAME]["ready"], J.time.time() - 301)   # five minutes after the click by the server's clock: left out, as before
        self.assertTrue(server.lab_launch(NAME))

    def test_fewer_minutes_do_not_unblock_a_flag(self):
        flag = dict(id="F9", family="x", state="open", share=0.5, what="slow loop")
        with mock.patch.object(X.cards, "flag", lambda fid: dict(flag) if fid == "F9" else None), mock.patch.object(X.cards, "put_off_for", lambda f, n: False):
            J.ready("dasenka", 30)
            J.judge("may launch")
            X.settle(NAME)
            X.change(lambda d: d[NAME]["ready"].update(flags=[dict(id="F9", how="code", why="in run.py")]))
            self.route()
            self.assertEqual(self.starts(), [])
            X.change(lambda d: d[NAME]["ready"].update(minutes=10))
            self.assertFalse(server.lab_launch(NAME))
            self.assertEqual(self.starts(), [])

    def test_withdrawal_undone_before_the_next_look(self):
        self.ruled_may_launch()
        self.route(launch=False)
        X.withdraw(NAME, "not now")

        def undo(d, later):
            w = d[NAME].pop("withdrawn")
            d[NAME].pop("withdrawals", None)
            d[NAME].update(ready=dict(w["ready"], t=w["ready"]["t"] + later), approval=w["approval"])
        X.change(lambda d: undo(d, 1.0))   # a changed record: nothing
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(self.starts(), [])
        J.Base.setUp(self); self.ruled_may_launch(); self.route(launch=False)
        X.withdraw(NAME, "not now")
        X.change(lambda d: undo(d, 0))   # the very record of the click: what the owner approved, once
        self.assertTrue(server.lab_launch(NAME))
        self.assertEqual(self.starts(), [["echo", "run"]])

    def test_forged_ruling_of_an_adopted_run(self):
        other = self.repeat()
        page = f"experiments/{other}/index.md"
        with mock.patch.object(J, "PAGE", page), mock.patch.dict(os.environ, LAB_SENT_BY="rule", LAB_RULE_RUN="fakej2"):
            J.judge("may launch")
        rules.change(lambda items: items.append(dict(id="fakej2", who="referee", because=X.RULE_BEFORE, page=page, request="x", status="running", pid=999999, started=J.time.time(), queued=J.time.time())))
        server.rule_follow(dict(rules.load()[-1]), adopt=True)
        self.assertFalse(server.lab_launch(other))
        self.assertEqual(self.starts(), [])


    def second(self):
        """Another page of its own, prepared and ruled on, as the first."""
        two = "2026-12-17-test-two"
        path = os.path.join(J.LAB, "pages", "experiments", two, "index.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copy(os.path.join(J.LAB, "pages", J.PAGE), path)
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        self.addCleanup(X.change, lambda d: d.pop(two, None))
        self.addCleanup(shutil.rmtree, X.state_dir(two), True)
        X.make_ready(two, ["echo", "two"], where="dasenka", minutes=10)
        with mock.patch.object(J, "PAGE", f"experiments/{two}/index.md"):
            J.judge("may launch")
        X.settle(two)
        return two

    # ---- the honest flows, with runs of the Judge this server starts
    def test_prepared_ruled_clicked_launched(self):
        J.ready()
        self.judge_run()
        X.settle(NAME)
        self.route()
        self.assertEqual(self.starts(), [["echo", "run"]])

    def test_click_while_the_reading_check_runs(self):
        self.ruled_may_launch()
        X.change(lambda d: d[NAME]["ready"].update(reading="pending"))
        self.route()
        self.assertEqual(self.starts(), [])
        J.finish_rule_runs()
        X.change(lambda d: d[NAME]["ready"].update(reading="done"))   # as the check writes it, in a process the server did not start
        self.assertFalse(server.lab_launch(NAME))
        self.assertIn("needs your click again", self.head())
        X.settle(NAME)
        self.route()
        self.assertEqual(self.starts(), [["echo", "run"]])

    def test_withdrawn_then_prepared_again(self):
        self.ruled_may_launch()
        self.route(launch=False)
        X.withdraw(NAME, "not now")
        server.exp_tick()
        J.ready()
        self.judge_run()
        X.settle(NAME)
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(self.starts(), [])
        self.route()
        self.assertEqual(self.starts(), [["echo", "run"]])

    def test_two_approved_at_once(self):
        self.ruled_may_launch()
        two = self.second()
        self.route(launch=False)
        self.route(two, launch=False)
        server.exp_tick()
        self.assertEqual(sorted(self.starts()), [["echo", "run"], ["echo", "two"]])

    def cheaper_while_the_judge_runs(self, closed_first):
        J.write_page(setup=J.CHEAP_SETUP)
        J.ready("rci", 70)
        J.judge("may launch")
        X.settle(NAME)
        self.route(launch=False)
        J.finish_rule_runs()
        J.write_page(setup=J.CHEAP_SETUP.replace("32 cores", "16 cores"))
        J.ready("rci", 50)
        close = self.judge_run(close=closed_first)
        if not closed_first:   # he has recorded "may launch", and the server has not closed his run yet: no ruling stands in for the click
            server.exp_tick()
            self.assertEqual(self.starts(), [])
            self.assertIn("approval_cut", X.load()[NAME])
            close()
        server.exp_tick()
        self.assertEqual(self.starts(), [])
        self.assertIn("approval_cut", X.load()[NAME])
        self.route()
        self.assertEqual(self.starts(), [["echo", "run"]])

    def test_look_before_the_judges_run_is_closed(self):
        self.cheaper_while_the_judge_runs(False)

    def test_look_after_the_judges_run_is_closed(self):
        self.cheaper_while_the_judge_runs(True)

    def test_repeat_while_the_judges_run(self):
        other = self.repeat()
        close = self.judge_run(f"experiments/{other}/index.md", close=False)
        self.assertFalse(server.lab_launch(other))
        self.assertIn("approval_cut", X.load()[other])
        close()
        server.exp_tick()
        self.assertFalse(X.load()[other].get("launch"))
        self.route(other)
        self.assertTrue(X.load()[other].get("launch"))

    def test_ruling_overwritten_before_the_close(self):
        J.ready()
        J.judge("may launch")
        X.settle(NAME)
        self.route(launch=False)
        J.finish_rule_runs()
        J.write_page(setup=J.SETUP.replace("- output: results/test.json", "- output: results/other.json"))
        J.ready()
        close = self.judge_run(close=False)
        rid = [i for i in rules.load() if i["who"] == "referee"][-1]["id"]
        with mock.patch.dict(os.environ, LAB_SENT_BY="rule", LAB_RULE_RUN=rid):   # a line of the same run, written after his
            J.judge("may launch")
        close()
        self.assertFalse(server.lab_launch(NAME))
        self.assertEqual(self.starts(), [])
        self.assertIn("approval_cut", X.load()[NAME])

    def test_restart_then_the_command_line(self):
        self.ruled_may_launch()
        self.route(launch=False)
        seal.start()
        server.exp_tick()   # serve's first look, before it listens
        tool = lambda: subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py"), "launch", NAME], capture_output=True, text=True, env=dict(os.environ, LAB_DIR=J.LAB))  # noqa: E731
        r = tool()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("waits for the owner's click on the page", r.stderr)
        J.Base.setUp(self)
        self.ruled_may_launch()
        X.approve(NAME)   # without the running Lab: no seal
        r = tool()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("waits for the owner's click on the page", r.stderr)
        self.assertNotIn("launch", X.load()[NAME])

    def test_values_of_the_wrong_type(self):
        self.ruled_may_launch()
        self.route(launch=False)
        two = self.second()
        self.route(two, launch=False)
        keep = json.dumps(X.load())
        for bad in ("NOT_A_NUMBER", [1], {"a": 1}, None, True):
            for put in (lambda r: r.update(approval_cut=bad), lambda r: r["approval"].update(t=bad), lambda r: r["ready"].update(t=bad),
                        lambda r: r["ready"].update(minutes=bad), lambda r: r.update(ended=bad), lambda r: r.update(withdrawals=[dict(t=bad)]),
                        lambda r: r.update(launch=bad), lambda r: r.update(ready=bad), lambda r: r.update(approval=bad), lambda r: r["ready"].update(flags=bad),
                        lambda r: r["ready"].update(argv=bad), lambda r: r.update(history=bad), lambda r: r.update(family=bad), lambda r: r["ready"].update(family=bad)):
                X.change(lambda d: put(d[NAME]))
                X.status(NAME)
                server.lab_launch(NAME)
                server.EXP_PROCS.pop(NAME, None)
                X.save(json.loads(keep))
        X.change(lambda d: d[NAME].update(approval_cut="NOT_A_NUMBER", ready=dict(d[NAME]["ready"], minutes="x")))   # the first entry
        server.exp_tick()
        self.assertIn(["echo", "two"], self.starts())

    def test_wrong_types_in_the_readers(self):   # the page, the state line, the returns and the moments raise nothing, and a bad entry stops none after it
        self.ruled_may_launch()
        two = self.second()
        server.moments_tick()   # the first look notes what is there
        keep = json.dumps(X.load()[NAME])
        for i, put in enumerate((lambda r: r.update(withdrawn="yes"), lambda r: r.update(ended="BAD", launch=dict(t=1, minutes=3)), lambda r: r.update(scored="BAD"),
                                 lambda r: r.update(fixer={"stuck": "BAD"}), lambda r: r.update(launch={"t": 1, "minutes": "BAD"}), lambda r: r.update(launch={"t": "x", "minutes": 3}),
                                 lambda r: r.update(estimate="BAD", launch=dict(t=1)), lambda r: r.update(estimate={"t": "x", "ends": 5}, launch=dict(t=1)),
                                 lambda r: r.update(launch=dict(t=1, minutes=float("inf"))), lambda r: r.update(surprises=[{"t": 1e12}, {"text": ["x"], "t": 1e12}], scored=J.time.time()),
                                 lambda r: r.update(returns=[{"run": ["x"], "action": {}}], launch=dict(t=1, minutes=3)))):
            with self.subTest(i):
                t = J.time.time() + i
                X.change(lambda d: (d.update({NAME: json.loads(keep)}), put(d[NAME]), d[two].update(scored=t)))   # the entry after the bad one is scored
                X.state_line(X.status(NAME))
                self.head()
                server.exp_returns()
                server.moments_tick()
                self.assertEqual(server.seen_load()["scored"][two], t)

    def test_wrong_types_stop_no_reader(self):   # what an agent can write into the record, against each reader of it: the tool, the page head, the panel, the launch page, the status
        self.ruled_may_launch()
        keep = json.dumps(X.load())
        self.addCleanup(lambda: X.save(json.loads(keep)))
        puts = (lambda d: d[NAME].update(ready="x"), lambda d: d[NAME]["ready"].update(flags="x"), lambda d: d[NAME]["ready"].update(flags=[5, {"no": "id"}, {"id": 7}]),
                lambda d: d[NAME].update(fixer="x"), lambda d: d[NAME].update(fixer={"rounds": "x"}), lambda d: d[NAME].update(fixer={"rounds": [5, "x"]}), lambda d: d[NAME].update(attempts="x"),
                lambda d: d[NAME].update(family=[1]), lambda d: d[NAME]["ready"].update(reading=5), lambda d: d[NAME].update(launch={"t": 1, "record": "x"}),
                lambda d: d[NAME].update(launch={"t": 1, "note": [1]}), lambda d: d[NAME].update(launch={"t": 1, "where": 5, "job": [1]}), lambda d: d.update({NAME: "x"}), lambda d: d.update({NAME: [1]}),
                lambda d: d.update(other="x"))
        for i, put in enumerate(puts):
            with self.subTest(i):
                X.save(json.loads(keep))
                X.change(put)
                X.state_line(X.status(NAME)); X.settle(NAME); self.head(); server.exp_index(); server.launch_page(NAME); server.exp_running(); server.exp_returns(); server.exp_tick()
                for path in ("/", "/api/status", f"/experiments/{NAME}/index.md", f"/launch/{NAME}"):
                    try:
                        self.assertTrue(urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}").read())
                    except urllib.error.HTTPError as e:
                        self.assertNotEqual(e.code, 500, path)   # 404 where the record holds no launch

    def test_wrong_types_by_the_shape(self):   # every key of the record's shape, given each kind of wrong value, against every reader of the record
        self.ruled_may_launch()
        self.route()
        server.EXP_PROCS.pop(NAME)
        X.end_record(NAME)
        rec = X.load()[NAME]
        rec.update(history=[{k: rec.get(k) for k in X.RUN_KEYS}], withdrawals=[dict(t=1.0, reason="x", ready=rec["ready"], approval=rec["approval"])])
        keep = json.dumps(X.load() | {NAME: rec})
        self.addCleanup(lambda: X.save(json.loads(keep)))

        def paths(shape, at=()):
            for k, s in shape.items():
                if k not in ("_need", "_make"):
                    k = "cores" if k == "*" else k
                    yield at + (k,)
                    if isinstance(s, list):
                        yield at + (k, 0)
                        s = s[0]
                        k = (k, 0)
                    if isinstance(s, dict):
                        yield from paths(s, at + (k if isinstance(k, tuple) else (k,)))

        def put(d, path, v):   # the containers on the way are made where the record lacks them
            for k, nxt in zip(path, path[1:]):
                want = list if isinstance(nxt, int) else dict
                if isinstance(d, list):
                    d.extend(want() for _ in range(k + 1 - len(d)))
                elif not isinstance(d.get(k), want):
                    d[k] = want()
                if not isinstance(d[k], want):
                    d[k] = want()
                d = d[k]
            if isinstance(d, list) and not d:
                d.append(None)
            d[path[-1]] = v
        out = io.StringIO()
        for path in paths(X.SHAPE):
            for bad in (1, "x", ["wrong"], {"k": 1}, None, True, 10 ** 400, 1e20, -1e20, "LEFT OUT"):   # a time no clock shows; the key left out
                with self.subTest(path=path, bad=bad):
                    d = json.loads(keep)
                    put(d[NAME], path, bad)
                    if bad == "LEFT OUT":
                        put(d[NAME], path, None)
                        r = d[NAME]
                        for k in path[:-1]:
                            r = r[k]
                        del r[path[-1]]
                    X.save(d)
                    st = X.status(NAME)
                    X.state_line(st)
                    self.head()
                    server.exp_index(); server.launch_page(NAME); server.exp_running(); server.briefing_page()
                    server.card_page(f"cards/{st['family']}.md", "") if isinstance(st["family"], str) else None
                    with mock.patch.object(sys, "argv", ["experiment.py", "status", NAME]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                        try:
                            X.main()
                        except SystemExit:
                            pass
                    for page in ("/", "/api/status", f"/experiments/{NAME}/index.md"):   # the navigation lists the experiments: every page reads them
                        self.assertEqual(urllib.request.urlopen(f"http://127.0.0.1:{self.port}{page}").status, 200, page)

    def test_records_that_took_pages_down(self):
        import dates
        self.ruled_may_launch()
        keep = json.dumps(X.load())
        self.addCleanup(lambda: X.save(json.loads(keep)))
        self.assertEqual(dates.eu_when(1e20), "1e+20")   # a time no clock shows is printed as it is
        for put in (lambda r: r.update(launch={"t": 1e20, "minutes": 1}), lambda r: r.update(scored=1e20), lambda r: r.update(launch={"t": 1, "record": {"t": 1e20}}),
                    lambda r: r.update(fixer={"stuck": {"by": "x"}}), lambda r: r.update(fixer="x"), lambda r: r.update(history="bad", withdrawals=None, returns=5)):
            with self.subTest(put=put):
                X.save(json.loads(keep))
                X.change(lambda d: put(d[NAME]))
                for page in ("/", "/api/status", f"/experiments/{NAME}/index.md"):
                    self.assertEqual(urllib.request.urlopen(f"http://127.0.0.1:{self.port}{page}").status, 200, page)
                X.stuck_set(NAME, "why")
                self.assertTrue(X.status(NAME)["stuck"])
        X.save(json.loads(keep))
        self.route()
        X.change(lambda d: d[NAME].update(history="bad"))
        server.EXP_PROCS.pop(NAME)
        self.assertEqual(self.tool("relaunch", NAME, "--", "echo", "again").returncode, 0)
        X.settle(NAME)
        self.route()   # the relaunch is recorded: the run it replaces goes into the history
        self.assertEqual(X.load()[NAME]["history"][-1]["stopped"], "stopped to be launched again")

    def test_approve_reads_the_record_once(self):   # a ready record swapped between two reads of the file is not sealed under a check of the other
        self.ruled_may_launch()
        st = X.status(NAME)
        marks = dict(bars_hash=st["marks"]["bars_hash"], cost_hash=st["marks"]["cost_hash"], shown=X.shown_mark(st))
        real, n, sealed = X.load, [0], []

        def load():   # the first read finds an agent's record; every later one the record the owner was shown
            d, n[0] = real(), n[0] + 1
            if n[0] == 1:
                d[NAME]["ready"].update(reading="done", relaunch=True)
            return d
        with mock.patch.object(X, "load", load):
            err = X.approve(NAME, marks, seal=lambda name, ap, rd: sealed.append(rd) or "mark")
        self.assertEqual(err, X.SHOWN_CHANGED)
        self.assertEqual(sealed, [])
        self.assertNotIn("approval", real()[NAME])

    # ---- the exit of a start command ends the launch it was started for, by that launch's own --until-exit
    def exited_after_relaunch(self, first, *relaunch):
        X.make_ready(NAME, ["echo", "run"], where="dasenka", minutes=10, until_exit=first)
        J.judge("may launch")
        X.settle(NAME)
        self.route()
        t = X.load()[NAME]["launch"]["t"]
        r = self.tool("relaunch", NAME, *relaunch)
        self.assertEqual(r.returncode, 0, r.stderr)
        server.exp_exited(NAME, 0, t)   # what the thread that waits for the first command calls
        return X.load()[NAME], t

    def test_exit_ends_its_own_launch(self):
        rec, t = self.exited_after_relaunch(True, "--detaches", "--", "echo", "again")   # the next run is declared with --detaches
        self.assertEqual((rec["launch"]["t"], rec["launch"]["exit"]), (t, 0))
        self.assertTrue(rec["ended"])

    def test_exit_does_not_end_a_run_declared_after_it(self):
        rec, t = self.exited_after_relaunch(False, "--until-exit", "--", "echo", "again")
        self.assertEqual((rec["launch"]["t"], rec["launch"]["exit"]), (t, 0))
        self.assertIsNone(rec.get("ended"))

    def test_exit_of_a_replaced_launch_changes_nothing(self):
        rec, t = self.exited_after_relaunch(False, "--force", "the owner said so", "--until-exit")   # recorded by hand while the first command still runs
        self.assertNotEqual(rec["launch"]["t"], t)
        self.assertTrue(rec["launch"]["until_exit"])
        self.assertEqual((rec.get("ended"), rec["launch"].get("exit"), rec["launch"].get("exit_t")), (None, None, None))

    def test_minutes_checked_before_anything_is_written(self):
        self.by_hand()
        self.tool("status", NAME)   # writes the address of this Lab for the tool
        before = self.files()
        for args in (["ready", NAME, "--minutes", m, "--", "echo", "hi"] for m in ("nan", "inf", "0", "-1", "1e300")):
            with self.subTest(args):
                r = self.tool(*args)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn("--minutes needs a number of minutes above 0", r.stderr)
                self.assertEqual(self.files(), before)
        for args in (["launch", NAME, "--force", "x", "--minutes", "nan"], ["relaunch", NAME, "--force", "x", "--minutes", "inf"], ["launch", NAME, "--minutes", "-1"]):
            with self.subTest(args):
                self.assertNotEqual(self.tool(*args).returncode, 0)
                self.assertEqual(self.files(), before)

    def files(self):
        """Every file under the Lab's state folder, as bytes."""
        out = {}
        for top, _, names in os.walk(X.STATE):
            for n in names:
                with open(os.path.join(top, n), "rb") as f:
                    out[os.path.join(top, n)] = f.read()
        return out

    # ---- a launch by hand: the running Lab decides, from its memory, and records it
    def tool(self, *args):
        with open(os.path.join(X.STATE, "server.json"), "w") as f:   # this Lab answers, as `serve` writes it
            json.dump(dict(port=self.port), f)
        self.addCleanup(lambda: os.path.exists(os.path.join(X.STATE, "server.json")) and os.remove(os.path.join(X.STATE, "server.json")))
        return subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py")] + list(args), capture_output=True, text=True, env=dict(os.environ, LAB_DIR=J.LAB))

    def refused(self, r, name=NAME, launched=None):
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("waits for the owner's click on the page", r.stderr)
        self.assertEqual((X.load()[name].get("launch") or {}).get("t"), launched)   # nothing recorded

    def by_hand(self):
        X.make_ready(NAME, None, where="dasenka", minutes=10)
        J.judge("may launch")
        X.settle(NAME)
        self.route()

    def test_by_hand_once(self):
        self.by_hand()
        r = self.tool("launch", NAME, "--job", "7")
        self.assertEqual(r.returncode, 0, r.stderr)
        ln = X.load()[NAME]["launch"]
        self.assertEqual((ln["by"], ln["where"], ln["minutes"], ln["job"]), ("hand", "dasenka", 10, "7"))
        self.assertEqual(self.tool("end", NAME).returncode, 0)
        self.refused(self.tool("launch", NAME, "--where", "dasenka", "--minutes", "10"), launched=ln["t"])   # the same request again
        self.declared_then_refused(ln["t"])
        self.assertEqual(self.starts(), [])

    def declared_then_refused(self, t):
        """`relaunch` declares the next run and records nothing; asked again without a click, it is refused and changes nothing."""
        r = self.tool("relaunch", NAME)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(X.load()[NAME]["launch"]["t"], t)
        keep = self.files()
        self.assertNotEqual(self.tool("relaunch", NAME).returncode, 0)   # no click for it
        self.assertEqual(self.files(), keep)   # no item for the owner either: it was raised when the run was declared

    def test_by_hand_another_request(self):
        self.by_hand()
        for args in (["--where", "other"], ["--minutes", "240"], ["--", "echo", "different"]):
            with self.subTest(args):
                self.refused(self.tool("launch", NAME, *args))
        self.assertEqual(self.tool("launch", NAME, "--minutes", "5").returncode, 0)   # fewer minutes, as the Lab's own launch allows
        self.assertEqual(X.load()[NAME]["launch"]["minutes"], 5)

    def test_by_hand_after_the_lab_launched(self):
        self.ruled_may_launch()
        self.route()
        server.EXP_PROCS.pop(NAME)
        X.end_record(NAME)
        t = X.load()[NAME]["launch"]["t"]
        self.declared_then_refused(t)
        self.refused(self.tool("launch", NAME), launched=t)

    def test_by_hand_on_a_repeat(self):
        other = self.repeat()
        X.settle(other)
        self.refused(self.tool("launch", other), other)

    def test_by_hand_cheaper_after_the_click(self):
        J.write_page(setup=J.CHEAP_SETUP)
        X.make_ready(NAME, None, where="rci", minutes=70)
        J.judge("may launch")
        X.settle(NAME)
        self.route()
        J.finish_rule_runs()
        J.write_page(setup=J.CHEAP_SETUP.replace("32 cores", "16 cores"))
        X.make_ready(NAME, None, where="rci", minutes=50)
        self.judge_run()
        self.refused(self.tool("launch", NAME))

    def test_by_hand_after_a_restart(self):
        self.by_hand()
        seal.start()   # before the first look
        self.refused(self.tool("launch", NAME))

    def ask(self, name, headers=(), method="POST", **body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/experiment/{name}/hand", method=method, headers=dict(headers, **{"Content-Type": "application/json"}),
                                     data=json.dumps(dict(dict(state=X.STATE), **body)).encode() if method == "POST" else None)
        try:
            return json.loads(urllib.request.urlopen(req).read())
        except urllib.error.HTTPError as e:
            return e.code

    def test_by_hand_not_from_a_page(self):
        self.by_hand()
        for h in ({"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-origin"}, {"Origin": "null"}):
            with self.subTest(h):
                self.assertEqual(self.ask(NAME, h), 403)
        self.assertEqual(self.ask(NAME, {"Sec-Fetch-Site": "cross-site"}, method="GET"), 404)
        for body in (dict(minutes=True), dict(minutes=-1), dict(minutes=0), dict(where=["dasenka"]), dict(argv="echo"), dict(job=[7]), dict(force="why", argv=[1]),
                     dict(state=os.path.dirname(X.STATE))):   # the last: the state folder of another project
            with self.subTest(body):
                self.assertIn("error", self.ask(NAME, **body))
        self.assertNotIn("launch", X.load()[NAME])
        self.assertIn("ok", self.ask(NAME))   # the tool's own request still launches once

    def test_by_hand_bad_name(self):
        self.by_hand()
        for bad in ("-x", "..%2F" + NAME, "%2E%2E", NAME + "%2Fx"):
            with self.subTest(bad):
                self.assertEqual(self.ask(bad), 403)   # not the open route: the owner's session is asked for, and nothing runs
        self.assertNotIn("launch", X.load()[NAME])

    def test_by_hand_without_a_lab(self):
        self.by_hand()
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py"), "launch", NAME], capture_output=True, text=True,
                           env=dict(os.environ, LAB_DIR=J.LAB))
        self.refused(r)

    # ---- a pause between a check and what it guards
    def test_replaced_between_the_check_and_the_approval(self):
        J.ready()
        self.judge_run()
        X.settle(NAME)
        h = self.head()   # the page as the owner opened it
        body = {k: re.search(f'data-{k}="([^"]*)"', h).group(1) for k in ("cmd", "shown", "token", "bars", "cost")}
        J.finish_rule_runs()
        real = X.approve

        def late(*a, **k):   # after the route's own checks: another Setup output, `ready` again and a new "may launch", bars, cost and command the same
            J.write_page(setup=J.SETUP.replace("- output: results/test.json", "- output: results/other.json"))
            J.ready()
            J.judge("may launch")
            return real(*a, **k)
        with mock.patch.object(X, "approve", late):
            got = self.post(NAME, self.session(), dict(body, bars_hash=body["bars"], cost_hash=body["cost"]))
        self.assertIn("Load the page again", got.get("error", ""))
        self.assertNotIn("approval", X.load()[NAME])
        self.assertEqual(self.starts(), [])

    def test_by_hand_ready_replaced_while_recorded(self):
        self.by_hand()
        real = X.provenance

        def slow(*a, **k):   # while what produced the run is collected, another request is stored
            X.change(lambda d: d[NAME].update(ready=dict(d[NAME]["ready"], t=d[NAME]["ready"]["t"] + 5, where="other", minutes=50, argv=["echo", "other"])))
            return real(*a, **k)
        with mock.patch.object(X, "provenance", slow):
            self.assertIn("error", self.ask(NAME))
        rec = X.load()[NAME]
        self.assertNotIn("launch", rec)
        self.assertEqual((rec["ready"]["where"], rec["ready"]["minutes"], rec["ready"]["done"]), ("other", 50, False))

    def test_forced_by_hand_ready_replaced_while_recorded(self):   # --force passes the missing things, not a record that changed under it
        self.by_hand()
        real = X.provenance

        def slow(*a, **k):
            X.change(lambda d: d[NAME]["ready"].update(t=d[NAME]["ready"]["t"] + 5))
            return real(*a, **k)
        err = io.StringIO()
        with mock.patch.object(X, "provenance", slow), mock.patch.object(sys, "argv", ["experiment.py", "launch", NAME, "--force", "the owner said so"]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as e:
            X.main()
        self.assertIn(f"Not launched: the ready record of {NAME} changed while the launch was being recorded, so nothing was recorded.", str(e.exception.code) + err.getvalue())
        rec = X.load()[NAME]
        self.assertNotIn("launch", rec)
        self.assertFalse(rec["ready"].get("done"))

    def test_start_that_fails_spends_the_click(self):
        self.ruled_may_launch()
        real = self.po.side_effect

        def missing(*a, **k):   # the start command cannot be started
            if self.command(k):
                raise OSError(2, "No such file or directory")
            return real(*a, **k)
        self.po.side_effect = missing
        self.route()
        self.assertEqual(X.load()[NAME]["stopped"], "the start command could not be started")
        self.po.side_effect = real
        X.change(lambda d: d[NAME]["ready"].update(done=False))   # as an agent would, after making the script
        self.assertFalse(server.lab_launch(NAME))
        server.exp_tick()
        self.assertEqual(len(self.starts()), 1)

    def test_minutes_above_zero(self):
        self.by_hand()
        for bad in (0, -7):
            X.change(lambda d: d[NAME]["ready"].update(minutes=bad))
            self.assertIn("error", self.ask(NAME))
        self.assertIn("error", self.ask(NAME, minutes=0))
        self.assertNotIn("launch", X.load()[NAME])
        X.make_ready(NAME, ["echo", "run"], where="dasenka", minutes=0)   # clicked for 0 minutes
        J.judge("may launch")
        X.settle(NAME)
        self.route()
        self.assertEqual(self.starts(), [])

    def test_relaunch_ends_the_run_only_when_launched(self):
        self.by_hand()
        self.assertEqual(self.tool("launch", NAME).returncode, 0)
        t = X.load()[NAME]["launch"]["t"]
        r = self.tool("relaunch", NAME, "--minutes", "33")
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = X.load()[NAME]
        self.assertEqual((rec["launch"]["t"], rec.get("ended"), rec.get("stopped")), (t, None, None))   # the current run goes on
        self.assertTrue(any(i["name"] == X.item_name(NAME) for i in J.open_items()))   # the owner is asked where the run is declared
        keep = self.files()
        self.assertNotEqual(self.tool("relaunch", NAME).returncode, 0)   # no click for it
        self.assertEqual(self.files(), keep)
        self.route()   # the owner's click on the declared run
        r = self.tool("relaunch", NAME)
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = X.load()[NAME]
        self.assertEqual((rec["history"][-1]["stopped"], rec["launch"]["minutes"]), ("stopped to be launched again", 33))

    def test_relaunch_with_a_command_while_running(self):
        self.ruled_may_launch()
        self.route()
        server.EXP_PROCS.pop(NAME)
        r = self.tool("relaunch", NAME, "--", "echo", "again")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(X.load()[NAME].get("ended"))   # still running: nothing was authorised yet
        server.exp_tick()
        self.assertEqual(self.starts(), [["echo", "run"]])
        X.settle(NAME)
        self.route()
        self.assertEqual(self.starts(), [["echo", "run"], ["echo", "again"]])
        self.assertEqual(X.load()[NAME]["history"][-1]["stopped"], "stopped to be launched again")


if __name__ == "__main__":
    unittest.main()
