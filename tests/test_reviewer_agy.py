"""Gemini reviewer through a synthetic agy and a local stand-in for the work log."""
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_second_model_agy import Base, agy, agy_answer, sm  # noqa: E402
from test_reviewer_engine import answer  # noqa: E402
import engine_run  # noqa: E402
import engines  # noqa: E402
import rules  # noqa: E402
import verified  # noqa: E402


class Reviewer(Base):
    def setUp(self):
        super().setUp()
        sm.herald("gemini", cid="skeptic", model="gemini-test")
        registry = sm.cast.registry()
        self.c = registry["skeptic"]
        # The synthetic role has complete evidence in its two briefs, page and watched file.
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        home = mock.patch.dict(os.environ, XDG_STATE_HOME=os.path.realpath(private.name))
        home.start()
        self.addCleanup(home.stop)
        verified.put("agy-reviewer", "agy 1")
        self.briefs = []
        for _ in range(2):
            with tempfile.NamedTemporaryFile(dir=sm.project.PAGES, suffix=".md", delete=False) as brief:
                brief.write(b"Review instructions")
                self.briefs.append(os.path.relpath(brief.name, sm.project.ROOT))
                self.addCleanup(os.remove, brief.name)
        with tempfile.NamedTemporaryFile(dir=Path(sm.project.ROOT, ".claude", "agents"), suffix=".md", delete=False, mode="w") as agent:
            agent.write("Read " + " and ".join(f"`{p}`" for p in self.briefs) + ".")
            self.addCleanup(os.remove, agent.name)
            self.c["agent"] = os.path.relpath(agent.name, sm.project.ROOT)
        entries = mock.patch.object(sm.cast, "registry", return_value=registry)
        entries.start()
        self.addCleanup(entries.stop)
        self.item = dict(id=sm.cast.new_run(), who="skeptic", page="synthetic-review.md", request="Read this. `unrelated.md`",
                         because="test", status="running", started=time.time(), file="synthetic-review.py")
        self.page = Path(sm.project.PAGES, self.item["page"])
        self.watched = Path(sm.project.ROOT, self.item["file"])
        for path in (self.page, self.watched, Path(sm.project.ROOT, "unrelated.md")):
            path.write_text("Test")
            self.addCleanup(path.unlink, missing_ok=True)
        self.answer = answer(ruling="fine", blocking=[], report_file="", report="")
        agy_answer(self.answer)
        folder = tempfile.TemporaryDirectory(dir=sm.project.STATE)
        self.addCleanup(folder.cleanup)
        self.out = os.path.join(folder.name, "run.jsonl")
        for patch in (mock.patch.object(sm.cast, "LOG_DIR", folder.name), mock.patch.object(rules, "FILE", os.path.join(folder.name, "rules.json")),
                      mock.patch.dict(os.environ, LAB_CALLER="placeholder", LAB_RULE_RUN=self.item["id"])):
            patch.start()
            self.addCleanup(patch.stop)
        rules.change(lambda items: items.append(self.item))
        config = json.loads(Path(sm.project.CONFIG).read_text())
        config["watch"] = [dict(glob=self.item["file"], who=["skeptic"])]
        sm.cast.write_atomic(sm.project.CONFIG, json.dumps(config))
        sm.project._CACHE["mtime"] = None

    def invoke(self, code, cid="skeptic"):
        with open(self.out, "w") as stream, redirect_stdout(stream), self.assertRaises(SystemExit) as ex:
            engine_run.main(["gemini", cid, self.item["id"]])
        self.assertEqual(ex.exception.code, code, Path(self.out).read_text())
        self.assertEqual(sm.server.rule_output(self.out)["error"] is None, code == 0)

    def test_only_the_owners_check_lets_a_reviewer_run_on_gemini(self):
        reviewers = [c for c in sm.cast.registry().values() if c.get("kind") == "reviewer"]
        free = [c for c in reviewers if c["id"] not in engines.CLAUDE_ONLY]
        self.assertIn("gemini", engines.families(self.c))
        self.assertEqual([c for c in reviewers if "gemini" in engines.families(c)], free)
        note = sm.server.settings_html(dict(self.c, family="gemini"))
        self.assertIn("the files they name", note)
        self.assertEqual(sm.server.model_now(self.c)["engine"], "agy")
        verified.clear("agy-reviewer")
        for c in reviewers:
            self.assertEqual(engines.families(c), sm.cast.VOICE_FAMILIES if c in free else ("claude",))
            self.assertIsNone(sm.cast.fallback_of(dict(c, family="chatgpt", fallback="gemini")))
        for check in set(verified.CHECKS) - {"agy-reviewer"}:
            verified.put(check, "1")
        self.assertNotIn("gemini", engines.families(self.c))
        with mock.patch.object(engine_run, "record") as record:
            self.invoke(1)
            record.assert_not_called()
        self.assertEqual(sm.calls(), [])

    def builder(self, daily=False):
        commit = engine_run.commit
        sm.cast.registry()["maintainability"] = dict(self.c, id="maintainability")
        for patch in (mock.patch.object(commit, "FILE", str(Path(self.out).with_name("commit.json"))),
                      mock.patch.object(commit, "item_wait")):
            patch.start()
            self.addCleanup(patch.stop)
        rules.change(lambda items: items.clear())
        if daily:
            with mock.patch.object(commit, "evening", return_value=(0, 0)):
                commit.daily_tick()
            rid = commit.load()["daily"]["run"]
        else:
            proposal, why = commit.propose("Review one file", include=[self.item["file"]])
            self.assertIsNotNone(proposal, why)
            rid = proposal["builder_run"]
        self.item = rules.load()[0]
        self.assertEqual(self.item["id"], rid)
        os.environ["LAB_RULE_RUN"] = self.item["id"]
        rules.change(lambda items: items[0].update(status="running"))
        return commit

    def test_daily_builder_reviews_only_queued_code(self):
        commit = self.builder(daily=True)
        files = commit.changed_today()
        self.assertIn(self.watched.name, files)
        self.assertEqual(commit.load()["daily"]["builder_files"], files)
        with mock.patch.object(engine_run, "record", return_value=None) as record:
            self.invoke(0, "maintainability")
            record.assert_called_once()
        self.assertCountEqual(sm.calls()[-1]["files"], [*self.briefs, *files])

    def test_daily_builder_includes_clean_code_from_todays_log(self):
        commit = engine_run.commit
        git = commit.git
        source = self.watched.with_name("Příliš žluťoučký.py")
        source.write_text("test")
        self.addCleanup(source.unlink, missing_ok=True)

        def with_log(op, *args, **kw):
            if op == "log":
                self.assertIn("-z", args)
                return 0, os.fsencode(source.name) + b"\0", b""
            return git(op, *args, **kw)

        ch = dict(files=[], busy=None, head="a" * 40)
        with mock.patch.object(commit, "changes", return_value=ch), mock.patch.object(commit, "git", side_effect=with_log), \
                mock.patch.object(engine_run, "record", return_value=None) as record:
            self.builder(daily=True)
            self.invoke(0, "maintainability")
            self.assertCountEqual(sm.calls()[-1]["files"], [*self.briefs, source.name])
            ch["head"] = "b" * 40
            self.invoke(1, "maintainability")
            record.assert_called_once()

    def test_daily_builder_rejects_stale_or_edited_evidence(self):
        commit = self.builder(daily=True)
        original = commit.load()["daily"]
        with mock.patch.object(engine_run, "record") as record:
            for changes in (dict(run="other"), dict(day="2000-01-01"), dict(head="other"), dict(builder_hashes={}),
                            dict(builder_files=[None]), dict(builder_files=[])):
                commit.change(lambda d: d.update(daily=dict(original, **changes)))
                self.invoke(1, "maintainability")
            commit.change(lambda d: d.update(daily=original))
            for changes in (dict(request="edited"), dict(status="done"), dict(stop=True), dict(page="extra.md")):
                rules.change(lambda items: items.__setitem__(0, dict(dict(self.item, status="running"), **changes)))
                self.invoke(1, "maintainability")
            rules.change(lambda items: items[0].update(page=None))
            other = self.watched.with_name("new.py")
            other.write_text("extra")
            self.addCleanup(other.unlink, missing_ok=True)
            self.invoke(1, "maintainability")
            other.unlink()
            self.watched.write_text("Edited after queueing")
            self.invoke(1, "maintainability")
            record.assert_not_called()
        self.assertFalse([c for c in sm.calls() if c["args"] != ["--version"]])

    def test_daily_builder_never_sends_partial_scope(self):
        secret = self.watched.with_name("credentials.py")
        secret.write_text("private")
        self.addCleanup(secret.unlink)
        self.builder(daily=True)
        with mock.patch.object(engine_run, "record") as record:
            self.invoke(1, "maintainability")
            record.assert_not_called()
        self.assertEqual(sm.calls(), [])

    def test_daily_builder_rejects_swapped_staged_bytes(self):
        self.builder(daily=True)
        read = agy.project_bytes
        def swapped(path, limit):
            if str(path) == self.watched.name:
                patch.stop()
                return b"Swapped during staging"
            return read(path, limit)
        patch = mock.patch.object(agy, "project_bytes", swapped)
        patch.start()
        self.addCleanup(patch.stop)
        with mock.patch.object(engine_run, "record") as record:
            self.invoke(1, "maintainability")
            record.assert_not_called()
        self.assertFalse([c for c in sm.calls() if c["args"] != ["--version"]])

    def test_daily_builder_rechecks_after_return(self):
        self.builder(daily=True)
        real = agy._run
        def edit(*a, **kw):
            result = real(*a, **kw)
            if a[0] != ["--version"]:
                self.watched.write_text("Changed during review")
            return result
        with mock.patch.object(agy, "_run", edit), mock.patch.object(engine_run, "record") as record:
            self.invoke(1, "maintainability")
            record.assert_not_called()
        self.assertTrue([c for c in sm.calls() if c["args"] != ["--version"]])

    def preview(self):
        return engine_run.builder_preview(sm.cast.registry()["maintainability"])

    def test_builder_preview_is_local_and_tracks_eligibility(self):
        commit = self.builder()
        original = commit.load()["proposal"]
        rules.change(lambda items: items[0].update(status="waiting"))
        self.assertEqual(self.preview(), ([*self.briefs, self.watched.name], None))
        self.assertFalse(engine_run.builder_current(self.item, original))
        rules.change(lambda items: items[0].update(status="done"))
        self.assertIn("waiting or running", self.preview()[1])
        rules.change(lambda items: items[0].update(status="running"))
        for changes, reason in ((dict(builder_run="other"), "no matching"), (dict(builder_files=[]), "no code"),
                                (dict(builder_hashes={}), "stale"), (dict(head="other"), "stale")):
            commit.change(lambda d: d.update(proposal=dict(original, **changes)))
            files, why = self.preview()
            self.assertEqual(files, [])
            self.assertIn(reason, why)
        commit.change(lambda d: d.update(proposal=original))
        self.watched.write_text("UNPUBLISHED")
        self.assertIn("stale", self.preview()[1])
        self.watched.unlink()
        self.assertIn("missing", self.preview()[1])
        commit.change(lambda d: d.pop("proposal"))
        self.assertIn("No active", self.preview()[1])
        self.assertEqual(sm.calls(), [])

    def test_builder_preview_withholds_sensitive_names_and_private_inputs(self):
        commit = self.builder()
        names = ["credentials.py"]
        commit.change(lambda d: d["proposal"].update(builder_files=names))
        rules.change(lambda items: items[0].update(request=commit.builder_request(commit.RULE_COMMIT, names)))
        with mock.patch.object(agy, "bundle") as stage:
            files, why = self.preview()
            self.assertEqual(files, [])
            self.assertIn("policy", why)
            self.assertNotIn(names[0], why)
            sm.private(True)
            self.assertIn("private", self.preview()[1])
            stage.assert_not_called()
        self.assertEqual(sm.calls(), [])

    def test_builder_preview_rechecks_privacy_before_showing_names(self):
        self.builder()
        with mock.patch.object(sm.cast, "forbidden", side_effect=[None, "Project became private."]):
            self.assertEqual(self.preview(), ([], "Project became private."))
        self.assertEqual(sm.calls(), [])

    def test_invalid_points_and_truncated_findings_are_refused_before_writing(self):
        finding = dict(title="t" * 200, where="w" * 300, size="hour", results="no", what="Repeated.", fix="", copies=False)
        self.assertIsNone(engine_run.bad(finding, engine_run.FINDING))
        report = Path(sm.project.PAGES, "reviews", self.item["id"] + ".md")
        self.addCleanup(report.unlink, missing_ok=True)
        for cid, fields in [
            ("referee", dict(ruling="not yet", blocking=[""])),
            ("referee", dict(ruling="may launch", to_fix=["real", ""])),
            ("maintainability", dict(findings=[finding, dict(finding, title="t" * 201)])),
            ("maintainability", dict(findings=[finding, dict(finding, where="w" * 301)])),
        ]:
            with self.subTest(cid=cid), mock.patch.object(engine_run, "run") as tool:
                response = dict(self.answer, report_file="reviews/" + report.name, report="# Review", **fields)
                self.assertIsNotNone(engine_run.record(cid, self.item, response))
                tool.assert_not_called()
                self.assertFalse(report.exists())

    def test_queued_builder_must_supply_a_report_before_recording(self):
        self.builder()
        report = Path(sm.project.PAGES, "reviews", self.item["id"] + "-maintainability.md")
        self.addCleanup(report.unlink, missing_ok=True)
        with mock.patch.object(engine_run, "run", return_value=None) as tool:
            self.invoke(1, "maintainability")
            tool.assert_not_called()
        agy_answer(dict(self.answer, report_file="reviews/" + report.name, report="# Builder review"))
        def work(argv, env):
            self.assertIn("--link=/reviews/" + report.name, argv)
            sm.cast.log_put(sm.cast.record(run=sm.cast.new_run(), rule_run=env["LAB_RULE_RUN"], who="maintainability", status="done", ended=time.time()))
        with mock.patch.object(engine_run, "run", work):
            self.invoke(0, "maintainability")
        self.assertEqual(report.read_text(), "# Builder review")

    def test_builder_gets_only_the_current_proposal(self):
        self.builder()
        Path(sm.project.ROOT, "unrelated.md").write_text("Changed elsewhere")
        files, why = self.preview()
        self.assertIsNone(why)
        html = sm.server.settings_html(sm.cast.registry()["maintainability"])
        self.assertIn(self.watched.name, html)
        self.assertNotIn("Review instructions", html)
        self.assertEqual(sm.calls(), [])
        with mock.patch.object(engine_run, "record", return_value=None) as record:
            self.invoke(0, "maintainability")
            record.assert_called_once()
        self.assertCountEqual(sm.calls()[-1]["files"], [*self.briefs, self.watched.name])
        self.assertCountEqual(files, sm.calls()[-1]["files"])

    def test_builder_stops_on_stale_or_incomplete_inputs(self):
        commit = self.builder()
        original = commit.load()["proposal"]
        with mock.patch.object(engine_run, "record") as record:
            for changes in (dict(builder_run="other"), dict(head="other"), dict(builder_files=[]),
                            dict(builder_files=[self.watched.name, "unrelated.md"]), dict(builder_hashes={})):
                commit.change(lambda d: d.update(proposal=dict(original, **changes)))
                self.invoke(1, "maintainability")
            commit.change(lambda d: d.update(proposal=original))
            self.watched.write_text("Changed since the proposal")
            self.invoke(1, "maintainability")
            self.watched.unlink()
            self.invoke(1, "maintainability")
            record.assert_not_called()
        self.assertFalse([c for c in sm.calls() if c["args"] != ["--version"]])

    def test_builder_compares_the_bytes_actually_staged(self):
        self.builder()
        read = agy.project_bytes
        def swapped(path, limit):
            return b"Other content" if str(path) == self.watched.name else read(path, limit)
        with mock.patch.object(agy, "project_bytes", swapped), mock.patch.object(engine_run, "record") as record:
            self.assertIn("stale", self.preview()[1])
            self.invoke(1, "maintainability")
            record.assert_not_called()
        self.assertFalse([c for c in sm.calls() if c["args"] != ["--version"]])

    def test_builder_rechecks_before_recording(self):
        commit = self.builder()
        real = agy._run
        def withdraw(*a, **kw):
            result = real(*a, **kw)
            if a[0] != ["--version"]:
                commit.change(lambda d: d.pop("proposal"))
            return result
        with mock.patch.object(agy, "_run", withdraw), mock.patch.object(engine_run, "record", return_value=None) as record:
            self.invoke(1, "maintainability")
            record.assert_not_called()
        self.assertTrue([c for c in sm.calls() if c["args"] != ["--version"]])

    def test_changed_review_evidence_is_never_recorded(self):
        real = agy._run

        def edit(*args, **kwargs):
            result = real(*args, **kwargs)
            if args[0] != ["--version"]:
                path.write_text("Changed during review")
            return result

        with mock.patch.object(agy, "_run", edit), mock.patch.object(engine_run, "record", return_value=None) as record:
            for path in (self.page, self.watched, Path(sm.project.ROOT, self.briefs[0])):
                with self.subTest(path=path):
                    self.invoke(1)
                    self.assertIn("changed during review", Path(self.out).read_text())
                    record.assert_not_called()
            self.builder()
            path = Path(sm.project.ROOT, self.briefs[1])
            self.invoke(1, "maintainability")
            self.assertIn("changed during review", Path(self.out).read_text())
            record.assert_not_called()

    def test_a_gemini_limit_holds_the_run_and_pauses_gemini(self):
        pauses = Path(sm.server.STATE, sm.server.usage_resume.STATE_FILE)
        self.addCleanup(pauses.unlink, missing_ok=True)
        Path(sm.BIN, "agy").write_text(f"""#!{sys.executable}
import sys
if sys.argv[1:] != ["--version"]:
    sys.exit("details " * 50 + "RESOURCE_EXHAUSTED: Quota exceeded for quota metric")
print("1.6.3")
""")
        self.invoke(1)
        sm.server.rule_close(self.item, self.c, self.out, False, None)
        held, = rules.load()
        self.assertEqual((held["status"], held["usage_family"]), ("waiting", "gemini"))
        self.assertEqual(list(sm.server.usage_resume.active(sm.server.STATE)), ["gemini"])

    def test_skeptic(self):
        def work(argv, env):
            self.assertEqual((Path(argv[0]).name, argv[1]), ("work.py", "done"))
            sm.cast.log_put(sm.cast.record(run=sm.cast.new_run(), rule_run=env["LAB_RULE_RUN"], who="skeptic", status="done", ended=time.time()))

        self.assertEqual(engines.rule_cmd(self.item, self.c)[2], "gemini")
        with mock.patch.object(engine_run, "run", work):
            self.invoke(0)
        sm.server.rule_close(self.item, self.c, self.out, False, None)
        self.assertEqual(rules.load()[0]["status"], "done")
        self.assertEqual([c["name"] for c in sm.calls()], ["agy", "agy"])
        call = sm.calls()[-1]
        args = call["args"]
        self.assertFalse(call["context"] or call["key"])
        self.assertIn(engine_run.NO_TOOLS, args[1])
        self.assertIn("gemini-test", args)
        self.assertIn("--sandbox", args)
        self.assertEqual(json.loads(args[args.index("--json-schema") + 1]), engine_run.REVIEW_SCHEMA)
        self.assertCountEqual(call["files"], [*self.briefs, self.item["file"], f"{sm.project.LABREL}/pages/{self.item['page']}"])

    def test_experiment_pages_and_folder_aliases_match_the_work_log(self):
        for page in ("experiments/index.md", "experiments/test", "experiments/test/", "experiments/test/index.md"):
            with self.subTest(page=page):
                files = engine_run.bundle_files(self.c, dict(page=page))
                expected = engine_run.experiment.page_of(page)
                self.assertEqual(files, [*self.briefs, f"{sm.project.LABREL}/pages/{expected}"])

    def test_unrelated_or_sensitive_paths(self):
        for f in ("unrelated.md", "credentials.md", "token.txt", ".GiT/config", "private.key", "secrets.env"):
            if f.startswith("."):
                self.assertFalse(agy.allowed(Path(f)))
                continue
            path = Path(sm.project.ROOT, f)
            path.write_text("test")
            self.addCleanup(path.unlink)
            self.assertEqual(engine_run.bundle_files(self.c, dict(file=f, page="../" + f), body="`" + f + "`"), [])
        self.assertFalse(agy.allowed(Path("notes/.GIT/config")))
        self.assertFalse(agy.allowed(Path("lab/pages/Secrets.md")))

    def test_missing_or_unapproved_evidence_stops_the_review(self):
        with mock.patch.object(engine_run, "record", return_value=None) as record:
            self.page.unlink()
            self.invoke(1)
            self.page.write_text("Review")
            self.watched.unlink()
            self.invoke(1)
            rules.change(lambda items: items[0].update(file="unrelated.md"))
            self.invoke(1)
            record.assert_not_called()
        self.assertFalse([c for c in sm.calls() if c["args"] != ["--version"]])

    def test_missing_input_during_staging_stops_the_review(self):
        # The file names passed the watch checks, but a linked file cannot be staged.
        self.page.unlink()
        os.link(self.watched, self.page)
        with mock.patch.object(engine_run, "record", return_value=None) as record:
            self.invoke(1)
            record.assert_not_called()
        self.assertFalse([c for c in sm.calls() if c["args"] != ["--version"]])

    def test_limits(self):
        with mock.patch.object(agy, "MAX_BUNDLE", 8):
            self.invoke(1)
        self.assertEqual([c["args"] for c in sm.calls()], [["--version"]])
        with mock.patch.object(agy, "MAX_OUTPUT", 10), mock.patch.object(engine_run, "run") as tool:
            self.invoke(1)
            tool.assert_not_called()

    def test_private(self):
        sm.private(True)
        self.invoke(1)
        self.assertEqual(sm.calls(), [])

    def test_invalid_answer_is_never_repaired(self):
        for bad in (dict(extra=1), dict(reason=""), dict(reason="bad\ud800"), dict(report_file="reviews/bad.md", report="bad\udfff"), dict(findings=[{}]), dict(blocking=[12]), dict(report_file="../unsafe.md", report="x")):
            agy_answer(dict(self.answer, **bad))
            with mock.patch.object(engine_run, "run") as tool:
                self.invoke(1)
                tool.assert_not_called()

    def test_fallback(self):
        self.without("agy")
        self.assertEqual(engines.rule_cmd(self.item, dict(self.c, fallback="chatgpt"))[2], "chatgpt")
        self.assertEqual(engines.rule_cmd(self.item, dict(self.c, fallback="claude"))[2], "gemini")
        self.invoke(1)
        self.assertEqual(sm.calls(), [])

    def test_claude_only_and_jobs(self):
        for cid in engines.CLAUDE_ONLY:
            self.assertNotIn("gemini", engines.families(dict(self.c, id=cid)))
        self.assertFalse(engines.off_claude(dict(self.item, kind="job"), self.c))
        rules.change(lambda items: items[0].update(kind="job"))
        self.invoke(1)
        self.assertEqual(sm.calls(), [])


if __name__ == "__main__":
    unittest.main()
