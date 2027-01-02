"""Chat composers follow the drawer bottom as the thread list and header change size."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class ChatLayout(unittest.TestCase):
    def test_threaded_drawers_share_the_available_height(self):
        assets = Path(__file__).resolve().parents[1] / "app/assets"
        css = (assets / "app.css").read_text() + (assets / "theme.css").read_text()
        self.assertNotRegex(css, r"\.owl(?:\.adv)?\s*\{[^}]*height:[^;}]*vh")
        self.assertIn("grid-template-rows: auto minmax(0, 1fr)", css)
        self.assertNotRegex(css, r"\.frame\s*\{[^}]*(?:padding-left|padding-right):")

    @unittest.skipUnless(os.environ.get("LAB_CHROMIUM"), "needs LAB_CHROMIUM")
    def test_composer_position_and_focus(self):
        assets = Path(__file__).resolve().parents[1] / "app/assets"
        css = "\n".join((assets / name).read_text() for name in ("app.css", "theme.css"))
        with tempfile.TemporaryDirectory() as d:
            page = Path(d) / "chat.html"
            page.write_text(f'<!doctype html><style>{css}</style>' + """
<header class="bar">Research Lab</header><div class="frame"><aside class="side"></aside><main class="main wide">Page</main></div>
<dialog id="prefs-page">Settings</dialog>
<aside id="drawer" class="drawer"><header>Chat</header><div id="drawer-b"></div></aside>
<script>
function check() {
const drawer = document.querySelector("#drawer"), body = document.querySelector("#drawer-b");
const prefs = document.querySelector("#prefs-page");
prefs.showModal();
const rect = prefs.getBoundingClientRect();
if (rect.left < 8 || rect.top < 8 || Math.abs(rect.left + rect.right - innerWidth) > 1 ||
    Math.abs(rect.top + rect.bottom - innerHeight) > 1) throw Error(document.title = "Settings did not float");
prefs.close();
if (document.querySelector(".bar").offsetHeight < 80) throw Error(document.title = "Bar too short");
const long = "<div style='min-height: 2000px'>History</div>";
for (const mode of ["dw-narrow", "dw-half", "dw-full", "dw-full chat-page"]) {
  document.body.className = "drawer-open " + mode;
  if (!mode.includes("full")) {
    const sheet = document.querySelector(".main").getBoundingClientRect();
    const left = sheet.left - document.querySelector(".side").getBoundingClientRect().right;
    const right = drawer.getBoundingClientRect().left - sheet.right;
    if (Math.abs(left - right) > 1) throw Error(document.title = "Unequal margins");
  }
  for (const id of ["owl", "arch", "adv"]) {
    const chat = `<div class="owl${id === "owl" ? "" : " adv"}">${id === "owl" ? "" : '<div class="adv-head">Thread</div>'}
      <div class="owl-log"></div><form id="${id}-form"><textarea id="${id}-in"></textarea><button>Send</button></form></div>`;
    body.innerHTML = id === "arch" ? `<div class="arch-chat"><div class="arch-layout"><nav>${long}</nav>${chat}</div></div>`
      : id === "adv" && mode.includes("full") ? `<div class="adv-cols"><div id="adv-list">${long}</div>${chat}</div>` : chat;
    const input = body.querySelector("textarea"), form = input.form;
    input.focus({preventScroll:true});
    for (const history of ["", long]) {
      drawer.firstElementChild.style.height = history ? "80px" : "32px";
      body.querySelector(".owl-log").innerHTML = history;
      const gap = drawer.getBoundingClientRect().bottom - form.getBoundingClientRect().bottom;
      if (gap < 4 || gap > 12 || drawer.scrollHeight > drawer.clientHeight + 1 ||
          getComputedStyle(input).outlineStyle !== "none" || getComputedStyle(form).outlineStyle !== "solid" ||
          !parseFloat(getComputedStyle(form).borderRadius)) throw Error(document.title = mode + id + gap);
    }
  }
}
body.innerHTML = '<div class="adv-cols"><div id="adv-list">Threads</div><div class="owl"><button id="adv-back">Threads</button><textarea>Draft</textarea></div></div>';
const list = body.querySelector("#adv-list"), back = body.querySelector("#adv-back");
for (const width of [800, 560, 800]) {
  body.style.width = width + "px";
  if (!!list.offsetWidth !== (width === 800) || !!back.offsetWidth !== (width === 560) ||
      body.querySelector("textarea").value !== "Draft") throw Error(document.title = "Thread layout " + width);
}
body.style.width = "560px";
back.parentElement.className = "adv-none";
if (list.offsetWidth !== 560 || back.offsetWidth) throw Error(document.title = "Thread picker");
document.title = "Fits";
}
// headless Chrome may give the page its focus only after load, and :focus matches nothing until then
(function wait() { document.hasFocus() ? check() : setTimeout(wait, 20); })();
</script>""")
            result = subprocess.run([os.environ["LAB_CHROMIUM"], "--headless", "--disable-gpu",
                                     f"--user-data-dir={d}/profile", "--window-size=1440,800",
                                     "--virtual-time-budget=10000", "--dump-dom", page.as_uri()], capture_output=True, text=True, timeout=30)
            self.assertIn("<title>Fits</title>", result.stdout, result.stderr[-500:])
