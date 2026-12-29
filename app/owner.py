"""The owner's session: only a browser that opened the address `lab serve` printed may press the owner's buttons.

    login_url(port)   a new one-time address, good for 10 minutes
    install(port)     `lab open` sends SIGUSR1: the server prints a fresh address to its own terminal
    login(h, code)    a valid code: a 302 to /#owner=<secret>, which the page keeps (server.shell) and app.js sends with every POST; else 403
    refusal(h, path)  None when this POST may go on, else the reason in words
    force_allow(h, name, q)  the owner's click on a forced launch: starts the command the page showed, once, or says why not
    fix_rounds(X, name)  the rounds of the Hand that answers the Judge, as stored
    fix_open(st)      whether the box is offered and a click accepted
    fix_box(st, name)  the box under a "not yet" of the Judge that sends the Hand for one more round, with a note; or the note of the round that runs
    fix_round(h, name, q)  the owner's click in that box: queues the round, once, or says why not; with the tick and a note the round may change the Bars, the cost or the machine

The secret travels in the fragment, which no browser sends to a server or in a Referer, and it is never printed.
Codes and sessions are kept in memory: after a restart the owner opens the new address.
"""
import hmac
import json
import os
import re
import secrets
import signal
import threading
import time

CODES = {}      # one-time code: time made
SESSIONS = []   # the secrets of the browsers that logged in, oldest first
LOCK = threading.Lock()   # requests run in threads of their own
# What the agents' tools call: open to anything that may reach the Lab's address. A question to an advisor (tools/ask.py), and a launch by hand
# (tools/experiment.py), which the Lab checks against its own memory. The owl's question comes from the page, which sends the session.
# And the Writer for an agent's write.py (/api/writer), which the Lab runs as its own child, with the owner's sign-in.
# And an agent's `lab check` (/api/pagecheck): it takes no input and runs the one check of the Lab that is served.
# And an agent's `lab figure` (/api/figure): the fig.py of one page folder, in a sandbox that writes only its fig/ (server.figure_post).
# And what an agent's work.py, library.py and ownernote.py report to the log of the runs (/api/log): a ruling only from a run the Lab knows (app/logbook.py).
OPEN = re.compile(r"/api/advisor/[a-z]+/ask|/api/experiment/[A-Za-z0-9][A-Za-z0-9_-]*/hand|/api/writer|/api/pagecheck|/api/figure|/api/log")


def login_url(port):
    now = time.monotonic()
    code = secrets.token_urlsafe(18)
    with LOCK:
        for k in [k for k, t in CODES.items() if now - t > 600]:
            CODES.pop(k, None)
        CODES[code] = now
        for k in list(CODES)[:-20]:   # oldest first: repeated `lab open` keeps only the newest
            CODES.pop(k, None)
    return f"http://127.0.0.1:{port}/owner/{code}"


def install(port):
    if hasattr(signal, "SIGUSR1"):   # not on Windows; the address goes to the server's terminal only, never to a file or a reply
        r, w = os.pipe()
        os.set_blocking(w, False)

        def say():
            while os.read(r, 64):   # signals close together give one address
                try:
                    print(f"A new address for the owner (works once, within 10 minutes): {login_url(port)}", flush=True)
                except Exception:   # the terminal is gone: the server must go on
                    pass

        def wake(*_):   # the handler runs inside whatever the main thread was doing, maybe holding LOCK or printing: it only writes a byte
            try:
                os.write(w, b"x")
            except OSError:
                pass
        threading.Thread(target=say, daemon=True).start()
        signal.signal(signal.SIGUSR1, wake)


def login(h, code):
    with LOCK:
        hit = next((k for k in CODES if hmac.compare_digest(k.encode(), code.encode("utf-8", "replace"))), None)
        t = CODES.pop(hit, None) if hit else None
    if t is None or time.monotonic() - t > 600:
        return h.send(json.dumps(dict(error="This address was used already or is too old. Run `lab/lab open` in the project folder for a new one, or start `lab serve` again.")), "application/json", code=403)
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


def fix_rounds(X, name):
    return ((X.load().get(name) or {}).get("fixer") or {}).get("rounds") or []


def fix_open(st):
    j = st["judge"]
    return bool(st["pending"] and j and st["judge_here"] and j["ruling"] == "not yet" and not st["fixer_live"] and not st["outside"])


def fix_box(st, name):
    import server
    E, rounds = server.E, fix_rounds(server.experiment, name)
    if st["fixer_live"] and rounds and rounds[-1].get("by") == "owner" and rounds[-1].get("note"):
        return f'<p class="muted small">Your note to this round{" (it may change the Bars, the cost or the machine)" if rounds[-1].get("allow") is True else ""}: {E(rounds[-1]["note"])}</p>'
    if not fix_open(st):
        return ""
    tok = server.approve_token(f"fix:{name}:{st['judge'].get('run')}:{len(rounds)}")   # spent by a round added since the page was shown
    return ('<div class="cform"><label>A note or decision for the Hand (optional)<textarea id="exp-fix-note" rows="2" maxlength="500"></textarea></label>'
            '<label><input type="checkbox" id="exp-fix-allow"> Allow this round to change Bars / cost / machine per my note above</label>'
            + (f'<p class="muted small">Stuck: {E(st["stuck"]["text"])}</p>' if st["stuck"] else "")
            + f'<div class="cform-f"><button type="button" id="exp-fix" data-name="{E(name)}" data-token="{E(tok)}">Send the Hand for another round</button><span class="form-msg muted small"></span></div>'
            '<p class="muted small">This approves nothing. Without the tick the round changes no bar and no threshold and may only lower the cost. With it the Hand may make the change your note states; '
            "any approval you gave is void, the Judge rules again, and a launch needs a new click on a box that shows the old and new values.</p></div>")


def fix_round(h, name, q):
    import server
    X = server.experiment
    st, rounds = X.status(name), fix_rounds(X, name)
    j = st["judge"] or {}
    allow = q.get("allow") is True   # a real true from the page's checkbox, nothing else
    if allow and not " ".join(str(q.get("note") or "").split()):   # before the token is spent: the owner writes the note and clicks again
        return dict(error="Write in the note what this round may change.")
    err = server.approve_refusal(h, f"fix:{name}:{j.get('run')}:{len(rounds)}", q.get("token"))   # the key from the Lab's own state, never from the body
    if err:
        return dict(error=err)
    if not fix_open(st):
        return dict(error="No \"not yet\" of the Judge waits for an answer on this page, or a Hand works on it already. Load the page again.")
    note, n, now, jr = " ".join(str(q.get("note") or "").split())[:500], st["rounds_today"] + 1, time.time(), j.get("run")

    # ponytail: the round bookkeeping of experiment.settle, repeated so that settle stays as it is; a change to one goes to the other
    def add_round(d):
        rs = d.setdefault(name, {}).setdefault("fixer", {}).setdefault("rounds", [])
        if len(rs) != len(rounds):   # settle added a round since this request read them
            return False
        rs.append(dict(day=X.today(), t=now, n=n, ruling=jr, bars_hash=st["marks"]["bars_hash"], cost_hash=st["marks"]["cost_hash"], cost=st["cost"], by="owner", note=note))
        if allow:   # the old Bars for the box; any approval given is void (inline: approval_cut() would tell run.log the Lab refused a start)
            rs[-1].update(allow=True, bars=st["bars_text"])
            d[name]["approval_cut"] = now
            d[name].pop("offered", None)
        return True
    if not X.change(add_round):
        return dict(error="The Lab started a round since the page was shown. Load the page again.")
    if allow:   # the click in memory goes too, so that not even a cheaper cost starts on the old approval; and only this process may allow the round
        import seal
        seal.CLICKS.pop(name, None)
        X.allowed[name] = now
    if st["stuck"]:
        X.stuck_clear(name, "the owner asked for another round")
    it = X.rules.put("worker", X.RULE_FIX, st["page"], X.fix_ask(name, st, n, note=note, by_owner=True, allow=allow), limit_s=X.FIX_LIMIT_S)
    if it:
        X.rules.change(lambda items: [i.update(round=n) for i in items if i.get("id") == it["id"]])

        def keep_id(d):
            d[name]["fixer"]["rounds"][-1]["run"] = it["id"]
        X.change(keep_id)
    return dict(ok=True)
