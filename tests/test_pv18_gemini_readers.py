"""Offline unit tests for PV-18: gate-respected Gemini read-only bundle runner."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_second_model_agy import Base, agy, agy_answer, sm  # noqa: E402
import engines  # noqa: E402


RULING_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["ruling", "reason", "notes"],
    "properties": {
        "ruling": {"type": "string", "enum": ["fine", "flag", "return", ""]},
        "reason": {"type": "string"},
        "notes": {"type": "array", "items": {"type": "string"}},
    },
}


class GeminiReadonlyRoles(Base):
    def setUp(self):
        super().setUp()
        self.folder = tempfile.TemporaryDirectory(dir=sm.project.ROOT)
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.doc = self.root / "target.md"
        self.doc.write_text("# Target\nSome verified content.\n", encoding="utf-8")
        self.extra = self.root / "unstaged.md"
        self.extra.write_text("Must never be staged.\n", encoding="utf-8")
        self.rel_doc = str(self.doc.relative_to(sm.project.ROOT))
        self.log_dir = tempfile.TemporaryDirectory(dir=sm.project.STATE)
        self.addCleanup(self.log_dir.cleanup)
        patch = mock.patch.object(sm.cast, "LOG_DIR", self.log_dir.name)
        patch.start()
        self.addCleanup(patch.stop)
        agy_answer({"ruling": "fine", "reason": "All checks passed.", "notes": ["Checked target.md"]})

    def test_gate_false_refuses_cleanly_and_calls_nothing(self):
        self.assertFalse(engines.READER_AGY_VERIFIED)
        for cid in sorted(engines.GEMINI_READONLY_ROLES):
            with self.subTest(cid=cid):
                why = engines.gemini_readonly_problem(cid)
                self.assertIsNotNone(why)
                self.assertIn("P0-8", why)
                res = engines.run_readonly_gemini(cid, "Review target.md", [self.rel_doc], schema=RULING_SCHEMA)
                self.assertIsNone(res["answer"])
                self.assertIn("P0-8", res["error"])
        self.assertEqual(sm.calls(), [])
        # CLAUDE_ONLY and existing reviewer families stay intact while gate is False.
        self.assertEqual(engines.CLAUDE_ONLY, ("editor", "steward", "viewer", "citations", "proof", "speed", "resources"))
        for c in sm.cast.registry().values():
            if c.get("kind") == "reviewer":
                self.assertNotIn("gemini", engines.families(c))

    def test_non_readonly_roles_are_refused_even_when_gate_is_true(self):
        with mock.patch.object(engines, "READER_AGY_VERIFIED", True):
            for cid in ("viewer", "editor", "main", "worker", "searcher", "writer", "herald", "owl", "unknown", None):
                with self.subTest(cid=cid):
                    self.assertIsNotNone(engines.gemini_readonly_problem(cid))
                    res = engines.run_readonly_gemini(cid, "Review", [self.rel_doc], schema=RULING_SCHEMA)
                    self.assertIsNone(res["answer"])
                    self.assertTrue(res["error"])
        self.assertEqual(sm.calls(), [])

    def test_all_readonly_roles_stage_selected_files_and_return_structured_rulings(self):
        expected_roles = {
            "citations", "proof", "skeptic", "audit",
            "maintainability", "speed", "resources", "steward", "referee",
        }
        self.assertEqual(engines.GEMINI_READONLY_ROLES, expected_roles)
        with mock.patch.object(engines, "READER_AGY_VERIFIED", True):
            for cid in sorted(expected_roles):
                with self.subTest(cid=cid):
                    ruling = "" if cid == "steward" else "fine"
                    expected = {"ruling": ruling, "reason": f"Reviewed by {cid}.", "notes": [cid]}
                    agy_answer(expected)
                    self.assertIsNone(engines.gemini_readonly_problem(cid))
                    res = engines.run_readonly_gemini(
                        cid, f"Review as {cid}", [self.rel_doc, self.rel_doc],
                        schema=RULING_SCHEMA, model="gemini-test", effort="low",
                    )
                    self.assertIsNone(res["error"])
                    self.assertEqual(res["answer"], expected)
                    self.assertEqual(res["tokens_in"], 28539)
                    self.assertEqual(res["tokens_out"], 2213)
                    call = sm.calls()[-1]
                    self.assertEqual(call["files"], [self.rel_doc])
                    self.assertFalse(os.path.exists(call["cwd"]))
                    args = call["args"]
                    self.assertIn("--sandbox", args)
                    self.assertIn("--mode", args)
                    self.assertEqual(args[args.index("--mode") + 1], "plan")
                    self.assertEqual(json.loads(args[args.index("--json-schema") + 1]), RULING_SCHEMA)
                    self.assertEqual(args[args.index("--effort") + 1], "low")
                    self.assertEqual(args[args.index("--model") + 1], "gemini-test")
                    self.assertEqual(sm.cast.log_read(cid), [])

    def test_privacy_settings_and_private_words(self):
        with mock.patch.object(engines, "READER_AGY_VERIFIED", True):
            sm.private(True)
            self.assertIn("private", engines.gemini_readonly_problem("audit"))
            res = engines.run_readonly_gemini("audit", "Review", [self.rel_doc], schema=RULING_SCHEMA)
            self.assertIsNone(res["answer"])
            self.assertIn("private", res["error"])
            self.assertEqual(sm.calls(), [])

            sm.private(False)
            cfg = json.loads(Path(sm.project.CONFIG).read_text(encoding="utf-8"))
            cfg["private_images"] = True
            sm.cast.write_atomic(sm.project.CONFIG, json.dumps(cfg))
            sm.project._CACHE["mtime"] = None
            self.assertIsNotNone(engines.gemini_readonly_problem("audit"))
            res = engines.run_readonly_gemini("audit", "Review", [self.rel_doc], schema=RULING_SCHEMA)
            self.assertIsNone(res["answer"])
            self.assertTrue(res["error"])
            self.assertEqual(sm.calls(), [])

            cfg["private_images"] = False
            cfg["private_words"] = ["orchid"]
            sm.cast.write_atomic(sm.project.CONFIG, json.dumps(cfg))
            sm.project._CACHE["mtime"] = None
            with tempfile.TemporaryDirectory(dir=sm.project.ROOT) as state, \
                    mock.patch.object(sm.cast, "STATE", state), \
                    mock.patch.object(sm.server, "STATE", state):
                self.assertIsNone(engines.gemini_readonly_problem("audit"))
                res = engines.run_readonly_gemini("audit", "Check orchid experiment", [self.rel_doc], schema=RULING_SCHEMA)
                self.assertIsNone(res["error"])
                self.assertEqual(res["answer"]["ruling"], "fine")
                notices = sm.server.private_notices()
                self.assertEqual(len(notices), 1)
                self.assertEqual((notices[0]["who"], notices[0]["provider"]), ("audit", "Gemini"))
                self.assertNotIn("orchid", str(notices[0]))

    def test_missing_agy_refuses_cleanly(self):
        self.without("agy")
        with mock.patch.object(engines, "READER_AGY_VERIFIED", True):
            why = engines.gemini_readonly_problem("referee")
            self.assertIn("agy", why)
            res = engines.run_readonly_gemini("referee", "Review", [self.rel_doc], schema=RULING_SCHEMA)
            self.assertIsNone(res["answer"])
            self.assertIn("agy", res["error"])
        self.assertEqual(sm.calls(), [])

    def test_escaping_symlinked_secret_and_oversized_files_refused_before_staging(self):
        outside_dir = tempfile.TemporaryDirectory()
        self.addCleanup(outside_dir.cleanup)
        outside = Path(outside_dir.name) / "outside.md"
        outside.write_text("outside secret", encoding="utf-8")

        sym_escape = self.root / "sym_escape.md"
        sym_escape.symlink_to(outside)
        sym_internal = self.root / "sym_internal.md"
        sym_internal.symlink_to(self.doc)
        sym_dir = self.root / "sym_dir"
        sym_dir.symlink_to(self.root)
        hardlink = self.root / "hardlink.md"
        os.link(self.extra, hardlink)
        secret_file = self.root / "credentials.md"
        secret_file.write_text("top secret", encoding="utf-8")
        key_file = self.root / "private.key"
        key_file.write_text("key", encoding="utf-8")
        hidden_dir = self.root / ".hidden"
        hidden_dir.mkdir()
        hidden_file = hidden_dir / "note.md"
        hidden_file.write_text("hidden", encoding="utf-8")

        bad_inputs = [
            "../outside.md",
            str(outside),
            str(sym_escape.relative_to(sm.project.ROOT)),
            str(sym_internal.relative_to(sm.project.ROOT)),
            str((sym_dir / "target.md").relative_to(sm.project.ROOT)),
            str(hardlink.relative_to(sm.project.ROOT)),
            str(secret_file.relative_to(sm.project.ROOT)),
            str(key_file.relative_to(sm.project.ROOT)),
            str(hidden_file.relative_to(sm.project.ROOT)),
            str((self.root / "missing.md").relative_to(sm.project.ROOT)),
            "bad\x00name.md",
        ]
        with mock.patch.object(engines, "READER_AGY_VERIFIED", True), \
                mock.patch.object(agy, "bundle", side_effect=AssertionError("bundle must not be called")):
            for bad in bad_inputs:
                with self.subTest(bad=bad):
                    res = engines.run_readonly_gemini("skeptic", "Review", [self.rel_doc, bad], schema=RULING_SCHEMA)
                    self.assertIsNone(res["answer"])
                    self.assertTrue(res["error"])
            with mock.patch.object(agy, "MAX_BUNDLE", 4):
                res = engines.run_readonly_gemini("skeptic", "Review", [self.rel_doc], schema=RULING_SCHEMA)
                self.assertIsNone(res["answer"])
                self.assertIn("limit", res["error"])
        self.assertEqual(sm.calls(), [])

    def test_failed_exit_and_malformed_json_return_error_without_recording(self):
        with mock.patch.object(engines, "READER_AGY_VERIFIED", True):
            # Malformed / duplicate / schema-violating JSON responses
            bad_payloads = [
                "not json at all",
                '{"ruling":"fine","ruling":"flag","reason":"dup","notes":[]}',
                '{"ruling":"fine","reason":"missing notes"}',
                '{"ruling":"fine","reason":"extra","notes":[],"extra":1}',
                '{"ruling":"invalid","reason":"bad enum","notes":[]}',
                '{"ruling":"fine","reason":123,"notes":[]}',
                '{"ruling":"fine","reason":"bad item","notes":[1]}',
                '{"ruling":"fine","reason":"nan","notes":[]}'.replace('"nan"', "NaN"),
            ]
            for payload in bad_payloads:
                with self.subTest(payload=payload):
                    agy_answer(payload)
                    res = engines.run_readonly_gemini("proof", "Review", [self.rel_doc], schema=RULING_SCHEMA)
                    self.assertIsNone(res["answer"])
                    self.assertTrue(res["error"])
                    self.assertEqual(sm.cast.log_read("proof"), [])

            # Non-zero exit even with SUCCESS event
            with Path(sm.BIN, "agy").open("a", encoding="utf-8") as stub:
                stub.write('if args != ["--version"]: sys.exit(9)\n')
            agy_answer({"ruling": "fine", "reason": "draft", "notes": []})
            res = engines.run_readonly_gemini("proof", "Review", [self.rel_doc], schema=RULING_SCHEMA)
            self.assertIsNone(res["answer"])
            self.assertIn("exit 9", res["error"])
            self.assertEqual(sm.cast.log_read("proof"), [])


if __name__ == "__main__":
    unittest.main()
