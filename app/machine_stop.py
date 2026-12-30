"""The owner's Stop on a job or process of a machine's card: `scancel` or `kill -TERM` over the Lab's ssh, only for an
id the Lab's last check of that machine listed as his (app/server.py's route /api/machine/<name>/stop).

    target(m, h, i)        the entry of the probe h whose id is i, else an error sentence: (entry, None) or (None, sentence)
    command(kind, i, sum)  the line sent to the machine; only checked digits and a checked sha256 enter it, else it raises
    stop(handler, name, q) without a token: the question for the page's confirm() and a one-time token; with it, the stop
"""
import re
import time

JOB, PID, SUM = r"[0-9]+(_[0-9]+)?", r"[0-9]+", r"[0-9a-f]{64}"


def waiting_tasks(i):
    """Count a compact Slurm array without expanding it, including strides and a concurrency cap."""
    m = re.fullmatch(r"[0-9]+_\[([0-9,:-]+)(?:%[0-9]+)?\]", i)
    if not m:
        return 0
    count = 0
    for part in m[1].split(","):
        span = re.fullmatch(r"([0-9]{1,10})(?:-([0-9]{1,10})(?::([0-9]{1,10}))?)?", part)
        if not span:
            return 0
        start, end, step = int(span[1]), int(span[2] or span[1]), int(span[3] or 1)
        if end < start or not step:
            return 0
        count += (end - start) // step + 1
    return count


def target(m, h, i):
    if not h.get("ok") or h.get("kind") != m["kind"]:
        return None, "The Lab has no answer from that machine now; press Stop again after the next check."
    array = m["kind"] == "slurm" and isinstance(i, str) and waiting_tasks(i)
    if not array and (not isinstance(i, str) or not re.fullmatch(JOB if m["kind"] == "slurm" else PID, i)):
        return None, "That is not the id of a job or process."
    if m["kind"] == "slurm":
        e = next((j for j in h.get("jobs") or [] if j.get("id") == i and (not array or j.get("array") and j.get("state") == "pending")), None)
    else:   # a process whose command line the check did not hash cannot be checked again on the machine
        e = next((p for p in h.get("mine") or [] if p.get("pid") == i and re.fullmatch(SUM, str(p.get("sum")))), None)
    return (e, None) if e else (None, "That job is no longer listed; press Stop again after the next check.")


def command(kind, i, sum=None):
    if kind == "slurm" and re.fullmatch(JOB, i):   # -u: an owner who is a Slurm operator still cancels only his own
        return f'scancel -u "$USER" {i} 2>&1; echo "#rc $?"; echo "#end"'
    if kind == "box" and re.fullmatch(PID, i) and re.fullmatch(SUM, sum or ""):   # the pid may have been reused since the check: same user, same command line
        return (f'p={i}; if [ "$(ps -o uid= -p $p | tr -d \' \')" = "$(id -u)" ] && [ "$(ps -ww -o args= -p $p | sha256sum | cut -c1-64)" = "{sum}" ]; '
                'then kill -TERM $p 2>&1; echo "#rc $?"; else echo "#changed"; fi; echo "#end"')
    raise ValueError("not a checked id")


def stop(handler, name, q):
    import server
    m = next((x for x in server.machines_cfg() if x["name"] == name), None)
    if not m:
        return dict(error="There is no such machine in lab.json.")
    with server.LOCK:
        h = server.STATUS["hosts"].get(name) or {}
    e, err = target(m, h, q.get("id"))
    if err:
        return dict(error=err)
    alias = h.get("via")   # the address that listed the job: another one may reach another machine
    if alias not in m["ssh"]:
        return dict(error="The Lab has no answer from that machine at its address in lab.json; press Stop again after the next check.")
    i, label = e.get("id") or e["pid"], m["label"]   # the probe's own string, never the request's
    key = f"mstop:{name}:{alias}:{i}:{e.get('sum') or e.get('name')}"
    import labjobs
    array = waiting_tasks(i)
    if array:
        i = labjobs.base(i)
        siblings = [j for j in h["jobs"] if labjobs.base(j["id"]) == i]
        waiting = sum(waiting_tasks(j["id"]) or 1 for j in siblings if j["state"] == "pending")
        running = sum(j["state"] == "running" for j in siblings)
        key += f":{waiting}:{running}"
    if "token" not in q:   # the machine's words reach confirm() on one line, so they cannot pose as the question
        ask = (f"Stop job {i} ({server.flat(e.get('name'))}) on {label}? Slurm cancels it." if m["kind"] == "slurm" else
               f"Send SIGTERM to process {i} ({server.flat(e.get('cmd'))}) on {label}? Only this process gets it; its child processes may keep running.")
        if array:
            ask = f"Stop the whole array {i} on {label}? {waiting} waiting, {running} running. Running tasks will stop too."
        return dict(ask=ask, token=server.token_add(key))
    err = server.approve_refusal(handler, key, q.get("token"))
    if err:
        return dict(error=err)
    # a whole job the Lab launched for an experiment: its run ends as stopped once the job has left the machine. The mark goes
    # on before the remote write, so a check that sees the job gone before the answer is back, or an answer that never comes,
    # still ends the run as stopped; it comes off only when the machine says nothing was stopped. The launches are those
    # recorded now, not those of the last check, which may have run before the launch recorded its job
    put_now = []

    def put(d):
        for k, x, job in labjobs.own(m, d):
            ln = d[x]["launch"]
            if labjobs.base(job) == i and not d[x].get("ended"):   # a second press counts on the same mark: the first one's refusal does not take it off
                mark = ln["owner_stop"] = ln.get("owner_stop") or dict(t=time.time(), label=label, n=0)
                mark["n"] = mark.get("n", 1) + 1
                put_now.append((k, x, mark["t"]))

    def undo(d):   # only the marks this press put on, on the launch it put them on
        ended = []
        for k, x, t in put_now:
            rec = d.get(x) or {}
            ln = rec.get("launch") or {}
            mark = ln.get("owner_stop") or {}
            if k in [f"{x}|{ln.get('t')}|{j}" for j in server.experiment.job_ids(ln)] and mark.get("t") == t:
                mark["n"] = mark.get("n", 1) - 1
                if mark["n"] > 0:   # another press is still out, or its machine said it stopped the job
                    continue
                ln.pop("owner_stop")
                # the run ended by itself while the answer was awaited: it ends as it would have without the press
                if rec.get("ended") and rec.get("stopped") == "stopped by the owner from the card of " + str(mark.get("label")):
                    rec.pop("stopped")
                    if any(s != "completed" for s in ln.get("job_states") or {}):
                        rec["stopped"] = "its job did not complete"
                    ended.append((x, dict(ln)))
        return ended
    server.experiment.change(put)
    try:
        out = server.ssh(alias, command(m["kind"], i, e.get("sum")), timeout=30)
    except Exception as x:  # noqa: BLE001 - the signal may have landed: the confirmed mark stays
        return dict(error=f"{label} answered: {str(x)[:200]}")
    if "#rc 0" not in out.splitlines():
        if put_now:
            for x, ln in server.experiment.change(undo):
                server.exp_run_ended(x, ln, ln.get("exit"))
        return dict(error=f"Not stopped: process {i} on {label} is no longer the one the check listed." if "#changed" in out.splitlines()
                    else f"{label} answered: {out.replace('#end', '').strip()[:200]}")
    return dict(said=f"Stopped job {i} on {label}." if m["kind"] == "slurm" else f"Sent SIGTERM to process {i} on {label}.")
