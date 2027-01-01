"""Unit and integration tests for MT-8: safe Arithmancer-only algebra_check tool."""
import atexit
import contextlib
import hashlib
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(TESTS_DIR)
for _p in (TESTS_DIR, os.path.join(APP, "tools"), os.path.join(APP, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
if "project" not in sys.modules:
    TMP = tempfile.mkdtemp(prefix="lab-test-algebra-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"],
                   check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import algebra  # noqa: E402
import guard  # noqa: E402
import labmcp  # noqa: E402
import project  # noqa: E402
import tool_schema  # noqa: E402

ALL_PROFILES = (
    "archmage", "open", "steward", "reader",
    "librarian", "librarian-check",
    "arithmancer", "arithmancer-check",
    "duelist", "duelist-check",
)


class AlgebraParserSecurityTests(unittest.TestCase):
    def test_adversarial_inputs_refused(self):
        bad_exprs = [
            "x.__class__",
            "x.__class__.__mro__[1].__subclasses__()",
            "__import__('os')",
            "__import__('os').system('id')",
            "__builtins__",
            "_private + 1",
            "foo__bar + 1",
            "eval('1+1')",
            "exec('pass')",
            "open('/etc/passwd')",
            "print(x)",
            "[x for x in range(10)]",
            "(x for x in range(5))",
            "{x: x for x in range(5)}",
            "lambda x: x + 1",
            "x[0]",
            "(1, 2)",
            "[1, 2]",
            "f'{x}'",
            "True + 1",
            "None",
            "x == 1",
            "x if x else 1",
            "2**999999",
            "x**21",
            "x**(-25)",
            "x**" + str(algebra.MAX_EXPONENT + 1),
            "1" + "+1" * 300,                      # > 500 chars
            "sin(" * 30 + "x" + ")" * 30,          # depth > 25
            "sin(x, y)",                           # wrong arg count
            "sin(x=1)",                            # keyword arg
            "sin",                                 # uncalled function name
            "x & y",                               # bitwise op
            "x // 2",                              # floor div
            "x % 2",                               # modulo
            "",                                    # empty
            "   ",                                 # blank
            "x\x00 + 1",                           # control char
        ]
        for bad in bad_exprs:
            with self.subTest(expr=bad[:60]):
                with self.assertRaises(algebra.AlgebraError):
                    algebra.parse_expr(bad)

    def test_invalid_differentiation_variables_refused(self):
        for bad_var in ("", "_x", "__class__", "a__b", "1x", "pi", "e", "sin", "x+y", "True", "a" * 40):
            with self.subTest(var=bad_var):
                with self.assertRaises(algebra.AlgebraError):
                    algebra.differentiate("x**2", bad_var)


class AlgebraOperationsTests(unittest.TestCase):
    def test_known_identities_proven_equal(self):
        cases = [
            ("(x+1)**2", "x**2 + 2*x + 1"),
            ("sin(x)**2 + cos(x)**2", "1"),
            ("(a-b)*(a+b)", "a**2 - b**2"),
            ("(x**2 - 1) / (x - 1)", "x + 1"),
            ("1 + tan(x)**2", "1 / cos(x)**2"),
            ("-x", "0 - x"),
            ("0.5 * (2*x + 4)", "x + 2"),
        ]
        for lhs, rhs in cases:
            with self.subTest(lhs=lhs, rhs=rhs):
                res = algebra.equal(lhs, rhs)
                self.assertIs(res["equal"], True, res)
                self.assertEqual(res["status"], "equal", res)

    def test_concrete_false_identities_proven_not_equal(self):
        cases = [
            ("x + 1", "x + 2"),
            ("(x+1)**2", "x**2 + 1"),
            ("sin(x)**2 + cos(x)**2", "2"),
            ("sin(2*x)", "sin(x)"),
        ]
        for lhs, rhs in cases:
            with self.subTest(lhs=lhs, rhs=rhs):
                res = algebra.equal(lhs, rhs)
                self.assertIs(res["equal"], False, res)
                self.assertEqual(res["status"], "not_equal", res)
                self.assertIn("counterexample", res)

    def test_not_shown_equal_is_never_reported_as_not_equal(self):
        # Without SymPy, double-angle trig identity is not symbolically reduced,
        # yet all numeric samples agree -> MUST report status="not_shown_equal" and equal=None (never False).
        with mock.patch.object(algebra, "_sympy", None):
            res = algebra.equal("sin(2*x)", "2*sin(x)*cos(x)")
            self.assertEqual(res["status"], "not_shown_equal", res)
            self.assertIsNone(res["equal"], res)
            self.assertNotEqual(res["equal"], False)
            self.assertGreater(res.get("samples_agreed", 0), 0)

    def test_differentiate(self):
        res = algebra.differentiate("x**3 + 2*x", "x")
        self.assertEqual(res["op"], "differentiate")
        self.assertEqual(res["var"], "x")
        check = algebra.equal(res["result"], "3*x**2 + 2")
        self.assertIs(check["equal"], True, (res, check))

        res2 = algebra.differentiate("sin(x) + exp(2*x)", "x")
        check2 = algebra.equal(res2["result"], "cos(x) + 2*exp(2*x)")
        self.assertIs(check2["equal"], True, (res2, check2))

    def test_simplify(self):
        res = algebra.simplify("(x+1)**2 - x**2 - 1")
        self.assertEqual(res["op"], "simplify")
        check = algebra.equal(res["result"], "2*x")
        self.assertIs(check["equal"], True, (res, check))

        trig = algebra.simplify("sin(x)**2 + cos(x)**2")
        self.assertEqual(trig["result"], "1")

    def test_cli_entrypoint(self):
        algebra_py = os.path.join(APP, "app", "algebra.py")
        proc = subprocess.run(
            [sys.executable, algebra_py, "equal", "--expr=(x+1)**2", "--other=x**2 + 2*x + 1"],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIs(data["equal"], True)
        self.assertEqual(data["status"], "equal")

        # Adversarial input exits non-zero cleanly
        bad = subprocess.run(
            [sys.executable, algebra_py, "simplify", "--expr=__import__('os')"],
            capture_output=True, text=True, timeout=10,
        )
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("Algebra error:", bad.stderr)


class AlgebraProfileEnforcementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="lab-algebra-guard-"))
        self.enterContext(mock.patch.object(guard, "signal"))
        self.enterContext(mock.patch.object(guard, "TOOLS", guard.TOOLS.copy()))
        self.enterContext(mock.patch.dict(os.environ, LAB_HAND_SCRATCH=""))
        self._n = 0

    def judged(self, tool_input, profile, **extra):
        self._n += 1
        notes = os.path.join(self.tmp, f"notes_{self._n}.jsonl")
        payload = dict(
            hook_event_name="PreToolUse",
            tool_name="mcp__lab__algebra_check",
            tool_input=tool_input,
            cwd=project.ROOT,
            mcp_server=dict(name="lab", source="dynamic"),
            **extra,
        )
        with mock.patch.object(sys, "argv", ["guard.py", project.ROOT, project.LABREL, notes, profile, APP]), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = guard.main()
        return code == 0, err.getvalue()

    def test_profile_enforcement_in_labmcp_and_guard(self):
        sample = dict(op="equal", expr="(x+1)**2", other="x**2 + 2*x + 1")
        for profile in ALL_PROFILES:
            allowed_expected = profile in ("arithmancer", "arithmancer-check")
            with self.subTest(profile=profile):
                self.assertEqual("algebra_check" in labmcp.allowed_tools(profile=profile), allowed_expected)
                self.assertEqual(guard.typed("mcp__lab__algebra_check", profile), allowed_expected)
                ok, err = self.judged(sample, profile)
                self.assertEqual(ok, allowed_expected, (profile, err))

    def test_schema_validation_for_algebra_check(self):
        self.assertIsNone(tool_schema.problem("algebra_check", dict(op="equal", expr="-x", other="0 - x")))
        self.assertIsNone(tool_schema.problem("algebra_check", dict(op="simplify", expr="(x+1)**2")))
        self.assertIsNone(tool_schema.problem("algebra_check", dict(op="differentiate", expr="x**3 + 2*x", var="x")))
        self.assertIn("other", tool_schema.problem("algebra_check", dict(op="equal", expr="x")))
        self.assertIn("var", tool_schema.problem("algebra_check", dict(op="differentiate", expr="x")))
        self.assertIn("other", tool_schema.problem("algebra_check", dict(op="simplify", expr="x", other="y")))
        self.assertIn("var", tool_schema.problem("algebra_check", dict(op="equal", expr="x", other="x", var="x")))

    def test_end_to_end_via_labmcp_call(self):
        home = labmcp._guard_home()
        os.makedirs(home, mode=0o700, exist_ok=True)
        rid = "r-alg-1"
        secret = secrets.token_urlsafe(24)
        rec_path = os.path.join(home, f"caller_{rid}.json")
        with open(rec_path, "w", encoding="utf-8") as fh:
            json.dump(dict(kind="rule", who="proof", sent_by="rule", t=1.0,
                           mark=hashlib.sha256(secret.encode()).hexdigest()), fh)
        self.addCleanup(lambda: os.path.lexists(rec_path) and os.remove(rec_path))

        env_patch = dict(LAB_CALLER=f"{rid}.{secret}", LAB_DIR=project.LAB, XDG_STATE_HOME=os.environ["XDG_STATE_HOME"])
        with mock.patch.dict(os.environ, env_patch):
            # Allowed for arithmancer
            allowed = labmcp.allowed_tools(profile="arithmancer")
            failed, out, err = labmcp.call(
                "algebra_check",
                dict(op="differentiate", expr="x**3 + 2*x", var="x"),
                allowed,
            )
            self.assertFalse(failed, (out, err))
            data = json.loads(out)
            self.assertIs(algebra.equal(data["result"], "3*x**2 + 2")["equal"], True)

            # Refused for open and archmage
            for denied in ("open", "archmage", "librarian", "duelist", "steward"):
                failed, out, _ = labmcp.call(
                    "algebra_check",
                    dict(op="simplify", expr="x + x"),
                    labmcp.allowed_tools(profile=denied),
                )
                self.assertTrue(failed, denied)
                self.assertIn("not allowed", out)


if __name__ == "__main__":
    unittest.main()
