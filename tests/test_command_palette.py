"""Exercise the actual page search and command handlers with a small stand-in for the panel."""
from pathlib import Path
import shutil
import subprocess
import unittest


APP = Path(__file__).resolve().parents[1]
JS = (APP / "app/assets/app.js").read_text()
HARNESS = """
const assert = require("node:assert/strict"), location = {}, LAB = {};
let keydown, OPEN = null, PAGE_CHAT = null, peek = false;
function addEventListener(type, cb) { if (type === "keydown") keydown = cb; }
function element(tagName) {
  return {tagName, children: [], value: "", focus() { document.activeElement = this; },
    blur() { document.activeElement = body; }, scrollIntoView() {}, removeAttribute(k) { delete this[k]; },
    setAttribute(k,v) { this[k] = v; }, replaceChildren() { this.children = []; this.textContent = ""; },
    append(x) { this.children.push(x); }};
}
const body = element("BODY"), document = {activeElement: body, createElement: element};
const q = element("INPUT"), list = element("DIV"), status = element("DIV"), toggle = element("BUTTON");
const more = {...element("BUTTON"), getAttribute(k) { return this[k]; }};
const $ = id => ({"bar-mt": more, "nav-q": q, "nav-commands": list, "nav-command-status": status, "chat-tog": toggle})[id];
const tab = {...element("BUTTON"), title: "Library", click() { this.clicked = true; }};
const chats = [], all = () => chats;
const links = [], mine = el => !el.agent, full = {querySelectorAll: () => []};
const SIDE = {classList: {toggle() {}}, querySelectorAll: sel => sel.includes("data-tab") ? [tab] : sel.includes(":not([data-out])") ? links.filter(a => !a.filtered) : links,
              querySelector: () => full};
function peekSide(on) { peek = on; }
function openDrawer(k) { OPEN = k; }
function key(key, extra = {}) { keydown({key, preventDefault() {}, ...extra}); }
function type(s) { q.value = s; navFilter(s); }
""" + JS[JS.index("const onSite ="):JS.index("function say(w")] + JS[JS.index("let FILTER_WAS"):JS.index("function seenBase")] + \
    JS[JS.index("function openFind()"):JS.index("// ---- the page of a line")] + JS[JS.index("const marks ="):JS.index("// Formulas are typeset")]


@unittest.skipUnless(shutil.which("node"), "node is needed for the search handlers")
class Palette(unittest.TestCase):
    def test_chat_commands_use_the_existing_role_drawers(self):
        self.run_js("""
        const field = element("TEXTAREA"), own = sel => sel === ".arch-layout" ? null : field;
        for (const [open, name] of [["archmage", "Archmage"], ["adv:proof", "Arithmancer"], ["owl", "Owl"]]) {
          chats.push({dataset:{open}, querySelector:() => ({firstChild:{textContent:name}})});
          key("f"); type("> chat " + name); key("Enter");
          assert.equal(OPEN, open); assert.equal(document.activeElement, field);
          field.blur();
        }
        let count = 0;
        openDrawer = () => count++;
        commandChoices("chat owl")[0].run();
        assert.equal(count, 0);
        """)

    def test_archmage_command_reveals_composer_from_thread_browser(self):
        self.run_js("""
        chats.push({dataset:{open:"archmage"}, querySelector:() => ({firstChild:{textContent:"Archmage"}})});
        let browsing;
        const layout = {classList:{remove(name) { if (name === "browse") browsing = false; }}};
        const field = {...element("TEXTAREA"), value:"my draft", focus() { if (!browsing) document.activeElement = this; }};
        const own = sel => sel === ".arch-layout" ? layout : field;
        for (const previous of ["archmage", null]) {
          OPEN = previous;
          browsing = true;
          key("f"); type("> chat archmage"); key("Enter");
          assert.equal(document.activeElement, field);
          assert.equal(field.value, "my draft");
          field.blur();
        }
        """)

    def run_js(self, actions):
        got = subprocess.run(["node", "-e", HARNESS + actions], text=True, capture_output=True)
        self.assertEqual(got.returncode, 0, got.stderr)

    def test_settings_and_manual_are_separate_destinations(self):
        self.run_js("""
        for (const page of ["settings", "manual"]) {
          key("f"); type(">" + page); key("Enter"); assert.equal(location.href, "/" + page);
        }
        """)

    def test_open_menus_keep_global_shortcuts_out_of_the_drawer(self):
        self.run_js("""
        const sizeOf = () => "half";
        OPEN = "archmage";
        more.setAttribute("aria-expanded", "true");
        key("Escape"); assert.equal(OPEN, "archmage");
        more.setAttribute("aria-expanded", "false");
        sidePopup = {panel:element("DIV")};
        key("f"); assert.equal(document.activeElement, body);
        key("Escape"); assert.equal(OPEN, "archmage");
        sidePopup = null;
        key("Escape"); assert.equal(OPEN, null);
        key("f"); assert.equal(document.activeElement, q);
        """)

    def test_existing_shortcuts_and_editing(self):
        self.run_js("""
        for (const tag of ["TEXTAREA", "INPUT", "SELECT", "DIV"]) {
          const field = element(tag); field.isContentEditable = tag === "DIV"; field.focus();
          key("f"); key("/"); assert.equal(document.activeElement, field);
        }
        body.focus();
        for (const mod of ["metaKey", "ctrlKey", "altKey", "isComposing", "defaultPrevented"]) key("f", {[mod]: true});
        assert.equal(document.activeElement, body);
        key("/"); assert.equal(document.activeElement, q);
        type("Štěstí & /"); key("Enter"); assert.equal(location.href, "/search?q=" + encodeURIComponent(q.value));
        """)

    def test_search_control_exposes_current_bindings_and_command_hint(self):
        self.run_js("""
        function sideMarks() {}
        function applySize() {}
        function own() {}
        const hint = {}, label = {querySelector: () => hint};
        q.closest = () => label;
        shortcuts = {...shortcuts, search:"p", commands:"k"};
        shortcutHints();
        assert.equal(q["aria-keyshortcuts"], "p /");
        assert.equal(hint.textContent, "p");
        assert.equal(label.title, q.title);
        assert.match(q.title, /commands directly with k/);
        shortcuts = {...shortcuts, search:"", alternate:"", commands:""};
        shortcutHints();
        assert.equal(q["aria-keyshortcuts"], undefined);
        assert(hint.hidden);
        assert(!q.title.includes("directly with k"));
        """)

    def test_custom_keys_avoid_collisions_and_never_steal_typing(self):
        self.run_js("""
        let saved, hits = [];
        globalThis.localStorage = {getItem: () => saved, setItem: (k,v) => { saved = v; }, removeItem: () => { saved = null; }};
        function toggleSide() { hits.push("side"); }
        function showChat() { hits.push("chat"); }
        function reading() { hits.push("reading"); }
        function stepSize() { hits.push("size"); }
        function sideMarks() {}
        function applySize() {}
        function own() {}
        q.closest = () => null;
        assert.match(changeShortcuts("chat", "f"), /Search pages/);
        assert.equal(shortcuts.chat, "]");
        assert.match(changeShortcuts("chat", "Escape"), /listed/);
        assert.equal(changeShortcuts("chat", "c"), "");
        assert.equal(changeShortcuts("side", "s"), "");
        assert.equal(changeShortcuts("reading", "r"), "");
        assert.equal(changeShortcuts("size", "z"), "");
        assert.equal(changeShortcuts("search", "x"), "");
        assert.equal(changeShortcuts("alternate", ""), "");
        assert.equal(changeShortcuts("commands", "k"), "");
        assert.deepEqual(readShortcuts(), shortcuts);
        OPEN = "work";
        for (const k of ["f", "/", "[", "]"]) key(k);
        key("w", {altKey:true,code:"KeyW"});
        for (const k of ["s","c","r","z"]) key(k);
        assert.deepEqual(hits, ["side","chat","reading","size"]);
        for (const mod of ["metaKey", "ctrlKey", "altKey", "isComposing", "defaultPrevented", "repeat"]) key("c", {[mod]:true});
        key("c", {keyCode:229}); key("c", {target:element("TEXTAREA")});
        key("c", {getModifierState: () => true});
        PAGE_CHAT = "archmage";
        for (const k of ["c","r","z"]) key(k);
        assert.equal(hits.length, 4);
        key("x"); assert.equal(document.activeElement,q);
        key("s"); key("c"); key("r"); key("z"); key("k"); assert.equal(q.value,"");
        assert.equal(hits.length,4);
        type("kept search"); body.focus(); key("k"); assert.equal(document.activeElement,q);
        assert.equal(q.value, ">"); assert(!list.hidden);
        key("Escape"); assert.equal(document.activeElement,body); assert.equal(q.value, "kept search");
        saved = JSON.stringify({...shortcuts, side:"c"}); assert.deepEqual(readShortcuts(), KEY_DEFAULTS);
        saved = "broken"; assert.deepEqual(readShortcuts(), KEY_DEFAULTS);
        localStorage.setItem = () => { throw Error("blocked"); };
        assert.match(changeShortcuts("chat","j"),/could not save/);
        assert.equal(shortcuts.chat, "c");
        assert.equal(changeShortcuts(), ""); assert.deepEqual(shortcuts,KEY_DEFAULTS);
        assert.equal(saved, null);
        PAGE_CHAT = null; key("w", {altKey:true,code:"KeyW"});
        assert.equal(hits.length,5);
        q.focus(); key("w", {altKey:true,code:"KeyW"}); assert.equal(hits.length,5);
        """)

    def test_comparisons_and_escaped_prefix_are_searches(self):
        self.run_js("""
        key("f"); type(">");
        for (const [typed, literal] of [[">= 10", ">= 10"], ["> 2", "> 2"], [">-.5", ">-.5"], [">>work", ">work"], [">>", ">"]]) {
          type(typed); assert(list.hidden); key("Enter");
          assert.equal(location.href, "/search?q=" + encodeURIComponent(literal));
        }
        """)

    def test_keyboard_selection_cancel_and_drawer(self):
        self.run_js("""
        const before = element("BUTTON"); before.focus();
        key("f"); type(">"); assert.equal(q["aria-expanded"], "true");
        key("ArrowUp"); assert.equal(list.children.at(-1)["aria-selected"], "true");
        key("ArrowDown"); assert.equal(q["aria-activedescendant"], list.children[0].id);
        key("ArrowDown"); key("Escape");
        assert.equal(document.activeElement, before); assert(!peek && list.hidden);
        assert.equal(q.value, ""); assert.equal(q["aria-expanded"], "false");
        assert.equal(q["aria-activedescendant"], undefined);
        key("f"); type("> work back"); key("Enter", {isComposing:true}); key("Enter", {ctrlKey:true});
        assert.equal(OPEN, null); key("Enter"); assert.equal(OPEN, "work"); assert(list.hidden);
        key("f"); type("> tab lib"); list.children[0].onclick(); assert(tab.clicked && peek);
        assert.equal(document.activeElement, tab);
        PAGE_CHAT = "archmage"; key("f"); type("> news"); key("Enter"); assert.equal(OPEN, "work");
        """)

    def test_clicking_a_tab_command_keeps_the_folded_panel_open(self):
        start = JS.index('document.addEventListener("click"', JS.index('e.target.closest("[data-strip]")'))
        self.run_js("""
        let outside;
        document.addEventListener = (_, fn) => outside = fn;
        SIDE.classList.contains = () => false;
        """ + JS[start:JS.index("  const hook =", start)] + """
        key("f"); type("> tab lib");
        const row = list.children[0];
        row.onclick();
        assert(!list.children.includes(row));
        // Closing the palette removed the clicked row before the event reached document.
        row.closest = () => null;
        outside({target:row, composedPath:()=>[row, list, SIDE, document]});
        assert.equal(document.activeElement, tab);
        assert(peek);
        outside({target:row, composedPath:()=>[body, document]});
        assert(!peek);
        """)

    def test_commands_can_reach_pages_hidden_by_saved_filters(self):
        self.run_js("""
        links.push({filtered:true, getAttribute: () => "/line/b", querySelector: () => ({textContent:"Hidden project"})});
        key("f"); type("> hidden project"); key("Enter");
        assert.equal(location.href, "/line/b");
        """)

    def test_same_title_pages_show_distinct_searchable_paths(self):
        self.run_js("""
        for (const path of ["/line/a", "/line/b", "/line/b"]) {
          links.push({getAttribute: () => path, querySelector: () => ({textContent:"Sweep"})});
        }
        key("f"); type("> sweep");
        assert.deepEqual(list.children.map(row => row.textContent), ["Page · Sweep · /line/a", "Page · Sweep · /line/b"]);
        type("> sweep /line/b"); key("Enter");
        assert.equal(location.href, "/line/b");
        """)

    def test_only_local_page_rows_and_no_html(self):
        self.run_js("""
        for (const path of ["/line/a", "/line/a", "//evil", "javascript:alert(1)", "/api/run/1", "/%61pi/x", "/owner", "/line/fake"]) {
          links.push({agent:path.endsWith("fake"), getAttribute: () => path, querySelector: () => ({textContent:"<img> Věda"})});
        }
        key("f"); type("> no match"); key("Enter"); assert(!location.href && !list.hidden);
        assert.match(status.textContent, /No matching/); assert.equal(list.textContent, "");
        type("> věda"); assert.equal(list.children.length, 1); assert.equal(status.textContent, "");
        assert.equal(list.children[0].textContent, "Page · <img> Věda");
        key("Enter"); assert.equal(location.href, "/line/a");
        key("f"); type("> Settings"); type("ordinary"); assert(list.hidden);
        key("Enter"); assert.equal(location.href, "/search?q=ordinary");
        """)
