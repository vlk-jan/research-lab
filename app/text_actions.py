"""Owner-only text actions. Compute the same change for the page and again under the check lock on click."""
import difflib
import hashlib
import json
import os
import re
import time

import checks
import server

OUT = "The file of this check lies outside the project or is one that only the owner changes, so nothing was changed."
STALE = "Refused: the change or file has changed, or the page token is missing or expired. Reload and review the change again."


def needs():
    for c in checks.all_checks("text"):
        if c.get("standing") and not c.get("owner_applied") and isinstance(c["id"], str) and re.fullmatch("[a-z0-9]+", c["id"]) and c.get("target") in checks.INSTRUCTIONS.values():
            link = "/text/" + c["id"]
            yield dict(key="text|" + c["id"], title="Proposed instructions for " + c["target"], what=str(c.get("reason") or "")[:400],
                       t=c["created"], who="main", level="warn", link=link, open="page:" + link)


def plan(c, act, k=None):
    applied = c.get("applied", [])
    if not isinstance(applied, list) or not all(isinstance(a, dict) for a in applied):
        raise ValueError(STALE)
    target = c.get("target")
    standing = target in checks.INSTRUCTIONS.values()
    if not isinstance(target, str) or target.casefold() in ("lab.json", "cast.json") or os.path.isabs(target) or os.path.normpath(target) != target or "\0" in target or c.get("standing") and not standing:
        raise ValueError(OUT)
    full = os.path.join(server.ROOT, target) if standing else server.check_file(c)
    if not full or os.path.realpath(full) != os.path.join(os.path.realpath(server.ROOT), target) or not server.project.writable(full):
        raise ValueError(OUT)
    raw = server.read_inside(full, server.ROOT)
    if raw is None:
        raise ValueError(OUT)
    old = raw.decode("utf-8")
    if act == "undo":
        record = next((a for a in applied if a.get("k") == k and not a.get("undone")), None)
        if not record:
            raise ValueError("There is no such change to undo.")
        for suffix in ("_ctx", ""):
            current, previous = record["after" + suffix], record["before" + suffix]
            if record.get("kind") == "owner":
                if current != old:
                    raise ValueError("The file has changed since Apply.")
                new = previous
                break
            if checks.occurrences(old, current) == 1:
                new = old.replace(current, previous, 1)
                break
        else:
            raise ValueError("The changed passage no longer occurs exactly once.")
    else:
        if c.get("apply") or c.get("owner_applied") or c.get("state") not in ("closed", "failed"):
            raise ValueError("There is no finished change to apply.")
        record = c.get("proposed")
        new, problems = server.proposed_text(c, old)
        if problems:
            raise ValueError("The file changed. " + "; ".join(problems[:3]))
    if not isinstance(new, str) or "\0" in new:
        raise ValueError("The replacement is not plain text.")
    if new == old:
        raise ValueError("Nothing to change.")
    if standing and (why := checks.instruction_problem(target, old, new)):
        raise ValueError(why)
    if server.bars_changed(full, old, new):
        raise ValueError(server.BARS)
    mark = hashlib.sha256(json.dumps([target, old, new, record, c.get("reason")], sort_keys=True).encode()).hexdigest()
    return full, old, new, f"text:{c['id']}:{act}:{k}:{mark}"


def preview(c, act, k=None):
    try:
        _, old, new, key = plan(c, act, k)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        return '<p class="bad small">' + server.E(str(e)) + '</p>'
    target = c["target"]
    diff = difflib.unified_diff(old.splitlines(True), new.splitlines(True), fromfile=target + " (now)", tofile=target + " (after " + act + ")", n=2)
    shown = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in diff)
    warning = '<p class="warn">These instructions affect future runs immediately, even before a commit.</p>' if target in checks.INSTRUCTIONS.values() else ""
    label = "Apply this change to the file" if act == "apply" else "Undo this change"
    return (f'<pre class="chk-diff">{server.diff_html(shown)}</pre>' + warning
            + f'<button type="button" class="chk-act" data-act="{act}" data-k="{server.E(str(k or ""))}" data-token="{server.approve_token(key)}">{label}</button>')


def perform(cid, act, k, token):
    got = server.token_take(token)
    if not got or time.time() - got[1] > 86400:
        return dict(error=STALE)

    return save(cid, act, k, got[0])


def save(cid, act, k, expected):
    """The HTTP route supplies the consumed token's key. Internal text checks cannot edit instructions."""
    def write(c):
        if c.get("kind") != "text" or c.get("id") != cid:
            raise ValueError(STALE)
        if expected is None and not server.check_file(c):
            raise ValueError(OUT)
        full, old, new, key = plan(c, act, k)
        if (expected is not None and key != expected) or server.read_inside(full, server.ROOT) != old.encode():
            raise ValueError(STALE)
        server.castlib.write_atomic(full, new)
        server.watch_seen(full)
        if act == "undo":
            next(a for a in c["applied"] if a["k"] == k).update(undone=time.time())
        else:
            c["owner_applied"] = time.time()
            if c["target"] in checks.INSTRUCTIONS.values():
                records = c.setdefault("applied", [])
                records.append(dict(k=len(records) + 1, kind="owner", ref=1, before_ctx=old, after_ctx=new, t=time.time()))
        return dict(ok=True)
    try:
        if not server.inside(checks.DIR, server.STATE) or os.path.islink(checks.DIR) or os.path.islink(checks.path(cid)):
            return dict(error=STALE)
        return checks.change(cid, write) or dict(error=STALE)
    except ValueError as e:
        return dict(error=str(e) if expected is None else STALE)
    except (OSError, TypeError, KeyError, AttributeError):
        return dict(error=STALE)
