"""Tests of "Send the reviewer" on an experiment page: the owner's click queues one rule run of that reviewer on that
page, without a turn of the Archmage, and nobody else's request does.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called; one test drives a headless browser when LAB_CHROMIUM names one)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "app"))
sys.path.insert(0, os.path.join(APP, "tests"))
import test_judge_first as J  # noqa: E402  its Lab (or the one made before it), its page
import server  # noqa: E402
import rules  # noqa: E402

X, NAME = server.experiment, J.NAME
WHO = ("referee", "editor", "proof", "audit", "skeptic")


class ReviewRetry(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_reload_after_an_error_never_resends_the_spent_click(self):
        with open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8") as f:
            js = f.read()
        start = js.index("if (go)", js.index('const go = e.target.closest(".sr-go button")'))
        handler = js[start:js.index('    const b = e.target.closest("button[data-k]")', start)]
        script = """
        const assert = require("node:assert/strict");
        let posts = 0, reloads = 0;
        const location = {reload() { reloads++; }};
        const fetch = async () => {
          if (++posts === 1) throw Error("offline");
          return {json: async () => ({error: "Already queued"})};
        };
        function click(go) {
        """ + handler + """
        }
        (async () => {
          for (let n = 1; n <= 2; n++) {
            const msg = {classList: {add() {}}};
            const go = {dataset: {name: "demo", who: "audit", token: "once"}, parentNode: {querySelector: () => msg}};
            click(go);
            await new Promise(setImmediate);
            assert.equal(go.disabled, false);
            assert.equal(go.textContent, "Reload review");
            click(go);
            assert.equal(reloads, n);
            assert.equal(posts, n);
          }
        })();
        """
        subprocess.run(["node", "-e", script], check=True, timeout=10)


class SummonReview(J.Base):
    def setUp(self):
        super().setUp()
        with open(os.path.join(J.LAB, "pages", J.PAGE), "a", encoding="utf-8") as f:   # a scored page that no reviewer has read
            f.write("\n## Reading\n\nThe error \\(e\\) is small.\n\n## Scored\n\n- **B1**: holds.\n")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude
        p = mock.patch.object(server, "arch_start", return_value=None); self.arch = p.start(); self.addCleanup(p.stop)
        self.addCleanup(J.finish_rule_runs)

    def session(self):
        import owner
        try:
            urllib.request.build_opener(type("Stay", (urllib.request.HTTPRedirectHandler,), dict(redirect_request=lambda *a: None))).open(urllib.request.Request(owner.login_url(self.port), headers={"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document", "User-Agent": "Mozilla/5.0"}))
        except urllib.error.HTTPError as e:
            return e.headers["Location"].split("=", 1)[1]

    def head(self):
        with mock.patch.object(server.REQ, "browser", True, create=True):
            return "".join(server.exp_header(NAME))

    def token(self, who="skeptic"):
        m = re.search(rf'<div class="sr-go"><button[^>]*data-who="{who}"[^>]*data-token="([^"]+)"', self.head())
        return m and m.group(1)

    def click(self, token, who="skeptic", name=NAME, owner=True, site="same-origin", origin=None, **body):
        h = {"Content-Type": "application/json", **({"Sec-Fetch-Site": site} if site else {}), **({"X-Lab-Owner": self.session()} if owner else {}), **({"Origin": origin} if origin else {})}
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/experiment/{name}/review/{who}", data=json.dumps(dict(body, token=token)).encode(), headers=h)
        try:
            r = urllib.request.urlopen(req)
        except urllib.error.HTTPError as e:
            r = e
        text = r.read().decode()
        return r.status, json.loads(text) if text.startswith("{") else text

    def cell(self, who="skeptic", moment="after"):
        label = next(x[3] for x in server.SR_REVIEWS if x[:2] == (who, moment))
        return next((t for t in server.sr_reviews(NAME, X.status(NAME), server.castlib.registry()) if t["name"] == label), None)

    def test_a_click_queues_one_run_of_that_reviewer_on_that_page(self):
        for who in WHO:
            with self.subTest(who=who):
                J.finish_rule_runs()
                self.assertEqual(self.click(self.token(who), who, page="findings/other.md", request="something else"), (200, dict(ok=True)))
                [i] = [i for i in rules.load() if i["status"] == "waiting"]
                self.assertEqual((i["who"], i["page"], i["because"]), (who, J.PAGE, "asked for by you"))
                self.assertIn(f"pages/{J.PAGE}", i["request"])
                self.assertIn(f"--page experiments/{NAME}", i["request"])
                self.assertIn("by a rule", i["request"])   # the words by which the reviewers' common rules tell such a run
                self.assertNotIn("something else", i["request"])
                self.assertNotIn(".py", i["request"])
                self.assertEqual(self.cell(who)["word"], "queued")
                self.assertIsNone(self.token(who), "no second button while it waits")
        self.arch.assert_not_called()

    def test_tracker_receives_the_judges_notes_from_this_launch_only(self):
        X.change(lambda d: d.update({NAME: dict(launch=dict(t=time.time(), judge_notes=[dict(text="check the timezone")]),
                                              ended=time.time(), scored=time.time(), judge_notes=[dict(text="next run")])}))
        self.assertEqual(self.click(self.token("audit"), "audit", notes=["from body"]), (200, dict(ok=True)))
        [item] = [i for i in rules.load() if i["status"] == "waiting"]
        self.assertIn("check the timezone", item["request"])
        self.assertIn("fixed or not fixed", item["request"])
        self.assertNotIn("next run", item["request"])
        self.assertNotIn("from body", item["request"])

    def test_refused_without_the_owner_or_the_token(self):
        tok = self.token()
        for kw in (dict(owner=False), dict(site="cross-site"), dict(site=None), dict(origin="http://other.example")):
            self.assertEqual(self.click(tok, **kw)[0], 403, kw)
        for t in (None, "", "made-up", ["x"], self.token("audit"), server.token_add("review:another-page:skeptic"), server.token_add(f"fix:{NAME}")):
            self.assertEqual(self.click(t)[0], 403, t)
        self.assertEqual(rules.load(), [])
        self.assertEqual(self.click(tok), (200, dict(ok=True)), "a refused request of another did not use up the page's token")
        J.finish_rule_runs()
        self.assertEqual(self.click(tok)[0], 403, "a token works once")
        self.assertEqual(len(rules.load()), 1)

    def test_the_page_carries_no_token_for_a_reader_that_is_no_browser(self):
        self.assertNotRegex("".join(server.exp_header(NAME)), r'class="sr-go"><button[^>]*data-token="[^"]')

    def test_refused_for_another_page_or_character(self):   # each with a token of its own, so that the check behind it answers
        for name, who in (("no-such-page", "skeptic"), (NAME, "worker"), (NAME, "main"), (NAME, "speed"), (NAME, "citations"), (NAME, "nobody")):
            self.assertIn("error", self.click(server.token_add(f"review:{name}:{who}"), who, name)[1], (name, who))
        for name in ("..", "%2e%2e", f"..%2f{NAME}", f"../experiments/{NAME}", ".hidden", "a b".replace(" ", "%20")):
            self.assertNotEqual(self.click(server.token_add(f"review:{name}:skeptic"), name=name)[1], dict(ok=True), name)
        reg = {k: dict(v, subagent=None) if k == "skeptic" else v for k, v in server.castlib.registry().items()}
        with mock.patch.object(server.castlib, "registry", return_value=reg):
            self.assertIsNone(self.token())
            self.assertIn("error", self.click(server.token_add(f"review:{NAME}:skeptic"))[1])
        J.write_page()   # not scored: its reviews are not due
        self.assertIsNone(self.token())
        self.assertIn("error", self.click(server.token_add(f"review:{NAME}:skeptic"))[1])
        self.assertEqual(rules.load(), [])

    def test_one_run_at_a_time(self):
        a, b, c = self.token(), self.token(), self.token()
        self.assertEqual(self.click(a), (200, dict(ok=True)))
        self.assertIn("error", self.click(b)[1])
        rules.change(lambda items: [i.update(status="running", started=time.time()) for i in items])   # started, and not yet in the log
        self.assertEqual(self.cell()["word"], "running")
        self.assertIsNone(self.token())
        self.assertIn("error", self.click(c)[1])
        self.assertEqual(len(rules.load()), 1)
        J.finish_rule_runs()
        rules.put("audit", X.RULE_AFTER, J.PAGE, "x")   # the rule after scoring waits already
        self.assertIn("error", self.click(server.token_add(f"review:{NAME}:audit"), "audit")[1])
        self.assertEqual(len(rules.load()), 2)

    def test_scoring_can_queue_a_review_between_the_page_check_and_the_click_write(self):
        token = self.token("audit")
        put = rules.put

        def race(*args, **kwargs):
            put("audit", X.RULE_AFTER, J.PAGE, "automatic review")
            return put(*args, **kwargs)

        with mock.patch.object(rules, "put", side_effect=race):
            self.assertIn("error", self.click(token, "audit")[1])
        self.assertEqual([i["because"] for i in rules.load()], [X.RULE_AFTER])
        self.assertEqual(self.cell("audit")["word"], "queued")
        J.finish_rule_runs()
        self.assertEqual(self.click(self.token("audit"), "audit"), (200, dict(ok=True)))

    def test_the_first_look_of_the_judge_is_not_shown_as_queued(self):
        t = time.time() - 60
        server.castlib.log_put(server.castlib.record(run=server.castlib.new_run(), who="referee", name="Protocol check", page=J.PAGE, started=t, ended=t, status="done", ruling="may launch", reason="checked"))
        self.assertEqual(self.click(self.token("referee"), "referee"), (200, dict(ok=True)))
        self.assertIn("may launch", self.cell("referee", "before")["word"])
        self.assertEqual(self.cell("referee")["word"], "queued")
        J.finish_rule_runs()
        row = server.castlib.record(run=server.castlib.new_run(), who="referee", name="Protocol check", page=J.PAGE, started=time.time(), status="running", because="asked for by you")
        for change, word in ((dict(), "running"), (dict(ended=time.time() + 1, status="failed"), "review failed")):   # the run he asked for, also one without a ruling
            server.castlib.log_put(dict(row, **change))
            self.assertIn("may launch", self.cell("referee", "before")["word"])
            self.assertEqual(self.cell("referee")["word"], word)
        self.assertIsNotNone(self.token("referee"), "it can be asked for again")

    def test_the_ruling_of_the_run_fills_the_cell(self):
        import logbook
        self.click(self.token())
        [i] = rules.load()
        self.addCleanup(logbook.drop, i["id"])
        me = logbook.give(i["id"], "rule", i["who"], sent_by="rule", because=i["because"], rule_run=i["id"])   # as rule_follow gives it
        row = dict(run=server.castlib.new_run(), who="skeptic", name="Second opinion", status="done", started=time.time(), page=J.PAGE, ruling="fine", reason="The claim stands.")
        self.assertEqual(logbook.post(dict(state=server.STATE, row=row), me["LAB_CALLER"]), dict(ok=True))
        J.finish_rule_runs()
        self.assertEqual((self.cell()["word"], self.cell()["finding"]), ("fine", "The claim stands."))
        self.assertEqual(server.castlib.log_read("skeptic")[-1]["because"], "asked for by you")

    def test_the_button_in_a_browser(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe:
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        import owner
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        click = ('<script>setTimeout(() => { if (location.pathname.includes("experiments")) { const b = document.querySelector(\'.sr-go button[data-who="skeptic"]\');'
                 ' if (b) b.click(); } else location.href = "/experiments/' + NAME + '/"; }, 300);</script></body>')
        real = server.H.send

        def send(h, body, ctype="text/html; charset=utf-8", *a, **k):   # the page as the Lab serves it, and a script that presses its button
            if isinstance(body, str) and ctype.startswith("text/html"):
                import websec
                body = body.replace("</body>", click.replace("<script>", f'<script nonce="{websec.nonce()}">'))
            return real(h, body, ctype, *a, **k)
        with mock.patch.object(server.H, "send", send):
            r = subprocess.run([exe, "--headless", "--no-sandbox", "--disable-gpu", "--user-data-dir=" + os.path.join(d, "profile"), "--virtual-time-budget=20000", "--dump-dom",
                                owner.login_url(self.port)], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual([(i["who"], i["page"], i["status"]) for i in rules.load()], [("skeptic", J.PAGE, "waiting")], r.stderr[-800:])
        self.assertIn("Waits for a free place", r.stdout)   # the page was loaded again
        self.arch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
