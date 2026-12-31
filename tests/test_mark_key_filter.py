"""The marks key by the sidebar count follows the chosen tab and stays on screen. Search still hides empty sections.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The browser test runs only with LAB_CHROMIUM (a chromium or chrome-headless-shell).
"""
import atexit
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
    TMP = tempfile.mkdtemp(prefix="lab-test-markkey-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

DRIVE = """<script>(async () => {
  const wait = () => new Promise(r => setTimeout(r, 500));
  await wait(); peekSide(true); window.nbTab("experiments"); await wait();
  const b = document.querySelector("#nav-exps .gh [popovertarget=mk-key]"), key = document.getElementById("mk-key");
  const fits = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight; };
  b.focus(); b.click(); await wait();
  const opened = fits(b) && fits(key) && key.matches(":popover-open") && Math.abs(key.getBoundingClientRect().top - b.getBoundingClientRect().bottom - 6) < 1;
  b.click(); await wait();
  const closed = !key.matches(":popover-open") && document.activeElement === b;
  window.nbTab("library"); await wait();
  if (!opened || !closed || !b.hidden) throw Error("experiment marks popup");
  navFilter("zzz");
  const g = document.getElementById("nav-exps");
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + (g ? (g.hasAttribute("data-hide") ? "hidden" : "shown") : "none") + "</pre>");
})()</script>"""


class MarkKeyFilter(unittest.TestCase):
    def test_key_uses_existing_tab_data_and_level_definitions(self):
        lines = {"lines": [dict(id="q", state="proposed", title="Question")]}
        findings = {"s": dict(gone=False, rests=[], rel="findings/s.md")}
        with mock.patch.object(server.lines, "load", return_value=lines), \
                mock.patch.object(server, "inv_wait_n", return_value=1), \
                mock.patch.object(server.findings_web, "all_findings", return_value=findings) as load, \
                mock.patch.object(server.findings_web, "nav_rows", return_value=["row"]), \
                mock.patch.object(server, "exp_index", return_value={}):
            page = server.shell("Test", "/", "")
        load.assert_called_once()
        key = re.search(r'<div id="mk-key" popover.*?</div>', page, re.S).group(0)
        self.assertIn('data-marks="questions"', key)
        self.assertIn('data-marks="findings"', key)
        self.assertNotIn('data-marks="page"', key)
        self.assertNotIn('data-marks="experiments"', key)
        self.assertIn(server.mark("belief"), key)
        findings_key = key.split('data-marks="findings"', 1)[1].split("</section>", 1)[0]
        self.assertNotIn('class="square"', findings_key)
        for word, cls in server.INV_STATUS_CLS.items():
            self.assertIn(f'class="iv-st {cls}">{word}</em>', key)
        for level, definition in server.findings_web.LEVEL_DEF.items():
            self.assertIn(server.findings_web.SHAPES[level], key)
            self.assertIn(server.E(definition), key)
        for label in server.findings_web.GONE.values():
            self.assertIn(label, findings_key)

    def test_only_rows_with_an_investigation_square_add_it_to_the_key(self):
        lines = {"q": dict(id="q", title="Question", findings="findings/early.md")}
        exp = dict(url="/experiments/run/index.md", date="", state="running", changed=1, line="q", also=None, palso=None, repeats=None)
        marks = {"experiments"}
        with mock.patch.object(server.findings_web, "all_findings", return_value={}), \
                mock.patch.object(server, "nav_row", return_value="row"), \
                mock.patch.object(server, "exp_order", side_effect=lambda names, x: names), \
                mock.patch.object(server, "section_pages", side_effect=lambda kind, *a: [("/findings/early.md", "Earlier")] if kind == "findings" else []):
            server.research_tabs({"run": exp}, lines, {"q": 0}, "/", None, marks)
            self.assertTrue({"experiments-square", "findings-square"} <= marks)
            self.assertEqual(server.marks_popup(marks)[1].count('class="square"'), 3)
            exp.update(line=None, pline=None)
            lines["q"].pop("findings")
            marks = {"experiments"}
            server.research_tabs({"run": exp}, lines, {"q": 0}, "/", None, marks)
            self.assertEqual(server.marks_popup(marks)[1].count('class="square"'), 1)

    def test_investigation_menu_targets_reach_the_decision_in_each_layout(self):
        for state, proposal, act in (("open", False, "close"), ("closed", False, "open"), ("proposed", False, "confirm"), ("open", True, "close")):
            x = dict(id="l1", title="Test", state=state, question="Why?")
            if proposal:
                x["close_proposal"] = dict(reason="Done")
            for layout in ("plain", "old", "new"):
                inv = dict(rel="investigations/l1.md", main_q="", secs=[], revised=None,
                           sec=lambda k: "Summary" if layout == "new" and k == "how to close" else None)
                with self.subTest(state=state, proposal=proposal, layout=layout), \
                        mock.patch.object(server.lines, "load", return_value={"lines": [x]}), \
                        mock.patch.object(server, "exp_index", return_value={}), \
                        mock.patch.object(server, "inv_read", return_value=None if layout == "plain" else inv):
                    page = server.line_page("l1")
                    self.assertEqual(page.count('id="inv-edit"'), int(state != "proposed"))
                    self.assertEqual(page.count('id="inv-state"'), 1)
                    self.assertIn(f'data-act="{act}"', page.split('id="inv-state"', 1)[1][:700])
                    if act != "confirm":
                        self.assertRegex(page, f'data-act="{act}" data-token=')

    def test_check_key_explains_each_reviewers_own_states(self):
        for kind, specific in (("look", {"hand", "pictures"}), ("text", {"writer"})):
            key = server.marks_popup({kind})[1]
            for state in server.CHECK_STATE:
                expected = state in specific or state in {"open", "again", "closed", "stopped", "failed"}
                self.assertEqual(server.check_pill(state, by="other model") in key, expected, (kind, state))

    def test_check_key_shows_only_the_current_review_and_its_answers(self):
        def key(page):
            return page.split('id="mk-key" popover', 1)[1].split("</div>", 1)[0]
        c = dict(id="a1", kind="look", who="viewer", state="closed", look="tour", findings=[dict(k=1, kind="right")])
        with mock.patch.object(server.checklib, "load", return_value=c):
            tour = key(server.look_page("a1"))
            self.assertIn("Painter", tour)
            self.assertIn("note to copy", tour)
            self.assertNotIn("figure guide", tour)
            self.assertNotIn("makes one open item", tour)
            c["look"] = "page"
            report = key(server.look_page("a1"))
            self.assertIn("makes one open item", report)
            self.assertIn("figure guide", report)
            self.assertNotIn("note to copy", report)
            c["findings"][0]["status"] = "fixed"
            self.assertNotIn("makes one open item", key(server.look_page("a1")))
            c.update(kind="text", who="editor", apply=True, findings=[])
            text = key(server.text_page("a1"))
            self.assertIn("Scribe", text)
            self.assertIn("passed the second look", text)
            self.assertNotIn("Painter", text)
            for view in (tour, text):
                self.assertIn(server.pill_raw("good", server.check_state("closed")), view)
                self.assertIn(server.pill_raw("bad", server.check_state("failed")), view)
                self.assertIn('data-marks="bar"', view)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_bar_key_uses_work_origins_and_only_configured_machine_dots(self):
        with open(os.path.join(APP, "app", "assets", "app.js")) as f:
            js = f.read()
        script = js[js.index("const WORDS ="):js.index("let S =")] + js[js.index("const sentMark ="):js.index("const runPage =")] + """
        const assert = require("node:assert/strict"), esc = String, list = [], machines = () => list;
        assert(!barMarkRows().includes("dot free"));
        list.push({});
        const rows = barMarkRows();
        for (const [dot,label] of Object.entries(WORDS)) {
          assert(rows.includes('class="dot '+dot+'"') && rows.includes(label));
        }
        for (const sent_by of ["archmage","rule"]) {
          assert(rows.includes(sentMark({sent_by})) && rows.includes(sentWords({sent_by})));
        }
        """
        subprocess.run(["node", "-e", script], check=True)

    def test_map_key_uses_chip_renderer_and_descriptions(self):
        self.assertEqual(server.marks_popup(set()), ("", ""))
        m = server.inv_map_parse("1. Which route?\nlane open: First")
        self.assertFalse(server.inv_map_marks(m))
        m["lanes"][0]["chips"].append(dict(st="dead"))
        button, key = server.marks_popup(server.inv_map_marks(m))
        self.assertIn('popovertarget="mk-key"', button)
        self.assertIn('data-marks="page"', key)
        chips = [dict(st=st, label=st, note="", exps=[]) for st in server.INV_MARK_TXT]
        page = server.inv_map_html(dict(rows=[dict(n="1", ask="Why?", when="", chips=chips)], lanes=[]), {})
        self.assertNotIn("inv-legend", page)
        self.assertIn('class="chip-s dead"', key)
        for state, description in server.INV_MARK_TXT.items():
            self.assertIn(f'class="chip {state}"', page)
            if state != "dead":
                self.assertIn(server.inv_mark(state), page)
                self.assertIn(server.inv_mark(state), key)
            self.assertIn(server.E(description), key)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_only_the_active_tab_and_current_map_are_explained(self):
        update = server.PANEL_JS.split("var key=document", 1)[1].split("if(keep)", 1)[0]
        script = """
        const assert = require("node:assert/strict");
        const sf = {querySelector:()=>({append:b=>b.moved=true})}, button = {setAttribute(){}}, box = {setAttribute(){}, matches(){return true}, hidePopover(){this.closed=true}};
        const document = {querySelector:()=>button, getElementById:()=>box};
        const square = {};
        function section(marks){return {dataset:{marks},querySelector:s=>s===".square"?square:{textContent:marks}};}
        box.children = ["experiments","questions","findings"].map(section);
        function update(k){var key=document""" + update + """
          return box.children.filter(s=>!s.hidden).map(s=>s.dataset.marks);
        }
        assert.deepEqual(update("questions"),["questions"]);
        assert.deepEqual(update("now"),["experiments"]);
        assert(button.moved);
        assert(square.hidden);
        assert.deepEqual(update("experiments"),["experiments"]);
        assert(!square.hidden);
        assert.deepEqual(update("library"),[]);
        assert(button.hidden && box.closed);
        box.children.push(section("page"));
        assert.deepEqual(update("library"),["page"]);
        assert(!button.hidden);
        assert.deepEqual(update("findings"),["findings","page"]);
        assert.equal(button.title,"findings, page");
        box.children.push(section("bar"));
        assert.deepEqual(update("library"),["page","bar"]);
        box.children.splice(-2,1);
        assert.deepEqual(update("library"),[]);
        assert(button.hidden);
        """
        subprocess.run(["node", "-e", script], check=True)

    def test_a_search_with_no_match_hides_the_section(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        folder = os.path.join(server.PAGES, "experiments", "2026-12-30-key-test")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder)
        with open(os.path.join(folder, "index.md"), "w", encoding="utf-8") as f:
            f.write("# Key test\n")
        html = urllib.request.urlopen(base).read().decode()
        html = html.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", DRIVE + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-markkey-browser-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(html)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=390,800",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        self.assertEqual(m.group(1), "hidden")


if __name__ == "__main__":
    unittest.main()
