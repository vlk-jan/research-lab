"""Daily USD budget tracking and hard-stop status from character run logs.

Reads JSONL logs under <state_dir>/log/*.jsonl and sums today's logged
`cost_usd` (or legacy `cost`) values across all characters.
"""
import json
import os
import stat
import sys
import time
from decimal import Decimal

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
    run = f"job-{jid}-{item.get('usage_resumes', 0)}"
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


def today_cost(state_dir, today=None):
    """Sum today's logged cost_usd (or cost) across all character logs in <state_dir>/log/."""
    day = _day_str(today)
    log_dir = os.path.join(state_dir, "log")
    if os.path.islink(log_dir) or not os.path.isdir(log_dir):
        return 0.0
    total = Decimal(0)
    try:
        names = sorted(os.listdir(log_dir))
    except OSError:
        return 0.0
    for name in names:
        if not name.endswith(".jsonl"):
            continue
        path = os.path.join(log_dir, name)
        try:
            with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    continue
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if not isinstance(rec, dict):
                        continue
                    if _record_day(rec) == day:
                        total += _record_cost(rec)
        except OSError:
            continue
    return min(sys.float_info.max, float(total))


def status(cfg, state_dir, today=None):
    """Return daily budget status: {limit, spent, ratio, warn, reached}."""
    raw_limit = (cfg or {}).get("daily_budget")
    limit = float(raw_limit) if _finite_number(raw_limit) and raw_limit > 0 else None
    spent = today_cost(state_dir, today=today)
    if limit is None:
        return dict(limit=None, spent=spent, ratio=None, warn=False, reached=False)
    ratio = min(sys.float_info.max, spent / limit)
    return dict(
        limit=limit,
        spent=spent,
        ratio=round(ratio, 6),
        warn=ratio >= WARN_RATIO,
        reached=ratio >= STOP_RATIO,
    )
