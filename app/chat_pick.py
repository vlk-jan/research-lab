"""The menu of provider, model and effort in the box of a chat: a pick holds for one conversation and changes no setting.
The settings page takes the providers and their reasons from here too, also for the Herald, who has no chat.

    choices(cid)             what the menu shows: the default, the providers (each with its models, or why it cannot be chosen), the efforts
    pick_problem(cid, pick)  None when the pick {family, model, effort} may run, else a sentence; an empty model or effort is the default
    settings(c, pick)        the settings a character runs on under a pick
    mine(key)                what the Lab keeps of a chat out of the reach of agents: {pick, seen, codex_sessions, codex_seen, writer_brief, claude_brief}; key is "main" or "<id>/<thread>"
    put(key, **more)         change it; None drops a value
    short(pick)              a pick without its empty names, as it is kept; None is the default
    now(cid, key)            the pick of a chat as its menu shows it and as its next run takes it, or None
"""
import json
import os
import re
import tempfile
import threading

import cast as castlib
import engines
import project
import server

CHAT_FAMILIES = {cid: engines.families(dict(id=cid)) for cid in (*engines.ANY_FAMILY, "main", "viewer", "referee", "editor", "audit", "maintainability", *castlib.ADVISORS.values())}   # the providers each chat, and the Herald, can run on
NOT_HERE = {"writer": "not for the Writer"}   # why the others are greyed; for the rest it is the check of app/guard.py, which only Claude Code runs
NAMES = {"claude": "Claude", "chatgpt": "ChatGPT through Codex", "metacentrum": "MetaCentrum through Codex", "gemini": "Gemini"}
# a sentence of family_problem: the few words beside the greyed provider
SHORT = ((project.IMAGES, "private images"), ("This project is private", "private project"), ("METACENTRUM_API_KEY", "no key"),
         ("not signed in", "Codex is not signed in"), ("not installed", "not installed"))


def models(family):
    """The model names offered for a family. MetaCentrum lists none here: those that cast.json names for it."""
    if family in ("metacentrum", "gemini"):
        named = {str((c.get("settings") or {}).get("model") or "") for c in castlib.registry().values() if c.get("family") == family}
        return sorted(m for m in named if m and (family != "gemini" or castlib.CLAUDE_MODEL_NAME.fullmatch(m)))
    if family == "claude":
        names = {str((c.get("settings") or {}).get("model") or "") for c in castlib.registry().values() if c.get("family") == family}
        return list(castlib.CLAUDE_MODELS) + sorted(n for n in names if n not in castlib.CLAUDE_MODELS and castlib.CLAUDE_MODEL_NAME.fullmatch(n))
    return list(server.codex_models())


def efforts(cid):
    return castlib.CLAUDE_EFFORTS if CHAT_FAMILIES[cid] == ("claude",) else castlib.EFFORTS


def choices(cid):
    def one(family):
        why = castlib.family_problem(family, gemini_ok="gemini" in CHAT_FAMILIES[cid]) if family in CHAT_FAMILIES[cid] else None
        short = NOT_HERE.get(cid, "needs the Lab's check of each step on that provider") if family not in CHAT_FAMILIES[cid] else next((s for w, s in SHORT if w in why), "cannot be used now") if why else None
        return dict(id=family, name=NAMES[family], why=short, more=why, models=[] if short else models(family),
                    limits=server.claude_limits() if family == "claude" else [])
    families = [one(f) for f in NAMES]   # before the default: family_now's answer about Codex is then fresh
    return dict(default=server.model_now(castlib.registry().get(cid) or {}, chat=True), families=families, efforts=list(efforts(cid)))


def settings(c, pick):
    """With the own family of the character its settings stay under the pick; another family does not know its model."""
    return dict((c.get("settings") or {}) if pick["family"] == (c.get("family") or "chatgpt") else {}, **{k: pick[k] for k in ("model", "effort") if pick.get(k)})


# The choice of a conversation decides where its text goes, so it is not kept with the messages, whose file agents write,
# but beside the notes of the guard (server.guard_home); so is `seen`, how many messages the Writer's Claude session holds.
LOCK = threading.Lock()
CHANGED = "The provider, model or effort of this conversation was changed since the menu here showed it, so nothing was sent. Look at the menu and send again."


def path():
    return os.path.join(server.guard_home(), "chats.json")


def read(*, writing=False):
    try:
        with open(path(), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        if writing:   # a failed read must never erase outstanding owner messages or job reports
            raise
        return {}


def mine(key):
    return read().get(key) or {}


def put(key, **more):
    put_many({key: more})


def put_many(changes):
    """Publish a whole delivery (owner grants or report receipts) in one replace."""
    with LOCK:
        d = read(writing=True)
        for key, more in changes.items():
            # A new report may have replaced the one carried by the turn. Compare under the publication lock.
            if key.startswith("report/") and "delivered" in more and d.get(key, {}).get("closed", {}).get("ended") != more["delivered"]:
                raise ValueError(f"The report for {key[7:]} changed during delivery.")
            d[key] = {k: v for k, v in dict(d.get(key) or {}, **more).items() if v is not None}
            if not d[key]:
                del d[key]
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path()))   # made for this account only (0600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, path())


def short(pick):
    return {k: pick[k] for k in ("family", "model", "effort") if pick.get(k)} if isinstance(pick, dict) else pick


def now(cid, key):
    """Judged at each use, since the settings may forbid it by now. The Writer's stands all the same, and his run says why it
    is refused: his text must not go to another provider instead. Elsewhere, on Claude only, the default takes its place."""
    pick = mine(key).get("pick")
    return pick if pick is None or cid == server.WRITER or not pick_problem(cid, pick) else None


def pick_problem(cid, pick):
    if not isinstance(pick, dict) or not all(isinstance(pick.get(k, ""), str) for k in ("family", "model", "effort")):
        return "The choice of a model cannot be read, so nothing was sent."
    family, model, effort = (pick.get(k, "") for k in ("family", "model", "effort"))
    if family not in CHAT_FAMILIES[cid]:
        return f"{NAMES.get(family, 'That provider')} cannot be chosen here, so nothing was sent."
    why = castlib.family_problem(family, gemini_ok="gemini" in CHAT_FAMILIES[cid])
    if why:
        return why
    if model and family in ("claude", "gemini"):
        if not castlib.CLAUDE_MODEL_NAME.fullmatch(model):
            return f"That is not a valid {NAMES[family]} model name."
    elif model and not (re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", model) if family == "metacentrum" else model in models(family)):   # as cast_post, and never an option of the command line
        return f"That model is not in the list of {NAMES[family]}, so nothing was sent."
    if effort and effort not in efforts(cid):
        return f"The effort is {', '.join(efforts(cid)[:-1])} or {efforts(cid)[-1]}, so nothing was sent."
    return None
