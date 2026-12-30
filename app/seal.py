"""The running Lab's own memory of what only it may decide: the owner's approval of an experiment.

    start()                    `serve`: a new key, empty memory, and the check switched on
    sign(name, ap, rd)         the owner's click on the page `name`: keeps deep copies of the approval ap and of the ready record rd as the file holds them, with the server's time; returns the seal written with ap
    approved(name, ap)         is ap, as the file holds it now, the approval of the owner's last click on `name`; always yes while the check is off
    starts(name, st, on)       may the approval given on the page `on` start this ready record of `name` now: "click" or None
    saw(name, rd)              the server's time when it first saw this ready record of `name` (or the click on it)

Why: an agent can write every file of the project (state/experiments.json, state/rules.json, the referee's log, the
page and its script) at any moment; it cannot read or write this process's memory. So what the owner clicked for is
kept here, and the file is only compared with it:
- A stored command may start once and be relaunched up to three times after observed ends. The
  remaining count and the identity of the last launch never come from the experiment file.
- A corrected Setup needs a fresh ruling recorded here through the authenticated log route.
The key and this memory never reach a log, a page, /api/status or a child's environment. After a restart all of it
is gone, so every approval that has not launched yet needs a new click (serve cuts them before it answers a request).
A launch by hand (`experiment.py launch` or `relaunch` without --force) is asked of the running Lab and decided by
lab_launch under the same checks: the click must cover the request as it will be recorded, and is used up.
"""
import hashlib
import hmac
import json
import secrets
import sys
import time

import experiment

KEY = None     # None in every process but the one `serve` started: there nothing is checked
CLICKS = {}    # page -> dict(seal, ap, rd, t, go): the owner's last click on it: the approval and the ready record as the file held them, the server's time, and whether its initial launch is still to come
SAW = {}       # page -> (its ready record, the server's time it first saw it or the click on it)
SETTLE = ("cancelled_for", "cancelled_t")   # what settle writes into an approval later


def start():
    global KEY
    KEY = secrets.token_bytes(32)
    for m in (CLICKS, SAW):
        m.clear()
    experiment.sealed = approved


def copy(x):
    return json.loads(json.dumps(x))


def mark(*parts):
    """Bind the contents and purpose of a link to this server session."""
    if KEY:
        return hmac.new(KEY, json.dumps(parts, sort_keys=True).encode("utf-8"), hashlib.sha256).hexdigest()


def sign(name, ap, rd=None):
    if not KEY:
        return None
    ap, now = copy(ap), time.time()
    s = hmac.new(KEY, json.dumps([name, ap, now], sort_keys=True).encode("utf-8"), hashlib.sha256).hexdigest()
    CLICKS[name] = dict(seal=s, ap=dict(ap, seal=s), rd=copy(rd), t=now, go=True, left=4 if rd and rd.get("argv") else 1)
    SAW[name] = (CLICKS[name]["rd"], now)   # a reading check pending at the click is timed from the click
    return s


def approved(name, ap):
    if not KEY:
        return True
    c = CLICKS.get(name)
    if not c or not isinstance(ap, dict):
        return False
    rest = lambda a: {k: v for k, v in a.items() if k not in SETTLE}  # noqa: E731
    return hmac.compare_digest(str(ap.get("seal")).encode("utf-8"), c["seal"].encode("utf-8")) and rest(ap) == rest(c["ap"])


def same_ready(mem, rd):
    # every field as at the click, in value and type; the expected minutes may only be lower (a cheaper request): more than 0
    # and at most the minutes approved, or none on both sides
    if not isinstance(rd, dict) or not isinstance(mem, dict):
        return False
    m, n = mem.get("minutes"), rd.get("minutes")
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) <= sys.float_info.max  # noqa: E731  finite, also for a huge int
    text = lambda r: json.dumps(dict(r, minutes=None), sort_keys=True)  # noqa: E731
    return text(rd) == text(mem) and (m is None and n is None or num(m) and num(n) and 0 < n <= m)


def saw(name, rd):
    if not SAW.get(name) or SAW[name][0] != rd:
        SAW[name] = (copy(rd), time.time())
    return SAW[name][1]


def ruling(row):
    return tuple(row.get(k) for k in ("run", "ended", "bars_hash", "setup_hash", "ruling"))


def observe(name, ln, *, submitted=(), exited=False, job=None, states=None):
    """Only live command and machine observations count towards another start under this click."""
    import experiment
    c = CLICKS.get(name)
    if not c or c.get("launched") != ln.get("t") or "waiting" not in c:
        return
    c["waiting"].update(submitted)
    c["waiting"].update(experiment.job_ids(ln))
    if job and set(states or {}) <= experiment.JOB_TERMINAL:
        c["observed"].add(job)
    if exited:
        c["exited"] = True
    if c["exited"] and (c["waiting"] or c["rd"].get("until_exit")) and c["waiting"] <= c["observed"]:
        c["finished"] = ln["t"]


def starts(name, st, on):
    if not KEY:
        return "click"
    c = CLICKS.get(on)
    if not c or name != on or not c["left"] or not st["judge_ok"]:
        return None
    j, now, rd, mem = st["judge"], st["marks"], st["ready"], c["rd"]
    if not mem or not rd or now.get("bars_hash") != c["ap"]["bars_hash"]:
        return None
    changed = now.get("setup_hash") != c["ap"].get("setup_hash")
    if changed:
        if c.get("ruling") != ruling(j):
            return None
    elif j.get("run") != c["ap"].get("judge_run"):
        return None
    if not c["go"]:
        if not rd.get("relaunch") or not st["ended"] or not c.get("finished") or (st["launch"] or {}).get("t") != c["finished"]:
            return None
    # A new declaration may change its timestamp, never the command, machine or flag checks.
    if changed or not c["go"] or (st["seen"] or {}).get("lowered"):
        mem = dict(mem, t=rd["t"], setup_hash=now["setup_hash"])
        if not c["go"]:
            mem["relaunch"] = True
    return "click" if same_ready(mem, rd) else None
