"""The folded left panel acts one way: it opens only on a click of an icon, above the chat, and Settings stays at the
bottom of the strip. The browser part needs LAB_CHROMIUM (else skipped); the page holds the real app.css and bare markup."""
import atexit
import html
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
    TMP = tempfile.mkdtemp(prefix="lab-test-heads-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
CSS = os.path.join(HERE, "..", "app", "assets", "app.css")

def css():
    with open(CSS, encoding="utf-8") as f:
        return f.read()


# for each state: the panel's width, the chat's edges, the width of --side and --strip, the point 10 px inside the panel's right edge,
# and how far the gear's bottom is above the panel's bottom
JS = ("var out=[];document.body.insertAdjacentHTML('beforeend','<i id=ps style=\"position:absolute;width:var(--side)\"></i><i id=pt style=\"position:absolute;width:var(--strip)\"></i>');"
      "for(var c of [['dw-full',1,0],['dw-full',0,0],['dw-full',1,1],['dw-full',0,1],['dw-half',1,0],['dw-half',0,0],['dw-half',1,1],['dw-half',0,1]]){"
      "document.documentElement.toggleAttribute('data-side',false);if(c[2])document.documentElement.setAttribute('data-side','closed');"
      "document.body.className='drawer-open '+c[0];var s=document.getElementById('side');s.classList.toggle('peek',!!c[1]);"
      "var r=s.getBoundingClientRect(),e=document.elementFromPoint(r.right-10,300),g=document.querySelector('.strip-gear').getBoundingClientRect(),d=document.querySelector('.drawer').getBoundingClientRect();"
      "out.push({chat:c[0],peek:c[1],closed:c[2],hit:e&&(e.closest('#side')?'side':'other'),gap:r.bottom-g.bottom,side:r.width,left:d.left,right:d.right,width:d.width,bl:getComputedStyle(document.querySelector('.drawer')).borderLeftWidth,"
      "page:(function(){var b=getComputedStyle(document.body);return document.body.clientWidth-parseFloat(b.paddingLeft)-parseFloat(b.paddingRight)})(),"
      "ps:document.getElementById('ps').getBoundingClientRect().width,pt:document.getElementById('pt').getBoundingClientRect().width,vw:innerWidth})}"
      "document.body.insertAdjacentHTML('beforeend','<pre id=w>'+JSON.stringify(out)+'</pre>')")


# the real page, the chat open in each size and each colour: the height and the vertical centre of every button in the two heads
HEADS = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = [];
  const rects = sel => [...document.querySelectorAll(sel)].map(e => e.getBoundingClientRect()).filter(r => r.width && r.height).map(r => [r.height, r.top + r.height / 2]);
  await sleep(300);
  for (const colors of ["current", "desk"]) for (const size of ["narrow", "half"]) {
    document.documentElement.dataset.colors = colors; if (OPEN !== "archmage") openDrawer("archmage"); setSize("archmage", size); await sleep(300);
    got.push({colors, size, chat: rects("#drawer .dw-b > *"), nav: rects(".side .pv-tabrow button")});
  }
  document.body.insertAdjacentHTML("beforeend", "<pre id=res>" + JSON.stringify(got) + "</pre>");
})()</script>"""


class PanelLayout(unittest.TestCase):
    def test_no_hover_opens_the_strip_on_a_wide_screen(self):
        self.assertFalse(".side-strip .side:hover" in css(), "a folded panel opens on hover")

    def test_the_page_does_not_bounce_past_its_top_or_bottom(self):
        self.assertRegex(css(), r"html\s*\{[^}]*overscroll-behavior-y:\s*none")

    def layout(self, size):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        doc = (f'<!DOCTYPE html><html><head><meta charset=utf-8><style>{css()}</style></head><body>'
               '<div class="side" id="side"><div class="side-full"><a href="#">row</a></div>'
               '<div class="strip-i"><button>a</button><button>b</button><button>c</button><a class="strip-gear" href="#">s</a></div></div>'
               f'<section class="drawer">chat</section><script>{JS}</script></body></html>')
        with tempfile.TemporaryDirectory(prefix="lab-test-panel-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(doc)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", f"--window-size={size}", f"--user-data-dir={d}/profile",
                                "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="w">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        return json.loads(m.group(1).replace("&quot;", '"'))

    def test_a_shown_panel_pushes_the_chat_and_a_folded_one_is_a_strip(self):
        for r in self.layout("1600,900"):
            if r["closed"]:
                self.assertAlmostEqual(r["width"], (r["vw"] - r["pt"]) / 2 if r["chat"] == "dw-half" else r["vw"] - r["pt"], delta=1, msg=r)
                if r["chat"] == "dw-half":
                    self.assertAlmostEqual(r["page"], r["width"], delta=1, msg=r)
                else:
                    self.assertEqual(r["bl"], "0px", r)
                if r["peek"]:
                    self.assertEqual(r["hit"], "side", r)
                else:
                    self.assertAlmostEqual(r["side"], r["pt"], delta=1, msg=r)
                    self.assertLess(r["gap"], 60, r)
            else:
                self.assertAlmostEqual(r["side"], r["ps"], delta=1, msg=r)
                if r["chat"] == "dw-full":
                    self.assertAlmostEqual(r["left"], r["side"], delta=1, msg=r)
                    self.assertEqual(r["bl"], "0px", r)
                else:
                    self.assertAlmostEqual(r["width"], (r["vw"] - r["ps"]) / 2, delta=1, msg=r)
                    self.assertAlmostEqual(r["page"], r["width"], delta=1, msg=r)
                    self.assertAlmostEqual(r["right"], r["vw"], delta=1, msg=r)

    def test_a_half_chat_beside_the_panel_is_never_narrower_than_narrow(self):
        for r in self.layout("1000,900"):
            if r["chat"] == "dw-half" and not r["closed"]:
                self.assertAlmostEqual(r["width"], 456, delta=1, msg=r)

    def test_search_owns_the_palette_and_reserves_its_option_ids(self):
        import scrub
        panel = server.nav_html("/")
        self.assertIn('role="combobox" aria-controls="nav-commands" aria-expanded="false"', panel)
        self.assertIn('id="nav-commands" role="listbox" aria-label="Commands and pages" hidden', panel)
        self.assertIn('hidden></div><div id="nav-command-status" role="status" aria-live="polite"></div>', panel)
        for key in ("nav-commands", "nav-command-1", "nav-command-status"):
            self.assertNotEqual(scrub.safe_id(key), key)

    def test_the_search_mark_opens_the_search_over_the_page_and_does_not_show_the_panel(self):
        with open(os.path.join(HERE, "..", "app", "assets", "app.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn('b.dataset.strip !== "nav-q") setSide(true)', js)

    def test_the_buttons_in_the_head_of_a_panel_stand_on_one_line(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        page = urllib.request.urlopen(base).read().decode()
        page = page.replace("<head>", f'<head><base href="{base}">', 1).replace("</body>", HEADS + "</body>")
        seen = 0
        for width in (2400, 1600, 760):
            with tempfile.TemporaryDirectory(prefix="lab-test-heads-browser-") as d:
                with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                    f.write(page)
                p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", f"--window-size={width},900",
                                    "--virtual-time-budget=10000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
            m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
            self.assertTrue(m, p.stderr[-500:])
            for r in json.loads(html.unescape(m.group(1))):
                for head in ("chat", "nav"):
                    if head == "nav" and not r[head]:
                        continue   # the panel is folded to its strip, or a drawer of its own
                    self.assertTrue(r[head], (width, r))
                    seen += head == "nav"
                    hs, cs = zip(*r[head])
                    self.assertGreater(len(hs), 1, (width, r))
                    self.assertLessEqual(max(hs) - min(hs), 1, (width, head, r))   # one height
                    self.assertLessEqual(max(cs) - min(cs), 1, (width, head, r))   # one centre line
        self.assertTrue(seen, "the navigation head was never measured")
