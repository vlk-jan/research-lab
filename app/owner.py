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
One-time codes are kept in memory. A protected Mac keeps session digests for up to 30 days.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import stat
import sys
import tempfile
import threading
import time

CODES = {}      # one-time code: time made
SESSIONS = []   # the secrets of the browsers that logged in, oldest first
SESSION_FILE = None
SAVED = {}   # digest: expiration, oldest first
LIFETIME = 30 * 86400
LOCK = threading.Lock()   # requests run in threads of their own
# What the agents' tools call: open to anything that may reach the Lab's address. A question to an advisor (tools/ask.py), and a launch by hand
# (tools/experiment.py), which the Lab checks against its own memory. The owl's question comes from the page, which sends the session.
# And the Writer for an agent's write.py (/api/writer), which the Lab runs as its own child, with the owner's sign-in.
# And an agent's `lab check` (/api/pagecheck): it takes no input and runs the one check of the Lab that is served.
# And an agent's `lab figure` (/api/figure): the fig.py of one page folder, in a sandbox that writes only its fig/ (server.figure_post).
# And what an agent's work.py, library.py and ownernote.py report to the log of the runs (/api/log): a ruling only from a run the Lab knows (app/logbook.py).
OPEN = re.compile(r"/api/advisor/[a-z]+/ask|/api/experiment/[A-Za-z0-9][A-Za-z0-9_-]*/hand|/api/writer|/api/pagecheck|/api/figure|/api/log")


def restore():
    """Called before serving. Only macOS with the enforced sandbox may restore browser sessions."""
    global SESSION_FILE
    import server
    SESSION_FILE = None
    SAVED.clear(); SESSIONS.clear(); CODES.clear()
    if sys.platform != "darwin":
        return
    try:
        user = server.castlib.USER_SETTINGS
        for path in (user, user.removesuffix(".json") + ".local.json", os.path.join(server.ROOT, ".claude", "settings.json"),
                     os.path.join(server.ROOT, ".claude", "settings.local.json")):
            sb = server.settings_file(path).get("sandbox", {})
            if not isinstance(sb, dict) or sb.get("excludedCommands") or sb.get("filesystem", {}).get("allowWrite"):
                return "Sign-in lasts until restart because sandbox settings may let agents write the private session file (excludedCommands or filesystem.allowWrite)."
        top = server.guard_root()
        if os.path.realpath(top) != top or server.inside(top, server.ROOT):
            raise ValueError
        home = server.guard_home()
        sb = server.sandbox_profile("hand", server.ROOT, server.LABREL, server.APP).get("sandbox", {})
        if not (sb.get("enabled") is True and sb.get("failIfUnavailable") is True and sb.get("allowUnsandboxedCommands") is False
                and top in sb["filesystem"]["denyWrite"] and sb["filesystem"]["disabled"] is False
                and server.inside(home, top) and os.path.realpath(home) == home):
            raise ValueError
        directory = os.lstat(home)
        if directory.st_uid != os.getuid() or directory.st_mode & 0o077:
            raise ValueError
        path = os.path.join(home, "sessions.json")
        if os.path.lexists(path):
            with open(path, encoding="utf-8", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
                st = os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_nlink != 1 or st.st_size > 2048:
                    raise ValueError
                data = json.load(f)
            now = time.time()
            if not isinstance(data, dict) or len(data) > 10:
                raise ValueError
            SAVED.update({k: t for k, t in data.items() if re.fullmatch("[0-9a-f]{64}", k) and isinstance(t, (float, int)) and now < t <= now + LIFETIME})
        SESSION_FILE = path
    except (OSError, ValueError, RecursionError, AttributeError, KeyError, TypeError):
        return "Sign-in lasts until restart because the Lab could not verify a private session file and its sandbox protection."


def save(sessions):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(SESSION_FILE))
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(sessions, f)
        os.replace(tmp, SESSION_FILE)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    SAVED.clear(); SAVED.update(sessions)


def logout(h):
    secret = h.headers["X-Lab-Owner"]
    key = hashlib.sha256(secret.encode()).hexdigest()
    with LOCK:
        if key in SAVED:
            try:
                save({k: t for k, t in SAVED.items() if k != key})
            except OSError:
                return dict(error="Could not remove the saved sign-in. Please try signing out again.")
        if secret in SESSIONS:
            SESSIONS.remove(secret)
    return dict(ok=True)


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
        if SESSION_FILE:
            now = time.time()
            current = {k: t for k, t in SAVED.items() if t > now}
            current[hashlib.sha256(s.encode()).hexdigest()] = now + LIFETIME
            try:
                save(dict(list(current.items())[-10:]))
            except OSError:
                return h.send(json.dumps(dict(error="The Lab could not save this sign-in.")), "application/json", code=503)
        else:
            SESSIONS.append(s)
            del SESSIONS[:-10]
    h.send_response(302); h.send_header("Location", "/#owner=" + s); h.send_header("Content-Length", "0"); h.send_header("Cache-Control", "no-store"); h.end_headers()


def refusal(h, path):
    if OPEN.fullmatch(path):
        return None
    got = (h.headers.get("X-Lab-Owner") or "").encode("utf-8", "replace")
    with LOCK:
        valid = SAVED.get(hashlib.sha256(got).hexdigest(), 0) > time.time() or any(hmac.compare_digest(s.encode(), got) for s in SESSIONS)
    if not got or not valid:
        return "Refused: only the owner does this. Open the address `lab serve` printed in this browser, then press the button again."
    import server
    return server.owner_refusal(h)


# Only an owner click can authorize a scoring Hand. Keep its reason out of the editable queue.
PARTIAL = {}


def partial_score(h, name, q):
    import server
    X = server.experiment
    reason = q.get("reason")

    def queue(d):
        rec = d.get(name) or {}
        launch = (rec.get("launch") or {}).get("t")
        err = server.approve_refusal(h, f"partial:{name}:{launch}", q.get("token"))
        if err:
            return dict(error=err)
        problem = X.partial_problem(rec, reason)
        if problem or name in server.EXP_PROCS:
            return dict(error=problem or "The start command is still running.")
        page = f"experiments/{name}/index.md"
        request = (f"The owner requested a partial result. Read {X.LABREL}/pages/guide/briefs/scoring.md and follow its partial scoring instructions. "
                   f"Score only {page}. Record it with experiment.py score {name} without --partial. The Lab already has the owner's reason.")
        previous = [rid for rid, grant in list(PARTIAL.items()) if grant[:2] == (name, launch)]
        if any(rid in server.RULE_LIVE for rid in previous):
            return dict(error="A partial scoring Hand is still running.")
        item = server.rules.put("worker", X.RULE_PARTIAL, page, request, model="opus", limit_s=X.SCORING_LIMIT_S, launch=launch, retry_failed=True)
        if not item:
            return dict(error="A partial scoring Hand has already been requested for this run.")
        for rid in previous:
            PARTIAL.pop(rid, None)
        PARTIAL[item["id"]] = (name, launch, reason.strip())
        return dict(ok=True)
    with server.EXP_LOCK:
        return X.change(queue)


def score_report(me, q):
    import server
    X = server.experiment
    name, launch, reason, surprises = q.get("score"), q.get("launch"), q.get("partial"), q.get("surprises")
    if not me or not isinstance(name, str) or not X.NAME.fullmatch(name) or not isinstance(surprises, list) or not all(isinstance(s, str) for s in surprises):
        return dict(error="Invalid scoring request.")
    with server.EXP_LOCK:
        if me["kind"] == "rule" and me["who"] == "worker" and reason is None and me.get("because") == X.RULE_PARTIAL:
            grant = PARTIAL.get(me["id"])
            if not grant or grant[:2] != (name, launch):
                return dict(error="No partial scoring request for this run.")
            reason = grant[2]
        elif me["kind"] != "turn" or me["who"] != "main" or reason is None or any(t.get("k") == "sent" and t.get("status") == "running" for t in server.ARCH_RUN.get("trace") or []):
            return dict(error="Only the owner or the Archmage can request partial scoring.")
        if name in server.EXP_PROCS:
            return dict(error="The start command is still running.")
        problem = X.record_scoring(name, surprises, partial=reason, launch=launch)
        if problem:
            return dict(error=problem)
        PARTIAL.pop(me["id"], None)
        return dict(ok=True)


def withdraw_approval(h, name, q):
    import seal
    import server
    with server.EXP_LOCK:
        click = seal.CLICKS.get(name)
        if not click:
            return dict(error="This approval has already ended.")
        err = server.approve_refusal(h, f"withdraw:{name}:{click['seal']}", q.get("token"))
        if err:
            return dict(error=err)
        seal.CLICKS.pop(name)
        server.experiment.approval_cut(name, click["ap"]["t"])
        return dict(ok=True)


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
    if not cmd or cmd != X.force_mark(rd):
        return dict(error=server.CMD_CHANGED)
    t0 = time.time()
    if server.lab_launch(name, (X.cost_mark(rd["argv"]), cmd)):   # the release goes with this one attempt and is kept nowhere
        return dict(ok=True)
    rec = X.load().get(name) or {}
    if ((rec.get("launch") or {}).get("t") or 0) >= t0:   # recorded, and the start itself failed
        return dict(error=f"The Lab could not start the command; {os.path.relpath(X.run_log(name), server.ROOT)} says why.")
    if X.force_mark(rec.get("ready") or {}) != cmd:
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
