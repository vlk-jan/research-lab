"""Tests that the list of background work (workItems in app.js) also shows a Hand or a rule run that never called work.py,
once, and not twice when it did.

    python3 -m unittest discover -s tests        (from the top of the app; needs node, no model is called)
"""
import json
import os
import shutil
import subprocess
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = shutil.which("node")
with open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8") as f:
    JS = f.read()
WORK = JS[JS.index("function workItems"):JS.index("// The cast as characters")]
ITEM = JS[JS.index("function item(w)"):JS.index("function workDetail")]


def live(running, agents=()):
    if not NODE:
        raise unittest.SkipTest("node is not installed: what app.js builds was not run")
    code = ("const machines = () => [], hms = s => 0, ago = t => 'x ago', CAST = {worker: {name: 'W'}};\n"
            f"const S = {{hosts: {{}}, agents: {json.dumps(list(agents))}, running: {json.dumps(running)}}};\n"
            + WORK + "\nconsole.log(JSON.stringify(workItems().live));")
    return json.loads(subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout)


JOB = {"kind": "job", "id": "j1", "who": "worker", "name": "Plot it", "state": "running", "since": 1.0e9}
RULE = {"kind": "rule", "id": "r1", "who": "worker", "state": "running"}


def drawn(running, agents=(), rules=(), **status):
    """The drawer's HTML, with a stand-in for the portraits only."""
    if not NODE:
        raise unittest.SkipTest("node is not installed: what app.js builds was not run")
    cast = {"main": dict(name="The Archmage", img="m"), "worker": dict(name="A Hand", img="w"), "librarian": dict(name="The Librarian", img="l", tier="advisor")}
    code = (f"const window = {{NB_CAST: {json.dumps(cast)}}}, LAB = {{}}, machines = () => [], pic = (s, w) => `<img ${{s}} ${{w}}>`, S = {{hosts: {{}}, rules: {json.dumps(list(rules))}, agents: {json.dumps(list(agents))}, running: {json.dumps(running)}}};\n"
            + "const " + JS[JS.index("esc = s =>"):JS.index("const bar =")] + JS[JS.index("const mins ="):].split("\n")[0] + "\nconst store = () => [], location = {search: ''};\n"
            + JS[JS.index("function workItems"):JS.index("let SAYING")] + JS[JS.index("const onSite"):JS.index("function say(w")] + JS[JS.index("const sentMark"):JS.index("// One way of judging")]
            + JS[JS.index("const FAMILY ="):].split("\n")[0]
            + f"\nObject.assign(S, {json.dumps(status)}); console.log(workDetail());")
    return subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout


KID = {"who": "worker", "sub": "hand", "task": "code", "name": "Fix <b>it</b>", "step": "Reading <i>b.py", "since": 1.0e9, "state": "running", "run": "w1"}
CHAT = {"kind": "chat", "id": "t1", "who": "main", "name": "answering in the chat", "state": "running", "step": "waiting", "children": [KID, dict(KID, name="Plot", run="w2")]}


class WorkDrawer(unittest.TestCase):
    def test_budget_and_provider_pauses(self):
        budget = dict(spent=8, limit=10, warn=True)
        page = drawn([], budget=budget, usage_pauses=dict(chatgpt=dict(reset_at=1800000000)))
        self.assertIn("$8.00 of $10.00 · Near daily budget", page)
        self.assertIn("ChatGPT · Usage limit reached. Retry after ", page)
        self.assertIn('data-pause-clear="chatgpt"', page)
        self.assertIn("New automatic runs paused", drawn([], budget=dict(budget, reached=True, spent=10)))
        self.assertIn("New automatic runs paused. The cost log &lt;x&gt; cannot be read.", drawn([], budget=dict(budget, reached=True, problem="The cost log <x> cannot be read.")))
        self.assertNotIn("Logged today", drawn([], budget=dict(limit=None)))

    def test_inspection_requires_a_live_run_with_a_valid_page(self):
        for run in (JOB, RULE, CHAT, dict(CHAT, kind="advisor", who="librarian", state="stopping")):
            out = drawn([dict(run, since=1000)])
            self.assertIn(f'href="/run/{run["id"]}"', out)
            self.assertIn(f'data-work-run="{run["id"]}"', out)
            self.assertIn('data-work-start="1000"', out)
            self.assertIn('<div data-agent', out)
        for run in (dict(JOB, id="../api/x"), dict(JOB, state="waiting", stop={"route": "/stop"}), dict(JOB, state="done")):
            self.assertNotIn("work-inspect", drawn([run]))
        self.assertNotIn("work-inspect", drawn([], [dict(name="Old", status="running", job="j1", inspect="j1")]))

    @unittest.skipUnless(NODE, "node is not installed")
    def test_inspection_pauses_and_shows_owner_refusal_as_text(self):
        code = """
const assert = require("node:assert/strict"), asked = [], timers = [];
let OPEN = "work";
const box = {addEventListener() {}}, summary = {}, ticks = [];
const sinceTick = root => ticks.push(root);
const art = {dataset:{workRun:"j1"}, isConnected:true, open:false,
             querySelector: s => s === "summary" ? summary : box};
const setTimeout = fn => timers.push(fn), logEnd = () => true;
const fetch = async url => {
  asked.push(url);
  return {json:async () => asked.length === 1 ? {live:true, log:null} : {error:"Owner only <b>"}};
};
""" + JS[JS.index("function watchRun("):JS.index("// A file enters")] + """
(async () => {
  watchRun(art, true);
  assert.equal(asked.length, 0);
  art.open = true; art.ontoggle(); art.resumeRun();
  await new Promise(setImmediate);
  assert.equal(asked.length, 1);
  assert.deepEqual(ticks, [box]);
  OPEN = null; await timers.shift()();
  assert.equal(asked.length, 1);
  OPEN = "work"; art.resumeRun(); await new Promise(setImmediate);
  assert.deepEqual(asked, ["/api/run/j1?at=", "/api/run/j1?at="]);
  assert.equal(box.textContent, "Owner only <b>");
  assert.equal(timers.length, 0);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run([NODE, "-e", code], check=True)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_head_only_changes_follow_the_end_but_leave_a_reader_alone(self):
        code = """
const assert = require("node:assert/strict"), timers = [];
const end = {top:0, scrollHeight:500, clientHeight:100, get scrollTop(){return this.top;},
             set scrollTop(y){this.top = Math.min(y, this.scrollHeight - this.clientHeight);}};
const box = {addEventListener(){}, contains:()=>false, querySelectorAll:()=>[], children:[]};
const status = {}, art = {isConnected:true, dataset:{run:"r1"}, querySelector:s=>s.includes("data-run-status") ? status : box};
const document = {scrollingElement:end, title:"A run", createElement:()=>({content:{children:[]}})};
const task = {}, own = selector => selector === "[data-run-task]" ? task : ({set innerHTML(value){end.scrollHeight += 120;}});
const sinceTick = () => {}, setTimeout = fn => timers.push(fn);
const replies = [{live:true, head:"running", request:"first", log:"", at:"a"}, null, {live:true, head:"stopping", request:"retry", log:null},
                 {live:false, head:"done", log:null}];
const fetch = async () => ({json:async () => replies.shift()});
""" + JS[JS.index("const logEnd ="):].splitlines()[0] + JS[JS.index("function watchRun("):JS.index("// A file enters")] + """
(async () => {
  watchRun(art, false); await new Promise(setImmediate);
  assert.equal(end.scrollTop, 0);
  assert.equal(task.textContent, "first");
  end.scrollTop = 100; await timers.shift()();
  assert.match(status.textContent, /Updates paused/);
  assert.equal(task.textContent, "first");
  await timers.shift()();
  assert.equal(status.textContent, "");
  assert.equal(task.textContent, "retry");
  assert.equal(end.scrollTop, 100);
  end.scrollTop = end.scrollHeight - end.clientHeight; await timers.shift()();
  assert.equal(end.scrollTop, end.scrollHeight - end.clientHeight);
  assert.equal(timers.length, 0);
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run([NODE, "-e", code], check=True)

    def test_hand_draft_shows_its_own_model_and_stop_route(self):
        turn = dict(kind="advisor", id="draft1", who="viewer", name="Hand draft · Figure",
                    state="running", hand=True, model="sonnet",
                    stop=dict(route="/api/advisor/viewer/stop", body=dict(thread="t", turn="draft1")))
        for agents in ([], [dict(who="viewer", turn="draft1", name="Chat", status="running")]):
            out = drawn([turn], agents)
            self.assertEqual(out.count("Claude · sonnet"), 1)
            self.assertEqual(out.count(">Hand draft · Figure</span>"), 1)
            self.assertIn("hand_white", out)
            self.assertIn("/api/advisor/viewer/stop", out)
            self.assertEqual(len(live([turn], agents)), 1)

    def test_a_review_shows_its_engine_model_and_effort_once(self):
        review = dict(RULE, engine="codex", family="metacentrum", model="meta-<x>", effort="high", name="Review")
        for agents in ([], [dict(who="worker", status="running", name="Review", rule_run="r1")]):
            out = drawn([review], agents)
            self.assertEqual(out.count("MetaCentrum through Codex · meta-&lt;x&gt; · effort high"), 1)
            self.assertNotIn("<x>", out)

    def test_lab_experiment_links_to_its_log(self):
        exp = dict(kind="experiment", id="trial-5", name="Run 5", state="running", log=True)
        self.assertIn('href="/run/exp/trial-5"', drawn([exp]))
        for row in (dict(exp, state="waiting"), dict(exp, log=False), dict(exp, id="../api/x")):
            self.assertNotIn("/run/exp/", drawn([row]))

    def test_helpers_are_drawn_once_under_their_parent(self):
        agents = [{"who": "worker", "run": "w1", "name": "Its own entry", "status": "running"}, {"who": "main", "name": "Archmage", "status": "running"}]
        out = drawn([CHAT, dict(CHAT, id="q", state="waiting", name="a later message", children=[])], agents)
        self.assertEqual(out.count('<ul class="kids">'), 1)
        kids = out[out.index('<ul class="kids">'):]
        self.assertEqual(kids.count("<li>"), 2)
        self.assertIn("Fix &lt;b&gt;it&lt;/b&gt;", kids); self.assertIn("Reading &lt;i&gt;b.py", kids); self.assertIn("hand_blue", kids)
        self.assertNotIn("Its own entry", out)
        self.assertNotIn("<button type=\"button\" class=\"face\"", kids)
        self.assertNotIn("Stop", kids)

    def test_a_turn_without_an_entry_is_listed_when_it_has_helpers(self):
        self.assertIn("Fix &lt;b&gt;", drawn([dict(CHAT, kind="advisor", who="librarian")]))

    def test_a_job_with_the_run_of_a_helper_stays_listed(self):
        out = drawn([CHAT, dict(JOB, step="its step")], [{"who": "worker", "job": "j1", "run": "w1", "name": "Plotting", "status": "running"}])
        self.assertIn("Plotting", out); self.assertIn("its step", out)

    def test_the_step_of_a_job_is_not_given_to_the_helper_it_sent(self):
        rows = live([dict(JOB, step="its step")], [{"who": "writer", "job": "j1", "name": "Writing", "status": "running"}, {"who": "worker", "job": "j1", "name": "Plotting", "status": "done"}])
        self.assertEqual([(r["name"], r.get("step")) for r in rows], [("Writing", None)])

    def test_a_job_stays_listed_beside_the_row_of_the_helper_it_sent(self):
        for kind, key, run in (("job", "job", JOB), ("rule", "rule_run", RULE)):
            rows = live([run], [{"who": "writer", key: run["id"], "name": "Writing", "status": "running"}])
            self.assertEqual([r["who"] for r in rows], ["writer", "worker"], kind)
            self.assertEqual(live([run], [{"who": "worker", key: run["id"], "name": "Its own", "status": "done"}]), [], kind)   # its own row has ended: not listed anew

    def test_the_current_step_joins_the_note_of_the_entry(self):
        out = drawn([dict(RULE, step="reading <b>a.md", children=[{"name": "make <b>plot"}])], [{"who": "worker", "rule_run": "r1", "name": "Check", "status": "running", "note": "my note"}])
        self.assertIn("my note", out); self.assertIn("reading &lt;b&gt;a.md", out); self.assertIn("In the background: make &lt;b&gt;plot", out)

    def test_a_running_job_that_never_called_work_py_is_listed(self):
        rows = live([JOB])
        self.assertEqual([(r["kind"], r["status"], r["name"]) for r in rows], [("agent", "running", "Plot it")])

    @unittest.skipUnless(NODE, "needs node")
    def test_stopping_work_stays_in_the_counter_until_it_ends(self):
        rows = live([dict(JOB, state="stopping")], [{"job":"j1", "status":"running", "name":"Plotting"}])
        code = ("const CAST = {worker:{name:'Hand'}}, bar = {setAttribute(k, v) { this[k] = v; }}, $ = () => bar, now = 1e9, slurms = () => [], S = {};\n"
                + f"const live = {json.dumps(rows)};\n"
                + JS[JS.index("  const ag = live.filter"):JS.index("// news on the Herald")]
                + "console.log(JSON.stringify(bar));")
        bar = json.loads(subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout)
        self.assertIn("<b>1</b>", bar["innerHTML"])
        self.assertEqual(bar["aria-label"], "Background work · 1")
        self.assertEqual(bar["title"], "Running: Hand: stopping Plotting")

    def test_a_job_with_a_work_entry_is_listed_once(self):
        rows = live([JOB], [{"job": "j1", "status": "running", "name": "Plotting", "kind": "agent"}])
        self.assertEqual([r["name"] for r in rows], ["Plotting"])

    def test_a_rule_run_is_listed_once_with_or_without_an_entry(self):
        self.assertEqual(len(live([RULE])), 1)
        self.assertEqual(len(live([RULE], [{"rule_run": "r1", "status": "running", "name": "n"}])), 1)

    def test_a_job_and_a_rule_run_lead_to_the_page_of_the_run(self):
        self.assertIn('href="/run/j1"', drawn([JOB])); self.assertIn('href="/run/r1"', drawn([RULE]))
        entry = {"who": "worker", "name": "n", "run": "w1"}
        self.assertIn('href="/run/j1"', drawn([], [dict(entry, job="j1", status="done")]))
        self.assertIn('href="/run/r1"', drawn([], [dict(entry, rule_run="r1", status="failed")]))
        finished = dict(entry, rule_run="r1", status="done")
        self.assertIn('href="/run/r1"', drawn([], [finished], [dict(id="r1", status="done")]))
        self.assertNotIn('href="/run/r1"', drawn([], [finished], [dict(id="r2", status="done")]))
        for w in (dict(entry, rule_run="r1", status="done"), dict(entry, job="../api/x", status="running"), dict(entry, status="running")):   # no queue record, no id of the Lab, no run
            self.assertNotIn('href="/run', drawn([], [w]))

    def test_a_turn_leads_to_its_page(self):
        main = {"who": "main", "name": "Archmage", "status": "running", "turn": "t0"}
        self.assertIn('href="/run/t1"', drawn([CHAT], [main]))
        self.assertIn('href="/run/t2"', drawn([dict(CHAT, id="t2", kind="advisor", who="librarian")]))
        self.assertIn('href="/run/t1"', drawn([CHAT]))   # his own entry is missing
        for r in ([], [dict(CHAT, id=None)], [dict(CHAT, id="../api/x")]):   # no process yet, or no id of the Lab
            self.assertNotIn('href="/run', drawn(r, [main]))

    def test_the_trace_of_a_reply_leads_to_all_its_steps(self):
        if not NODE:
            self.skipTest("node is not installed: what app.js builds was not run")
        code = ("const esc = s => String(s), traceSum = () => '', traceRow = () => '';\n" + JS[JS.index("const runPage"):].split("\n")[0] + "\n" + JS[JS.index("function traceHtml"):JS.index("function traceLive")]
                + "\nconsole.log(JSON.stringify([\"t1\", undefined, '\"><b>'].map(t => traceHtml([{}], 'k', false, null, t))));")
        one, *rest = json.loads(subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout)
        self.assertIn('<a href="/run/t1">all steps</a>', one)
        for h in rest:
            self.assertNotIn("all steps", h)

    def test_only_the_run_supplies_a_stop_and_it_is_escaped(self):
        action = dict(route="/api/archmage/stop", body=dict(turn='t1"><b>'))
        w = dict(who="main", name="Archmage", status="running", run_stop=action)
        self.assertNotIn("data-run-stop", drawn([], [w]))
        out = drawn([dict(CHAT, stop=action, children=[])], [w])
        self.assertEqual(out.count("data-run-stop"), 1)
        self.assertIn("/api/archmage/stop", out)
        self.assertIn("&lt;b&gt;", out)
        self.assertIn("stopping", drawn([dict(CHAT, state="stopping")], [w]))
        self.assertIn("data-run-stop", drawn([dict(JOB, state="waiting", stop=dict(route="/api/jobs/j0123456/stop", body={}))]))

        route = "/api/rules/012345abcdef/stop"
        self.assertIn(route, drawn([dict(RULE, state="waiting", stop=dict(route=route, body={}))]))

    def test_a_press_spanning_a_poll_never_stops_the_replacement_turn(self):
        if not NODE:
            self.skipTest("node is not installed")
        handler = JS[JS.index("function turnStop("):JS.index("function archLog(")]
        code = """
const assert = require("node:assert/strict"), posts = [], buttons = {}, $ = id => buttons[id];
function button(id) {
  return {dataset:{}, isConnected:true, cloneNode: () => button(id), addEventListener(_, fn) { this.click = fn; },
          replaceWith(b) { this.isConnected = false; buttons[id] = b; }};
}
const archPost = (url, body) => posts.push([url,body]);
const advPost = (id, act, body) => { posts.push([id,act,body]); return {ok:true}; };
const advHere = () => true, advLoad = () => {};
""" + handler + """
(async () => {
  for (const id of [null, "writer"]) {
    const key = id ? "adv-stop" : "arch-stop";
    buttons[key] = button(key);
    turnStop("first", id, "thread1");
    const pressed = buttons[key], n = posts.length;
    turnStop("first", id, "thread1");
    assert.equal(buttons[key], pressed);
    turnStop("next", id, "thread1");
    assert.notEqual(buttons[key], pressed);
    await pressed.click();
    assert.equal(posts.length, n);
    await buttons[key].click();
    assert.deepEqual(posts[n], id ? ["writer","stop",{thread:"thread1",turn:"next"}] : ["/api/archmage/stop",{turn:"next"}]);
    turnStop("", id, "thread1");
    assert.ok(buttons[key].hidden);
  }
})();
"""
        subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True)

    def test_stop_needs_two_clicks_on_the_same_button(self):
        if not NODE:
            self.skipTest("node is not installed")
        handler = JS[JS.index("// The work drawer and /run"):JS.index("const advHere")]
        code = """
const posts = [], document = {addEventListener: (_, fn) => document.click = fn};
const mine = b => !b.agent, OPEN = null, setTimeout = () => {};
const advPost = (...args) => { posts.push(args); return {ok:true}; };
const archPost = (...args) => { posts.push(args); return {ok:true}; };
const button = (turn, agent=false, route="/api/advisor/writer/stop") => ({agent, dataset:{runStop:JSON.stringify({route,body:{turn,thread:"tw"}})}});
const press = b => document.click({target:{closest: () => b}});
""" + handler + """
(async () => {
  for (const b of [button("forged",true), button("invalid",false,"/api/commit")]) { await press(b); await press(b); }
  const first = button("old"), second = button("new");
  await press(first); await press(second);
  if (posts.length || !second.textContent.includes("again")) throw new Error("premature stop");
  await press(second); await press(second);
  const review = button("review", false, "/api/rules/012345abcdef/stop");
  await press(review); await press(review);
  console.log(JSON.stringify(posts));
})();
"""
        result = subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), [["writer", "stop", dict(turn="new", thread="tw")],
                                                     ["/api/rules/012345abcdef/stop", dict(turn="review", thread="tw"), "ok"]])

    @unittest.skipUnless(NODE, "needs node")
    def test_resume_now_sends_the_family_of_its_pause_once(self):
        code = """
const assert = require("node:assert/strict"), posts = [], document = {addEventListener: (_, fn) => document.click = fn};
const mine = b => !b.agent, OPEN = null;
let works = false;
const archPost = async (...args) => { posts.push(args); return works ? {ok:true} : null; };
""" + JS[JS.index("// A usage pause recorded"):JS.index("// The work drawer and /run")] + """
(async () => {
  const button = agent => ({agent, dataset:{pauseClear:"claude"}}), press = b => document.click({target:{closest: () => b}});
  await press(button(true));
  assert.equal(posts.length, 0);
  const b = button(false);
  await press(b); assert.equal(b.disabled, false);
  works = true;
  await press(b); await press(b);
  assert.deepEqual(posts, Array(2).fill(["/api/usage-pause/clear", {family:"claude"}, "ok"]));
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
        subprocess.run([NODE, "-e", code], check=True)

    def test_other_states_and_kinds_are_not_added(self):
        rows = [dict(JOB, state="waiting")] + [dict(JOB, kind=k) for k in ("chat", "experiment", "voice", "work")]
        self.assertEqual(live(rows), [])

    def test_an_older_server_without_the_list(self):
        self.assertEqual(live(None), [])
        self.assertEqual(live([]), [])

    def test_a_name_stays_data_and_item_escapes_it(self):
        self.assertEqual(live([dict(JOB, name="<b>x</b>")])[0]["name"], "<b>x</b>")
        self.assertIn("esc(w.name)", ITEM)


if __name__ == "__main__":
    unittest.main()
