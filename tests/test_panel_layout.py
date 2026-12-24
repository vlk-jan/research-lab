"""The folded left panel acts one way: it opens only on a click of an icon, above the chat, and Settings stays at the
bottom of the strip. The browser part needs LAB_CHROMIUM (else skipped); the page holds the real app.css and bare markup."""
import json
import os
import re
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CSS = os.path.join(HERE, "..", "app", "assets", "app.css")

def css():
    with open(CSS, encoding="utf-8") as f:
        return f.read()


# for each state: the point 10 px inside the panel's right edge, and how far the gear's bottom is above the panel's bottom
JS = ("var out=[];for(var c of [['dw-full',1,0],['dw-full',1,1],['dw-half',0,0],['dw-half',0,1]]){"
      "document.documentElement.toggleAttribute('data-side',false);if(c[2])document.documentElement.setAttribute('data-side','closed');"
      "document.body.className=(c[2]?'':'side-strip ')+'drawer-open '+c[0];var s=document.getElementById('side');s.classList.toggle('peek',!!c[1]);"
      "var r=s.getBoundingClientRect(),e=document.elementFromPoint(r.right-10,300),g=document.querySelector('.strip-gear').getBoundingClientRect();"
      "out.push({chat:c[0],peek:c[1],closed:c[2],hit:e&&(e.closest('#side')?'side':'other'),gap:r.bottom-g.bottom})}"
      "document.body.insertAdjacentHTML('beforeend','<pre id=w>'+JSON.stringify(out)+'</pre>')")


class PanelLayout(unittest.TestCase):
    def test_no_hover_opens_the_strip_on_a_wide_screen(self):
        self.assertFalse(".side-strip .side:hover" in css(), "a folded panel opens on hover")

    def test_a_peeking_panel_is_above_the_chat_and_settings_is_at_the_bottom(self):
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
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--window-size=1600,900", f"--user-data-dir={d}/profile",
                                "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="w">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        for r in json.loads(m.group(1).replace("&quot;", '"')):
            if r["peek"]:
                self.assertEqual(r["hit"], "side", r)
            else:
                self.assertLess(r["gap"], 60, r)
