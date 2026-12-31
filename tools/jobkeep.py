"""The entry of a job as it stood when it ended, kept beside its report: the queue (tools/rules.py) drops old entries.

    keep(item)    write the ended entry to <Lab>/state/jobs/<id>.json
    load(jid)     read it back, or None
"""
from contextlib import ExitStack
import json
import os
import re
import stat

import cast
from project import LAB, STATE

DIR = os.path.join(STATE, "jobs")


def keep(item):
    if item and re.fullmatch(r"j[0-9a-f]{7}", str(item.get("id"))):   # the id becomes part of a path
        cast.write_atomic(os.path.join(DIR, item["id"] + ".json"), json.dumps(item, indent=1, ensure_ascii=False) + "\n")


def read_kept(path, *, errors="replace"):
    """Read an archive, report or stream through the same checked descriptors, without following links."""
    if os.path.dirname(path) != DIR:
        raise OSError("not a file of the jobs folder")
    with ExitStack() as stack:
        parent = None
        for part in (LAB, "state", "jobs"):
            parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open(os.path.basename(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, encoding="utf-8", errors=errors) as f:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise OSError("not a regular file of the jobs folder")
            return f.read()


def load(jid):
    if not re.fullmatch(r"j[0-9a-f]{7}", str(jid)):   # the id comes from the command line and becomes part of a path
        return None
    try:
        d = json.loads(read_kept(os.path.join(DIR, jid + ".json"), errors="strict"))
        return d if isinstance(d, dict) and d.get("id") == jid else None   # written by agents: a record of another job is not this one
    except (OSError, ValueError, RecursionError):
        return None
