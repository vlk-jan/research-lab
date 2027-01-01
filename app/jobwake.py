"""A job's report on its way to the Archmage: the field wake of a job's entry in state/rules.json (tools/send.py).

    None        the job has not ended
    "pending"   it ended, and its report waits for a turn of the Archmage
    "telling"   a turn carrying its report was started and has not ended yet
    "told"      that turn was recorded (told_t: when)

    take(items) the closed reports the turn being started carries
    settle(ok, tid) that turn ended: its ids become "told" when it was recorded, else "pending" again
    due()       the entries to deliver now; asked only when no turn is running

A report set back to "pending" would be sent again within seconds by the rules loop, and a turn that fails every
time (no login, a usage limit) would be started over and over. After a failed delivery only that thread waits: the clock
tries again after COOLDOWN seconds and after any pause of the provider, at most RETRIES times, and then the reports wait for a
successful turn in the same conversation or a server restart. Other conversations can still receive reports.
A "telling" entry found at the first look after the server started was left behind by a server that stopped: it is
set back to "pending" and sent again. One written later by something else is never sent: only this server's own
"telling" entries (HELD) are settled.
An outcome whose queue write failed is kept (OWED) and written at the next look or the next end of a turn.
Only a protected delivery receipt counts on restart. A report without a verified caller or closure is shown to the
owner for manual review. Neither queue fields nor a transcript can authorize delivery or acknowledge a report.
"""
import threading
import time

import rules
import send

HELD = {}        # job id -> end time of the report the running turn carries
HOLD = {}        # thread whose last delivery failed -> (failed deliveries in a row, time of the last)
COOLDOWN, RETRIES = 300, 3
FIRST = [True]   # no look yet since the server started
OWED = []        # (ids, ok, when) of ended turns whose outcome is not yet written to the queue


REGISTER = threading.Lock()


def register(me, job):
    """Issue a fresh job id and bind it to a server-authenticated turn, including a job's own helpers."""
    import chat_pick
    import cast
    if not me or not isinstance(job, dict) or not isinstance(job.get("session"), str) or not isinstance(job.get("queued"), (int, float)):
        return dict(error="A running Lab caller and job identity are required.")
    with REGISTER:
        saved = chat_pick.read(writing=True)
        jid = "j" + cast.new_run()[:7]
        if "report/" + jid in saved or send.find(jid):
            return dict(error="Job id collision. Send the job again.")
        if me.get("arch_thread"):
            chat_pick.put("report/" + jid, route=dict(thread=me["arch_thread"], turn=me.get("turn"),
                                                    session=job["session"], queued=job["queued"]))
        return dict(id=jid, turn=me.get("turn"), routed=bool(me.get("arch_thread")))


def route(item, saved):
    binding = saved.get("report/" + str(item.get("id")), {}).get("route")
    if binding and all(item.get(k) == binding[k] for k in ("queued", "session")):
        return binding


def closed(item, report):
    """Remember the Lab's result outside the agent-writable queue until delivery succeeds."""
    import chat_pick
    fields = {k: item.get(k) for k in ("id", "turn", "name", "status", "seconds", "started", "ended", "note", "sent_by")}
    saved = chat_pick.read(writing=True)
    binding = route(item, saved)
    if binding:
        fields.update(_thread=binding["thread"], turn=binding["turn"])
        chat_pick.put("report/" + item["id"], closed=dict(fields, _closed_report=report[:12001]), route=None)


def receipts():
    """Only the running server can acknowledge a protected report. Publish alongside the session update."""
    return {"report/" + jid: dict(closed=None, delivered=ended) for jid, ended in HELD.items()}


def manual(threads, saved):
    """Reports that cannot be sent safely. Show their run pages to the owner without reading them into a prompt."""
    # A missing queue entry or an editable "told" flag cannot hide a protected closure.
    review = {k[7:]: None for k, row in saved.items() if k.startswith("report/") and send.given(k[7:]) and row.get("closed")}
    handled = set()
    for item in send.jobs():
        jid = item.get("id")
        if not send.given(jid):
            continue
        row = saved.get("report/" + jid, {})
        record = row.get("closed") or {}
        if "delivered" in row and row["delivered"] == item.get("ended"):
            handled.add(jid)
        elif item.get("wake") not in ("pending", "telling"):
            continue
        elif (record.get("_thread") in threads and record.get("ended") == item.get("ended")
              and (item["wake"] == "pending" or FIRST[0] or matches(item, HELD))):
            handled.add(jid)
        else:
            review[jid] = None
    return [jid for jid in review if jid not in handled]


def take(items):
    HELD.clear()
    HELD.update((i["id"], i["ended"]) for i in items)


def matches(item, held):
    jid = item.get("id")
    return item.get("kind") == "job" and isinstance(jid, str) and jid in held and item.get("ended") == held[jid]


def held(tid):
    """Must the reports of this thread still wait after a failed delivery?"""
    if tid not in HOLD:
        return False
    import usage_resume
    n, t = HOLD[tid]
    now = time.time()
    return n > RETRIES or now < t + COOLDOWN or usage_resume.blocked_until(rules.STATE, "claude", now=now) is not None   # the Archmage runs on Claude only


def settle(ok, tid):
    """The turn ended; ok: it was recorded (a turn the owner stopped counts: he saw it). Only its own ids change."""
    ids = dict(HELD); HELD.clear()
    if ok:
        HOLD.pop(tid, None)
    elif ids:
        HOLD[tid] = (HOLD.get(tid, (0,))[0] + 1, time.time())
    if ids:
        OWED.append((ids, ok, time.time()))
    try:
        write()
    except Exception as e:  # noqa: BLE001  kept in OWED: the next look or the next turn writes it
        print(f"jobwake: settle: {e!r}", flush=True)
    return ids


def write():
    done = list(OWED)
    if done:
        rules.change(lambda items: [i.update(wake="told", told_t=now) if ok else i.update(wake="pending") for ids, ok, now in done for i in items if matches(i, ids) and i.get("wake") == "telling"])
    for o in done:
        if o in OWED:
            OWED.remove(o)


def due():
    """Recover interrupted deliveries using the guard's receipts, never the editable chat."""
    try:
        import chat_pick
        write()
        if FIRST[0]:
            saved = chat_pick.read(writing=True)

            def recover(items):
                for i in items:
                    if i.get("kind") != "job" or not send.given(i.get("id")) or i.get("wake") not in ("pending", "telling"):
                        continue
                    row = saved.get("report/" + i["id"], {})
                    if "delivered" in row and row["delivered"] == i.get("ended"):
                        i.update(wake="told", told_t=time.time())
                    elif i.get("wake") == "telling":
                        i.update(wake="pending")
            rules.change(recover)
            FIRST[0] = False
        saved = chat_pick.read()
        due = []
        for i in send.jobs():
            jid = i.get("id")
            if isinstance(jid, str) and rules.ID.fullmatch(jid) and i.get("wake") == "pending":
                record = saved.get("report/" + jid, {}).get("closed")
                if record and record.get("_thread") and not held(record["_thread"]) and record["ended"] == i.get("ended"):
                    due.append(record)
                    del saved["report/" + jid]   # only a matching row consumes the report
        return due
    except Exception as e:  # noqa: BLE001  the queue cannot be read or written: nothing is sent now, the next pass tries again
        print(f"jobwake: due: {e!r}", flush=True)
        return []
