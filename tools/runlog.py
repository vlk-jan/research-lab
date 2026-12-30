"""What a tool has to say to the log of the runs, sent to the running Lab, which alone writes <Lab folder>/state/log/.

    send(machine=..., job=...) the last machine check for a running agent (machine.py)
    send(builder_finding=..., rule_run=...) a Builder finding (commit.py)
    send(row=...)              the row of a run (work.py, library.py found)
    send(run=..., level=...)   another level for the note of a run (ownernote.py level)

Ends the tool with a sentence when the Lab does not run or refuses. The run is known by LAB_CALLER, which the Lab gives to
each run it starts (app/logbook.py).
"""
import json
import os
import sys

import ask
import project


def send(**body):
    at = os.environ.get("LAB_PORT") if os.environ.get("LAB_CALLER") else None   # the Lab that gave the secret, wherever server.json points
    try:
        port = int(at or json.load(open(os.path.join(project.STATE, "server.json"), encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        raise ask.Offline(f"Not recorded: the Lab does not run, and only the running Lab writes the log of the runs. Start it with `{project.LABREL}/lab serve`.")
    d = ask.call("/api/log", dict(state=project.STATE, **body), headers={"X-Lab-Caller": os.environ.get("LAB_CALLER") or ""}, at=port)
    if d.get("error"):
        sys.exit("Not recorded: " + d["error"])
    return d
