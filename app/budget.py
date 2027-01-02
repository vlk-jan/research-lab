"""Daily USD budget tracking and hard-stop status from character run logs.

Reads JSONL logs under <state_dir>/log/*.jsonl and sums today's logged
`cost_usd` (or legacy `cost`) values across all characters. A log that cannot be
read or counted does not pass for zero spend: under a budget it stops automatic
work as the cap does, and the status says why in `problem`.
"""
import json
import os
import stat
import sys
import threading
import time
from decimal import Decimal

import usage_resume

WARN_RATIO = 0.8
STOP_RATIO = 1.0


def _day_str(today=None):
    if today is None:
        return time.strftime("%Y-%m-%d")
    if hasattr(today, "strftime"):
        return today.strftime("%Y-%m-%d")
    return str(today)


def _finite_number(val):
    return type(val) in (int, float) and abs(val) <= sys.float_info.max


def _record_day(rec):
    ts = rec.get("ended")
    if not _finite_number(ts):
        ts = rec.get("started")
    if not _finite_number(ts):
        return None
    try:
        return time.strftime("%Y-%m-%d", time.localtime(ts))
    except (OSError, OverflowError, ValueError):
        return None


def _record_cost(rec):
    val = rec.get("cost_usd")
    if val is None:
        val = rec.get("cost")
    if _finite_number(val) and val > 0:
        return Decimal(str(val))
    return Decimal(0)


def record_job(item, result, status, now, parent=None):
    """Keep a job's provider cost even if it did not write its own work log."""
    import cast
    cost = _record_cost(result)
    if not cost:
        return
    if parent and item.get("session") and parent.get("session") == item["session"]:
        previous = _record_cost(parent)
        if cost >= previous:
            cost -= previous
    who, jid = item["who"], item["id"]
    started = item.get("started") if _finite_number(item.get("started")) else now
    run = f"job-{jid}-{usage_resume.attempt(item)}"
    # A Hand may have already logged some or all of this attempt's cost.
    for row in cast.log_read(who):
        if not isinstance(row, dict) or row.get("job") != jid:
            continue
        if row.get("run") == run:
            return  # Replaying a close after midnight must not move yesterday's charge.
        if _finite_number(row.get("started")) and row["started"] >= started:
            cost -= _record_cost(row)
    if cost > 0:
        cast.log_put(cast.record(run=run, who=who, job=jid, name=item.get("name"), started=started, ended=now,
                                 status=status, model=result.get("model"), cost_usd=float(cost)))


_TOTALS = {}
_PENDING = {}
_PENDING_LOCK = threading.Lock()


def unlogged(state_dir, item, cost, now):
    """Keep enough information to reconcile a failed cost write, even if the log directory is broken."""
    import cast
    if not cost:
        return
    path = os.path.join(state_dir, "unlogged", cast.new_run() + ".json")
    row = dict(id=item["id"], who=item["who"], attempt=usage_resume.attempt(item), ended=now, cost_usd=cost)
    with _PENDING_LOCK:
        _PENDING[path] = json.dumps(row) + "\n"
    _cost_problem(state_dir)


def _cost_problem(state_dir):
    folder = os.path.join(state_dir, "unlogged")
    try:
        if os.path.islink(folder):
            raise OSError("the folder is a link")
        with _PENDING_LOCK:
            for path in list(_PENDING):
                if os.path.dirname(path) == folder:
                    import cast
                    cast.write_atomic(path, _PENDING[path])
                    del _PENDING[path]
        try:
            unresolved = os.listdir(folder)
        except FileNotFoundError:
            return None
        if unresolved:
            return "A cost was not logged. Reconcile the charges in state/unlogged with the run logs, then remove the resolved files."
    except (OSError, ValueError) as e:
        return f"Unresolved costs in state/unlogged could not be saved or checked ({e})."


def _log_total(f, name, day):
    total, problem = Decimal(0), None
    for n, line in enumerate(f, 1):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            rec = None
        if not isinstance(rec, dict):
            problem = problem or f"Line {n} of the cost log {name} cannot be read."
            continue
        on, val = _record_day(rec), rec.get("cost") if rec.get("cost_usd") is None else rec["cost_usd"]
        if on == day:
            total += _record_cost(rec)
        if on in (day, None) and val is not None and (on is None or not _finite_number(val) or val < 0):
            problem = problem or f"Line {n} of the cost log {name} has a cost or time that cannot be counted."
    return total, problem


def today_cost(state_dir, today=None, problems=None):
    """Sum today's logged cost_usd (or cost) across all character logs in <state_dir>/log/.
    problems: a list that takes a sentence for each thing that could not be counted."""
    day = _day_str(today)
    log_dir = os.path.join(state_dir, "log")
    problems = [] if problems is None else problems
    if problem := _cost_problem(state_dir):
        problems.append(problem)
    if not os.path.lexists(log_dir):
        return 0.0   # no run yet
    total = Decimal(0)
    try:
        if os.path.islink(log_dir):
            raise OSError("it is a link")
        names = sorted(os.listdir(log_dir))
    except OSError as e:
        problems.append(f"The cost logs cannot be read ({e.strerror or e}).")
        return 0.0
    for name in names:
        if not name.endswith(".jsonl"):
            continue
        path = os.path.join(log_dir, name)
        try:
            with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
                st = os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode):
                    raise OSError("it is not a regular file")
                key = (day, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                entry = _TOTALS.get(path)
                if not entry or entry[0] != key:
                    entry = (key, *_log_total(f, name, day))
                    if len(_TOTALS) >= 512:
                        _TOTALS.clear()
                    _TOTALS[path] = entry
                total += entry[1]
                if entry[2]:
                    problems.append(entry[2])
        except OSError as e:
            problems.append(f"The cost log {name} cannot be read ({e.strerror or e}).")
    return min(sys.float_info.max, float(total))


def status(cfg, state_dir, today=None):
    """Return daily budget status: {limit, spent, ratio, warn, reached}, and problem when spend under a limit cannot be counted."""
    raw_limit = (cfg or {}).get("daily_budget")
    limit = float(raw_limit) if _finite_number(raw_limit) and raw_limit > 0 else None
    problems = []
    spent = today_cost(state_dir, today=today, problems=problems)
    if limit is None:
        return dict(limit=None, spent=spent, ratio=None, warn=False, reached=False)
    ratio = min(sys.float_info.max, spent / limit)
    return dict(
        limit=limit,
        spent=spent,
        ratio=round(ratio, 6),
        warn=ratio >= WARN_RATIO or bool(problems),
        reached=ratio >= STOP_RATIO or bool(problems),
        **(dict(problem=problems[0]) if problems else {}),
    )
