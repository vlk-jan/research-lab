"""Tests of the owl and the Writer's chat: they answer only the owner's session (a consultation of an advisor stays
open to tools/ask.py), and on Claude they read files of the project only, under the guard's profile "reader".

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

A small script named `claude` stands in for the command line. It writes down how it was called, runs the hooks of the
--settings it was given (SessionStart only when the file ARM exists; then a Read inside and one outside the project),
and answers with the JSON of `claude -p --output-format json`.
"""
import atexit
import json
import os
import shutil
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
TMP = tempfile.mkdtemp(prefix="lab-test-owl-")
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

GUARD = os.path.join(APP, "app", "guard.py")
BIN, CALLS, ARM, SLOW = os.path.join(TMP, "bin"), os.path.join(TMP, "calls.jsonl"), os.path.join(TMP, "arm"), os.path.join(TMP, "slow")
STUB = f"""#!{sys.executable}
import json, os, subprocess, sys, time
args, prompt = sys.argv[1:], sys.stdin.read()
if os.path.exists({SLOW!r}):
    time.sleep(3)
codes, cfg = {{}}, None
if "--settings" in args:
    s = args[args.index("--settings") + 1]   # JSON, or the file of a guarded run
    cfg = json.loads(s if s.startswith("{{") else open(s).read())
    hooks = cfg["hooks"]
    run = lambda h, d: subprocess.run(h["hooks"][0]["command"], shell=True, input=json.dumps(d), capture_output=True, text=True).returncode
    if os.path.exists({ARM!r}):
        run(hooks["SessionStart"][0], dict(hook_event_name="SessionStart"))
    for name, path in (("inside", {os.path.join(project.LAB, "lab.json")!r}), ("outside", "/etc/hosts")):
        codes[name] = run(hooks["PreToolUse"][0], dict(hook_event_name="PreToolUse", tool_name="Read", tool_input=dict(file_path=path), cwd=os.getcwd()))
with open({CALLS!r}, "a") as f:
    f.write(json.dumps(dict(args=args, codes=codes, settings=cfg)) + "\\n")
print(json.dumps(dict(type="result", is_error=False, result="The answer.")))
"""


def calls():
    return [json.loads(ln) for ln in open(CALLS, encoding="utf-8")] if os.path.exists(CALLS) else []


def family(cid, value):
    data = json.load(open(cast.REGISTRY, encoding="utf-8"))
    for c in data["cast"]:
        if c["id"] == cid:
            c["family"] = value
    cast.write_atomic(cast.REGISTRY, json.dumps(data))


def guard(tool, inp, root, profile="reader"):
    """The guard's exit code for one call of the session, as Claude Code runs it."""
    d = dict(hook_event_name="PreToolUse", tool_name=tool, tool_input=inp, cwd=root)
    return subprocess.run([sys.executable, GUARD, root, "lab", os.path.join(TMP, "notes", "notes.jsonl"), profile], input=json.dumps(d), capture_output=True, text=True).returncode


class Stand(unittest.TestCase):
    def setUp(self):
        self.kept = open(cast.REGISTRY, encoding="utf-8").read()
        shutil.rmtree(BIN, ignore_errors=True); os.makedirs(BIN)
        p = os.path.join(BIN, "claude")
        with open(p, "w", encoding="utf-8") as f:
            f.write(STUB)
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        for p in (CALLS, ARM, SLOW):
            if os.path.exists(p):
                os.remove(p)
        path = mock.patch.dict(os.environ, {"PATH": BIN + os.pathsep + "/usr/bin" + os.pathsep + "/bin", "HOME": os.path.join(TMP, "home")})   # a Writer started here reads no real settings file
        path.start(); self.addCleanup(path.stop)
        kept = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in (cast.log_path("owl"), cast.log_path("writer"))}   # the Lab is shared with the other tests
        self.addCleanup(lambda: [cast.write_atomic(p, t) if t is not None else os.path.exists(p) and os.remove(p) for p, t in kept.items()])

    def tearDown(self):
        cast.write_atomic(cast.REGISTRY, self.kept)

    def arm(self):
        open(ARM, "w").close()

    def test_claude_rejects_ambiguous_answers_but_ignores_broken_usage(self):
        def reply(raw, schema=None):
            with mock.patch.object(cast, "provider_text", return_value=subprocess.CompletedProcess([], 0, raw, "")):
                return cast.claude_json("Question", schema)
        schema = dict(type="object", required=["ok"], properties=dict(ok=dict(type="boolean")))
        ambiguous = '{"ok":false,"ok":true}'
        for raw in ('{"structured_output":' + ambiguous + '}', json.dumps(dict(result=ambiguous))):
            self.assertIsNone(reply(raw, schema)["answer"])
        text = "one\u2028two"
        raw = json.dumps(dict(result=text, modelUsage={"m": []}, usage={"output_tokens": "bad"}), ensure_ascii=False)
        got = reply(raw)
        self.assertEqual((got["answer"], got["tokens_out"]), (text, None))

    def test_failed_claude_drops_answers_but_keeps_usage_and_limit_errors(self):
        event = dict(type="result", is_error=False, result="Partial draft", structured_output={"ok": True},
                     modelUsage={"claude-test": dict(inputTokens=8, cacheReadInputTokens=2, outputTokens=4)})
        schema = dict(type="object", required=["ok"], properties=dict(ok=dict(type="boolean")))
        for shape, stderr in ((None, "notice\nUsage limit reached"), (schema, "")):
            failed = subprocess.CompletedProcess([], 3, json.dumps(event), stderr)
            with self.subTest(schema=shape), mock.patch.object(cast, "provider_text", return_value=failed):
                got = cast.claude_json("Question", shape)
                self.assertIsNone(got["answer"])
                self.assertEqual((got["model"], got["tokens_in"], got["tokens_out"]), ("claude-test", 10, 4))
                self.assertEqual(got["error"], "Usage limit reached" if stderr else "Claude exited with status 3.")
        event.update(is_error=True, result="Usage limit reached")
        with mock.patch.object(cast, "provider_text", return_value=subprocess.CompletedProcess([], 1, json.dumps(event), "noise")):
            self.assertEqual(cast.claude_json("Question")["error"], "Usage limit reached")

    def test_claude_json_read_runs_under_the_guard(self):
        got = cast.claude_json("Say a word.", read=True, timeout=60)
        self.assertIsNone(got["answer"])   # the stand-in did not start the guard: its answer is dropped
        self.assertIn("could not be switched on", got["error"])
        args = calls()[-1]["args"]
        self.assertIn("--strict-mcp-config", args)
        self.assertFalse(args[args.index("--settings") + 1].startswith("{"))   # a file, not the command line, which every account can see
        hook = calls()[-1]["settings"]["hooks"]["PreToolUse"][0]["hooks"][0]
        self.assertIs(calls()[-1]["settings"]["disableSkillShellExecution"], True)
        self.assertIs(calls()[-1]["settings"]["autoMemoryEnabled"], False)
        self.assertIn(GUARD, hook["command"]); self.assertTrue(hook["command"].endswith("reader || exit 2")); self.assertEqual(hook["onFailure"], "block")
        self.arm()
        got = cast.claude_json("Say a word.", read=True, timeout=60)
        self.assertEqual((got["answer"], got["error"]), ("The answer.", None))
        self.assertEqual(calls()[-1]["codes"], dict(inside=0, outside=2))

    def test_owl_and_write_answer_when_armed(self):
        self.arm()
        family("owl", "claude")
        self.assertEqual(server.ask_owl("", "", "What is this?", []), ("The answer.", None))
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "--by", "opus", "--quiet", "Write a sentence."], capture_output=True, text=True,
                           env=dict(os.environ, LAB_DIR=project.LAB), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("The answer.", r.stdout)

    def test_write_refuses_files_outside(self):
        self.arm()
        family("writer", "claude")
        for args in (["--from", "/etc/hosts"], ["--from", "../../outside.md"], ["--out", os.path.join(TMP, "outside.md")]):
            r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "--by", "opus", "--quiet", "Write.", *args], capture_output=True, text=True, cwd=project.ROOT,
                               env=dict(os.environ, LAB_DIR=project.LAB), timeout=120)
            self.assertNotEqual(r.returncode, 0, args); self.assertIn("lies outside the project", r.stderr)
        data = json.load(open(cast.REGISTRY, encoding="utf-8"))
        next(c for c in data["cast"] if c["id"] == "writer")["instruction"] = "/etc/hosts"
        cast.write_atomic(cast.REGISTRY, json.dumps(data))
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "--by", "opus", "--quiet", "Write."], capture_output=True, text=True,
                           env=dict(os.environ, LAB_DIR=project.LAB), timeout=120)
        self.assertIn("instruction in cast.json names /etc/hosts", r.stderr)
        self.assertEqual(calls(), [])   # the Writer was never started
        self.assertFalse(os.path.exists(os.path.join(TMP, "outside.md")))

    def test_writer_chat_runs_under_the_guard(self):
        t = server.adv_new(server.WRITER, "t")
        self.addCleanup(server.adv_change, server.WRITER, lambda d: d["threads"].remove(server.adv_thread(d, t["id"])))
        server.ADV_RUNS[t["id"]] = dict(busy=True, who=server.WRITER, activity="", partial="", proc=None, stopped=False, trace=[], refused=0)
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        seen = []

        def follow(cmd, *a):   # the settings file is removed with the notes when the run ends
            seen.append(open(cmd[cmd.index("--settings") + 1]).read())
            return dict(answer="ok", err=None, model=None, tin=None, tout=None, cost=None)
        with mock.patch.object(server, "claude_follow", side_effect=follow) as follow:
            server.adv_run(server.WRITER, t["id"], "Hello.", "you")
        cmd, notes = follow.call_args[0][0], follow.call_args[0][4]
        self.assertIn("--safe-mode", cmd); self.assertIn("--strict-mcp-config", cmd)
        self.assertIn(f" reader {server.APP} reader-venv || exit 2", seen[0])
        self.assertFalse(os.path.exists(cmd[cmd.index("--settings") + 1]))
        self.assertTrue(notes)   # claude_follow stops a run that did not load the guard

    def test_consultations_have_a_limit(self):
        open(SLOW, "w").close()
        real = project.config
        limit = mock.patch.object(project, "config", lambda: dict(real(), run_limit=1)); limit.start(); self.addCleanup(limit.stop)
        ts = [server.adv_new("citations", "q", kind="consult") for _ in range(3)]
        self.addCleanup(server.adv_change, "citations", lambda d: [d["threads"].remove(server.adv_thread(d, t["id"])) for t in ts])
        errs = [server.adv_start("citations", t["id"], "Is this cited?", by="hand", consult=True) for t in ts]
        self.assertIsNone(errs[0])
        self.assertEqual(errs[1:], ["1 consultations are going at once, which is the most (run_limit in lab.json). Try again when one has ended."] * 2)
        for _ in range(300):   # the stand-in answers after three seconds
            if not server.adv_busy(ts[0]["id"]):
                break
            time.sleep(0.1)
        self.assertFalse(server.adv_busy(ts[0]["id"]))
        self.assertEqual(len(calls()), 1)   # the stand-in ran once
        self.assertIsNone(server.adv_start("citations", ts[1]["id"], "Is this cited?", by="hand", consult=True))   # its place is free again
        for _ in range(300):
            if not server.adv_busy(ts[1]["id"]):
                break
            time.sleep(0.1)
        for t in ts:
            server.ADV_RUNS.pop(t["id"], None)


class Reader(unittest.TestCase):
    """The profile "reader": Read, Grep and Glob inside the project, nothing else."""
    @classmethod
    def setUpClass(cls):
        cls.root = os.path.join(TMP, "guarded")
        os.makedirs(os.path.join(cls.root, "lab"), exist_ok=True)
        os.makedirs(os.path.join(TMP, "outside"), exist_ok=True)
        for p, text in ((os.path.join(cls.root, "lab", "lab.json"), "{}"), (os.path.join(cls.root, "a.md"), "a"), (os.path.join(TMP, "outside", "x"), "secret")):
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
        if not os.path.lexists(os.path.join(cls.root, "link")):
            os.symlink(os.path.join(TMP, "outside", "x"), os.path.join(cls.root, "link"))
            os.symlink(os.path.join(TMP, "outside"), os.path.join(cls.root, "link_out"))
            os.makedirs(os.path.join(cls.root, "sub"))
            os.symlink(os.path.join(TMP, "outside", "x"), os.path.join(cls.root, "sub", "leak.txt"))

    def test_inside_passes(self):
        r = self.root
        for tool, inp in (("Read", dict(file_path=os.path.join(r, "a.md"))), ("Read", dict(file_path="a.md")), ("Grep", dict(pattern="x")), ("Grep", dict(pattern="x", path="lab")),
                          ("Glob", dict(pattern="**/*.md")), ("Glob", dict(pattern="*.md", path=r)), ("Glob", dict(pattern="lab/*.json")), ("Grep", dict(pattern="x", glob="*.md")),
                          ("Glob", dict(pattern="[l]ab/*.json")), ("Glob", dict(pattern="l?b/*")), ("Glob", dict(pattern="*/lab.json")), ("Glob", dict(pattern="**/*.json")),
                          ("Grep", dict(pattern="x", glob="[l]ab/*")), ("Glob", dict(pattern="nothing*/x"))):
            self.assertEqual(guard(tool, inp, r), 0, (tool, inp))

    def test_brace_lists_check_each_choice_and_the_literal_pattern(self):
        r = self.root
        for profile in ("reader", "librarian", "steward"):
            self.assertEqual(guard("Glob", dict(pattern="*.{py,md}"), r, profile), 0)
            self.assertEqual(guard("Grep", dict(pattern="x", glob="{lab,src}/*.json"), r, profile), 0)
            self.assertEqual(guard("Glob", dict(pattern="{lab,link_out}/x"), r, profile), 2)
        for pattern in ("{../x,*.py}", "{/etc/*,a}", "{lab,[l]ink_out}/x", "sub/*.{md,txt}", "{a,{b,c}}", "{a,}", "*.{py,md"):
            self.assertEqual(guard("Grep", dict(pattern="x", glob=pattern), r), 2, pattern)
        with tempfile.TemporaryDirectory(dir=r) as folder:
            os.symlink(os.path.join(TMP, "outside", "x"), os.path.join(folder, "file.{py,md}"))
            self.assertEqual(guard("Glob", dict(pattern="*.{py,md}", path=folder), r), 2)

    def test_brace_patterns_do_not_walk_linked_directories_even_without_matches(self):
        g = server.guard_module()
        # link_out points at a directory without .py or .md files. Counting matches cannot detect this walk.
        with mock.patch.object(os, "scandir", side_effect=AssertionError("unexpected directory scan")):
            for pattern in ("**/*.{py,md}", "*/*.{py,md}", "link_ou?/*.{py,md}", "{lab,link_out}/*.md", "{lab,sub}/**"):
                self.assertIsNotNone(g.read_refusal("Glob", dict(pattern=pattern), self.root, self.root), pattern)

    def test_brace_choices_share_the_search_limit(self):
        g = server.guard_module()
        with mock.patch.object(g.globbing, "iglob", side_effect=[[], ["a.md"] * 2500, ["a.py"] * 2500]):
            self.assertIn("too many", g.read_refusal("Glob", dict(pattern="*.{md,py}"), self.root, self.root))

    def test_outside_and_other_tools_refused(self):
        r = self.root
        for tool, inp in (("Read", dict(file_path="/etc/hosts")), ("Read", dict(file_path="../outside/x")), ("Read", dict(file_path=os.path.join(r, "link"))),
                          ("Read", dict(file_path="~/.ssh/id_rsa")), ("Grep", dict(pattern="x", path="/etc")), ("Grep", dict(pattern="x", glob="../*")),
                          ("Glob", dict(pattern="/etc/*")), ("Glob", dict(pattern="../*")), ("Glob", dict(pattern="~/*")),
                          ("Glob", dict(pattern="{..}/{..}/etc/*")), ("Glob", dict(pattern="{/etc/passwd,/dev/null}")), ("Glob", dict(pattern="{~,x}/.ssh/*")),
                          ("Grep", dict(pattern="x", glob="{..}/{..}/etc/*")), ("Grep", dict(pattern="x", glob="{/etc/passwd,/dev/null}")), ("Grep", dict(pattern="x", glob="{~,x}/.ssh/*")),
                          ("Glob", dict(pattern="link_out/*")), ("Glob", dict(pattern="x", path="link_out")), ("Grep", dict(pattern="x", glob="link_out/*")), ("Grep", dict(pattern="x", path="link_out")),
                          ("Glob", dict(pattern="[l]ink_out/x")), ("Glob", dict(pattern="l?nk_out/*")), ("Glob", dict(pattern="*/x")), ("Glob", dict(pattern="**/x")),
                          ("Grep", dict(pattern="x", glob="[l]ink_out/*")), ("Glob", dict(pattern="[s]ub/*.txt")),
                          ("Bash", dict(command="cat a.md")), ("Write", dict(file_path=os.path.join(r, "b.md"), content="b")), ("Agent", dict(subagent_type="Explore", prompt="p"))):
            self.assertEqual(guard(tool, inp, r), 2, (tool, inp))

    def test_advisors_read_inside(self):
        r = self.root
        for profile in ("librarian", "arithmancer", "duelist", "librarian-check", "arithmancer-check", "duelist-check"):
            for tool, inp in (("Read", dict(file_path="a.md")), ("Grep", dict(pattern="x", path="lab")), ("Glob", dict(pattern="**/*.md")), ("LS", dict(path=r)),
                              ("Bash", dict(command="cat pages/x.md")), ("Bash", dict(command="grep -rn x lab")), ("Bash", dict(command="git log -3 HEAD~1")), ("Bash", dict(command="ls")),
                              ("Bash", dict(command="find . -name '*.md'"))):
                self.assertEqual(guard(tool, inp, r, profile), 0, (profile, tool, inp))
            for tool, inp in (("Read", dict(file_path="/etc/hosts")), ("Read", dict(file_path=os.path.join(r, "link"))), ("NotebookRead", dict(notebook_path="~/x.ipynb")),
                              ("LS", dict(path="/etc")), ("Grep", dict(pattern="x", path="link_out")), ("Glob", dict(pattern="{..}/*")),
                              ("Bash", dict(command="cat /etc/hosts")), ("Bash", dict(command="head ~/.ssh/id_rsa")), ("Bash", dict(command="tail ../outside/x")),
                              ("Bash", dict(command="grep -r secret link_out")), ("Bash", dict(command="rg --file=/etc/hosts x")), ("Bash", dict(command="grep -f/etc/hosts x")),
                              ("Bash", dict(command="find /etc -name hosts")), ("Bash", dict(command="cat link_out/*")), ("Bash", dict(command="ls /")), ("Bash", dict(command="git diff --no-index /etc/hosts a.md")),
                              ("Bash", dict(command="cat l*_out/x")), ("Bash", dict(command="grep -rf/etc/hosts lab")), ("Glob", dict(pattern="[l]ink_out/x"))) + LINKS:
                self.assertEqual(guard(tool, inp, r, profile), 2, (profile, tool, inp))
        for c in ("grep -r x sub", "rg x sub", "find sub"):   # a link met while walking is not followed
            self.assertEqual(guard("Bash", dict(command=c), r, "librarian"), 0, c)
        d = dict(hook_event_name="PreToolUse", tool_name="Read", tool_input=dict(file_path="/etc/hosts"), cwd=r, agent_id="a1", agent_type="searcher")   # a Searcher of the Librarian
        self.assertEqual(subprocess.run([sys.executable, GUARD, r, "lab", os.path.join(TMP, "notes", "notes.jsonl"), "librarian"], input=json.dumps(d), capture_output=True, text=True).returncode, 2)

    def test_steward_reads_inside(self):
        r = self.root
        for tool, inp in (("Read", dict(file_path="a.md")), ("Glob", dict(pattern="lab/*.json")), ("Bash", dict(command="cat a.md")), ("Bash", dict(command="grep -rn x lab")),
                          ("Bash", dict(command="date +%F")), ("Bash", dict(command="git log -3"))):
            self.assertEqual(guard(tool, inp, r, "steward"), 0, (tool, inp))
        for tool, inp in (("Read", dict(file_path="/etc/hosts")), ("Read", dict(file_path="link")), ("Grep", dict(pattern="x", path="link_out")), ("LS", dict(path="/etc")),
                          ("Bash", dict(command="cat /etc/hosts")), ("Bash", dict(command="cat sub/leak.txt")), ("Bash", dict(command="git diff --no-index /etc/hosts a.md"))) + LINKS:
            self.assertEqual(guard(tool, inp, r, "steward"), 2, (tool, inp))

    def test_pages_written_stay_in_the_lab(self):
        # a Lab reached through a link: its pages are written; a page or a folder of pages linked out of it is not
        r, lab = os.path.join(TMP, "linked"), os.path.join(TMP, "linked-lab")
        os.makedirs(os.path.join(lab, "pages", "library"), exist_ok=True); os.makedirs(r, exist_ok=True)
        if not os.path.lexists(os.path.join(r, "lab")):
            os.symlink(lab, os.path.join(r, "lab"))
            os.symlink(os.path.join(TMP, "outside", "x"), os.path.join(lab, "pages", "open-items.md"))
            os.symlink(os.path.join(TMP, "outside"), os.path.join(lab, "pages", "reviews"))
        for p, text in (("lab.json", "{}"), ("pages/index.md", "# Home\n"), ("pages/library/a.md", "a")):
            with open(os.path.join(lab, p), "w", encoding="utf-8") as f:
                f.write(text)
        w = lambda path: dict(file_path=path, content="x")  # noqa: E731
        self.assertEqual(guard("Write", w("lab/pages/library/a.md"), r, "librarian"), 0)
        self.assertEqual(guard("Write", dict(file_path=os.path.join(r, "lab/pages/index.md"), content="# Home\n"), r, "steward"), 0)
        self.assertEqual(guard("Write", w("lab/pages/open-items.md"), r, "steward"), 2)
        self.assertEqual(guard("Write", dict(file_path="lab/pages/index.md", notebook_path="lab/pages/open-items.md", content="x"), r, "steward"), 2)
        self.assertEqual(guard("Write", w("lab/pages/reviews/x.md"), r, "librarian-check"), 2)
        os.remove(os.path.join(lab, "pages", "open-items.md"))
        self.assertEqual(guard("Write", w("lab/pages/open-items.md"), r, "steward"), 0)
        # nor is a Lab whose whole pages folder is a link out of the project
        r = os.path.join(TMP, "linked-pages")
        if not os.path.lexists(os.path.join(r, "lab", "pages")):
            os.makedirs(os.path.join(r, "lab")); os.symlink(os.path.join(TMP, "outside"), os.path.join(r, "lab", "pages"))
            with open(os.path.join(r, "lab", "lab.json"), "w", encoding="utf-8") as f:
                f.write("{}")
        self.assertEqual(guard("Write", w("lab/pages/open-items.md"), r, "steward"), 2)


# searches that follow the links they meet, also with the option inside a group or a long option cut short
LINKS = tuple(("Bash", dict(command=c)) for c in ("grep -R x sub", "grep -rS x sub", "grep -iR x .", "grep -S x sub", "grep --dereference-recursive x .", "grep --dere x .",
                                                 "rg -L x", "rg --follow x", "find -L sub", "find -H sub", "find . -follow", "find -HL .", "ls -LR sub"))


class OwnerOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        for name in ("ask_owl", "adv_start"):
            p = mock.patch.object(server, name, return_value=("The answer.", None) if name == "ask_owl" else None)
            setattr(self, name, p.start()); self.addCleanup(p.stop)

    def post(self, path, body, owner=None, site="same-origin"):
        h = {"Content-Type": "application/json", **({"Sec-Fetch-Site": site} if site else {}), **({"X-Lab-Owner": owner} if owner else {})}
        try:
            r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode(), headers=h))
        except urllib.error.HTTPError as e:
            r = e
        return r.status, json.loads(r.read() or b"{}")

    def test_owl_needs_the_session(self):
        import owner
        code, d = self.post("/api/ask", dict(question="q"))
        self.assertEqual(code, 403); self.assertIn("only the owner", d["error"])
        self.assertFalse(self.ask_owl.called)
        s = owner.login_url(self.port).rsplit("/", 1)[1]
        loc = urllib.request.build_opener(type("Stay", (urllib.request.HTTPRedirectHandler,), dict(redirect_request=lambda *a: None)))
        try:
            loc.open(urllib.request.Request(f"http://127.0.0.1:{self.port}/owner/{s}", headers={"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document", "User-Agent": "Mozilla/5.0"}))
        except urllib.error.HTTPError as e:
            s = e.headers["Location"].split("=", 1)[1]
        code, d = self.post("/api/ask", dict(question="q"), owner=s)
        self.assertEqual((code, d.get("text")), (200, "The answer."), d)

    def test_advisor_route_takes_advisors_only(self):
        code, d = self.post("/api/advisor/writer/ask", dict(question="q"), site=None)
        self.assertIn("Only an advisor can be consulted this way.", d.get("error", ""))
        self.assertFalse(self.adv_start.called)
        code, d = self.post("/api/advisor/citations/ask", dict(question="q"), site=None)   # as tools/ask.py sends it
        self.assertEqual((code, d.get("ok")), (200, True), d)
        server.adv_change("citations", lambda s: s["threads"].remove(server.adv_thread(s, d["thread"])))
        self.assertEqual(self.adv_start.call_args[0][0], "citations")

    def test_a_question_is_the_owners_only_with_the_session(self):
        import owner
        for by in ("you", "You", " y-o-u ", "owner", "The owner", "you, the owner"):
            code, d = self.post("/api/advisor/citations/ask", dict(question="q", by=by), site=None)
            self.assertIn("Only the owner", d.get("error", ""), by)
        self.assertFalse(self.adv_start.called)
        s = "a-session-of-this-test"
        owner.SESSIONS.append(s); self.addCleanup(owner.SESSIONS.remove, s)
        for by, site, session in (("you", "same-origin", s), ("archmage", None, None)):
            code, d = self.post("/api/advisor/citations/ask", dict(question="q", by=by), site=site, owner=session)
            self.assertEqual((code, d.get("ok")), (200, True), d)
            self.assertEqual(self.adv_start.call_args[1]["by"], by)
            server.adv_change("citations", lambda st: st["threads"].remove(server.adv_thread(st, d["thread"])))


if __name__ == "__main__":
    unittest.main()
