"""Remote reads belong to one owner-approved start, never to a path in project state."""
import os
import re

import experiment
import seal


def valid_folder(folder):
    return (isinstance(folder, str) and 2 <= len(folder) <= 1024 and folder.startswith("/")
            and all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}", part) for part in folder[1:].split("/")))


def _identity(m):
    return m["name"], m["kind"], tuple(m["ssh"])


def _target(rd):
    import server
    where = str((rd or {}).get("where") or "").lower()
    if not seal.KEY or where in ("", "local", "laptop") or not rd.get("argv") or rd.get("done"):
        return None
    matches = [m for m in server.machines_cfg() if where in (m["name"].lower(), m["label"].lower())]
    if len(matches) == 1 and matches[0]["ssh"]:
        return _identity(matches[0])


def destination(rd):
    target = _target(rd)
    return (target[2][0], seal.mark("remote-folder", target, rd)) if target else ("", "")


def approve(name, marks, rd, folder, mark):
    if folder == "":
        return experiment.approve(name, marks, seal.sign)
    if not valid_folder(folder):
        return "Give an absolute remote folder without hidden, empty or parent components."
    target = _target(rd)
    if not target or not marks.get("shown") or mark != seal.mark("remote-folder", target, rd):
        return "The remote machine or request changed. Reload the experiment and check it again."
    err = experiment.approve(name, marks, seal.sign)
    if not err:
        click = seal.CLICKS[name]
        if click["rd"] == rd:
            click["remote_pending"] = (target, folder)
    return err


def invalidate(name):
    """A forced or manually recorded launch supersedes even a grant for an older click."""
    click = seal.CLICKS.get(name, {})
    for key in ("remote", "remote_start", "remote_pending"):
        click.pop(key, None)


def _stamp(name):
    st = os.lstat(experiment.remote_marker(name))
    return st.st_dev, st.st_ino, st.st_ctime_ns


def recording(name, click):
    """Consume only on the first launch. Reusable start approvals never reuse a folder."""
    if not click:
        return None
    click.pop("remote", None)
    click.pop("remote_start", None)
    pending = click.pop("remote_pending", None)
    if pending and click["go"]:
        def capture(launch):
            if (launch["where"] == click["rd"]["where"] and launch["command"] == click["ap"]["cmd"]
                    and launch["setup_hash"] == click["ap"]["setup_hash"] and launch["bars_hash"] == click["ap"]["bars_hash"]):
                # The marker contains no authority. Recreating it cannot restore this in-memory identity.
                with open(experiment.remote_marker(name), "xb"):
                    pass
                click["remote_start"] = (*pending, _stamp(name), {k: launch[k] for k in ("t", "where", "by", "command", "bars_hash", "setup_hash", "cost_hash")})
        return capture


def bind(click, started, pid, began):
    """Only called after Popen succeeds. The on-disk timestamp alone is not authoritative."""
    grant = click.pop("remote_start", None)
    if grant and grant[3]["t"] == started:
        grant[3].update(pid=pid, pid_t=began)
        click["remote"] = grant


def lookup(name, machine, *, with_launch=False):
    click = seal.CLICKS.get(name) if seal.KEY and isinstance(name, str) else None
    grant = click and click.get("remote")
    if not grant:
        return None
    target, folder, stamp, expected = grant
    try:
        if _stamp(name) != stamp:
            return None
    except OSError:
        return None
    if target != _identity(machine) or target != _target(click["rd"]) or click.get("launched") != expected["t"]:
        return None
    rec = experiment.load().get(name) or {}
    if not isinstance(rec, dict) or not isinstance(rec.get("launch"), dict):
        return None
    launch = rec["launch"]
    if rec.get("withdrawn") or experiment.num(rec.get("approval_cut")) >= click["ap"]["t"]:
        return None
    if seal.approved(name, rec.get("approval")) and all(launch.get(k) == v for k, v in expected.items()):
        return (folder, expected["t"]) if with_launch else folder
