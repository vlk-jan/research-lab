"""The check before every step of a character that the Lab runs as a conversation of its own.

The server (server.py: arch_run for the Archmage, adv_run for an advisor, rule_cmd for every rule run) starts
Claude Code with this file as a hook, for that one run only:

    python guard.py <project root> <Lab folder from the root> <notes file> [<profile>] [<the app's folder>]

Claude Code runs it before every tool call of the session and gives it the call as JSON on standard input. A call made
by a subagent (a Hand, a reviewer, a Searcher) carries the field "agent_id"; a call made by the session itself does
not. Each profile is an allow-list: what is not on it is refused, and if the input cannot be read, the profile is not
known, or the check itself fails or takes longer than SECONDS, the call is refused.

    archmage (the default)   his own calls: reading, searching, starting helpers, a few commands (the Lab's work.py,
                             write.py, ask.py, line.py and send.py, and experiment.py status, among them). He does not do the work himself. Calls of a Hand pass; an advisor, a Searcher and the Chatelaine
                             keep the rules of their own runs (ADVISES), and any other reviewer writes only where it may in its own (reviewer_refusal).
    librarian                his own calls: reading and searching files, WebSearch and WebFetch, starting a Searcher
                             (subagent type "searcher"; also "web-fetch", through which Claude Code opens a web page)
                             and no other helper, searching files with grep, rg, find, cat, head, tail, wc, writing Markdown files inside
                             <Lab>/pages/library/, the Lab's tools (work.py, ask.py, discuss.py, library.py) and the
                             read-only git, ls and pwd. Calls of his helpers: reading, searching files and the web.
    arithmancer              her own calls: reading and searching files (also with grep, rg, find, cat, head, tail, wc), the Lab's tools (work.py, ask.py,
                             discuss.py, edit.py, which records what she finds in a check and changes no text, and notation.py, which
                             stores a change set of the notation page for the owner), the read-only git, ls and pwd; writing Markdown
                             drafts inside <Lab>/state/drafts/notation/ only. No other edits, no web, no helpers.
    duelist                  her own calls: reading and searching files (also with grep, rg, find, cat, head, tail, wc), the Lab's tools (work.py, ask.py,
                             discuss.py, propose.py), the read-only git, ls and pwd. No edits, no web, no helpers.
    librarian-check, arithmancer-check, duelist-check
                             the same for a run that a rule started, where the advisor writes a report as a reviewer:
                             in addition Markdown files inside <Lab>/pages/reviews/, `date`, and the Lab's page check.
    open                     everything, apart from the rule below: for a reviewer that a rule started, and for the
                             Archmage when "May do the work himself" is on.
    steward                  the Chatelaine's look: reading and searching files (also with grep, rg, find, cat, head,
                             tail, wc), the read-only git, ls, pwd and date, the Lab's tools work.py, chatelaine.py (check,
                             list), line.py list, commit.py status and experiment.py status, approved and flag list; writing
                             <Lab>/pages/open-items.md, and in <Lab>/pages/index.md only the section "Needs your attention".
                             No helpers, no web.
    reader                   the owl, the Writer and the Herald on Claude: Read, Grep and Glob, and only inside the project
                             (by the real path, so a link out of it is refused; a pattern may not be absolute, hold
                             a ~ or a .., and the folder before its first wildcard must lie inside. One brace list
                             of plain names is checked both literally and expanded; safe .venv, .git and node_modules
                             trees are skipped while counting matches). Read may also read files inside this project's
                             own Claude tool-results folder (no symlinks or ..). Nothing else, and no helpers.
    The advisors and the Chatelaine may also load a skill that stands in the project's own .claude/skills, and no other (skill_refusal).
    The advisors' and the Chatelaine's reading (an advisor's own and a Searcher's) and the words of their grep, rg, find,
    cat, head, tail, wc, ls and git stay inside the project the same way (with head, cat and grep also allowed on this
    project's own Claude tool-results files); what a pattern or a wildcard matches now is looked at too, and the options
    that follow links (grep -R, -S, rg -L, find -L, -H, -follow) are refused.

In every profile, and for the calls of every helper (a Hand, a reviewer, a Searcher), the steps of git that commit,
push, stage files, rewrite commits or throw work away are refused first (see "nobody but the owner commits" below):
the owner commits by pressing the button on the commit page, and an agent prepares a proposal with tools/commit.py.
Then the editing tools may not change a standing instruction: a brief, a lesson, cast.json, lab.json, schedules.json, the project's
CLAUDE.md and the files like it, any .claude folder of the project, or this guard (standing_refusal); nor the Lab's own code, the files of the project
that choose which copy of it runs, the log of the runs (<Lab>/state/log), or the folders of this guard's copy and of the notes (program_refusal), which also
refuses a shell line that writes any of these or a standing instruction. The owner changes them.

Of the tools of an MCP server (mcp__...) a run may use only those of the Lab's own (app/labmcp.py) whose command its profile
may run too (TYPED), from the Lab's dynamic MCP server (mcp_server.source == "dynamic"; a call that does not say so is refused); every other one is refused,
in every profile and for helpers as well. Valid calls are checked against app/tool_schema.py and then judged as the shell command
they stand for (command_form), by every rule here for a shell line.

What may leave the machine: in every profile, and for every helper, a WebSearch or WebFetch call is read first, and so is
what an advisor tells a Searcher. It is refused when its query, address or question contains an entry of the list
"private_words" of lab.json (whole words, upper and lower case alike, accents ignored). If lab.json cannot be read, web
calls are refused. tools/commit.py reads commit messages with the same private_word().

Ending with code 2 refuses the call, and what was written to standard error is shown to the agent. Every refusal is
also written to the notes file, which the server counts after the run. At the start of the session the same file gets
a line "armed": the server stops the run if that line is missing, since then Claude Code did not load the check.
"""
import ast
import collections
import fnmatch
import fcntl
import functools
import glob as globbing
import itertools
import json
import os
import re
import shlex
import signal
import stat
import string
import sys
import time
import unicodedata
import urllib.parse

# What the Archmage may call himself: reading, searching, planning, and starting or steering subagents.
READ = {"Read", "Grep", "Glob", "LS", "NotebookRead", "LSP", "WebFetch", "WebSearch", "ToolSearch", "ListAgents", "Skill"}
PLAN = {"TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "EnterPlanMode", "ExitPlanMode", "AskUserQuestion", "StructuredOutput", "EndConversation"}
STEER = {"SendMessage", "TaskStop", "TaskOutput", "Yield", "BashOutput"}
AGENT = {"Agent", "Task"}
BUILTIN_AGENTS = {"Explore", "Plan"}   # they read and change nothing
GIT_READ = {"status", "log", "diff", "show"}
UNQUOTED_BAD = set(";&|<>()$`\\{}\n\r")
GLOB = set("*?[]")


def words(cmd):
    """The words of one plain shell command, as a list, and whether a word has an unquoted wildcard.
    None if the command holds anything a shell would act on: a second command, a pipe, a redirection, a variable,
    a substitution, a brace list, an escape."""
    out, cur, quote, started, glob = [], "", None, False, False
    for ch in cmd:
        if quote == "'":
            if ch == "'":
                quote = None
            else:
                cur += ch
        elif quote == '"':
            if ch == '"':
                quote = None
            elif ch in "$`\\":
                return None, False
            else:
                cur += ch
        elif ch in "'\"":
            quote, started = ch, True
        elif ch in " \t":
            if started:
                out.append(cur)
            cur, started = "", False
        elif ch in UNQUOTED_BAD or ord(ch) < 32:
            return None, False
        else:
            glob = glob or ch in GLOB
            cur += ch; started = True
    if quote:
        return None, False
    if started:
        out.append(cur)
    return out, glob


def same(a, b):
    """Whether two paths name one file: equal after links are followed, or so says the file system. For an allowance:
    it never matches too much, so on a volume that ignores letter case another spelling passes only when the file exists."""
    a, b = os.path.realpath(a), os.path.realpath(b)
    try:
        return a == b or os.path.samefile(a, b)
    except OSError:
        return False


def inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    if path.startswith(folder + os.sep):
        return True
    up = os.path.dirname(path)
    while up != path:   # a folder above it that the file system calls the same as `folder`
        if same(up, folder):
            return True
        path, up = up, os.path.dirname(up)
    return False


def may_be(path, folder):
    """Whether path may be `folder` or lie inside it, on any volume: for a refusal, which may match too much. Letter case
    and Unicode forms are ignored on every platform, since a volume that ignores them (the Mac's) gives no other sign."""
    fold = lambda p: unicodedata.normalize("NFC", os.path.realpath(p)).casefold()  # noqa: E731
    if fold(path) == fold(folder) or fold(path).startswith(fold(folder) + os.sep) or same(path, folder) or inside(path, folder):
        return True
    # also by the names it is written with: .venv/bin/python is a link to an interpreter outside, and a write there replaces it
    gs = {fold(folder)} | {unicodedata.normalize("NFC", g).casefold() for g in named_as(folder) + [os.path.normpath(folder)]}
    return any(n == g or n.startswith(g + os.sep) for n in (unicodedata.normalize("NFC", x).casefold() for x in named_as(path) + [os.path.normpath(path)]) for g in gs) \
        or any(same(os.path.dirname(x), folder) or inside(os.path.dirname(x), folder) for x in named_as(path))


def named_as(path):
    """The path as named, its folder's links followed and its own not, and so each link it leads through in turn: a write
    replaces the link at a name or goes through it."""
    out = []
    for _ in range(40):   # as many links as the system follows
        out.append(os.path.normpath(os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))))
        try:   # a relative target is read from the link's real folder, and its own .. after a link in it as the system does: by the next round's realpath
            path = os.path.join(os.path.dirname(out[-1]), os.readlink(path))
        except OSError:
            break
    return out


def lab_file(full, rel, root, labrel):
    """Whether a run may write `full` as a file of the Lab's folder `rel` (pages/library, state/drafts/notation): the named
    file is not a link, nor is the Lab's top folder of it (pages, state), and by its real path it lies in that folder and in
    that top folder, so neither a linked page nor a linked folder leads out. A Lab reached through a link still passes."""
    lab = os.path.join(root, labrel)
    return not os.path.islink(full) and not os.path.islink(os.path.join(lab, rel.split("/")[0])) and inside(full, os.path.join(lab, rel)) and inside(full, os.path.join(lab, rel.split("/")[0]))


def bash(cmd, cwd, root, labrel):
    """None if the Archmage may run this command, else the reason he may not."""
    w, glob = words(cmd)
    if w is None:
        return "it is more than one plain command (a pipe, a redirection, a second command, a variable, a substitution or an escape)"
    if not w:
        return "it is empty"
    if w[0] in ("ls", "pwd"):
        return None
    if glob:
        return "it has a wildcard outside quotes"
    if w[0] == "git":
        if len(w) < 2 or w[1] not in GIT_READ:
            return "of git he may run only status, log, diff and show, with the word right after git"
        if any(a.startswith(("--ou", "--ext")) for a in w[2:]):
            return "that option of git writes a file or runs a program"
        return None
    if w[0] in ("python3", "python") and len(w) >= 2:
        tools = os.path.join(root, labrel, "tools")
        tool = os.path.realpath(os.path.join(cwd, w[1]))
        if tool in (os.path.realpath(os.path.join(tools, "work.py")), os.path.realpath(os.path.join(tools, "ask.py")), os.path.realpath(os.path.join(tools, "line.py")),
                    os.path.realpath(os.path.join(tools, "send.py"))):
            return None   # ask.py: a question to an advisor; line.py: suggestions on investigations (lines in the code), which the owner confirms; its only page write is merge moving the `Line:` row off a suggested one it folds away (it refuses confirmed ones); send.py: a job for a Hand, which the Lab runs on its own
        if tool == os.path.realpath(os.path.join(tools, "write.py")):
            drafts = os.path.join(root, labrel, "state", "drafts")
            for i, a in enumerate(w[2:], 2):
                if a == "--out":
                    out = os.path.join(cwd, w[i + 1]) if i + 1 < len(w) else ""
                    if not out or not inside(out, drafts) or not out.endswith((".md", ".txt")):
                        return f"the Writer's --out must be a .md or .txt file under {labrel}/state/drafts/ (or leave --out away and the text is printed)"
                elif a.startswith("--o"):
                    return "write the option as --out <file>"
            return None
        if tool == os.path.realpath(os.path.join(tools, "experiment.py")):   # status only prints; every other verb records or starts something
            if w[2:3] == ["status"] and len(w) <= 4 and not any(a.startswith("-") for a in w[3:]):
                return None
            if len(w) == 6 and w[2] == "score" and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", w[3]) and w[4] == "--partial" and w[5].strip():
                return None
            return "of experiment.py he may run only status <folder> or score <folder> --partial <reason> (send a Hand for anything else)"
    return "it is not one of the commands he may run"


def agent_types(root, labrel):
    """The subagent types of the cast that the Archmage may start (the Hand and the reviewers), from cast.json.
    A Searcher is not among them: only the Librarian sends Searchers, in a run where their searches are read first."""
    try:
        cast = json.load(open(os.path.join(root, labrel, "cast.json"), encoding="utf-8"))["cast"]
        return {c["subagent"] for c in cast if c.get("subagent") and c.get("kind") in ("worker", "reviewer")}
    except Exception:  # noqa: BLE001
        return set()


def judge(d, root, labrel):
    """("pass" | "allow" | "refuse", reason) for a call of the main agent."""
    name, inp = d.get("tool_name"), d.get("tool_input")
    inp = inp if isinstance(inp, dict) else {}
    if name in READ or name in PLAN or name in STEER:
        return "pass", ""
    if name in AGENT:
        t = inp.get("subagent_type")
        if isinstance(t, str) and t != "searcher" and (t in agent_types(root, labrel) or t in BUILTIN_AGENTS or t == "hand" or t.startswith("review-")):
            return "pass", ""
        return "refuse", f"he may start a Hand (subagent type \"hand\"), a reviewer (review-*), or Explore and Plan, which only read; not {t!r}"
    if name == "Bash":
        why = bash(str(inp.get("command") or ""), str(d.get("cwd") or root), root, labrel)
        return ("allow", "") if why is None else ("refuse", "this command is not allowed: " + why)
    return "refuse", f"the tool {name} changes things or is not on his list"


# ------------------------------------------------------------------ the advisors: the Librarian and the Arithmancer
ADV_READ = {"Read", "Grep", "Glob", "LS", "NotebookRead", "ToolSearch"}
WEB = {"WebSearch", "WebFetch"}
WRITE = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
HELPER = {"SubagentHandback"}   # how a helper delivers its report to the one who sent it
# Searching files is done with the shell in Claude Code 2.1.3xx (it has no Grep or Glob tool of its own), so an advisor
# may run these, each as one plain command. None of them writes; the options that would run a program are refused.
SEARCH = {"grep", "rg", "find", "cat", "head", "tail", "wc"}
SEARCH_BAD = {"find": ("-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls", "-follow"), "rg": ("--pre", "--pre-glob", "--hostname-bin", "--follow"),
              "grep": ("--dereference-recursive", "--dereference-files")}
LINKS = {"grep": "RS", "rg": "L", "find": "HL", "ls": "L"}   # short options that follow links, which may lead out of the project; also inside a group such as -rS
# "web-fetch" is the helper through which Claude Code 2.1.3xx opens a web page for a session; its WebFetch call is read like any other.
ADVISOR = {"librarian": dict(name="the Librarian", does="he reads, searches and keeps the Library", web=True, helpers={"searcher", "web-fetch"}, write=("library",), tools=("work.py", "ask.py", "discuss.py", "library.py")),
           "arithmancer": dict(name="the Arithmancer", does="she reads, derives and proposes; the notation page is written by the Lab when the owner presses Adopt or Agree", web=False, helpers=set(), write=(),
                               drafts="state/drafts/notation", tools=("work.py", "ask.py", "discuss.py", "edit.py", "notation.py")),
           "duelist": dict(name="the Duelist", does="she reads, tests a claim and proposes the smallest run that would settle a rival; she changes no file and starts nothing", web=False,
                           helpers=set(), write=(), tools=("work.py", "ask.py", "discuss.py", "propose.py"))}
SEP = r"(?:\s|[+_.\-/]|%20)+"


def plainer(text):
    """Lower case, without accents: "Dvořák" and "dvorak" are the same word."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(ch)).casefold()


def strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield from strings(k)
            yield from strings(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from strings(v)


def once(pairs):
    """An object of lab.json, read with each key once, as the server does: json keeps the last of a repeated key."""
    if len(dict(pairs)) < len(pairs):
        raise ValueError("a key is written twice in one object")
    return dict(pairs)


def private_word(inp, root, labrel):
    """The first entry of private_words (lab.json) that a web call, or the message of a commit, contains, or None. Raises when lab.json cannot be
    read or the list is not a list of words: the caller then refuses the call."""
    return next(private_matches(inp, os.path.join(root, labrel, "lab.json")), None)


def private_matches(inp, path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f, object_pairs_hook=once)
    if not isinstance(cfg, dict):
        raise ValueError("lab.json must contain an object")
    words = cfg.get("private_words", [])
    if not isinstance(words, list) or not all(isinstance(w, str) and w.strip() for w in words):
        raise ValueError("private_words is not a list of words")
    raw = " ".join(strings(inp))
    text = plainer(raw + " " + urllib.parse.unquote_plus(raw))
    for w in words:
        parts = [re.escape(p) for p in plainer(w).split()]
        if parts and re.search(r"(?<![a-z0-9])" + SEP.join(parts) + r"(?![a-z0-9])", text):
            yield w.strip()


def web(inp, root, labrel):
    try:
        hit = private_word(inp, root, labrel)
    except Exception as e:  # noqa: BLE001
        return "refuse", f"the list of private words in {labrel}/lab.json could not be read ({e!r}), so nothing is sent out", "private"
    if hit:
        return "refuse", (f"this would send the private word \u201c{hit}\u201d out of the machine. Search by title, authors and technical terms only: "
                          "never the owner's name, the project's name or text of ours that is not published"), "private"
    return "allow", "", ""


def bash_advisor(cmd, cwd, root, labrel, p, check):
    """None if an advisor may run this command, else the reason not."""
    w, glob = words(cmd)
    if w is None:
        return ("it is more than one plain command (a pipe, a redirection, a second command, a variable, a substitution or an escape)"
                + ("; a text with a backslash or a dollar sign, such as a formula, must stand in single quotes" if "\\" in cmd or "$" in cmd else ""))
    if not w:
        return "it is empty"
    if w[0] in SEARCH or w[0] in ("ls", "git"):   # what they read stays in the project: no word, nor the value of an option, names a place outside it
        # every tail of a short option may be a glued value (-rf/etc/hosts), and the shell expands a wildcard before the command runs
        allow_tr = w[0] in ("head", "cat", "grep")
        out = next((a for a in w[1:] for v in ([a.split("=", 1)[-1]] if a.startswith("--") else [a[i:] for i in range(2, len(a))] if a.startswith("-") else [a])
                    if (leads_out(v, cwd, root) and not (allow_tr and own_tool_result(v, cwd, root)))
                    or any(leads_out(m, cwd, root) and not (allow_tr and own_tool_result(m, cwd, root)) for m in globbing.glob(os.path.join(cwd, v)))), None)
        if out:
            return f"{out} names a place outside the project (a path from /, ~, .. or through a link); a text to search for that begins with / can be written without it"
    if w[0] == "pwd":
        return None
    if w[0] in SEARCH or w[0] == "ls":   # a long option may be cut short (grep --dere)
        bad = [a for a in w[1:] if any(b == a.split("=")[0] or (a.startswith("--") and len(a.split("=")[0]) > 2 and b.startswith(a.split("=")[0])) for b in SEARCH_BAD.get(w[0], ()))
               or (a[:1] == "-" and a[1:2] != "-" and set(a[1:]) & set(LINKS.get(w[0], "")))]
        return f"the option {bad[0]} runs a program, changes files or follows links" if bad else None
    if glob:
        return "it has a wildcard outside quotes"
    if w[0] == "git":
        if len(w) < 2 or w[1] not in GIT_READ:
            return "of git only status, log, diff and show are allowed, with the word right after git"
        if any(a.startswith(("--ou", "--ext")) for a in w[2:]):
            return "that option of git writes a file or runs a program"
        return None
    real = lambda rel: os.path.realpath(os.path.join(root, labrel, rel))  # noqa: E731
    if w[0] in ("python3", "python") and len(w) >= 2 and os.path.realpath(os.path.join(cwd, w[1])) in [real("tools/" + t) for t in p["tools"]]:
        return None
    if check:   # a report is being written: the date, and the check of the pages
        if w[0] == "date" and all(a.startswith("+") for a in w[1:]):
            return None
        first = os.path.realpath(os.path.join(cwd, w[0]))
        if (first == real("lab") and w[1:] == ["check"]) or (first == real("run.sh") and w[1:] == ["--check"]):
            return None
    return "it is not one of the commands on the list"


def skill_refusal(inp, root):
    """Why a call of the tool Skill is refused, or None: only a skill that stands in the project's own .claude/skills, which the
    owner changes. Claude Code's own skills may start helpers and commands that are on no list here."""
    name = str(inp.get("skill") or "")
    path = os.path.join(".claude", "skills", name, "SKILL.md")
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name) and os.path.isfile(os.path.join(root, path)) and not leads_out(path, root, root):
        return None
    return f"{name or 'that'} is not a skill of the project's .claude/skills"


def judge_advisor(d, root, labrel, profile):
    """("pass" | "allow" | "refuse", reason, kind of refusal) for a call in an advisor's run, his own or a helper's."""
    who, _, mode = profile.partition("-")
    p, check = ADVISOR[who], mode == "check"
    name, inp = d.get("tool_name"), d.get("tool_input")
    inp = inp if isinstance(inp, dict) else {}
    if name in WEB:
        return ("allow", "", "") if p["web"] else ("refuse", "the web is not on the list", "")   # main() has looked for private words
    why = read_refusal(name, inp, str(d.get("cwd") or root), root) if name in ADV_READ else None   # his own reading and a Searcher's stay in the project
    if why:
        return "refuse", why, ""
    if isinstance(d.get("agent_id"), str) and d["agent_id"]:   # a helper: a Searcher. It reads and searches, and changes nothing.
        return ("pass", "", "") if name in ADV_READ or name in PLAN or name in HELPER else ("refuse", f"a Searcher only reads and searches; the tool {name} is not on its list", "")
    if name in ADV_READ or name in PLAN or name in STEER or name in HELPER:
        return "pass", "", ""
    if name == "Skill":
        why = skill_refusal(inp, root)
        return ("pass", "", "") if why is None else ("refuse", why, "")
    if name in AGENT:
        t = inp.get("subagent_type")
        if isinstance(t, str) and t in p["helpers"]:
            return web(inp, root, labrel)   # what a helper is told becomes what it searches for: it is read like a search
        return "refuse", ("the only helpers are a Searcher (subagent type \"searcher\"), which reads and searches the web, and \"web-fetch\", which opens one web page" if p["helpers"] else "no helpers are on the list") + f"; not {t!r}", ""
    if name in WRITE:
        paths = [full for _, full in targets(d, root)]   # each field on its own: a decoy in one may not carry the other
        folders = ["pages/" + f for f in p["write"] + (("reviews",) if check else ())]
        if p.get("drafts"):   # the Arithmancer's drafts of the notation page, which tools/notation.py turns into a change set for the owner
            folders.append(p["drafts"])
        if paths and all(full.endswith(".md") and "." not in os.path.basename(full)[:-3] and any(lab_file(full, f, root, labrel) for f in folders) for full in paths):
            return "allow", "", ""
        where = " or ".join([f"{labrel}/pages/{f}/" for f in p["write"] + (("reviews",) if check else ())] + ([f"{labrel}/{p['drafts']}/"] if p.get("drafts") else []))
        return "refuse", (f"only Markdown files inside {where} may be written, with no decimal point in the name" if where else "no file may be changed"), ""
    if name == "Bash":
        why = bash_advisor(str(inp.get("command") or ""), str(d.get("cwd") or root), root, labrel, p, check)
        return ("allow", "", "") if why is None else ("refuse", "this command is not allowed: " + why, "")
    return "refuse", f"the tool {name} is not on the list", ""


# the agent types that are an advisor or his helper wherever they were started: in the Archmage's turn, or by a Hand of his, they keep these rules
ADVISES = {"review-citations": "librarian-check", "review-proof": "arithmancer-check", "review-skeptic": "duelist-check", "searcher": "librarian", "web-fetch": "librarian",
           "review-steward": "steward"}


def agent_of(d):   # the agent type of a call as the rules compare it
    return str(d.get("agent_type") or "").strip().casefold()


# the typed tools of the Lab's own server (app/labmcp.py) that a run under each profile may use, by the beginnings of their
# names: those whose command its Bash rules above and below allow too
TYPED = {"archmage": ("work", "ask", "line", "send", "write", "experiment_status"),
         "steward": ("work", "chatelaine", "line_list", "experiment_status", "experiment_approved", "experiment_flag_list"),
         **{who + mode: tuple(t[:-3] for t in p["tools"]) + (("algebra_check",) if who == "arithmancer" else ())
            for who, p in ADVISOR.items() for mode in ("", "-check")}}

# each of those tools: its command, and the fields that stand on its line without a name. Mirrors app/tool_schema.py for
# standalone lookups; app/labmcp.py and app/tool_schema.py are also loaded lazily on mcp__* calls.
LAB_TOOLS = {
    "machine_status": ("machine.py", "machine job"), "machine_log": ("machine.py", "machine experiment path"), "machine_fetch": ("machine.py", "machine experiment path"),
    "work": ("work.py", "status name"), "ask": ("ask.py", "advisor question"), "write": ("write.py", "task"),
    "send_hand": ("send.py hand", "name brief"), "send_continue": ("send.py continue", "job message"), "send_list": ("send.py list", ""), "send_status": ("send.py status", "job"),
    "discuss_add": ("discuss.py add", "advisor title"), "discuss_list": ("discuss.py list", "advisor"), "discuss_done": ("discuss.py done", "item"),
    "line_list": ("line.py list", ""), "line_propose": ("line.py propose", "title"), "line_assign": ("line.py assign", "experiment line"),
    "line_close_proposal": ("line.py close-proposal", "line reason"), "line_merge": ("line.py merge", "keep fold"),
    "library_check": ("library.py check", ""), "library_found": ("library.py found", "work"),
    "edit_finding": ("edit.py finding", "check"), "edit_equation": ("edit.py equation", "check"), "edit_symbol": ("edit.py symbol", "check"), "look_finding": ("look.py finding", "check"),
    "propose_experiment": ("propose.py experiment", ""), "propose_list": ("propose.py list", ""),
    "notation_check": ("notation.py check", ""), "notation_propose": ("notation.py propose", ""), "notation_list": ("notation.py list", ""), "notation_show": ("notation.py show", "change"),
    "experiment_status": ("experiment.py status", "experiment"), "experiment_approved": ("experiment.py approved", "experiment"), "experiment_estimate": ("experiment.py estimate", "experiment"),
    "experiment_needs": ("experiment.py needs", "family"), "experiment_family": ("experiment.py family", "experiment family"), "experiment_flag_list": ("experiment.py flag list", ""),
    "experiment_flag_add": ("experiment.py flag add", ""), "experiment_flag_edit": ("experiment.py flag edit", "flag"), "experiment_flag_close": ("experiment.py flag", "flag state reason"),
    "experiment_stuck": ("experiment.py stuck", "experiment text"), "experiment_settle": ("experiment.py settle", "experiment"),
    "commit_finding": ("commit.py finding", "title"), "commit_findings": ("commit.py findings", ""), "chatelaine_check": ("chatelaine.py check", ""), "chatelaine_list": ("chatelaine.py list", ""),
    "algebra_check": ("algebra.py", "op"),
}


MCP_PROFILES = frozenset(("archmage", "open", "steward", "reader", "librarian", "librarian-check",
                          "arithmancer", "arithmancer-check", "duelist", "duelist-check"))
MCP_NAME = re.compile(r"[a-z0-9_-]+")
MCP_TOOL = re.compile(r"[A-Za-z0-9_.:-]+")
MCP_CMD_BAD = set(";&|<>()$`\\{}\n\r\0")


def _valid_dynamic_mcp_server(d, expected_name):
    """Require an exact dynamic server descriptor with no extra fields. A call without one names no server: Claude Code before
    2.1.274 leaves it out, and the name in the tool alone can be copied."""
    srv = d.get("mcp_server")
    if not isinstance(srv, dict) or set(srv) != {"name", "source"}:
        return False
    return type(srv["source"]) is str and srv["source"] == "dynamic" and type(srv["name"]) is str and srv["name"] == expected_name


def external_mcp_servers(raw):
    """Valid external mcp_servers entries from lab.json; invalid entries are dropped (never failing open)."""
    val = raw.get("mcp_servers") if isinstance(raw, dict) else None
    if not isinstance(val, dict):
        return {}
    out = {}
    for name, spec in val.items():
        if not isinstance(name, str) or name == "lab" or "__" in name or not MCP_NAME.fullmatch(name):
            continue
        if not isinstance(spec, dict) or set(spec) - {"command", "url", "profiles", "tools"}:
            continue
        has_cmd, has_url = "command" in spec, "url" in spec
        if has_cmd == has_url:
            continue
        if has_cmd:
            cmd = spec["command"]
            if not isinstance(cmd, list) or not cmd or not all(
                isinstance(x, str) and x and not any(ord(c) < 32 or ord(c) == 127 or c in MCP_CMD_BAD for c in x)
                for x in cmd
            ):
                continue
            exe = cmd[0]
            if not exe.startswith("/") or ".." in exe.split("/") or any(c.isspace() or c in "*?[]" for c in exe):
                continue
        else:
            url = spec["url"]
            parsed = urllib.parse.urlsplit(url) if isinstance(url, str) else None
            if (
                not isinstance(url, str)
                or not url.startswith("https://")
                or parsed.scheme != "https"
                or not parsed.hostname
                or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url)
            ):
                continue
        profs, tools = spec.get("profiles"), spec.get("tools")
        if not isinstance(profs, list) or not profs or not all(isinstance(p, str) and p in MCP_PROFILES for p in profs):
            continue
        if not isinstance(tools, list) or not tools or not all(isinstance(t, str) and t and "*" not in t and MCP_TOOL.fullmatch(t) for t in tools):
            continue
        out[name] = dict(profiles=frozenset(profs), tools=frozenset(tools))
    return out


def typed(tool, profile):
    """Whether a run under this profile may use this tool of an MCP server."""
    name = tool.removeprefix("mcp__lab__")
    if name == tool or name not in LAB_TOOLS:
        return False
    if name == "algebra_check":
        return profile in ("arithmancer", "arithmancer-check")
    return profile == "open" or any(name == t or name.startswith(t + "_") for t in TYPED.get(profile, ()))


def typed_names(*profiles):   # for a refusal: the typed tools that every one of these profiles may use
    return ", ".join(t for t in ("mcp__lab__" + n for n in LAB_TOOLS) if all(typed(t, p) for p in profiles))


def _load_typed_modules(root, labrel, app):
    """Load app/labmcp.py and app/tool_schema.py lazily when checking an mcp__* call. The copy of this guard that a run is
    given loads those that were copied with it, never the app's, which agents may edit where lab_is_project is true."""
    mine = os.path.abspath(__file__)
    if os.path.basename(mine) == "guard_run.py":
        app = os.path.dirname(mine)
    if not app:
        return None, None
    os.environ.setdefault("LAB_DIR", os.path.join(root, labrel))
    for sub in ("tools", "app"):
        folder = os.path.join(app, sub)
        if os.path.isdir(folder) and folder not in sys.path:
            sys.path.insert(0, folder)
    import labmcp
    import tool_schema
    return labmcp, tool_schema


def _shell_to_typed_local(script, rest, profile):
    """Fallback mapping using LAB_TOOLS and typed() when app/labmcp.py is not loaded."""
    if not script or profile == "open":
        return None
    best_name, best_len = None, -1
    for name, (command, _) in LAB_TOOLS.items():
        if not typed("mcp__lab__" + name, profile):
            continue
        parts = command.split()
        if parts[0] != script:
            continue
        sub = parts[1:]
        if sub:
            if len(rest) >= len(sub) and rest[:len(sub)] == sub:
                if name == "experiment_flag_close" and rest[1:2] in (["list"], ["add"], ["edit"]):
                    continue
                if len(sub) > best_len:
                    best_name, best_len = name, len(sub)
        elif best_len < 0:
            best_name, best_len = name, 0
    return f"mcp__lab__{best_name}" if best_name else None


def typed_only_refusal(cmd, cwd, root, labrel, profile, session, app):
    """When LAB_TYPED_TOOLS_ONLY=1, refuse plain shell calls to Lab tools covered by an allowed mcp__lab__* tool."""
    if os.environ.get("LAB_TYPED_TOOLS_ONLY") != "1":
        return None
    if profile not in ("archmage", "steward") and not (profile.partition("-")[0] in ADVISOR and profile.partition("-")[2] in ("", "check")):
        return None
    w, glob = words(cmd)
    if not w or glob or w[0] not in ("python3", "python") or len(w) < 2:
        return None
    tools_dir = os.path.realpath(os.path.join(root, labrel, "tools"))
    tool_path = os.path.realpath(os.path.join(cwd, w[1]))
    if os.path.dirname(tool_path) != tools_dir:
        return None
    script, rest = os.path.basename(tool_path), w[2:]
    try:
        labmcp_mod, _ = _load_typed_modules(root, labrel, app)
    except Exception:  # noqa: BLE001
        labmcp_mod = None
    if labmcp_mod is not None:
        mapped = labmcp_mod.shell_to_typed(script, rest, profile)
        if mapped and session != profile and not labmcp_mod.shell_to_typed(script, rest, session):
            mapped = None
    else:
        mapped = _shell_to_typed_local(script, rest, profile)
        if mapped and session != profile and not typed(mapped, session):
            mapped = None
    if not mapped:
        return None
    return f"typed-tool mode (LAB_TYPED_TOOLS_ONLY=1) is active: use {mapped} instead of calling {labrel}/tools/{script} through the shell"


def _typed_path_bad(value, root, labrel):
    """Check a path-typed argument against root and <root>/<labrel>/pages."""
    if not isinstance(value, str) or value != value.strip() or os.path.isabs(value) or ".." in value.split("/"):
        return True
    pages = os.path.join(root, labrel, "pages")
    bases = (root, pages, os.path.join(pages, "experiments"))
    return not all(same(p, root) or inside(p, root) for p in (os.path.join(b, value) for b in bases))


def _typed_paths_problem(name, args, root, labrel, tool_schema):
    """Validate path-typed fields against root (and labrel) in addition to tool_schema.problem."""
    fields = tool_schema.TOOLS[name][4]
    for key, val in args.items():
        spec = fields.get(key) or {}
        if spec.get("path") and _typed_path_bad(val, root, labrel):
            return f"{key} is not a path in the project (from its top, no .., no link that leads out)"
        if spec.get("type") == "array" and isinstance(spec.get("items"), dict) and spec["items"].get("path") and isinstance(val, list):
            for item in val:
                if _typed_path_bad(item, root, labrel):
                    return f"{key} is not a path in the project (from its top, no .., no link that leads out)"
    return None


def command_form(d, root, labrel):
    """The call of a typed tool as the call of the shell line it stands for, for the rules to judge. A field the tool does not
    have becomes an option too. Who calls is not on the line (the server adds it), nor is the text of a notation page, which the command
    reads from its standard input. The server runs the command at the top of the project, whatever folder the session is in."""
    if not isinstance(d.get("tool_input"), dict):
        raise ValueError("tool_input must be an object")
    name, args = d["tool_name"].removeprefix("mcp__lab__"), dict(d["tool_input"])
    command, bare = LAB_TOOLS[name]
    if name in ("machine_log", "machine_fetch"):
        line = [os.path.join(labrel, "tools", command), str(args.pop("machine")), "--" + name.removeprefix("machine_"), str(args.pop("experiment")), str(args.pop("path"))]
    else:
        line = [os.path.join(labrel, "tools", command.split()[0]), *command.split()[1:]] + [str(args.pop(k)) for k in bare.split() if k in args]
    for k, v in args.items():
        at = "--" + k.replace("_", "-")
        if k == "text" and name.startswith("notation"):
            line += ["--from", "-"]
        elif k == "from" and isinstance(v, list):
            line += [at, *map(str, v)]
        elif isinstance(v, list):
            line += [w for x in v for w in ([at, *map(str, x)] if isinstance(x, list) else [f"{at}={x}"])]
        elif v is not False:
            line.append(at if v is True else f"{at}={v}")
    return dict(d, tool_name="Bash", tool_input=dict(command=shlex.join(["python3", *line])), cwd=root)


# ------------------------------------------------------------------ the Chatelaine: her page, and one section of the home page
ATTENTION = "Needs your attention"


def outside_section(text, head=ATTENTION):
    """The text of a page without the section `## <head>` (its heading kept): what she may not change."""
    m = re.search(rf"^## +{re.escape(head)}[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return text if not m else text[:m.start(1)] + "\0" + text[m.end(1):]


def steward_write(d, root, labrel):
    """None when this change of a file is hers to make, else the reason."""
    name, inp = d.get("tool_name"), d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
    paths = [full for _, full in targets(d, root)]   # each field on its own, as for the advisors
    items, home = os.path.realpath(os.path.join(root, labrel, "pages", "open-items.md")), os.path.realpath(os.path.join(root, labrel, "pages", "index.md"))
    ok = name in ("Write", "Edit", "MultiEdit") and paths and all(lab_file(p, "pages", root, labrel) for p in paths)
    if ok and all(same(p, items) for p in paths):
        return None
    if not ok or not all(same(p, home) for p in paths):
        return f"she may change only {labrel}/pages/open-items.md and the section \"{ATTENTION}\" of {labrel}/pages/index.md"
    try:
        cur = open(home, encoding="utf-8").read()
    except OSError:
        return f"{labrel}/pages/index.md could not be read"
    if name == "Write":
        new = str(inp.get("content") or "")
    else:
        new = cur
        for e in (inp.get("edits") if name == "MultiEdit" else [inp]) or []:
            old_s, new_s = str(e.get("old_string") or ""), str(e.get("new_string") or "")
            if not old_s or old_s not in new:
                return "the text to replace is not in the page as it is now"
            new = new.replace(old_s, new_s) if e.get("replace_all") else new.replace(old_s, new_s, 1)
    if outside_section(new) != outside_section(cur):
        return f"the change reaches outside the section \"{ATTENTION}\" of the home page"
    return None


def steward_bash(cmd, cwd, root, labrel):
    w, glob = words(cmd)
    if w is None:
        return "it is more than one plain command (a pipe, a redirection, a second command, a variable, a substitution or an escape)"
    if not w:
        return "it is empty"
    if w[0] in SEARCH or w[0] in ("ls", "pwd", "git"):   # she reads as the advisors do: inside the project only
        return bash_advisor(cmd, cwd, root, labrel, None, False)
    if w[0] == "date" and all(a.startswith("+") for a in w[1:]):
        return None
    if glob:
        return "it has a wildcard outside quotes"
    if w[0] in ("python3", "python") and len(w) >= 2:
        tool = os.path.realpath(os.path.join(cwd, w[1]))
        t = lambda n: os.path.realpath(os.path.join(root, labrel, "tools", n))  # noqa: E731
        rest = w[2:]
        if tool == t("work.py") or (tool == t("chatelaine.py") and rest[:1] in (["check"], ["list"])) or (tool == t("line.py") and rest[:1] == ["list"]) \
                or (tool == t("commit.py") and rest[:1] == ["status"]) or (tool == t("experiment.py") and (rest[:1] in (["status"], ["approved"]) or rest[:2] == ["flag", "list"])):
            return None
    return "it is not one of the commands on her list"


def judge_steward(d, root, labrel):
    name, inp = d.get("tool_name"), d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
    why = read_refusal(name, inp, str(d.get("cwd") or root), root) if name in ADV_READ else None
    if why:
        return "refuse", why
    if name in ADV_READ or name in PLAN or name in STEER or name in HELPER:
        return "pass", ""
    if name == "Skill":
        why = skill_refusal(inp, root)
        return ("pass", "") if why is None else ("refuse", why)
    if name in WRITE:
        why = steward_write(d, root, labrel)
        return ("allow", "") if why is None else ("refuse", why)
    if name == "Bash":
        why = steward_bash(str(inp.get("command") or ""), str(d.get("cwd") or root), root, labrel)
        return ("allow", "") if why is None else ("refuse", "this command is not allowed: " + why)
    return "refuse", f"the tool {name} is not on her list (no helpers, no web)"


def reader_refusal(d, root):
    """None when a call may go on under the profile reader, else the reason."""
    name, inp = d.get("tool_name"), d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
    if name == "StructuredOutput":   # how a call with a JSON schema gives its answer
        return None
    if name not in ("Read", "Grep", "Glob"):
        return f"the tool {name} is not one that only reads"
    return read_refusal(name, inp, str(d.get("cwd") or root), root)


def leads_out(p, cwd, root):
    """Whether a path, or a pattern with wildcards, taken from cwd may name a file outside the project: by ~, by .., or
    because the path or the folder before its first wildcard lies outside once every link is followed. What a wildcard
    matches is not looked at here, so a link under one is not seen; read_refusal and bash_advisor expand the wildcards
    first and ask about each match. bash_advisor refuses the options with which a search follows the links it meets."""
    pre = re.split(r"[*?\[]", p)[0]
    return p.startswith("~") or ".." in re.split(r"[\\/]", p) or not all(same(f, root) or inside(f, root) for f in (os.path.join(cwd, p), os.path.join(cwd, pre if pre == p else pre[:pre.rfind("/") + 1])))


SKIP_DIRS = frozenset({".venv", ".git", "node_modules"})


def claude_project_names(root):
    """The folder names Claude Code uses under ~/.claude/projects for this project root."""
    return {re.sub(r"[^A-Za-z0-9-]", "-", os.path.normpath(r)) for r in (os.path.abspath(root), os.path.realpath(root))}


def own_tool_result(p, cwd, root):
    """Whether p names a path inside this project's own Claude tool-results folder, with no .., wildcard or symlink."""
    if not p or "\0" in p or any(ch in p for ch in "*?[]") or ".." in re.split(r"[\\/]", p):
        return False
    if p.startswith("~") and not p.startswith("~/"):
        return False
    full = os.path.normpath(os.path.join(cwd, os.path.expanduser(p) if p.startswith("~/") else p))
    bases = (os.path.normpath(os.path.abspath(CLAUDE_PROJECTS)), os.path.realpath(CLAUDE_PROJECTS))
    base = next((b for b in bases if full.startswith(b + os.sep)), None)
    if base is None or os.path.islink(base):
        return False
    parts = full[len(base) + 1:].split(os.sep)
    if len(parts) < 3 or parts[0] not in claude_project_names(root):
        return False
    try:
        idx = parts.index("tool-results", 1)
    except ValueError:
        return False
    if idx >= len(parts) - 1 or any(x.casefold() == "memory" for x in parts[1:idx]):
        return False
    cur = base
    for part in parts:
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return False
    tr_dir = os.path.join(base, *parts[:idx + 1])
    if os.path.lexists(tr_dir) and not os.path.isdir(tr_dir):
        return False
    return inside(full, tr_dir)


def dir_has_outside_link(folder, root, limit=50000):
    """Whether folder itself is a symlink or contains any symlink leading outside root (or too many entries to verify)."""
    if os.path.islink(folder):
        return True
    stack, seen = [folder], 0
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    seen += 1
                    if seen > limit:
                        return True
                    if entry.is_symlink():
                        if leads_out(entry.path, root, root):
                            return True
                    elif entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
        except OSError:
            return True
    return False


def _walk_glob(folder, segs, root, seen=frozenset(), dir_only=False):
    """Yield paths under folder matching glob segments segs, skipping safe .venv/.git/node_modules trees."""
    if not segs:
        if not dir_only or os.path.isdir(folder):
            yield folder
        return
    head, tail = segs[0], segs[1:]
    if head == "**":
        try:
            st = os.stat(folder)
            key = (st.st_dev, st.st_ino)
        except OSError:
            return
        if key in seen:
            return
        seen = seen | {key}
        if tail:
            yield from _walk_glob(folder, tail, root, seen, dir_only)
        else:
            yield folder
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            return
        for entry in entries:
            if entry.name in SKIP_DIRS and not entry.is_symlink() and entry.is_dir(follow_symlinks=False) and not dir_has_outside_link(entry.path, root):
                continue
            if entry.is_dir(follow_symlinks=True):
                yield from _walk_glob(entry.path, segs, root, seen, dir_only)
            elif not tail and not dir_only:
                yield entry.path
        return
    if not any(ch in head for ch in "*?["):
        child = os.path.join(folder, head)
        if not os.path.lexists(child):
            return
        if tail:
            if head in SKIP_DIRS and not os.path.islink(child) and os.path.isdir(child) and not dir_has_outside_link(child, root):
                return
            if os.path.isdir(child):
                yield from _walk_glob(child, tail, root, seen, dir_only)
        elif not dir_only or os.path.isdir(child):
            yield child
        return
    try:
        with os.scandir(folder) as it:
            entries = list(it)
    except OSError:
        return
    for entry in entries:
        if not fnmatch.fnmatchcase(entry.name, head):
            continue
        if tail:
            if entry.name in SKIP_DIRS and not entry.is_symlink() and entry.is_dir(follow_symlinks=False) and not dir_has_outside_link(entry.path, root):
                continue
            if entry.is_dir(follow_symlinks=True):
                yield from _walk_glob(entry.path, tail, root, seen, dir_only)
        elif not dir_only or entry.is_dir(follow_symlinks=True):
            yield entry.path


def _iter_pattern_hits(base, q, root):
    """Yield matches for one pattern q under base, skipping safe .venv/.git/node_modules directories."""
    if not q:
        return
    if "/" not in q and "\\" not in q and "**" not in q:
        yield from globbing.iglob(os.path.join(globbing.escape(base), q), recursive=True, include_hidden=True)
        return
    raw_segs = [s for s in re.split(r"[\\/]", q) if s and s != "."]
    segs = [s for i, s in enumerate(raw_segs) if not (s == "**" and i > 0 and raw_segs[i - 1] == "**")]
    if not segs:
        return
    yield from _walk_glob(base, segs, root, dir_only=q.endswith(("/", "\\")))


def read_refusal(name, inp, cwd, root):
    """Why a call of a tool that reads (Read, Grep, Glob, LS, NotebookRead) may reach outside the project, or None.
    For the reader and the advisors."""
    for k in ("file_path", "path", "notebook_path"):
        p = inp.get(k)
        if p is not None and leads_out(str(p), cwd, root):
            if name == "Read" and k == "file_path" and own_tool_result(str(p), cwd, root):
                continue
            return f"{p} is outside the project"
    for k in ("pattern", "glob") if name == "Glob" else ("glob",):   # Grep's pattern is a regular expression, not a path
        p, base = str(inp.get(k) or ""), os.path.join(cwd, str(inp.get("path") or ""))
        patterns = [p]
        if "{" in p or "}" in p:
            # One list of plain names bounds the number of walks. The tool may also take the braces literally.
            m = re.fullmatch(r"([a-zA-Z0-9_./*?-]*)\{([a-zA-Z0-9_.-]+(?:,[a-zA-Z0-9_.-]+){1,7})\}([a-zA-Z0-9_./*?-]*)", p)
            # A wildcard directory can walk a link without ever yielding a match to check.
            if not m or "**" in p or re.search(r"[*?]", os.path.dirname(p)):
                return f"the pattern {p} may reach outside the project"
            patterns.extend(m[1] + part + m[3] for part in m[2].split(","))
        if any(os.path.isabs(q) or q.startswith(("/", "\\")) or "~" in q or ".." in q or leads_out(q, base, root) for q in patterns):
            return f"the pattern {p} may reach outside the project"
        # A wildcard before the first folder ([s]ecret_dir/x) hides a link from the test above. Share the limit across choices.
        hits = (h for q in patterns for h in _iter_pattern_hits(base, q, root))
        if any(i == 5000 or leads_out(h, base, root) for i, h in enumerate(hits, 1)):
            return f"the pattern {p} may reach outside the project (it matches a file outside, or too many files to look at)"
    return None


# ------------------------------------------------------------------ nobody but the owner commits
# Every run the Lab starts gets this check, in every profile and for the helpers of every run: a Hand, a reviewer, a
# Searcher, an advisor, a rule run. It refuses the steps of git that make or rewrite a commit, publish one, stage
# files (staging is the commit page's job) or throw work away, in whatever form a string check can see:
#   - through a wrapper (bash -c, sh -c, env, xargs, sudo, timeout, nohup, uv run, eval, ...), followed into the
#     string or the rest of the line;
#   - with options before the verb (git -C <dir>, git -c k=v, --git-dir, --work-tree), and an alias defined on the
#     command line (git -c alias.x=...) is refused as such; a verb git does not know is refused, since it may be an
#     alias from a config file; so is a key set there that makes git run a program (core.hooksPath, core.pager, ...);
#   - in a command substitution ($(...), backticks), a heredoc, a pipe or a list of commands;
#   - in code given to an interpreter on the command line (python -c, perl -e, node -e, ...) and in a script file
#     that the command runs, when that file exists at the moment of the check;
#   - a program given by a variable ($G commit) when the line names a refused verb;
#   - writing into a .git folder (refs, index, HEAD, hooks, config) with the file tools or the shell, also by a word after
#     '=' (of=PATH), a glued option (-tPATH), a link that is there, or a variable the line sets plainly (p=.gi; ${p}t);
#   - the steps of git that make an object, move a branch or a tag, or write .git/config or .git/hooks: GIT_SAFE holds the
#     verbs that read, and git_verb lets each through only in its reading forms (below, verb by verb);
#   - writing the owner's git configuration (~/.gitconfig, ~/.config/git/config) with the file tools; the shell can still reach it;
#   - gh steps that publish (pr create/merge, repo sync, release create, api with a writing method).
# What it cannot see: a path the line computes while it runs, a script that is written and run in the same command, code that builds the words at run time
# (a string joined from pieces, base64), a program or library that runs git inside (a Makefile, a Python module that
# is imported, GitPython called from a file the check did not read), and a hook or alias that git itself reads from
# a config file written earlier by other means. Those are left to the instruction.
GIT_SAFE = {"status", "log", "diff", "show", "blame", "annotate", "shortlog", "describe", "rev-parse", "rev-list", "ls-files", "ls-tree", "ls-remote", "cat-file",
            "grep", "show-ref", "for-each-ref", "name-rev", "merge-base", "diff-tree", "diff-files", "diff-index", "whatchanged", "version", "help", "fetch", "remote",
            "check-ignore", "check-attr", "check-ref-format", "count-objects", "fsck", "archive", "format-patch", "bisect", "init", "clone", "submodule", "lfs",
            "range-diff", "var", "verify-commit", "verify-tag", "cherry", "show-branch", "get-tar-commit-id", "hash-object", "bundle",
            "mv", "rm", "stash", "branch", "tag", "checkout", "switch", "restore", "config", "reflog", "worktree", "notes", "sparse-checkout"}
GIT_NEVER = {"commit": "it makes a commit", "push": "it publishes commits", "add": "it stages files, which is the commit page's job", "stage": "it stages files, which is the commit page's job",
             "rebase": "it rewrites commits", "reset": "it moves the branch or the index", "clean": "it deletes files that are not tracked", "merge": "it makes a commit",
             "pull": "it makes a commit", "cherry-pick": "it makes a commit", "revert": "it makes a commit", "am": "it makes commits", "commit-tree": "it makes a commit",
             "update-ref": "it moves a branch", "update-index": "it changes the index", "read-tree": "it changes the index", "checkout-index": "it overwrites files",
             "filter-branch": "it rewrites commits", "filter-repo": "it rewrites commits", "replace": "it changes what commits are seen", "symbolic-ref": "it moves HEAD",
             "gc": "it removes objects", "prune": "it removes objects", "repack": "it removes objects", "mergetool": "it stages files", "mktree": "it writes an object into the repository",
             "write-tree": "it writes an object into the repository", "maintenance": "it repacks the repository and can schedule git to run on its own", "apply": None}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish", "busybox"}
INTERP = {"python", "python3", "python2", "perl", "ruby", "node", "php", "lua", "rscript", "deno", "bun", "pypy3", "ipython", "jshell"}
WRAPPERS = {"env", "sudo", "doas", "command", "exec", "builtin", "nohup", "time", "nice", "ionice", "timeout", "stdbuf", "xargs", "setsid", "taskset", "flock",
            "watch", "strace", "ltrace", "chronic", "unbuffer", "script", "parallel", "uv", "uvx", "poetry", "pipenv", "conda", "mamba", "pixi", "npx", "pnpm",
            "srun", "ssh", "rci", "su", "chroot", "systemd-run", "firejail", "nsenter", "unshare", "caffeinate", "coproc", "then", "do", "else", "elif", "if", "while", "until", "!"}
GIT_WORDS = "|".join(re.escape(w) for w in sorted(set(GIT_NEVER) - {"apply"}, key=len, reverse=True))
# git's options before the verb: an option that takes a value and a value that is no option itself, or any option, each up to its end, so that a text
# reads in one way only (a pattern that may cut a run of dashes anywhere tries every way); then the verb, also glued to the last of them
GIT_VALUED = r"(?:-C|-c|--git-dir|--work-tree|--namespace|--exec-path|--super-prefix|--config-env)(?:=*[\"',\s])+"
GIT_OPTION = r"-[\w-]+(?![\w-])(?:=[^\s\"',]*)?(?![^\s\"',])"
GIT_IN_TEXT = re.compile(r"(?<![\w.-])(?i:git)(?![\w-])(?!,)[\"',\s\]\[]*(?:(?:" + GIT_VALUED + r"(?!" + GIT_OPTION + r")[^\s\"',]+(?![^\s\"',])|" + GIT_OPTION + r")[\"',\s]*)*"
                         r"(?:" + GIT_VALUED + r"[^\s\"',]+|-[\w-]+(?:=[^\s\"',]*)?)?\b(" + GIT_WORDS + r"|stash[\"',\s]+(?:drop|clear)|branch[\"',\s]+-D|tag[\"',\s]+(?:-d|--delete)|checkout[\"',\s]+--|restore"
                         r"|config(?![\"',\s]+(?:--get|--list|-l\b|get\b|list\b))|remote[\"',\s]+(?!-v\b|--verbose\b|show\b|get-url\b)[\w-]+)(?![\w-])")
GIT_LIB = re.compile(r"(?:import\s+git\b|from\s+git\b|pygit2|dulwich|nodegit|simple-git|isomorphic-git)")
GIT_LIB_CALL = re.compile(r"\.(?:commit|push|create_commit|index\.add|add_all)\s*\(")
DOT_GIT = re.compile(r"(?:^|[\s/'\"=:<>])\.git(?:/|$|[\s'\";&|()<>`])", re.I)   # .git as any component of a path, also the last
READ_PROGS = {"cat", "head", "tail", "ls", "grep", "rg", "wc", "stat", "file", "less", "more", "git", "du", "realpath", "readlink", "test", "[", "cd", "pushd", "popd", "echo", "printf", "find", "tree"}
SPLIT = {";", "&", "&&", "|", "||", "|&", "(", ")", "\n", ";;", "{", "}"}
REDIR = re.compile(r"^\d*(?:>>|>&|>\||<<<|<<|<>|<&|&>>?|[<>])\d*-?$")
GH_WRITE = {("pr", "create"), ("pr", "merge"), ("repo", "sync"), ("repo", "delete"), ("repo", "create"), ("repo", "fork"), ("release", "create"), ("release", "delete"),
            ("release", "upload"), ("release", "edit")}


ANSI_C = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}


def unescaped(text):   # the escapes of $'...', echo -e and printf read
    def dec(m):
        e = m.group(1)
        try:
            return ANSI_C.get(e) or chr(int(e, 8) if e[0] in "01234567" else ord(e[1]) & 31 if e[0] == "c" else int(e[1:], 16))
        except (ValueError, OverflowError):
            return "\\" + e
    return re.sub(r"\\([abeEfnrtv\\'\"?]|[0-7]{1,3}|x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|c.)", dec, text, flags=re.S)


def ansi_c(cmd):
    """The line with each $'...' of bash as the text it stands for, in plain single quotes: shlex knows no $'...', and
    $'it\\'s' would leave it a quote open. Outside quotes only, as bash reads it; a \\0 ends the text, as in bash."""
    if "$'" not in cmd:
        return cmd
    out, i, q = [], 0, None
    while i < len(cmd):
        c = cmd[i]
        if q is None and cmd.startswith("$'", i):
            m = re.compile(r"\$'((?:\\.|[^'\\])*)'", re.S).match(cmd, i)
            if m:
                text = unescaped(m.group(1)).split("\0")[0]
                out.append("'" + text.replace("'", "'\\''") + "'"); i = m.end()
                continue
        if c == "\\" and q != "'":
            out.append(cmd[i:i + 2]); i += 2
            continue
        q = c if q is None and c in "'\"" else None if c == q else q
        out.append(c); i += 1
    return "".join(out)


OPERATOR_QUOTED = re.compile(r"""\\[;&|<>(){}]|(['"])[\d-]*[;&|<>(){}][\d;&|<>(){}-]*\1""")   # an operator in quotes or escaped: a plain word of the shell


# as shlex splits with posix, whitespace_split and these punctuation_chars (it reads letter by letter, minutes for a long script): a run of operators, a word, or a quote that nothing closes
WORD = re.compile(r"""\d+(?:>>(?!\()|>&|>\||<<<|<<(?!\()|<>|<&|[<>](?!\())|[;&|()<>]+|(?:[^ \t\n;&|()<>'"\\]+|\\.|'[^']*'|"(?:\\.|[^"\\])*")+|(['"\\])""", re.S)
BARE = re.compile(r"""\\(.)|'([^']*)'|"((?:\\.|[^"\\])*)\"""", re.S)


def split_words(cmd):
    """The words and the runs of operators of a text, in order, without their quotes; raises ValueError on an open quote."""
    for m in WORD.finditer(cmd):
        if m.group(1):
            raise ValueError("No closing quotation")
        yield BARE.sub(lambda q: q.group(1) or q.group(2) or re.sub(r'\\(["\\])', r"\1", q.group(3) or ""), m.group(0))   # in "..." a \ goes only before " and \


def ticked(cmd):   # each `...` as $(...)
    ticks = iter(("$(", ")") * cmd.count("`"))
    return re.sub("`", lambda m: next(ticks), cmd)


def tokens(cmd):
    """The words and operators of a shell line (split_words, with operators apart); raises ValueError on an open quote. A
    command that runs inside a word ($(...), `...`, <(...), >(...), also one in quotes) is put before the pipeline of the
    command that holds it, in parentheses of its own; the word keeps its $, and <(...) or >(...) becomes the word \\0,
    which names no file. An operator in quotes or escaped (env -u '>' tee x) is the word ./>, which names the same file and
    is no operator, but for the \\; that ends find's -exec; a # opens a comment only where a word begins. So the words after it stay the outer command's, and a redirection does not take it as its target."""
    cmd = ansi_c(cmd)
    cmd = ticked(cmd)
    if "\\\n" in cmd:   # a line that ends in \ goes on in the next one, but not in single quotes, after \\ or in a comment
        cmd = QUOTED.sub(lambda q: re.sub(r"\\(.)", lambda e: "" if e.group(1) == "\n" else e.group(0), q.group(0), flags=re.S) if q.group(0)[0] in '\\"' else q.group(0), cmd)
    cmd = QUOTED.sub(lambda q: "" if q.group(0)[0] == "#" else "\x01" * bool(OPERATOR_QUOTED.fullmatch(q.group(0))) + (q.group(0).replace("\n", "\x02") if q.group(0)[0] in "'\"" else q.group(0)), cmd)
    toks = []
    for t in (t.replace("\x02", "\n") for t in split_words(cmd.replace("\n", "\n;\n"))):   # a new line in quotes ends no command; a run of operators apart into its parentheses: ")<(" is ")" and "<(", ">>(" is ">" and ">("
        if "\x01" in t:
            t = t.replace("\x01", "")
            ends = t == ";" and next((x for x in reversed(toks) if x in SPLIT or x in ("-exec", "-execdir", "-ok", "-okdir")), "")[:1] == "-"
            toks.append(t if ends or not (t in SPLIT or REDIR.match(t) or set(t) <= set(";&|()<>")) else "./" + t)
            continue
        m = re.fullmatch(r"(\)*)(.*?)([<>]\(|\(*)", t) if t and set(t) <= set(";&|()<>") and set(t) & set("()") else None
        toks += [t] if not m else list(m.group(1)) + [m.group(2)] * bool(m.group(2)) + ([m.group(3)] if m.group(3)[:1] in ("<", ">") else list(m.group(3)))

    def level(i, top):   # the tokens from i to the ")" that ends this level, with what runs inside a word lifted out; and the index after that ")"
        out, start, depth = [], 0, 0
        while i < len(toks):
            t = toks[i]
            if t == ")" and not depth and not top:
                return out, i + 1
            inner = []
            if t in ("<(", ">(") or (t == "(" and out and out[-1].endswith("$")):
                inner, i = level(i + 1, False)
                inner = [inner]
                if t != "(":
                    out.append("\0")
            else:
                inner = [tokens(x) for x in substitutions(t)]   # a word in quotes keeps its $(...): it runs all the same
                depth += t.count("(") - t.count(")")
                out.append(t); i += 1
                if (t in SPLIT or t and set(t) <= set(";&|()")) and t not in ("|", "|&"):
                    start = len(out)
            for x in inner:
                out[start:start] = ["("] + x + [")", ";"]
                start += len(x) + 3
        return out, i
    return level(0, True)[0]


def braced(text):
    """The text with each brace list spread into its words as bash spreads it (g{i,}t is git gt, x{1..3} is x1 x2 x3), at
    most 100 words for one; also one in quotes, which is only read more."""
    def spread(m):
        ws, out = [m.group(0)], []
        while ws and len(out) + len(ws) <= 100:
            w = ws.pop(0)
            b = next((b for b in re.finditer(r"(?<!\$)\{([^{}]*)\}", w) if "," in b.group(1) or re.fullmatch(r"-?\d+\.\.-?\d+(?:\.\.-?\d+)?|[A-Za-z]\.\.[A-Za-z](?:\.\.-?\d+)?", b.group(1))), None)
            if not b:
                out.append(w); continue
            r = re.fullmatch(r"(-?\d+|[A-Za-z])\.\.(-?\d+|[A-Za-z])(?:\.\.(-?\d+))?", b.group(1))
            if r and "," not in b.group(1):
                lo, hi = (int(x) if x.lstrip("-").isdigit() else ord(x) for x in r.group(1, 2))
                step = abs(int(r.group(3) or 1)) or 1
                alts = [str(v) if r.group(1).lstrip("-").isdigit() else chr(v) for v in range(lo, hi + (1 if hi >= lo else -1), step if hi >= lo else -step)][:100]
            else:
                alts = b.group(1).split(",")
            ws = [w[:b.start()] + a + w[b.end():] for a in alts] + ws
        return " ".join(out + ws)
    text = re.sub(r"<\d*-\d*>", "1", text)   # zsh's <1-9> is a wildcard, no two redirections
    # a match begins only where a word does: tried from each letter of a long word, the search takes minutes
    return re.sub(r"(?<![^\s;&|()<>'\"])[^\s;&|()<>'\"]*(?<!\$)\{[^{}\s'\"]*(?:,|\.\.)[^{}\s'\"]*\}[^\s;&|()<>'\"]*", spread, text)


@functools.lru_cache(maxsize=4)
def runs_before(text):
    """The longest run of the first lines of a text that has no open quote: what bash runs before it stops at one."""
    lines, shut = text.split("\n"), set()
    if "$'" not in text and "\\\n" not in text:   # one look finds the cuts that fall inside a quote: each try takes long
        whole, at, n = ticked(text), 0, 0
        for m in re.finditer(QUOTED.pattern + r"|['\"]", whole, re.S):
            n, at, alone = n + whole.count("\n", at, m.start()), m.start(), m.group(0) in ("'", '"')
            if m.group(0)[0] in "'\"":
                shut.update(range(n + 1, (len(lines) if alone else n + m.group(0).count("\n")) + 1))
            if alone:   # nothing closes it
                break
    for k in range(len(lines) - 1, max(0, len(lines) - 300), -1):   # ponytail: the last 300 cuts only; past them nothing is read
        if k in shut:
            continue
        try:
            tokens("\n".join(lines[:k]))
            return "\n".join(lines[:k])
        except ValueError:
            pass
    return ""


def substitutions(text):
    """The commands inside $(...) of a text, found by counting parentheses."""
    out, i = [], 0
    while True:
        i = text.find("$(", i)
        if i < 0:
            return out
        depth, j = 1, i + 2
        while j < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[j], 0); j += 1
        out.append(text[i + 2:j - 1]); i = j


def syntax_checks_only(cmd):
    """True when the whole line only asks shells to check scripts for their syntax (bash -n FILE; also sh, zsh, dash and
    ksh, with -x beside -n) and at most echoes plain words, quoted text or $?, joined by && || ; or new lines. Such a shell runs none of
    the script, so the script is not read as commands. A quoted text counts as one plain word when it holds no $, backtick,
    \\ or ! ("$?" does too), but not as a word of the shell. Anything more on the line (a pipe, a redirect, another quote, a variable,
    a wildcard, a definition, a path to the shell, -v which prints the script) reads the line as before: text cannot tell
    then what will run."""
    cmd = re.sub(r"""'[^'$`\\!]*'|"[^"$`\\!]*"|"\$\?\"""", "=", cmd)   # to =, which no name of a shell, option or file below may hold
    if not re.fullmatch(r"[A-Za-z0-9_ \t\n./:;&|=-]*", re.sub(r"&&|\|\||\$\?", " ", cmd)) or re.search(r"[&|]", re.sub(r"&&|\|\|", " ", cmd)):
        return False
    checks = 0
    for part in re.split(r"&&|\|\||;|\n", cmd):
        w = part.split()
        if w[:1] and w[0] in ("bash", "sh", "zsh", "dash", "ksh", "/bin/bash", "/bin/sh", "/bin/zsh", "/bin/dash", "/bin/ksh") and len(w) >= 3 \
                and all(re.fullmatch(r"-[nx]+", a) for a in w[1:-1]) and any("n" in a for a in w[1:-1]) and re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_./-]*", w[-1]):
            checks += 1
        elif w[:1] and w[0] not in ("echo", "true", "false", ":"):
            return False
    return checks > 0


def read_script(path, cwd):
    """The text of a script file that a command runs, when it exists now (at most 256 KB), else None. $PWD is cwd, and a wildcard gives the texts of all it matches."""
    full = os.path.join(cwd, os.path.expanduser(re.sub(r"\$\{PWD\}|\$PWD\b", lambda m: cwd, path)))
    if set("*?[") & set(path) and not os.path.lexists(full):
        texts = [t for m in sorted(globbing.glob(full))[:50] if os.path.isfile(m) for t in [read_script(m, cwd)] if t is not None]
        return "\n".join(texts) if texts else None
    try:
        full = os.path.join(full, "__main__.py") if os.path.isdir(full) else full   # python FOLDER
        if os.path.isfile(full) and os.path.getsize(full) <= 256 * 1024:
            return open(full, encoding="utf-8", errors="replace").read()
    except OSError:
        pass
    return None


def script_text(path, cwd):
    """The text of a script run by its path, or None; also None for a compiled program, which a shell does not run as a script either."""
    text = read_script(path, cwd)
    return None if text and text[:2] != "#!" and "\0" in text.split("\n", 1)[0] else text


# python's options up to the -m that ends them, with the module's name where it is glued (-Bmpkg.tool)
MODULE = re.compile(r"-[bBdEhiIOPqRsStuvVx?]*m(.*)", re.S)


# modules that run a script or a module named among their words, or code from their words or their input
RUNNERS = {"cProfile", "profile", "pdb", "trace", "runpy", "coverage", "timeit", "code", "asyncio", "IPython", "ipdb", "bdb", "debugpy", "kernprof", "line_profiler", "memory_profiler",
           "scalene", "pyinstrument", "viztracer", "torch", "accelerate"}
# the programs that are such a module by a name of their own, and the word with which those that also do other things run a script
RUNS_AS = {"coverage": ("coverage", "run"), "accelerate": ("accelerate", "launch"), "accelerate-launch": ("accelerate", ""), "torchrun": ("torch.distributed.run", ""), "kernprof": ("kernprof", ""), "scalene": ("scalene", ""),
           "pyinstrument": ("pyinstrument", ""), "viztracer": ("viztracer", ""), "ipdb": ("ipdb", ""), "debugpy": ("debugpy", ""), "mprof": ("memory_profiler", "run")}
# the options of each interpreter before its script, the one table both rules read them by: the letters whose value is code; those that take a value,
# glued or the next word; those whose value is only ever glued; those that take none; and the long options that hold code, take the next word, or take none.
# Not here, so refused: what moves the run to another folder (ruby -C, bun --cwd)
OPTIONS = {
    "python": ("c", "WXQ", "", "bBdEhiIOPqRsStuvVx?3", "", "check-hash-based-pycs jit", "help help-all help-env help-xoptions version info"),
    "ipython": ("c", "", "", "hi", "", "profile gui ext config colors ipython-dir logfile", "help help-all version quick classic simple-prompt no-banner no-confirm-exit no-simple-prompt no-pdb pdb quiet debug init nosep"),
    "perl": ("eE", "ImMF", "iCDV", "acfghlnpsStTuUvwWX0123456789", "", "", "help version"),
    "ruby": ("e", "IrE", "iFKTW", "achlnpsSUvwy0123456789", "", "encoding external-encoding internal-encoding enable disable dump backtrace-limit parser",
             "help version verbose copyright debug yydebug jit yjit rjit disable-gems disable-all enable-all enable-frozen-string-literal disable-did_you_mean disable-error_highlight disable-rubyopt"),
    "node": ("ep", "rC", "", "cihv", "eval print", "require import loader experimental-loader conditions env-file env-file-if-exists input-type title icu-data-dir openssl-config redirect-warnings diagnostic-dir disable-warning"
             " unhandled-rejections dns-result-order max-http-header-size inspect-port trace-event-categories trace-event-file-pattern cpu-prof-dir cpu-prof-name heap-prof-dir test-name-pattern test-skip-pattern test-reporter"
             " test-reporter-destination test-concurrency test-timeout test-shard watch-path report-dir report-directory secure-heap experimental-default-type experimental-config-file run max-old-space-size max-semi-space-size stack-size",
             "check interactive help version test watch inspect inspect-brk no-warnings trace-warnings trace-deprecation no-deprecation throw-deprecation pending-deprecation enable-source-maps expose-gc harmony preserve-symlinks"
             " preserve-symlinks-main abort-on-uncaught-exception trace-uncaught trace-exit cpu-prof heap-prof prof use-strict experimental-vm-modules experimental-modules experimental-strip-types experimental-transform-types"
             " experimental-test-coverage experimental-fetch experimental-sqlite experimental-websocket experimental-permission permission frozen-intrinsics jitless no-experimental-fetch no-experimental-strip-types v8-options trace-gc allow-natives-syntax"),
    "php": ("rBRE", "dcfFStz", "", "aCeHhilmnqsvwP", "run process-begin process-code process-end", "define php-ini file process-file server docroot zend-extension", "help version info modules interactive no-php-ini syntax-check strip no-header"),
    "lua": ("", "el", "", "ivEW", "", "", ""),   # it goes on to a script after the code of -e, which is read as every -e is
    "rscript": ("e", "g", "", "", "", "", "help version verbose vanilla slave no-echo no-save no-restore no-environ no-site-file no-init-file no-restore-data no-restore-history quiet"),
    "deno": ("", "cL", "", "AqrhVNRWES", "eval", "config import-map lock location seed cert log-level ext env-file eval-file", "allow-all allow-read allow-write allow-net allow-env allow-run allow-ffi allow-sys allow-import allow-hrtime help version quiet reload"
             " no-check check no-lock no-remote no-npm no-config no-prompt cached-only watch unstable inspect inspect-brk frozen node-modules-dir"),
    "bun": ("ep", "rcd", "", "bhivF", "eval print", "preload require import config define env-file tsconfig-override loader port conditions", "bun help version watch hot smol silent if-present no-install prefer-offline inspect inspect-brk"),
    "jshell": ("", "", "RCJ", "qsvxXh", "", "startup class-path feedback module-path add-modules add-exports execution", "help help-extra version show-version enable-preview no-startup"),
    "fish": ("cC", "dopf", "", "ihlnNPvD", "command init-command", "debug debug-output profile profile-startup features", "help version interactive login no-config no-execute private print-debug-categories"),
}
# a shell's own: the command of -c is the first word after all the options, wherever the c stands; -o and -O take the next word, also from the end of a group (-eo errexit)
SHELL_LONG = ({"--rcfile", "--init-file", "--emulate"}, {"--debug", "--debugger", "--dump-po-strings", "--dump-strings", "--help", "--login", "--noediting", "--noprofile", "--norc", "--posix", "--pretty-print",
                                                         "--protected", "--restricted", "--verbose", "--version", "--wordexp", "--no-rcs", "--errexit", "--xtrace"})


def runs_what(prog, args):
    """What an interpreter or a shell runs, from its words: (kind, index, text, values). kind is "code" (text), "module" (its
    name), "script" (its path), "input" (code from standard input; index: where the options end) or "unread" (an option
    the table does not hold, which may take the next word or not); index is the word that holds it. values are the words its
    options took: a file among them may be code it loads (--rcfile, node -r), or the word itself be code (perl -M, -F). All but
    Python and a shell read more options after the code, so text is all the code they are given, and what fish runs after -C or
    php for each line of its input is among the values."""
    vals, k, at = [], 0, lambda j: args[j] if j < len(args) else ""   # noqa: E731
    if prog == "busybox" and os.path.basename(at(0)) in SHELLS | {"ash", "hush"}:
        kind, j, text, vals = runs_what("sh", args[1:])
        return kind, j + 1, text, vals
    if prog in SHELLS - {"fish", "busybox"}:
        code = stdin = False
        while at(k)[:1] in ("-", "+") and at(k):
            a, k = args[k], k + 1
            if a in ("-", "--"):   # the options end here
                break
            a = "-" + a if "-" + a in SHELL_LONG[0] | SHELL_LONG[1] else a   # bash takes -norc as --norc
            if a in SHELL_LONG[0]:
                vals.append(at(k)); k += 1
            elif a not in SHELL_LONG[1]:
                o = len(re.findall("[oO]", a))
                if not re.fullmatch(r"[-+][a-zA-Z0-9]*", a) or set("RA") & set(a) or prog == "zsh" and "b" in a or o > 1 or o and a[-1] not in "oO" or a[-1] == "O" and prog not in ("bash", "sh"):
                    return "unread", k - 1, a, vals   # -oe: bash takes the next word as the value, zsh the rest of this one
                code, stdin = code or "c" in a, stdin or "s" in a
                if o:
                    vals.append(at(k)); k += 1
        return "code" if code else "input" if stdin or k >= len(args) else "script", k, at(k), vals
    codes, takes, glued, plain, lcodes, ltakes, lplain = OPTIONS.get("python" if prog.startswith(("python", "pypy")) else prog, ("",) * 7)
    verb, said, one = {"deno": "run test bench watch serve eval repl x", "bun": "run test bench watch serve eval x", "node": "inspect debug"}.get(prog, "").split(), [], None   # said: the code so far, one: the word that holds the first of it
    node, python = prog in ("node", "bun"), prog.startswith(("python", "pypy"))
    while k < len(args):
        a = args[k]
        if said and (a in ("-", "--") or a[:1] != "-"):   # what follows is the code's own; fish runs a script after -C
            vals += args[k:k + 2] if prog == "fish" else []
            break
        if a == "-":
            return "input", k, "", vals
        if a == "--":
            return "script" if k + 1 < len(args) else "input", k + 1, at(k + 1), vals
        if a[:1] != "-":
            if a in verb:   # deno run FILE, bun run FILE, deno eval CODE, node inspect FILE
                verb, k = [], k + 1
                if a == "eval":
                    return "code", k, " ".join(args[k:]), vals
                continue
            return "script", k, a, vals
        if a[:2] == "--":
            name, eq, val = a[2:].partition("=")
            if name in lcodes.split():
                if node and not eq and at(k + 1)[:1] == "-":   # node takes no value that begins with - : --print alone prints what -e gives
                    if name != "print":
                        return "unread", k, a, vals
                    k += 1
                    continue
                if python:
                    return "code", k if eq else k + 1, val if eq else at(k + 1), vals
                said.append(val if eq else at(k + 1)); one = (k if eq else k + 1) if one is None else one
                k += 1 if eq else 2
                continue
            if not eq and name not in ltakes.split() and name not in lplain.split():
                return "unread", k, a, vals
            if eq or name in ltakes.split():
                vals.append(val if eq else at(k + 1))
            k += 2 if not eq and name in ltakes.split() else 1
            continue
        for n, ch in enumerate(a[1:], 2):
            rest = a[n:]
            if ch in codes and not (node and rest and set(rest) <= set(codes)):   # node -pe CODE
                if python:
                    return "code", k if rest else k + 1, rest or at(k + 1), vals
                if node and not rest and at(k + 1)[:1] == "-":
                    if ch != "p":
                        return "unread", k, a, vals
                    break
                said.append(rest or at(k + 1)); one = (k if rest else k + 1) if one is None else one
                k += 0 if rest else 1
                break
            if ch == "m" and prog.startswith(("python", "pypy", "ipython")):
                return "module", k if rest or k + 1 >= len(args) else k + 1, rest or at(k + 1), vals
            if ch in takes:
                glue = rest or prog == "perl" and ch != "I"   # its -F, -M and -m take no other word
                vals.append(rest or "" if glue else at(k + 1)); k += 0 if glue else 1
                break
            if ch in glued:
                break
            if ch not in plain and ch not in codes:
                return "unread", k, a, vals
        k += 1
    return ("code", one, "\n".join(said), vals) if said else ("input", k, "", vals)


def loads(prog, word, values=False):   # the files an interpreter may take by this word: node, bun, ruby and lua add an ending of their own, or find a folder's index
    ends = {"node": (".js", ".cjs", ".mjs", ".ts", "/index.js"), "bun": (".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs", "/index.js", "/index.ts"), "ruby": (".rb",), "lua": (".lua", "/init.lua")}.get(prog, ())
    word = [word, word.split("=", 1)[1]] if values and "=" in word else [word]   # php -d auto_prepend_file=FILE
    return word + [w + e for w in dict.fromkeys(word + [w.replace(".", "/") for w in word if prog == "lua"]) for e in ends]


UNREAD = "%s is given the option %s, which the check does not know, so it cannot tell which word is the script: leave the option out, write its value with =, or put %s and its options in a script file"
STDIN = {"/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"}   # standard input by a name of its own
PYPATH = []   # what the call gives PYTHONPATH, each as the folders of one value; None for a value the check cannot read


def module_files(name, args=()):
    """The files python -m NAME runs, from the folder it stands in: the module or the package's __main__, and each part of
    the name on the way, which Python loads first; for one of RUNNERS also each of its words, as a script and as a module."""
    names = [name]
    if name.split(".")[0] in RUNNERS:
        names += [w for a in args for m in [MODULE.fullmatch(a)] for w in {a, a.split("=", 1)[-1], m.group(1) if m else a}]
    out = names[1:]
    for parts in (n.split(".") for n in names):
        out += [os.path.join(*parts, "__main__.py")] + [f for k in range(1, len(parts) + 1) for f in (os.path.join(*parts[:k]) + ".py", os.path.join(*parts[:k], "__init__.py"))]
    return list(dict.fromkeys(out))


def of_system(word, raw):
    """Whether a program run by its path is one of the system's (/bin/rm), which is no script of the project: in a folder of the
    system, also with its links followed, where this user cannot write it and the line does not name it as written."""
    real = "\0" not in word and os.path.realpath(word)
    return real and all(re.match(r"/(?:usr/)?s?bin/", p) for p in (os.path.normpath(word), real)) and os.path.isfile(real) and not os.access(real, os.W_OK) and not overwritten(word, raw)


def handed(words, code, raw, cwd):
    """The texts of the files whose content the line gives this command as its code or its input: those named before it in
    its pipeline (cat x.sh | bash), and those a substitution in its code names (eval "$(cat x.sh)", bash <(cat x.sh))."""
    code = code or " ".join(put_texts(raw)[0]) if "<<" in raw else code   # bash <<< "$(cat x.sh)"
    later = set(re.findall(r"(\w+)=[\"']?(?:\$\(|`)", raw)) & set(re.findall(r"\$\{?([A-Za-z_]\w*)", code))   # X=$(cat x.sh); eval "$X"
    lines = (substitutions(ticked(raw)) if "$(" in code or code[-1:] == "$" or later else []) + (re.findall(r"<\(([^()]*)\)", raw) if "\0" in code or re.search(r"<\s+<\(", raw) else [])   # also bash < <(cat x.sh)
    try:
        toks, names = tokens(heredocs(raw, False)[0]), [t for x in lines for t in tokens(x)]
    except ValueError:
        return []
    before, line, cur, group = [], [], [], False   # the words before the command in its pipeline, on the line, and of the command; whether a pipe led into a group ( | (cd x && bash))
    for k, t in enumerate(toks + [";"]):
        if not (t in SPLIT or t and set(t) <= set(";&|()")):
            cur.append(t)
            continue
        whole = segments([";"] + cur)[:1]
        if before and whole and uv_run(applet(whole[0]))[-len(words):] == words:
            names += before
        line += cur
        before = (line if cur[:1] in ([], ["done"], ["fi"], ["esac"]) else before + cur) if t in ("|", "|&") else before if group or t in "(){}" else []   # after a group all that stands before it
        group = group or t in ("|", "|&") and toks[k + 1:k + 2] != [] and toks[k + 1] in ("(", "{", "if", "while", "until", "for", "case")
        cur = []
    return [x.replace("\0", "") for t in dict.fromkeys(names) if "\0" not in t and not of_system(t, raw) for x in [read_script(t, cwd)] if x is not None]


# where a command moves: the folder of cd, and of a wrapper's -C, -D, --chdir, --dir or --directory
FOLDER = re.compile(r"(?:^| )(?:(?:cd|pushd)(?: -[A-Za-z-]+)* |(?:-[CD]|--(?:chdir|dir(?:ectory)?|cwd|working-directory))[= ]?)([^ ]+)")


def runner(words):
    """`coverage run X` and the like (RUNS_AS) as the `python3 -m coverage run X` it is, or None for another command."""
    module, verb = RUNS_AS.get(os.path.basename(words[0].lstrip("\\")).lower().rstrip("0123456789.-"), ("", "")) if words else ("", "")   # also coverage3, coverage-3.12
    return ["python3", "-m", module] + words[1:] if module and (not verb or verb in words[1:]) else None


def python_path(words):
    """Keep in PYPATH what the words of a command (its variables put in) give PYTHONPATH; None also for PYTHONHOME and
    PYTHONUSERBASE, which move the modules of Python itself."""
    for w in words:
        m = re.fullmatch(r"(PYTHONPATH|PYTHONHOME|PYTHONUSERBASE)(?:\[[^]]*\])?(\+?)=(.*)", w, re.S)
        if m:
            v = re.sub(r"(?<![^:])\$\{PYTHONPATH:?-([\w./:-]+)\}(?![^:])", r"\1", m.group(3))   # its old value or this one
            v = re.sub(r"\$\{PYTHONPATH(?::?-|:?\+:?\$\{?PYTHONPATH\}?:?)?\}|\$PYTHONPATH\b", "", v)   # its own old value, read where it was set
            PYPATH.append(None if m.group(1) != "PYTHONPATH" or set("$`") & set(v) or m.group(2) and v[:1] != ":" else v.split(":"))
        elif re.search(r"\$\{PYTHONPATH:?=", w) or w == "PYTHONPATH" and set(words) & {"read", "printf", "for", "mapfile", "readarray", "getopts", "declare", "typeset", "local"}:
            PYPATH.append(None)


# the options of uv run that take no value: a plain word after another one may be its value
UV_PLAIN = re.compile(r"-[nqvU]+|--(?:no-(?:sync|project|dev|cache|config|progress|editable|env-file|default-groups|index|build|binary)|all-\w+|only-dev|dev|frozen|locked|isolated|active|exact|offline|quiet|verbose|refresh|upgrade|reinstall|managed-python)")


def uv_run(words):
    """The words of `uv run` with the python it starts written out: before -m, before -, a script (NAME.py, -s) or a folder's path."""
    if os.path.basename(words[0].lstrip("\\")).lower() != "uv" or "run" not in words:
        return words
    for k in range(words.index("run") + 1, len(words)):
        a, before = words[k], words[k - 1]
        m = re.fullmatch(r"-[nqvU]*m(.*)|--module(?:=(.*))?", a, re.S)
        if m:
            name = m.group(1) or m.group(2)
            return words[:k] + ["python3", "-m"] + [name] * bool(name) + words[k + 1:]
        if a in ("-s", "--script", "--gui-script"):
            return words[:k] + ["python3"] + words[k + 1:]
        if a == "-" or a[:1] != "-" and (a.lower().endswith((".py", ".pyw")) or re.fullmatch(r"\.{1,2}|.*/", a)):
            return words[:k] + ["python3"] + words[k:]
        if a == "--" or a[:1] == "-":
            continue
        if re.fullmatch(r"python[\d.]*", os.path.basename(a)):   # written out already
            break
        if "/" in a:   # a script by its path: env runs it as uv does
            return words[:k] + ["env"] + words[k:]
        if k == words.index("run") + 1 or before[:1] != "-" or before == "--" or "=" in before or UV_PLAIN.fullmatch(before):   # the program: what follows is its own
            break
    return words


QUOTES = re.compile(r"`([^`]*)`|'([^']*)'|\"((?:\\.|[^\"\\])*)\"|(?:\bqx|%x)\s*(?:\(([^)]*)\)|\{([^}]*)\}|\[([^\]]*)\]|<([^>]*)>|([^\w\s])(.*?)\8)", re.S)   # the strings of code in any language, and what it hands a shell


def still(text):
    """Whether Python code starts no program: it imports only modules that start none (a few names of each), uses each by its own
    name, and looks no name up at run time (also not by a class pattern of match, or through a frame). What it says is then text, whatever words it holds."""
    tree = parsed(text)
    if tree is None:
        return False
    nodes = list(ast.walk(tree))
    under = {id(n.value): n.attr for n in nodes if isinstance(n, ast.Attribute)}   # the attribute a name stands under
    api = lambda mod, name: mod in STILL_API and not name.startswith("_") and (STILL_API[mod] is None or name in STILL_API[mod])  # noqa: E731

    def plain(n):   # re.compile, and format on a string written there that looks up no attribute or item ('{} {:.2f}'.format(a, b))
        if isinstance(n.value, ast.Name):
            return api(n.value.id, n.attr)
        try:
            return n.attr == "format" and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str) \
                and all(re.fullmatch(r"\w*", field or "") and "{" not in (spec or "") for _, field, spec, _ in string.Formatter().parse(n.value.value))
        except ValueError:
            return False
    return not any(isinstance(n, ast.MatchClass) or isinstance(n, ast.Import) and any(a.asname or a.name not in STILL_API for a in n.names)
                   or isinstance(n, ast.ImportFrom) and not all(api(n.module, a.name) for a in n.names)
                   or isinstance(n, ast.Attribute) and (n.attr.startswith("_") or re.match(r"(?:f|gi|cr|ag|tb)_", n.attr) or n.attr in FIG_BAD | {"os", "sys", "modules", "builtins"} and not plain(n))
                   or isinstance(n, ast.Name) and (n.id.startswith("__") and n.id not in ("__name__", "__file__") or n.id in FIG_BAD or n.id in STILL_API and not api(n.id, under.get(id(n), "_"))) for n in nodes)


@functools.lru_cache(maxsize=4)
def one_script(raw):
    """Whether the one code a line runs is a Python script that is still or that the check reads by itself, a here-document fed to
    Python or written by cat to the file the line then runs, or a file that is there. Beside it stand only the Lab's own tools and programs that run nothing: so
    nothing on the line runs what the script writes, prints or says. No module lies where Python would find it before its own library."""
    at = []
    left, docs = heredocs(raw, False, at=at)
    try:
        toks = tokens(left)
    except ValueError:
        return False
    if len(docs) > 1 or docs and not (at[0][2] and still(docs[0])) or "$" in re.sub(r"\$(?:TMPDIR\b|\{TMPDIR\})", "", left) or toks.count("<<") + toks.count("<<-") != len(docs) \
            or any(t in ("(", ")", "{", "}") or "<" in t and set(t) <= set("0123456789<>&()") and t not in ("<<", "<<-") for t in toks):
        return False
    std = lambda f: f.split(".")[0] in sys.stdlib_module_names - {"test"}  # noqa: E731
    own = lambda d, f: std(f) and (f.endswith((".py", ".pyc", ".so")) or os.path.isfile(os.path.join(d, f, "__init__.py")))  # noqa: E731
    if any(std(f) for f in re.findall(r"(\w+\.py)\b", raw)):
        return False
    to, runs, at = None, 0, TOOLS[2]   # the file the here-document is written to; the folder the line stands in
    if docs:
        k = next(k for k, t in enumerate(toks) if t in ("<<", "<<-"))
        a = next((j + 1 for j in range(k - 1, -1, -1) if toks[j] in SPLIT), 0)
        cmd = toks[a:next((j for j in range(k, len(toks)) if toks[j] in SPLIT), len(toks))]
        if cmd[0] == "cat":
            if cmd.count(">") != 1 or len(cmd) != 5:   # cat > FILE << E
                return False
            to = cmd[cmd.index(">") + 1]
    for s in segments(toks):
        while s and re.fullmatch(r"(?!PYTHON(?!IOENCODING|UTF8|UNBUFFERED|DONTWRITEBYTECODE)|(?:PATH|HOME|TMPDIR|IFS|ENV|BASH_ENV|LD_\w*|DYLD_\w*)=)[A-Z]\w*=[\w.-]*", s[0]):   # NAME=1 python3
            s = s[1:]
        if not s or SET_PLAIN.fullmatch(" ".join(s)):
            continue
        if s[0] == "cd":
            at = os.path.join(at, os.path.expanduser(s[1])) if len(s) == 2 and re.fullmatch(r"~?[\w./][\w./ -]*", s[1]) else ""
            if not os.path.isdir(at):
                return False
        elif re.fullmatch(PYTHON, s[0]):
            if "/" in s[0] and os.path.realpath(at) != os.path.realpath(TOOLS[1]):   # another folder's .venv
                return False
            kind, _, text, took = runs_what("python3", s[1:])
            if kind == "script" and TOOLS[0] and not took and os.path.realpath(os.path.dirname(os.path.join(at, text))) == os.path.realpath(TOOLS[0]):
                continue
            if took or kind != ("input" if docs and to is None else "script") or to is not None and text != to:
                return False
            file = os.path.join(at, os.path.expandvars(text))
            if any(own(d, f) for d in {at if kind == "input" else os.path.dirname(file), os.path.dirname(os.path.realpath(file)) if kind == "script" else at} if os.path.isdir(d) for f in os.listdir(d)):
                return False
            runs += 1
        elif not (s[0] in TEXT_LINE or reads_only(s[0], s[1:], "/")):
            return False
    return runs == 1 and (to is None or sum(os.path.basename(t) == os.path.basename(to) for t in toks) == 2)


def said(raw):   # what of a line may hand a shell a program given by a variable: not the text of a script that starts none
    return heredocs(raw, False)[0] if "<<" in raw and one_script(CALL[0]) else raw


@functools.lru_cache(maxsize=64)
def folded(text):
    """Python code with the strings it puts together from plain ones written out ('gi' + 't', f'{g} push', ' '.join([...]),
    os.path.join('a', 'b'), Path('a') / 'b', a name set once to such a string), or None where it puts none together."""
    tree = parsed(text)
    if tree is None:
        return None
    held = {}   # ponytail: a name set twice, a list that is appended to, a value from a call and a string over 4096 characters are not followed
    binds = collections.Counter(n.arg if isinstance(n, ast.arg) else n.id for n in ast.walk(tree) if isinstance(n, ast.arg) or isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load))

    def values(nodes):   # None where one of them is not known
        out = [value(n) for n in nodes]
        return None if None in out else out

    def value(n):
        if isinstance(n, ast.Constant):
            return n.value if isinstance(n.value, str) else None
        if isinstance(n, ast.Name):
            return held.get(n.id) if isinstance(n.ctx, ast.Load) else None
        if isinstance(n, ast.FormattedValue):
            return value(n.value) if n.conversion == -1 and not n.format_spec else None
        make, parts = "".join, None
        if isinstance(n, ast.JoinedStr):
            parts = n.values
        elif isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Div)):
            make, parts = ("" if isinstance(n.op, ast.Add) else "/").join, [n.left, n.right]
        elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
            make, parts = lambda x: x[0] % tuple(x[1:]) if re.fullmatch(r"(?:[^%]|%[s%])*", x[0], re.S) else None, [n.left] + (n.right.elts if isinstance(n.right, ast.Tuple) else [n.right])
        elif isinstance(n, ast.Call) and not n.keywords and n.args:
            name, on = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", ""), value(n.func.value) if isinstance(n.func, ast.Attribute) else None
            if name in ("Path", "PurePath", "str") or name == "join" and ast.unparse(n.func).endswith("path.join"):
                make, parts = "/".join, n.args
            elif on is not None and name == "join":
                make, parts = on.join, getattr(n.args[0], "elts", None)
            elif on is not None and name in ("format", "joinpath"):
                make, parts = (lambda x: on.format(*x) if re.fullmatch(r"(?:[^{}]|\{\d?\})*", on, re.S) else None) if name == "format" else (lambda x: "/".join([on] + x)), n.args
        got = values(parts) if parts else None
        try:
            made = got and make(got)
            return made if made is None or len(made) <= 4096 else None   # names that each hold the last one twice grow without end
        except (TypeError, ValueError, LookupError, AttributeError):
            return None
    try:
        for n in sorted((n for n in ast.walk(tree) if isinstance(n, ast.Assign) and len(n.targets) == 1 and binds[getattr(n.targets[0], "id", None)] == 1), key=lambda n: n.lineno):
            held[n.targets[0].id] = value(n.value)
        plain, put = ast.unparse(tree), ast.NodeTransformer()
        put.visit = lambda n: put.generic_visit(n) if isinstance(n, (ast.Constant, ast.FormattedValue)) or value(n) is None else ast.Constant(value(n))
        out = ast.unparse(put.visit(tree))
    except (ValueError, RecursionError):   # an f-string that this Python cannot write, a sum of hundreds of parts: the code is read as it stands
        return None
    return out if out != plain else None


def code_refusal(text, handed=None):
    """Code for an interpreter (a -c string, a script): a refused git verb next to the word git, or a git library that commits.
    handed: the part of it that may hand a shell a program given by a variable (said), where that is not all of it."""
    why = RUNS_CODE.search(text or "") and folded(text) and code_refusal(folded(text), handed)
    if why:
        return why
    m = GIT_IN_TEXT.search(text or "")
    if m:
        return f"the code runs git {m.group(1).split()[0].strip(chr(34) + chr(39) + ',')}"
    if any(not GIT_KEYS_OK.fullmatch(k) for k in re.findall(r"(?<![\w.-])(?i:git)(?![\w-])[\"',\s\]\[]*(?:-c|--config-env)[=\"',\s]*([^\s\"',=]+)", text or "")):
        return "the code sets a key of git configuration that is not on the short list of keys that run nothing"
    if re.search(r"(?<![\w-])(?i:git)(?![\w-])", text or "") and (re.search(r"(?<![\w.])(?:GIT_\w*|HOME|XDG_CONFIG_HOME|PAGER|EDITOR|VISUAL)=", text or "")
                                                                 # also as a key: env={"HOME": ...}, os.environ["GIT_DIR"] = ..., process.env.PAGER = ..., os.putenv("HOME", ...)
                                                                 or re.search(r"(?<!\w)[\"']?(?:GIT_\w*|HOME|XDG_CONFIG_HOME|PAGER|EDITOR|VISUAL)[\"']?\s*(?:[\]}]\s*)?(?:=(?!=)|:(?!:))|(?:putenv|setdefault|__setitem__)\s*\(\s*[\"'](?:GIT_|HOME|XDG_CONFIG_HOME|PAGER|EDITOR|VISUAL)", text or "")):
        return "the code sets git configuration through the environment"
    for m in re.finditer(r"(?<![\w.-])(?i:git)(?![\w-])(?=([^\n;|&)]*))", text or ""):   # each git call of the text under the rules of a git line (an unknown verb may be prose)
        if re.match(r"[,.:;!?]", m.group(1)):
            continue
        why = git_verb(re.findall(r"[^\s\"',\[\]`]+", m.group(1)), ".")
        computed = re.search(r"(?<!\w)(?i:system|popen|run|(?:check_|get|getstatus)output|check_call|(?<=subprocess\.)call|(?<=\bsp\.)call|exec\w*|shell)\s*\(\s*(?:[fF][rR]?|[rR][fF])[\"']+$", text[max(0, m.start() - 40):m.start()]) and re.match(r"git does not know the verb '\{", why or "")   # os.system(f"git {v}")
        called = re.search(r"(?<!\w)(?i:system|popen|run|(?:check_|get|getstatus)output|check_call|(?<=subprocess\.)call|exec(?:Sync)?)\s*\(\s*[rR]?[\"']+$", text[max(0, m.start() - 40):m.start()])   # os.system("git x")
        listed = computed or called or re.search(r"(?:[(\[{<`]|(?:\bqw|%[wW])\s*\W)$", text[max(0, m.start() - 8):m.start()]) \
            or bool(re.search(r"[\"'](?:/[^\s\"',]*)?$", text[max(0, m.start() - 40):m.start()]) and re.match(r"[\"']\s*,", m.group(1)))   # qw(git x), ['git', 'x'], `git x`: a call, not prose
        if why and (listed or not why.startswith("git does not know")):
            word = re.match(r"git does not know the verb '([*$][^']*)'" if not computed else r"git does not know the verb '(\{[^']*)'", why)   # subprocess.run(["git", *a])
            if word:
                return f"the code runs git with words it computes ({word.group(1)}), so the check cannot see the step; write each git call out in full (['git', 'log', ...])"
            return f"the code runs git, and {why}"
    for m in re.finditer(r"(?<![\w.-])(?i:gh)(?![\w-])(?=([^\n;|&)]*))", text or ""):
        why = gh_verb(re.findall(r"[^\s\"',\[\]`]+", m.group(1)))
        if why:
            return f"the code runs gh, and {why}"
    # the code, and what it may hand a shell (`...`, qx(...), %x(...), a string, and those inside it), is read as shell commands: one whose program is
    # given by a variable (`G=git; $G commit`, Ruby's `#{g} commit`, Perl's system($g, "commit")) is refused where the piece has a refused verb of git as a word
    pieces = [(text or "") if handed is None else handed]
    while pieces:
        piece = pieces.pop()
        pieces += [m.group(m.lastindex).replace("#{", "${") for m in QUOTES.finditer(piece)]
        if "$" not in piece:
            continue
        try:
            toks = tokens(piece)
        except ValueError:
            continue
        for s in segments(toks) if {w.strip(",") for t in toks for w in t.split()} & set(GIT_NEVER) - {"apply"} else ():   # a refused verb as a word of its own (merge-base is none), also in a list or a string
            while s and (re.fullmatch(r"[A-Za-z_]\w*=.*", s[0]) or s[0] in WRAPPERS or s[0] == "eval"):
                s = s[1:]
            if s and "$" in s[0]:
                return "the code hands a shell a program given by a variable, and names a step of git that is refused; write the program out in full instead of a variable" \
                    + ("; a Python script that only edits text passes where it imports only modules such as re, json and pathlib, starts no program, and is the one script of its line: run the edit in one call, and the tests or a second script in another" if "python" in CALL[0] else "")
    if GIT_LIB.search(text or "") and GIT_LIB_CALL.search(text or ""):
        return "the code commits or pushes through a git library"
    return None


# the only keys of git configuration that `git -c` may set: none of them runs a program or loads a file (section and key ignore case)
GIT_OPTS = {"-C", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix", "--exec-path", "--list-cmds", "-p", "--paginate", "-P", "--no-pager", "--bare",
            "--no-replace-objects", "--no-lazy-fetch", "--no-optional-locks", "--no-advice", "--literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs",
            "--attr-source", "-v", "--version", "-h", "--help", "--html-path", "--man-path", "--info-path"}   # git's own options before the verb
GIT_KEYS_OK = re.compile(r"color\..+|core\.(?:quotepath|abbrev)|log\.date|diff\.(?:renames|noprefix)|user\.(?:name|email)|advice\..+|i18n\..+", re.I)
GIT_VERB_WORD = re.compile(r"\b(?:" + GIT_WORDS + r")\b")


def printed(args):
    """What echo or printf makes of these words, as written and with its escapes read; printf's format filled in with the words after it."""
    ws = list(itertools.dropwhile(lambda a: re.fullmatch(r"-[neE]+|--", a), args))
    outs = [" ".join(ws)]
    if ws and "%" in ws[0]:
        it, n = iter(ws[1:]), max(1, len(re.findall(r"%[^%]", ws[0])))
        outs.append("".join(re.sub(r"%(?:%|[-+ #0\d.*]*[A-Za-z])", lambda m: "%" if m.group(0) == "%%" else next(it, ""), ws[0]) for _ in range(-(-max(1, len(ws) - 1) // n))))
    return list(dict.fromkeys(outs + [unescaped(re.sub(r"\\0(?=[0-7])", r"\\", t)) for t in outs]))   # echo writes an octal one \0NNN


@functools.lru_cache(maxsize=16)
def put_texts(raw):
    """The texts a line may put in a file, which it may then run: its here-documents and here-strings, its quoted texts and what each echo
    and printf of it prints (also without a last digit, which may be the 1 of 1>FILE); and, where more than one of them, or one in a loop, may make the text, each word of those."""
    left, docs = heredocs(raw, False)
    try:
        toks = tokens(left)
    except ValueError:
        return docs, []
    said = [printed(s[k + 1:]) + printed(s[k + 1:-1]) * bool(re.fullmatch(r"\d", s[-1])) for s in segments(toks) for k in [next((k for k, w in enumerate(s) if os.path.basename(w.lstrip("\\")).lower() in ("echo", "printf", "print")), None)] if k is not None]
    pieces = [w for ts in said for t in ts for w in t.split()] if len(said) > 1 or {"for", "while", "until", "select"} & set(toks) else []
    return docs + [b for a, b in zip(toks, toks[1:]) if a == "<<<"] + [t for t in toks if re.search(r"\s", t)] + [t for ts in said for t in ts] + ["".join(ts[-1] for ts in said)] * (len(said) > 1), pieces


@functools.lru_cache(maxsize=16)
def overwritten(run, raw):
    """Whether the line may write the script it runs: a redirection to a file of its name, or a program that writes one given it."""
    try:
        toks = tokens(heredocs(raw, False)[0])
    except ValueError:
        return True
    name = lambda w: os.path.basename(run if set("*?[{$`") & set(w) else w.split("=", 1)[-1]).casefold()  # noqa: E731  a name the shell fills in may be any
    return any(">" in a and name(b) == name(run) for a, b in zip(toks, toks[1:])) \
        or any(name(w) == name(run) for s in segments(toks) if {os.path.basename(w).lower() for w in s} & {"tee", "cp", "mv", "ln", "install", "rsync", "dd", "sed", "curl", "wget"} for w in s[1:])


@functools.lru_cache(maxsize=16)
def puts_git(raw):   # asked once for a line, not once for each script it runs
    docs = heredocs(raw, False)[1] if said(raw) != raw else []
    return any(code_refusal(unquoted(t), "" if t in docs else unquoted(said(t))) for t in dict.fromkeys([raw] + put_texts(raw)[0]))


def written_here(raw):
    """A script that does not exist yet, or that the line writes anew, is being run: it may be written by the same line. Read the line, and what it puts in files, as code."""
    return "it runs a script that does not exist yet or that it writes itself, and the line names a refused step of git" if puts_git(raw) or puts_git(CALL[0]) else None


def unfilled(word):
    """Whether a word holds a value the check cannot tell: a substitution, or a variable the line of the call does not set, each time plainly."""
    names = re.findall(r"\$\{?([A-Za-z_]\w*)", word)
    sets = [re.findall(r"(?<![\w$])%s\+?=(\S*)|\bfor %s in ([^;\n]*)" % (n, n), CALL[0]) for n in names]
    return "`" in word or word.count("$") != len(names) or any(not v or any(set("$`(") & set(a + b) for a, b in v) for v in sets)


def git_verb(args, cwd):
    """Why the git command with these arguments (the words after `git`) is refused, or None."""
    i, where = 0, cwd
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        cfg = args[i + 1] if a in ("-c", "--config-env") and i + 1 < len(args) else a[2:] if a.startswith("-c") and len(a) > 2 else a.split("=", 1)[1] if a.startswith("--config-env=") else None
        if cfg is not None and not GIT_KEYS_OK.fullmatch(cfg.split("=", 1)[0]):
            return "it sets on the command line a key of git configuration that is not on the short list of keys that run nothing (such as color.ui)"
        if a in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix", "--exec-path", "--list-cmds") and i + 1 < len(args):
            v = args[i + 1]
            if a == "-C":
                where = os.path.join(where, v)
            if a == "--exec-path":
                return "it runs git programs from another folder"
            i += 2; continue
        if a.startswith("--exec-path="):
            return "it runs git programs from another folder"
        if not (a.startswith("-c") or a.split("=", 1)[0] in GIT_OPTS):   # git refuses it, so the word before it may have been a wrapper's option and its value (env -u git -u diff)
            return "it gives git an option before its verb that git does not know"
        i += 1
    if i >= len(args):
        return None
    verb, rest = args[i], args[i + 1:]
    opts = [r for r in rest if r.startswith("-")]
    plain = [r for r in rest if not r.startswith("-")]
    has = lambda *o: any(r.split("=", 1)[0] in [x[:n] for n in range(min(3, len(x)), len(x) + 1)] for r in rest for x in o)  # noqa: E731  (git takes any unique start of a long option)
    short = lambda ch: any(re.fullmatch(r"-[A-Za-z]*" + ch + r"[A-Za-z]*", r) for r in opts)  # noqa: E731

    def glued():   # the 2 of 2>/dev/null arrives here as a name: how to write it, where the line passes without it
        n = next((r for r in rest if re.fullmatch(r"\d", r)), None)
        return f" (a {n}>/dev/null is read here as the name {n}: leave it out, or write {{ git {verb} ...; }} {n}>/dev/null)" if n and git_verb(args[:i + 1] + [r for r in rest if not re.fullmatch(r"\d", r)], cwd) is None else ""
    if has("--upload-pack", "--receive-pack", "--exec") or (verb in ("clone", "ls-remote") and any(r.startswith("-u") for r in opts)):
        return "it runs a program of its own choice on the other end"
    if verb in GIT_NEVER and verb != "apply":
        return GIT_NEVER[verb]
    if verb == "apply":
        return "it applies a patch to the index" if has("--index", "--cached", "-3", "--3way") else None
    if verb not in GIT_SAFE:
        return f"git does not know the verb {verb!r} as its own, so it may be an alias"
    # the files a reading verb writes when asked (log/diff --output, format-patch -o, archive -o, bundle create, clone and init into a folder): not into .git
    outs = [rest[k + 1] for k, r in enumerate(rest[:-1]) if r in ("-o", "--output", "--output-directory")] + [r.split("=", 1)[1] for r in rest if r.startswith(("--output=", "--output-directory="))]
    outs += [r[2:] for r in opts if r.startswith("-o") and len(r) > 2] + (plain[1:2] if verb == "bundle" and plain[:1] == ["create"] else []) + (plain[1:][-1:] if verb == "clone" else plain[-1:] if verb == "init" else [])
    if any(dot_git(o, where) for o in outs):
        return "it writes a file into the .git folder"
    if verb == "hash-object":
        return "it writes an object into the repository (only git hash-object without -w is allowed)" if short("w") else None
    if verb == "fetch":   # into remote-tracking branches and FETCH_HEAD only; a refspec of our own (also read from stdin) or a force can move a branch or a tag
        # --prune only drops remote-tracking branches; --prune-tags (any start of it past "--prune-") deletes local tags
        if short("f") or short("u") or short("P") or has("--force", "--update-head-ok", "--refmap", "--set-upstream", "--stdin") or any(r.split("=", 1)[0].startswith("--prune-") for r in opts) or any(":" in r or r == "tag" or unfilled(r) for r in plain[1:]):
            return "it can move a branch or a tag (only git fetch [<remote>] [<branch>] is allowed, without -f, -u, --refmap, --stdin or a refspec holding ':' or a value the line does not show)"
        return None
    if verb == "init":   # a new repository only: in one that is there, --template copies hooks into .git
        branch = ("-b", "--initial-branch", "--object-format", "--ref-format")
        dirs = [os.path.join(where, r) for k, r in enumerate(rest) if not r.startswith("-") and not (k and rest[k - 1] in branch)] or [where]
        if has("--template", "--separate-git-dir") or any(a.startswith(("--git-dir", "--work-tree", "--bare")) for a in args[:i]) \
                or any(os.path.exists(os.path.join(d, ".git")) or os.path.exists(os.path.join(d, "HEAD")) for d in dirs):
            return "it re-initialises a repository that is there, or copies hooks into it (only git init of a new folder, without --template or --separate-git-dir, is allowed)"
        return None
    if verb == "clone":
        return "it takes hooks or configuration of its choice (--template, --separate-git-dir, -c)" if has("--template", "--separate-git-dir", "--config") or short("c") else None
    if verb == "remote":
        reading = plain[:1] in ([], ["show"], ["get-url"]) and all(o in ("-v", "--verbose", "-n", "--push", "--all") for o in opts)
        return None if reading else "it changes the remotes in .git/config (only git remote, -v, show and get-url are allowed)"
    if verb == "grep":
        return "it opens the files in a program of its choice" if has("--open-files-in-pager") or any(re.match(r"-[A-Za-z]*O", r) for r in opts if not r.startswith("--")) else None
    if verb == "fsck":
        return "it writes into .git/lost-found" if has("--lost-found") else None
    if verb == "bisect":
        return None if plain[:1] == ["log"] else "it moves HEAD and writes refs/bisect (only git bisect log is allowed)"
    if verb == "bundle":
        return None if plain[:1] in (["create"], ["verify"], ["list-heads"]) else "it writes objects into the repository"
    if verb == "lfs":
        return None if plain[:1] in (["ls-files"], ["status"], ["env"], ["version"]) else "it installs hooks, rewrites history or changes files (only git lfs ls-files, status, env and version are allowed)"
    if verb == "sparse-checkout":
        return None if plain[:1] == ["list"] else "it writes .git/info/sparse-checkout (only git sparse-checkout list is allowed)"
    if verb == "rm":
        return None if has("--cached") else "it deletes files and stages that (only git rm --cached is allowed)"
    if verb == "stash":
        return None if plain[:1] in (["list"], ["show"]) else "it makes a stash commit or throws stashed work away (only git stash list and show are allowed)"
    if verb in ("branch", "tag"):   # listing only: a name without --list (or tag --verify) makes one
        # an option that takes a value takes the next word whatever it is (--sort --sort, --sort -committerdate, --contains HEAD), also cut short (--so)
        opts, names, odd, k = [], [], [], 0   # odd: such a word with one dash that is no sort key; -authordate is one only right after the verb, as read as options it is -a -u thordate
        while k < len(rest):
            a, k = rest[k], k + 1
            if a == "--":
                names += rest[k:]; break
            if len(a) > 3 and a[:2] == "--" and any(o.startswith(a) for o in ("--contains", "--no-contains", "--merged", "--no-merged", "--points-at", "--sort", "--format")):
                odd += [r for r in rest[k:k + 1] if r[:2] != "--" and r.split(":")[0] not in ("-committerdate", "-creatordate", "-taggerdate", "-refname", "-version", "-v") and (r != "-authordate" or k > 1)]
                k += 1
            elif a[:1] == "-":
                opts.append(a)
            else:
                names.append(a)
        has = lambda *o: any(r.split("=", 1)[0] in [x[:n] for n in range(min(3, len(x)), len(x) + 1)] for r in opts for x in o)  # noqa: E731
        writes = "dDmMcCfut" if verb == "branch" else "asumFfde"
        if any(set(writes) & set(r[1:]) for r in opts + odd if r[:1] == "-" and r[:2] != "--") or has("--cleanup", "--trailer", "--no-list", "--delete", "--move", "--copy", "--force", "--set-upstream-to", "--unset-upstream", "--edit-description", "--track", "--no-track",
                                                "--create-reflog", "--set-upstream", "--annotate", "--sign", "--local-user", "--message", "--file", "--edit") \
                or (names and not (short("l") or has("--list") or (verb == "tag" and (short("v") or has("--verify"))))):
            return f"it makes, moves or deletes a {verb} (only listing them is allowed)" + glued()
        return None
    if verb == "checkout":
        if "--" in rest or short("f") or short("p") or short("B") or short("m") or has("--force", "--patch", "--ours", "--theirs", "--merge", "--pathspec-from-file", "--overlay", "--no-overlay"):
            return "it overwrites files of the working tree (git checkout -- <path>)"
        names = [r for k, r in enumerate(rest) if not r.startswith("-") and not (k > 0 and rest[k - 1] in ("-b", "--orphan"))]   # the branch or commit to switch to
        if len(names) > 1 or any(p in (".", "*") or os.path.exists(os.path.join(where, p)) for p in names):
            return "it overwrites files of the working tree (git checkout <path>)" + glued()
        return None
    if verb == "switch":
        return "it throws changes away or resets a branch" if short("f") or short("C") or has("--force", "--discard-changes", "--force-create") else None
    if verb == "restore":
        staged_only = (has("--staged") or short("S")) and not (has("--worktree") or short("W"))
        return None if staged_only else "it overwrites files of the working tree (only git restore --staged is allowed)"
    if verb == "config":
        reading = has("--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "--get-color", "--get-colorbool") or short("l") or plain[:1] in (["get"], ["list"])
        return None if reading else "it changes the configuration of git (an alias or a hook could be set this way)"
    if verb == "reflog":
        return "it changes the reflog" if plain[:1] in (["expire"], ["delete"], ["drop"], ["write"]) else None
    if verb == "worktree":
        return None if plain[:1] == ["list"] else "it adds, moves or removes a worktree (only git worktree list is allowed)"
    if verb == "notes":
        return None if (not plain or plain[0] in ("list", "show")) and not has("--ref") else "it changes notes of commits"
    if verb == "submodule":
        return None if plain[:1] in ([], ["status"], ["summary"]) else "it changes submodules or .git/config (only git submodule status and summary are allowed)"
    return None   # the other verbs of GIT_SAFE read, apart from the output files above; mv, rm --cached, checkout, switch and restore --staged are as decided above


def gh_verb(args):
    plain = [a for a in args if not a.startswith("-")]
    if tuple(plain[:2]) in GH_WRITE:
        return f"gh {plain[0]} {plain[1]} publishes"
    if plain[:1] == ["api"]:
        meth = next((args[k + 1] for k, a in enumerate(args[:-1]) if a in ("-X", "--method")), None) or next((a.split("=", 1)[1] for a in args if a.startswith("--method=")), None)
        if (meth and meth.upper() != "GET") or any(a in ("-f", "-F", "--field", "--raw-field", "--input") or a.startswith(("--field=", "--raw-field=", "--input=")) for a in args):
            return "gh api with a writing method can make commits on the remote"
    return None


def segments(toks):
    """Split the tokens at the operators into the words of each simple command; redirections are dropped with their target."""
    out, cur, skip = [], [], False
    for t in toks:
        if skip:
            skip = False; continue
        if t in SPLIT or set(t) <= set(";&|()") and t:
            if cur:
                out.append(cur)
            cur = []
        elif REDIR.match(t) or t and set(t) <= set("<>&"):   # an empty word (echo "") is a word
            skip = True
        else:
            cur.append(t)
    if cur:
        out.append(cur)
    return out


def begins(word, cwd):
    """Could this word, read as a path from cwd, lead through a file that is there? Its first part must exist. One look
    for each word of a long line, where following every word through its links would take seconds."""
    p = os.path.expanduser(word)
    if not p or "\0" in p:
        return False
    parts = p.split(os.sep)
    return os.path.lexists(os.path.join(cwd, os.sep.join(parts[:2]) if p.startswith(os.sep) else parts[0]))


def dot_git(word, cwd):
    """Whether a word of a line names .git: a quote or a pattern can hide it from the text ('.g'it, .[g]it), and so can a
    link that is already there (g/hooks, where g -> .git). The part after '=' (of=PATH) and the tail of a glued short
    option (-tPATH) are read too."""
    for w in {word, word.split("=", 1)[-1]} | ({word[k:] for k in range(2, len(word))} if word[:1] == "-" and word[1:2] != "-" else set()):
        if any(c.startswith(".") and fnmatch.fnmatch(".git", c.lower()) for c in w.split("/")):
            return True
        full = os.path.join(cwd, os.path.expanduser(w))   # where it leads, and each name a link on the way stands at (x -> .git/hooks/pre-commit -> elsewhere)
        if w and not w.startswith("-") and begins(w, cwd) and any(".git" in p.casefold().split(os.sep) for p in [os.path.realpath(full)] + named_as(full)):
            return True
    return False


def builtin_values(prog, args):
    """Names set by shell builtins. None means the value cannot be read as a literal path."""
    if prog == "printf" and args and args[0].startswith("-v"):
        if args[0] == "-v" and len(args) < 2:
            return
        name, words = (args[1], args[2:]) if args[0] == "-v" else (args[0][2:], args[1:])
        if words[:1] == ["--"]:
            words = words[1:]
        fmt = words[0] if words else ""
        value = "".join(words[1:]) if fmt == "%s" else fmt if "%" not in fmt and "\\" not in fmt else None
        yield name, value if value and not re.search(r"[$`*?\[\]{}]", value) else None
    elif prog in ("read", "mapfile", "readarray", "getopts"):
        # Include the implicit outputs too. Option arguments can be names, as in read -a NAME.
        if prog == "getopts":
            names = (args[2:3] if args[:1] == ["--"] else args[1:2]) + ["OPTARG", "OPTIND"]
        else:
            names = args + ["REPLY" if prog == "read" else "MAPFILE"]
        for name in names:
            if prog == "read" and re.fullmatch(r"-[ers]*a.+", name):
                name = name.split("a", 1)[1]
            if not name.startswith("-"):
                yield name, None
    elif prog in ("declare", "typeset", "local", "readonly", "export"):
        for arg in args:
            if ASSIGN.fullmatch(arg):
                name, value = arg.split("=", 1)
                yield name.rstrip("+"), value if re.fullmatch(r"[a-zA-Z0-9_./-]+", value) and not name.endswith("+") else None


def expansions(raw):
    """The line with the variables it sets plainly put in, as far as a text can follow them (p=.gi; ${p}t, ${p:-.gi}t,
    ${p%x}t, a=(.gi), ${!r}, for p in a b). A value set at run time (p=$(...), read p) is not seen; one that holds another
    variable (p=$HOME/.gi) is put in as it is written and filled in again. Two lists come back: the whole line, in at
    most 20 values of a name and 50 combinations; and, where that left a value out, each word that holds a variable, on
    its own, in every combination of its values. Past 20000 of those the second is None: the line cannot be read."""
    sets, held = {}, {}
    for name, val in re.findall(r"(?<![\w$])([A-Za-z_]\w*)\+?=((?:'[^']*'|\"[^\"]*\"|[^ \t\n;&|()<>'\"])*)", raw):
        if "`" not in val and "$(" not in val and not val.endswith("$") and not re.search(r"\$\{?" + name + r"\b", val):   # not p=$(...), nor PATH=$PATH:x, which names itself
            # $a as ${a}, so that the text after it stays apart: p=$a; ${p}t is ${a}t
            (held if "$" in val else sets).setdefault(name, []).append(re.sub(r"\$([A-Za-z_]\w*)", r"${\1}", val.replace("'", "").replace('"', "")))
    for name, val in re.findall(r"\$\{([A-Za-z_]\w*):?=([^}]*)\}", raw):   # ${p:=x} and ${p=x} set p where it is not set
        if "`" not in val and "$(" not in val:
            (held if "$" in val else sets).setdefault(name, []).append(val.replace("'", "").replace('"', ""))
    for name, vals in re.findall(r"(?<![\w$])([A-Za-z_]\w*)\+?=\(([^)]*)\)", raw) + re.findall(r"\bfor\s+([A-Za-z_]\w*)\s+in\s+([^;\n]*)", raw):
        if "$" not in vals and "`" not in vals:
            sets.setdefault(name, []).extend(v.strip("'\"") for v in vals.split())
    for name, vals in held.items():   # after the plain values, so that one that holds a variable never pushes a plain one out of the 20 that are read
        sets.setdefault(name, []).extend(vals)
    sets = {name: list(dict.fromkeys(vals)) for name, vals in sets.items()}
    def result(v, o):   # what ${p%x}, ${p#x}, ${p/a/b} give; for any other form (${p:0}, ${a[0]}) the plain value
        if o.startswith("/"):
            a, _, b = o.lstrip("/").partition("/")
            return v.replace(a, b) if a else v
        m = re.fullmatch(r"(%%?|##?)(.*)", o)
        if not m:
            return v
        cuts = range(len(v), -1, -1) if m.group(1) in ("%", "##") else range(len(v) + 1)
        for i in cuts:
            if fnmatch.fnmatchcase(v[i:] if m.group(1)[0] == "%" else v[:i], m.group(2)):
                return v[:i] if m.group(1)[0] == "%" else v[i:]
        return v
    def fill(text, most, each=None):   # the text in the combinations of the values of the names it holds, and whether some were left out
        named, more = set(), set(re.findall(r"\$\{?!?([A-Za-z_]\w*)", text))
        while more - named:   # ${!r} names the variable whose name r holds; p=$a holds a
            named |= more
            more = {x for n in named for v in sets.get(n, ()) for x in [v] + re.findall(r"\$\{([A-Za-z_]\w*)", v)}
        out, cut = [text], False
        forms = ((r"\$\{!%s\b", lambda v, m: "${" + v), (r"\$(?:%s\b|\{%s\b([^}]*)\})", lambda v, m: result(v, m.group(1) or "")))
        for form, put in forms + forms[1:] * (3 if any("$" in v for n in named for v in sets.get(n, ())) else 0):   # again where a value held a variable
            for name in [n for n in sets if n in named]:
                new = list(dict.fromkeys(re.sub(form.replace("%s", name), lambda m: put(v, m), t) for t in out for v in sets[name][:each]))
                cut, out = cut or len(new) > most or len(sets[name]) > len(sets[name][:each]), new[:most]
        return out, cut
    # ${p:-word} gives the word where p is not set, and the value where it is
    starts = list(dict.fromkeys((re.sub(r"\$\{[A-Za-z_]\w*:?[-=+]([^}]*)\}", r"\1", raw), raw)))
    texts, words, cut = [], [], False
    for start in starts:
        out, left = fill(start, 50, 20)
        texts, cut = texts + out, cut or left
    for word in dict.fromkeys(w for start in starts for w in re.findall(r"[^ \t\n]*\$[^ \t\n]*", start)) if cut else ():
        words += fill(word, 20001)[0]
        if len(words) > 20000:
            return [t for t in dict.fromkeys(texts) if t != raw], None
    return [t for t in dict.fromkeys(texts) if t != raw], list(dict.fromkeys(words))


QUOTED = re.compile(r"""\\[^\n](?:(?:\\\n)*#)*|(?<=[^ \t\n;&|(])(?:\\\n)+#|\\.|'[^']*'|"(?:\\.|[^"\\])*"|(?<![^ \t\n;&|(])#[^\n]*(\Z)?""", re.S)   # what a `<<` may stand in without opening a here-document; group 1: a comment up to the end (bash splits words at space, tab and new line only); a # behind an escaped character goes on with its word, also over a line that ends in \; a # after a ) is hashes()'


HASHED = re.compile(r"\)(?:\\\n)*#")   # also over lines that end in \
# a bracket and its end with nothing between that opens another, begins a comment or leaves a quote open: it ends there whatever quote or comment it stands in itself
INNER = r"""(?:[^{}()\[\]'"\\`#]|(?<![$\[])\[(?!\[)|\](?!\])|(?<![ \t\n;&|(`])#|\\[^'"`#$ \t\n])"""
INNER = f"(?:{INNER}|'{INNER}*'|\"{INNER}*\")*"
FLAT = r"""(?:[^{}()\[\]'"\\`#]|(?<![ \t\n;&|(`])#|\\[^'"`#$ \t\n]|'[^{}()\[\]'"\\`#]*'|"[^{}()\[\]'"\\`#]*")*"""   # the shell counts each [ inside a subscript, so only one that holds none ends for sure
CLOSED = re.compile(r"\$\{%s\}|(?<!\\)\(%s\)|\$\[%s\]|(?<!\\)\[\[(?=[ \t\n])%s(?<=[ \t\n])\]\](?![^ \t\n;&|()<>])|(?<!\\)`%s`|(?<![\\$\[])\[(?!\[)%s\]" % (INNER, INNER, INNER, INNER, INNER.replace("`#]", "`#\\n]"), FLAT))
# what a # behind a blank may stand in without opening a comment, and what ends it; `...` ends a comment too
OPENS = {"${": "}", "`": "`", "[[": "]", "$[": "]", "((": ")", "@(": ")", "?(": ")", "*(": ")", "+(": ")", "!(": ")", "[": "]"}


def opened(start, text):
    """Where start first opens a bracket of OPENS, or None: its two characters may stand on two lines that a \\ joins, and a [ is a
    subscript's only behind a name (a[0]=) or, in an array's list, anywhere (a=([0]=x))."""
    if start != "[":
        return re.search(r"(?:\\\n)*".join(map(re.escape, start)) + r"(?![^ \t\n;&|()<>\\])" * (start == "[["), text)
    listed = re.search(r"=(?:\\\n)*\(", text)
    return min((m for m in (re.search(r"\w(?:\\\n)*\[", text), listed and re.compile(r"\[").search(text, listed.end())) if m), key=lambda m: m.start(), default=None)


def plain_texts(raw):
    """The spans of a line that are text in every reading of it: what stands in '...' or in a "..." where nothing runs,
    and the body of a here-document that only cat or an interpreter reads. Only up to the first thing whose end takes a
    shell to tell: a substitution, a ${...}, a )# or a # that an open bracket may keep from being a comment."""
    at, out, pos, bracket = [], [], 0, False
    left, docs = heredocs(raw, False, lambda ln: not fed_to(ln, INTERP | {"cat"}), at=at)
    if "$'" in raw or len(re.findall(r"(?<!<)<<(?!<)", left)) != len(docs):
        return []
    if docs:   # a body stays among the words of a line that runs anything else, a shell perhaps
        try:
            if not {re.sub(r"^python3\.\d+$", "python3", s[0]) for s in segments(tokens(left))} <= TEXT_LINE | INTERP:
                return []
        except ValueError:
            return []
    while True:
        m = QUOTED.search(raw, pos)
        doc = next((d for d in at if pos <= d[0] and (not m or d[0] <= m.start())), None)
        gap = raw[pos:doc[0] if doc else m.start() if m else len(raw)]
        if re.search(r"`|\$[({\[]|\)(?:\\\n)*#", gap):
            return out
        bracket = bracket or "(" in gap or "[" in gap
        if doc:
            if not doc[2] and re.search(r"[$`\\]", raw[doc[0]:doc[1]]):   # under an unquoted delimiter the shell reads the body
                return out
            out.append(doc[:2]); pos = doc[1]
            continue
        if not m or m.group(0)[0] == "#" and bracket or m.group(0)[0] == '"' and re.search(r"`|\$[({\[]", m.group(0)):
            return out
        if m.group(0)[0] in "'\"":
            out.append(m.span())
        pos = m.end()


def hashes(raw, whole=True):
    """The readings of a line whose # may open a comment or not: after the ) of a $(...) it goes on with the word, after
    the ) of a subshell it opens one (given here a space before it); behind a blank it opens none inside a bracket of
    OPENS that may end after it, on whatever line, and one inside `...` ends with it. Which one it is takes a whole shell to tell, and what
    follows is hidden, or by a quote on the wrong side of it, so the line is read in every combination: such a # as the comment it
    may be, as a new line, and up to the next `. None for more than three )# outside plain_texts, or more than 32 readings."""
    lists = whole and "\0" not in raw and bool(re.search(r"=(?:\\\n)*\(", raw))
    sure_ = plain_texts(raw) if "#" in raw or lists else []   # nothing in these opens a bracket or a comment
    text, last, opens = raw, None, []   # without each bracket that ends where it seems to, and each comment before the first that does not: an opening one in it opens nothing
    for a, b in sure_:
        text = text[:a] + re.sub(r"[^\n]", "_", text[a:b]) + text[b:]
    while "#" in text and text != last:
        last, text = text, CLOSED.sub(lambda m: re.sub(r"[^\n]", "_", m.group(0)), text)
        opens = [(m.start(), start, raw.rfind(end) if end in raw else len(raw)) for start, end in OPENS.items() for m in [opened(start, text)] if m]
        sure = min([len(raw)] + [k for k, _, _ in opens] + [m.start() for m in [re.search(r"\)(?:\\\n)*#|<<|\$'", raw)] if m])   # up to here every quote is read as the shell reads it
        text = QUOTED.sub(lambda m: "#" + "_" * (len(m.group(0)) - 1) if m.group(0)[0] == "#" and m.start() < sure else m.group(0), text)
    odd = [m.span() for m in re.finditer(r"(?<=[ \t\n;&|(`])#+", raw) if any(k < m.start() <= end for k, _, end in opens) and not any(a <= m.start() < b for a, b in sure_)]
    ways = [("", 0)]   # what is read so far, and up to where
    for p, q in odd:
        end = len(raw) if raw.find("\n", p) < 0 else raw.find("\n", p)
        tick = raw.find("`", p, end) if any(k < p for k, start, _ in opens if start == "`") else -1
        loud = re.search(r"['\"\\<]", raw[p:end])   # else the comment hides nothing but itself: it is read as a line
        ways = [w for t, at in ways for w in ([(t, at)] if at > p else [(t + raw[at:p] + "\n", q)] + [(t + raw[at:end], end)] * bool(loud) + [(t + raw[at:p], tick)] * (tick >= 0))]
        if len(ways) > 32:
            return None
    ways = list(dict.fromkeys([raw] + [t + raw[at:] for t, at in ways]))
    out = []
    for t in ways:
        cuts = [m.span() for m in HASHED.finditer(t) if odd or not any(a <= m.start() < b for a, b in sure_)]
        if len(cuts) > 3 or len(out) > 64:
            return None
        ps = [t[a:b] for a, b in zip([0] + [b for _, b in cuts], [a for a, _ in cuts] + [len(t)])]
        out += ["".join(a + b for a, b in zip(ps, ends + ("",))) for ends in itertools.product((")#", ") #"), repeat=len(cuts))]
    # an operator in an array's list is an error, after which bash drops the line it stands on and runs the next ones: it counts where that
    # line opens a quote, a bracket or a here-document. Not in a program's file (\0), where reading it once more for each takes long
    bad = []
    for i in [m.start() for m in re.finditer(r"=(?:\\\n)*\(", raw) if not any(a <= m.start() < b for a, b in sure_)][:20] if lists else ():
        words = QUOTED.sub(lambda q: "_" * len(q.group(0)), raw[raw.index("(", i) + 1:])
        for _ in "123":   # $(...) in the list is no error
            words = re.sub(r"\$\([^()]*\)", lambda q: "_" * len(q.group(0)), words)
        op = re.search(r"[;&|<>()]", words)
        at = len(raw) - len(words) + op.start() if op and op.group(0) != ")" else len(raw)
        end = re.compile(r"(?<!\\)\n|\Z").search(raw, at).start()   # with the lines a \ joins to it
        if re.search(r"['\"`\[{(]|<<", raw[at:end]):
            bad.append((i, end))
    alone = [[x] for x in bad[:3]] + [[x for k, x in enumerate(bad) if not k or x[0] >= bad[k - 1][1]]] * (len(bad) > 1)   # each on its own, and all at once
    for cuts in alone:
        more = hashes("".join(raw[a:b] for a, b in zip([0] + [e for _, e in cuts], [i for i, _ in cuts] + [len(raw)])), False)
        if more is None:
            return None
        out += more
    return list(dict.fromkeys(out))


HASHES = "it holds )# more than three times, or too many # inside an open ${...}, `...`, [[ ]] or (( )), where the check cannot tell a comment from a word: write a space before each # that opens a comment, and long text to a file first"


def literal(raw):   # each wildcard inside quotes as a stand-in that matches nothing, and that no path holds (begins)
    return QUOTED.sub(lambda q: re.sub(r"[*?[]", "\0", q.group(0)) if q.group(0)[:1] in "'\"" else q.group(0), raw)


def heredocs(raw, ran=True, runs=lambda line: False, quoted=True, at=None):
    """The line without the body of each here-document, and the bodies left out: a body is text for the program that
    reads it, not words of the line. What the shell runs inside a body ($(...), `...`) stays, each as a line of its own
    (with ran), and a body stays whole when runs(the line that opens it) says so (line_writes: a shell reads the body as
    commands). A `<<` inside a quote, after a `#` or after a `((` or `$[` (a shift in arithmetic) opens nothing, and a
    substitution on the line of a `<<` may go on over the next lines, which the shell then runs: from there on the line
    is left as it stands. Under a quoted delimiter (<<'EOF') the shell runs nothing in the body, so with quoted none of
    it stays. at: a list that gets each body's start and end, and whether its delimiter is quoted."""
    seen, out = [0, False], []   # where the last here-document ended; whether a `<<` stood in a quote or a comment, or beside a substitution

    def cut(m):
        head = QUOTED.sub(lambda q: "\0" if q.group(1) is not None else "", raw[seen[0]:m.start()])
        seen[1] = seen[1] or bool(re.search(r"\(\(|\$\[", head)) or ("${" in head and head.count("{") > head.count("}")) or "[" in head and bool(opened("[", CLOSED.sub("", head)))   # (( )), $(( )), $[ ], a[1<<E ] or ${a:1<<E } may still be open: read the rest as it stands
        rest = QUOTED.sub("", m.group(3))
        seen[1] = seen[1] or bool(re.search(r"(?<!<)<<(?!<)", head))   # a << not read as a here-document stands before: this one may lie in its body
        # the shell ends the body only at the delimiter alone on its line (after tabs with <<-), and under an unquoted one
        # it joins a line that ends in \ to the next before it looks: otherwise the text is read as it stands
        end = m.group(0)[m.group(0).rfind("\n") + 1:]
        if (end.lstrip("\t") if m.group(0).startswith("<<-") else end) != m.group(2) or not m.group(1) and "\\\n" in m.group(4):
            seen[1] = True
        if seen[1] or head.endswith("\0") or set("'\"") & set(head + rest) or re.search(r"\$\(|`|[<>]\(", m.group(3)) or rest.endswith("\\"):   # a \ at the end goes on over the next line
            seen[1] = True
            return m.group(0)
        seen[0] = m.end()
        if runs(raw[raw.rfind("\n", 0, m.start()) + 1:m.start()] + "\n" + m.group(3)):   # the opening line, broken where the here-document starts
            return m.group(0)
        if not m.group(1) and re.search(r"\$\{[^}]*=", m.group(4)):   # an unquoted body that sets a variable (${p:=x}) sets it for the rest of the line: read it whole
            return m.group(0)
        out.append(m.group(4))
        if at is not None:
            at.append((*m.span(4), bool(m.group(1))))
        ran_ = ["$(" + s + ")" for s in substitutions(m.group(4))] + re.findall(r"`[^`]*`", m.group(4)) if ran and not (quoted and m.group(1)) else []
        # a quote, an escape, a comment, a ${...} or a case pattern may hold a ) that ends nothing, and an escaped ` pairs the others otherwise: read the body whole
        if any(re.search(r"['\"\\#{]|<<|\bcase\b", s) for s in ran_) or ran_ and "\\" in m.group(4):
            return m.group(0)
        return "<<" + m.group(2) + m.group(3) + "".join("\n: " + s for s in ran_)
    return re.sub(r"(?<!<)<<-?[ \t]*(['\"]?)([\w.-]+)\1(?![^ \t\n;&|<>()])([^\n]*)\n(|.*?\n)[ \t]*\2[ \t]*(?=\n|$)", cut, raw, flags=re.S), out


# programs that run nothing, as written: ./cat or /bin/cat may be any program
TEXT_LINE = {"cat", "tee", "echo", "printf", "mkdir", "cd", "pwd", "ls", "date", "true", "wc", "head", "tail", "grep", "stat"}


def fed_to(line, progs):
    """Whether the here-document that the opening line (as heredocs gives it to runs) starts goes to one of progs: the last
    command before its << and every command after its delimiter; programs as written, python3.N as python3."""
    head, _, tail = line.partition("\n")
    if head[-1:] not in (" ", "\t"):   # 3<<E or {fd}<<E sends the body elsewhere than standard input
        return False
    try:
        toks, after = tokens(head), segments(tokens(tail))
    except ValueError:
        return False
    before = segments(toks)
    return bool(before) and toks[-1] not in SPLIT and all(re.sub(r"^python3\.\d+$", "python3", s[0]) in progs and s[1:2] in ([], ["-"]) for s in before[-1:] + after)   # code from standard input, not -c or a script


GIT_EXCLUDE_PROGS = {"rsync": "eBTMf", "tar": "bCfFgHIKLNsTVX", "bsdtar": "bCfFgHIKLNsTVX", "gtar": "bCfFgHIKLNsTVX", "grep": "efmABCDd", "rg": "efmABCDgMtuEj"}
GIT_EXCLUDE_VAL = re.compile(r"(?:[\w.*/-]*/)?\.git[/*]*", re.I)


def git_excluded(segs, raw):
    """The `--exclude` / `--exclude-dir` `.git` option tokens in rsync, grep, rg and tar segments, as a Counter,
    so they are not misread as writing into `.git`. Ignored after `--`, behind an option that takes a value, when the
    program is named by a local path, or when redefined by an alias/function."""
    out = collections.Counter()
    if re.search(r"\b(?:rsync|tar|bsdtar|gtar|grep|rg)[ \t]*\([ \t]*\)|\b(?:function|alias|hash|autoload)\b[^\n;&|]*?\b(?:rsync|tar|bsdtar|gtar|grep|rg)\b|\b(?:functions|aliases|commands)\[", raw):
        return out
    for s in segs:
        if not s:
            continue
        prog = os.path.basename(s[0].lstrip("\\")).lower()
        takes = GIT_EXCLUDE_PROGS.get(prog)
        if takes is None or ("/" in s[0] and not s[0].startswith(("/bin/", "/usr/", "/opt/homebrew/bin/"))):
            continue
        args = s[1:]
        end = args.index("--") if "--" in args else len(args)
        first = sum(ch in takes for ch in args[0]) + 1 if prog in ("tar", "bsdtar", "gtar") and args and args[0][:1] != "-" else 0
        free = (r"(?!-).*|-(?![A-Za-z]*[%s])[A-Za-z]+|--[\w-]+=.*|--(?:archive|verbose|quiet|recursive|compress|delete[a-z-]*|progress|stats|partial|dry-run|update|extract|get|create|gzip|bzip2|xz|zstd"
                r"|line-number|with-filename|no-filename|ignore-case|files-with-matches|files-without-match|invert-match|count|only-matching|extended-regexp|fixed-strings|perl-regexp|hidden|no-ignore)") % takes
        for k, a in enumerate(args[:end]):
            if k < first or (k > 0 and not re.fullmatch(free, args[k - 1], re.S)):
                continue
            m = re.fullmatch(r"--exclude(?:-dir)?=(.+)", a)
            if m and GIT_EXCLUDE_VAL.fullmatch(m.group(1)) and ".." not in m.group(1):
                out[a] += 1
            elif a in ("--exclude", "--exclude-dir") and k + 1 < end and GIT_EXCLUDE_VAL.fullmatch(args[k + 1]) and ".." not in args[k + 1]:
                out[a] += 1
                out[args[k + 1]] += 1
    return out


def literal_for_lines(raw):
    """If raw is a simple `for VAR in literal1 literal2 ...; do BODY; done` loop over plain literal words
    (no quotes, spaces, wildcards, substitutions or leading dashes), return BODY expanded for each item, else None."""
    m = re.fullmatch(
        r"\s*for[ \t]+([A-Za-z_]\w*)[ \t]+in[ \t]+([^;\n]+?)(?:[ \t]*;[ \t]*|[ \t]*\n[ \t]*)do(?:[ \t]+|[ \t]*\n[ \t]*)(.+?)(?:[ \t]*;[ \t]*|[ \t]*\n[ \t]*)done\s*",
        raw, re.S,
    )
    if not m:
        return None
    var, raw_items, body = m.group(1), m.group(2), m.group(3)
    items = raw_items.split()
    if not (1 <= len(items) <= 20) or not all(re.fullmatch(r"[A-Za-z0-9_@][A-Za-z0-9._:@/-]*", item) for item in items):
        return None
    if re.search(r"\b(?:for|while|until|select|done)\b", body) or "<<" in body or "$'" in body:
        return None
    if run_sets(body) or re.search(rf"(?<![\w$]){var}\+?=", body) or re.search(rf"\$\{{{var}[^}}]", body):
        return None
    pat = re.compile(rf"\$(?:{var}(?![A-Za-z0-9_])|\{{{var}\}})")
    return [pat.sub(lambda _, v=item: v, body) for item in items]


def shell_refusal(cmd, cwd, depth=0, read=False):
    """Why a shell line is refused under the rule that nobody but the owner commits, or None."""
    if depth > 6:
        return "it nests commands too deeply to be read"
    raw = str(cmd or "")
    if not depth and not read:
        CALL[0], TOOLS[2] = raw, cwd
    ways = [raw] if read else hashes(raw)
    if ways != [raw]:
        return HASHES if ways is None else next((why for t in ways for why in [shell_refusal(t, cwd, depth, True)] if why), None)
    expanded = literal_for_lines(raw)
    if expanded is not None:
        return next((why for line in expanded for why in [shell_refusal(line, cwd, depth + 1)] if why), None)
    # a here-document on a line of programs that run nothing is text, not code: its body is left out, but for what the shell runs in it ($(...), `...`).
    # A sed counts only without an e (its e command and s///e run a program), a word the shell expands (into an e) and -f (a script the line may have written)
    bare = heredocs(raw, False)[0]
    try:
        if bare != raw and all(s[0] in TEXT_LINE or (s[0] == "sed" and not any(re.search(r"[e$`\\*?\[{~]", a) or re.match(r"-[^-]*f|--f", a) for a in s[1:])) for s in segments(tokens(bare))):
            raw = heredocs(raw)[0]
    except ValueError:
        pass
    if "\\\n" in raw:   # tokens() joins a line that ends in \ to the next; read each line on its own too, should a quote have been paired otherwise than the shell does
        why = shell_refusal(raw.replace("\\\n", "\n"), cwd, depth + 1)
        if why:
            return why
    if braced(raw) != raw:   # bash spreads a brace list into words before it runs them: {git,push} is git push
        why = shell_refusal(braced(raw), cwd, depth + 1)
        if why:
            return why
    def names(text):   # a word of the text names .git
        toks = tokens(text)
        # a wildcard in quotes is a plain character to grep, rg and a sed that only reads; not where their output may go on
        # to a program that expands it (xargs, a shell, $(...)): every program on the line must only read. Each <(...) is
        # read as a command of its own, and the words after it as those of the command before (diff <(sed ...) b); two
        # splits, since a redirection takes the first as its target (grep x a > >(sh)); one glued to it (>>(sh)) is one word
        flat = lambda ts: segments([u for t in ts if t != ")" for u in (("|", "|") if re.fullmatch(r"[<>&|]*[<>]\(", t) else (t,))])
        segs, lits = flat(toks), flat(tokens(literal(text)))
        plain = not ("$(" in text or "`" in text or "case" in toks) and all(reads_only(os.path.basename(s[0]).lower(), s[1:], cwd) for s in segs)
        quiet = [(s, l) for s, l in zip(segs, lits) if plain and os.path.basename(s[0]).lower() in ("grep", "rg", "sed")]
        excl = git_excluded(segs, text)
        rest = collections.Counter(toks) - collections.Counter(w for s, _ in quiet for w in s)
        words = rest + collections.Counter(w for _, l in quiet for w in l) - excl
        return any(dot_git(w, cwd) for w in words.elements())
    # what stays open: this reads the text of a line and is not a wall; a run in profile open that is set on it can still reach git or .git by a program of its own (only OS-level separation stops that)
    try:
        toks = tokens(raw)
        segs = segments(toks)
        named = names(raw)
    except (ValueError, OSError):
        toks, segs, named = None, [], False
    scan = raw
    if len(segs) == 1 and len(segs[0]) > 1 and os.path.basename(segs[0][0]) in ("python", "python3") and os.path.basename(segs[0][1]) in ("work.py", "send.py", "ask.py") \
            and os.path.basename(os.path.dirname(segs[0][1])) == "tools":   # a note or a brief to one of the Lab's own tools is text, not a path
        scan = " ".join(w for w in segs[0] if not any(ch.isspace() for ch in w))
    elif toks is not None:
        excl = git_excluded(segs, raw)
        if excl:
            scan = " ".join((collections.Counter(toks) - excl).elements())
    filled, parts = expansions(raw)   # a variable the line sets itself, put in: p=.gi; echo x > ${p}t/hooks/pre-commit
    for t in filled + (parts or []):
        try:
            ts = tokens(t)
            ex = git_excluded(segments(ts), t)
            tscan = " ".join((collections.Counter(ts) - ex).elements()) if ex else t
            named = named or bool(DOT_GIT.search(tscan)) or names(t)
        except (ValueError, OSError):
            named = named or bool(DOT_GIT.search(t))
    progs = {os.path.basename(s[0]).lower() for s in segs if s} if toks is not None else {"?"}
    writes = not progs <= READ_PROGS or re.search(r"(?<![<>])>|\btee\b|-i\b|--in-place|-delete\b|-exec|-ok|-fprint", raw)
    if (named or DOT_GIT.search(scan) or ".git" in os.path.normpath(cwd).casefold().split(os.sep)) and writes:   # a word names .git, or the shell already stands in it
        return "it writes into the .git folder"
    if parts is None and writes:
        return "it sets variables to more values than the check can follow (20000 fillings of its words), on a line that may write"
    for sub in substitutions(raw):
        why = shell_refusal(sub, cwd, depth + 1)
        if why:
            return why
    if "$(" in raw or "`" in raw or "<(" in raw or ">(" in raw:   # the scan above does not follow quotes: read the whole line as code too
        why = code_refusal(raw, said(raw))
        if why:
            return why
    if "<<" in raw:   # a heredoc: its text goes to a program; read it as code
        why = code_refusal(raw, said(raw)) or next((why for b in heredocs(raw, False)[1] if RUNS_CODE.search(b) and folded(b) for why in [code_refusal(folded(b), "")] if why), None)
        if why:
            return why
    try:   # an interpreter's here-document is its code, read as code above and in words_refusal, not as commands of the line; so is one that cat writes and the line runs (said)
        toks = tokens(said(raw) if said(raw) != raw else heredocs(raw, runs=lambda ln: not fed_to(ln, INTERP))[0])
    except ValueError:   # a lone quote in a body (it's): the line as bash reads it, each body cut and read on its own; else the lines before an open quote
        cut, bodies = heredocs(raw)
        try:
            toks = tokens(cut)
        except ValueError:
            head = runs_before(cut)
            why = head and shell_refusal(head, cwd, depth + 1) or code_refusal(raw) and "it has an open quote, and the line names a refused step of git"
            return why or ("$'" in raw or None) and "it has a $'...' text that the check cannot read"
        why = next((why for b in bodies for why in [shell_refusal(b, cwd, depth + 1)] if why), None)
        if why:
            return why
    seen = set()
    for t in [raw] + (expansions(heredocs(raw, False)[0])[0] if "<<" in raw else filled):   # then with the variables it sets plainly put in (s=x.sh; bash $s), without the text of a here-document
        try:
            toks = toks if t is raw else tokens(t)
        except ValueError:
            continue
        ats = [cwd]   # where the line may stand: a script is looked for in each folder it goes to
        for words in segments(toks):
            if os.path.basename(words[0]).lower() in WRAPPERS | {"cd", "pushd"}:
                to = [os.path.normpath(os.path.join(at, os.path.expanduser(re.sub(r"\$\{PWD\}|\$PWD\b", lambda m: cwd, d)))) for d in FOLDER.findall(" ".join(words)) for at in ats]
                ats += [d for d in dict.fromkeys(to) if d not in ats and os.path.isdir(d)][:20]
            for at in ats:
                key = (tuple(words), at, t if any(os.path.basename(w) in SHELLS | INTERP | {"eval", ".", "source"} for w in words) else "")   # these read more of the line than their own words
                why = key not in seen and words_refusal(words, at, t, depth)
                seen.add(key)
                if why:
                    return why
    return None


# variables through which a program loads code before what the line gives it to run, with the values that load none
STARTS = {"BASH_ENV": r"(?:/dev/null)?", "PYTHONSTARTUP": r"(?:/dev/null)?", "ZDOTDIR": "", "ENV": r"[^/]*", "PERL5OPT": r"[\s\-wWtT]*", "RUBYOPT": r"(?:\s*(?:-[wW]\S*|--[\w-]+))*\s*",
          "NODE_OPTIONS": r"(?!.*(?:^|[\s\"'])(?:-r|--(?:require|import|loader|experimental-loader|env-file))).*"}
KNOWN = SHELLS | INTERP | WRAPPERS | READ_PROGS | {"rm", "cp", "mv", "ln", "tee", "sed", "dirname", "uname", "date", "pwd", "true", "mkdir"}   # programs whose name this check or the Lab's launcher goes by


def starts_code(word, cwd):
    """Why NAME=value has the programs after it run code of its own at their start, or None: a start-up file, options that
    load one, a library of the project, or a folder of the project (or a temporary one) before the PATH that holds a program under a name the check knows."""
    name, _, val = word.partition("=")
    name, val = name.rstrip("+"), re.sub(r"\$\{PWD\}|\$PWD\b", lambda m: cwd, val)
    if name in STARTS and not re.fullmatch(STARTS[name], val, re.S) or name == "ENV" and val and os.path.lexists(os.path.join(cwd, val)) and not os.path.isdir(os.path.join(cwd, val)):
        return f"it sets {name}, through which a program, the Lab's own code among them, runs code at its start that the check does not read; leave it out, or run that code as a script of its own"
    near = lambda p: any(inside(p, x) or same(p, x) for x in (TOOLS[1], "/tmp", "/var/tmp", os.environ.get("TMPDIR") or "/tmp"))  # noqa: E731
    parts = [os.path.normpath(os.path.join(cwd, os.path.expanduser(p))) for p in re.split("[: ]" if name != "PATH" else ":", val) if "$" not in p and (p or name == "PATH")]
    if name in ("LD_PRELOAD", "DYLD_INSERT_LIBRARIES") and any(near(p) for p in parts):
        return f"it sets {name} to a library of the project, which every program then loads"
    outer = lambda n, real: snake(n) and snake(os.path.basename(real)) and not near(real)  # noqa: E731  the python of a virtual environment, a link to one outside the project
    for p in parts if name == "PATH" else ():
        venv = os.path.join(TOOLS[1], ".venv", "bin")
        if near(p) and p != venv and (CALL[0].count(os.path.basename(p)) > 1 if not os.path.isdir(p) else any(n.lower() in KNOWN or snake(n) for n in os.listdir(p) for x in [os.path.realpath(os.path.join(p, n))] if os.path.isfile(x) and not outer(n, x))):
            return f"it puts {p} on the PATH, which holds, or may hold once this line has run, a program under the name of one the check knows"
    return None


GIT_ENV = ("GIT_", "HOME=", "XDG_CONFIG_HOME=", "PAGER=", "EDITOR=", "VISUAL=")   # variables through which git is told to run a program or load a file; all but GIT_* only on a line that names git
GIT_ENV_LITERAL = re.compile(r"(?:GIT_)?PAGER=(?:cat)?|GIT_(?:TERMINAL_PROMPT|LFS_SKIP_SMUDGE|OPTIONAL_LOCKS)=(?:[01]|true|false|yes|no|on|off)")
SETS_ENV = WRAPPERS | {"export", "declare", "typeset", "readonly", "local"}   # programs that take NAME=value among their words


@functools.lru_cache(maxsize=4)
def unquoted(raw):   # the line as the shell reads its words, beside its text: g''it is git, comm''it is commit
    try:
        return raw + "\n" + " ".join(tokens(raw))
    except ValueError:
        return raw


@functools.lru_cache(maxsize=4)
def names_git(raw):   # asked once for a line, not once for each of its commands: a long here-document has thousands
    return bool(re.search(r"(?<![\w.-])git(?![\w-])", unquoted(raw), re.I))


@functools.lru_cache(maxsize=4)
def names_remote(raw):   # as names_git
    return bool(re.search(r"(?<![\w.-])(?:ssh|scp|sftp|rsync|git)(?![\w-])", unquoted(raw), re.I))


def wrapped(prog, rest, var=True):
    """Where in rest, the words after the wrapper prog, the program it runs begins, when that is one the check reads (git,
    gh, eval, scp, sftp, rsync, nc, ncat, socat, a shell, an interpreter, a program of RUNS_AS, another wrapper; with var, a word that holds a variable), else None: the first such
    word after the wrapper's own options. After xargs and parallel only the program word decides."""
    opts, j = WRAP_VALUE.get(prog, ()), 0
    if prog in ("if", "elif", "while", "until", "then", "else", "do", "!") and rest[:1] in (["["], ["[["], ["test"]):   # a keyword runs the word after it: a test runs nothing ([ -n "$X" ])
        return None
    for k, a in enumerate(rest):
        if k < j:
            continue
        if a in opts:   # an option of the table and its value (env -u git): the value is no program
            j = k + 2; continue
        b = os.path.basename(a.lstrip("\\")).lower()
        if a in (".", "source") and prog in ("command", "builtin", "if", "elif", "while", "until", "then", "else", "do", "!") and all(x[:1] == "-" for x in rest[:k]):   # elsewhere the . is a folder (nice ls .)
            return k
        if b in ("git", "gh", "eval", "scp", "sftp", "rsync") or b in NET or b in SHELLS or b in INTERP or re.fullmatch(r"python3(\.\d+)?", b) or b in WRAPPERS - {"time", "then", "do", "else", "elif", "if", "while", "until", "!"} or (var and "$" in a):
            return k
        if b.rstrip("0123456789.-") in RUNS_AS and runner(rest[k:]) and not (prog in RUNS_FIRST | {"env", "sudo", "doas", "if", "elif", "while", "until", "then", "else", "do", "!"} and any(os.path.basename(w).lower() in CODE_READ and not (n and rest[n - 1][:1] == "-") for n, w in enumerate(rest[:k]))):
            return k   # not a word that a program which only reads is given (timeout 5 grep torchrun FILE)
        if prog in ("xargs", "parallel") and not a.startswith("-") and not (k and (rest[k - 1] in ("-I", "-n", "-P", "-L", "-s", "-d", "-E", "-a", "-j", "-S", "-N", "-J", "-R", "-C", "--jobs") or rest[k - 1].startswith("--") and "=" not in rest[k - 1]
                and rest[k - 1] not in ("--null", "--verbose", "--no-run-if-empty", "--interactive", "--open-tty", "--exit"))):   # --max-args 1: the 1 is its value
            return None   # the program is the first word after the options; a later word is its argument (xargs grep -l git)
    return None


SSH_VALUE = {"ssh": "bceilmopBDEFIJLOPQRSwW", "scp": "cDFiJloPSX", "sftp": "BbcDFiJloPRSsX"}   # the options of each that take a value
SSH_PLAIN = re.compile(r"(?:/usr(?:/local)?/bin/|/bin/|/opt/homebrew/bin/)?ssh")   # ssh itself, as scp -S and rsync -e may name it


def ssh_words(rest, prog="ssh"):
    """The values of ssh's -o options (with -F and -I among them) and the words of its remote command: the words after
    the host and the options around it (ssh reads options after the host too, up to the first other word or --). scp and
    sftp run ssh with the same -o and -F, and take options among their files; their -S and -D name a program they run
    here (the -o line "Program ..."), sftp's -b a file of its commands ("Batch ..."); scp's remote paths are read as
    the line `scp -f -- PATH...`, which the shell there runs in its legacy mode, and sftp's -s as a line the shell there runs.
    Third, each word read before the remote line, as (the option it is the value of, or "", the word): the options, their
    values, the host and the paths."""
    opts, host, i, paths, there, seen = [], None, 0, [], [], []
    while i < len(rest):
        a = rest[i]
        if a == "--":
            i += 1
            if prog != "ssh":
                paths += rest[i:]; i = len(rest)
            elif host is None and i < len(rest):
                seen.append(("", rest[i]))
                i += 1
            break
        if a.startswith("-") and len(a) > 1:
            seen.append(("", a))
            for n, ch in enumerate(a[1:], 2):
                if ch in SSH_VALUE[prog]:   # takes a value: the rest of the word, or the next word
                    v = a[n:] if a[n:] else (rest[i + 1] if i + 1 < len(rest) else "")
                    seen[-1:] = [("", a[:n])] if a[n:] else seen[-1:]
                    seen.append((ch, v))
                    i += 0 if a[n:] else 1
                    if ch in "oF" or ch == "I" and prog == "ssh":   # -F FILE and -I LIB as the -o lines that say the same
                        opts.append({"o": "", "F": "Include ", "I": "PKCS11Provider "}[ch] + v)
                    elif ch in "SDb" and prog != "ssh":
                        opts.append(("Batch " if ch == "b" else "Program ") + v)
                    elif ch == "s" and prog == "sftp":
                        there.append(v)
                    break
            i += 1
            continue
        if prog != "ssh":
            paths.append(a); i += 1
            continue
        if host is not None:
            break
        host, i = a, i + 1
        seen.append(("", a))
    if prog != "ssh":
        remote = [p.split(":", 1)[1] for p in paths if ":" in p.split("/", 1)[0]] if prog == "scp" else []
        return opts, ["scp", "-f", "--"] + remote if remote else there, seen + [("", p) for p in paths]
    return opts, rest[i:], seen


def rsync_shells(rest):
    """The values of rsync's -e and --rsh (also glued: -essh, -ave ssh, --rsh=ssh): the line it runs here to reach the
    other side, ssh and its words; and of --rsync-path, which the shell there runs."""
    out, there, i = [], [], 0
    while i < len(rest):
        a, i = rest[i], i + 1
        if a == "--":
            break
        if a.startswith("--rsy") and "--rsync-path".startswith(a.split("=", 1)[0]):   # a unique start of a long option is the option (--rsync-p)
            a = "--rsync-path" + a[len(a.split("=", 1)[0]):]
        if a in ("--rsh", "--rsync-path"):
            (out if a == "--rsh" else there).append(rest[i] if i < len(rest) else ""); i += 1
        elif a.startswith(("--rsh=", "--rsync-path=")):
            (out if a.startswith("--rsh=") else there).append(a.split("=", 1)[1])
        elif a[:1] == "-" and a[1:2] not in ("-", ""):
            for n, ch in enumerate(a[1:], 2):
                if ch in "BefTM@":   # takes a value: the rest of the word, or the next word
                    if ch == "e":
                        out.append(a[n:] or (rest[i] if i < len(rest) else ""))
                    i += 0 if a[n:] else 1
                    break
    return out, there


SSH_RUNS = ("proxycommand", "localcommand", "knownhostscommand", "remotecommand")   # the -o keywords whose value is a line for a shell


def split_strings(rest):
    """The strings env -S splits into its program and words (-S 'x y', -vS'x y', --split-string=..., a unique start of it), among
    env's own options only: a -S after the program is the program's own (git commit -S, scp -S)."""
    out, k = [], 0
    while k < len(rest) and rest[k][:1] == "-" and rest[k] != "--":
        a, k = rest[k], k + 1
        name, eq, val = a.partition("=")
        if a[:2] != "--" and "S" in a:
            out.append(a[a.index("S") + 1:] or (rest[k] if k < len(rest) else "")); k += 0 if a[a.index("S") + 1:] else 1
        elif a[:3] == "--s" and "--split-string".startswith(name):
            out.append(val if eq else rest[k] if k < len(rest) else ""); k += 0 if eq else 1
        elif a in ("-u", "--unset", "-P", "-C", "--chdir"):   # their value is no program
            k += 1
    return out


def sftp_line(text, paths=(), r=False):
    """sftp's commands that write here, as the shell line that writes the same, or None when they cannot be read: get and
    reget as cp (cp -r where the other side chooses the names, with -r or a wildcard), lcd as cd, lmkdir as mkdir. A path
    given with the host (host:path [local]) is fetched as by get."""
    lines = text.split("\n")
    if paths and (paths[0].split("://", 1)[1].partition("/")[2] if "://" in paths[0] else paths[0].partition(":")[2]):
        p = paths[0].split("://", 1)[1].partition("/")[2] if "://" in paths[0] else paths[0].partition(":")[2]
        lines.insert(0, shlex.join(["get"] + ["-r"] * r + [p] + list(paths[1:2])))
    out = []
    for ln in lines:
        try:   # sftp drops a leading - (go on after an error) and @ (do not echo the command)
            w = shlex.split(ln.strip(" \t").lstrip("-@"))
        except ValueError:
            return None
        c, a = (w[0].lower(), w[1:]) if w else ("", [])
        e = next((k for k, x in enumerate(a) if x == "--" or x[:1] != "-"), len(a))   # its options end at -- or the first other word (getopt)
        flags, a = "".join(x[1:] for x in a[:e]), a[e + (a[e:e + 1] == ["--"]):]
        if c in ("get", "reget") and a:
            many = r or "r" in flags or bool(set("*?[") & set(a[0]))
            out.append(shlex.join(["cp"] + ["-r"] * many + ["--", a[0], a[1] if len(a) > 1 else "." if many else os.path.basename(a[0].rstrip("/")) or "."]))
        elif c in ("lcd", "lchdir"):
            out.append(shlex.join(["cd"] + a[:1]))
        elif c == "lmkdir" and a:
            out.append(shlex.join(["mkdir", a[0]]))
    return "\n".join(out)


def ssh_option(o):   # an ssh -o line as its keyword, in lower case (ssh reads it so, also in quotes), and its value after = or a space
    m = re.match(r"[\s\"'=]*(\w+)[\"']?\s*=?\s*(.*)", o, re.S)   # ssh drops an empty first word: -o =Include=x
    return (m.group(1).lower(), m.group(2)) if m else ("", o)


# what bash sets itself, from what the line does (cd, read, getopts, a function), and the builtins that set a variable by a
# name the line may build at run time (printf -v "$n", read "$n", eval) or change how words split (IFS)
BASH_SETS = {"PWD", "OLDPWD", "REPLY", "OPTARG", "MAPFILE", "DIRSTACK", "FUNCNAME", "COPROC", "READLINE_LINE", "READLINE_ARGUMENT", "COMP_LINE", "COMP_WORDS", "COMPREPLY", "_"}
RUN_SETS = re.compile(r"(?<![\w.-])(?:read|printf|mapfile|readarray|getopts|eval|declare|typeset|local|export|readonly|let|source|wait|select|for|coproc|trap|IFS)(?![\w-])|(?:^|[\s;&|()])\.[ \t]")


@functools.lru_cache(maxsize=4)
def run_sets(text):
    """Whether the line may set a variable in a way the check cannot follow (RUN_SETS), as the shell reads its words
    (r\\ead, re''ad), also by a name built at run time ($'\\x72ead'). Text in single quotes outside a here-document sets
    nothing on this line (ssh $HOST 'export X=1'); a bash -c or eval line is read with its own text."""
    left, docs = heredocs(text, False)
    if len(re.findall(r"(?<!<)<<(?!<)", left)) == len(docs):
        text = QUOTED.sub(lambda q: "''" if q.group(0)[:1] == "'" else q.group(0), left)
    return "$'" in left or bool(RUN_SETS.search(unquoted(text)))


WRITTEN = set()   # the texts put in files that this reading of the call has looked at, each with the folder it was read from
TOOLS = ["", "", ""]   # the folder of the Lab's tools and the project's, which main sets, and the one the line of the call stands in
CALL = [""]   # the line of the call: a variable it sets reaches the lines it runs (X=... bash -c '...', a script)


def opaque(word, raw):
    """Whether a word of ssh, scp, sftp or rsync holds an expansion the check cannot fill in: a substitution, or a variable
    the line may set (also by read or printf -v), that bash sets, or that is more than $NAME. Unquoted, a variable splits into
    words, so it may hold options and a host of its own; one the line leaves alone ($HOST) comes from the run's environment."""
    if not re.search(r"[$`]|[<>]\(", word):
        return False
    refs = re.findall(r"\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))", word)
    if re.search(r"[$`]|[<>]\(", re.sub(r"\$(?:\{[A-Za-z_]\w*\}|[A-Za-z_]\w*)", "", word)) or run_sets(raw) or run_sets(CALL[0]):
        return True
    return any(n in BASH_SETS or n.startswith("BASH") or len(re.findall(re.escape(n) + r"(?!\w)", t)) != len(re.findall(r"\$(?:\{%s\}|%s(?!\w))" % (n, n), t))
               for n in (a or b for a, b in refs) for t in (raw, CALL[0]))


def spreads(word, raw):
    """Whether bash may turn a word of ssh, scp, sftp or rsync into other words, an option among them: a brace list or a
    wildcard in an option's name (-oProxy{Command,Command}=..., --rsh*), or one that starts the word unquoted (*, {a,-e...})."""
    if word[:1] == "-" and set("{*?[") & set(re.split(r"[=\s]", word, maxsplit=1)[0]):
        return True
    if word[:1] not in ("*", "?", "[", "{"):
        return False
    try:   # quoted, it is a plain character: rsync --exclude '*.pyc'
        return word in tokens(QUOTED.sub(lambda q: re.sub(r"[*?[{]", "\0", q.group(0)) if q.group(0)[:1] in "'\"" else q.group(0), raw))
    except ValueError:
        return True


def proxy_ok(val):   # only the plain forms, ssh ... -W %h:%p HOST or nc ... %h %p: ssh fills in only the host and port to reach (the words of ssh are read again as a line)
    w = val.split()
    if not w or re.search(r"[;&|<>()$`\\'\"{}*?\n\r]", val):   # a second command or a word the shell may change would carry the other tokens
        return False
    if SSH_PLAIN.fullmatch(w[0]):
        return all("%" not in x for k, x in enumerate(w) if not (w[k - 1] == "-W" and re.fullmatch(r"\[?%h\]?:%p", x)))
    # nc and ncat only with options that run nothing (nc -e, ncat --exec and the like run a program here)
    return w[0] in ("nc", "ncat") and w[-2:] == ["%h", "%p"] and bool(re.fullmatch(r"(?: -[46v]| -[Xxw] [\w.:-]+)*", " ".join([""] + w[1:-2])))


NET = ("nc", "ncat", "netcat", "socat")


def sed_bare(script):
    """A sed script without its regular expressions and what s and y put in (/re/, \\#re#), read in both ways a sed may: with a
    delimiter inside [...] as a plain character, and as the end of the expression."""
    out = []
    for one in (r"(?:\\.|(?!\%d).)*", r"(?:\\.|\[\^?\]?[^\]\n]*\]|(?!\%d).)*"):
        out.append(re.sub(r"[sy](.)" + one % 1 + r"\1(?:\\.|(?!\1).)*\1|\\([^\n])" + one % 2 + r"\2|(/)" + one % 3 + "/", "", script))
    return out


def sed_runs(rest):
    """The lines a sed command runs: what its e command names, what an s///e puts in, and the lines of its files, which either may run."""
    e = [m.group(1) or m.group(2) or "".join(rest[k + 1:k + 2]) for k, a in enumerate(rest) for m in [re.fullmatch(r"-[A-Za-z]*e(.*)|--expression(?:=(.*))?", a, re.S)] if m]
    plain = [a for a in rest if a and a[:1] != "-"]
    scripts = e or plain[1 if plain and plain[0][:1] == "." and any(a[:2] == "-i" for a in rest) else 0:][:1]   # sed -i .bak SCRIPT
    puts = [m.group(2) for x in scripts for m in re.finditer(r"s(.)(?:\\.|\[\^?\]?[^\]\n]*\]|(?!\1).)*\1((?:\\.|(?!\1).)*)\1", x)]
    runs = [m.group(1) for x in scripts for t in sed_bare(x) for m in re.finditer(r"(?:^|[;{}\n\d$,!])[ \t]*[gpiImM]*e([^\n]*)", t)]
    return puts + runs + ["bash " + shlex.quote(a) for a in plain if a not in scripts] if runs else []


def net_runs(prog, rest):
    """The lines that nc -e and -c, ncat --exec, --sh-exec and --lua-exec (a Lua file) and socat's EXEC: and SYSTEM: addresses run here;
    also rg --pre, su -c, script -c, flock -c and the commands of a sed script."""
    out = []
    if prog in ("sed", "gsed"):
        return sed_runs(rest)
    for k, a in enumerate(rest):
        nxt = rest[k + 1] if k + 1 < len(rest) else ""
        name, eq, val = a.partition("=")
        if prog == "rg" and name == "--pre":   # it runs the program on each file it searches
            val = val if eq else nxt
            out += [val] + [f"{val} {x}{end}" for x in rest + ["."] if x[:1] != "-" and x != val for end in ("", "/*")] * (os.path.basename(val) in SHELLS | INTERP or snake(os.path.basename(val)))
        elif prog in ("su", "runuser", "script", "flock"):
            m = re.fullmatch(r"-[A-Za-z]*c(.*)", a, re.S) if a[:2] != "--" else None
            out += [m.group(1) or nxt] if m else [val if eq else nxt] if name == "--command" else []
        elif prog == "socat" and (m := re.match(r"(?i)(?:exec|system):(.*)", a, re.S)):
            out += [m.group(1), m.group(1).split(",")[0]]   # with or without what may be socat's own options after a comma
        elif prog in ("nc", "ncat", "netcat") and len(name) > 3 and any(o.startswith(name) for o in ("--exec", "--sh-exec", "--lua-exec")):   # ncat takes a long option cut short
            out.append(("lua " if "--lua-exec".startswith(name) else "") + (val if eq else nxt))
        elif prog in ("nc", "ncat", "netcat") and (m := re.fullmatch(r"-[A-Za-z0-9]*?[ec](.*)", a, re.S)):
            out.append(m.group(1) or nxt)
    return out


def ssh_refusal(prog, rest, cwd, raw, depth, env):
    """Why the options and remote words of ssh, scp or sftp are refused, or None. Its words after the host are one line
    for the remote shell; its -o ...Command values are lines too."""
    opts, remote, seen = ssh_words(rest, prog)
    after = rest[rest.index("--") + 1:] if "--" in rest else []   # scp's paths after -- are no options
    # with the first remote word where the shell may make it start with - : ssh reads options after the host up to the first other word
    for ch, w in seen + [("r", w) for w in remote[:1] if prog == "ssh" and w[:1] in ("$", "`", "\0", "*", "?", "[", "{")]:
        if opaque(w, raw):
            return f"{prog} is given an option, a value or a host that holds a variable or a substitution, which the check cannot read"
        if spreads(w, raw) and not (w in after and w not in rest[:-len(after)] or ch == "W" and re.fullmatch(r"\[%h\]:%p", w)) or ch == "o" and set("{*?[") & set(re.split(r"[=\s]", w.lstrip("\"' ="), maxsplit=1)[0]):
            return f"{prog} is given a word that the shell may turn into options (a brace list or a wildcard); write it out, or start a wildcard with ./"
        if ch not in ("o", "r") and "%" in w.replace("%%", "") and not (ch == "W" and re.fullmatch(r"\[?%h\]?:%p", w)):
            return f"{prog} is given a value with a % token, which ssh fills in and the check cannot read"   # ProxyCommand=%r %h: only ssh -W %h:%p here, the -o lines below
    for o in opts:   # ProxyCommand, LocalCommand, KnownHostsCommand run here, RemoteCommand there
        key, val = ssh_option(o)
        bare_key, bare = ssh_option(re.sub(r"[\"'\\]", "", o))   # ssh drops quotes and backslashes inside a word: Set"E"nv, G"I"T_DIR
        if not key or o.lstrip("\"' =").startswith("$") or bare_key != key:   # $'...', $"..." or a variable: the keyword is not what is written
            return f"{prog} is given an option the check cannot read"
        if "%" in val.replace("%%", "") and not (key == "proxycommand" and proxy_ok(val)):
            return f"{prog} is given an option with a % token, which ssh fills in and the check cannot read"
        if key in ("include", "match", "pkcs11provider", "securitykeyprovider", "xauthlocation") and bare.strip() not in ("/dev/null", "none"):
            return f"{prog} is given a configuration file, a program or a library to load here, which the check cannot read"
        if key in ("setenv", "sendenv") and (re.search(r"[$`]", o) or any(x.upper().startswith(tuple(e.rstrip("=") for e in env)) or set("*?[") & set(x) for x in bare.split())):
            return f"{prog} sends variables through which git on the other side is told to run a program or load a file"
        if key == "program" and not SSH_PLAIN.fullmatch(val):
            return f"{prog} is given a program to run here in place of ssh"
        if key == "batch" and val != "/dev/null":
            return f"{prog} is given a file of commands, where a line starting with ! runs a program here"
        if key not in SSH_RUNS:
            continue
        if re.search(r"[$`]", val) and GIT_VERB_WORD.search(unquoted(raw)):
            return f"{prog} is given a command that holds a variable, and the line names a step of git that is refused"
        why = shell_refusal(val, cwd, depth + 1)
        if why:
            return why
    return remote and shell_refusal(" ".join(remote), cwd, depth + 1) or None


def rsh_refusal(line, cwd, raw, depth):   # rsync's remote shell (-e, --rsh, RSYNC_RSH): plain words, the first ssh, read as ssh's
    try:
        w = tokens(line)
    except ValueError:
        w = []
    if not w or not SSH_PLAIN.fullmatch(w[0]) or any(t in SPLIT or REDIR.match(t) or set(t) <= set("<>&") for t in w):
        return "rsync is given a remote shell other than plain ssh"
    return words_refusal(w, cwd, raw, depth + 1)


@functools.lru_cache(maxsize=4)
def built_name(raw):   # a builtin that sets a variable is given its name in a variable or a substitution (export "$p$q=...", read "$n", printf -v "$n"): any name, RSYNC_RSH among them
    try:
        segs = segments(tokens(raw))
    except ValueError:
        return True
    for s in segs:
        for k, w in enumerate(s):
            if w in ("read", "printf", "export", "declare", "typeset", "local", "readonly", "mapfile", "readarray", "getopts", "eval", "env", "sudo", "xargs", "parallel"):
                after = s[k + 1:]
                names = [a[2:] or (after[j + 1] if j + 1 < len(after) else "") for j, a in enumerate(after) if a.startswith("-v")] if w == "printf" \
                    else [a.split("=", 1)[0] for a in itertools.takewhile(lambda a: a[:1] == "-" or re.search(r"[=$`]", a), after)] if w in ("env", "sudo") else [a.split("=", 1)[0] for a in after]
                if any(re.fullmatch(r"-\w*n\w*", a) for a in after) and w in ("declare", "typeset", "local"):   # declare -n r="$p$q": r names a variable the line builds
                    names = after
                if w in ("xargs", "parallel") and any(x in ("env", "sudo", "export", "declare", "typeset", "readonly", "local") for x in after):   # names from its input
                    return True
                if any(re.search(r"[$`]", n) for n in names):
                    return True
    return False


@functools.lru_cache(maxsize=4)
def sets_unread(raw):   # set by read, printf -v and the like: a value the check cannot read, on a line that runs a program that reads it or may set it so
    runs = names_remote(raw)
    return bool(re.search(r"\b(?:RSYNC_RSH|RSYNC_CONNECT_PROG|SSH_ASKPASS)\b(?!=)", raw) and (runs or RUN_SETS.search(raw) or run_sets(raw)) or runs and built_name(raw))


PYTHON = r"(?:(?:\./)?\.venv/bin/)?python3?(?:\.\d+)?"   # Python, as a line names it plainly
SET_PLAIN = re.compile(r"set -[eux]+(?:o pipefail)?")   # it runs nothing and gives no word to the line
ASSIGN = re.compile(r"[A-Za-z_]\w*(?:\[[^]]*\])?\+?=.*", re.S)   # NAME=value, NAME+=value or NAME[0]=value: before a program the shell sets it and runs the program


def snake(prog):   # a Python by its name
    return prog.startswith(("python", "pypy", "ipython"))


def applet(words):   # busybox rm is rm, but its shells are read as they stand (runs_what)
    while len(words) > 1 and os.path.basename(words[0]).lower() in ("busybox", "toybox") and words[1][:1] != "-" and words[1] not in SHELLS | {"ash", "hush"}:
        words = words[1:]
    return words


def trapped(args):   # the line trap keeps for later
    return next((a for a in args if a[:1] != "-"), "")


SIGN_IN = "it runs `lab pair`, `lab open`, `lab devices` or `lab verify`, which act as the owner"


def signs_in(prog, args):
    """Whether this runs the Lab's own command to sign the owner in, to list and sign out his browsers, or to record his check of a provider. By the words of the line;
    code that builds the call gets past this, and lab.py itself refuses a run that carries LAB_SENT_BY."""
    return os.path.basename(prog.lstrip("\\")).lower() in ("lab", "lab.py") and next((a for a in args if a[:1] != "-"), "") in ("pair", "open", "devices", "verify")


def words_refusal(words, cwd, raw, depth):
    env = (GIT_ENV if names_git(raw) else GIT_ENV[:1]) + ("SSH_ASKPASS", "RSYNC_CONNECT_PROG")   # ssh and git run the program SSH_ASKPASS names, rsync the one RSYNC_CONNECT_PROG names
    if sets_unread(raw):
        return "a program that rsync or ssh runs (RSYNC_RSH, RSYNC_CONNECT_PROG, SSH_ASKPASS) is set in a way the check cannot read"
    for a in words:   # rsync runs the line RSYNC_RSH holds, set before it or by env or export, as its -e
        why = a.startswith("RSYNC_RSH=") and rsh_refusal(a.split("=", 1)[1], cwd, raw, depth)
        if why:
            return why
    k = next((k for k, w in enumerate(words) if not ASSIGN.fullmatch(w)), len(words))
    for a in words if words[k:k + 1] and os.path.basename(words[k]).lower() in SETS_ENV else words[:k]:
        why = ASSIGN.fullmatch(a) and starts_code(a, cwd)
        if why:
            return why
    def protected(a):
        name = a.split("=", 1)[0].split("[", 1)[0].removesuffix("+")
        # Tokenization consumes control markers, including ones produced by ANSI-C quoting.
        return (name.upper() + "=").startswith(env) and not (
            GIT_ENV_LITERAL.fullmatch(a) and raw == CALL[0] and "$'" not in raw and not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", raw))
    if any(protected(a) for a in words[:k]):
        return "it sets git configuration through the environment"
    words = words[k:]
    if not words:
        return None
    words = applet(uv_run(words))
    prog = os.path.basename(words[0].lstrip("\\")).lower()   # a volume that ignores letter case finds GIT as git
    rest = words[1:]
    if prog in SETS_ENV and any(ASSIGN.fullmatch(a) and protected(a) for a in rest):   # env NAME=value git, export NAME=value
        return "it sets git configuration through the environment"
    if signs_in(words[0], rest):
        return SIGN_IN
    if "$" in words[0] or "`" in words[0]:
        return "the program is given by a variable, and the line names a step of git that is refused; write the program out in full instead of a variable" if GIT_VERB_WORD.search(unquoted(raw)) else None
    if runner(words):
        why = words_refusal(runner(words), cwd, raw, depth + 1)
        if why:
            return why
    own = "/" in words[0] and not of_system(words[0], raw) and script_text(words[0], cwd) or ""   # a script by its path, also one named as a program the check knows (fake/python3)
    why = own[:2] == "#!" and (shell_refusal(own, cwd, depth + 1) if "sh" in own.split("\n", 1)[0] else code_refusal(own))
    if why:
        return why
    if prog in ("alias", "hash"):   # what each name stands for, with the words that may follow it; hash -p PATH NAME, and zsh's hash NAME=PATH
        paths = [m.group(1) or "".join(rest[k + 1:k + 2]) for k, a in enumerate(rest) for m in [prog == "hash" and re.fullmatch(r"-[a-z]*?p(.*)", a, re.S)] if m]
        return next((why for a in [a.split("=", 1)[1] for a in rest if "=" in a] + paths for why in [shell_refusal(a + ' "$@"', cwd, depth + 1)] if why), None)
    why = next((why for v in net_runs(prog, rest) for why in [shell_refusal(v, cwd, depth + 1)] if why), None)   # a program they run here is read as a wrapper's
    if why:
        return why
    if prog == "git":
        return git_verb(rest, cwd)
    if prog == "gh":
        return gh_verb(rest)
    if prog in ("find", "-exec", "-execdir", "-ok", "-okdir"):   # find runs the words after -exec; a `\;` splits the line, so a later -exec starts a segment
        for k, a in enumerate(words):
            if a in ("-exec", "-execdir", "-ok", "-okdir") and k + 1 < len(words):
                why = words_refusal(words[k + 1:], cwd, raw, depth + 1)
                if why:
                    return why
        return None
    if prog in ("eval", "trap"):
        return next((why for t in [" ".join(rest) if prog == "eval" else trapped(rest)] + handed(words, " ".join(rest), raw, cwd) for why in [shell_refusal(t, cwd, depth + 1)] if why), None)
    if prog in SHELLS or prog in INTERP or re.fullmatch(r"python3(\.\d+)?", prog):
        shell = prog in SHELLS
        if rest[-1:] == ["0"] and re.search(r"(?<![^\s;&|()])0<", raw):   # the 0 of 0<FILE is no script
            rest = rest[:-1]
        code = (lambda a: re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", a)) if shell else (lambda a: a in ("-c", "-e", "-E", "--eval", "-p", "--print"))
        for k, a in enumerate(rest[:-1]):   # every -c over all words: an option's value taken for a script must not hide one
            if code(a):
                why = shell_refusal(rest[k + 1], cwd, depth + 1) if shell else code_refusal(rest[k + 1])
                if why:
                    return why
        kind, k, text, vals = runs_what(prog, rest)
        if kind == "unread":
            return UNREAD % (prog, text, prog)
        if kind in ("script", "module") and signs_in(text, rest[k + 1:]):
            return SIGN_IN
        read = lambda t: shell_refusal(t, cwd, depth + 1) if shell else code_refusal(t, "" if still(t) and one_script(CALL[0]) else None)  # noqa: E731
        why = next((why for v in vals for t in [None if shell else v] + [read_script(f, cwd) for f in loads(prog, v, True)] if t is not None for why in [read(t)] if why), None)
        if why:
            return why
        if kind == "input" or text in STDIN or text == "\0" or kind == "code" or kind == "module" and text.split(".")[0] in RUNNERS:
            why = next((why for t in handed(words if kind != "code" else ["\0"], text, raw, cwd) for why in [read(t)] if why), None)
            if why:
                return why
        if kind == "code":
            return read(text)
        if kind == "module":
            texts = [t for f in module_files(text, rest[k:]) for t in [read_script(f, cwd)] if t is not None]
            return next((why for t in texts for why in [code_refusal(t)] if why), None) or written_here(raw)
        if kind == "script" and text not in STDIN:
            found = next((t for f in loads(prog, text) for t in [read_script(f, cwd)] if t is not None), None)
            why = found is not None and read(found) or (read_script(text, cwd) is None or overwritten(text, raw)) and written_here(raw) or None
            if why or not (shell and "-" in rest[:k]):   # a shell's lone - before its script: read as code from standard input too
                return why
        toks = tokens(heredocs(raw, runs=lambda ln: not fed_to(ln, INTERP))[0])   # as shell_refusal read it: an interpreter's code may hold a quote that stays open
        for f in [b for t, b in zip(toks, toks[1:]) if t in ("<", "<>", "0<", "0<>")]:   # a file given through < or <> is the code too
            text = read_script(f, cwd)
            why = text is not None and (shell_refusal(text, cwd, depth + 1) if shell else code_refusal(text))
            if why:
                return why
        return code_refusal(unquoted(raw), unquoted(said(raw)))   # the text comes from a pipe or a here-document: read the whole line as code
    if prog in ("scp", "sftp", "rsync"):   # they run ssh: its options, a program or a line in its place, and sftp's commands are read as ssh's
        if prog == "rsync":
            if any(opaque(a, raw) for a in rest):   # $X may be -e or --rsync-path with its value
                return "rsync is given a word that holds a variable or a substitution, which the check cannot read"
            if any(spreads(a, raw) for a in (rest[:rest.index("--")] if "--" in rest else rest)):   # rsync takes options among its paths, up to --
                return "rsync is given a word that the shell may turn into options (a brace list or a wildcard); write it out, or start a wildcard with ./"
            shells, there = rsync_shells(rest)
            for v in shells:
                why = rsh_refusal(v, cwd, raw, depth)
                if why:
                    return why
            return next((why for v in there for why in [shell_refusal(v, cwd, depth + 1)] if why), None)
        why = ssh_refusal(prog, rest, cwd, raw, depth, env)
        if why or prog == "scp":
            return why
        try:   # a line of sftp's input that starts with ! runs here: from a here-document it is read; from a pipe, a file or a coproc it cannot be
            left, docs = heredocs(raw, False)
            toks = tokens(left)
        except ValueError:
            return "sftp is on a line the check cannot read"
        if any(t in ("|", "|&", "coproc") or "<" in t and t not in ("<<", "<<-", "<<<") and toks[k + 1:k + 2] != ["/dev/null"] or re.match(r"^0>", t) or t == "0" and toks[k + 1:k + 2] and toks[k + 1][:1] == ">"
               for k, t in enumerate(toks)):   # 0>&FD reads standard input from FD as 0<&FD does
            return "sftp reads its commands from a pipe or a file, where a line starting with ! runs a program here"
        fed = raw if len(re.findall(r"(?<!<)<<(?!<)", left)) != len(docs) else "\n".join(docs + [b for t, b in zip(toks, toks[1:]) if t == "<<<"])   # its input; a here-document left uncut: the whole line
        if any(re.match("lls", w, re.I) and re.search(r"[^\w./,:=@+ \t-]", w[3:]) for w in (re.sub(r"[\"']|^[\s@-]*", "", ln) for ln in fed.split("\n"))):
            return "sftp is given an lls with more than plain words, which it hands to a shell here"   # sftp runs lls ARGS as $SHELL -c "ls ARGS"
        return "sftp is given a command starting with ! or text the shell fills in, which runs a program here" if re.search(r"[!$`\\]", fed) else None
    if prog in WRAPPERS:
        if prog == "env":
            for v in split_strings(rest):
                if re.search(r"[\\$`]", v):   # env -S reads \_ as a space, \c, \t and the like, and ${NAME} itself
                    return "env -S is given text with a backslash or a variable, which env reads in its own way and the check cannot"
                why = shell_refusal("env " + v, cwd, depth + 1)   # its words are env's own: -i, -u NAME, -C DIR and -- before the program
                if why:
                    return why
        if prog in ("watch", "ssh", "srun", "rci", "parallel", "flock", "script", "su") and rest:   # these hand their words to a shell
            remote = rest[rest.index("--") + 1:] if prog == "rci" and "--" in rest else rest
            why = remote and shell_refusal(" ".join(remote), cwd, depth + 1)
            if why:
                return why
        # after ssh, $USER, $LOGNAME and $HOME are the remote login's own (both shells set them) and name no program, unless the line names them elsewhere (USER=..., SendEnv=USER)
        here = prog != "ssh" or bool(re.search(r"[$`]", re.sub(r"\$\{?(?:USER|LOGNAME|HOME)\b\}?", "", " ".join(rest)))) \
            or any(len(re.findall(r"\b%s\b" % n, raw)) != len(re.findall(r"\$\{?%s\b" % n, raw)) for n in ("USER", "LOGNAME", "HOME"))
        why = prog == "ssh" and ssh_refusal(prog, rest, cwd, raw, depth, env)
        if why:
            return why
        k = wrapped(prog, rest, var=here)
        if k is None:   # a script run by its path (nice ./x.sh): the first word that is no option, its value, a number or NAME=value
            took = WRAP_VALUE.get(prog, ()) + ("-C", "-D", "--chdir", "--dir", "--directory")
            k = next((k for k, a in enumerate(rest) if not re.fullmatch(r"-.*|[\d.]+[smhd]?|[A-Za-z_]\w*=.*", a, re.S) and not (k and rest[k - 1] in took)), None)
            return None if k is None or "/" not in rest[k] else words_refusal(rest[k:], cwd, raw, depth + 1)
        j = k   # git may come after more wrappers: xargs env git, xargs timeout 5 git
        while j < len(rest) and os.path.basename(rest[j].lstrip("\\")).lower() != "git" and (os.path.basename(rest[j]).lower() in WRAPPERS or re.fullmatch(r"-.*|[\d.]+[smhd]?|[A-Za-z_]\w*=.*", rest[j])):
            j += 1
        g = prog in ("xargs", "parallel") and j < len(rest) and os.path.basename(rest[j].lstrip("\\")).lower() == "git"
        if g and GIT_VERB_WORD.search(unquoted(raw)):   # xargs adds words from its input that the check cannot see
            return "xargs hands git words the check cannot see, and the line names a refused step of git"
        if g and {"branch", "tag", "checkout", "switch", "fetch"} & set(rest[j + 1:]):   # a name, a path or -D from the input
            return "xargs hands git branch, tag, checkout, switch or fetch words the check cannot see, which may make, move or delete one or overwrite files"
        if g and git_verb(rest[j + 1:] + ["commit"], cwd) == GIT_NEVER["commit"]:   # a word put in place of the verb becomes it
            return "xargs hands git its verb from the input, which the check cannot see"
        return words_refusal(rest[k:], cwd, raw, depth + 1)
    if prog in (".", "source") and rest:   # the file's commands run in this shell, the variables they set among them
        fed = rest[0] in STDIN | {"\0"}
        toks = tokens(heredocs(raw, False)[0]) if fed else []
        why = next((why for t in (handed(words, rest[0], raw, cwd) if fed else []) + [read_script(b, cwd) for a, b in zip(toks, toks[1:]) if a in ("<", "0<")] for why in [t and shell_refusal(t, cwd, depth + 1)] if why), None)
        if why:
            return why
        text = read_script(rest[0], cwd)
        if text is not None:
            return shell_refusal(text, cwd, depth + 1) or (overwritten(rest[0], raw) or None) and written_here(raw)
        return written_here(raw) or (names_remote(raw) or None) and \
            "it reads in a file that is not there yet, on a line that runs ssh, scp, sftp, rsync or git, which the file may tell to run a program"
    if (words[0].endswith((".sh", ".bash")) or "/" in words[0]) and not of_system(words[0], raw):   # a script run by its path
        text = own or "/" not in words[0] and read_script(words[0], cwd)
        why = text and (shell_refusal(text, cwd, depth + 1) if not text.startswith("#!") or "sh" in text.split("\n", 1)[0] else code_refusal(text))
        return why or (not os.path.lexists(os.path.join(cwd, os.path.expanduser(words[0]))) or overwritten(words[0], raw) or None) and written_here(raw)
    return None


def targets(d, root):
    """The files an editing tool would write, as (the path given, a full path), for every rule about where these tools write:
    each field on its own, and each path as every reader of it may take it: without the spaces around it and with ~ as the home,
    its .. cut as text; the same with its .. left in, which after a link the system reads from the folder the link leads to; and
    as it is given. A rule that refuses a place refuses when one of them is there; one that allows a place asks for all."""
    inp = d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
    cwd, out = str(d.get("cwd") or root), []
    for p in (str(p) for p in (inp.get("file_path"), inp.get("notebook_path")) if p):
        full = os.path.join(cwd, os.path.expanduser(p.strip().strip("\ufeff").strip()))
        out += [(p, x) for x in dict.fromkeys((os.path.normpath(full), full, os.path.join(cwd, p)))]
    return out


def git_refusal(d, root):
    """Why this call is refused under the rule that nobody but the owner commits, or None. For every profile and helper."""
    name, inp = d.get("tool_name"), d.get("tool_input")
    inp = inp if isinstance(inp, dict) else {}
    if name == "Bash":
        return None if syntax_checks_only(str(inp.get("command") or "")) else shell_refusal(str(inp.get("command") or ""), str(d.get("cwd") or root))
    if name in WRITE:
        for _, full in targets(d, root):
            # as written and after links, in any case (a Mac volume ignores it); a link to the project's .git is caught by the file system
            if ".git" in [p.casefold() for p in full.split(os.sep) + os.path.realpath(full).split(os.sep)] or may_be(full, os.path.join(root, ".git")):
                return "it writes into the .git folder"
            # the owner's own git configuration: a hook path or an alias set there runs at his next commit
            if any(may_be(full, c) for c in (os.path.expanduser("~/.gitconfig"), os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "git", "config"))):
                return "it writes the owner's git configuration"
    return None


def git_refuse(d, notes, labrel, why):
    if SIGN_IN in why:   # found by the same reading of the line
        note(notes, blocked=str(d.get("tool_name")), what=asked(d), why=why[:KEPT], **(dict(agent=str(d.get("agent_type") or "helper")) if d.get("agent_id") else {}))
        print(f"Refused by the Lab: {why}. Only the owner does this, in a terminal of his own. Do not try another way.", file=sys.stderr)
        return 2
    note(notes, blocked=str(d.get("tool_name")), what=asked(d), why=("git: " + why)[:KEPT], git=True,
         **(dict(agent=str(d.get("agent_type") or "helper")) if d.get("agent_id") else {}))
    print(f"Refused by the Lab: {why}. In the Lab only the owner commits, by pressing Commit on the commit page; no agent commits, pushes, stages files or throws work away. "
          f"Do not try another way. To prepare a commit, write the message to a file and run: python3 {labrel}/tools/commit.py propose --message-file <file> "
          f"(see python3 {labrel}/tools/commit.py --help); the owner then sees it under \"needs you\". Still allowed: git status, log, diff, show, blame, stash list, mv and rm --cached.",
          file=sys.stderr)
    return 2


# ------------------------------------------------------------------ the standing instructions are the owner's
STANDING = ("pages/guide/lessons", "pages/guide/briefs", "pages/reviews/briefs", "cast.json", "pages/guide/writer.md", "lab.json", "CLAUDE.block.md",
            "schedules.json", os.path.join("state", "schedules_state.json"), os.path.join("state", "usage_limits.json"))   # the work the Lab starts on its own and when it last ran, and when a provider is used again
STANDING_ROOT = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md", ".claude/rules", ".claude/settings.json", ".claude/settings.local.json", "AGENTS.md",
                 ".claude", ".mcp.json", ".codex",
                 # by name too: after a cd that cannot be followed only the files named inside a folder count (closed, in line_writes)
                 ".claude/agents", ".claude/commands", ".claude/hooks", ".claude/skills", ".claude/output-styles", ".claude/workflows", ".codex/config.toml", ".codex/hooks.json", ".codex/rules",
                 ".codex/agents", ".codex/prompts", ".codex/skills")   # what Claude Code and Codex load as the project's own: agents, commands and hooks too, and the servers they start
CLAUDE_PROJECTS = os.path.expanduser("~/.claude/projects")
STANDING_HOME = (CLAUDE_PROJECTS,) + tuple(os.path.join(os.path.expanduser("~"), ".claude", n) for n in ("settings.json", "settings.local.json"))   # the person's own: their hooks and rules reach every session of his
STANDING_HOME += tuple(os.path.join(os.path.expanduser("~"), ".ssh", n) for n in ("config", "config.d"))   # ssh reads its config there by default: a ProxyCommand or Match exec in it runs here at every ssh
STANDING_HOME += (os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "research-lab", "verified.json"),)   # the owner's checks of the providers (tools/verified.py): they turn on what stays off without them


def nested_claude(path, root, name=".claude"):
    """Whether path is a .claude folder of the project (or another name) or lies in one, at any depth: Claude Code loads the skills and agents of
    sub/.claude once a file of sub is read. In any letter case; a wildcard may stand for the letters after the dot. By the
    path as written: the callers ask again with the links followed."""
    parts = os.path.normpath(path).split(os.sep)
    for k, p in enumerate(p.casefold() for p in parts):
        if p == name or p[:1] == "." and set("*?[") & set(p) and fnmatch.fnmatchcase(name, p):
            up = os.sep.join(parts[:k]) or os.sep
            if same(up, root) or inside(up, root):   # not a .claude above the project, which may be a worktree in one
                return True
    return False


def holds_claude(folder, root):
    """Whether a .claude folder of the project stands somewhere in this folder now. Not asked of a folder inside one: uses reads its
    name, and after a cd the check cannot follow it is only a guess."""
    return not nested_claude(folder, root) and walk_claude([folder], lambda x: nested_claude(x, root))


def walk_claude(folders, is_=lambda x: os.path.basename(x).casefold() == ".claude"):
    """Whether something in these folders is a .claude, wherever they lie; is_ says which ones count."""
    for n, (up, ds, fs) in enumerate(w for f in folders for w in os.walk(f)):
        if n > 5000:   # ponytail: a data set would take longer than the check has; on a Mac the sandbox still closes a .claude deeper in it
            return False
        if any(is_(os.path.join(up, x)) for x in ds + fs):   # a link that leads nowhere yet is among the files
            return True
    return False


def brings_claude(prog, args, bases, root, guess):
    """Whether a move or a copy of a folder, or a link to it, puts a .claude that lies in one of its sources, inside the project or not, into the
    project. guess: the folders in bases are only where a cd the check cannot follow may have led."""
    if prog not in ("mv", "rsync", "ditto", "ln") and not (prog in ("cp", "scp") and any(re.match(r"-[A-Za-z]*[rRa]|--recursive|--archive", a) for a in args)):
        return False
    args = [os.path.expanduser(os.path.expandvars(a)) for a in args]
    words = [a for a in args if a[:1] != "-"]
    froms = [*bases, *(d for b in bases for w in words for x in [os.path.join(b, w)] for d in (x, os.path.dirname(x)))] if prog == "ln" else bases   # what a link names is read from the folder of the link
    # the last word is the target, unless it may be an option's value or -t names the target: then every word is read as a source
    if len(args) > 1 and args[-1][:1] != "-" and args[-2][:1] != "-" and not (prog in ("mv", "cp", "ln") and any(re.match(r"-[A-Za-z]*t|--t", a) for a in args)):
        to = words.pop()
        if to[:1] in ("$", "`") or prog in ("rsync", "scp") and re.match(r"[^/]*:", to) or not any(same(x, root) or inside(x, root) for b in bases for x in [os.path.join(b, to)]):
            return False   # another machine, a folder outside the project, or one the check cannot tell
    full = [x for b in froms for w in words for p in [os.path.join(b, w)] if not (guess and same(p, b)) for x in ([p] + globbing.glob(p) if set("*?[") & set(w) else [p])]
    return any(os.path.basename(os.path.normpath(x)).casefold() == ".claude" and os.path.lexists(x) for x in full) or walk_claude(full)


def standing_refusal(d, root, labrel):
    """Why a call of an editing tool is refused because it changes a standing instruction, or None. For every profile and
    helper: the lessons, the briefs, cast.json, lab.json, schedules.json and its history (state/schedules_state.json), the pauses of the providers (state/usage_limits.json), the Writer's file, the project's block and the files above, any .claude or .codex folder, CLAUDE.md, CLAUDE.local.md and AGENTS.md below the top (nested_claude), the
    person's own ~/.claude/settings.json and settings.local.json, ~/.ssh/config and config.d, the record of his provider checks (verified.json), and this guard; in any letter case, through a link, and before the file exists (may_be). A write through the shell is
    read by line_writes (program_refusal), for these files too. Not covered:
    pages/guide/what-matters.md and writing.md, which agents keep current. The Lab's own code is program_refusal's."""
    if d.get("tool_name") not in WRITE:
        return None
    guarded = [os.path.join(root, labrel, p) for p in STANDING] + [os.path.join(root, p) for p in STANDING_ROOT] + [os.path.abspath(__file__)] + list(STANDING_HOME)
    for path, full in targets(d, root):
        if any(may_be(full, g) for g in guarded) or any(nested_claude(x, root, n) for x in [full, os.path.realpath(full)] + named_as(full) for n in (".claude", ".codex", "claude.md", "claude.local.md", "agents.md")):
            return f"{path} is a standing instruction of the Lab"
    return None


# ------------------------------------------------------------------ the Lab's own code is not its agents' to change
# programs that only read whatever path they are given, apart from the options named here, which run a program or write a
# file. Not READ_PROGS: that is the list for a line that names .git, where a pattern of its own catches what cd, find and echo can write
CODE_READ = {"cat", "head", "tail", "ls", "grep", "rg", "wc", "stat", "file", "less", "more", "du", "realpath", "readlink", "test", "[", "find", "sed", "diff",
             "cmp", "cut", "sort", "uniq", "[[", "case", "jq", "sha256sum", "shasum", "md5sum", "tr", "column", "awk", "gawk", "mawk", "nawk"}
CODE_READ_BAD = {"rg": ("--pre", "--pre-glob", "--hostname-bin"), "find": SEARCH_BAD["find"], "file": ("-C", "--compile"), "less": ("-o", "-O", "--log-file", "--LOG-FILE"),
                 "sed": ("-i", "-f", "--in-place", "--file"), "sort": ("-o", "--output", "-T", "--temporary-directory", "--compress-program")}
# a way for code to write a file it names: an open for writing, a delete, a rename, a copy, a program it runs (other code only reads)
WRITES = re.compile(r"""write|append|unlink|remove|rename|replace|rmtree|rmdir|\brm|truncate|link|touch|chmod|shutil|copy|move|system|subprocess|popen|spawn|exec|>|['"][rbtU]*[wax+][<>rbtU+]*['"]""", re.I)
# what a shell line writes no file by: 2>&1, 2>&- or >/dev/null, each up to the end of its word (>&1x and >/dev/null/x name a file)
NO_FILE = re.compile(r">(?:&[ \t]*(?:\d+-?|-)|>?[ \t]*/dev/null)(?=[ \t\n;&|)]|\Z)")
# a figure script may put the Lab's tools on its import path (sys.path.insert(0, os.path.join(D, "../../../tools")), from nbfig import Plot):
# read with Python's own parser, it is let through only in a narrow shape, and its other strings are read as before
FIG_API = {"os": {"path", "makedirs", "mkdir", "listdir", "getcwd", "sep", "walk"}, "sys": {"argv", "exit", "stdout", "stderr", "stdin"},
           "os.path": {"join", "dirname", "abspath", "basename", "exists", "isfile", "isdir", "splitext", "split", "normpath", "realpath", "expanduser", "relpath"},
           "json": {"load", "loads", "dump", "dumps"}, "math": None, "itertools": None,
           "statistics": {"mean", "median", "stdev", "pstdev", "variance", "pvariance", "fmean", "geometric_mean", "harmonic_mean", "quantiles", "mode"},
           "csv": {"reader", "writer", "DictReader", "DictWriter"}, "collections": {"Counter", "defaultdict", "OrderedDict", "namedtuple", "deque"},
           "re": {"compile", "match", "search", "sub", "subn", "findall", "finditer", "split", "fullmatch", "escape", "I", "IGNORECASE", "M", "MULTILINE", "S", "DOTALL"},
           "glob": {"glob", "iglob"}, "random": {"random", "seed", "choice", "choices", "shuffle", "uniform", "randint", "sample", "gauss"},
           "datetime": {"datetime", "date", "timedelta", "timezone"}, "copy": {"copy", "deepcopy"}, "nbfig": {"Plot"}}   # a module's names a figure script may use (None: all but _ ones)
FIG_HINT = ("; a figure script may put the Lab's tools on its import path only as a top-level sys.path.insert(0, os.path.join(D, \"../../../tools\"))"
            " and use `from nbfig import Plot`, with json, os.path, math, statistics, csv, collections, re, glob, random, datetime and copy, and no other mention of the Lab's code"
            "; or run it with lab/lab figure <its folder>, which runs it in a sandbox that writes only its fig/ folder, with any import")
# what a script may use of a module for from_cwd: nothing here changes its folder or hands out what does
CWD_API = dict({m: FIG_API[m] for m in ("json", "math", "csv", "re", "statistics", "collections", "random", "datetime")}, os={"makedirs", "mkdir", "path", "sep"}, pathlib={"Path"})
# what a script may use of a module for still: nothing here starts a program or hands out what does
STILL_API = dict({m: names for m, names in FIG_API.items() if m != "nbfig"}, pathlib={"Path", "PurePath"}, textwrap={"dedent", "indent", "fill"}, time={"time", "strftime", "sleep"},
                 string={"ascii_letters", "ascii_lowercase", "ascii_uppercase", "digits", "hexdigits", "octdigits", "punctuation", "whitespace", "printable", "capwords"},
                 io={"StringIO", "BytesIO"}, difflib={"unified_diff", "ndiff", "context_diff", "SequenceMatcher", "get_close_matches"}, unicodedata=None, __future__={"annotations"},
                 typing={"Any", "Callable", "Dict", "Iterable", "Iterator", "List", "Optional", "Sequence", "Set", "Tuple", "Union"},
                 subprocess={"PIPE", "STDOUT", "DEVNULL", "CalledProcessError", "TimeoutExpired", "SubprocessError", "CompletedProcess"},
                 os=FIG_API["os"] | {"environ", "getenv", "replace", "rename", "remove"})
FIG_BAD = {"getattr", "setattr", "delattr", "vars", "globals", "locals", "dir", "eval", "exec", "compile", "__import__", "__builtins__", "breakpoint", "help", "format", "format_map"}


def parsed(text):
    """The syntax tree of a Python script, or None; also None for a file Python may decode in another way than it is read here."""
    if "\ufffd" in text or any(m and m.group(1).lower().replace("_", "-") not in ("utf-8", "utf8", "utf-8-sig")
                                for ln in re.split(r"[\r\n\f]", text)[:4] for m in [re.search(r"#.*?coding[:=][ \t]*([-\w.]*)", ln)]):
        return None
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError):
        return None


def figure_script(text):
    """The strings of a Python script that puts a folder on its import path only in plain sys.path calls, outside those calls; None when its shape is not that,
    False when it writes by a path that is not plainly inside its own folder."""
    tree = parsed(text)
    if tree is None:
        return None
    # what it writes (open for writing, Plot's save, os.makedirs and mkdir) it names plainly, inside its own folder: a literal
    # without .., the script's folder (D = os.path.dirname(os.path.abspath(__file__))), a name set once to one of those, and
    # os.path.join of them; a path built in another way (pieces, a format, a listing, folders above) refuses the script
    up = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    binds = collections.defaultdict(list)   # every way a name gets a value
    for n in ast.walk(tree):
        for name in ([n.id] if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load) else [n.arg] if isinstance(n, ast.arg)
                     else [n.asname or n.name] if isinstance(n, ast.alias) else [n.name] if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler))
                     else n.names if isinstance(n, (ast.Global, ast.Nonlocal)) else []):
            binds[name].append(n)
    def path_of(f):   # os.path.<name>
        return isinstance(f, ast.Attribute) and isinstance(f.value, ast.Attribute) and f.value.attr == "path" and isinstance(f.value.value, ast.Name) and f.value.value.id == "os" and f.attr
    def inside(e, ok):
        if isinstance(e, ast.Constant):
            return isinstance(e.value, str) and e.value[:1] not in ("/", "\\", "~", "") and ".." not in re.split(r"[/\\]", e.value)
        if isinstance(e, ast.Name):
            return e.id in ok
        if isinstance(e, ast.Call) and not e.keywords and path_of(e.func) == "dirname" and len(e.args) == 1:   # the script's folder
            a = e.args[0]
            a = a.args[0] if isinstance(a, ast.Call) and not a.keywords and path_of(a.func) in ("abspath", "realpath") and len(a.args) == 1 else a
            return isinstance(a, ast.Name) and a.id == "__file__"
        return isinstance(e, ast.Call) and not e.keywords and path_of(e.func) == "join" and e.args and all(inside(a, ok) for a in e.args)
    ok, grew = set(), True
    while grew:   # a name set once by a plain assignment to such a path
        grew = False
        for name, bs in binds.items():
            if name not in ok and len(bs) == 1 and isinstance(up.get(id(bs[0])), ast.Assign) and up[id(bs[0])].targets == [bs[0]] and inside(up[id(bs[0])].value, ok):
                ok.add(name); grew = True
    def plain(e):   # a path: strings, __file__, a name of ok, + and os.path's join, dirname, abspath, realpath, normpath
        if isinstance(e, ast.Constant) and isinstance(e.value, str) or isinstance(e, ast.Name) and (e.id == "__file__" or e.id in ok):
            return True
        if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
            return plain(e.left) and plain(e.right)
        f = e.func if isinstance(e, ast.Call) else None
        return (isinstance(f, ast.Attribute) and f.attr in ("join", "dirname", "abspath", "realpath", "normpath") and not e.keywords and all(plain(a) for a in e.args)
                and isinstance(f.value, ast.Attribute) and f.value.attr == "path" and isinstance(f.value.value, ast.Name) and f.value.value.id == "os")
    calls = []
    for st in tree.body:
        c = st.value if isinstance(st, ast.Expr) else None
        f = c.func if isinstance(c, ast.Call) else None
        if (isinstance(f, ast.Attribute) and f.attr in ("insert", "append") and isinstance(f.value, ast.Attribute) and f.value.attr == "path"
                and isinstance(f.value.value, ast.Name) and f.value.value.id == "sys" and not c.keywords
                and [type(a) for a in c.args[:-1]] == ([ast.Constant] if f.attr == "insert" else []) and len(c.args) == (2 if f.attr == "insert" else 1) and plain(c.args[-1])):
            calls.append(st)
    if len(calls) != 1:
        return None
    # the names the checks below trust are never bound by the script (os and sys only by their import); a class, a match or
    # a def of a _ name or a set attribute (os.path.join = ...) can bind or run what those checks do not see
    if any(n in binds for n in ("__file__", "__name__", "open")) or any(not isinstance(b, ast.alias) or b.asname for n in ("os", "sys") for b in binds.get(n, ())) \
            or any(isinstance(n, (ast.ClassDef, ast.Match)) or isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("_")
                   or isinstance(n, ast.Attribute) and not isinstance(n.ctx, ast.Load) for n in ast.walk(tree)):
        return False
    # only the call's own words (sys.path.insert) and its strings are left out of the checks below: its other names are read as any others
    f = calls[0].value.func
    skip = {id(f), id(f.value), id(f.value.value)} | {id(n) for n in ast.walk(calls[0]) if isinstance(n, ast.Constant)}
    base = {}   # the attribute a name stands under
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute):
            base[id(n.value)] = n
    def api(mod, name):
        return mod in FIG_API and not name.startswith("_") and (FIG_API[mod] is None or name in FIG_API[mod])
    strings = []
    for n in ast.walk(tree):
        if id(n) in skip:
            continue
        if isinstance(n, ast.Import):
            if any(a.asname or a.name not in FIG_API for a in n.names):
                return None
        elif isinstance(n, ast.ImportFrom):
            if n.level or n.module in ("os", "sys") or not all(api(n.module, a.name) for a in n.names):
                return None
        elif isinstance(n, ast.Attribute):
            if n.attr.startswith("_") or n.attr in FIG_BAD:
                return None
        elif isinstance(n, ast.Name):
            if n.id in FIG_BAD or n.id.startswith("__") and n.id not in ("__file__", "__name__"):
                return None
            if n.id in FIG_API:   # a module only under a name of it that it may use (os.path under one of os.path's)
                a = base.get(id(n))
                if a is None or not api(n.id, a.attr) or a.attr == "path" and (base.get(id(a)) is None or not api("os.path", base[id(a)].attr)):
                    return None
        elif isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes)):
            strings.append(n.value if isinstance(n.value, str) else n.value.decode("latin-1"))
    for n in ast.walk(tree):
        if id(n) in skip:
            continue
        what = "open" if isinstance(n, ast.Name) and n.id == "open" else n.attr if isinstance(n, ast.Attribute) and n.attr in ("save", "makedirs", "mkdir") else None
        if what is None:
            continue
        c = up.get(id(n))
        if not (isinstance(c, ast.Call) and c.func is n and c.args) or any(k.arg in (None, "file", "opener") for k in c.keywords) or any(isinstance(a, ast.Starred) for a in c.args):   # open(*[p, "w"]) hides its mode
            return False
        mode = c.args[1] if len(c.args) > 1 else next((k.value for k in c.keywords if k.arg == "mode"), None)
        if what == "open" and (mode is None or isinstance(mode, ast.Constant) and isinstance(mode.value, str) and not set(mode.value) & set("wax+")):
            continue
        if not inside(c.args[0], ok):
            return False
    return strings


# the strings of code that is no Python: in quotes, $(...) (tokens writes `...` so), perl's and ruby's q(...), qq{...}, %w[...], %(...) and <...>, and lua's [[...]];
# in brackets up to the last one that closes, as the string may hold a pair of its own
STRINGS = re.compile(r"""(['"`])(?:\\.|(?!\1).)*\1|\$\([^()]*\)|\[=*\[.*\]=*\]|(?:(?<![\w$@%&-])q[qwxr]?\s*|%[qQwWiIxsr]?)(?:\(.*\)|\[.*\]|\{.*\}|<.*>|([^\w\s(\[{<])(?:\\.|(?!\2).)*\2)|<[^<>\n]*>""", re.S)


def comparisons(text, tree):
    """The nodes of a Python script, their parents, and a function that says whether a string of it is only compared with
    (d == ".venv", ".venv" in p.parts, d in {".venv", ".git"}, also by a name set once to such a list) and the script leaves what
    matches alone, in one of these forms: a filter that drops the match; an `if` that stands in the loop over what it compares and does
    nothing on a match but go on, print it or take it off the list that is walked; a function that only returns the comparison, where each call stands so.
    What else a match may do (raise, return, stop the loop, set or count something) can lead to it by another way, so it is not one of them.
    loose: the comparisons (ast.In, ast.Eq) that are taken also in other places, but where an `if` hands what matches to a call that changes files."""
    nodes = list(ast.walk(tree))
    up = {id(c): n for n in nodes for c in ast.iter_child_nodes(n)}
    binds = collections.Counter(n.id for n in nodes if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load))
    own = re.search(r"""__(?:eq|ne|contains|hash|iter|getitem)__|\btype\s*\(\s*['"]|\bbuiltins\b""", text)   # the code says itself what a comparison does
    defs = collections.Counter(n.name for n in nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))
    taken = {(a.asname or a.name).split(".")[0] for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names if (getattr(n, "module", ""), a.name, a.asname) != ("pathlib", "Path", None)}
    bound = set(binds) | {n.arg for n in nodes if isinstance(n, ast.arg)}
    names = lambda *ns: {x.id for n in ns for x in ast.walk(n) if isinstance(x, ast.Name)} & bound  # noqa: E731
    calls = lambda n, *ids: isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in set(ids) - set(defs) - (bound | taken if isinstance(n.func, ast.Name) else set())  # noqa: E731
    literal = (ast.List, ast.Tuple, ast.Set)

    def asks(test, c):   # it only asks: no call in it does anything
        return not any(isinstance(x, (ast.NamedExpr, ast.Lambda, ast.Yield, ast.YieldFrom, ast.Await)) or x is not c and isinstance(x, ast.Call) and not (
            calls(x, "any", "all", "isinstance", "len", "str", "Path", "startswith", "endswith", "lower", "casefold", "strip", "split", "exists", "isdir", "isfile", "islink", "is_dir", "is_file", "is_symlink", "basename", "dirname", "relpath", "relative_to", "as_posix")) for x in ast.walk(test))

    def listing(n):   # a name for a list of names: the folders of os.walk, or one set once to a list
        if not (isinstance(n, ast.Name) and binds[n.id] == 1 and n.id not in taken):
            return False
        a = up[id(next(x for x in nodes if isinstance(x, ast.Name) and x.id == n.id and not isinstance(x.ctx, ast.Load)))]
        if isinstance(a, ast.Tuple):
            f = up.get(id(a))
            return isinstance(f, ast.For) and a is f.target and calls(f.iter, "walk")
        return isinstance(a, ast.Assign) and (isinstance(a.value, (ast.List, ast.ListComp)) or calls(a.value, "listdir", "list", "sorted", "set"))

    def idles(st):   # a statement that leaves a match alone
        k = st.value if isinstance(st, ast.Expr) else None
        if calls(k, "print") and isinstance(k.func, ast.Name):
            return all(w.arg in ("end", "sep", "flush") for w in k.keywords) and "stdout" not in text \
                and all(isinstance(x, (ast.Constant, ast.Name, ast.Attribute, ast.JoinedStr, ast.FormattedValue, ast.expr_context)) for v in [*k.args, *(w.value for w in k.keywords)] for x in ast.walk(v))
        return isinstance(st, (ast.Pass, ast.Continue)) or isinstance(k, ast.Constant) or calls(k, "remove", "discard") and isinstance(k.func, ast.Attribute) and listing(k.func.value) and all(isinstance(x, ast.Name) for x in k.args)

    def told(keep):   # whether the script asks what the names it kept do not hold: that is the match
        less = lambda n: isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Sub, ast.BitXor)) or isinstance(n, ast.Compare) and any(isinstance(o, (ast.In, ast.NotIn)) for o in n.ops) or calls(n, "difference", "symmetric_difference", "difference_update", "symmetric_difference_update")  # noqa: E731
        a = keep
        while isinstance(a, ast.expr) and not isinstance(keep, ast.Name):   # a filter: the names it is given to
            if less(a):
                return True
            a = up.get(id(a))
        kept = {x.id for t in ([keep] if isinstance(keep, ast.Name) else getattr(a, "targets", [])) for x in ast.walk(t) if isinstance(x, ast.Name)}
        ends = lambda n: isinstance(n, ast.Name) and n.id in kept or calls(n, "set", "sorted", "list") and any(ends(x) for x in n.args)  # noqa: E731
        return any(isinstance(n, ast.For) and ends(n.iter) and any(calls(x, "remove", "discard") and names(x.func) for x in ast.walk(n)) or less(n) and any(ends(x) for x in ([n.left, n.right] if isinstance(n, ast.BinOp) else n.comparators if isinstance(n, ast.Compare) else [n.func.value, *n.args])) for n in nodes)

    def spared(c, about, yes, no, seen=()):   # about: the names compared; yes, no: what the expression may be on a match
        n, a = c, up.get(id(c))
        while True:
            each = isinstance(a, (ast.GeneratorExp, ast.ListComp)) and n is a.elt and calls(up.get(id(a)), "any", "all") and isinstance(up[id(a)].func, ast.Name) and up[id(a)].func.id
            if isinstance(a, ast.UnaryOp) and isinstance(a.op, ast.Not):
                yes, no = no, yes
            elif isinstance(a, ast.BoolOp) or each:
                yes, no = (yes, True) if each == "all" or not each and isinstance(a.op, ast.And) else (True, no)
                if each:
                    for g in reversed(a.generators):
                        about = about - names(g.target) | names(g.iter)
                    a = up[id(a)]
            else:
                break
            n, a = a, up.get(id(a))
        if not asks(n, c):
            return False
        if isinstance(a, ast.comprehension) and any(n is x for x in a.ifs):
            return not yes and bool(about & names(a.target)) and not isinstance(a.iter, literal) and not told(up[id(a)])
        if isinstance(a, ast.Return):
            f = up[id(a)]
            while not isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and id(f) in up:
                f = up[id(f)]
            uses = [x for x in nodes if isinstance(x, ast.Name) and x.id == getattr(f, "name", "")]
            return isinstance(f, ast.FunctionDef) and defs[f.name] == 1 and f.name not in taken and not f.decorator_list and f.name not in seen and bool(uses) and bool(about & {x.arg for x in f.args.args}) \
                and all(isinstance(k, ast.Call) and x is k.func and spared(k, names(*k.args, *(w.value for w in k.keywords)), yes, no, (*seen, f.name)) for x in uses for k in [up[id(x)]])
        if not (isinstance(a, ast.If) and n is a.test):
            return False
        does = [*a.body] * yes + [*a.orelse] * no
        on = [b for b, may in ((a.body, yes), (a.orelse, no)) if may and not (b and isinstance(b[-1], ast.Continue))]   # a way of a match that goes on after the `if`
        rest = [st for b, may in ((a.body, yes), (a.orelse, no)) if not may for st in b]
        p = up.get(id(a))
        while isinstance(p, ast.If):   # an `elif`, or an `if` in another
            block = p.body if any(x is a for x in p.body) else p.orelse
            does += block[next(k for k, x in enumerate(block) if x is a) + 1:] if on else []
            a, p = p, up.get(id(p))
        if not (isinstance(p, ast.For) and any(x is a for x in p.body)) or p.orelse or isinstance(p.iter, literal) or not about & {x.id for t in [p.target, *p.body] for x in ast.walk(t) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}:
            return False
        after = p.body[next(k for k, x in enumerate(p.body) if x is a) + 1:]
        does, rest = (does + after, rest) if on else (does, rest + after)
        rest = [x for st in rest for x in ast.walk(st)]   # what is done with the others may not single out the one left alone: taken off a list or marked in it, or a flag set in a loop over the parts of a name
        outer = up.get(id(p))
        while outer is not None and not (isinstance(outer, ast.For) and names(outer.target) & names(p.iter)):
            outer = up.get(id(outer))
        return all(idles(st) for st in does) and not any(
            calls(x, "append", "add") and isinstance(x.func, ast.Attribute) and told(x.func.value) or calls(x, "remove", "discard") and names(x.func) and names(*x.args) & about
            or isinstance(x, ast.Subscript) and not isinstance(x.ctx, ast.Load) and names(x.value) & names(p.iter) or outer and isinstance(x, ast.Assign) and isinstance(x.value, ast.Constant) for x in rest)

    def handed(c, about, yes):   # for loose: an `if` that gives a match to a call that changes files
        a = up.get(id(c))
        given = lambda k: names(*k.args, *([k.func.value] if isinstance(k.func, ast.Attribute) else [])) & about  # noqa: E731
        return isinstance(a, ast.If) and c is a.test and any(isinstance(x, ast.Call) and re.search(r"rename|replace|copy|move|unlink|rmtree|rmdir|remove|symlink|link_to|hardlink|write_|^open$|touch|chmod|chdir|truncate|system|run|call|Popen", getattr(x.func, "id", getattr(x.func, "attr", "")))
                                                             and given(x) and not (isinstance(x.func, ast.Attribute) and x.func.attr == "remove" and listing(x.func.value)) for st in (a.body if yes else a.orelse) for x in ast.walk(st))

    def compared(n, loose=()):   # a side of ==, !=, `in` or `not in`, itself or in a plain list, tuple or set
        while isinstance(up.get(id(n)), literal):
            n = up[id(n)]
        a = up.get(id(n))
        if isinstance(a, ast.Assign) and len(a.targets) == 1 and isinstance(a.targets[0], ast.Name) and binds[a.targets[0].id] == 1 and isinstance(n, literal):
            return all(compared(x, loose) for x in nodes if isinstance(x, ast.Name) and x.id == a.targets[0].id and isinstance(x.ctx, ast.Load))
        if own or not isinstance(a, ast.Compare) or not all(isinstance(o, (ast.In, ast.NotIn, ast.Eq, ast.NotEq)) for o in a.ops):
            return False
        about, yes = names(*(x for x in (a.left, *a.comparators) if x is not n)), isinstance(a.ops[0], (ast.Eq, ast.In))
        return len(a.ops) == 1 and spared(a, about, yes, not yes) or all(isinstance(o, loose) for o in a.ops) and not handed(a, about, yes)
    return nodes, up, compared


SPARED = [True]   # whether each comparison with .venv read so far leaves what matches alone: if not, the refusal names the form that passes
SPARED_HINT = "; a script that skips a folder passes as `if d == '.venv': continue`, or with a filter such as [d for d in dirs if d != '.venv']"


@functools.lru_cache(maxsize=256)
def names_venv(text, loose=(ast.In, ast.NotIn)):
    """Whether code names a .venv itself in a string, which it may put another folder in place of; not where Python only compares with
    it and leaves what matches alone (comparisons), unless the code says itself what a comparison does. loose: a script file or -c code, and no text of the line that may become a script (then ())."""
    named = lambda t: re.search(r"(?<![\w.-])\.venv(?![\w.-])", unicodedata.normalize("NFC", t).casefold())  # noqa: E731
    tree = parsed(text)
    if tree is None:
        return bool(named(text)) and any(named(m.group(0)) for m in STRINGS.finditer(text))
    nodes, up, compared = comparisons(text, tree)
    bad = [n for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes)) and named(n.value if isinstance(n.value, str) else n.value.decode("latin-1"))
           and not compared(n, loose) and not isinstance(up.get(id(n)), ast.Expr)]
    SPARED[0] = SPARED[0] and not any(isinstance(up.get(id(n)), ast.Compare) for n in bad)
    return bool(bad)


def idle(text, loose=False, free=lambda path: False):
    """The strings of Python code, counted, that stand only where they lead to no folder: compared with (comparisons), a / that joins,
    an import path, a folder that is only listed or asked for; and any / in code that never moves.
    loose: also in any comparison, on the import path in any script, what a string is searched for or split at, and in code that never moves the pieces of a path it writes out in full (free: that names none of the Lab's own)."""
    tree = parsed(text)
    if tree is None:
        return collections.Counter()
    nodes, up, compared = comparisons(text, tree)
    moves = re.search(r"chdir|cwd|chroot", text)
    of = lambda f, *names_: isinstance(f, ast.Attribute) and f.attr in names_  # noqa: E731
    puts = lambda n: of(up.get(id(n)), "insert", "append")  # noqa: E731  sys.path.insert(0, x)
    paths = all(puts(n) for n in nodes if of(n, "path") and getattr(n.value, "id", "") != "os") and not any(isinstance(n, ast.ImportFrom) and n.module == "sys" for n in nodes) and all(isinstance(up.get(id(n)), ast.Attribute) for n in nodes if isinstance(n, ast.Name) and n.id == "sys")   # nothing reads the import path back

    def leads_nowhere(n):
        a = up.get(id(n))
        if isinstance(a, ast.JoinedStr):   # no string of its own in the text
            return False
        if (n.value.strip("/") == "" and (not moves or of(a, "join"))
                or n.value == "." and of(a, "join")
                or compared(n, (ast.In, ast.NotIn, ast.Eq, ast.NotEq) if loose else ())):
            return True
        if isinstance(a, ast.Call) and of(a.func, "join") and of(a.func.value, "path") and all(isinstance(x, ast.Constant) for x in a.args):   # os.listdir(os.path.join("lab", "pages"))
            if loose and not moves and all(isinstance(x.value, str) for x in a.args) and free(os.path.join(*(x.value for x in a.args))):
                return True
            n, a = a, up.get(id(a))
        f = a.func if isinstance(a, ast.Call) and any(n is x for x in a.args) else None
        return (of(f, "listdir", "exists", "isdir", "isfile")
                or isinstance(n, ast.Constant) and n.value == "." and of(f, "split", "rsplit", "replace", "strip", "lstrip", "rstrip")
                or loose and isinstance(n, ast.Constant) and of(f, "startswith", "endswith", "split", "partition", "strip", "count", "find", "index", "replace")
                or (loose or paths) and of(f, "insert", "append") and of(f.value, "path") and getattr(f.value.value, "id", "") == "sys")
    return collections.Counter(n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value and leads_nowhere(n))


def dot_walk_or_move(text):
    """Whether Python code removes or moves `.` (shutil.rmtree('.'), shutil.move('.', ...), os.rename('.', ...),
    Path('.').rename/replace/rmdir) or walks `.` with os.walk('.') without pruning dirnames."""
    tree = parsed(text)
    if tree is None:
        return False
    is_dot = lambda n: (isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value in (".", "./")
                        or isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in ("Path", "PurePath")
                        and len(n.args) == 1 and isinstance(n.args[0], ast.Constant) and n.args[0].value in (".", "./"))  # noqa: E731
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if name in ("rmtree", "move", "renames") and n.args and is_dot(n.args[0]):
                return True
            if name in ("rename", "replace") and n.args and is_dot(n.args[0]) and (isinstance(f, ast.Name) or isinstance(f, ast.Attribute) and getattr(f.value, "id", "") == "os"):
                return True
            if name in ("rename", "replace", "rmdir") and isinstance(f, ast.Attribute) and is_dot(f.value):
                return True
        if isinstance(n, ast.For) and isinstance(n.iter, ast.Call) and getattr(n.iter.func, "id", getattr(n.iter.func, "attr", "")) == "walk" and n.iter.args and is_dot(n.iter.args[0]):
            ds = n.target.elts[1].id if isinstance(n.target, (ast.Tuple, ast.List)) and len(n.target.elts) >= 2 and isinstance(n.target.elts[1], ast.Name) else None
            pruned = bool(ds and ds != "_" and any(
                isinstance(x, ast.Subscript) and isinstance(x.value, ast.Name) and x.value.id == ds and not isinstance(x.ctx, ast.Load)
                or isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and isinstance(x.func.value, ast.Name) and x.func.value.id == ds and x.func.attr in ("remove", "clear", "pop")
                for st in n.body for x in ast.walk(st)))
            if not pruned:
                return True
    return False


def from_cwd(text):
    """The relative paths of a Python script that can only be read from the folder it is started in, as they stand between
    quotes: each stands whole in open(...), os.makedirs(...), os.mkdir(...) or Path(...).write_text(...) and the like,
    itself or by a name set once to it, in a script with no way to change its folder: it imports only what CWD_API lists and
    looks no name up at run time. Any other string may be joined to the script's own folder."""
    tree = parsed(text)
    if tree is None:
        return set()
    nodes, up, binds = list(ast.walk(tree)), {}, collections.Counter()
    for n in nodes:
        up.update((id(c), n) for c in ast.iter_child_nodes(n))
    api = lambda mod, name: mod in CWD_API and not name.startswith("_") and (CWD_API[mod] is None or name in CWD_API[mod])  # noqa: E731
    named = lambda f, obj, names: isinstance(f, ast.Attribute) and f.attr in names and isinstance(f.value, ast.Name) and f.value.id == obj  # noqa: E731
    for n in nodes:
        if isinstance(n, ast.alias) and n.asname or isinstance(n, ast.Import) and any(a.name not in CWD_API for a in n.names) \
                or isinstance(n, ast.ImportFrom) and (n.level or n.module == "os" or not all(api(n.module, a.name) for a in n.names)) \
                or isinstance(n, ast.Attribute) and (n.attr.startswith("_") or n.attr in FIG_BAD | {"os", "sys", "chdir", "fchdir", "name", "filename", "args"} or not isinstance(n.ctx, ast.Load)) \
                or isinstance(n, ast.Name) and (n.id.startswith("__") and n.id != "__name__" or n.id in FIG_BAD) or isinstance(n, (ast.ClassDef, ast.Match, ast.Global, ast.Nonlocal)):
            return set()
        if isinstance(n, ast.Name) and n.id in CWD_API and not (isinstance(up[id(n)], ast.Attribute) and api(n.id, up[id(n)].attr)):   # a module by its own name only, and of it only what is listed
            return set()
        if isinstance(n, ast.Attribute) and named(n, "os", ("path",)) and not (isinstance(up[id(n)], ast.Attribute) and up[id(n)].attr in FIG_API["os.path"]):
            return set()
        name = n.id if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load) else n.arg if isinstance(n, ast.arg) else n.name if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ExceptHandler)) else None
        if name in ("open", "Path", *CWD_API):   # these stand for themselves
            return set()
        binds[name] += 1

    def whole(n):   # the path of a call that reads it from the folder of the run
        c = up.get(id(n))
        if not (isinstance(c, ast.Call) and c.args and c.args[0] is n and len(c.args) < 4 and not any(isinstance(a, ast.Starred) for a in c.args) and all(k.arg in ("mode", "encoding", "errors", "newline", "exist_ok") for k in c.keywords)):
            return False
        if isinstance(c.func, ast.Name) and c.func.id == "open" or named(c.func, "os", ("makedirs", "mkdir")):
            return True
        a = up.get(id(c))   # Path(...) used at once, and not joined to another
        return (isinstance(c.func, ast.Name) and c.func.id == "Path" or named(c.func, "pathlib", ("Path",))) and len(c.args) == 1 and isinstance(a, ast.Attribute) \
            and a.attr in ("write_text", "write_bytes", "read_text", "read_bytes", "open", "mkdir", "touch", "exists", "is_file", "unlink") and isinstance(up.get(id(a)), ast.Call) and up[id(a)].func is a
    good = collections.Counter()
    for n in nodes:
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            a = up.get(id(n))
            name = a.targets[0].id if isinstance(a, ast.Assign) and len(a.targets) == 1 and isinstance(a.targets[0], ast.Name) else None
            good[n.value] += bool(whole(n) or name and binds[name] == 1 and all(whole(x) for x in nodes if isinstance(x, ast.Name) and x.id == name and isinstance(x.ctx, ast.Load)))
    said = collections.Counter(re.findall(r"""['"]([^'"\s]+)['"]""", text))   # as code_names reads the text: every place a path stands at must be such a one
    return {lit for lit, k in said.items() if good[lit] == k}


GIT_READS = GIT_READ | {"blame", "ls-files", "ls-tree", "shortlog", "rev-parse", "cat-file", "check-ignore"}   # the verbs of git that only read; git_verb has its say on the rest of the line too
# a wrapper's options that take the next word as their value (env -u NAME): that word is not the program it runs.
# Not env -C or sudo -D, which change the folder, nor sudo -h, whose value is only glued (-hHOST); an option not named here, just before the program, refuses (line_writes)
TRACE_VALUE = ("-o", "-e", "-p", "-s", "-u", "-E", "-O", "-P")
WRAP_VALUE = {"env": ("-u", "--unset", "-P"), "timeout": ("-s", "--signal", "-k", "--kill-after"), "nice": ("-n", "--adjustment"),
              "ionice": ("-c", "--class", "-n", "--classdata"), "stdbuf": ("-i", "--input", "-o", "--output", "-e", "--error"),
              "sudo": ("-u", "--user", "-g", "--group", "-p", "--prompt", "--host", "-r", "--role", "-t", "--type", "-U", "--other-user", "-C", "--close-from"),
              "doas": ("-u",), "xargs": ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s", "--arg-file"), "strace": TRACE_VALUE, "ltrace": TRACE_VALUE}
WRAP_PLAIN = {"nice": r"-\d+", "timeout": "--preserve-status|--foreground", "time": "-p"}   # their options that take no value: the next word is the program (or timeout's duration)
RUNS_FIRST = {"timeout", "nice", "nohup", "time", "stdbuf", "ionice", "setsid", "command", "exec"}   # these run their first plain word (timeout: the one after its duration) and take no file
COMPILERS = r"(?:cc|c\+\+|gcc|g\+\+|clang|clang\+\+)(?:-\d+)?"   # they only read the folders of their -I, -isystem and -L


def json_tool_reads(prog, args):
    """Whether `python3 -m json.tool ...` only reads its input (at most one positional argument; a second is an outfile)."""
    if not re.fullmatch(r"python[\d.]*t?|pypy3?", prog):
        return False
    kind, k, mod, took = runs_what(prog, args)
    if kind != "module" or mod != "json.tool" or took:
        return False
    rest, pos, j = args[k + 1:], 0, 0
    plain = {"--sort-keys", "--no-ensure-ascii", "--json-lines", "--tab", "--no-indent", "--compact", "-h", "--help"}
    while j < len(rest):
        a, j = rest[j], j + 1
        if a == "--":
            pos += len(rest) - j
            break
        if a == "--indent":
            j += 1
        elif a.startswith("--indent=") or a in plain:
            continue
        elif a == "-" or a[:1] != "-":
            pos += 1
        else:
            return False
    return pos <= 1


def reads_only(prog, args, cwd):
    """Whether a program on a shell line only reads the paths it is given."""
    if any("$(" in a or " ; " in a or a[:2] in ("<(", ">(") for a in args):   # a command substitution in quotes stays in its word (tokens turns `...` into $(...)), and runs: its words are given, not only read
        return False
    if prog == "git":
        i = 0
        while i < len(args) and args[i].startswith("-"):   # git's own options before the verb, as git_verb reads them
            i += 2 if args[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix", "--exec-path") else 1
        if i >= len(args) or git_verb(args, cwd or "/") is not None or any(a.startswith(("--ou", "--ext")) for a in args):
            return False
        verb, rest = args[i], args[i + 1:]
        if verb in GIT_READS:
            return True
        if verb == "apply":
            end = rest.index("--") if "--" in rest else len(rest)
            opts = rest[:end]
            return bool({"--check", "--stat"} & set(opts)) and not any(a.startswith(("--ap", "--build-fake-ancestor")) for a in opts)
        if verb == "worktree":
            return True   # git_verb allows only `git worktree list`
        return False
    if json_tool_reads(prog, args):
        return True
    if prog not in CODE_READ:
        return False
    if prog in ("awk", "gawk", "mawk", "nawk"):
        return awk_reads(args)
    names, k = [], 0
    while prog == "uniq" and k < len(args):   # uniq writes its second name; -f, -s and -w take the next word as their value (-f 1), a long option unless it has = (--skip-fields 1)
        a, k = args[k], k + 1
        if a == "--":
            names += args[k:]; break
        if a[:2] == "--" and "=" not in a and any(o.startswith(a) for o in ("--skip-fields", "--skip-chars", "--check-chars")) or re.fullmatch(r"-[^-fsw]*[fsw]", a):
            k += 1
        elif a == "-" or a[:1] != "-":
            names.append(a)
    if len(names) > 1:
        return False
    for a in args:   # a long option may be cut short (sed --in); a short one may stand in a group (sed -ni) or carry its value (less -ofile)
        key, short = a.split("=")[0], re.match(r"-([A-Za-z]+)", a) if a[:2] != "--" else None
        if any(key == b or (b[:2] == key[:2] == "--" and len(key) > 2 and b.startswith(key)) or (short and len(b) == 2 and b[1] in short.group(1)) for b in CODE_READ_BAD.get(prog, ())):
            return False
    # sed: a w or W command writes a file and e runs one; a word that is no file here may be its script. Its regular expressions
    # are left out (/re/, \#re#, s and y); a label (:x) or a second line may hold a / that no expression opens, so they refuse
    return prog != "sed" or (cwd is not None and not any("\n" in a or any(re.search(r"[wWe:]", x) for x in sed_bare(a)) and not os.path.lexists(os.path.join(cwd, os.path.expanduser(a))) for a in args))


PACKAGE_REFUSAL = "Only the owner changes packages. Use uv run --no-sync for existing project packages. Ask with python3 {}/tools/package_request.py NAME[==VERSION] --why 'reason' --who ID."


def changes_packages(prog, args):
    pip = re.fullmatch(r"pip[0-9.]*", prog)
    if not pip and prog != "uv":
        return False
    # Option values may themselves be verbs. Stop at the command, before any package names.
    uv_values = ("--project", "--directory", "--config-file", "--cache-dir", "--color", "--python", "-p")
    pip_values = ("--python", "--log", "--proxy", "--retries", "--timeout", "--exists-action", "--trusted-host",
                  "--cert", "--client-cert", "--cache-dir", "--use-feature", "--use-deprecated", "--keyring-provider", "--resume-retries")
    words = iter(args)

    def verb(values):
        for a in words:
            if a in values:
                next(words, None)
            elif not a.startswith("-"):
                return a.lower()
        return ""

    command = verb(pip_values if pip else uv_values)
    if pip:
        return command in ("install", "uninstall")
    if command in ("tool", "pip"):
        return verb(uv_values) in ("install", "uninstall", "sync", "upgrade")
    if command != "run":
        return command in ("sync", "install", "uninstall", "add", "remove")
    # Only a uv option counts. A program's own arguments cannot disable project sync.
    no_sync = False
    for flag in words:
        if flag == "--no-sync":
            no_sync = True
        elif flag in uv_values + ("--with", "--env-file", "--group", "--extra"):
            next(words, None)
        elif not (UV_PLAIN.fullmatch(flag) or re.fullmatch(r"--[\w-]+=.*", flag)):
            program = next(words, "") if flag == "--" else flag
            return not no_sync or changes_packages(os.path.basename(program).lower(), list(words))
    return not no_sync


# the options whose next word is what a program leaves out, so names nothing it writes
SPARES = {"--exclude", "--exclude-dir", "--extend-exclude", "--force-exclude", "--ignore", "--ignore-dir", "--ignore-glob", "--skip", "--extend-skip", "--skip-glob", "--omit"}

VENV_NAME = re.compile(r"(?<![\w.-])\.venv(?:\.git|\.bundle)?(?![\w-]|\.\w|/+(?:\.?\w|\.\.))")   # the folder itself, not a path in it or past it
REDEFINED = re.compile(r"\b(?:%s)[ \t]*\([ \t]*\)|\b(?:function|alias|hash|autoload)\b[^\n;&|]*?\b(?:%s)|\b(?:functions|aliases|commands)\[" % ((r"rm|rmdir|virtualenv|pip[\d.]*|uv|python[\d.]*|chmod|tar|bsdtar|[gmn]?awk|jq|tr|[ef]grep|git|gh",) * 2))   # a program of the line may be another by that name


def renamed(raw):
    """Whether the line gives the name of a program that only reads to another one: a function, an alias, hash -p, function NAME."""
    try:
        toks = tokens(heredocs(raw, False)[0])
    except ValueError:
        return False
    named = CODE_READ - {"[", "[[", "case"} | {"echo", "printf", "git"}
    return bool(re.search(r"\b(?:functions|aliases|commands)\[", raw)) \
        or any(t in named and (toks[k + 1:k + 2] == ["()"] or toks[k + 1:k + 3] == ["(", ")"]) for k, t in enumerate(toks)) \
        or any(b in ("alias", "function", "hash") and any(w.split("=")[0] in named for w in s[k + 1:] if "=" in w or b == "function" or b == "hash" and any(re.match(r"-[a-z]*p", x) for x in s[k + 1:])) for s in segments(toks) for k, b in enumerate(s))


def finds(args, guarded, spared, at):
    """Whether a find that deletes what it finds, or gives it to a program that changes files, may find one of the guarded paths: by
    where it starts and, where its tests are plain ones, by its -name, -iname, -path and -empty."""
    runs = [args[k + 1:] for k, a in enumerate(args) if a in ("-exec", "-execdir", "-ok", "-okdir")]
    heads = [r[wrapped(os.path.basename(r[0]).lower(), r[1:]) or 0:] if r else r for r in runs]
    if "-delete" not in args and not any(p in CHANGES and not reads_only(p, r[k + 1:], at) for r in heads for k, p in enumerate(map(os.path.basename, r)) if k == 0 or os.path.basename(r[0]).lower() in WRAPPERS):
        return False
    first = next((k for k, a in enumerate(args) if a[-1:] in ("(", "!") or a[:1] == "-" and a not in ("-H", "-L", "-P", "-E", "-x", "-s", "-d")), len(args))
    ways, now = [[]], [a for a in args[first:] if a.lstrip("./") not in ("(", ")")]   # what it finds is what one of the parts around -o finds; in parentheses each of them may be deleted by what stands after
    grouped = len(now) < len(args) - first
    for k, a in enumerate(now):
        if a in ("-o", "-or", ","):
            ways.append([])
        elif not (k and now[k - 1] in ("!", "-not") or k > 1 and now[k - 2] in ("!", "-not")):   # a test turned round leaves out less than it says here
            ways[-1].append(a)
    if grouped and {"!", "-not"} & set(now):
        ways = [[]]
    acts = lambda w: next((k for k, a in enumerate(w) if a in ("-delete", "-exec", "-execdir", "-ok", "-okdir")), None)  # noqa: E731  only a test before it says what it is given
    ways = [w[:acts(w)] for w in ways if grouped or w == [] or acts(w) is not None]
    ways = [[(a, b) for a, b in zip(w, w[1:]) if a in ("-name", "-iname", "-path", "-ipath", "-wholename")] for w in ways if "-empty" not in w]
    for start in [a for a in args[:first] if a[:1] != "-"] or ["."]:
        top = os.path.realpath(os.path.join(at, os.path.expanduser(start)))
        for g in (os.path.realpath(g) for g in guarded):
            if not (inside(g, top) or same(g, top) or inside(top, g)) or any(inside(g, v) or same(g, v) for v in spared):
                continue
            for up, ds, fs in itertools.islice(itertools.chain([(os.path.dirname(g), [], [os.path.basename(g)])], os.walk(g)), 2000):   # ponytail: the first 2000 folders of a guarded one
                for n in ds + fs:
                    x = os.path.join(start, os.path.relpath(os.path.join(up, n), top))
                    if inside(os.path.join(up, n), top) and any(all(fnmatch.fnmatch((n if a in ("-name", "-iname") else x).casefold(), b.casefold()) for a, b in tests) for tests in ways):
                        return True
    return False


CALM = RUNS_FIRST | {"env", "sudo", "doas", "if", "then", "elif", "else", "while", "until", "do", "!"}   # wrappers that neither keep nor run what the program behind them prints


@functools.lru_cache(maxsize=4)
def venvs(root):   # the project's .venv as written and with its links followed, as site_hook compares them
    return {unicodedata.normalize("NFC", x).casefold() for x in (os.path.join(root, ".venv"), os.path.realpath(os.path.join(root, ".venv")))}


def site_hook(path, root, folder=False):
    """Whether a write to path (with folder: a new name inside the folder path) may make a file the interpreter of the
    project's .venv reads at every start: pyvenv.cfg, a .pth file, sitecustomize or usercustomize directly in its site-packages. A
    wildcard may stand for any name. Package installs, which name no such file, still pass. By the path as written: the
    callers ask again with the links followed."""
    like = lambda x, pat: fnmatch.fnmatchcase(x, pat) or bool(set("*?[") & set(x))  # noqa: E731
    p = unicodedata.normalize("NFC", os.path.normpath(path)).casefold()
    for v in venvs(root):
        parts = p[len(v) + 1:].split(os.sep) if p.startswith(v + os.sep) else [] if p == v else None
        if parts is None:
            continue
        if parts == ["pyvenv.cfg"]:
            return True
        if folder and len(parts) <= 3 and all(like(x, y) for x, y in zip(parts, ("lib*", "python*", "site-packages"))):
            return True
        if any(like(x, "site-packages") and (like(y, "*.pth") or like(y, "sitecustomize*") or like(y, "usercustomize*")) for x, y in zip(parts, parts[1:])):
            return True
    return False


def copies(prog, args):
    """The folders a copy puts names into and the names it copies there (cp x/config ~/.ssh/): the last plain word and the
    ones before it, or the folder of -t DIR, -tDIR, --target-directory=DIR (cp, install, ln) and every plain word."""
    if prog not in ("cp", "scp", "install", "ln", "ditto", "rsync"):
        return [], []
    ts, skip = [], set()
    for k, a in enumerate(args):
        m = prog in ("cp", "install", "ln") and (re.fullmatch(r"-[A-Za-z]*?t(.*)", a, re.S) or a[:3] == "--t" and "--target-directory".startswith(a.split("=", 1)[0]) and re.fullmatch(r"[^=]*=?(.*)", a, re.S))
        if m:
            ts.append(m.group(1) if m.group(1) or "=" in a else args[k + 1] if k + 1 < len(args) else "")
            skip |= set() if m.group(1) or "=" in a else {k + 1}
    ws = [a for k, a in enumerate(args) if a[:1] != "-" and k not in skip]
    return (ts, ws) if ts else (ws[-1:], ws[:-1])


def shorts(args, takes, old=False):
    """The letters of a command's short options, with the value of each letter in takes set apart (glued or the next
    word); with old, a first word without - is a group whose letters take their values from the next words (tar xf a.tar)."""
    out, k = "", 0
    while k < len(args):
        a, k = args[k], k + 1
        if a == "--":
            break
        if old and k == 1 and a[:1] != "-":
            out, k = out + a, k + sum(ch in takes for ch in a)
            continue
        if a[:1] != "-" or a[:2] == "--":
            continue
        for n, ch in enumerate(a[1:], 2):
            out += ch
            if ch in takes:
                k += 0 if a[n:] else 1
                break
    return out


def left_in(prog, args):
    """The words of rsync or tar without --exclude and its value where that is the .venv, which they then neither read nor write. Not
    where the option before --exclude, or tar's first word (tar xfC a.tar DIR), may take --exclude itself as its value."""
    takes = {"rsync": "eBTMf", "tar": "bCfFgHIKLNsTVX", "bsdtar": "bCfFgHIKLNsTVX"}.get(prog)
    if takes is None or "--" in args:
        return args
    first = sum(ch in takes for ch in args[0]) + 1 if prog != "rsync" and args and args[0][:1] != "-" else 0
    free = r"(?!-).*|-(?![A-Za-z]*[%s])[A-Za-z]+|--[\w-]+=.*|--(?:archive|verbose|quiet|recursive|compress|delete[a-z-]*|progress|stats|partial|dry-run|update|extract|get|create|gzip|bzip2|xz|zstd)" % takes
    venv = r"(?:.*/)?\.(?:venv|git)[/*]*"
    cut = {k for k, a in enumerate(args) if re.fullmatch("--exclude=" + venv, a) and ".." not in a}
    cut |= {j for k, a in enumerate(args[:-1]) if a == "--exclude" and k >= first and re.fullmatch(venv, args[k + 1]) and ".." not in args[k + 1] and (k == 0 or re.fullmatch(free, args[k - 1], re.S)) for j in (k, k + 1)}
    return [a for k, a in enumerate(args) if k not in cut]


def awk_reads(args):
    """Whether an awk command only reads its files: its code, on the line, runs no program, writes no file and loads no other code."""
    k = 0
    while k < len(args) and re.match("-[Fv]", args[k]):
        k += 1 if args[k][2:] else 2
    if k >= len(args) or args[k][:1] == "-":
        return False
    code = re.sub(r"^\s*!?\s*/(?:\\.|[^/\\\n\[])*/", "", args[k])   # without the expression that it begins with; elsewhere a / may divide
    return not (re.search(r"system|getline|@|\\\n", code) or "print" in code and re.search(r"[>|]", code.replace("||", "")))


def unpacks(prog, args):
    """The words of a command that puts names it does not spell out into a folder (mv, a copy of a folder, an archive it
    unpacks, a diff it applies) among which that folder is, for line_writes' check of the folders above a guarded path; None for another
    command. A name a copy only reads is left out (rsync -a . host:x, tar czf out.tgz .): where the last word is plainly the
    target, the plain words before it are its sources. "." where an archive unpacks into the current folder, "/" where it
    may write any path (tar -P, cpio -i, pax -r)."""
    has = lambda cs: any(re.match(r"-[A-Za-z]*[%s]" % cs, a) for a in args)  # noqa: E731
    if prog in ("mv", "rm", "rmdir", "ln") or prog == "cp" and any(re.match(r"-[A-Za-z]*[rRa]|--recursive|--archive", a) for a in args):
        return args
    if prog in ("tar", "bsdtar"):
        fl = shorts(args, "bCfFgHIKLNsTVX", True)   # a letter inside an option's value is none of these (tar -x -f -C.tar)
        if not ("x" in fl or any(re.match(r"--(?:ext|ge)", a) for a in args)):
            return args if any(a.startswith("--rem") for a in args) else None   # --remove-files deletes what it packs
        return args + (["/"] if "P" in fl or any(a.startswith("--abs") for a in args) else []) + ([] if "C" in fl or any(a.startswith("--dir") for a in args) else ["."])
    if prog == "unzip":
        fl = shorts(args, "dPOI")   # unzip -Pc x.zip: the password c
        return None if set("lvtzZpc") & set(fl) else args + (["/"] if any(re.match(r"-[^-]*:", a) for a in args) else []) + ([] if "d" in fl else ["."])
    if prog == "cpio":
        return ["/"] if has("i") or any(a.startswith("--ext") for a in args) else args if has("p") or any(a.startswith("--pas") for a in args) else None
    if prog == "pax":
        fl = shorts(args, "bfopsxBDEGTU")
        return ["/"] if "r" in fl and "w" not in fl else args if "r" in fl else None
    plain = [a for a in args if a[:1] != "-"]
    if prog in ("jar", "ar") and args and ("x" in args[0].lstrip("-") or "--extract" in args) or prog in ("7z", "7za", "7zz", "7zr", "unrar") and plain[:1] in (["x"], ["e"]) or prog == "unar":
        out = [a[2:] for a in args if prog[0] == "7" and a.startswith("-o") or prog == "unar" and a == "-o"]   # 7z -oDIR; unar -o DIR is among args
        return args + out + (["."] if not out and not any(a.endswith("/") for a in plain[2:]) else [])   # unrar x a.rar dest/
    if prog == "patch":   # it writes the files its diff names, from here or from -d DIR, unless it is given the one file
        given = [a for k, a in enumerate(args) if a[:1] != "-" and not (k and re.fullmatch(r"-[A-Za-z]*[BdDFgioprVYz]", args[k - 1]))]
        return args + ([] if "d" in shorts(args, "BdDFgioprVYz") or any(a.startswith("--dir") for a in args) or given else ["."])
    if re.fullmatch(r"python[\d.]*t?|pypy3?", prog):   # python3 -m zipfile -e x.zip [dir], python3 -m tarfile -e x.tar [dir]
        kind, _, mod, _ = runs_what(prog, args)
        e = next((k for k, a in enumerate(args) if a in ("-e", "--extract")), None)
        return args + (["."] if len([a for a in args[e + 1:] if a[:1] != "-"]) < 2 else []) if kind == "module" and mod in ("zipfile", "tarfile") and e is not None else None
    vals = {"rsync": "BefTM@", "ditto": "", "scp": "cDFiJloPSX"}.get(prog)   # the short options that take the next word as their value
    if vals is None or prog == "scp" and not has("r"):
        return None
    if not args or args[-1][:1] == "-" or len(args) > 1 and args[-2][:1] == "-" and (args[-2][:2] == "--" and "=" not in args[-2] or args[-2][:2] != "--" and args[-2][-1] in vals):
        return args   # the last word may be an option's value: which word is the target is not plain
    return [a for k, a in enumerate(args) if k == len(args) - 1 or a[:1] == "-" or k and args[k - 1][:1] == "-" and (args[k - 1][:2] == "--" and "=" not in args[k - 1] or args[k - 1][:2] != "--" and args[k - 1][-1] in vals)]


def shared_file(path):
    """A regular file with another hard link may also belong to a different checkout."""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink > 1


def outside_refusal(d, root, labrel):
    """Why a call of an editing tool is refused because it writes outside the project (or the Lab's folder, which may be
    a link), or None. For every profile and helper: the sandbox of a run holds its shell commands only."""
    out = next((p for p, full in targets(d, root) if not (inside(full, root) or inside(full, os.path.join(root, labrel)))), None) if d.get("tool_name") in WRITE else None
    return out and f"{out} is outside the project, and the editing tools write only inside it"


REVIEWER_PAGES = ("reviews", "experiments", "cards")   # what a reviewer writes under pages; experiment.py records a flag, a family and its needs in cards


def reviewer_refusal(d, root, labrel):
    """Why a call of a reviewer is refused, or None, in its own run and as a helper in the Archmage's or a Hand's turn: its
    editing tools write where the shell commands of its own run do, in state and REVIEWER_PAGES, and it starts no helper that
    could write elsewhere. Claude Code names the agent of the run (--agent) and of a helper in agent_type; a rule's run
    that does not say who it is counts as a reviewer's. The sandbox of another's turn lets a helper's shell write what that turn may, so
    there its shell lines are read too (HELD); this reads a text and does not see what a program of the project writes."""
    who, name, helper = agent_of(d), d.get("tool_name"), bool(d.get("agent_id"))
    if name not in WRITE | AGENT and not (helper and name == "Bash") or who == "hand" or not who and (helper or not os.environ.get("LAB_RULE_RUN")):
        return None
    cast = json.load(open(os.path.join(root, labrel, "cast.json"), encoding="utf-8"))["cast"]
    if who and not who.startswith("review-") and not any(str(c.get("subagent")).strip().casefold() == who and c.get("kind") != "worker" for c in cast):
        return None
    if name in AGENT:
        t = (d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}).get("subagent_type")
        return None if t in BUILTIN_AGENTS else "a reviewer starts no helper but Explore and Plan, which only read"
    areas = ["state"] + [os.path.join("pages", p) for p in REVIEWER_PAGES]
    only = f"a reviewer writes: only {labrel}/state/ and " + ", ".join(f"{labrel}/pages/{p}/" for p in REVIEWER_PAGES)
    if name == "Bash":
        lab = [os.path.join(labrel, "lab"), os.path.join(labrel, "tools")]
        HELD[:] = [os.path.join(root, labrel, a) for a in areas]
        try:
            CALL[0], PYPATH[:] = str((d.get("tool_input") or {}).get("command") or ""), []
            WRITTEN.clear()
            return line_writes(CALL[0], str(d.get("cwd") or root), [os.path.join(root, x) for x in lab], lab, os.path.join(root, labrel, "tools"), root) \
                and f"this line may write a file that is not one {only}, or a temporary folder; if the review has to change more or run what the check cannot read, have it sent as a job ({labrel}/tools/send.py), whose run is held to these folders"
        finally:
            HELD.clear()
    out = next((p for p, full in targets(d, root) if not any(lab_file(full, a, root, labrel) for a in areas)), None)
    return out and f"{out} is not a file {only}"


HELD = []   # the folders a line may write, for a reviewer that is a helper; empty: line_writes asks only about the guarded paths
# programs that change the files they are given; sed, sort, find and git only where reads_only does not know the line as reading
CHANGES = {"tee", "touch", "uniq", "mkdir", "rm", "rmdir", "mv", "ln", "cp", "install", "rsync", "ditto", "scp", "dd", "truncate", "chmod", "chown", "chgrp", "patch", "shred", "unlink", "split", "csplit", "mkfifo",
           "curl", "wget", "gzip", "gunzip", "xz", "unxz", "bzip2", "bunzip2", "zstd", "zip", "ed", "ex", "vi", "vim", "nano", "emacs", "black", "isort", "autopep8", "yapf", "prettier", "sponge", "sed", "sort", "find"}
FORMATS = {"black", "isort", "ruff", "autopep8", "yapf"}   # python3 -m black is black
IN_PLACE = {"clang-format": r"-i", "gofmt": r"-w", "goimports": r"-w", "shfmt": r"-w|--write", "eslint": r"--fix", "rustfmt": r"(?!--check)", "autoflake": r"-i|--in-place|-\w*i\w*", "pyupgrade": "", "dos2unix": "", "unix2dos": ""}   # and the option with which it writes the files it is given
OUTPUT = re.compile(r"-o|--out(?:put|file|dir|put[-_]?(?:file|dir|directory|path)|[-_](?:file|dir|path))?")   # the next word, or the value after =, is a file the program writes
NO_OUTPUT = {"set", "shopt", "ps", "ssh", "scp", "sftp", "pytest", "py.test", "column", "lsof", "mount", "pgrep", "nm", "make"}   # there -o is something else
# the calls by which code names a file it writes; in Python only of a module (s.replace is a string's)
FILE_CALLS = {"remove", "unlink", "rmdir", "removedirs", "rmtree", "rename", "renames", "replace", "copy", "copy2", "copyfile", "copytree", "move", "link", "symlink", "truncate", "chmod", "chown", "utime",
              "mkdir", "makedirs", "mkfifo", "mknod", "savefig", "save", "savetxt", "savez", "imsave", "imwrite", "make_archive", "unpack_archive", "urlretrieve"}
OTHER_CALLS = re.compile(r"\b(?:open|sysopen|touch|unlink|delete|remove|rename|truncate|mkdir\w*|mkpath|rmtree|rmdir\w*|symlink\w*|link\w*|chmod\w*|chown\w*|cp\w*|mv|rm\w*|copy\w*|move\w*|new|write|binwrite|writeFile\w*|appendFile\w*|outputFile\w*|createWriteStream|unlinkSync|renameSync|file_put_contents|file\.\w+|sink)\b[ \t]*\(?([^;\n]*)", re.I)
RUNS_CODE = re.compile(r"system|subprocess|popen|spawn|exec|getoutput|\bpty\b|\bsh\b|`|\bqx|%x|\bopen\b[^;\n]*\|", re.I)
GIT_CHANGES = {"mv", "rm", "apply", "checkout", "switch", "restore", "init", "clone", "format-patch", "archive", "bundle", "worktree"}


def code_files(text, py=True):
    """For HELD: whether code may write a file at all, whether it does so by a call that names one (or its words may), and the
    names it gives such calls, a bare one too (open('conftest', 'w')). In Python (py) a > that compares is no way to write, nor is
    a list's append or a replace(a, b) of what a call gives."""
    tree = parsed(text) if py else None
    if tree is None:
        found = [a for m in OTHER_CALLS.finditer(text) for a in [m.group(1)]]
        return bool(WRITES.search(text) or found), bool(found), [x.lstrip("+<> ") for a in found for x in re.findall(r"""['"]([^'"\n]+)['"]""", a)[:2] + [w for q in re.findall(r"(?:\bqq?|%[qQwW]?)\s*[^\w\s]([^)\]}>]*)", a) for w in q.split()] if x.strip("+<>") and not re.fullmatch(r"[+<>]*(?:[rwax]b?\+?)?(?::[\w:-]+)?", x)]
    nodes = list(ast.walk(tree))
    mods = {(a.asname or a.name).split(".")[0] for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    held = collections.defaultdict(list)   # the strings a name may stand for
    strings = lambda e: [x.value if isinstance(x.value, str) else x.value.decode("latin-1") for x in ast.walk(e) if isinstance(x, ast.Constant) and isinstance(x.value, (str, bytes))]  # noqa: E731
    for n in nodes:
        for t, v in [(t, n.value) for t in n.targets] if isinstance(n, ast.Assign) else [(n.target, n.iter if isinstance(n, ast.For) else n.value)] if isinstance(n, (ast.AnnAssign, ast.NamedExpr, ast.For)) else []:
            for x in ast.walk(t):
                if isinstance(x, ast.Name) and v is not None:
                    held[x.id] += strings(v)
    names, writes = [], False
    for c in (n for n in nodes if isinstance(n, ast.Call)):
        f, given = c.func, list(c.args) + [k.value for k in c.keywords]
        name, on = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else "", isinstance(f, ast.Name) or isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in mods
        if name in ("exec", "eval", "compile"):   # code in a string
            inner = [code_files(x) for x in strings(c) if x != text]
            writes, names = writes or any(i[1] for i in inner), names + [x for i in inner for x in i[2]]
            continue
        if name in ("open", "fdopen") or re.search("open|File|memmap|Store", name):   # h5py.File(p, 'w')
            mode = [k.value for k in c.keywords if k.arg in ("mode", "flags")] + c.args[1 if on else 0:][:1]
            if not any(isinstance(a, ast.Starred) for a in c.args) and not any(k.arg is None for k in c.keywords) and all(isinstance(m, ast.Constant) and not set(str(m.value)) & set("wax+") for m in mode):
                continue
            given = [k.value for k in c.keywords if k.arg in ("file", "path", None)] + (c.args if any(isinstance(a, ast.Starred) for a in c.args) else c.args[:1])
        elif not (name in FILE_CALLS and (on or name.startswith(("save", "im"))) or name in ("write_text", "write_bytes", "touch", "to_csv", "to_json", "to_pickle", "to_parquet", "extractall", "hardlink_to", "symlink_to", "unlink", "rmdir", "mkdir", "rename")
                  or name in ("replace", "copy", "copy_into", "move", "move_into") and len(given) == 1):
            continue
        elif name in ("write_text", "write_bytes"):   # the file is what it is called on; Path.write_text(p, 'x') names it first
            given = c.args[:1] if on else []
        writes = True
        given += [f.value] if isinstance(f, ast.Attribute) else []   # Path('x').write_text(...), and by a name: p.write_text(...)
        names += [x for a in given for x in strings(a) + [y for e in ast.walk(a) if isinstance(e, ast.Name) for y in held[e.id]]]
    harmless = {id(c.func) for c in nodes if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and (c.func.attr == "append" or c.func.attr == "replace" and len(c.args) == 2 and isinstance(c.func.value, (ast.Call, ast.Constant)))}
    said = " ".join("" if id(n) in harmless else n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else n.name if isinstance(n, ast.alias) else n.module or "" if isinstance(n, ast.ImportFrom) else str(n.value)
                    for n in nodes if isinstance(n, (ast.Name, ast.Attribute, ast.alias, ast.ImportFrom, ast.Constant)))
    return writes or bool(WRITES.search(said) or "fileinput" in said), writes, [x for x in names if not re.fullmatch(r"[rbtwax+]{1,3}|\s*", x)]


def checks_only(args):
    """Whether a formatter is told to look and change nothing: --check or --diff as an option of its own, not after -- nor where
    the option before it may take it as its value."""
    ends = args.index("--") if "--" in args else len(args)
    return any(a in ("--check", "--check-only", "--diff") and (k == 0 or args[k - 1][:1] != "-" or args[k - 1] in ("--check", "--check-only", "--diff", "-q", "-v", "--quiet", "--verbose")) for k, a in enumerate(args[:ends]))


def tar_file(prog, args):
    """The words among which the archive is that tar makes or adds to, or [] where it makes none: the value of f, where the
    letters of a first word without - take theirs in turn from the words after it (tar cfC x.tar dir)."""
    if prog not in ("tar", "bsdtar", "gtar"):
        return []
    takes = "bCfFgHIKLNsTVX"
    fl = shorts(args, takes, True)
    if not set("cru") & set(fl) and not any(re.match(r"--(?:cr|ap|up|ca|con)", a) for a in args):
        return []
    out = [a.split("=", 1)[1] if "=" in a else "".join(args[k + 1:k + 2]) for k, a in enumerate(args) if a.startswith("--fi")]
    for k, a in enumerate(args):
        if k == 0 and a[:1] != "-":
            out += args[1:1 + sum(ch in takes for ch in a)] if "f" in a else []
        elif a[:1] == "-" and a[:2] != "--":
            n = next((n for n, ch in enumerate(a[1:], 1) if ch in takes), 0)
            out += [a[n + 1:] or "".join(args[k + 1:k + 2])] if n and a[n] == "f" else []
    return [x for x in out if x not in ("-", "")]


def program_refusal(d, root, labrel, app, notes):
    """Why a call is refused because it writes the Lab's own code, its check or a standing instruction, or None. For every
    profile and helper: the app's folder (`app`, from the hook line), unless lab.json says "lab_is_project" and the app
    is this project; <Lab>/lab, <Lab>/tools/ and <Lab>/state/lab_home, which choose which copy of the app runs;
    <Lab>/state/log, the log of the runs, which the running Lab alone writes; the
    folder of the copy of this guard that runs, the folder of the notes of the runs, and the project's .venv. The editing tools are read as
    in standing_refusal, which keeps them off the standing instructions; a shell line is read by line_writes, for
    those and for the standing instructions alike (lab_is_project lifts neither these nor the check's folders)."""
    name, inp = d.get("tool_name"), d.get("tool_input")
    inp = inp if isinstance(inp, dict) else {}
    code = [os.path.join(root, labrel, p) for p in ("lab", "tools", os.path.join("state", "lab_home"), os.path.join("state", "log"))]
    if app and not (same(app, root) and json.load(open(os.path.join(root, labrel, "lab.json"), encoding="utf-8")).get("lab_is_project") is True):
        code.append(app)
    code.append(os.path.join(root, ".venv", "bin"))   # the shells of the runs may find its programs first by a bare name
    mine = os.path.abspath(__file__)   # the copy guard_install made lives in a folder of its own; app/guard.py itself is the app's code
    guard_root = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "research-lab")
    own = [mine if os.path.basename(mine) == "guard.py" else os.path.dirname(mine), os.path.join(guard_root, "labmcp")] + ([os.path.dirname(os.path.abspath(notes))] if notes else [])
    if name in WRITE:
        for path, full in targets(d, root):
            if any(may_be(full, g) for g in code + own + [os.path.join(root, ".venv")]):   # all of it: a start command runs its Python outside any sandbox
                return f"{path} is the Lab's own code or its check, names which copy of it runs, is the log of the runs, or lies in the project's .venv"
    if name == "Bash":
        standing = [os.path.join(labrel, p) for p in STANDING] + list(STANDING_ROOT)
        names = [os.path.join(labrel, "lab"), os.path.join(labrel, "tools"), os.path.join(labrel, "state", "lab_home"), os.path.join(labrel, "state", "log")] + standing \
            + [x for g in own + [mine] + ([app] if app in code else []) for x in (g, os.path.realpath(g))]
        guarded = code + own + [os.path.join(root, p) for p in standing] + [mine] + list(STANDING_HOME)
        cmd = str(inp.get("command") or "")
        if syntax_checks_only(cmd) and not any(venv_program(p.split()[0], root) is not None for p in re.split(r"&&|\|\||;|\n", cmd) if p.split()):   # unless a shell of the line is the venv's
            return None
        CALL[0], PYPATH[:] = cmd, []
        reads = lambda: WRITTEN.clear() or line_writes(cmd, str(d.get("cwd") or root), guarded, names, os.path.join(root, labrel, "tools"), root)  # noqa: E731
        why = reads() or (PYPATH or None) and reads()   # once more where the line sets PYTHONPATH: a function may run before the words that set it are read
        return why and why + SPARED_HINT * (not SPARED[0])
    return None


@functools.lru_cache(maxsize=1)
def folders(top):
    """Every folder of the project and of the folders its links lead to; None where those hold too many to look at."""
    out, links, seen, far = [], [top], [], 0
    while links:
        start = links.pop()
        real = os.path.realpath(start)
        out.append(start)
        if any(real == s or inside(real, s) for s in seen):   # walked already, also where links make a loop
            continue
        for up, ds, _ in os.walk(start):
            out.append(up)
            links += [os.path.join(up, n) for n in ds if os.path.islink(os.path.join(up, n))]
            far += bool(seen)
            if far > 5000:   # ponytail: a link to a data set or a home would take longer than the check has
                return None
        seen.append(real)
    return out


def line_writes(raw, cwd, guarded, names, tools, root, depth=0, filled=False, parts=(), read=False):
    """Why a shell line may write one of the guarded paths, or None. Only by its words: a redirection to a path that names
    one, or such a path given to a program that may write (sed -i, tee, cp, an interpreter's code, git apply among them;
    a program's name is read in any letter case, as words_refusal reads it). A word names one by its text, or as a path:
    `~` expanded, a relative one read from the working directory of the call or of a `cd` before it on the line, links
    followed; also the value after `=`, the tail of a short option (-tDIR), a variable the line sets plainly
    (expansions, as the .git rule reads it), and a wildcard by what it matches now and by what it could match. A `cd` to
    a plain path is followed whether the folder is there or not (one that is not there is read from the old folder too,
    since a failed cd leaves the line there); after a `cd` that cannot be read (a variable, a substitution, `cd -`) a
    relative word is read from the project and from each folder of it above a guarded path (a script to run also from the folders the line's cd and pushd name), and so is a folder above a
    guarded path given to mv, rm, rmdir or ln. The words of echo and printf, and a here-document (heredocs), are text
    unless the line pipes them into a program that takes names from its input; the sources of cp are read, not written.
    A script that a shell or an interpreter runs, or one run by its path, is read when it exists (after such a cd, from
    each of those folders; python3 -m NAME as the files module_files names; a relative literal of it also from the script's own folder, unless it is a shell script or from_cwd says that it can only be read from the run's), and code given to an interpreter (-c, -e, a pipe, a here-document) is refused when it names
    a guarded path, also as a relative literal, and holds a way to write (an open for writing, a delete, a rename, a
    copy, a program it runs), read from the folder it runs in and from that of the call; a run of the Lab itself in
    command position (lab/lab, python3 <tools>/x.py) is no part of that code where the line reads plainly (names and
    guarded begin as program_refusal builds them). Running one of the Lab's tools (after a cd that cannot be read, only where twin finds no other file by its path) writes nothing here: the script is not
    a path it may write, also after NAME=value words, a wrapper (`env`, `timeout`, `uv run`; the program after it is
    found by wrapped) and the interpreter's flags, and what such a tool is handed in a sentence (a brief, a note, a
    question) or as commit.py's --include is not read as a path; nor is the
    launcher (lab/lab) behind one wrapper of RUNS_FIRST that begins the line. A program that builds a path at run time
    gets past this."""
    if depth > 6:
        return "it nests commands too deeply to be read"
    ways = [raw] if filled or read else hashes(raw)
    if ways != [raw]:
        return HASHES if ways is None else next((why for t in ways for why in [line_writes(t, cwd, guarded, names, tools, root, depth, read=True)] if why), None)
    if not filled:   # the line as it stands, then with the variables it sets plainly put in (one set through another by reading again)
        first, words = expansions(raw)
        if words is None:
            return "the line sets variables to more values than the check can follow (20000 fillings of its words)"
        texts = [raw] + first + [braced(raw)] * (braced(raw) != raw)   # and with each brace list spread into its words
        for t in texts[:50]:   # ponytail: at most 100 readings of one line; where a value was left out, the words that hold a variable are read on their own (parts)
            texts += [e for e in expansions(t)[0] if e not in texts][:max(0, 100 - len(texts))]
        return next((why for k, t in enumerate(texts) for why in [line_writes(t, cwd, guarded, names, tools, root, depth, True, () if k else words)] if why), None)
    fold = lambda p: unicodedata.normalize("NFC", p).casefold()  # noqa: E731
    named = re.compile("|".join(r"(?<![\w.-])" + re.escape(fold(n)) + r"(?![\w.-])" for n in names))
    real = [(fold(x), fold(x).split(os.sep)) for g in guarded for x in (os.path.normpath(g), os.path.realpath(g))]
    reals, within = {g for g, _ in real}, tuple(g + os.sep for g, _ in real)
    ids = {(st.st_dev, st.st_ino) for g in guarded if os.path.exists(g) for st in [os.stat(g)]}
    top = os.path.realpath(root)
    vbin = {fold(x) for x in (os.path.join(root, ".venv", "bin"), os.path.realpath(os.path.join(root, ".venv", "bin")))}
    venv = tuple(v + os.sep for v in venvs(root))   # what lies in the project's .venv; its own name is for whole_venv
    bases = {top}   # where a cd the check cannot read may have gone, as far as a relative word could then name a guarded path
    for g in guarded:
        up = os.path.dirname(os.path.realpath(g))
        while up.startswith(top + os.sep):
            bases.add(up); up = os.path.dirname(up)
        up = os.path.dirname(os.path.realpath(g))   # its own folder also outside the project (~/.ssh, before config is made), unless that is guarded as a whole
        bases |= set() if any(fold(up) == x or fold(up).startswith(x + os.sep) for x, _ in real) else {up}

    def hit(full, in_=venv):   # may_be(full, g) for every guarded g at once: one realpath and one stat for each folder above, where a long line has thousands of words
        if full is None:   # after a cd the check cannot follow: uses() reads a relative word from every folder in bases
            return False
        rp, ns = os.path.realpath(full), named_as(full)
        if any(site_hook(x, root) or nested_claude(x, root) for x in [full, rp] + ns):
            return True
        # also as written and by each name a link on the way stands at (named_as): a link there that leads out is replaced or written through, which changes what that name runs
        if any(f in reals or f.startswith(within + in_) for f in [fold(rp), fold(os.path.normpath(full))] + [fold(n) for n in ns]):
            return True
        for up in [rp] + [os.path.dirname(n) for n in ns]:
            while True:   # the path or a folder above it that the file system calls the same as a guarded one (a volume that ignores letter case)
                try:
                    st = os.stat(up)
                    if (st.st_dev, st.st_ino) in ids:
                        return True
                except OSError:
                    pass
                if os.path.dirname(up) == up:
                    break
                up = os.path.dirname(up)
        return False

    # a folder of bases that is guarded as a whole (.claude) for the files named in it: any new name is in it, so after a cd the check cannot follow only those files count
    closed = {b: deep for b in bases if fold(b) in reals for deep in [[x for x in real if x[0].startswith(fold(b) + os.sep)]]}

    def could(pattern, among=real):   # a pattern that could match a guarded path or a file inside one; ** may stand for any number of folders
        pat = fold(pattern)
        cut, parts = pat[:pat.rfind(os.sep, 0, min(pat.find(c) for c in "*?[" if c in pat)) + 1], pat.split(os.sep)   # the folder before the first wildcard
        return any((g + os.sep).startswith(cut) and len(parts) >= len(gp) and ("**" in parts[:len(gp)] or all(fnmatch.fnmatchcase(y, x) for x, y in zip(parts, gp)))
                   for g, gp in among)

    def inner(b, at):   # the prefixes of the .venv for a word read from b: none where b is only a guess after a cd the check cannot follow and lies in it, as any new name would be in it
        return () if at is None and (fold(b) + os.sep).startswith(venv) else venv

    def stray(w, at, path=False):   # for HELD: a word that names a place outside those folders, by its text or through a link; path: a file the command writes by this word
        for p in {w, w.split("=", 1)[-1]} | ({w[i:] for i in range(2, len(w))} if w[:1] == "-" and w[1:2] != "-" else set()):
            if not p or p[:1] == "-" or p.startswith(("/dev/null", "/dev/std", "/dev/fd/", "/dev/tty", "$TMPDIR/", "${TMPDIR}/")) and ".." not in p:
                continue
            if set("$`\0") & set(p) or at is None and p[:1] not in ("/", "~"):   # a place the check cannot tell
                if path or os.sep in p:
                    return True
                continue
            for b in {at or "/", was or at or "/"}:
                full = os.path.join(b, os.path.expanduser(p))
                if not (path or os.sep in p or os.path.lexists(full)):
                    continue
                for x in {os.path.realpath(full), os.path.realpath(os.path.normpath(full))}:
                    if any(same(x, h) or inside(x, h) for h in HELD):
                        if shared_file(x):
                            return True
                    elif (same(x, top) or inside(x, top) or path and not any(inside(x, t) for t in ("/tmp", "/var/tmp", os.environ.get("TMPDIR") or "/tmp"))):
                        return True
        return False

    def strays(prog, args, at, piped):   # for HELD: a command that changes a file outside those folders
        prog = prog.partition("@")[0]   # uvx ruff@latest
        if any(stray(x, at, True) for x in outputs(prog, args, at) + tar_file(prog, args)):
            return True
        if prog in IN_PLACE and (not IN_PLACE[prog] or any(re.fullmatch(IN_PLACE[prog] + ".*" * (prog == "rustfmt"), a) for a in args)):
            return piped or any(stray(a, at) for a in args if a[:1] != "-")
        if prog in ("black", "isort") and checks_only(args):
            return False
        git = next((a for a in args if a in GIT_CHANGES), None) if prog == "git" else None
        if prog in ("awk", "gawk", "mawk", "nawk"):   # print > "FILE", -i inplace, > f with f=FILE, system("...")
            return "inplace" in " ".join(args) or any(">" in a or "|" in a for a in args) and any(stray(a.split("=", 1)[1], at) for a in args if ASSIGN.fullmatch(re.sub("^-v", "", a))) or any("system" in a and code_strays(a, at, (), False) for a in args) or any(stray(x, at, True) for a in args if ">" in a or "|" in a for x in re.findall(r'"([^"\s]+)"', a))
        if prog == "rg" and not reads_only(prog, args, at):   # --pre / --pre-glob / --hostname-bin runs a program
            return True
        if prog == "mktemp":   # plain mktemp / mktemp -d writes in $TMPDIR; -p DIR or a template path outside $TMPDIR/HELD is refused
            j, has_t = 0, any(re.fullmatch(r"-[A-Za-z]*t[A-Za-z]*", a) for a in args)
            in_dir = lambda d: stray(os.path.join(d, "tmp"), at, True)  # noqa: E731
            while j < len(args):
                a, j = args[j], j + 1
                if a == "--":
                    return any(stray(x, at, True) for x in args[j:])
                if a in ("-p", "--tmpdir"):
                    if j < len(args) and in_dir(args[j]):
                        return True
                    j += 1
                elif a.startswith("--tmpdir="):
                    if in_dir(a.split("=", 1)[1]):
                        return True
                elif re.fullmatch(r"-[A-Za-z]*p.+", a):
                    if in_dir(a[a.index("p") + 1:]):
                        return True
                elif a == "--suffix":
                    j += 1
                elif a[:1] != "-" and not has_t and stray(a, at, True):
                    return True
            return False
        if not (prog in CHANGES or git or unpacks(prog, args) is not None or prog == "ruff" and ("format" in args and not checks_only(args) or "check" in args and any(re.match(r"--(?:fix|unsafe-fixes|add-noqa|config)", a) for a in args))) or reads_only(prog, args, at):
            return False
        if piped or git and git not in ("mv", "rm", "archive", "format-patch"):   # xargs rm; a checkout or a patch may write any file
            return True
        if prog == "sed":   # its script is no file; without -i it is a w or an e
            return not any(re.match(r"-[A-Za-z]*i|--in", a) for a in args) or any(os.path.lexists(os.path.join(at or "/", a)) and stray(a, at) for a in args) or at is None
        if prog == "uniq":   # it writes its second name
            return stray(args[-1], at, True)
        words_ = [a for a in args if a[:1] != "-" and a != git and not re.match(r"[a-z]+://", a)]
        if prog in ("curl", "wget", "split", "csplit", "git", "black", "isort", "ruff", "patch") and (prog != "curl" or any(re.match(r"-[A-Za-z]*[OJ]|--remote-", a) for a in args)) and stray(".", at, True) or not words_ and prog == "find" and stray(".", at, True):
            return True
        return any(stray(a, at, a[:1] != "-" and prog not in ("find", "curl", "wget", "sort")) for a in args if "://" not in a and a != git)

    def outputs(prog, args, at):   # for HELD: the values of -o, --output and the like, wherever the program takes one
        if prog in NO_OUTPUT or prog not in ("sort", "less") and reads_only(prog, args, at):
            return []
        short = prog != "git" or bool({"archive", "format-patch"} & set(args))   # git grep -o, git ls-files -o
        out = [args[k + 1] for k, a in enumerate(args[:-1]) if OUTPUT.fullmatch(a) and (short or a != "-o")] + [a.split("=", 1)[1] for a in args if "=" in a and OUTPUT.fullmatch(a.split("=", 1)[0]) and a[:3] != "-o="]
        return [x for x in out if x[:1] != "-"] + [a[2:] for a in args if re.fullmatch(COMPILERS + "|ld|go", prog) and re.match(r"-o.", a)]

    def code_strays(text, at, words=(), py=True):   # for HELD: code that may write and names a place outside those folders, itself, to a shell or among the words it is given
        may, calls, names_ = code_files(text, py)
        if not may:
            return False
        if any(stray(x, at, bool(re.search(r"\.\w+$", x))) for x in re.findall(r"""['"]([^'"\s]+)['"]""", text) if re.search(r"\w", x)) or any(stray(x, at, True) for x in names_):
            return True
        runs = bool(RUNS_CODE.search(text))
        if (calls or runs) and any(stray(x, at) for x in words):
            return True
        listed = r"""(?:'[^'\n]*'|"[^"\n]*")"""   # ['rm', 'x'] and ('rm', ['x']) as the line rm x
        lines = [m.group(m.lastindex) for m in QUOTES.finditer(text) if m.lastindex] + [shlex.join(x[1:-1] for x in re.findall(listed, m.group(0))) for m in re.finditer(listed + r"(?:\s*,\s*[\[(]?\s*" + listed + ")+", text)] if runs else []
        return any(re.search(r"\s", x) and line_writes(x, at, guarded, names, tools, root, depth + 1) for x in lines)

    def held_strays(prog, args, at, piped, code, cw, module, script):   # for HELD: what a command, the code it is given or the formatter it runs as a module changes elsewhere
        if module and module in FORMATS | {"autoflake", "pyupgrade"}:
            return strays(module, args[(script or 0) + 1:], at, piped)
        if prog in ("run", "tool", "uv", "pipx", "pdm", "hatch"):   # uv run --with x black: the program is one of the words
            return any(strays(os.path.basename(w).lower(), args[j + 1:], at, piped) for j, w in enumerate(args) if w[:1] != "-")
        if interp(prog):   # after its script or code, whose words these are
            k = cw if script is None else script
            return any(stray(x, at, True) for x in ([] if k is None or module or code and prog in SHELLS else outputs(prog, args[k + 1:], at))) \
                or bool(code) and prog not in SHELLS and (code_strays(code, at, args[(cw or 0) + 1:], snake(prog)) or prog in ("perl", "ruby") and any(re.match(r"-[a-zA-Z]*i", a) and any(stray(x, at) for x in args[(cw or 0) + 1:]) for a in args)) or unpacks(prog, args) is not None and strays(prog, args, at, piped)
        return strays(prog, args, at, piped)

    def in_venv(w, at):   # the .venv itself, or a path in it, also through a link
        return "\0" not in w and any((fold(y) + os.sep).startswith(inner(b, at)) for b in ([at] + ([was] if was else []) if at is not None else bases) for f in [os.path.join(b, os.path.expanduser(w))]
                   for x in [f] + (globbing.glob(f) if set("*?[") & set(w) else []) for y in (os.path.normpath(x), os.path.realpath(x)))

    def whole_venv(w, at):   # a word that names the .venv itself: anywhere in its text and in any folder, as named does (git clone h:o/.venv makes it here, awk runs a line in its code), or a link to it
        if VENV_NAME.search(fold(w)):
            return True
        for p in {w, w.split("=", 1)[-1], w.rsplit("=", 1)[-1], *([w[i:] for i in range(2, len(w)) if w[1:i].isalpha()] if w[:1] == "-" and w[1:2] != "-" else [])}:
            if not p or "\0" in p:
                continue
            name = fold(os.path.basename(os.path.normpath(p)))
            if name[:1] == "." and set("*?[") & set(name) and fnmatch.fnmatchcase(".venv", name):
                return True
            for b in [x for x in (at, was) if x] if at is not None else bases:
                full = os.path.join(b, os.path.expanduser(p))
                if any(fold(os.path.realpath(x)) + os.sep in venv for x in ([full] if os.path.lexists(full) else globbing.glob(full) if set("*?[") & set(p) else [])):
                    return True
        return False

    def keeps(prog, args, at):   # None where a command may make a folder by a name it is given; else whether it may print that name, for another program to take
        if prog in ("jq", "tr", "egrep", "fgrep") or prog in ("awk", "gawk", "mawk", "nawk") and awk_reads(args) or prog == "git" and args[:1] == ["grep"]:   # git_verb refuses its -O
            return True
        if prog == "chmod":
            return any(re.match("-[A-Za-z]*[vc]|--[vc]", a) for a in args)
        if prog == "git" and args[:1] == ["rm"] and "--cached" in args or prog == "gh" and args[:1] in (["issue"], ["pr"]) and args[1:2] and args[1] in ("comment", "create", "edit", "close", "reopen"):   # what gh is given is a message
            return False
        if prog in ("tar", "bsdtar") and unpacks(prog, args) is None and "TAR_OPTIONS" not in raw + CALL[0] and not any(whole_venv(w, at) for w in tar_file(prog, args)):   # it reads what it packs
            fl, long_ = shorts(args, "bCfFgHIKLNsTVX", True), [a for a in args if a[:2] == "--"]
            if ("c" in fl or "--create" in args) and set(fl) <= set("cvzjJahpfC") and all(re.fullmatch(r"--(?:create|verbose|gzip|bzip2|xz|zstd|dereference|(?:file|directory|exclude)(?:=.*)?)", a, re.S) for a in long_):
                return "v" in fl or "--verbose" in args
        return None

    def sent(at):   # whether what a command of the line prints may reach a program that does more than read: past a pipe, through a file, in a substitution, or around the text read here
        calm = lambda s: s[0] in ("echo", "printf", "true", "cd") or reads_only(s[0], s[1:], at) or keeps(s[0], s[1:], at) is not None  # noqa: E731
        return bool(depth or re.search(r"[$<>=]\(|`", raw)) or any(x in ("|", "|&") or REDIR.match(x) for x in toks) and not all(calm(s) for s in segments(toks) if s)

    def venv_target(prog, s, args, words_, uv, module, at):
        """Whether a command is given the .venv itself among words_, so that it may put another folder in its place. Not where it makes
        or removes the whole of it, or is told to leave it out. uv: the words after uv, where it runs the command."""
        while uv and (UV_PLAIN.fullmatch(uv[0]) or re.match("--[^=]+=", uv[0])):   # not past an option whose value may be the next word (--project venv)
            uv = uv[1:]
        verb, own = uv[0] if uv else "", "/" not in s[0] or s[0].startswith(("/bin/", "/usr/", "/opt/homebrew/bin/")) or in_venv(s[0], at)   # own: not a script of the project by such a name
        if REDEFINED.search(raw) or REDEFINED.search(CALL[0]):
            pass
        elif own and not alt and not any(os.path.basename(w).lower() in WRAPPERS and w not in CALM for w in whole[:len(whole) - len(args)]) and keeps(prog, args, at) is not None and not (keeps(prog, args, at) and sent(at)):
            return False
        elif own and prog in ("rm", "rmdir", "virtualenv") or module in ("venv", "virtualenv") or verb == "venv":
            return False
        spares = lambda k: k and (words_[k - 1] in SPARES and prog not in ("git", "hg", "svn", "jj", "gh", "cmake") or words_[k - 1] == {"zip": "-x", "fd": "-E", "tree": "-I"}.get(prog) or uv and words_[k - 1] in ("-p", "--python")
                               or prog == "find" and re.fullmatch(r"-i?(?:path|name|wholename)", words_[k - 1]))  # noqa: E731
        return any(whole_venv(w, at) and not spares(k) for k, w in enumerate(words_) if not re.match(r"--[\w-]*(?:exclude|ignore|skip|omit)[\w-]*=", w))

    unknown = set()   # a builtin filled these names from input or a format the guard cannot read

    def uses(w, at, here, path=False, sets=False, printed=False):
        """Does this word name a guarded path? A bare word is read as a path only where a file of that name exists, so
        that `git status` is not a file named status. sets: a NAME=value the shell sets, which may lead into the .venv (LD_LIBRARY_PATH)."""
        if named.search(fold(w)) or unknown and not printed and "$" in w and ("*" in unknown or unknown.intersection(re.findall(r"\$\{?!?([A-Za-z_]\w*)", w))):
            return True
        tails = [w[i:] for i in range(2, len(w)) if w[1:i].isalpha()] if w[:1] == "-" and w[1:2] != "-" else []
        for p in {w, w.split("=", 1)[-1], *tails}:
            if not p or "\0" in p:
                continue
            # after a cd the check cannot follow, a relative path is read from each folder where it could name a guarded one
            for at_ in ([at] + ([was] if was else []) if at is not None else ["/"] if p.startswith(("/", "~")) else bases):
                full, in_ = os.path.normpath(os.path.join(at_, os.path.expanduser(p))), () if sets else inner(at_, at)
                if HAND_ENV and full.startswith(HAND_ENV["TMPDIR"] + os.sep) and not inside(full, HAND_ENV["TMPDIR"]):
                    return True
                if at is None and at_ in closed and fold(full).startswith(fold(at_) + os.sep):
                    to = os.path.realpath(full) if begins(p, at_) else full   # a link in it may lead out
                    if any((fold(x) + os.sep).startswith(g + os.sep) for x in (full, to) for g, _ in closed[at_]) or set("*?[") & set(full) and could(full, closed[at_]) or not fold(to).startswith(fold(at_) + os.sep) and hit(to, in_):
                        return True
                    continue
                asis = os.path.join(at_, os.path.expanduser(p)) if ".." in p.split(os.sep) else None   # a .. after a link leaves the folder the link leads to
                if asis and any(hit(x, in_) for x in [asis] + globbing.glob(asis)):
                    return True
                if set("*?[") & set(full):   # what it matches now, and what it could match once a file of that name is made
                    cut = full[:full.rfind(os.sep, 0, min(full.find(c) for c in "*?[" if c in full)) + 1]
                    if could(full) or could(os.path.realpath(cut) + os.sep + full[len(cut):]) or site_hook(full, root) or nested_claude(full, root) or in_ and fold(full).startswith(in_) or any(hit(m, in_) for m in globbing.glob(full)):
                        return True
                    continue
                f = fold(full)   # by its name, also before it is made (cd ~/.ssh && tee config, mkdir -p .venv/bin && tee .venv/bin/x); a bare word inside a guarded folder only when it is there
                if f in reals or (os.sep in p or p.startswith("~")) and f.startswith(within + in_) or site_hook(full, root):
                    return True
                if not (path or here or begins(p, at_)):   # nothing of it is there, so it is no file of a folder that is: one look for each word of a long line
                    continue
                if (path or os.sep in p or p.startswith("~") or os.path.lexists(full)) and hit(full, in_):
                    return True
        return False

    @functools.lru_cache(maxsize=None)   # a line that writes and runs many scripts asks of each for each run
    def code_names(text, at, here, shell=False, cut=False, skip=(), loose=(ast.In, ast.NotIn)):   # not where a shell reads the text: making or removing the whole .venv passes there, and line_writes reads what else it does to it
        # the whole line is no Python, though a here-document in it may be: each is read on its own
        parts_ = [head_] + docs if text in (raw, code_) and docs and whole_docs else [text]
        if not shell and folded(text) and code_names(folded(text), at, here, shell, cut, skip, loose):
            return True
        return (names_in(text, at, here, shell, cut, skip)
                or not shell and writes(text) and (
                    any(names_venv(x, loose) for x in parts_)
                    or any(in_venv(lit, at) for lit in re.findall(r"""['"]([^'"\s]+)['"]""", text) if ".venv" not in fold(lit))
                    or holds_dot(at) and any(dot_walk_or_move(x) for x in parts_)))

    def names_in(text, at, here, shell, cut, skip):   # code an interpreter runs: a guarded path in its text, or a literal that is one from here, in code that may write
        # with a run of the Lab cut out of it (cut), also a literal naming a folder that holds a guarded path: the code may move there (os.chdir('lab')) and write by a bare name; names_venv says of the .venv
        return (shell or writes(text)) and (named.search(fold(text)) or cut and bool(re.search(r"argv|argparse", text)) and any(holds(w, at) for w in handed_()) or any((uses(lit, at, here) and not (not shell and lit == "." and lit in idle_(text, at, here))) or cut and (shell or ".venv" not in fold(lit) and lit not in idle_(text, at, here)) and holds(lit, at) for lit in re.findall(r"""['"]([^'"\s]+)['"]""", text) if lit not in skip))

    def writes(text):   # the line's own words as a shell reads them; a here-document, and a quoted word read on its own, is code of any language, where a shell may run 2>&1 in `...`
        return bool(any(WRITES.search(x) for x in [NO_FILE.sub("", head_)] + docs) if text in (raw, code_) and whole_docs else WRITES.search(text))

    @functools.lru_cache(maxsize=None)
    def handed_():   # the words the line hands an interpreter, which its code may join to a path ('/'.join(sys.argv[1:]))
        return [w for s in segments(tokens(head_)) if runs for k in [next((k for k, w in enumerate(s) if interp(w)), len(s))] for w in s[k + 1:]]

    @functools.lru_cache(maxsize=None)
    def idle_(text, at, here):   # the strings that lead nowhere at every place they stand at, in the here-documents that are Python
        parts_ = docs if text in (raw, code_) and docs else [text]
        good = sum((idle(x, "$" in raw and not runs, lambda path: not (uses(path, at, here) or holds(path, at))) for x in parts_), collections.Counter())   # loose: a line that runs none of the Lab's tools and whose script lies in $TMPDIR
        return {lit for lit, k in collections.Counter(re.findall(r"""['"]([^'"\s]+)['"]""", text)).items() if good[lit] == k}

    @functools.lru_cache(maxsize=None)
    def holds_dot(at):
        return any(g == r or g.startswith(r + os.sep) for b in ([at] if at is not None else bases) for r in [fold(os.path.realpath(b)).rstrip(os.sep)] for g, _ in real)

    @functools.lru_cache(maxsize=None)
    def holds(lit, at):   # a folder that holds a guarded path
        return any(g.startswith(f) for b in ([at] if at is not None else bases) for f in [fold(os.path.realpath(os.path.join(b, os.path.expanduser(lit)))).rstrip(os.sep) + os.sep]
                   if at is None or f != fold(os.path.realpath(at)).rstrip(os.sep) + os.sep for g, _ in real)   # '.' moves nowhere: the code is read from there already

    @functools.lru_cache(maxsize=None)
    def lands(b, w):   # one of the Lab's tools, read from the folder b (a .. after a link leaves the folder the link leads to, as the system reads it)
        return bool(re.fullmatch(r"[\w-]+\.py", os.path.basename(w))) and fold(os.path.realpath(os.path.dirname(os.path.join(b, w)))) == fold(os.path.realpath(tools))

    def script_names(text, at, here, py, skip=()):   # skip: the literals that name no file here (from_cwd)
        # a script file: a figure script that puts the Lab's tools on its import path names them only there
        said = py and (named.search(fold(text)) or any(uses(lit, at, here) for lit in re.findall(r"""['"]([^'"\s]+)['"]""", text) if lit not in skip))
        strings = figure_script(text) if said else None
        if strings is None:
            return code_names(text, at, here, skip=frozenset(skip))
        if strings is False:
            return True
        base = {fold(os.path.basename(g.rstrip(os.sep))) for g in guarded}   # a piece of a guarded path's name: os.path.join(D, "..", "tools", "x.py")
        return any(DOT_GIT.search(" " + t) or named.search(fold(t)) or any(uses(w, at, here) for w in [t] + t.split()) for t in strings) \
            or bool(code_names(text, at, here)) and any(base & set(re.split(r"[/\\\s]+", fold(t))) for t in strings)

    def planted(w):   # a program the shell finds by its bare name in the project's .venv/bin, which the shells of the runs may have first: read as a script run by its path
        text = venv_program(w, root)
        if text is None:
            return None
        if text is False:
            return None if compiled(w, root) else f"{w} is a program in the project's .venv/bin that the check cannot read, and no compiled one under a name of its own: name the program you mean by its path (.venv/bin/{w}, or where it is installed)"
        sh = not text.startswith("#!") or "sh" in text.split("\n", 1)[0]
        if (shell_refusal(text, at or root, depth + 1) or line_writes(text, at, guarded, names, tools, root, depth + 1)) if sh else (code_refusal(text) or script_names(text, at, here, "python" in text.split("\n", 1)[0])):
            return f"the program {w} in the project's .venv/bin is a script that runs a refused step of git, or writes the Lab's own code, its check or a standing instruction"
        return None

    # the code an interpreter reads, without the runs of the Lab itself (lab/lab, python3 <tools>/x.py) in command position;
    # only where the shell's reading of the line is plain: every here-document cut where the shell ends it, no escape, comment or array outside them,
    # every quote outside them closed and seen as the shell sees it (bare: each quoted word blanked, so no run is found inside one),
    # and no $ anywhere (an array or $_ hands the run's words on to the code, also in a quoted body that `.` reads), but for $TMPDIR, which the line does not set,
    # and in a body under a quoted delimiter where the line runs only Python, the Lab and programs that run nothing: no shell reads that $
    ends = []
    left, docs = heredocs(raw, False, at=ends)
    whole_docs = len(re.findall(r"(?<!<)<<(?!<)", left)) == len(docs)
    bare = re.sub(r"'[^']*'|\"[^\"]*\"", lambda q: "\0" * len(q.group(0)), left)
    ours = r"(?:\./)?" + re.escape(names[0]) + "|" + re.escape(guarded[0]) + r"|python3(?:\.\d+)?[ \t]+(?:(?:\./)?" + re.escape(names[1]) + "|" + re.escape(tools) + r")/[\w-]+\.py"
    kept_ = re.sub(r"\$(?:TMPDIR\b|\{TMPDIR\})", "", left)
    try:
        snakes = all(q for *_, q in ends) and "TMPDIR" not in kept_ and all(s[0] in TEXT_LINE or SET_PLAIN.fullmatch(" ".join(s)) or re.fullmatch(PYTHON + "|" + ours, s[0]) for s in segments(tokens(left)))
    except ValueError:
        snakes = False
    plain = whole_docs and "$" not in (kept_ if snakes else raw) and not re.search(r"[\\`#]|=\(", left) and not re.search(r"['\"]", bare) \
        and all(ln == d for d in re.findall(r"<<-?[ \t]*['\"]?([\w.-]+)", raw) for ln in raw.split("\n") if ln.strip(" \t") == d)
    runs = [m.span(1) for m in re.finditer(r"(?:^|[;&|(\n])[ \t]*(" + ours + r")(?=[ \t\n;&|)]|$)", bare)]
    head_ = "".join(left[b:a] for b, a in zip([0] + [e for _, e in runs], [st for st, _ in runs] + [len(left)])) if plain else left
    code_ = "\n".join([head_] + docs) if plain else raw

    # the body of a here-document for a program that is no shell is text, not commands (an interpreter's is read whole below)
    try:   # a quoted delimiter runs nothing only where no program of the line may run the body or a file it wrote
        progs = {s[0] for s in segments(tokens(heredocs(raw, False)[0])) if s}
    except ValueError:
        progs = {"sh"}
    quoted = progs <= {"cat", "tee", "echo", "printf"}
    path = any(p.startswith(("./", "/", "~/")) for p in progs)   # a program run by its path (./cat) may run what it reads
    kept, body = heredocs(raw, runs=lambda ln: path or any(os.path.basename(w).lower() in SHELLS for w in re.split(r"[\s;&|()]+", ln)), quoted=quoted)
    kept = re.sub(r"(\bPYTHONPATH\+?=[^\s;&|()<>`]*)(?:\$\(pwd\)|`pwd`)", r"\1$PWD", kept)   # the usual way to write the folder the line stands in
    try:
        toks = tokens(kept)
    except ValueError:   # bash runs the lines before an open quote
        head = runs_before(kept)
        why = head and line_writes(head, cwd, guarded, names, tools, root, depth + 1)
        inner = bool(re.search(r"\$\([^()]*<<", raw))
        return why or ("the line names the Lab's own code or a standing instruction and cannot be read" + inner * (
            ": a here-document inside $(...) cannot be read; write the text to a file first (cat > /tmp/note.md <<'EOF' ... EOF, as a line of its own), "
            "then hand it over as \"$(cat /tmp/note.md)\", --from or --message-file") if named.search(fold(raw)) else "it has a $'...' text that the check cannot read" if "$'" in raw else None)
    interp = lambda w: os.path.basename(w.lstrip("\\")).lower() in INTERP | SHELLS or bool(re.fullmatch(r"python3(\.\d+)?", os.path.basename(w).lower()))  # noqa: E731
    # text (echo's words, a here-document) is read as names only where a pipe hands it to a program that takes names from its input
    feeds = any(t in ("|", "|&") and k + 1 < len(toks) and (interp(toks[k + 1]) or os.path.basename(toks[k + 1]).lower() in WRAPPERS) for k, t in enumerate(toks)) or any(os.path.basename(t).lower() in ("xargs", "parallel", "read") for t in toks)
    if feeds and body and code_names("\n".join(body), cwd, hit(cwd), True):
        return "a here-document piped to a program that takes names from it names the Lab's own code, its check, or a standing instruction"
    vals, at, was, stack, fed, cur, skip, argued, other = {}, cwd, None, [], set(), [], False, False, False   # other: a program other than Python reads code from standard input; argued: that code from standard input is given a word that names a place elsewhere
    array = "=(" in raw   # a=(.venv) is read below as a program .venv
    takes = any(os.path.basename(t).lower() in ("xargs", "parallel", "read", "mapfile", "readarray") for t in toks)   # names from its input become the words of a command
    if takes and any(whole_venv(w, cwd) for x in body for w in x.split()):
        return "a here-document gives the project's .venv itself to a program that takes names from its input, which may put another folder in its place"
    vals.update(HAND_ENV)
    vals.update(HOME=os.path.expanduser("~"), VIRTUAL_ENV=os.path.join(root, ".venv"), **({"PWD": cwd} if cwd else {}))   # what the shells of the runs have set: $PWD/.venv/bin is a path too
    alt = bool(re.search(r"(?<![\w$-])PATH\+?=", raw)) or renamed(raw) or renamed(CALL[0])   # a PATH the line sets may name another program by the name of one that reads: its words are all read
    sub = lambda w: re.sub(r"\$\{?([A-Za-z_]\w*)\}?", lambda m: vals.get(m.group(1), m.group(0)), w) if vals and "$" in w else w  # noqa: E731  $NAME of an assignment earlier on the line, as the shell has it there
    here = hit(at)   # the call stands in a guarded folder: a new file there has no part that exists yet
    for w in parts:   # a word that holds a variable, filled in on its own: read from here and, since a cd may stand before it, from the project
        try:
            ws = tokens(w)
        except ValueError:
            ws = [w]
        if any(uses(x, a, a is not None and here, sets=bool(ASSIGN.fullmatch(x))) for x in ws for a in (at, None)):
            return "a word of the line, with the variables the line sets put in, names the Lab's own code, its check, a standing instruction, or the files that name which copy of it runs"
    toks.append(";")

    @functools.lru_cache(maxsize=None)
    def written(at):   # what the line, or the call it is part of, may put in a file (put_texts) writes one of these: asked where a shell reads a file that is not there yet or that the line writes anew
        for line in dict.fromkeys((raw, CALL[0])):
            texts, pieces = put_texts(line)
            if any(uses(w, at, here) for w in pieces):
                return True
            for x, a in itertools.product(texts, {cwd, at}):
                if (x, a) not in WRITTEN:   # a text that runs the script it is in is read once
                    WRITTEN.add((x, a))
                    if line_writes(x, a, guarded, names, tools, root, depth + 1):
                        return True
        return False

    def script_word(j):   # the word an interpreter runs, where the interpreter begins its command or follows wrappers and their numbers
        k = j - 1
        if k < 0 or not interp(toks[k]):
            return False
        while k and not (toks[k - 1] in SPLIT or toks[k - 1] and set(toks[k - 1]) <= set(";&|()")):
            k -= 1
            if not (toks[k] in WRAPPERS or re.fullmatch(r"-.*|[\d.]+[smhd]?|[A-Za-z_]\w*=.*", toks[k], re.S)):
                return False
        return True

    def plain_tool(run):   # nothing else on the line names a file as the tool run here (cp p.py /x/tools/work.py), or has Python run other code in its place or beside it
        name = fold(os.path.basename(run))
        return not (alt or feeds or re.search(r"\bPYTHON[A-Z]|\bpython[\d.]*[ \t]*\(|\b(?:function|alias)\s[^\n;]*python", raw)
                    or any(name in fold(x) for x in body) or any(name in fold(w) and not script_word(j) for j, w in enumerate(toks)))
    def twin(run):   # whether a cd the check cannot follow may lead to another file by the path of the tool run here: one that a folder of the project holds, or that a folder put in place on this line may hold
        def places(ws, own):   # own: the words of the tool's command, whose sentences are text
            subs = [w for w in ws if re.search(r"\s", w) and not own]
            try:
                subs = [x for w in subs for x in segments(tokens(w))]
            except ValueError:
                return True
            return any(unpacks(p, ws[j + 1:]) is not None for j, p in enumerate(os.path.basename(w).lower() for w in ws) if p not in ("rm", "rmdir")) \
                or "git" in ws and bool({"clone", "checkout", "switch", "restore", "apply"} & set(ws)) or any(places(x, False) for x in subs)
        all_ = folders(top)
        return all_ is None or any(places(x, run in x) for x in segments(toks)) or any(os.path.isfile(os.path.join(x, run)) and not lands(x, run) for x in all_)
    def shadowed(run, owns):   # whether a module the script imports may be a file beside it (Python looks there first) that is there or that this line may put there: such a one may change the folder
        std = lambda p: any(x.split(".")[0] in sys.stdlib_module_names for x in p.split(os.sep))  # noqa: E731
        x_ = lambda x: [w for k, w in enumerate(x) if not (module and w == "-m" and x[k + 1:k + 2] == [run])]  # noqa: E731  python3 -m NAME as python3 NAME
        runs_ = lambda x: any(w == run and k and interp(x[k - 1]) and all(y in WRAPPERS or re.fullmatch(r"-.*|[\d.]+[smhd]?|[A-Za-z_]\w*=.*", y, re.S) for y in x[:k - 1]) for k, w in enumerate(x))  # noqa: E731
        owns = owns | ({at} if module else set())   # -m: Python looks first in the folder of the run
        return bool(depth or PYPATH or "$" in raw or any(std(t) for t in toks) or not all(x[0] in TEXT_LINE or runs_(x_(x)) for x in segments(toks))
                    or any(std(n) for o in owns for n in (os.listdir(o) if os.path.isdir(o) else ())))
    fed_by = lambda ws, code: [x for b in (sorted(gone | {at} if at is not None else bases | gone)) for x in handed(ws, code, raw, b)]  # noqa: E731
    red, hs, ends_ = None, [], 0   # ends_: the words of the command that are the 2 of 2>&1, a number that stands directly before a redirection
    gone = {cwd} - {None}   # the folders the line's cd and pushd name: a cd that cannot be read (cd -, cd "$(pwd)", popd) may go back to one
    for i, t in enumerate(toks):
        if skip:
            skip = False; continue
        if not (t in SPLIT or (t and set(t) <= set(";&|()"))):   # as segments(): an operator ends a command, a redirection is read with its target
            if REDIR.match(t) or (t and set(t) <= set("<>&")):
                if ">" in t and i + 1 < len(toks) and (uses(sub(toks[i + 1]), at, here, True) or whole_venv(sub(toks[i + 1]), at)):
                    return "the line writes the Lab's own code, its check, a standing instruction, or the files that name which copy of it runs"
                if HELD and ">" in t and i + 1 < len(toks) and not (t[-1] == "&" and re.fullmatch(r"\d+-?|-", toks[i + 1])) and stray(sub(toks[i + 1]), at, True):
                    return "the line writes outside the folders it is held to"
                if t in ("<", "<>", "0<", "0<>") and i + 1 < len(toks):   # a file the command reads as its input: a shell's or an interpreter's code
                    red = sub(toks[i + 1])
                if t in ("<<<", "0<<<") and i + 1 < len(toks):   # a here-string: sftp's commands
                    hs.append(sub(toks[i + 1]))
                ends_ += bool(cur and re.fullmatch(r"\d+|\{\w+\}", cur[-1]) and re.search(r"(?<![^\s;&|()])" + re.escape(cur[-1]) + r"(?:\\\n)*[<>]", raw))
                skip = True
            else:
                cur.append(t)
            continue
        s, cur, src, red, fedin, hs, fds_, ends_ = cur, [], red, None, hs, [], ends_, 0
        pre, led, back = [], False, None   # led: a wrapper leads to mv, rm, rmdir or ln among its words (find -exec rm stays find's, as without the wrapper)
        while s and ASSIGN.fullmatch(s[0]):   # NAME=value before the program, or alone: read as words, and a later $NAME is its value
            name, val = s[0].split("=", 1)
            pre.append(sub(s[0])); vals[name.rstrip("+")] = (vals.get(name[:-1], "") if name[-1:] == "+" else "") + sub(val); s = s[1:]
        s = [sub(w) for w in s]
        python_path(pre + s)
        for p, b in [(p, b) for v in PYPATH for p in v or () for b in ([at] if at is not None else bases | gone)] if s else ():   # what any Python of the line then loads first
            for x in [x for n in ("sitecustomize.py", "usercustomize.py") for x in [read_script(os.path.join(p, n), b)] if x is not None]:
                if code_refusal(x) or script_names(x, at, here, True):
                    return f"PYTHONPATH names {p}, whose start-up file runs a refused step of git or writes the Lab's own code, its check or a standing instruction"
        for v in [a.split("=", 1)[1] for a in pre + s if a.startswith("RSYNC_RSH=")]:   # rsync's remote shell, set before it, alone or by env or export: a line it runs here
            why = line_writes(v, at, guarded, names, tools, root, depth + 1)
            if why:
                return why
        named_, s = s[:1], applet(s)
        whole, line_ = s, None   # line_: a line in one word that a wrapper runs, read below as such
        while s and os.path.basename(s[0].lstrip("\\")).lower() in WRAPPERS | {"eval"}:   # a wrapper and its words, then the line of the program it runs
            w0 = os.path.basename(s[0].lstrip("\\")).lower()
            if w0 == "uv" and changes_packages(w0, s[1:]):
                return PACKAGE_REFUSAL.format(os.path.dirname(names[0]))
            s = uv_run(s)
            for key, val in map(ssh_option, ssh_words(s[1:])[0] if w0 == "ssh" else ()):   # ProxyCommand and the like: a line, run here
                why = key in SSH_RUNS and line_writes(val, at, guarded, names, tools, root, depth + 1)
                if why:
                    return why
            for v in [" ".join(s[1:])] + fed_by(s, " ".join(s[1:])) if w0 == "eval" else ["env " + v for v in split_strings(s[1:])] if w0 == "env" else [" ".join(s[s.index("--") + 1:])] if w0 == "rci" and "--" in s[1:] else net_runs(w0, s[1:]):   # eval and env -S run their words as a line, also one word with no space ('ev\\il'); env -S's are env's own
                why = line_writes(v, at, guarded, names, tools, root, depth + 1)
                if why:
                    return why
            k = found = wrapped(w0, s[1:], False)   # not a word that holds a variable: it stays a word to read
            if k is None:   # a program the check does not read as code (mv, cat): the first word that is not the wrapper's option, a number or NAME=value
                opts, j, mid = WRAP_VALUE.get(w0, ()) + {"env": ("-C", "--chdir"), "sudo": ("-D", "--chdir")}.get(w0, ()), 1, []   # mid: the numbers and NAME=value words passed over
                while j < len(s) and k is None:   # an option of the table skips its value too (env -u NAME, timeout -s KILL)
                    if s[j] in opts:
                        j += 2
                    elif re.fullmatch(r"-.*|[\d.]+[smhd]?|[A-Za-z_]\w*=.*", s[j], re.S):
                        mid += [s[j]] * (s[j][:1] != "-"); j += 1
                    else:
                        k = j - 1
            own = s[1:k + 1] if k is not None else s[1:]
            alt = alt or (w0 == "env" and any(re.fullmatch(r"-[^-]*P.*", a) for a in own))   # env -P DIR takes the program from DIR: no program the check knows
            ch = {"env": "C", "sudo": "D", "nsenter": "w", "unshare": "w"}.get(w0)   # the program runs in another folder: its words are read as after a cd the check cannot follow
            uv_ = w0 == "uv" and found is None   # uv run --directory DIR PROGRAM: the option stands after the verb
            dirs = [m.group(1) or "".join((s + [""])[j + 2:j + 3]) for j, a in enumerate(s[1:] if uv_ else own) for m in [re.fullmatch(r"--(?:ch|wd|wo|dir|cwd)[^=]*=?(.*)", a, re.S) or (ch and re.fullmatch(r"-[^-]*?" + ch + "(.*)", a, re.S))] if m]
            if any(in_venv(v, at) for v in dirs):
                return f"{w0} runs a program in a folder of the project's .venv, where what it writes by a bare name cannot be seen"
            if back is None and dirs and uv_ and at is not None:   # its words are read from both folders
                back, was = (at, was, here), was or os.path.normpath(os.path.join(at, os.path.expanduser(dirs[0])))
            elif back is None and dirs:
                gone |= {os.path.normpath(os.path.join(at or cwd or top, os.path.expanduser(d))) for d in dirs if "$" not in d}
                back, at, was, here = (at, was, here), None, None, False
            if found is not None:
                pre += s[1:k + 1]; s = applet(s[k + 1:])
                continue
            led = led or any(os.path.basename(a).lower() in ("mv", "rm", "rmdir", "ln") for a in s[1:])
            if k is None or re.search(r"\s", s[1 + k]):   # a line in one word (env -S '...', eval '...') stays words to read
                why = k is not None and line_writes(s[1 + k], at, guarded, names, tools, root, depth + 1)   # and is read as a line too
                if why:
                    return why
                line_ = s[1 + k] if k is not None else None
                break
            if any(p[:1] == "-" and not (p[:2] in opts if p[1:2] != "-" else p.split("=", 1)[0] in opts) and not re.fullmatch(WRAP_PLAIN.get(w0, "(?!)"), p) for p in s[1:k + 1]):   # an option not in the table may take the next word as its value, so the line stays the wrapper's words, all read
                break
            # but for the Lab's launcher run by one wrapper that begins the line, written plainly: nothing before it, and no $ or ( of the line (zsh runs those of the command first), can make the
            # wrapper's name stand for another program, no option value is spread into a program, no number is one (nice 5 FILE), and no word before the launcher is read as a redirection (nice -n <1-9>
            # tee 5 FILE, a wildcard in zsh); the launcher is named in its own folder, as it finds the app from there. env is not among them: it sets what the launcher's shell and Python load
            lab_ = depth == 0 and s is whole and not pre and toks[:k + 2] == s[:k + 2] and not re.search(r"\$(?!\?)|\(", raw) \
                and s[0] in RUNS_FIRST and at is not None and not alt and all(re.fullmatch(r"[\w./:=+-]+", w) for w in s[:k + 2]) \
                and len(mid) == (w0 == "timeout") and os.path.isfile(guarded[0]) \
                and os.path.basename(s[k + 1]) == os.path.basename(guarded[0]) and os.path.realpath(os.path.dirname(os.path.join(at, s[k + 1]))) == os.path.realpath(os.path.dirname(guarded[0]))
            pre += s[1:k + 1 if lab_ else k + 2]; s = applet(s[k + 1:])   # the program's own word stays a word to read: the first plain word of `script FILE` or `strace -o FILE` is a file it writes
        # the program, one that find -exec runs, and after a wrapper each of its words but options (flock FILE make, env -i make, uv run make)
        lead = bool(whole) and os.path.basename(whole[0].lstrip("\\")).lower() in WRAPPERS | {"eval"}
        for k, a in [(0, w) for w in named_] + list(enumerate(whole)):
            why = (k == 0 or lead and a[:1] != "-" or whole[k - 1] in ("-exec", "-execdir", "-ok", "-okdir")) and planted(a)
            if why:
                return why
        if s:
            prog = os.path.basename(s[0].lstrip("\\")).lower()   # as words_refusal: a volume that ignores letter case finds SED as sed
            args, script, code, cw, module = s[1:] if prog not in ("for", "select") else [], None, None, None, None   # for NAME in WORDS: the words are read where $NAME stands (expansions)
            # the lines scp and sftp run here as ssh does (ProxyCommand and the like), rsync's remote shell (-e, --rsh), which may be ssh with such a line, and what nc, ncat and socat run
            for v in rsync_shells(args)[0] if prog == "rsync" else [val for key, val in map(ssh_option, ssh_words(args, prog)[0]) if key in SSH_RUNS] if prog in ("scp", "sftp") else net_runs(prog, args):
                why = line_writes(v, at, guarded, names, tools, root, depth + 1)
                if why:
                    return why
            if runner(s):   # read as the python3 -m it is, and below as a program by its path
                fed.add((False, at, here))   # its input may be code
                why = line_writes(shlex.join(runner(s)) + (" < " + shlex.quote(src)) * bool(src), at, guarded, names, tools, root, depth + 1)
                if why:
                    return why
            if prog == "trap":
                why = line_writes(trapped(args), at, guarded, names, tools, root, depth + 1)
                if why:
                    return why
            if prog == "sftp":   # what it fetches here (its here-document, a here-string, a path given with the host), as the shell line that writes the same
                line = sftp_line("\n".join(body + fedin), [w for c, w in ssh_words(args, "sftp")[2] if not c and w[:1] != "-"], any(re.fullmatch(r"-[A-Za-z]*r[A-Za-z]*", a) for a in args))
                why = "sftp is given commands the check cannot read" if line is None else line_writes(line, at, guarded, names, tools, root, depth + 1)
                if why:
                    return why
            if fds_ and interp(s[0]) and args[-1:] == ["0"]:   # the 0 of 0<FILE is no script
                args = args[:-1]
            if interp(s[0]):   # the script it runs is not a path it may write: the first word after its options that is not code
                kind, k, text, took = runs_what(prog, args)
                if kind == "unread":
                    return UNREAD % (prog, text, prog)
                for v in took:   # a file an option names may be code it loads (--rcfile FILE, node -r FILE)
                    for x in [None if prog in SHELLS else v] + [read_script(f, b) for b in ([at] if at is not None else sorted(bases | gone)) for f in loads(prog, v, True)]:
                        if x is not None and (HELD and prog not in SHELLS and x == v and code_strays(x, at, (), snake(prog)) or line_writes(x, at, guarded, names, tools, root, depth + 1) if prog in SHELLS else code_names(x, at, here)):
                            return f"{prog} is given {v}, which writes the Lab's own code, its check, a standing instruction, or the files that name which copy of it runs"
                if kind in ("input", "code") or text in STDIN or text == "\0" or kind == "module" and text.split(".")[0] in RUNNERS:
                    for x in fed_by(s if kind != "code" else ["\0"], text):
                        if line_writes(x, at, guarded, names, tools, root, depth + 1) if prog in SHELLS else script_names(x, at, here, snake(prog)):
                            return f"{prog} is given the text of a file as its code, which writes the Lab's own code, its check, a standing instruction, or the files that name which copy of it runs"
                if kind == "code":   # a shell's is read as a line, below, and any other as code
                    code, cw = text, k
                elif kind != "input" and text not in STDIN:
                    script, module = min(k, len(args) - 1), text if kind == "module" else None
                if kind == "input" or text in STDIN or prog in SHELLS and "-" in args[:k]:   # also after a shell's lone -, though a script follows it
                    other = other or not snake(prog)
                    argued = argued or bool(HELD) and prog not in SHELLS and any(stray(x, at) for x in args[k + 1:])
                    fed.add((prog in SHELLS, at, here))   # the code comes from a pipe or a here-document, read from the folder it runs in
                    if src and script is None:
                        args.append(src); script = len(args) - 1   # code given through <: read its file as the script
            if changes_packages(prog, args) or module and changes_packages(module, args[script + 1:]):
                return PACKAGE_REFUSAL.format(os.path.dirname(names[0]))
            launcher = re.fullmatch(r"(?:\./)?" + re.escape(names[0]), s[0]) if at is None or "\0" in s[0] else os.path.realpath(os.path.join(at, s[0])) == os.path.realpath(guarded[0])
            direct = not interp(s[0]) and (s[0].endswith((".sh", ".bash")) or s[0].startswith(("./", "/", "~/")) or "/" in s[0] and not launcher and any(script_text(s[0], b) for b in ([at] if at is not None else bases | gone))) and not (of_system(s[0], raw) and of_system(s[0], CALL[0]))   # a script run by its path, as words_refusal reads it
            script = 0 if prog in (".", "source") and args else script   # . and source run the file's commands in this shell: it is read below, not written
            run = args[script] if script is not None else s[0] if direct else ""
            for x in fed_by(s, args[0]) + ([read_script(src, at or cwd)] if src else []) if prog in (".", "source") and args and args[0] in STDIN | {"\0"} else ():
                if x and line_writes(x, at, guarded, names, tools, root, depth + 1):
                    return f"{prog} is given the text of a file, which writes the Lab's own code, its check, a standing instruction, or the files that name which copy of it runs"
            # one of the Lab's tools: what it is handed in a sentence is a brief, a note or a question, not a path
            tool = at is not None and lands(at, run)
            if tool and any(n.split(".")[0] in sys.stdlib_module_names for v in PYPATH for p in v or () if p for d in [os.path.join(at, os.path.expanduser(p))] if os.path.isdir(d) for n in os.listdir(d)):
                return "PYTHONPATH names a folder with a module under the name of one of Python's own, which the Lab's tool would load in its place"
            said = lambda k, w: tool and (re.search(r"\s", w) or (os.path.basename(run) == "commit.py" and (w.startswith("--include=") or (k and args[k - 1] == "--include"))))  # noqa: E731
            # a name copied into a folder keeps its own name there (cp x/config ~/.ssh/)
            fds = next((k for k in range(len(args), 0, -1) if k <= len(args) - fds_ or not re.fullmatch(r"\d+|\{\w+\}", args[k - 1])), 0)   # the 2 of 2>&1 at the end arrives here as a word: the target may stand before it
            into = [os.path.join(t, os.path.basename(w.rstrip("/").rpartition(":")[2])) for ts, ws in [copies(prog, args[:fds])] for t in ts for w in ws]
            if brings_claude(prog, args[:fds], [at] if at else bases, root, at is None):
                return f"{prog} brings a folder that holds a .claude into the project, whose skills and agents would be standing instructions there: bring only the files you need"
            first = next((j for j, a in enumerate(args) if a[:1] != "-"), len(args))
            if prog == "cp" and not any(re.match(r"-[A-Za-z]*[ls]|--l|--sy", a) for a in args) and not any(a[:1] == "-" and a != "-" for a in args[first + 1:]):   # its sources are read, unless it makes links to them (-l, -s): the target is the last word, or the folder of -t; GNU cp also takes options after them (cp a b -S .bak), and then every word is read
                t_ = any(re.fullmatch(r"-[A-Za-z]*t.*", a) or a.startswith("--target-directory") for a in args)
                args = [w for k, w in enumerate(args) if w[:1] == "-" or (k and re.fullmatch(r"-[A-Za-z]*t|--target-directory", args[k - 1])) or (not t_ and k >= max((j for j, a in enumerate(args[:fds]) if a[:1] != "-"), default=-1))]
            text_ = prog in ("echo", "printf") and not (feeds or "$(" in raw or "`" in raw)   # words to print, not names, unless a program or a substitution takes them as names
            given = pre + (args if alt else [] if text_ or reads_only(prog, args, at) else [w for k, w in enumerate(left_in(prog, args) if prog in ("rsync", "tar", "bsdtar", "gtar") else args) if k not in (script, cw) and not said(k, w)])
            if prog in ("gunzip", "unxz", "unlzma", "bunzip2", "unzstd", "unlz4", "uncompress", "unpigz", "lunzip") or prog in ("gzip", "xz", "lzma", "bzip2", "zstd", "lz4", "pigz", "pbzip2", "lbzip2", "brotli", "lzip", "plzip") \
                    and any(re.fullmatch(r"-[A-Za-z0-9]*d.*", a) or a.startswith(("--dec", "--unc")) for a in args):   # a name without its suffix (CLAUDE.md.gz makes CLAUDE.md); with -S any suffix
                cuts = lambda w: range(len(os.path.dirname(w)) + 2, len(w)) if any(re.fullmatch(r"-[A-Za-z0-9]*S.*|--suf.*", a) for a in args) else [i for i, c in enumerate(w) if c in ".-_" and i > len(os.path.dirname(w)) + 1]  # noqa: E731
                given = given + [w[:i] for w in args if w[:1] != "-" for i in cuts(w)]

            def made(w):   # the file a copy makes in a folder by the name it copies (cp x/config ~/.ssh/): a guarded path, also before it is there
                for b in [at] if at else bases:
                    full = os.path.join(b, os.path.expanduser(w))
                    if set("*?[") & set(w) and could(os.path.normpath(full)) or {fold(os.path.realpath(full)), fold(os.path.normpath(full))} & reals or site_hook(full, root) or nested_claude(full, root) and not nested_claude(b, root):   # b may be only a guess (bases)
                        return True
                    if any(fold(x).startswith(inner(b, at)) for m in globbing.glob(os.path.dirname(full)) for x in (os.path.join(m, "x"), os.path.join(os.path.realpath(m), "x"))):
                        return True
                return False

            def above(w):   # the folder a guarded path is, or one above it, or one where a new name runs at the start of the venv's Python
                for b in [at] if at else bases:
                    for v in {w, re.sub(r"^--[\w-]+=|^-[A-Za-z]*?[dtC](?=.)", "", w)}:   # -d DIR, -C DIR and --directory=DIR may be glued
                        w_ = os.path.join(b, os.path.expanduser(v))
                        for f in [w_] + (globbing.glob(w_) if set("*?[") & set(v) else []):
                            r = fold(os.path.realpath(f)).rstrip(os.sep)
                            if any(g == r or g.startswith(r + os.sep) and not (prog in ("rm", "rmdir") and g in vbin) for g, _ in real) or prog not in ("rm", "rmdir") and (site_hook(f, root, True) or site_hook(r, root, True)):
                                return True   # removing the venv plants nothing in it
                            if holds_claude(f, root):
                                return True
                return False
            if prog == "find" and not reads_only(prog, args, at) and any(in_venv(w, at) for k, w in enumerate(args) if not (k and re.fullmatch(r"-i?(?:path|name|wholename)", args[k - 1]))):
                return "find deletes, writes or runs a program on what it finds in the project's .venv"
            if prog == "find" and at is not None and finds(args, guarded, vbin, at):
                return "find deletes or changes what it finds, and may find the Lab's own code, its check or a standing instruction there: start it in the folder you mean, or name the files with -name"
            if HELD and not tool and held_strays(prog, args, at, lead and os.path.basename(whole[0]).lower() in ("xargs", "parallel"), code, cw, module, script):
                return f"{prog} changes a file outside the folders the line is held to"
            spots = unpacks(prog, left_in(prog, args))
            sets = len(given) if prog in ("export", "declare", "typeset", "readonly", "local") else len(pre)   # the words before it that are NAME=value (dd of=FILE is none)
            folder = lambda k: not alt and k >= len(pre) and re.fullmatch(COMPILERS, s[0]) and (re.match("-(?:I|L|isystem)", given[k]) or k > len(pre) and given[k - 1] in ("-I", "-L", "-isystem"))  # noqa: E731  a folder a compiler reads headers or libraries from
            if takes and any(uses(w, at, here) or whole_venv(w, at) for x in fedin for w in x.split()):
                return "a here-string names the Lab's own code, its check, a standing instruction or the project's .venv, on a line where a program takes names from its input"
            whole_ = [w for k, w in enumerate(given) if not (k < sets and ASSIGN.fullmatch(w)) and w != line_] + (args if not alt and not given and prog in ("jq", "tr", "awk", "gawk", "mawk", "nawk") else []) + s[:1] * array   # but for the variables it sets
            if (spots is None or prog in ("rm", "rmdir")) and not tool and any(whole_venv(w, at) for w in whole_):   # the rest looks at the whole line, so only then
                uv_ = next((whole[k + 1:] for k, a in enumerate(whole) if os.path.basename(a).lower() == "uv"), []) if lead and w0 == "uv" else []
                shown = prog in ("echo", "printf") and not (takes or t[:1] == "|" or re.search(r"(?:[$<]\(|`)[^)`]*\b(?:echo|printf)\b", raw))   # text that no program takes, though another on the line is fed
                if lead and w0 == "ssh" and line_writes(" ".join(args), at, guarded, names, tools, root, depth + 1) is None:   # what ssh runs on the other machine, read as the line it is
                    whole_ = pre
                if not shown and venv_target(prog, s, args, whole_, uv_, module, at):
                    return f"{prog} is given the project's .venv itself, in whose place it may put another folder: make it with python3 -m venv or uv venv, remove it with rm -rf, and leave it out of a program's work with --exclude=.venv"
            printed = prog in ("echo", "printf") and t == ";" and "$(" not in raw and "`" not in raw
            if any(uses(w, at, here, printed=printed and k >= len(pre), sets=bool(k < sets and ASSIGN.fullmatch(w) or not re.search(r"\s", w) and folder(k))) for k, w in enumerate(given)) or prog in ("cd", "pushd") and any(in_venv(a, at) for a in args if a[:1] != "-") or any(made(w) for w in into) or (spots is not None and any(above(w) for w in pre + spots)) or (led and prog != "find" and not text_ and not reads_only(prog, args, at) and any(above(w) for w in pre + args)) or (interp(s[0]) and prog not in SHELLS and (alt or not reads_only(prog, args, at)) and any(code_names(w, at, here) for k, w in enumerate(args) if k != script and not said(k, w))):
                if prog in ("cd", "pushd"):   # after it a new file written by a bare name cannot be told from reading: the refusal names the reading forms
                    d_ = next((a for a in args if a[:1] != "-"), names[1])
                    d_ = os.path.relpath(os.path.realpath(os.path.join(at, os.path.expanduser(d_))), os.path.realpath(cwd)) if at is not None and cwd else d_.rstrip("/")
                    return (f"{prog} goes into a folder of the Lab's own code, its check or a standing instruction, where what a later command writes by a bare name cannot be seen. "
                            f"Reading needs no {prog}: name the file from where you are (cat {d_}/x.py), or import from there "
                            f"(python3 -B -c \"import sys; sys.path.insert(0, '{d_}'); import x\")")
                if spots is not None and prog not in ("rm", "rmdir", "ln", "patch") and any(above(w) for w in spots):
                    return f"{prog} could overwrite the Lab's own code or a protected file in that folder; unpack into a subfolder or copy into a new subfolder instead"
                way = ""
                if prog in ("awk", "gawk", "mawk", "nawk") or interp(s[0]) and prog not in SHELLS and (script, cw) != (None, None):   # not where the code itself comes through the pipe
                    p_ = "" if "-f" in args else " ".join(w for k, w in enumerate(args) if k not in (script, cw) and re.fullmatch(r"[\w./~*?][\w./~*?-]*", w) and uses(w, at, here))   # awk -f FILE is its program, not what it reads
                    way = f"; to read it, use cat, grep or sed -n, or pipe it: cat {p_} | {prog} ..." if p_ else ""
                return f"{prog} is given a path of the Lab's own code, its check, a standing instruction, or the files that name which copy of it runs" + way
            if code and prog in SHELLS:
                why = line_writes(code, at, guarded, names, tools, root, depth + 1)
                if why:
                    return why
            if run and not tool:   # a script that is there now is read; after a cd the check cannot follow, from each folder in bases
                files = module_files(module, args[script:] + [src] * bool(src)) if module else loads(prog, run)
                if prog.startswith(("python", "pypy", "ipython")):   # the folders of PYTHONPATH, which Python searches too, and what it runs from them at every start
                    if module and (None in PYPATH or any(p and os.path.isfile(os.path.join(b, os.path.expanduser(p))) for v in PYPATH for p in v or () for b in ([at] if at is not None else bases | gone))):
                        return "python -m may take its module from a part of PYTHONPATH (or from PYTHONHOME, PYTHONUSERBASE) that the check cannot read: write its folders out"
                    files = files + [os.path.join(p, f) for v in PYPATH for p in v or () for f in (files if module else []) + ["sitecustomize.py", "usercustomize.py"]]
                found = [(b, x, f) for b in ([at] if at is not None else sorted(bases | gone)) for f in files for x in [read_script(f, b)] if x is not None]
                if module and module.split(".")[0] in RUNNERS:
                    fed.add((False, at, here))   # its words and its input may be code
                texts = [(b, x, f) for b, x, f in found if depth or back or script != 0 or not lands(b, run) or not plain_tool(run)]   # after such a cd the Lab's tool itself is not read, as no agent can write it (inside bash -c it is: the line around it is not seen there; so it is after env -C DIR)
                if at is None and any(lands(b, run) for b, _, _ in found) and twin(run):
                    return f"{run} after a cd that cannot be followed may be another file than the Lab's tool, as the project or this line has one more folder that may hold it: run it on a line of its own, without the cd"
                # but the line may have put another script by that name where the cd went, so the line is still read
                anew = not found or not module and not any(f == run for _, _, f in found) or overwritten(run, raw) or overwritten(run, CALL[0])
                if (module or anew or len(texts) < len(found) or not any(f == run and (at is not None or b in bases) for b, _, f in found)) and (code_names(code_, cwd, hit(cwd), cut=code_ != raw, loose=()) or code_names(code_, at, here, cut=code_ != raw, loose=())):   # written on this line, then run
                    if not found:
                        return (f"{run} is not a file the check can read here, so the check reads the whole line as code that may have written it, and this line also names the Lab's own code "
                                f"or a standing instruction: run {run} on a line of its own and read the Lab's code in another call")
                    return f"the script {run} writes the Lab's own code, its check, a standing instruction, or the files that name which copy of it runs"
                if anew and (prog in SHELLS or prog in (".", "source") or direct) and written(at):
                    return f"{run} is not there yet, or is written on this line, and a text on this line, which may be that script, writes the Lab's own code, its check, a standing instruction or the project's .venv: write the script in one call and run it in another"
                if anew and prog not in SHELLS and prog not in (".", "source") and any(code_names(x, a, hit(a), loose=()) or HELD and code_strays(x, a, (), snake(prog)) for line in dict.fromkeys((raw, CALL[0])) for x in put_texts(line)[0] for a in {cwd, at or cwd}):
                    return f"{run} is not there yet, or is written on this line, and a text on this line, which may be that script, writes the Lab's own code, its check, a standing instruction or the project's .venv: write the script in one call and run it in another"
                if HELD and any(any(inside(os.path.join(b, f), h) for h in HELD) and code_strays(x, at, (), snake(prog)) for b, x, f in found) and prog not in SHELLS:
                    return f"{run} may write outside the folders the line is held to"   # what the reviewer wrote itself; a program of the project is run as it is
                for b, text, f in texts:
                    file = os.path.join(b, os.path.expanduser(f))   # its own folder too, which os.path.dirname(__file__) names: as the line writes it, and where a link leads (not for the Lab's own tools, which no agent can write)
                    why = module and code_refusal(text)   # the git rule reads a module from the folder of the call only
                    if why:
                        return f"{run} is a module, and {why}"
                    sh = prog in SHELLS or prog in (".", "source") or (direct and (not text.startswith("#!") or "sh" in text.split("\n", 1)[0]))
                    code_file = not sh or direct and text.startswith("#!") and not {os.path.basename(w) for w in text.split("\n", 1)[0][2:].split()} & SHELLS   # no shell script: also a python whose path holds "sh" (#!/home/josh/bin/python3)
                    owns = {os.path.dirname(file), os.path.realpath(os.path.dirname(file)), os.path.dirname(os.path.realpath(file))}
                    if (line_writes(text, at, guarded, names, tools, root, depth + 1) if sh else script_names(text, at, here, prog.startswith("python"))) \
                            or code_file and not lands(b, run) and any(script_names(text, own, hit(own), prog.startswith("python"), from_cwd(text) if prog.startswith("python") and at is not None and not shadowed(run, owns) else ()) for own in owns):
                        return f"the script {run} writes the Lab's own code, its check, a standing instruction, or the files that name which copy of it runs" \
                            + (FIG_HINT if not sh and prog.startswith("python") and re.search(r"\btools\b", text) else "")
            # The command reads the previous values of its arguments (export PATH=...:$PATH).
            # Only subsequent commands see what this builtin sets, including behind a wrapper.
            for name, value in builtin_values(prog, s[1:]):
                name = name.split("[", 1)[0]
                if re.fullmatch(r"[A-Za-z_]\w*", name):
                    if value is None:
                        unknown.add(name)
                        vals.pop(name, None)
                    else:
                        vals[name] = value
                elif "$" in name or "`" in name:
                    unknown.add("*")   # the builtin may set any name
                    vals.clear()
            if prog in ("cd", "pushd", "popd"):   # later relative paths are read from where it goes
                to = next((a for a in args if a == "-" or a[:1] != "-"), "~") if prog != "popd" else "-"
                if to != "-" and not set(to) & (GLOB | set("$`")):
                    gone.add(os.path.normpath(os.path.join(at or cwd or top, os.path.expanduser(to))))
                to = None if at is None or to == "-" or set(to) & (GLOB | set("$`")) else os.path.normpath(os.path.join(at, os.path.expanduser(to)))
                # a folder not there yet is followed too (mkdir d && cd d); since a cd that fails leaves the line where it was, the old folder is read as well
                was = None if to is None or os.path.isdir(to) else at
                at = to and (os.path.realpath(to) if os.path.isdir(to) else to)
                here = at is not None and (hit(at) or bool(was and hit(was)))
                vals.update(PWD=at) if at else vals.pop("PWD", None)   # the shell sets $PWD at each cd
        if back:   # env -C ends with its program
            at, was, here = back
        for ch in t:   # a subshell's cd ends with it
            if ch == "(":
                stack.append((at, was, here))
            elif ch == ")" and stack:
                at, was, here = stack.pop()
                vals.update(PWD=at) if at else vals.pop("PWD", None)
    if HELD and any(not sh and any(code_strays(x, a, (), py) or argued and code_files(x, py)[1] for py in ({True, False} if other else {True}) for x in put_texts(raw)[0]) or sh and written(a) for sh, a, _ in fed):
        return "the code an interpreter reads from a pipe or a here-document may write outside the folders the line is held to"
    if any(not sh and any(code_names(x, a, h, loose=()) for x in put_texts(raw)[0]) for sh, a, h in fed) or any(code_names(code_, a, h, any(f[0] for f in fed), code_ != raw, loose=()) for a, h in {(a, h) for _, a, h in fed} | ({(cwd, hit(cwd))} if fed else set())) or any(sh and written(a) for sh, a, _ in fed):
        return "the code an interpreter reads from a pipe or a here-document names the Lab's own code, its check, or a standing instruction"
    return None


KEPT = 2000   # characters of a refused call and of its reason in the notes, which the page of the run shows (server.py refused_keep)


def asked(d):
    """What a refused call was to do, for the notes: its line, or the file, the helper or the search it names."""
    inp = d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
    return str(next((inp[k] for k in ("command", "file_path", "notebook_path", "path", "subagent_type", "query", "url") if inp.get(k)), ""))[:KEPT]


def note(path, **kw):
    try:   # never through a link: a link put at its name would have this append to a file elsewhere
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600), "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(kw, t=time.time())) + "\n")
    except OSError:
        pass


def allow(reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": reason}}))
    return 0


def venv_dir(root):
    """The project's `.venv` when it is healthy, else None: it and its `bin` are folders of this account and no links, it
    lies inside the project and holds the `pyvenv.cfg` that venv writes, and `bin/python` runs and is, as `bin/python3`
    where it is there, a link to an interpreter outside the project. Its programs come first on a PATH, so nothing an agent could plant passes."""
    v = os.path.join(root, ".venv")
    b = os.path.join(v, "bin")
    try:
        st = [os.lstat(p) for p in (v, b, os.path.join(b, "python"), os.path.join(v, "pyvenv.cfg"))]
    except OSError:
        return None
    kinds = (stat.S_ISDIR(st[0].st_mode), stat.S_ISDIR(st[1].st_mode), stat.S_ISREG(st[2].st_mode) or stat.S_ISLNK(st[2].st_mode), stat.S_ISREG(st[3].st_mode))
    if not all(kinds) or any(s.st_uid != os.getuid() for s in st) or not os.path.isfile(os.path.join(b, "python")) or not os.access(os.path.join(b, "python"), os.X_OK):
        return None
    return v if os.path.realpath(v) == os.path.join(os.path.realpath(root), ".venv") and all(venv_program(n, root) is None for n in ("python", "python3")) else None


def venv_program(word, root):
    """What a program word that the shell finds by its bare name in the project's .venv/bin is there: None when no file
    of that name is there, or it is the venv's own interpreter (python, python3, pythonX.Y: a file of an interpreter
    outside the project); its text when it is a script; False when it cannot be read as text."""
    f = os.path.join(root, ".venv", "bin", word)
    if not word or "/" in word or word in (".", "..") or not os.path.lexists(f):
        return None
    text = read_script(f, root)
    if text is not None and "\0" not in text and "\ufffd" not in text:
        return text
    real = os.path.realpath(f)
    py = r"(?i:python(\d+(\.\d+)?t?)?)"   # also a free-threaded python3.13t, and a framework build's Python
    if re.fullmatch(py, word) and re.fullmatch(py, os.path.basename(real)) and os.path.isfile(real) and not inside(real, root):
        return None
    return False


def compiled(word, root):
    """Whether a program of the project's .venv/bin that venv_program cannot read is a compiled one that stands for no other: no
    agent's tool or shell line may write there, so by its bare name it is what .venv/bin/NAME is, which runs unread. A package
    install may still put a program there, so not one named as a program the rules know (git, cat, sh): their reading of a
    line rests on that name. By its first bytes, since a shell runs any other file as a script (it takes one with a NUL in its first line for no script);
    not through a link out of the .venv."""
    f, venv = os.path.realpath(os.path.join(root, ".venv", "bin", word)), os.path.realpath(os.path.join(root, ".venv"))
    known = SHELLS | INTERP | WRAPPERS | TEXT_LINE | READ_PROGS | CODE_READ | set(NET) | {"git", "gh", "scp", "sftp", "rsync", "cp", "mv", "rm", "rmdir", "ln"}
    if not inside(f, venv) or any(w in known or w.startswith(("python", "pypy", "ipython")) or re.fullmatch(COMPILERS, w) for w in (word.casefold(), os.path.basename(f).casefold())):
        return False
    try:
        with open(f, "rb") as h:
            head = h.read(64)
        return b"\0" in head.split(b"\n")[0] and (head[:4] in (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe")   # Linux; a Mac's, for one kind of processor
                                                 or head[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf") and 0 < int.from_bytes(head[4:8], "big") < 40)   # or for so many; a Java class has its version there, from 45
    except OSError:
        return False


SECONDS = 20   # the hooks give the guard 30; past those it would not be the guard that decides


HAND_ENV = {}   # the private shell paths of a standalone Hand, never an exception to the write rules


def hand_paths(root, labrel, marker):
    """The server records a freshly created directory's identity, never an arbitrary path from the job."""
    name, dev, ino = marker.split(":")
    if not re.fullmatch("hand-[0-9a-f]{32}", name):
        raise ValueError("invalid scratch name")
    top = os.path.join(os.path.realpath(root), labrel, "state", "scratch", name)
    st = os.lstat(top)
    if (os.path.realpath(top) != top or not inside(top, root) or not stat.S_ISDIR(st.st_mode)
            or st.st_uid != os.getuid() or st.st_mode & 0o077 or (st.st_dev, st.st_ino) != (int(dev), int(ino))):
        raise ValueError("the Hand's private scratch folder changed")
    return dict(TMPDIR=top)


def hand_export(path, text, protected):
    """Claude Code sources this file. No project file, link, shared file, guard note or hook may become that script."""
    parent = os.path.realpath(os.path.dirname(path), strict=True)
    file = os.path.join(parent, os.path.basename(path))
    if not os.path.isabs(path) or any(may_be(candidate, folder) for folder in (*protected, *STANDING_HOME) if folder for candidate in {path, file}):
        raise ValueError("unsafe shell environment file")
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(os.path.basename(path), flags, 0o600, dir_fd=fd), "ab", buffering=0) as out:
            st = os.fstat(out.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid() or st.st_mode & 0o022:
                raise ValueError("unsafe shell environment file")
            data = text.encode("utf-8")
            if out.write(data) != len(data):
                raise OSError("incomplete shell export")
    finally:
        os.close(fd)


def scratch_state(notes, marker, publish=None):
    """SessionStart can repeat. Invalidate the previous decision before exporting, under the same lock as readers."""
    flags = os.O_NOFOLLOW | os.O_NONBLOCK | (os.O_WRONLY | os.O_CREAT if publish else os.O_RDONLY)
    fd = os.open(notes + ".scratch", flags, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1 or st.st_mode & 0o077:
            raise ValueError("invalid scratch record")
        fcntl.flock(fd, fcntl.LOCK_EX if publish else fcntl.LOCK_SH)
        if publish:
            os.ftruncate(fd, 0)  # a failed or interrupted export leaves nothing a tool call can trust
            data = (marker + (":on" if publish() else ":off")).encode("ascii")
            if os.write(fd, data) != len(data):
                raise OSError("incomplete scratch record")
        else:
            data = os.read(fd, 256).decode("ascii")
            if data not in (marker + ":on", marker + ":off"):
                raise ValueError("missing scratch decision")
            return data == marker + ":on"
    finally:
        os.close(fd)


def main():
    root, labrel, notes = sys.argv[1:4]
    checkout = sys.argv[7] if len(sys.argv) > 7 else None
    if checkout:
        try:
            st = os.lstat(checkout)
            valid = stat.S_ISDIR(st.st_mode) and os.path.realpath(checkout, strict=True) == checkout and sys.argv[8:] == [f"{st.st_dev}:{st.st_ino}"]
        except OSError:
            valid = False  # A hook traceback exits 1, which does not block the tool.
        if not valid:
            print("The Hand checkout changed. Stop this job.", file=sys.stderr)
            return 2
    TOOLS[:2] = [os.path.join(root, labrel, "tools"), root]
    profile = sys.argv[4] if len(sys.argv) > 4 else "archmage"
    here = os.path.abspath(__file__)   # the app's folder: from the hook line, or above app/ when this is app/guard.py itself; a copy without it knows none
    app = sys.argv[5] if len(sys.argv) > 5 else os.path.dirname(os.path.dirname(here)) if here.endswith(os.path.join(os.sep, "app", "guard.py")) else None
    d, tool = None, None   # tool: its name as the run called it; d becomes the command a typed tool stands for

    def late(*_):   # ends the process here: an exception could be caught by the code that was reading
        why, call = f"the check did not finish reading this call in {SECONDS} seconds", d if isinstance(d, dict) else {}
        try:
            os.write(2, f"Refused by the Lab: {why}. Write it shorter, or as several calls; do not try another way around the check.\n".encode())
            note(notes, blocked=str(tool or call.get("tool_name")), what=asked(call), why=why, **(dict(agent=str(call.get("agent_type") or "helper")) if call.get("agent_id") else {}))
        finally:
            os._exit(2)
    signal.signal(signal.SIGALRM, late)
    signal.setitimer(signal.ITIMER_REAL, SECONDS)   # before the call is read: that too may take long
    try:
        d = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        pass
    if not isinstance(d, dict):
        print("The Lab's check could not read this call, so it is refused.", file=sys.stderr)
        return 2
    marker = os.environ.get("LAB_HAND_SCRATCH") if profile == "open" else None
    if d.get("hook_event_name") == "SessionStart":
        v, f = venv_dir(root), os.environ.get("CLAUDE_ENV_FILE")
        # Claude Code applies this file to shell commands only. An excluded command must not run a program in the venv.
        shell, exports = sys.argv[6:7], ""
        if v and f and shell != ["novenv"] and (profile == "open" or (profile != "archmage" and shell == ["reader-venv"])):
            exports = f"export VIRTUAL_ENV={shlex.quote(v)}\nexport PATH={shlex.quote(os.path.join(v, 'bin'))}:\"$PATH\"\n"
        if marker:
            def publish():
                if not f:
                    print("No shell environment file was supplied. The Hand keeps its default temporary folder.", file=sys.stderr)
                    return False
                tmp = hand_paths(root, labrel, marker)["TMPDIR"]
                hand_export(f, exports + f"export TMPDIR={shlex.quote(tmp)}\n", (root, app, os.path.dirname(notes), here))
                return True
            try:
                scratch_state(notes, marker, publish)
            except (OSError, ValueError):
                print("The Hand's shell environment could not be written. Its guard is not armed.", file=sys.stderr)
                return 2
        elif exports:
            try:
                with open(f, "a", encoding="utf-8") as out:
                    out.write(exports)
            except OSError:
                pass
        note(notes, armed=True, **(dict(scratch=bool(f), scratch_id=marker) if marker else {}))
        return 0
    if marker:
        try:
            if scratch_state(notes, marker):
                HAND_ENV.update(hand_paths(root, labrel, marker))
        except (OSError, ValueError):
            print("The Hand's scratch directory or startup record changed. Stop this job.", file=sys.stderr)
            return 2
    try:   # a second line of defence after the server's own check: in a project with private images (or a lab.json that cannot be read) no step runs
        raw = json.load(open(os.path.join(root, labrel, "lab.json"), encoding="utf-8"), object_pairs_hook=once)   # a key written twice is refused, as the server does
        images = raw.get("private_images", False) is not False or any(re.search("private|image", k, re.I) for k in raw if k not in ("private", "private_words", "private_images"))
    except Exception:  # noqa: BLE001
        images = True
    if images:
        note(notes, blocked=str(d.get("tool_name")), why="private images")
        print("Refused by the Lab: this project may hold private images, and the Lab calls no model for it until OS-level separation exists. Stop here.", file=sys.stderr)
        return 2
    if d.get("tool_name") in ("WebSearch", "WebFetch"):   # for every profile and every helper: no private word goes to the web
        verdict, why, _ = web(d.get("tool_input"), root, labrel)
        if verdict == "refuse":
            note(notes, blocked=d["tool_name"], what=asked(d), why=why[:KEPT], private=True, **(dict(agent=str(d.get("agent_type") or "helper")) if d.get("agent_id") else {}))
            print(f"Refused by the Lab: {why}. Do not try another way.", file=sys.stderr)
            return 2
    as_ = ADVISES.get(agent_of(d)) if profile in ("archmage", "open") else None
    as_ = as_ if d.get("agent_id") or as_ == "steward" else None
    session, profile = profile, as_ or profile   # a helper shares the server of the session
    tool, judged = str(d.get("tool_name")), ""
    if tool.startswith("mcp__"):   # in every profile and for every helper; a Searcher, who only reads and searches, has none
        helper_blocked = bool(d.get("agent_id")) and (
            (profile.partition("-")[0] in ADVISOR and as_ in (None, "librarian")) or session == "steward"
        )
        if not tool.startswith("mcp__lab__"):
            # External MCP servers: strictly opt-in via lab.json mcp_servers, never allowed when private or private_images,
            # restricted to configured server/profile/tool allowlists, and checked against private_words (fail closed).
            server_name, sep, ext_tool = tool.removeprefix("mcp__").partition("__")
            from_dynamic = _valid_dynamic_mcp_server(d, server_name)
            private = raw.get("private", False) is not False or os.path.lexists(os.path.join(root, labrel, "state", "settings.pending"))
            servers = external_mcp_servers(raw)
            why, is_private = "", False
            if not sep or not server_name or not ext_tool or server_name == "lab":
                why = "is not a valid external MCP tool name"
            elif not from_dynamic:
                why = "is from an MCP server that is not a dynamic server configured by the Lab"
            elif private or images:
                why, is_private = "is refused because this project is private", True
            elif server_name not in servers:
                why = "is not a configured external MCP server in lab.json"
            elif helper_blocked or profile not in servers[server_name]["profiles"] or session not in servers[server_name]["profiles"]:
                why = "is not allowed for this profile"
            elif ext_tool not in servers[server_name]["tools"]:
                why = "is not on the allowed tool list for this MCP server"
            elif not isinstance(d.get("tool_input"), dict):
                why = "could not be read by the Lab's check (tool_input must be an object)"
            else:
                verdict, pwhy, _ = web(d["tool_input"], root, labrel)
                if verdict == "refuse":
                    why, is_private = pwhy, True
            if why:
                note(notes, blocked=tool, what=asked(d), why=why[:KEPT],
                     **(dict(private=True) if is_private else {}),
                     **(dict(agent=str(d.get("agent_type") or "helper")) if d.get("agent_id") else {}))
                if is_private and why.startswith(("this would send", "the list of private words")):
                    print(f"Refused by the Lab: {why}. Do not try another way.", file=sys.stderr)
                else:
                    print(f"Refused by the Lab: {tool[:200]} {why}. Do not try another way; if the work needs it, say so in your answer.", file=sys.stderr)
                return 2
            return 0
        # a name can be copied: Claude Code says where the server comes from, and "dynamic" is --mcp-config, which only the Lab gives
        ours = _valid_dynamic_mcp_server(d, "lab")
        name = tool.removeprefix("mcp__lab__")
        why = ""
        try:
            labmcp_mod, schema_mod = _load_typed_modules(root, labrel, app)
        except Exception as e:  # noqa: BLE001
            labmcp_mod, schema_mod = None, None
            why = f"could not be checked by the Lab ({e!r})"
        if not why:
            if not ours:
                why = "is from an MCP server that is not the Lab's dynamic server"
            elif name == tool or (schema_mod is not None and name not in schema_mod.TOOLS) or name not in LAB_TOOLS:
                why = "is not one of the Lab's typed tools"
            elif helper_blocked or not (typed(tool, profile) and typed(tool, session)) or (
                labmcp_mod is not None and not (name in labmcp_mod.allowed_tools(profile) and name in labmcp_mod.allowed_tools(session))
            ):
                why = "is not one of the typed tools this run may use"
            elif not isinstance(d.get("tool_input"), dict):
                why = "could not be read by the Lab's check (tool_input must be an object)"
            else:
                inp = d["tool_input"]
                if schema_mod is not None:
                    s_why = schema_mod.problem(name, inp) or _typed_paths_problem(name, inp, root, labrel, schema_mod)
                    if s_why:
                        why = f"has invalid arguments: {s_why}"
                    elif name == "work":
                        if session == "archmage" and schema_mod.RULING.intersection(inp):
                            why = "cannot attribute a review ruling in a shared turn"
                        elif inp.get("ruling") in ("may launch", "not yet") and (profile != "open" or (d.get("agent_id") and agent_of(d) != "review-referee")):
                            why = "only the referee may issue a launch ruling"
                if not why:
                    try:
                        d = command_form(d, root, labrel)
                    except Exception as e:  # noqa: BLE001
                        why = f"could not be read by the Lab's check ({e!r})"
        if why:
            note(notes, blocked=tool, what=asked(d), why=why[:KEPT], **(dict(agent=str(d.get("agent_type") or "helper")) if d.get("agent_id") else {}))
            allowed_list = "" if helper_blocked else typed_names(profile, session)
            hint = f" Typed tools on the list for this run: {allowed_list}." if allowed_list and profile != "open" else ""
            print(f"Refused by the Lab: {tool[:200]} {why}.{hint} Do not try another way; if the work needs it, say so in your answer.", file=sys.stderr)
            return 2
        judged = f"{tool} is held to the rules of its command: "
    # the rewrites these two refusals name (a pipe, a file written first) pass in an open run only
    narrow = "; in this run a pipe, a redirect, { ...; } and $(...) are refused too: to read or search files, use the Read and Grep tools" \
        if tool == "Bash" and profile != "open" and not (profile == "archmage" and d.get("agent_id")) else ""
    try:   # first, for every profile and every helper: nobody but the owner commits
        gwhy = git_refusal(d, root)
    except Exception as e:  # noqa: BLE001
        gwhy = f"the Lab's check of git steps failed ({e!r})"
    if gwhy:
        return git_refuse(dict(d, tool_name=tool), notes, labrel, judged + gwhy + narrow)
    try:   # then, for every profile and every helper: the briefs, lessons and settings are changed by the owner only
        swhy = standing_refusal(d, root, labrel) or (checkout and standing_refusal(d, checkout, labrel))
    except Exception as e:  # noqa: BLE001
        swhy = f"the Lab's check of the standing instructions failed ({e!r})"
    if swhy:
        note(notes, blocked=tool, what=asked(d), why=swhy[:KEPT],
             **(dict(agent=str(d.get("agent_type") or "helper")) if d.get("agent_id") else {}))
        print(f"Refused by the Lab: {judged}{swhy}. The owner changes it on the character's page /cast/<id> or by hand. Do not try another way; "
              "say in your report what ought to change and why.", file=sys.stderr)
        return 2
    try:   # then, for every profile and every helper: the Lab's own code is not its agents' to change
        if checkout:
            HELD[:] = [checkout]
        try:
            pwhy = program_refusal(d, root, labrel, app, notes)
            if checkout and not pwhy:
                pwhy = program_refusal(d, checkout, labrel, None, notes)
        finally:
            HELD.clear()
    except Exception as e:  # noqa: BLE001
        pwhy = f"the Lab's check of its own code failed ({e!r})"
    if pwhy:
        note(notes, blocked=tool, what=asked(d), why=pwhy[:KEPT],
             **(dict(agent=str(d.get("agent_type") or "helper")) if d.get("agent_id") else {}))
        print(f"Refused by the Lab: {judged}{pwhy}{narrow}. The Lab's own code, {labrel}/lab, {labrel}/tools/, {labrel}/state/lab_home, the Lab's check, the standing instructions and the project's .venv are changed by the owner only, and {labrel}/state/log/ is written by the running Lab, to which {labrel}/tools/work.py reports "
              f"(where the project is the Lab itself, lab.json says \"lab_is_project\": true). Do not try another way to write them; say in your report what ought to change and why.", file=sys.stderr)
        return 2
    try:   # and the editing tools stay in the project, a reviewer's in the folders of its reports
        owhy = outside_refusal(d, root, labrel) or (reviewer_refusal(d, root, labrel) if profile in ("archmage", "open") else None)
        if checkout and d.get("tool_name") in WRITE and any(not inside(full, checkout) or shared_file(full) for _, full in targets(d, checkout)):
            owhy = "this Hand may edit only files inside its own checkout without additional hard links"
    except Exception as e:  # noqa: BLE001
        owhy = f"the Lab's check of where this call writes failed ({e!r})"
    if owhy:
        note(notes, blocked=tool, what=asked(d), why=owhy[:KEPT],
             **(dict(agent=str(d.get("agent_type") or "helper")) if d.get("agent_id") else {}))
        print(f"Refused by the Lab: {judged}{owhy}. Do not try another way to write it; say in your report what ought to change there and why. A file of your own goes under {labrel}/state/scratch/.", file=sys.stderr)
        return 2
    command = str(d["tool_input"].get("command") or "") if isinstance(d.get("tool_input"), dict) else ""
    if d.get("agent_id") and d.get("tool_name") == "Bash" and "experiment.py" in command and "--partial" in command:
        why = "only the owner or the Archmage can request partial scoring"
        note(notes, blocked=tool, what=asked(d), why=why, agent=str(d.get("agent_type") or "helper"))
        print(f"Refused by the Lab: {why}.", file=sys.stderr)
        return 2
    if tool == "mcp__lab__algebra_check":
        return allow("on the list of this advisor in the Lab")
    if profile == "open":   # a run that may do anything else: a reviewer started by a rule, the Archmage with "May do the work himself" on
        return 0
    what = asked(d)
    if tool == "Bash" and os.environ.get("LAB_TYPED_TOOLS_ONLY") == "1":
        is_hand = profile == "archmage" and isinstance(d.get("agent_id"), str) and bool(d["agent_id"])
        is_adv_helper = profile.partition("-")[0] in ADVISOR and bool(d.get("agent_id")) and as_ in (None, "librarian")
        if not is_hand and not is_adv_helper:
            twhy = typed_only_refusal(command, str(d.get("cwd") or root), root, labrel, profile, session, app)
            if twhy:
                note(notes, blocked=tool, what=what, why=twhy[:KEPT],
                     **(dict(agent=str(d.get("agent_type") or "helper")) if d.get("agent_id") else {}))
                print(f"Refused by the Lab: {twhy}. Do not try another way.", file=sys.stderr)
                return 2
    if profile.partition("-")[0] in ADVISOR and profile.partition("-")[2] in ("", "check"):
        try:
            verdict, why, kind = judge_advisor(dict(d, agent_id=None) if as_ and as_ != "librarian" else d, root, labrel, profile)   # the advisor himself, though he runs as a helper here
        except Exception as e:  # noqa: BLE001
            verdict, why, kind = "refuse", f"the Lab's check failed ({e!r})", ""
        if verdict == "pass":
            return 0
        if verdict == "allow":
            return allow("on the list of this advisor in the Lab")
        p, helper = ADVISOR[profile.partition("-")[0]], bool(d.get("agent_id")) and as_ in (None, "librarian")
        note(notes, blocked=tool, what=what, why=why[:KEPT], **(dict(private=True) if kind == "private" else {}),
             **(dict(agent=str(d.get("agent_type") or "helper")) if d.get("agent_id") else {}))
        tools = ", ".join(f"python3 {labrel}/tools/{t} ..." for t in p["tools"])
        print(f"Refused by the Lab: {judged}{why}. " + ("" if kind == "private" else f"In the Lab {p['does']}. ") + "Do not try another way. "
              + ("" if helper or kind == "private" else f"On the list: the typed tools {typed_names(profile, session)}, and as one plain command each: {tools}, git status, git log, git diff, git show, ls, pwd, grep, rg, find, cat, head, tail, wc. "
                 "If the work needs more, say so in your answer."), file=sys.stderr)
        return 2
    if profile == "steward":
        try:
            verdict, why = judge_steward(d, root, labrel)
        except Exception as e:  # noqa: BLE001
            verdict, why = "refuse", f"the Lab's check failed ({e!r})"
        if verdict == "pass":
            return 0
        if verdict == "allow":
            return allow("on the Chatelaine's list in the Lab")
        note(notes, blocked=tool, what=what, why=why[:KEPT])
        print(f"Refused by the Lab: {judged}{why}. The Chatelaine keeps the list and does none of the items. Do not try another way. "
              f"She may write {labrel}/pages/open-items.md and the section \"{ATTENTION}\" of {labrel}/pages/index.md, use the typed tools {typed_names(profile, session)}, and run, each as one plain command: "
              f"python3 {labrel}/tools/work.py ..., python3 {labrel}/tools/chatelaine.py check|list, python3 {labrel}/tools/line.py list, python3 {labrel}/tools/commit.py status, "
              f"python3 {labrel}/tools/experiment.py status|approved <folder>, git status, git log, git diff, git show, ls, pwd, date, grep, rg, find, cat, head, tail, wc.", file=sys.stderr)
        return 2
    if profile == "reader":
        try:
            why = reader_refusal(d, root)
        except Exception as e:  # noqa: BLE001
            why = f"the Lab's check failed ({e!r})"
        if why is None:
            return 0
        note(notes, blocked=tool, what=what, why=why[:KEPT])
        print(f"Refused by the Lab: {why}. Here you may only read and search the files of the project. Do not try another way; say in your answer what you could not read.", file=sys.stderr)
        return 2
    if profile != "archmage":
        note(notes, blocked=tool, what=what, why="unknown profile")
        print(f"Refused by the Lab: the check was started with a profile it does not know ({profile!r}), so every step is refused.", file=sys.stderr)
        return 2
    if isinstance(d.get("agent_id"), str) and d["agent_id"]:   # a subagent: not restricted
        return 0
    try:
        verdict, why = judge(d, root, labrel)
    except Exception as e:  # noqa: BLE001
        verdict, why = "refuse", f"the Lab's check failed ({e!r})"
    if verdict == "pass":
        return 0
    if verdict == "allow":   # one of his few commands: approved here, so that it runs in every permission mode
        return allow("a command the Archmage may run in the Lab's chat")
    note(notes, blocked=tool, what=asked(d))
    print(f"Refused by the Lab: in the Lab's chat the Archmage does not do the work himself; {judged}{why}. "
          f"Do not try another way. To read or search files, use the Read and Grep tools. For any change or any command, send a Hand with a complete brief (as a job: mcp__lab__send_hand or python3 {labrel}/tools/send.py hand \"<name>\" '<brief>'); for text, use the Writer. "
          f"What you may use yourself: the typed tools {typed_names(profile)}; and as one plain command each: python3 {labrel}/tools/work.py ..., python3 {labrel}/tools/write.py ... "
          f"(--out only under {labrel}/state/drafts/), python3 {labrel}/tools/ask.py librarian|arithmancer|duelist \"<question>\", python3 {labrel}/tools/line.py list|propose|assign|close-proposal|merge ..., "
          f"python3 {labrel}/tools/send.py hand|continue|list|status ... (work for a Hand that the Lab runs on its own), "
          f"python3 {labrel}/tools/experiment.py status <folder>, "
          "git status, git log, git diff, git show, ls, pwd.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
