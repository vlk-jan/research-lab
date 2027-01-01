"""The page of one run (/run/<id>): what a job of send.py, a rule run or a turn of a chat did, from the events Claude Code wrote.

    get(path, qs, h)   the answer to the GET h under /run/ or /api/run/: (body, status, content type), or None for a path not known here
    parts(rid, at)     what the page and its script show of a run, or None when there is no such run
    turn(rid)          a turn of the Archmage or of an advisor in the form of an entry of the queue, or None
    page(rid)          the page before its script has asked for what the run did
    timeline(lines)    the lines of Claude Code's stream-json as rows, those of a helper under the call that started it
    draw(rows)         the rows as HTML

The page holds nothing of the run: its script asks GET /api/run/<id>?at=<mark of the events it shows>, with the owner's
session, and again every 2 s while the run goes (app.js).

A job's events are kept in state/jobs/<id>.jsonl (the newest 60 ended jobs). A rule run's are in state/rules/<id>.jsonl
while it goes and for the newest 60 successful runs, or in <id>.failed.jsonl for the newest 20 failures.
The steps the Lab refused in an ended rule run or job are shown under its state as long as the queue has the run (refused_keep there).
Those of a turn of the Archmage or of an advisor are in state/runs/<turn>.jsonl (the newest 60 that
ended; turn_log in server.py), and are shown while a chat holds the turn.
They hold whatever the agent read, so every string is shown as text.
"""
from collections import Counter
from datetime import datetime
import hashlib
import json
import os
import re
import stat

CUT = 2000   # characters of a result shown at once; the rest is in a fold
MORE = 20000   # characters of a result the page holds at all
WINDOW, STEP = 4 << 20, 1 << 20   # bytes of the events read at most; what is left out before them grows by whole steps, so between two of them the rows shown stay the same
REPORT = 1 << 18   # bytes of a final report shown at most, from its end
PLAIN = 1 << 14   # characters of a report that is still turned into Markdown, whose time grows much faster than the text
DEEP = 8   # calls drawn inside one another; what lies deeper stands beside its call: Python and the browser follow only so many levels


def get(path, qs, h):
    m = re.fullmatch(r"(/api)?/run/(exp/[A-Za-z0-9][A-Za-z0-9_-]*|[A-Za-z0-9_-]{1,64})/?", path)
    if not m:
        return None
    if m.group(1):
        import owner
        if owner.refusal(h, ""):   # "": no open route. The events hold whatever the run read, so no other program of this computer is given them
            return json.dumps(dict(error="Only the owner is shown what a run did. Open the address `lab serve` printed in this browser, then load this page again.")), 403, "application/json"
    rid = m.group(2)
    exp = rid.startswith("exp/")
    if exp:
        import server as S
        name = rid[4:]
        rec = S.experiment.load().get(name) or {}
        index = os.path.join(S.PAGES, "experiments", name, "index.md")
        if (rec.get("launch") or {}).get("by") != "lab" or not S.inside(index, S.PAGES) or not os.path.isfile(index):
            return (json.dumps(dict(error="No such experiment.")), 404, "application/json") if m.group(1) else ("No such experiment.", 404, "text/plain")
    if m.group(1):
        at = qs.get("at", [""])[0]
        d = experiment_log(name, rec, at) if exp else parts(rid, at)
        return json.dumps(d or dict(error="No such run.")), 200 if d else 404, "application/json"
    return page(rid), 200, "text/html; charset=utf-8"


def experiment_log(name, rec, at):
    """The owner sees up to 200 lines of the launcher's output, even for an enormous log."""
    import server as S
    launch, live = rec["launch"], not rec.get("ended")
    raw = S.read_inside(S.experiment.run_log(name), S.STATE, REPORT) or b""
    mark = hashlib.sha256(raw).hexdigest()
    state = "running" if live else "ended"
    details = [state]
    if launch.get("exit_t"):
        code = launch.get("exit")
        details.append(f"start command exited with code {code}" if code is not None else "start command exit code unknown")
    ids = S.experiment.job_ids(launch)
    if ids:
        ended = len(ids) if launch.get("job_ended") else sum(j in (launch.get("jobs_ended") or {}) for j in ids)
        details.append(f"{ended} of {len(ids)} jobs ended" if len(ids) > 1 else f"job {ids[0]}" + (" ended" if ended else ""))
        if not live and (missing := S.experiment.incomplete(launch)):
            details.append(missing)
    head = (f'<p><a href="/experiments/{name}/index.md">Experiment</a> · <a href="/launch/{name}">Launch record</a> · {S.E(" · ".join(details))}</p>'
            '<p class="muted">Last 200 lines of the start command, up to 256 KiB. For a remote job this may show only its submission.</p>')
    log = None
    if mark != at:
        text = raw.decode("utf-8", "replace")
        text = "\n".join(S.labjobs.launch_output(text, fallback=text).splitlines()[-200:])
        log = f"<pre>{S.E(text)}</pre>" if text else '<p class="muted">No output to show.</p>'
    return dict(name=name, request=launch.get("command") or "", state=state, live=live, at=mark, head=head, log=log, report="")


def stamp(ev):
    value = ev.get("timestamp")
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except (ValueError, OSError, OverflowError):
            return None
    if type(value) in (int, float) and 0 < value < 1e14:
        return value / 1000 if value > 1e11 else value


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
                calls[up] = row = dict(k="tool", id=up, step="a call from before the events shown here", what="", result=None, error=False, state="", rows=[])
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
                        calls[b["id"]] = row = dict(k="tool", id=b["id"], tool=str(b.get("name")), start=stamp(ev), step=S.joblib.step_words(b.get("name"), i), what=" ".join(str(what).split())[:300], result=None, error=False, state="", rows=[])
                        desc = i.get("description")
                        if isinstance(desc, str) and desc.strip() and desc != what:
                            row["description"] = " ".join(desc.split())[:300]
                        path = i.get("file_path") or i.get("notebook_path") or i.get("path")
                        if isinstance(path, str) and path:
                            row["path"] = path   # the shortened display text can hide distinct paths
                        into.append(row); nest[b["id"]] = (row["rows"], depth + 1) if depth < DEEP else (into, depth)
                    elif t == "user" and b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                        row = calls[b["tool_use_id"]]
                        row.update(result=S.result_text(b), error=row["error"] or bool(b.get("is_error")))
                        if row.get("task_live") and b.get("is_error"):
                            row.update(task_live=False, state="", end=stamp(ev))
                        elif "task_live" not in row:   # a successful background result only acknowledges launch
                            row["end"] = stamp(ev) or row.get("end")
                        if row["error"] and "Refused by the Lab" in row["result"]:
                            row["refused"] = True
            elif st == "permission_denied" and ev.get("tool_use_id") in calls:
                row = calls[ev["tool_use_id"]]
                row.update(refused=True, end=stamp(ev) or row.get("end"))
            elif st == "task_started" and ev.get("tool_use_id") in calls:
                task = ev.get("task_id")
                if not isinstance(task, str) or not task or task in tasks:
                    continue
                tasks[task] = row = calls[ev["tool_use_id"]]
                if ev.get("is_backgrounded"):
                    row.update(task_live=True, end=None)
                row["state"] = "started"; row["rows"].append(dict(k="state", text="started"))
            elif st == "task_progress" and ev.get("task_id") in tasks:
                row = tasks[ev["task_id"]]
                if row.get("task_live") is False:
                    continue
                row["state"] = str(ev.get("description") or "working")[:300]; row["rows"].append(dict(k="state", text=row["state"]))
            elif st == "task_notification" and ev.get("task_id") in tasks:
                u = ev["usage"] if isinstance(ev.get("usage"), dict) else {}
                row = tasks[ev["task_id"]]
                duration = S.rules.num(u.get("duration_ms")) / 1000
                tokens = S.rules.num(u.get("total_tokens"))
                finished = stamp(ev)
                if finished is None and row.get("start") and duration > 0:
                    finished = row["start"] + duration
                row.update(task_live=False, end=finished, task_status=ev.get("status"), error=row["error"] or ev.get("status") == "failed")
                row["state"] = str(ev.get("status") or "ended") + (f", {S.f_dur(duration)}" if duration > 0 else "") + (f", {S.f_tok(tokens)} tokens" if type(tokens) is int and tokens > 0 else "")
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


def summary(group, live=False):
    import server as S
    actions, missing, files = Counter(), Counter(), set()

    def failures(rows, active):
        for row in rows:
            if row["k"] != "tool":
                continue
            problem = ""
            if row.get("refused") or row["error"]:
                problem = "refused" if row.get("refused") else "failed"
            elif row.get("task_status") in ("cancelled", "canceled", "stopped", "interrupted"):
                problem = row["task_status"]
            elif not active and row.get("task_live"):
                problem = "no completion recorded"
            if problem:
                label = row["what"] if row.get("tool") in ("Agent", "Task") and row["what"] else row["step"]
                yield S.pill_raw("warn" if problem == "no completion recorded" else "bad", problem) + " " + S.E(label)
            yield from failures(row["rows"], active and row.get("task_live", row["result"] is None) and not row.get("refused"))

    problems = list(failures(group, live))
    for r in group:
        tool, done = r.get("tool"), r["result"] is not None
        if r.get("refused") or r["error"]:
            continue
        if tool == "Bash":
            verb, noun = ("ran" if done else "running"), "command"
        elif tool in ("Read", "NotebookRead", "Write", "Edit", "NotebookEdit", "MultiEdit"):
            verb = ("read" if done else "reading") if tool in ("Read", "NotebookRead") else ("changed" if done else "changing")
            noun = "file"
            if r.get("path"):
                if (verb, r["path"]) in files:
                    continue
                files.add((verb, r["path"]))
        elif tool in ("Grep", "Glob", "LS", "WebSearch"):
            verb, noun = ("ran" if done else "running"), ("web search" if tool == "WebSearch" else "file search")
        elif tool == "WebFetch":
            verb, noun = ("read" if done else "reading"), "web page"
        elif tool in ("Agent", "Task"):
            done = done or bool(r["state"])   # a start notification confirms dispatch even without the tool result
            verb, noun = ("sent" if done else "sending"), "helper"
        else:
            verb, noun = ("used" if done else "using"), "tool"
        if not live and not done:
            missing[noun] += 1
        else:
            actions[verb, noun] += 1

    def count(n, noun):
        return f"{n} {noun}" + ("" if n == 1 else "es" if noun.endswith("search") else "s")

    text = ", ".join(f"{verb} {count(n, noun)}" for (verb, noun), n in actions.items())
    if missing:
        problems.append("No result for " + ", ".join(count(n, noun) for noun, n in missing.items()))
    start = group[0].get("start")
    end = max((r.get("end") or r.get("start") or 0) for r in group)
    if live and start and any(r.get("task_live", r["result"] is None) and not r.get("refused") for r in group):
        problems.append(f'<span data-since="{start}"></span>')
    elif start and end > start:
        problems.append(S.f_dur(end - start))
    return " · ".join(filter(None, [text.capitalize(), *problems]))


def draw(rows, live=False):
    """A fold's key (data-f) is the id of its call, so the page finds an open fold again, whatever rows stand before it."""
    import server as S
    E, out = S.E, []
    if any(r["k"] != "state" for r in rows):   # a helper's own steps say more than its reports of them
        rows = [r for r in rows if r["k"] != "state"]
    for i, r in enumerate(rows):
        if r["k"] == "text":
            out.append(f'<div class="rv-m">{E(r["text"])}</div>')
        elif r["k"] == "state":
            out.append(f'<p class="muted small">{E(r["text"])}</p>')
        elif r["k"] == "end":
            out.append(f'<p class="rv-end">{S.pill_raw("bad", "ended with an error") if r["error"] else S.pill_raw("good", "answered")} {S.f_tok(r["tokens_in"])} tokens in, {S.f_tok(r["tokens_out"])} out, {S.f_usd(r["cost"])}</p>'
                       + (f'<div class="rv-m">{E(r["text"])}</div>' if r["text"] else ""))
        else:
            res, f = r["result"], E(str(r["id"]))
            if not i or rows[i - 1]["k"] != "tool":
                last = i
                while last + 1 < len(rows) and rows[last + 1]["k"] == "tool":
                    last += 1
                active = " data-active open" if live and last == len(rows) - 1 else ""
                out.append(f'<details class="rv-group" data-f="group:{f}"{active}><summary>{summary(rows[i:last + 1], live)}</summary>')
            cut = f'<p class="muted small">and {len(res) - MORE} more, which only the file of the events holds</p>' if res and len(res) > MORE else ""
            more = f'<details data-f="{f}r"><summary>the rest, {len(res) - CUT} characters</summary><pre class="chk-t">{E(res[CUT:MORE])}</pre>{cut}</details>' if res and len(res) > CUT else ""
            out.append(f'<details class="rv" data-f="{f}"><summary>{E(r["step"])}{" · " + E(r["description"]) if r.get("description") else ""}{" <code>" + E(r["what"]) + "</code>" if r["what"] else ""}{" " + S.pill_raw("bad", "refused" if r.get("refused") else "failed") if r["error"] or r.get("refused") else ""}'
                       f'{" <span class=muted>" + E(r["state"]) + "</span>" if r["state"] else ""}</summary>{draw(r["rows"], live and r.get("task_live", res is None) and not r.get("refused"))}'
                       + ('<p class="muted small">No result in the events.</p>' if res is None else f'<pre class="chk-t">{E(res[:CUT])}</pre>{more}' if res else '<p class="muted small">The result holds no text.</p>') + "</details>")
            if i == last:
                out.append("</details>")
    return "".join(out)


def turn_chats():
    """The live turns and the chats that hold the replies."""
    import server as S
    main, runs = dict(S.ARCH_RUN), {k: dict(v) for k, v in list(S.ADV_RUNS.items())}   # before the chats: a reply is saved before its run counts as ended, so a turn is found in one of the two
    try:
        chats = [("main", None if tid == "main" else tid, main if tid == main.get("thread", "main") else {}, "Chat with the Archmage", t["chat"])
                 for tid, t in S.arch_threads(S.arch_state()).items()]
    except ValueError:   # a broken chat file: the chat page says so
        chats = []
    chats += [(cid, t["id"], runs.get(t["id"]) or {}, t["title"], t["chat"]) for cid in S.talkers() for t in S.adv_state(cid)["threads"]]
    return chats


def turn(rid):
    """What was asked and how it ended stand in the chat; a turn that goes has no reply there yet."""
    import server as S
    for who, thread, run, name, chat in turn_chats():
        n = next((i for i, m in enumerate(chat) if m.get("turn") == rid), None)
        live = n is None and run.get("busy") and run.get("log") == rid
        if n is None and not live:
            continue
        m, asked = {} if live else chat[n], []
        for q in reversed(chat[:n]):   # several messages that waited are delivered in one turn
            if q["role"] != "you":
                break
            asked.insert(0, q["text"])
        ended = None if live else S.rules.num(m.get("t"))
        hand = who in S.HAND_DRAFTS and (run if live else m).get("hand") is True
        return dict(id=rid, who=who, thread=thread, name=name, hand=hand, request="\n\n".join(asked), model_used=run.get("model") if live else m.get("model"), stop=live and run.get("stopped"),
                    started=run.get("since") if live else ended - S.rules.num(m.get("seconds")), ended=ended, note=m["text"] if m.get("error") else None,
                    status="running" if live else "failed" if m.get("error") else "stopped" if m.get("stopped") else "done")
    return None   # also when its events are still on disk: a chat that was cleared is not shown by another way


def history_id(record, known=None):
    """The first readable stream that still has a page. Share the reviewer and turn lookups across a History page."""
    import server as S
    if known is None:
        known = {}
    via = record.get("via")
    job = record.get("job") or (via[4:] if isinstance(via, str) and via.startswith("job:") else None)
    for key, folder in (("rule_run", S.RULE_DIR), ("job", S.joblib.DIR), ("turn", S.RUN_DIR), ("run", S.RUN_DIR)):
        if key == "job":
            if job is None:
                continue
            if isinstance(job, str) and S.joblib.given(job) and S.joblib.find(job) and S.read_inside(os.path.join(folder, job + ".jsonl"), S.STATE, 1):
                return job
            return None   # a job's parent turn is a different stream
        rid = record.get(key)
        if not isinstance(rid, str) or not S.rules.ID.fullmatch(rid):
            continue
        suffixes = (".jsonl", ".failed.jsonl") if key == "rule_run" else (".jsonl",)
        if not any(S.read_inside(os.path.join(folder, rid + end), S.STATE, 1) for end in suffixes):
            continue
        if key == "rule_run":
            if "rules" not in known:
                known["rules"] = {i["id"] for i in S.rules.load() if i.get("kind") != "job" and isinstance(i.get("id"), str)}
            if rid in known["rules"]:
                return rid
        else:
            if "turns" not in known:   # a cleared chat leaves a file but no page
                chats = turn_chats()
                known["turns"] = {m["turn"] for *_, chat in chats for m in chat if isinstance(m.get("turn"), str)}
                known["turns"].update(run.get("log") for _, _, run, _, _ in chats if run.get("busy"))
            if rid in known["turns"]:
                return rid


def closure(it, job):
    """Only supplement a retained run. The event log cannot establish that a run still exists."""
    import server as S
    ended = S.rules.num(it.get("ended"))
    if not 0 < ended < 1e11:
        return ""
    kind = "job_closed" if job else "rule_closed"
    try:
        # Event timestamps are truncated to seconds, while the queue keeps fractional seconds.
        rows = S.events.tail(S.STATE, since=int(ended), kind=kind, limit=None)
    except OSError:
        return ""
    for row in reversed(rows):
        if row.get("id") != it["id"] or row["t"] >= 1e11 or row.get("ended", ended) != ended:
            continue
        if not isinstance(row.get("status"), str) or row["status"] != it.get("status"):
            continue
        details = ["Closed " + S.f_when(ended), row["status"]]
        if job and 0 < S.rules.num(row.get("seconds")) < 1e11:
            details.append(S.f_dur(row["seconds"]))
        for field in ("page", "because"):
            if isinstance(row.get(field), str) and row[field]:
                details.append(row[field][:300])
        return '<p class="muted">Detailed steps are no longer available.</p><p>' + S.E(" · ".join(details)) + "</p>"
    return ""


def parts(rid, at=""):
    """name, request, state, live, at (the mark of the events: the file, its size, its time and whether the run is live), head, log (None when the
    reader's own, of the mark at, is still the one to show) and report: the last three as HTML."""
    import runlist
    import server as S
    E, job = S.E, S.joblib.given(rid)
    st, mark, raw, skip = None, "0", b"", 0
    it = S.joblib.find(rid) if job else next((i for i in S.rules.load() if i.get("id") == rid and i.get("kind") != "job"), None)
    folder = S.joblib.DIR if job else S.RULE_DIR
    report, cut, delivery = None, "", ""
    if job and (not it or it.get("status") not in S.joblib.LIVE):
        # A crash can separate a protected receipt from the queue update and the wake event.
        import chat_pick
        receipt = chat_pick.mine("report/" + rid)
        if it:
            report = S.read_inside(S.joblib.report_file(rid), S.STATE, REPORT)
            if report and len(report) == REPORT:
                cut = '<p class="muted">Only the end of it is shown.</p>'
        closed = receipt.get("closed")
        if it and it.get("ended") and receipt.get("delivered") == it["ended"]:
            delivery = "Report delivered"
        elif closed and closed.get("id") == rid and (not it or it.get("ended") == closed["ended"]):
            delivery = "Report pending"
            it = it or closed
            if not report or not report.strip():
                # Only the owner API may recover a pending report. Never restore it to the editable job files.
                text = closed["_closed_report"]
                note = "Only the first 12,000 characters are available." if len(text) > 12000 else ""
                cut = f'<p class="muted">Recovered from the pending delivery. {note}</p>'
                report = text[:12000].encode("utf-8", "replace")
    if not it and not job:
        it, folder = turn(rid), S.RUN_DIR
    if not it:
        return None
    c, live = S.castlib.registry().get(str(it.get("who"))) or {}, it.get("status") in S.joblib.LIVE
    files = [os.path.join(folder, rid) + s for s in (".jsonl", ".failed.jsonl")]
    for f in files:
        try:
            now = os.lstat(f)
        except OSError:
            continue
        if not stat.S_ISREG(now.st_mode) or not now.st_size:   # the folder is written by agents: of a link nothing is told, and read_inside follows none
            continue
        new = f"{now.st_ino:x}-{now.st_size:x}-{now.st_mtime_ns:x}-{int(live)}"   # taken before the file is read: what is written meanwhile is shown the next time
        if new != at:
            # ponytail: the newest WINDOW bytes, parsed again each time the file has changed; to show a longer run whole, keep the parser's state per open run, as job_watch keeps a byte offset
            skip = -(-max(0, now.st_size - WINDOW) // STEP) * STEP
            raw = S.read_inside(f, S.STATE, now.st_size - skip)
            if raw is None:   # the end of a rule run renames or removes it: its other name is tried, and without one there is no file
                raw, skip = b"", 0
                continue
        st, mark = now, new
        break
    log = None
    if at != mark if st else at == "" or at == "0" and not live:   # a pruned stream: what the reader already has stays
        lines = raw.decode("utf-8", "replace").split("\n")   # not splitlines, which also cuts at a U+2028 inside a string
        log = f'<p class="muted">Only the newest steps are shown: the first {skip >> 20} MB of the events stand in {E(os.path.relpath(f, S.ROOT))}.</p>' if skip else ""
        log += draw(timeline(lines[1:] if skip else lines), live)
        if not st and not live and folder != S.RUN_DIR:
            log = closure(it, job)
        log = log or f'<p class="muted">{"No events yet." if live else "No events are kept for this run."}</p>'
    state = "stopping" if live and (it.get("stop") or S.JOB_STOP.get(rid)) else str(it.get("status"))
    model = it.get("model_used")
    if not model and folder != S.RUN_DIR:
        # A job can end before its first model event. Keep the launch choice when available.
        model = runlist.model(S, c, it) if live else it.get("launch_model") or it.get("model")
    label = "A Hand · Fix draft" if folder == S.RUN_DIR and it.get("hand") else c.get("name") or it.get("who")
    head = " · ".join(E(str(x)) for x in (label, model, ("since " if live else "started ") + S.f_when(it["started"]) if it.get("started") else "not started",
                                          "ran " + S.f_dur(S.rules.num(it["ended"]) - S.rules.num(it["started"])) if it.get("started") and it.get("ended") else "", delivery) if x)
    head = (f'<p>{S.pill_raw({"running": "mid", "done": "good", "waiting": "warn"}.get(state, "bad"), state)} <span class="muted">{head}</span></p>'
            + (f'<p>{E(str(it["note"]))}</p>' if it.get("note") else "") + ("" if live else refused(rid)))
    if live and state != "stopping":
        kind = "job" if job else "rule"
        if folder == S.RUN_DIR:
            kind = "chat" if it["who"] == "main" else "advisor"
        action = runlist.stop_for(kind, rid, it.get("who"), it.get("thread"), reviewer=c.get("kind") == "reviewer")
        if action:
            head += f'<button type="button" class="quiet" data-run-stop="{E(json.dumps(action))}">Stop</button>'
    return dict(name=str(it.get("name") or it.get("because") or "A run"), request=str(it.get("request") or ""), state=state, live=live, at=mark, head=head, log=log,
                report=f'<h2>Its final report</h2>{cut}{S.agent_box(report_html(report.decode("utf-8", "replace")))}' if report and report.strip() else "")


def refused(rid):
    """The steps of a rule run or a job that the Lab refused, each with its reason (refused_keep in server.py): they stay when the events go."""
    import server as S
    E, (n, steps) = S.E, S.refused_of(rid)
    if not n:
        return ""
    rows = "".join(f'<li>{E(d["tool"])}{" of a helper (" + E(d["agent"]) + ")" if d["agent"] else ""}: {E(d["why"] or "no reason was noted")}{"<pre class=chk-t>" + E(d["what"]) + "</pre>" if d["what"] else ""}</li>' for d in steps)
    return f'<details><summary>The Lab refused {n} of its steps</summary><ol>{rows}</ol>{f"<p class=muted>and {n - len(steps)} more</p>" if n > len(steps) else ""}</details>'


def report_html(text):
    """The report as Markdown, or as it is written when it is long or would keep the Markdown at work for long: many
    openers that may close nowhere, a long row of backticks, or lists far inside one another."""
    import server as S
    if len(text) <= PLAIN and max(map(text.count, "[`|")) <= 600 and "`" * 9 not in text:
        try:
            return S.md_chat(text)
        except RecursionError:
            pass
    return f'<pre class="chk-t">{S.E(text)}</pre>'


def page(rid):
    import server as S
    return S.shell("A run", f"/run/{rid}", f'<article class="prose" data-run="{S.E(rid)}"><h1>A run</h1><div data-run-head></div><div data-run-status role="status"></div><details><summary>The task</summary><pre class="chk-t" data-run-task></pre></details>'
                   + "<h2>What it did</h2>" + S.agent_box("") + "</article>")
