"""The settings editor uses only synthetic project data and an offline DOM."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_owner import server

import settings_ui

JS = (Path(__file__).parents[1] / "app" / "assets" / "app.js").read_text()
CODE = JS[JS.index("function prefsMachine("):JS.index("// /settings, Appearance:")]
ESC = JS[JS.index("esc = s => String(s)"):JS.index("// Stored prose")]
DATA = dict(marks=dict(lab="a", cast="b"), lab=dict(project="Demo", papers_dir="papers", report_dir=None, port=8000, commit_large_file_mb=1,
            builder_evening="18:00", chatelaine_morning="7:00", chatelaine_evening="19:00", private=False, daily_budget=None, turn_stall_minutes=None, turn_limit_minutes=None, run_limit=4, run_limits={}, archmage_bypass=True, colors="current", screen_width=1500,
            machines=[dict(name="box", label="Box", kind="box", ssh=["box"], partitions=[], ignore_gpus=[2], gpu_cap=None, pools={"a": "A"})]),
            cast=dict(main=dict(name="Archmage", family="claude", effort="", families=["claude", "chatgpt"], efforts=["", "low", "high"])))


class SettingsUI(unittest.TestCase):
    def test_editor_is_absent_from_the_shell_and_manual_keeps_its_links(self):
        with mock.patch.object(server, "shell", side_effect=lambda title, path, body: body):
            shell = settings_ui.page()
            self.assertIn('href="/manual"', shell)
            self.assertIn('id="sign-out"', shell)
            self.assertNotIn('id="sign-out"', settings_ui.editor())
            self.assertNotIn("<form", shell)
            self.assertNotIn("prefs-save", shell)
            manual = server.settings_page()
            for section in ("guide", "cast", "reviews", "open", "other"):
                self.assertIn('id="' + section + '"', manual)
            for path in ("/settings", "/cast", "/machines", "/proposals", "/commit"):
                self.assertIn('href="' + path + '"', manual)
        self.assertIn('<dialog id="prefs-page"', shell)
        editor = settings_ui.editor()
        self.assertNotIn("prefs-save", editor)
        for name in ("General", "Agents", "Machines", "Schedule", "Privacy", "Appearance", "Advanced"):
            self.assertIn(f'href="#prefs-{name.lower()}"', editor)
            self.assertIn(f'data-group="{name}"', editor)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_cast_autosave_keeps_failed_and_inflight_edits(self):
        code = JS[JS.index("  let castSaving"):JS.index('  CP.addEventListener("submit"')]
        script = """
const assert = require("node:assert/strict"), events = {}, mine = () => true, pressed = () => false;
const addEventListener = (name, fn) => events[name] = fn, tell = (_, result) => !result.error;
const CP = {addEventListener, querySelector: () => model, dataset:{cast:"owl"}};
const CAST = {owl:{now:{family:"gemini",model:"old"}}};
let shown;
const OWL_MENU = () => shown = CAST.owl.now;
const form = {dataset:{was:"gemini"}, isConnected:true, querySelectorAll:() => [model]};
const model = {name:"model", value:"first", defaultValue:"old", closest:() => form, reportValidity:() => true};
const sent = [];
let release;
const post = (_, body) => { sent.push(body.model); return new Promise(resolve => release = resolve); };
""" + code + """
(async () => {
  const first = saveCast(model);
  let warned = false;
  events.beforeunload({preventDefault:() => warned = true});
  assert(warned);
  release({error:"offline"}); await first;
  assert.equal(model.value, "first");
  const second = saveCast(model);
  model.value = "latest"; await saveCast(model);
  release({}); await second;
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.deepEqual(sent, ["first", "first", "latest"]);
  release({now:{family:"gemini", model:"latest"}}); await Promise.resolve();
  assert.equal(shown.model, "latest");
  assert.equal(model.defaultValue, "latest");
  events.beforeunload({preventDefault:() => assert.fail("stale warning")});
})();
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_close_rechecks_a_corrected_draft_before_the_debounce(self):
        script = CODE[CODE.index("function prefsSplit("):CODE.index("(function projectSettings()")]
        script += CODE[CODE.index("  function changed()"):CODE.index("  function lock()")]
        script += CODE[CODE.index("  function save()"):CODE.index("  async function request(body)")]
        script += CODE[CODE.index("  function close()"):CODE.index("  function open()")]
        script += """
const assert = require("node:assert/strict"), marks = {}, status = {textContent:"Saved"}, error = {hidden:true};
const rows = [{key:"run_limits",saved:"false"}, {key:"project",saved:'"old"'}];
const read = r => r.key === "project" ? "fixed" : false, $ = () => ({});
const editor = {querySelector:() => null}, row = () => ({querySelector:() => ({})});
const warn = text => error.hidden = !text, pressed = () => false, request = body => sent = body;
let writing = false, busy = false, dirty, timer, source, closing, sent;
changed();  // A prior save succeeded while another field was being edited.
assert.equal(status.textContent, "");
warn("Previous draft was invalid");
schedule(450);
close();
assert.equal(sent.lab.project, "fixed");
assert(closing);
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_invalid_setting_can_be_reached_from_another_filtered_page(self):
        script = CODE[CODE.index("  function warn("):CODE.index("  function filter()")]
        script += CODE[CODE.index("  function save()"):CODE.index("  function schedule(")]
        script += """
const assert = require("node:assert/strict"), direct = false, query = {value:"gpu"}, $ = () => query;
const field = {closest:() => ({querySelector:() => ({id:"prefs-advanced", textContent:"Advanced"})}),
               validationMessage:"Too large", focus() { this.focused = true; }};
const editor = {querySelector:() => field}, error = {scrollIntoView(){}, append(_, b){ this.button = b; }};
const document = {createElement:() => ({})}, changed = () => ({});
let timer, marks = {}, busy = false, dirty = true, closing = true, selected = "prefs-machines";
function filter() { assert.equal(selected, "prefs-advanced"); assert.equal(query.value, ""); }
save();
assert.equal(error.textContent, "Advanced · Too large");
assert(!closing && !field.focused && query.value === "gpu");
error.button.onclick();
assert(field.focused);
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_search_does_not_replace_the_chosen_settings_page(self):
        script = CODE[CODE.index("  function showSection("):CODE.index("  function changed()")] + """
const assert = require("node:assert/strict"), direct = false, rows = [], read = () => {}, prefsSplit = () => false;
const query = {}, $ = id => id === "prefs-query" ? query : {};
const sections = ["General", "Machines", "Advanced"].map(id => ({
  link:{hash:"#"+id, setAttribute(){}, removeAttribute(){}},
  querySelector:() => ({id, textContent:id}), querySelectorAll:() => [{dataset:{}, textContent:""}]
}));
const editor = {querySelectorAll:() => sections,
                querySelector:s => sections.find(x => s.includes(x.link.hash)).link};
let selected = "Advanced";
function search(value, expected) {
  query.value = value; filter();
  assert.deepEqual(sections.filter(x => !x.hidden).map(x => x.link.hash), expected);
}
search("machine", ["#Machines"]);
search("no such setting", []);
search("", ["#Advanced"]);
search("a", ["#Advanced"]);
showSection("Machines");
search("", ["#Machines"]);
"""
        subprocess.run(["node", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_only_changed_values_are_sent_and_untrusted_values_stay_text(self):
        script = "const " + ESC + CODE.split("(function projectSettings()")[0] + "\nconst data = " + json.dumps(DATA) + ";\n" + r"""
const assert = require("node:assert/strict");
const rows = prefsFields(data);
assert(!rows.some(r => r.key === "colors"), "one browser appearance control");
for (const r of rows) r.saved = JSON.stringify(r.value);
const result = prefsPatch(rows, data.marks, r => r.key === "family" ? "chatgpt" : r.key === "private" ? true : r.value);
assert.deepEqual(JSON.parse(JSON.stringify(result.body)), {marks:data.marks, lab:{private:true}, cast:{main:{family:"chatgpt"}}});
assert.deepEqual(prefsPatch(rows, data.marks, r => r.value).changed, []);
const patch = edits => prefsPatch(rows, data.marks, r => Object.hasOwn(edits, r.key) ? edits[r.key] : r.value).body.lab;
assert.deepEqual(patch({daily_budget:2.5}), {daily_budget:2.5});
assert.equal(prefsValue(rows.find(r => r.key === "daily_budget"), {value:""}), null);
for (const key of ["turn_stall_minutes", "turn_limit_minutes"]) assert.equal(prefsValue(rows.find(r => r.key === key), {value:""}), null);
assert.deepEqual(patch({run_limits:true, hands:3, reviewers:5, advisors:6, run_limit:13}), {run_limits:{hands:3, reviewers:5, advisors:6}});
assert.deepEqual(patch({run_limits:true}), {run_limits:{hands:4, reviewers:4, advisors:4}});
assert.deepEqual(patch({run_limit:8, hands:7, archmage_bypass:false}), {run_limit:8, archmage_bypass:false});
const split = prefsFields({...data, lab:{...data.lab,run_limits:{hands:2, reviewers:3, advisors:4}}});
for (const r of split) r.saved = JSON.stringify(r.value);
const edit = (k,v) => prefsPatch(split, data.marks, r => r.key === k ? v : r.value).body.lab;
assert.deepEqual(edit("run_limits", false), {run_limits:{}});
assert.deepEqual(edit("reviewers", 6), {run_limits:{hands:2, reviewers:6, advisors:4}});
assert.deepEqual(edit("run_limit", 8), {});
const bad = '"><script>alert(1)</script>';
data.lab.project = data.cast.main.name = data.lab.machines[0].label = bad;
data.lab.machines[0].pools.a = "</textarea>" + bad;
const html = prefsFields(data).map(prefsRow).join("");
assert.ok(!html.includes("<script>"));
assert.ok(html.includes("&lt;script&gt;"));
const machine = attrs => ({querySelectorAll:() => Object.entries({ssh:"a, b", ignore_gpus:"2, 4", partitions:"p", gpu_cap:"3", pools:"g=GPU", ...attrs}).map(([machine,value])=>({dataset:{machine},value}))});
assert.deepEqual(prefsMachineValue(machine()), {ssh:["a","b"],ignore_gpus:[2,4],partitions:["p"],probe_partitions:[],gpu_cap:3,pools:{g:"GPU"}});
assert.deepEqual(prefsMachineValue(machine({kind:"slurm",probe_partitions:"debug, short"})).probe_partitions, ["debug","short"]);
assert.deepEqual(prefsMachineValue(machine({kind:"box",probe_partitions:"debug"})).probe_partitions, []);
assert.ok(prefsMachine({kind:"slurm",name:"cluster",label:"Cluster",probe_partitions:["debug","short"]}).includes('data-machine="probe_partitions" value="debug, short"'));
assert.deepEqual(prefsMachineValue(machine({pools:"a=  GPU  \nb=  "})).pools, {a:"  GPU  ",b:"  "});
assert.throws(() => prefsMachineValue(machine({pools:"a=b\na=c"})), e => e.field.dataset.machine === "pools");
assert.deepEqual(prefsMachineValue(machine({ignore_gpus:"0, 63"})).ignore_gpus, [0, 63]);
for (const ignore_gpus of ["bad", "1, 64", "-1", "1.5"])
  assert.throws(() => prefsMachineValue(machine({ignore_gpus})), e => e.field.dataset.machine === "ignore_gpus");
"""
        subprocess.run(["node", "-e", script], check=True)

    def test_search_reset_conflict_and_revoked_session_in_the_browser(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        with mock.patch.object(server, "shell", side_effect=lambda title, path, body: body):
            page = settings_ui.page()
        mock_data = json.dumps(dict(DATA, editor=settings_ui.editor([dict(id="1a2b3c4d", label="Chrome on Mac", paired=1e9, seen=1e9), dict(id="5e6f7a8b", label="Firefox on Linux", paired=1e9, seen=1e9)], "1a2b3c4d" + "0" * 56)))
        keys = JS[JS.index("const SHORTCUTS ="):JS.index("if (marks) marks.addEventListener")]
        setup = """
const pressed = () => false, own = () => null, sideMarks = () => {}, applySize = () => {};
const localStorage = {getItem: () => null, setItem: (k,v) => localStorage[k] = v, removeItem: k => delete localStorage[k]};
const $ = id => document.getElementById(id), mine = () => true, signOut = () => {}, confirm = () => discard;
let discard = true;
const tick = () => new Promise(resolve => setTimeout(resolve, 10)), calls = [];
let release, reply = async () => ({ok:true, json:async () => data});
const fetch = (path, opts) => { calls.push([path, JSON.parse(opts.body)]); return reply(); };
"""
        drive = """
await tick();
const assert = (ok, what) => { if (!ok) throw Error(what); };
const input = (el, v) => { el.value = v; el.dispatchEvent(new Event("input", {bubbles:true})); };
const q = $("prefs-query");
const page = () => [...document.querySelectorAll("#prefs-fields section:not([hidden])")].map(s => s.querySelector("h2").textContent).join();
assert($("prefs-page").open && page() === "General", "full settings dialog");
document.querySelector('a[href="#prefs-advanced"]').click();
assert(page() === "Advanced", "switch pages");
input(q, "keyboard shortcuts");
const bindings = $("prefs-shortcuts"), select = bindings.querySelector("select");
const bind = key => { select.value = key; select.dispatchEvent(new Event("change",{bubbles:true})); };
assert(!bindings.hidden && select.value === "f", "shortcut defaults");
select.focus();
dispatchEvent(new StorageEvent("storage", {key:"nb-shortcuts"}));
assert(document.activeElement === select, "cross-tab updates keep focus");
bind("]");
assert(select.value === "f" && bindings.querySelector("[role=status]").textContent.includes("assigned"), "collision");
bind("p");
assert(JSON.parse(localStorage["nb-shortcuts"]).search === "p" && calls.length === 1, "local edit");
bindings.querySelector("[data-keys] button").click();
assert(select.value === "f", "single shortcut reset");
bind("");
assert(JSON.parse(localStorage["nb-shortcuts"]).search === "", "disable shortcut");
bindings.querySelector("[data-reset-keys]").click();
assert(!localStorage["nb-shortcuts"] && bindings.querySelector("select").value === "f", "reset shortcuts");
input(q, "");
assert(page() === "Advanced", "clearing search returns to the chosen page");
const byLabel = text => [...document.querySelectorAll("label[for]")].find(el => el.textContent === text).control;
const toggle = byLabel("Separate run limits"), shared = byLabel("Shared run limit"), hands = byLabel("Hand run limit");
assert(hands.disabled && !shared.disabled && !toggle.checked, "shared mode");
toggle.click();
assert(shared.disabled && !hands.disabled && hands.value === "4", "separate mode");
input(hands, "17");
assert(!$("prefs-form").checkValidity(), "enforce maximum");
input(q, "gpu");
$("prefs-form").requestSubmit();
$("prefs-error").querySelector("button").click();
assert(document.activeElement === hands && !q.value && page() === "Advanced", "reveal invalid setting");
discard = false;
toggle.click();
assert(toggle.checked && hands.value === "17" && $("prefs-changes").textContent, "keep pending limits");
discard = true;
toggle.closest(".prefs-row").querySelector("[data-reset]").click();
assert(!toggle.checked && hands.value === "4", "confirm discard on reset");
assert($("prefs-form").checkValidity() && !$("prefs-changes").textContent, "ignore inactive values");
input(q, "gpu");
assert($("prefs-general").parentElement.hidden && !$("prefs-machines").parentElement.hidden, "search");
input(q, "");
input($("prefs-input-0"), "new");
assert($("prefs-changes").textContent, "changed");
document.querySelector("[data-reset]").click();
assert($("prefs-input-0").value === "Demo" && !$("prefs-changes").textContent, "reset");
document.querySelector("[data-add]").click();
assert(document.querySelectorAll(".prefs-machine").length === 2, "add");
document.querySelector(".prefs-hosts [data-reset]").click();
assert(document.querySelectorAll(".prefs-machine").length === 1, "reset machines");
input($("prefs-input-0"), "edit");
reply = async () => ({ok:false, status:409, json:async () => ({error:"lab.json changed"})});
$("prefs-input-0").dispatchEvent(new Event("change",{bubbles:true})); await tick();
assert(calls[1][0] === "/api/settings/save" && JSON.stringify(calls[1][1]) === JSON.stringify({marks:data.marks, lab:{project:"edit"}, cast:{}}), "payload");
assert($("prefs-input-0").value === "edit" && $("prefs-error").textContent === "lab.json changed", "conflict");
const success = project => ({ok:true, json:async () => ({...data, editor:undefined, marks:{lab:"c",cast:"d"}, lab:{...data.lab,project}})});
reply = () => new Promise(resolve => release = () => resolve(success("edited")));
input($("prefs-input-0"), "edited");
$("prefs-input-0").dispatchEvent(new Event("change",{bubbles:true})); await tick();
input($("prefs-input-0"), "latest");
reply = async () => success("latest");
release(); await tick(); await tick();
assert(calls.length === 4 && calls[3][1].marks.lab === "c" && calls[3][1].lab.project === "latest", "queued edit");
assert($("prefs-input-0").value === "latest" && !$("prefs-changes").textContent, "save");
document.querySelector("[data-add]").click();
const added = [...document.querySelectorAll(".prefs-machine")].pop();
const name = added.querySelector('[data-machine="name"]');
input(name, "newbox"); name.dispatchEvent(new Event("change",{bubbles:true})); await tick();
assert(!$("prefs-changes").textContent, "machine saved");
const kind = added.querySelector('[data-machine="kind"]'), probes = added.querySelector('[data-machine="probe_partitions"]');
assert(probes.disabled, "workstations cannot set probe partitions");
input(kind, "slurm"); await tick();
assert(!probes.disabled && !probes.value, "new cluster starts without probes");
input(probes, "debug");
input(kind, "box"); await tick();
assert(probes.disabled && !probes.value, "switching to workstation clears probes");
discard = false;
added.querySelector("[data-remove]").click();
assert(added.isConnected, "confirm removal after autosave");
discard = true;
input(q, "signed-in browsers");
const out = document.querySelectorAll("[data-device]");
assert(page() === "Privacy" && out.length === 1 && out[0].dataset.device === "5e6f7a8b", "the other browser can be signed out");
reply = async () => ({ok:true, json:async () => ({error:"try again"})});
out[0].click(); await tick();
assert(out[0].isConnected && !out[0].disabled && $("prefs-error").textContent === "try again", "a refusal keeps the browser");
reply = async () => ({ok:true, json:async () => ({ok:true})});
out[0].click(); await tick();
assert(calls.at(-1)[0] === "/api/devices/revoke" && calls.at(-1)[1].device === "5e6f7a8b" && !out[0].isConnected && $("prefs-error").hidden, "signed out");
input(q, "");
reply = () => new Promise(resolve => release = () => resolve({ok:true,json:async () => data}));
$("prefs-reload").click();
dispatchEvent(new StorageEvent("storage", {key:"lab-owner"}));
release(); await tick();
assert(!$("prefs-form") && !$("prefs-retry").hidden, "outdated response");
reply = async () => ({ok:false,status:403,json:async () => ({error:"Open the owner address."})});
$("prefs-retry").click(); await tick();
assert(!$("prefs-form") && $("prefs-error").textContent.includes("owner"), "refusal");
document.body.textContent = "passed";
"""
        script = "(async function(location){const data=" + mock_data + ";\nconst " + ESC + setup + keys + CODE + drive + """
})({pathname:"/settings", hash:""}).catch(e => document.body.textContent = "failed " + e.stack);
"""
        with tempfile.TemporaryDirectory(prefix="lab-settings-ui-") as tmp:
            file = Path(tmp, "page.html")
            file.write_text('<!doctype html><meta charset="utf-8"><body>' + page + "<script>" + script + "</script></body>")
            p = subprocess.run([exe, "--headless", "--disable-background-networking", "--no-first-run", "--disable-gpu",
                                "--user-data-dir=" + tmp + "/profile", "--virtual-time-budget=3000", "--dump-dom", file.as_uri()],
                               capture_output=True, text=True, timeout=30)
            self.assertIn("<body>passed</body>", p.stdout, (p.stdout[:350], p.stderr[-500:]))
