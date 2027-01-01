"""Ask an advisor of the Lab a question and print the answer.

    python <Lab folder>/tools/ask.py librarian "<question>" [--depth shelf|search|survey] [--page <page>] [--by <who>]
    python <Lab folder>/tools/ask.py arithmancer "<question>" [--page <page>] [--by <who>]
    python <Lab folder>/tools/ask.py librarian --thread <id>        the answer to an earlier question, when it took long

The advisors are the Librarian (what is known, what a cited work says, whether an idea is new) and the Arithmancer
(a derivation, a symbol, whether a formula says what the text says). The question goes to the running Lab, which
starts the advisor in a run of its own, under the advisor's own limits, and keeps question and answer as a thread
under "Consultations" on the advisor's page. The tool waits for the answer (--wait seconds, 540 by default) and
prints it. When the answer takes longer, it prints the id of the thread and ends with code 3; call again with
--thread.

--depth is for the Librarian: shelf (only what is already in his Library, seconds), search (he may send one or two
Searchers to the web, minutes), survey (several Searchers and a page, longer). Without it he starts at the shelf and
goes as far as a search when the shelf does not answer.
--page names the page of the Lab the question is about: a path under pages/, or the folder name of an experiment. A page
that does not exist is refused. When the question is whether a conclusion of that page holds, the advisor ends with a line
"Ruling: fine", "Ruling: flag" or "Ruling: return", and an experiment's page shows it under its reviews as "consulted".
--by says who asks, as an id of the cast (worker for a Hand, a reviewer's id). Without it the tool takes it from the
environment the Lab gave the run: the Archmage's turn, a job, a rule run, an advisor's run; from a terminal it is "terminal".
"you" and "owner" are refused: the owner asks in the advisor's chat on the Lab's page.

The Lab must be running (`<Lab folder>/lab serve`). A consultation cannot start another consultation.
"""
import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import cast
import project
import rules

MAX_MESSAGE = 20000
DEPTHS = ("shelf", "search", "survey")


def port():
    env_port = os.environ.get("LAB_PORT")
    if env_port is not None and env_port != "":
        if not (env_port.isascii() and env_port.isdigit() and 1 <= int(env_port) <= 65535):
            raise SystemExit(f"Invalid LAB_PORT: {env_port!r}")
        return int(env_port)
    try:
        return int(json.load(open(os.path.join(project.STATE, "server.json"), encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return project.config()["port"]


class Offline(SystemExit):
    """No connection to the Lab. A refusal or a malformed reply is a different failure."""


def fetch(req, timeout):
    """urlopen of a request to the running Lab. In Claude Code's sandbox on Linux 127.0.0.1 is the command's own, so
    the request goes through the sandbox's proxy, which NO_PROXY would skip for that address."""
    p = urllib.parse.urlsplit(os.environ.get("HTTP_PROXY") or "")
    if sys.platform.startswith("linux") and os.environ.get("SANDBOX_RUNTIME") and p.hostname:
        req.set_proxy(p.netloc.rpartition("@")[2], "http")
        if p.username:
            req.add_header("Proxy-Authorization", "Basic " + base64.b64encode(urllib.parse.unquote(f"{p.username}:{p.password or ''}").encode()).decode())
    return urllib.request.urlopen(req, timeout=timeout)


def call(path, body=None, timeout=30, headers=None, at=None):
    req = urllib.request.Request(f"http://127.0.0.1:{at or port()}{path}", data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json", **(headers or {})})
    try:
        return json.loads(fetch(req, timeout).read())
    except (urllib.error.URLError, OSError, ValueError) as e:
        failure = Offline if isinstance(e, OSError) and not isinstance(e, urllib.error.HTTPError) else SystemExit
        raise failure(f"The Lab did not answer ({e}). This tool asks through the running Lab" + (". An agent cannot start it: tell the owner, and go on with what does not need the answer."
                 if os.environ.get("LAB_SENT_BY") else f": start it with `{project.LABREL}/lab serve`."))


def asker(by):
    """Who asks: --by, else what the environment of the caller says."""
    if by:
        return by
    if os.environ.get("LAB_ADVISOR"):
        return os.environ["LAB_ADVISOR"]
    if jid := os.environ.get("LAB_JOB"):
        return next((i.get("who") for i in rules.load() if i.get("kind") == "job" and i.get("id") == jid), None) or "job"
    if os.environ.get("LAB_SENT_BY") == "rule":
        return next((i.get("who") for i in rules.load() if i.get("id") == os.environ.get("LAB_RULE_RUN")), None) or "rule"
    if os.environ.get("LAB_SENT_BY") == "archmage":
        return "archmage"
    return "terminal"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Ask an advisor of the Lab.")
    ap.add_argument("advisor", choices=sorted(cast.ADVISORS))
    ap.add_argument("question", nargs="?")
    ap.add_argument("--depth", choices=DEPTHS, default=None)
    ap.add_argument("--page", default=None)
    ap.add_argument("--by", default=None)
    ap.add_argument("--wait", type=int, default=540, help="seconds to wait for the answer")
    ap.add_argument("--thread", default=None, help="print the answer of an earlier question")
    a = ap.parse_args()
    cid = cast.ADVISORS[a.advisor]
    if a.thread is None:
        if not a.question or not a.question.strip():
            ap.error("give the question in quotes")
        if len(a.question.strip()) > MAX_MESSAGE:
            ap.error(f"Shorten the question to {MAX_MESSAGE:,} characters or fewer.")
        if int(os.environ.get("LAB_ASK_DEPTH") or 0) >= 1:
            sys.exit("This run is itself a consultation, and a consultation cannot start another. Say in your answer what should be asked.")
        if os.environ.get("LAB_ADVISOR") == cid:
            sys.exit("An advisor does not ask itself.")
        d = call(f"/api/advisor/{cid}/ask", dict(question=a.question, depth=a.depth, page=a.page, by=asker(a.by)))
        if d.get("error"):
            sys.exit("Not asked: " + d["error"])
        a.thread = d["thread"]
    end = time.time() + max(0, a.wait)
    while True:
        d = call(f"/api/advisor/{cid}/thread/{a.thread}")
        if d.get("error"):
            sys.exit(d["error"])
        if not d.get("busy"):
            last = next((m for m in reversed(d.get("chat") or []) if m.get("role") != "you"), None)
            if last is None:
                sys.exit(f"There is no answer in thread {a.thread}.")
            print(last.get("text") or "")
            print(f"\n[{d.get('name')}, thread {a.thread}, asked by {d.get('by') or 'you'}; kept under Consultations on /cast/{cid}]")
            sys.exit(1 if last.get("error") else 0)
        if time.time() > end:
            print(f"{d.get('name')} is still working on it ({d.get('activity') or 'thinking'}). Get the answer later with:\n"
                  f"    python3 {project.LABREL}/tools/ask.py {a.advisor} --thread {a.thread}")
            sys.exit(3)
        time.sleep(2)
