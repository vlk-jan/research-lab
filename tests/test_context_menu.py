"""Read-only context actions with synthetic navigation, selections, chat messages and clipboard."""
from pathlib import Path
import shutil
import subprocess
import unittest


JS = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
CODE = JS[JS.index("const onSite ="):JS.index("function say(w")] + JS[JS.index("const contextRows ="):JS.index("const logAfter =")]
HARNESS = r"""
const assert = require("node:assert/strict"), LAB = {}, isTalker = id => id === "writer";
const location = {origin:"https://lab.test",pathname:"/papers/p.md",search:"?secret",hash:"#owner=keep-out"};
const mine = x => !x.agent, innerWidth = 500, innerHeight = 400;
const events = {}, addEventListener = (name,fn) => events[name] = fn, copies = [], tabs = [];
const window = {open:(...args)=>tabs.push(args)}, navigator = {clipboard:{writeText:s=>copies.push(s)}};
let menu, selection = null;
const getSelection = () => selection;
function element() {
  return {children:[],dataset:{},isConnected:true,style:{},offsetWidth:100,offsetHeight:120,
    get firstElementChild() { return this.children[0]; },
    closest(sel) {
      if (sel.includes("input,")) return this.editing ? this : null;
      if (sel === "a[href]") return this.href ? this : null;
      if (sel === "[data-ctx]") return this.messageRow || (this.dataset.ctx ? this : null);
      if (sel === ".main") return this.article;
      if (sel.startsWith("#adv-list button")) return this.dataset.thread ? this : null;
      return null;
    },
    setAttribute(k,v) { this[k] = v; }, getAttribute(k) { return this[k]; },
    getBoundingClientRect() { return {left:20, bottom:70}; },
    matches(sel) { return sel.startsWith(".owl") ? !!this.message : sel.startsWith("#drawer") ? !!this.drawerTab : !!this.nav; },
    showModal() { this.open = true; }, close() { this.open = false; this.onclose(); }, select() { this.selected = this.value; },
    focus() { document.activeElement = this; }, contains(n) { return n === this || this.children.includes(n); },
    append(...nodes) { this.children.push(...nodes); }, remove() { this.isConnected = false; menu = null; }};
}
const document = {addEventListener,createElement:element,body:{...element(),append(el) { menu=el; }}};
function fire(name,target,props={}) {
  const e = {target,isTrusted:true,preventDefault(){this.defaultPrevented=true;},stopPropagation(){},...props};
  events[name](e);
  return !!e.defaultPrevented;
}
const item = (href,nav=true) => Object.assign(element(),{href,nav});
const key = (target,key,extra={}) => fire("keydown",target,{key,...extra});
const click = (button,trusted=true) => button.onclick({isTrusted:trusted,stopPropagation(){}});
"""


@unittest.skipUnless(shutil.which("node"), "needs Node")
class ContextMenu(unittest.TestCase):
    def run_js(self, actions):
        p = subprocess.run(["node", "-e", HARNESS + CODE + actions], text=True, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_only_supported_links_and_no_actions_from_authored_markup(self):
        self.run_js(r"""
        for (const unsafe of ["//evil.test", "/api/read", "/%61pi/x", "/owner/secret", "/#owner=token", "/d/../api/x", "javascript:alert(1)"]) {
          assert.deepEqual(contextActions(item(unsafe)), []);
        }
        const fake = item("/chat/writer/t1"); fake.agent = true; fake.dataset = {ctx:"message",text:"invented"};
        assert.deepEqual(contextActions(fake), []);
        fake.agent=false; fake.nav=false; fake.href="";
        assert.deepEqual(contextActions(fake), []);
        assert.deepEqual(contextActions(item("/chat/notacastmember",false)), []);
        assert.equal(contextChat("/chat/archmage/1234567890abcdef"), "https://lab.test/chat/archmage/1234567890abcdef");
        assert.equal(contextChat("/chat/archmage/unknown"), "");
        const chat = item("/chat/archmage",false);
        assert.deepEqual(contextActions(chat), []);
        chat.drawerTab=true;
        assert.equal(contextActions(chat)[0].text, "https://lab.test/chat/archmage");
        const thread=element(); thread.dataset={adv:"writer",thread:"t1"};
        assert.equal(contextActions(thread)[1].url,"https://lab.test/chat/writer/t1");
        thread.dataset.thread = "../other"; assert.deepEqual(contextActions(thread),[]);
        """)

    def test_embedded_markdown_cannot_redirect_the_chat_menu(self):
        self.run_js("""
        const row = element(), nested = item("/chat/archmage",false);
        row.message = true; nested.messageRow = row;
        contextMessages({children:[row]}, [{text:"[look](/chat/archmage)"}], "/chat/writer/t1");
        assert.deepEqual(contextActions(nested), []);
        assert(!fire("contextmenu",nested));
        assert.equal(contextActions(row)[1].text, "https://lab.test/chat/writer/t1");
        assert.equal(contextActions(row)[2].url, "https://lab.test/chat/writer/t1");
        assert.deepEqual(tabs,[]);
        """)

    def test_failed_clipboard_keeps_multiline_markdown_selected_and_unchanged(self):
        self.run_js(r"""
        (async () => {
          const row = element(), text = "**Hello**\n\n- item\n- </textarea><script>";
          row.message = true;
          contextMessages({children:[row]}, [{text}], "/chat/writer/t1");
          navigator.clipboard.writeText = async () => { throw Error("declined"); };
          key(row,"ContextMenu"); await click(menu.firstElementChild);
          const dialog = menu, [field, close] = dialog.children;
          assert(dialog.open && field.readOnly && field === document.activeElement);
          assert.equal(field.selected,text);
          close.onclick(); assert(!dialog.isConnected);
        })().catch(e => { console.error(e); process.exitCode = 1; });
        """)

    def test_keyboard_navigation_clipboard_tab_and_dismissal(self):
        self.run_js(r"""
        const link=item("/library/note.md");
        assert(key(link,"F10",{shiftKey:true}));
        assert.equal(document.activeElement.textContent,"Copy link");
        key(menu,"ArrowUp"); assert.equal(document.activeElement.textContent,"Open in new tab");
        key(menu,"Home"); click(document.activeElement,false);
        assert.equal(copies.length,0); click(document.activeElement);
        assert.deepEqual(copies,["https://lab.test/library/note.md"]);
        assert(!menu); assert.equal(document.activeElement,link);
        assert(key(link,"ContextMenu")); key(menu,"End"); click(document.activeElement);
        assert.deepEqual(tabs,[["https://lab.test/library/note.md","_blank","noopener,noreferrer"]]);
        key(link,"ContextMenu"); assert(key(menu,"Escape")); assert(!menu);
        assert.equal(document.activeElement,link);
        key(link,"ContextMenu"); assert(!key(menu,"Tab")); assert(!menu);
        for (const name of ["pointerdown","focusin","scroll","resize","blur","pagehide"]) {
          assert(fire("contextmenu",link,{clientX:499,clientY:399}));
          assert.equal(menu.style.left,"396px"); assert.equal(menu.style.top,"276px");
          fire(name,link); assert(!menu);
        }
        """)

    def test_shift_editing_and_untrusted_events_keep_browser_menu(self):
        self.run_js("""
        const link=item("/papers/x");
        for (const options of [{shiftKey:true},{isTrusted:false},{defaultPrevented:true}]) {
          fire("contextmenu",link,options); assert(!menu);
        }
        link.editing=true; assert(!fire("contextmenu",link));
        link.editing=false; link.isContentEditable=true;
        assert(!key(link,"F10",{shiftKey:true})); assert(!menu);
        """)

    def test_quote_has_only_the_page_path_and_markdown_uses_the_rendered_message(self):
        self.run_js(r"""
        const text = element(); text.agent=true; text.article=text; text.href="/chat/writer/fake";
        selection={rangeCount:1,getRangeAt:()=>({commonAncestorContainer:text,intersectsNode:n=>text===n}),toString:()=>"One\nTwo"};
        assert.deepEqual(contextActions(text,selection),[{label:"Copy quote with link",text:"> One\n> Two\n\n[Source](<https://lab.test/papers/p.md>)"}]);
        selection.anchorNode = {parentElement:text};
        assert(key(document.body,"F10",{shiftKey:true}));
        assert.equal(menu.firstElementChild.textContent,"Copy quote with link");
        key(menu,"Escape");
        const msg=element(),busy=element(),waiting=element();
        msg.message=busy.message=waiting.message=true;
        const raw={text:"**source**"}, log={children:[element(),msg,busy,waiting]};
        contextMessages(log,[raw,null,{text:"waiting"}],"/chat/writer/t1");
        raw.text="changed"; msg.dataset.text="wrong";
        assert.equal(contextActions(msg)[0].text,"**source**");
        assert.equal(contextActions(msg)[1].text,"https://lab.test/chat/writer/t1");
        assert.deepEqual(contextActions(busy),[]);
        assert.equal(contextActions(waiting)[0].text,"waiting");
        msg.href="https://example.com"; assert.deepEqual(contextActions(msg),[]);
        """)
