"""Context actions with synthetic navigation, selections, chat messages and clipboard."""
from pathlib import Path
import shutil
import subprocess
import unittest


JS = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
CODE = JS[JS.index("const onSite ="):JS.index("function say(w")] + JS[JS.index("const contextRows ="):JS.index("const logAfter =")]
HARNESS = r"""
const assert = require("node:assert/strict"), LAB = {}, isTalker = id => ["writer", "citations"].includes(id);
const location = {origin:"https://lab.test",pathname:"/papers/p.md",search:"?secret",hash:"#owner=keep-out"};
const mine = x => !x.agent, innerWidth = 500, innerHeight = 400;
const events = {}, addEventListener = (name,fn) => events[name] = fn, copies = [], tabs = [];
const window = {open:(...args)=>tabs.push(args)}, navigator = {clipboard:{writeText:s=>copies.push(s)}};
let menu, selection = null, OPEN = null, PAGE_CHAT = null, ARCH = null, advisorThread = null;
const controls = {}, $ = id => controls[id], own = $;
const advOf = () => OPEN?.startsWith("adv:") ? OPEN.slice(4) : null;
const advHere = (id, tid) => advOf() === id && advisorThread === tid;
const openDrawer = id => { OPEN = id; };
const alerts = [], alert = text => alerts.push(text);
class HTMLTextAreaElement {}
function conversation(id) {
  const row = {...element(),message:true}, log = controls[id+"-log"] = {...element(),id:id+"-log",children:[row]};
  row.parentElement = log;
  const form = controls[id+"-form"] = element();
  const box = controls[id+"-in"] = Object.assign(new HTMLTextAreaElement(),element(),{form,value:"typed",inputs:0,
    setSelectionRange(start,end) { this.start=start; this.end=end; },
    dispatchEvent(e) { assert(e.bubbles && e.type==="input"); this.inputs++; }});
  return {row,log,form,box};
}
const choose = label => menu.children.find(b=>b.textContent===label);
const getSelection = () => selection;
function element() {
  return {children:[],dataset:{},isConnected:true,style:{},offsetWidth:100,offsetHeight:120,
    get firstElementChild() { return this.children[0]; },
    closest(sel) {
      if (sel.includes("input,")) return this.editing ? this : null;
      if (sel === "a[href]") return this.href ? this : null;
      if (sel === "[data-ctx]") return this.messageRow || (this.dataset.ctx ? this : null);
      if (sel === "li") return this.workItem;
      if (sel === "button") return this.button;
      if (sel === ".main") return this.article;
      if (sel.startsWith("#arch-list button")) return this.dataset.thread || this.dataset.chatId ? this : null;
      if (sel === "#adv-list") return this.panel;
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

    def test_investigation_actions_only_open_the_existing_controls(self):
        self.run_js(r"""
        const line = item("/line/q-1");
        line.matches = s => s.startsWith("#side a.r") || s === "#nav-lines > a.r.iv";
        let state = "open";
        line.classList = {contains: c => state === c};
        const urls = (...labels) => {
          assert(key(line, "F10", {shiftKey:true}));
          assert(choose("Copy link"));
          for (const label of labels) {
            assert(fire("contextmenu", line));
            click(choose(label));
          }
          return tabs.splice(0).map(t=>t[0]);
        };
        const target = "https://lab.test/line/q-1";
        assert.deepEqual(urls("Rename investigation…", "Close investigation…"), [target+"#inv-edit", target+"#inv-state"]);
        state = "closed";
        assert.deepEqual(urls("Reopen investigation…"), [target+"#inv-state"]);
        assert(!contextActions(line).some(a => a.label.startsWith("Close")));
        state = "proposed";
        assert.deepEqual(urls("Review suggestion…"), [target+"#inv-state"]);
        assert(!contextActions(line).some(a => a.label.startsWith("Rename")));
        line.href = "/line/#not-in-one";
        assert(!contextActions(line).some(a => a.url?.endsWith("#inv-state")));
        line.href = "/line/q-1";
        line.agent = true;
        assert.deepEqual(contextActions(line), []);
        """)

    def test_withdrawal_only_opens_the_existing_control(self):
        self.run_js("""
        const row = item("/experiments/2026-01-01-a/index.md");
        const offered = () => contextActions(row).some(a => a.label === "Review withdrawal…");
        assert.ok(!offered());
        row.dataset.withdraw = "1";
        fire("contextmenu", row);
        click(choose("Review withdrawal…"));
        assert.deepEqual(tabs, [["https://lab.test/experiments/2026-01-01-a/index.md#exp-withdraw", "_blank", "noopener,noreferrer"]]);
        row.agent = true;
        assert.ok(!offered());
        row.agent = false; row.href = "/library/a.md";
        assert.ok(!offered());
        """)

    def test_now_reuses_only_the_matching_experiment_controls(self):
        self.run_js("""
        const row = item("/experiments/run-1/index.md");
        row.matches = s => s.startsWith("#side a.r") || s === "#nav-now a.r";
        row.dataset.moveFrom = "wrong";
        const labels = () => contextActions(row).map(a => a.label);
        const links = ["Copy link", "Open in new tab"];
        assert.deepEqual(labels(), links);
        const exp = controls['#nav-exps a.r[href="/experiments/run-1/index.md"]'] = item(row.href);
        exp.dataset.moveFrom = "q";
        exp.dataset.withdraw = "1";
        assert.deepEqual(labels(), ["Review withdrawal…", "Move to investigation…", ...links]);
        assert(key(row,"F10",{shiftKey:true}));
        click(choose("Move to investigation…"));
        assert.equal(tabs[0][0], "https://lab.test/line/q?move=run-1");
        row.href = "/experiments/run-2/index.md";
        assert.deepEqual(labels(), links);
        row.href = exp.href;
        row.agent = true;
        assert.deepEqual(labels(), []);
        """)

    def test_move_opens_the_existing_form_without_submitting(self):
        prepare = JS[JS.index("  const move = new URLSearchParams"):JS.index("  const post = async", JS.index("  const move = new URLSearchParams"))]
        self.run_js("""
        const row = item("/experiments/2026-01-01-a/index.md");
        row.dataset.moveFrom = "q";
        fire("contextmenu", row);
        click(choose("Move to investigation…"));
        assert.equal(tabs[0][0], "https://lab.test/line/q?move=2026-01-01-a");
        const fold = {}, page = {options:[{value:"2026-01-01-a"}]}, LP = {contains:()=>true};
        let focused = false;
        controls["form.line-mv"] = {elements:{page, to:{focus(){focused=true}}}, closest:()=>fold, scrollIntoView(){}};
        function prepare() {
        """ + prepare + """
        }
        location.search = "?move=unknown";
        prepare();
        assert.ok(!fold.open && !focused);
        location.search = new URL(tabs[0][0]).search;
        prepare();
        assert.equal(page.value, "2026-01-01-a");
        assert.ok(fold.open && focused);
        """)

    def test_library_row_copies_only_a_real_citation_and_opens_the_paper_discussion(self):
        self.run_js(r"""
        const note = item("/library/one.md");
        note.dataset.facets = "{}";
        note.dataset.citation = 'A, "One <title>."';
        fire("contextmenu", note);
        click(choose("Copy citation"));
        assert.deepEqual(copies, [note.dataset.citation]);
        fire("contextmenu", note);
        click(choose("Ask the Librarian"));
        assert.equal(tabs[0][0], "https://lab.test/library/one.md#discuss");
        delete note.dataset.citation;
        note.href = "/library/sub/index.md";
        assert.deepEqual(contextActions(note).map(a => a.label), ["Copy link", "Open in new tab"]);
        note.agent = true;
        assert.deepEqual(contextActions(note), []);
        """)

    def test_keyboard_menu_ignores_only_selections_outside_the_focused_row(self):
        self.run_js("""
        const note = item("/library/one.md");
        note.dataset.facets = "{}";
        note.dataset.citation = "One";
        const selected = element();
        selection = {rangeCount:1, isCollapsed:false, getRangeAt:()=>({intersectsNode:n=>n===selected})};
        note.focus();
        assert(key(note, "F10", {shiftKey:true}));
        assert(choose("Copy citation"));
        key(menu, "Escape"); assert.equal(document.activeElement, note);
        assert(fire("contextmenu", note)); assert(!choose("Copy citation")); key(menu, "Escape");
        selection.getRangeAt = () => ({intersectsNode:n=>n===note});
        assert(key(note, "ContextMenu")); assert(!choose("Copy citation"));
        """)

    def test_commit_revision_appends_to_the_unsent_draft(self):
        actions = JS[JS.index('  all(".commit [data-revision]'):JS.index('  const save = $("cm-save")')]
        self.run_js("""
        const {box} = conversation("arch");
        box._h = {shown:box.value, draft:"original draft"};
        const button = {dataset:{change:"reword"}, closest:()=>({dataset:{revision:"2",time:"123.5"}}),
          addEventListener(k,fn) { this[k]=fn; }};
        const all = () => [button];
        """ + actions + r"""
        button.click();
        assert.equal(OPEN,"archmage");
        assert(box.value.startsWith("original draft\n\nPlease suggest a new commit message for saved proposal 2 (timestamp 123.5)"));
        assert.equal(box.inputs,1);
        assert.equal(document.activeElement,box);
        button.dataset.change="split";
        button.click();
        assert(box.value.includes("suggest a split into smaller commits"));
        box.value="x".repeat(20000);
        button.click();
        assert.equal(box.inputs,2);
        assert.equal(alerts.length,1);
        """)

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

    def test_thread_actions_use_the_clicked_thread_and_ignore_stale_rows(self):
        self.run_js("""
        const sent = [], archPost = (url, body) => sent.push([url,body]), prompt = (_, was) => was + " revised";
        const row = element(), t = {id:"main",title:"Main"};
        OPEN="archmage"; ARCH={threads:[t]}; row.dataset.chatId="main";
        assert(key(row,"F10",{shiftKey:true}));
        click(choose("Copy link")); assert.equal(copies[0],"https://lab.test/chat/archmage");
        fire("contextmenu",row); click(choose("Rename thread"));
        assert.deepEqual(sent.pop(),["/api/archmage/rename",{thread:"main",title:"Main revised",was:"Main"}]);
        t.busy=true; fire("contextmenu",row); assert(!choose("Archive thread"));
        t.busy=false; fire("contextmenu",row); row.isConnected=false; click(choose("Archive thread"));
        assert.equal(sent.length,0);
        const advSt=()=>({list:{threads:[{id:"t1",archived:true}]}}), advLoad=()=>{};
        const advPost=(cid,act,body)=>{sent.push([cid,act,body]);return {};};
        OPEN="adv:writer"; const other=element(); other.dataset.thread="t1"; other.panel={dataset:{advPanel:"writer"}};
        fire("contextmenu",other); click(choose("Restore thread"));
        assert.deepEqual(sent.pop(),["writer","archive",{thread:"t1",archived:false}]);
        other.agent=true; assert(!fire("contextmenu",other));
        """)

    def test_machine_menu_reuses_the_visible_stop_button_only_while_attached(self):
        self.run_js("""
        const row=element(), stop=element(), refresh=[], load=force=>refresh.push(force);
        row.dataset.ctx="machine-job"; row.matches=sel=>sel.includes("#hosts");
        row.children=[stop]; row.querySelector=sel=>sel.includes("data-mstop") ? stop : null;
        stop.textContent="Stop the whole array"; let asks=0; stop.click=()=>asks++;
        assert(key(row,"F10",{shiftKey:true})); click(choose("Refresh machines"));
        assert.deepEqual(refresh,[true]); assert.equal(asks,0);
        fire("contextmenu",row); click(choose("Stop the whole array…")); assert.equal(asks,1);
        fire("contextmenu",row); stop.isConnected=false; click(choose("Stop the whole array…")); assert.equal(asks,1);
        stop.disabled=true; fire("contextmenu",row); assert(!choose("Stop the whole array…"));
        row.agent=true; assert(!fire("contextmenu",row));
        """)

    def test_news_and_needs_actions_use_only_the_original_live_item(self):
        self.run_js("""
        const row=element(), face=element(), dismiss=element(), finish=element(), report=item("/run/report",false);
        const read=[], calls=[], inbox=()=>[{key:"message"}], sayKey=m=>m.key, store=()=>read;
        const markNewsRead=keys=>read.push(...keys), render=()=>calls.push("render");
        let waiting=[{key:"job"}]; const needs=()=>waiting;
        row.matches=s=>s==="#drawer-b ul.work > li";
        row.querySelector=s=>s.includes("data-say") ? face : s.includes("data-dismiss") ? dismiss : report;
        row.children=[face,dismiss,finish,report];
        row.workItem=row; report.workItem=row;
        for (const b of [face,dismiss,finish]) { b.button=b; b.workItem=row; }
        face.dataset.say="message"; face.click=()=>calls.push("replay");
        row.dataset.needKey=dismiss.dataset.dismiss="job"; dismiss.click=()=>calls.push("dismiss");
        OPEN="news";
        assert(key(face,"F10",{shiftKey:true})); click(choose("Mark read"));
        assert.deepEqual(read,["message"]); assert.deepEqual(calls,["render"]);
        assert(fire("contextmenu",row)); assert(!choose("Mark read") && choose("Copy link"));
        click(choose("Hear it again")); assert.equal(calls.pop(),"replay");
        assert(fire("contextmenu",face)); face.isConnected=false; click(choose("Hear it again"));
        OPEN="needs";
        assert(!fire("contextmenu",finish)); assert(key(dismiss,"F10",{shiftKey:true}));
        assert(!choose("Have it finished")); click(choose("Dismiss")); assert.equal(calls.pop(),"dismiss");
        assert(fire("contextmenu",row)); waiting=[]; click(choose("Dismiss")); waiting=[{key:"job"}];
        assert(fire("contextmenu",row)); dismiss.isConnected=false; click(choose("Dismiss")); dismiss.isConnected=true;
        assert(fire("contextmenu",row)); dismiss.dataset.dismiss="other"; click(choose("Dismiss")); dismiss.dataset.dismiss="job";
        dismiss.agent=true; assert(!fire("contextmenu",dismiss)); dismiss.agent=false;
        dismiss.disabled=true; assert(!fire("contextmenu",dismiss)); dismiss.disabled=false;
        row.agent=true; assert(!fire("contextmenu",row));
        assert.deepEqual(calls,["render"]);
        """)

    def test_hand_off_rechecks_the_visible_button_and_the_failed_item(self):
        self.run_js("""
        OPEN="needs";
        const row=element(), dismiss=element(), finish=element(), install=element(), job={key:"job",level:"bad"};
        let waiting=[job], clicks=0, visible=true;
        const needs=()=>waiting;
        row.matches=s=>s==="#drawer-b ul.work > li";
        row.querySelector=s=>s.includes("data-dismiss") ? dismiss : s.includes("data-finish") ? finish : null;
        row.children=[dismiss,finish,install];
        row.workItem=row; row.dataset.needKey=dismiss.dataset.dismiss=finish.dataset.finish=job.key;
        for (const b of row.children) { b.workItem=row; b.button=b; }
        finish.click=()=>clicks++; finish.getClientRects=()=>visible ? [{}] : [];
        const action=()=>choose("Have it finished");
        assert(fire("contextmenu",row)); assert(choose("Dismiss"));
        click(action(),false); assert.equal(clicks,0);
        click(action()); assert.equal(clicks,1);
        assert(key(finish,"F10",{shiftKey:true})); click(action()); assert.equal(clicks,2);
        assert(!fire("contextmenu",install));
        for (const [obj,field,value] of [[finish,"disabled",true],[finish,"agent",true],[finish,"isConnected",false],
            [finish.dataset,"finish","else"],[row.dataset,"needKey","else"],[dismiss,"disabled",true],
            [job,"level","warn"],[job,"packages",["x"]]]) {
          assert(fire("contextmenu",row)); const prior=obj[field]; obj[field]=value;
          click(action()); assert.equal(clicks,2,field);
          assert(!fire("contextmenu",finish)); obj[field]=prior;
        }
        assert(fire("contextmenu",row)); waiting=[]; click(action()); waiting=[job];
        assert(fire("contextmenu",row)); visible=false; click(action()); visible=true;
        assert(fire("contextmenu",row)); OPEN="news"; click(action());
        assert.equal(clicks,2);
        """)

    def test_drawer_rows_use_only_their_own_report_or_activity_link(self):
        self.run_js(r"""
        const report = item("/run/j1",false), row = element();
        row.matches = s => s === "#drawer-b ul.work > li";
        row.querySelector = s => s === ':scope > .muted > a[data-ctx="report"]' ? report : null;
        row.workItem = report.workItem = row;
        report.dataset.ctx = "report";
        assert(fire("contextmenu",row)); click(choose("Copy link"));
        assert.deepEqual(copies, ["https://lab.test/run/j1"]);
        assert(key(report,"F10",{shiftKey:true})); click(choose("Open in new tab"));
        assert.deepEqual(tabs,[["https://lab.test/run/j1","_blank","noopener,noreferrer"]]);
        const title = item("/papers/p.md",false); title.workItem=row;
        assert(!fire("contextmenu",title));
        title.href=report.href; assert.equal(contextActions(title)[0].text, copies[0]);
        const child=element(); child.workItem=child;
        assert(!fire("contextmenu",child));
        assert(!fire("contextmenu",row,{shiftKey:true}));
        selection = {isCollapsed:false}; assert(!fire("contextmenu",row)); selection=null;
        row.button = row; assert(!fire("contextmenu",row)); row.button=null;
        row.agent = true; assert(!fire("contextmenu",row)); row.agent=false;
        report.agent = true; assert(!fire("contextmenu",row)); report.agent=false;
        report.href="/owner/secret"; assert(!fire("contextmenu",row));
        report.href="//evil.test"; assert(!fire("contextmenu",row));
        row.querySelector = () => null; assert(!fire("contextmenu",row));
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

    def test_reply_uses_the_rendered_message_and_preserves_drafts(self):
        self.run_js(r"""
        const {row,log,box} = conversation("adv");
        OPEN="adv:writer"; controls["adv-form"].dataset.advTid=advisorThread="t1";
        const message={text:"**source**\r\n\n/command\n@file"};
        contextMessages(log,[message],"/chat/writer/t1");
        message.text="changed"; row.dataset.text="wrong";
        assert(key(row,"ContextMenu"));
        const quote=choose("Quote in reply");
        click(quote,false); assert.equal(box.value,"typed");
        box.value="updated "; click(quote);
        assert.equal(box.value,"updated \n\n> **source**\n> \n> /command\n> @file\n\n");
        assert.equal(box.inputs,1); assert.equal(box.end,box.value.length);
        assert.equal(document.activeElement,box);
        assert.deepEqual(tabs,[]); assert.deepEqual(copies,[]);
        box._h={shown:"history",draft:"unsent"}; box.value="history";
        assert(fire("contextmenu",row)); click(choose("Quote in reply"));
        assert(box.value.startsWith("unsent\n\n> **source**"));
        box.value="x".repeat(20000);
        assert(fire("contextmenu",row)); click(choose("Quote in reply"));
        assert.equal(box.value,"x".repeat(20000)); assert.equal(alerts.length,1);
        """)

    def test_whole_drawer_message_quotes_only_the_rendered_text_to_the_owl(self):
        self.run_js(r"""
        const owl=conversation("owl"), {row,log,form,box}=conversation("adv");
        OPEN="adv:writer"; form.dataset.advTid=advisorThread="t1";
        const source={text:"**source**\r\n/command"};
        contextMessages(log,[source],"/chat/writer/t1");
        source.text=row.dataset.text="forged";
        const nested=item("/chat/archmage",false); nested.messageRow=row;
        assert(!fire("contextmenu",nested));
        owl.box._h={shown:"typed",draft:"unsent"};
        selection={isCollapsed:true};
        assert(fire("contextmenu",row)); click(choose("Quote to the owl"));
        assert.equal(OPEN,"owl"); assert.equal(owl.box.value,"unsent\n\n> **source**\n> /command\n\n");
        assert.equal(owl.box.inputs,1); assert.equal(document.activeElement,owl.box);
        assert.equal(box.value,"typed"); assert.equal(box.inputs,0);
        const arch=conversation("arch"); OPEN="archmage"; ARCH={thread:"main"};
        contextMessages(arch.log,[{text:"whole"}],"/chat/archmage");
        selection={rangeCount:1,getRangeAt:()=>({commonAncestorContainer:arch.row,intersectsNode:()=>true}),toString:()=>"part"};
        assert(fire("contextmenu",arch.row));
        assert.equal(menu.children.filter(b=>b.textContent==="Quote to the owl").length,1);
        click(choose("Quote to the owl")); assert(owl.box.value.endsWith("> part\n\n"));
        OPEN="archmage"; selection=null;
        assert(key(arch.row,"ContextMenu")); click(choose("Quote to the owl"));
        assert(owl.box.value.endsWith("> whole\n\n")); assert.deepEqual(tabs,[]);
        """)

    def test_stale_message_cannot_open_the_owl(self):
        self.run_js("""
        const owl=conversation("owl"), {row,log,form}=conversation("adv");
        OPEN="adv:writer"; form.dataset.advTid=advisorThread="t1";
        contextMessages(log,[{text:"private"}],"/chat/writer/t1");
        assert(fire("contextmenu",row)); advisorThread="t2"; click(choose("Quote to the owl"));
        advisorThread="t1"; assert(fire("contextmenu",row)); row.isConnected=false; click(choose("Quote to the owl"));
        row.isConnected=true; assert(fire("contextmenu",row)); PAGE_CHAT=OPEN; click(choose("Quote to the owl"));
        assert(fire("contextmenu",row)); assert(!choose("Quote to the owl"));
        assert.equal(OPEN,"adv:writer"); assert.equal(owl.box.inputs,0); assert.deepEqual(tabs,[]);
        """)

    def test_stale_menu_does_not_follow_thread_or_composer_changes(self):
        self.run_js(r"""
        const {row,log,box,form}=conversation("adv");
        OPEN="adv:writer"; form.dataset.advTid=advisorThread="t1";
        contextMessages(log,[{text:"private"}],"/chat/writer/t1");
        assert(fire("contextmenu",row)); advisorThread="t2"; click(choose("Quote in reply"));
        assert.equal(box.inputs,0); assert(!contextActions(row).some(a=>a.run));
        advisorThread="t1"; assert(fire("contextmenu",row));
        controls["adv-in"]={...box}; click(choose("Quote in reply")); assert.equal(box.inputs,0);
        controls["adv-in"]=box; box.agent=true; assert(!contextActions(row).some(a=>a.run));
        box.agent=false; row.isConnected=false; assert(!contextActions(row).some(a=>a.run));
        const arch=conversation("arch"); OPEN="archmage"; ARCH={thread:"main"};
        contextMessages(arch.log,[{text:"owner"}],"/chat/archmage");
        assert(fire("contextmenu",arch.row)); ARCH.thread="other"; click(choose("Quote in reply"));
        assert.equal(arch.box.inputs,0);
        ARCH={thread:"0123456789abcdef"};
        for (const path of ["/chat/archmage", "/chat/archmage/deadbeefdeadbeef", "/chat/archmage/abc"]) {
          contextMessages(arch.log,[{text:"owner"}],path);
          assert(!contextActions(arch.row).some(a=>a.run));
        }
        const path="/chat/archmage/"+ARCH.thread;
        contextMessages(arch.log,[{text:"thread"}],path);
        assert.equal(contextActions(arch.row)[1].text,location.origin+path);
        assert(fire("contextmenu",arch.row)); click(choose("Quote in reply"));
        assert.equal(arch.box.value,"typed\n\n> thread\n\n");
        arch.box.value="typed";
        ARCH={}; contextMessages(arch.log,[{text:"owner"}],"/chat/archmage");
        assert(fire("contextmenu",arch.row)); click(choose("Quote in reply"));
        assert.equal(arch.box.value,"typed\n\n> owner\n\n");
        """)

    def test_paper_thread_and_owl_use_distinct_drafts(self):
        self.run_js(r"""
        const paper=conversation("paper"), owl=conversation("owl");
        OPEN="owl"; controls[".paper-disc"]={dataset:{thread:"t1"}};
        controls[".paper-disc .pd-log"]=paper.log;
        controls[".paper-disc .pd-form"]=paper.form;
        controls[".paper-disc .pd-form textarea"]=paper.box;
        contextMessages(paper.log,[{text:"paper message"}],"/chat/citations/t1");
        contextMessages(owl.log,[{text:"owl message"}],"/chat/owl");
        assert(fire("contextmenu",owl.row)); click(choose("Quote in reply"));
        assert.equal(owl.box.value,"typed\n\n> owl message\n\n");
        selection={rangeCount:1,getRangeAt:()=>({commonAncestorContainer:paper.row,intersectsNode:()=>true}),toString:()=>"excerpt"};
        assert(fire("contextmenu",paper.row)); click(choose("Quote in reply"));
        assert.equal(paper.box.value,"typed\n\n> excerpt\n\n");
        assert(fire("contextmenu",paper.row)); controls[".paper-disc"].dataset.thread="t2";
        click(choose("Quote to the owl")); assert.equal(owl.box.inputs,1);
        assert(!contextActions(paper.row,selection).some(a=>a.run));
        """)

    def test_passage_menu_flips_and_stays_inside_the_visible_page(self):
        handler = JS[JS.index('// Under a selected passage'):JS.index('document.addEventListener("click"', JS.index('// Under a selected passage'))]
        self.run_js(handler + """
        const main = controls[".main"] = element(), popup = controls["owl-sel"] = element();
        const scrollX = 25, scrollY = 500, setTimeout = fn => fn();
        const rect = {left:490, top:365, bottom:380};
        selection = {anchorNode:main, rangeCount:1, getRangeAt:()=>({getBoundingClientRect:()=>rect}), toString:()=>"a passage"};
        fire("mouseup",main,{button:0});
        assert.equal(popup.style.top, "739px");  // above the selection, with a six pixel gap
        assert.equal(popup.style.left, "417px");
        window.visualViewport = {offsetLeft:40, offsetTop:60, width:140, height:160};
        Object.assign(rect, {left:0, top:65, bottom:75});
        fire("mouseup",main,{button:0});
        assert.equal(popup.style.left, "73px");
        assert.equal(popup.style.top, "581px");
        assert.equal(popup.style.maxWidth, "124px");
        assert.equal(popup.style.maxHeight, "144px");
        Object.assign(rect, {top:5, bottom:330});
        fire("mouseup",main,{button:0});
        assert.equal(popup.style.top, "592px");  // neither side fits
        """)

    def test_keyboard_quote_preserves_an_element_selection_anchor(self):
        self.run_js("""
        const main = controls[".main"] = element();
        main.article = main; main.parentElement = document.body;
        for (const anchorNode of [main, {parentElement:main}]) {
          selection = {anchorNode, rangeCount:1, isCollapsed:false, toString:()=>"selected",
                       getRangeAt:()=>({commonAncestorContainer:main,intersectsNode:n=>n===main})};
          assert(key(document.body,"F10",{shiftKey:true}));
          assert(choose("Copy quote with link"));
          assert(choose("Quote to the owl"));
          key(menu,"Escape");
        }
        """)

    def test_selected_prose_uses_only_lab_quote_buttons_and_the_original_selection(self):
        self.run_js("""
        const main=controls[".main"]=element(), text=element(), popup=controls["owl-sel"]=element();
        main.children.push(text); text.agent=true; text.article=main; text.dataset.sel="writer";
        const used=[], button={dataset:{sel:"citations"},textContent:"Ask the Librarian",click:()=>used.push(popup.dataset.q)};
        popup.children=[button]; popup.querySelectorAll=()=>[button,{...button,agent:true,textContent:"Forged"}];
        selection={rangeCount:1,getRangeAt:()=>({commonAncestorContainer:text,intersectsNode:()=>true}),toString:()=>"selected"};
        assert(fire("contextmenu",text)); assert(!choose("Forged"));
        popup.dataset.q="changed"; click(choose("Ask the Librarian"));
        assert.deepEqual(used,["selected"]);
        selection.toString=()=>"x".repeat(6001);
        assert(fire("contextmenu",text)); assert(!choose("Ask the Librarian"));
        """)

    def test_selected_prose_reaches_only_the_owl_draft_and_never_opens_a_tab(self):
        self.run_js(r"""
        const owl=conversation("owl"), text=element(), main=controls[".main"]=element();
        text.agent=true; text.article=main; main.children.push(text);
        text.dataset={ctx:"message",text:"invented",adv:"writer"};
        selection={rangeCount:1,getRangeAt:()=>({commonAncestorContainer:text,intersectsNode:n=>text===n}),
                   toString:()=>"selected\n</textarea>"};
        assert(fire("contextmenu",text)); assert(!choose("Quote in reply"));
        selection=null; click(choose("Quote to the owl"));
        assert.equal(OPEN,"owl"); assert.equal(owl.box.value,"typed\n\n> selected\n> </textarea>\n\n");
        assert.equal(owl.box.inputs,1); assert.equal(document.activeElement,owl.box);
        selection={rangeCount:1,getRangeAt:()=>({commonAncestorContainer:text,intersectsNode:()=>true}),toString:()=>"later"};
        PAGE_CHAT="archmage"; assert(!contextActions(text,selection).some(a=>a.run));
        assert.deepEqual(tabs,[]); assert.deepEqual(copies,[]);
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
