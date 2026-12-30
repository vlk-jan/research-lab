"""The owner's "Send the reviewer" on an experiment page: the Lab starts the reviewer itself, as a rule run on that page.

    button(name, tag)     the button under a review that can be asked for, with a one-time token for this page and reviewer
    live(who, page)       his runs on this page that wait or go on, as the queue has them
    start(h, name, who, q)  the click: queues the run, once, or says why not

The request carries only the token: the page is the route's folder, and whether its review can be asked for, and in
which words, is what the Lab's own records say (server.sr_reviews).
"""
import threading

RULE = "asked for by you"
LOCK = threading.Lock()   # the look at the queue and the new entry, in one step


def button(name, tag):
    import server
    E, who = server.E, tag["again"]["who"]
    return (f'<div class="sr-go"><button type="button" data-name="{E(name)}" data-who="{E(who)}" data-token="{E(server.approve_token(f"review:{name}:{who}"))}">{"Run again" if tag["mark"] == "failed" else "Send the reviewer"}</button>'
            '<span class="form-msg muted small">The Lab starts the review.</span></div>')


def live(who, page):
    import server
    return [i for i in server.rules.load() if i.get("who") == who and i.get("page") == page and i.get("status") in ("waiting", "running")]


def start(h, name, who, q):
    import server
    X = server.experiment
    err = server.approve_refusal(h, f"review:{name}:{who}", q.get("token"))
    if err:
        return dict(error=err)
    with LOCK:
        st = X.status(name)
        again = next((t["again"] for t in server.sr_reviews(name, st, server.castlib.registry()) if (t.get("again") or {}).get("who") == who), None) if st["exists"] else None
        notes = X.audit_notes(st["launch"]) if again and who == "audit" else ""
        if not again or live(who, st["page"]) or not server.rules.put(who, RULE, st["page"], again["text"] + notes):
            return dict(error="This review cannot be asked for now: it waits or runs already, was made since the page was shown, or is not due. Load the page again.")
    return dict(ok=True)
