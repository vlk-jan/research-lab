"""Offline contract tests for the Lab's typed command inputs."""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-schema-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import project  # noqa: E402
import tool_schema  # noqa: E402

EXP = "typed-tools-test"
PAGE = f"experiments/{EXP}/index.md"
BRIEF = "Read the page and count its bars, then say how many there are."
SAMPLES = {
    "work": dict(status="done", name="Speed check", ruling="flag", reason="Half the time is spent reading.", verdict="It reads too much.", effect="The result stands.", todo="Nothing.", level="fine", flag=["sweep-1", "sweep-2"], tokens=1200),
    "send_hand": {"name": "Count the bars", "brief": BRIEF, "minutes": 5, "task": "search", "as": "worker", "anyway": True},
    "send_continue": dict(job="j0123456", message="Count again.", page=PAGE, anyway=True),
    "send_list": {},
    "send_status": dict(job="j0123456"),
    "ask": dict(advisor="librarian", question="Is it known?", depth="shelf", page=PAGE, wait=5),
    "discuss_add": dict(advisor="duelist", title="A rival", about="The seed explains it.", page=PAGE),
    "discuss_list": dict(advisor="duelist", all=True),
    "discuss_done": dict(item="abc12345"),
    "line_list": {},
    "line_propose": dict(title="Does it hold", question="Does it hold for all seeds?", why="Two pages ask it."),
    "line_assign": dict(experiment=EXP, line="does-it-hold", also="other"),
    "line_close_proposal": dict(line="does-it-hold", reason="It is answered."),
    "line_merge": dict(keep="a", fold="b", why="The same."),
    "library_check": {},
    "library_found": dict(work="A. Author, 2007", does="The same bound.", page=PAGE),
    "edit_finding": dict(check="abc123", mechanical=True, rule="units", old="5", new="5 s"),
    "edit_equation": dict(check="abc123", written="a = b", derived="a = b", agrees="yes", label="(3)"),
    "edit_symbol": dict(check="abc123", old="x", new="y", why="the page says y"),
    "look_finding": dict(check="abc123", kind="right", picture="p.png", region="1,2,3,4", what="two labels overlap", script="plot.py"),
    "propose_experiment": dict(question="Does the seed matter?", bar="below 0.1", minutes=5.5, script="run.py", page=PAGE),
    "propose_list": {},
    "notation_check": dict(text="# Notation\n", rename=[["a", "b"], ["c", "d"]], no_pages=True),
    "notation_propose": dict(text="# Notation\n", why="Shorter.", keep=True),
    "notation_list": {},
    "notation_show": dict(change="20260101-1200-abcd"),
    "experiment_status": dict(experiment=EXP),
    "experiment_approved": dict(experiment=EXP),
    "experiment_estimate": dict(experiment=EXP, minutes=30),
    "experiment_needs": dict(family="sweep", mem_gb=8, note="one core"),
    "experiment_family": dict(experiment=EXP, family="sweep"),
    "experiment_flag_list": dict(family="sweep"),
    "experiment_flag_add": dict(family="sweep", what="It reads twice.", seen="run.py", recognize="Two reads.", saving=12),
    "experiment_flag_edit": dict(flag="sweep-1", saving=3, file=""),
    "experiment_flag_close": dict(flag="sweep-1", state="fixed", reason="It reads once."),
    "experiment_stuck": dict(experiment=EXP, text="A bar must change."),
    "experiment_settle": dict(experiment=EXP),
    "commit_finding": dict(title="A copy", where="run.py:3", size="hour", results="no", what="The same loop.", copies=True),
    "commit_findings": {},
    "chatelaine_check": {},
    "chatelaine_list": dict(old=True),
    "write": {"task": "Write one sentence.", "from": [f"lab/pages/{PAGE}", "run.py"], "words": 20, "effort": "low"},
}


class ToolSchema(unittest.TestCase):
    def test_examples_cover_every_tool(self):
        self.assertEqual(set(SAMPLES), set(tool_schema.TOOLS))
        for name, args in SAMPLES.items():
            with self.subTest(name=name):
                self.assertIsNone(tool_schema.problem(name, args))
                schema = json.loads(json.dumps(tool_schema.input_schema(name)))
                self.assertIs(schema["additionalProperties"], False)
                self.assertLessEqual(set(args), set(schema["properties"]))
                self.assertFalse({"who", "by", "sent_by", "caller", "out"} & schema["properties"].keys())
                for key in schema["required"]:
                    self.assertIn(key, args)
                    self.assertIn(key, tool_schema.problem(name, {k: v for k, v in args.items() if k != key}))
                for field in schema["properties"].values():
                    while field:
                        self.assertFalse({"at", "path", "together"} & field.keys())
                        field = field.get("items")

    def test_exported_choices_are_independent(self):
        status = tool_schema.input_schema("work")["properties"]["status"]
        status["enum"].append("stop")
        self.assertIn("one of", tool_schema.problem("work", dict(status="stop", name="A check")))

    def test_owner_actions_are_absent(self):
        for name in ("commit_propose", "commit_clear", "push", "experiment_launch", "experiment_relaunch",
                     "experiment_end", "experiment_score", "experiment_complete", "experiment_withdraw"):
            self.assertEqual(tool_schema.problem(name, {}), "Unknown tool")
        self.assertIn("no field out", tool_schema.problem("write", dict(task="Write.", out="draft")))

    def test_bad_arguments(self):
        ok = dict(status="start", name="A check")
        for more, words in ((dict(who="referee"), "no field who"), (dict(by="you"), "no field by"), ({"sent-by": "you"}, "no field sent-by"), (dict(note="x" * 2001), "2000"), (dict(note=5), "text"),
                            (dict(note=None), "text"), (dict(note="--who=referee"), "dash"), (dict(name="-x"), "dash"), (dict(name="--"), "dash"), (dict(tokens="5"), "number"), (dict(tokens=True), "number"),
                            (dict(cost=float("nan")), "number"), (dict(tokens=-1), "number"), (dict(status="stop"), "one of"), (dict(flag="f-1"), "list"), (dict(flag=["-f"]), "dash"),
                            (dict(flag=["f"] * 21), "list"), (dict(note="a\0b"), "control"), (dict(note="\ud800"), "control")):
            self.assertIn(words, tool_schema.problem("work", dict(ok, **more)) or "", more)
        for args in (None, [], "text", {1: "not a field"}):
            self.assertIn("object", tool_schema.problem("work", args))
        self.assertIn("true or false", tool_schema.problem("send_hand", dict(name="Count", brief=BRIEF, anyway="yes")))
        self.assertIn("id", tool_schema.problem("ask", dict(advisor="librarian", thread="../../archmage")))
        self.assertIn("list", tool_schema.problem("notation_check", dict(text="Draft", rename=[["a"]])))

    def test_a_path_stays_in_the_project(self):
        away = tempfile.mkdtemp(prefix="lab-test-schema-away-")
        self.addCleanup(shutil.rmtree, away)
        with tempfile.TemporaryDirectory(dir=project.ROOT) as folder:
            link = os.path.join(folder, "outside")
            os.symlink(away, link)
            bad = os.path.relpath(link, project.ROOT)
            self.assertIn("path", tool_schema.problem("write", {"task": "Write.", "from": [bad + "/x.py"]}))
        with tempfile.TemporaryDirectory(dir=project.PAGES) as folder:
            os.symlink(away, os.path.join(folder, "outside"))
            bad = os.path.basename(folder) + "/outside/x.py"
            for p in (away, " " + away, "../x.py", "lab/../../x.py", "lab/..", bad, "pages/" + bad, "lab/pages/" + bad):
                for name, args in (("write", {"task": "Write.", "from": [p]}), ("experiment_status", dict(experiment=p)),
                                   ("ask", dict(advisor="librarian", page=p)), ("line_propose", dict(title="a", question="b", findings=p))):
                    self.assertIn("path", tool_schema.problem(name, args) or "", (name, p))
