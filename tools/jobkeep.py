"""The entry of a job as it stood when it ended, kept beside its report: the queue (tools/rules.py) drops old entries.

    keep(item)    write the ended entry to <Lab>/state/jobs/<id>.json
    load(jid)     read it back, or None
"""
import json
import os
import re

import cast
from project import STATE

DIR = os.path.join(STATE, "jobs")


def keep(item):
    if item and re.fullmatch(r"j[0-9a-f]{7}", str(item.get("id"))):   # the id becomes part of a path
        cast.write_atomic(os.path.join(DIR, item["id"] + ".json"), json.dumps(item, indent=1, ensure_ascii=False) + "\n")


def load(jid):
    if not re.fullmatch(r"j[0-9a-f]{7}", str(jid)):   # the id comes from the command line and becomes part of a path
        return None
    try:
        d = json.load(open(os.path.join(DIR, jid + ".json"), encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("id") == jid else None   # written by agents: a record of another job is not this one
    except (OSError, ValueError):
        return None
