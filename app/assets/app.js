// Bar status (machine dots, background work), the side drawer, the chats, search key. Runs on every page.
// The owner's session (app/owner.py): the address `lab serve` printed leads to /#owner=<secret>. The page's first script
// (server.shell) keeps it in this browser and takes it out of the address bar; every POST carries it, so the owner's buttons work, as do requests for run details and the Writer’s proposal buttons.
// Page content an agent wrote (the server puts it in a box marked data-agent, a <div class="prose" data-agent>) may carry the class of one
// of the owner's controls (app/scrub.py keeps no button, form or label of it and renames an id the Lab uses); whatever it holds, a press or a key that went into it sends no POST. Decided anew by every event that can start an action, from
// its own target, so a press of one of the Lab's controls (also a click without a press, as a screen reader sends it) is never refused for an
// earlier one; a click inside agent content also counts for what it sets off in the same moment (the click a <label> passes to its control).
// A handler that waits for something before its POST takes the verdict of its own event first (pressed()) and passes it as the option
// agent, so a later click elsewhere neither refuses nor lets through its request; agent content runs no script, so it cannot set that option.
const pressed = (() => {
  const f = window.fetch.bind(window), inAgent = x => !!(x && x.closest && x.closest("[data-agent]"));
  let agent = false, led = false;
  ["pointerdown", "click", "keydown", "submit", "change", "input", "blur", "focusout"].forEach(t => document.addEventListener(t, e => {
    const a = inAgent(e.target) || inAgent(e.submitter); agent = a || led;
    if (a && t === "click" && !led) { led = true; setTimeout(() => { led = false; }); } }, true));
  window.fetch = (u, o) => { if ((o && o.agent !== undefined ? o.agent : agent) && o && /^post$/i.test(o.method || "")) return Promise.resolve(new Response(JSON.stringify({error: "Not sent: the click came from text an agent wrote on this page, not from one of the Lab's own buttons."}), {status: 403, headers: {"Content-Type": "application/json"}}));
    let k = typeof window.LAB_OWNER === "string" ? window.LAB_OWNER : null; if (!k) try { k = localStorage.getItem("lab-owner"); } catch (e) {}
    return f(u, k && (o && /^post$/i.test(o.method || "") || u === "/api/commit/builder" || /^\/api\/run\//.test(u) || /^\/api\/advisor\/(?:writer|viewer|referee|editor|audit|maintainability)\/thread\/[a-z0-9]+$/.test(u)) ? Object.assign({}, o, {headers: Object.assign({}, o && o.headers, {"X-Lab-Owner": k})}) : o); };
  return () => agent;   // the verdict of the event being handled now
})();
// The Lab's own controls, never an element of agent-written content that repeats their id or class.
const mine = x => !x.closest("[data-agent]"), all = sel => [...document.querySelectorAll(sel)].filter(mine), own = sel => all(sel)[0] || null;
// Upgrade path for browsers with a persisted localStorage session that predates the HttpOnly lab_owner cookie:
// if a page has an owner button with an empty one-time token, ask the server once to set the cookie and reload.
(() => {
  let k = typeof window.LAB_OWNER === "string" ? window.LAB_OWNER : null;
  if (!k) try { k = localStorage.getItem("lab-owner"); } catch (e) {}
  if (!k || !own('[data-token=""], [data-once=""], [data-point-token=""]')) return;
  const mark = location.pathname + location.search + ":" + k.slice(0, 8);
  try { if (sessionStorage.getItem("nb-owner-cookie-sync") === mark) return; sessionStorage.setItem("nb-owner-cookie-sync", mark); } catch (e) {}
  fetch("/api/owner/cookie", {method: "POST", agent: false, headers: {"Content-Type": "application/json"}, body: "{}"})
    .then(r => r.ok && location.reload()).catch(() => {});
})();
const $ = id => { const x = document.getElementById(id); return x && !mine(x) ? own("#" + CSS.escape(id)) : x; }, esc = s => String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
// Stored prose in a short line (a note, a reason): escaped, with `code`, **bold** and *italics* shown as the chat shows them; ISO dates as 28.11.2026 outside code and paths.
const euText = s => s.replace(/(^|[^\w/.\\-])(\d{4})-(\d\d)-(\d\d)(?![\w/\\-]|\.\w)/g, (m, a, y, mo, d) => `${a}${+d}.${+mo}.${y}`);
const mdi = s => String(s == null ? "" : s).split(/(`[^`\n]+`)/).map((p, i) => i % 2 ? `<code>${esc(p.slice(1, -1))}</code>`
  : esc(euText(p)).replace(/\*\*(?=\S)(.+?)(?<=\S)\*\*/g, "<b>$1</b>").replace(/(^|[^\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])/g, "$1<i>$2</i>").replace(/\*\*/g, "")).join("");
// A note the Lab cut at 200 characters before 30.11.2026 ends mid-word: show that it goes on.
const noteOf = n => n.length >= 200 && !/[.!?…]$/.test(n) ? n.replace(/\s+\S*$/, "") + " …" : n;
// Dates as a person reads them (tools/dates.py): 28.11.2026, or 28.11. without the year; with a time 28.11.2026, 15:27.
const euDate = (d, year = true) => `${d.getDate()}.${d.getMonth() + 1}.${year ? d.getFullYear() : ""}`;
const euWhen = (d, year = true) => euDate(d, year) + ", " + d.toTimeString().slice(0, 5);
const ago = t => { const s = Math.max(0, Date.now() / 1000 - t); return s < 90 ? Math.round(s) + " s ago" : s < 5400 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago"; };
const bar = (f, cls) => `<span class="meter"><i class="${cls || ""}" style="width:${Math.min(100, Math.max(0, f * 100)).toFixed(0)}%"></i></span>`;
const WORDS = {free: "free", mine: "my work", other: "others", down: "not reachable", unknown: "not checked yet"};
let S = null, OPEN = null;
// The project: its name, its machines (from lab.json) and the sizes each portrait exists in. Put into the page by the server.
const LAB = window.NB_LAB && Object.getPrototypeOf(window.NB_LAB) === Object.prototype && Array.isArray(window.NB_LAB.machines) ? window.NB_LAB : {machines: [], portraits: {}};   // never an element whose id stands in for a missing global
const machines = () => (S && S.machines) || LAB.machines || [];
const mKey = n => "m:" + n, mOf = key => machines().find(m => mKey(m.name) === key);
const slurms = () => machines().filter(m => m.kind === "slurm" && S.hosts[m.name] && S.hosts[m.name].ok);
// One portrait as an <img>: the smallest file that is large enough for px, and the next one for a dense screen.
function pic(name, px, attrs) {
  const stem = String(name).replace(/\.[a-z]+$/, ""), z = (LAB.portraits || {})[stem], rest = ` width="${px}" height="${px}" ${attrs || 'alt=""'}>`;
  if (!z || !z.length) return `<img src="/assets/cast/${esc(name)}"` + rest;
  const pick = w => z.find(v => v >= w) || z[z.length - 1], a = pick(px), b = pick(2 * px), url = v => `/assets/cast/${esc(stem)}-${v}.webp`;
  return `<img src="${url(a)}"${b !== a ? ` srcset="${url(a)} 1x, ${url(b)} 2x"` : ""}` + rest;
}

// Keys: "/" and "f" the search of the left panel, "[" the left panel, "]" the chat, "\\" both (reading), Alt+W the size of the drawer (narrow, half, full), Escape: from full back to the size before, else the drawer closes.
const marks = $("mk-key");
// Global navigation only. Browser commands, text editing and the palette's own keys are never rebound.
const SHORTCUTS = {
  search: ["Search pages", "f"], alternate: ["Alternate search", "/"], commands: ["Open commands", ""],
  side: ["Toggle left panel", "["], chat: ["Toggle chat", "]"], reading: ["Toggle reading mode", "\\"], size: ["Cycle drawer size", "Alt+W"]
};
const KEY_OPTIONS = ["", ..."abcdefghijklmnopqrstuvwxyz0123456789/[]\\", "Alt+W"];
const KEY_DEFAULTS = Object.fromEntries(Object.entries(SHORTCUTS).map(([id, entry]) => [id, entry[1]]));
function readShortcuts() {
  try {
    const saved = JSON.parse(localStorage.getItem("nb-shortcuts")), used = new Set();
    if (saved && Object.keys(KEY_DEFAULTS).every(id => {
      const key = saved[id];
      if (!KEY_OPTIONS.includes(key) || key && used.has(key)) return false;
      used.add(key);
      return true;
    })) return Object.fromEntries(Object.keys(KEY_DEFAULTS).map(id => [id, saved[id]]));
  } catch (e) {}
  return {...KEY_DEFAULTS};
}
let shortcuts = readShortcuts();
function shortcutAction(e) {
  if (e.ctrlKey || e.metaKey || e.repeat || e.getModifierState?.("AltGraph")) return;
  const key = e.altKey ? (!e.shiftKey && (e.code === "KeyW" || e.key === "w" || e.key === "W") ? "Alt+W" : "") : e.key;
  return key && Object.keys(shortcuts).find(id => shortcuts[id] === key);
}
function shortcutTitle(el, title, ...ids) {
  const keys = ids.map(id => shortcuts[id]).filter(Boolean);
  el.title = title + (keys.length ? " (" + keys.join(" or ") + ")" : "");
  if (keys.length) el.setAttribute("aria-keyshortcuts", keys.join(" "));
  else el.removeAttribute("aria-keyshortcuts");
}
function shortcutHints() {
  sideMarks(); applySize();
  const field = $("nav-q"), label = field?.closest(".flt"), hint = label?.querySelector("kbd");
  if (label && hint) {
    shortcutTitle(field, "Search page titles", "search", "alternate");
    field.title += ". Enter searches inside all pages. Type > for commands or >> to search for a leading >.";
    if (shortcuts.commands) field.title += " Open commands directly with " + shortcuts.commands + " outside text fields.";
    label.title = field.title;
    hint.textContent = shortcuts.search || shortcuts.alternate;
    hint.hidden = !hint.textContent;
  }
  const button = own("[data-strip=nav-q]");
  if (button) shortcutTitle(button, "Search pages", "search", "alternate");
}
function changeShortcuts(id, key) {
  const next = id ? {...shortcuts, [id]: key} : {...KEY_DEFAULTS};
  const conflict = key && Object.keys(shortcuts).find(k => k !== id && shortcuts[k] === key);
  if (conflict) return key + " is assigned to “" + SHORTCUTS[conflict][0] + "”. Change that shortcut first.";
  if (id && (!Object.hasOwn(SHORTCUTS, id) || !KEY_OPTIONS.includes(key))) return "Choose a listed key.";
  try {
    if (id) localStorage.setItem("nb-shortcuts", JSON.stringify(next));
    else localStorage.removeItem("nb-shortcuts");
  } catch (e) { return "This browser could not save the shortcut. Its previous value is still active."; }
  shortcuts = next;
  shortcutHints();
  return "";
}
function shortcutControls() {
  const box = $("prefs-shortcuts");
  if (!box) return;
  const keys = box.querySelector("[data-keys]"), note = box.querySelector("[role=status]");
  if (keys.childElementCount) {
    for (const select of keys.querySelectorAll("select")) select.value = shortcuts[select.dataset.binding];
    return;
  }
  for (const [id, [label, original]] of Object.entries(SHORTCUTS)) {
    const row = document.createElement("div"), name = document.createElement("label");
    const select = document.createElement("select"), reset = document.createElement("button");
    name.textContent = label;
    select.dataset.binding = id;
    for (const key of KEY_OPTIONS) select.add(new Option(key || "Off", key));
    select.value = shortcuts[id];
    select.setAttribute("aria-label", label);
    name.append(select);
    reset.type = "button"; reset.className = "quiet"; reset.textContent = "Reset";
    reset.setAttribute("aria-label", "Reset " + label);
    const set = key => {
      note.textContent = changeShortcuts(id, key) || label + " saved.";
      select.value = shortcuts[id];
    };
    select.onchange = () => set(select.value);
    reset.onclick = () => set(original);
    row.append(name, reset); keys.append(row);
  }
  box.querySelector("[data-reset-keys]").onclick = () => {
    note.textContent = changeShortcuts() || "Default shortcuts restored.";
    shortcutControls();
  };
}
addEventListener("storage", e => {
  if (e.key === "nb-shortcuts" || e.key === null) {
    shortcuts = readShortcuts(); shortcutHints(); shortcutControls();
  }
});
let sidePopup;
for (const panel of [marks, $("page-key")]) {
  if (panel) panel.addEventListener("toggle", () => anchorPanel(panel, own(`[popovertarget="${panel.id}"]`)));
}
const workKey = $("work-key");
if (workKey) workKey.addEventListener("toggle", () => {
  if (workKey.open) workKey.querySelector("ul").innerHTML = barMarkRows();
});
addEventListener("keydown", e => {
  if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
  const popup = sidePopup || $("bar-mt")?.getAttribute("aria-expanded") === "true";
  if (e.key === "Escape" && popup) return;   // close only the menu
  const editing = el => el && (/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable);
  const action = !popup && !editing(e.target) && !editing(document.activeElement) && shortcutAction(e);
  if ((action === "search" || action === "alternate" || action === "commands") && $("nav-q")) {
    e.preventDefault(); openFind();
    if (action === "commands" && $("nav-commands")?.hidden !== false) {
      PREVIOUS_QUERY = $("nav-q").value;
      $("nav-q").value = ">"; navFilter(">");
    }
    return;
  }
  if (action === "size" && OPEN && !PAGE_CHAT) { e.preventDefault(); stepSize(); return; }
  if (document.activeElement === $("nav-q") && commandKey(e)) return;
  if (e.key === "Enter" && document.activeElement === $("nav-q") && $("nav-q").value.trim()) { e.preventDefault(); location.href = "/search?q=" + encodeURIComponent(searchText($("nav-q").value).trim()); }
  if (action === "side") { e.preventDefault(); toggleSide(); return; }
  if (action === "chat" && !PAGE_CHAT) { e.preventDefault(); showChat(!OPEN); return; }
  if (action === "reading" && !PAGE_CHAT) { e.preventDefault(); reading(); return; }
  if (e.key === "Escape" && OPEN && !PAGE_CHAT) { if (sizeOf(OPEN) === "full") setSize(OPEN, PREV_SIZE.all && PREV_SIZE.all !== "full" ? PREV_SIZE.all : "half"); else openDrawer(null); }
});
// Formulas are typeset only where they are meant to be: in the boxes of what agents wrote, the chats and what the server marks data-math
// (proof, notation and approval Bars and Setup). Commands, diffs, costs and warnings stay plain text.
// Sizes are capped and trust stays off, so \href, \includegraphics and \html... are not rendered.
const MATH_D = {delimiters: [{left: "\\(", right: "\\)", display: false}, {left: "\\[", right: "\\]", display: true}], maxSize: 10, maxExpand: 500, trust: false};
addEventListener("load", () => { if (typeof window.renderMathInElement === "function") document.querySelectorAll("[data-agent], [data-math]").forEach(x => { if (!x.parentElement.closest("[data-agent], [data-math]")) renderMathInElement(x, MATH_D); }); });

const dotOf = h => !h ? "unknown" : !h.ok ? "down" : h.dot;
// Rows of my jobs on a machine's card; every value is machine text, so each goes through esc, and never mdi.
// r.stop: an id the server would stop (app/machine_stop.py); MSTOP: per machine, the answer of the last Stop, under the list.
const MSTOP = {};
const jobRows = (rows, name, complete = true) => (rows.length ? `<ul class="work">${rows.map(r => `<li data-ctx="machine-job" tabindex="0" aria-keyshortcuts="Shift+F10"><div class="w-h"><span class="mono w-n">${esc(r.head)}</span><span class="pill ${r.state === "running" ? "mid" : "warn"}">${esc(r.state)}</span>${r.stop ? `<button type="button" class="quiet" data-mstop="${esc(name)}" data-id="${esc(r.stop)}">${r.array ? "Stop the whole array" : "Stop"}</button>` : ""}</div><div class="muted small">${esc(r.sub)}</div></li>`).join("")}</ul>` : complete ? '<p class="muted">None of mine.</p>' : "")
  + (MSTOP[name] ? `<p class="small">${esc(MSTOP[name])}</p>` : "");
// Stop asks the server, which answers with a sentence for confirm() and a token; the name and id are kept before any await, as load() redraws the card.
document.addEventListener("click", async e => { const b = e.target.closest && e.target.closest("[data-mstop]"); if (!b || !mine(b)) return;
  const ag = pressed(), name = b.dataset.mstop, id = b.dataset.id;
  const post = body => fetch(`/api/machine/${name}/stop`, {method: "POST", agent: ag, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)}).then(r => r.json());
  try { let d = await post({id}); if (d.ask) { if (!confirm(d.ask)) return; d = await post({id, token: d.token}); } MSTOP[name] = d.said || d.error || ""; } catch (x) { MSTOP[name] = "The Lab did not answer."; }
  load(true, ag); });
function boxDetail(name, h) {
  if (!h) return '<p class="muted">Not checked yet.</p>';
  if (!h.ok) return `<p><span class="pill bad">not reachable</span></p><p class="muted small">${esc(h.error || "")}${h.last_ok ? " · last answer " + ago(h.last_ok) : ""}</p>`;
  return `<p class="say"><i class="dot ${h.dot}"></i>${esc(h.say)}</p>` + h.gpus.map(g => `<div class="gpu"><div class="gpu-h"><b>GPU ${g.index}</b><span class="muted">${esc(g.name)}</span></div>
    <div class="row"><span>memory</span>${bar(g.mem_used / g.mem_total)}<span class="num">${g.mem_used.toFixed(1)} / ${g.mem_total.toFixed(0)} GB</span></div>
    <div class="row"><span>in use</span>${bar(g.util / 100)}<span class="num">${g.util.toFixed(0)} %</span></div>
    <div class="muted small">${g.users.length ? g.users.map(u => (u.mine ? "me" : esc(u.user)) + " " + u.gb.toFixed(1) + " GB").join(", ") : "No GPU processes reported"}</div></div>`).join("")
    + `<div class="gpu"><div class="row"><span>cores busy</span>${bar(h.load / h.cores)}<span class="num">${h.load.toFixed(1)} / ${h.cores}</span></div>
    <div class="row"><span>memory</span>${bar(h.mem_used / h.mem_total)}<span class="num">${h.mem_used.toFixed(0)} / ${h.mem_total.toFixed(0)} GB</span></div></div>
    <p><b>My busiest processes</b></p>${jobRows(h.mine.map(p => { const gi = h.gpus.filter(g => g.users.some(u => u.mine && u.pid === p.pid)).map(g => g.index), x = Object.values(h.lab || {}).find(v => v[1] === p.pid);
      return {head: p.pid + "  " + p.cmd, state: p.cpu >= 10 && hms(p.elapsed) >= 60 ? "running" : "idle", sub: [p.elapsed, (p.cpu / 100).toFixed(2) + " cores", p.gb.toFixed(1) + " GB"].concat(gi.length ? "GPU " + gi.join(", ") : [], x ? "experiment " + x[0] : []).join(" · "), stop: /^[0-9]+$/.test(p.pid) && /^[0-9a-f]{64}$/.test(p.sum || "") && p.pid}; }), name, h.processes_complete)}
    ${h.processes_complete === false ? '<p class="exp-note warn">Incomplete process list. Some processes may be missing.</p>' : ""}
    <p class="muted small">checked ${ago(h.checked)}${h.fallback ? ", through " + esc(h.via) : ""}${h.skipped ? " · " + h.skipped + " lines not understood" : ""}</p>`;
}
function slurmDetail(h, cap, name) {
  if (!h) return '<p class="muted">Not checked yet.</p>';
  if (!h.ok) return `<p><span class="pill bad">not reachable</span></p><p class="muted small">${esc(h.error || "")}</p>`;
  return `<p class="say"><i class="dot ${h.dot}"></i>${esc(h.say)}</p><div class="gpu">` + Object.entries(h.pools).map(([p, d]) => { const [free, total] = d.gpu ? [d.free, d.total] : [d.cores_free, d.cores];
    return `<div class="row"><span>${esc(p)}</span>${bar(total ? 1 - free / total : 0)}<span class="num">${esc(free)} of ${esc(total)} ${d.gpu ? "GPUs" : "cores"} free</span></div>
    <div class="muted small">${d.parts.slice().sort((a, b) => (d.limits[a] || Infinity) - (d.limits[b] || Infinity) || (a < b ? -1 : 1)).map(p => esc(p) + (d.limits[p] ? " " + dur(d.limits[p]) : "")).join(", ")}${d.out ? " · " + esc(plural(d.out, "node")) + " out of service" : ""}</div>`; }).join("")
    + (h.queue_complete === false ? '<p class="exp-note warn">Incomplete queue. Some jobs may be missing and GPU use is unknown.</p>'
      : h.gpus_in_use == null ? '<p class="exp-note warn">GPU use is unknown. A running job has an unreadable GPU request.</p>'
      : cap ? `<div class="row"><span>my GPUs</span>${bar(h.gpus_in_use / cap, h.gpus_in_use >= cap ? "full" : "")}<span class="num">${h.gpus_in_use} of ${cap} allowed</span></div>`
      : `<div class="row"><span>my GPUs</span>${bar(0)}<span class="num">${h.gpus_in_use} in use</span></div>`) + `</div><p><b>My jobs</b></p>${jobRows(h.jobs.map(j => ({head: j.id + "  " + j.name, state: j.state,
    sub: [j.partition + " · " + (j.gres || "no GPU") + ", " + j.cpus + " cores, " + j.mem, j.elapsed + " of " + j.limit, j.where].join(" · ") + (!j.lab ? "" : j.lab.startsWith("mark:") ? " · the Lab's job " + j.lab.slice(5) : " · experiment " + j.lab), array: j.array, stop: (j.array || /^[0-9]+(_[0-9]+)?$/.test(j.id)) && j.id})), name, h.queue_complete)}${h.skipped ? `<p class="muted small">${plural(h.skipped, "line")} not understood</p>` : ""}<p class="muted small">checked ${ago(h.checked)}${h.fallback ? ", through " + esc(h.via) : ""}</p>`;
}
function workItems() {
  const H = S.hosts, live = [], done = [], idle = [];
  for (const m of machines()) {
    const h = H[m.name]; if (!h || !h.ok) continue;
    if (m.kind === "box") for (const p of h.mine)
      (p.cpu >= 10 && hms(p.elapsed) >= 60 ? live : idle).push({kind: "job", where: m.label, name: p.cmd, status: "running", since: p.elapsed.replace(/^(\d+)-.*/, "$1 days"), note: `${(p.cpu / 100).toFixed(1)} cores, ${p.gb.toFixed(1)} GB`});
    else {
      for (const j of h.jobs) live.push({kind: "job", where: m.label, name: j.name, status: j.state, since: j.elapsed + " of " + j.limit, note: `${j.gres || "no GPU"}, ${j.cpus} cores, ${j.mem}`});
      for (const j of h.done) done.push({kind: "job", where: m.label, name: j.name, status: j.state, since: "ran " + j.elapsed, note: j.max_gb ? `used ${j.max_gb.toFixed(1)} of ${j.req_gb.toFixed(0)} GB` : "", flags: j.flags});
    }
  }
  for (const a of (S.agents || [])) (/(running|working|waiting)/.test(a.status) ? live : done).push(Object.assign({}, a, {kind: "agent", run_stop: null, inspect: null}));
  // Join live steps and helpers to work.py entries. Advisor turns, Hands and rules can run without one.
  for (const r of (S.running || [])) if (/^(running|stopping)$/.test(r.state) || ((r.kind === "job" || r.kind === "rule") && r.state === "waiting" && r.stop)) {
    if (r.kind === "experiment" && r.log && typeof r.id === "string" && /^[A-Za-z0-9][A-Za-z0-9_-]*$/.test(r.id)) {
      live.push({kind: "experiment", name: r.name, link: "/run/exp/" + r.id, status: r.state, since: typeof r.since === "number" ? ago(r.since) : ""});
      continue;
    }
    const kids = r.children || [], chat_turn = (r.kind === "chat" || r.kind === "advisor") && r.id;
    const inspect = r.state !== "waiting" && (chat_turn || r.kind === "job" || r.kind === "rule") && r.id;
    const its = a => {
      if (a.who && a.who !== r.who) return false;
      if (r.kind === "job") return a.job === r.id;
      if (r.kind === "rule") return a.rule_run === r.id;
      if (r.kind === "advisor") return a.who === r.who && a.turn && a.turn === r.id && !a.ended;
      return r.kind === "chat" && a.who === "main" && a.name === "Archmage" && !a.ended;
    };
    const w = live.filter(a => a.kind === "agent" && its(a)).pop();   // the newest comes first: the run's own entry, not one of a helper it sent
    const provider = r.hand ? "Claude" : r.engine === "codex" ? (r.family === "metacentrum" ? "MetaCentrum" : "ChatGPT") + " through Codex" : r.family;
    const reviewerModel = (r.hand || r.engine) && [provider, r.model, r.effort && "effort " + r.effort].filter(Boolean).join(" · ");
    if (w && r.hand) Object.assign(w, {who: "worker", name: r.name});
    if (w) Object.assign(w, {who: w.who || r.who, inspect, sinceRun: r.since, step: r.step, children: kids, chat_turn, reviewerModel, run_stop: r.stop, status: r.state === "stopping" ? r.state : w.status});
    else if (r.stop || ((r.kind === "job" || r.kind === "rule" || r.kind === "advisor" || (chat_turn && r.state === "stopping" && r.who === "main") || kids.length) && CAST[r.who] && !(S.agents || []).some(its))) live.push({inspect, sinceRun: r.since, children: kids, reviewerModel, run_stop: r.stop, kind: "agent", who: r.hand ? "worker" : r.who, name: r.name || r.because || (r.kind === "advisor" ? CAST[r.who]?.name || r.who : "a Hand"), status: r.state, job: r.kind === "job" && r.id, rule_run: r.kind === "rule" && r.id, chat_turn, since: typeof r.since === "number" ? ago(r.since) : "", started: r.since, note: r.step || "", task: r.task, sent_by: r.sent_by, because: r.because});
  }
  return {live, done, idle};
}
// The cast as characters: portrait, name and color by the "who" of an entry.
const CAST = window.NB_CAST && Object.getPrototypeOf(window.NB_CAST) === Object.prototype ? window.NB_CAST : {};   // from the project's cast.json, put into the page by the server
// A Hand's light has the color of its kind of work.
const HAND = {code: "blue", experiment: "green", search: "amber", figure: "violet", other: "white"};
const faceOf = w => w.who === "worker" ? `hand_${HAND[w.task] || "white"}` : CAST[w.who].img;   // a Searcher's portrait is the amber Hand
const helperName = r => r.who === "worker" ? "A Hand" : CAST[r.who] ? CAST[r.who].name : "A helper of the type " + (r.sub || "?");
const shortName = c => c.name.replace(/^The /, ""), isAdvisor = id => !!(CAST[id] && CAST[id].tier === "advisor"), isTalker = id => isAdvisor(id) || (!!CAST[id] && (id === "writer" || CAST[id].finding));
const sayKey = w => w.key || (w.name + "|" + Math.trunc((w.started || 0) * 1000));
let SAYING = null;
function seen() { return store("nb-said"); }
const SHOT = new URLSearchParams(location.search).has("shot");   // a picture taken by the Lab for the Painter: no passing message over the page
// a link an agent supplied is followed only to a page of this site, and not to /api/ or /owner/, whose GET does work:
// checked by the server's rule (scrub.py's _url: decoded, \ as /, dot segments resolved before and after, no //); nor to #owner= or an id of the Lab's own
// controls. The fragment follows the server's rule (scrub.py's _frag, its lists in NB_LAB): on a page the Lab makes
// itself a plain anchor stays and a control's name is refused, on a page of the pages folder every id of the Lab is,
// and one that does not decode to a plain name anywhere. Without the lists every fragment but a page's pg- one is refused.
const onSite = l => { l = String(l || ""); if (!/^\/(?![\/\\\s\x85])/.test(l) || /[\t\n\r]|[\x00-\x20]$/.test(l)) return false;
  const segs = x => { const o = []; for (const s of x.split("/")) { if (s === "..") o.pop(); else if (s && s !== ".") o.push(s); } return o; };
  let p = l, path = l.split(/[?#]/)[0], dots = "/" + segs(path.replace(/\\/g, "/")).join("/");   // dot segments resolved before decoding, and after
  try { for (let i = 0; i < 5; i++) [p, path, dots] = [p, path, dots].map(decodeURIComponent); } catch (e) { return false; }
  p = p.replace(/\\/g, "/"); path = path.replace(/\\/g, "/");
  if (path.includes("//") || /^\/[\s\x85]/.test(p) || /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(p) || /[\x00-\x1f\x7f]/.test(p)) return false;
  const top = segs(path)[0] || "";
  if ([top, dots.replace(/\\/g, "/").split("/")[1] || ""].some(x => /^(api|owner)$/i.test(x))) return false;
  if (!l.includes("#")) return true;
  const f = l.slice(l.indexOf("#") + 1);   // the server prints a fragment it had to decode or rewrite otherwise than written
  if (!f || /%[0-9a-fA-F]{2}|[\x00-\x20\x7f]/.test(f)) return false;
  if (f.startsWith("pg-")) return true;
  const own = Array.isArray(LAB.own) && LAB.own.includes(top), ids = own ? LAB.ctl : LAB.ids, pre = own ? LAB.ctl_pre : LAB.id_pre;
  return Array.isArray(ids) && Array.isArray(pre) && !ids.includes(f) && !pre.some(x => f.startsWith(x)); };
function say(w, rest = []) {   // rest: the keys of what waits beside it, never shown in the box
  const c = CAST[w.who]; if (!c || !w.say || SHOT) return;
  SAYING = sayKey(w); store("nb-said", [...new Set(seen().concat(rest, SAYING))]);
  let b = $("say"); if (!b) { b = document.createElement("aside"); b.id = "say"; b.className = "say-box"; document.body.appendChild(b); }
  b.style.setProperty("--who", c.col); b.classList.toggle("gpt", !!c.gpt); b.hidden = false;
  const src = w.source && w.source !== "herald" ? CAST[w.source] : null;
  const byline = w.headline ? c.name : c.job + (c.plain ? "" : " review");
  b.innerHTML = `${pic(c.img, 28, 'alt=""')}<div class="say-h"><b>${esc(w.headline || c.name)}</b><span>${esc(byline)}${src ? " · from " + esc(src.name) : ""}${/fail/.test(w.status || "") ? " · did not finish" : ""}</span></div>
    <button type="button" id="say-x">Close</button><p id="say-t" role="status"></p>
    <div class="say-f">${rest.length ? `<a href="#" data-goto="${w.who === "main" ? "work" : "news"}">and ${rest.length} more in ${w.who === "main" ? "Background work" : "the inbox"}</a>` : ""}${onSite(w.link) ? `<a href="${esc(w.link)}">Read the report</a>` : ""}</div>`;
  $("say-t").textContent = w.say;
  $("say-x").addEventListener("click", () => { b.hidden = true; SAYING = null; newMessages(); });
}
// What rises in the message box: what the Herald judged "now" and needs the owner, and long replies of the Archmage. It never queues:
// the newest is shown, and the others remain available in News or Background work.
const asSay = d => ({key: d.key, who: "herald", source: d.source, headline: d.headline, say: d.text, link: d.link, ended: d.t, importance: d.importance, needs_you: d.needs_you, raw: d.raw, group: d.group, gkey: d.gkey});
function newMessages() {
  if (SAYING || !S) return;
  const s = new Set(seen().concat(store("nb-read"))), [d, ...rest] = (S.digest || []).filter(x => x.importance === "now" && x.needs_you && !s.has(x.key));   // the newest comes first
  if (d) return say(asSay(d), rest.map(x => x.key));
  if (OPEN === "archmage") return;
  const replies = (S.agents || []).filter(a => a.who === "main" && a.say && a.ended && !s.has(sayKey(a)));
  if (replies.length) {
    replies.sort((a, b) => b.ended - a.ended);
    say(replies[0], replies.slice(1).map(sayKey));
  }
}
// Who started a piece of work: a small mark ("A" the Archmage, "§" a rule; none when you asked for it yourself) and the reason in words.
const sentMark = w => w.sent_by === "archmage" ? `<span class="corner" title="Sent by the Archmage">A</span>` : w.sent_by === "rule" ? `<span class="corner rule" title="Started by a rule${w.because ? ": " + esc(w.because) : ""}">§</span>`
  : isAdvisor(w.sent_by) ? `<span class="corner adv" title="Sent by ${esc(CAST[w.sent_by].name.replace(/^T/, "t"))}">${esc(shortName(CAST[w.sent_by])[0])}</span>` : "";
const sentWords = w => w.sent_by === "rule" ? "started by a rule" + (w.because ? ": " + w.because : "") : w.sent_by === "archmage" ? "sent by the Archmage" + (w.because ? ": " + w.because : "") : w.sent_by === "you" ? "you asked for it"
  : isAdvisor(w.sent_by) ? "sent by " + CAST[w.sent_by].name.replace(/^T/, "t") : "";
function barMarkRows() {
  const origins = ["archmage", "rule"].map(sent_by => `<li>${sentMark({sent_by})}${esc(sentWords({sent_by}))}</li>`).join("");
  const dots = Object.entries(WORDS).map(([dot, label]) => `<span><i class="dot ${dot}"></i> ${esc(label)}</span>`).join(" ");
  return '<li><i class="ring on"></i>Running agents and machine jobs. Open the count for details.</li>'
    + '<li><span class="shield" aria-hidden="true">2</span>Steps the Lab refused in this or the last turn.</li>'
    + '<li>! means something needs you. The Herald counts unread news. Advisor counts mark things to discuss.</li>'
    + origins + (machines().length ? `<li><span>Machine dots in News<br>${dots}</span></li>` : "");
}
// Successful reviews still have an activity page while their queue record is available.
const runPage = (job, rule, status) => { const id = job || (status === "done" && !(S.rules || []).some(r => r.id === rule) ? "" : rule); return typeof id === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(id) ? "/run/" + id : ""; };
// A helper inside a run, under its parent. It has no Stop: only the parent can be stopped.
const kid = c => `<li>${CAST[c.who] ? pic(faceOf(c), 24, 'alt=""') : '<span class="ico">◇</span>'}<div>${esc(c.who || c.sub ? helperName(c) : "In the background")}${c.name ? ": " + esc(c.name) : ""}${c.state === "waiting" ? ' <span class="pill warn">waiting</span>' : ""}
    <div class="muted small">${[typeof c.since === "number" ? mins(c.since) : "", c.step ? mdi(c.step) : ""].filter(Boolean).join(" · ")}</div></div></li>`;
function workElapsed(start) {
  const s = Math.max(0, Math.floor(Date.now() / 1000 - start));
  return [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60].map(n => String(n).padStart(2, "0")).join(":");
}
function item(w) {
  const page = runPage(w.job || w.chat_turn, w.rule_run, w.status), inspect = page && page === runPage(w.inspect);
  const timer = Number.isFinite(w.sinceRun) ? `<span data-work-start="${w.sinceRun}">${workElapsed(w.sinceRun)}</span>` : "";
  const steps = inspect ? `<details class="work-inspect" data-work-run="${w.inspect}"><summary>Live steps ${timer}</summary><div data-run-status role="status"></div><div data-agent tabindex="0" aria-label="Run steps">Loading…</div></details>` : "";
  const cls = /running|working/.test(w.status) ? "mid" : /completed|done/.test(w.status) ? "good" : /pending|waiting/.test(w.status) ? "warn" : "bad";
  const stop = w.run_stop ? '<button type="button" class="quiet" data-run-stop="' + esc(JSON.stringify(w.run_stop)) + '">Stop</button>' : "";
  const name = onSite(w.link) ? `<a href="${esc(w.link)}">${esc(w.name)}</a>` : esc(w.name);
  const face = CAST[w.who] ? `<button type="button" class="face" data-say="${esc(sayKey(w))}" title="${esc(CAST[w.who].name)}${w.say ? ": hear the message again" : ""}">${pic(faceOf(w), 36)}</button>` : "";
  return `<li>${face}<div class="w-h">${sentMark(w)}<span class="tag">${esc(w.kind)}</span><span class="mono w-n">${name}</span><span class="pill ${cls}">${esc(w.status)}</span>${stop}</div>
    <div class="muted small">${esc(w.where || "")}${w.reviewerModel ? " · " + esc(w.reviewerModel) : ""}${w.since ? " · " + esc(w.since) : ""}${w.note ? " · " + mdi(noteOf(w.note)) : ""}${w.step && w.step !== w.note ? " · " + mdi(w.step) : ""}${page ? ` · <a data-ctx="report" href="${page}">activity</a>` : ""}</div>${sentWords(w) ? `<div class="why">${mdi(sentWords(w))}</div>` : ""}
    ${steps}${(w.flags || []).length ? `<div class="flags">${w.flags.map(f => `<span class="pill warn">${esc(f)}</span>`).join(" ")}</div>` : ""}${(w.children || []).length ? `<ul class="kids">${w.children.map(kid).join("")}</ul>` : ""}</li>`;
}
function workDetail() {
  const {live, done, idle} = workItems(), under = live.flatMap(w => (w.children || []).map(c => c.run)).filter(Boolean), top = live.filter(w => w.job || w.rule_run || !under.includes(w.run)), nflag = done.filter(w => (w.flags || []).length).length;
  const b = S.budget;
  const usd = n => n > 0 && n < 0.01 ? String(n) : n.toFixed(2);
  const budget = b?.limit ? `<p class="${b.warn ? "pill warn" : "muted small"}">Logged today · $${usd(b.spent)} of $${usd(b.limit)}${b.reached ? " · New automatic runs paused" + (b.problem ? ". " + esc(b.problem) : "") : b.warn ? " · Near daily budget" : ""}</p>` : "";
  const pauses = Object.entries(S.usage_pauses || {}).map(([id, p]) =>
    `<p class="muted small">${esc(Object.hasOwn(FAMILY, id) ? FAMILY[id] : id)} · Usage limit reached. Retry after ${euWhen(new Date(p.reset_at * 1000))} <button type="button" class="quiet" data-pause-clear="${esc(id)}">Resume now</button></p>`).join("");
  return `${budget}${pauses}<h3>Working now</h3>${top.length ? `<ul class="work">${top.map(item).join("")}</ul>` : '<p class="muted">Nothing is working in the background.</p>'}
    <h3>Finished today</h3>${nflag ? `<p class="muted small">${nflag} job${nflag > 1 ? "s" : ""} asked for much more than ${nflag > 1 ? "they" : "it"} used.</p>` : ""}
    ${done.length ? `<ul class="work">${done.map(item).join("")}</ul>` : '<p class="muted">Nothing has finished today.</p>'}
    ${idle.length ? `<details><summary>${idle.length} of my processes are idle</summary><ul class="work">${idle.map(item).join("")}</ul></details>` : ""}`;
}
// One way of judging the answer to a POST of a chat (the owl, the Archmage, an advisor): a good status, no error named, and what a success carries (has).
const answered = (r, d, has) => r.ok && !!d && !d.error && (!has || !!d[has]);
// A chat log follows new text only at its end or after the reader's own send; else the box keeps its place by itself and a button offers the end. A scroll event does not bubble, hence the capture.
const logEnd = l => l.scrollHeight - l.scrollTop - l.clientHeight < 60;
// The context menu can edit a draft without sending anything. A marker is only a way to find the row. Its text comes
// from the chat response bound to that exact element, never a data attribute.
const contextRows = new WeakMap();
function contextMessages(log, messages, path) {
  const rows = [...log.children].filter(row => row.matches(".owl-q, .owl-a, .pd-m"));
  messages.forEach((m, i) => {
    const row = rows[i];
    if (!row || typeof m?.text !== "string" || !mine(row)) return;
    contextRows.set(row, {text: m.text, path, log, thread: log.id === "arch-log" ? ARCH?.thread : null});
    row.dataset.ctx = "message";
    row.tabIndex = 0;
    row.setAttribute("aria-haspopup", "menu");
    row.setAttribute("aria-keyshortcuts", "Shift+F10");
  });
}
function contextURL(path) {
  if (!onSite(path) || !/^https?:/.test(location.origin)) return "";
  const url = new URL(path, location.origin);
  return url.origin === location.origin && /^https?:$/.test(url.protocol) ? url.href : "";
}
function contextChat(path) {
  const m = /^\/chat\/([a-z]+)(?:\/([a-z0-9]+))?\/?$/.exec(path || "");
  return m && (isTalker(m[1]) || (m[1] === "archmage" && /^[a-f0-9]{16}$/.test(m[2])) || (!m[2] && ["owl", "archmage"].includes(m[1]))) ? contextURL(path) : "";
}
function contextBox(form, box) {
  return form && box instanceof HTMLTextAreaElement && box.form === form && box.isConnected &&
    !box.disabled && !box.readOnly && mine(form) && mine(box) ? box : null;
}
function contextReply(row, message) {
  const {log, path, thread} = message;
  if (!row.isConnected || row.parentElement !== log || contextRows.get(row) !== message || !mine(row)) return null;
  if (log === $("owl-log") && OPEN === "owl" && path === "/chat/owl") return contextBox($("owl-form"), $("owl-in"));
  if (log === $("arch-log") && OPEN === "archmage" && ARCH && ARCH.thread === thread) {
    const main = thread === undefined || thread === "main";
    if (main ? path === "/chat/archmage" : /^[a-f0-9]{16}$/.test(thread) && path === "/chat/archmage/" + thread)
      return contextBox($("arch-form"), $("arch-in"));
  }
  if (log === $("adv-log")) {
    const id = advOf(), tid = $("adv-form")?.dataset.advTid;
    if (id && tid && advHere(id, tid) && path === "/chat/" + id + "/" + tid) return contextBox($("adv-form"), $("adv-in"));
  }
  if (log === own(".paper-disc .pd-log") && path === "/chat/citations/" + own(".paper-disc")?.dataset.thread)
    return contextBox(own(".paper-disc .pd-form"), own(".paper-disc .pd-form textarea"));
  return null;
}
function contextDraft(box, text) {
  appendDraft(box, text.replace(/\r\n?/g, "\n").replace(/^/gm, "> ") + "\n\n");
}
function appendDraft(box, addition) {
  if (!box) return;
  // Browsing message history leaves the unsent draft in _h until the next edit.
  const typed = box._h?.shown === box.value ? box._h.draft : box.value;
  const draft = typed + (typed ? "\n\n" : "") + addition;
  if (draft.length > 20000) { alert("This would make the draft too long. Shorten it first."); return; }
  box._h = null;
  box.value = draft;
  box.setSelectionRange(draft.length, draft.length);
  box.dispatchEvent(new Event("input", {bubbles: true}));
  box.focus();
}
function contextActions(target, selection) {
  if (target.isContentEditable || target.closest("input,textarea,select,option,[role=textbox]")) return [];
  const actions = [], trusted = mine(target), row = target.closest("[data-ctx]");
  const message = trusted && contextRows.get(row);
  const box = message && contextReply(row, message);
  let link = message && contextChat(message.path), selected = "";
  const a = target.closest("a[href]");
  // Markdown links in a chat are not marked data-agent. Only Lab controls supply destinations.
  if (trusted && row?.dataset.ctx === "machine-job" && row.matches(":is(#hosts,#drawer-b) ul.work > li") && (!selection || selection.isCollapsed)) {
    const stop = row.querySelector(":scope > .w-h > button[data-mstop]");
    actions.push({label: "Refresh machines", run: () => load(true)});
    if (stop && mine(stop) && !stop.disabled) actions.push({label: stop.textContent + "…", run() {
      if (stop.isConnected && row.contains(stop) && mine(stop)) stop.click();
    }});
    return actions;
  }
  if (trusted && !message && a) {
    const href = a.getAttribute("href");
    if (a.matches("#side a.r, #side a.foot-set, #side a.strip-gear")) {
      link = contextURL(href);
      const page = link && href.match(/^\/experiments\/([A-Za-z0-9][A-Za-z0-9_-]*)\/index\.md$/);
      if (page && (!selection || selection.isCollapsed)) {
        // Now repeats the experiment. Read its available actions from the full list.
        const exp = a.matches("#nav-exps a.r") ? a : a.matches("#nav-now a.r") && own(`#nav-exps a.r[href="${href}"]`);
        if (exp && exp.dataset.withdraw === "1")
          actions.push({label: "Review withdrawal…", url: link + "#exp-withdraw"});
        if (exp && /^[a-z0-9-]+$/.test(exp.dataset.moveFrom || ""))
          actions.push({label: "Move to investigation…", url: contextURL("/line/" + exp.dataset.moveFrom + "?move=" + page[1])});
      }
      if (link && a.matches("#nav-lines > a.r.iv") && /^\/line\/[a-z0-9-]+$/.test(href) && (!selection || selection.isCollapsed)) {
        const proposed = a.classList.contains("proposed"), closed = a.classList.contains("closed");
        if (!proposed) actions.push({label: "Rename investigation…", url: link + "#inv-edit"});
        actions.push({label: proposed ? "Review suggestion…" : closed ? "Reopen investigation…" : "Close investigation…", url: link + "#inv-state"});
      }
      if (link && a.matches("#nav-lib a.r[data-facets]") && a.dataset.facets && (!selection || selection.isCollapsed)) {
        if (a.dataset.citation) actions.push({label: "Copy citation", text: a.dataset.citation});
        if (isTalker("citations") && /^\/library\/[^/?#]+\.md$/.test(href) && href !== "/library/index.md")
          actions.push({label: "Ask the Librarian", url: link + "#discuss"});
      }
    }
    else if (a.matches("#drawer > header #drawer-tab, .line-page[data-line] > ul.list.threads > li > div > a")) link = contextChat(href);
  }
  if (trusted && !message && !link && (!selection || selection.isCollapsed)) {
    const item = target.closest("li"), button = target.closest("button");
    if (item?.matches("#drawer-b ul.work > li") && mine(item)) {
      // Only the Lab's own controls. Installation stays on the package request.
      const news = OPEN === "news";
      if (news || OPEN === "needs") {
        const control = item.querySelector(news ? ":scope > button.face[data-say]" : ":scope > .muted > button.nd-x[data-dismiss]");
        const key = news ? control?.dataset.say : control?.dataset.dismiss;
        const current = (handOff = false) => control.isConnected && !control.disabled && item.contains(control) && mine(control) &&
          (news ? OPEN === "news" && control.dataset.say === key && inbox().some(m => sayKey(m) === key)
                : OPEN === "needs" && control.dataset.dismiss === key && item.dataset.needKey === key &&
                  needs().some(x => x.key === key && (!handOff || x.level === "bad" && !x.packages)));
        if (key && (!button || button === control) && current()) {
          if (news && !store("nb-read").includes(key)) actions.push({label: "Mark read", run() {
            if (current()) { markNewsRead([key]); render(); }
          }});
          actions.push({label: news ? "Hear it again" : "Dismiss", run() { if (current()) control.click(); }});
        }
        if (!news && key && !a) {
          const finish = item.querySelector(":scope > .muted > button.nd-fin[data-finish]");
          const ready = () => current(true) && finish.isConnected && item.contains(finish) && mine(finish) &&
            finish.dataset.finish === key && !finish.disabled && finish.getClientRects().length;
          if (finish && (!button || button === finish) && ready()) {
            actions.push({label: "Have it finished", run() { if (ready()) finish.click(); }});
          }
        }
      }
      // A work item may also have a title linking somewhere else.
      const report = !button && item.querySelector(':scope > .muted > a[data-ctx="report"]');
      if (report && mine(report) && (!a || a.getAttribute("href") === report.getAttribute("href"))) link = contextURL(report.getAttribute("href"));
    }
  }
  if (trusted && !message && !link) {
    const thread = target.closest("#arch-list button.th[data-chat-id], #adv-list button.th[data-thread], .cast-page a[data-adv][data-thread]");
    if (thread) {
      const arch = thread.dataset.chatId !== undefined;
      const cid = arch ? "archmage" : thread.dataset.adv || thread.closest("#adv-list")?.dataset.advPanel;
      const tid = arch ? thread.dataset.chatId : thread.dataset.thread;
      link = contextChat("/chat/" + cid + (arch && tid === "main" ? "" : "/" + tid));
      if (link && !thread.dataset.adv && (arch ? OPEN === "archmage" : advOf() === cid)) {
        const t = (arch ? ARCH : advSt(cid).list)?.threads?.find(t => t.id === tid);
        if (t) {
          const edit = async (act, body) => {
            if (!thread.isConnected || !mine(thread)) return;
            if (arch) return archPost("/api/archmage/" + act, {thread: tid, ...body}, "ok");
            const d = await advPost(cid, act, {thread: tid, ...body});
            if (d.error) alert(d.error);
            advLoad(cid);
          };
          actions.push({label: "Rename thread", run() {
            const title = prompt("Thread title", t.title)?.trim();
            if (title && title !== t.title) edit("rename", {title, was: t.title});
          }});
          if (t.archived || !(t.busy || t.waiting)) actions.push({
            label: t.archived ? "Restore thread" : "Archive thread", run: () => edit("archive", {archived: !t.archived})
          });
        }
      }
    }
  }
  function quoteToOwl(quote, scope) {
    if (PAGE_CHAT && PAGE_CHAT !== "owl") return;
    actions.push({label: "Quote to the owl", run() {
      if (!target.isConnected || (PAGE_CHAT && PAGE_CHAT !== "owl")) return;
      if (message ? contextReply(row, message) !== box : scope !== own(".main")) return;
      if (OPEN !== "owl") openDrawer("owl");
      if (OPEN === "owl") contextDraft(contextBox($("owl-form"), $("owl-in")), quote);
    }});
  }
  // The selection may include an agent's prose. Copy its plain text, never an address it supplies.
  if (selection?.rangeCount === 1 && !selection.isCollapsed && selection.getRangeAt(0).intersectsNode(target)) {
    const range = selection.getRangeAt(0), source = message ? contextChat(message.path) : contextURL(location.pathname);
    const scope = message ? row : target.closest(".main");
    if (source && scope?.contains(range.commonAncestorContainer)) {
      const quote = selection.toString().trim();
      if (quote) actions.push({label: "Copy quote with link", text: quote.replace(/^/gm, "> ") + "\n\n[Source](<" + source + ">)"});
      if (quote && (message ? box : scope === own(".main"))) {
        selected = quote;
        quoteToOwl(quote, scope);
        if (!message && !PAGE_CHAT && quote.length <= 6000) {
          const menu = $("owl-sel");
          for (const button of menu?.querySelectorAll('button[data-sel]:not([data-sel="owl"])') || []) {
            if (!mine(button) || !isTalker(button.dataset.sel)) continue;
            actions.push({label: button.textContent, run() {
              if (!target.isConnected || scope !== own(".main") || !menu.contains(button)) return;
              menu.dataset.q = quote;
              button.click();
            }});
          }
        }
      }
    }
  }
  if (message && a) return actions;   // leave embedded links to the browser, even links to another chat
  if (message) actions.push({label: "Copy Markdown", text: message.text});
  if (link) actions.push({label: "Copy link", text: link}, {label: "Open in new tab", url: link});
  if (box && message.text.trim() && !(selected && OPEN === "owl" && message.log === $("owl-log"))) {
    actions.push({label: "Quote in reply", run() {
      if (contextReply(row, message) === box) contextDraft(box, selected || message.text);
    }});
    if ((!selection || selection.isCollapsed) && (message.log === $("adv-log") || message.log === $("arch-log")))
      quoteToOwl(message.text);
  }
  return actions;
}
function contextCopyFallback(text) {
  const dialog = document.createElement("dialog"), field = document.createElement("textarea"), close = document.createElement("button");
  dialog.className = "context-copy";
  dialog.setAttribute("aria-label", "Copy manually");
  dialog.textContent = "Clipboard unavailable. Copy the selected text manually.";
  field.readOnly = true; field.rows = 8; field.value = text;
  field.setAttribute("aria-label", "Text to copy");
  close.type = "button"; close.textContent = "Close";
  close.onclick = () => dialog.close();
  dialog.onkeydown = e => e.stopPropagation();   // Escape closes this dialog only
  dialog.onclose = () => dialog.remove();
  dialog.append(field, close); document.body.append(dialog);
  dialog.showModal(); field.focus(); field.select();
}
(function contextMenu() {
  let menu, prior;
  function dismiss(restore = false) {
    if (!menu) return;
    menu.remove(); menu = null;
    if (restore && prior?.isConnected) prior.focus({preventScroll: true});
    prior = null;
  }
  function show(e, keyboard) {
    dismiss();
    if (!e.isTrusted || e.defaultPrevented || !keyboard && e.shiftKey) return;
    let selection = getSelection();
    const anchor = keyboard && e.target === document.body && !selection?.isCollapsed ? selection?.anchorNode : e.target;
    const target = anchor?.closest ? anchor : anchor?.parentElement;
    if (!target?.closest) return;
    // Tabbing to another row can leave the previous text selection intact.
    if (keyboard && selection?.rangeCount === 1 && !selection.getRangeAt(0).intersectsNode(target)) selection = null;
    const actions = contextActions(target, selection);
    if (!actions.length) return;
    e.preventDefault();
    prior = keyboard ? e.target : document.activeElement;
    menu = document.createElement("div");
    menu.className = "lab-context"; menu.setAttribute("role", "menu"); menu.setAttribute("aria-label", "Message and link actions");
    for (const action of actions) {
      const button = document.createElement("button");
      button.type = "button"; button.tabIndex = -1; button.textContent = action.label;
      button.setAttribute("role", "menuitem");
      button.onclick = async event => {
        if (!event.isTrusted || !menu?.contains(button)) return;
        event.stopPropagation(); dismiss(true);
        if (action.run) { action.run(); return; }
        if (action.url) { window.open(action.url, "_blank", "noopener,noreferrer"); return; }
        try { await navigator.clipboard.writeText(action.text); }
        catch { contextCopyFallback(action.text); }
      };
      menu.append(button);
    }
    document.body.append(menu);
    const bounds = target.getBoundingClientRect(), atKey = keyboard || !(e.clientX || e.clientY);
    menu.style.left = Math.max(4, Math.min(atKey ? bounds.left : e.clientX, innerWidth - menu.offsetWidth - 4)) + "px";
    menu.style.top = Math.max(4, Math.min(atKey ? bounds.bottom : e.clientY, innerHeight - menu.offsetHeight - 4)) + "px";
    menu.firstElementChild.focus({preventScroll: true});
  }
  document.addEventListener("contextmenu", e => show(e, false));
  document.addEventListener("keydown", e => {
    if (e.isComposing || e.keyCode === 229 || e.defaultPrevented) return;
    if (menu) {
      e.stopPropagation();
      if (e.key === "Escape" || e.key === "Tab") {
        if (e.key === "Escape") e.preventDefault();
        dismiss(true); return;
      }
      const buttons = [...menu.children], i = buttons.indexOf(document.activeElement), n = buttons.length;
      const next = {ArrowDown: (i + 1) % n, ArrowUp: (i + n - 1) % n, Home: 0, End: n - 1}[e.key];
      if (Number.isInteger(next)) { e.preventDefault(); buttons[next].focus(); }
      return;
    }
    if (!e.altKey && !e.ctrlKey && !e.metaKey && (e.key === "ContextMenu" || e.key === "F10" && e.shiftKey)) show(e, true);
  });
  const away = e => { if (menu && !menu.contains(e.target)) dismiss(); };
  for (const type of ["pointerdown", "focusin", "scroll"]) document.addEventListener(type, away, true);
  for (const type of ["blur", "resize", "pagehide"]) addEventListener(type, () => dismiss());
})();
const logAfter = (l, follow, messages, path) => {
  contextMessages(l, messages, path);
  if (typeof window.renderMathInElement === "function") renderMathInElement(l, MATH_D);
  if (follow) l.scrollTop = l.scrollHeight;
  else if (!logEnd(l)) l.insertAdjacentHTML("beforeend", '<button type="button" class="quiet new-act">New activity ↓</button>');
};
document.addEventListener("scroll", e => { const l = e.target, b = l.classList && l.classList.contains("owl-log") && l.querySelector("button.new-act"); if (b && mine(b) && logEnd(l)) b.remove(); }, true);
document.addEventListener("click", e => { const b = e.target.closest("button.new-act"); if (b && mine(b)) { const l = b.parentNode; b.remove(); l.scrollTop = l.scrollHeight; } });
// The menu of provider, model and effort in the box of a chat (a <details class="pick">): what is picked holds for that conversation. get and set keep the pick,
// null for the default; the choices are asked for each time it is opened. Returns what closes it and shows the pick as it is.
const FAMILY = {claude: "Claude", chatgpt: "ChatGPT", metacentrum: "MetaCentrum", gemini: "Gemini"};
const pickWords = m => [FAMILY[m.family] || m.family, m.model || m.default || "default model", m.effort && "effort " + m.effort].filter(Boolean).join(" · ");
// Claude and Gemini from Simple Icons (CC0). OpenAI from Font Awesome Free 7.1.0
// by Fonticons, Inc. (https://fontawesome.com/license/free, CC BY 4.0). Colors follow the UI.
function providerMark(family) {
  let mark = "";
  let size = 24;
  if (family === "claude") {
    mark = '<path fill="#d97757" d="m4.714 15.956 4.718-2.648.079-.23-.08-.128h-.23l-.79-.048-2.695-.073-2.337-.097-2.265-.122-.57-.121-.535-.704.055-.353.48-.321.685.06 1.518.104 2.277.157 1.651.098 2.447.255h.389l.054-.158-.133-.097-.103-.098-2.356-1.596-2.55-1.688-1.336-.972-.722-.491L2 6.223l-.158-1.008.656-.722.88.06.224.061.893.686 1.906 1.476 2.49 1.833.364.304.146-.104.018-.072-.164-.274-1.354-2.446-1.445-2.49-.644-1.032-.17-.619a3 3 0 0 1-.103-.729L6.287.133 6.7 0l.995.134.42.364.619 1.415L9.735 4.14l1.555 3.03.455.898.243.832.09.255h.159V9.01l.127-1.706.237-2.095.23-2.695.08-.76.376-.91.747-.492.583.28.48.685-.067.444-.286 1.851-.558 2.903-.365 1.942h.213l.243-.242.983-1.306 1.652-2.064.728-.82.85-.904.547-.431h1.032l.759 1.129-.34 1.166-1.063 1.347-.88 1.142-1.263 1.7-.79 1.36.074.11.188-.02 2.853-.606 1.542-.28 1.84-.315.832.388.09.395-.327.807-1.967.486-2.307.462-3.436.813-.043.03.049.061 1.548.146.662.036h1.62l3.018.225.79.522.473.638-.08.485-1.213.62-1.64-.389-3.825-.91-1.31-.329h-.183v.11l1.093 1.068 2.003 1.81 2.508 2.33.127.578-.321.455-.34-.049-2.204-1.657-.85-.747-1.925-1.62h-.127v.17l.443.649 2.343 3.521.122 1.08-.17.353-.607.213-.668-.122-1.372-1.924-1.415-2.168-1.141-1.943-.14.08-.674 7.254-.316.37-.728.28-.607-.461-.322-.747.322-1.476.388-1.924.316-1.53.285-1.9.17-.632-.012-.042-.14.018-1.432 1.967-2.18 2.945-1.724 1.845-.413.164-.716-.37.066-.662.401-.589 2.386-3.036 1.439-1.882.929-1.086-.006-.158h-.055L4.138 18.56l-1.13.146-.485-.456.06-.746.231-.243 1.907-1.312Z"/>';
  }
  if (family === "gemini") {
    mark = '<path fill="#568af2" d="M11.04 19.32Q12 21.51 12 24q0-2.49.93-4.68.96-2.19 2.58-3.81t3.81-2.55Q21.51 12 24 12q-2.49 0-4.68-.93a12.3 12.3 0 0 1-3.81-2.58 12.3 12.3 0 0 1-2.58-3.81Q12 2.49 12 0q0 2.49-.96 4.68-.93 2.19-2.55 3.81a12.3 12.3 0 0 1-3.81 2.58Q2.49 12 0 12q2.49 0 4.68.96 2.19.93 3.81 2.55t2.55 3.81"/>';
  }
  if (family === "chatgpt") {
    size = 512;
    mark = '<path fill="currentColor" d="M196.4 185.8v-48.6c0-4.1 1.5-7.2 5.1-9.2l97.8-56.3c13.3-7.7 29.2-11.3 45.6-11.3 61.4 0 100.4 47.6 100.4 98.3 0 3.6 0 7.7-.5 11.8l-101.5-59.4c-6.1-3.6-12.3-3.6-18.4 0zm228.3 189.4V259c0-7.2-3.1-12.3-9.2-15.9L287 168.4l42-24.1c3.6-2 6.7-2 10.2 0l97.8 56.4c28.2 16.4 47.1 51.2 47.1 85 0 38.9-23 74.8-59.4 89.6zM166.2 272.8l-42-24.6c-3.6-2-5.1-5.1-5.1-9.2V126.4c0-54.8 42-96.3 98.8-96.3 21.5 0 41.5 7.2 58.4 20l-100.9 58.4c-6.1 3.6-9.2 8.7-9.2 15.9v148.5zm90.4 52.2-60.2-33.8v-71.7l60.2-33.8 60.2 33.8v71.7zm38.7 155.7c-21.5 0-41.5-7.2-58.4-20l100.9-58.4c6.1-3.6 9.2-8.7 9.2-15.9V237.9l42.5 24.6c3.6 2 5.1 5.1 5.1 9.2v112.6c0 54.8-42.5 96.3-99.3 96.3zM173.8 366.5l-97.7-56.3C47.9 293.8 29 259 29 225.2c0-39.4 23.6-74.8 59.9-89.6v116.7c0 7.2 3.1 12.3 9.2 15.9l128 74.2-42 24.1c-3.6 2-6.7 2-10.2 0zm-5.6 84c-57.9 0-100.4-43.5-100.4-97.3 0-4.1.5-8.2 1-12.3l100.9 58.4c6.1 3.6 12.3 3.6 18.4 0l128.5-74.2v48.6c0 4.1-1.5 7.2-5.1 9.2l-97.8 56.3c-13.3 7.7-29.2 11.3-45.6 11.3zm127 60.9c62 0 113.7-44 125.4-102.4 57.3-14.9 94.2-68.6 94.2-123.4 0-35.8-15.4-70.7-43-95.7 2.6-10.8 4.1-21.5 4.1-32.3 0-73.2-59.4-128-128-128-13.8 0-27.1 2-40.4 6.7-23-22.5-54.8-36.9-89.6-36.9-62 0-113.7 44-125.4 102.4-57.3 14.8-94.2 68.6-94.2 123.4 0 35.8 15.4 70.7 43 95.7-2.6 10.8-4.1 21.5-4.1 32.3 0 73.2 59.4 128 128 128 13.8 0 27.1-2 40.4-6.7 23 22.5 54.8 36.9 89.6 36.9"/>';
  }
  if (family === "metacentrum") mark = '<text x="12" y="18" text-anchor="middle" fill="currentColor" font-size="17" font-weight="600">M</text>';
  return `<svg viewBox="0 0 ${size} ${size}" width="16" height="16" aria-hidden="true">${mark}</svg>`;
}
function pickLimits(limits) {
  const now = Date.now();
  if (!Array.isArray(limits)) return "";
  const percent = n => n > 0 && n < 0.1 ? "<0.1" : n > 99.9 && n < 100 ? ">99.9" : Math.round(n * 10) / 10;
  return limits.filter(x => typeof x?.label === "string" && x.label.trim()
    && Number.isFinite(x.remaining) && x.remaining >= 0 && x.remaining <= 100
    && Number.isFinite(x.resets) && x.resets * 1000 > now && Number.isFinite(new Date(x.resets * 1000).getTime()))
    .map(x => `${x.label} · ${percent(x.remaining)}% left · resets ${euWhen(new Date(x.resets * 1000))}`).join(" / ");
}
function showPickLimits(line) {
  const limits = pickLimits(line._limits);
  const text = limits ? "Last reported · " + limits : "";
  if (line.textContent !== text) line.textContent = text;
}
function pickMenu(box, id, get, set) {
  box.innerHTML = '<summary></summary><div></div>';
  const c = CAST[id] || {name: "The " + id}, sum = box.firstChild, body = box.lastChild;
  const show = () => {
    const pick = get(), m = pick || c.now || {}, base = m.family === c.now?.family ? c.now : null;
    const model = m.model || base?.model || base?.default, effort = m.effort || base?.effort;
    const label = pick ? pickWords({family: m.family, model, effort}) : c.name + "'s default" + (c.now ? ": " + pickWords(c.now) : "");
    sum.title = label;
    sum.setAttribute("aria-label", label);
    sum.innerHTML = providerMark(m.family) + `<span>${esc(model || FAMILY[m.family] || "Default")}</span><small>${esc(effort || "Default")}</small>`;
  };
  const option = (name, value, text, cur, why, more) => {
    const label = text + (why ? " (" + why + ")" : "");
    const provider = name === "family";
    return `<label${provider ? ` title="${esc(more ? text + ": " + more : label)}"` : ""}><input type="radio" name="${name}" value="${esc(value)}"${value === cur ? " checked" : ""}${why ? " disabled" : ""}>${provider ? providerMark(value) : ""}<span>${esc(label)}</span></label>`;
  };
  box.addEventListener("keydown", e => {
    if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
    if (e.key === "Escape" && box.open) {
      e.preventDefault(); e.stopPropagation();
      body.onchange = null;   // blurring a cancelled custom model must not select it
      box.open = false; sum.focus();
    }
    if (e.target.tagName !== "INPUT") return;
    if (e.target.name === "model" && e.key === "ArrowRight") {
      e.preventDefault(); body.querySelector(".pick-efforts :checked")?.focus();
    } else if (e.target.name === "effort" && e.key === "ArrowLeft") {
      e.preventDefault(); body.querySelector('input[type="search"]').focus();
    } else if (e.target.type === "search" && (e.key === "ArrowDown" || e.key === "Enter")) {
      e.preventDefault();
      const matches = [...body.querySelectorAll('.pick-models label:not([hidden]) input:enabled')];
      const query = e.target.value.trim().toLowerCase();
      const choice = matches.find(input => input.value.toLowerCase() === query) || matches[0];
      if (e.key === "Enter") choice?.click();
      choice?.focus();
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (e.target.type === "radio") e.target.click();
      else { e.target.blur(); sum.focus(); }
    }
  });
  let request = 0;
  box.addEventListener("toggle", async () => {
    const generation = ++request;
    if (!box.open) return;
    body.innerHTML = '<span class="muted small">Loading…</span>';
    let d; try { d = await (await fetch("/api/choices/" + id)).json(); if (!d.families) throw 0; } catch (e) { if (generation !== request) return; body.innerHTML = '<span class="muted small">The Lab did not say what can be chosen.</span>'; return; }
    if (!box.open || generation !== request) return;
    const def = c.now = d.default; show();
    const p = get() || {family: def.family, model: "", effort: ""};
    body.innerHTML = `<div class="pick-grid"><fieldset class="pick-providers" aria-label="Provider">${d.families.map(f => option("family", f.id, f.name, p.family, f.why, f.more)).join("")}</fieldset>
      <fieldset class="pick-models" aria-label="Model"></fieldset>
      <fieldset class="pick-efforts"><legend>Effort</legend>${["", ...d.efforts].map(e => option("effort", e, e || "Default", p.effort || "")).join("")}</fieldset></div>
      <div class="pick-note"><div class="pick-limits" role="status"></div>For this conversation · <a href="/cast/${esc(id)}#settings">${esc(c.name)}’s defaults</a></div>`;
    const [providers, models, efforts] = body.querySelectorAll("fieldset"), value = group => group.querySelector(":checked")?.value || "";
    const fill = cur => {
      const f = d.families.find(x => x.id === value(providers));
      const line = body.querySelector(".pick-limits");
      line._limits = f?.limits;
      showPickLimits(line);
      models.disabled = !f || !!f.why;
      efforts.disabled = models.disabled;
      const name = FAMILY[f?.id] || "Provider";
      const chosen = f?.id === def.family && (def.model || def.default);
      const custom = f?.id === "metacentrum" ? 80 : ["claude", "gemini"].includes(f?.id) ? 60 : 0;
      models.innerHTML = `<legend>${esc(name)}${f?.why ? " · " + esc(f.why) : ""}</legend><input type="search" placeholder="Search models…" aria-label="Search models" autocomplete="off">
        <div class="pick-list">${[...new Set(["", ...(f?.models || []), cur])].map(m => option("model", m, m || (chosen ? "Default · " + chosen : "Default"), cur)).join("")}
        <p hidden role="status">No models found</p></div>`
        + (custom ? `<input type="text" maxlength="${custom}" aria-label="Other ${name} model" placeholder="Other ${name} model" autocomplete="off">` : "");
      models.querySelector("input[type=search]").oninput = e => {
        const q = e.target.value.trim().toLowerCase();
        let hits = 0;
        for (const row of models.querySelectorAll("label")) {
          row.hidden = !row.textContent.toLowerCase().includes(q);
          if (!row.hidden) hits++;
        }
        models.querySelector("p").hidden = hits > 0;
      };
    };
    fill(p.model || "");
    if (document.activeElement === sum) models.querySelector("input[type=search]").focus();
    body.onchange = e => {
      if (e.target.type === "search") return;
      if (providers.contains(e.target)) fill("");
      if (e.target.type === "text") fill(e.target.value.trim());
      const family = value(providers), model = value(models), effort = efforts.disabled ? "" : value(efforts);
      set(family === def.family && !model && !effort ? null : {family, model, effort}); show();
    };
  });
  show();
  return keep => { if (!keep) box.open = false; show(); };
}
for (const event of ["pointerdown", "focusin"]) document.addEventListener(event, e => {
  for (const menu of all(".owl-f .pick[open]")) if (!menu.contains(e.target)) menu.open = false;
});
// ---- the owl: questions answered by the model of her settings (Claude, Codex or Gemini, by her family in cast.json). The conversation lives in this browser tab only and is not saved.
let OWL = [], OWL_QUOTE = "", OWL_BUSY = false, OWL_DRAFT = "";   // what is typed in the owl's box, kept when the panel is built again
let OWL_GEN = 0;   // the number of this conversation: Forget begins the next, and an answer or a failure that comes back for an earlier one is dropped
try { const l = JSON.parse(sessionStorage.getItem("nb-owl") || "[]"); if (Array.isArray(l)) OWL = l; } catch (e) {}   // a wrong kind of value is an empty history
let OWL_PICK = null;   // the provider, model and effort picked for this conversation, kept and forgotten with it; the server judges it at each question
try { const p = JSON.parse(sessionStorage.getItem("nb-owl-pick") || "null"); if (p && p.family) OWL_PICK = p; } catch (e) {}
const owlKeep = () => { try { sessionStorage.setItem("nb-owl", JSON.stringify(OWL.slice(-30))); if (OWL_PICK) sessionStorage.setItem("nb-owl-pick", JSON.stringify(OWL_PICK)); else sessionStorage.removeItem("nb-owl-pick"); } catch (e) {} };
const owlPage = () => { if (typeof window.NB_MD === "string") return window.NB_MD;   // a page shown at another address (/paper/<name>) names its Markdown, for the advisors
  const p = decodeURIComponent(location.pathname).replace(/^\//, ""); return p.endsWith(".md") ? p : (p === "" ? "index.md" : ""); };
// Never use HTML from a stored question. Only the server's Markdown renderer supplies it.
const ownerText = (text, html) => html ? `<div class="prose">${html}</div>` : esc(text);
const owlQuestions = new WeakMap();
async function owlFormat() {
  const missing = OWL.filter(m => m && m.role === "you" && typeof m.text === "string" && m.text.length <= 20000 && !owlQuestions.has(m)).slice(-30);
  if (!missing.length) return;
  missing.forEach(m => owlQuestions.set(m, null));
  try {
    const r = await fetch("/api/chat-markdown", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({texts: missing.map(m => m.text)})});
    const d = await r.json();
    if (!r.ok || !Array.isArray(d.html) || d.html.length !== missing.length) return;
    missing.forEach((m, i) => owlQuestions.set(m, d.html[i]));
    if (OWL.includes(missing[0])) owlLog();
  } catch (e) {}   // the escaped original is already visible
  finally { for (const m of missing) if (owlQuestions.get(m) === null) owlQuestions.delete(m); }
}
function owlLog(sent) {
  const l = $("owl-log"); if (!l) return;
  const follow = sent || logEnd(l);
  owlFormat();
  l.innerHTML = (OWL.length ? "" : `<p class="muted small">Ask about the page you are reading, or select a passage on it and press "Ask the owl". She reads the files of the project and cannot change anything. This conversation is not saved: it is gone when you close the tab or press Forget.</p>`)
    + OWL.map(m => m.role === "you" ? `<div class="owl-q">${m.quote ? `<blockquote>${esc(m.quote)}</blockquote>` : ""}${m.pictured ? '<span class="why">Image attached for this question only</span>' : ""}${ownerText(m.text, owlQuestions.get(m))}</div>` : `<div class="owl-a${m.error ? " err" : ""}">${pic(CAST.owl ? CAST.owl.img : "owl", 30)}<div><div class="prose">${m.html || esc(m.text)}</div>${modelLine([FAMILY[m.family], m.model].filter(Boolean).join(" · "))}</div></div>`).join("")
    + (OWL_BUSY ? `<div class="owl-a">${pic(CAST.owl ? CAST.owl.img : "owl", 30)}<div class="muted">Reading…</div></div>` : "");
  logAfter(l, follow, OWL, "/chat/owl");
}
function owlQuote() { const q = $("owl-quote"); if (q) { q.hidden = !OWL_QUOTE; q.innerHTML = OWL_QUOTE ? `<span>${esc(OWL_QUOTE.slice(0, 160))}${OWL_QUOTE.length > 160 ? "…" : ""}</span><button type="button" id="owl-unq" aria-label="Drop the selected passage">×</button>` : ""; if ($("owl-unq")) $("owl-unq").addEventListener("click", () => { OWL_QUOTE = ""; owlQuote(); }); } }
// A paste stays in this tab's memory until Ask or Remove. No image bytes enter a draft, history or a later question.
let OWL_IMAGE = null, OWL_REV = 0, OWL_MENU = null;
function owlEdited(e) {
  OWL_REV++;
  if (OWL_IMAGE?.retry) {
    if (OWL_QUOTE === OWL_IMAGE.retry.quote) { OWL_QUOTE = ""; owlQuote(); }
    OWL_IMAGE = null; owlPreview();
  }
  OWL_DRAFT = draftInput("owl", e);
}
function owlPreview() {
  const box = $("owl-image"); if (!box) return;
  const x = OWL_IMAGE;
  box.hidden = !x; box.replaceChildren();
  if (!x) return;
  if (x.preview) box.append(x.preview);
  const label = document.createElement("span");
  label.textContent = x.pending ? "Preparing image…" : x.error || (OWL_PICK?.family === "chatgpt"
    ? (x.retry ? "Ask retries this image on ChatGPT. Editing the question removes the image and its original quote." : "Ask sends this image once to ChatGPT. Check it for private content.")
    : "Choose ChatGPT to attach this image, or remove it to send text alone.");
  const drop = document.createElement("button"); drop.type = "button"; drop.textContent = "Remove";
  drop.onclick = () => { OWL_REV++; OWL_IMAGE = null; owlPreview(); };
  box.append(label);
  if (x.image && OWL_PICK?.family !== "chatgpt") {
    const choose = document.createElement("button"); choose.type = "button"; choose.textContent = "Choose ChatGPT";
    choose.onclick = () => {
      if (OWL_IMAGE !== x) return;
      OWL_PICK = {family:"chatgpt"}; x.error = ""; owlKeep(); OWL_MENU?.(); owlPreview();
    };
    box.append(choose);
  }
  box.append(drop);
}
async function owlPaste(e) {
  const files = Array.from(e.clipboardData?.files || []);
  if (!files.length) return;
  e.preventDefault();
  OWL_REV++;
  const x = OWL_IMAGE = {pending:true};
  owlPreview();
  let bitmap;
  try {
    const file = files[0];
    if (files.length !== 1 || file.type !== "image/png" || file.size < 24 || file.size > 8388608) throw 0;
    const h = new DataView(await file.slice(0, 24).arrayBuffer());
    if (h.getUint32(0) !== 0x89504e47 || h.getUint32(4) !== 0x0d0a1a0a || h.getUint32(8) !== 13 || h.getUint32(12) !== 0x49484452) throw 0;
    const width = h.getUint32(16), height = h.getUint32(20);
    if (!width || !height || width > 4096 || height > 4096 || width * height > 2097152) throw 0;
    bitmap = await createImageBitmap(file);
    if (OWL_IMAGE !== x) return;
    if (bitmap.width !== width || bitmap.height !== height) throw 0;
    const c = document.createElement("canvas"); c.width = width; c.height = height;
    const ctx = c.getContext("2d"); ctx.fillStyle = "white"; ctx.fillRect(0, 0, width, height); ctx.drawImage(bitmap, 0, 0);
    const pixels = ctx.getImageData(0, 0, width, height).data;
    let bytes = "";
    for (let i = 0; i < pixels.length; i += 16384) bytes += String.fromCharCode(...pixels.subarray(i, i + 16384));
    x.image = {width, height, rgba:btoa(bytes)}; x.preview = c;
    c.setAttribute("aria-label", "Pasted image preview");
  } catch (error) { x.error = "Paste one PNG up to 8 MiB, 2,097,152 pixels and 4096 per side, or remove it to send text alone."; }
  finally { bitmap?.close(); x.pending = false; if (OWL_IMAGE === x) owlPreview(); }
}
async function owlAsk() {
  const attachment = OWL_IMAGE, image = attachment?.image, rev = OWL_REV;
  if (OWL_BUSY || (OWL_IMAGE && !image)) return;
  if (image && OWL_PICK?.family !== "chatgpt") {
    OWL_IMAGE.error = "Choose ChatGPT to send this image or remove it to send text alone."; owlPreview(); return;
  }
  const pick = OWL_PICK || undefined;
  const t = $("owl-in"), typed = t.value, text = typed.trim() || (image ? "Explain this image." : ""); if (!text && !OWL_QUOTE) return;
  // History navigation and drawer rebuilds can replace the text without firing input.
  if (attachment?.retry && (attachment.retry.typed !== typed || attachment.retry.quote !== OWL_QUOTE)) {
    attachment.error = "This image belongs to the failed question. Restore that question or remove the image before asking.";
    owlPreview(); return;
  }
  const history = OWL.filter(m => !m.error).map(m => ({role: m.role, text: m.text, family: m.family, model: m.model})), quote = OWL_QUOTE;
  if (image) { OWL_IMAGE = null; owlPreview(); }
  const gen = OWL_GEN; OWL.push({role: "you", text: text || "Explain this passage.", automatic: !typed.trim(), quote, pictured: image ? true : undefined}); t.value = OWL_DRAFT = draftDrop("owl", typed); OWL_QUOTE = ""; OWL_BUSY = true; owlQuote(); owlLog(true);
  let failed = false;
  try {
    const r = await fetch("/api/ask", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({page: decodeURIComponent(location.pathname), selection: quote, question: text, history, pick, image})}), d = await r.json();
    if (gen !== OWL_GEN) return;
    failed = !answered(r, d, "text");   // an answer carries text
    OWL.push(failed ? {role: "owl", text: "I could not answer: " + (d.error || "no answer"), error: true} : {role: "owl", text: d.text, html: d.html, model: d.model, family: d.family});
  } catch (e) { if (gen !== OWL_GEN) return; failed = true; OWL.push({role: "owl", text: "I could not reach the Lab's server.", error: true}); }
  OWL_BUSY = false; owlKeep(); owlLog();
  // Restore the whole failed question together. Never join its quote or picture to a newer draft.
  if (failed && !OWL_DRAFT && !OWL_IMAGE && !OWL_QUOTE && !$("owl-in")?.value && rev === OWL_REV) {
    if (!draftGet("owl")) {
      if (attachment) { attachment.retry = {typed, quote}; attachment.error = ""; }
      OWL_IMAGE = attachment; OWL_QUOTE = quote; owlPreview(); owlQuote();
      draftSet("owl", typed);
    }
    OWL_DRAFT = typed;
    const n = $("owl-in"); if (n) n.value = typed;
  }
}
function owlBuild() {
  $("drawer-t").textContent = "Ask the owl";
  $("drawer-b").innerHTML = `<div class="owl"><div id="owl-log" class="owl-log"></div><div id="owl-quote" class="owl-quote" hidden></div>
    <div id="owl-image" class="owl-quote" role="status" hidden></div>
    <form id="owl-form"><textarea id="owl-in" rows="3" placeholder="Ask about this page or paste a PNG for ChatGPT…"></textarea><div class="owl-f"><button type="button" id="owl-forget">Forget</button><details class="pick"></details><button type="submit">Ask</button></div></form></div>`;
  $("owl-form").addEventListener("submit", e => { e.preventDefault(); owlAsk(); });
  $("owl-in").value = OWL_DRAFT || (OWL_DRAFT = draftGet("owl")); $("owl-in").addEventListener("input", owlEdited);
  $("owl-in").addEventListener("paste", owlPaste); owlPreview();
  chatKeys($("owl-in"), owlAsk);
  // Older session entries lack the automatic flag. Only those need the placeholder check.
  histKeys($("owl-in"), () => OWL.filter(m => m.role === "you" && m.text &&
    !(m.automatic ?? ((m.quote && m.text === "Explain this passage.") || (m.pictured && m.text === "Explain this image.")))).map(m => m.text));
  const unpick = OWL_MENU = pickMenu($("owl-form").querySelector(".pick"), "owl", () => OWL_PICK, p => { OWL_PICK = p; if (OWL_IMAGE?.image) { OWL_IMAGE.error = ""; owlPreview(); } owlKeep(); });
  $("owl-forget").addEventListener("click", () => {
    const box = $("owl-in");
    if (box._h?.shown === box.value) box.value = box._h.draft;
    box._h = null;
    OWL = []; OWL_PICK = null; OWL_IMAGE = null; owlPreview(); OWL_GEN++; OWL_BUSY = false; owlKeep(); owlLog(); unpick();
  });
  owlQuote(); owlLog();
}
// Under a selected passage: ask the owl, discuss with the Arithmancer, ask the Librarian.
addEventListener("mouseup", e => {
  const b = $("owl-sel"); if (!b || e.target.closest("#owl-sel")) return;
  if (e.button !== 0) { b.hidden = true; return; }
  setTimeout(() => {
    const sel = getSelection(), txt = sel ? sel.toString().trim() : "", main = own(".main");
    if (txt.length < 3 || !main || !sel.rangeCount || !main.contains(sel.anchorNode)) { b.hidden = true; return; }
    const r = sel.getRangeAt(0).getBoundingClientRect(); b.hidden = false; b.dataset.q = txt;
    const v = window.visualViewport || {offsetLeft: 0, offsetTop: 0, width: innerWidth, height: innerHeight};
    b.style.maxWidth = Math.max(0, v.width - 16) + "px";
    b.style.maxHeight = Math.max(0, v.height - 16) + "px";
    const left = v.offsetLeft + 8, top = v.offsetTop + 8;
    const rightmost = v.offsetLeft + v.width - b.offsetWidth - 8, lowest = v.offsetTop + v.height - b.offsetHeight - 8;
    const above = r.top - b.offsetHeight - 6, below = r.bottom + 6;
    const y = below > lowest && above >= top ? above : below;
    b.style.left = scrollX + Math.max(left, Math.min(r.left, rightmost)) + "px";
    b.style.top = scrollY + Math.max(top, Math.min(y, lowest)) + "px";
  }, 0);
});
document.addEventListener("click", async e => {
  const c = e.target.closest("#owl-sel [data-sel]"); if (!c || !mine(c)) return;
  const b = $("owl-sel"), q = b.dataset.q || "", who = c.dataset.sel; b.hidden = true;
  if (who === "owl") { OWL_REV++; OWL_QUOTE = q; if (OPEN !== "owl") openDrawer("owl"); owlQuote(); if ($("owl-in")) $("owl-in").focus(); return; }
  const d = await advPost(who, "new", {quote: q, page: owlPage()});   // a new thread of that advisor, with the passage quoted and the page named
  if (d.thread) advOpen(who, d.thread); else if (d.error) alert(d.error);
});
// ---- the Archmage: a chat with Claude Code, run by the Lab's server. The conversation is kept there.
let ARCH = null, ARCH_T = null, ARCH_SHOW = null, ARCH_DRAFT = "";   // what is typed in the box, kept when the panel is built again
const mins = t => { const s = Math.max(0, Date.now() / 1000 - t); return s < 90 ? Math.round(s) + " s" : Math.round(s / 60) + " min"; };
// The trace of one turn: what he read, what he was refused, whom he sent and why, in order. The rows come from the server.
const RULING = {fine: "good", "may launch": "good", flag: "warn", "not yet": "warn", "return": "bad"};
const dur = s => s % 86400 === 0 ? s / 86400 + "d" : s % 3600 === 0 ? s / 3600 + "h" : s % 60 === 0 ? s / 60 + "min" : (s >= 60 ? Math.floor(s / 60) + "min " : "") + s % 60 + "s";
const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");
const secs = s => s == null ? "" : s < 90 ? Math.max(1, Math.round(s)) + " s" : s < 5400 ? Math.round(s / 60) + " min" : (s / 3600).toFixed(1) + " h";
const mono = t => `<span class="mono">${esc(String(t).length > 90 ? String(t).slice(0, 89) + "…" : t)}</span>`;
function traceWhy(r) {
  if (r.sent_by === "rule") return `because of a rule: <b>${esc(r.because || "not named")}</b>`;
  if (r.sent_by === "you") return "you asked for it from its page";
  if (isAdvisor(r.sent_by)) return "sent by " + esc(CAST[r.sent_by].name.replace(/^T/, "t"));
  return r.because ? esc(r.because) : "his own decision";
}
// A step the Lab refused in an advisor's run: who tried what, and the reason the check gave.
function refusedAdv(r) {
  const who = r.agent ? "A Searcher" : "", t = r.tool || "", w = mono(r.what || "?"), sub = who ? who + " tried" : "Tried";
  const what = t === "WebSearch" ? `${sub} to search the web for ${w}` : t === "WebFetch" ? `${sub} to open ${w}` : t === "Bash" ? `${sub} to run ${w}` : /Edit|Write/.test(t) ? `${sub} to change ${w}`
    : /^(Agent|Task)$/.test(t) ? `${sub} to start a helper of the type ${w}` : `${sub} to use the tool ${esc(t || "?")}${r.what ? " on " + w : ""}`;
  return what + `<span class="why">${r.by === "claude" ? "Claude Code's own check refused it." : r.private ? (/^the list of private words in /.test(r.why) ? "The private_words list in lab.json could not be read, so nothing was sent." : "It contained a private word, so nothing was sent.") : "Refused by the Lab" + (r.why ? ": " + esc(r.why) : "") + "."}</span>`;
}
function traceRow(r, adv) {
  const li = (k, ico, t, no) => `<li><span class="k${no ? " no" : ""}">${k}</span>${ico}<span class="t">${t}</span></li>`, ico = (c, no) => `<span class="ico${no ? " no" : ""}">${c}</span>`;
  if (r.k === "read") { const w = r.what || []; return li("read", ico("▤"), w.slice(0, 3).map(mono).join(", ") + (w.length > 3 ? " and " + (w.length - 3) + " more" : "")); }
  if (r.k === "refused" && adv) return li("refused", ico("⛨", 1), refusedAdv(r), 1);
  if (r.k === "refused") {
    const what = r.tool === "Bash" ? `Tried to run ${mono(r.what || "a command")} himself` : /Edit|Write/.test(r.tool || "") ? `Tried to change ${mono(r.what || "a file")} himself`
      : /^(Agent|Task)$/.test(r.tool || "") ? `Tried to start a helper of the type ${mono(r.what || "?")}` : `Tried to use the tool ${esc(r.tool || "?")}${r.what ? " on " + mono(r.what) : ""}`;
    return li("refused", ico("⛨", 1), `${what}<span class="why">${r.by === "claude" ? "Claude Code's own check refused it." : "The Lab told him to send a Hand."}</span>`, 1);
  }
  if (r.k === "sent" || r.k === "writer" || r.k === "started") {
    const c = CAST[r.who], face = c ? pic(faceOf(r), 24, `class="${c.gpt ? "gpt" : ""}" alt=""`) : ico("◇");
    const name = helperName(r), what = r.desc || r.name || "";
    const st = r.status || "", cls = /running|working/.test(st) ? "mid" : /done|completed/.test(st) ? "good" : /waiting|still/.test(st) ? "warn" : "bad";
    const pills = (r.ruling ? `<span class="pill ${RULING[r.ruling] || "mid"}">${esc(r.ruling)}</span> ` : "") + (st ? `<span class="pill ${cls}">${esc(st === "running" ? "working" : st)}${r.seconds != null ? ", " + secs(r.seconds) : ""}</span>` : "");
    return li(r.k === "started" ? "started" : "sent", face, `${esc(name)}${what ? ": " + esc(what) : ""} ${pills}${r.doing ? `<span class="why">${mdi(r.doing)}</span>` : ""}${r.reason ? `<span class="why">${mdi(r.reason)}</span>` : ""}<span class="why">${traceWhy(r)}${onSite(r.link) ? ` · <a href="${esc(r.link)}">report</a>` : ""}</span>`);
  }
  if (r.k === "ran") return li("ran", ico("›"), mono(r.what || ""));
  if (r.k === "job") return li("job", ico("⇢"), r.what === "continue" ? `Sent job ${esc(r.desc || "?")} back to its Hand with a follow-up` : `Handed a job to the Lab: ${esc(r.desc || "")}<span class="why">it runs on its own; he is woken when it ends</span>`);
  return li("did", ico("·"), esc(r.tool || "") + (r.what ? " " + mono(r.what) : ""));
}
function traceSum(rows) {
  const n = f => rows.filter(f).length, h = n(r => r.who === "worker"), v = n(r => (CAST[r.who] || {}).kind === "reviewer"), w = n(r => r.k === "writer"), x = n(r => r.k === "refused"), q = n(r => r.who === "searcher");
  return plural(rows.length, "step") + (h ? " · " + plural(h, "Hand") : "") + (q ? " · " + plural(q, "Searcher") : "") + (v ? " · " + plural(v, "reviewer") : "") + (w ? " · the Writer" : "") + (x ? ` · <span class="no">${x} refused</span>` : "");
}
const TRACE_OPEN = new Set(), TRACE_ASK = /[?&]trace=open/.test(location.search);   // which traces the reader unfolded; ?trace=open unfolds the newest
let LIVE_SHUT = false;
function traceHtml(rows, key, open, adv, turn) {
  if (!rows || !rows.length) return "";
  return `<details class="trace" data-tk="${esc(key)}"${open ? " open" : ""}><summary>${traceSum(rows)}</summary><ul class="steps">${rows.map(r => traceRow(r, adv)).join("")}${runPage(turn) ? `<li><span class="k"></span><span></span><span class="t"><a href="${runPage(turn)}">all steps</a></span></li>` : ""}</ul></details>`;
}
function traceLive() {   // the step he is on, for how long, and how long the turn has run
  const rows = ARCH.trace || [], at = ARCH.activity_t || ARCH.since, long = Date.now() / 1000 - at > 20;
  const now = `<li><span class="k">now</span><span class="ico"><i class="ring on"></i></span><span class="t">${esc(ARCH.activity || "Thinking")}${long ? ` · for <span data-since="${at}">${mins(at)}</span>` : ""} · turn <span id="arch-since" data-since="${ARCH.since}">${mins(ARCH.since)}</span></span></li>`;
  return `<details class="trace live" data-tk="live"${LIVE_SHUT ? "" : " open"}><summary><i class="ring on"></i> ${rows.length ? traceSum(rows) : "working"}</summary><ul class="steps">${rows.map(r => traceRow(r)).join("")}${now}</ul></details>`;
}
document.addEventListener("toggle", e => { const d = e.target; if (!d.matches || !d.matches("details.jobs-fold") || !mine(d)) return; const f = objGet("nb-fold"); f["arch-jobs"] = d.open; objPut("nb-fold", f); }, true);
document.addEventListener("toggle", e => { const d = e.target; if (!d.matches || !d.matches("details.trace") || !mine(d)) return; if (d.dataset.tk === "live") LIVE_SHUT = !d.open; else d.open ? TRACE_OPEN.add(d.dataset.tk) : TRACE_OPEN.delete(d.dataset.tk); }, true);
// The jobs he handed to the Lab (tools/send.py), one line each under the conversation: name, how long, the step it is on.
const JOB_SURE = new Set();
function jobsHtml() {
  const J = ARCH.jobs || []; if (!J.length) return "";
  const row = j => {
    const run = j.status === "running", face = pic(faceOf({who: "worker", task: j.task}), 24, 'alt=""');
    const st = run ? `running <span data-since="${Number(j.started) || 0}">${mins(Number(j.started) || 0)}</span>` : `waiting to start · <span data-since="${Number(j.queued) || 0}">${mins(Number(j.queued) || 0)}</span>`;
    const step = j.stopping ? "stopping…" : run && j.step ? `${esc(j.step)}${j.step_t ? ` · <span data-since="${Number(j.step_t) || 0}">${mins(Number(j.step_t) || 0)}</span>` : ""}` : "";
    return `<div class="job" data-job="${esc(j.id)}">${face}<div class="job-t"><b>${runPage(j.id) ? `<a href="${runPage(j.id)}">${esc(j.name || j.id)}</a>` : esc(j.name || j.id)}</b> <span class="muted">${j.model ? esc(j.model === "inherit" ? "Claude Code's default" : j.model) + " · " : ""}${st}</span>${step ? `<div class="job-s"><i class="ring on"></i> ${step}</div>` : ""}</div>`
      + (j.stopping ? "" : `<button type="button" class="quiet job-stop" data-stop="${esc(j.id)}" title="Stop this job; the Archmage is told that you stopped it">${JOB_SURE.has(j.id) ? "Stop it? Press again" : "Stop"}</button>`) + `</div>`;
  }, T = Math.min(...J.map(j => Number(j.started) || Number(j.queued) || 0).filter(Boolean), Infinity);
  return `<details class="jobs-fold"${objGet("nb-fold")["arch-jobs"] ? " open" : ""}><summary title="He is woken when ${J.length === 1 ? "it ends" : "each ends"}">${plural(J.length, "job")} he sent${T < Infinity ? ` · longest <span data-since="${T}">${mins(T)}</span>` : ""}</summary>${J.filter(j => !j.stopping).map(row).join("")}</details>` + J.filter(j => j.stopping).map(row).join("");
}
function sinceTick(root) { (root || document).querySelectorAll("[data-since]").forEach(x => { x.textContent = mins(+x.dataset.since); }); }
// Your message, written by the app when you clicked "Have it finished" on the list of what needs you.
const finishQ = m => `<div class="owl-q by-button"><div class="why"><span class="corner btn" title="Written by the app from the item you clicked">✓</span> Sent by your click on <b>Have it finished</b></div>${esc(m.headline || "")}<details class="rule-text"><summary>The message</summary>${esc(m.text)}</details></div>`;
// Under an answer, outside what the agent wrote: the model that wrote it (or is writing it) and how long it took.
const modelLine = (m, s, more) => m ? `<div class="small muted">${esc(m)}${s != null ? " · " + secs(s) : ""}${more ? " · " + esc(more) : ""}</div>` : "";
const compactHtml = list => (Array.isArray(list) ? list : []).map(c => {
  if (!c || typeof c !== "object") return "";
  const label = typeof c.label === "string" && c.label ? c.label : "Context compacted";
  const when = typeof c.at === "number" && c.at > 0 && c.at < 1e11 ? ` · ${dayOf(c.at)}` : "";
  return `<div class="compact-mark" role="note"><span>${esc(label)}${esc(when)}</span></div>`;
}).join("");
// A press may span a poll. A new turn gets a different button, and the old one never targets its successor.
function turnStop(turn, id, tid) {
  const prev = $(id ? "adv-stop" : "arch-stop");
  if (!prev || prev.dataset.turn === turn) return;
  const b = prev.cloneNode(true);
  b.hidden = !turn;
  b.dataset.turn = turn;
  if (turn) b.addEventListener("click", async () => {
    if (!b.isConnected) return;
    if (!id) return archPost("/api/archmage/stop", {turn});
    const d = await advPost(id, "stop", {thread: tid, turn});
    if (!advHere(id, tid)) return;
    if (d.error) return alert(d.error);
    advLoad(id);
  });
  prev.replaceWith(b);
}
let ARCH_ID = "main", ARCH_SEQ = 0;
const archDraftKey = id => id === "main" ? "arch" : "arch:" + id;
const archDrafts = new Map();
const archBody = (id, body) => id === "main" ? body : {...body, thread: id};
function archSwitch(id) {
  if (id === ARCH_ID || OPEN !== "archmage") return;
  archDrafts.set(ARCH_ID, ARCH_DRAFT);
  ARCH_ID = id; ARCH = false;
  ARCH_DRAFT = archDrafts.get(id) || draftGet(archDraftKey(id));
  archBuild();
}
function archChoices(list, threads) {
  if (!list || !threads) return;
  const current = threads.find(t => t.id === ARCH_ID);
  if (!current) return;
  const archive = $("arch-archive");
  archive.disabled = !!archive.pending || (!current.archived && !!(current.busy || current.waiting));
  const choices = JSON.stringify(threads);
  if (list.dataset.n === choices) return;
  const initial = !list.dataset.n;
  list.dataset.n = choices;
  if (!$("arch-title-in")) $("arch-title").textContent = current.title;
  archive.textContent = current.archived ? "Restore" : "Archive";
  $("arch-rename").disabled = false;
  const focus = list.contains(document.activeElement) && document.activeElement.dataset.chatId;
  const main = threads.find(t => t.id === "main");
  const review = main?.review_count ? ` · <span class="pill warn">${plural(main.review_count, "job")} to review</span>` : "";
  const row = t => {
    const notices = t.id === "main" ? (t.title === "Main" ? "" : "Main · ") + "Lab notices" + review + " · " : "";
    const status = t.busy ? '<i class="ring on"></i> working · ' : t.waiting ? t.waiting + " waiting · " : "";
    const selected = t.id === ARCH_ID;
    return `<li><button type="button" class="th${selected ? " on" : ""}" data-chat-id="${esc(t.id)}"${selected ? ' aria-current="true"' : ""}><b>${esc(t.title)}</b><span class="muted small">${notices}${status}${t.updated ? dayOf(t.updated) + " · " : ""}${plural(t.n, "message")}</span></button></li>`;
  };
  const open = list.querySelector("details")?.open ?? current.archived;
  const live = threads.filter(t => !t.archived), old = threads.filter(t => t.archived);
  const activity = old.some(t => t.busy) ? " · working" : old.some(t => t.waiting) ? " · waiting" : "";
  list.innerHTML = `<h3>Threads</h3><ul class="adv-threads">${live.map(row).join("")}</ul>
    ${old.length ? `<details${open ? " open" : ""}><summary>${plural(old.length, "archived thread")}${main?.archived ? " · Main" + review : ""}${activity}</summary><ul class="adv-threads">${old.map(row).join("")}</ul></details>` : ""}`;
  if (initial) list.querySelector(".on")?.scrollIntoView({block:"nearest"});
  if (focus) list.querySelector(`[data-chat-id="${focus}"]`)?.focus({preventScroll:true});
}
function archLog(sent) {
  const l = $("arch-log"); if (!l || !ARCH) return;
  archChoices($("arch-list"), ARCH.threads);
  const jb = $("arch-jobs"); if (jb) { const js = JSON.stringify((ARCH.jobs || []).map(j => [j, JOB_SURE.has(j.id)])); if (jb.dataset.n !== js) { jb.dataset.n = js; jb.innerHTML = jobsHtml(); jb.hidden = !(ARCH.jobs || []).length; } }
  const follow = sent || logEnd(l), n = l.dataset.n, sig = JSON.stringify([ARCH.fresh, ARCH.review_jobs]) + "|" + ARCH.chat.length + "|" + JSON.stringify(ARCH.chat[ARCH.chat.length - 1] || 0) + "|" + ARCH.busy + "|" + ARCH.activity + "|" + ARCH.activity_t + "|" + (ARCH.partial || "").length + "|" + JSON.stringify(ARCH.trace || []) + "|" + JSON.stringify(ARCH.waiting || []) + "|" + ARCH.run_model + "|" + JSON.stringify(ARCH.run_compactions || []) + "|" + JSON.stringify(ARCH.model) + "|" + JSON.stringify(ARCH.pick) + "|" + ARCH.turn;
  sinceTick(jb);
  if (n === sig) { sinceTick(l); return; }
  l.dataset.n = sig;
  if (CAST.main && ARCH.model) CAST.main.now = ARCH.model; if (ARCH_SHOW) ARCH_SHOW(true);
  const last = ARCH.chat.length - 1, tk = (m, i) => m.turn || "m" + i;
  if (TRACE_ASK && !ARCH.busy && last >= 0 && !l.dataset.asked) { l.dataset.asked = 1; TRACE_OPEN.add(tk(ARCH.chat[last], last)); }
  l.innerHTML = (ARCH.chat.length ? "" : `<p class="muted small">The Archmage is the main agent. He can read and change the project, run commands, use the machines and start the reviewers. Nobody approves his steps here; he works in the permission mode set on <a href="/cast/main#settings">his page</a>. New thread keeps this chat in the list. He does not know what was said in the terminal.</p>`)
    + ARCH.chat.map((m, i) => m.role === "you" ? (m.rule ? `<div class="owl-q by-rule"><div class="why"><span class="corner rule">§</span> Started by a rule, not written by you: <b>${esc(m.rule)}</b></div>${m.headline ? `${esc(m.headline)}<details class="rule-text"><summary>What the Lab told him</summary>${esc(m.text)}</details>` : esc(m.text)}</div>` : m.via === "finish" ? finishQ(m) : `<div class="owl-q">${ownerText(m.text, m.html)}</div>`) : `${compactHtml(m.compactions)}<div class="owl-a${m.error ? " err" : ""}">${pic(CAST.main ? CAST.main.img : "archmage", 30)}<div><div class="prose">${m.html || esc(m.text)}</div>${modelLine(m.model, m.seconds)}${traceHtml(m.trace, tk(m, i), TRACE_OPEN.has(tk(m, i)), null, m.turn)}</div></div>`).join("")
    + (ARCH.fresh ? '<p class="muted small">History is preserved here. The next turn starts a fresh provider session. Include any earlier context you need.</p>' : "")
    + (ARCH.review_jobs || []).map(id => '<p class="small">Delivery could not be verified. <a href="' + runPage(id) + '">Review job ' + esc(id) + '</a> and send any needed details to the right conversation.</p>').join("")
    + (ARCH.busy ? `${compactHtml(ARCH.run_compactions)}<div class="owl-a">${pic(CAST.main ? CAST.main.img : "archmage", 30)}<div>${ARCH.partial ? `<div class="prose muted">${ARCH.partial}</div>` : ""}${modelLine(ARCH.run_model)}${traceLive()}</div></div>` : "")
    + (ARCH.waiting || []).map(w => `<div class="owl-q waiting"><div class="why"><span class="pill warn">${w.verified === false ? "Unverified · resend to deliver" : "waiting"}</span> <button type="button" class="quiet" data-unwait="${esc(w.id || "")}" title="Take this message back; it has not been delivered">Remove</button></div>${w.via === "finish" ? `${esc(w.headline || "")}<details class="rule-text"><summary>The message</summary>${esc(w.text)}</details>` : ownerText(w.text, w.html)}</div>`).join("");
  logAfter(l, follow, ARCH.chat.concat(ARCH.busy ? [null] : [], ARCH.waiting || []), chatUrl("archmage"));
  turnStop(ARCH.busy && ARCH.turn || "");   // the input is never locked: a message written during a turn waits and is delivered after it
  if ($("arch-in")) $("arch-in").placeholder = ARCH.busy ? "He is working; what you write now waits and is delivered when he is done…" : "Tell the Archmage what to do, or ask him…";
}
async function archLoad() { const id = ARCH_ID, seq = ++ARCH_SEQ;
  try {
    const d = await (await fetch("/api/archmage" + (id === "main" ? "" : "?thread=" + encodeURIComponent(id)))).json();
    if (seq !== ARCH_SEQ || id !== ARCH_ID) return;
    if (d.thread && d.thread !== id) return archSwitch("main");
    ARCH = d; archLog(); } catch (e) {} clearTimeout(ARCH_T); if (OPEN === "archmage") ARCH_T = setTimeout(archLoad, ARCH && (ARCH.busy || (ARCH.jobs || []).length || (ARCH.waiting || []).length) ? 2000 : 8000); }
async function archPost(url, body, has, agent) { try { const r = await fetch(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {}), agent}), d = await r.json(); if (d.error) alert(d.error); return answered(r, d, has) ? d : null; } catch (e) {} finally { archLoad(); } }   // the answer, or nothing when it is no success
function archSend() { const t = $("arch-in"), typed = t.value, text = typed.trim(), ag = pressed(), id = ARCH_ID, key = archDraftKey(id), pick = ARCH && ARCH.pick || null; if (!text || ARCH === false) return; t.value = ARCH_DRAFT = draftDrop(key, typed);
  const thread = ARCH, message = {text};
  if (thread) {
    if (thread.busy || (thread.threads || []).some(t => t.busy || t.waiting) || (thread.waiting || []).some(w => w.verified !== false)) {
      thread.waiting = (thread.waiting || []).concat(message);
    } else {
      message.role = "you"; thread.chat.push(message); thread.busy = true;
      thread.since = thread.activity_t = Date.now() / 1000; thread.activity = ""; thread.partial = "";
    }
    archLog(true);
  }
  Promise.resolve(PICKING[key]).then(no => no ? null : archPost("/api/archmage", archBody(id, {text, pick}), "chat", ag)).then(d => {
    if (d) return;
    if (thread && ARCH === thread) {   // Never roll back a newer poll or another conversation.
      if (message.role) { thread.chat = thread.chat.filter(m => m !== message); thread.busy = false; }
      else thread.waiting = thread.waiting.filter(w => w !== message);
      archLog();
    }
    if (id === ARCH_ID ? ARCH_DRAFT : archDrafts.get(id)) return;
    if (!draftGet(key)) draftSet(key, typed);
    if (id !== ARCH_ID) { archDrafts.set(id, typed); return; }
    ARCH_DRAFT = typed;
    const n = $("arch-in"); if (n && !n.value) n.value = typed;
  });
}
function archBuild() {
  if (PAGE_CHAT && location.protocol !== "file:" && location.pathname !== chatUrl("archmage")) history.replaceState(null, "", chatUrl("archmage"));
  else applySize();
  $("drawer-t").textContent = "The Archmage";
  $("drawer-b").innerHTML = `<div class="arch-chat"><div class="arch-layout"><nav class="adv" aria-label="Archmage threads">
    <button type="button" class="quiet" id="arch-return">‹ Back to chat</button>
    <form class="adv-new" id="arch-create"><input type="text" aria-label="Topic of a new thread" id="arch-topic" placeholder="Topic of a new thread" maxlength="100" autocomplete="off"><button type="submit" id="arch-new">New thread</button></form>
    <div id="arch-list"></div></nav><div class="owl adv">
    <div class="adv-head"><button type="button" id="arch-back">‹ Threads</button><b id="arch-title"></b><span><button type="button" id="arch-rename" class="quiet" disabled>Rename</button><button type="button" id="arch-archive" class="quiet" disabled>Archive</button></span></div><div id="arch-log" class="owl-log"></div>
    <div id="arch-jobs" class="arch-jobs" hidden></div>
    <form id="arch-form"><textarea id="arch-in" rows="3" placeholder="Tell the Archmage what to do, or ask him…"></textarea><div class="owl-f"><details class="pick"></details><span><button type="button" id="arch-stop" hidden>Stop</button> <button type="submit" id="arch-send">Send</button></span></div></form></div></div></div>`;
  const layout = $("arch-list").closest(".arch-layout");
  $("arch-back").onclick = () => { layout.classList.add("browse"); $("arch-topic").focus(); };
  $("arch-return").onclick = () => { layout.classList.remove("browse"); $("arch-in").focus(); };
  $("arch-list").onclick = e => {
    const b = e.target.closest("button[data-chat-id]");
    if (!b) return;
    layout.classList.remove("browse");
    archSwitch(b.dataset.chatId);
    $("arch-in")?.focus();
  };
  $("arch-archive").onclick = async e => {
    const current = ARCH?.threads?.find(t => t.id === ARCH_ID);
    const b = e.currentTarget;
    if (!current || b.disabled) return;
    b.pending = b.disabled = true;
    const d = await archPost("/api/archmage/archive", {thread: current.id, archived: !current.archived}, "ok");
    if (b.isConnected) {
      b.pending = false;
      archChoices($("arch-list"), ARCH?.threads);
      if (d && !current.archived) layout.classList.add("browse");
    }
  };
  $("arch-rename").onclick = () => {
    const h = $("arch-title"), id = ARCH_ID;
    if ($("arch-title-in")) return;
    const input = document.createElement("input"), was = h.textContent;
    input.id = "arch-title-in"; input.maxLength = 100; input.value = was;
    input.setAttribute("aria-label", "Thread title");
    h.replaceChildren(input); input.focus(); input.select();
    input.onkeydown = e => {
      if (e.key === "Escape") { e.stopPropagation(); input.value = was; }
      else if (e.key !== "Enter" || e.isComposing) return;
      e.preventDefault(); input.blur(); $("arch-rename")?.focus();
    };
    input.onblur = () => {
      const title = input.value.trim();
      h.textContent = ARCH?.threads?.find(t => t.id === id)?.title || was;
      if (title && title !== was) archPost("/api/archmage/rename", {thread: id, title, was}, "ok");
    };
  };
  $("arch-form").addEventListener("submit", e => { e.preventDefault(); archSend(); });
  $("arch-in").value = ARCH_DRAFT || (ARCH_DRAFT = draftGet(archDraftKey(ARCH_ID))); $("arch-in").addEventListener("input", e => { ARCH_DRAFT = draftInput(archDraftKey(ARCH_ID), e); });
  chatKeys($("arch-in"), archSend);
  histKeys($("arch-in"), () => (ARCH ? ARCH.chat.filter(m => m.role === "you" && !m.rule && !m.via && m.text) : []).map(m => m.text));   // ponytail: messages still in ARCH.waiting are stepped once delivered
  ARCH_SHOW = pickMenu($("arch-form").querySelector(".pick"), "main", () => ARCH && ARCH.pick, p => {   // kept by the server; as in a thread of an advisor (advBuild)
    const id = ARCH_ID, key = archDraftKey(id), ag = pressed(), put = () => { if (id === ARCH_ID && ARCH) ARCH.pick = p; }; put();
    const now = PICKING[key] = Promise.resolve(PICKING[key]).then(() => archPost("/api/archmage/pick", archBody(id, {pick: p}), "chat", ag)).then(async d => {
      if (id !== ARCH_ID) { if (PICKING[key] === now) delete PICKING[key]; return !d; }
      if (!d) { ARCH = false; const l = $("arch-log"); if (l) l.dataset.n = ""; await archLoad(); }   // what the server holds, not what was refused; until that is known (false) nothing can be sent
      if (PICKING[key] === now) { delete PICKING[key]; if (d) put(); if (id === ARCH_ID) ARCH_SHOW(!!d); }
      return !d; }); });
  $("arch-log").addEventListener("click", e => { const b = e.target.closest("[data-unwait]"); if (b && mine(b)) { b.disabled = true; archPost("/api/archmage/unwait", archBody(ARCH_ID, {id: b.dataset.unwait})); } });
  $("arch-jobs").addEventListener("click", e => { const b = e.target.closest("[data-stop]"); if (!b || !mine(b)) return; const id = b.dataset.stop;
    if (!JOB_SURE.has(id)) { JOB_SURE.add(id); archLog(); setTimeout(() => { JOB_SURE.delete(id); archLog(); }, 4000); return; }
    JOB_SURE.delete(id); b.disabled = true; archPost(`/api/jobs/${id}/stop`); });
  $("arch-create").addEventListener("submit", async e => {
    e.preventDefault();
    const button = $("arch-new"), title = $("arch-topic").value.trim();
    if (button.disabled) return;
    button.disabled = true;
    const d = await archPost("/api/archmage/new", title ? {title} : {});
    button.disabled = false;
    if (d && button.isConnected) { ARCH_SHOW(); if (d.thread) archSwitch(d.thread); }
  });
  archLoad();
}
// ---- the advisors (the Librarian, the Arithmancer): chats with Claude Code, kept by the server as threads, one per topic
const ADV = {};   // per advisor: {tid: the open thread or null for the list, list, thread, timer}
const advOf = () => OPEN && OPEN.startsWith("adv:") ? OPEN.slice(4) : null;
const advSt = id => ADV[id] || (ADV[id] = {tid: (() => { try { return sessionStorage.getItem("nb-adv-" + id) || null; } catch (e) { return null; } })(), list: null, thread: null, t: null, draft: Object.create(null)});
async function advPost(id, act, body, agent) { try { const r = await fetch(`/api/advisor/${id}/${act}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {}), agent}), d = await r.json(); return answered(r, d, "ok") ? d : {...d, error: d.error || "The Lab's server could not do it."}; } catch (e) { return {error: "The Lab's server did not answer."}; } }   // every success says ok
// A usage pause recorded by mistake: the owner takes it back and the held runs start again.
document.addEventListener("click", async e => {
  const b = e.target.closest("button[data-pause-clear]");
  if (!b || !mine(b) || b.disabled) return;
  b.disabled = true;
  if (!await archPost("/api/usage-pause/clear", {family: b.dataset.pauseClear}, "ok")) b.disabled = false;
  if (OPEN === "work") load();
});
// The work drawer and /run share this button. A redraw cancels the confirmation along with its old target.
document.addEventListener("click", async e => {
  const b = e.target.closest("button[data-run-stop]");
  if (!b || !mine(b) || b.disabled) return;
  const {route, body} = JSON.parse(b.dataset.runStop), advisor = /^\/api\/advisor\/([a-z]+)\/stop$/.exec(route);
  if (!advisor && route !== "/api/archmage/stop" && !/^\/api\/(?:jobs\/j[0-9a-f]{7}|rules\/[0-9a-f]{12})\/stop$/.test(route)) return;
  if (!b.dataset.sure) {
    b.dataset.sure = "yes"; b.textContent = "Stop it? Press again";
    setTimeout(() => { if (!b.disabled) { delete b.dataset.sure; b.textContent = "Stop"; } }, 4000);
    return;
  }
  b.disabled = true; b.textContent = "Stopping…";
  const d = advisor ? await advPost(advisor[1], "stop", body) : await archPost(route, body, "ok");
  if (advisor && d.error) alert(d.error);
  if (!d || d.error) { delete b.dataset.sure; b.disabled = false; b.textContent = "Stop"; }
  if (OPEN === "work") load();
});
const advHere = (id, tid) => advOf() === id && advSt(id).tid === tid;   // an answer that comes back after another conversation was opened is dropped
function advOpen(id, tid) {
  if (PAGE_CHAT && PAGE_CHAT !== "adv:" + id) { window.open("/chat/" + id + (tid ? "/" + tid : ""), "_blank"); return; }
  const a = advSt(id); a.tid = tid || null; a.thread = null; try { tid ? sessionStorage.setItem("nb-adv-" + id, tid) : sessionStorage.removeItem("nb-adv-" + id); } catch (e) {}
  if (PAGE_CHAT) history.replaceState(null, "", "/chat/" + id + (tid ? "/" + tid : ""));
  if (OPEN !== "adv:" + id) openDrawer("adv:" + id); else { $("drawer-b").innerHTML = ""; advBuild(id); applySize(); }
}
const advFull = () => !!OPEN && sizeOf(OPEN) === "full";
const dayOf = t => { const d = new Date(t * 1000), n = new Date(); return d.toDateString() === n.toDateString() ? d.toTimeString().slice(0, 5) : euDate(d, d.getFullYear() !== n.getFullYear()); };
function advListHtml(id) {
  const a = advSt(id), L = a.list, c = CAST[id]; if (!L) return '<p class="muted">Loading…</p>';
  const row = t => `<li><button type="button" class="th${t.id === a.tid ? " on" : ""}" data-thread="${esc(t.id)}"${t.id === a.tid ? ' aria-current="true"' : ""}><b>${esc(t.title)}</b><span class="muted small">${t.busy ? '<i class="ring on"></i> working · ' : ""}${dayOf(t.updated)} · ${plural(t.n, "message")}</span></button></li>`;
  const live = L.threads.filter(t => !t.archived), old = L.threads.filter(t => t.archived);
  return `${L.discuss.length ? `<h3>${plural(L.discuss.length, "thing")} to discuss</h3><ul class="adv-disc">${L.discuss.map(i => `<li><button type="button" class="th" data-discuss="${esc(i.id)}"><b>${esc(i.title)}</b><span class="muted small">${esc(i.when)}${i.page ? " · " + esc(i.page) : ""}</span></button></li>`).join("")}</ul>` : ""}
    <h3>Threads</h3>${live.length ? `<ul class="adv-threads">${live.map(row).join("")}</ul>` : id === "editor" ? "Choose a finding on an edit review." : id === "audit" ? "Choose an open audit point on an experiment." : id === "maintainability" ? "Choose a finding on the commit page." : id === "referee" ? "Choose a blocking point on an experiment." : id === "viewer" ? "Choose a finding on a look check." : `<p class="muted small">No thread yet. Name a topic above, or select a passage on a page and choose ${esc(c.name.replace(/^T/, "t"))} under it.</p>`}
    ${old.length ? `<details${old.some(t => t.id === a.tid) ? " open" : ""}><summary>${plural(old.length, "archived thread")}</summary><ul class="adv-threads">${old.map(row).join("")}</ul></details>` : ""}
    <p class="muted small adv-foot"><a href="/cast/${id}">${esc(c.name)}'s page</a>: questions others asked, lessons, instruction, settings.</p>`;
}
function advLog(id, sent) {
  const a = advSt(id), T = a.thread, l = $("adv-log"), c = CAST[id]; if (!l || !T) return;
  // Another tab can archive or restore the thread without changing any messages.
  if ($("adv-arch")) {
    $("adv-arch").textContent = T.archived ? "Restore" : "Archive";
    $("adv-arch").disabled = T.id !== a.tid || !!$("adv-arch").pending;
  }
  if ($("adv-ren")) $("adv-ren").disabled = T.id !== a.tid;
  const stale = c.finding && !T.busy && !T.send_token;
  const drafting = a.handPending?.has(T.id);
  if ($("adv-send")) $("adv-send").disabled = !!(T.busy || stale || drafting);
  const hand = c.finding && $("adv-hand");
  if (hand) {
    hand.parentNode.hidden = !T.hand_token || stale || T.busy || T.id !== a.tid;
    hand.disabled = !!drafting || hand.parentNode.hidden;
  }
  if (c.finding && $("adv-load-error")) {
    $("adv-load-error").hidden = !stale;
    $("adv-load-error").textContent = stale ? "This finding is no longer available for discussion. Reopen it from its page. Your draft is kept." : "";
  }
  if (!c.finding && $("adv-once") && T.gemini && id !== "writer") {
    const g = T.gemini;
    $("adv-once").hidden = g.files == null && !g.failure;
    $("adv-gemini").disabled = T.busy || !!g.why;
    const scope = g.files?.length ? "Shares your message, thread context and " + g.files.join(" and ") + ". Read-only, with no consultations or searches." : "";
    $("adv-scope").textContent = [scope, g.why, g.failure].filter(Boolean).join(" ");
  }
  const sig = T.chat.length + "|" + JSON.stringify(T.chat[T.chat.length - 1] || 0) + "|" + T.busy + "|" + T.activity + "|" + (T.partial || "").length + "|" + JSON.stringify(T.trace || []) + "|" + l.querySelectorAll(".prop .pill.good").length + "|" + T.title + "|" + T.hand + "|" + T.chat.map(m => (m.hand ? "h" : "") + (m.html || "").length).join(",") + "|" + T.run_model + "|" + JSON.stringify(T.run_compactions || []) + "|" + JSON.stringify(T.model) + "|" + T.discuss + "|" + JSON.stringify(T.pick) + "|" + T.turn;
  // Earlier Writer cards can change wording or renew a one-time button without changing length.
  const writerHtml = id === "writer" && T.chat.map(m => m.html);
  if (l.dataset.n === sig && (!writerHtml || writerHtml.every((html, i) => html === l._writerHtml?.[i]))) { const w = $("arch-since"); if (w && T.busy) w.textContent = mins(T.since); return; }
  const follow = sent || logEnd(l); l.dataset.n = sig; l._writerHtml = writerHtml;
  if (T.model) c.now = T.model; if (a.pickShow) a.pickShow(true);
  const face = pic(c.img, 30), handFace = () => pic(CAST.worker?.img || "hand", 30), tk = (m, i) => T.id + ":" + (m.turn || i);
  const live = () => { const rows = T.trace || [], now = `<li><span class="k">now</span><span class="ico"><i class="ring on"></i></span><span class="t">${esc(T.activity || "Thinking")} · <span id="arch-since">${mins(T.since)}</span></span></li>`;
    return `<details class="trace live" data-tk="live"${LIVE_SHUT ? "" : " open"}><summary><i class="ring on"></i> ${rows.length ? traceSum(rows) : "working"}</summary><ul class="steps">${rows.map(r => traceRow(r, id)).join("")}${now}</ul></details>`; };
  l.innerHTML = (T.chat.length ? "" : `<p class="muted small">${c.finding ? "Ask about the quoted finding. This discussion cannot change files, issue a ruling or launch work."
      : id === "writer" ? "The Writer explains in plain words what this page says and what was done. Tell him which passage is unclear and he proposes a rewording: the old and the new text side by side. He reads the project and changes nothing; only your click on “Place on the page” puts a rewording on the page, and it can be undone."
      : id === "skeptic" ? "The Duelist takes one conclusion and the page it stands on, and looks for the cheapest explanation that would make it wrong. She reads the project and changes nothing. For a rival that no data has tested she names the smallest run that would settle it; it is listed on <a href=\"/proposals\">Proposals</a> and becomes an experiment only through a page, the Judge and your approval."
      : id === "proof" ? "The Arithmancer explains step by step, with every symbol introduced before it is used. She reads the project and changes nothing. When a point is settled she proposes a line for the <a href=\"/guide/notation.md\">notation page</a>, and you adopt it with one click."
      : "The Librarian answers what is known, checks what a cited work says, and tests whether an idea is new. He marks every claim as read or from memory, says how deep he looked, and keeps a note in the <a href=\"/library/index.md\">Library</a> for each work he reads. His web searches are read by the Lab before they leave."} This thread is kept and continues.</p>`)
    + (T.kind === "consult" ? `<p class="why">A consultation: asked by ${esc(T.by || "someone")} with ask.py.</p>` : "")
    + T.chat.map((m, i) => m.role === "you" ? `<div class="owl-q">${m.quote ? `<blockquote>${esc(m.quote)}</blockquote>` : ""}${m.page ? `<span class="why">on ${esc(m.page)}</span>` : ""}${ownerText(m.text, m.html)}</div>`
      : `${compactHtml(m.compactions)}<div class="owl-a${m.error ? " err" : ""}">${m.hand ? handFace() : face}<div>${m.hand ? '<b class="small">A Hand · Fix draft</b>' : ""}<div class="prose">${m.html || esc(m.text)}</div>${modelLine([FAMILY[m.family], m.model !== m.family && m.model].filter(Boolean).join(" · "), m.seconds, m.handoff)}${traceHtml(m.trace, tk(m, i), TRACE_ASK || TRACE_OPEN.has(tk(m, i)), id, m.turn)}</div></div>`).join("")
    + (T.busy ? `${compactHtml(T.run_compactions)}<div class="owl-a">${T.hand ? handFace() : face}<div>${T.hand ? '<b class="small">A Hand · Drafting a fix</b>' : ""}${T.partial ? `<div class="prose muted">${T.partial}</div>` : ""}${modelLine(FAMILY[T.run_model] || T.run_model)}${live()}</div></div>` : "");
  logAfter(l, follow, T.chat, "/chat/" + id + "/" + T.id);
  const q = $("adv-quote"); if (q) { q.hidden = !T.pending; q.innerHTML = T.pending ? `<span>${T.pending.quote ? esc(T.pending.quote.slice(0, 220)) + (T.pending.quote.length > 220 ? "…" : "") : ""}${T.pending.page ? `<i class="why">on ${esc(T.pending.page)}</i>` : ""}</span>` : ""; }
  turnStop(T.busy && T.turn || "", id, T.id);
  if ($("adv-title") && !$("adv-title-in")) $("adv-title").textContent = T.title;
  if ($("adv-done")) $("adv-done").hidden = !T.discuss;
}
// Gemini accepts a request before it has an answer. Keep the draft until this exact turn succeeds.
function settleGeminiDraft(id, tid, a, thread) {
  const sent = a.geminiPending?.[tid];
  if (!sent) return;
  if (!thread.chat.some(m => m.role === "advisor" && m.family === "gemini" && m.turn === sent.turn && !m.error && !m.stopped)) {
    if (!thread.busy && thread.turn === sent.turn && thread.gemini?.failure) delete a.geminiPending[tid];
    return;
  }
  delete a.geminiPending[tid];
  const box = $("adv-in");
  if (a.draft[tid] !== sent.typed || (box && box.value !== sent.typed)) return;
  a.draft[tid] = draftDrop(advKey(id, tid), sent.typed);
  if (box) box.value = "";
}
async function advLoad(id) {
  const a = advSt(id), tid = a.tid; clearTimeout(a.t); if (advOf() !== id) return;
  const read = a.read = {pick:a.picks?.get(tid)}, current = () => advHere(id, tid) && a.read === read;   // a pre-click poll cannot overwrite the refresh
  try {
    if (tid) {
      const r = await fetch(`/api/advisor/${id}/thread/${tid}`), d = await r.json();
      if (!current()) return;
      if (r.ok && d.missing === true) { a.draft[tid] = draftSet(advKey(id, tid), ""); return advOpen(id, null); }
      const warning = $("adv-load-error");
      if (warning) { warning.textContent = d.error || ""; warning.hidden = !d.error; }
      if (r.ok && !d.error) {
        if (read.pick !== undefined) d.pick = read.pick;   // this poll overlapped a local choice, including a reset to null
        settleGeminiDraft(id, tid, a, d); a.thread = d; advLog(id);
      }
    }
    if (!tid || advFull()) {
      const L = await (await fetch(`/api/advisor/${id}`)).json();
      if (!current()) return;
      if (L.error) throw new Error(L.error);
      const choices = $("adv-choices");
      if (choices && JSON.stringify(L) !== JSON.stringify(a.list)) {
        const expanded = choices.querySelector("details")?.open;
        a.list = L;
        choices.innerHTML = advListHtml(id);
        const archive = choices.querySelector("details");
        if (archive && expanded !== undefined) archive.open = expanded;
      }
    }
  } catch (e) {
    const warning = tid && current() && $("adv-load-error");
    if (warning) { warning.textContent = "Could not refresh the conversation. Retrying…"; warning.hidden = false; }
  }
  if (current()) a.t = setTimeout(() => advLoad(id), a.thread && a.tid && a.thread.busy ? 1500 : 8000);
}
const PICKING = {};   // per thread: the picks on their way to the server, one after the other; a message waits for them, and is not sent when the last was refused
async function advSend(id, gemini = false) {
  const a = advSt(id), tid = a.tid, th = a.thread, t = $("adv-in"), typed = t.value, text = typed.trim(); if (!text || !a.thread || a.thread.busy) return;
  const shown = {pick: th.pick || null, family: (CAST[id].now || {}).family};   // what the menu says at this press: the server sends the message nowhere else
  if (CAST[id].finding) {
    if (!th.send_token || a.handPending?.has(tid)) return;
    shown.token = th.send_token;
  }
  if (gemini) {
    if (!th.gemini || th.gemini.why) return;
    Object.assign(shown, {gemini: true, page: th.gemini.page});
  }
  if (!gemini) { t.value = ""; a.draft[tid] = draftDrop(advKey(id, tid), typed); }
  const pending = th.pending, message = Object.assign({role: "you", text}, pending || {});
  th.chat.push(message); th.pending = null; a.thread.busy = true; a.thread.since = Date.now() / 1000; a.thread.activity = ""; a.thread.partial = ""; a.thread.trace = []; advLog(id, true);
  const ag = pressed(), d = await PICKING[advKey(id, tid)] || await advPost(id, "send", {thread: tid, text, ...shown}, ag), here = advHere(id, tid), m = here && own("#adv-form .form-msg"); if (m) { m.textContent = d.error || ""; m.classList.toggle("bad", !!d.error); }   // below Send, where advLoad does not wipe it
  if (d.error) {   // late: the panel may have been built again, the owner may have typed more or left; newer text wins
    // A failed refresh must not leave the unsent message in the conversation.
    if (th.chat.at(-1) === message) { th.chat.pop(); th.pending = pending; }
    th.busy = false; if (!gemini && !a.draft[tid]) { a.draft[tid] = typed; if (!draftGet(advKey(id, tid))) draftSet(advKey(id, tid), typed); const n = here && $("adv-in"); if (n && !n.value) n.value = typed; }
    if (here) advLog(id);
  } else if (gemini && d.turn) (a.geminiPending ||= Object.create(null))[tid] = {turn: d.turn, typed};
  advLoad(id);
}
async function advHand(id, tid, button) {
  const a = advSt(id), th = a.thread;
  if (!advHere(id, tid) || button !== $("adv-hand") || button.disabled || th?.id !== tid || th.busy || !th.send_token || !th.hand_token || a.handPending?.has(tid)) return;
  (a.handPending ||= new Set()).add(tid);
  advLog(id);
  const d = await advPost(id, "draft", {thread: tid, token: th.hand_token}, pressed());
  a.handPending.delete(tid);
  if (!advHere(id, tid)) return;
  const msg = own("#adv-form .form-msg");
  if (msg) { msg.textContent = d.error || ""; msg.classList.toggle("bad", !!d.error); }
  if (a.thread?.id === tid) {
    delete a.thread.hand_token;
    if (!d.error) delete a.thread.send_token;
    if ($("adv-hand")) $("adv-hand").parentNode.hidden = true;
  }
  return advLoad(id);
}
function advBuild(id) {
  const a = advSt(id), tid = a.tid, c = CAST[id], full = advFull(), list = `<div id="adv-list" class="adv" data-adv-panel="${id}">${c.finding ? "" : `<form id="adv-new" class="adv-new"><input type="text" id="adv-new-in" placeholder="Topic of a new thread" autocomplete="off"><button type="submit">New thread</button></form>`}<div id="adv-choices">${advListHtml(id)}</div></div>`; $("drawer-t").textContent = c.name;
  if (!a.tid) { $("drawer-b").innerHTML = full ? `<div class="adv-cols">${list}<div class="adv-none">${c.finding ? "Choose a thread." : "Choose a thread, or start one."}</div></div>` : list; advLoad(id); return; }
  const conv = `<div class="owl adv" data-adv-panel="${id}"><div class="adv-head"><button type="button" id="adv-back" title="All threads">‹ Threads</button><b id="adv-title"></b><span><button type="button" id="adv-done" class="quiet" hidden>Done</button><button type="button" id="adv-ren" class="quiet" disabled>Rename</button><button type="button" id="adv-arch" class="quiet" disabled>Archive</button></span></div>
    <div id="adv-log" class="owl-log"></div><div id="adv-quote" class="owl-quote" hidden></div>
    <form id="adv-form">${c.finding ? '<div hidden><button type="button" class="quiet" id="adv-hand" aria-describedby="adv-hand-note" disabled>Draft a fix with a Hand</button> <span class="small muted" id="adv-hand-note">Claude Sonnet · Read-only · No file edits</span></div>' : ""}<span id="adv-load-error" class="bad" role="status" hidden></span><div id="adv-once" hidden><button type="button" id="adv-gemini" aria-describedby="adv-scope" disabled>Send once to Gemini</button>
      <span class="small muted" id="adv-scope"></span></div><textarea id="adv-in" rows="3" placeholder="${c.finding ? "Ask about this finding…" : id === "writer" ? "Ask what the page says, or name a passage that is unclear…" : id === "skeptic" ? "A conclusion to test, or a question about one…" : id === "proof" ? "Ask about a formula, a symbol, a derivation…" : "Ask what is known, what a work says, whether an idea is new…"}"></textarea><div class="owl-f"><details class="pick"></details><span><button type="button" id="adv-stop" hidden>Stop</button> <button type="submit" id="adv-send">Send</button></span></div><span class="form-msg" role="status"></span></form></div>`;
  $("drawer-b").innerHTML = full ? `<div class="adv-cols">${list}${conv}</div>` : conv;
  $("adv-form").dataset.advTid = tid;   // a hidden panel can be reopened on another thread of the same advisor
  if (c.finding) $("adv-hand").onclick = e => advHand(id, tid, e.currentTarget);
  $("adv-gemini").onclick = () => advSend(id, true);
  $("adv-form").addEventListener("submit", e => { e.preventDefault(); advSend(id); });
  $("adv-in").value = a.draft[a.tid] || (a.draft[a.tid] = draftGet(advKey(id, a.tid))); $("adv-in").addEventListener("input", e => { a.draft[a.tid] = draftInput(advKey(id, a.tid), e); });   // a rebuild of the panel keeps what was typed
  chatKeys($("adv-in"), () => advSend(id));
  histKeys($("adv-in"), () => (advSt(id).thread ? advSt(id).thread.chat : []).filter(m => m.role === "you" && !m.by && m.text).map(m => m.text));
  a.pickShow = pickMenu($("adv-form").querySelector(".pick"), id, () => a.thread && a.thread.pick, p => {   // kept on the thread by the server
    const key = advKey(id, tid), ag = pressed(), put = () => { if (a.thread && advHere(id, tid)) a.thread.pick = p; }; put();
    (a.picks ||= new Map()).set(tid, p);
    if (a.read && advHere(id, tid)) a.read.pick = p;
    const now = PICKING[key] = Promise.resolve(PICKING[key]).then(() => advPost(id, "pick", {thread: tid, pick: p}, ag)).then(async d => {
      if (PICKING[key] !== now) return d.error ? d : null;
      a.picks.delete(tid);
      const m = advHere(id, tid) && own("#adv-form .form-msg"); if (m) { m.textContent = d.error || ""; m.classList.toggle("bad", !!d.error); }
      if (d.error) { if (advHere(id, tid)) { a.thread = null; $("adv-log").dataset.n = ""; } await advLoad(id); }   // what the server holds, not what was refused; until that is known nothing can be sent
      if (PICKING[key] === now) { delete PICKING[key]; if (!d.error) put(); if (advHere(id, tid)) a.pickShow(!d.error); }
      return d.error ? d : null; }); });
  if ($("adv-back")) $("adv-back").addEventListener("click", () => advOpen(id, null));
  $("adv-arch").addEventListener("click", async e => {
    const b = e.currentTarget;
    if (b.pending || a.thread?.id !== tid) return;
    b.pending = b.disabled = true;
    const archived = !a.thread.archived;
    const d = await advPost(id, "archive", {thread: tid, archived});
    b.pending = b.disabled = false;
    if (!b.isConnected || !advHere(id, tid)) return;
    if (d.error) return alert(d.error);
    if (archived) advOpen(id, null); else advLoad(id);
  });
  $("adv-done").addEventListener("click", async () => { const T = a.thread; if (!T || T.id !== tid || !T.discuss) return; const d = await advPost(id, "discuss", {id: T.discuss}); if (!advHere(id, tid)) return; if (d.error) return alert(d.error); advLoad(id); });   // the item of the thread this head was drawn for: advLoad keeps no other thread under it
  $("adv-ren").addEventListener("click", () => {
    const h = $("adv-title"); if ($("adv-title-in")) return; h.innerHTML = `<input type="text" id="adv-title-in" aria-label="Thread title" maxlength="100" value="${esc(a.thread ? a.thread.title : "")}">`; const i = $("adv-title-in"); i.focus(); i.select();
    const was = i.value;
    i.addEventListener("keydown", e => {
      if (e.key === "Escape") { e.stopPropagation(); i.value = was; }
      else if (e.key !== "Enter" || e.isComposing) return;
      e.preventDefault(); i.blur(); $("adv-ren")?.focus();
    });
    i.addEventListener("blur", async () => {
      const title = i.value.trim();
      h.textContent = a.thread?.title || was;
      if (!title || title === was || !advHere(id, tid)) return;
      const d = await advPost(id, "rename", {thread: tid, title, was});
      if (d.error) alert(d.error);
      advLoad(id);
    });
  });
  advLoad(id);
}
// in the drawer of an advisor: choose a thread or an item to discuss, start a thread, adopt a proposed line
document.addEventListener("click", async e => {
  const panel = e.target.closest("[data-adv-panel]"); if (!panel || !mine(e.target)) return; const id = panel.dataset.advPanel;   // every match below is the target or around it
  const th = e.target.closest("[data-thread]"), di = e.target.closest("[data-discuss]"), ad = e.target.closest("button.adopt"), rw = e.target.closest("button.rw-b");
  if (rw) { rw.disabled = true; const d = await advPost(id, rw.dataset.rw, {thread: advSt(id).tid, msg: +rw.dataset.msg, k: +rw.dataset.k, once: rw.dataset.once}), m = rw.parentNode.querySelector(".form-msg");
    if (d.error && m) { m.textContent = d.error; m.classList.add("bad"); }
    if (d.recovery && d.error) alert(d.error);   // a refresh replaces the card holding the recovery path
    rw.disabled = false; const l = $("adv-log"); if (l) l.dataset.n = ""; if (!d.error || d.why) advLoad(id); return; }
  if (th) return advOpen(id, th.dataset.thread);
  if (di) { const d = await advPost(id, "new", {discuss: di.dataset.discuss}); if (d.thread) advOpen(id, d.thread); else if (d.error) alert(d.error); return; }
  if (ad) { ad.disabled = true; const d = await advPost(id, "adopt", {thread: advSt(id).tid, msg: +ad.dataset.msg, k: +ad.dataset.k}), m = ad.parentNode.querySelector(".form-msg");
    if (d.error) { ad.disabled = false; if (m) { m.textContent = d.error; m.classList.add("bad"); } } else { const l = $("adv-log"); if (l) l.dataset.n = ""; advLoad(id); } }
});
document.addEventListener("submit", async e => {
  if (e.target.id !== "adv-new" || !mine(e.target)) return; e.preventDefault(); const id = e.target.closest("[data-adv-panel]").dataset.advPanel, title = $("adv-new-in").value.trim();
  const d = await advPost(id, "new", {title}); if (d.thread) advOpen(id, d.thread); else if (d.error) alert(d.error);
});
// on any page: a link that opens an advisor's chat, a thread of it, or an item of its list (the advisor's own page uses these)
document.addEventListener("click", async e => {
  const el = e.target.closest("[data-adv]"); if (!el || !mine(el) || el.closest(".bar") || el.closest("[data-adv-panel]")) return; e.preventDefault(); const id = el.dataset.adv;
  if (el.dataset.discussDone) { const d = await advPost(id, "discuss", {id: el.dataset.discussDone}); if (d.error) return alert(d.error); location.reload(); return; }
  if (el.dataset.discuss) { const d = await advPost(id, "new", {discuss: el.dataset.discuss}); if (d.thread) advOpen(id, d.thread); else if (d.error) alert(d.error); return; }
  advOpen(id, el.dataset.thread || null);
});
// at the top of a content page: a thread with the Writer about that page (the newest open one, or a new one)
document.addEventListener("click", async e => {
  const b = e.target.closest("button.talk-writer"); if (!b || !mine(b)) return;   // checked here: the POST comes after a GET, when the press mark may have changed
  e.preventDefault(); const page = b.dataset.writerPage, by = pressed();   // this handler waits before its POST: the verdict of this press goes with it
  let L = null; try { L = await (await fetch("/api/advisor/writer")).json(); } catch (x) {}
  const t = L && (L.threads || []).find(t => t.page === page && !t.archived);
  if (t) return advOpen("writer", t.id);
  const d = await advPost("writer", "new", {page, title: "About: " + (b.dataset.title || page)}, by); if (d.thread) advOpen("writer", d.thread); else if (d.error) alert(d.error);
});
function renderDrawer() {
  if (OPEN && OPEN !== NEWS_BACK) NEWS_BACK = "";   // Hiding the drawer keeps its return link until a different view opens.
  if (OPEN === "owl") { if (!$("owl-form")) owlBuild(); return; }
  if (OPEN === "archmage") { if (!$("arch-form")) archBuild(); return; }
  if (advOf()) {
    const id = advOf(), p = own("[data-adv-panel]");
    if (!CAST[id]) return openDrawer(OPEN);
    if (!p || p.dataset.advPanel !== id || ($("adv-form")?.dataset.advTid || null) !== advSt(id).tid) advBuild(id);
    return;
  }
  if (!OPEN || !S) return;
  const H = S.hosts, m = mOf(OPEN);
  if (OPEN !== "work" && OPEN !== "news" && OPEN !== "needs" && !m) return openDrawer(OPEN);   // a machine that is no longer in lab.json: close
  $("drawer-t").textContent = OPEN === "work" ? "Background work" : OPEN === "news" ? "News" : OPEN === "needs" ? "Needs you" : m.label;
  const html = (NEWS_BACK === OPEN ? '<p><button type="button" id="drawer-back" class="quiet">‹ News</button></p>' : "") + (OPEN === "news" ? newsDetail() : OPEN === "needs" ? needsDetail() : OPEN === "work" ? workDetail() : m.kind === "slurm" ? slurmDetail(H[m.name], m.gpu_cap, m.name) : boxDetail(m.name, H[m.name]))
    + (machines().length ? `<p class="drawer-f"><button id="refresh2" type="button">Check now</button> <a href="/machines">All machines on one page</a></p>` : "");
  if (OPEN === "work") renderWork(html);
  else $("drawer-b").innerHTML = html;
  if ($("refresh2")) $("refresh2").addEventListener("click", () => load(true));
}
let NEWS_BACK = "";
// ---- the drawer in three sizes: narrow, half of the page's width (the page stays beside it), full. Each drawer remembers its own.
const SIZES = ["narrow", "half", "full"], PREV_SIZE = {};
const PAGE_CHAT = document.body.dataset.chat || null;   // a chat shown as a page of its own (/chat/<id>)
const objGet = k => { try { const v = JSON.parse(localStorage.getItem(k) || "{}"); return v && typeof v === "object" && !Array.isArray(v) ? v : {}; } catch (e) { return {}; } };
const objPut = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };
// the drafts typed to the owl, the Archmage and the advisors, kept in this browser until sent or emptied; ponytail: the storage belongs to the address and port, so two projects of one name there share them
const DKEY = typeof LAB.project === "string" ? "nb-drafts:" + LAB.project : null, advKey = (id, tid) => "adv:" + id + ":" + tid;
// The storage limit counts UTF-16 units. Also repair drafts split by earlier versions.
const draftPrefix = text => text.slice(0, 20000).replace(/[\uD800-\uDBFF]$/, "");
const draftGet = k => { const v = DKEY && objGet(DKEY)[k]; return typeof v === "string" ? draftPrefix(v) : ""; };
const draftSet = (k, text) => { if (DKEY) { const o = objGet(DKEY); delete o[k]; if (text.trim()) o[k] = draftPrefix(text); for (const x of Object.keys(o).slice(0, -30)) delete o[x]; objPut(DKEY, o); } return text; };
const draftDrop = (k, sent) => { if (draftGet(k) === draftPrefix(sent)) draftSet(k, ""); return ""; };   // a send removes the kept text only when it is still what was sent: another tab may have kept newer text   // the oldest of more than 30 go
// Consuming a command, like sending, removes only the text this tab saw.
const draftInput = (k, e) => e.detail?.consumedSlash ? draftDrop(k, e.detail.consumedSlash) : draftSet(k, e.target.value);
// Enter sends in the drawers. In the paper discussion only Ctrl/Cmd+Enter sends.
function chatKeys(box, send, paper = false) {
  slashCommands(box);
  box.addEventListener("keydown", e => {
    if (e.key !== "Enter" || e.isComposing || e.keyCode === 229 || e.defaultPrevented) return;
    if (paper ? e.ctrlKey || e.metaKey : !e.shiftKey) { e.preventDefault(); if (!e.repeat) send(); return; }
    const end = box.selectionStart, text = box.value;
    if (end !== box.selectionEnd || end < text.length && text[end] !== "\n") return;
    const start = text.lastIndexOf("\n", end - 1) + 1;
    const line = text.slice(start, end);
    if (/^([*-])(?:[ \t]*\1){2,}$/.test(line.trim())) return;   // a Markdown divider, not a list
    const item = /^([ \t]*)([-+*]|(\d{1,9})\.)([ \t]+)(?:\[[xX ]\]([ \t]+|$))?(.*)$/.exec(line);
    if (!item) return;
    let fence = "";
    for (const line of text.slice(0, start).split("\n")) {
      const match = /^\s*(```+|~~~+)(.*)$/.exec(line);
      if (!match) continue;
      if (!fence) fence = match[1];
      else if (match[1].startsWith(fence) && !match[2].trim()) fence = "";
    }
    if (fence) return;
    const [, indent, marker, number, gap, task, body] = item;
    const next = number ? String(Number(number) + 1).padStart(number.length, "0") + "." : marker;
    e.preventDefault();
    if (body.trim()) box.setRangeText("\n" + indent + next + gap + (task ? "[ ]" + task : ""), end, end, "end");
    else box.setRangeText("", start, end, "end");   // an empty item ends the list
    box.dispatchEvent(new Event("input", {bubbles: true}));   // update the existing draft
  });
}
// A slash typed in an empty composer offers the same navigation as the page search.
// There is deliberately no initial selection. Enter alone still sends literal text.
function slashCommands(box) {
  let active = false, menu, list, status, choices, selected, shown;
  const close = () => {
    active = false;
    if (!menu) return;
    menu.remove(); menu = null;
    box.removeAttribute("aria-controls"); box.removeAttribute("aria-activedescendant");
  };
  const atEnd = () => box.selectionStart === box.value.length && box.selectionEnd === box.selectionStart;
  function run(i) {
    if (!menu || box.value !== shown || !atEnd() || !box.isConnected || box.disabled) return close();
    const action = choices[i];
    close();
    box.value = "";
    box.dispatchEvent(new CustomEvent("input", {bubbles: true, detail: {consumedSlash: shown}}));   // also invalidate any pending file preview
    action.run();
  }
  function show() {
    shown = box.value;
    const matches = commandChoices(shown.slice(1));
    choices = matches.slice(0, 12);
    if (!menu) {
      menu = document.createElement("div"); menu.className = "slash-menu";
      status = document.createElement("div"); status.setAttribute("role", "status");
      list = document.createElement("div"); list.id = "slash-list-" + (box.id || "paper");
      list.setAttribute("role", "listbox"); list.setAttribute("aria-label", "Commands");
      menu.append(status, list); box.before(menu);
      box.setAttribute("aria-controls", list.id);
      menu.onmousedown = e => e.preventDefault();   // clicking a choice keeps the text box focused
    }
    selected = -1;
    list.replaceChildren(); box.removeAttribute("aria-activedescendant");
    status.textContent = !choices.length ? "No matching commands or pages. Edit the search or press Esc for literal text."
      : (matches.length > choices.length ? "First 12 of " + matches.length + " · type to narrow" : "Commands") + " · ↑ ↓ to select, Esc for literal text";
    choices.forEach((choice, i) => {
      const row = document.createElement("div");
      row.id = list.id + "-" + i; row.textContent = choice.title;
      row.setAttribute("role", "option"); row.setAttribute("aria-selected", "false");
      row.onclick = e => { e.stopPropagation(); if (row.isConnected && !e.defaultPrevented) run(i); };
      list.append(row);
    });
  }
  box.addEventListener("beforeinput", e => {
    if (!box.value) active = !e.isComposing && e.inputType === "insertText" && e.data === "/";
  });
  box.addEventListener("input", e => {
    if (!active) return;
    if (e.isComposing || !["insertText", "deleteContentBackward"].includes(e.inputType) || !atEnd()
        || !/^\/[\p{L}\p{N} -]{0,80}$/u.test(box.value)) return close();
    show();
  });
  for (const event of ["blur", "compositionstart", "pointerdown", "paste", "drop"]) box.addEventListener(event, close);
  box.addEventListener("keydown", e => {
    if (!menu || e.defaultPrevented) return;
    if (!atEnd() || box.value !== shown || e.isComposing || e.keyCode === 229) return close();
    if (e.key === "Escape") { e.preventDefault(); close(); return; }
    if (e.key === "Shift") return;
    if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey && e.key.length > 1 || ["Tab", "ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return close();
    if (e.key === "Enter") {
      if (selected < 0) return close();
      e.preventDefault(); run(selected);
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!choices.length) return;
      if (selected >= 0) list.children[selected].setAttribute("aria-selected", "false");
      const n = choices.length, down = e.key === "ArrowDown";
      selected = selected < 0 ? (down ? 0 : n - 1) : (selected + (down ? 1 : -1) + n) % n;
      const row = list.children[selected];
      row.setAttribute("aria-selected", "true"); box.setAttribute("aria-activedescendant", row.id);
      row.scrollIntoView({block: "nearest"});
    }
  });
}
// Up on the first line steps back through the messages the owner sent (texts(): oldest first), Down on the last line forward and ends on what he had typed; .value fires no input event, so the kept draft stays until he edits
const histKeys = (box, texts) => box.addEventListener("keydown", e => {
  if (!["ArrowUp", "ArrowDown"].includes(e.key) || e.isComposing || e.keyCode === 229 || e.shiftKey || e.altKey || e.ctrlKey || e.metaKey || e.defaultPrevented) return;   // 229: an input method's key in Safari
  let h = box._h; if (h && box.value !== h.shown) box._h = h = null;   // edited, sent or rebuilt: stepping starts over
  const s = box.selectionStart, up = e.key === "ArrowUp", L = h ? h.messages : texts(), put = v => { box.value = v; box.setSelectionRange(v.length, v.length); h && (h.shown = box.value); e.preventDefault(); };
  if (s !== box.selectionEnd || (up ? box.value.slice(0, s).includes("\n") : !h || box.value.slice(s).includes("\n"))) return;
  if (up) { if (!L.length) return; if (!h) h = box._h = {i: L.length, draft: box.value, messages: L}; if (!h.i) return; put(L[--h.i]); }
  else if (++h.i < L.length) put(L[h.i]); else { const d = h.draft; box._h = h = null; put(d); }
});
function sizeOf(k) { if (PAGE_CHAT && k === PAGE_CHAT) return "full"; const z = objGet("nb-size").all; return SIZES.includes(z) ? z : "narrow"; }
function setSize(k, v) { const z = objGet("nb-size"), was = sizeOf(k); z.all = v; objPut("nb-size", z); if (v === "full" && was !== "full") PREV_SIZE.all = was; applySize(); if (k === OPEN && advOf() && (was === "full") !== (v === "full")) { const t = $("adv-in"), f = t && t === document.activeElement, c = f && [t.selectionStart, t.selectionEnd]; $("drawer-b").innerHTML = ""; advBuild(advOf()); if (f) { $("adv-in").focus({preventScroll: true}); $("adv-in").setSelectionRange(...c); } } }
function stepSize() { if (!OPEN || PAGE_CHAT) return; const cur = sizeOf(OPEN); setSize(OPEN, SIZES[(SIZES.indexOf(cur) + 1) % SIZES.length]); }
const chatUrl = k => k === "archmage" && ARCH_ID !== "main" ? "/chat/archmage/" + ARCH_ID : k === "archmage" || k === "owl" ? "/chat/" + k : k && k.startsWith("adv:") ? "/chat/" + k.slice(4) + (advSt(k.slice(4)).tid ? "/" + advSt(k.slice(4)).tid : "") : null;
function applySize() {
  const s = OPEN ? sizeOf(OPEN) : null, b = document.body;
  SIZES.forEach(x => b.classList.toggle("dw-" + x, s === x));
  const sb = $("drawer-size"); if (sb) { sb.hidden = !!PAGE_CHAT; shortcutTitle(sb, "Cycle narrow, half and full. Escape leaves full.", "size"); sb.querySelectorAll("[data-size]").forEach(x => x.setAttribute("aria-pressed", String(x.dataset.size === s))); }
  const tb = $("drawer-tab"), u = chatUrl(OPEN); if (tb) { tb.hidden = !u || !!PAGE_CHAT; if (u) tb.href = u; }
  const nt = $("drawer-note"); if (nt) nt.hidden = OPEN !== "adv:proof";   // the notation page is the Arithmancer's
  const ct = $("chat-tog"); if (ct) { ct.hidden = !!PAGE_CHAT; shortcutTitle(ct, OPEN ? "Hide the chat" : "Show the chat", "chat"); ct.setAttribute("aria-label", OPEN ? "Hide the chat" : "Show the chat"); ct.setAttribute("aria-expanded", OPEN ? "true" : "false"); }
}
function openDrawer(what) {
  if (PAGE_CHAT && what !== PAGE_CHAT) { if (what) window.open(chatUrl(what) || "/#" + encodeURIComponent(what), "_blank"); return; }   // the chat of this page stays; another opens in its own tab
  const prev = OPEN; let back = false;
  OPEN = what === OPEN ? null : what;
  if (!OPEN) { if (prev) { KEPT = prev; KEPT_SCROLL = [...$("drawer").querySelectorAll("*")].concat($("drawer")).filter(x => x.scrollTop).map(x => [x, x.scrollTop]); if ($("drawer").contains(document.activeElement)) KEPT_SCROLL.focus = document.activeElement; } }   // hidden, not emptied: shown again as it was
  else { back = OPEN === KEPT && !!$("drawer-b").firstChild; KEPT = null;
    if (!back && (!OPEN.startsWith("adv:") || !own(`[data-adv-panel="${OPEN.slice(4)}"]`))) $("drawer-b").innerHTML = ""; }   // each drawer builds its own content
  if ($("work-key")) $("work-key").hidden = OPEN !== "work";
  $("drawer").hidden = !OPEN; document.body.classList.toggle("drawer-open", !!OPEN);
  all(".bar [data-open]").forEach(b => b.classList.toggle("on", b.dataset.open === OPEN));
  if (!PAGE_CHAT) objPut("nb-chat", {open: OPEN, last: OPEN || prev || objGet("nb-chat").last || null});
  if (!OPEN && KEPT_SCROLL && KEPT_SCROLL.focus && $("chat-tog")) $("chat-tog").focus({preventScroll: true});   // the focus does not stay in a hidden drawer
  applySize(); renderDrawer();
  if (back) { const k = KEPT_SCROLL || []; k.forEach(([x, t]) => { x.scrollTop = t; }); if (k.focus && document.contains(k.focus)) k.focus.focus({preventScroll: true}); KEPT_SCROLL = null;
    if (OPEN === "archmage") archLoad(); else if (advOf()) advLoad(advOf()); }
}
// ---- reading: the left panel and the chat each hide and show with one toggle (and the keys [ and ]); "\\" hides both and
// brings back what was open. Remembered in this browser: nb-side (open or closed), nb-chat (the drawer open, the last one).
let KEPT = null, KEPT_SCROLL = null;   // the drawer last hidden, kept as it was (a half-typed message, the place in the thread)
const sideClosed = () => document.documentElement.getAttribute("data-side") === "closed";
const wideScreen = () => !matchMedia("(max-width: 760px)").matches;
function togAnim(chat) { const d = document.documentElement; d.classList.add("tog-anim"); if (chat) d.classList.add("tog-chat"); clearTimeout(togAnim.t); togAnim.t = setTimeout(() => d.classList.remove("tog-anim", "tog-chat"), 260); }
function sideMarks() { const c = sideClosed(); all("[data-side-tog]").forEach(b => { shortcutTitle(b, c ? "Show the panel" : "Hide the panel", "side"); b.setAttribute("aria-label", c ? "Show the panel" : "Hide the panel"); b.setAttribute("aria-expanded", c ? "false" : "true"); }); }
function setSide(open) {
  const side = $("side"); if (!side || open === !sideClosed()) return;
  const inside = side.contains(document.activeElement);
  togAnim(); side.classList.remove("peek");
  if (open) document.documentElement.removeAttribute("data-side"); else document.documentElement.setAttribute("data-side", "closed");
  try { localStorage.setItem("nb-side", open ? "open" : "closed"); } catch (e) {}
  sideMarks(); applySize();
  if (open) showCur();
  if (!open && inside) { const t = own("[data-side-tog]"); if (t) t.focus({preventScroll: true}); }
}
function toggleSide() { if (wideScreen()) setSide(sideClosed()); }
const drawerOk = k => !!k && (k.startsWith("adv:") ? isTalker(k.slice(4)) : k.startsWith("m:") ? !!mOf(k) : ["work", "owl", "archmage", "news", "needs"].includes(k));
function showChat(on) {
  if (PAGE_CHAT || on === !!OPEN) return;
  togAnim(true);
  if (!on) return openDrawer(null);
  const last = KEPT || objGet("nb-chat").last; openDrawer(drawerOk(last) ? last : "archmage");
}
function reading() {
  const s = wideScreen() && !sideClosed() && !!$("side"), c = !!OPEN;
  if (s || c) { objPut("nb-panels", {side: s, chat: c}); if (s) setSide(false); if (c) showChat(false); }
  else { const w = objGet("nb-panels"), side = w.side !== false, chat = !!w.chat; if (side) setSide(true); if (chat) showChat(true); }
}
document.addEventListener("click", e => { const t = e.target.closest("[data-side-tog]"); if (t && mine(t)) { e.preventDefault(); setSide(sideClosed()); } });
if ($("chat-tog")) $("chat-tog").addEventListener("click", () => showChat(!OPEN));
shortcutHints();
// ---- the party bar: who needs you, who is working, when the next job ends, news, the Archmage, the owl
const hms = s => { if (!s) return 0; let d = 0; if (s.includes("-")) { d = +s.split("-")[0]; s = s.split("-")[1]; } const p = s.split(":").map(Number); while (p.length < 3) p.unshift(0); return d * 86400 + p[0] * 3600 + p[1] * 60 + p[2]; };
const span = s => s < 90 ? Math.max(1, Math.round(s)) + " s" : s < 5400 ? Math.round(s / 60) + " min" : (s / 3600).toFixed(1) + " h";
const jobAck = (m, j) => "job|" + m.name + "|" + j.id;
const unsavedMarks = new Map();   // quota or storage denial must not bring a dismissed message straight back
const store = (k, v) => {
  if (v === undefined) {
    const pending = unsavedMarks.get(k) || [];
    try {
      const saved = JSON.parse(localStorage.getItem(k) || "[]");
      if (!Array.isArray(saved)) return pending;
      return pending.length ? [...new Set(saved.concat(pending))] : saved;
    } catch (e) { return pending; }
  }
  // Today's inbox can exceed 200. Keep every current mark plus a bounded history.
  const current = new Set(k === "nb-ack"
    ? slurms().flatMap(m => S.hosts[m.name].done.map(j => jobAck(m, j)))
    : (S.digest || []).concat(S.agents || []).map(sayKey));
  const kept = v.filter((x, i) => i >= v.length - 200 || current.has(x));
  try {
    localStorage.setItem(k, JSON.stringify(kept));
    unsavedMarks.delete(k);
  } catch (e) { unsavedMarks.set(k, kept); }
};
// What needs you: the server's list (waiting items, failed runs, what the Herald marked), and failed jobs on a cluster.
// Each item can be dismissed from the list; one that did not finish can also be handed to the Archmage ("Have it finished"),
// which takes it off the list too. Items older than a day are folded there and not counted on the marker.
function needs() {
  const handed = new Set((S.handed || []).map(h => h.key)), ack = store("nb-ack").concat([...handed]), out = (S.needs || []).map(x => Object.assign({why: x.title ? x.title + (x.what ? ": " + x.what : "") : x.what}, x));
  for (const m of slurms()) for (const j of S.hosts[m.name].done) { const key = jobAck(m, j);
    if (j.lab && !/completed|cancel/.test(j.state) && !ack.includes(key)) out.push({who: "herald", title: `${j.name} on ${m.label}`, what: j.state.replace(/_/g, " "), why: `${j.name} on ${m.label}: ${j.state.replace(/_/g, " ")}`, level: "bad", open: "work", key, local: true, t: S.now, job: {name: j.name, state: j.state}}); }
  return out.sort((x, y) => (x.old ? 1 : 0) - (y.old ? 1 : 0) || (x.level === "bad" ? 0 : 1) - (y.level === "bad" ? 0 : 1) || (y.t || 0) - (x.t || 0));
}
const whenWords = t => { if (!t) return ""; const d = new Date(t * 1000), n = new Date(); return d.toDateString() === n.toDateString() ? "today " + d.toTimeString().slice(0, 5) : euWhen(d, d.getFullYear() !== n.getFullYear()); };
const leadsTo = x => x.open && x.open.startsWith("page:") && onSite(x.open.slice(5)) ? `<a href="${esc(x.open.slice(5))}">${esc(x.open.slice(5).replace(/^\//, ""))}</a>` : x.open === "news" ? '<a href="#" data-goto="news">the Herald\'s news</a>' : x.open === "archmage" ? '<a href="#" data-goto="archmage">the Archmage</a>' : '<a href="#" data-goto="work">background work</a>';
function needsDetail() {
  const nd = needs(), fresh = nd.filter(x => !x.old), old = nd.filter(x => x.old);
  const row = x => { const c = CAST[x.who] || CAST.herald; return `<li data-need-key="${esc(x.key || "")}"><span class="face">${pic(c.img, 36)}</span><div class="w-h"><b>${x.open && x.open.startsWith("page:") && onSite(x.open.slice(5)) ? `<a href="${esc(x.open.slice(5))}">${esc(x.title || c.name)}</a>` : esc(x.title || c.name)}</b><span class="pill ${x.level === "bad" ? "bad" : "warn"}">${x.level === "bad" ? "did not finish" : "waits for you"}</span></div>
    ${x.packages ? `<div class="small">Direct dependencies in pyproject.toml${x.packages.map(s => `<div><code>${esc(s)}</code></div>`).join("")}
    Check spelling and publisher. These packages can run code with your rights. Only the listed wheels from PyPI will be installed in .venv, without dependencies.
    ${x.package_output ? `<pre>${esc(x.package_output)}</pre>` : ""}
    ${x.package_id ? `<button type="button" data-install="${esc(x.package_id)}"${PACKAGE_BUSY ? " disabled" : ""}>${PACKAGE_BUSY === x.package_id ? "Installing…" : "Install"}</button>` : ""}</div>` : ""}
    <div class="small">${esc(x.what || "")}</div><div class="muted small">${esc(c.name)} · ${esc(whenWords(x.t))} · ${x.open && x.open.startsWith("page:") && onSite(x.open.slice(5)) ? `<a data-ctx="report" class="nd-go" href="${esc(x.open.slice(5))}">Open the report →</a>` : "leads to " + leadsTo(x)}${x.key ? ` · <button type="button" class="quiet nd-x" data-dismiss="${esc(x.key)}"${x.local ? ' data-local="1"' : ""}>Dismiss</button>` : ""}${x.key && x.level === "bad" ? ` <button type="button" class="nd-fin" data-finish="${esc(x.key)}" title="Send this to the Archmage as your message: he finds what was left undone and has it completed">Have it finished</button>` : ""}</div></li>`; };
  const hd = S.handed || [], hrow = h => { const c = CAST[h.who] || CAST.herald; return `<li><span class="face">${pic(c.img, 28)}</span><div class="w-h"><b>${esc(h.title || c.name)}</b><span class="pill mid">handed ${esc(new Date(h.handed * 1000).toTimeString().slice(0, 5))}</span></div><div class="muted small">${esc(c.name)} · ${esc(h.what || "")}</div></li>`; };
  return (PACKAGE_MESSAGE ? `<div role="status"><pre>${esc(PACKAGE_MESSAGE)}</pre><button type="button" class="quiet" data-install-clear>Close</button></div>` : "")
    + (fresh.length ? `<ul class="work">${fresh.map(row).join("")}</ul>` : '<p class="muted">Nothing new waits for you.</p>')
    + (old.length ? `<details data-drawer-fold="older"${drawerFolds.has("older") ? " open" : ""}><summary>${plural(old.length, "item")} older than a day</summary><ul class="work">${old.map(row).join("")}</ul></details>` : "")
    + (hd.length ? `<details class="nd-handed" data-drawer-fold="handed"${drawerFolds.has("handed") ? " open" : ""}><summary>Handed to the Archmage <span class="muted small">(${hd.length} today, latest ${esc(new Date(hd[0].handed * 1000).toTimeString().slice(0, 5))})</span></summary><ul class="work">${hd.map(hrow).join("")}</ul></details>` : "")
    + '<p class="muted small">Dismiss only takes an item off this list; Have it finished sends it to the Archmage as your message, to find what was left undone and finish it.</p>';
}
let PACKAGE_BUSY = "", PACKAGE_MESSAGE = "";
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-install], [data-install-clear]");
  if (!b || !mine(b) || PACKAGE_BUSY || b.disabled) return;
  if (!b.dataset.install) { PACKAGE_MESSAGE = ""; renderDrawer(); return; }
  const request = b.dataset.install, agent = pressed();
  PACKAGE_BUSY = request; PACKAGE_MESSAGE = ""; b.disabled = true; b.textContent = "Installing…";
  const post = async (action, token) => {
    const r = await fetch("/api/packages/" + action, {method: "POST", agent, headers: {"Content-Type": "application/json"}, body: JSON.stringify({request, token})});
    const d = await r.json();
    if (!r.ok || d.error) throw new Error(d.error || "The Lab refused the request.");
    return d;
  };
  try {
    const grant = await post("token");
    if (!grant.token) throw new Error("Review the current request in Needs you.");
    const result = await post("install", grant.token);
    PACKAGE_MESSAGE = result.output || "No installation result. Check .venv before retrying.";
  } catch (err) { PACKAGE_MESSAGE = err.message || "No response. Check .venv before retrying."; }
  finally { PACKAGE_BUSY = ""; renderDrawer(); load(); }
});
function removeNeed(key) {
  S.needs = (S.needs || []).filter(x => x.key !== key);
  for (const message of S.digest || []) if ("h|" + message.key === key) {
    message.needs_you = false;
    if (SAYING === message.key) { $("say").hidden = true; SAYING = null; }
  }
}
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-dismiss]"); if (!b || !mine(b)) return; e.preventDefault(); b.disabled = true;
  if (b.dataset.local) store("nb-ack", store("nb-ack").concat([b.dataset.dismiss]));
  else { try { const d = await (await fetch("/api/needs/dismiss", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({key: b.dataset.dismiss})})).json(); if (d.error) { alert(d.error); b.disabled = false; return; } } catch (err) { b.disabled = false; return; } }
  if (S) removeNeed(b.dataset.dismiss); render();
});
const drawerFolds = new Set();
document.addEventListener("toggle", e => {
  const d = e.target;
  if (!d.matches?.("details[data-drawer-fold]") || !mine(d)) return;
  if (d.open) drawerFolds.add(d.dataset.drawerFold);
  else drawerFolds.delete(d.dataset.drawerFold);
}, true);
document.addEventListener("click", async e => {   // "Have it finished": the item goes to the Archmage as the owner's message and leaves the list
  const b = e.target.closest("[data-finish]"); if (!b || !mine(b)) return; e.preventDefault(); if (b.disabled) return; b.disabled = true; b.textContent = "Sending…";
  const it = needs().find(x => x.key === b.dataset.finish);
  try { const d = await (await fetch("/api/needs/finish", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(Object.assign({key: b.dataset.finish}, it && it.job ? {job: it.job} : {}))})).json();
    if (d.error) { alert(d.error); b.textContent = "Have it finished"; b.disabled = false; return; }
    if (S) { removeNeed(b.dataset.finish); S.handed = [{key: b.dataset.finish, handed: Date.now() / 1000, title: it ? it.title : "", who: it ? it.who : "herald", what: it ? it.what : ""}].concat(S.handed || []); }
    render(); if (typeof archLoad === "function") archLoad();
  } catch (err) { b.textContent = "Have it finished"; b.disabled = false; }
});
function inbox() { return (S.digest || []).map(asSay); }
function markNewsRead(keys) {
  const read = new Set(store("nb-read")), before = read.size;
  if (keys.includes(SAYING) && !read.has(SAYING)) {
    $("say").hidden = true;
    SAYING = null;
  }
  for (const key of keys) read.add(key);
  if (read.size === before) return false;
  store("nb-read", [...read]);
  return true;
}
// The Herald's list, grouped by line of inquiry or experiment, newest group first, each group by hour, newest first.
// A group is marked read when it is opened; "Mark all read" marks everything.
const NEWS_OPEN = new Set();
function newsDetail() {
  const H = S.hosts, all = inbox(), items = all.filter(m => m.importance !== "skip"), minor = all.filter(m => m.importance === "skip"), read = store("nb-read");
  const row = m => { const c = CAST[m.source] || CAST.herald, unread = !read.includes(sayKey(m)); return `<li${unread ? ' class="unread"' : ""}><button type="button" class="face" data-say="${esc(m.key)}" title="Hear it again">${pic(c.img, 36)}</button><div class="w-h">${unread ? '<i class="dot-new" title="not read"></i>' : ""}<b>${esc(m.headline)}</b>${m.needs_you ? '<span class="pill warn">needs you</span>' : m.importance === "now" ? '<span class="pill mid">now</span>' : ""}</div><div class="small">${esc(m.say)}</div><div class="muted small">${esc(c.name)} · ${new Date(m.ended * 1000).toTimeString().slice(0, 5)}${onSite(m.link) ? ` · <a data-ctx="report" href="${esc(m.link)}">full report</a>` : ""}</div></li>`; };
  const groups = {};
  for (const m of items) { const k = m.gkey || "other"; (groups[k] = groups[k] || {key: k, label: m.group || "Other", items: []}).items.push(m); }
  const gl = Object.values(groups).map(g => Object.assign(g, {items: g.items.sort((a, b) => b.ended - a.ended)})).sort((a, b) => b.items[0].ended - a.items[0].ended);
  const hour = t => new Date(t * 1000).toTimeString().slice(0, 2) + ":00";
  const body = g => { let h = null, o = ""; for (const m of g.items) { const hh = hour(m.ended); if (hh !== h) { if (h !== null) o += "</ul>"; o += `<h4 class="news-h">${hh}</h4><ul class="work">`; h = hh; } o += row(m); } return o + "</ul>"; };
  const nUnread = g => g.items.filter(m => !read.includes(sayKey(m))).length;
  const grp = g => { const n = nUnread(g); return `<details class="news-g" data-g="${esc(g.key)}"${NEWS_OPEN.has(g.key) ? " open" : ""}><summary><b>${esc(g.label)}</b> <span class="muted small">${plural(g.items.length, "message")}, latest ${new Date(g.items[0].ended * 1000).toTimeString().slice(0, 5)}</span>${n ? ` <span class="pill warn">${n} new</span>` : ""}${g.items.some(m => m.needs_you) ? ' <span class="pill warn">needs you</span>' : ""}</summary>${body(g)}</details>`; };
  const unread = items.filter(m => !read.includes(sayKey(m))).length;
  return '<p class="news-links"><button type="button" class="quiet" data-goto="needs">Needs you</button> <button type="button" class="quiet" data-goto="work">Background work</button></p>' + (machines().length ? `<h3>Machines</h3><div class="mrow">${machines().map(m => { const h = H[m.name]; return `<button type="button" class="st" data-goto="${esc(mKey(m.name))}"><i class="dot ${dotOf(h)}"></i>${esc(m.label)}<span class="muted small">${esc(h && h.ok ? h.say : WORDS[dotOf(h)])}</span></button>`; }).join("")}</div>` : "") + `
    <div class="news-top"><h3>Today</h3>${unread ? `<button type="button" id="news-all" class="quiet">Mark all read (${unread})</button>` : ""}</div>${gl.length ? gl.map(grp).join("") : '<p class="muted">The Herald has nothing for you today.</p>'}
    ${minor.length ? `<details data-drawer-fold="minor"${drawerFolds.has("minor") ? " open" : ""}><summary>${minor.length} left out as minor</summary><ul class="work">${minor.map(row).join("")}</ul></details>` : ""}
    <p class="muted small">She decides by <a href="/guide/what-matters.md">what matters to me</a>.</p>`;
}
document.addEventListener("toggle", e => { const d = e.target; if (!d.matches || !d.matches("details.news-g") || !mine(d)) return;
  const group = d.dataset.g;
  if (!d.open) { NEWS_OPEN.delete(group); return; }
  if (NEWS_OPEN.has(group)) return;   // Polling and reads in other tabs rebuild <details open>, firing toggle again.
  NEWS_OPEN.add(group);
  const keys = inbox().filter(m => m.importance !== "skip" && (m.gkey || "other") === group).map(sayKey);
  if (markNewsRead(keys)) setTimeout(() => { if (S) render(); }, 1500);
}, true);
document.addEventListener("click", e => { if (e.target.id !== "news-all" || !mine(e.target)) return; markNewsRead(inbox().map(sayKey)); render(); });
addEventListener("storage", e => {
  if (!S || e.key !== "nb-read") return;
  if (SAYING && store("nb-read").includes(SAYING)) {
    let before;
    try { before = JSON.parse(e.oldValue); } catch {}
    // Keep an explicitly replayed message open when another tab reads unrelated news.
    if (!Array.isArray(before) || !before.includes(SAYING)) {
      $("say").hidden = true;
      SAYING = null;
    }
  }
  render();
});
const shownNotices = new Set();
function providerNotices() {
  for (const {who, provider, t} of S.notices || []) {
    const name = who === "second-model" ? "Second model" : Object.hasOwn(CAST, who) && CAST[who].name;
    if (t < LAB.opened || !name || shownNotices.has(who + provider)) continue;
    const line = document.createElement("p");
    line.className = "small"; line.setAttribute("role", "status");
    line.textContent = name + " · This text holds words of your private list. It goes to " + provider + ".";
    const form = who === "owl" ? $("owl-form") : own(`[data-adv-panel="${who}"] #adv-form`);
    if (form && !form.closest("[hidden]")) form.before(line);
    else if (PAGE_CHAT) continue;  // A standalone chat hides main. Wait for its composer.
    else own("main.main").prepend(line);
    shownNotices.add(who + provider);
  }
}
function render() {
  const H = S.hosts, now = S.now || Date.now() / 1000;
  const {live, done} = workItems(), bad = live.concat(done).filter(w => /fail|timeout|cancel|error|waiting/.test(w.status)).length;
  // who needs you: the first one steps into the bar with a mark over the head
  const nall = needs(), nd = nall.filter(x => !x.old), n0 = nd[0] || nall[0], nb = $("need");
  const briefing = own(".briefing > .brief-actions");
  if (briefing) {
    briefing.hidden = false;
    briefing.querySelector('[data-open="needs"]').textContent = "Needs you · " + nall.length;
    briefing.querySelector('[data-open="work"]').textContent = "Background work · " + live.length;
  }
  if (nb) nb.innerHTML = n0 ? `<button type="button" class="quest ${n0.level}${nd.length ? "" : " folded"}" data-need="0" aria-label="Needs you · ${nall.length}" title="${esc(nall.length > 1 ? plural(nall.length, "item") + " wait for you: open the list" : n0.why)}">${pic((CAST[n0.who] || CAST.herald).img, 44)}<i class="mark">!</i><span class="need-label">${nall.length} to review</span><span class="pp-t">${esc((CAST[n0.who] || CAST.herald).name)}<small>${esc((n0.why || "").slice(0, 44))}</small></span>${nd.length > 1 ? `<span class="more">+${nd.length - 1}</span>` : ""}</button>` : "";
  if (n0) nb.querySelector(".quest").onclick = () => { if (OPEN !== "needs") openDrawer("needs"); };
  // who is working: one counter (a ring and a number of one width); its hover lists who, and when the next thing ends
  const ag = live.filter(w => w.kind === "agent" && CAST[w.who] && w.who !== "main" && /running|working|stopping/.test(w.status)), jobs = live.filter(w => w.kind === "job"), wk = $("working");
  // when the next thing ends: cluster jobs by their time limit (the latest it can end), agents by their usual time
  const ends = [];
  for (const m of slurms()) for (const j of H[m.name].jobs) if (j.state === "running") { const r = hms(j.limit) - hms(j.elapsed); if (r > 0) ends.push([r, "within"]); }
  for (const w of ag) if (w.status !== "stopping") { const r = (w.typical || 300) - (now - w.started); if (r > 0) ends.push([r, "in about"]); }
  for (const x of (S.experiments || [])) if (x.ends && x.ends > now) ends.push([x.ends - now, "in about"]);   // an experiment, by the Clockwright's estimate or the length given at its launch
  ends.sort((x, y) => x[0] - y[0]);
  if (wk) { const n = ag.length + jobs.length;
    wk.setAttribute("aria-label", "Background work · " + n);
    wk.innerHTML = `<span class="chip"><i class="ring${n ? " on" : ""}"></i><b>${n}</b><span class="work-label">running</span></span>`;
    wk.title = [n ? "Running: " + ag.map(w => CAST[w.who].name + ": " + (w.status === "stopping" ? "stopping " + w.name : w.note || w.name)).concat(jobs.length ? plural(jobs.length, "job") : []).join("; ") : "Nothing runs", ends.length ? `next ends ${ends[0][1]} ${span(ends[0][0])}` : ""].filter(Boolean).join(". "); }
  // news on the Herald, the state of the Archmage
  const read = store("nb-read"), unread = inbox().filter(m => m.importance !== "skip" && !read.includes(sayKey(m))).length;
  if ($("news-n")) { $("news-n").hidden = !unread; $("news-n").textContent = unread; $("news-s").textContent = unread ? unread + " new" : "no news"; }
  const A = S.arch || {}; if ($("pp-arch")) { $("pp-arch").classList.toggle("busy", !!A.busy); $("arch-s").textContent = A.busy ? (A.activity || "thinking").slice(0, 26) : "talk";
    const sh = $("arch-shield"); if (sh) { sh.hidden = !A.refused; sh.textContent = A.refused || ""; sh.title = A.refused ? `The Lab refused ${plural(A.refused, "step")} of his own in ${A.busy ? "this turn" : "his latest reply"}: he tried to do the work himself and was told to send a Hand. Open his chat to see which.` : ""; } }
  // the advisors: what each is doing, how many things wait to be discussed (a quiet count), and steps the Lab refused
  for (const [id, v] of Object.entries(S.advisors || {})) { const b = own(`.bar [data-adv="${id}"]`); if (!b) continue;
    b.classList.toggle("busy", !!v.busy); b.querySelector("small").textContent = v.busy ? (v.activity || "thinking").slice(0, 26) : v.discuss ? v.discuss + " to discuss" : "idle";
    b.classList.toggle("wants", !!v.discuss && !v.busy); const n = b.querySelector(".count"); n.hidden = !v.discuss; n.textContent = v.discuss || ""; n.title = v.discuss ? plural(v.discuss, "thing") + " to discuss, on the list in the chat" : "";
    const sh = b.querySelector(".shield"); sh.hidden = !v.refused; sh.textContent = v.refused || ""; sh.title = v.refused ? `The Lab refused ${plural(v.refused, "step")} in ${v.busy ? "this run" : "the latest reply"}. Open the thread to see which.` : ""; }
  for (const p of all(".bar .pp")) { const t = p.querySelector(".pp-t"), sm = t && t.querySelector("small"); if (t) p.title = t.firstChild.textContent + (sm ? ": " + sm.textContent : ""); }   // pictures only: name and status on hover
  renderDrawer(); newMessages(); castNow(); providerNotices();
  for (const line of all(".pick[open] .pick-limits")) showPickLimits(line);
  if ($("hosts")) {   // the page with all machines
    $("upd").textContent = S.updated ? "checked " + ago(S.updated) : "";
    $("hosts").innerHTML = machines().map(m => `<article class="host"><header><h3>${esc(m.label)}</h3></header>${m.kind === "slurm" ? slurmDetail(H[m.name], m.gpu_cap, m.name) : boxDetail(m.name, H[m.name])}</article>`).join("");
    if ($("done")) $("done").innerHTML = done.length ? `<ul class="work">${done.map(item).join("")}</ul>` : '<p class="muted">Nothing has finished today.</p>';
  }
  if ($("attention-live")) $("attention-live").innerHTML = bad ? `<p><span class="pill bad">${bad}</span> background job${bad > 1 ? "s" : ""} failed or waiting. <a href="#" id="see-work">See them</a></p>` : "";
  if ($("see-work")) $("see-work").addEventListener("click", e => { e.preventDefault(); if (OPEN !== "work") openDrawer("work"); });
  clearTimeout(LOAD_T); LOAD_T = setTimeout(() => load(false), (A.busy || ag.length || Object.values(S.advisors || {}).some(v => v.busy)) ? 4000 : 20000);
}
let LOAD_T = null;
async function load(force, agent = pressed()) {
  const stale = $("status-stale");
  try {
    if (force) {
      const r = await fetch("/api/refresh", {method: "POST", agent, body: "{}"});
      if (!r.ok) alert((await r.json()).error);
    }
    const r = await fetch("/api/status");
    if (!r.ok) throw new Error(r.status);
    S = await r.json();
    render();
    stale.hidden = true;
  } catch {
    clearTimeout(LOAD_T);
    LOAD_T = setTimeout(() => load(false), 4000);
    if (stale.hidden) stale.textContent = "Status unavailable since " + new Date().toLocaleTimeString() + ". Retrying…";
    stale.hidden = false;
  }
}
all(".bar [data-open], .briefing > .brief-actions [data-open]").forEach(b => b.addEventListener("click", () => openDrawer(b.dataset.open)));
async function signOut(onSuccess) {
  try {
    const r = await (await fetch("/api/logout", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"})).json();
    if (!r.ok) return alert(r.error || "Could not sign out.");
    onSuccess();
    delete window.LAB_OWNER;
    try { localStorage.removeItem("lab-owner"); } catch (e) {}
    location.reload();
  } catch (e) { alert("The Lab did not confirm sign-out. Please try again."); }
}
// ---- Project settings. Only an authenticated read supplies the editor.
function prefsMachine(m, added = false) {
  const field = (key, label, value, attrs = "") => `<label>${label}<input data-machine="${key}" value="${esc(value)}" ${attrs}></label>`;
  const csv = a => (a || []).join(", ");
  return `<fieldset class="prefs-machine"><legend>${esc(added ? "New machine" : m.name)}</legend>
    ${field("name", "Name", m.name, added ? "required" : "readonly")}
    ${field("label", "Display label", m.label, 'maxlength="24"')}
    <label>Kind<select data-machine="kind"><option value="box">Workstation</option><option value="slurm"${m.kind === "slurm" ? " selected" : ""}>Slurm cluster</option></select></label>
    ${field("ssh", "SSH aliases", csv(m.ssh))}
    ${field("partitions", "Monitored partitions", csv(m.partitions))}
    ${field("probe_partitions", "Probe partitions", csv(m.probe_partitions), m.kind === "slurm" ? "" : "disabled")}
    ${field("gpu_cap", "GPU cap", m.gpu_cap ?? "", 'type="number" min="1"')}
    ${field("ignore_gpus", "GPU numbers to ignore", csv(m.ignore_gpus))}
    <label>Pool labels, one name=label per line<textarea data-machine="pools" rows="2">${esc(Object.entries(m.pools || {}).map(([k, v]) => k + "=" + v).join("\n"))}</textarea></label>
    <button class="quiet" type="button" data-remove aria-label="Remove ${esc(m.name || "new machine")}">Remove machine</button></fieldset>`;
}
function prefsMachineValue(f) {
  const inputs = [...f.querySelectorAll("[data-machine]")];
  const issue = (name, message) => Object.assign(new Error(message), {field: inputs.find(x => x.dataset.machine === name)});
  const values = Object.fromEntries(inputs.map(x => [x.dataset.machine, ["label", "pools"].includes(x.dataset.machine) ? x.value : x.value.trim()]));
  const list = v => v.split(/[\s,]+/).filter(Boolean);
  const pools = values.pools.split("\n").filter(x => x.trim()).map(x => {
    const pair = x.split("=");
    pair[0] = pair[0].trim();
    if (pair.length !== 2 || !pair[0] || !pair[1]) throw issue("pools", "Write each pool on a separate line as name=label.");
    return pair;
  });
  const result = Object.fromEntries(pools);
  if (Object.keys(result).length !== pools.length) throw issue("pools", "Each pool name must occur only once.");
  const ignore = list(values.ignore_gpus);
  if (ignore.some(x => !/^\d+$/.test(x) || Number(x) > 63)) throw issue("ignore_gpus", "GPU numbers must be whole numbers from 0 to 63.");
  return {...values, ssh: list(values.ssh), partitions: list(values.partitions), gpu_cap: values.gpu_cap ? Number(values.gpu_cap) : null,
    probe_partitions: values.kind === "slurm" ? list(values.probe_partitions || "") : [],
    ignore_gpus: ignore.map(Number), pools: result};
}
function prefsFields(d) {
  const rows = [], add = (group, key, label, help, type = "text", attrs = "", id = "") =>
    rows.push({group, key, label, help, type, attrs, id, value: id ? d.cast[id][key] : d.lab[key]});
  add("General", "project", "Project name", "The name shown in the Lab and in page titles.");
  add("General", "papers_dir", "Papers folder", "Use a project-relative path, an absolute path or a path starting with ~/. The Writer needs separate read permission for outside sources.", "text", "required");
  add("General", "report_dir", "Report folder", "Leave blank to find docs/report, report or paper automatically.");
  for (const [id, c] of Object.entries(d.cast)) {
    if (c.families.length) add("Agents", "family", c.name + " · Provider", "Changing provider clears the saved model for this agent.", c.families, "", id);
    if (c.efforts.length) add("Agents", "effort", c.name + " · Effort", "Choose how much reasoning this agent should use.", c.efforts, "", id);
  }
  add("Machines", "machines", "Project machines", "Separate SSH aliases, partitions and GPU numbers with commas. List probe partitions to show advisory limits on approvals. Monitoring alone leaves these checks off. A blank cap means no cap. Remove and add to rename. Machines with extra settings must be renamed or removed in lab.json.", "machines");
  add("Schedule", "chatelaine_morning", "Morning review", "When the Chatelaine checks open items, in server time.", "time", "required");
  add("Schedule", "builder_evening", "Evening code review", "When the Builder reviews code on days without a proposal.", "time", "required");
  add("Schedule", "chatelaine_evening", "Daily log", "When the Chatelaine writes the daily log, in server time.", "time", "required");
  add("Privacy", "private", "Private project", "Limit this project to Claude. Private words block matching web searches and Lab commit messages. Your selected provider can still receive them in prompts. Private images block all providers.", "checkbox");
  add("Appearance", "screen_width", "Screenshot width", "Width in pixels for the Painter’s page captures.", "number", 'required min="600" max="4000"');
  add("Advanced", "daily_budget", "Daily budget (USD)", "Leave blank for unlimited spending. At the limit, new automatic runs pause until tomorrow. Direct chats remain available.", "number", 'min="0" step="any"');
  add("Advanced", "turn_stall_minutes", "End a silent chat turn after (minutes)", "Leave blank for no limit. A turn of the Archmage or an advisor is ended when its provider has written nothing for this long. A long command he waits for is silent too. The chat and News say so. It is not started again.", "number", 'min="1" max="1440"');
  add("Advanced", "turn_limit_minutes", "End any chat turn after (minutes)", "Leave blank for no limit. Counts the whole turn of the Archmage or an advisor, also when you started it.", "number", 'min="1" max="1440"');
  add("Advanced", "port", "Server port", "Used the next time the server starts.", "number", 'required min="1024" max="65535"');
  add("Advanced", "commit_large_file_mb", "Large file threshold", "Mark larger files on the commit page, in MB.", "number", 'required min="0" step="any"');
  const limits = d.lab.run_limits || {}, shared = d.lab.run_limit, number = 'required min="1" max="16"';
  rows.push({group: "Advanced", key: "run_limits", label: "Separate run limits", type: "checkbox", value: !!Object.keys(limits).length,
    help: "Set independent limits for Hands, reviewers and advisors instead of one shared limit. Each is a whole number from 1 to 16."});
  rows.push({group: "Advanced", key: "run_limit", label: "Shared run limit", type: "number", value: shared, attrs: number, separate: false,
    help: "How many background runs can start before more have to wait. The default is 4."});
  for (const [key, label, help] of [
    ["hands", "Hand run limit", "Worker jobs and automatic Archmage turns when they count towards the limit."],
    ["reviewers", "Reviewer run limit", "Reviews started by rules and jobs assigned to reviewers."],
    ["advisors", "Advisor run limit", "Consultations that agents start with advisors."]
  ]) rows.push({group: "Advanced", key, label, help, type: "number", value: limits[key] ?? shared, attrs: number, separate: true});
  add("Advanced", "archmage_bypass", "Let automatic Archmage turns bypass the run limit",
    "When off, rule-driven turns and job reports wait and count towards the shared or Hand limit. Messages you type never wait for a run slot.", "checkbox");
  return rows;
}
function prefsRow(r, i) {
  const names = {chatgpt: "ChatGPT (Codex)", claude: "Claude", gemini: "Gemini", metacentrum: "MetaCentrum", "": "Provider default"};
  const v = r.value ?? "", id = "prefs-input-" + i, attr = `id="${id}" aria-describedby="${id}-help"`;
  const value = r.type === "time" ? String(v).padStart(5, "0") : v;
  const control = r.type === "machines" ? `<div id="${id}">${v.map(m => prefsMachine(m)).join("")}<button type="button" data-add>Add machine</button></div>`
    : Array.isArray(r.type) ? `<select ${attr}>${[...new Set([...r.type, v])].map(x => `<option value="${esc(x)}"${x === v ? " selected" : ""}>${esc(names[x] || x)}</option>`).join("")}</select>`
    : `<input ${attr} type="${r.type}" ${r.attrs} ${r.type === "checkbox" ? (v ? "checked" : "") : `value="${esc(value)}"`}>`;
  const title = r.type === "machines" ? `<strong>${r.label}</strong>` : `<label for="${id}">${esc(r.label)}</label>`;
  return `<div class="prefs-row${r.type === "machines" ? " prefs-hosts" : ""}" data-index="${i}"><div>${title}
    <div class="muted small" id="${id}-help">${esc(r.help)}${r.id ? ` <a href="/cast/${encodeURIComponent(r.id)}#settings">Agent details</a>` : ""}</div></div>
    ${control}<button type="button" data-reset class="quiet" aria-label="Reset ${esc(r.label)}" disabled>Reset</button></div>`;
}
function prefsValue(r, el) {
  if (r.type === "machines") return [...el.querySelectorAll(".prefs-machine")].map(prefsMachineValue);
  if (r.type === "checkbox") return el.checked;
  if (r.type === "number") return el.value === "" ? null : Number(el.value);
  return r.key === "report_dir" && !el.value ? null : el.value;
}
function prefsSplit(rows, read) {
  const i = rows.findIndex(r => r.key === "run_limits");
  return read(rows[i], i);
}
function prefsPatch(rows, marks, read) {
  const lab = {}, cast = Object.create(null), changed = [];
  const split = prefsSplit(rows, read), limits = {};
  for (const [i, r] of rows.entries()) {
    if (r.separate !== undefined && r.separate !== split) continue;
    const value = read(r, i);
    if (r.separate) limits[r.key] = value;
    if (JSON.stringify(value) === r.saved) continue;
    changed.push(i);
    if (r.key === "run_limits" || r.separate) {
      lab.run_limits = limits;   // switching back to shared sends {}, otherwise include all three counts
      continue;
    }
    const target = r.id ? (cast[r.id] ||= {}) : lab;
    target[r.key] = value;
  }
  return {changed, body: {marks, lab, cast}};
}
(function projectSettings() {
  const root = $("prefs-page");
  if (!root) return;
  const direct = /^\/settings\/?$/.test(location.pathname);
  if (direct && /^#(cast|guide|reviews|open|other)$/.test(location.hash)) { location.replace("/manual" + location.hash); return; }
  let selected = direct && location.hash === "#appearance" ? "prefs-appearance" : direct ? location.hash.slice(1) : "";
  let timer, closing = false, writing = false, source;
  const editor = $("prefs-editor"), status = $("prefs-status"), error = $("prefs-error"), retry = $("prefs-retry");
  let version = 0, rows = [], marks, busy = false, dirty = false, editorHtml = "";
  const row = i => editor.querySelector('[data-index="' + i + '"]');
  const read = (r, i) => prefsValue(r, $("prefs-input-" + i));
  function warn(text, field) {
    error.hidden = !text;
    error.textContent = text;
    if (field) {
      const jump = document.createElement("button");
      jump.type = "button"; jump.className = "quiet"; jump.textContent = "Show setting";
      jump.onclick = () => {
        $("prefs-query").value = "";
        showSection(field.closest("section").querySelector("h2").id);
        field.focus();
      };
      error.append(" ", jump);
    }
    if (text) error.scrollIntoView({block: "nearest"});
  }
  function showSection(id) {
    selected = id;
    filter(); $("prefs-form").scrollTop = 0;
    if (direct && location.protocol !== "file:") history.replaceState(null, "", "#" + id);
  }
  function filter() {
    const split = prefsSplit(rows, read);
    const words = $("prefs-query").value.toLowerCase().trim().split(/\s+/);
    let count = 0, shown;
    for (const section of editor.querySelectorAll("section")) {
      const h = section.querySelector("h2");
      let any = false;
      for (const item of section.querySelectorAll(".prefs-row")) {
        const r = rows[item.dataset.index];
        const text = [h.textContent, item.textContent, r?.key, r?.id].join(" ").toLowerCase();
        const inactive = r?.separate !== undefined && r.separate !== split;
        if (r?.separate !== undefined) item.querySelector("input").disabled = inactive;
        item.hidden = inactive || !words.every(w => text.includes(w));
        if (!item.hidden) { any = true; count++; }
      }
      // A search result is temporary until the owner picks another page.
      if (any && (!shown || h.id === selected)) shown = h.id;
      editor.querySelector('a[href="#' + h.id + '"]').hidden = !any;
    }
    for (const section of editor.querySelectorAll("section")) {
      const id = section.querySelector("h2").id, current = shown === id;
      section.hidden = !current;
      const link = editor.querySelector('a[href="#' + id + '"]');
      if (current) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    $("prefs-count").textContent = count + (count === 1 ? " setting" : " settings");
    $("prefs-none").hidden = !!count;
  }
  function changed() {
    if (!marks) return;
    let problem;
    const patch = prefsPatch(rows, marks, (r, i) => {
      try { return read(r, i); } catch (e) { problem = e; return undefined; }
    });
    const n = patch.changed.length;
    dirty = !!n;
    if (dirty && !writing) status.textContent = "";
    $("prefs-changes").textContent = n ? "Changes pending" : "";
    rows.forEach((r, i) => { row(i).querySelector("[data-reset]").disabled = !patch.changed.includes(i); });
    return {body: patch.body, problem};
  }
  function lock() {
    clearTimeout(timer); closing = writing = false;
    version++;
    marks = null; editorHtml = ""; rows = []; editor.replaceChildren();
    busy = dirty = false;
    status.title = status.textContent = "";
    retry.hidden = false;
  }
  $("sign-out").addEventListener("click", () => {
    if (!busy && (!dirty || confirm("Discard unsaved changes and sign out?"))) { clearTimeout(timer); signOut(lock); }
  });
  function mount(d) {
    const query = $("prefs-query")?.value || "";
    const next = prefsFields(d);
    const markup = next.map(prefsRow);
    editorHtml = d.editor || editorHtml;
    editor.innerHTML = editorHtml;
    rows = next; marks = d.marks;
    rows.forEach((r, i) => {
      editor.querySelector('[data-group="' + r.group + '"]').insertAdjacentHTML("beforeend", markup[i]);
      r.saved = JSON.stringify(read(r, i));
    });
    for (const radio of editor.querySelectorAll("[name=bar-mode]")) radio.checked = radio.value === (document.documentElement.dataset.bar || "pics");
    shortcutControls();
    document.dispatchEvent(new Event("lab-settings-mounted"));
    $("prefs-query").value = query;
    filter();
  }
  function save() {
    clearTimeout(timer);
    if (!marks || busy) return;
    const {body, problem} = changed();
    if (!dirty) { warn(""); if (closing) close(); return; }
    const invalid = editor.querySelector("input:invalid, select:invalid, textarea:invalid");
    if (problem || invalid) {
      closing = false;
      const item = problem?.field || invalid;
      const group = item?.closest("section")?.querySelector("h2").textContent;
      warn((group ? group + " · " : "") + (problem?.message || invalid.validationMessage), item);
      return;
    }
    request(body);
  }
  function schedule(delay = 0) {
    source = pressed();
    warn("");   // Close must validate the corrected draft, not offer to discard it for the previous error.
    changed();
    clearTimeout(timer);
    timer = setTimeout(save, delay);
  }
  async function request(body) {
    if (busy) return;
    clearTimeout(timer);
    const sent = body && rows.map((r, i) => JSON.stringify(read(r, i)));
    busy = true; writing = !!body;
    const id = ++version, saving = !!body, abort = new AbortController();
    const timeout = setTimeout(() => abort.abort(), 30000);
    warn(""); retry.hidden = true;
    status.textContent = saving ? "Saving changes…" : "Loading settings…";
    if (marks) {
      $("prefs-fields").disabled = !saving; $("prefs-reload").disabled = true;
      $("prefs-changes").textContent = status.textContent;
    }
    try {
      const response = await fetch("/api/settings/" + (saving ? "save" : "read"), {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify(body || {}), cache: "no-store", signal: abort.signal, agent: saving ? source : pressed()});
      const data = await response.json().catch(() => null);
      if (id !== version) return;
      if (response.status === 401 || response.status === 403) {
        lock();
        warn(data?.error || "Open the owner address printed by lab serve and try again.");
        return;
      }
      if (!response.ok || data?.error || !data?.marks?.lab || !data.marks.cast || !data.lab || !data.cast || !(data.editor || editorHtml)) {
        warn(data?.error || "The Lab returned an incomplete response. Reload saved settings to check the files.");
        return;
      }
      if (saving) {
        // Keep the actual controls and any edits made while this request was in flight.
        marks = data.marks;
        const split = prefsSplit(rows, (_, i) => JSON.parse(sent[i]));
        rows.forEach((r, i) => {
          if (r.separate !== undefined && r.separate !== split) return;
          r.saved = sent[i];
          r.value = JSON.parse(r.saved);
        });
      } else mount(data);
      document.dispatchEvent(new CustomEvent("lab-project-colors", {detail: data.lab.colors}));
      status.textContent = saving ? "Saved" : "";
      status.title = data.recovery ? "Previous files kept temporarily in " + data.recovery : "";
    } catch (e) {
      if (id === version) warn(saving ? "The Lab did not confirm the save. Reload saved settings to check before trying again." : "Could not load settings. Check the connection and try again.");
    } finally {
      clearTimeout(timeout);
      if (id === version) {
        busy = writing = false;
        if (!error.hidden) { closing = false; status.textContent = ""; }
        retry.hidden = !!marks;
        if (marks) {
          $("prefs-fields").disabled = $("prefs-reload").disabled = false;
          changed();
          if (saving && error.hidden) {
            if (dirty) save();
            else if (closing) close();
          }
        }
      }
    }
  }
  async function signOutDevice(b) {
    b.disabled = true; warn("");
    const r = await fetch("/api/devices/revoke", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({device: b.dataset.device})}).then(r => r.json()).catch(() => ({error: "The Lab did not confirm it. Please try again."}));
    if (r.ok) b.closest("li").remove();
    else { b.disabled = false; warn(r.error); }
  }
  function switchLimits(toggle) {
    const leaving = rows.flatMap((r, i) => r.separate === !toggle.checked && JSON.stringify(read(r, i)) !== r.saved ? [i] : []);
    if (leaving.length && !confirm("Discard unsaved limits for the previous mode?")) toggle.checked = !toggle.checked;
    else for (const i of leaving) $("prefs-input-" + i).value = rows[i].value;
    filter();
  }
  editor.addEventListener("input", e => {
    if (!mine(e.target) || !marks || pressed()) return;
    if (e.target.id === "prefs-query") filter();
    else if (!e.target.closest("[data-local]")) {
      if (e.target.dataset.machine === "kind") {
        const probes = e.target.closest(".prefs-machine").querySelector('[data-machine="probe_partitions"]');
        probes.disabled = e.target.value !== "slurm";
        if (probes.disabled) probes.value = "";
      }
      if (rows[e.target.closest(".prefs-row")?.dataset.index]?.key === "run_limits") switchLimits(e.target);
      schedule(e.target.matches("select,[type=checkbox]") ? 0 : 450);
    }
  });
  editor.addEventListener("change", e => {
    if (mine(e.target) && marks && !pressed() && e.target.closest(".prefs-row:not([data-local])")) schedule();
  });
  editor.addEventListener("click", e => {
    const link = e.target.closest(".prefs-index nav a");
    if (link && mine(link)) {
      e.preventDefault(); showSection(link.hash.slice(1));
      return;
    }
    const b = e.target.closest("button");
    if (!b || !mine(b) || pressed()) return;
    if (b.id === "prefs-reload") {
      if (busy) return;
      if (!dirty || confirm("Discard unsaved changes and read the settings from disk?")) request();
    } else if (b.hasAttribute("data-clear")) {
      $("prefs-query").value = ""; filter(); $("prefs-query").focus();
    } else if (b.hasAttribute("data-device")) {
      signOutDevice(b);
    } else if (b.hasAttribute("data-bar-reset")) {
      editor.querySelector('[name=bar-mode][value=pics]').click();
    } else if (b.hasAttribute("data-reset")) {
      const i = Number(b.closest(".prefs-row").dataset.index);
      if (rows[i].key === "run_limits") {
        $("prefs-input-" + i).click();
        return;
      }
      row(i).outerHTML = prefsRow(rows[i], i);
      schedule(); filter(); row(i).querySelector("input,select,[data-add]")?.focus();
    } else if (b.hasAttribute("data-add")) {
      b.insertAdjacentHTML("beforebegin", prefsMachine({name:"", label:""}, true));
      b.previousElementSibling.querySelector("input").focus(); changed();
    } else if (b.hasAttribute("data-remove")) {
      const machine = b.closest(".prefs-machine");
      if (!confirm("Remove this machine from the project?")) return;
      machine.remove();
      editor.querySelector("[data-add]").focus(); schedule();
    }
  });
  editor.addEventListener("submit", e => {
    e.preventDefault();
    if (mine(e.target) && !pressed()) save();
  });
  function close() {
    if (writing) { closing = true; return; }
    if (dirty && error.hidden) { closing = true; save(); return; }
    if (dirty && !confirm("Discard the changes that could not be saved?")) return;
    root.close(); lock();
    if (direct) location.replace("/");
  }
  function open() {
    if (!root.open) { root.showModal(); request(); }
  }
  root.addEventListener("cancel", e => { e.preventDefault(); close(); });
  root.addEventListener("keydown", e => e.stopPropagation());
  $("prefs-close").addEventListener("click", close);
  document.addEventListener("click", e => {
    if (!e.target.closest('a[href="/settings"]') || !mine(e.target) || e.defaultPrevented || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button) return;
    e.preventDefault(); open();
  });
  retry.addEventListener("click", () => request());
  addEventListener("beforeunload", e => { if (dirty || writing) { e.preventDefault(); e.returnValue = true; } });
  addEventListener("pagehide", lock);
  addEventListener("pageshow", e => { if (e.persisted && root.open) request(); });
  addEventListener("storage", e => { if (root.open && (e.key === "lab-owner" || e.key === null)) { lock(); warn("The owner session changed. Load settings again to continue."); } });
  if (direct) open();
})();

// /settings, Appearance: the top bar's look, kept in this browser (nb-bar); read before the first paint by the head's script
document.addEventListener("change", e => { const r = e.target; if (r.name !== "bar-mode" || !mine(r)) return;
  try { localStorage.setItem("nb-bar", r.value); } catch (x) {}
  if (r.value === "auto") document.documentElement.dataset.bar = "auto"; else delete document.documentElement.dataset.bar;
  dispatchEvent(new Event("resize")); });
document.addEventListener("click", e => {
  const g = e.target.closest("[data-goto]");
  if (!g || !mine(g)) return;
  e.preventDefault();
  const toast = g.closest("#say");
  if (toast) { toast.hidden = true; SAYING = null; }
  if (OPEN === g.dataset.goto) return;
  NEWS_BACK = OPEN === "news" && !toast ? g.dataset.goto : "";
  openDrawer(g.dataset.goto);
  if (NEWS_BACK) $("drawer-back")?.focus();
});
document.addEventListener("click", e => {
  const b = e.target.closest("#drawer-back");
  if (!b || !mine(b)) return;
  const from = OPEN;
  openDrawer("news");
  all("#drawer-b [data-goto]").find(link => link.dataset.goto === from)?.focus();
});
$("drawer-size").addEventListener("click", e => { const b = e.target.closest("[data-size]"); if (b && OPEN) setSize(OPEN, b.dataset.size); });
if ($("refresh")) $("refresh").addEventListener("click", () => load(true));
if (PAGE_CHAT) { const cp = $("chat-page"); if (PAGE_CHAT === "archmage" && /^[a-f0-9]{16}$/.test(cp?.dataset.thread)) ARCH_ID = cp.dataset.thread; if (PAGE_CHAT.startsWith("adv:") && cp && cp.dataset.thread) advSt(PAGE_CHAT.slice(4)).tid = cp.dataset.thread; else if (PAGE_CHAT.startsWith("adv:")) advSt(PAGE_CHAT.slice(4)).tid = null; openDrawer(PAGE_CHAT); }
else try { const h = decodeURIComponent(location.hash.slice(1)), qs0 = new URLSearchParams(location.search), saved = qs0.has("shot") || qs0.get("chat") === "closed" ? null : objGet("nb-chat").open || null;
  const av = /^adv:([a-z]+)(?::([a-z0-9]+))?$/.exec(h); if (av && isTalker(av[1]) && av[2]) advSt(av[1]).tid = av[2];
  const d = av && isTalker(av[1]) ? "adv:" + av[1] : ["work", "owl", "archmage", "news", "needs"].includes(h) ? h : machines().some(m => m.name === h) ? mKey(h) : (saved && saved.startsWith("m:") && !mOf(saved) ? null : saved && saved.startsWith("adv:") && !isTalker(saved.slice(4)) ? null : saved);
  const qz = new URLSearchParams(location.search).get("size");   // ?size=narrow|half|full with a drawer in the address: the size it opens at (the Painter's pictures of the drawers use it)
  if (d && SIZES.includes(qz)) { const z = objGet("nb-size"); z.all = qz; objPut("nb-size", z); }
  if (d) openDrawer(d); } catch (e) {}
if (new URLSearchParams(location.search).has("shot")) addEventListener("load", () => setTimeout(() => { document.body.dataset.shotH = Math.max(document.documentElement.scrollHeight, document.body.scrollHeight); }, 300));   // the height of the page, for the Painter's picture
load(false);
document.addEventListener("click", e => { const f = e.target.closest(".face[data-say]"); if (!f || !mine(f) || !S) return; const w = inbox().concat(S.agents || []).find(a => sayKey(a) === f.dataset.say); if (w) { SAYING = null; say(w); } });
// ---- the character pages (/cast and /cast/<id>): what each is doing now, verdicts, lessons, instruction, settings, summon
function castNow() {
  const N = S && S.cast_now; if (!N) return;
  all("[data-now]").forEach(el => { const it = N[el.dataset.now] || []; el.textContent = it.length ? it.map(i => i.what + ", for " + mins(i.since)).join("; ") : "idle";
    const cn = el.closest(".cc-now"); if (cn && cn.dataset.busy !== (it.length ? "1" : "0")) { cn.dataset.busy = it.length ? "1" : "0"; const m = cn.nextElementSibling; if (m) m.textContent = (it.length ? "" : "idle · ") + m.textContent.replace(/^idle · /, ""); } });
}
const CP = own("[data-cast]");
if (CP) {
  const post = async (act, body) => { try { return await (await fetch("/api/cast/" + CP.dataset.cast + "/" + act, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)})).json(); } catch (e) { return {error: "The Lab's server did not answer."}; } };
  const tell = (form, d, ok) => { const m = form.querySelector(".form-msg"); if (m) { m.textContent = d.error ? d.error : ok; m.classList.toggle("bad", !!d.error); } return !d.error; };
  const verdict = async (f, v) => { const li = f.closest("li"), d = await post("verdict", {run: li.dataset.run, key: li.dataset.key, verdict: v, note: f.querySelector(".v-note").value}); if (!d.error) { f.dataset.verdict = d.verdict; if (d.verdict === "none") f.querySelector(".v-note").value = ""; } else alert(d.error); };
  CP.addEventListener("click", async e => { if (!mine(e.target)) return;   // every match below is the target or around it
    const vb = e.target.closest(".vb"), vl = e.target.closest("[data-lesson]"), del = e.target.closest("[data-del-lesson]");
    if (vb) { const f = vb.closest(".run-f"); verdict(f, f.dataset.verdict === vb.dataset.v ? "none" : vb.dataset.v); }
    if (vl) { const t = $("lesson-in"); t.value = vl.dataset.lesson; t.scrollIntoView({block: "center"}); t.focus(); t.setSelectionRange(t.value.length, t.value.length); }
    if (del) { if (del.dataset.sure) { const d = await post("lesson", {delete: del.dataset.delLesson}); if (d.error) alert(d.error); else location.reload(); } else { del.dataset.sure = 1; del.textContent = "Delete? Press again"; setTimeout(() => { delete del.dataset.sure; del.textContent = "Delete"; }, 4000); } }
  });
  CP.addEventListener("change", e => { const n = e.target.closest(".v-note"); if (n && mine(n)) { const f = n.closest(".run-f"); if (f.dataset.verdict !== "none") verdict(f, f.dataset.verdict); } });
  let castSaving = false, queuedModel = false, modelTimer;
  const draftModel = () => CP.querySelector('#settings-form input[name="model"]');
  addEventListener("beforeunload", e => {
    const model = draftModel();
    if (castSaving || (model && model.value !== model.defaultValue)) { e.preventDefault(); e.returnValue = true; }
  });
  CP.addEventListener("input", e => {
    if (e.target !== draftModel() || !mine(e.target) || pressed() || e.isComposing) return;
    clearTimeout(modelTimer);
    modelTimer = setTimeout(() => saveCast(e.target), 450);
  });
  CP.addEventListener("change", e => saveCast(e.target));
  async function saveCast(field) {
    const f = field.closest("#settings-form");
    if (!f || !field.name || !mine(field) || pressed() || !field.reportValidity()) return;
    const value = field.type === "checkbox" ? field.checked : field.value.trim();
    const model = draftModel();
    if (field === model) clearTimeout(modelTimer);
    if (!f.isConnected) return;
    if (castSaving) { if (field === model) queuedModel = true; return; }
    if (field === model && field.value === field.defaultValue) return;
    if (field.name === "family" && model && model.value !== model.defaultValue && !confirm("Discard the unsaved model change?")) {
      field.value = f.dataset.was;
      return;
    }
    castSaving = true;
    const controls = [...f.querySelectorAll("[name]")].filter(x => x !== model || field.name === "family");
    controls.forEach(x => x.disabled = true);
    tell(f, {}, "Saving…");
    const result = await post("settings", {was:f.dataset.was, [field.name]:value, refresh:field.name === "family" || undefined});
    castSaving = false;
    if (queuedModel) {
      queuedModel = false;
      if (field !== model || model.value.trim() !== value) setTimeout(() => saveCast(model), 0);
    }
    controls.forEach(x => x.disabled = false);
    if (!tell(f, result, "Saved.")) {
      if (field === model) return;
      if (field.type === "checkbox") field.checked = field.defaultChecked;
      else field.value = field.options ? ([...field.options].find(o => o.defaultSelected) || field.options[0]).value : field.defaultValue;
      return;
    }
    if (result.now) {
      const id = CP.dataset.cast;
      CAST[id].now = result.now;
      const refresh = id === "owl" ? OWL_MENU : id === "main" ? ARCH_SHOW : ADV[id]?.pickShow;
      refresh?.();
    }
    if (result.form) {
      f.nextElementSibling.remove();
      f.outerHTML = result.form;
      $("settings-form").elements.family.focus();
    } else if (field.type === "checkbox") field.defaultChecked = value;
    else if (field.options) {
      for (const option of field.options) option.defaultSelected = option.value === value;
    } else {
      if (field.value.trim() === value) field.value = value;
      field.defaultValue = value;
    }
  }
  CP.addEventListener("submit", async e => {
    if (!mine(e.target)) return; e.preventDefault(); const f = e.target;
    if (f.id === "settings-form") document.activeElement?.blur();
    else if (f.id === "lesson-form") { if (tell(f, await post("lesson", {add: $("lesson-in").value}), "Added.")) { history.replaceState(null, "", location.pathname + "#lessons"); location.reload(); } }
    else if (f.classList.contains("instr-form")) { if (tell(f, await post("instruction", {which: +f.dataset.which, text: f.querySelector("textarea").value}), "Saved at " + new Date().toTimeString().slice(0, 5) + ". Used from the next run.")) location.reload(); }
    else if (f.id === "summon-form") { const t = f.querySelector("textarea"); if (tell(f, await post("summon", {text: t.value}), "Sent to the Archmage.")) { t.value = ""; if (OPEN !== "archmage") openDrawer("archmage"); else archLoad(); } }
  });
}
// ---- an experiment page: the button with which the owner approves its bars and setup
async function submitExperiment(b, action, body) {
  const m = b.parentNode.querySelector(".form-msg");
  const check = action.startsWith("fix") ? "Check whether the Hand started before trying again." : "Check the experiment status before trying again.";
  b.disabled = true;
  try {
    const response = await fetch("/api/experiment/" + encodeURIComponent(b.dataset.name) + "/" + action, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    const d = await response.json();
    if (response.ok && d?.ok) return location.reload();
    m.textContent = d?.error || check;
  } catch (err) { m.textContent = "The Lab did not answer. " + check; }
  // The token may already be spent. Recheck the experiment before offering another request.
  m.classList.add("bad");
  b.textContent = "Reload experiment"; b.dataset.reload = "1"; b.disabled = false;
}
if ($("exp-approve")) $("exp-approve").addEventListener("click", async e => {
  const b = e.currentTarget;
  if (b.disabled) return;
  if (b.dataset.reload) return location.reload();
  const folder = $("exp-remote-folder");
  const approval = {bars_hash: b.dataset.bars, cost_hash: b.dataset.cost, cmd: b.dataset.cmd, shown: b.dataset.shown, token: b.dataset.token};
  if (folder && folder.closest(".exp-ask") === b.closest(".exp-ask")) {
    const path = folder.value;
    folder.setCustomValidity(!path || (path.length <= 1024 && /^(?:\/[A-Za-z0-9_][A-Za-z0-9_.-]{0,254})+$/.test(path)) ? ""
      : "Enter an absolute path of up to 1024 characters. Use letters, digits, underscores, dots or hyphens. Start each folder name with a letter, digit or underscore.");
    if (!folder.reportValidity()) return;
    approval.remote_folder = path;
    approval.remote_mark = folder.dataset.mark;
  }
  return submitExperiment(b, "approve", approval);
});
for (const [action, button] of [["force", $("exp-force")], ["withdraw", $("exp-withdraw")], ["partial", $("exp-partial")]]) if (button) button.addEventListener("click", async e => {
  const b = e.currentTarget;
  if (b.disabled) return;
  if (b.dataset.reload) return location.reload();
  if (action === "partial" && !$("exp-partial-reason").reportValidity()) return;
  return submitExperiment(b, action, {cmd: b.dataset.cmd, token: b.dataset.token, reason: action === "partial" ? $("exp-partial-reason").value : undefined});
});
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-judge-point], #cm-builder [data-builder-point]");
  if (!b || !mine(b) || b.disabled) return;
  const builder = b.dataset.builderPoint !== undefined;
  b.disabled = true;
  const d = builder ? await advPost("maintainability", "finding", {point: Number(b.dataset.builderPoint), token: b.dataset.token})
    : await advPost("referee", "blocking", {name: b.dataset.name, point: Number(b.dataset.judgePoint), token: b.dataset.token});
  if (!b.isConnected) return;
  if (d.error) { b.parentNode.querySelector(".form-msg").textContent = d.error; return; }
  b.dataset.token = d.token;
  b.disabled = false;
  advOpen(builder ? "maintainability" : "referee", d.thread);
});
all("[data-fix-point], #exp-fix").forEach(button => button.addEventListener("click", async e => {
  const b = e.currentTarget, m = b.parentNode.querySelector(".form-msg");
  if (b.disabled) return;
  if (b.dataset.reload) return location.reload();
  const point = b.dataset.fixPoint;
  if (point === undefined && $("exp-fix-allow").checked && !$("exp-fix-note").value.trim()) { m.textContent = "Write in the note what this round may change."; m.classList.add("bad"); return; }   // the server refuses it too
  const body = {token: b.dataset.token};
  if (point === undefined) Object.assign(body, {note: $("exp-fix-note").value, allow: $("exp-fix-allow").checked});
  return submitExperiment(b, point === undefined ? "fix" : "fix-point/" + point, body);
}));
// ---- an experiment page, "Steps and reviews": a tag (or the note of a stage) opens its finding under the block, one at
// a time, and closes it on a second click; ?review=<key> opens one on load (numbers-traced, time, ...)
all(".sr").forEach(sr => {
  const show = k => {
    sr.querySelectorAll("button[data-k]").forEach(b => b.setAttribute("aria-expanded", b.dataset.k === k ? "true" : "false"));
    sr.querySelectorAll(".sr-f").forEach(f => { f.hidden = f.dataset.k !== k; });
  };
  sr.addEventListener("click", e => { if (!mine(e.target)) return;   // every match below is the target or around it
    const point = e.target.closest(".sr-settle button[data-point-token]");
    if (point) {
      const row = point.parentNode, {name, who, run} = row.dataset;
      point.disabled = true;
      advPost(who, "point", {name, run, token: point.dataset.pointToken}).then(d => {
        if (d.error) { row.querySelector("span").textContent = d.error; return; }
        point.dataset.pointToken = d.token;
        point.disabled = false;
        advOpen(who, d.thread);
      });
      return;
    }
    const settle = e.target.closest(".sr-settle button");
    if (settle) {
      const row = settle.parentNode, {name, who, run, token} = row.dataset, level = row.querySelector("select").value;
      settle.disabled = true;
      fetch(`/api/experiment/${encodeURIComponent(name)}/settle`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({who, run, token, level})})
        .then(r => r.json()).then(r => { if (r.error) row.querySelector("span").textContent = r.error; else location.reload(); })
        .catch(() => { row.querySelector("span").textContent = "Reload the page to check whether the point was settled."; });
      return;
    }
    const go = e.target.closest(".sr-go button");
    if (go) {   // the owner sends a reviewer on this page: the Lab starts him
      if (go.dataset.reload) return location.reload();
      const m = go.parentNode.querySelector(".form-msg"); go.disabled = true; m.textContent = "Sending…";
      function retry(message) {
        m.textContent = message; m.classList.add("bad");
        go.textContent = "Reload review"; go.dataset.reload = "1"; go.disabled = false;
      }
      fetch(`/api/experiment/${encodeURIComponent(go.dataset.name)}/review/${go.dataset.who}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({token: go.dataset.token})})
        .then(r => r.json()).then(r => { if (r.ok) location.reload(); else retry(r.error || "Check whether the review started."); })
        .catch(() => retry("The Lab did not answer. Check whether the review started before sending it again."));
      return;
    }
    const b = e.target.closest("button[data-k]");
    if (b) return show(b.getAttribute("aria-expanded") === "true" ? "" : b.dataset.k);
    const a = e.target.closest('a[href="#run-record"]'), rr = $("run-record");
    if (a && rr) rr.open = true;
  });
  let q = null; try { q = new URLSearchParams(location.search).get("review"); } catch (e) {}
  if (q && [...sr.querySelectorAll(".sr-f")].some(f => f.dataset.k === q)) show(q);
});
// ---- the commit page: tick files, edit the message, press Commit; then, as its own step, Push
function commitDiff(pre, result) {
  pre.textContent = result.error || "";
  if (result.error) return;
  for (const line of (result.text || "(no difference)").split(/(?<=\n)/)) {
    const kind = line.startsWith("@@") ? "hunk" : line.startsWith("+") ? "add" : line.startsWith("-") ? "remove" : "";
    if (!kind) { pre.append(line); continue; }
    const span = document.createElement("span");
    span.className = kind;
    span.textContent = line;
    pre.append(span);
  }
  if (result.more) pre.append('\n… ' + result.more + ' more line' + (result.more > 1 ? 's' : '') + ' not shown');
}
if ($("cm-form") || $("cm-push")) {
  const ticks = () => all(".cm-tick");
  const count = () => { const n = ticks().filter(t => t.checked).length; if ($("cm-count")) $("cm-count").textContent = n ? `${n} file${n > 1 ? "s" : ""} ticked` : "nothing ticked"; };
  const mark = (box, k) => { box.checked = k.length > 0 && k.every(t => t.checked); box.indeterminate = !box.checked && k.some(t => t.checked); };
  const sync = () => { all(".cm-fold").forEach(f => mark(f, ticks().filter(t => t.dataset.in === f.dataset.folder)));
    all(".cm-all").forEach(a => mark(a, [...a.closest(".cm-g").querySelectorAll(".cm-tick")])); count(); };
  all(".cm-fold").forEach(f => f.addEventListener("change", () => { ticks().filter(t => t.dataset.in === f.dataset.folder).forEach(t => { t.checked = f.checked; }); sync(); }));
  all(".cm-all").forEach(a => a.addEventListener("change", () => { a.closest(".cm-g").querySelectorAll(".cm-tick").forEach(t => { t.checked = a.checked; }); sync(); }));
  ticks().forEach(t => t.addEventListener("change", sync)); sync();
  all(".cm-diff").forEach(d => d.addEventListener("toggle", async () => { if (!d.open || d.dataset.done) return; d.dataset.done = 1; const pre = d.querySelector("pre");
    try { const r = await (await fetch("/api/commit/diff?path=" + encodeURIComponent(d.dataset.path) + (d.dataset.staged ? "&staged=1" : ""))).json(); commitDiff(pre, r); }
    catch (e) { pre.textContent = "The Lab's server did not answer."; } }));
  const say = (b, text, bad) => { const m = b.parentNode.querySelector(".form-msg"); m.textContent = text; m.classList.toggle("bad", !!bad); };
  all(".commit [data-revision] button[data-change]").forEach(b => b.addEventListener("click", () => {
    const {revision, time} = b.closest("[data-revision]").dataset;
    const action = b.dataset.change === "split" ? "suggest a split into smaller commits for" : "suggest a new commit message for";
    if (OPEN !== "archmage") openDrawer("archmage");
    own(".arch-layout")?.classList.remove("browse");
    appendDraft(contextBox($("arch-form"), $("arch-in")),
      "Please " + action + " saved proposal " + revision + " (timestamp " + time + "). If the proposal has changed, ask me first. Leave the queue and files unchanged.");
  }));
  const save = $("cm-save"), single = $("cm-commit"), series = $("cm-series"), busy = single?.disabled;
  const boxes = all("#cm-msg, .cm-next textarea");
  const changed = box => box.value !== box.defaultValue;
  let pending = false, seriesSpent = false, messagesApplied = false;
  window.addEventListener("beforeunload", e => {
    if (!messagesApplied && boxes.some(changed)) { e.preventDefault(); e.returnValue = true; }
  });
  const refresh = () => {
    if (pending || !save) return;
    save.disabled = !boxes.some(changed);
    single.disabled = busy || boxes.slice(1).some(changed);
    if (series) series.disabled = seriesSpent || boxes.some(changed) || ticks().some(t => t.checked !== t.defaultChecked);
  };
  boxes.forEach(box => box.addEventListener("input", refresh));
  all(".cm-tick, .cm-fold, .cm-all").forEach(t => t.addEventListener("change", refresh));
  window.addEventListener("pageshow", refresh); refresh();
  const lockMessages = locked => {
    pending = locked;
    boxes.forEach(box => box.readOnly = locked);
    if (save) save.disabled = true;
    if (series) series.disabled = true;
    single.disabled = locked || busy;
    refresh();
  };
  if ($("cm-commit")) $("cm-commit").addEventListener("click", async e => {
    const b = e.currentTarget, files = ticks().filter(t => t.checked).map(t => t.value), staged = (own('input[name="cm-staged"]:checked') || {}).value || null;
    if (!files.length) return say(b, "Nothing is ticked.", true);
    if (!$("cm-msg").value.trim()) return say(b, "The message is empty.", true);
    lockMessages(true); say(b, "Committing…");
    try { const d = await (await fetch("/api/commit", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({files, message: $("cm-msg").value, staged, token: $("cm-form").dataset.token, once: $("cm-form").dataset.once, proposal: $("cm-form").dataset.proposal})})).json();
      if (d.once) $("cm-form").dataset.once = d.once;   // a press that committed nothing gets a new one-time token
      if (d.error) { say(b, d.error, true); lockMessages(false); return; }
      $("cm-done").innerHTML = `<div class="cm-ok"><p><span class="pill good">committed</span> <code>${esc(d.short)}</code> ${esc(d.summary)}</p><pre class="mono small">${esc(d.stat || "")}</pre>${d.message ? `<pre class="mono small">${esc(d.message)}</pre>` : ""}<p class="small">${d.files.length} file${d.files.length > 1 ? "s" : ""} in the commit.${d.message ? " A hook or git's own cleanup changed the message; the commit holds it as below." : ""} The page reloads in a moment to show what is left and the Push step.</p>${d.note ? `<p class="small cm-warn-t">${esc(d.note)}</p>` : ""}</div>`;
      messagesApplied = true;
      say(b, ""); setTimeout(() => location.reload(), d.message || d.note ? 10000 : 2500);
    } catch (err) { say(b, "The Lab's server did not answer.", true); lockMessages(false); }
  });
  if (save) {
    save.addEventListener("click", async () => {
      lockMessages(true);
      say(save, "Saving messages…");
      try {
        const d = await (await fetch("/api/commit/messages", {method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({token: $("cm-form").dataset.token, once: save.dataset.once, messages: boxes.map(box => box.value)})})).json();
        if (d.ok) { messagesApplied = true; return location.reload(); }
        say(save, d.error || "Could not save. Reload the page.", true);
        if (!d.once) return;
        save.dataset.once = d.once;
        lockMessages(false);
      } catch (err) { say(save, "The Lab's server did not answer. Reload to check the messages.", true); }
    });
  }
  if ($("cm-series")) {
    $("cm-series").addEventListener("click", async e => {
      seriesSpent = true;
      const b = e.currentTarget; lockMessages(true); say(b, "Committing…");
      try { const d = await (await fetch("/api/commit/all", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({token: $("cm-form").dataset.token, once: b.dataset.once})})).json();
        if (d.once) $("cm-form").dataset.once = d.once;   // nothing was committed: the single Commit button stays usable
        const done = (d.done || []).map(c => `<p><span class="pill good">committed</span> <code>${esc(c.short)}</code> ${esc(c.summary)}</p>${c.message ? `<pre class="mono small">${esc(c.message)}</pre><p class="small">A hook or git's own cleanup changed the message; the commit holds it as above.</p>` : ""}`).join("");
        if (!done) { lockMessages(false); return say(b, d.error || "Nothing was committed.", true); }
        $("cm-done").innerHTML = `<div class="cm-ok">${done}${d.error ? `<p class="small">${esc(d.error)}</p>` : ""}<p class="small">The page reloads in a moment to show what is left and the Push step.</p></div>`;
        say(b, ""); setTimeout(() => location.reload(), d.error || (d.done || []).some(c => c.message) ? 10000 : 2500);
      } catch (err) { say(b, "The Lab's server did not answer.", true); }
    });
  }
  if ($("cm-push-b")) $("cm-push-b").addEventListener("click", async e => {
    const b = e.currentTarget; b.disabled = true; say(b, "Pushing…");
    try { const d = await (await fetch("/api/commit/push", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({once: b.dataset.once})})).json();
      if (d.once) b.dataset.once = d.once;
      if (d.error) { say(b, d.error, true); b.disabled = false; } else say(b, `Pushed to ${d.upstream}.`);
    } catch (err) { say(b, "The Lab's server did not answer.", true); b.disabled = false; }
  });
  const bl = $("cm-builder"); if (bl && /waiting|running/.test(bl.dataset.state)) { const poll = async () => { try { const r = await (await fetch("/api/commit/builder")).json(); const n = document.createElement("div"); n.innerHTML = r.html; const nb = n.firstElementChild; if (nb) { $("cm-builder").replaceWith(nb); if (/waiting|running/.test(nb.dataset.state)) setTimeout(poll, 8000); } } catch (e) { setTimeout(poll, 15000); } }; setTimeout(poll, 8000); }
}
// ---- rebuild a paper from the sources in its folder
own(".paper-build button[data-paper-build]")?.addEventListener("click", async e => {
  const b = e.currentTarget;
  if (!e.isTrusted || !mine(b) || pressed() || b.disabled || !b.dataset.once) return;
  const status = b.nextElementSibling, log = status.nextElementSibling;
  b.disabled = true; log.hidden = true;
  status.classList.remove("bad"); status.textContent = "Building…";
  try {
    const response = await fetch("/api/paper/" + encodeURIComponent(b.dataset.paperBuild) + "/build", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({once: b.dataset.once})
    });
    const d = await response.json();
    if (response.ok && d.published === true && !d.error && d.steps?.length && d.steps.every(step => step.code === 0)) {
      status.textContent = "PDF rebuilt. Reload to see the updated page.";
      location.reload();
      return;
    }
    status.textContent = d.error || "The Lab did not confirm the build.";
    if (d.once) { b.dataset.once = d.once; b.disabled = false; }
    else status.textContent += " Reload the page before trying again.";
    const tail = d.facts?.tail || [];
    log.textContent = [...(d.steps || []).map(step => step.tool + " · " + step.code),
      ...(d.facts?.errors || []).filter(line => !tail.includes(line)), ...tail].join("\n");
    log.hidden = !log.textContent;
  } catch {
    status.textContent = "The Lab did not confirm the build. Reload to check the build log.";
  }
  status.classList.add("bad");
});
// ---- the left panel: the one search, the tabs, folds remembered in this browser, the marks of what you have not seen, the strip
const SIDE = $("side");
let FILTER_WAS = null, PREVIOUS_QUERY = "", FIND_BACK = null, COMMANDS = [], CHOSEN = -1;
function seenBase() { try { let b = +localStorage.getItem("nb-seen-base"); if (!b) { b = Math.floor(Date.now() / 1000); localStorage.setItem("nb-seen-base", b); } return b; } catch (e) { return 0; } }
function navMarks() {
  if (!SIDE) return;
  const seen = objGet("nb-seen"), base = seenBase();
  SIDE.querySelectorAll("a[data-ch]").forEach(a => {
    const u = a.querySelector(".u"); if (!u) return;
    const s = seen[decodeURIComponent(a.pathname)] || base, p = +(a.dataset.pb || 0) > s, n = +a.dataset.ch > s;
    u.hidden = !(p || n); u.classList.toggle("p", p);
    u.title = p ? "A reviewer ruled flag or return since you last opened this page" : n ? "Changed since you last opened it: a review ruled, a correction was added, or it was scored" : "";
  });
  SIDE.querySelectorAll("details.lg").forEach(d => {   // a folded group shows the strongest mark of what it holds
    const u = d.querySelector(":scope > summary .u"); if (!u) return;
    const inner = [...d.querySelectorAll(":scope > .lb .u")].filter(x => !x.hidden && !x.closest("[data-out]")), p = inner.some(x => x.classList.contains("p"));
    u.hidden = d.open || !inner.length; u.classList.toggle("p", p); u.title = inner.length ? `${inner.length} page${inner.length > 1 ? "s" : ""} changed since you last opened ${inner.length > 1 ? "them" : "it"}` + (p ? ", a reviewer ruled flag or return" : "") : "";
  });
}
// Position the native top-layer popup against the button even when the sidebar scrolls.
function anchorPanel(panel, button) {
  if (!panel.matches(":popover-open")) {
    if (sidePopup?.panel === panel) sidePopup = null;
    return;
  }
  sidePopup = {panel, button};
  positionPanel();
}
function positionPanel() {
  if (!sidePopup) return;
  const {panel, button} = sidePopup, r = button.getBoundingClientRect();
  if (!r.width || r.bottom <= 0 || r.top >= innerHeight) { panel.hidePopover(); return; }
  const above = r.top - 14, below = innerHeight - r.bottom - 14;
  const up = below < panel.scrollHeight + 2 && above > below;
  panel.style.maxHeight = Math.max(0, up ? above : below) + "px";
  panel.style.top = (up ? r.top - panel.offsetHeight - 6 : r.bottom + 6) + "px";
  panel.style.left = Math.max(8, Math.min(innerWidth - panel.offsetWidth - 8, r.right - panel.offsetWidth)) + "px";
}
addEventListener("resize", positionPanel);
addEventListener("scroll", positionPanel, true);
function navOptions(section, lines) {
  const tab = section.dataset.sec, key = LAB.projectId && "nb-filter:" + LAB.projectId + ":" + tab, saved = key ? objGet(key) : {};
  const rows = [...section.querySelectorAll("a[data-facets]")].map(a =>
    ({a, parent: a.parentElement, ...JSON.parse(a.dataset.facets)}));
  if (!rows.length) return;
  const bar = document.createElement("div"), status = document.createElement("span");
  bar.className = "nav-options"; status.setAttribute("role", "status");
  const controls = [];
  function select(name, label, first, choices) {
    const field = document.createElement("select");
    field.name = name; field.setAttribute("aria-label", label);
    field.add(new Option(first, ""));
    for (const item of choices) {
      const [value, text] = Array.isArray(item) ? item : [item, item];
      field.add(new Option(text, value));
    }
    if (typeof saved[name] === "string") field.value = saved[name];
    if (field.selectedIndex < 0) field.selectedIndex = 0;
    controls.push(field); bar.append(field);
  }
  if (tab === "library") {
    const topics = [...new Set(rows.flatMap(r => r.topic))].sort();
    select("topic", "Topic", "All topics", topics.map(t => ["=" + t, t]).concat([["?", "Unknown topic"]]));
    select("use", "Cited by", "All uses", ["Paper", "Investigation", "Not cited", "Unknown"]);
    select("depth", "How it was read", "All readings", ["Full text", "Fetch summary", "Abstract only", "Unknown"]);
    const sort = [["year", "Year · newest first"]];
    if (rows.some(r => r.created)) sort.push(["created", "Recently added locally"]);
    select("sort", "Sort Library", "Author", sort);
  } else if (tab === "questions") {
    for (const r of rows) lines.push([r.id, r.a.querySelector(".t").textContent]);
    select("state", "Investigation state", "All states", ["Open", "Suggested", "Partly concluded", "Concluded", "Closed"]);
  } else {
    select("line", "Investigation", "All investigations", [...lines, ["?", tab === "findings" ? "No recorded link" : "None"]]);
    if (tab === "experiments") {
      select("state", "Experiment state", "All states", [["flight", "In flight"], ["approval", "Needs approval"], ["ready", "Ready"], ["running", "Running"],
        ["problems", "Has a point open"], ["audited", "Audited"], ["failed", "Failed"], ["notstarted", "Not started"],
        ["ran", "Ran"], ["scored", "Scored"], ["older", "Older record"]]);
      if (rows.some(r => r.partial)) select("partial", "Result completeness", "All results", [["partial", "Partial results"]]);
      select("sort", "Sort experiments", "Newest by day", [["changed", "Recently changed"]]);
    } else {
      select("state", "Finding state", "All states", ["Confirmed", "Unconfirmed", "Unknown"]);
      select("unread", "Finding updates", "All updates", ["Unread"]);
    }
  }
  const days = [...section.querySelectorAll("details.day")].map(d => {
    const summary = d.querySelector("summary"), date = summary.querySelector(".t").textContent;
    const entries = [...d.querySelectorAll(".r")];
    for (const a of entries) a.dataset.t += " " + date + " " + d.dataset.k.slice(4);
    return {d, summary, title: summary.title, date, entries, diary: !!summary.querySelector(".dy"), badge: summary.querySelector(".cnt")};
  });
  const reset = document.createElement("button");
  reset.type = "button"; reset.className = "quiet"; reset.textContent = "Reset";
  reset.setAttribute("aria-label", "Reset " + (tab === "questions" ? "investigation" : tab) + " filters and sort");
  reset.disabled = true;
  const heading = section.querySelector(".gh"), button = document.createElement("button");
  const noun = tab === "questions" ? "investigations" : tab, title = "Filter and sort " + noun;
  const empty = document.createElement("p");
  empty.className = "nav-none"; empty.hidden = true;
  empty.textContent = "No " + (tab === "library" ? "library entries" : noun) + " match these filters.";
  button.type = "button"; button.className = "nav-tool";
  button.innerHTML = '<svg aria-hidden="true" width="15" height="15" viewBox="0 0 16 16" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M1 3h14M4 8h8M7 13h2"/></svg>';
  bar.id = "nav-filters-" + tab; bar.setAttribute("popover", "");
  bar.setAttribute("role", "group"); bar.setAttribute("aria-label", title);
  button.setAttribute("popovertarget", bar.id);
  bar.addEventListener("toggle", () => anchorPanel(bar, button));
  bar.append(status, reset); heading.append(button); heading.after(bar, empty);
  const marker = $("tab-" + tab), label = marker?.title;
  let sorted = "", folds;
  function apply(save) {
    const f = Object.fromEntries(controls.map(c => [c.name, c.value]));
    const active = controls.filter(c => c.value).length;
    if (save && key) objPut(key, active ? f : {});
    reset.disabled = !active;
    button.title = title + (active ? " · " + active + " active" : "");
    button.setAttribute("aria-label", button.title);
    section.toggleAttribute("data-filtered", !!active);
    if (marker) {
      marker.toggleAttribute("data-filtered", !!active);
      marker.title = label + (active ? " · Filters or sorting active" : "");
      marker.setAttribute("aria-label", marker.title);
    }
    if (!active && !save) { status.textContent = rows.length + " of " + rows.length; return; }
    let count = 0;
    for (const r of rows) {
      const show = (!f.state || (f.state === "flight" ? ["approval", "ready", "running", "ran"].includes(r.state) : r.state === f.state || r.filed === f.state))
        && (!f.partial || r.partial)
        && (!f.line || (f.line === "?" ? !r.line.length : r.line.includes(f.line)))
        && (!f.topic || (f.topic === "?" ? !r.topic.length : r.topic.includes(f.topic.slice(1))))
        && (!f.use || r.use.includes(f.use)) && (!f.depth || r.depth === f.depth)
        && (!f.unread || !r.a.querySelector(".u").hidden);
      r.a.toggleAttribute("data-out", !show);
      if (show) count++;
    }
    if (f.sort && sorted !== f.sort) {
      const value = r => +(f.sort === "changed" ? r.changed || r.a.dataset.ch : r[f.sort]) || 0;
      for (const r of [...rows].sort((a, b) => value(b) - value(a))) section.append(r.a);
      for (const {d} of days) section.append(d);   // diary links stay below the sorted experiments
    } else if (!f.sort && sorted) {
      for (const r of rows) r.parent.append(r.a);
    }
    sorted = f.sort || "";
    const expand = !sorted && !!(f.state || f.line || f.partial);
    if (expand && !folds) folds = new Map(days.map(({d}) => [d, FILTER_WAS?.get(d) ?? d.open]));
    for (const {d, summary, title, date, entries, diary, badge} of days) {
      const visible = entries.filter(a => !a.hasAttribute("data-out")).length;
      d.toggleAttribute("data-out", !diary && (!!sorted || !visible));
      d.toggleAttribute("data-flat", !!sorted);
      badge.textContent = visible;
      summary.title = sorted ? date + " · Diary" : active ? date + " · " + visible + " of " + entries.length + " experiments" : title;
      if (folds) {
        const open = expand ? !!visible : folds.get(d);
        if (FILTER_WAS) FILTER_WAS.set(d, open);
        else if (d.open !== open) { d.dataset.prog = 1; d.open = open; }
      }
    }
    if (!expand) folds = null;
    empty.hidden = count > 0;
    status.textContent = count ? count + " of " + rows.length : "No matches";
    if (save) {
      if (FILTER_WAS) navFilter($("nav-q").value);
      navMarks();
    }
  }
  reset.addEventListener("click", () => { controls.forEach(c => { c.value = ""; }); apply(true); });
  bar.addEventListener("change", () => apply(true));
  if (tab === "findings") addEventListener("storage", e => {
    if (e.key !== "nb-seen") return;
    navMarks();
    if (controls.some(c => c.name === "unread" && c.value)) {
      apply(false);
      if (FILTER_WAS) navFilter($("nav-q").value);
    }
  });
  apply(false);
}
if (SIDE) {
  // opening a page marks it seen, with the time of its last change as the server gave it
  const current = decodeURIComponent(location.pathname);
  const mine = [...SIDE.querySelectorAll("a[data-ch]")].find(a => decodeURIComponent(a.pathname) === current);
  if (mine) { seenBase(); const sn = objGet("nb-seen"); sn[current] = Math.max(+mine.dataset.ch, +(mine.dataset.pb || 0), sn[current] || 0); objPut("nb-seen", sn); }
  navMarks();
  const lines = [], investigations = $("nav-lines");
  if (investigations) navOptions(investigations, lines);
  SIDE.querySelectorAll(".ng:not(#nav-lines)").forEach(section => navOptions(section, lines));
  if (SIDE.querySelector("#nav-exps[data-filtered]")) navMarks();
  SIDE.addEventListener("toggle", e => { const d = e.target; if (!d.matches || !d.matches("details[data-k]")) return; if (d.dataset.prog) { delete d.dataset.prog; return; } const f = objGet("nb-fold"); f[d.dataset.k] = d.open; objPut("nb-fold", f); navMarks(); }, true);
  showCur();
  const q = $("nav-q"); if (q) q.addEventListener("input", () => navFilter(q.value));
  // the tabs of the sections: a click, or the arrow keys, Home and End in the row; a chosen tab ends a search
  SIDE.addEventListener("click", e => { const b = e.target.closest("[data-tab]"); if (b && typeof window.nbTab === "function") { if (SIDE.classList.contains("filtering")) closeFind(); window.nbTab(b.dataset.tab, true); showCur(); } });
  SIDE.addEventListener("keydown", e => {
    const b = e.target.closest("[data-tab]"); if (!b || typeof window.nbTab !== "function") return;
    const all = [...SIDE.querySelectorAll(".pv-tabs [data-tab]")], i = all.indexOf(b);
    const j = {ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: all.length - 1}[e.key]; if (j === undefined) return;
    e.preventDefault(); const t = all[(j + all.length) % all.length]; window.nbTab(t.dataset.tab, true); t.focus(); showCur();
  });
  SIDE.addEventListener("click", e => { const b = e.target.closest("[data-strip]"); if (!b) return; if (sideClosed() && wideScreen() && b.dataset.strip !== "nav-q") setSide(true); else peekSide(true); const t = $(b.dataset.strip); if (t && t.dataset.sec && typeof window.nbTab === "function") window.nbTab(t.dataset.sec, true); if (b.dataset.strip === "nav-q") openFind(); else if (t) { SIDE.querySelector(".side-full").scrollTop = 0; showCur(); } });
  document.addEventListener("click", e => {
    if (e.composedPath().includes(SIDE)) return;   // A selected command has already removed its row.
    if (SIDE.classList.contains("commands")) closeFind();
    peekSide(false);
  });
  const hook = new URLSearchParams(location.search).get("filter"); if (hook && q) { q.value = hook; navFilter(hook); }   // ?filter=<text>: the filter as typed (also a test hook)
  const find = new URLSearchParams(location.search).get("find"); if (find !== null && q) { openFind(); q.value = find; navFilter(find); }   // ?find=<text>: the search opened and typed into (also a test hook)
}
function showCur() {
  const vis = sel => [...SIDE.querySelectorAll(sel)].find(x => x.offsetParent);
  const c = vis(".r.on") || vis(".side-full .tab-on details[data-cur] > summary");
  if (c) c.scrollIntoView({block: "nearest"});
}
function peekSide(on) { if (SIDE) SIDE.classList.toggle("peek", !!on && (sideClosed() || matchMedia("(max-width: 760px)").matches)); }
// the one search: opened by the keys / and f and by the magnifier of the strip; Escape or a chosen tab clears it
function openFind() {
  const q = $("nav-q"); if (!SIDE || !q) return;
  if (document.activeElement !== q) FIND_BACK = document.activeElement;
  peekSide(true); q.focus();
}
function closeFind() {
  const q = $("nav-q");
  if (q && q.value) {
    q.value = PREVIOUS_QUERY;
    PREVIOUS_QUERY = "";
    navFilter(q.value);
  }
}
// the last row of the results: the same words searched inside every page
function findAll(text) {
  const a = $("nav-all"); if (!a) return; const t = text.trim(), s = a.querySelector(".t");
  a.href = t ? "/search?q=" + encodeURIComponent(t) : "/search";
  s.textContent = t ? `Search inside all pages for “${t}”` : "Type to filter the titles; Enter searches inside all pages";
}
// A leading > in the same box offers navigation only. Page titles are text, never commands or HTML.
function commandChoices(filter) {
  const rows = [], pages = new Map(), counts = new Map(), words = filter.trim().toLowerCase().split(/\s+/);
  const add = (title, run) => { if (words.every(w => title.toLowerCase().includes(w))) rows.push({title, run}); };
  if (!PAGE_CHAT) for (const [key, title] of [["work", "Background work"], ["needs", "Needs you"], ["news", "Herald · News"]]) {
    add(title, () => { if (OPEN !== key) openDrawer(key); $("chat-tog").focus(); });
  }
  add("Home", () => { location.href = "/"; });
  add("Settings", () => { const link = $("side")?.querySelector("a.foot-set"); if (link) link.click(); else location.href = "/settings"; });
  add("Manual", () => { location.href = "/manual"; });
  for (const b of SIDE.querySelectorAll(".pv-tabs [data-tab]")) {
    if (mine(b)) add("Tab · " + b.title, () => { peekSide(true); b.click(); b.focus(); });
  }
  for (const b of all('.bar [data-open="archmage"], .bar [data-open="owl"], .bar [data-adv]')) {
    const key = b.dataset.open, name = b.querySelector(".pp-t")?.firstChild?.textContent;
    if (!name || !key) continue;
    add("Chat · " + name, () => {
      if (OPEN !== key) openDrawer(key);
      if (OPEN !== key) return;   // Another role opened in a separate tab.
      if (key === "archmage") own(".arch-layout")?.classList.remove("browse");
      (own("#drawer-b textarea:enabled") || own("#drawer-b .adv-new input"))?.focus();
    });
  }
  for (const a of SIDE.querySelectorAll(".ng:not(#nav-now) a.r[href]")) {
    const path = a.getAttribute("href"), title = a.querySelector(".t")?.textContent.trim();
    if (!title || !mine(a) || pages.has(path) || !onSite(path)) continue;
    pages.set(path, title);
    counts.set(title, (counts.get(title) || 0) + 1);
  }
  for (const [path, title] of pages) {
    add("Page · " + title + (counts.get(title) > 1 ? " · " + path : ""), () => { location.href = path; });
  }
  return rows;
}
function chooseCommand(i) {
  const q = $("nav-q"), list = $("nav-commands");
  if (CHOSEN >= 0) list.children[CHOSEN].setAttribute("aria-selected", "false");
  CHOSEN = i;
  if (i < 0) { q.removeAttribute("aria-activedescendant"); return; }
  const row = list.children[i];
  row.setAttribute("aria-selected", "true"); q.setAttribute("aria-activedescendant", row.id);
  row.scrollIntoView({block: "nearest"});
}
function endFind(choice) {
  closeFind(); peekSide(false); $("nav-q").blur();
  if (choice) choice.run(); else FIND_BACK?.focus({preventScroll: true});
  FIND_BACK = null;
}
// A second > quotes the first. Keep common numeric comparisons literal without quoting.
function searchText(text) { return text.startsWith(">>") ? text.slice(1) : text; }
function commandKey(e) {
  if (e.key === "Escape") { e.preventDefault(); endFind(); return true; }
  if ($("nav-commands")?.hidden !== false) return false;
  if (e.key === "Tab") { closeFind(); return true; }
  if (e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return true;
  if (["ArrowDown", "ArrowUp", "Enter"].includes(e.key)) {
    e.preventDefault();
    const n = COMMANDS.length;
    if (n && e.key === "Enter") endFind(COMMANDS[CHOSEN]);
    else if (n) chooseCommand((CHOSEN + (e.key === "ArrowDown" ? 1 : -1) + n) % n);
  }
  return true;
}
function showCommands(text) {
  const list = $("nav-commands"), on = text.startsWith(">") && !/^>(?:>|\s*(?:=|[+-]?(?:\d|\.\d)))/.test(text);
  if (!list || (!on && list.hidden)) return false;
  chooseCommand(-1); list.replaceChildren(); list.hidden = !on;
  SIDE.classList.toggle("commands", on); $("nav-q").setAttribute("aria-expanded", String(on));
  COMMANDS = on ? commandChoices(text.slice(1)) : [];
  COMMANDS.forEach((choice, i) => {
    const row = document.createElement("div");
    row.id = "nav-command-" + i; row.textContent = choice.title;
    row.setAttribute("role", "option"); row.setAttribute("aria-selected", "false");
    row.onclick = () => endFind(choice); list.append(row);
  });
  if (COMMANDS.length) chooseCommand(0);
  $("nav-command-status").textContent = on && !COMMANDS.length ? "No matching commands or pages." : "";
  return on;
}
function navFilter(text) {
  if (showCommands(text)) text = "";
  else { PREVIOUS_QUERY = ""; text = searchText(text); }
  findAll(text);
  const q = text.trim().toLowerCase(), full = SIDE.querySelector(".side-full"), dets = [...full.querySelectorAll("details.lg")];
  if (q && !FILTER_WAS) FILTER_WAS = new Map(dets.map(d => [d, d.open]));
  SIDE.classList.toggle("filtering", !!q);
  full.querySelectorAll("[data-hide]").forEach(x => x.removeAttribute("data-hide"));
  if (!q) { if (FILTER_WAS) { FILTER_WAS.forEach((o, d) => { if (d.open !== o) { d.dataset.prog = 1; d.open = o; } }); FILTER_WAS = null; } return; }
  dets.forEach(d => { if (!d.open) { d.dataset.prog = 1; d.open = true; } });
  const hit = el => (el.dataset.t || el.textContent).toLowerCase().includes(q);
  full.querySelectorAll(".r").forEach(r => { if (!hit(r) || r.hasAttribute("data-out") || r.closest("#nav-now")) r.setAttribute("data-hide", ""); });
  dets.forEach(d => {
    const t = d.querySelector("summary .t");
    if (t && hit(t)) d.querySelectorAll(".r:not([data-out])").forEach(r => r.removeAttribute("data-hide"));
    else if (!d.querySelector(".r:not([data-hide])")) d.setAttribute("data-hide", "");
  });
  full.querySelectorAll(".ng").forEach(g => {
    if (!g.hasAttribute("data-filtered") && !g.querySelector(".r:not([data-hide]):not([data-out]), details:not([data-hide]):not([data-out]) > summary")) g.setAttribute("data-hide", "");
  });
  full.querySelectorAll(".nav-none").forEach(x => x.setAttribute("data-hide", ""));
}
// ---- the page of a line of inquiry: what the owner decides
const LP = own("[data-line]");
if (LP) {
  const move = new URLSearchParams(location.search).get("move");
  if (move) {
    const form = own("form.line-mv");
    if (form && LP.contains(form) && [...form.elements.page.options].some(o => o.value === move)) {
      const fold = form.closest("details");
      if (fold) fold.open = true;
      form.elements.page.value = move;
      form.scrollIntoView({block: "center"});
      form.elements.to.focus({preventScroll: true});
    }
  }
  const post = async (act, body) => { try { return await (await fetch(`/api/line/${LP.dataset.line}/${act}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {})})).json(); } catch (e) { return {error: "The Lab's server did not answer."}; } };
  const tell = (el, d) => { const m = (el.closest(".line-ask, form, td, .cform-f") || LP).querySelector(".form-msg"); if (d.error) { if (m) { m.textContent = d.error; m.classList.add("bad"); } else alert(d.error); return false; } return true; };
  LP.addEventListener("click", async e => {
    const b = e.target.closest("button.la"); if (!b || !mine(b)) return; b.disabled = true;
    const body = {}; if (b.dataset.page) body.page = b.dataset.page; if (b.dataset.token) body.token = b.dataset.token;   // closing and opening again carry the page's one-time token
    const d = await post(b.dataset.act, body);
    if (tell(b, d)) location.href = b.dataset.act === "decline" ? "/" : location.pathname; else b.disabled = false;
  });
  LP.addEventListener("submit", async e => { if (!e.target.matches(".line-mv") || !mine(e.target)) return; e.preventDefault(); const f = e.target, d = await post("move", {page: f.elements.page.value, to: f.elements.to.value, also: f.elements.also.checked}); if (tell(f, d)) location.href = location.pathname; });
  LP.addEventListener("submit", async e => { if (!e.target.matches(".line-ren") || !mine(e.target)) return; e.preventDefault(); const f = e.target, d = await post("rename", {title: f.elements.title.value, question: f.elements.question.value}); if (tell(f, d)) location.reload(); });
}
// ---- the map of an investigation (server.py, inv_map_html): a chip opens the list of its experiments under its row; one open per row
document.addEventListener("click", e => {
  const c = e.target.closest(".inv-map button.chip[aria-controls]"); if (!c || !mine(c)) return;
  const box = c.closest(".lvl"), open = c.getAttribute("aria-expanded") === "true";
  box.querySelectorAll("button.chip[aria-controls]").forEach(b => { b.setAttribute("aria-expanded", "false"); const p = $(b.getAttribute("aria-controls")); if (p) p.hidden = true; });
  if (!open) { c.setAttribute("aria-expanded", "true"); const p = $(c.getAttribute("aria-controls")); if (p) { p.hidden = false; if (p.getBoundingClientRect().bottom > innerHeight) p.scrollIntoView({block: "nearest"}); } }
});
// ---- the ways forward of an investigation (server.py, inv_act_row): a row opens on a click or a tap anywhere but its
// action, one at a time; "Have this planned" asks the Archmage for a proposal (owner only, with the token the page was
// served with); closing ("Stop here", "Close it") asks once more first
const invRow = (row, open) => {
  const t = row.querySelector(".inv-act-t"), d = $(t.getAttribute("aria-controls"));
  t.setAttribute("aria-expanded", open ? "true" : "false"); row.classList.toggle("open", open); if (d) d.hidden = !open;
};
document.addEventListener("click", e => {
  const row = e.target.closest(".inv-act"); if (!row || !mine(row) || e.target.closest(".inv-act-a, .inv-act-d")) return;
  if (!e.target.closest(".inv-act-h")) return;
  const open = row.querySelector(".inv-act-t").getAttribute("aria-expanded") !== "true";
  all(".inv-act.open").forEach(r => { if (r !== row) invRow(r, false); });
  invRow(row, open);
});
if (/^#opt-/.test(location.hash)) { const r = $(decodeURIComponent(location.hash.slice(1))); if (r && r.classList.contains("inv-act")) invRow(r, true); }
document.addEventListener("click", async e => {
  const b = e.target.closest(".inv-act button[data-plan]"); if (!b || !mine(b)) return;
  const m = b.parentNode.querySelector(".form-msg"), lid = b.closest("[data-line]").dataset.line;
  b.disabled = true; if (m) { m.textContent = "…"; m.classList.remove("bad"); }
  let d; try { d = await (await fetch(`/api/line/${lid}/plan`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({key: b.dataset.plan, token: b.dataset.token})})).json(); }
  catch (err) { d = {error: "The Lab's server did not answer."}; }
  if (d.error) { b.disabled = false; if (m) { m.textContent = d.error; m.classList.add("bad"); } else alert(d.error); return; }
  location.reload();
});
document.addEventListener("click", e => {
  const b = e.target.closest(".inv-end button.la[data-act=close]"); if (!b || !mine(b)) return;
  if (!confirm("Close this investigation? It moves to the closed ones, and you can open it again on this page.")) { e.preventDefault(); e.stopPropagation(); }
}, true);
// a link to another site opens in a tab of its own; set at click time, the address is never rewritten
const outside = h => { try { const u = new URL(h, location.href); return /^https?:$/.test(u.protocol) && u.origin !== location.origin; } catch (e) { return false; } };
document.addEventListener("click", e => { const a = e.target.closest && e.target.closest("a[href]"); if (a && outside(a.getAttribute("href"))) { a.target = "_blank"; a.rel = "noopener noreferrer"; } }, true);
// ---- the open items: ask the Chatelaine to look now; on the page of old items, the owner's three choices
async function oiPost(body) { try { return await (await fetch("/api/open-items", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)})).json(); } catch (e) { return {error: "The Lab's server did not answer."}; } }
if ($("oi-look")) $("oi-look").addEventListener("click", async e => { const b = e.currentTarget, m = b.parentNode.querySelector(".form-msg"); b.disabled = true; const d = await oiPost({act: "look"}); m.textContent = d.error || d.note || ""; m.classList.toggle("bad", !!d.error); if (d.error) b.disabled = false; });
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-oi-act]"); if (!b || !mine(b)) return; const box = b.closest("[data-oi]"), m = box.querySelector(".form-msg"), act = b.dataset.oiAct;
  const until = act === "keep" ? box.querySelector("input[type=date]").value : null;
  box.querySelectorAll("button").forEach(x => { x.disabled = true; });
  const d = await oiPost({act, id: box.dataset.oi, until});
  if (d.error) { m.textContent = d.error; m.classList.add("bad"); box.querySelectorAll("button").forEach(x => { x.disabled = false; }); return; }
  box.outerHTML = `<p class="oi-done"><span class="pill good">chosen</span> ${act === "now" ? "Sent to the Archmage as a request." : act === "drop" ? "Dropped." : "Kept until " + esc(until) + "."}</p>`;
});

// ---- the page of a check (/text/<id>, /look/<id>, /proof/<id>): the owner's buttons. "not a problem" asks for one line of why, which becomes a line of the figure guide.
document.addEventListener("click", async e => {
  const b = e.target.closest(".chk-act"); if (!b || !mine(b) || !window.NB_CHECK || Object.getPrototypeOf(window.NB_CHECK) !== Object.prototype) return; e.preventDefault();
  const C = window.NB_CHECK, act = b.dataset.act, body = {k: b.dataset.k ? +b.dataset.k : undefined}, msg = $("chk-msg");
  if (act === "notproblem") { const i = b.parentNode.querySelector(".look-why"), why = i ? i.value.trim() : "";
    if (!why) { if (i) i.focus(); if (msg) { msg.textContent = "Say in one line why it is not a problem. " + b.title; msg.className = "form-msg small warn"; } return; } body.why = why; }
  if (C.kind === "text" || C.kind === "proof") body.token = b.dataset.token;
  if (C.kind === "look") body.token = b.dataset.token || b.closest(".look-v")?.dataset.token;
  b.disabled = true;
  try { const r = await fetch(`/api/check/${C.kind}/${C.id}/${act}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)}), d = await r.json();
    if (C.kind === "proof" || (["look", "text"].includes(C.kind) && act === "discuss")) {
      b.disabled = false;
      if (!r.ok || !d.ok || !/^[a-z0-9]+$/.test(d.thread || "")) {
        if (msg) { msg.textContent = d.error || "Could not open the conversation. Reload the check and try again."; msg.className = "form-msg small bad"; }
        return;
      }
      b.dataset.token = d.token; if (msg) msg.textContent = "";   // another click checks the same finding afresh
      return advOpen(C.kind === "text" ? "editor" : C.kind === "look" ? "viewer" : "proof", d.thread);
    }
    if (d.error) { b.disabled = false; if (msg) { msg.textContent = d.error; msg.className = "form-msg small bad"; } } else if (d.note && msg) { msg.textContent = d.note; msg.className = "form-msg small warn"; } else location.reload(); }
  catch (x) { b.disabled = false; if (msg) msg.textContent = "The Lab's server did not answer."; }
});

// ---- the Library: the filter of the front page, and the thread with the Librarian at the end of each note
(() => {
  const q = $("lib-q"); if (!q) return;
  q.addEventListener("input", () => { const w = q.value.trim().toLowerCase().split(/\s+/).filter(Boolean); let n = 0;
    all(".lib-card").forEach(c => { const on = w.every(x => c.dataset.t.includes(x)); c.hidden = !on; n += on; });
    $("lib-n").textContent = plural(n, "paper"); $("lib-none").hidden = n > 0; });
})();
(() => {
  const box = own(".paper-disc"); if (!box) return;
  const log = own(".paper-disc .pd-log"), form = own(".paper-disc .pd-form"), msg = own(".paper-disc .pd-msg"), send = form.querySelector("button[type=submit]");
  const c = CAST.citations || {name: "The Librarian", img: "librarian"}; let T = null;
  const when = t => euWhen(new Date(t * 1000));   // the same as eu_when in server.py
  const draw = d => {   // the same markup as paper_msgs in server.py
    send.disabled = !!d.busy; box.dataset.busy = d.busy ? 1 : 0;
    // This discussion scrolls with the paper. Keep selections intact on unchanged busy polls.
    if (T && d.busy === T.busy && JSON.stringify(d.chat) === JSON.stringify(T.chat)) return;
    const rect = form.getBoundingClientRect(), follow = rect.top >= 0 && rect.bottom < innerHeight + 60;
    const face = pic(c.img, 30, 'class="cface" alt=""');
    log.innerHTML = d.chat.map(m => m.role === "you"
      ? `<div class="pd-m you"><div class="pd-h"><b>You</b>${m.depth === "search" ? " · looked up again" : ""}<span>${when(m.t)}</span></div><div class="pd-b prose">${m.html || esc(m.text)}</div></div>`
      : `<div class="pd-m adv${m.error ? " err" : ""}">${face}<div><div class="pd-h"><b>${esc(c.name)}</b><span>${m.t ? when(m.t) : ""}${m.model ? " · " + esc(m.model) : ""}</span></div><div class="pd-b prose">${m.html || esc(m.text)}</div></div></div>`).join("")
      + (d.busy ? `<div class="pd-m adv busy">${face}<div class="pd-h"><i class="ring on"></i><b>${esc(c.name)} is reading…</b></div></div>` : "");
    contextMessages(log, d.chat, "/chat/citations/" + d.id);
    if (typeof window.renderMathInElement === "function") renderMathInElement(log, MATH_D);
    if (follow && form.getBoundingClientRect().bottom > innerHeight) form.scrollIntoView({block: "nearest"});
  };
  const poll = async () => {
    const tid = box.dataset.thread;
    if (!tid) return;
    try {
      const d = await (await fetch(`/api/advisor/citations/thread/${tid}`)).json();
      if (d.error) {
        msg.textContent = d.error;
        if (d.missing) { send.disabled = false; box.dataset.thread = ""; box.dataset.busy = "0"; return; }
        setTimeout(poll, 5000);
        return;
      }
      draw(d); T = d; msg.textContent = "";
      if (d.busy) setTimeout(poll, 1500);
    } catch (e) {
      msg.textContent = "Could not refresh the discussion. Retrying…";
      setTimeout(poll, 5000);
    }
  };
  const ta = form.querySelector("textarea"), key = "paper:" + box.dataset.paper;   // the thread only exists after the first send
  if (!ta.value) ta.value = draftGet(key);
  ta.addEventListener("input", e => draftInput(key, e));
  form.addEventListener("submit", async e => { e.preventDefault(); const typed = ta.value, text = typed.trim(); if (!text || send.disabled) return;
    send.disabled = true; msg.textContent = "Sending…";
    const d = await advPost("citations", "paper", {page: box.dataset.paper, text, depth: form.querySelector("select").value});
    if (d.error) { msg.textContent = d.error; send.disabled = false; return; }
    draftDrop(key, typed);
    if (ta.value === typed) ta.value = "";
    msg.textContent = ""; box.dataset.thread = d.thread; poll(); });
  chatKeys(form.querySelector("textarea"), () => form.requestSubmit(), true);
  const history = JSON.parse(box.dataset.history || "[]");
  histKeys(ta, () => T ? T.chat.filter(m => m.role === "you" && !m.by && m.text).map(m => m.text) : history);
  if (box.dataset.busy === "1") setTimeout(poll, 1500);
})();

// ==================================================================== notation change sets (app/notation_web.py)
// The table: only the changes, or the whole table. The decision: Agree, Decline, Undo and writing back to the
// Arithmancer are the owner's clicks; each carries the token the page was served with, and the page is loaded again.
(function () {
  const tbl = $("nc-table");
  all("[data-ncview]").forEach(b => b.addEventListener("click", () => {
    if (!tbl) return; const only = b.dataset.ncview === "changes"; tbl.classList.toggle("only", only);
    all("[data-ncview]").forEach(x => x.setAttribute("aria-pressed", String((x.dataset.ncview === "changes") === only)));
    try { const u = new URL(location.href); u.searchParams.set("view", only ? "changes" : "all"); history.replaceState(null, "", u); } catch (e) {} }));
  const box = own(".nc-decide[data-id]"); if (!box) return;
  box.addEventListener("click", async e => {
    const b = e.target.closest("button[data-act]"); if (!b || !mine(b)) return;
    const act = b.dataset.act, ta = $("nc-text"), text = ta ? ta.value.trim() : "", msg = b.parentNode.querySelector(".form-msg") || box.querySelector(".form-msg");
    if (act === "write" && !text) { if (msg) msg.textContent = "Write something first."; return; }
    if (act === "agree" && !confirm("Apply this change to the notation page" + (own(".nc-pg") ? " and the pages listed" : "") + "?")) return;
    box.querySelectorAll("button").forEach(x => x.disabled = true); if (msg) msg.textContent = "…";
    let d = {};
    try { d = await (await fetch(`/api/notation/${box.dataset.id}/${act}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({token: box.dataset.token, text})})).json(); }
    catch (err) { d = {error: "The Lab's server did not answer."}; }
    if (d.token) box.dataset.token = d.token;
    if (d.error && !d.reload) { if (msg) msg.textContent = d.error; else alert(d.error); box.querySelectorAll("button").forEach(x => x.disabled = false); return; }
    location.reload();
  });
})();

// ---- a long request in a history (the cast pages): shown on whole lines, with "Show all" when it is longer
function runMore() {
  all(".run-a.md-l").forEach(a => { const b = a.nextElementSibling; if (!b || !b.classList.contains("run-more") || a.classList.contains("open")) return; b.hidden = a.scrollHeight <= a.clientHeight + 2; });
}
document.addEventListener("click", e => { const b = e.target.closest(".run-more"); if (!b || !mine(b)) return; const a = b.previousElementSibling, open = a.classList.toggle("open"); b.textContent = open ? "Show less" : "Show all"; b.setAttribute("aria-expanded", open); });
runMore(); window.addEventListener("resize", runMore); window.addEventListener("load", runMore);

// ---- the page of a look check (/look/<id>): every picture opens in a pop-up over the page, with the regions of its
// findings outlined. From a finding, the arrows step through the findings of the check; from a picture of the grid,
// through the pictures. "Fit" shows the whole picture in the window; "100 %" shows it at its own size, to scroll or drag.
if (window.NB_LOOK && Array.isArray(window.NB_LOOK.pics) && Array.isArray(window.NB_LOOK.finds)) (function () {
  const L = window.NB_LOOK, P = L.pics, F = L.finds, byName = Object.fromEntries(P.map(p => [p.name, p]));
  const dlg = document.createElement("dialog"); dlg.className = "lb"; dlg.setAttribute("aria-label", "Picture of the check");
  dlg.innerHTML = `<div class="lb-bar"><span class="lb-pos" aria-live="polite"></span><span class="lb-name"></span><span class="lb-sp"></span>
    <button type="button" data-lb="prev" aria-label="Previous">←</button><button type="button" data-lb="next" aria-label="Next">→</button>
    <button type="button" data-lb="zoom" aria-pressed="false" title="Fit the window, or the picture at its own size">100 %</button><button type="button" data-lb="close" aria-label="Close">×</button></div>
    <div class="lb-stage" tabindex="-1"><div class="lb-fig"><img alt=""></div></div><div class="lb-cap"></div>`;
  document.body.appendChild(dlg);
  const stage = dlg.querySelector(".lb-stage"), fig = dlg.querySelector(".lb-fig"), img = fig.querySelector("img"), cap = dlg.querySelector(".lb-cap");
  let mode = "f", idx = 0, full = false, back = null;
  const cur = () => mode === "f" ? byName[F[idx].picture] : P[idx];
  function size() {
    const p = cur(); if (!p || !p.w) { fig.style.width = fig.style.height = ""; return; }
    const s = full ? 1 : Math.min(1, (stage.clientWidth - 24) / p.w, (stage.clientHeight - 24) / p.h);
    fig.style.width = Math.round(p.w * s) + "px"; fig.style.height = Math.round(p.h * s) + "px";
  }
  function focusBox() {
    const b = fig.querySelector(".lb-box.on"); if (!b || !full) { stage.scrollTo(0, 0); return; }
    const p = cur(), r = F[idx].region, s = fig.clientWidth / p.w;
    stage.scrollTo({left: Math.max(0, fig.offsetLeft + (r[0] + r[2] / 2) * s - stage.clientWidth / 2), top: Math.max(0, fig.offsetTop + (r[1] + r[3] / 2) * s - stage.clientHeight / 2)});
  }
  function draw() {
    const p = cur(), f = mode === "f" ? F[idx] : null;
    img.src = p ? p.src : ""; img.alt = p ? p.what : "";
    const own = F.map((x, i) => [x, i]).filter(([x]) => x.picture === (p && p.name) && x.region);
    fig.querySelectorAll(".lb-box").forEach(b => b.remove());
    own.forEach(([x, i]) => { const b = document.createElement("button"); b.type = "button"; b.className = "lb-box " + x.kind + (mode === "f" && i === idx ? " on" : "");
      b.setAttribute("aria-label", "Finding " + x.k); b.dataset.i = i; const r = x.region;
      Object.assign(b.style, {left: 100 * r[0] / p.w + "%", top: 100 * r[1] / p.h + "%", width: 100 * r[2] / p.w + "%", height: 100 * r[3] / p.h + "%"}); fig.appendChild(b); });
    fig.classList.toggle("dim", !!(f && f.region));
    dlg.querySelector(".lb-pos").textContent = mode === "f" ? `Finding ${idx + 1} of ${F.length}` : `Picture ${idx + 1} of ${P.length}`;
    dlg.querySelector(".lb-name").textContent = p ? p.name.replace(/\.png$/, "") + (p.what ? " · " + p.what : "") : "";
    const tag = x => `<span class="lk-tag ${x.kind}">${x.kind === "right" ? "one right answer" : "your judgment"}</span>`;
    cap.innerHTML = f ? `<p>${tag(f)} <b>#${esc(f.k)}</b> ${esc(f.what)}${f.region ? "" : ' <span class="muted">(no region marked)</span>'}</p>${f.rule ? `<p class="lb-rule">Rule: ${esc(f.rule)}</p>` : ""}`
      : own.length ? `<p>${own.length === 1 ? "One finding" : own.length + " findings"} on this picture: ${own.map(([x]) => `${tag(x)} <b>#${esc(x.k)}</b> ${esc(x.what)}`).join(" ")}</p>` : `<p class="muted">No finding on this picture.</p>`;
    const zb = dlg.querySelector("[data-lb=zoom]"); zb.textContent = full ? "Fit" : "100 %"; zb.setAttribute("aria-pressed", full);
    stage.classList.toggle("full", full);
    size(); if (img.complete) focusBox(); else img.onload = () => { size(); focusBox(); };
  }
  function open(m, i) {
    mode = m; idx = i; full = false; back = document.activeElement;
    document.documentElement.classList.add("lb-lock"); if (!dlg.open) dlg.showModal(); draw(); dlg.querySelector("[data-lb=close]").focus();
  }
  function step(d) { const n = mode === "f" ? F.length : P.length; if (!n) return; idx = (idx + d + n) % n; draw(); }
  dlg.addEventListener("close", () => { document.documentElement.classList.remove("lb-lock"); if (back && back.focus) back.focus(); });
  dlg.addEventListener("click", e => {
    const b = e.target.closest("[data-lb]"), box = e.target.closest(".lb-box");
    if (box) { mode = "f"; idx = +box.dataset.i; draw(); return; }
    if (b) { const a = b.dataset.lb; if (a === "close") dlg.close(); else if (a === "prev") step(-1); else if (a === "next") step(1); else if (a === "zoom") { full = !full; draw(); } return; }
    if (e.target === dlg || e.target === stage) dlg.close();   // the dark backdrop around the picture
  });
  dlg.addEventListener("keydown", e => {
    e.stopPropagation();   // the keys of the app (search, panels) stay out of the pop-up
    if (e.key === "ArrowRight") { e.preventDefault(); step(1); } else if (e.key === "ArrowLeft") { e.preventDefault(); step(-1); }
    else if (e.key === "Tab") {   // keep the focus inside the pop-up
      const fs = [...dlg.querySelectorAll("button")].filter(x => x.offsetParent), a = fs[0], z = fs[fs.length - 1];
      if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus(); } else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus(); }
    }
  });
  let drag = null;   // at 100 %, drag the picture to pan
  stage.addEventListener("pointerdown", e => { if (!full || e.target.closest(".lb-box") || e.button) return; drag = [e.clientX, e.clientY, stage.scrollLeft, stage.scrollTop]; stage.setPointerCapture(e.pointerId); stage.classList.add("drag"); });
  stage.addEventListener("pointermove", e => { if (drag) { stage.scrollLeft = drag[2] - (e.clientX - drag[0]); stage.scrollTop = drag[3] - (e.clientY - drag[1]); } });
  stage.addEventListener("pointerup", () => { drag = null; stage.classList.remove("drag"); });
  window.addEventListener("resize", () => { if (dlg.open) size(); });
  document.addEventListener("click", e => {
    const t = e.target.closest("[data-lb-f], [data-lb-p]"); if (!t || !mine(t) || dlg.contains(t)) return; e.preventDefault();
    t.dataset.lbF != null ? open("f", +t.dataset.lbF) : open("p", +t.dataset.lbP);
  });
})();

// ---- "On this page": the entry of the section being read. Current = the last heading whose top has passed a line
// a little below the sticky top bar (the scroll padding the page already uses, plus 12 % of the window, at least 48 px); above the first heading,
// none; at the very bottom of the page, the last entry. A click marks its entry at once and holds it while the
// smooth scroll runs (and, when the page cannot scroll the heading up to the line, until the reader scrolls again).
(function () {
  const nav = own("nav.toc"); if (!nav) return;
  const links = [...nav.querySelectorAll('a[href^="#"]')], heads = links.map(a => { try { return document.getElementById(decodeURIComponent(a.getAttribute("href").slice(1))); } catch (e) { return null; } });
  if (!links.length) return;
  links.forEach((a, i) => { const h = heads[i]; if (h && /^H[3-6]$/.test(h.tagName)) a.classList.add("toc-sub"); });   // a list with nested levels
  let cur = -1, held = -1, settling = false, frame = 0, timer = 0;
  const line = () => (parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0) + Math.max(48, window.innerHeight * .12);
  function mark(i) {
    if (i === cur) return; cur = i;
    links.forEach((a, k) => { const on = k === i; a.classList.toggle("toc-cur", on); if (on) a.setAttribute("aria-current", "location"); else a.removeAttribute("aria-current"); a.classList.remove("toc-in"); });
    const a = links[i]; if (!a) return;
    if (a.classList.contains("toc-sub")) for (let k = i - 1; k >= 0; k--) if (!links[k].classList.contains("toc-sub")) { links[k].classList.add("toc-in"); break; }
    if (nav.scrollHeight > nav.clientHeight + 1) {   // keep it in view inside the list, without moving the page
      const t = a.offsetTop - nav.offsetTop, b = t + a.offsetHeight;
      if (t < nav.scrollTop) nav.scrollTop = t - 8; else if (b > nav.scrollTop + nav.clientHeight) nav.scrollTop = b - nav.clientHeight + 8;
    }
  }
  function compute() {
    frame = 0; if (settling) return; if (held >= 0) { mark(held); return; }
    const y = line(); let i = -1;
    for (let k = 0; k < heads.length; k++) { const h = heads[k]; if (!h || !h.offsetParent) continue; if (h.getBoundingClientRect().top <= y + 1) i = k; else break; }
    const doc = document.scrollingElement || document.documentElement;
    if (window.scrollY > 0 && Math.ceil(window.scrollY + window.innerHeight) >= doc.scrollHeight - 2) for (let k = heads.length - 1; k >= 0; k--) if (heads[k] && heads[k].offsetParent) { i = k; break; }
    mark(i);
  }
  const later = () => { if (!frame) frame = requestAnimationFrame(compute); };
  function settled() { settling = false; clearTimeout(timer); later(); }
  window.addEventListener("scroll", () => { if (!settling) held = -1; later(); }, {passive: true});
  window.addEventListener("scrollend", () => { if (settling) settled(); });
  nav.addEventListener("click", e => { const a = e.target.closest("a"); const i = links.indexOf(a); if (i < 0) return;
    held = i; settling = true; mark(i); clearTimeout(timer); timer = setTimeout(settled, 1500); });
  window.addEventListener("resize", later); window.addEventListener("load", later);
  document.addEventListener("toggle", later, true); document.addEventListener("load", later, true);   // folds, images
  const main = heads.find(Boolean); const box = main && (main.closest("main, .main, article") || document.body);
  if (window.ResizeObserver && box) new ResizeObserver(later).observe(box);   // formulas typeset, panel or chat toggled
  new MutationObserver(later).observe(document.documentElement, {attributes: true, attributeFilter: ["data-side", "class"]});
  new MutationObserver(later).observe(document.body, {attributes: true, attributeFilter: ["class"]});
  later();
})();

// ---- the page of a flag of a card (/flag/<id>): the owner's two buttons, "Fix before the next run" and "Put off"
(function () {
  const box = own(".fl-decide[data-flag]"); if (!box) return;
  box.addEventListener("click", async e => {
    const b = e.target.closest("button[data-act]"); if (!b || !mine(b)) return;
    const act = b.dataset.act, r = $("fl-reason"), reason = r ? r.value.trim() : "", msg = box.querySelector(".form-msg");
    if (act === "putoff" && !reason) { msg.textContent = "Say in a few words why it can wait."; return; }
    box.querySelectorAll("button").forEach(x => x.disabled = true); msg.textContent = "…";
    let d = {};
    try { d = await (await fetch(`/api/flag/${box.dataset.flag}/${act}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({token: box.dataset.token, reason})})).json(); }
    catch (err) { d = {error: "The Lab's server did not answer."}; }
    if (d.error) { msg.textContent = d.error; box.querySelectorAll("button").forEach(x => x.disabled = false); return; }
    location.reload();
  });
})();

// ==================================================================== words at the term (the list "Words used on this page")
// The server folds the list at the end of a page into <details class="words"> (server.py, words_fold). Here each item
// (a bold term, then its definition) becomes a quiet mark on the first use of the term in every section of the page
// above it; hovering, focusing or tapping the mark shows the definition in a small pop-up. Only text an agent wrote (in a
// [data-agent] box) is marked: the Lab's own notices on the page never carry a definition from the list.
addEventListener("load", () => {
  // A page that shows a short page with the full record folded under it (server.py, exp_combined) has two parts, each
  // with its own list: a term is marked, and defined, by the list of the part it stands in.
  const art = own("article.prose"); if (!art) return;
  const scopes = art.querySelectorAll(".words-scope").length ? [...art.querySelectorAll(".words-scope")] : [art];
  const words = [], boxes = [];
  const part = t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+");
  const SKIP = "h1,h2,h3,h4,h5,h6,a,code,pre,kbd,figure,figcaption,svg,script,style,button,input,select,textarea,label,summary,nav,header,aside,details.words,.katex,.term,.exp-head,.no-words,.inv-map";
  for (const scope of scopes) {
    const box = scope.querySelector("details.words");
    if (!box) continue;
    boxes.push(box);
    const mine = [];
    box.querySelectorAll(":scope > ul > li").forEach(li => {
      const b = li.querySelector(":scope > strong, :scope > b");
      if (!b) return;
      // "Push, input" or "Drift (bias)": each name before a comma or a slash is matched, without what is in brackets
      const term = b.textContent.replace(/[:.\s]+$/, "").trim();
      const names = term.replace(/\([^)]*\)/g, "").split(/\s*[,/]\s*/).map(x => x.trim()).filter(x => x.length > 1);
      if (!names.length) return;
      const def = li.cloneNode(true); def.querySelector(":scope > strong, :scope > b").remove();
      const first = def.firstChild; if (first && first.nodeType === 3) first.textContent = first.textContent.replace(/^\s*[:—–-]?\s*/, "");
      names.forEach(name => { mine.push(words.length); words.push({name, term, def: def.innerHTML}); });
    });
    if (!mine.length) continue;
    const order = mine.slice().sort((a, b) => words[b].name.length - words[a].name.length);
    const re = new RegExp("(?<![\\p{L}\\p{N}_-])(?:" + order.map(i => "(" + part(words[i].name) + "(?:e?s)?(?:['’]s?)?)").join("|") + ")(?![\\p{L}\\p{N}_-])", "giu");
    const items = [], walk = document.createTreeWalker(scope, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {acceptNode: n =>
      n.nodeType === 3 ? (n.parentElement.closest("[data-agent]") ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT) : /^H[1-3]$/.test(n.tagName) ? (items.push(null), NodeFilter.FILTER_REJECT) : n.matches(SKIP) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_SKIP});
    while (walk.nextNode()) items.push(walk.currentNode);
    let used = new Set();
    for (const node of items) {
      if (!node) { used = new Set(); continue; }   // a heading starts a new section
      let n = node; re.lastIndex = 0;
      for (let m; n && (m = re.exec(n.textContent));) {
        const w = order[m.slice(1).findIndex(g => g !== undefined)];
        if (used.has(words[w].term)) continue;   // one mark per item of the list, whichever of its names comes first
        used.add(words[w].term);
        const hit = n.splitText(m.index), rest = hit.splitText(m[0].length), s = document.createElement("span");
        s.className = "term"; s.tabIndex = 0; s.dataset.w = w; s.textContent = m[0];
        hit.replaceWith(s); n = rest; re.lastIndex = 0;
      }
    }
  }
  if (!words.length) return;
  const pop = document.createElement("div");
  pop.id = "term-pop"; pop.dataset.agent = "";   // the definitions are the page's own text, written by an agent
  pop.setAttribute("role", "tooltip"); pop.hidden = true; document.body.appendChild(pop);
  let cur = null;
  const place = () => {
    if (!cur) return;
    // inside what the reader sees (the visual viewport, which on a phone can be smaller than the page's width)
    const v = window.visualViewport || {offsetLeft: 0, offsetTop: 0, width: document.documentElement.clientWidth, height: innerHeight};
    const r = cur.getClientRects()[0] || cur.getBoundingClientRect();
    pop.style.maxWidth = Math.min(352, v.width - 16) + "px";
    const w = pop.offsetWidth, h = pop.offsetHeight, x0 = v.offsetLeft + 8, x1 = v.offsetLeft + v.width - 8, y1 = v.offsetTop + v.height - 8;
    let top = r.bottom + 6; if (top + h > y1 && r.top - h - 6 > v.offsetTop + 8) top = r.top - h - 6;
    pop.style.left = Math.max(x0, Math.min(r.left + r.width / 2 - w / 2, x1 - w)) + "px"; pop.style.top = top + "px";
  };
  const show = el => {
    if (cur === el && !pop.hidden) return;
    if (cur) { cur.classList.remove("on"); cur.removeAttribute("aria-describedby"); }
    const wd = words[+el.dataset.w]; cur = el;
    pop.innerHTML = `<b>${esc(wd.term)}:</b> ${wd.def}`; pop.hidden = false; pop.style.left = "0px"; pop.style.top = "0px";
    el.classList.add("on"); el.setAttribute("aria-describedby", "term-pop"); place();
  };
  const hide = () => { if (cur) { cur.classList.remove("on"); cur.removeAttribute("aria-describedby"); } cur = null; pop.hidden = true; };
  art.addEventListener("pointerover", e => { const t = e.target.closest(".term"); if (t && e.pointerType === "mouse") show(t); });
  art.addEventListener("pointerout", e => { const t = e.target.closest(".term"); if (t && t === cur && e.pointerType === "mouse" && !t.contains(e.relatedTarget) && document.activeElement !== t) hide(); });
  art.addEventListener("focusin", e => { if (e.target.classList && e.target.classList.contains("term")) show(e.target); });
  art.addEventListener("focusout", e => { if (e.target === cur && !cur.matches(":hover")) hide(); });
  art.addEventListener("click", e => { const t = e.target.closest(".term"); if (t) { show(t); if (document.activeElement !== t) t.focus({preventScroll: true}); } });
  document.addEventListener("pointerdown", e => { if (cur && !e.target.closest(".term, #term-pop")) { const c = cur; hide(); if (document.activeElement === c) c.blur(); } });
  addEventListener("keydown", e => { if (e.key === "Escape" && cur) hide(); });
  addEventListener("scroll", place, {capture: true, passive: true}); addEventListener("resize", place);
  addEventListener("beforeprint", () => { boxes.forEach(b => { b.open = true; }); });
});

// ==================================================================== a link to a place inside a closed fold
// The full record under a short page is one closed fold (server.py, exp_combined); a link to it, or to a heading in
// it ("On this page", a link from another page to index.md#bars), opens every fold around the target and goes there.
(() => {
  const reveal = (id, jump) => {
    let t = null; try { t = id && document.getElementById(decodeURIComponent(id)); } catch (e) { t = null; }
    if (!t) return false;
    let shut = false;
    for (let d = t.tagName === "DETAILS" ? t : t.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) if (!d.open) { d.open = true; shut = true; }
    if (shut || jump) t.scrollIntoView({block: "start"});
    return true;
  };
  document.addEventListener("click", e => {
    const a = e.target.closest('a[href^="#"]');
    if (!a || e.defaultPrevented || a.getAttribute("href").length < 2) return;
    reveal(a.getAttribute("href").slice(1), false);   // opened before the browser scrolls to it
  });
  addEventListener("hashchange", () => reveal(location.hash.slice(1), false));
  if (location.hash.length > 1) addEventListener("load", () => reveal(location.hash.slice(1), false));
})();

// ==================================================================== the top bar fits the window (app.css, "the top bar never makes the page wider")
(() => {
  const bar = own("header.bar"), mt = $("bar-mt"), more = $("bar-more");
  if (!bar || !mt || !more) return;
  const STEPS = ["fit-names", "fit-menu", "fit-proj", "fit-small", "fit-tiny"];
  let busy = false, queued = false;
  const fits = () => bar.scrollWidth <= bar.clientWidth + 1;
  const fit = () => {
    queued = false; busy = true;
    bar.classList.remove(...STEPS);
    for (const s of STEPS) { if (fits()) break; bar.classList.add(s); }
    const menu = bar.classList.contains("fit-menu");
    if (mt.hidden !== !menu) mt.hidden = !menu;
    if (!menu && bar.classList.contains("more-open")) { bar.classList.remove("more-open"); mt.setAttribute("aria-expanded", "false"); }
    busy = false;
  };
  const later = () => { if (!busy && !queued) { queued = true; requestAnimationFrame(fit); } };
  fit();
  addEventListener("resize", later);
  new MutationObserver(later).observe(document.documentElement, {attributes: true, attributeFilter: ["data-cast-style"]});
  new MutationObserver(later).observe(bar, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["hidden"]});
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(later);
  const shut = () => { bar.classList.remove("more-open"); mt.setAttribute("aria-expanded", "false"); };
  mt.addEventListener("click", e => { e.stopPropagation(); const on = !bar.classList.contains("more-open"); bar.classList.toggle("more-open", on); mt.setAttribute("aria-expanded", on ? "true" : "false"); });
  more.addEventListener("click", e => { if (e.target.closest("button")) shut(); });   // a choice in the menu opens its chat; the menu closes
  document.addEventListener("pointerdown", e => { if (bar.classList.contains("more-open") && !e.target.closest("#bar-more, #bar-mt")) shut(); });
  addEventListener("keydown", e => { if (e.key === "Escape" && bar.classList.contains("more-open")) { shut(); mt.focus(); } });
})();
// ---- a finding page (app/findings_web.py): "Confirm the level" and "Have this test planned", the owner's own clicks only, with the token the page was served with
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-finding] button[data-fconfirm], [data-finding] button[data-fplan]"); if (!b || !mine(b)) return;
  const slug = b.closest("[data-finding]").dataset.finding, m = b.parentNode.querySelector(".form-msg"), plan = b.hasAttribute("data-fplan");
  if (!plan && !confirm("Confirm this level? The page then shows it as settled, until the statement or the level is changed.")) return;
  b.disabled = true; if (m) { m.textContent = "…"; m.classList.remove("bad"); }
  let d; try { d = await (await fetch(`/api/finding/${slug}/${plan ? "plan" : "confirm"}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(plan ? {key: b.dataset.fplan, token: b.dataset.token} : {token: b.dataset.token})})).json(); }
  catch (err) { d = {error: "The Lab's server did not answer."}; }
  if (d.error) { if (m) { m.textContent = d.error; m.classList.add("bad"); } else alert(d.error); b.disabled = false; return; }
  location.reload();
});
// Keep the inspected log and its fold choices across status refreshes.
function renderWork(html) {
  const body = $("drawer-b"), drawer = $("drawer"), top = drawer.scrollTop, focus = document.activeElement;
  const kept = new Map([...body.querySelectorAll(".work-inspect")].map(x => [x.dataset.workRun, x]));
  const link = body.contains(focus) && focus.matches('a[data-ctx="report"]') && focus.href;
  const scroll = [...body.querySelectorAll(".work-inspect [data-agent], .work-inspect pre")].filter(x => x.scrollTop).map(x => [x, x.scrollTop]);
  const next = document.createElement("template");
  next.innerHTML = html;
  for (const panel of next.content.querySelectorAll(".work-inspect")) {
    const old = kept.get(panel.dataset.workRun);
    if (old) { panel.replaceWith(old); kept.delete(old.dataset.workRun); }
    else watchRun(panel, true);
  }
  body.replaceChildren(next.content);
  for (const [x, y] of scroll) x.scrollTop = y;
  for (const panel of body.querySelectorAll(".work-inspect[open]")) panel.resumeRun();
  if (body.contains(focus)) focus.focus({preventScroll: true});
  else if (link) [...body.querySelectorAll('a[data-ctx="report"]')].find(x => x.href === link)?.focus({preventScroll: true});
  drawer.scrollTop = top;
}
setInterval(() => {
  if (OPEN !== "work") return;
  for (const x of all(".work-inspect [data-work-start]")) x.textContent = workElapsed(+x.dataset.workStart);
}, 1000);

// ---- the page of one run (app/runview.py): what it did is asked for at once and, while it goes, every 2 s. Only the rows that changed are replaced, so the others keep their place and what is selected in them.
const runArticle = own("article[data-run]");
if (runArticle) watchRun(runArticle, false);
function watchRun(art, inline) {
  const box = art.querySelector(":scope > [data-agent]"), was = [], end = inline ? box : document.scrollingElement;
  const id = inline ? art.dataset.workRun : art.dataset.run;
  const math = x => { if (typeof window.renderMathInElement === "function") renderMathInElement(x, MATH_D); };
  const chosen = new Map();
  box.addEventListener("toggle", e => {
    const group = e.target;
    if (group.matches("details.rv-group") && (chosen.has(group.dataset.f) || group.open !== group.hasAttribute("data-active")))
      chosen.set(group.dataset.f, group.open);
  }, true);
  const visible = () => art.isConnected && (!inline || (art.open && OPEN === "work"));
  const status = art.querySelector(":scope > [data-run-status]");
  let at = "", head, polling = false;
  const tick = async () => {
    if (!visible()) { polling = false; return; }
    polling = true;
    let d = null; try { d = await (await fetch(`/api/run/${id}?at=${at}`)).json(); } catch (e) {}
    if (!visible()) { polling = false; return; }
    const notice = d ? "" : at ? "Updates paused. Showing the last known steps. Retrying…" : "Connection lost. Retrying…";
    if (status.textContent !== notice) status.textContent = notice;
    if (inline && d?.error) { box.textContent = d.error; art.querySelector("summary").textContent = "Steps unavailable"; return; }
    if (d && d.error) { own("[data-run-head]").insertAdjacentHTML("beforeend", `<p>${esc(d.error)}</p>`); return; }   // the queue no longer has it, or this browser is not the owner's
    if (d) {
      const follow = inline ? !at || logEnd(end) : at && logEnd(end), top = end.scrollTop;   // the first answer leaves the reader at the top
      if (!inline && !at) { art.querySelector("h1").textContent = d.name; document.title = document.title.replace("A run", () => d.name); }
      if (!inline) {
        const task = own("[data-run-task]");
        if (task.textContent !== d.request) task.textContent = d.request;
      }
      const headChanged = !inline && d.head !== head;
      if (headChanged) own("[data-run-head]").innerHTML = head = d.head;
      if (d.log !== null) {
        const focus = document.activeElement, key = box.contains(focus) && focus.closest("details[data-f]")?.dataset.f;
        if (inline && !at) box.textContent = "";
        const t = document.createElement("template"), open = new Set([...box.querySelectorAll("details[open]")].map(x => x.dataset.f)); t.innerHTML = d.log; at = d.at;
        const rows = [...t.content.children]; was.length = rows.length;
        while (box.children.length > rows.length) box.lastElementChild.remove();
        rows.forEach((x, i) => { const h = x.outerHTML; if (h === was[i]) return;
          was[i] = h; [x, ...x.querySelectorAll("details")].forEach(y => {
            if (y.matches(".rv-group")) y.open = chosen.get(y.dataset.f) ?? y.hasAttribute("data-active");
            else if (open.has(y.dataset.f)) y.open = true;
          });
          const old = box.children[i], tops = new Map(old ? [...old.querySelectorAll("details > pre")].map(p => [p.parentElement.dataset.f, p.scrollTop]) : []);
          if (old && x.matches(".rv-group")) {
            // A live group grows by one step at a time. Reuse unchanged calls so a selection in one survives.
            const calls = [...old.children];
            [...x.children].forEach((call, j) => { if (call.matches(".rv") && call.isEqualNode(calls[j])) call.replaceWith(calls[j]); });
          }
          if (old) old.replaceWith(x); else box.append(x);
          math(x); x.querySelectorAll("details > pre").forEach(p => { p.scrollTop = tops.get(p.parentElement.dataset.f) || 0; }); });
        if (key && !focus.isConnected) [...box.querySelectorAll("details[data-f]")].find(x => x.dataset.f === key)?.querySelector("summary").focus({preventScroll: true});
      }
      if (d.live) sinceTick(box);
      else box.querySelectorAll("details[data-active]").forEach(g => {
        g.removeAttribute("data-active"); g.open = chosen.get(g.dataset.f) ?? false;
      });
      if (!inline && d.report) { art.insertAdjacentHTML("beforeend", d.report); math(art.lastElementChild); }
      if (inline && !d.live) art.querySelector("summary").textContent = d.state;
      if (follow && (headChanged || d.log !== null || d.report)) end.scrollTop = end.scrollHeight;
      else if (inline && d.log !== null) end.scrollTop = top;
    }
    if (!d || d.live) setTimeout(tick, 2000);
  };
  if (inline) art.ontoggle = art.resumeRun = () => { if (!polling && art.open) tick(); };
  else tick();
}

// A file enters the message only through Preview, then Insert. No parsing on send or on restored drafts.
(function chatFilePreview() {
  const active = new WeakMap();
  const composer = box => box instanceof HTMLTextAreaElement && mine(box) &&
    box.matches("#owl-form #owl-in, #arch-form #arch-in, #adv-form #adv-in, .paper-disc .pd-form textarea");
  function reset(box) {
    active.get(box)?.remove();
    active.delete(box);
  }
  function offer(box, open) {
    reset(box);
    const value = box.value, end = box.selectionStart;
    if (box.disabled || end !== box.selectionEnd || (end < value.length && !/\s/.test(value[end]))) return;
    const token = /(?:^|\s)@(?:"([^"\r\n]{1,512})"|([^\s"]{1,512}))$/.exec(value.slice(0, end));
    if (!token && !/(?:^|\s)@$/.test(value.slice(0, end))) return;
    const panel = document.createElement("div"), note = document.createElement("span");
    panel.className = "chat-file-preview";
    note.setAttribute("role", "status");
    panel.append(note);
    box.after(panel);
    active.set(box, panel);
    if (!token) {
      note.textContent = 'Type a project path, e.g. @README.md or @"my notes.txt", then choose Preview.';
      return;
    }
    const path = token[1] || token[2], start = end - path.length - (token[1] ? 3 : 1);
    const current = () => panel.isConnected && active.get(box) === panel && box.value === value && composer(box) && !box.disabled;
    function button(label, fn) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = label;
      b.addEventListener("click", e => { if (e.isTrusted && !pressed() && current()) fn(); });
      panel.append(b);
      return b;
    }
    const show = button("Preview " + path, preview);
    const cancel = button("Cancel", () => { reset(box); box.focus(); });
    async function preview() {
      if (!current() || show.disabled) return;
      if (document.activeElement === show) cancel.focus();
      show.disabled = true;
      note.textContent = "Reading…";
      try {
        const response = await fetch("/api/chat-file", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({path})});
        const data = await response.json();
        if (!current()) return;
        if (!response.ok || data.error || data.path !== path || typeof data.text !== "string") {
          note.textContent = data.error || "Could not preview this file.";
          return;
        }
        const pre = document.createElement("pre");
        pre.textContent = data.text;
        note.textContent = path + " · Review before inserting. The text becomes part of your draft and goes to the chosen provider when you send.";
        note.after(pre);
        show.remove();
        const fence = "~".repeat(Math.max(3, ...[...data.text.matchAll(/^ *~+/gm)].map(m => m[0].length + 1)));
        const insert = "\n\n" + fence + "\nFile " + path + "\n" + data.text + (data.text.endsWith("\n") ? "" : "\n") + fence + "\n\n";
        if (value.length - (end - start) + insert.length > 20000) {
          note.textContent = "This file would make the message longer than 20,000 characters.";
          return;
        }
        button("Insert text", () => {
          reset(box);
          box.setRangeText(insert, start, end, "end");
          box.dispatchEvent(new Event("input", {bubbles:true}));
          box.focus();
        });
      } catch {
        if (current()) note.textContent = "Could not preview this file.";
      } finally {
        show.disabled = false;
      }
    }
    if (open) preview();
  }
  document.addEventListener("input", e => {
    if (!composer(e.target)) return;
    reset(e.target);
    if (e.isTrusted && !pressed() && !e.isComposing && ["insertText", "deleteContentBackward", "deleteContentForward"].includes(e.inputType)) offer(e.target, false);
  });
  document.addEventListener("keydown", e => {
    if (!e.isTrusted || pressed() || e.isComposing || e.keyCode === 229) return;
    if (e.defaultPrevented) {
      // Send and history can replace the draft without an input event.
      if (["Enter", "ArrowUp", "ArrowDown"].includes(e.key)) reset(e.target);
      return;
    }
    if (e.key === "Escape") {
      const panel = e.target.closest?.(".chat-file-preview");
      const box = panel ? panel.previousElementSibling : e.target;
      if (composer(box) && active.has(box) && (!panel || panel === active.get(box))) {
        e.preventDefault();
        e.stopPropagation();
        reset(box);
        box.focus();
      }
      return;
    }
    if (!composer(e.target)) return;
    if (e.key === "Enter") reset(e.target);
    if (e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey && e.code === "Space" && !e.repeat) { e.preventDefault(); offer(e.target, true); }
  });
  document.addEventListener("submit", e => {
    const box = e.target.querySelector?.("textarea");
    if (box && composer(box)) reset(box);
  }, true);
})();
