"""The jobs of a machine that the Lab launched: those its launch record (state/experiments.json) names. Only these are
news; every job of the owner still counts for capacity and is listed (app/server.py).

    base(i)        the leading digits of a Slurm job id: 123 of 123, 123_4, 123_[0-9], 123+0
    own(m)         the launches recorded for machine m: [(key, experiment, job)]
    mark(h, m)     marks the Lab's jobs in a machine's answer and keeps the launches present in h["lab"]; on a cluster
                   also the launches whose every task has ended, by the whole accounting answer, in h["acct"], and
                   the newest 14 ended jobs in h["done"], the list shown
    ended(p, c, h) one sentence per launch present at the last check (p) and gone now (c), on a cluster per launch in h["acct"]
    job_in_log(t)  the job id the Lab's start command printed in its run log, or None
"""
import collections
import re
import time

import experiment

DAYS = 14
ANNOUNCED = set()   # launches whose end was announced: on a box a later process with the same id is not one of them


def base(i):
    m = re.match(r"\d+", str(i or "").strip())
    return m.group(0) if m else ""


def own(m):
    names, out = {str(m["name"]).lower(), str(m["label"]).lower()}, []
    for name, rec in experiment.load().items():
        ln = rec.get("launch") or {}
        job = str(ln.get("job") or "").strip()
        if not job or not experiment.NAME.fullmatch(name) or str(ln.get("where") or "").lower() not in names:
            continue
        # ponytail: a box's process id can be reused; dropped once announced or recorded as ended, and in memory only until the Lab restarts
        if time.time() - (ln.get("t") or 0) > DAYS * 86400:
            continue
        key = f"{name}|{ln.get('t')}|{job}"
        if key in ANNOUNCED or m["kind"] == "box" and rec.get("ended"):
            continue
        out.append((key, name, job))
    return out


def mark(h, m):
    launches = own(m)
    if m["kind"] == "box":
        h["lab"] = {k: [n, j, m["label"]] for k, n, j in launches if j in h.get("pids", [])}
        return
    by_base = {base(j): n for _, n, j in launches if base(j)}
    for j in h["jobs"] + h["done"]:
        if base(j["id"]) in by_base:
            j["lab"] = by_base[base(j["id"])]
    running = {base(j["id"]) for j in h["jobs"]}
    h["lab"] = {k: [n, j, m["label"]] for k, n, j in launches if base(j) in running}
    # an incomplete queue answer is no end: a job is over when neither the queue nor its accounting has it running
    running |= {base(j["id"]) for j in h["done"] if j["state"] in ("running", "pending")}
    h["done"] = [j for j in h["done"] if j["state"] not in ("running", "pending")]
    h["acct"] = {}
    for k, n, j in launches:
        done = [x for x in h["done"] if base(x["id"]) == base(j)]
        if done and base(j) not in running:
            h["acct"][k] = [n, j, m["label"], dict(collections.Counter(x["state"] for x in done)), list(dict.fromkeys(f for x in done for f in x.get("flags") or []))]
    h["done"] = h["done"][:14]


def ended(p, c, h):
    out = []
    if h.get("kind") == "slurm":   # by the accounting, not by a change of the queue: a check missed or misread hides no end and makes none
        for k, (name, job, label, st, flags) in (h.get("acct") or {}).items():
            ANNOUNCED.add(k)
            t = f"The job of the experiment {name} on {label} has ended: " + ", ".join(s if n == 1 else f"{n} {s}" for s, n in st.items())
            out.append(t + "." + (" It asked for more than it used (" + "; ".join(flags) + "). The Vaultwarden has the details." if flags else ""))
        return out
    for k, (name, job, label) in (p.get("lab") or {}).items():
        if k in c.get("lab", {}) or job in h.get("pids", []):
            continue   # left the record (a relaunch, the 14 days, recorded as ended), not the machine
        ANNOUNCED.add(k)
        out.append(f"The job of the experiment {name} on {label} has ended.")
    return out


HEADER = re.compile(r"^# \d{4}-\d\d-\d\d \d\d:\d\d:\d\d the Lab starts.*$", re.M)   # written by lab_launch (app/server.py)
JOB = re.compile(r"(?:Submitted batch job )?(\d{1,20})")


def job_in_log(text):
    """Among the first 20 non-empty lines after the last header, the first "Submitted batch job N", else the first that is
    only a number: what `sbatch`, `rci submit` and `nohup ... & echo $!` print."""
    # ponytail: an agent may append to the run log, so a foreign id printed before the command ends is taken; a submit record from rci would replace this parse
    heads = list(HEADER.finditer(text))
    lines = [x.strip() for x in text[heads[-1].end():].splitlines() if x.strip()][:20] if heads else []
    m = min((m for m in map(JOB.fullmatch, lines) if m), key=lambda m: m.group(0).isdigit(), default=None)   # min keeps the first of equals
    return m and m.group(1)
