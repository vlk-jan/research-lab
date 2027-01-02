"""Owner settings. Accept only changes to the fields the form shows, under both file locks."""
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import json
import math
import os
import re
import stat

import cast
import engines
import project
import repair

FIELDS = {"daily_budget", "project", "port", "machines", "private", "run_limit", "commit_large_file_mb", "report_dir", "papers_dir",
          "run_limits", "archmage_bypass", "turn_stall_minutes", "turn_limit_minutes", "builder_evening", "chatelaine_morning", "chatelaine_evening", "colors", "screen_width"}
MACHINE = {"name", "label", "kind", "ssh", "partitions", "probe_partitions", "gpu_cap", "ignore_gpus", "pools"}
CHANGED = "lab.json or cast.json changed since you opened Settings. Reload before saving."
BAD = "Invalid settings. Check the fields and try again."


class Refusal(Exception):
    """A message safe to send to the form. Never echo file contents or untrusted values."""


def require(ok, message=BAD):
    if not ok:
        raise Refusal(message)


def parse(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=project._once, parse_constant=cast.no_constant)


def checked(lab):
    # Old projects can carry extension keys. Preserve them verbatim but never accept them from a request.
    known = {k: v for k, v in lab.items() if k in project.KEYS or re.search("private|image", k, re.I)}
    cfg, problems = project.check_config(known)
    if any(p.startswith("daily_budget ") for p in problems):
        raise Refusal("Enter a positive daily budget in USD or leave it blank.")
    if any(p.startswith("turn_") for p in problems):
        raise Refusal("Use a whole number of minutes from 1 to 1440 for each limit on a chat turn or leave it blank.")
    if any(p.startswith(("run_limit", "archmage_bypass")) for p in problems):
        raise Refusal("Use a whole number from 1 to 16 for each limit, and either true or false for the Archmage switch.")
    require(not problems, "Check lab.json for invalid settings with lab check. Nothing was saved.")
    require(isinstance(lab.get("project", ""), str) and len(lab.get("project", "")) <= 80)
    require("\0" not in (cfg["report_dir"] or ""))
    require(isinstance(lab.get("machines", []), list))
    require(type(cfg["run_limit"]) is int and math.isfinite(cfg["commit_large_file_mb"]))
    for m in lab.get("machines", []):
        require(isinstance(m["name"], str) and isinstance(m.get("label", ""), str) and len(m.get("label", "")) <= 24)
        require(type(m.get("gpu_cap")) in (int, type(None)))
        require(all(isinstance(m.get(k, []), list) for k in ("ssh", "partitions", "probe_partitions", "ignore_gpus")))
        require(isinstance(m.get("pools", {}), dict))
    return cfg


def agents(reg):
    result, seen = {}, set()
    require(isinstance(reg.get("cast"), list) and reg["cast"])
    for c in reg["cast"]:
        cid = c["id"]
        require(re.fullmatch("[a-z]+", cid) and cid not in seen and isinstance(c["name"], str))
        seen.add(cid)
        settings = c.get("settings", {})
        require(isinstance(settings, dict))
        family = c.get("family")
        if family in (None, ""):
            family = "chatgpt" if cid in engines.ANY_FAMILY else "claude"
        require(family in cast.FAMILIES)
        if cid in engines.ANY_FAMILY:
            families, efforts = engines.families(c), cast.EFFORTS
        elif c.get("kind") == "main":
            family = "claude"  # the Archmage ignores a different provider in cast.json
            families, efforts = engines.families(c), cast.CLAUDE_EFFORTS
        else:
            continue  # these agents use their own files or the character page
        require(family in families and settings.get("effort", "") in ("", *efforts))
        result[cid] = dict(name=c["name"], family=family, families=families, effort=settings.get("effort", ""), efforts=("", *efforts))
    return result


def view(files):
    lab, reg = (parse(files[k][0]) for k in ("lab", "cast"))
    require(isinstance(lab, dict) and isinstance(reg, dict))
    cfg = checked(lab)
    visible = {k: cfg[k] for k in FIELDS}
    visible["machines"] = [{k: m[k] for k in MACHINE} for m in cfg["machines"]]
    return dict(marks={k: hashlib.sha256(f[0] + repr(f[1:]).encode()).hexdigest() for k, f in files.items()},
                lab=visible, cast=agents(reg)), lab, reg


def merge(q, current, lab, reg):
    require(set(q) == {"marks", "lab", "cast"})
    require(q["marks"] == current["marks"], CHANGED)
    changes, roles = q["lab"], q["cast"]
    require(isinstance(changes, dict) and changes.keys() <= FIELDS and isinstance(roles, dict) and roles.keys() <= current["cast"].keys())
    if "machines" in changes:
        rows = changes["machines"]
        require(isinstance(rows, list))
        previous = {m["name"]: m for m in lab.get("machines", [])}
        for m in rows:
            require(isinstance(m, dict) and m.keys() <= MACHINE and isinstance(m.get("name"), str))
            old = previous.pop(m["name"], {})
            if "probe_partitions" in old and m.get("kind") == "slurm":
                m.setdefault("probe_partitions", old["probe_partitions"])
            m.update({k: v for k, v in old.items() if k not in MACHINE})
        require(all(m.keys() <= MACHINE for m in previous.values()),
                "A machine with additional settings cannot be removed or renamed here. Edit lab.json by hand.")
    lab.update(changes)
    cfg = checked(lab)
    for c in reg["cast"]:
        cid = c["id"]
        if cid not in roles:
            continue
        row, was = roles[cid], current["cast"][cid]
        require(isinstance(row, dict) and row.keys() <= {"family", "effort"})
        family = row.get("family", was["family"])
        require(family in was["families"])
        if family != was["family"]:
            import chat_pick
            require(not cfg["private"] or family == "claude", "Private projects use Claude only.")
            require(not chat_pick.pick_problem(cid, dict(family=family)), "That provider is unavailable. Check the character page.")
            c["family"] = family
            c.setdefault("settings", {})["model"] = ""
            if c.get("fallback") == family:
                del c["fallback"]
        if "effort" in row:
            require(row["effort"] in was["efforts"])
            if row["effort"]:
                c.setdefault("settings", {})["effort"] = row["effort"]
            elif "settings" in c:
                c["settings"].pop("effort", None)
    return {k: (json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False) + "\n").encode()
            for k, data in (("lab", lab), ("cast", reg)) if q[k]}


@contextmanager
def locked():
    # Match lab repair's directory lock and the character page's state/cast.json.lock.
    with ExitStack() as stack:
        def opened(name, flags, parent=None):
            fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
            stack.callback(os.close, fd)
            return fd
        folder = opened(project.LAB, os.O_RDONLY | os.O_DIRECTORY)
        fcntl.flock(folder, fcntl.LOCK_EX)
        state = opened("state", os.O_RDONLY | os.O_DIRECTORY, folder)
        lock = opened("cast.json.lock", os.O_WRONLY | os.O_CREAT, state)
        require(stat.S_ISREG(os.fstat(lock).st_mode) and os.fstat(lock).st_nlink == 1)
        fcntl.flock(lock, fcntl.LOCK_EX)
        require(not os.path.lexists(os.path.join(project.STATE, project.PENDING)), project.RECOVER)
        yield folder, state


def snapshots(folder):
    require(os.path.samestat(os.stat(project.LAB), os.fstat(folder)), CHANGED)
    return {key: repair.snapshot(key + ".json", folder) for key in ("lab", "cast")}


def publish(folder, state, old, updated):
    """Keep the original in a private folder until both exchanges have succeeded."""
    if not updated:
        return
    path, stage = repair.recovery_folder(folder)
    staged, attempts = {}, []
    keep = marked = False
    try:
        for key, data in updated.items():
            name = key + ".json"
            st = repair.check_permissions(name, folder)
            fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=stage)
            staged[name] = None
            with os.fdopen(fd, "wb") as out:
                out.write(data)
                out.flush()
                repair.preserve_permissions(fd, st)
                os.fsync(fd)
            staged[name] = repair.snapshot(name, stage)
        require(snapshots(folder) == old, CHANGED)
        # A hard stop after either exchange leaves the originals and a pointer for the owner.
        # This marker is never trusted as input to a file operation.
        repair.mark_pending(state, path)
        marked = True
        for key in ("cast", "lab"):
            if key not in updated:
                continue
            name = key + ".json"
            require(repair.snapshot(name, folder) == old[key], CHANGED)
            attempts.append(name)
            repair.exchange(folder, name, stage, name)
            require(repair.same_version(repair.snapshot(name, stage), old[key]), CHANGED)
        for key in old:
            name = key + ".json"
            live = repair.snapshot(name, folder)
            require(repair.same_version(live, staged[name]) if name in staged else live == old[key], CHANGED)
            if name in staged:
                require(repair.same_version(repair.snapshot(name, stage), old[key]), CHANGED)
        return path
    except BaseException:
        keep = True  # another interruption during rollback must never discard an original
        failed = False
        for name in reversed(attempts):
            try:
                # A signal can arrive on either side of the swap. Locate our staged inode first.
                if repair.same_version(repair.snapshot(name, stage), staged[name]):
                    continue
                require(repair.same_version(repair.snapshot(name, folder), staged[name]), CHANGED)
                repair.exchange(folder, name, stage, name)
                require(repair.same_version(repair.snapshot(name, stage), staged[name]), CHANGED)
            except (OSError, ValueError, Refusal):
                failed = True
        if failed:
            raise Refusal(project.RECOVER) from None
        keep = False
        raise
    finally:
        project._CACHE["mtime"] = None
        try:
            if not keep:
                if marked:
                    os.unlink(project.PENDING, dir_fd=state)
                # An editor may still hold a descriptor opened during a rolled-back save.
                if not attempts and not os.path.lexists(os.path.join(project.STATE, project.PENDING)):
                    for name in staged:
                        os.unlink(name, dir_fd=stage)
                    os.rmdir(path)
        finally:
            os.close(stage)


def request(raw, save):
    try:
        q = parse(raw)
        require(isinstance(q, dict))
        with locked() as (folder, state):
            files = snapshots(folder)
            current, lab, reg = view(files)
            if save:
                require(all(project.writable(os.path.join(project.LAB, k + ".json")) for k in files))
                updated = merge(q, current, lab, reg)
                with project.SETTINGS_LOCK:
                    recovery = publish(folder, state, files, updated)
                return dict(view(snapshots(folder))[0], recovery=recovery)
            return current
    except Refusal as e:
        return dict(error=str(e))
    except (OSError, TypeError, ValueError, KeyError, OverflowError, RecursionError):
        return dict(error="Cannot read or save Settings. Check lab.json and cast.json with lab check.")
