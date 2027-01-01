"""Several proposed commits wait in order: each commit on the page brings up the next, at the new head.

    python3 -m unittest tests.test_queued_commits        (from the top of the app; works in temporary repositories)
"""
import atexit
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
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-queued-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

C = server.commitlib
QB = C.queue_builder   # the real one, before a test replaces it


class MessageControls(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_leaving_warns_until_message_edits_are_saved_or_committed(self):
        with open(os.path.join(APP, "app/assets/app.js")) as f:
            js = f.read()
        script = """
const assert = require("node:assert/strict");
const el = () => ({dataset:{}, addEventListener(k, fn) { this[k] = fn; }});
for (const commit of [false, true]) {
  const box = {...el(), value:"initial", defaultValue:"initial"}, next = {...box};
  const controls = {"cm-save":el(),"cm-commit":el(),"cm-form":el(),"cm-msg":box,"cm-done":el()};
  const $ = id => controls[id], all = s => s.includes("textarea") ? [box,next] : [];
  const ticks = () => [{checked:true,value:"file"}], own = () => null, esc = s => s;
  const window = el(), say = () => {}, setTimeout = fn => fn();
  let result = {error:"refused", once:"retry"}, reloaded = false;
  const fetch = async () => ({json:async () => result});
  const warned = () => {
    const event = {preventDefault() { this.prevented = true; }};
    window.beforeunload?.(event);
    return !!event.prevented;
  };
  const location = {reload() { assert.equal(warned(), false); reloaded = true; }};
""" + js[js.index('  const save = $("cm-save")'):js.index('  if ($("cm-push-b"))')] + """
  (async () => {
    const target = commit ? box : next;
    assert.equal(warned(), false);
    target.value = "draft"; target.input();
    assert.equal(warned(), true);
    target.value = target.defaultValue; target.input();
    assert.equal(warned(), false);
    target.value = "draft"; target.input();
    const press = () => commit ? single.click({currentTarget:single}) : save.click();
    const pendingRequest = press();
    assert.equal(warned(), true);
    await pendingRequest;
    assert.equal(warned(), true);
    result = {ok:true, short:"123", summary:"draft", files:["file"]};
    await press();
    assert.equal(reloaded, true);
  })();
}
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_diff_lines_keep_the_original_text(self):
        with open(os.path.join(APP, "app/assets/app.js")) as f:
            js = f.read()
        script = js[js.index("function commitDiff("):js.index('if ($("cm-form") || $("cm-push"))')] + r"""
const assert = require("node:assert/strict");
const document = {createElement: tag => { assert.equal(tag,"span"); return Object.seal({className:"", textContent:""}); }};
const items = [], pre = {append(x) { items.push(x); }};
const text = "@@ -1 +1 @@\n-<old>\n+<img src=x onerror=alert(1)>\n context\n\n+last";
commitDiff(pre, {text, more:2});
assert.equal(items.map(x=>x.textContent ?? x).join(""), text + "\n… 2 more lines not shown");
assert.deepEqual(items.filter(x=>x.className).map(x=>x.className), ["hunk","remove","add","add"]);
items.length = 0;
commitDiff(pre, {error:"-file not found"});
assert.equal(pre.textContent, "-file not found");
assert.equal(items.length, 0);
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_returning_to_the_original_selection_cannot_reuse_a_series_token(self):
        with open(os.path.join(APP, "app/assets/app.js")) as f:
            js = f.read()
        script = """
const assert = require("node:assert/strict");
const el = () => ({dataset:{}, addEventListener(k, fn) { this[k] = fn; }});
const file = el(), box = el(), controls = {"cm-save":el(),"cm-series":el(),"cm-commit":el(),"cm-form":el()};
const $ = id => controls[id], all = s => s.includes("textarea") ? [box] : [file], ticks = () => [file];
const window = el(), say = () => {}, fetch = async () => ({json:async () => ({error:"refused", once:"single"})});
""" + js[js.index('  const save = $("cm-save")'):js.index('  if ($("cm-push-b"))')] + """
(async () => {
  assert.equal(series.disabled, false);
  await series.click({currentTarget:series});
  file.checked = true; file.change(); file.checked = file.defaultChecked; file.change();
  window.pageshow();
  assert.equal(series.disabled, true);
  assert.equal($("cm-form").dataset.once, "single");
})();
"""
        subprocess.run(["node", "-e", script], check=True)


class QueuedCommits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):   # the Lab's server, for the presses a browser sends
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        d = self.d = tempfile.mkdtemp(prefix="lab-test-queued-")
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, "state"))
        self.hooks = os.path.join(d, "hooks")
        self.wait = mock.MagicMock()
        for p in (mock.patch.object(C, "ROOT", os.path.join(d, "repo")), mock.patch.object(C, "STATE", os.path.join(d, "state")),
                  mock.patch.object(C, "FILE", os.path.join(d, "state", "commit.json")), mock.patch.object(C, "queue_builder", return_value=None), mock.patch.object(C.cast.project, "LAB", d),
                  mock.patch.object(C, "item_wait", self.wait), mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"})):
            p.start(); self.addCleanup(p.stop)
        subprocess.run(["git", "init", "-q", "-b", "main", C.ROOT], check=True)
        for k, v in (("user.name", "T"), ("user.email", "t@example.org"), ("commit.gpgsign", "false"), ("core.hooksPath", os.path.join(d, "hooks"))):
            C.git("config", k, v)
        for n, text in (("a.txt", "one\n"), ("x.sh", "echo\n")):
            self.write(n, text)
        C.git("add", "."); C.git("commit", "-q", "-m", "one")
        self.write("a.txt", "ONE\n"); self.write("x.sh", "echo more\n")

    def write(self, name, text):
        with open(os.path.join(C.ROOT, name), "w") as f:
            f.write(text)

    def two(self):
        a, _ = C.propose("Change a\n\nWhy a.", include=["a.txt"])
        b, _ = C.propose("Change x\n\nWhy x.", include=["x.sh"], after=True)
        return a, b

    def test_a_second_proposal_waits_behind_the_first(self):
        self.two()
        d = C.load()
        self.assertEqual(d["proposal"]["message"], "Change a\n\nWhy a.")
        self.assertEqual([e["message"] for e in d["next"]], ["Change x\n\nWhy x."])

    def test_a_commit_brings_up_the_next_at_the_new_head(self):
        a, _ = self.two()
        self.wait.reset_mock()
        r = C.do_commit(["a.txt"], a["message"], token=C.changes()["token"], proposal_t=a["t"])
        self.assertTrue(r.get("ok"), r)
        d = C.load()
        self.assertEqual(d["proposal"]["message"], "Change x\n\nWhy x.")
        self.assertEqual(d["proposal"]["head"], C.out("rev-parse", "HEAD"))
        self.assertEqual(d.get("next") or [], [])
        self.assertEqual(r["files"], ["a.txt"])
        self.wait.assert_called_once()
        self.assertIn("Change x", str(self.wait.call_args))
        html = server.commit_page()
        html = html.decode() if isinstance(html, bytes) else str(html)
        self.assertNotIn("The branch has moved", html)

    def test_a_series_is_refused_when_files_overlap_or_are_not_named(self):
        self.two()
        for include in (["a.txt"], ["x.sh"]):
            p, why = C.propose("Again", include=include, after=True)
            self.assertIsNone(p)
            self.assertIn("put that file into one commit", why)
        p, why = C.propose("None named", after=True)
        self.assertIsNone(p)
        C.propose("Everything")   # a plain proposal with no files named ticks all of them
        p, why = C.propose("Change x", include=["x.sh"], after=True)
        self.assertIsNone(p)
        self.assertEqual(C.load()["proposal"]["message"], "Everything")

    def test_an_eleventh_proposal_is_refused(self):
        for i in range(10):
            self.write(f"f{i}.txt", "new\n")
            p, why = C.propose(f"F{i}", include=[f"f{i}.txt"], after=i > 0)
            self.assertIsNotNone(p, why)
        self.write("f10.txt", "new\n")
        p, why = C.propose("F10", include=["f10.txt"], after=True)
        self.assertIsNone(p)
        self.assertEqual(len(C.load()["next"]), 9)

    def private_words(self, value):
        path = C.cast.project.CONFIG
        kept = open(path, encoding="utf-8").read()
        self.addCleanup(C.cast.write_atomic, path, kept)
        C.cast.write_atomic(path, json.dumps(dict(json.loads(kept), private_words=value)))

    def test_a_message_with_a_private_word_is_neither_proposed_nor_committed(self):
        self.private_words(["Příklad", "My project", "zebrafish"])
        head = C.out("rev-parse", "HEAD")
        for bad in ("Change a\n\nAsked for by PRIKLAD.", "Change a for my-project", "Change a\n\nThis is my\nproject."):
            with self.subTest(message=bad):
                p, why = C.propose(bad, include=["a.txt"])
                self.assertIsNone(p); self.assertIn("nothing was proposed", why); self.assertFalse(C.load().get("proposal"))
                r = C.do_commit(["a.txt"], bad, token=C.changes()["token"])
                for text in (why, r["error"]):
                    self.assertIn("Příklad" if "PRIKLAD" in bad else "My project", text)
                    self.assertIn("Only the owner", text)
                    self.assertIn("private_words", text); self.assertIn(C.commit_queue.subject(bad), text); self.assertNotIn("zebrafish", text)
                self.assertEqual(C.out("rev-parse", "HEAD"), head)
        self.assertTrue(C.do_commit(["a.txt"], "Change the prikladny a", token=C.changes()["token"]).get("ok"))

    def test_a_list_of_private_words_that_is_none_stops_a_commit(self):
        self.private_words("Doe")
        self.assertIn("not a list of words", C.propose("Change a", include=["a.txt"])[1])
        self.assertIn("not a list of words", C.do_commit(["a.txt"], "Change a", token=C.changes()["token"])["error"])
        with open(C.cast.project.CONFIG, "w", encoding="utf-8") as f:   # as every other reader of lab.json: a key written twice is no list to trust
            f.write('{"private_words": ["Doe"], "private_words": []}')
        self.assertIn("could not be checked", C.propose("Change a for Doe", include=["a.txt"])[1])
        self.assertIn("could not be checked", C.do_commit(["a.txt"], "Change a for Doe", token=C.changes()["token"])["error"])

    def test_a_series_with_a_private_word_makes_no_commit_and_the_page_says_so(self):
        self.two()   # proposed before the owner listed the word
        self.assertNotIn("private_words", str(server.commit_page()))
        self.private_words(["x", "zebrafish"])
        page = str(server.commit_page())
        self.assertEqual(page.count("“x” from private_words"), 1); self.assertNotIn("zebrafish", page)
        head = C.out("rev-parse", "HEAD")
        r = C.commit_queue.commit_all(C.changes()["token"], C.commit_queue.series(C.commit_queue.read(C.load())))
        self.assertIn("“Change x”", r["error"]); self.assertEqual((r["done"], C.out("rev-parse", "HEAD")), ([], head))

    def test_a_plain_proposal_withdraws_the_whole_series(self):
        self.two()
        C.propose("Other", include=["a.txt"])
        d = C.load()
        self.assertEqual(d["proposal"]["message"], "Other")
        self.assertNotIn("next", d)
        self.assertEqual([w["message"] for w in d["withdrawn"]], ["Change a\n\nWhy a.", "Change x\n\nWhy x."])

    def test_clear_withdraws_the_whole_series(self):
        self.two()
        with mock.patch.object(C, "item_close"):
            C.clear()
        d = C.load()
        self.assertNotIn("proposal", d)
        self.assertNotIn("next", d)
        self.assertEqual([w["message"] for w in d["withdrawn"]], ["Change a\n\nWhy a.", "Change x\n\nWhy x."])

    def test_commits_of_the_wrong_type_never_hide_the_commit(self):
        a, b = self.two()
        d = C.load(); d["commits"] = "oops"; C.save(d)
        r = C.do_commit(["a.txt"], a["message"], token=C.changes()["token"], proposal_t=a["t"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual([c["hash"] for c in C.load()["commits"]], [r["hash"]])
        self.assertEqual(C.load()["proposal"]["message"], b["message"])
        with mock.patch.object(C.commit_queue, "advance", side_effect=OSError("disk full")):   # the bookkeeping fails: the commit is still said
            r = C.do_commit(["x.sh"], b["message"], token=C.changes()["token"], proposal_t=b["t"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(r["files"], ["x.sh"])
        self.assertIn("disk full", r["note"])

    def test_the_page_shows_the_subject_git_gives(self):
        for i, msg in enumerate(("Looks innocent\u2028SECOND PART", "A\u2029B", "A\x85B", "A\x0bB", "A\x0cB", "A\rB\r\rbody", "A\r\nB", "A\x1eB\n\nbody")):
            self.write("a.txt", f"v{i}\n")
            C.propose(msg, include=["a.txt"])
            p = C.commit_queue.read(C.load())["proposal"]
            self.assertFalse(set(p["message"]) & set("\r\u2028\u2029\x85\x0b\x0c\x1e"), repr(msg))
            r = C.do_commit(["a.txt"], p["message"], token=C.changes()["token"], proposal_t=p["t"])
            self.assertTrue(r.get("ok"), r)
            self.assertEqual(C.commit_queue.subject(p["message"]), C.out("log", "-1", "--format=%s"), repr(msg))

    def test_an_entry_that_cannot_be_read_is_not_shown_or_used(self):
        a, _ = self.two()
        d = C.load(); d["next"].insert(0, dict(t=1, message=5, include=["x.sh"])); d["next"].append("junk"); C.save(d)
        html = server.commit_page()
        html = html.decode() if isinstance(html, bytes) else str(html)
        self.assertIn("Next in line (1)", html)
        self.assertIn("Why x.", html)
        self.assertIn("2 entries of the waiting list cannot be read", html)
        r = C.do_commit(["a.txt"], a["message"], token=C.changes()["token"], proposal_t=a["t"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(C.load()["proposal"]["message"], "Change x\n\nWhy x.")

    def test_the_builder_reads_each_proposal_when_it_comes_up(self):
        for n in ("a.py", "b.py", "c.py"):
            self.write(n, "x = 1\n")
        with mock.patch.object(C, "queue_builder", QB), mock.patch.object(C.rules, "FILE", os.path.join(self.d, "state", "rules.json")):
            C.propose("A", include=["a.py"])
            C.propose("B", include=["b.py"], after=True)
            C.propose("C", include=["c.py"], after=True)
            for name in ("a.py", "b.py", "c.py"):   # no worker takes from the queue: each proposal's run still waits when the next comes up
                p = C.load()["proposal"]
                run = next(i for i in C.rules.load() if i["id"] == p["builder_run"])
                self.assertEqual([x for x in ("a.py", "b.py", "c.py") if "- " + x + "\n" in run["request"]], [name])
                C.came_up(dict(p))   # the same proposal asked again is not doubled
                r = C.do_commit([name], p["message"], token=C.changes()["token"], proposal_t=p["t"])
                self.assertTrue(r.get("ok"), r)
            runs = [i for i in C.rules.load() if i["status"] == "waiting"]
            self.assertEqual([[x for x in ("a.py", "b.py", "c.py") if "- " + x + "\n" in i["request"]] for i in runs], [["a.py"], ["b.py"], ["c.py"]])

    def test_a_proposal_that_replaces_another_takes_over_its_run(self):
        for n in ("a.py", "b.py"):
            self.write(n, "x = 1\n")
        with mock.patch.object(C, "queue_builder", QB), mock.patch.object(C.rules, "FILE", os.path.join(self.d, "state", "rules.json")):
            C.propose("A", include=["a.py"])
            C.propose("A2", include=["b.py"])
            runs = [i for i in C.rules.load() if i["status"] == "waiting"]
            self.assertEqual([[x for x in ("a.py", "b.py") if "- " + x + "\n" in i["request"]] for i in runs], [["b.py"]])
            self.assertEqual(C.load()["proposal"]["builder_run"], runs[0]["id"])

    def test_a_replacement_with_no_code_file_withdraws_the_waiting_run(self):   # the real queue of rule runs, and no worker that takes from it
        self.write("a.py", "x = 1\n")
        with mock.patch.object(C, "queue_builder", QB), mock.patch.object(C.rules, "FILE", os.path.join(self.d, "state", "rules.json")):
            C.propose("Code", include=["a.py"])
            old = C.load()["proposal"]["builder_run"]
            C.propose("Text", include=["a.txt"])
            self.assertEqual([(i["id"], i["status"]) for i in C.rules.load()], [(old, "stopped")])
            self.assertIsNone(C.load()["proposal"]["builder_run"])

    def test_a_message_is_cleaned_before_it_is_stored(self):
        p, _ = C.propose("Hello\0there\r\n\nwhy", include=["a.txt"])
        self.assertEqual(p["message"], "Hello there\n\nwhy")
        self.assertEqual(C.load()["proposal"]["message"], p["message"])
        self.assertEqual(self.wait.call_args[0][0], p["message"])
        p, why = C.propose("\0\x01\n", include=["a.txt"])
        self.assertIsNone(p)
        self.assertIn("empty", why)
        self.assertEqual(C.load()["proposal"]["message"], "Hello there\n\nwhy")

    def test_clear_withdraws_the_builders_waiting_run(self):   # the real queue of rule runs, and no worker that takes from it
        for n in ("a.py", "b.py", "c.py"):
            self.write(n, "x = 1\n")
        with mock.patch.object(C, "queue_builder", QB), mock.patch.object(C.rules, "FILE", os.path.join(self.d, "state", "rules.json")), mock.patch.object(C, "item_close"):
            C.propose("A", include=["a.py"])
            C.propose("B", include=["b.py"], after=True)
            old = C.load()["proposal"]["builder_run"]
            C.clear()
            self.assertEqual([(i["id"], i["status"], i["stop"]) for i in C.rules.load()], [(old, "stopped", "withdraw")])
            C.propose("C", include=["c.py"])
            runs = [i for i in C.rules.load() if i["status"] == "waiting"]
            self.assertEqual([[x for x in ("a.py", "b.py", "c.py") if "- " + x + "\n" in i["request"]] for i in runs], [["c.py"]])
            self.assertEqual(C.load()["proposal"]["builder_run"], runs[0]["id"])
            C.rules.change(lambda items: [i.update(status="running") for i in items if i["id"] == runs[0]["id"]])   # one that has started is left to end
            C.clear()
            self.assertEqual([i["status"] for i in C.rules.load() if i["id"] == runs[0]["id"]], ["running"])

    def test_other_spellings_of_one_file_overlap_and_tick_it(self):
        os.makedirs(os.path.join(C.ROOT, "sub")); os.symlink("sub", os.path.join(C.ROOT, "sublink"))
        self.assertEqual(C.commit_queue.norm("sublink/"), "sub/")   # named as a folder: the link is the folder it reaches
        self.assertTrue(C.commit_queue.overlap("sub/f.py", C.commit_queue.norm("sublink/")))
        self.write("sub/b.txt", "b\n")
        C.propose("A", include=["./a.txt", "sub//b.txt"])
        self.assertEqual(C.load()["proposal"]["include"], ["a.txt", "sub/b.txt"])
        spellings = [["a.txt"], ["sub/./b.txt"], ["sublink/b.txt"], ["sub/"]] + ([["A.txt"]] if C.commit_queue.folds(C.ROOT) else [])
        for include in spellings:
            p, why = C.propose("Again", include=include, after=True)
            self.assertIsNone(p, include)
            self.assertIn("put that file into one commit", why)
        for bad in ("../a.txt", os.path.join(C.ROOT, "a.txt"), ".", "sub/../.."):
            p, why = C.propose("Bad", include=[bad], after=True)
            self.assertIsNone(p, bad)
            self.assertIn("from the top of the repository", why)
        ch = C.changes()
        C.apply_include(ch, C.load()["proposal"]["include"])
        self.assertEqual(sorted(f["path"] for f in ch["files"] if f["tick"]), ["a.txt", "sub/b.txt"])

    def test_values_of_the_wrong_type_never_stop_the_page(self):
        a, _ = self.two()
        bad = [dict(by=["x"]), dict(by=5), dict(group=5), dict(t=1e30), dict(t=float("nan")), dict(t=float("inf")), dict(t=10 ** 400), dict(t=True), dict(include="x.sh"), dict(include=[5]), dict(message=None)]
        for change in bad:
            C.save(dict(proposal=a, next=[dict(dict(t=a["t"] + 1, message="X", include=["x.sh"]), **change)]))
            d = C.load(); C.commit_queue.advance(d, "0" * 40); C.save(d)   # promoted as after a commit, then shown
            str(server.commit_page())
        for d in (dict(proposal="junk"), dict(proposal=dict(a, head=5)), dict(proposal=dict(a, builder_files=7, builder_run=[1])), dict(last_commit=dict(hash=5)), dict(last_commit="x"),
                  dict(proposal=a, next=[dict(t=a["t"] + i, message=f"N{i}", include=[f"n{i}"]) for i in range(500)])):
            C.save(d)
            html = str(server.commit_page())
        self.assertIn(f"Next in line ({C.commit_queue.LIMIT - 1})", html)
        self.assertEqual(len(C.commit_queue.read(C.load())["next"]), C.commit_queue.LIMIT - 1)
        self.assertNotIn("waiting list cannot be read", html)   # cut by the limit is not unreadable
        self.assertIn(f"{500 - (C.commit_queue.LIMIT - 1)} more proposals were written behind these", html)   # and the page says how many it cut
        C.save(dict(proposal=a, next=[dict(t=1e30, message="X", include=["x.sh"])]))
        self.assertIn("1 entry of the waiting list cannot be read", str(server.commit_page()))
        for t in (10 ** 400, float("inf"), float("nan"), 0, -1, 1e10, True, "5"):   # also a whole number too large for a float: no time, and the one reader says so without raising
            C.save(dict(proposal=dict(a, t=t), next=[dict(t=t, message="X", include=["x.sh"])]))
            r = C.commit_queue.read(C.load())
            self.assertEqual((r["proposal"], r["next"], r["unread"]), (None, [], 1), repr(t)[:20])
            str(server.commit_page())
        self.assertEqual(C.commit_queue.fit(dict(a, t=5))["t"], 5)
        for d in (dict(last_commit=dict(hash="\0")), dict(last_commit=dict(hash="--all")), dict(commits=[dict(hash="\0")]), dict(withdrawn=1), dict(proposed_days=1),
                  dict(proposed_days=[{}, 5]), dict(daily=1), dict(daily=dict(day=[1], run=[1]))):   # each key in one shape from the one reader, for every caller
            C.save(dict(d, proposal=a))
            str(server.commit_page())
            with mock.patch.object(C, "item_close"):
                C.clear()
            C.save(dict(d, proposal=a))
            self.assertIsNotNone(C.propose("Again", include=["a.txt"])[0], d)
            C.save(d)
            with mock.patch.object(sys, "argv", ["commit.py", "findings"]), mock.patch("sys.stdout"):
                C.main()
            with mock.patch.object(C, "evening", return_value=(0, 0)):
                self.assertIsNotNone(C.daily_tick(), d)
        C.save(dict(proposal="junk"))
        r = C.do_commit(["a.txt"], "M", token=C.changes()["token"], proposal_t="junk")
        self.assertTrue(r.get("ok"), r)

    def test_status_lists_the_ones_that_wait(self):
        self.two()
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["commit.py", "status"]), redirect_stdout(out):
            C.main()
        self.assertIn("A proposal waits: “Change a”", out.getvalue())
        self.assertIn("2. after it: “Change x”", out.getvalue())
        self.assertNotIn("left out", out.getvalue())
        d = C.load()
        C.save(dict(d, next=d["next"] + [dict(d["next"][0], include=[f"n{i}"]) for i in range(C.commit_queue.LIMIT - 1)]))   # written by hand, one too many
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["commit.py", "status"]), redirect_stdout(out):
            C.main()
        self.assertIn("1 more proposal was written behind these, beyond the 9 that can wait at once: it is left out", out.getvalue())

    def page(self):
        with mock.patch.object(server.REQ, "browser", True, create=True):   # as served to a browser: the page carries its one-time tokens
            return str(server.commit_page())

    def click(self, html, once=None):
        """The owner's one click on "Commit all in order" of the page html."""
        tok = re.search(r'id="cm-form" data-token="([^"]*)"', html).group(1)
        if once is None:
            once = re.search(r'id="cm-series" data-once="([^"]*)"', html).group(1)
        h = mock.Mock(client_address=("127.0.0.1", 1), headers={"Sec-Fetch-Site": "same-origin"})
        h.server.server_address = ("127.0.0.1", 2)
        return server.commit_all_post(h, dict(token=tok, once=once))

    def hook(self, name, body):
        os.makedirs(self.hooks, exist_ok=True)
        with open(os.path.join(self.hooks, name), "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(os.path.join(self.hooks, name), 0o755)

    def log(self):
        return C.out("log", "--format=%s", "HEAD").splitlines()

    def test_one_click_commits_the_series_in_order(self):
        self.two()
        self.write("n.txt", "new\n")
        C.propose("Add n", include=["n.txt"], after=True)
        html = self.page()
        self.assertIn("Commit all 3 in order", html)
        r = self.click(html)
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(self.log(), ["Add n", "Change x", "Change a", "one"])
        self.assertEqual([c["files"] for c in r["done"]], [["a.txt"], ["x.sh"], ["n.txt"]])
        d = C.load()
        self.assertNotIn("proposal", d)
        self.assertEqual(d.get("next") or [], [])
        self.assertEqual(C.out("status", "--porcelain"), "")

    def test_a_file_changed_after_the_page_stops_the_series_at_its_commit(self):
        self.two()
        old = C.out("rev-parse", "HEAD")
        self.hook("post-commit", "echo again > x.sh")   # the second file is written again once the first commit stands
        r = self.click(self.page())
        self.assertFalse(r.get("ok"))
        self.assertEqual([c["summary"] for c in r["done"]], ["Change a"])
        self.assertIn("Change x", r["error"])
        self.assertIn("not the same as when the page was loaded", r["error"])
        self.assertEqual(self.log(), ["Change a", "one"])
        self.assertEqual(C.out("rev-parse", "HEAD^"), old)
        self.assertEqual(C.load()["proposal"]["message"], "Change x\n\nWhy x.")   # it waits for the single button

    def test_a_series_changed_after_the_page_commits_nothing(self):
        self.two()
        html = self.page()
        C.change(lambda d: d["next"][0].update(message="Something else"))
        r = self.click(html)
        self.assertTrue(r["error"].startswith("Refused"), r)
        self.assertEqual(self.log(), ["one"])

    def test_the_click_needs_its_one_time_token_once(self):
        self.two()
        html = self.page()
        self.assertTrue(self.click(html, once="")["error"].startswith("Refused"))
        once = re.search(r'id="cm-series" data-once="([^"]*)"', html).group(1)
        h = mock.Mock(client_address=("127.0.0.1", 1), headers={"Sec-Fetch-Site": "same-origin"})
        h.server.server_address = ("127.0.0.1", 2)
        self.assertTrue(server.commit_all_post(h, dict(token="x", once=once))["error"].startswith("Refused"))   # spent on a wrong page token
        self.assertTrue(self.click(html, once=once)["error"].startswith("Refused"))
        self.assertEqual(self.log(), ["one"])

    def test_a_hook_that_fails_the_second_commit_leaves_one_commit(self):
        self.two()
        self.hook("pre-commit", "git diff --cached --name-only | grep -q x.sh && exit 1; exit 0")
        r = self.click(self.page())
        self.assertEqual(len(r["done"]), 1)
        self.assertIn("Change x", r["error"])
        self.assertIn("git commit failed", r["error"])
        self.assertEqual(self.log(), ["Change a", "one"])

    def test_something_staged_outside_the_series_refuses_it(self):
        self.two()
        self.write("o.txt", "other\n"); C.git("add", "o.txt")
        html = self.page()
        self.assertNotIn('id="cm-series"', html)
        self.assertIn('id="cm-commit"', html)
        import commit_queue
        with mock.patch.object(server.REQ, "browser", True, create=True):
            once = server.approve_token("commit-all:" + C.changes()["token"] + ":" + commit_queue.mark(commit_queue.series(commit_queue.read(C.load()))))
        r = self.click(html, once=once)
        self.assertIn("o.txt", r["error"])
        self.assertEqual(self.log(), ["one"])

    def test_each_commit_of_the_series_brings_up_the_next_as_a_single_commit_does(self):
        self.two()
        self.write("n.py", "x = 1\n")
        C.propose("Add n", include=["n.py"], after=True)
        self.wait.reset_mock(); C.queue_builder.reset_mock()
        seen = []   # when the owner's item is raised: the proposal that came up, and whether it was made at the head of that moment
        self.wait.side_effect = lambda message, by: seen.append((message, C.load()["proposal"]["head"] == C.out("rev-parse", "HEAD")))
        r = self.click(self.page())
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(seen, [("Change x\n\nWhy x.", True), ("Add n", True)])
        self.assertEqual([c.args[1] for c in C.queue_builder.call_args_list], [["x.sh"], ["n.py"]])   # the Builder, for each

    INNER = "unset GIT_INDEX_FILE; git -c core.hooksPath=/dev/null "

    def test_a_hooks_own_commit_above_the_first_stops_the_series_there(self):
        self.two()
        self.hook("post-commit", f"echo 1 > e1\n{self.INNER}add e1\n{self.INNER}commit -q -m e1")
        r = self.click(self.page())
        self.assertFalse(r.get("ok"))
        self.assertEqual(self.log(), ["e1", "Change a", "one"])   # no second commit of the series on a branch that is not where the page's commit put it
        self.assertEqual([(c["short"], c["summary"], c["files"]) for c in r["done"]], [(C.out("rev-parse", "HEAD^")[:7], "Change a", ["a.txt"])])   # the Lab's own, not the hook's
        self.assertIn("commits above it that the Lab did not make", r["error"])
        self.assertNotIn("once", r)
        self.assertEqual(C.load()["proposal"]["message"], "Change x\n\nWhy x.")

    def test_a_commit_a_hook_made_on_another_branch_is_not_called_uncommitted(self):
        self.two()
        C.git("branch", "side")
        self.hook("pre-commit", "unset GIT_INDEX_FILE; git switch -q side; exit 0")
        r = self.click(self.page())
        self.assertEqual(r["done"], [])
        self.assertIn("Change a", r["error"])
        self.assertIn("was made on side, not on main", r["error"])
        self.assertNotIn("not committed", r["error"])
        self.assertEqual(C.out("log", "--format=%s", "main").splitlines(), ["one"])
        self.assertEqual(C.out("log", "--format=%s", "side").splitlines(), ["Change a", "one"])
        self.assertEqual(C.load()["proposal"]["message"], "Change a\n\nWhy a.")

    def test_a_later_commit_holds_what_git_stored_when_the_page_was_shown(self):
        self.write("x.sh", "echo more\r\n")
        self.two()
        self.hook("post-commit", "echo 'x.sh text' > .gitattributes")   # the same bytes on disk, but from now on git would store them without the \r
        r = self.click(self.page())
        self.assertEqual([c["summary"] for c in r["done"]], ["Change a"])
        self.assertIn("Change x", r["error"])
        self.assertIn("not the same as when the page was loaded", r["error"])
        self.assertEqual(self.log(), ["Change a", "one"])

    def test_a_commit_the_state_could_not_note_stops_the_series_with_that_said(self):
        self.two()
        html = self.page()
        with mock.patch.object(C.commit_queue, "advance", side_effect=OSError("disk full")):
            r = self.click(html)
        self.assertEqual([c["summary"] for c in r["done"]], ["Change a"])
        self.assertIn("The commit stands", r["error"])
        self.assertIn("disk full", r["error"])
        self.assertNotIn("not committed", r["error"])
        self.assertEqual(self.log(), ["Change a", "one"])


    def send(self, path, body=None, owner=None, headers=None):
        """(status, body) of a request to the Lab's server, as a browser on its page sends it."""
        h = dict(headers or {"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"}, **({"X-Lab-Owner": owner} if owner else {}))
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=None if body is None else json.dumps(body).encode(), headers=h)
        try:
            r = urllib.request.build_opener(Stay).open(req)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, r.read().decode("utf-8", "replace") or r.headers.get("Location") or ""

    def pressed(self):
        """The owner's session, and the body the button sends from the commit page loaded as a document."""
        import owner
        code, loc = self.send(owner.login_url(self.port).split(str(self.port), 1)[1], headers={"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document", "User-Agent": "Mozilla/5.0"})
        self.assertEqual(code, 302)
        self.session = loc.split("=", 1)[1]
        html = self.owner_page()
        tok = re.search(r'id="cm-form" data-token="([^"]*)"', html).group(1)
        return self.session, dict(token=tok, once=re.search(r'id="cm-series" data-once="([^"]+)"', html).group(1))

    def owner_page(self):
        return self.send("/commit", owner=self.session, headers={"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document", "User-Agent": "Mozilla/5.0"})[1]

    def edit_body(self, messages):
        html = self.owner_page()
        return dict(token=re.search(r'id="cm-form" data-token="([^"]*)"', html)[1],
                    once=re.search(r'id="cm-save" data-once="([^"]+)"', html)[1], messages=messages)

    def test_revision_requests_identify_each_saved_proposal(self):
        self.assertNotIn("data-revision=", self.page())
        self.two()
        html = self.page()
        entries = C.commit_queue.series(C.commit_queue.read(C.load()))
        self.assertEqual(re.findall(r'data-revision="(\d+)" data-time="([^"]+)"', html),
                         [(str(i), str(e["t"])) for i, e in enumerate(entries, 1)])
        for action in ("reword", "split"):
            self.assertEqual(html.count(f'data-change="{action}"'), 2)

    def test_save_messages_is_separate_from_committing(self):
        self.two()
        owner, old = self.pressed()
        messages = ["Edit a", "Edit x\n\nWhy </textarea>."]
        body = self.edit_body(messages)
        path = "/api/commit/messages"
        self.assertEqual(self.send(path, body)[0], 403)
        self.assertEqual(self.send(path, dict(body, once=old["once"]), owner)[0], 403)
        with mock.patch.object(C, "queue_builder") as builder, mock.patch.object(C, "do_commit") as commit:
            self.assertTrue(json.loads(self.send(path, body, owner)[1])["ok"])
            builder.assert_not_called()
            commit.assert_not_called()
        self.assertEqual(self.send(path, body, owner)[0], 403)
        self.assertEqual(self.log(), ["one"])
        self.assertIn("Why &lt;/textarea&gt;.", self.page())
        self.assertEqual([e["message"] for e in C.commit_queue.series(C.commit_queue.read(C.load()))], messages)
        self.assertTrue(self.click(self.page()).get("ok"))
        self.assertEqual(self.log(), ["Edit x", "Edit a", "one"])

    def test_invalid_or_stale_edits_never_save_part_of_the_queue(self):
        self.two()
        self.private_words(["Příklad"])
        owner, _ = self.pressed()
        path = "/api/commit/messages"
        before = C.load()
        body = self.edit_body([])
        for messages in (["a"], ["a", None], ["a", " "], ["a", "b\0"], ["a", "PRIKLAD"]):
            result = json.loads(self.send(path, dict(body, messages=messages), owner)[1])
            self.assertIn("error", result)
            body["once"] = result["once"]
            self.assertEqual(C.load(), before)
        self.assertIn("private_words", result["error"])
        body["messages"] = ["A", "B"]
        self.write("a.txt", "changed again")
        self.assertIn("error", json.loads(self.send(path, body, owner)[1]))
        self.assertEqual(C.load(), before)
        stale = self.edit_body(["A", "B"])
        fresh = self.edit_body(["C", "D"])
        html = self.page()
        self.assertTrue(json.loads(self.send(path, fresh, owner)[1])["ok"])
        self.assertEqual(self.send(path, stale, owner)[0], 403)
        self.assertIn("Refused", self.click(html)["error"])
        self.assertEqual(C.load()["proposal"]["message"], "C")
        self.assertEqual(self.log(), ["one"])

    def test_the_button_commits_the_series_through_the_server_once(self):
        self.two()
        s, body = self.pressed()
        self.assertEqual(self.send("/api/commit/all", body)[0], 403)   # no owner's session: nothing done, the token kept
        self.assertEqual(self.log(), ["one"])
        code, r = self.send("/api/commit/all", body, owner=s)
        self.assertEqual(code, 200, r)
        self.assertEqual([c["summary"] for c in json.loads(r)["done"]], ["Change a", "Change x"])
        self.assertEqual(self.log(), ["Change x", "Change a", "one"])

    def test_the_value_of_the_button_works_once(self):
        self.two()
        s, body = self.pressed()
        self.assertEqual(self.send("/api/commit/all", dict(body, token="x"), owner=s)[0], 403)   # spent on a press for another page token
        self.assertEqual(self.send("/api/commit/all", body, owner=s)[0], 403)   # the same value again, with the series and the page unchanged
        self.assertEqual(self.log(), ["one"])

    def test_two_presses_at_once_commit_one_series(self):
        self.two()
        presses = [self.pressed(), self.pressed()]
        got, go = [], threading.Barrier(2)
        def press(session, body):
            go.wait(); got.append(self.send("/api/commit/all", body, owner=session))
        ts = [threading.Thread(target=press, args=p) for p in presses]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(sorted(c for c, _ in got), [200, 403], got)
        self.assertEqual(self.log(), ["Change x", "Change a", "one"])

    def test_a_message_a_hook_changed_is_shown_for_each_commit_of_the_series(self):
        self.two()
        self.hook("commit-msg", 'printf "\nSigned-off-by: T\n" >> "$1"')
        r = self.click(self.page())
        self.assertTrue(r.get("ok"), r)
        self.assertEqual([c["message"] for c in r["done"]], ["Change a\n\nWhy a.\n\nSigned-off-by: T", "Change x\n\nWhy x.\n\nSigned-off-by: T"])
        self.assertEqual(C.out("log", "-1", "--format=%B").strip(), r["done"][1]["message"])


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


if __name__ == "__main__":
    unittest.main()
