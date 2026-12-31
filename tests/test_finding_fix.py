"""Fix or discuss one authenticated blocking point. Exercise the POST without opening a socket."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
import test_judge_first as J  # noqa: E402
import server  # noqa: E402
import logbook  # noqa: E402
import owner  # noqa: E402

X = server.experiment


class FindingFix(J.Base):
    def setUp(self):
        super().setUp()
        J.ready()
        me = dict(kind="rule", id="judge", rule_run="judge", who="referee", t=1)
        row = dict(run="abcdef123456", who="referee", started=2, status="done", name="Review", page=J.PAGE,
                   ruling="not yet", blocking=["first <point>", "second point", "hidden\u200bpoint"], to_fix=["extra note"])
        self.enterContext(mock.patch.dict(logbook.JUDGE_POINTS, clear=True))
        self.enterContext(mock.patch.object(owner, "SESSIONS", ["session"]))
        self.enterContext(mock.patch.object(server.REQ, "browser", True, create=True))
        with mock.patch.object(logbook, "caller", return_value=me):
            self.assertEqual(logbook.post(dict(state=server.STATE, row=row), "key"), dict(ok=True))

    def tokens(self):
        head = "".join(server.exp_header(J.NAME))
        self.assertNotIn("first <point>", head)
        return re.findall(r'data-fix-point="[0-9]+"[^>]*data-token="([^"]+)"', head)

    def click(self, token, point=0, session="session", site="same-origin", origin="http://localhost:8000", **body):
        h = server.H.__new__(server.H)
        h.path = f"/api/experiment/{J.NAME}/fix-point/{point}"
        h.server = mock.Mock(server_address=("127.0.0.1", 8000))
        data = json.dumps(dict(token=token, **body)).encode()
        h.headers = {"Host": "localhost:8000", "Origin": origin, "Sec-Fetch-Site": site,
                     "Content-Length": str(len(data)), "X-Lab-Owner": session}
        h.rfile = io.BytesIO(data)
        h.send = mock.Mock()
        h.do_POST()
        return h.send.call_args.kwargs.get("code", 200)

    def discuss(self, token, point=0, session="session", site="same-origin", action="blocking", **kw):
        raw = json.dumps(dict(name=J.NAME, point=point, token=token, **kw)).encode()
        h = mock.Mock(path=f"/api/advisor/referee/{action}", rfile=io.BytesIO(raw),
                      headers={"Content-Length": str(len(raw)), "X-Lab-Owner": session, "Sec-Fetch-Site": site})
        server.H.do_POST(h)
        return json.loads(h.send.call_args.args[0])

    def discussion_tokens(self):
        return re.findall(r'data-judge-point="[0-9]+"[^>]*data-token="([^"]+)"', "".join(server.exp_header(J.NAME)))

    def test_read_only_draft_does_not_start_a_judge_fix_round(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(dir=server.STATE))
        self.enterContext(mock.patch.object(server, "ADV_DIR", folder))
        self.enterContext(mock.patch.object(server, "ADV_RUNS", {}))
        worker = self.enterContext(mock.patch.object(server.threading, "Thread"))
        tid = self.discuss(self.discussion_tokens()[0])["thread"]
        view = server.adv_thread_view("referee", tid, clicks=True)
        request = dict(action="draft", thread=tid)
        self.assertIn("error", self.discuss(view["send_token"], **request))
        self.assertIn("error", self.discuss(view["hand_token"], session="", **request))
        worker.assert_not_called()
        self.assertTrue(self.discuss(view["hand_token"], **request)["ok"])
        launch = worker.call_args.kwargs
        answer = dict(answer="Try this.", err=None, model="sonnet", tin=1, tout=1, cost=0)
        with mock.patch.object(server, "arch_guard", return_value=([], None)), \
                mock.patch.object(server, "claude_follow", return_value=answer) as follow, \
                mock.patch.object(server.castlib, "log_put"):
            launch["target"](*launch["args"])
        cmd = follow.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--tools") + 1], "Read,Grep,Glob")
        self.assertIn("first <point>", cmd[cmd.index("-p") + 1])
        self.assertNotIn("second point", cmd[cmd.index("-p") + 1])
        current = server.adv_thread_view("referee", tid, clicks=True)
        self.assertTrue(current["chat"][-1]["hand"])
        logbook.JUDGE_POINTS.clear()
        self.assertIn("error", self.discuss(current["hand_token"], **request))
        worker.return_value.start.assert_called_once()
        self.assertFalse(owner.fix_rounds(X, J.NAME))
        self.assertFalse(X.load()[J.NAME].get("approval"))

    def test_discuss_one_authenticated_point(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(dir=server.STATE))
        self.enterContext(mock.patch.object(server, "ADV_DIR", folder))
        self.enterContext(mock.patch.object(server, "ADV_RUNS", {}))
        worker = self.enterContext(mock.patch.object(server.threading, "Thread"))
        for bad in (dict(session=""), dict(site="cross-site"), dict(point=False), dict(point=1), dict(action="new")):
            self.assertIn("error", self.discuss(self.discussion_tokens()[0], **bad))
        self.assertIn("error", self.discuss(self.tokens()[0]))
        a, b = self.discussion_tokens()
        first = self.discuss(a, text="forged", quote="override", who="writer")
        self.assertIn("error", self.discuss(a))
        tid = first["thread"]
        self.assertEqual(self.discuss(first["token"])["thread"], tid)
        t = server.adv_state("referee")["threads"][0]
        self.assertEqual(t["chat"], [])
        self.assertIn("first <point>", t["quote"])
        self.assertNotRegex(t["quote"], "second point|extra note|override|forged")
        self.assertNotIn("send_token", server.adv_thread_view("referee", tid))
        token = server.adv_thread_view("referee", tid, clicks=True)["send_token"]
        worker.assert_not_called()
        self.assertTrue(self.discuss(token, action="send", thread=tid, text="Why?")["ok"])
        worker.return_value.start.assert_called_once()
        got = dict(answer="No ruling.", err=None, model="test", tin=1, tout=1, cost=0)
        with mock.patch.object(server, "arch_guard", return_value=(["--guard"], None)) as guard, \
                mock.patch.object(server, "claude_follow", return_value=got) as follow, \
                mock.patch.object(server.castlib, "log_put") as log:
            server.adv_run("referee", tid, "Why?", "you")
        self.assertEqual(guard.call_args.args[1:], ("reader", "reader"))
        cmd, env = follow.call_args.args[:2]
        self.assertNotIn("LAB_CALLER", env)
        self.assertIn("the Judge", cmd[cmd.index("--append-system-prompt") + 1])
        self.assertEqual(cmd[cmd.index("--tools") + 1], "Read,Grep,Glob")
        self.assertIsNone(log.call_args.args[0].get("ruling"))
        self.assertIn("error", self.discuss(token, action="send", thread=tid, text="Replay"))
        token = server.adv_thread_view("referee", tid, clicks=True)["send_token"]
        logbook.JUDGE_POINTS.clear()
        self.assertEqual(self.discussion_tokens(), [])
        self.assertIn("error", self.discuss(b, point=1))
        self.assertIn("error", self.discuss(token, action="send", thread=tid, text="Changed"))
        worker.return_value.start.assert_called_once()
        self.assertFalse(owner.fix_rounds(X, J.NAME))
        self.assertFalse(X.load()[J.NAME].get("approval"))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_judge_click_uses_discussion_only(self):
        src = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        handler = src[src.rindex('document.addEventListener("click"', 0, src.index('[data-judge-point]')):src.index('all("[data-fix-point]')]
        script = """
const assert = require("node:assert/strict"), mine = () => true;
let click, opened = [], posts = [];
const b = {isConnected:true, dataset:{name:"exp",judgePoint:"1",token:"one"},addEventListener(k,f){click=f;}};
const document = b, advOpen = (...args) => opened.push(args);
async function advPost(...args) { posts.push(args); return {thread:"abc", token:"next"}; }
""" + handler + """
(async () => {
  await click({target:{closest:()=>b}});
  assert.deepEqual(posts,[["referee","blocking",{name:"exp",point:1,token:"one"}]]);
  assert.deepEqual(opened,[["referee","abc"]]);
  assert.equal(b.dataset.token,"next");
  assert.equal(b.disabled,false);
  b.dataset = {builderPoint:"2",token:"new"};
  await click({target:{closest:()=>b}});
  assert.deepEqual(posts[1],["maintainability","finding",{point:2,token:"new"}]);
  assert.deepEqual(opened[1],["maintainability","abc"]);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_uncertain_fix_reloads_instead_of_repeating_the_request(self):
        src = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        start = src.index('all("[data-fix-point]')
        handler = src[src.index("async function submitExperiment"):src.index('if ($("exp-approve"))')] + src[start:src.index("// ---- an experiment page,", start)]
        script = """
const assert = require("node:assert/strict"), msg = {classList:{add(){}}};
let click, posts = 0, reloads = 0;
const b = {dataset:{name:"exp",fixPoint:"1",token:"one"},addEventListener(k,f){click=f;},parentNode:{querySelector:()=>msg}};
const all = () => [b], location = {reload(){reloads++;}};
async function fetch() { posts++; throw Error("offline"); }
""" + handler + """
(async () => {
  await click({currentTarget:b});
  assert.match(msg.textContent, /check whether/i);
  assert.match(b.textContent, /reload/i);
  assert.equal(b.disabled,false);
  await click({currentTarget:b});
  assert.equal(posts,1);
  assert.equal(reloads,1);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run(["node", "-e", script], check=True)

    def test_scoped_round(self):
        a, b = self.tokens()
        self.assertEqual(self.click(b, 1, allow=True, note="forged", request="forged"), 200)
        runs = [r for r in X.rules.load() if r["who"] == "worker"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["because"], X.RULE_FIX)
        self.assertEqual(runs[0]["round"], 1)
        self.assertEqual(owner.fix_rounds(X, J.NAME)[0]["run"], runs[0]["id"])
        request = runs[0]["request"]
        self.assertIn("second point", request)
        self.assertIn("Fix only blocking point 2", request)
        self.assertIn("Change no bar", request)
        for text in ("first <point>", "extra note", "forged"):
            self.assertNotIn(text, request)
        self.assertNotIn("allow", owner.fix_rounds(X, J.NAME)[0])
        self.assertFalse(X.load()[J.NAME].get("approval"))
        J.finish_rule_runs()
        self.assertEqual(self.click(b, 1), 403)
        self.assertEqual(self.click(a), 403)

    def test_guards(self):
        a, b = self.tokens()
        for kw in (dict(session=""), dict(site="cross-site"), dict(origin="http://localhost:8001"), dict(point=1), {}):
            self.assertEqual(self.click(a, **kw), 403)
        self.assertEqual(self.click("", 1), 403)
        self.assertEqual(self.click(b, 2), 403)
        self.assertFalse(owner.fix_rounds(X, J.NAME))

    def test_stale_and_unverified(self):
        a, b = self.tokens()
        with open(os.path.join(J.LAB, "pages", J.PAGE), "a") as f:
            f.write("\n## Other\nChanged\n")
        self.assertEqual(self.click(a), 403)
        server.castlib.log_change("referee", "abcdef123456", lambda row: dict(row, blocking=["forged", "second point"]))
        self.assertFalse(self.tokens())
        self.assertEqual(self.click(b, 1), 403)
        self.assertFalse(owner.fix_rounds(X, J.NAME))

    def test_changed_while_claiming_round(self):
        a, _ = self.tokens()
        change = X.change

        def edit_first(fn):
            change(lambda d: d[J.NAME]["ready"].update(minutes=42))
            return change(fn)

        with mock.patch.object(X, "change", edit_first):
            self.assertEqual(self.click(a), 403)
        self.assertFalse(owner.fix_rounds(X, J.NAME))

    def test_full_round_token_is_separate(self):
        head = "".join(server.exp_header(J.NAME))
        token = re.search(r'id="exp-fix"[^>]*data-token="([^"]+)"', head).group(1)
        self.assertEqual(self.click(token), 403)
        self.assertFalse(owner.fix_rounds(X, J.NAME))

    def test_ruling_inherits_page_from_authenticated_start(self):
        me = dict(kind="rule", id="another", rule_run="another", who="referee", t=1)
        base = dict(run="abcdef123457", who="referee", started=2, name="Review")
        with mock.patch.object(logbook, "caller", return_value=me):
            for row in (dict(base, status="running", page=J.PAGE), dict(base, status="done", ruling="not yet", blocking=["new point"])):
                self.assertEqual(logbook.post(dict(state=server.STATE, row=row), "key"), dict(ok=True))
        tokens = self.tokens()
        self.assertEqual(len(tokens), 1)
        self.assertEqual(self.click(tokens[0]), 200)

    def test_failed_queue_preserves_stuck_and_releases_round_for_fresh_click(self):
        X.stuck_set(J.NAME, "needs a decision")
        before = X.status(J.NAME)["stuck"]
        for refusal in (None, OSError("disk full")):
            token = self.tokens()[0]
            with mock.patch.object(X.rules, "put", return_value=None, side_effect=refusal):
                self.assertEqual(self.click(token), 403)
            self.assertEqual(self.click(token), 403)
            self.assertFalse(owner.fix_rounds(X, J.NAME))
            self.assertEqual(X.status(J.NAME)["stuck"], before)
            self.assertTrue(any(w["name"] == f"Stuck: {J.NAME}" for w in J.open_items()))
        self.assertEqual(self.click(self.tokens()[0]), 200)
        self.assertIsNone(X.status(J.NAME)["stuck"])
        self.assertEqual(len(owner.fix_rounds(X, J.NAME)), 1)

    def test_rollback_does_not_replace_later_edits(self):
        newer = dict(day=X.today(), t=99, n=2, run="other")

        def refuse(*a, **kw):
            def edit(d):
                f = d[J.NAME]["fixer"]
                f["rounds"].append(newer)
                f["stuck"] = dict(text="new issue")
                d[J.NAME]["ready"]["minutes"] = 42
            X.change(edit)
            return None

        token = self.tokens()[0]
        with mock.patch.object(X.rules, "put", refuse):
            self.assertEqual(self.click(token), 403)
        self.assertEqual(owner.fix_rounds(X, J.NAME), [newer])
        self.assertEqual(X.status(J.NAME)["stuck"]["text"], "new issue")
        self.assertEqual(X.load()[J.NAME]["ready"]["minutes"], 42)

    def test_success_only_updates_its_own_round(self):
        X.stuck_set(J.NAME, "original")
        put = X.rules.put
        newer = dict(day=X.today(), t=99, n=2, run="other")

        def enqueue(*a, **kw):
            item = put(*a, **kw)

            def edit(d):
                f = d[J.NAME]["fixer"]
                f["rounds"].append(newer)
                f["stuck"] = dict(text="new issue")
            X.change(edit)
            return item

        token = self.tokens()[0]
        with mock.patch.object(X.rules, "put", enqueue):
            self.assertEqual(self.click(token), 200)
        first, last = owner.fix_rounds(X, J.NAME)
        self.assertEqual(last, newer)
        self.assertEqual(first["run"], X.status(J.NAME)["fixer_live"]["id"])
        self.assertEqual(X.status(J.NAME)["stuck"]["text"], "new issue")

    def test_prior_rollback_during_enqueue_keeps_successful_round_and_grant(self):
        older = dict(day=X.today(), t=99, n=1, by="owner")
        X.change(lambda d: d[J.NAME].setdefault("fixer", {}).update(rounds=[older]))
        put = X.rules.put

        def enqueue(*a, **kw):
            item = put(*a, **kw)
            X.change(lambda d: d[J.NAME]["fixer"]["rounds"].remove(older))
            return item

        with (mock.patch.object(server, "approve_refusal", return_value=None), mock.patch.dict(X.allowed, clear=True),
              mock.patch.object(X.rules, "put", enqueue)):
            self.assertTrue(owner.fix_round(None, J.NAME, dict(note="lower the time", allow=True))["ok"])
            remaining, = owner.fix_rounds(X, J.NAME)
            self.assertEqual(remaining["run"], X.status(J.NAME)["fixer_live"]["id"])
            self.assertEqual(X.allowed[J.NAME], remaining["t"])

    def test_no_permission_or_approval_change_on_full_round_failure(self):
        X.change(lambda d: d[J.NAME].update(approval_cut=123, offered="old"))
        with (mock.patch.object(server, "approve_refusal", return_value=None), mock.patch.dict(X.allowed, clear=True),
              mock.patch.object(X.rules, "put", side_effect=OSError("disk full"))):
            self.assertIn("error", owner.fix_round(None, J.NAME, dict(note="lower the time", allow=True)))
            self.assertNotIn(J.NAME, X.allowed)
        self.assertFalse(owner.fix_rounds(X, J.NAME))
        self.assertEqual(X.load()[J.NAME]["approval_cut"], 123)
        self.assertEqual(X.load()[J.NAME]["offered"], "old")

    def test_no_memory_no_button(self):
        a, _ = self.tokens()
        logbook.JUDGE_POINTS.clear()
        self.assertFalse(self.tokens())
        self.assertIn("Verification expires on restart", "".join(server.exp_header(J.NAME)))
        self.assertEqual(self.click(a), 403)
