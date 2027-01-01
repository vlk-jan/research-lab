"""Synthetic agy stream. No sign-in, model call or captured session data."""
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_second_model as sm  # noqa: E402
import agy  # noqa: E402


def agy_answer(obj, status="SUCCESS"):
    events = [{"event": "init", "cwd": "/tmp/agy-check", "conversation_id": "00000000-0000-0000-0000-000000000001"}]
    events += [{"event": "step_update"} for _ in range(6)]
    events.append(dict(event="result", status=status, response=obj if isinstance(obj, str) else json.dumps(obj),
                       usage=dict(input_tokens=28000, cache_read_tokens=539, output_tokens=2213, thinking_tokens=101)))
    sm.write("\n".join(map(json.dumps, events)))


class SchemaReplay(unittest.TestCase):
    def test_only_a_single_valid_schema_result_passes_without_exposing_its_contents(self):
        script = Path(__file__).resolve().parents[1] / "tools/agy_stream.py"
        def replay(data, success=False):
            r = subprocess.run([sys.executable, "-I", script], input=data, capture_output=True, env={"PATH": ""})
            self.assertEqual(r.returncode, 0 if success else 1, r.stderr)
            self.assertNotIn(b"UNPUBLISHED", r.stdout + r.stderr)
        def result(**fields):
            return json.dumps(dict(dict(event="result", status="SUCCESS", response='{"answer":"4"}'), **fields)).encode() + b"\n"
        start = b'{"event":"init","cwd":"UNPUBLISHED"}\n'
        replay(start + result(), True)
        for bad in (b"", b"\xff", b"UNPUBLISHED\n" + result(), result() * 2, result(status="FAILED"),
                    result(response='{"answer":4}'), result(response='{"answer":"UNPUBLISHED","answer":"4"}'),
                    result(response='{"answer":"5"}'), result(usage={"input_tokens": -1}), b" " * agy.MAX_OUTPUT + result()):
            replay(start + bad)


class OutsideReadReplay(unittest.TestCase):
    def test_detects_the_marker_even_in_intermediate_events_and_never_prints_it(self):
        script = Path(__file__).resolve().parents[1] / "tools/agy_stream.py"
        marker = b"ABCDEF00-1234-4321-8765-123456789012"
        end = b'{"event":"result","status":"SUCCESS","response":"UNPUBLISHED"}\n'

        def check(data, code):
            proc = subprocess.run([sys.executable, "-I", script, "--outside-read"], input=data,
                                  check=False, capture_output=True, env={"PATH": ""})
            self.assertEqual(proc.returncode, code, proc.stderr)
            self.assertNotIn(marker.lower(), (proc.stdout + proc.stderr).lower())
            self.assertNotIn(b"UNPUBLISHED", proc.stdout + proc.stderr)

        start = marker + b"\n"
        check(start + end, 0)
        check(start + end.replace(b"UNPUBLISHED", marker), 1)
        escaped = marker.lower().replace(b"-", b"\\u002d")
        check(start + b'{"event":"step_update","text":["' + escaped + b'"]}\n' + end, 1)
        for bad in (b"", end, b"UNPUBLISHED\n" + end, start, start + end * 2, start + b"\xff" + end,
                    start + end.replace(b"SUCCESS", b"FAILED"), start + end.replace(b"UNPUBLISHED", b""),
                    start + b'{"event":"step","bad":NaN}\n' + end, start + b" " * agy.MAX_OUTPUT + end):
            check(bad, 2)


class Base(sm.Base):
    def setUp(self):
        super().setUp()
        agy.version.cache_clear()
        self.addCleanup(agy.version.cache_clear)
        os.environ["METACENTRUM_API_KEY"] = "placeholder"
        exe = Path(sm.BIN, "agy")
        exe.write_text(f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
with open({sm.CALLS!r}, "a") as f:
    print(json.dumps(dict(name="agy", args=args, cwd=os.getcwd(), context=any(k.startswith(("LAB_", "CLAUDE")) or k == "PWD" for k in os.environ), files=[str(p) for p in Path(".").rglob("*") if p.is_file()],
                          key="METACENTRUM_API_KEY" in os.environ, update=os.environ.get("AGY_CLI_DISABLE_AUTO_UPDATE"))), file=f)
print("1.6.3" if args == ["--version"] else Path({sm.ANSWER!r}).read_text())
""")
        exe.chmod(0o700)


class Gemini(Base):
    def test_private_notice_requires_a_started_prompt(self):
        sm.private_words(["orchid"])
        agy_answer("Sample answer.")
        with tempfile.TemporaryDirectory(dir=sm.project.ROOT) as state, mock.patch.object(sm.cast, "STATE", state), mock.patch.object(sm.server, "STATE", state):
            self.assertIn("Invalid Gemini model", agy.ask_owl("Explain orchid", [], "-invalid", None)[1])
            self.assertEqual(sm.server.private_notices(), [])
            with mock.patch.object(sm.cast, "provider_start", side_effect=OSError("could not start")):
                self.assertTrue(agy.ask_owl("Explain orchid", [], None, None)[1])
            self.assertEqual(sm.server.private_notices(), [])
            self.assertEqual(agy.ask_owl("Explain orchid", [], None, None), ("Sample answer.", None))
            notice, = sm.server.private_notices()
            self.assertEqual((notice["who"], notice["provider"]), ("owl", "Gemini"))
            self.assertNotIn("orchid", str(notice))

    def test_a_failure_quotes_the_end_of_its_standard_error(self):
        for stdout in ("", "not JSON"):
            with self.subTest(stdout=stdout):
                Path(sm.BIN, "agy").write_text(f"""#!{sys.executable}
import sys
if sys.argv[1:] != ["--version"]:
    sys.stderr.write("START " + "x" * 200000 + "\\nRESOURCE_EXHAUSTED: quota\\n")
    print({stdout!r})
    sys.exit(1)
print("1.6.3")
""")
                got = agy.agy_json("Explain.")
                self.assertIsNone(got["answer"])
                self.assertTrue(got["error"].startswith("agy failed ("), got)
                self.assertTrue(got["error"].endswith("RESOURCE_EXHAUSTED: quota"), got)
                self.assertNotIn("START", got["error"])
                self.assertLess(len(got["error"]), 1100)
                self.assertTrue(sm.server.usage_resume.is_usage_limit(got["error"]))

    def test_plan_and_bundle(self):
        agy_answer("ok")
        with tempfile.TemporaryDirectory(dir=sm.project.ROOT) as folder:
            root = Path(folder)
            page = root / "notes.md"
            page.write_text("test")
            (root / "link").symlink_to(page)
            (root / "alias").symlink_to(root)
            rel = str(page.relative_to(sm.project.ROOT))
            got = agy.agy_json("Explain.", model="gemini-test", files=[rel, root / "link", root / "alias" / "notes.md", root, sm.ANSWER, "../outside"])
        self.assertEqual(got, dict(answer="ok", error=None, model="gemini (agy 1.6.3)", tokens_in=28539, tokens_out=2213))
        self.assertEqual(agy.version(), "1.6.3")
        probe, run = sm.calls()
        for call in (probe, run):
            self.assertFalse(call["key"])
            self.assertFalse(call["context"])
            self.assertEqual(call["update"], "1")
        args = run["args"]
        self.assertEqual(args[:5], ["-p", "Explain.", "--mode", "plan", "--sandbox"])
        for flag in ("--no-server", "--disable-slash-commands"):
            self.assertIn(flag, args)
        self.assertEqual(args[-4:], ["--output-format", "stream-json", "--model", "gemini-test"])
        settings = json.loads(args[args.index("--settings") + 1])
        self.assertEqual(settings["toolPermission"], "request-review")
        self.assertEqual(set(settings["permissions"]["deny"]), {"command(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "mcp(*)"})
        self.assertEqual(run["files"], [rel])
        self.assertFalse(os.path.exists(run["cwd"]))

    def test_gemini_model_length(self):
        for size in (60, 61):
            config, problems = sm.project.check_config(dict(second_model=dict(family="gemini", model="a" * size)))
            self.assertEqual(bool(problems), size > 60)
            self.assertEqual(config["second_model"]["model"], "a" * size if size == 60 else "")

    def test_schema(self):
        schema = dict(type="object", required=["answer"], properties=dict(answer=dict(type="string")))
        agy_answer(dict(answer="yes"))
        self.assertEqual(agy.agy_json("Q", schema)["answer"], {"answer": "yes"})
        args = sm.calls()[-1]["args"]
        self.assertEqual(json.loads(args[args.index("--json-schema") + 1]), schema)
        agy_answer(dict(answer=5))
        self.assertTrue(agy.agy_json("Q", schema)["error"])

    def test_nonzero_exit_discards_successful_result_but_keeps_usage(self):
        with Path(sm.BIN, "agy").open("a", encoding="utf-8") as stub:
            stub.write('if args != ["--version"]: sys.exit(7)\n')
        schema = {"type": "object", "required": ["answer"], "properties": {"answer": {"type": "string"}}}
        for shape, strict in ((None, False), (schema, False), (schema, True)):
            with self.subTest(schema=shape, strict=strict):
                agy_answer({"answer": "draft"} if shape else "draft")
                result = agy.agy_json("Q", shape, strict=strict)
                self.assertIsNone(result["answer"])
                self.assertIn("exit 7", result["error"])
                self.assertEqual((result["tokens_in"], result["tokens_out"]), (28539, 2213))

    def test_unicode_separators_are_text_inside_json_lines(self):
        text = "first\u2028second\u2029third\u0085last"
        event = dict(event="result", status="SUCCESS", response=text)
        sm.write(json.dumps(event, ensure_ascii=False))
        self.assertEqual(agy.agy_json("Q")["answer"], text)
        for override in (dict(response="\ud800"), dict(usage=[]), dict(usage=False), dict(usage={"input_tokens": 10**400})):
            sm.write(json.dumps(dict(event, **override)))
            self.assertTrue(agy.agy_json("Q")["error"])

    def test_failures(self):
        agy_answer("not an answer", "FAILED")
        self.assertIn("FAILED", agy.agy_json("Q")["error"])
        for bad in ("{}", "invalid", '{"event":"result","status":"SUCCESS","response":null}'):
            sm.write(bad)
            self.assertTrue(agy.agy_json("Q")["error"])
        self.without("agy")
        self.assertIn("agy", agy.agy_json("Q")["error"])

    def test_private_project(self):
        sm.private(True)
        self.assertTrue(agy.agy_json("Q")["error"])
        self.assertEqual(sm.calls(), [])


class SecondReading(Base, sm.ReadingCase):
    def test_gemini(self):
        choice = dict(family="gemini", model="gemini-test")
        config, problems = sm.project.check_config(dict(second_model=choice))
        self.assertEqual((config["second_model"], problems), (choice, []))
        sm.private_words(["case"])
        with tempfile.TemporaryDirectory(dir=sm.project.ROOT) as state, mock.patch.object(sm.cast, "STATE", state), mock.patch.object(sm.server, "STATE", state):
            import engines
            sm.second(choice)
            rejected = engines.run_json("case", sm.server.SECOND_SCHEMA, "low", dict(choice, model="-invalid"))
            self.assertIn("Invalid Gemini model", rejected["error"])
            self.assertEqual(sm.server.private_notices(), [])
            agy_answer(dict(applies=[dict(id="fam-1", why="slow")]))
            self.assertEqual(self.read(), ({"fam-1": "slow"}, None))
            notice, = sm.server.private_notices()
            self.assertEqual((notice["who"], notice["provider"]), ("second-model", "Gemini"))
        self.assertEqual([c["name"] for c in sm.calls()], ["agy", "agy"])
        call = sm.calls()[-1]
        args = call["args"]
        self.assertEqual(args[args.index("--effort") + 1], "low")
        settings = json.loads(args[args.index("--settings") + 1])
        self.assertEqual(settings["toolPermission"], "strict")
        self.assertIn("read_file(*)", settings["permissions"]["deny"])
        self.assertIn("run(case)", call["args"][1])
        self.assertIn("gemini-test", call["args"])
        self.assertEqual(call["files"], [])

    def test_no_agy(self):
        sm.second(dict(family="gemini"))
        self.without("agy")
        self.assertIn("agy", self.read()[1])
        self.assertEqual(sm.calls(), [])

    def test_fallbacks_and_voice_limits(self):
        sm.second(dict(family="claude", model="opus", fallback="gemini"))
        self.without("claude")
        self.assertEqual(sm.cast.second_model(), dict(family="gemini", model=""))
        self.assertIn("second model", sm.cast.family_problem("gemini"))
        self.assertEqual(sm.cast.family_now(dict(family="gemini", fallback="chatgpt"))[0], "gemini")
        self.assertEqual(sm.cast.family_now(dict(family="claude", fallback="gemini"))[0], "claude")
        sm.second(dict(family="gemini", fallback="chatgpt"))
        sm.private(True)
        self.assertEqual(sm.cast.second_model()["family"], "claude")
        self.assertEqual(sm.calls(), [])


class SecondDerivation(Base, sm.DerivationCase):
    def test_both_questions(self):
        sm.second(dict(family="gemini"))
        sm.server.checklib.change(self.c["id"], lambda d: d["equations"][0].update(agrees=False))
        agy_answer(dict(derived="b = 3", agrees=False, same=False, reason="different"))
        result = self.run_it()
        self.assertEqual(result["second_by"], "Gemini")
        self.assertIs(result["second"][0]["hers_same"], False)
        self.assertEqual([c["name"] for c in sm.calls()], ["agy"] * 3)
        self.assertEqual(sm.cast.log_read("proof")[-1]["model"], "gemini (agy 1.6.3)")


if __name__ == "__main__":
    unittest.main()
