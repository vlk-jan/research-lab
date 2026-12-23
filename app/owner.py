"""The owner's session: only a browser that opened the address `lab serve` printed may press the owner's buttons.

    login_url(port)   a new one-time address, good for 10 minutes
    login(h, code)    a valid code: a 302 to /#owner=<secret>, which the page keeps (server.shell) and app.js sends with every POST; else 403
    refusal(h, path)  None when this POST may go on, else the reason in words
    force_allow(h, name, q)  the owner's click on a forced launch: starts the command the page showed, once, or says why not

The secret travels in the fragment, which no browser sends to a server or in a Referer, and it is never printed.
Codes and sessions are kept in memory: after a restart the owner opens the new address.
"""
import hmac
import json
import os
import re
import secrets
import threading
import time

CODES = {}      # one-time code: time made
SESSIONS = []   # the secrets of the browsers that logged in, oldest first
LOCK = threading.Lock()   # requests run in threads of their own
# What the agents' tool (tools/ask.py) and the owl call: open to anything that may reach the Lab's address.
OPEN = re.compile(r"/api/ask|/api/advisor/[a-z]+/ask")


def login_url(port):
    now = time.monotonic()
    code = secrets.token_urlsafe(18)
    with LOCK:
        for k in [k for k, t in CODES.items() if now - t > 600]:
            CODES.pop(k, None)
        CODES[code] = now
    return f"http://127.0.0.1:{port}/owner/{code}"


def login(h, code):
    with LOCK:
        hit = next((k for k in CODES if hmac.compare_digest(k.encode(), code.encode("utf-8", "replace"))), None)
        t = CODES.pop(hit, None) if hit else None
    if t is None or time.monotonic() - t > 600:
        return h.send(json.dumps(dict(error="This address was used already or is too old. Run `lab serve` again for a new one.")), "application/json", code=403)
    s = secrets.token_urlsafe(24)
    with LOCK:
        SESSIONS.append(s)
        del SESSIONS[:-20]
    h.send_response(302); h.send_header("Location", "/#owner=" + s); h.send_header("Content-Length", "0"); h.send_header("Cache-Control", "no-store"); h.end_headers()


def refusal(h, path):
    if OPEN.fullmatch(path):
        return None
    got = (h.headers.get("X-Lab-Owner") or "").encode("utf-8", "replace")
    with LOCK:
        known = list(SESSIONS)
    if not got or not any(hmac.compare_digest(s.encode(), got) for s in known):
        return "Refused: only the owner does this. Open the address `lab serve` printed in this browser, then press the button again."
    import server
    return server.owner_refusal(h)


def force_allow(h, name, q):
    import server
    X = server.experiment
    rd = X.status(name)["ready"] or {}
    force, cmd = rd.get("force"), str(q.get("cmd") or "")   # cmd: the mark of the command and the forced request the page showed, bound into its token
    t = force.get("t") if isinstance(force, dict) else None
    if not rd.get("argv") or isinstance(t, bool) or not isinstance(t, (int, float)):
        return dict(error="No forced launch of this page waits for you.")
    err = server.approve_refusal(h, f"force:{name}:{cmd}", q.get("token"))   # the token of the page that showed this very record and command
    if err:
        return dict(error=err)
    if cmd != X.cost_mark([rd["argv"], force]):
        return dict(error=server.CMD_CHANGED)
    t0 = time.time()
    if server.lab_launch(name, (X.cost_mark(rd["argv"]), cmd)):   # the release goes with this one attempt and is kept nowhere
        return dict(ok=True)
    rec = X.load().get(name) or {}
    if ((rec.get("launch") or {}).get("t") or 0) >= t0:   # recorded, and the start itself failed
        return dict(error=f"The Lab could not start the command; {os.path.relpath(X.run_log(name), server.ROOT)} says why.")
    if X.cost_mark([(rec.get("ready") or {}).get("argv"), (rec.get("ready") or {}).get("force")]) != cmd:
        return dict(error=server.CMD_CHANGED)
    return dict(error="The Lab did not start it: a run of this page has not ended yet, or the request was withdrawn or changed. Load the page again.")
