"""The page of one run (/run/<id>): what a job of send.py or a rule run did, from the events Claude Code wrote.

    get(path, qs)      the answer to a GET under /run/ or /api/run/: (body, status, content type), or None for a path not known here
    page(rid)          the page, or None when the queue has no such run
    timeline(lines)    the lines of Claude Code's stream-json as rows, those of a helper under the call that started it
    draw(rows)         the rows as HTML

A job's events are kept in state/jobs/<id>.jsonl (the newest 60 ended jobs). A rule run's are in state/rules/<id>.jsonl
while it goes and in <id>.failed.jsonl when it failed; those of one that ended well are removed (rule_close in server.py).
They hold whatever the agent read, so every string is shown as text.
"""
import json
import os
import re

CUT = 2000   # characters of a result shown at once; the rest is in a fold
DEEP = 16   # calls drawn inside one another; what lies deeper stands beside its call: Python and the browser follow only so many levels


def get(path, qs):
    m = re.fullmatch(r"/run/([A-Za-z0-9_-]{1,64})/?", path)
    if not m:
        return None
    import server as S
    body = page(m.group(1))
    code = 200 if body else 404
    # half of an emoji, where a tool's text was cut, cannot be written as UTF-8
    return (body or S.shell("Not found", "", "<h1>Not found</h1><p>No such run.</p>")).encode("utf-8", "replace"), code, "text/html; charset=utf-8"


def timeline(lines):
    """Rows by k: "text" a message of the agent; "tool" a call (step, what, result, error, state, and rows: what its helper
    did); "state" a helper started or reported where it is; "end" the newest result (text, error, tokens_in, tokens_out, cost)."""
    import server as S
    rows, calls, tasks = [], {}, {}   # calls: the row of each tool call by its id; tasks: the call that started a background task
    nest, said, end = {}, None, None   # nest: where the steps under a call go, and how deep that is; said: the newest message; end: the newest result
    for ln in lines:
        try:
            ev = json.loads(ln)
            up, t, st = ev.get("parent_tool_use_id"), ev.get("type"), ev.get("subtype")
            if up and up not in calls and t == "assistant":   # a helper's step, never shown as the agent's own
                calls[up] = row = dict(k="tool", step="a call from before the events shown here", what="", result=None, error=False, state="", rows=[])
                rows.append(row); nest[up] = row["rows"], 1
            into, depth = nest.get(up, (rows, 0))
            if t in ("assistant", "user"):
                for b in ev["message"]["content"]:
                    if t == "assistant" and b.get("type") == "text" and b["text"].strip():
                        into.append(dict(k="text", text=b["text"]))
                        said = b["text"] if into is rows else said
                    elif t == "assistant" and b.get("type") == "tool_use":
                        i = b.get("input") or {}
                        what = next((i[k] for k in ("command", "file_path", "notebook_path", "pattern", "query", "url", "path", "description") if i.get(k)), "")
                        calls[b["id"]] = row = dict(k="tool", step=S.joblib.step_words(b.get("name"), i), what=" ".join(str(what).split())[:300], result=None, error=False, state="", rows=[])
                        into.append(row); nest[b["id"]] = (row["rows"], depth + 1) if depth < DEEP else (into, depth)
                    elif t == "user" and b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                        calls[b["tool_use_id"]].update(result=S.result_text(b), error=bool(b.get("is_error")))
            elif st == "task_started" and ev.get("tool_use_id") in calls:
                tasks[ev["task_id"]] = row = calls[ev["tool_use_id"]]
                row["state"] = "started"; row["rows"].append(dict(k="state", text="started"))
            elif st == "task_progress" and ev.get("task_id") in tasks:
                row = tasks[ev["task_id"]]
                row["state"] = str(ev.get("description") or "working")[:300]; row["rows"].append(dict(k="state", text=row["state"]))
            elif st == "task_notification" and ev.get("task_id") in tasks:
                u = ev.get("usage") or {}
                tasks[ev["task_id"]]["state"] = str(ev.get("status") or "ended") + (f", {S.f_dur(u['duration_ms'] / 1000)}" if u.get("duration_ms") else "") + (f", {S.f_tok(u['total_tokens'])} tokens" if u.get("total_tokens") else "")
            elif t == "result":
                tin, tout = S.claude_usage(ev)
                S.f_tok(tin), S.f_tok(tout)   # a count that is no number: left out here, not an error of the page
                text, cost = str(ev.get("result") or ""), ev.get("total_cost_usd")
                said = end["text"] or said if end and end is rows[-1] else said
                new = dict(k="end", text="" if text == said else text,   # it repeats the last message
                           error=bool(ev.get("is_error")), tokens_in=tin, tokens_out=tout, cost=None if cost is None else S.rules.num(cost))
                # a run that waits for its background work writes a result each time it answers: the newest one has the totals, of an earlier one only its words stay
                if end:
                    end["k"] = "text" if end["text"] else ""
                rows.append(new); end = new
        except Exception:  # noqa: BLE001  a last line still being written, or an event of another form: left out
            continue
    return [r for r in rows if r["k"]]


def draw(rows):
    import server as S
    E, out = S.E, []
    if any(r["k"] != "state" for r in rows):   # a helper's own steps say more than its reports of them
        rows = [r for r in rows if r["k"] != "state"]
    for r in rows:
        if r["k"] == "text":
            out.append(f'<div class="rv-m">{E(r["text"])}</div>')
        elif r["k"] == "state":
            out.append(f'<p class="muted small">{E(r["text"])}</p>')
        elif r["k"] == "end":
            out.append(f'<p class="rv-end">{S.pill_raw("bad", "ended with an error") if r["error"] else S.pill_raw("good", "answered")} {S.f_tok(r["tokens_in"])} tokens in, {S.f_tok(r["tokens_out"])} out, {S.f_usd(r["cost"])}</p>'
                       + (f'<div class="rv-m">{E(r["text"])}</div>' if r["text"] else ""))
        else:
            res = r["result"]
            more = f'<details><summary>the rest, {len(res) - CUT} characters</summary><pre class="chk-t">{E(res[CUT:])}</pre></details>' if res and len(res) > CUT else ""
            out.append(f'<details class="rv"><summary>{E(r["step"])}{" <code>" + E(r["what"]) + "</code>" if r["what"] else ""}{" " + S.pill_raw("bad", "failed") if r["error"] else ""}'
                       f'{" <span class=muted>" + E(r["state"]) + "</span>" if r["state"] else ""}</summary>{draw(r["rows"])}'
                       + ('<p class="muted small">No result in the events.</p>' if res is None else f'<pre class="chk-t">{E(res[:CUT])}</pre>{more}' if res else '<p class="muted small">The result holds no text.</p>') + "</details>")
    return "".join(out)


def page(rid):
    import runlist
    import server as S
    E, job = S.E, S.joblib.given(rid)
    it = S.joblib.find(rid) if job else next((i for i in S.rules.load() if i.get("id") == rid and i.get("kind") != "job"), None)
    if not it:
        return None
    log = os.path.join(S.joblib.DIR if job else S.RULE_DIR, rid)
    raw = next((b for b in (S.read_inside(log + s, S.STATE) for s in (".jsonl", ".failed.jsonl")) if b is not None), b"")   # the folder is written by agents: no link is followed out
    # ponytail: the whole stream in one page; pages of it if a run's grows too long to open
    rows = draw(timeline(raw.decode("utf-8", "replace").split("\n")))   # not splitlines, which also cuts at a U+2028 inside a string
    c, live = S.castlib.registry().get(str(it.get("who"))) or {}, it.get("status") in S.joblib.LIVE
    state = "stopping" if live and (it.get("stop") or S.JOB_STOP.get(rid)) else str(it.get("status"))
    name = str(it.get("name") or it.get("because") or "A run")
    model = it.get("model_used") or runlist.model(S, c, it)
    head = " · ".join(E(str(x)) for x in (c.get("name") or it.get("who"), model, ("since " if live else "started ") + S.f_when(it["started"]) if it.get("started") else "not started",
                                          "ran " + S.f_dur(S.rules.num(it["ended"]) - S.rules.num(it["started"])) if it.get("started") and it.get("ended") else "") if x)
    report = S.read_inside(S.joblib.report_file(rid), S.STATE) if job else None
    return S.shell(name, f"/run/{rid}", f'<article class="prose"><h1>{E(name)}</h1><p>{S.pill_raw({"running": "mid", "done": "good", "waiting": "warn"}.get(state, "bad"), state)} <span class="muted">{head}</span></p>'
                   + (f'<p>{E(str(it["note"]))}</p>' if it.get("note") else "")
                   + f'<details><summary>The task</summary><pre class="chk-t">{E(str(it.get("request") or ""))}</pre></details><h2>What it did</h2>'
                   + (S.agent_box(rows) if rows else f'<p class="muted">{"No events yet." if live else "No events are kept for this run."}</p>')
                   + (f'<h2>Its final report</h2>{S.agent_box(S.md_chat(report.decode("utf-8", "replace")))}' if report and report.strip() else "") + "</article>")
