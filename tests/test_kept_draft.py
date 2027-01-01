"""Text typed to an advisor, the Archmage or the owl stays in the box when the chat panel is built again (a width change, another drawer and back).

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The browser test runs only with LAB_CHROMIUM (a chromium or chrome-headless-shell).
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
    TMP = tempfile.mkdtemp(prefix="lab-test-draft-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

JS = open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8").read()

# runs in the page after app.js: types a draft, then builds the panel again in the ways the owner can
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = [], box = () => $("adv-in"), snap = w => got.push([w, box() ? box().value : null, box() ? document.activeElement === box() : null]);
  await sleep(300); advOpen("writer", "%s"); await sleep(500);
  box().value = "draft text"; box().dispatchEvent(new Event("input")); box().focus(); box().setSelectionRange(5, 5);
  for (const s of ["full", "half", "narrow"]) { setSize("adv:writer", s); await sleep(200); snap(s); }
  got.push(["caret", box().selectionStart]);
  openDrawer("archmage"); await sleep(300); openDrawer("adv:writer"); await sleep(500); snap("back");
  const real = window.fetch; window.fetch = (u, o) => o && o.method === "POST" ? Promise.resolve({ok: true, json: async () => ({chat: [], text: "ok"})}) : real(u, o);   // no message goes anywhere
  for (const [drawer, id, send] of [["archmage", "arch-in", archSend], ["owl", "owl-in", owlAsk]]) {
    openDrawer(drawer); await sleep(300); $(id).value = id + " text"; $(id).dispatchEvent(new Event("input"));
    openDrawer(drawer === "owl" ? "archmage" : "owl"); await sleep(300); openDrawer(drawer); await sleep(300); got.push([id, $(id).value]);
    send(); await sleep(300); openDrawer("adv:writer"); await sleep(300); openDrawer(drawer); await sleep(300); got.push([id, $(id).value]);
  }
  // a send held while the panel is built again, then refused: the new box keeps newer text, else gets the failed text back
  window.alert = () => {}; let release;
  window.fetch = (u, o) => o && o.method === "POST" ? new Promise(r => { release = () => r({ok: true, json: async () => ({error: "no"})}); }) : real(u, o);
  for (const [drawer, id, send] of [["archmage", "arch-in", archSend], ["owl", "owl-in", owlAsk]]) for (const newer of ["", "newer text"]) {
    openDrawer(drawer); await sleep(300); $(id).value = "held text"; $(id).dispatchEvent(new Event("input")); send(); await sleep(300);
    openDrawer("adv:writer"); await sleep(300); openDrawer(drawer); await sleep(300);
    if (newer) { $(id).value = newer; $(id).dispatchEvent(new Event("input")); }
    release(); await sleep(500); openDrawer("adv:writer"); await sleep(300); openDrawer(drawer); await sleep(300); got.push([id, "held", newer, $(id).value]);
    $(id).value = ""; $(id).dispatchEvent(new Event("input"));
  }
  // no answer at all, or one that is not JSON: the text is back in the box and in the kept draft
  const down = () => Promise.reject(new Error("down"));
  for (const [how, answer, said] of [["rejected", down, "lost text"], ["not JSON", () => Promise.resolve({ok: true, json: async () => { throw new SyntaxError("no JSON"); }}), "lost text"],
      ["status", () => Promise.resolve({ok: false, json: async () => ({})}), "lost text"], ["padded", down, "  lost text \\n"]])
    for (const [drawer, id, send] of [["archmage", "arch-in", archSend], ["owl", "owl-in", owlAsk]]) {
      window.fetch = (u, o) => o && o.method === "POST" ? answer() : real(u, o);
      openDrawer(drawer); await sleep(300); $(id).value = said; $(id).dispatchEvent(new Event("input")); send(); await sleep(300);
      const now = $(id).value; openDrawer("adv:writer"); await sleep(300); openDrawer(drawer); await sleep(300); got.push([id, how, now, $(id).value, said]);
      $(id).value = ""; $(id).dispatchEvent(new Event("input"));
    }
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""

# a send that is held and then fails: late, after the panel was built again, after new typing, after leaving the thread
LATE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {err: []}, box = () => $("adv-in"), type = v => { box().value = v; box().dispatchEvent(new Event("input")); };
  addEventListener("error", e => got.err.push(e.message)); addEventListener("unhandledrejection", e => got.err.push(String(e.reason)));
  let fail = null; window.fetch = (u, o) => /\\/send$/.test(u) ? new Promise(r => { fail = () => r({ok: true, json: async () => ({error: "no"})}); }) : Promise.resolve({ok: true, json: async () => /\\/thread\\//.test(u) ? {id: "%s", title: "t", chat: [], busy: false} : {threads: [], discuss: []}});   // the page is a file: no real answers
  await sleep(300); advOpen("writer", "%s"); await sleep(500);
  type("first"); advSend("writer"); await sleep(50); setSize("adv:writer", "full"); await sleep(200); type("next message"); fail(); await sleep(100);
  got.newer = [box().value]; setSize("adv:writer", "half"); await sleep(200); got.newer.push(box().value);
  type("second"); advSend("writer"); await sleep(50); fail(); await sleep(100); got.plain = box().value;
  type("third"); advSend("writer"); await sleep(50); advOpen("writer", null); await sleep(100); fail(); await sleep(100);
  advOpen("writer", "%s"); await sleep(300); got.back = box().value;
  advSend("writer"); await sleep(50); advOpen("main", "%s"); await sleep(300); fail(); await sleep(100); got.other = box().value;
  advOpen("writer", "%s"); await sleep(300); type("  spaced\\n"); advSend("writer"); await sleep(50); fail(); await sleep(100); got.spaced = box().value;
  const get = window.fetch; window.fetch = (u, o) => /\\/send$/.test(u) ? Promise.resolve({ok: false, status: 500, json: async () => ({})}) : get(u, o);   // a server error whose body has no error in it
  type("lost?"); advSend("writer"); openDrawer("archmage"); await sleep(300); openDrawer("adv:writer"); await sleep(300); got.e500 = box().value;
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""

# answers that come back after another conversation was opened: a refresh of A, a failed send from A
STALE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {err: []}, box = () => $("adv-in"), type = v => { box().value = v; box().dispatchEvent(new Event("input")); };
  addEventListener("error", e => got.err.push(e.message)); addEventListener("unhandledrejection", e => got.err.push(String(e.reason)));
  let hold = false, held = null, fail = null;
  window.fetch = (u, o) => { const t = /\\/thread\\/([a-z0-9]+)$/.exec(u), r = {ok: true, json: async () => t ? {id: t[1], title: "title " + t[1], chat: [], busy: false} : {threads: [], discuss: []}};
    if (/\\/send$/.test(u)) return new Promise(z => { fail = () => z({ok: true, json: async () => ({error: "no"})}); });
    return hold && t && t[1] === "aaa1" ? new Promise(z => { held = () => z(r); }) : Promise.resolve(r); };
  await sleep(300); advOpen("writer", "aaa1"); await sleep(500);
  hold = true; advLoad("writer"); await sleep(50); hold = false; advOpen("writer", "bbb2"); await sleep(300); type("for B"); held(); await sleep(100);
  got.head = [$("adv-title").textContent, advSt("writer").thread.id, box().value];
  advOpen("writer", "aaa1"); await sleep(300); type("to A"); advSend("writer"); await sleep(50); advOpen("writer", "bbb2"); await sleep(300); fail(); await sleep(100);
  got.msg = [own("#adv-form .form-msg").textContent, box().value]; advOpen("writer", "aaa1"); await sleep(300); got.backA = box().value;
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""


class KeptDraft(unittest.TestCase):
    def test_the_script_reads_the_draft_and_send_clears_it(self):
        build = JS[JS.index("function advBuild"):]
        self.assertIn("a.draft", build[:build.index("\n}\n")])
        send = JS[JS.index("async function advSend"):JS.index("function advBuild")]
        self.assertRegex(send, r"draft\[[^\]]*\]\s*=\s*draftDrop\(.*?,\s*typed\)")

    def test_a_draft_survives_a_rebuild_of_the_panel(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        tid = server.adv_new("writer")["id"]
        self.addCleanup(server.adv_change, "writer", lambda d: d.update(threads=[x for x in d["threads"] if x["id"] != tid]))
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        html = urllib.request.urlopen(base).read().decode()
        html = html.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", (DRIVE % tid) + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-draft-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=40000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        import html as h
        got = json.loads(h.unescape(m.group(1)))
        self.assertEqual(got[:3], [[w, "draft text", True] for w in ("full", "half", "narrow")])   # the text and the focus
        self.assertEqual(got[3], ["caret", 5])
        self.assertEqual(got[4][:2], ["back", "draft text"])
        self.assertEqual(got[5:9], [["arch-in", "arch-in text"], ["arch-in", ""], ["owl-in", "owl-in text"], ["owl-in", ""]])   # kept across a switch, empty after a send
        self.assertEqual(got[9:13], [["arch-in", "held", "", "held text"], ["arch-in", "held", "newer text", "newer text"],
                                     ["owl-in", "held", "", "held text"], ["owl-in", "held", "newer text", "newer text"]])   # a late failure never overwrites newer text
        self.assertEqual(got[13:], [[id, how, said, said, said] for how, said in (("rejected", "lost text"), ("not JSON", "lost text"), ("status", "lost text"), ("padded", "  lost text \n")) for id in ("arch-in", "owl-in")])   # a send with no answer, a bad status or a different answer loses no text, nor its spaces

    def test_a_send_that_fails_late_does_not_overwrite_newer_text(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        tid = server.adv_new("writer")["id"]
        self.addCleanup(server.adv_change, "writer", lambda d: d.update(threads=[x for x in d["threads"] if x["id"] != tid]))
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        html = urllib.request.urlopen(base).read().decode()
        html = html.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", (LATE % ((tid,) * 5)) + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-draft-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        import html as h
        got = json.loads(h.unescape(m.group(1)))
        self.assertEqual(got["newer"], ["next message", "next message"])   # the newer text wins, in the box and in the kept draft
        self.assertEqual(got["plain"], "second")   # nothing typed since: the failed text is back at once
        self.assertEqual(got["back"], "third")   # failed while the list was open: kept for the thread
        self.assertEqual(got["other"], "")   # failed while another advisor is open: not put into its box
        self.assertEqual(got["spaced"], "  spaced\n")   # back exactly as it was typed
        self.assertEqual(got["e500"], "lost?")   # a server error with an empty answer is a failure too
        self.assertEqual(got["err"], [])

    def test_an_answer_for_another_conversation_is_dropped(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        html = urllib.request.urlopen(base).read().decode()
        html = html.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", STALE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-draft-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        import html as h
        got = json.loads(h.unescape(m.group(1)))
        self.assertEqual(got["head"], ["title bbb2", "bbb2", "for B"])   # A's late refresh changes nothing of B
        self.assertEqual(got["msg"], ["", "for B"])   # A's late error is not shown beside B's box
        self.assertEqual(got["backA"], "to A")   # but its text is kept for A
        self.assertEqual(got["err"], [])


if __name__ == "__main__":
    unittest.main()
