"""Offline contract tests for the Lab's typed command inputs."""
import ast
import atexit
import importlib
import inspect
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
# each tool: what a client sends, and the words of the same command on a command line, for a run of the Clockwright (speed)
SAMPLES = {
    "machine_status": (dict(machine="cluster", job="007"), ["machine.py", "cluster", "007"]),
    "machine_log": (dict(machine="box", experiment="sweep", path="logs/run.txt"), ["machine.py", "box", "--log", "sweep", "logs/run.txt"]),
    "machine_fetch": (dict(machine="cluster", experiment="sweep", path="out/a.csv"), ["machine.py", "cluster", "--fetch", "sweep", "out/a.csv"]),
    "work": (dict(status="done", name="Speed check", ruling="flag", reason="Half the time is spent reading.", verdict="It reads too much.", effect="The result stands.", todo="Nothing.", level="fine", flag=["sweep-1", "sweep-2"], tokens=1200),
             ["work.py", "done", "Speed check", "--ruling=flag", "--reason=Half the time is spent reading.", "--verdict=It reads too much.", "--effect=The result stands.", "--todo=Nothing.", "--level=fine",
              "--flag=sweep-1", "--flag=sweep-2", "--tokens=1200", "--who=speed"]),
    "send_hand": ({"name": "Count the bars", "brief": BRIEF, "minutes": 5, "task": "search", "as": "worker", "anyway": True},
                  ["send.py", "hand", "Count the bars", BRIEF, "--minutes=5", "--task=search", "--as=worker", "--anyway"]),
    "send_continue": (dict(job="j0123456", message="Count again.", page=PAGE, anyway=True), ["send.py", "continue", "j0123456", "Count again.", f"--page={PAGE}", "--anyway"]),
    "send_list": ({}, ["send.py", "list"]),
    "send_status": (dict(job="j0123456"), ["send.py", "status", "j0123456"]),
    "ask": (dict(advisor="librarian", question="Is it known?", depth="shelf", page=PAGE, wait=5),
            ["ask.py", "librarian", "Is it known?", "--depth=shelf", f"--page={PAGE}", "--wait=5", "--by=speed"]),
    "discuss_add": (dict(advisor="duelist", title="A rival", about="The seed explains it.", page=PAGE),
                    ["discuss.py", "add", "duelist", "A rival", "--about=The seed explains it.", f"--page={PAGE}", "--by=speed"]),
    "discuss_list": (dict(advisor="duelist", all=True), ["discuss.py", "list", "duelist", "--all"]),
    "discuss_done": (dict(item="abc12345"), ["discuss.py", "done", "abc12345"]),
    "line_list": ({}, ["line.py", "list"]),
    "line_propose": (dict(title="Does it hold", question="Does it hold for all seeds?", why="Two pages ask it."),
                     ["line.py", "propose", "Does it hold", "--question=Does it hold for all seeds?", "--why=Two pages ask it.", "--by=speed"]),
    "line_assign": (dict(experiment=EXP, line="does-it-hold", also="other"), ["line.py", "assign", EXP, "does-it-hold", "--also=other", "--by=speed"]),
    "line_close_proposal": (dict(line="does-it-hold", reason="It is answered."), ["line.py", "close-proposal", "does-it-hold", "It is answered.", "--by=speed"]),
    "line_merge": (dict(keep="a", fold="b", why="The same."), ["line.py", "merge", "a", "b", "--why=The same.", "--by=speed"]),
    "library_check": ({}, ["library.py", "check"]),
    "library_found": (dict(work="A. Author, 2007", does="The same bound.", page=PAGE), ["library.py", "found", "A. Author, 2007", "--does=The same bound.", f"--page={PAGE}"]),
    "edit_finding": (dict(check="abc123", mechanical=True, rule="units", old="5", new="5 s"), ["edit.py", "finding", "abc123", "--mechanical", "--rule=units", "--old=5", "--new=5 s"]),
    "edit_equation": (dict(check="abc123", written="a = b", derived="a = b", agrees="yes", label="(3)"),
                      ["edit.py", "equation", "abc123", "--label=(3)", "--written=a = b", "--derived=a = b", "--agrees=yes"]),
    "edit_symbol": (dict(check="abc123", old="x", new="y", why="the page says y"), ["edit.py", "symbol", "abc123", "--old=x", "--new=y", "--why=the page says y"]),
    "look_finding": (dict(check="abc123", kind="right", picture="p.png", region="1,2,3,4", what="two labels overlap", script="plot.py"),
                     ["look.py", "finding", "abc123", "--kind=right", "--picture=p.png", "--region=1,2,3,4", "--what=two labels overlap", "--script=plot.py"]),
    "propose_experiment": (dict(question="Does the seed matter?", bar="below 0.1", minutes=5.5, script="run.py", page=PAGE),
                           ["propose.py", "experiment", "--question=Does the seed matter?", "--bar=below 0.1", "--minutes=5.5", "--script=run.py", f"--page={PAGE}", "--by=speed"]),
    "propose_list": ({}, ["propose.py", "list"]),
    "notation_check": (dict(text="# Notation\n", rename=[["a", "b"], ["c", "d"]], no_pages=True), ["notation.py", "check", "--from", "-", "--rename", "a", "b", "--rename", "c", "d", "--no-pages"]),
    "notation_propose": (dict(text="# Notation\n", why="Shorter.", keep=True), ["notation.py", "propose", "--from", "-", "--why=Shorter.", "--keep", "--by=speed"]),
    "notation_list": ({}, ["notation.py", "list"]),
    "notation_show": (dict(change="20260101-1200-abcd"), ["notation.py", "show", "20260101-1200-abcd"]),
    "experiment_status": (dict(experiment=EXP), ["experiment.py", "status", EXP]),
    "experiment_approved": (dict(experiment=EXP), ["experiment.py", "approved", EXP]),
    "experiment_estimate": (dict(experiment=EXP, minutes=30), ["experiment.py", "estimate", EXP, "--minutes=30", "--by=speed"]),
    "experiment_needs": (dict(family="sweep", mem_gb=8, note="one core"), ["experiment.py", "needs", "sweep", "--mem-gb=8", "--note=one core", "--by=speed"]),
    "experiment_family": (dict(experiment=EXP, family="sweep"), ["experiment.py", "family", EXP, "sweep"]),
    "experiment_flag_list": (dict(family="sweep"), ["experiment.py", "flag", "list", "--family=sweep"]),
    "experiment_flag_add": (dict(family="sweep", what="It reads twice.", seen="run.py", recognize="Two reads.", saving=12),
                            ["experiment.py", "flag", "add", "--family=sweep", "--what=It reads twice.", "--seen=run.py", "--recognize=Two reads.", "--saving=12", "--by=speed"]),
    "experiment_flag_edit": (dict(flag="sweep-1", saving=3, file=""), ["experiment.py", "flag", "edit", "sweep-1", "--saving=3", "--file=", "--by=speed"]),
    "experiment_flag_close": (dict(flag="sweep-1", state="fixed", reason="It reads once."), ["experiment.py", "flag", "sweep-1", "fixed", "It reads once."]),
    "experiment_stuck": (dict(experiment=EXP, text="A bar must change."), ["experiment.py", "stuck", EXP, "A bar must change."]),
    "experiment_settle": (dict(experiment=EXP), ["experiment.py", "settle", EXP]),
    "commit_finding": (dict(title="A copy", where="run.py:3", size="hour", results="no", what="The same loop.", copies=True),
                       ["commit.py", "finding", "A copy", "--where=run.py:3", "--size=hour", "--results=no", "--what=The same loop.", "--copies"]),
    "commit_findings": ({}, ["commit.py", "findings"]),
    "chatelaine_check": ({}, ["chatelaine.py", "check"]),
    "chatelaine_list": (dict(old=True), ["chatelaine.py", "list", "--old"]),
    "write": ({"task": "Write one sentence.", "from": [f"lab/pages/{PAGE}", "run.py"], "words": 20, "effort": "low"},
              ["write.py", "Write one sentence.", "--from", f"lab/pages/{PAGE}", "run.py", "--words=20", "--effort=low"]),
    "algebra_check": (dict(op="equal", expr="(x+1)**2", other="x**2 + 2*x + 1"),
                      ["algebra.py", "equal", "--expr=(x+1)**2", "--other=x**2 + 2*x + 1"]),
}


def cli_parser(script):
    """Compile just the parser declarations. No __main__ or command dispatch is run."""
    module = importlib.import_module(script.removesuffix(".py"))
    tree = ast.parse(inspect.getsource(module))
    for block in tree.body:
        if not isinstance(block, (ast.If, ast.FunctionDef)):
            continue
        start = None
        for index, stmt in enumerate(block.body):
            if not isinstance(stmt, ast.Assign) or not isinstance(stmt.value, ast.Call):
                continue
            call = ast.unparse(stmt.value.func)
            if call == "argparse.ArgumentParser":
                start = index
            elif start is not None and call in ("ap.parse_args", "ap.parse_intermixed_args", "parser.parse_args"):
                declarations = ast.Module(body=block.body[start:index], type_ignores=[])
                namespace = vars(module).copy()
                exec(compile(declarations, module.__file__, "exec"), namespace)
                return getattr(namespace[stmt.value.func.value.id], stmt.value.func.attr)
    raise AssertionError(f"Could not isolate parser declarations for {script}")


class ToolSchema(unittest.TestCase):
    def test_examples_parse_with_the_actual_commands(self):
        parsers = {}
        for name, (args, _) in SAMPLES.items():
            with self.subTest(name=name):
                words, _ = tool_schema.command_input(name, args, kind="rule", who="speed")
                script, *argv = words
                if script not in parsers:
                    parsers[script] = cli_parser(script)
                parsers[script](argv)

    def test_examples_cover_every_tool(self):
        self.assertEqual(set(SAMPLES), set(tool_schema.TOOLS))
        for name, (args, expected) in SAMPLES.items():
            with self.subTest(name=name):
                self.assertIsNone(tool_schema.problem(name, args))
                stdin = args["text"] if name in ("notation_check", "notation_propose") else ""
                self.assertEqual(tool_schema.command_input(name, args, kind="rule", who="speed"), (expected, stdin))
                schema = json.loads(json.dumps(tool_schema.input_schema(name)))
                self.assertIs(schema["additionalProperties"], False)
                self.assertLessEqual(set(args), set(schema["properties"]))
                self.assertFalse({"who", "by", "sent_by", "caller", "out"} & schema["properties"].keys())
                for key in schema["required"]:
                    self.assertIn(key, args)
                    self.assertIn(key, tool_schema.problem(name, {k: v for k, v in args.items() if k != key}))
                for field in schema["properties"].values():
                    while field:
                        self.assertFalse({"at", "path", "together", "allow_dash"} & field.keys())
                        field = field.get("items")

    def test_machine_inputs_cannot_override_the_approved_folder_or_destination(self):
        run = dict(kind="job", who="worker")
        self.assertEqual(tool_schema.command_input("machine_status", dict(machine="box"), **run), (["machine.py", "box"], ""))
        for job in ("", "12a", "١", "-1", 42):
            self.assertTrue(tool_schema.problem("machine_status", dict(machine="cluster", job=job)))
        for name in ("machine_log", "machine_fetch"):
            for extra in (dict(machine="--help"), dict(experiment="../escape"), dict(folder="/tmp"), dict(job="1"), dict(dest="copy"),
                          *(dict(path=p) for p in ("/file", "../file", "dir/.env", "dir/AGENTS.md", "logs/credentials.txt", "a//b"))):
                with self.subTest(tool=name, extra=extra), self.assertRaises(ValueError):
                    tool_schema.command_input(name, dict(SAMPLES[name][0], **extra), **run)

    def test_caller_is_supplied_separately(self):
        for key in ("who", "by", "sent_by"):
            with self.assertRaisesRegex(ValueError, "no field"):
                tool_schema.command_input("work", dict(status="done", name="Review", **{key: "referee"}), kind="job", who="speed")
        for who in ("", None, "outside/name"):
            with self.assertRaisesRegex(ValueError, "caller"):
                tool_schema.command_input("work", dict(status="done", name="Review"), kind="rule", who=who)
        for kind in (None, [], "", "owner", "advisor"):
            with self.assertRaisesRegex(ValueError, "caller kind"):
                tool_schema.command_input("send_list", {}, kind=kind, who="speed")
        self.assertEqual(tool_schema.command_input("ask", dict(advisor="duelist", thread="t"), kind="thread", who="librarian"),
                         (["ask.py", "duelist", "--thread=t", "--by=librarian"], ""))
        turn = dict(kind="turn", who="main")
        self.assertEqual(tool_schema.command_input("work", dict(status="start", name="Review"), **turn),
                         (["work.py", "start", "Review"], ""))
        self.assertEqual(tool_schema.command_input("ask", dict(advisor="librarian", thread="thread01", wait=0), **turn),
                         (["ask.py", "librarian", "--wait=0", "--thread=thread01", "--by=archmage"], ""))
        for extra in (dict(ruling="may launch"), dict(level="fine"), dict(to_fix=["Check"])):
            with self.assertRaisesRegex(ValueError, "ruling"):
                tool_schema.command_input("work", dict(status="done", name="Review", **extra), **turn)

    def test_cli_text_bounds(self):
        for name, keys in (("send_hand", "name brief"), ("send_continue", "message"),
                           ("commit_finding", "title where what"), ("propose_experiment", "question bar script page")):
            for key in keys.split():
                with self.subTest(name=name, field=key):
                    self.assertIn(key, tool_schema.problem(name, dict(SAMPLES[name][0], **{key: "  "})))
        for length in (19, 20):
            args = dict(name="Check", brief=" " + "x" * length + " ")
            self.assertEqual(tool_schema.problem("send_hand", args) is None, length == 20)
        self.assertEqual(tool_schema.input_schema("send_hand")["properties"]["brief"]["minLength"], 20)
        self.assertIsNone(tool_schema.problem("commit_finding", dict(SAMPLES["commit_finding"][0], fix="")))

    def test_consultation_needs_a_question_unless_fetching_a_thread(self):
        self.assertIn("question", tool_schema.problem("ask", dict(advisor="librarian")))

    def test_edit_fields_match_the_selected_command(self):
        base = dict(check="abc123", rule="units")
        for extra in ({}, dict(mechanical=True, judgment=True), dict(mechanical=True, old="5"),
                      dict(mechanical=True, old="5", new="5"), dict(judgment=True, where="5"),
                      dict(judgment=True, aim="State the units"), dict(rule="", judgment=True, where="5", aim="units")):
            with self.subTest(extra=extra):
                self.assertTrue(tool_schema.problem("edit_finding", dict(base, **extra)))
        self.assertIsNone(tool_schema.problem("edit_finding", dict(base, judgment=True, where="5", aim="State the units")))
        words, _ = tool_schema.command_input("edit_finding", dict(base, mechanical=True, old="  ", new=""),
                                             kind="rule", who="scribe")
        self.assertEqual(words[-2:], ["--old=  ", "--new="])
        self.assertTrue(tool_schema.problem("edit_symbol", dict(SAMPLES["edit_symbol"][0], new="x")))
        for name, keys in (("edit_equation", ("written", "derived")), ("edit_symbol", ("old", "new", "why"))):
            for key in keys:
                self.assertTrue(tool_schema.problem(name, dict(SAMPLES[name][0], **{key: ""})))

    def test_work_uses_the_same_owner_note_rules_as_the_command(self):
        work = SAMPLES["work"][0]
        self.assertIn("at most 6", tool_schema.problem("work", dict(work, verdict="one two three four five six seven")))
        self.assertIn("effect", tool_schema.problem("work", dict(work, effect="  ")))
        self.assertIn("todo", tool_schema.problem("work", dict(status="done", name="Review", level="fine")))
        self.assertIsNone(tool_schema.problem("work", dict(status="done", name="Review", ruling="fine")))

    def test_cli_numeric_bounds(self):
        for name, field, good, bad in (
            ("send_hand", "minutes", [1, 1.5, 600], [0, 0.9, 601]),
            ("propose_experiment", "minutes", [0.1], [0]),
            ("experiment_flag_add", "share", [0.1, 1], [0, 1.1]),
            ("experiment_flag_edit", "share", [0, 1], [1.1]),
            ("experiment_flag_add", "fix", [0.5], [0]),
            ("experiment_flag_edit", "fix", [0], [-1]),
        ):
            for value in good + bad:
                with self.subTest(name=name, field=field, value=value):
                    args = dict(SAMPLES[name][0], **{field: value})
                    self.assertEqual(tool_schema.problem(name, args) is None, value in good)
        self.assertEqual(tool_schema.input_schema("experiment_flag_add")["properties"]["share"],
                         dict(type="number", exclusiveMinimum=0, maximum=1))

    def test_launch_rulings_match_the_work_command(self):
        base = dict(status="done", name="Review")
        for extra in (dict(to_fix=["Check"]), dict(ruling="flag", blocking=["Wrong"]),
                      dict(ruling="not yet"), dict(ruling="not yet", blocking=["  "]),
                      dict(ruling="may launch", blocking=["Wrong"])):
            with self.subTest(extra=extra):
                self.assertIsNotNone(tool_schema.problem("work", dict(base, **extra)))
        for extra in (dict(ruling="may launch", blocking=["  "]), dict(ruling="not yet", blocking=["Fix"])):
            args = dict(base, **extra)
            self.assertIsNone(tool_schema.problem("work", args))
            with self.assertRaisesRegex(ValueError, "referee"):
                tool_schema.command_input("work", args, kind="rule", who="worker")
            self.assertIn("--who=referee", tool_schema.command_input("work", args, kind="rule", who="referee")[0])

    def test_argument_boundaries(self):
        run = dict(kind="job", who="worker")
        task = "Keep $HOME, spaces, quotes ' and a newline\nintact."
        self.assertEqual(tool_schema.command_input("write", {"quiet": False, "from": [], "task": task}, **run),
                         (["write.py", task], ""))
        args = dict(ruling="may launch", to_fix=["Two words", "a=b"], name="Review", status="done", tokens_in=0)
        self.assertEqual(tool_schema.command_input("work", args, kind="rule", who="referee"),
                         (["work.py", "done", "Review", "--ruling=may launch", "--to-fix=Two words", "--to-fix=a=b", "--tokens-in=0", "--who=referee"], ""))
        for flag in ("add", "edit", "list"):
            with self.assertRaisesRegex(ValueError, "subcommand"):
                tool_schema.command_input("experiment_flag_close", dict(flag=flag, state="fixed", reason="Done"), **run)
        for bad in (dict(rename=[["a", "--keep"]]), dict(rename=[["a"]])):
            with self.assertRaises(ValueError):
                tool_schema.command_input("notation_check", dict(text="Draft", **bad), **run)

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
