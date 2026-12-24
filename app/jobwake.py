"""A job's report on its way to the Archmage: the field wake of a job's entry in state/rules.json (tools/send.py).

    None        the job has not ended
    "pending"   it ended, and its report waits for a turn of the Archmage
    "telling"   a turn carrying its report was started and has not ended yet
    "told"      that turn was recorded (told_t: when)

    take(ids)   the ids the turn being started carries
    settle(ok)  that turn ended: its ids become "told" when it was recorded, else "pending" again
    due()       the entries to deliver now; asked only when no turn is running

A report set back to "pending" would be sent again within seconds by the rules loop, and a turn that fails every
time (no login, a usage limit) would be started over and over. So after a failed delivery no "pending" report is
picked up until a turn of the Archmage has ended well or the server has started again (the hold, in memory).
A "telling" entry found at the first look after the server started was left behind by a server that stopped: it is
set back to "pending" and sent again. One written later by something else is never sent: only this server's own
"telling" entries (HELD) are settled.
An outcome whose queue write failed is kept (OWED) and written at the next look or the next end of a turn. The ids a
turn delivered are saved with its answer in the Archmage's own record, so the first look after a server stopped in
between sets those to "told" (told: the ids found there) and only the others to "pending".
"""
import time

import rules
import send

HELD = set()     # the ids the running turn carries
HOLD = [False]   # a delivery failed: "pending" reports wait for a turn that ends well
FIRST = [True]   # no look yet since the server started
OWED = []        # (ids, ok, when) of ended turns whose outcome is not yet written to the queue


def take(ids):
    HELD.clear(); HELD.update(ids)


def settle(ok):
    """The turn ended; ok: it was recorded (a turn the owner stopped counts: he saw it). Only its own ids change."""
    ids = set(HELD); HELD.clear()
    if ok or ids:   # a failed turn that carried no report leaves the hold as it is
        HOLD[0] = not ok
    if ids:
        OWED.append((ids, ok, time.time()))
    try:
        write()
    except Exception as e:  # noqa: BLE001  kept in OWED: the next look or the next turn writes it
        print(f"jobwake: settle: {e!r}", flush=True)


def write():
    done = list(OWED)
    if done:
        rules.change(lambda items: [i.update(wake="told", told_t=now) if ok else i.update(wake="pending") for ids, ok, now in done for i in items if isinstance(i.get("id"), str) and i["id"] in ids and i.get("wake") == "telling"])   # the queue is written by agents: an id may be a list
    for o in done:
        if o in OWED:
            OWED.remove(o)


def due(told=()):
    """told: the ids the saved answers of the Archmage say they delivered (read only for the first look).
    An entry whose id is not one the Lab gives is never delivered: its id names the report file that is read."""
    try:
        write()
        if FIRST[0]:   # no turn of this server runs yet, so each "telling" entry is one a stopped server left behind
            now = time.time()
            rules.change(lambda items: [i.update(wake="told", told_t=now) if i.get("id") in told else i.update(wake="pending") for i in items if i.get("kind") == "job" and isinstance(i.get("id"), str) and i.get("wake") == "telling"])
            FIRST[0] = False   # after the write: a look that could not write the queue is made again
        return [i for i in send.jobs() if isinstance(i.get("id"), str) and rules.ID.fullmatch(i["id"]) and i.get("wake") == "pending" and not HOLD[0]]
    except Exception as e:  # noqa: BLE001  the queue cannot be read or written: nothing is sent now, the next pass tries again
        print(f"jobwake: due: {e!r}", flush=True)
        return []
