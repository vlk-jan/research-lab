"""The jobs of a machine that the Lab launched: those its launch record (state/experiments.json) names, and those an
agent started by itself with the Lab's mark (a cluster job named lab-<words>, a box process with LAB_MARK=<words>).
Only these are news; every job of the owner still counts for capacity and is listed (app/server.py).

    base(i)        the leading digits of a Slurm job id: 123 of 123, 123_4, 123_[0-9], 123+0
    own(m, d, old) the jobs not yet ended of the launches recorded for machine m, one key each: [(key, experiment, job)];
                   in d, the state already loaded, if given; those older than DAYS are left out, and added to the list old, if given
    followed(ln, ms) whether the Lab follows the job of a launch: it has one, on a machine of lab.json (ms)
    marked(name)   the words of a cluster job named lab-<words>, or None
    box_marks(out) the marks of a box's #marks block: {words: {pid, ...}}
    mark(h, m, out, p, launches, old) marks the Lab's jobs in a machine's answer (out, its text) and keeps the launches and marks present in h["lab"],
                   with those of the last check (p) that left the record while their job runs; launches: own(m) taken before the machine
                   was asked (a launch recorded while it answered is not judged by that answer), and old the list own() added to then;
                   on a cluster also the launches whose every task has ended, by the job-specific accounting answer (h["follow"])
                   when both it and the queue answered (h["answered"]), in h["acct"]; a launch
                   that is in neither the queue nor the accounting at two checks in a row that both answered (h["answered"]), still
                   recorded or not, is there with the state UNKNOWN,
                   and the newest 14 ended jobs in h["done"], the list shown; in h["ends"] {key: the accounting's states} of those in h["acct"],
                   on a box {key: {}} of the launches whose process is gone: the ends of jobs the Lab's record acts on (app/server.py);
                   on a cluster h["never"], the keys of the recorded launches with a job that waits for a dependency that failed;
                   on both, a launch older than DAYS that no check follows is in h["acct"] with the state UNKNOWN, after the machine's first answer
    ended(p, c, h) one sentence per launch or mark present at the last check (p) and gone now (c), and per launch in h["acct"]:
                   [(the launch's key, or None for a mark's, sentence)]
    job_in_log(t, bare) the job ids the Lab's start command printed in its run log; a number alone only with bare
    unbound(ln, t) records that a launch submitted a job to Slurm without an approved Git tree, when only its run log (t) shows it
    add(ln, ids, ms) records the ids a start command printed on its launch: the run then waits for each of them; and, in the same write,
                   that lab.json (ms) names its machine
    load(ms, raw)  the last check before a restart, {machine: snapshot}, from state/herald_jobs.json (raw, its bytes); fills ANNOUNCED and HELD
    save(prev)     writes the last check, ANNOUNCED and HELD there
"""
import collections
import json
import os
import re
import time

import cast
import experiment
import jobs

DAYS = experiment.FOLLOW_DAYS
MAX_MARKS = 20   # sentences about marks per machine and check
WORDS = r"[A-Za-z0-9._-]{1,40}"   # a mark is text a machine answers with: only these reach the Herald
ANNOUNCED = set()   # launches whose end was announced: told once; their run ends by the record (job_ended), which may fail and be tried again
HELD = {}   # per machine, the box processes that shared a mark with a launch: the launch speaks for them, also after it ended
FILE = os.path.join(experiment.STATE, "herald_jobs.json")   # the three above across a restart; agents can write it too
TERMINAL = experiment.JOB_TERMINAL
UNKNOWN = "state unknown"
NEVER = "DependencyNeverSatisfied"   # squeue's reason of a waiting job whose parent failed
KEY = re.compile("(" + experiment.NAME.pattern + r")\|(\d{1,11}(?:\.\d+)?)\|([^|]{1,80})|mark:(" + WORDS + ")")   # a launch's key, as own() makes it, or a mark's


def base(i):
    m = re.match(r"\d+", str(i or "").strip())
    return m.group(0) if m else ""


def own(m, d=None, old=None):
    names, out = {str(m["name"]).lower(), str(m["label"]).lower()}, []
    for name, rec in (experiment.load() if d is None else d).items():
        ln = rec.get("launch") or {}
        if not experiment.NAME.fullmatch(name) or str(ln.get("where") or "").lower() not in names:
            continue
        # ponytail: a box's process id can be reused; dropped once its end is seen (kept across a restart), but one reused
        # while the Lab was down is taken for the launch until it ends; start times in #pids would tell them apart
        if ln.get("job_ended"):   # a run ended by hand is followed on: it is scored only once its job has ended (experiment.may_score)
            continue
        (out if time.time() - (ln.get("t") or 0) <= DAYS * 86400 else [] if old is None else old).extend(
            (f"{name}|{ln.get('t')}|{job}", name, job) for job in experiment.job_ids(ln) if job not in (ln.get("jobs_ended") or {}))
    return out


def named(ln, machines):
    return str(ln.get("where") or "").lower() in {str(m[k]).lower() for m in machines for k in ("name", "label")}


def followed(ln, machines):   # also when lab.json named the machine only at the launch or for a while since: taken out, it still has the job
    return bool(str(ln.get("job") or "").strip()) and (bool(ln.get("followed") or ln.get("jobs_ended")) or named(ln, machines))


def marked(name):
    m = re.fullmatch("lab-(" + WORDS + ")", str(name or ""))
    return m.group(1) if m else None


def box_marks(out):
    got, inside = {}, False
    for ln in str(out or "").splitlines():
        if ln.startswith("#"):
            inside = ln.strip() == "#marks"
        elif inside and (m := re.fullmatch(r"/proc/(\d{1,9})/environ:LAB_MARK=(" + WORDS + ")", ln.strip())):
            got.setdefault(m.group(2), set()).add(m.group(1))
    return got


def mark(h, m, out="", p=None, launches=None, old=None):
    if launches is None:
        launches = own(m, old=(old := []))
    launches = list(launches)
    have = {k for k, _, _ in launches}   # the rest left the record (a relaunch, the 14 days, recorded as ended): followed while their job runs
    launches += [(k, v[0], v[1]) for k, v in ((p or {}).get("lab") or {}).items() if not k.startswith("mark:") and k not in have | ANNOUNCED]
    tag = lambda k: ["dropped"] * (k not in have)   # noqa: E731
    # older than DAYS and followed by no check (never seen, or its state was lost): the Lab stops following it without having seen
    # its job end, so that end is told as not known, once (not before the machine's first answer, which tells nothing)
    stale = {k: [n, j, m["label"], {UNKNOWN: 1}, []] for k, n, j in old or [] if "lab" in (p or {}) and k not in p["lab"]}
    if m["kind"] == "box":
        h["lab"] = {k: [n, j, m["label"]] + tag(k) for k, n, j in launches if j in h.get("pids", [])}
        marks = box_marks(out)
        h["marks"] = sorted(marks)
        held = HELD.setdefault(m["name"], set())
        held &= set(h.get("pids", []))   # a process that has gone is not held: its id may be given to another
        held.update(p for pids in marks.values() if pids & (held | {j for _, _, j in launches}) for p in pids)
        h["lab"].update({"mark:" + w: [w, "", m["label"]] for w, pids in marks.items() if not pids & held})
        # every process of the owner is listed (never none: the answer's own shell), so a missing id is an end, also of one never seen running
        # ponytail: a reused id only delays the end; start times in #pids would tell them apart
        if h.get("pids"):
            h["ends"] = {k: {} for k, _, j in launches if k in have and j not in h["pids"]}
        h["acct"] = stale
        h.setdefault("ends", {}).update({k: v[3] for k, v in stale.items()})
        return
    by_base = {base(j): n for k, n, j in launches if base(j) and k in have}
    for j in h["jobs"] + h["done"]:
        if base(j["id"]) in by_base:
            j["lab"] = by_base[base(j["id"])]
        elif marked(j["name"]) and base(j["id"]) not in {base(x) for _, _, x in launches}:   # a dropped launch is followed as itself
            j["lab"] = "mark:" + marked(j["name"])
    rows = {}
    follow = h.pop("follow", [])
    confirmed = {x["id"]: x["state"] for x in follow}
    unread = h.pop("unread", set())
    for x in follow + h["done"]:   # when the answers disagree, a nonterminal state wins
        if jobs.is_cleanup(x["name"]):
            x["flags"] = []
            unread.add(base(x["id"]))
        # A partial array or conflicting terminal states cannot prove completion after a restart.
        if confirmed.get(x["id"]) != x["state"]:
            unread.add(base(x["id"]))
        if x["id"] not in rows or x["state"] not in TERMINAL:
            rows[x["id"]] = x
    rows = list(rows.values())
    answered = h.pop("answered", False)
    running = {base(j["id"]) for j in h["jobs"]}
    # an incomplete queue answer is no end: a job is over when the queue does not have it and its accounting has it only in ended states
    live = h["jobs"] + [j for j in rows if j["state"] not in TERMINAL]
    running |= {base(j["id"]) for j in live}
    # nor is an accounting with a row that could not be read, which may be a task that failed: any job's when the row's id is lost
    running |= {base(j) for _, _, j in launches} if "" in unread else unread
    # Both queries can omit an earlier task. A later subset cannot establish the array's end.
    arrays = collections.defaultdict(set)
    for x in rows + h["jobs"]:
        if match := re.fullmatch(r"([0-9]+)_([0-9]{1,10})", x["id"]):
            arrays[match[1]].add(int(match[2]))
    accounted = {base(x["id"]) for x in rows}
    for k, _, j in launches:
        job = base(j)
        tasks = arrays[job].union((p or {}).get("array_tasks", {}).get(k, []))
        if tasks:
            if job in accounted and any(f"{job}_{task}" not in confirmed for task in tasks):
                running.add(job)
            if job in running or job not in accounted or not answered:
                h.setdefault("array_tasks", {})[k] = sorted(tasks)
    h["lab"] = {k: [n, j, m["label"]] + tag(k) for k, n, j in launches if base(j) in running}
    never = {base(j["id"]) for j in h["jobs"] if j["state"] == "pending" and NEVER in j["where"]}
    h["never"] = [k for k, _, j in launches if k in have and base(j) in never]
    h["marks"] = sorted({marked(j["name"]) for j in live} - {None})
    h["lab"].update({j["lab"]: [j["lab"][5:], "", m["label"]] for j in live if str(j.get("lab")).startswith("mark:")})
    if not h.get("queue_complete"):   # marks have no accounting query of their own; a partial queue cannot prove they ended
        for k, v in ((p or {}).get("lab") or {}).items():
            if k.startswith("mark:"):
                h["lab"].setdefault(k, v)
    live_ids = {j["id"] for j in live}   # a requeued task may still have an older terminal row
    h["done"] = [j for j in h["done"] if j["state"] in TERMINAL and j["id"] not in live_ids]
    h["acct"] = {}
    for k, n, j in launches:
        done = [x for x in rows if base(x["id"]) == base(j)]
        if base(j) in running:
            continue
        # an end only by an answer of both the queue and the followed jobs' accounting: today's rows alone miss a task that failed on an earlier day
        if done and answered:
            # Only today's query includes job steps. Allocation-only accounting can report zero CPU usage.
            flags = dict.fromkeys(f for x in h["done"] if base(x["id"]) == base(j) for f in x.get("flags") or [])
            h["acct"][k] = [n, j, m["label"], dict(collections.Counter(x["state"] for x in done)), list(flags)] + tag(k)
        else:   # neither the queue nor the accounting has it: once more, then its end is told as not known (current or left the record)
            seen = ((p or {}).get("lab") or {}).get(k, [])[3:]
            missing = seen == tag(k) + ["missing"]
            if not answered:   # An incomplete check cannot count as a miss or erase a previous one.
                h["lab"][k] = [n, j, m["label"]] + (seen if missing and not done else tag(k))
            elif missing:
                h["acct"][k] = [n, j, m["label"], {UNKNOWN: 1}, []] + tag(k)
            else:   # a relaunch after a check that missed it starts its count anew, as dropped
                h["lab"][k] = [n, j, m["label"]] + tag(k) + ["missing"]
    h["acct"].update(stale)
    h["ends"] = {k: v[3] for k, v in h["acct"].items()}
    # machine.py needs every task of a job, including the ones that ended on earlier days.
    h["job_states"] = {x["id"]: x["state"] for x in rows}
    h["done"] = h["done"][:14]


def so_far(k, name):
    """" (1 of its 3 jobs so far)" for the job of the key k, when its launch has several; ANNOUNCED holds k already."""
    ln = (experiment.load().get(name) or {}).get("launch") or {}
    ids, key = experiment.job_ids(ln), lambda j: f"{name}|{ln.get('t')}|{j}"
    if len(ids) < 2 or k not in map(key, ids):   # a launch that is no longer current is not counted
        return ""
    n = sum(j in (ln.get("jobs_ended") or {}) or key(j) in ANNOUNCED for j in ids)
    more = n < len(ids) or ln.get("by") == "lab" and not ln.get("exit_t")   # a start command of the Lab that still runs may submit more
    return f" ({n} of its {len(ids)} jobs so far)" if more else f" (the last of its {n} jobs)"


def ended(p, c, h):
    out = []   # of a job id only its digits are said: agents can write the files it comes from
    marks = sorted(k for k in p.get("lab") or {} if k.startswith("mark:") and k not in c.get("lab", {}) and k[5:] not in h.get("marks", []))
    # on a cluster by the accounting, not by a change of the queue: a check missed or misread hides no end and makes none; on a box only a launch too old to follow
    for k, (name, job, label, st, flags, *dropped) in (h.get("acct") or {}).items():
        if k in ANNOUNCED:   # its run's end was not recorded then: tried again (h["ends"]), not told again
            continue
        ANNOUNCED.add(k)
        t = "The job" + (" " + base(job)).rstrip() + f" of the experiment {name} on {label} has ended" + (" (no longer its current launch)" if dropped else so_far(k, name)) + ": " + ", ".join(s if n == 1 else f"{n} {s}" for s, n in st.items())
        out.append((k, t + "." + (" It asked for more than it used (" + "; ".join(flags) + "). The Vaultwarden has the details." if flags else "")))
    if h.get("kind") != "slurm":
        for k, (name, job, label, *dropped) in (p.get("lab") or {}).items():
            if k in c.get("lab", {}) or k.startswith("mark:") or job in h.get("pids", []) or k in ANNOUNCED:
                continue   # left the record (a relaunch, the 14 days, recorded as ended), not the machine; or told already
            ANNOUNCED.add(k)
            out.append((k, "The job" + (" " + base(job)).rstrip() + f" of the experiment {name} on {label} has ended" + (" (no longer its current launch)." if dropped else so_far(k, name) + ".")))
    # ponytail: at most MAX_MARKS sentences per machine and check, the rest counted; a mark's words, not its runs, are told apart
    for k in marks[:MAX_MARKS]:
        word, _, label = p["lab"][k]
        t = f"The Lab's job {word} on {label} has ended"
        done = [j for j in h.get("done", []) if j.get("lab") == k]
        ok = sum(j["state"] == "completed" for j in done)
        t += (": " + ", ".join(x for x in (f"{ok} completed" if ok else "", f"{len(done) - ok} did not" if len(done) > ok else "") if x)) if done else ""
        flags = list(dict.fromkeys(f for j in done for f in j.get("flags") or []))
        out.append((None, t + "." + (" It asked for more than it used (" + "; ".join(flags) + "). The Vaultwarden has the details." if flags else "")))
    if len(marks) > MAX_MARKS:
        out.append((None, f"{len(marks) - MAX_MARKS} more of the Lab's jobs on {p['lab'][marks[0]][2]} have ended."))
    return out


HEADER = re.compile(r"^# \d{4}-\d\d-\d\d \d\d:\d\d:\d\d the Lab starts.*$", re.M)   # written by lab_launch (app/server.py)
JOB = re.compile(r"Submitted batch job (\d{1,20})(?: on cluster [\w.-]{1,40})?|[\w.-]{1,20}: job (\d{1,20})(?:\s.*)?|job (\d{1,20})|(\d{1,20})")


def launch_output(text, *, fallback=""):
    """Only output after the last launch marker. A bounded tail may omit the marker."""
    start = None
    for header in HEADER.finditer(text):
        start = header.end() + 1
    return text[start:] if start is not None else fallback


def quota_hint(output):
    """Only explicit filesystem errors warrant a quota warning, never a generic Slurm failure."""
    if re.search(r"\b(?:EDQUOT|disk quota exceeded)\b", output, re.I):
        return " The launch log reports a disk quota error. Check space and file limits on the affected filesystem before retrying."
    return ""


def job_in_log(text, bare=True):
    """Among the first 20 non-empty lines after the last header, the id of every submit line ("Submitted batch job N", "job N",
    "<tool>: job N ..."), each once, else of the first that is only a number (not with bare=False): what `sbatch`, `rci submit` and
    `nohup ... & echo $!` print."""
    # ponytail: an agent may append to the run log, so a foreign id printed before the command ends is taken, and a loop's submits after
    # the 20 lines are not; a submit record from rci would replace this parse
    lines = [x.strip() for x in launch_output(text).splitlines() if x.strip()][:20]
    found = [m for m in map(JOB.fullmatch, lines) if m]
    ids = [next(g for g in m.groups() if g) for m in found if not m.group(0).isdigit()]
    return list(dict.fromkeys(ids)) or [m.group(0) for m in found if bare][:1]


SUBMITTED = re.compile(r"^\s*(?:Submitted batch job|(?:rci|srun|salloc): job) \d", re.M)


def unbound(ln, text):
    """The log of a start command shows that it submitted a job to Slurm, and nothing told so at its launch: recorded as the others are."""
    record = ln.get("record") or {}
    if SUBMITTED.search(launch_output(text)) and not (record.get("approved_tree") or record.get("tree_unbound")):
        ln["record"] = dict(record, tree_unbound="its start command submitted a job to Slurm by itself")


def add(ln, ids, machines):
    if named(ln, machines):   # kept with the job, or before one is known: the machine may be taken out of lab.json before the next look
        ln["followed"] = True
    if ln.get("by") != "lab" or ln.get("job") and not ln.get("jobs"):   # an id given with the launch, or recorded before there was a list, stays the only one
        return
    new = [i for i in ids if i not in (ln.get("jobs") or [])]
    if new:
        ln["jobs"] = (ln.get("jobs") or []) + new
        ln["job"] = ln["jobs"][0]
        for k in ("job_ended", "job_states"):   # those known before had all ended: the run waits for the new ones too
            ln.pop(k, None)


def load(machines, raw):
    """The file is written by agents too: one of a wrong shape gives nothing, and nothing of it is said but a launch key's
    name or a mark's words, with lab.json's label. raw: its bytes, read so that a pipe put there is not waited on (None when not a file)."""
    labels, prev = {m["name"]: m["label"] for m in machines}, {}
    try:
        d = json.loads(raw)   # at most 1 MiB is read: a longer file is cut, so refused; nested too deep, it raises RecursionError
        for k in d.get("announced") or []:
            if (x := KEY.fullmatch(k)) and x.group(1) and time.time() - float(x.group(2)) < DAYS * 86400:
                ANNOUNCED.add(k)
        for name, pids in (d.get("held") or {}).items():
            if name in labels and isinstance(pids, list):
                HELD.setdefault(name, set()).update(p for p in pids if isinstance(p, str) and re.fullmatch(r"\d{1,9}", p))
        for name, s in (d.get("prev") or {}).items():
            if name in labels and isinstance(s, dict) and isinstance(s.get("ok"), bool):
                prev[name] = dict(ok=s["ok"])
                if isinstance(s.get("lab"), dict):   # without it, the next answer is the machine's first
                    prev[name]["lab"] = {k: [x.group(4), "", labels[name]] if x.group(4) else [x.group(1), x.group(3), labels[name]] + v[3:]
                                         for k, v in s["lab"].items() if (x := KEY.fullmatch(k)) and isinstance(v, list) and v[3:] in ([], ["missing"], ["dropped"], ["dropped", "missing"])}
                    if isinstance(s.get("array_tasks"), dict):
                        prev[name]["array_tasks"] = {k: [i for i in ids if type(i) is int and 0 <= i < 10**10]
                                                     for k, ids in s["array_tasks"].items() if k in prev[name]["lab"] and isinstance(ids, list)}
    except Exception:  # noqa: BLE001
        return {}
    return prev


def save(prev):
    cast.write_atomic(FILE, json.dumps(dict(prev=prev, announced=sorted(ANNOUNCED), held={m: sorted(p) for m, p in HELD.items()})))
