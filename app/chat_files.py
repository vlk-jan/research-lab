"""One explicit owner preview, with no lookup or expansion of chat text."""
import json
import os
from pathlib import Path
import re
import unicodedata

import agy
import project
import write

LIMIT = 16 * 1024
REFUSED = "Choose a regular UTF-8 project file up to 16 KiB. Hidden, sensitive and linked files are unavailable."
SENSITIVE = re.compile(r"(?:^|[. _-])(?:auth|credentials?|secrets?|tokens?|passwords?|passwd|api[ _-]?key|private[ _-]?key|id_(?:dsa|ecdsa|rsa|ed25519)|keystore|netrc|cookies?|env)(?:$|[. _-])", re.I)
CREDENTIAL = re.compile(r"""-----BEGIN[ ][A-Z0-9 ]*PRIVATE[ ]KEY-----|(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]{16,}|AKIA[A-Z0-9]{16}|
                         (?:password|passwd|secret|(?:access[_-]?)?token|api[_-]?key|authorization)["']?\s*[:=]\s*\S""", re.I | re.X)


def preview(raw):
    import server
    try:
        q = json.loads(raw, object_pairs_hook=project._once)
        if not isinstance(q, dict) or set(q) != {"path"}:
            return dict(error=REFUSED)
        name = q["path"]
        if not isinstance(name, str) or not 0 < len(name) <= 512 or "\\" in name or ":" in name or any(not c.isprintable() for c in name):
            return dict(error=REFUSED)
        parts = name.split("/")
        if len(parts) > 48 or any(not part or part != part.strip() or part.startswith(".") or SENSITIVE.search(part) for part in parts):
            return dict(error=REFUSED)
        path = Path(name)
        full = os.path.join(project.ROOT, name)
        state = unicodedata.normalize("NFC", os.path.relpath(project.STATE, project.ROOT)).casefold()
        if (path.name.casefold() in {"lab.json", "cast.json", "settings.json", "settings.local.json"} or
                unicodedata.normalize("NFC", name).casefold().startswith(state + "/") or server.inside(full, project.STATE) or
                not server.inside(full, project.ROOT) or not agy.allowed(path) or write.denied(full, server.writer_deny())):
            return dict(error=REFUSED)
        data = agy.project_bytes(path, LIMIT)
        if not data or len(data) > LIMIT:
            return dict(error=REFUSED)
        text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        if CREDENTIAL.search(text) or any(unicodedata.category(c) in ("Cc", "Cf") and c not in "\n\t" for c in text):
            return dict(error=REFUSED)
        return dict(path=name, text=text)
    except (OSError, ValueError, RecursionError, re.error):
        return dict(error=REFUSED)
