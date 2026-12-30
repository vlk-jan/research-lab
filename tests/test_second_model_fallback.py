"""Tests of a character's `fallback` in cast.json that is not a family: the primary provider still works.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no model is called)

The stand-ins of test_second_model.py are used.
"""
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # a sibling test module, whichever way the tests are run
import test_second_model as sm  # noqa: E402
from test_second_model import APP, cast, project, server  # noqa: E402

BAD = (False, 0, [], {}, "chatgpt-typo")


class Fallback(sm.Base):
    def setUp(self):
        super().setUp()
        now = time.time()
        msgs = [dict(name=n, who="worker", started=now + i, ended=now + i, status="done", say=f"message {n}") for i, n in enumerate(("one", "two", "three"))]
        self.keys = [server.item_key(w) for w in msgs]
        for name, value in (("news_today", []), ("work_file", msgs)):
            p = mock.patch.object(server, name, lambda value=value: value)
            p.start(); self.addCleanup(p.stop)

    def item(self, k):
        return dict(key=self.keys[k], importance="later", headline="H", text="T", needs_you=False)

    def test_the_herald_uses_her_own_provider(self):
        for bad in BAD:
            for first in ("chatgpt", "claude"):
                with self.subTest(bad=bad, first=first):
                    sm.herald(first); sm.fallback("herald", bad)
                    response = dict(items=[self.item(k) for k in range(3)])
                    if first == "chatgpt": sm.write(json.dumps(response))
                    else: sm.answer(response)
                    server.herald_once()
                    self.assertEqual([c["name"] for c in sm.calls()], ["codex" if first == "chatgpt" else "claude"])
                    self.assertEqual(set(server.herald_load()), set(self.keys))
                    self.assertTrue(all(not x.get("unjudged") for x in server.herald_load().values()))
                    os.remove(server.HERALD_FILE)
                    if os.path.exists(sm.CALLS): os.remove(sm.CALLS)

    def test_the_herald_with_a_first_family_that_has_a_problem_is_refused_too(self):
        self.without("codex")
        sm.herald("chatgpt"); sm.fallback("herald", False)
        server.herald_once()
        self.assertEqual(sm.calls(), [])
        self.assertTrue(all(x["unjudged"] for x in server.herald_load().values()))
        self.assertEqual(cast.family_now(cast.registry()["herald"])[0], "chatgpt")

    def test_without_the_key_she_runs_as_before(self):
        for none in (None, ""):
            sm.herald("claude"); sm.fallback("herald", none)
            sm.answer(dict(items=[self.item(k) for k in range(3)]))
            server.herald_once()
            self.assertEqual([c["name"] for c in sm.calls()], ["claude"])
            os.remove(sm.CALLS); os.remove(server.HERALD_FILE)

    def test_the_writer_tool_ignores_a_bad_fallback(self):
        for bad in BAD:
            sm.herald("chatgpt", cid="writer"); sm.fallback("writer", bad)
            sm.write("One line.")
            r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet"], capture_output=True, text=True, env=dict(os.environ, LAB_DIR=project.LAB))
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([c["name"] for c in sm.calls()], ["codex"] * len(BAD))

    def test_the_card_still_draws(self):
        for bad in BAD:
            sm.herald("chatgpt"); sm.fallback("herald", bad)
            m = server.model_now(cast.registry()["herald"])
            self.assertIsInstance(m, dict); self.assertEqual(m["engine"], "codex"); self.assertIs(m["fallback"], False)

    def test_a_field_that_is_not_text_never_raises_and_is_not_taken_as_the_default_family(self):
        for field in ("family", "fallback"):
            for bad in ([], {}, 7, None):
                with self.subTest(field=field, bad=bad):
                    sm.herald("chatgpt"); data = json.load(open(cast.REGISTRY, encoding="utf-8"))
                    for c in data["cast"]:
                        if c["id"] == "herald":
                            c[field] = bad
                    cast.write_atomic(cast.REGISTRY, json.dumps(data))
                    family = cast.family_now(cast.registry()["herald"])[0]
                    server.model_now(cast.registry()["herald"])
                    if field == "family" and bad not in (None, ""):
                        self.assertIn("not one the Lab knows", cast.family_problem(family))   # refused, not run on ChatGPT
                    if field == "fallback" and bad is not None:
                        self.assertEqual(family, "chatgpt")


if __name__ == "__main__":
    unittest.main()
