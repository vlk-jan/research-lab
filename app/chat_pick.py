"""The menu of provider, model and effort in the box of a chat: a pick holds for one conversation and changes no setting.

    choices(cid)             what the menu shows: the default, the providers (each with its models, or why it cannot be chosen), the efforts
    pick_problem(cid, pick)  None when the pick {family, model, effort} may run, else a sentence; an empty model or effort is the default
"""
import re

import cast as castlib
import project
import server

CHAT_FAMILIES = {"owl": ("claude", "chatgpt", "metacentrum"), "writer": ("claude", "chatgpt", "metacentrum")}   # the providers each chat can run on
NAMES = {"claude": "Claude", "chatgpt": "ChatGPT through Codex", "metacentrum": "MetaCentrum through Codex", "gemini": "Gemini"}
# a sentence of family_problem: the few words beside the greyed provider
SHORT = ((project.IMAGES, "private images"), ("This project is private", "private project"), ("METACENTRUM_API_KEY", "no key"),
         ("not signed in", "Codex is not signed in"), ("not installed", "not installed"))


def models(family):
    """The model names offered for a family. MetaCentrum lists none here: those that cast.json names for it."""
    if family == "metacentrum":
        named = {str((c.get("settings") or {}).get("model") or "") for c in castlib.registry().values() if c.get("family") == family}
        return sorted(m for m in named if m)
    return list(castlib.CLAUDE_MODELS if family == "claude" else server.codex_models())


def choices(cid):
    def one(family):
        why = castlib.family_problem(family) if family in CHAT_FAMILIES[cid] else None
        short = "not yet" if family not in CHAT_FAMILIES[cid] else next((s for w, s in SHORT if w in why), "cannot be used now") if why else None
        return dict(id=family, name=NAMES[family], why=short, more=why, models=[] if short else models(family))
    families = [one(f) for f in NAMES]   # before the default: family_now's answer about Codex is then fresh
    return dict(default=server.model_now(castlib.registry().get(cid) or {}), families=families, efforts=list(castlib.EFFORTS))


def pick_problem(cid, pick):
    if not isinstance(pick, dict) or not all(isinstance(pick.get(k, ""), str) for k in ("family", "model", "effort")):
        return "The choice of a model cannot be read, so nothing was sent."
    family, model, effort = (pick.get(k, "") for k in ("family", "model", "effort"))
    if family not in CHAT_FAMILIES[cid]:
        return f"{NAMES.get(family, 'That provider')} cannot be chosen here, so nothing was sent."
    why = castlib.family_problem(family)
    if why:
        return why
    if model and not (re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", model) if family == "metacentrum" else model in models(family)):   # as cast_post, and never an option of the command line
        return f"That model is not in the list of {NAMES[family]}, so nothing was sent."
    if effort and effort not in castlib.EFFORTS:
        return "The effort is low, medium or high, so nothing was sent."
    return None
