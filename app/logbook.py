"""The log of the runs (state/log/<who>.jsonl) is written by the server alone; a tool an agent runs asks it here (/api/log).

    give(rid, kind, who, **known)  the variables a run is started with, by which its tools are known: a secret of this run
    drop(rid)                      the run is over: its secret counts no more
    caller(key)                    the run a request comes from ({id, kind, who, ...}), or None
    plays(me, who)                 does the character `who` work in that run now
    post(q, key)                   one request of work.py, library.py, commit.py or ownernote.py (tools/runlog.py sends it)

Who asks is told by the secret, never by what the request says of itself. The owner's folder (guard_home) keeps its
hash, so that a rule run or a job that outlives the server is still known to the next one, and reading it gives nobody the
secret. A rule run and a job are one character. In a turn of a chat the helpers share the turn's environment: there a
ruling is taken for the character itself, or for one whose helper the events of the turn show at work now.
"""
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time
from contextlib import nullcontext

STATUS = ("running", "done", "failed", "waiting")
TEXTS = ("name", "asked", "status", "result", "link", "model", "sent_by", "because", "page", "ruling", "reason", "task")
NUMBERS = ("started", "tokens_in", "tokens_out", "tokens_total", "cost_usd", "saving_min")
LISTS = ("blocking", "to_fix")
RULES = ("ruling", "reason", "blocking", "to_fix", "owner_note", "saving_min")   # a ruling and what goes with it: only from a run the Lab knows


# Only a ruling seen here can supply text to a new Hand. Log files can be edited after the review.
JUDGE_POINTS = {}
BUILDER_POINTS = {}


def builder_mark(rid, finding):
    return hashlib.sha256(json.dumps([rid, finding], sort_keys=True).encode()).hexdigest()


def builder_verified(rid, finding):
    """Only original findings of a proposal review seen by this server can supply a discussion."""
    n = finding.get("n") if isinstance(finding, dict) else None
    if not isinstance(rid, str) or type(n) is not int:
        return False
    mark = BUILDER_POINTS.get(rid, {}).get(n)
    return bool(mark and mark == builder_mark(rid, finding))


def builder_finding(key, rid, f):
    import server
    import standing
    fields = {"title": 200, "where": 300, "what": 2000, "fix": 2000}
    if (not isinstance(f, dict) or set(f) != {*fields, "results", "copies", "size"}
            or not isinstance(f["size"], str) or f["size"] not in server.commitlib.SIZES
            or not all(type(f[k]) is bool for k in ("results", "copies"))
            or any(not isinstance(f[k], str) or not f[k].strip() or len(f[k]) > n or standing.hidden(f[k]) or re.search(r"[\r\f\ud800-\udfff]", f[k])
                   for k, n in fields.items() if k != "fix" or f[k] is not None)):
        return dict(error="Invalid Builder finding.")
    with REVIEW_LOCK:
        me = caller(key)
        if not me or me["kind"] != "rule" or me["who"] != "maintainability" or me["id"] != rid or me.get("rule_run") != rid:
            return dict(error="Only the running Builder can record a finding for this review.")
        row = server.commitlib.store_finding(rid, f)
        if me.get("because") == server.commitlib.RULE_COMMIT:
            BUILDER_POINTS.setdefault(rid, {})[row["n"]] = builder_mark(rid, row)
            if len(BUILDER_POINTS) > 40:   # same retention as builder.json
                BUILDER_POINTS.pop(next(iter(BUILDER_POINTS)))
        return dict(ok=True, n=row["n"])


def judge_mark(row):
    fields = ("who", "page", "run", "via", "rule_run", "status", "ended", "bars_hash", "setup_hash", "ruling", "blocking")
    return hashlib.sha256(json.dumps([row.get(k) for k in fields]).encode()).hexdigest()


def path(rid):
    import server
    if not server.rules.ID.fullmatch(str(rid)):   # it names a file
        raise ValueError("not an id of a run of the Lab")
    return os.path.join(server.guard_home(), f"caller_{rid}.json")


def give(rid, kind, who, **known):
    import server
    f, s = path(rid), secrets.token_urlsafe(24)
    drop(rid)
    BUILDER_POINTS.pop(rid, None)
    with os.fdopen(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as fh:
        json.dump(dict(known, kind=kind, who=who, t=time.time(), mark=hashlib.sha256(s.encode()).hexdigest()), fh)
    port = server.SERVER["port"]   # from here, not from state/server.json, which an agent can write: the secret goes to this Lab only
    return dict(LAB_CALLER=f"{rid}.{s}", **(dict(LAB_PORT=str(port)) if port else {}))


REVIEW_LOCK = threading.Lock()


def drop(rid):
    with REVIEW_LOCK:
        if os.path.lexists(path(rid)):
            os.remove(path(rid))


def chat(me):   # the dict the turn goes in, while it goes
    import server
    run = server.ARCH_RUN if me["kind"] == "turn" else server.ADV_RUNS.get(me.get("thread")) or {}
    return run if run.get("turn") == me["id"] else None


def caller(key):
    rid, _, s = str(key or "").partition(".")
    try:
        with open(path(rid), encoding="utf-8") as f:
            me = dict(json.load(f), id=rid)
    except (OSError, ValueError):
        return None
    if not hmac.compare_digest(hashlib.sha256(s.encode("utf-8", "replace")).hexdigest(), me["mark"]):
        return None
    return me if me["kind"] in ("rule", "job") or chat(me) is not None else None


def plays(me, who):
    if not me or me["who"] == who:
        return bool(me)
    # ponytail: another helper of the same turn may speak for the one at work; a session of its own for each reviewer would tell them apart
    return me["kind"] in ("turn", "thread") and any(r.get("k") == "sent" and r.get("who") == who and r.get("status") == "running" for r in (chat(me) or {}).get("trace") or [])


def problem(r):
    """What is wrong with the shape of a row, or None."""
    import server
    X, note = server.experiment, r.get("owner_note")
    text = lambda v, n=100000: isinstance(v, str) and len(v) <= n and "\0" not in v  # noqa: E731
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1e12 and math.isfinite(v)  # noqa: E731
    if (set(r) - {"run", "who", "owner_note", *TEXTS, *NUMBERS, *LISTS} or not text(r.get("run")) or not re.fullmatch(r"[0-9a-f]{12}", r["run"]) or r.get("who") not in server.castlib.registry()
            or not text(r.get("name")) or not r["name"].strip() or r.get("status") not in STATUS or not num(r.get("started"))
            or not all(text(r[k]) for k in TEXTS if k in r) or not all(num(r[k]) for k in NUMBERS if k in r)
            or not all(isinstance(r[k], list) and len(r[k]) <= 100 and all(text(x) and x.strip() for x in r[k]) for k in LISTS if k in r)
            or r.get("sent_by") not in (None, *server.castlib.SENT_BY)):
        return "the request is not one that work.py sends"
    ruling = r.get("ruling")
    if ruling not in (None, *X.RULINGS) or ruling in X.BEFORE and r["who"] != "referee":
        return f"{r['who']} does not rule {ruling!r}"
    if (r.get("blocking") or r.get("to_fix")) and ruling not in X.BEFORE or ruling in X.BEFORE and (ruling == "not yet") != bool(r.get("blocking")):
        return "\"not yet\" needs a blocking point, \"may launch\" takes none, and no other ruling has points"
    if note is not None:
        import ownernote
        try:
            bad = ownernote.problems(note) or set(note) - {*ownernote.FIELDS, "flag"}
        except TypeError:
            bad = True
        if bad:
            return "the note for the owner is not kept"
    return None


def origin(me, who):
    import server
    if not me:
        return dict(via="unvouched")
    you = who and me.get("summon") == who
    return {k: v for k, v in dict(via=f"{me['kind']}:{me['id']}", sent_by="you" if you else me.get("sent_by") if me.get("sent_by") in server.castlib.SENT_BY else None,
                                 because="asked for from its page" if you else me.get("because"), turn=me.get("turn"), rule_run=me.get("rule_run"),
                                 job=me["id"] if me["kind"] == "job" else None).items() if v}


def outside_path(page, who, before):
    import cast
    key = hashlib.sha256(json.dumps([page, who, before]).encode()).hexdigest()
    return os.path.join(cast.LOG_DIR, "outside", key + ".txt")


def outside_text(page, who, before):
    """Only the review cell reads this text. It never becomes a ruling in a character's log."""
    import server
    path = outside_path(page, who, before)
    raw = server.read_inside(path, server.STATE, 8192)   # 2048 characters, up to four bytes each
    return raw.decode("utf-8", "replace")[:2048] if raw else ""


def counts_as_review(me, mine, ruling):
    return mine and (ruling != "may launch" or me["kind"] in ("rule", "job"))


def post(q, key):
    import server
    S, X = server.castlib, server.experiment
    state = q.get("state")
    if not isinstance(state, str) or "\0" in state or os.path.realpath(state) != os.path.realpath(server.STATE):   # a stale port of one project may now be another project's Lab
        return dict(error="the Lab that answered is the Lab of another project.")
    if "builder_finding" in q:
        return builder_finding(key, q.get("rule_run"), q["builder_finding"])
    me = caller(key)
    if "register_job" in q:
        import jobwake
        return jobwake.register(me, q["register_job"])
    if "machine" in q:
        if not me:
            return dict(error="Only a running Lab agent can read machine state.")
        return server.machine_read(q, key)
    if "score" in q:
        import owner
        return owner.score_report(me, q)
    known = origin(me, q["row"].get("who") if isinstance(q.get("row"), dict) else None)
    via = known["via"]
    if "level" in q:   # ownernote.py level: the point of a note is settled or open again
        import ownernote
        run, level, todo = q.get("run"), q["level"], q.get("todo")
        if not isinstance(run, str) or level not in list(ownernote.LEVELS) or not isinstance(todo, (str, type(None))):
            return dict(error="the request is not one that ownernote.py sends.")
        if not me and level != "result":   # to reopen a point asks nothing; to settle one does
            return dict(error="a point is settled only by a run that the Lab started and that is still going. Ask for it in the Archmage's chat.")
        try:
            where, note = ownernote.set_level(run, level, todo, by=via)
        except SystemExit as e:   # its refusal, in words
            return dict(error=str(e))
        return dict(ok=True, where=where, note=note)
    r = {k: v for k, v in q["row"].items() if v is not None} if isinstance(q.get("row"), dict) else {}
    bad = problem(r)
    if bad:
        return dict(error=bad + ".")
    who, now, mine = r["who"], time.time(), plays(me, r["who"])
    if r.get("ruling") and not counts_as_review(me, mine, r["ruling"]):
        if mine:
            return dict(error='"may launch" is taken only from the Judge in a run of his own: the Lab’s rule before a launch, or a job (`send.py hand ... --as referee`).')
        # A terminal or a Hand can leave text, never a structured ruling.
        if (not key or me and me["kind"] == "job" and me["who"] == "worker") and r["status"] == "done" and S.registry()[who].get("kind") == "reviewer":
            old = next((x for x in S.log_read(who) if x.get("run") == r["run"]), None)
            page = r.get("page") or (old or {}).get("page")
            if old and (old.get("via") != via or old.get("ended") or old.get("ruling") or old.get("page") not in (None, page)):
                return dict(error="That entry belongs to a different review.")
            if X.name_of(page) and X.page_text(page) is not None:
                words = r["ruling"] + " · " + (r.get("reason") or (r.get("owner_note") or {}).get("verdict") or r["name"])
                S.write_atomic(outside_path(page, who, r["ruling"] in X.BEFORE), words[:2048])
                if old:
                    S.log_change(who, r["run"], lambda x: dict(x, ended=now, status="done", outside=True) if x == old else x)
                return dict(outside=True)
    if not mine and any(k in r for k in RULES):
        return dict(error=f"the Lab knows no run of {who} that is going and that this comes from, so it takes no ruling, reason or note for the owner from it. "
                          "A reviewer's ruling counts when the Lab started the reviewer: by a rule, or from the Archmage's chat.")
    # a ruling is no older than the run that gives it: work.json, from which the start comes, is any agent's to write
    r.update(via=via, started=min(max(r["started"], me["t"]) if r.get("ruling") else r["started"], now), ended=now if r["status"] in ("done", "failed") else None)   # the end by the server's clock
    if mine:   # who started it, as the Lab knows it; "you": the owner asked for this character from its page
        r.update(known)

    def fits(old):
        """Why the row that is there may not be changed by this caller, or None."""
        if old.get("ended"):
            return "that run has ended, and its row stays as it is"
        was = str(old.get("via"))
        close_worker = me and r["ended"] and S.registry()[who].get("kind") == "worker" and not old.get("ruling") and not any(k in r for k in RULES)
        if was not in (via, "unvouched") and not close_worker:
            return "that run was opened by another"
        if old.get("page") and r.get("page") and old["page"] != r["page"]:
            return f"that run was opened for the page {old['page']}, not {r['page']}"
        return None

    no, recorded = [], []

    def change(old):
        why = fits(old) if old else None
        if why:
            no.append(why)
            return old
        old = old if not r.get("ruling") or old and old.get("via") == via else None   # a ruling takes nothing over from a row another run wrote
        page = r.get("page") or (old or {}).get("page")
        update = dict(r, **(X.marks_of(page) if r.get("ruling") and X.name_of(page) else {}))
        if old and r["ended"] and old.get("via") != via and S.registry()[who].get("kind") == "worker":
            # A different run can report the outcome. History and its steps still belong to the run that started the work.
            for field in ("via", "turn", "job", "rule_run", "sent_by", "because", "started", "name", "task", "asked"):
                update.pop(field, None)
        row = S.log_merge(old, update)
        recorded.append(row)
        return row
    # Revocation must also stop a report that passed authentication just before drop().
    review = me and me["kind"] == "rule" and any(k in r for k in RULES)
    with REVIEW_LOCK if review else nullcontext():
        if review and not caller(key):
            return dict(error="The Lab no longer accepts a review from this run.")
        S.log_change(who, r["run"], change, add=True)
        if no:
            return dict(error=no[0] + ". Start a new entry.")
        if who == "referee" and recorded and r.get("ruling") in X.BEFORE:
            import seal
            row = recorded[0]
            if me["kind"] in ("rule", "job") and X.name_of(row.get("page")):
                JUDGE_POINTS[row["page"]] = judge_mark(row)
            c = seal.CLICKS.get(X.name_of(row.get("page")))
            if c and me["kind"] in ("rule", "job") and now >= c["t"]:
                c["ruling"] = seal.ruling(row)
    return dict(ok=True)
