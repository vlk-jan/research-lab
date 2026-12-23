"""The owner's session: only a browser that opened the address `lab serve` printed may press the owner's buttons.

    login_url(port)   a new one-time address, good for 10 minutes
    login(h, code)    a valid code: a 302 to /#owner=<secret>, which the page keeps (server.shell) and app.js sends with every POST; else 403
    refusal(h, path)  None when this POST may go on, else the reason in words

The secret travels in the fragment, which no browser sends to a server or in a Referer, and it is never printed.
Codes and sessions are kept in memory: after a restart the owner opens the new address.
"""
import hmac
import json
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
