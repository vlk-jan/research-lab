"""Tests that a second click on a thing to discuss opens the conversation the first click started.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-reopen-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402
import discuss  # noqa: E402


class DiscussReopen(unittest.TestCase):
    def setUp(self):
        cid = server.LIBRARIAN
        self.cid = cid
        f = server.adv_file(cid)
        was = open(f, "rb").read() if os.path.exists(f) else None   # put back what was found, nothing else
        self.addCleanup(lambda: open(f, "wb").write(was) if was is not None else os.path.lexists(f) and os.remove(f))
        self.item = discuss.add(cid, "A paper to read", "Why it matters.")
        self.addCleanup(discuss.change, lambda items: items.__setitem__(slice(None), [i for i in items if i["id"] != self.item["id"]]))

    def click(self):
        return server.adv_post(self.cid, "new", dict(discuss=self.item["id"]))

    def test_second_click_opens_the_same_thread(self):
        a, b = self.click(), self.click()
        self.assertEqual(a["thread"], b["thread"])
        mine = [t for t in server.adv_state(self.cid)["threads"] if t.get("discuss") == self.item["id"]]
        self.assertEqual(len(mine), 1)

    def test_invalid_archive_choice_leaves_the_conversation_open(self):
        tid = self.click()["thread"]
        for flag in ("false", None, 1):
            result = server.adv_post(self.cid, "archive", dict(thread=tid, archived=flag))
            self.assertIn("error", result)
            self.assertFalse(server.adv_thread(server.adv_state(self.cid), tid).get("archived"))

    def test_archived_thread_comes_back(self):
        tid = self.click()["thread"]
        server.adv_post(self.cid, "archive", dict(thread=tid))
        self.assertTrue(server.adv_thread(server.adv_state(self.cid), tid)["archived"])
        self.assertEqual(self.click()["thread"], tid)
        self.assertFalse(server.adv_thread(server.adv_state(self.cid), tid)["archived"])

    def test_missing_thread_is_made_again(self):
        tid = self.click()["thread"]
        server.adv_change(self.cid, lambda d: d["threads"].remove(server.adv_thread(d, tid)))
        new = self.click()["thread"]
        self.assertNotEqual(new, tid)
        item = next(i for i in discuss.open_items(self.cid) if i["id"] == self.item["id"])
        self.assertEqual(item["thread"], new)

    def test_two_clicks_at_once_make_one_thread(self):
        for _ in range(5):
            item = discuss.add(self.cid, "Again", "Why.")
            self.addCleanup(discuss.change, lambda items, n=item["id"]: items.__setitem__(slice(None), [i for i in items if i["id"] != n]))
            gate, got = threading.Barrier(2), []
            def go():
                gate.wait()
                got.append(server.adv_post(self.cid, "new", dict(discuss=item["id"]))["thread"])
            ts = [threading.Thread(target=go) for _ in range(2)]
            [t.start() for t in ts]; [t.join() for t in ts]
            self.assertEqual(len(set(got)), 1)
            self.assertEqual(len([t for t in server.adv_state(self.cid)["threads"] if t.get("discuss") == item["id"]]), 1)

    def test_a_thread_that_is_not_a_dict_is_skipped(self):
        server.adv_change(self.cid, lambda d: d["threads"].extend(["junk", 3, None]))
        self.assertTrue(self.click()["ok"])
        self.assertEqual(self.click()["thread"], self.click()["thread"])

    def test_a_thread_of_the_wrong_shape_stops_no_reader(self):   # the drawer, a thread's view and the bar of every page read this file
        good = self.click()["thread"]
        bad = [{"id": 5}, {"id": "t1", "chat": "x"}, {"id": "t2", "title": "T", "kind": "owner"}, {"id": "t3", "title": "T", "kind": ["x"], "chat": []},
               {"id": "t4", "title": "T", "kind": "owner", "chat": [5, "x", {"role": "you"}, {"role": 1, "text": "t"}, {"role": "advisor", "text": "kept"}], "updated": "x"}]
        server.adv_change(self.cid, lambda d: d["threads"].extend(bad))
        ids = [t["id"] for t in server.adv_view(self.cid)["threads"]]
        self.assertIn(good, ids); self.assertIn("t4", ids); self.assertNotIn("t1", ids); self.assertNotIn(5, ids)
        self.assertEqual([m["text"] for m in server.adv_thread_view(self.cid, "t4")["chat"]], ["kept"])
        self.assertIn("error", server.adv_thread_view(self.cid, "t1"))
        self.assertIn(self.cid, server.advisors_now())
        for whole in ('[1]', '"x"', '{"threads": "x"}', '{"threads": {"a": 1}}'):   # the file itself of another shape
            with open(server.adv_file(self.cid), "w", encoding="utf-8") as f:
                f.write(whole)
            self.assertEqual(server.adv_view(self.cid)["threads"], [])
            self.assertIn(self.cid, server.advisors_now())
        self.assertTrue(self.click()["ok"])

    def readers(self, tid=None):
        """Every reader of the two files: the advisor's page, the drawer, a thread, the bar of every page and the click on Discuss."""
        server.adv_view(self.cid); server.adv_sections(self.cid); server.cast_page(self.cid); server.advisors_now()
        if tid:
            server.adv_thread_view(self.cid, tid)
        server.adv_post(self.cid, "new", dict(discuss=self.item["id"]))
        with mock.patch.object(server, "poll_once", lambda: None):
            with urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}/api/status") as r:
                self.assertEqual(r.status, 200)

    def test_every_field_of_another_shape_stops_no_reader(self):   # both files are writable by agents
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))
        was = open(discuss.FILE, "rb").read()
        self.addCleanup(lambda: open(discuss.FILE, "wb").write(was))
        tid = self.click()["thread"]
        good = dict(server.adv_thread(server.adv_state(self.cid), tid), kind="consult", by=None)   # a consult thread, so its by reaches who_words
        values = (1, "x", ["wrong"], {"k": 1}, None, True)
        for k in [k for k in good if k != "id"]:
            for v in values:
                with self.subTest(thread=k, value=v):
                    server.adv_change(self.cid, lambda d: d["threads"].append(dict(good, id="w", **{k: v})))
                    self.readers("w")
                    server.adv_change(self.cid, lambda d: d.update(threads=[t for t in d["threads"] if t["id"] != "w"]))   # dropped already when its shape is wrong
        item = next(i for i in discuss.load() if i["id"] == self.item["id"])
        for k in list(item) + ["page", "by"]:
            for v in values:
                with self.subTest(item=k, value=v):
                    other = {**item, "id": "other", k: v}
                    with open(discuss.FILE, "w", encoding="utf-8") as f:
                        json.dump([item, other], f)
                    self.readers()
        for whole in ("[42]", "[123]", '"x"', "{}", "[null, [1]]"):
            with self.subTest(whole=whole):
                with open(discuss.FILE, "w", encoding="utf-8") as f:
                    f.write(whole)
                self.assertEqual(discuss.open_items(), [])
                self.readers()

    def test_a_time_out_of_range_stops_the_list(self):
        item = next(i for i in discuss.load() if i["id"] == self.item["id"])
        was = open(discuss.FILE, "rb").read()
        self.addCleanup(lambda: open(discuss.FILE, "wb").write(was))
        with open(discuss.FILE, "w", encoding="utf-8") as f:
            json.dump([item, {**item, "id": "far", "added": 1e200}, {**item, "id": "past", "added": -99999999999}], f)
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "discuss.py"), "list"], capture_output=True, text=True, env=dict(os.environ))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(item["id"], r.stdout)

    def test_the_item_as_first_message_adopts_nothing(self):   # its text is written by whoever added the item, not by the advisor
        cid = next((c for c, p in server.ADV_PROFILE.items() if p == "arithmancer"), None)
        if cid is None or cid not in server.talkers():
            self.skipTest("no Arithmancer in this Lab")
        item = discuss.add(cid, "A line", "Look:\n\n```notation\nlatex: x_{evil}\nmeaning: what the item says\n```")
        self.addCleanup(discuss.change, lambda items: items.__setitem__(slice(None), [i for i in items if i["id"] != item["id"]]))
        f = server.adv_file(cid)
        was = open(f, "rb").read() if os.path.exists(f) else None
        self.addCleanup(lambda: open(f, "wb").write(was) if was is not None else os.path.lexists(f) and os.remove(f))
        tid = server.adv_post(cid, "new", dict(discuss=item["id"]))["thread"]
        self.assertTrue(server.proposals(server.adv_thread(server.adv_state(cid), tid)["chat"][0]["text"]))   # it does hold a proposal
        html = server.adv_thread_view(cid, tid)["chat"][0]["html"]
        self.assertNotIn("adopt", html); self.assertNotIn('class="prop', html)
        self.assertIn("error", server.adv_post(cid, "adopt", dict(thread=tid, msg=0, k=0)))


if __name__ == "__main__":
    unittest.main()
