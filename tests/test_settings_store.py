"""The server reads and saves only the owner's form. All files and provider checks are fixtures."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from test_run_log import APP, cast, project, server
import owner
import repair
import settings_store as store


class Settings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        tmpdir = mock.patch.object(tempfile, "tempdir", scratch.name)
        tmpdir.start()
        self.addCleanup(tmpdir.stop)
        self.root = Path(tmp.name)
        folder = self.root / "lab"
        self.state = folder / "state"
        self.state.mkdir(parents=True)
        self.lab, self.cast = folder / "lab.json", folder / "cast.json"
        self.data = dict(project="Before", machines=[dict(kind="box", name="alpha", skills=["/hidden"], future="hidden")],
                         skills=["/hidden"], mcp_servers=dict(hidden=dict(command=["/hidden/mcp"], profiles=["librarian"], tools=["hidden_tool"])),
                         private_words=["hidden"], future="hidden")
        self.lab.write_text(json.dumps(self.data))
        self.reg = json.loads((Path(APP) / "template" / "cast.json").read_text())
        self.reg["extension"] = "hidden"
        self.reg["cast"][0]["settings"]["secret"] = "hidden"
        self.cast.write_text(json.dumps(self.reg))
        self.lab.chmod(0o640)
        self.cast.chmod(0o600)
        for obj, patches in ((project, dict(LAB=str(folder), CONFIG=str(self.lab), ROOT=str(self.root), STATE=str(self.state),
                                          PAGES=str(folder / "pages"), _CACHE=dict(mtime=None))),
                             (cast, dict(REGISTRY=str(self.cast), STATE=str(self.state)))):
            p = mock.patch.multiple(obj, **patches)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("chat_pick.pick_problem", return_value=None)
        self.check = p.start()
        self.addCleanup(p.stop)

    def form(self):
        result = store.request(b"{}", False)
        self.assertNotIn("error", result, result)
        self.assertNotIn("hidden", json.dumps(result))
        return result

    def change(self):
        return dict(marks=self.form()["marks"], lab=dict(project="After"), cast=dict(main=dict(effort="high")))

    def save(self, payload):
        result = store.request(json.dumps(payload).encode(), True)
        self.assertNotIn("hidden", json.dumps(result))
        return result

    def pair(self):
        return self.lab.read_bytes(), self.cast.read_bytes()

    def post(self, url, token, body, site="same-origin"):
        h = mock.Mock()
        h.local.return_value = True
        h.path = "/api/settings/" + url
        data = json.dumps(body).encode()
        h.headers = {"Content-Length": str(len(data)), "X-Lab-Owner": token, "Sec-Fetch-Site": site}
        h.rfile = io.BytesIO(data)
        with mock.patch.object(owner, "SESSIONS", ["correct"]), mock.patch.object(owner, "SAVED", {}), \
                mock.patch.object(server, "peer_pid", return_value=None), mock.patch.dict(sys.modules, {"settings_ui": mock.Mock(editor=lambda *a: "editor")}):
            server.H.do_POST(h)
        args, kw = h.send.call_args
        return kw.get("code", 200), json.loads(args[0])

    def test_probe_partitions_are_explicit_and_independent_of_monitoring(self):
        self.data["machines"][0].update(kind="slurm", partitions=["gpu"])
        self.lab.write_text(json.dumps(self.data))
        machine = self.form()["lab"]["machines"][0]
        self.assertEqual(machine["probe_partitions"], [])
        for update, expected in (({"probe_partitions": ["debug"]}, ["debug"]), ({}, ["debug"]), ({"probe_partitions": []}, [])):
            machine.pop("probe_partitions", None)
            machine.update(update)
            result = self.save(dict(marks=self.form()["marks"], lab=dict(machines=[machine]), cast={}))
            self.assertNotIn("error", result)
            saved = self.form()["lab"]["machines"][0]
            self.assertEqual(saved["partitions"], ["gpu"])
            self.assertEqual(saved["probe_partitions"], expected)

    def test_a_home_quota_needs_a_command_on_a_cluster(self):
        check = lambda kind, q: project.check_config(dict(machines=[dict(name="alpha", kind=kind, home_quota=q)]))  # noqa: E731
        cfg, problems = check("slurm", dict(command="quota-of-home", percent=80))
        self.assertEqual((cfg["machines"][0]["home_quota"], problems), (dict(command="quota-of-home", percent=80), []))
        self.assertEqual(check("slurm", dict(command="q"))[0]["machines"][0]["home_quota"]["percent"], 90)
        for kind, q in (("box", dict(command="q")), ("slurm", "q"), ("slurm", dict(command="")), ("slurm", dict(command="a\nb")), ("slurm", dict(command="q", percent=0)),
                        ("slurm", dict(command="q", percent=True)), ("slurm", dict(command="q", percent=101)), ("slurm", dict(command="q", other=1))):
            with self.subTest(kind=kind, q=q):
                cfg, problems = check(kind, q)
                self.assertIsNone(cfg["machines"][0]["home_quota"])
                self.assertTrue(any("home_quota" in p for p in problems))

    def test_bad_probe_partitions_disable_probes_and_refuse_save(self):
        before = self.pair()
        for kind, probes in (("box", ["gpu"]), ("slurm", None), ("slurm", "gpu"), ("slurm", ["gpu", "--all"]), ("slurm", [1])):
            machine = dict(name="alpha", kind=kind, probe_partitions=probes)
            cfg, problems = project.check_config(dict(machines=[machine]))
            self.assertTrue(any("probe_partitions" in p for p in problems))
            self.assertEqual(cfg["machines"][0]["probe_partitions"], [])
            result = self.save(dict(marks=self.form()["marks"], lab=dict(machines=[machine]), cast={}))
            self.assertIn("error", result)
            self.assertEqual(self.pair(), before)

    def test_owner_session_required_for_both_actions(self):
        old = self.pair()
        for action in ("read", "save"):
            self.assertEqual(self.post(action, "", self.change())[0], 403)
            self.assertEqual(self.post(action, "wrong", self.change())[0], 403)
            self.assertEqual(self.post(action, "correct", self.change(), "cross-site")[0], 403)
        self.assertEqual(old, self.pair())
        response = self.post("read", "correct", {})[1]
        self.assertEqual(response.pop("editor"), "editor")
        self.assertEqual(response["marks"], self.form()["marks"])
        self.assertEqual(self.post("save", "correct", self.change())[1]["lab"]["project"], "After")

    def test_preserve_permissions_cache_and_unshown_data(self):
        self.assertEqual(project.config()["project"], "Before")
        q = self.change()
        q["lab"]["machines"] = [dict(self.form()["lab"]["machines"][0], label="New")]
        result = self.save(q)
        self.assertNotIn("error", result, result)
        self.assertEqual(project.config()["project"], "After")
        self.assertEqual(cast.registry()["main"]["settings"]["effort"], "high")
        result.pop("recovery")
        self.assertEqual(self.form(), result)
        lab, reg = json.loads(self.lab.read_text()), json.loads(self.cast.read_text())
        self.assertEqual(lab["machines"][0]["skills"], ["/hidden"])
        self.assertEqual(lab["machines"][0]["future"], "hidden")
        self.assertEqual(lab["machines"][0]["label"], "New")
        for key in ("skills", "mcp_servers", "private_words", "future"):
            self.assertEqual(lab[key], self.data[key])
        self.reg["cast"][0]["settings"]["effort"] = "high"
        self.assertEqual(reg, self.reg)
        self.assertEqual(self.lab.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.cast.stat().st_mode & 0o777, 0o600)

    def test_set_and_clear_budget(self):
        for limit in (2.5, None):
            result = self.save(dict(marks=self.form()["marks"], lab=dict(daily_budget=limit), cast={}))
            self.assertEqual(result["lab"]["daily_budget"], limit)
            self.assertEqual(project.config()["daily_budget"], limit)

    def test_set_and_clear_the_limits_of_a_turn(self):
        for minutes in (20, None):
            limits = dict(turn_stall_minutes=minutes, turn_limit_minutes=minutes)
            result = self.save(dict(marks=self.form()["marks"], lab=limits, cast={}))
            self.assertEqual({k: result["lab"][k] for k in limits}, limits)
            self.assertEqual({k: project.config()[k] for k in limits}, limits)

    def test_legacy_limits_and_archmage_default_survive_unrelated_saves(self):
        for limit in (None, 9):
            original = dict(self.data)
            if limit:
                original["run_limit"] = limit
            self.lab.write_text(json.dumps(original))
            current = self.form()
            self.assertEqual(current["lab"]["run_limit"], limit or 4)
            self.assertEqual(current["lab"]["run_limits"], {})
            self.assertIs(current["lab"]["archmage_bypass"], True)
            self.assertNotIn("error", self.save(dict(marks=current["marks"], lab=dict(project="Edited"), cast={})))
            self.assertEqual(json.loads(self.lab.read_text()), dict(original, project="Edited"))

    def test_separate_limits_and_back_to_shared(self):
        limits = dict(hands=16, reviewers=1, advisors=3)
        old_cast = self.cast.read_bytes()
        q = dict(marks=self.form()["marks"], lab=dict(run_limit=7, run_limits=limits, archmage_bypass=False), cast={})
        self.assertEqual(self.post("save", "", q)[0], 403)
        self.assertEqual(project.config()["run_limits"], {})
        code, result = self.post("save", "correct", q)
        self.assertEqual(code, 200)
        for key, value in q["lab"].items():
            self.assertEqual(result["lab"][key], value)
            self.assertEqual(project.config()[key], value)
        result = self.save(dict(marks=result["marks"], lab=dict(run_limits={}), cast={}))
        self.assertEqual(result["lab"]["run_limit"], 7)
        self.assertEqual(project.config()["run_limits"], {})
        self.assertIs(project.config()["archmage_bypass"], False)
        self.assertEqual(self.cast.read_bytes(), old_cast)

    def test_invalid_limits_refuse_both_files(self):
        old = self.pair()
        limits = dict(hands=3, reviewers=2, advisors=4)
        q = self.change()
        for key, invalid in (("daily_budget", [0, -1, True, "2"]),
                             ("run_limit", [True, 1.5, 0, 17, None]),
                             ("run_limits", [False, [], None, {"hands": 3}, dict(limits, other=2),
                                             *[dict(limits, advisors=v) for v in (0, 17, 1.5, "2", True, None)]]),
                             ("turn_stall_minutes", [0, 1.5, 1441, True, "2"]),
                             ("turn_limit_minutes", [0, 1.5, 1441, True, "2"]),
                             ("archmage_bypass", [0, 1, None, "true", {}])):
            for value in invalid:
                with self.subTest(key=key, value=value):
                    q["lab"] = {key: value}
                    self.assertIn("error", self.save(q))
                    self.assertEqual(self.pair(), old)

    def test_late_write_to_displaced_descriptor_remains_recoverable(self):
        with self.lab.open("r+") as editor:
            saved = self.save(self.change())
            editor.write("late edit")
            editor.truncate()
        recovery = Path(saved["recovery"])
        self.assertEqual(recovery.stat().st_mode & 0o777, 0o700)
        self.assertEqual((recovery / "lab.json").read_text(), "late edit")
        self.assertEqual(json.loads(self.lab.read_text())["project"], "After")

    def test_validation_precedes_writes(self):
        old = self.pair()
        for key, value in (("lab", {"port": 82}), ("lab", {"report_dir": "a\0b"}), ("lab", {"private_words": []}), ("lab", {"machines": []}),
                           ("lab", {"machines": [{"name": "alpha", "kind": "box", "skills": []}]}),
                           ("lab", {"machines": [{"name": "alpha", "kind": "box", "ssh": ["-oProxyCommand"]}]}),
                           ("cast", {"main": {"permission_mode": "plan"}}), ("cast", {"main": {"effort": "invalid"}}),
                           ("cast", {"main": {"family": "gemini"}}), ("cast", {"missing": {}})):
            q = self.change()
            q[key] = value
            self.assertIn("error", self.save(q))
            self.assertEqual(self.pair(), old)
        self.assertIn("error", store.request(b'{"marks":{},"marks":{}}', True))
        self.assertIn("error", store.request(b'{"lab":{"project":NaN}}', True))

    def test_malformed_provider_is_not_the_default(self):
        for family in (False, 0, [], {}):
            with self.subTest(family=family):
                self.reg["cast"][0]["family"] = family
                with self.assertRaises(store.Refusal):
                    store.agents(self.reg)

    def test_ignored_archmage_provider_does_not_block_settings_or_change_on_save(self):
        self.reg["cast"][0]["family"] = "chatgpt"
        self.cast.write_text(json.dumps(self.reg))
        main = self.form()["cast"]["main"]
        self.assertEqual((main["family"], main["families"]), ("claude", ("claude",)))
        q = self.change()
        self.assertIn("error", self.save(dict(q, cast=dict(main=dict(family="chatgpt")))))
        self.assertNotIn("error", self.save(q))
        self.assertEqual(cast.registry()["main"]["family"], "chatgpt")
        self.assertEqual(cast.registry()["main"]["settings"]["effort"], "high")

    def test_provider_change_checks_availability_and_clears_old_model_and_fallback(self):
        old = self.pair()
        q = self.change()
        q["cast"] = dict(owl=dict(family="claude"))
        self.check.return_value = "hidden"
        self.assertIn("error", self.save(q))
        self.assertEqual(self.pair(), old)
        self.check.return_value = None
        self.assertNotIn("error", self.save(q))
        c = cast.registry()["owl"]
        self.assertEqual(c["family"], "claude")
        self.assertEqual(c["settings"]["model"], "")
        self.assertNotIn("fallback", c)

    def test_stale_either_file_and_replay(self):
        for path in (self.lab, self.cast):
            q = self.change()
            path.write_bytes(path.read_bytes() + b" ")
            newer = self.pair()
            self.assertIn("changed", self.save(q)["error"])
            self.assertEqual(self.pair(), newer)
        q = self.change()
        self.assertNotIn("error", self.save(q))
        self.assertIn("changed", self.save(q)["error"])

    def test_stale_even_when_replaced_with_identical_content(self):
        q = self.change()
        copy = self.lab.with_suffix(".tmp")
        copy.write_bytes(self.lab.read_bytes())
        copy.replace(self.lab)
        self.assertIn("changed", self.save(q)["error"])

    def test_second_exchange_failure_or_interrupt_rolls_back_first(self):
        original = repair.exchange
        for failure in (OSError, KeyboardInterrupt):
            old = self.pair()
            def fail(folder, name, stage, tmp):
                if name == "lab.json":
                    raise failure()
                original(folder, name, stage, tmp)
            with mock.patch.object(repair, "exchange", side_effect=fail):
                if failure is OSError:
                    self.assertIn("error", self.save(self.change()))
                else:
                    with self.assertRaises(KeyboardInterrupt):
                        self.save(self.change())
            self.assertEqual(self.pair(), old)

    def test_interrupt_after_marker_keeps_its_target(self):
        mark = repair.mark_pending
        def stop(state, path):
            mark(state, path)
            raise KeyboardInterrupt
        old = self.pair()
        with mock.patch.object(repair, "mark_pending", side_effect=stop), self.assertRaises(KeyboardInterrupt):
            self.save(self.change())
        path = Path((self.state / project.PENDING).read_text().strip())
        self.assertTrue((path / "lab.json").is_file())
        self.assertEqual(self.pair(), old)

    def test_rolled_back_file_retains_late_writes(self):
        original = repair.exchange
        opened = []
        def fail_second(folder, name, stage, tmp):
            if name == "lab.json":
                opened.append(self.cast.open("r+"))
                raise OSError()
            original(folder, name, stage, tmp)
        old = self.pair()
        with mock.patch.object(repair, "exchange", side_effect=fail_second):
            self.assertIn("error", self.save(self.change()))
        with opened[0] as editor:
            editor.write("late write")
            editor.truncate()
        retained, = Path(tempfile.gettempdir()).glob("lab-recovery-*/cast.json")
        self.assertEqual(retained.read_text(), "late write")
        self.assertEqual(self.pair(), old)

    def test_interrupt_immediately_after_swap(self):
        old = self.pair()
        original = repair.exchange
        def stop_after_swap(*args):
            original(*args)
            if stop.call_count == 2:
                raise KeyboardInterrupt
        with mock.patch.object(repair, "exchange", side_effect=stop_after_swap) as stop:
            with self.assertRaises(KeyboardInterrupt):
                self.save(self.change())
        self.assertEqual(self.pair(), old)
        self.assertFalse((self.state / project.PENDING).exists())

    def test_failed_rollback_preserves_original_and_stops_agents(self):
        old = self.pair()
        original = repair.exchange
        def disk_error(*args):
            if swap.call_count > 1:
                raise OSError()
            original(*args)
        with mock.patch.object(repair, "exchange", side_effect=disk_error) as swap:
            self.assertIn("interrupted", self.save(self.change())["error"])
        marker = self.state / project.PENDING
        path = Path(marker.read_text().strip())
        self.addCleanup(path.rmdir)
        for file in path.iterdir():
            self.addCleanup(file.unlink)
        self.assertEqual((path / "cast.json").read_bytes(), old[1])
        self.assertTrue(project.config()["private_images"])
        self.assertIn("interrupted", store.request(b"{}", False)["error"])

    def test_racing_manual_save_survives_exchange(self):
        original = repair.exchange
        raced = False
        def race(folder, name, stage, tmp):
            nonlocal raced
            if name == "lab.json" and not raced:
                raced = True
                self.lab.write_text('{"project":"manual"}')
            original(folder, name, stage, tmp)
        old = self.cast.read_bytes()
        with mock.patch.object(repair, "exchange", side_effect=race):
            self.assertIn("changed", self.save(self.change())["error"])
        self.assertTrue(raced)
        self.assertEqual(self.lab.read_text(), '{"project":"manual"}')
        self.assertEqual(self.cast.read_bytes(), old)

    def test_unsafe_targets_are_refused(self):
        for path in (self.lab, self.cast):
            tmp = path.with_suffix(".old")
            path.rename(tmp)
            path.symlink_to(tmp)
            self.assertIn("error", store.request(b"{}", False))
            path.unlink()
            os.mkfifo(path)
            if path == self.cast:
                self.assertEqual(cast.registry(), {})
            self.assertIn("error", store.request(b"{}", False))
            path.unlink()
            tmp.rename(path)
        self.cast.chmod(0o400)
        old = self.pair()
        self.assertIn("error", self.save(self.change()))
        self.assertEqual(self.pair(), old)
