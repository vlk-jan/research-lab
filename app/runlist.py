"""Everything that runs or waits at this moment, as one flat list ("running" in /api/status).

    running()    one row per run: kind (chat, advisor, rule, job, experiment, voice, work), id, who, name (the task
                 in words), model, since, state (running, waiting, stopping), step, task, sent_by, because, page, stop (route and body), and
                 children: the helpers that run inside it (who, sub, name, step, task, since, state, run)

Read from what the server holds in memory and from its state files. A live entry of work.json is folded into the row
of its job, of its rule run, of the chat turn of the same character, of the helper inside a turn, or of its experiment ("Approval: <name>"); any
other entry is a row of its own. A message of the owner that waits for the turn to end is a chat row that waits. The
values are plain data: the page escapes them where it draws them.
"""


def row(kind, id, who, name, since, **more):
    return dict(dict(kind=kind, id=id, who=who, name=name, model=None, since=since, state="running", step=None, task=None, sent_by=None, because=None, page=None, stop=None, children=[]), **more)


def stop_for(kind, rid, who=None, thread=None, *, reviewer=False):
    """Only live runs with their own stop route. A thread can start another turn before a click arrives."""
    import re
    import send
    if not rid:
        return None
    if kind == "rule" and reviewer and isinstance(rid, str) and re.fullmatch(r"[0-9a-f]{12}", rid):
        return dict(route=f"/api/rules/{rid}/stop", body={})
    if kind == "job" and send.given(rid):
        return dict(route=f"/api/jobs/{rid}/stop", body={})
    if kind == "chat":
        return dict(route="/api/archmage/stop", body=dict(turn=rid))
    if kind == "advisor" and thread and who:
        return dict(route=f"/api/advisor/{who}/stop", body=dict(thread=thread, turn=rid))


def helpers(trace):
    """The helpers that run inside a turn at this moment, from the rows of its trace."""
    return [dict(who=r.get("who"), sub=r.get("sub"), task=r.get("task"), name=r.get("desc"), step=r.get("doing"), since=r.get("t"), state="running", run=r.get("run"))
            for r in trace or [] if r.get("k") == "sent" and r.get("status") == "running"]


def model_info(S, c, item=None):
    import engines
    if item and item.get("kind") == "job" and item.get("status") == "running":
        live = S.JOB_LIVE.get(item.get("id")) or {}
        m = live.get("model") or item.get("launch_model") or item.get("model")
        return dict(model=m if isinstance(m, str) else None)
    if c and item is not None and engines.off_claude(item, c):
        now = S.model_now(c)
        return {k: now[k] for k in ("engine", "family", "effort", "model")}
    try:
        return dict(model=(item or {}).get("model") or (S.agent_model(c) if c else None))
    except ValueError:   # an agent file that is a link out of its folder
        return dict(model=None)


def model(S, c, item=None):
    return model_info(S, c, item)["model"]


def running():
    out = []
    try:
        fill(out)
    except Exception:  # noqa: BLE001  the page asks every few seconds: a broken state file gives a shorter list, never a failed status
        pass
    return out


def fill(out):
    import server as S
    reg = S.castlib.registry()
    A = dict(S.ARCH_RUN)
    if A["busy"]:
        st = (reg.get("main") or {}).get("settings") or {}
        turn = A.get("turn") or A.get("log")
        out.append(row("chat", turn, "main", "answering in the chat", A["since"], state="stopping" if A.get("stopped") else "running",
                       stop=None if A.get("stopped") else stop_for("chat", turn), step=A.get("activity") or None, model=A.get("model") or st.get("model") or None, children=helpers(A.get("trace"))))
    try:
        waits = [w for t in S.arch_threads(S.arch_state()).values() for w in t.get("waiting", [])]
    except ValueError:   # a broken chat file: the chat page says so
        waits = []
    out += [row("chat", w.get("id"), "main", w["text"], w.get("t"), state="waiting") for w in waits]   # the owner's messages that wait for the turn to end
    for tid, r in list(S.ADV_RUNS.items()):
        if r.get("busy"):
            c = reg.get(r.get("who")) or {}
            t = S.adv_thread(S.adv_state(r["who"]), tid) or {}
            hand = r["who"] in S.HAND_DRAFTS and r.get("hand") is True
            current = r.get("model") or (S.FIX_MODEL if hand else None)
            if not current and r["who"] != S.WRITER:
                current = (r.get("pick") or {}).get("model") or model(S, c)
            turn = r.get("turn") or r.get("log")
            title = "Hand draft · " + t.get("title", "") if hand else t.get("title")
            out.append(row("advisor", turn, r["who"], title, r.get("since"), state="stopping" if r.get("stopped") else "running",
                           stop=None if r.get("stopped") else stop_for("advisor", turn, r["who"], tid),
                           step=r.get("activity") or None, model=current, children=helpers(r.get("trace")), hand=hand))
    for i in S.rules.load():
        if isinstance(i, dict) and i.get("status") in ("waiting", "running"):
            if not isinstance(i.get("id"), str) or not S.rules.ID.fullmatch(i["id"]) or not isinstance(i.get("who"), str):
                continue  # a malformed queue key must not hide the rest of the running work
            job = i.get("kind") == "job"
            live = S.JOB_LIVE.get(i.get("id")) or {}
            stop = i.get("stop") or S.JOB_STOP.get(i.get("id"))
            info = model_info(S, reg.get(i.get("who")), i)
            out.append(row("job" if job else "rule", i.get("id"), i.get("who"), i.get("name") or i.get("because"), i.get("started") or i.get("queued"),
                           stop=None if stop else stop_for("job" if job else "rule", i.get("id"), reviewer=(reg.get(i.get("who")) or {}).get("kind") == "reviewer"),
                           state="stopping" if stop else i["status"], step=live.get("step"), children=[dict(name=d) for d in list((live.get("bg") or {}).values())], task=i.get("task"),
                           **info, sent_by=i.get("sent_by") or (None if job else "rule"), because=i.get("because"), page=i.get("page")))
    recs = S.experiment.load()
    for e in S.exp_running():
        launch = (recs.get(e["name"]) or {}).get("launch") or {}
        out.append(row("experiment", e["name"], None, e["name"], e.get("started"), page=e.get("page"), log=launch.get("by") == "lab"))
    for e in S.exp_index().values():
        if e["state"] in ("approval", "ready"):   # waits for the owner's approval, or for the Judge
            out.append(row("experiment", e["name"], None, e["name"], recs[e["name"]]["ready"].get("t"), state="waiting", step=e["sline"] or S.STATE_WORDS[e["state"]], page="/" + e["page"]))
    if S.HERALD_RUN["busy"]:
        n = S.HERALD_RUN["n"]
        out.append(row("voice", None, "herald", f"judging {n} message{'s' if n != 1 else ''}", S.HERALD_RUN["since"]))
    out += [row("voice", None, "owl", "answering a question", t) for t in list(S.OWL_RUN)]
    for w in S.work_file():
        if w.get("ended") is not None or (w.get("who") == "main" and w.get("name") == "Archmage"):   # the chat's row stands for his own entry
            continue
        kid = None if w.get("job") or w.get("rule_run") else next((c for r in out for c in r["children"] if w.get("run") and c.get("run") == w["run"]), None)   # the trace may give a helper the run of a job: a job keeps its own row
        if kid:
            waits = w.get("status") == "waiting"   # then its note says what it needs
            kid.update(state="waiting" if waits else kid["state"], step=(waits and w.get("note")) or kid["step"] or w.get("note"))
            continue
        hit = next((r for k, key in (("job", "job"), ("rule", "rule_run")) if w.get(key) for r in out if r["kind"] == k and r["id"] == w[key]), None) \
            or next((r for r in out if w.get("turn") and r["kind"] in ("chat", "advisor") and r["id"] == w["turn"] and r["who"] == w.get("who")), None) \
            or next((r for r in out if r["kind"] == "experiment" and str(w.get("name") or "").endswith(": " + r["id"])), None)   # "Approval: <name>" and the like
        if hit:
            hit.update(name=hit["name"] if hit.get("hand") else w.get("name") or hit["name"], step=hit["step"] or w.get("note"), task=w.get("task") or hit["task"])
        else:
            out.append(row("work", w.get("run"), w.get("who"), w.get("name"), w.get("started"), state="waiting" if w.get("status") == "waiting" else "running",
                           step=w.get("note"), task=w.get("task"), sent_by=w.get("sent_by"), because=w.get("because"), page=w.get("page")))
