"""Tests that a thing to discuss is marked done from its conversation.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
import re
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
    TMP = tempfile.mkdtemp(prefix="lab-test-discuss-done-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402
import discuss  # noqa: E402


JS = open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8").read()

# runs in the page after app.js: opens the conversation of an item, presses Done, then one that came from no item
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {posts: [], alerts: []}, f = window.fetch, btn = () => $("adv-done");
  window.alert = m => got.alerts.push(m);   // a real alert would stop the headless page
  window.fetch = (u, o) => { if (/\\/discuss$/.test(u)) got.posts.push(JSON.parse(o.body).id); return f(u, o); };
  await sleep(300); advOpen("%s", "%s"); await sleep(600);
  got.shown = !btn().hidden; btn().click(); await sleep(800); got.gone = btn().hidden;
  advOpen("%s", "%s"); await sleep(600); got.plain = btn().hidden;
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""


class DiscussDone(unittest.TestCase):
    def setUp(self):
        self.cid = server.LIBRARIAN
        f = server.adv_file(self.cid)
        was = open(f, "rb").read() if os.path.exists(f) else None   # put back what was found, nothing else
        self.addCleanup(lambda: open(f, "wb").write(was) if was is not None else os.path.lexists(f) and os.remove(f))
        self.item = discuss.add(self.cid, "A paper to read", "Why it matters.")
        self.addCleanup(discuss.change, lambda items: items.__setitem__(slice(None), [i for i in items if i["id"] != self.item["id"]]))

    def done(self, cid=None, id=None):
        return server.adv_post(cid or self.cid, "discuss", dict(id=id or self.item["id"]))

    def test_the_act_marks_the_item_done(self):
        self.assertEqual(self.done(), dict(ok=True))
        self.assertNotIn(self.item["id"], [i["id"] for i in discuss.open_items(self.cid)])

    def test_a_second_call_says_it_is_already_done(self):
        self.done()
        self.assertEqual(self.done(), dict(error="That item is already done."))

    def test_an_unknown_item_or_another_advisors_is_refused(self):
        self.assertIn("error", self.done(id="nothing"))
        self.assertIn("error", self.done(cid=server.WRITER))
        self.assertIn(self.item["id"], [i["id"] for i in discuss.open_items(self.cid)])

    def test_the_thread_carries_its_item_until_it_is_done(self):
        tid = server.adv_post(self.cid, "new", dict(discuss=self.item["id"]))["thread"]
        self.assertEqual(server.adv_thread_view(self.cid, tid)["discuss"], self.item["id"])
        self.done()
        self.assertIsNone(server.adv_thread_view(self.cid, tid)["discuss"])
        self.assertIsNone(server.adv_thread_view(self.cid, server.adv_new(self.cid)["id"])["discuss"])

    def test_a_conversation_the_item_names_has_the_button_too(self):
        other = discuss.add(self.cid, "Another", "Why.")
        self.addCleanup(discuss.change, lambda items: items.__setitem__(slice(None), [i for i in items if i["id"] != other["id"]]))
        tid = server.adv_new(self.cid)["id"]   # a conversation with no mark of its own: the item names it
        discuss.change(lambda items: [i.update(thread=tid) for i in items if i["id"] == other["id"]])
        self.assertEqual(server.adv_post(self.cid, "new", dict(discuss=other["id"]))["thread"], tid)   # a click on the item opens it
        self.assertEqual(server.adv_thread_view(self.cid, tid)["discuss"], other["id"])
        server.adv_post(self.cid, "discuss", dict(id=other["id"]))
        self.assertIsNone(server.adv_thread_view(self.cid, tid)["discuss"])

    def test_the_head_has_a_done_button_that_posts_the_act(self):
        build = JS[JS.index("function advBuild"):]
        build = build[:build.index("\n}\n")]
        self.assertIn('id="adv-done"', build)
        self.assertRegex(build, r'advPost\(id, "discuss"')

    def test_the_button_in_a_browser_posts_the_id_of_its_item(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        other = discuss.add(self.cid, "Another", "Why.")
        self.addCleanup(discuss.change, lambda items: items.__setitem__(slice(None), [i for i in items if i["id"] != other["id"]]))
        tid = server.adv_post(self.cid, "new", dict(discuss=self.item["id"]))["thread"]
        plain = server.adv_new(self.cid)["id"]
        class Driven(server.H):   # the page of the Lab itself, from its own address, with the driver after app.js
            def send(self, body, ctype="text/html; charset=utf-8", **kw):
                if isinstance(body, str) and ctype.startswith("text/html") and "</body>" in body:
                    nonce = re.search(r'nonce="([^"]+)"', body).group(1)   # the page allows only its own scripts
                    body = body.replace("</body>", (DRIVE % (Driven.cid, Driven.tid, Driven.cid, Driven.plain)).replace("<script>", f'<script nonce="{nonce}">', 1) + "</body>")
                super().send(body, ctype, **kw)
        Driven.cid, Driven.tid, Driven.plain = self.cid, tid, plain
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Driven)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        import owner
        codes, sessions = dict(owner.CODES), list(owner.SESSIONS)   # what they held comes back
        self.addCleanup(lambda: (owner.CODES.update(codes), owner.SESSIONS.extend(sessions)))
        self.addCleanup(lambda: (owner.CODES.clear(), owner.SESSIONS.clear()))
        owner.CODES.clear(); owner.SESSIONS.clear()
        with tempfile.TemporaryDirectory(prefix="lab-test-done-browser-") as d:
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", owner.login_url(httpd.server_address[1])], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        import html as h
        got = json.loads(h.unescape(m.group(1)))
        self.assertEqual(got["posts"], [self.item["id"]])   # that item's id, not the other's
        self.assertEqual(got["alerts"], [])
        self.assertTrue(got["shown"])
        self.assertTrue(got["gone"])
        self.assertTrue(got["plain"])   # a conversation from no item has no button
        self.assertEqual([i["id"] for i in discuss.open_items(self.cid)], [other["id"]])


if __name__ == "__main__":
    unittest.main()
