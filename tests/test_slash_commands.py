"""The slash picker shares the page palette's navigation and requires an explicit selection."""
import shutil
import subprocess
import unittest

from test_command_palette import HARNESS, JS


COMPOSER = r"""
LAB.project = "sample";
globalThis.localStorage = {getItem: k => localStorage[k], setItem: (k,v) => { localStorage[k] = v; }};
""" + JS[JS.index("const objGet ="):JS.index("function sizeOf(")]
SETUP = r"""
const listeners = {}, sent = [], drafts = [];
let menu;
document.createElement = tag => {
  const node = element(tag);
  node.isConnected = true;
  node.append = (...children) => node.children.push(...children);
  node.remove = () => { menu = null; node.isConnected = false; };
  return node;
};
const box = {...element("TEXTAREA"), id:"adv-in", isConnected:true,
  before(el) { menu = el; },
  addEventListener(name, fn) { (listeners[name] ||= []).push(fn); },
  dispatchEvent(e) { (listeners[e.type] || []).forEach(fn => fn(e)); },
  setSelectionRange(start, end) { this.selectionStart=start; this.selectionEnd=end; }
};
let draftKey = "owl";
box.addEventListener("input", e => drafts.push(draftInput(draftKey, {target:box, detail:e.detail})));
chatKeys(box, () => sent.push(box.value));
histKeys(box, () => ["history"]);
function typeText(text, inputType="insertText", isComposing=false) {
  const event = {data:text,inputType,isComposing};
  box.dispatchEvent({...event, type:"beforeinput"});
  box.value += text;
  box.setSelectionRange(box.value.length,box.value.length);
  box.dispatchEvent({...event, type:"input"});
}
function press(key, extra = {}) {
  const event = {type:"keydown", key, preventDefault() { this.defaultPrevented = true; }, ...extra};
  box.dispatchEvent(event);
  return !!event.defaultPrevented;
}
const results = () => menu.children[1].children;
"""


@unittest.skipUnless(shutil.which("node"), "needs Node")
class SlashCommands(unittest.TestCase):
    def run_script(self, actions):
        p = subprocess.run(["node", "-e", HARNESS + COMPOSER + SETUP + actions], text=True, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_correcting_an_empty_search_restores_commands_without_selecting_one(self):
        self.run_script("""
        typeText("/"); typeText("workx");
        assert.equal(results().length, 0); assert.match(menu.children[0].textContent, /No matching/);
        press("ArrowUp"); assert.equal(box.value, "/workx");
        box.value = "/work"; typeText("", "deleteContentBackward");
        assert.equal(results().length, 1); assert.equal(box["aria-activedescendant"], undefined);
        press("ArrowDown"); press("Enter");
        assert.equal(OPEN, "work"); assert.deepEqual(sent, []);
        """)

    def test_arrow_then_enter_is_explicit_and_never_sends_a_chat(self):
        self.run_script("""
        typeText("/"); assert(menu); assert.equal(box["aria-activedescendant"], undefined);
        typeText("work"); assert.equal(results().length,1); assert.equal(OPEN,null);
        assert(press("ArrowDown")); assert.equal(results()[0]["aria-selected"],"true");
        assert.equal(box.value,"/work"); assert.equal(box["aria-activedescendant"],results()[0].id);
        assert(press("Enter")); assert.equal(OPEN,"work"); assert.equal(box.value,"");
        assert.equal(drafts.at(-1),""); assert.equal(menu,null); assert.deepEqual(sent,[]);
        assert.equal(box["aria-activedescendant"],undefined);
        """)

    def test_consuming_a_command_does_not_remove_another_tabs_newer_draft(self):
        for key in ('"owl"', 'archDraftKey(ARCH_ID)', 'advKey(id, a.tid)'):
            self.assertIn(f"draftInput({key}, e)", JS)
        self.run_script("""
        for (draftKey of ["owl", "arch", "arch:second", advKey("writer","one")]) {
          typeText("/"); typeText("work");
          assert.equal(draftGet(draftKey),"/work");
          draftSet(draftKey,"newer draft in the other tab");
          press("ArrowDown"); press("Enter");
          assert.equal(box.value,""); assert.equal(drafts.at(-1),"");
          assert.equal(draftGet(draftKey),"newer draft in the other tab");
          typeText("/"); typeText("home");
          results()[0].onclick({stopPropagation() {}});
          assert.equal(draftGet(draftKey),"");
        }
        """)

    def test_literal_input_code_composition_and_pastes(self):
        self.run_script(r"""
        for (const [text,kind,ime] of [["/","insertFromPaste"],["/","insertFromDrop"],["/","insertCompositionText",true],["/","insertText",true],["abc /"],["~~~\n/"],["//server"],["/tmp/file"]]) {
          box.value=""; typeText(text,kind,ime); assert(!menu);
        }
        box.value=""; typeText("/"); typeText("home","insertFromPaste"); assert(!menu);
        box.value=""; typeText("/"); typeText("home"); assert(menu);
        press("Enter"); assert.deepEqual(sent,["/home"]); assert(!location.href);
        box.value=""; typeText("/"); typeText("work"); typeText("/file"); assert(!menu);
        press("Enter"); assert.equal(sent.at(-1),"/work/file"); assert.equal(OPEN,null);
        box.value=""; typeText("/"); press("ArrowDown"); press("Enter", {isComposing:true});
        assert.equal(OPEN,null); assert.equal(sent.length,2);
        """)

    def test_escape_editing_and_history_leave_the_draft_in_place(self):
        self.run_script("""
        typeText("/"); typeText("work"); press("ArrowUp"); assert(press("Escape"));
        assert.equal(box.value,"/work"); assert.equal(drafts.at(-1),"/work"); assert(!menu);
        press("ArrowUp"); assert.equal(box.value,"history"); press("ArrowDown"); assert.equal(box.value,"/work");
        box.value=""; typeText("/"); assert(!press("Tab")); assert(!menu);
        box.value=""; typeText("/"); press("ArrowDown"); typeText("home"); press("Enter");
        assert(!location.href); assert.equal(sent.at(-1),"/home");
        box.value=""; typeText("/"); press("ArrowDown"); press("Enter",{shiftKey:true});
        assert.equal(sent.length,1); assert(!menu); assert.equal(OPEN,null);
        """)

    def test_a_file_token_or_preview_insertion_dismisses_the_picker(self):
        self.run_script(r"""
        typeText("/"); press("ArrowDown"); typeText(" @README.md");
        assert(!menu); assert.equal(OPEN,null);
        box.value=""; typeText("/"); press("ArrowDown");
        box.value="~~~\nFile README.md\n/work\n~~~";
        box.dispatchEvent(new Event("input", {bubbles:true}));
        assert(!menu); assert.equal(draftGet(draftKey),box.value); assert.equal(OPEN,null);
        """)

    def test_only_the_current_choice_can_run_and_page_titles_are_text(self):
        self.run_script("""
        links.push({getAttribute: () => "/line/page", querySelector: () => ({textContent:"<img> Věda"})});
        typeText("/"); typeText("věda");
        assert.equal(results()[0].textContent,"Page · <img> Věda");
        const old = results()[0];
        box.value="different draft"; old.onclick({stopPropagation() {}});
        assert(!location.href); assert.equal(box.value,"different draft");
        box.value=""; typeText("/"); typeText("věda");
        results()[0].onclick({stopPropagation() {}});
        assert.equal(location.href,"/line/page"); assert.equal(box.value,""); assert.deepEqual(sent,[]);
        """)
