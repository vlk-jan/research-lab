"""The queue of rule runs: reviewers that the Lab starts by itself when a rule fires, without a turn of the chat.

A rule run is one entry of <Lab folder>/state/rules.json. Tools put entries there (experiment.py does, at `ready`, at
a launch and at `score`); the server (app/server.py, "rule runs") takes them out, starts each as a run of Claude Code
of its own under lab.json run_limit (default 4) or the separate run_limits,
and writes back how it ended. The file is the whole interface, so an entry that
was put while the server was down, or that was waiting when the server was stopped, runs when the server is up again.

    put(who, because, page, request, delay=0)    queue a run of the reviewer `who` (an id of cast.json)
    load()                                       the entries, oldest first
    change(fn)                                   apply fn to the list under a lock and write it back
    bind(i, t, now)                              an entry queued without a launch, by an earlier version: bound to the launch at t, or failed

An entry: id, who, because (the name of the rule, shown beside the gold "§"), page (a path under pages/), request
(what the reviewer is asked), file (a watched file outside the Lab, from the top of the project, when the rule is
about one), queued, not_before (it does not start earlier), limit_s (after that long it is stopped
and recorded as "ran out of time"), status (waiting, running, done, failed, ran out of time), started, ended, pid,
and optionally model and profile (of the guard), note (why it failed, in words), retry_of and retried (a run that ended
without a ruling is started once more; the two entries name each other), usage_fallback (a usage limit has moved it to
the fallback family of its reviewer, which happens once), launch (the time of the launch whose run a
scoring is for).
"""
import json
import os
import re
import time

import cast
import jobkeep
from project import STATE

FILE = os.path.join(STATE, "rules.json")
ALIVE = os.path.join(STATE, "rules_alive")   # touched by the server every few seconds: a tool can tell whether rule runs will start
LIMIT_S = {"referee": 15 * 60, "speed": 25 * 60, "resources": 15 * 60, "audit": 25 * 60, "citations": 25 * 60, "proof": 25 * 60, "worker": 60 * 60, "steward": 20 * 60,
           "editor": 15 * 60, "skeptic": 25 * 60, "viewer": 20 * 60}
KEEP = 120
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")   # an id the Lab gives (a run, a job, a session): it becomes a file name, so no path can hide in it


def num(v):
    """A time or a length of an entry (queued, not_before, started, ended, limit_s, seconds): written by agents, so anything but a number is 0."""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e300 else 0   # not math.isfinite, which fails on an int too large for a float


TIMES = ("queued", "not_before", "started", "ended", "limit_s", "seconds")


def load(*, writing=False):
    try:
        d = cast.read_state(FILE, list)
    except (OSError, ValueError):
        if writing:   # A failed read must never replace outstanding work with an empty queue.
            raise
        return []
    items = [i for i in d if isinstance(i, dict)]   # written by agents: skip what is not an entry
    for i in items:   # and a time that is no number is no time, for every reader of the queue at once
        i.update({k: None for k in TIMES if i.get(k) is not None and num(i[k]) is not i[k]})
    return items


def change(fn):
    """Apply fn(items) under a lock; fn changes the list in place and its return value is passed on."""
    os.makedirs(STATE, exist_ok=True)
    with cast.state_lock(FILE + ".lock"):
        items = load(writing=True)
        out = fn(items)
        live = [i for i in items if i.get("status") in ("waiting", "running") or i.get("wake") not in (None, "told")]   # a report not yet told is never dropped
        past = [i for i in items if i not in live]
        for i in past[:-KEEP]:   # job_close saved the report before its delivery was recorded
            if i.get("kind") == "job":
                jobkeep.keep(i)
        past = past[-KEEP:]
        cast.write_atomic(FILE, json.dumps(sorted(past + live, key=lambda i: num(i.get("queued"))), indent=1, ensure_ascii=False) + "\n")
    return out


def put(who, because, page, request, delay=0, limit_s=None, file=None, model=None, profile=None, each=False, launch=None, retry_failed=False, fix_round=None, if_idle=False, schedule_slot=None):
    """Queue one run. Nothing is added when the same reviewer already waits for the same page (and file) under the same rule;
    with each, only when he waits with the same request; with launch, when an entry for that launch is in the queue at all,
    except one refused before it started. With retry_failed an explicit request may also replace a failed or timed-out run.
    With if_idle, a direct summons yields to any waiting or running review by this reviewer on this page.
    A scheduled run is deduplicated by its schedule slot alone, so independent schedules can share a reviewer and reason.
    A waiting entry queued without a launch (by an earlier version) is bound to it (bind).
    model: the model for this run instead of the one on the character's page; profile: the guard's profile instead of "open"."""
    now = time.time()
    item = dict(id=cast.new_run(), who=who, because=because, page=page, request=request, queued=now, not_before=now + max(0, delay),
                limit_s=limit_s or LIMIT_S.get(who, 20 * 60), status="waiting", started=None, ended=None, pid=None, **(dict(file=file) if file else {}),
                **(dict(model=model) if model else {}), **(dict(profile=profile) if profile else {}), **(dict(launch=launch) if launch is not None else {}))

    if fix_round is not None:
        item["round"] = fix_round

    def add(items):
        if schedule_slot is not None:
            # shortcut: use retained queue entries until recovery needs to outlast KEEP finished runs.
            if any(i.get("schedule_slot") == schedule_slot for i in items):
                return None
            item["schedule_slot"] = schedule_slot
        if if_idle and any(i.get("who") == who and i.get("page") == page and i.get("status") in ("waiting", "running") for i in items):
            return None
        mine = [i for i in items if (i.get("who"), i.get("because"), i.get("page"), i.get("file")) == (who, because, page, file)]
        if launch is not None:
            for i in mine:
                bind(i, launch, now)
            for i in mine:
                if i.get("launch") != launch or (i.get("status") == "failed" and not i.get("started")):
                    continue
                if retry_failed and i.get("status") in ("failed", "ran out of time"):
                    continue
                return None
        elif schedule_slot is None and any(i.get("status") == "waiting" and (not each or i.get("request") == request) for i in mine):
            return None
        items.append(item)
        return item
    return change(add)


def bind(i, t, now):
    """An entry for a launch queued by an earlier version names no launch: waiting, it is for the launch recorded at t when
    it was queued after t, and fails as obsolete when queued before, so it neither blocks nor stands in for that launch's own."""
    if "launch" in i or i.get("status") != "waiting":
        return
    if num(i.get("queued")) >= t:
        i["launch"] = t
    else:
        i.update(status="failed", ended=now, note="not started: a later launch replaced the run it was to score")


def server_alive():
    """Did a server of this Lab folder look at the queue in the last half minute?"""
    try:
        return time.time() - os.path.getmtime(ALIVE) < 30
    except OSError:
        return False
