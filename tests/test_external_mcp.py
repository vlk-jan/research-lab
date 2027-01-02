"""Tests for MT-9: External MCP servers (off by default, per profile, named by the owner)."""
import atexit
import contextlib
import io
import json
import os
import shutil
import stat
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
if "project" not in sys.modules:   # share one temp Lab across test modules
    TMP = tempfile.mkdtemp(prefix="lab-test-extmcp-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"],
                   check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import cast  # noqa: E402
import guard  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402


VALID_CMD_SERVER = {
    "command": ["/usr/local/bin/zotero-mcp", "--readonly"],
    "profiles": ["librarian", "librarian-check"],
    "tools": ["search_items", "get_item"],
}
VALID_URL_SERVER = {
    "url": "https://mcp.example.org/v1",
    "profiles": ["archmage", "open"],
    "tools": ["lookup", "fetch.summary"],
}
ABSENT = object()   # a call whose server is not named at all


class ExternalMcpConfigValidation(unittest.TestCase):
    def test_default_empty_and_valid_entries(self):
        cfg, problems = project.check_config({})
        self.assertEqual(cfg["mcp_servers"], {})
        self.assertEqual(problems, [])

        cfg, problems = project.check_config({
            "mcp_servers": {
                "zotero": VALID_CMD_SERVER,
                "arxiv_api-1": VALID_URL_SERVER,
            }
        })
        self.assertEqual(problems, [])
        self.assertEqual(set(cfg["mcp_servers"]), {"zotero", "arxiv_api-1"})
        self.assertEqual(cfg["mcp_servers"]["zotero"]["command"], ["/usr/local/bin/zotero-mcp", "--readonly"])
        self.assertEqual(cfg["mcp_servers"]["arxiv_api-1"]["url"], "https://mcp.example.org/v1")

    def test_reserved_lab_and_invalid_server_names_rejected(self):
        for bad_name in ("lab", "Lab", "BAD", "foo__bar", "has space", "a/b", ""):
            cfg, problems = project.check_config({"mcp_servers": {bad_name: VALID_CMD_SERVER}})
            self.assertEqual(cfg["mcp_servers"], {}, bad_name)
            self.assertTrue(problems, bad_name)

    def test_wildcard_and_empty_tools_rejected(self):
        for bad_tools in (["*"], ["search_*"], ["search", "*"], [], "search", [""]):
            spec = dict(VALID_CMD_SERVER, tools=bad_tools)
            cfg, problems = project.check_config({"mcp_servers": {"zotero": spec}})
            self.assertEqual(cfg["mcp_servers"], {}, bad_tools)
            self.assertTrue(problems, bad_tools)

    def test_missing_or_invalid_command_and_url_rejected(self):
        cases = (
            {"profiles": ["librarian"], "tools": ["search"]},   # neither command nor url
            dict(VALID_CMD_SERVER, url="https://mcp.example.org/v1"),   # both command and url
            dict(VALID_CMD_SERVER, command=[]),   # empty command
            dict(VALID_CMD_SERVER, command="/usr/bin/mcp"),   # string instead of list
            dict(VALID_CMD_SERVER, command=["/usr/bin/mcp", ""]),   # empty arg
            dict(VALID_URL_SERVER, url="http://mcp.example.org/v1"),   # non-https url
            dict(VALID_URL_SERVER, url="https://"),   # missing host
            dict(VALID_CMD_SERVER, profiles=[]),   # empty profiles
            dict(VALID_CMD_SERVER, profiles=["unknown-profile"]),   # unknown profile
            dict(VALID_CMD_SERVER, extra="nope"),   # unknown key
        )
        for spec in cases:
            cfg, problems = project.check_config({"mcp_servers": {"zotero": spec}})
            self.assertEqual(cfg["mcp_servers"], {}, spec)
            self.assertTrue(problems, spec)

        # Non-dict mcp_servers value is rejected and dropped
        for bad_map in ([], None, "zotero", True):
            cfg, problems = project.check_config({"mcp_servers": bad_map})
            self.assertEqual(cfg["mcp_servers"], {}, bad_map)
            self.assertTrue(problems, bad_map)

    def test_invalid_entry_dropped_while_valid_entry_kept(self):
        cfg, problems = project.check_config({
            "mcp_servers": {
                "lab": VALID_CMD_SERVER,
                "zotero": VALID_CMD_SERVER,
                "bad": {"profiles": ["librarian"], "tools": ["*"]},
            }
        })
        self.assertEqual(list(cfg["mcp_servers"]), ["zotero"])
        self.assertEqual(len(problems), 2)


class ExternalMcpGuardAndServer(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="lab-extmcp-"))
        self.orig_config = open(project.CONFIG, encoding="utf-8").read()
        self.addCleanup(self._restore_config)
        self.user_settings = os.path.join(self.tmp, "user-settings.json")
        with open(self.user_settings, "w", encoding="utf-8") as fh:
            json.dump({}, fh)
        self.enterContext(mock.patch.object(server.castlib, "USER_SETTINGS", self.user_settings))
        self.enterContext(mock.patch.object(server, "guard_home", return_value=self.tmp))
        self.enterContext(mock.patch.object(server, "guard_install", lambda: None))
        self.enterContext(mock.patch.dict(server.GUARD_HOOK, path=os.path.join(APP, "app", "guard.py")))
        self.enterContext(mock.patch.object(guard, "signal"))
        self.enterContext(mock.patch.object(guard, "TOOLS", guard.TOOLS.copy()))
        self.enterContext(mock.patch.dict(os.environ, LAB_HAND_SCRATCH=""))
        self._n = 0

    def _restore_config(self):
        cast.write_atomic(project.CONFIG, self.orig_config)
        project._CACHE["mtime"] = None

    def write_lab_json(self, data):
        text = data if isinstance(data, str) else json.dumps(data)
        cast.write_atomic(project.CONFIG, text)
        project._CACHE["mtime"] = None

    def judged(self, tool_name, tool_input, profile="librarian", **extra):
        self._n += 1
        notes = os.path.join(self.tmp, f"notes_{self._n}.jsonl")
        if tool_name.startswith("mcp__"):   # as Claude Code names a server of --mcp-config; ABSENT leaves the field out
            extra.setdefault("mcp_server", dict(name=tool_name.split("__")[1], source="dynamic"))
            if extra["mcp_server"] is ABSENT:
                del extra["mcp_server"]
        payload = dict(hook_event_name="PreToolUse", tool_name=tool_name, tool_input=tool_input, cwd=project.ROOT, **extra)
        with mock.patch.object(sys, "argv", ["guard.py", project.ROOT, project.LABREL, notes, profile, APP]), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = guard.main()
        entries = [json.loads(ln) for ln in open(notes, encoding="utf-8") if ln.strip()] if os.path.exists(notes) else []
        return code != 0, err.getvalue(), entries

    def test_private_and_private_images_start_and_allow_no_external_server(self):
        for flag in ("private", "private_images"):
            self.write_lab_json({
                "project": "Test",
                flag: True,
                "private_words": [],
                "mcp_servers": {"zotero": VALID_CMD_SERVER, "arxiv": VALID_URL_SERVER},
            })
            # arch_guard includes NO external server even with LAB_ENABLE_TYPED_TOOLS=1
            with mock.patch.dict(os.environ, {"LAB_ENABLE_TYPED_TOOLS": "1"}):
                args, notes = server.arch_guard(f"priv_{flag}", "librarian")
                self.addCleanup(server.drop_notes, notes)
                mp = args[args.index("--mcp-config") + 1]
                cfg = json.load(open(mp, encoding="utf-8"))
                self.assertEqual(set(cfg["mcpServers"]), {"lab"}, flag)
            # guard.py refuses external MCP calls
            bad, err, notes = self.judged(
                "mcp__zotero__search_items",
                {"query": "clean"},
                "librarian",
                mcp_server={"name": "zotero", "source": "dynamic"},
            )
            self.assertTrue(bad, flag)
            self.assertEqual([n["blocked"] for n in notes], ["mcp__zotero__search_items"])

    def test_private_word_in_nested_dict_or_list_refused_and_unreadable_fails_closed(self):
        self.write_lab_json({
            "project": "Test",
            "private": False,
            "private_images": False,
            "private_words": ["Dvořák", "secretproject"],
            "mcp_servers": {"zotero": VALID_CMD_SERVER},
        })
        # Deeply nested value in dict/list (with accent-folded match)
        nested_value = {
            "filters": [
                {"tags": ["public", {"nested": ["ok", "paper by dvorak et al."]}]},
            ],
        }
        bad, err, notes = self.judged("mcp__zotero__search_items", nested_value, "librarian")
        self.assertTrue(bad)
        self.assertIn("private word", err)
        self.assertIs(notes[0].get("private"), True)

        # Deeply nested key in dict/list
        nested_key = {"outer": [{"secretproject": 1}]}
        bad, err, notes = self.judged("mcp__zotero__search_items", nested_key, "librarian")
        self.assertTrue(bad)
        self.assertIs(notes[0].get("private"), True)

        # Unreadable/invalid private_words fails closed
        for bad_pw in (None, False, "secret", [123], [""]):
            self.write_lab_json({
                "project": "Test",
                "private": False,
                "private_images": False,
                "private_words": bad_pw,
                "mcp_servers": {"zotero": VALID_CMD_SERVER},
            })
            bad, err, notes = self.judged("mcp__zotero__search_items", {"query": "clean"}, "librarian")
            self.assertTrue(bad, bad_pw)
            self.assertIn("private words", err)
            self.assertIs(notes[0].get("private"), True)

        # Duplicate key in lab.json also fails closed
        self.write_lab_json(
            '{"project":"Test","private":false,"private_words":["x"],"private_words":[],'
            '"mcp_servers":{"zotero":{"command":["/bin/echo"],"profiles":["librarian"],"tools":["search_items"]}}}'
        )
        bad, _, _ = self.judged("mcp__zotero__search_items", {"query": "clean"}, "librarian")
        self.assertTrue(bad)

    def test_off_allowlist_unconfigured_server_disallowed_profile_and_rogue_source_refused(self):
        self.write_lab_json({
            "project": "Test",
            "private": False,
            "private_images": False,
            "private_words": ["secret"],
            "mcp_servers": {"zotero": VALID_CMD_SERVER},
        })
        # Tool off allowlist
        bad, err, _ = self.judged("mcp__zotero__delete_item", {"id": "1"}, "librarian")
        self.assertTrue(bad)
        self.assertIn("allowed tool list", err)
        # Unconfigured server
        bad, err, _ = self.judged("mcp__other__search_items", {"query": "x"}, "librarian")
        self.assertTrue(bad)
        self.assertIn("configured external MCP server", err)
        # Disallowed profile
        for prof in ("archmage", "open", "steward", "arithmancer", "duelist", "reader"):
            bad, err, _ = self.judged("mcp__zotero__search_items", {"query": "x"}, prof)
            self.assertTrue(bad, prof)
            self.assertIn("profile", err)
        # Rogue (non-dynamic) mcp_server source
        for src in ({"name": "zotero", "source": "project"}, {"name": "other", "source": "dynamic"}, {"name": "zotero"}):
            bad, err, _ = self.judged("mcp__zotero__search_items", {"query": "x"}, "librarian", mcp_server=src)
            self.assertTrue(bad, src)
            self.assertIn("dynamic", err)

    def test_allowed_tool_clean_args_passes_and_arch_guard_wires_opt_in(self):
        self.write_lab_json({
            "project": "Test",
            "private": False,
            "private_images": False,
            "private_words": ["secret"],
            "mcp_servers": {"zotero": VALID_CMD_SERVER, "arxiv": VALID_URL_SERVER},
        })
        # Guard allows clean calls in allowed profiles, and only when the call names its dynamic server
        clean = {"query": "transformer attention", "filters": [{"year": 2024}]}
        bad, err, notes = self.judged("mcp__zotero__search_items", clean, "librarian")
        self.assertFalse(bad, err)
        self.assertEqual(notes, [])
        bad, err, _ = self.judged("mcp__zotero__search_items", clean, "librarian", mcp_server=ABSENT)
        self.assertTrue(bad)
        self.assertIn("dynamic", err)

        # arch_guard stays off without LAB_ENABLE_TYPED_TOOLS=1
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LAB_ENABLE_TYPED_TOOLS", None)
            args, notes = server.arch_guard("ext_off", "librarian")
            self.addCleanup(server.drop_notes, notes)
            self.assertNotIn("--mcp-config", args)
            self.assertFalse(os.path.exists(server.mcp_file(notes)))

        # arch_guard includes only the profile's external servers alongside lab with 0o600 mode
        with mock.patch.dict(os.environ, {"LAB_ENABLE_TYPED_TOOLS": "1"}):
            args, notes = server.arch_guard("ext_lib", "librarian")
            self.addCleanup(server.drop_notes, notes)
            mp = args[args.index("--mcp-config") + 1]
            self.assertEqual(stat.S_IMODE(os.stat(mp).st_mode), 0o600)
            cfg = json.load(open(mp, encoding="utf-8"))
            self.assertEqual(set(cfg["mcpServers"]), {"lab", "zotero"})
            self.assertEqual(cfg["mcpServers"]["zotero"], {"command": "/usr/local/bin/zotero-mcp", "args": ["--readonly"]})

            args2, notes2 = server.arch_guard("ext_arch", "archmage")
            self.addCleanup(server.drop_notes, notes2)
            cfg2 = json.load(open(args2[args2.index("--mcp-config") + 1], encoding="utf-8"))
            self.assertEqual(set(cfg2["mcpServers"]), {"lab", "arxiv"})
            self.assertEqual(cfg2["mcpServers"]["arxiv"], {"type": "http", "url": "https://mcp.example.org/v1"})

    def test_lab_check_lists_configured_servers_and_private_disable_note(self):
        self.write_lab_json({
            "project": "Test",
            "private": False,
            "private_images": False,
            "private_words": [],
            "mcp_servers": {"zotero": VALID_CMD_SERVER},
        })
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            bad = server.check()
        out = buf.getvalue()
        self.assertEqual(bad, 0, out)
        self.assertIn("mcp_servers.zotero: profiles [librarian, librarian-check], tools [search_items, get_item]", out)
        self.assertNotIn("disabled: private is true", out)

        # With private: true, lab check notes that external MCP servers are disabled
        self.write_lab_json({
            "project": "Test",
            "private": True,
            "private_images": False,
            "private_words": [],
            "mcp_servers": {"zotero": VALID_CMD_SERVER},
        })
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            bad = server.check()
        out = buf.getvalue()
        self.assertEqual(bad, 0, out)
        self.assertIn("mcp_servers.zotero", out)
        self.assertIn("(disabled: private is true)", out)


if __name__ == "__main__":
    unittest.main()
