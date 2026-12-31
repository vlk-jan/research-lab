"""Navigation metadata and the live panel handlers, using only synthetic rows."""
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]


def fixture():
    sys.path[:0] = [str(APP / "app"), str(APP / "tools")]
    import server as sv
    import library

    pages = Path(sv.PAGES)
    for folder in ("library/a", "library/b", "findings", "log"):
        (pages / folder).mkdir(parents=True, exist_ok=True)
    (pages / "log/2026-01-03.md").write_text("# Diary")
    (pages / "library/index.md").write_text('### A & "B"\n[One](one.md "title") [One](library/one.md) [A](a/)\n'
                                            '### Two\n[One](../library/one.md?q=1#s) [B](b/index.md)')
    (pages / "library/one.md").write_text("# Author 2023: One\n## Citation\nA, \"One <title>.\"\n## How it was read\n- 1.2.2024: Read the full text via web-fetch\n"
                                         "## Which of our pages cite it\n[Paper](../papers/a.md) [Line](/line/q)")
    (pages / "library/two.md").write_text("# Two\n## How it was read\nNot the full text\n## Which of our pages cite it\n/line/missing")
    (pages / "library/three.md").write_text("# Three\n## How it was read\nThe full text summary")
    readings = [("**Read (abstract only)**", "Abstract only"), ("Full PDF", "Full text"),
                ("Summary of a web fetch", "Fetch summary"), ("Fetch summary", "Fetch summary"),
                ("The full text was not read", "Unknown"), ("Full PDF or abstract only", "Unknown")]
    for i, (description, _) in enumerate(readings):
        text = "\n".join(f"## {title}\n{description if title == 'How it was read' else 'Text'}" for title in library.SECTIONS)
        (pages / f"library/tale2024-note{i}.md").write_text(text)
    warnings = [w for w in library.problems() if "How it was read" in w and "tale2024" in w]
    assert [w.split(":")[0] for w in warnings] == [f"library/tale2024-note{i}.md" for i, (_, level) in enumerate(readings) if level == "Unknown"]
    (pages / "library/a/index.md").write_text("## How it was read\nAbstract only or full text\n## Which of our pages cite it\n- None yet.")
    (pages / "library/b/index.md").write_text("## How it was read\nThe abstract only\n## Which of our pages cite it\nNone of our pages cite it yet.")
    (pages / "findings/result.md").write_text("# Result\n```finding\nshort: Result\nlevel: tentative\n```\n")
    (pages / "findings/new.md").write_text("# New\n```finding\nshort: New\nlevel: established\n```\n"
                                           "## What it rests on\n```rests\n2026-01-03-a | text\n```\n")
    refs = ["/finding/new", "experiments/2026-01-03-a/index.md.", "experiments/2026-01-03-a/",
            f"{sv.LABREL}/pages/experiments/2026-01-03-a", '[Run](<../experiments/2026-01-03-a/index.md> "run")',
            "[Question](</line/q#results>)", "[Result](<../findings/%72esult.md>)"]
    for i, link in enumerate(refs):
        (pages / f"library/ref{i}.md").write_text(f"## Which of our pages cite it\n{link}")
    (pages / "library/angled.md").write_text("## Which of our pages cite it\n[Paper](</paper/method>) [External](<https://example.org/line/q>)")
    lines = [dict(id="q", title="Question", state="closed", findings="findings/result.md"),
             dict(id="p", title="Proposal", state="proposed")]
    e = dict(url="/experiments/2026-01-03-a/index.md", title="Run", date="2026-01-03", line="q", also="p",
             state="problems", partial="Some data missing", older=False, repeats=None, launched=0, scored=1, scored_today=False, changed=17, edited=42, problem_t=0)
    with (patch.object(sv.lines, "load", return_value={"lines": lines}), patch.object(sv, "inv_wait_n", return_value=0),
          patch.object(sv, "inv_read", side_effect=lambda q: {"main_q": "Question", "sec": lambda _: "**Concluded.**"} if q == "q" else None),
          patch.object(sv, "read_plain", wraps=sv.read_plain) as reads,
          patch.object(sv.findings_web, "conf_load", return_value={}) as conf):
        panel = sv.nav_html("/", {"2026-01-03-a": e})
        assert sum(Path(c.args[0]) == pages / "library/one.md" for c in reads.call_args_list) == 1
        conf.assert_called_once()
    assert 'href="/log/2026-01-03.md"' in panel and 'data-ch="17"' in panel

    def data(url):
        row = re.search(r'href="' + re.escape(url) + r'"[^>]*data-facets="([^"]+)"', panel)
        return json.loads(html.unescape(row[1]))
    assert 'data-citation="A, &quot;One &lt;title&gt;.&quot;"' in panel
    one = data("/library/one.md")
    assert one["topic"] == ['A & "B"', "Two"] and one["use"] == ["Paper", "Investigation"]
    assert one["year"] == "2023" and one["depth"] == "Full text"
    two = data("/library/two.md")
    assert two["depth"] == "Unknown" and two["use"] == ["Unknown"] and not two["topic"]
    for i, (_, level) in enumerate(readings):
        assert data(f"/library/tale2024-note{i}.md")["depth"] == level, i
    assert data("/library/three.md")["depth"] == "Unknown"
    assert data("/finding/result") == dict(state="Unconfirmed", line=["q"])
    assert data("/finding/new") == dict(state="Unconfirmed", line=["q", "p"])
    a, b = data("/library/a/index.md"), data("/library/b/index.md")
    assert a["depth"] == "Unknown" and b["depth"] == "Abstract only"
    assert a["topic"] == ['A & "B"'] and b["topic"] == ["Two"]
    assert a["use"] == b["use"] == ["Not cited"]
    for i in range(len(refs)):
        assert data(f"/library/ref{i}.md")["use"] == ["Investigation"], i
    assert data("/library/angled.md")["use"] == ["Paper"]
    assert data(e["url"]) == dict(state="problems", partial=True, line=["q", "p"], changed=42)
    assert data("/line/q")["filed"] == "Closed" and data("/line/p")["filed"] == "Suggested"
    assert data("/line/q")["state"] == "Concluded" and data("/line/p")["state"] == "Suggested"
    assert "data-move-from" not in panel
    with patch.object(sv.lines, "load", return_value={"lines": [dict(x, state="open") for x in lines]}), patch.object(sv, "inv_wait_n", return_value=0):
        assert 'data-move-from="q"' in sv.nav_html("/", {"2026-01-03-a": e})
        assert "data-move-from" not in sv.nav_html("/", {"2026-01-03-a": dict(e, line=None, pline="q")})
    with patch.object(sv.findings_web, "confirmed", return_value=("yes", {})):
        panel = sv.nav_html("/", {})
        assert data("/finding/result")["state"] == "Confirmed"


class Navigation(unittest.TestCase):
    def test_metadata(self):
        with tempfile.TemporaryDirectory() as lab:
            subprocess.run([sys.executable, __file__], env=dict(os.environ, LAB_DIR=lab, XDG_STATE_HOME=lab), check=True)

    @unittest.skipUnless(shutil.which("node"), "node is needed for the navigation handlers")
    def test_panel_popups_follow_the_button_and_stay_in_view(self):
        js = (APP / "app/assets/app.js").read_text()
        handlers = js[js.index("function anchorPanel("):js.index("function navOptions(")]
        subprocess.run(["node", "-e", handlers + """
const assert = require("node:assert/strict"), innerWidth = 390, innerHeight = 600;
function addEventListener() {}
let sidePopup;
const box = {style:{}, scrollHeight:310, offsetHeight:310, offsetWidth:300, matches:()=>true,
  hidePopover(){ this.hidden=true; }};
const rect = {right:215,width:24,top:100,bottom:124};
anchorPanel(box, {getBoundingClientRect:()=>rect});
assert.equal(box.style.top,"130px"); assert.equal(box.style.left,"8px");
Object.assign(rect,{top:540,bottom:564,right:388});
positionPanel();
assert.equal(box.style.top,"224px"); assert.equal(box.style.left,"82px");
rect.width=0; positionPanel(); assert(box.hidden);
box.matches=()=>false; anchorPanel(box,null); assert(!sidePopup);
"""], check=True)

    @unittest.skipUnless(shutil.which("node"), "node is needed for the navigation handlers")
    def test_controls(self):
        js = (APP / "app/assets/app.js").read_text()
        handlers = js[js.index("function navOptions("):js.index("if (SIDE) {\n  // opening a page")]
        handlers += js[js.index("function navFilter("):js.index("// ---- the page of a line")]
        subprocess.run(["node", "-e", handlers + """
const assert = require("node:assert/strict"), store = {}, objGet = k => store[k] || {}, objPut = (k,v) => store[k] = v;
let FILTER_WAS = null, bar, button;
const LAB = {projectId:"one"}, marker = {title:"Experiments", setAttribute(){}, toggleAttribute(k,v){this.active=v;}};
const query = {value:""}, $ = id => id === "nav-q" ? query : marker;
let onSeen, markRead;
function addEventListener(event, fn) { if (event === "storage") onSeen = fn; }
function navMarks() { markRead?.(); }
function Option(text, value) { this.value = value; }
const document = {createElement: tag => ({tag, children: [], append(...xs){ this.children.push(...xs); },
  setAttribute(){}, addEventListener(k,fn){ this[k] = fn; }, add(o){ this.value ??= o.value; this.children.push(o); }})};
function panel(sec, fields) {
  const parent = {items: [], append(a){ this.items.push(a); }};
  const rows = fields.map(f => ({dataset:{facets: JSON.stringify(f), ch:f.ch, t:"same title"}, parentElement:parent,
    toggleAttribute(k,v){this.out=v;}, querySelector(){return {hidden: !f.unread};}, closest(){return null;},
    hasAttribute(){return this.out;}, setAttribute(){this.hide=true;}, removeAttribute(){this.hide=false;}}));
  const badge = {}, title = {textContent:"3.1.2026",dataset:{t:"3.1.2026 diary"}};
  const summary = {title:"3.1.2026",querySelector:sel=>sel===".cnt"?badge:title};
  const day = {open:false,dataset:{k:"day:2026-01-03"},toggleAttribute(k,v){this[k]=v;},
    setAttribute(k){this[k]=true;},removeAttribute(k){this[k]=false;},
    querySelector:sel=>sel==="summary"?summary:sel==="summary .t"?title:rows.find(r=>!r.hide),
    querySelectorAll:sel=>sel.includes("data-out")?rows.filter(r=>!r.out):rows};
  const section = {dataset:{sec},items:[],append:parent.append,querySelector:sel=>sel===".gh"?{after(b,empty){bar=b;section.empty=empty;},append(b){button=b;}}:rows.find(r=>!r.hide&&!r.out),
    toggleAttribute(k,v){this[k]=v;},hasAttribute(k){return this[k];},setAttribute(k){this[k]=true;},removeAttribute(k){this[k]=false;},
    querySelectorAll:sel=>sel.startsWith("a") ? rows : sec==="experiments"?[day]:[]};
  navOptions(section, [["q","Question"]]);
  return {rows, section, parent, day, badge};
}
const field = name => bar.children.find(c=>c.name===name);
function set(name,v) { const f=field(name); assert(f.children.some(o=>o.value===v)); f.value=v; bar.change(); }
const ex = [{state:"failed",line:[],ch:10,changed:88},{state:"running",line:["q"],ch:42}];
const {rows,section,parent,day,badge} = panel("experiments",ex);
assert.equal(bar.id, "nav-filters-experiments");
assert.equal(button.title, "Filter and sort experiments");
set("line","q"); set("state","flight");
assert.match(button.title, /2 active/);
assert(day.open && marker.active); assert.equal(badge.textContent,1);
set("state","ready"); assert(rows.every(r=>r.out));
assert.equal(section.empty.hidden, false);
assert.match(section.empty.textContent, /No experiments match/);
set("state","running"); assert(section.empty.hidden); set("sort","changed");
assert(rows[0].out && !rows[1].out); assert.deepEqual(section.items,[rows[0],rows[1],day]);
assert(!day["data-out"] && day["data-flat"]);
assert(!store["nb-filter-experiments"] && store["nb-filter:one:experiments"]);
const showCommands = () => false, findAll = () => {}, searchText = s => s;
const now = {...rows[1],closest:()=>true};
const full = {querySelectorAll:sel=>sel.startsWith("details") ? [day] : sel===".ng"?[section]:sel==="[data-hide]"?[...rows,day,section,now]:sel===".r"?[...rows,now]:[]};
const SIDE = {querySelector:()=>full, classList:{toggle(){}}};
navFilter("same"); assert(day.open && rows[0].hide && !rows[1].hide && now.hide);
navFilter("2026-01-03"); assert(!rows[1].hide && rows[0].hide);
navFilter("diary"); assert(!day["data-hide"]);
navFilter("missing"); assert(!section["data-hide"]);
query.value="same"; bar.children.at(-1).click();
assert(!rows[0].hide && !rows[0].out && now.hide && !marker.active);
assert.deepEqual(parent.items.slice(-2),rows);
navFilter(""); assert(!day.open && !rows[0].hide && !rows[0].out);
set("state","failed");
assert(panel("experiments",ex).rows[1].out);
LAB.projectId="two"; assert(!panel("experiments",ex).rows[1].out);
const results = panel("experiments", [{state:"problems",partial:true,line:["q"]}, {state:"problems",line:[]}, {state:"audited",partial:true,line:[]}]);
set("partial","partial"); assert(results.day.open);
assert.deepEqual(results.rows.map(r=>r.out),[false,true,false]);
set("state","problems");
assert.deepEqual(results.rows.map(r=>r.out),[false,true,true]);
bar.children.at(-1).click();
assert(!results.day.open && results.rows.every(r=>!r.out));
const notes = panel("library",[{topic:["A","B"],use:["Paper"],depth:"Full text",year:2001},
  {topic:[],use:["Unknown"],depth:"Fetch summary",year:2026}]);
set("depth","Fetch summary"); assert(notes.rows[0].out && !notes.rows[1].out); set("depth","");
set("topic","=B"); set("use","Paper"); set("sort","year");
assert(!notes.rows[0].out && notes.rows[1].out); assert.equal(notes.section.items[0],notes.rows[1]);
const first = {line:[],state:"Confirmed",unread:true};
const findings = panel("findings",[first,{line:[],state:"Confirmed"}]);
set("unread","Unread"); assert(!findings.rows[0].out && findings.rows[1].out);
const saved = store["nb-filter:two:findings"];
markRead = () => { first.unread = false; };
onSeen({key:"nb-shortcuts"}); assert(first.unread);
onSeen({key:"nb-seen"});
assert(findings.rows.every(r=>r.out));
assert.equal(bar.children.at(-2).textContent,"No matches");
assert.equal(findings.section.empty.hidden, false);
assert.equal(field("unread").value,"Unread");
assert.equal(store["nb-filter:two:findings"], saved);
set("unread",""); assert(findings.rows.every(r=>!r.out));
assert(findings.section.empty.hidden);
const questions = panel("questions",[{state:"Suggested"},{state:"Concluded",filed:"Closed"},{state:"Concluded"},{state:"Suggested",filed:"Suggested"}]);
set("state","Suggested"); assert.deepEqual(questions.rows.map(r=>r.out),[false,true,true,false]);
set("state","Closed"); assert.deepEqual(questions.rows.map(r=>r.out),[true,false,true,true]);
set("state","Concluded"); assert.deepEqual(questions.rows.map(r=>r.out),[true,false,false,true]);
set("state","Open"); assert(questions.rows.every(r=>r.out));
const restored = panel("questions",[{state:"Closed"}]);
assert.equal(restored.section.empty.hidden,false);
assert.match(restored.section.empty.textContent, /No investigations match/);
bar.children.at(-1).click(); assert(restored.section.empty.hidden);
assert.equal(panel("now",[]).section.empty, undefined);
"""], check=True)


if __name__ == "__main__":
    fixture()
