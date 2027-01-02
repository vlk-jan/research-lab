"""Offline tests for app/second_look.py (PV-16) using only a synthetic agy on PATH."""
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
import second_look  # noqa: E402
import verified  # noqa: E402

PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x00"
    b"\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


class SecondLook(Base):
    def setUp(self):
        super().setUp()
        self.folder = tempfile.TemporaryDirectory(dir=sm.project.ROOT)
        self.addCleanup(self.folder.cleanup)
        self.img = Path(self.folder.name, "fig.png")
        self.img.write_bytes(PNG_1X1)
        self.sibling = Path(self.folder.name, "other.md")
        self.sibling.write_text("Other project notes that must never be staged.")
        self.rel_img = str(self.img.relative_to(sm.project.ROOT))
        self.log_dir = tempfile.TemporaryDirectory(dir=sm.project.STATE)
        self.addCleanup(self.log_dir.cleanup)
        log_patch = mock.patch.object(sm.cast, "LOG_DIR", self.log_dir.name)
        log_patch.start()
        self.addCleanup(log_patch.stop)
        self.valid_payload = dict(
            summary="Axis label clips the legend.",
            findings=[
                dict(severity="high", issue="The x-axis label overlaps the legend box.", suggestion="Move the legend above the plot."),
                dict(severity="low", issue="Caption omits units for latency.", suggestion="State milliseconds in the caption."),
            ],
        )
        agy_answer(self.valid_payload)

    def test_gate_blocks_until_verified(self):
        self.assertFalse(verified.ok("agy-picture"))
        ok, why = second_look.available()
        self.assertFalse(ok)
        self.assertIn("P0-8", why)
        res = second_look.run(self.rel_img, "Latency by batch size.")
        self.assertFalse(res["ok"])
        self.assertIn("P0-8", res["error"])
        self.assertEqual(sm.calls(), [])

    def test_painter_stays_on_claude(self):
        self.assertIn("viewer", engines.CLAUDE_ONLY)
        painter = sm.cast.registry().get("viewer")
        if painter:
            self.assertEqual(engines.families(painter), ("claude",))

    def test_bundle_contains_only_picture_caption_and_rules(self):
        with tempfile.TemporaryDirectory() as dest:
            staged = second_look.bundle(self.rel_img, "Latency curve.", "Use readable labels.", dest)
            files = sorted(str(p.relative_to(dest)) for p in Path(dest).rglob("*") if p.is_file())
            self.assertEqual(files, ["caption.txt", "picture.png", "rules.md"])
            self.assertEqual(sorted(staged["files"]), files)
            self.assertEqual(Path(dest, "picture.png").read_bytes(), PNG_1X1)
            self.assertEqual(Path(dest, "caption.txt").read_text(), "Latency curve.\n")
            self.assertEqual(Path(dest, "rules.md").read_text(), "Use readable labels.\n")

    def test_privacy_gates_and_private_words(self):
        with mock.patch.object(verified, "ok", {"agy-picture"}.__contains__):
            sm.private(True)
            ok, why = second_look.available()
            self.assertFalse(ok)
            self.assertIn("private", why.lower())
            res = second_look.run(self.rel_img, "Caption")
            self.assertFalse(res["ok"])
            self.assertIn("private", res["error"].lower())
            self.assertEqual(sm.calls(), [])

            sm.private(False)
            cfg = json.loads(Path(sm.project.CONFIG).read_text())
            cfg["private_images"] = True
            sm.cast.write_atomic(sm.project.CONFIG, json.dumps(cfg))
            sm.project._CACHE["mtime"] = None
            ok, why = second_look.available()
            self.assertFalse(ok)
            self.assertIn("private", why.lower())
            res = second_look.run(self.rel_img, "Caption")
            self.assertFalse(res["ok"])
            self.assertIn("private", res["error"].lower())
            self.assertEqual(sm.calls(), [])

            cfg["private_images"] = False
            cfg["private_words"] = ["orchid"]
            sm.cast.write_atomic(sm.project.CONFIG, json.dumps(cfg))
            sm.project._CACHE["mtime"] = None
            self.assertEqual(second_look.available(), (True, None))
            res = second_look.run(self.rel_img, "Orchid latency curve.")
            self.assertTrue(res["ok"], res["error"])

    def test_missing_agy_refuses(self):
        with mock.patch.object(verified, "ok", {"agy-picture"}.__contains__):
            self.without("agy")
            ok, why = second_look.available()
            self.assertFalse(ok)
            self.assertIn("agy", why)
            res = second_look.run(self.rel_img, "Caption")
            self.assertFalse(res["ok"])
            self.assertIn("agy", res["error"])
            self.assertEqual(sm.calls(), [])

    def test_outside_and_symlink_images_refused_before_staging(self):
        with tempfile.TemporaryDirectory() as outside:
            ext_img = Path(outside, "outside.png")
            ext_img.write_bytes(PNG_1X1)
            esc_link = Path(self.folder.name, "escape.png")
            esc_link.symlink_to(ext_img)
            dir_link = Path(self.folder.name, "linked_dir")
            dir_link.symlink_to(outside)
            hard = Path(self.folder.name, "hard.png")
            os.link(self.img, hard)
            secret = Path(self.folder.name, "secrets.png")
            secret.write_bytes(PNG_1X1)

            bad_paths = [
                str(ext_img),
                "../outside.png",
                str(esc_link.relative_to(sm.project.ROOT)),
                str((dir_link / "outside.png").relative_to(sm.project.ROOT)),
                str(hard.relative_to(sm.project.ROOT)),
                str(self.sibling.relative_to(sm.project.ROOT)),
                str(secret.relative_to(sm.project.ROOT)),
                "does/not/exist.png",
            ]
            with mock.patch.object(verified, "ok", {"agy-picture"}.__contains__):
                for bad in bad_paths:
                    with self.subTest(path=bad):
                        res = second_look.run(bad, "Caption")
                        self.assertFalse(res["ok"])
                        self.assertTrue(res["error"])
            self.assertEqual(sm.calls(), [])

    def test_valid_run_attributes_findings_and_cleans_up(self):
        with mock.patch.object(verified, "ok", {"agy-picture"}.__contains__):
            res = second_look.run(
                self.rel_img,
                "Latency by batch size.",
                page="experiments/exp1.md",
                rules_text="No overlapping text.",
                record=True,
                model="gemini-test",
                effort="medium",
            )
        self.assertTrue(res["ok"], res["error"])
        self.assertIsNone(res["error"])
        self.assertEqual(res["who"], "gemini")
        self.assertEqual(res["attribution"], "Gemini second look")
        self.assertEqual(res["page"], "experiments/exp1.md")
        self.assertEqual(res["summary"], "Axis label clips the legend.")
        self.assertEqual((res["tokens_in"], res["tokens_out"]), (28539, 2213))
        self.assertEqual(len(res["findings"]), 2)
        for finding in res["findings"]:
            self.assertEqual(finding["who"], "gemini")
            self.assertEqual(finding["attribution"], "Gemini second look")
        self.assertEqual([c["name"] for c in sm.calls()], ["agy", "agy"])
        call = sm.calls()[-1]
        self.assertEqual(sorted(call["files"]), ["caption.txt", "picture.png", "rules.md"])
        self.assertFalse(os.path.exists(call["cwd"]))
        self.assertFalse(call["context"] or call["key"])
        self.assertEqual(json.loads(call["args"][call["args"].index("--json-schema") + 1]), second_look.schema())
        log = sm.cast.log_read("gemini")
        self.assertEqual(len(log), 1)
        self.assertEqual((log[0]["who"], log[0]["name"], log[0]["status"]), ("gemini", "Gemini second look", "done"))
        self.assertEqual(sm.cast.log_read("viewer"), [])

    def test_changed_bundle_never_reaches_gemini(self):
        run = agy.agy_json

        def altered(*args, **kwargs):
            folder = Path(kwargs["bundle_dir"])
            (folder / name).write_bytes(b"unexpected")
            return run(*args, **kwargs)

        with mock.patch.object(verified, "ok", {"agy-picture"}.__contains__), mock.patch.object(agy, "agy_json", altered), \
                mock.patch.object(agy, "version", return_value="offline"), mock.patch.object(agy, "_run") as dispatch:
            for name in ("extra.md", "rules.md", "caption.txt", "picture.png"):
                with self.subTest(name=name):
                    result = second_look.run(self.rel_img, "Caption", record=True)
                    self.assertIn("inputs changed", result["error"])
                    dispatch.assert_not_called()
        self.assertEqual(sm.cast.log_read("gemini"), [])

    def test_picture_replaced_during_review_discards_findings(self):
        def answer(*args, **kwargs):
            self.img.write_bytes(PNG_1X1 + b"changed")
            return dict(answer=self.valid_payload)

        with mock.patch.object(verified, "ok", {"agy-picture"}.__contains__), mock.patch.object(agy, "agy_json", answer):
            result = second_look.run(self.rel_img, "Caption", record=True)
        self.assertFalse(result["ok"])
        self.assertIn("picture changed", result["error"])
        self.assertEqual(result["findings"], [])
        self.assertEqual(sm.cast.log_read("gemini"), [])

    def test_strict_parser_rejects_malformed_without_dropping_points(self):
        bad_inputs = [
            "not json",
            "[]",
            42,
            None,
            dict(summary="ok"),
            dict(findings=[]),
            dict(summary="ok", findings=[], extra=1),
            dict(summary="", findings=[]),
            dict(summary="   ", findings=[]),
            dict(summary="bad\x00char", findings=[]),
            dict(summary="ok", findings="not a list"),
            dict(summary="ok", findings=[dict(severity="high", issue="ok", suggestion="fix"), dict(severity="invalid", issue="x", suggestion="y")]),
            dict(summary="ok", findings=[dict(severity="high", issue="", suggestion="fix")]),
            dict(summary="ok", findings=[dict(severity="high", issue="ok", suggestion="   ")]),
            dict(summary="ok", findings=[dict(severity="high", issue="ok", suggestion="fix", extra=True)]),
            '{"summary":"ok","summary":"dup","findings":[]}',
            '{"summary":"ok","findings":[NaN]}',
        ]
        for raw in bad_inputs:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    second_look.parse_findings(raw)

    def test_malformed_or_failed_agy_records_nothing_and_cleans_up(self):
        with mock.patch.object(verified, "ok", {"agy-picture"}.__contains__):
            # Malformed structured response (one valid item + one bad item -> must not silently drop)
            agy_answer(dict(
                summary="Looks okay.",
                findings=[
                    dict(severity="low", issue="Small font.", suggestion="Increase font size."),
                    dict(severity="bogus", issue="Bad severity.", suggestion="Fix."),
                ],
            ))
            res = second_look.run(self.rel_img, "Caption", record=True)
            self.assertFalse(res["ok"])
            self.assertIn("Malformed", res["error"])
            self.assertEqual(sm.cast.log_read("gemini"), [])
            self.assertFalse(os.path.exists(sm.calls()[-1]["cwd"]))

            # Failed agy status
            agy_answer(self.valid_payload, status="FAILED")
            res = second_look.run(self.rel_img, "Caption", record=True)
            self.assertFalse(res["ok"])
            self.assertIn("FAILED", res["error"])
            self.assertEqual(sm.cast.log_read("gemini"), [])
            self.assertFalse(os.path.exists(sm.calls()[-1]["cwd"]))

            # Non-zero exit code even with SUCCESS payload
            with Path(sm.BIN, "agy").open("a", encoding="utf-8") as stub:
                stub.write('if args != ["--version"]: sys.exit(5)\n')
            agy_answer(self.valid_payload, status="SUCCESS")
            res = second_look.run(self.rel_img, "Caption", record=True)
            self.assertFalse(res["ok"])
            self.assertIn("exit 5", res["error"])
            self.assertEqual(sm.cast.log_read("gemini"), [])
            self.assertFalse(os.path.exists(sm.calls()[-1]["cwd"]))


if __name__ == "__main__":
    unittest.main()
