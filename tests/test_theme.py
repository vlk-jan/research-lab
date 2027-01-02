"""Browser-local appearance, without a running server."""
import shutil
import subprocess
import unittest
from pathlib import Path

from test_top_bar_pictures import server
import websec


class Appearance(unittest.TestCase):
    def test_prepaint(self):
        page = server.shell("Test", "/", "")
        script = f'<script nonce="{websec.nonce()}" src="/assets/theme.js?v={server.asset_v()}">'
        self.assertLess(page.index(script), page.index('rel="stylesheet"'))
        self.assertLess(page.index("/assets/app.css"), page.index("/assets/theme.css"))
        for name in ("theme.js", "theme.css"):
            self.assertIn("assets/" + name, server.APP_ONLY)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_browser_preferences(self):
        subprocess.run(["node", "-e", """
const assert = require("node:assert/strict");
const handlers = {}, fields = [], dataset = {colors: "oak"};
let saved, agent = true;
global.addEventListener = (name, fn) => handlers[name] = fn;
const system = {matches: false, addEventListener};
global.matchMedia = () => system;
global.localStorage = {getItem: () => saved, setItem: (_, value) => saved = value};
global.Option = class {};
let host = {append() {}, closest: () => agent, addEventListener};
const button = {dataset:{}};

global.document = {
  documentElement: {dataset}, addEventListener, getElementById: () => host,
  querySelectorAll: () => [{closest:()=>button, firstChild:{textContent:"Arithmancer"}}],
  createElement(tag) {
    const field = {append() {}, add() {}};
    if (tag === "input" || tag === "select") fields.push(field);
    return field;
  }
};
require("./app/assets/theme.js");
assert.equal(dataset.colors, "oak");
handlers.DOMContentLoaded();
assert.equal(fields.length, 0);
agent = false;
const mediaChange = handlers.change;
handlers.DOMContentLoaded();
assert.equal(button.dataset.initials, "AR");
assert.equal(dataset.castStyle, "compact");
const choice = value => fields.find(x => x.value === value);
assert(choice("Project").checked);
assert(choice("Dark").checked);
const [cast, contrast] = fields.slice(-2);
cast.value = "Monogram";
handlers.change({target:cast});
assert.equal(dataset.castStyle, "monogram");
assert.equal(dataset.colors, "oak");

assert(choice("Light").disabled);
handlers.change({target: choice("Zinc")});
handlers.change({target: choice("Light")});
assert(choice("Zinc").checked);
assert.equal(dataset.theme, "light");
handlers.change({target: choice("System")});
contrast.checked = true;
handlers.change({target: choice("Grove")});
assert.equal(JSON.parse(saved).scheme, "Grove");
assert.equal(dataset.theme, "light");
system.matches = true;
mediaChange();
assert.equal(dataset.theme, "dark");
assert.equal(dataset.colors, "zinc");
handlers.change({target: choice("Catppuccin")});
assert.equal(dataset.colors, "catppuccin");
system.matches = false;
mediaChange();
assert.equal(dataset.colors, "grove");
handlers.change({target: choice("Nord")});
assert.equal(dataset.theme, "dark");
assert.equal(dataset.colors, "nord");
system.matches = true;
saved = JSON.stringify({scheme: "Ocean", mode: "Desk Hybrid"});
handlers.storage({key: "lab-appearance"});
assert.equal(dataset.theme, "desk");
assert(choice("Ocean").checked);
assert.equal(contrast.checked, false);
handlers["lab-settings-mounted"]();
assert.equal(fields.length, 17);
host = {...host};
handlers["lab-settings-mounted"]();
assert.equal(fields.length, 34);
assert(fields.slice(17).find(x => x.value === "Ocean").checked);
fields.at(-2).value = "Compact";
handlers.change({target:fields.at(-2)});
assert.equal(dataset.castStyle,"compact");
handlers["lab-project-colors"]({detail:"slate"});
assert.equal(dataset.colors, "ocean");
handlers.change({target:fields.slice(17).find(x => x.value === "Project")});
assert.equal(dataset.colors, "slate");
handlers["lab-project-colors"]({detail:"oak"});
assert.equal(dataset.colors, "oak");

saved = "{";
handlers.storage({key: "lab-appearance"});
assert.equal(dataset.colors, "oak");
dataset.colors = "current";
delete require.cache[require.resolve("./app/assets/theme.js")];
require("./app/assets/theme.js");
assert.equal(dataset.colors, "zinc");
assert.equal(dataset.theme, "dark");
system.matches = false;
handlers.change();
assert.equal(dataset.theme, "light");
handlers["lab-project-colors"]({detail:"desk"});
assert.equal(dataset.colors,"desk");
assert.equal(dataset.theme,"desk");
handlers["lab-project-colors"]({detail:"bad"});
assert.equal(dataset.colors,"desk");
handlers["lab-project-colors"]({detail:"current"});
assert.equal(dataset.colors,"zinc");
"""], cwd=Path(__file__).resolve().parents[1], check=True)
