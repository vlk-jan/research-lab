"""Tests of the owner's session: the owner's buttons answer only a browser that opened the address `lab serve`
printed; a question to an advisor (tools/ask.py) stays open.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import contextlib
import io
import json
import os
import re
import shutil
import signal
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
    TMP = tempfile.mkdtemp(prefix="lab-test-owner-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402

LAUNCH = server.lab_launch   # the real one: the tests below patch it in setUp

OWNER_ONLY = ("/api/paper/a/build", "/api/chat-file", "/api/settings/read", "/api/settings/save", "/api/refresh", "/api/usage-pause/clear", "/api/logout", "/api/devices/revoke", "/api/owner/cookie", "/api/ask", "/api/chat-markdown", "/api/experiment/e1/approve", "/api/commit", "/api/commit/all", "/api/commit/messages", "/api/commit/push", "/api/cast/citations/instruction", "/api/cast/citations/settings",
              "/api/advisor/proof/adopt", "/api/advisor/writer/place", "/api/advisor/writer/undo", "/api/advisor/writer/dismiss", "/api/advisor/citations/discuss",
              "/api/advisor/citations/new", "/api/advisor/citations/send", "/api/advisor/citations/stop", "/api/advisor/citations/rename",
              "/api/advisor/citations/archive", "/api/advisor/citations/paper", "/api/archmage", "/api/archmage/new", "/api/archmage/rename", "/api/archmage/archive", "/api/archmage/stop",
              "/api/archmage/unwait", "/api/archmage/pick", "/api/needs/dismiss", "/api/needs/finish", "/api/open-items", "/api/jobs/j0123abc/stop", "/api/rules/012345abcdef/stop",
              "/api/line/l1/plan", "/api/line/l1/close", "/api/check/text/c1/undo", "/api/notation/abcdef/accept", "/api/flag/fig-1/fix",
              "/api/finding/f1/confirm", "/api/experiment/e1/force", "/api/experiment/e1/fix")
SAID = "Open the address `lab serve` printed"   # the session's refusal, not an older check's


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


class OwnerSession(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        import owner
        owner.CODES.clear(); owner.SESSIONS.clear()
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        if self._testMethodName in ("test_refusal_leaves_cast_json", "test_writer_buttons_bind_the_click_to_the_shown_rewording"):   # nothing mocked: the real handler behind the refusal
            return
        self.acts = {}
        for obj, name in ((server.experiment, "approve"), (server.commitlib, "do_commit"), (server.commitlib, "do_push"), (server, "cast_post"), (server, "adv_post"), (server, "lab_launch")):
            p = mock.patch.object(obj, name, return_value={} if name != "approve" else None); self.acts[name] = p.start(); self.addCleanup(p.stop)

    def open(self, path, body=None, owner=None, site="same-origin", origin=None):
        """The status, the Location header and the body of a request (a POST when body is given), as a browser on the Lab's page sends it."""
        h = {"Content-Type": "application/json"}
        if path.startswith("/owner/"):
            h.update({"Sec-Fetch-Dest": "document", "User-Agent": "Mozilla/5.0"})
        if site:
            h["Sec-Fetch-Site"] = site
        if owner is not None:
            h["X-Lab-Owner"] = owner
        if origin:
            h["Origin"] = origin
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=None if body is None else json.dumps(body).encode(), headers=h)
        try:
            r = urllib.request.build_opener(Stay).open(req)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, r.headers.get("Location") or "", r.read().decode("utf-8", "replace")

    def session(self):
        import owner
        code, loc, _ = self.open(owner.login_url(self.port).split(str(self.port), 1)[1])
        self.assertEqual(code, 302)
        self.assertTrue(loc.startswith("/#owner="), loc)
        return loc.split("=", 1)[1]

    def test_owner_acts_refused_without_session(self):
        for path in OWNER_ONLY:
            code, _, body = self.open(path, dict(msg=0, k=0, thread="t", text="x", token="t"))
            self.assertEqual(code, 403, path + " " + body)
            self.assertIn(SAID, body, path)
        for name, m in self.acts.items():
            self.assertFalse(m.called, name)

    def test_build_only_the_paper_shown_once(self):
        session, path = self.session(), "/api/paper/a/build"
        with mock.patch("papers_web.build", return_value={"error": "failed"}) as build:
            for body in ({}, {"once": server.token_add("paper-build:b")}, []):
                self.assertEqual(self.open(path, body, owner=session)[0], 403)
            q = dict(once=server.token_add("paper-build:a"), name="b", args=["-shell-escape"])
            code, _, body = self.open(path, q, owner=session)
            self.assertEqual(code, 200)
            import owner
            retry_tok = json.loads(body)["once"]
            self.assertIsNone(server.token_take(retry_tok))
            self.assertEqual(server.token_take(retry_tok, owner=owner.secret_digest(session))[0], "paper-build:a")
            self.assertEqual(self.open(path, q, owner=session)[0], 403)
            build.assert_called_once_with("a")

    def test_rule_stop_reaches_the_handler_only_for_an_owner(self):
        with mock.patch.object(server, "rule_stop", return_value=None) as stop:
            path = "/api/rules/012345abcdef/stop"
            self.assertEqual(self.open(path, {})[0], 403)
            stop.assert_not_called()
            code, _, body = self.open(path, {}, owner=self.session())
            self.assertEqual((code, json.loads(body)), (200, {"ok": True}))
            stop.assert_called_once_with("012345abcdef")

    def test_the_owner_clears_one_usage_pause_and_its_held_runs(self):
        U, path = server.usage_resume, "/api/usage-pause/clear"
        kept = server.rules.load()
        self.addCleanup(lambda: server.rules.change(lambda items: (items.clear(), items.extend(kept))))
        self.addCleanup(lambda: [U.clear(server.STATE, f) for f in ("claude", "chatgpt")])
        later = server.time.time() + 86400
        for family in ("claude", "chatgpt"):
            U.record(server.STATE, family, later)
        held = [dict(id=f"j000000{n}", kind="job", who="worker", status="waiting", not_before=later, usage_family=f, note="paused", usage_resumes=1) for n, f in enumerate(("claude", "chatgpt"))]
        server.rules.change(lambda items: (items.clear(), items.extend(held)))
        self.assertEqual(self.open(path, dict(family="claude"))[0], 403)
        self.assertEqual(sorted(U.active(server.STATE)), ["chatgpt", "claude"])
        session = self.session()
        for bad in ({}, [], dict(family="gemini"), dict(family=["claude"])):
            self.assertIn("error", json.loads(self.open(path, bad, owner=session)[2]))
        code, _, body = self.open(path, dict(family="claude"), owner=session)
        self.assertEqual((code, json.loads(body)), (200, {"ok": True}))
        self.assertEqual(list(U.active(server.STATE)), ["chatgpt"])
        free, still = server.rules.load()
        self.assertEqual((free["not_before"], free["note"], "usage_family" in free), (0, None, False))
        self.assertEqual((still["not_before"], still["usage_family"]), (later, "chatgpt"))
        server.castlib.write_atomic(os.path.join(server.STATE, U.STATE_FILE), json.dumps({"claude": dict(until=later)}))   # the field of an older file
        self.assertTrue(server.castlib.usage_paused("claude"))
        self.assertEqual(json.loads(self.open(path, dict(family="claude"), owner=session)[2]), {"ok": True})
        self.assertFalse(server.castlib.usage_paused("claude"))

    def test_only_authenticated_notation_replies_bypass_the_limit(self):
        web = server.notation_web
        cid, session = "abcdef", self.session()
        rec = dict(id=cid, title="Vectors", thread=dict(cid="proof", tid="thread"))
        with mock.patch.object(web.N, "load", return_value=rec), mock.patch.object(web, "note"), \
                mock.patch.object(server, "adv_thread", return_value={"id": "thread"}), \
                mock.patch.object(server, "adv_start", return_value=None) as send:
            payload = dict(text="What about units?", owner_chat=True, token=server.token_add("notation:" + cid))
            self.assertEqual(self.open("/api/notation/abcdef/write", payload)[0], 403)
            send.assert_not_called()
            for act, exempt in (("write", True), ("redo", False)):
                payload["token"] = server.token_add("notation:" + cid)
                code, _, body = self.open("/api/notation/abcdef/" + act, payload, owner=session)
                self.assertEqual((code, json.loads(body)), (200, {"ok": True}))
                self.assertIs(send.call_args.kwargs["owner_chat"], exempt)
                send.reset_mock()

    def test_refusal_leaves_cast_json(self):
        reg = server.castlib.REGISTRY
        with open(reg, "rb") as f:
            before = f.read()
        code, _, body = self.open("/api/cast/citations/settings", dict(may_interrupt=False))
        self.assertEqual(code, 403, body)
        self.assertIn(SAID, body)
        with open(reg, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_advisor_ask_stays_open(self):
        code, _, _ = self.open("/api/advisor/citations/ask", dict(question="q"), site=None)   # as tools/ask.py sends it
        self.assertEqual(code, 200)
        self.assertEqual(self.acts["adv_post"].call_args[0][:2], ("citations", "ask"))

    def test_origin_of_another_port_refused(self):
        other = f"http://127.0.0.1:{self.port + 1}"
        self.assertEqual(self.open("/api/advisor/citations/ask", dict(question="q"), site=None, origin=other)[0], 403)
        self.assertFalse(self.acts["adv_post"].called)
        self.assertEqual(self.open("/api/advisor/citations/ask", dict(question="q"), site=None, origin=f"http://localhost:{self.port}")[0], 200)

    def test_owl_questions_render_as_markdown_without_a_model(self):
        owner = self.session()
        path = "/api/chat-markdown"
        with mock.patch.object(server, "ask_owl") as ask:
            code, _, body = self.open(path, dict(texts=["**hello**", "<script>"]), owner=owner)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["html"], ["<p><strong>hello</strong></p>", "<p>&lt;script&gt;</p>"])
            for texts in (["x"] * 31, ["x" * 20001], [None], "text"):
                self.assertEqual(self.open(path, dict(texts=texts), owner=owner)[0], 400)
            ask.assert_not_called()

    def test_advisor_ask_not_from_another_site(self):
        for site, code in (("cross-site", 403), ("same-site", 403), ("same-origin", 200), ("none", 200)):
            with self.subTest(site):
                self.assertEqual(self.open("/api/advisor/citations/ask", dict(question="q"), site=site)[0], code)
        self.assertEqual(self.acts["adv_post"].call_count, 2)
        s = self.session()   # the owner's own page asks the owl; the same request from another site is refused by its site, even with the owner's header
        with mock.patch.object(server, "ask_owl", return_value=("an answer", None)) as owl:
            self.assertEqual(self.open("/api/ask", dict(question="q"), owner=s)[0], 200)
            code, _, body = self.open("/api/ask", dict(question="q"), owner=s, site="cross-site")
            self.assertEqual(code, 403)
            self.assertIn("not sent by a browser from the Lab's own page", body)
            self.assertEqual(owl.call_count, 1)

    def test_ask_tool_still_asks(self):   # tools/ask.py sends neither Sec-Fetch-Site nor Origin
        import ask
        with mock.patch.object(ask, "port", return_value=self.port):
            self.assertEqual(ask.call("/api/advisor/citations/ask", dict(question="q")), {})
        self.assertEqual(self.acts["adv_post"].call_args[0][:2], ("citations", "ask"))

    def test_body_length_checked_before_reading(self):
        import http.client
        for path in ("/api/experiment/e1/hand", "/api/advisor/citations/ask"):
            for n, code in (("-1", 400), ("abc", 400), (None, 400), ("4097" if path.endswith("hand") else str((8 << 20) + 1), 413),
                            ("9" * 5000, 413)):   # more digits than Python turns into a number: refused by its length, not by a failed conversion
                with self.subTest(path=path, n=n):
                    c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                    c.putrequest("POST", path)
                    c.putheader("Content-Type", "application/json")
                    if n is not None:
                        c.putheader("Content-Length", n)
                    c.endheaders()   # no body is sent: a server that read it would wait, and the test would time out
                    self.assertEqual(c.getresponse().status, code)
                    c.close()
        self.assertFalse(self.acts["lab_launch"].called)
        self.assertFalse(self.acts["adv_post"].called)

    def test_code_works_once_and_expires(self):
        import owner
        path = owner.login_url(self.port).split(str(self.port), 1)[1]
        self.assertEqual(self.open(path)[0], 302)
        self.assertEqual(self.open(path)[0], 403)
        path = owner.login_url(self.port).split(str(self.port), 1)[1]
        with mock.patch.object(owner.time, "monotonic", return_value=owner.time.monotonic() + 601):
            self.assertEqual(self.open(path)[0], 403)

    def test_session_passes_wrong_header_refused(self):
        s = self.session()
        self.assertEqual(self.open("/api/commit", dict(files=[], token="fp", once=self.once("commit:fp")), owner=s)[0], 200)
        self.assertTrue(self.acts["do_commit"].called)
        self.assertEqual(self.open("/api/commit/push", {}, owner=s + "x")[0], 403)
        self.assertEqual(self.open("/api/commit/push", {}, owner="é")[0], 403)
        self.assertEqual(self.open("/api/commit/push", {}, owner=s, site=None)[0], 403)   # a session still needs the page's own request
        self.assertFalse(self.acts["do_push"].called)

    def once(self, name):
        """A one-time token as a page served to a browser carries it."""
        with mock.patch.object(server.REQ, "browser", True, create=True):
            return server.approve_token(name)

    def test_archmage_thread_actions(self):
        home = self.enterContext(tempfile.TemporaryDirectory(dir=server.STATE))
        self.enterContext(mock.patch.object(server, "ARCH_FILE", os.path.join(home, "archmage.json")))
        s = self.session()
        def post(act, **q):
            return json.loads(self.open("/api/archmage/" + act, q, owner=s)[2])
        tid = post("new", title="A topic")["thread"]
        self.assertEqual(server.arch_view(tid)["threads"][1]["title"], "A topic")
        for bad in (dict(title="bad"), dict(thread="other", title="bad"), dict(thread=tid, title="  "), dict(thread=tid, title=["x"])):
            self.assertIn("error", post("rename", was="A topic", **bad))
        self.assertIn("error", post("archive", thread=tid, archived="no"))
        self.assertTrue(post("rename", thread=tid, was="A topic", title="Updated")["ok"])
        for flag in (True, False):
            self.assertTrue(post("archive", thread=tid, archived=flag)["ok"])
            thread = server.arch_view(tid)["threads"][1]
            self.assertEqual((thread["title"], thread["archived"]), ("Updated", flag))
            self.assertEqual(server.arch_view()["threads"][0]["title"], "Main")

    def test_writer_buttons_bind_the_click_to_the_shown_rewording(self):
        from pathlib import Path
        home = self.enterContext(tempfile.TemporaryDirectory(dir=server.PAGES))
        self.enterContext(mock.patch.multiple(server, PAGES=home, ADV_DIR=home, rw_record=mock.DEFAULT))
        self.enterContext(mock.patch.dict(server.APPROVE_TOKENS, clear=True))
        import project
        self.enterContext(mock.patch.object(project, "PAGES", home))
        page = Path(home, "words.md")
        page.write_text("Old words.\n")
        text = "```rewrite\npage: words.md\n--- old\nOld words.\n--- new\nNew words.\n```"
        tid = server.adv_new("writer", "Words")["id"]
        server.adv_change("writer", lambda d: server.adv_thread(d, tid)["chat"].append(dict(role="advisor", text=text)))
        s = self.session()
        path = "/api/advisor/writer/"

        def buttons(who=s, site="same-origin"):
            html = json.loads(self.open(path + "thread/" + tid, owner=who, site=site)[2])["chat"][0]["html"]
            return dict(re.findall(r'data-rw="(\w+)"[^>]*data-once="([^"]+)"', html))

        def click(action, once, **more):
            q = dict(thread=tid, msg=0, k=0, once=once)
            q.update(more)
            return json.loads(self.open(path + action, q, owner=s)[2])

        self.assertFalse(buttons(None))
        self.assertFalse(buttons(site="cross-site"))
        shown = buttons()
        self.assertEqual(set(shown), {"place", "dismiss"})
        self.assertEqual(shown, buttons())
        self.assertEqual(self.open(path + "place", dict(thread=tid, msg=0, k=0, once=shown["place"]), owner=s, site="cross-site")[0], 403)
        for key in ("msg", "k"):
            for bad in (-1, False, 0.1, "0"):
                self.assertIn("error", click("place", shown["place"], **{key: bad}))
        self.assertIn("error", click("place", None))
        self.assertIn("error", click("dismiss", shown["place"]))
        self.assertIn("error", click("place", shown["place"]))
        place = buttons()["place"]
        page.write_text("Old words.\nOwner edit.\n")
        self.assertIn("error", click("place", place))
        self.assertEqual(page.read_text(), "Old words.\nOwner edit.\n")
        self.assertNotIn("rewrites", server.adv_thread(server.adv_state("writer"), tid)["chat"][0])
        self.assertTrue(click("place", buttons()["place"])["ok"])
        self.assertEqual(page.read_text(), "New words.\nOwner edit.\n")
        self.assertIn("error", click("undo", None))
        self.assertTrue(click("undo", buttons()["undo"])["ok"])
        self.assertEqual(page.read_text(), "Old words.\nOwner edit.\n")
        self.assertIn("error", click("dismiss", shown["dismiss"]))
        dismiss = buttons()["dismiss"]
        server.adv_change("writer", lambda d: server.adv_thread(d, tid)["chat"][0].update(text=text.replace("New", "Other")))
        self.assertIn("error", click("dismiss", dismiss))
        self.assertTrue(click("dismiss", buttons()["dismiss"])["ok"])
        self.assertFalse(buttons())
        server.adv_change("writer", lambda d: server.adv_thread(d, tid)["chat"].append(dict(role="advisor", text=text.replace("words.md", "../outside.md"))))
        html = json.loads(self.open(path + "thread/" + tid, owner=s, site="same-origin")[2])["chat"][1]["html"]
        self.assertNotIn('data-rw="place"', html)
        once = re.search(r'data-rw="dismiss"[^>]*data-once="([^"]+)"', html)[1]
        self.assertTrue(click("dismiss", once, msg=1)["ok"])

    def test_commit_and_push_need_a_token_of_a_page_load(self):
        """The commit and the push need a one-time token that only a page load in a browser gets: none, a wrong one,
        one of another state of the page, or one used before is refused; the commit page's own token works once."""
        s, fp = self.session(), server.commitlib.changes()["token"]
        for once in (None, "", "wrong", self.once("commit:other"), self.once("push:" + fp)):
            code, _, body = self.open("/api/commit", dict(files=["a"], message="m", token=fp, once=once), owner=s)
            self.assertEqual(code, 403, body)
            self.assertIn("Load the page again", body)
        self.assertFalse(self.acts["do_commit"].called)
        h = {"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document", "User-Agent": "Mozilla/5.0"}   # unauthenticated page load gets no token
        unauth = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}/commit", headers=h)).read().decode()
        self.assertIn('data-once=""', unauth)
        h["Cookie"] = f"lab_owner={s}"   # the commit page, opened in the owner's browser
        page = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}/commit", headers=h)).read().decode()
        got = re.search(r'id="cm-form" data-token="([^"]*)" data-once="([^"]+)"', page)
        self.assertTrue(got, "the commit page has no form with a one-time token")
        body = dict(files=["a"], message="m", token=got.group(1), once=got.group(2))
        self.assertEqual(self.open("/api/commit", body, owner=s)[0], 200)
        self.assertTrue(self.acts["do_commit"].called)
        self.assertEqual(self.open("/api/commit", body, owner=s)[0], 403)   # used up
        self.acts["do_commit"].return_value = dict(error="git commit failed")   # a press that committed nothing gets a new token
        r = json.loads(self.open("/api/commit", dict(body, once=self.once("commit:" + got.group(1))), owner=s)[2])
        self.assertEqual(self.open("/api/commit", dict(body, once=r["once"]), owner=s)[0], 200)
        head, ps = server.commitlib.out("rev-parse", "-q", "--verify", "HEAD") or "", server.commitlib.push_state()
        shown = lambda h, b=ps.get("branch"), u=ps.get("upstream"): self.once(f"push:{h}|{b}|{u}")   # what the page showed
        for once in (None, "wrong", self.once("push:" + head), shown("0" * 40), shown(head, "other"), shown(head, u="origin/other"), self.once("commit:" + fp)):
            code, _, body = self.open("/api/commit/push", dict(once=once), owner=s)   # a commit, a branch or an upstream changed since the page was shown
            self.assertEqual(code, 403, body)
            self.assertIn("Load the page again", body)
        self.assertFalse(self.acts["do_push"].called)
        once = shown(head)
        self.assertEqual(self.open("/api/commit/push", dict(once=once), owner=s)[0], 200)
        self.assertEqual(self.acts["do_push"].call_args[0], (head, ps))   # that commit and the upstream checked, not whatever the branch points at by then
        self.assertEqual(self.open("/api/commit/push", dict(once=once), owner=s)[0], 403)


    def forced(self, name, reason="the owner said so <b>now</b>"):
        """A page with a stored start command, nothing approved, and `experiment.py launch --force` run by a Hand."""
        X = server.experiment
        page = os.path.join(server.PAGES, "experiments", name, "index.md")
        os.makedirs(os.path.dirname(page), exist_ok=True)
        with open(page, "w", encoding="utf-8") as f:
            f.write("# A run\n\n## Bars\n\n- B1: it runs.\n\n## Setup\n\n- script: run.py\n")
        self.addCleanup(X.change, lambda d: d.pop(name, None)); self.addCleanup(shutil.rmtree, os.path.dirname(page), True)
        X.make_ready(name, ["echo", "run"], where="local", minutes=1)
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py"), "launch", name, "--force", reason],
                           capture_output=True, text=True, env=dict(os.environ, LAB_DIR=server.project.LAB, HOME=os.path.join(os.path.dirname(server.project.LAB), "home")))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("waits for the owner", r.stdout)
        return X.status(name)["ready"]["force"]

    def page_button(self, name, bid, owner=None):
        """The data of a button on the experiment page as the server serves it to a browser."""
        h = {"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document", "User-Agent": "Mozilla/5.0"}
        if owner:
            h["Cookie"] = f"lab_owner={owner}"
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/experiments/{name}/index.md", headers=h)
        html = urllib.request.urlopen(req).read().decode("utf-8")
        m = re.search(rf'<button [^>]*id="{bid}"[^>]*>', html)
        self.assertTrue(m, html[-3000:])
        return dict(re.findall(r'data-(\w+)="([^"]*)"', m.group(0)))

    def popen(self, **kw):
        """The real lab_launch, and a Popen that starts nothing."""
        lp = mock.patch.object(server, "lab_launch", LAUNCH); lp.start(); self.addCleanup(lp.stop)
        po = mock.patch.object(server.subprocess, "Popen", **(kw or dict(return_value=mock.Mock(pid=4242, wait=lambda: 0)))); self.addCleanup(po.stop)
        return po.start()

    def starts(self, po):
        """The commands the Lab started for an experiment (git, read for the launch record, also goes through Popen)."""
        return [c.args[0] for c in po.call_args_list if c.kwargs.get("start_new_session")]

    def test_forced_launch_waits_for_the_owner(self):
        self.forced("2026-12-20-forced")
        po = self.popen()
        self.assertFalse(server.lab_launch("2026-12-20-forced"))
        server.exp_tick()
        self.assertFalse(po.called)
        server.REQ.browser = True
        try:
            head = "".join(server.exp_header("2026-12-20-forced"))
        finally:
            server.REQ.browser = False
        self.assertIn("&lt;b&gt;now&lt;/b&gt;", head)   # the reason is a Hand's text
        self.assertNotIn("<b>now</b>", head)
        self.assertIn('id="exp-force"', head)

    def test_allowed_written_into_the_record_launches_nothing(self):
        name = "2026-12-20-forged"
        self.forced(name)
        server.experiment.change(lambda d: d[name]["ready"]["force"].update(allowed=True))
        po = self.popen()
        self.assertFalse(server.lab_launch(name))
        self.assertFalse(po.called)

    def test_forged_time_launches_nothing(self):
        name = "2026-12-20-noclick"
        self.forced(name)
        rd = server.experiment.load()[name]["ready"]
        server.experiment.change(lambda d: d[name]["ready"].update(force=dict(reason="x", t="no click")))
        po = self.popen()
        self.assertFalse(server.lab_launch(name))
        server.exp_tick()
        code, _, body = self.open(f"/api/experiment/{name}/force", dict(token="t", cmd=""), owner=self.session())
        self.assertIn("No forced launch", body)
        self.assertIsNone(server.experiment.load()[name].get("ready"))   # a ready record that held a value of the wrong type is none
        server.experiment.change(lambda d: d[name].update(ready=dict(rd, force=dict(reason="x"))))   # no time at all, with the cmd the Approve click passes
        self.assertFalse(server.lab_launch(name, (server.experiment.cost_mark(["echo", "run"]), None)))
        self.assertFalse(po.called)

    def test_forced_launch_needs_the_session_and_the_page(self):
        name = "2026-12-20-click"
        self.forced(name)
        s = self.session()
        po = self.popen()
        b = self.page_button(name, "exp-force", owner=s)
        code, _, body = self.open(f"/api/experiment/{name}/force", dict(token=b["token"], cmd=b["cmd"]))
        self.assertEqual(code, 403, body)
        self.assertIn(SAID, body)
        for q in (dict(cmd=b["cmd"]), dict(token="wrong", cmd=b["cmd"]), dict(token=b["token"], cmd="0" * 16)):
            code, _, body = self.open(f"/api/experiment/{name}/force", q, owner=s)
            self.assertEqual(code, 403, body)
        self.assertFalse(po.called)
        b = self.page_button(name, "exp-force", owner=s)
        code, _, body = self.open(f"/api/experiment/{name}/force", dict(token=b["token"], cmd=b["cmd"]), owner=s)
        self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(body), dict(ok=True))
        self.assertEqual(self.starts(po), [["echo", "run"]])
        self.assertEqual(server.experiment.load()[name]["launch"]["forced"], "the owner said so <b>now</b>")
        code, _, body = self.open(f"/api/experiment/{name}/force", dict(token=b["token"], cmd=b["cmd"]), owner=s)   # the same token again
        self.assertNotIn("ok", json.loads(body))
        self.assertFalse(server.lab_launch(name))
        server.exp_tick()
        self.assertEqual(len(self.starts(po)), 1)
        server.experiment.make_ready(name, ["echo", "run"], where="local", minutes=1)   # asked again while the launch has not ended
        server.experiment.change(lambda d: d[name]["ready"].update(force=dict(reason="again", t=1.0)))
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/experiments/{name}/index.md", headers={"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document", "User-Agent": "Mozilla/5.0", "Cookie": f"lab_owner={s}"})
        self.assertNotIn('id="exp-force"', urllib.request.urlopen(req).read().decode("utf-8"))

    def test_stale_page_launches_nothing(self):
        name = "2026-12-20-stale"
        self.forced(name)
        s = self.session()
        po = self.popen()
        b = self.page_button(name, "exp-force", owner=s)
        server.experiment.change(lambda d: d[name]["ready"]["force"].update(t=d[name]["ready"]["force"]["t"] + 1))   # a new forced request after the page was shown
        code, _, body = self.open(f"/api/experiment/{name}/force", dict(token=b["token"], cmd=b["cmd"]), owner=s)
        self.assertIn("changed since the page was shown", body)
        b = self.page_button(name, "exp-force", owner=s)
        server.experiment.change(lambda d: d[name]["ready"]["force"].update(reason="another reason"))   # the reason changed after the page was shown
        code, _, body = self.open(f"/api/experiment/{name}/force", dict(token=b["token"], cmd=b["cmd"]), owner=s)
        self.assertIn("changed since the page was shown", body)
        self.assertFalse(server.lab_launch(name, (server.experiment.cost_mark(["echo", "run"]), b["cmd"])))   # changed between the check and the start
        b = self.page_button(name, "exp-force", owner=s)
        server.experiment.change(lambda d: d[name]["ready"].update(argv=["echo", "other"]))   # another command after the page was shown
        code, _, body = self.open(f"/api/experiment/{name}/force", dict(token=b["token"], cmd=b["cmd"]), owner=s)
        self.assertIn("changed since the page was shown", body)
        self.assertFalse(server.lab_launch(name, (b["cmd"], b["cmd"])))   # changed between the check and the start
        self.assertFalse(po.called)

    def test_failed_start_is_reported(self):
        name = "2026-12-20-nostart"
        self.forced(name)
        real = subprocess.Popen

        def start(*a, **k):   # the stored command cannot be started; what the record takes from git still runs
            if k.get("start_new_session"):
                raise OSError("no such file")
            return real(*a, **k)
        po = self.popen(side_effect=start)
        s = self.session()
        b = self.page_button(name, "exp-force", owner=s)
        code, _, body = self.open(f"/api/experiment/{name}/force", dict(token=b["token"], cmd=b["cmd"]), owner=s)
        self.assertIn("could not start the command", body)
        self.assertNotIn("again", body)
        self.assertEqual(len(self.starts(po)), 1)
        rec = server.experiment.load()[name]
        self.assertTrue(rec["ended"] and rec["stopped"], rec)   # ended and failed, not "running"
        self.assertEqual(rec["launch"]["exit"], 127)
        self.assertFalse([i for i in server.rules.load() if i.get("because") == server.experiment.RULE_ENDED and i.get("page") == f"experiments/{name}/index.md"])   # nothing to score
        self.assertFalse([i for i in server.rules.load() if i.get("because") == server.experiment.RULE_RUNNING and i.get("page") == f"experiments/{name}/index.md"])   # nothing runs to inspect
        self.forced(name)   # a new forced request is taken
        self.page_button(name, "exp-force", owner=s)

    def test_command_must_be_a_list_of_words(self):
        name = "2026-12-20-str"
        self.forced(name)
        po = self.popen()
        server.experiment.change(lambda d: d[name]["ready"].update(argv="echo run"))
        with mock.patch.object(server.experiment, "missing", return_value=([], False)):
            self.assertFalse(server.lab_launch(name))
        self.assertEqual(self.starts(po), [])

    def test_many_page_loads_keep_other_tokens(self):
        other, tab1, tab2 = self.once("flag:fig-9"), self.once("e-many"), self.once("e-many")
        for _ in range(600):   # what 600 loads of one page in a browser mint
            self.once("e-flood")
        self.assertEqual(server.token_take(other)[0], "flag:fig-9")
        self.assertEqual((server.token_take(tab1)[0], server.token_take(tab2)[0]), ("e-many", "e-many"))   # two tabs of one page
        self.assertLessEqual(len([k for k, _ in server.APPROVE_TOKENS.values() if k == "e-flood"]), server.TOKENS_PER_KEY)

    def test_approve_refuses_a_command_swapped_before_the_start(self):
        name = "2026-12-20-swap"
        self.forced(name)
        po = self.popen()
        X = server.experiment
        cmd = X.cost_mark(X.status(name)["ready"]["argv"])
        self.acts["approve"].side_effect = lambda *a: X.change(lambda d: d[name]["ready"].update(argv=["echo", "other"]))   # an agent, between the approval and the start
        shown = server.shown_mark(X.status(name))
        code, _, body = self.open(f"/api/experiment/{name}/approve", dict(token=self.once(f"{name}:{cmd}|{shown}"), cmd=cmd, shown=shown), owner=self.session())
        self.assertIn("changed since the page was shown", body)
        self.assertNotIn("ok", json.loads(body))
        self.assertEqual(self.acts["approve"].call_args[0][1]["cmd"], cmd)   # the approval keeps the mark of the command shown
        self.assertEqual(self.starts(po), [])

    def test_ordinary_launch_keeps_the_forced_request(self):
        name = "2026-12-20-ordinary"
        self.forced(name)
        po = self.popen()
        with mock.patch.object(server.experiment, "missing", return_value=([], False)):   # ruled and approved meanwhile
            self.assertTrue(server.lab_launch(name))
        ln = server.experiment.load()[name]["launch"]
        self.assertEqual((ln["forced"], ln["force_asked"]), (None, "the owner said so <b>now</b>"))
        self.assertEqual(self.starts(po), [["echo", "run"]])
        self.assertEqual(sorted(i["who"] for i in server.rules.load() if i.get("because") == server.experiment.RULE_RUNNING and i.get("page") == f"experiments/{name}/index.md"), ["resources", "speed"])

    def test_command_stored_during_the_record_is_kept(self):
        name = "2026-12-20-during"
        self.forced(name)
        po = self.popen()
        X = server.experiment
        real = X.provenance

        def swap(*a, **k):   # a tool on the command line stores another command while the Lab makes the record
            X.change(lambda d: d[name]["ready"].update(argv=["echo", "replacement"], t=d[name]["ready"]["t"] + 1))
            return real(*a, **k)
        with mock.patch.object(X, "missing", return_value=([], False)), mock.patch.object(X, "provenance", swap):
            self.assertFalse(server.lab_launch(name))
        rec = X.load()[name]
        self.assertEqual((rec["ready"]["argv"], rec["ready"]["done"], rec.get("launch")), (["echo", "replacement"], False, None))   # still waits for its approval
        self.assertEqual(self.starts(po), [])

    def test_approve_starts_only_the_command_shown(self):
        name = "2026-12-20-approve"
        self.forced(name)
        po = self.popen()
        X = server.experiment
        server.REQ.browser = True
        try:   # the button as the page renders it for this stored command
            cmd = X.cost_mark(X.status(name)["ready"]["argv"])
            tok, old = server.approve_token(f"{name}:{cmd}"), server.approve_token(name)
        finally:
            server.REQ.browser = False
        X.change(lambda d: d[name]["ready"].update(argv=["echo", "other"]))
        s = self.session()
        code, _, body = self.open(f"/api/experiment/{name}/approve", dict(token=tok, cmd=cmd), owner=s)
        self.assertIn("changed since the page was shown", body)
        code, _, body = self.open(f"/api/experiment/{name}/approve", dict(token=old), owner=s)   # a token bound to the name alone, with a command stored
        self.assertIn("changed since the page was shown", body)
        self.assertFalse(self.acts["approve"].called)
        self.assertFalse(po.called)

    def test_approve_without_a_command_is_ok(self):
        name = "2026-12-20-nocmd"
        self.addCleanup(server.experiment.change, lambda d: d.pop(name, None))
        server.experiment.make_ready(name, None)
        po = self.popen()
        shown = server.shown_mark(server.experiment.status(name))
        code, _, body = self.open(f"/api/experiment/{name}/approve", dict(token=self.once(f"{name}|{shown}"), cmd="", shown=shown), owner=self.session())
        self.assertEqual(json.loads(body), dict(ok=True))
        self.assertEqual(self.starts(po), [])

    def test_new_conversation_keeps_chat_when_copy_fails(self):
        raw = json.dumps(dict(session="s", chat=[dict(role="owner", text="hi")], waiting=[]))
        old = open(server.ARCH_FILE).read() if os.path.exists(server.ARCH_FILE) else None   # the chat of the shared test Lab comes back as it was
        self.addCleanup(lambda: server.castlib.write_atomic(server.ARCH_FILE, old) if old is not None else os.path.exists(server.ARCH_FILE) and os.remove(server.ARCH_FILE))
        with open(server.ARCH_FILE, "w") as f:
            f.write(raw)
        with mock.patch.object(server, "arch_archive", side_effect=OSError("disk full")):
            code, _, body = self.open("/api/archmage/new", {}, owner=self.session())
        self.assertIn("disk full", body)
        self.assertEqual(open(server.ARCH_FILE).read(), raw)


class Terminal(io.StringIO):
    def isatty(self):
        return True


def printed(out, n=1):
    for _ in range(100):   # the address is printed by a thread of its own
        if len(re.findall(r"http://127\.0\.0\.1:0/owner/\S+", out.getvalue())) >= n:
            return True
        time.sleep(0.05)
    return False


@unittest.skipUnless(hasattr(signal, "SIGUSR1"), "no SIGUSR1 on this system")
class OpenSignal(unittest.TestCase):
    def setUp(self):
        import owner
        self.owner = owner
        self.addCleanup(signal.signal, signal.SIGUSR1, signal.getsignal(signal.SIGUSR1))
        owner.install(0)

    def test_signal_while_the_lock_is_held_waits_for_it(self):
        out = Terminal()
        with contextlib.redirect_stdout(out):
            with self.owner.LOCK:   # the main thread inside login_url, as at start-up
                os.kill(os.getpid(), signal.SIGUSR1)
                time.sleep(0.2)
                self.assertEqual(out.getvalue(), "")
            self.assertTrue(printed(out))

    def test_many_signals_keep_few_codes_and_the_printer(self):
        out = Terminal()
        with contextlib.redirect_stdout(out):
            for _ in range(10):
                os.kill(os.getpid(), signal.SIGUSR1)
            self.assertTrue(printed(out))
            for _ in range(30):
                self.owner.login_url(0)
            self.assertLessEqual(len(self.owner.CODES), 20)
            n = len(re.findall(r"/owner/", out.getvalue()))
            os.kill(os.getpid(), signal.SIGUSR1)
            self.assertTrue(printed(out, n + 1))

    def test_a_signal_makes_no_address_where_the_output_is_a_log(self):
        self.owner.CODES.clear()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            os.kill(os.getpid(), signal.SIGUSR1)
            for _ in range(100):
                if out.getvalue().endswith("\n"):
                    break
                time.sleep(0.05)
        self.assertIn("lab pair", out.getvalue())
        self.assertNotIn("/owner/", out.getvalue())
        self.assertEqual(self.owner.CODES, {})


sys.path.insert(0, APP)
import lab  # noqa: E402


@unittest.skipUnless(hasattr(signal, "SIGUSR1"), "no SIGUSR1 on this system")
class OpenCommand(unittest.TestCase):
    """lab open signals only this Lab's own server; os.kill is patched, so nothing is signalled for real."""
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="lab-test-open-")
        self.addCleanup(shutil.rmtree, self.state, True)
        for p in (mock.patch.object(server, "STATE", self.state), mock.patch.dict(os.environ)):
            p.start(); self.addCleanup(p.stop)
        self.kill = mock.patch("os.kill").start(); self.addCleanup(mock.patch.stopall)

    def run_open(self, st, proc=None, fake=None):
        with open(os.path.join(self.state, "server.json"), "w") as f:
            json.dump(st, f)
        real_isdir, real_open = os.path.isdir, open

        def fake_open(path, *a, **k):
            if str(path).startswith("/proc/"):
                if (fake or {}).get(path) is None:
                    raise OSError(path)
                return io.BytesIO(fake[path])
            return real_open(path, *a, **k)
        with mock.patch("os.path.isdir", lambda p: proc if p == "/proc" else real_isdir(p)), mock.patch.object(lab, "open", fake_open, create=True), \
                mock.patch("os.readlink", lambda p: "/somewhere"), contextlib.redirect_stdout(io.StringIO()):
            try:
                lab.cmd_open(mock.Mock(lab=server.project.LAB))
                return True
            except SystemExit:
                return False

    def signalled(self):
        return [c for c in self.kill.call_args_list if c.args[1:] == (signal.SIGUSR1,)]

    def test_bad_server_json_signals_nothing(self):
        for st in ({"pid": -1}, {"pid": 0}, {"pid": True}, {"pid": "123"}, [123], {"pid": -1, "started": time.time()}):
            self.assertFalse(self.run_open(st, proc=False), st)
        self.assertFalse(self.run_open({"pid": os.getpid()}, proc=False))   # no start time without /proc
        self.assertEqual(self.signalled(), [])
        self.assertFalse(any(c.args[0] <= 0 for c in self.kill.call_args_list))

    def test_an_agent_signals_nothing(self):
        st = {"pid": 4242, "started": time.time(), "open_signal": "SIGUSR1"}
        ours = {"/proc/4242/cmdline": b"python\0/app/lab.py\0serve\0" + os.fsencode(server.project.LAB) + b"\0", "/proc/4242/environ": b""}
        with mock.patch.object(server, "pid_alive", return_value=True), mock.patch.dict(os.environ, LAB_SENT_BY="archmage"):
            self.assertFalse(self.run_open(st, proc=True, fake=ours))
        self.assertEqual(self.signalled(), [])

    def test_pid_alive_refuses_whole_groups(self):
        for pid in (-1, 0, True, "-1"):
            self.assertFalse(server.pid_alive(pid))
        self.kill.assert_not_called()

    def test_only_this_labs_serve_on_proc(self):
        lab_dir, pid = server.project.LAB, 4242
        st = {"pid": pid, "started": time.time(), "open_signal": "SIGUSR1"}
        ours = b"python\0/app/lab.py\0serve\0" + os.fsencode(lab_dir) + b"\0"
        with mock.patch.object(server, "pid_alive", return_value=True):
            for marker in ({}, {"open_signal": True}, {"open_signal": "SIGTERM"}):
                legacy = dict(pid=pid, started=time.time(), **marker)
                self.assertFalse(self.run_open(legacy, proc=True, fake={f"/proc/{pid}/cmdline": ours, f"/proc/{pid}/environ": b""}))
            for cmd, env in ((b"/usr/bin/code-server\0serve\0" + os.fsencode(lab_dir) + b"\0", b""),
                             (b"python\0/app/lab.py\0serve\0/other/lab\0", b"HOME=/h\0"),
                             (b"python\0/app/lab.py\0serve\0", b"LAB_DIR=/other/lab\0"),
                             (ours, None)):
                self.assertFalse(self.run_open(st, proc=True, fake={f"/proc/{pid}/cmdline": cmd, f"/proc/{pid}/environ": env}), cmd)
            self.assertEqual(self.signalled(), [])
            self.assertTrue(self.run_open(st, proc=True, fake={f"/proc/{pid}/cmdline": ours, f"/proc/{pid}/environ": b"HOME=/h\0"}))
            self.assertTrue(self.run_open(st, proc=True, fake={f"/proc/{pid}/cmdline": b"python\0/app/lab.py\0serve\0", f"/proc/{pid}/environ": b"LAB_DIR=" + os.fsencode(lab_dir) + b"\0"}))
        self.assertEqual(self.signalled(), [mock.call(pid, signal.SIGUSR1)] * 2)

    @unittest.skipIf(os.path.isdir("/proc"), "the start-time check is the one without /proc")
    def test_good_server_json_signals_once(self):
        stand = os.path.join(self.state, "lab.py")   # a stand-in for the server: lab.py run with serve, which only sleeps
        with open(stand, "w") as f:
            f.write("import time; time.sleep(30)\n")
        lab_dir = server.project.LAB
        procs = dict(other=["sleep", "30"], planted=[sys.executable, "-c", "import time; time.sleep(30)", f"x {stand} serve {lab_dir}"],
                     elsewhere=[sys.executable, stand, "serve", "/other/lab"], ours=[sys.executable, stand, "serve", os.path.basename(lab_dir), "--port", "1"])
        for name, cmd in procs.items():   # started here, so their start times are known; os.kill is patched all the same
            p = procs[name] = subprocess.Popen(cmd, cwd=os.path.dirname(lab_dir))
            self.addCleanup(p.wait); self.addCleanup(p.terminate)
        self.addCleanup(mock.patch.stopall)   # unpatch os.kill first, so terminate is real
        time.sleep(0.3)
        for name in ("other", "planted", "elsewhere"):
            self.assertFalse(self.run_open({"port": 0, "open_signal": "SIGUSR1", "pid": procs[name].pid, "started": time.time()}, proc=False), name)
        self.assertTrue(self.run_open({"port": 0, "open_signal": "SIGUSR1", "pid": procs["ours"].pid, "started": time.time()}, proc=False))
        self.assertEqual(self.signalled(), [mock.call(procs["ours"].pid, signal.SIGUSR1)])
        # a framework Python of macOS shows in ps as .../Python.app/Contents/MacOS/Python: the same server, named with a capital
        cap = subprocess.Popen([os.path.join(os.path.dirname(sys.executable), "Python"), stand, "serve", lab_dir], executable=sys.executable)
        self.addCleanup(cap.wait); self.addCleanup(cap.terminate)
        self.addCleanup(mock.patch.stopall)
        time.sleep(0.3)
        self.assertTrue(self.run_open({"port": 0, "open_signal": "SIGUSR1", "pid": cap.pid, "started": time.time()}, proc=False))
        self.assertEqual(self.signalled()[1:], [mock.call(cap.pid, signal.SIGUSR1)])


if __name__ == "__main__":
    unittest.main()
