"""Daily USD budget tracking and hard-stop status from character run logs.

Reads JSONL logs under <state_dir>/log/*.jsonl and sums today's logged
`cost_usd` (or legacy `cost`) values across all characters.
"""
import json
import math
import os
import stat
import time

WARN_RATIO = 0.8
STOP_RATIO = 1.0


def _day_str(today=None):
    if today is None:
        return time.strftime("%Y-%m-%d")
    if hasattr(today, "strftime"):
        return today.strftime("%Y-%m-%d")
    return str(today)


def _finite_number(val):
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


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
        return float(val)
    return 0.0


def today_cost(state_dir, today=None):
    """Sum today's logged cost_usd (or cost) across all character logs in <state_dir>/log/."""
    day = _day_str(today)
    log_dir = os.path.join(state_dir, "log")
    if not os.path.isdir(log_dir):
        return 0.0
    total = 0.0
    try:
        names = sorted(os.listdir(log_dir))
    except OSError:
        return 0.0
    for name in names:
        if not name.endswith(".jsonl"):
            continue
        path = os.path.join(log_dir, name)
        try:
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode):
                continue
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(rec, dict):
                        continue
                    if _record_day(rec) == day:
                        total += _record_cost(rec)
        except OSError:
            continue
    return round(total, 6)


def status(cfg, state_dir, today=None):
    """Return daily budget status: {limit, spent, ratio, warn, reached}."""
    raw_limit = (cfg or {}).get("daily_budget")
    limit = float(raw_limit) if _finite_number(raw_limit) and raw_limit > 0 else None
    spent = today_cost(state_dir, today=today)
    if limit is None:
        return dict(limit=None, spent=spent, ratio=None, warn=False, reached=False)
    ratio = spent / limit
    return dict(
        limit=limit,
        spent=spent,
        ratio=round(ratio, 6),
        warn=ratio >= WARN_RATIO,
        reached=ratio >= STOP_RATIO,
    )
