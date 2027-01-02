"""The cast: the registry of characters (<Lab folder>/cast.json), their lessons, and the permanent log of their runs.

Used by the app (app/server.py) and by the tools that run a character (work.py, write.py), so that all of them
read the same registry and write the same log. The paths in cast.json are written from the top of the project.

    registry()            the characters by id, in the order of cast.json
    lessons_text(id)      the lessons of a character as a block to append to a prompt ("" when there are none)
    log_put(record)       add a run to <Lab folder>/state/log/<who>.jsonl, or replace the record with the same run id. The running Lab
                          writes that folder; a tool an agent runs asks it (runlog.py)
    codex_closed_flags()  the flags that keep every read-only `codex exec` call closed (no MCP servers, no AGENTS.md, no approval prompts, no hooks)
    codex_args(id)        the closed flags, model and thinking effort of a ChatGPT character as arguments for `codex exec`, and the provider for MetaCentrum
    second_codex_args(s)  the closed flags, model, thinking effort and provider of the second model for `codex exec`
    codex_env(family)     the environment of a Codex call: the MetaCentrum key for that family only
    codex_usage(stdout)   tokens in and out from the output of `codex exec --json`
    codex_problem()       None when Codex can be used, else a sentence saying what is missing
    claude_json(prompt, schema, ...)  one read-only call of Claude that returns JSON for a schema, with its model and tokens
    set_settings(cid, changes, was, family)   settings and, if given, another provider for one character, saved in one step
    family_problem(family, gemini_ok=False)   a sentence when privacy settings, role support or a missing provider stop a call. Only a Gemini runner passes gemini_ok.
    forbidden(family)     what the privacy settings alone say against a family, to ask again right before a call; None when nothing
    family_now(c)         (family, settings) a character runs on now: its own family, or its "fallback" with no settings when only the own family has a problem or is paused by a usage limit
    fallback_of(c)        the "fallback" of a character; Claude when the privacy settings forbid its own family and it names no other that they allow
    usable_fallback(c)    fallback_of(c) when it can be used, is not paused by a usage limit, and the privacy settings allow it, else None
    usage_paused(family)  True when state/usage_limits.json holds an active pause (reset_at > now) for family
    second_model()        the model of the reading check for flags and of the second derivation (second_model in lab.json)
"""
import fcntl
import json
import math
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager

import project
from project import CLAUDE_MODEL, LAB, ROOT, STATE

REGISTRY = os.path.join(LAB, "cast.json")
LOG_DIR = os.path.join(STATE, "log")
FIELDS = ("run", "who", "name", "asked", "started", "ended", "seconds", "status", "result", "link", "model", "tokens_in", "tokens_out", "tokens_total",
          "cost_usd", "verdict", "verdict_note", "blocked",   # blocked: how many of his own steps the Lab refused (the Archmage only)
          "sent_by", "because", "page",                      # who started the run, why in words, and the page it concerns (a path under pages/)
          "ruling", "reason",                                # how a review ended (see RULINGS in experiment.py), with one sentence of reason
          "blocking", "to_fix",                              # the Judge before a launch: the points that block it, and the notes to fix that do not
          "owner_note",                                      # the note for the owner: verdict, effect, todo, level (see ownernote.py)
          "asked_by", "thread",                              # an advisor's run: who asked (you, archmage, worker, a reviewer's id, terminal) and in which thread
          "via",                                             # which run asked the Lab to write the row (app/logbook.py): <kind>:<id>, or "unvouched"; None: the Lab itself
          "handoff")                                         # the Writer's chat: how much of the thread his provider was given as text, in words
EFFORTS = ("low", "medium", "high")
ADVISORS = {"librarian": "citations", "arithmancer": "proof", "duelist": "skeptic"}   # the name an advisor is asked by: its id in cast.json
SENT_BY = ("you", "archmage", "rule") + tuple(ADVISORS.values())   # an advisor sends Searchers
KEY = None   # the MetaCentrum key the server took out of its environment at start (server.serve); a tool run by itself reads its own
TIERS = (("main", "The main agent"), ("advisor", "The advisors"), ("worker", "The workers"), ("reviewer", "The reviewers"), ("voice", "The voices"))


def tier(c):
    """The tier of a character: main agent, advisor, worker, reviewer or voice. An entry of cast.json may name it
    ("tier"); otherwise it follows from the kind."""
    return c.get("tier") or {"main": "main", "worker": "worker", "searcher": "worker", "reviewer": "reviewer"}.get(c.get("kind"), "voice")


def advisors():
    """The advisors of this project, by id: the Librarian, the Arithmancer, then the Duelist."""
    reg = registry()
    return {cid: reg[cid] for cid in ADVISORS.values() if cid in reg and tier(reg[cid]) == "advisor"}


def in_bar(c):
    """Is this advisor's portrait in the bar? An entry of cast.json may say "in_bar": false (the Duelist): she is
    reached from her page and from a selected passage, not from the bar."""
    return c.get("in_bar", True) is not False


def resolve(who):
    """The ids of cast.json for a list of characters, each named by its id or by its name ("scribe" for the Scribe,
    "painter", "duelist", "arithmancer", "librarian", "hand"), in the order given; names not in the cast are left out."""
    reg, out = registry(), []
    by_name = {}
    for cid, c in reg.items():
        words = str(c.get("name") or "").lower().split()
        if words and words[0] in ("the", "a", "an"):
            words = words[1:]
        if words:
            by_name.setdefault(" ".join(words), cid)
    by_name.update({k: v for k, v in ADVISORS.items() if v in reg})
    for w in who or []:
        cid = w if w in reg else by_name.get(str(w).lower())
        if cid and cid not in out:
            out.append(cid)
    return out


def origin(who):
    """Who started a run of this character, as far as the environment says: {sent_by, because, turn}, or {}.
    The Lab's chat gives these variables to Claude Code, so every tool that the Archmage or one of his helpers
    runs in a turn sees them: LAB_SENT_BY (archmage), LAB_TURN (the turn of the chat), LAB_BECAUSE (a reason in words)
    and LAB_SUMMON (the character the owner asked for from its page in this turn: that one was sent by "you").
    A reviewer that the Lab started by a rule gets LAB_SENT_BY=rule, the name of the rule in LAB_BECAUSE, and the id of
    its entry in the queue of rule runs in LAB_RULE_RUN, by which the server finds its record afterwards. A job sent with
    tools/send.py carries LAB_SENT_BY and LAB_TURN of the one who sent it, and its id in LAB_JOB."""
    sent = os.environ.get("LAB_SENT_BY")
    if sent not in SENT_BY:
        return {}
    turn = os.environ.get("LAB_TURN") or None
    if who and os.environ.get("LAB_SUMMON") == who:
        return dict(sent_by="you", because="asked for from its page", turn=turn)
    return dict(sent_by=sent, because=os.environ.get("LAB_BECAUSE") or None, turn=turn, rule_run=os.environ.get("LAB_RULE_RUN") or None, job=os.environ.get("LAB_JOB") or None)


def registry():
    try:
        with project.SETTINGS_LOCK:
            fd = os.open(REGISTRY, os.O_RDONLY | os.O_NONBLOCK)
            with os.fdopen(fd, encoding="utf-8") as f:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    return {}
                items = json.load(f)["cast"]
    except (OSError, ValueError, KeyError):
        return {}
    return {c["id"]: c for c in items if re.fullmatch(r"[a-z]+", str(c.get("id", "")))}


@contextmanager
def state_lock(path):
    """Lock a private, regular file without truncating it or following a link."""
    if not project.writable(path):
        raise PermissionError(f"Unsafe lock path: {path}")
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise OSError(f"Invalid lock file: {path}")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def read_state(path, kind):
    """Only a missing file initializes empty state. A failed read must stop updates."""
    from agy_stream import unique_keys
    for _ in range(10):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        except FileNotFoundError:
            return kind()
        st = os.fstat(fd)
        if st.st_nlink:
            break
        os.close(fd)   # no link left: write_atomic replaced it since the open, which is no damage, so the new one is opened
    else:
        raise ValueError("The state file was replaced at every look")
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("Expected a regular state file with one link")
        try:
            data = json.load(f, object_pairs_hook=unique_keys, parse_constant=no_constant)
        except RecursionError as exc:
            raise ValueError("State is nested too deeply") from exc
    if not isinstance(data, kind):
        raise ValueError(f"Expected a JSON {kind.__name__}")
    return data


def write_atomic(path, text):
    if not project.writable(path):
        raise PermissionError(f"{path} lies outside the project, through a link or a .. in a name; nothing was written")
    path = os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(path))), os.path.basename(path))   # the folder writable() judged
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
    with os.fdopen(fd, "wb") as f:
        f.write(text if isinstance(text, bytes) else text.encode("utf-8"))
    os.replace(tmp, path)


def set_settings(cid, changes, was, family=None):
    """Change settings of one character in cast.json, never a path, and with family also its provider: its model goes then,
    since a name of one family means nothing to another, and so does a fallback that would now be the family itself. Read and
    written as one step under a lock, so two saves at once both hold. was: its family as the caller read it and judged the
    changes by; False, and nothing is saved, when that is no longer its family."""
    os.makedirs(STATE, exist_ok=True)
    with state_lock(os.path.join(STATE, "cast.json.lock")):
        data = json.load(open(REGISTRY, encoding="utf-8"))
        c = next((c for c in data["cast"] if c["id"] == cid), None)
        if c is None or c.get("family") != was:
            return False
        c.setdefault("settings", {}).update(changes)
        if family:
            c["family"], c["settings"]["model"] = family, ""
            if c.get("fallback") == family:
                del c["fallback"]
        write_atomic(REGISTRY, json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    return True


# ------------------------------------------------------------------ lessons: one bullet per lesson, with its date
def lessons(cid):
    c = registry().get(cid)
    if not c or not c.get("lessons"):
        return []
    try:
        lines = open(os.path.join(ROOT, c["lessons"]), encoding="utf-8").read().splitlines() if os.path.realpath(os.path.join(ROOT, c["lessons"])).startswith(os.path.realpath(ROOT) + os.sep) else []
    except OSError:
        return []
    return [ln[2:].strip() for ln in lines if ln.startswith("- ") and ln[2:].strip()]


def lessons_text(cid):
    ls = lessons(cid)
    if not ls:
        return ""
    return "Lessons from earlier runs, written down by the owner of the project. Follow them:\n" + "\n".join("- " + x for x in ls)


# ------------------------------------------------------------------ the log: one JSON line per run, kept for good
def new_run():
    return uuid.uuid4().hex[:12]


def log_path(cid):
    if not re.fullmatch(r"[a-z]+", cid or ""):
        raise ValueError("not a character: " + repr(cid))
    return os.path.join(LOG_DIR, cid + ".jsonl")


def log_read(cid):
    out = []
    try:
        for ln in open(log_path(cid), encoding="utf-8"):
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
    except (OSError, ValueError):
        pass
    return out


def lab_review(row):
    """External reports are for display only. Older Lab records predate the via field."""
    return not row.get("outside") and row.get("via") != "unvouched"


def review_log(cid):
    """Review records eligible for decisions, distinct from the full History on the character's page."""
    return [r for r in log_read(cid) if lab_review(r)]


def record(**kw):
    """A log record with every field present; what is not known stays None."""
    r = {k: None for k in FIELDS}
    r.update({k: v for k, v in kw.items() if v is not None or k in FIELDS})
    if r["started"] is not None and r["ended"] is not None and r["seconds"] is None:
        r["seconds"] = round(r["ended"] - r["started"], 1)
    if r["verdict"] is None:
        r["verdict"] = "none"
    return r


def log_put(rec):
    """Append a record, or replace the one with the same run id. Safe against two processes writing at once."""
    return log_change(rec["who"], rec["run"], lambda old: dict(old or {}, **rec), add=True)


def log_change(cid, run, fn, add=False):
    """Apply fn to the record of a run and write the log back. Returns the new record, or None if there is no such run.
    Nothing damaged is lost by it, since automatic work waits for the owner to see it (app/budget.py): a line that is no
    record stays as it is, and a log that cannot be read is left alone (OSError)."""
    path = log_path(cid)
    os.makedirs(LOG_DIR, exist_ok=True)
    with state_lock(path + ".lock"):
        new, line = None, lambda r: json.dumps(r, ensure_ascii=False).encode("utf-8")
        try:
            with open(path, "rb") as f:
                lines = [ln.rstrip(b"\n") for ln in f]
        except FileNotFoundError:
            lines = []
        except OSError as e:   # said here: some callers go on without their row
            print(f"The log {cid}.jsonl cannot be read, so the run {run} was not written to it: {e!r}", file=sys.stderr, flush=True)
            raise
        for i, ln in enumerate(lines):
            try:
                r = json.loads(ln)
            except (ValueError, RecursionError):
                continue
            if isinstance(r, dict) and r.get("run") == run:
                new = fn(r)
                lines[i] = line(new)
        if new is None:
            if not add:
                return None
            new = fn(None)
            lines.append(line(new))
        write_atomic(path, b"".join(ln + b"\n" for ln in lines))
    return new


def log_merge(old, new):
    """The record old (or None) with what new says: a None in new changes nothing, apart from "ended"."""
    return record(**dict({k: v for k, v in (old or {}).items() if v is not None}, **{k: v for k, v in new.items() if v is not None or k in ("ended",)}))


# ------------------------------------------------------------------ ChatGPT characters run through `codex exec`
def private_notice(cid, family, prompt):
    if prompt and family in (*CODEX_FAMILIES, "gemini") and project.config()["private_words"] and re.fullmatch(r"[a-z0-9_-]+", cid):
        # The owner sees the provider once per page. Only the marker's time is needed across processes.
        try:
            import commit
            if commit.guard().private_word(prompt, LAB, ""):
                write_atomic(os.path.join(STATE, f"notice-{family}-{cid}"), "")
        except (OSError, ValueError, AttributeError):
            pass   # a broken list blocks web searches, never a provider


def codex_closed_flags():
    """Flags that keep every closed read-only `codex exec` call starting the same closed way:
    no MCP servers, no project docs (AGENTS.md), no approval prompts, and no hooks."""
    return [
        "-c", "mcp_servers={}",
        "-c", "project_doc_max_bytes=0",
        "-c", 'approval_policy="never"',
        "-c", "features.hooks=false",
    ]


def codex_args(cid, effort=None, s=None, family=None):
    if s is None:   # a caller that chose the family passes it and its settings, so both come from one reading
        family, s = family_now(registry().get(cid) or {})
    elif family is None:   # settings alone would lose the provider, and a MetaCentrum character's text would go to OpenAI
        raise ValueError("codex_args: settings were passed without their family")
    out, model, eff = list(codex_closed_flags()), str(s.get("model") or ""), effort or s.get("effort")
    out += ["-c", 'model_provider="metacentrum"'] if family == "metacentrum" else []   # a provider of that name in ~/.codex/config.toml, which reads METACENTRUM_API_KEY
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model):   # a name that begins with a dash would be an option
        out += ["-m", model]
    if eff in EFFORTS:
        out += ["-c", f'model_reasoning_effort="{eff}"']
    return out + codex_web()


def second_codex_args(second, effort=None):
    """Arguments for the second model's closed read-only `codex exec` call."""
    out = list(codex_closed_flags())
    model = str((second or {}).get("model") or "")
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model):
        out += ["-m", model]
    if effort in EFFORTS:
        out += ["-c", f'model_reasoning_effort="{effort}"']
    if (second or {}).get("family") == "metacentrum":
        out += ["-c", 'model_provider="metacentrum"']
    return out + codex_web()


def codex_web():
    """The arguments that turn Codex's own web search off when lab.json lists private_words: the guard, which keeps those words
    out of Claude Code's searches, does not see one of Codex. Also for a list that is not one: it may have held words."""
    cfg = project.config()
    return ["-c", 'web_search="disabled"'] if cfg["private_words"] or any(p.startswith("private_words ") for p in cfg.get("problems") or []) else []


_CODEX = dict(t=0, problem=None)


def codex_problem(fresh=False):
    """None when the Codex command line is installed and signed in; else one sentence for the person. Asked at most once a minute."""
    if fresh or time.time() - _CODEX["t"] > 60:
        problem = None
        if not shutil.which("codex"):
            problem = "Codex is not installed on this computer. Install the Codex command line and sign in with `codex login`."
        else:
            try:
                r = subprocess.run(["codex", "login", "status"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL, env=codex_env("chatgpt"))
                if r.returncode != 0:
                    problem = "Codex is installed but not signed in. Run `codex login` in a terminal."
            except (OSError, subprocess.TimeoutExpired):
                problem = "Codex did not answer when asked whether it is signed in."
        _CODEX.update(t=time.time(), problem=problem)
    return _CODEX["problem"]


def codex_env(family):
    """The environment of a Codex call for a character of this family: the MetaCentrum key for that family only."""
    env, key = {k: v for k, v in os.environ.items() if k != "METACENTRUM_API_KEY"}, KEY or os.environ.get("METACENTRUM_API_KEY")
    return dict(env, METACENTRUM_API_KEY=key) if family == "metacentrum" and key else env


def codex_model(cid, s=None):
    """The model named in the settings, or None when Codex chooses (it does not report which in its JSON output)."""
    m = str((family_now(registry().get(cid) or {})[1] if s is None else s).get("model") or "")
    return m or None


def codex_usage(stdout):
    """(tokens in, tokens out) summed over the turns of one `codex exec --json` call; (None, None) if it reported none.
    Tokens in include what was read from the cache; tokens out include the tokens spent on thinking."""
    tin = tout = None
    for ln in (stdout or "").splitlines():
        try:
            ev = json.loads(ln)
        except (ValueError, RecursionError):
            continue
        u = ev.get("usage") if isinstance(ev, dict) and ev.get("type") == "turn.completed" else None
        if isinstance(u, dict):
            incoming, outgoing = u.get("input_tokens", 0), u.get("output_tokens", 0)
            if all(type(n) is int and 0 <= n <= sys.maxsize for n in (incoming, outgoing)):
                tin = (tin or 0) + incoming
                tout = (tout or 0) + outgoing
    return tin, tout


CODEX_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def codex_session_id(stdout):
    """The thread/session id reported by `codex exec --json`, or None when absent or invalid."""
    sid = None
    for ln in (stdout or "").splitlines():
        try:
            ev = json.loads(ln)
        except (ValueError, RecursionError):
            continue
        if not isinstance(ev, dict):
            continue
        cand = ev.get("thread_id") or ev.get("session_id")
        if isinstance(cand, str) and CODEX_SESSION_ID.fullmatch(cand):
            sid = cand
            if ev.get("type") == "thread.started":
                break
    return sid


def codex_error(stdout, stderr=""):
    """The last error that `codex exec --json` reported, as one line."""
    msg = ""
    for ln in (stdout or "").splitlines():
        try:
            ev = json.loads(ln)
        except (ValueError, RecursionError):
            continue
        if isinstance(ev, dict) and ev.get("type") in ("error", "turn.failed"):
            error = ev.get("error")
            detail = error.get("message") if isinstance(error, dict) else error
            msg = next((v for v in (ev.get("message"), detail) if isinstance(v, str) and v), msg)
    return (msg or ((stderr or "").strip().splitlines() or ["no answer"])[-1])[:300]


# ------------------------------------------------------------------ one read-only call of Claude that returns JSON
def fits(value, schema):
    """The value when it has the form of the JSON schema (the parts of JSON Schema used in the Lab: type, required, enum,
    properties, items), else None. An entry of a list that does not fit is left out and the others are kept."""
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict) or any(k not in value for k in schema.get("required", [])):
            return None
        out = {}
        for k, s in schema.get("properties", {}).items():
            if k in value:
                out[k] = fits(value[k], s)
                if out[k] is None:
                    return None
        return out
    if kind == "array":
        return [x for x in (fits(v, schema.get("items", {})) for v in value) if x is not None] if isinstance(value, list) else None
    if (kind == "string" and not isinstance(value, str)) or (kind == "boolean" and not isinstance(value, bool)) or ("enum" in schema and value not in schema["enum"]):
        return None
    return value


def claude_problem():
    """None when the claude command line is installed; else one sentence for the person. Whether it is signed in shows at the first call."""
    return None if shutil.which("claude") else "The claude command line is not installed on this computer."


CODEX_FAMILIES = ("chatgpt", "metacentrum")   # both run through `codex exec`
VOICE_FAMILIES = ("claude", *CODEX_FAMILIES)   # a missing family means chatgpt
FAMILIES = (*VOICE_FAMILIES, "gemini")
CLAUDE_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\[\]-]{0,59}")
CLAUDE_MODELS = ("opus", "sonnet", "haiku")   # the aliases offered in the menu of a chat (app/chat_pick.py)
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")   # what `claude --effort` takes: offered where only Claude can be picked


def forbidden(family):
    """What the privacy settings in lab.json say against this family, as a sentence, or None. No command line is asked, so a
    caller that did something slow after family_problem asks it again right before the call. private_words is no part of it:
    those words are kept out of web searches (app/guard.py, codex_web) and commit messages, not from a provider."""
    cfg = project.config()
    if cfg["private_images"]: return project.image_refusal()   # no family at all: its images may reach neither Claude nor ChatGPT
    if cfg["private"] and family != "claude":
        return "This project is private: only Claude is used."
    return None


class ProviderBlocked(ValueError):
    """Privacy changed while the caller prepared its command."""


def provider_start(family, cmd, *, before_start=None, **kwargs):
    """Serialize only the last privacy check and process creation with Settings and lab repair."""
    folder = os.open(project.LAB, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        # The same order as Settings. A Writer or reviewer running in another interpreter
        # shares the directory lock, while the cache and thread lock belong to one process.
        fcntl.flock(folder, fcntl.LOCK_SH)
        with project.SETTINGS_LOCK:
            if not os.path.samestat(os.fstat(folder), os.stat(project.LAB)):
                raise ProviderBlocked("The Lab folder changed before launch.")
            project._CACHE["mtime"] = None
            if why := forbidden(family):
                raise ProviderBlocked(why)
            if before_start:
                before_start()   # Writer snapshots may have lost their outside read grant
            if family == "claude":
                # Includes calls with no settings file. An inherited 0 forces memory on.
                kwargs["env"] = dict(kwargs["env"] if kwargs.get("env") is not None else os.environ, CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")
            return subprocess.Popen(cmd, **kwargs)
    finally:
        os.close(folder)


def provider_text(cmd, *, family, env, cwd=None, prompt=None, timeout=None, before_start=None, notice=None):
    """One synchronous provider request. Never hold the launch locks while sending or waiting.
    notice=(role, text) covers prompts passed by argument as well as standard input."""
    with provider_start(family, cmd, before_start=before_start, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        stdin=subprocess.DEVNULL if prompt is None else subprocess.PIPE) as proc:
        try:
            if notice:
                role, text = notice
                private_notice(role, family, text)
            out, err = proc.communicate(prompt, timeout=timeout)
        except BaseException:
            proc.kill()
            raise
        return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def voice_families(c):
    if c.get("kind") == "reviewer":
        import engines
        return engines.families(c)
    return FAMILIES if c.get("id") in ("owl", "herald") else VOICE_FAMILIES


def family_problem(family, gemini_ok=False):
    family = "chatgpt" if family in (None, "") else family   # only a missing or empty family means chatgpt
    if project.config()["private_images"]: return project.image_refusal()
    if not registry():   # a cast.json that cannot be read says nothing of who runs on what: nothing is sent on a guess
        return "The Lab cannot read cast.json, so nothing was sent."
    if why := forbidden(family):
        return why
    if family == "gemini":
        if not gemini_ok:
            return "The family 'gemini' runs only as the second model, the owl or the Herald, so nothing was sent."
        import agy
        return agy.problem()
    if family not in FAMILIES:
        return f"The family {family!r} is not one the Lab knows (\"claude\", \"chatgpt\", \"metacentrum\" or \"gemini\"), so nothing was sent."
    if family == "metacentrum" and not codex_problem() and "METACENTRUM_API_KEY" not in codex_env("metacentrum"):
        return "METACENTRUM_API_KEY is not set in the environment the Lab was started from."
    return (claude_problem() if family == "claude" else codex_problem()) or forbidden(family)   # again: asking Codex takes seconds, and the settings may change meanwhile


USER_SETTINGS = os.path.expanduser("~/.claude/settings.json")   # by ~, as the child finds it: child_env strips the CLAUDE* variables


def no_constant(name):
    raise ValueError(f"{name} is not JSON")


def settings_file(path):
    """A settings file of Claude Code as a dict, {} when there is none. One that is there and cannot be read as JSON
    (a comment, a trailing comma, NaN, not UTF-8, not an object, not a regular file) raises ValueError naming it: its
    deny rules would be lost. Every starter of an agent reads the person's files with it, claude_json too."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)   # a pipe in its place is not waited on
        with open(fd, encoding="utf-8-sig") as f:   # a byte order mark is still JSON to Claude Code
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("not a regular file")
            d = json.load(f, parse_constant=no_constant)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as e:   # RecursionError: a deeply nested file
        raise ValueError(f"{path} cannot be read as a settings file ({type(e).__name__}), so the Lab starts no agent, which would run without its rules. Correct the file or remove it.") from None
    if not isinstance(d, dict):
        raise ValueError(f"{path} is not a settings file (not a JSON object), so the Lab starts no agent, which would run without its rules. Correct the file or remove it.")
    return d


def usage_paused(family, now=None):
    """True when state/usage_limits.json records an active usage-limit pause (`reset_at > now`) for `family`.
    Tolerates missing, symlinked, or corrupt state files and never imports app/server.py."""
    fam = str(family or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", fam):
        return False
    now = time.time() if now is None else float(now)
    path = os.path.join(project.STATE, "usage_limits.json")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            return False
        with os.fdopen(fd, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError, RecursionError):
        return False
    if not isinstance(raw, dict):
        return False
    entry = raw.get(fam)
    if not isinstance(entry, dict):
        return False
    until = entry.get("reset_at")
    if until is None:
        until = entry.get("until")
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)  # noqa: E731
    made = entry.get("recorded_at")
    made = min(made, st.st_mtime) if number(made) else st.st_mtime
    # at most seven days from when it was recorded, as app/usage_resume.py reads it (_clean_map, MAX_COOLDOWN, CLOCK_SKEW)
    return number(until) and made <= now + 3600 and min(until, made + 7 * 86400) > now


def fallback_of(c, *, gemini_ok=False):
    """The "fallback" of a character. Where the privacy settings forbid its own family and it names none, or one they forbid
    too, it is Claude: the owner forbade the provider, not the character. An unknown fallback is ignored."""
    allowed = FAMILIES if gemini_ok else voice_families(c)
    family = "chatgpt" if c.get("family") in (None, "") else c["family"]
    if family not in allowed:
        return None
    fb = c.get("fallback") if c.get("fallback") in allowed else None
    return "claude" if family != "claude" and forbidden(family) else fb


def usable_fallback(c, *, gemini_ok=False):
    """The fallback of a character (fallback_of) when it is another family that has no problem, is not paused by a usage
    limit, and that the project's privacy settings allow, else None. Every switch to another family asks here, whatever
    the reason for it."""
    gemini_ok = gemini_ok or "gemini" in voice_families(c)
    family, fb = c.get("family"), fallback_of(c, gemini_ok=gemini_ok)
    family = "chatgpt" if family in (None, "") else family
    return None if not fb or fb == family or usage_paused(fb) or family_problem(fb, gemini_ok=gemini_ok) else fb


def family_now(c, *, gemini_ok=False):
    """A model named for one family is not one the other knows: a fallback runs on its default model. The fallback's
    problem is asked too, so a private project never falls back to ChatGPT or MetaCentrum
    (whether claude can be used depends on the PATH of the caller). A family these settings forbid gives
    way to Claude without a fallback named (fallback_of): the owl, the Herald, the briefing, the Writer and the second
    model all ask here. When the primary family is paused by a usage limit in state/usage_limits.json and a healthy,
    unpaused, allowed fallback is configured, it routes to `(fallback, {})`; otherwise it stays on the primary family
    so existing pause/retry behavior holds. The rule run of a reviewer does not take it (engines.rule_cmd)."""
    gemini_ok = gemini_ok or "gemini" in voice_families(c)
    family, fb = c.get("family"), fallback_of(c, gemini_ok=gemini_ok)
    family = "chatgpt" if family in (None, "") else family   # as in family_problem: any other value is refused there
    if fb == "claude" and family != fb and forbidden(family) and not forbidden(fb):   # also when claude is missing: family_problem then names that, the real cause
        return fb, {}
    if fb and fb != family:
        if usage_paused(family):
            if usable_fallback(c, gemini_ok=gemini_ok):
                return fb, {}
        elif family_problem(family, gemini_ok=gemini_ok) and usable_fallback(c, gemini_ok=gemini_ok):   # its own family is asked first, and only when there is a fallback: asking Codex takes seconds
            return fb, {}
    return family, c.get("settings") or {}


def reader_guard():
    """The guard.py a read-only call of Claude runs under: the app's own, or where the project is the Lab itself (lab_is_project),
    whose agents may edit that, the copy that server.guard_install made and named in LAB_GUARD_COPY (none with --dev)."""
    try:   # not config(), which leaves the key out
        with open(project.CONFIG, encoding="utf-8") as f:
            own = json.load(f).get("lab_is_project") is True
    except (OSError, ValueError, AttributeError):
        own = False
    return own and os.environ.get("LAB_GUARD_COPY") or os.path.join(project.APP, "app", "guard.py")


def claude_json(prompt, schema=None, model=None, effort=None, read=False, timeout=300, deny=(), *, before_start=None):
    """One call of `claude -p` that changes nothing and keeps no session. Returns a dict: answer (an object of the form of
    the schema, or the text when no schema is given; None when there is none), error (in words, or None), model (the one
    that answered), tokens_in, tokens_out. It never raises. With read, it runs at the top of the project with the tools
    that only read, under the guard's profile reader (app/guard.py), which keeps them inside the project; without, in
    an empty folder with no tools, so that it sees nothing but the prompt. --safe-mode leaves out CLAUDE.md, the hooks
    of settings files, plugins and MCP servers: the call gets the brief it is given and nothing else; the guard's hook,
    given with --settings, must still run, or the answer is dropped. deny: permission deny rules it reads under too."""
    out = dict(answer=None, error=None, model=model or CLAUDE_MODEL, tokens_in=None, tokens_out=None)
    if project.config()["private_images"]: return dict(out, error=project.image_refusal())   # asked here too, for callers that start Claude without family_problem
    if not re.match(r"[A-Za-z0-9]", str(out["model"])):   # after --model, a name that begins with a dash would be an option
        return dict(out, error=f"{str(out['model'])[:60]!r} is not the name of a model")
    try:   # Claude Code loads the person's files itself and drops one it cannot read, deny rules and all
        settings_file(USER_SETTINGS); settings_file(USER_SETTINGS.removesuffix(".json") + ".local.json")
    except ValueError as e:
        return dict(out, error=str(e))
    tools = "Read,Grep,Glob" if read else ""
    cmd = ["claude", "-p", "--safe-mode", "--model", out["model"], "--tools", tools, "--permission-mode", "dontAsk", "--no-session-persistence", "--output-format", "json"]
    cmd += (["--allowed-tools", tools] if read else []) + (["--effort", effort] if effort in EFFORTS else []) + (["--json-schema", json.dumps(schema)] if schema else [])
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") and k != "METACENTRUM_API_KEY"}   # a call from inside Claude Code is otherwise refused as nested, and CLAUDE_CONFIG_DIR would load files other than the ones read above; the key is for Codex only
    empty = tempfile.mkdtemp(prefix="lab-claude-")   # without read the folder it runs in; with read the guard's notes
    notes = os.path.join(empty, "guard.jsonl")
    try:   # the prompt goes in on standard input: one argument of a command may hold 128 KB only
        if read:   # as server.arch_guard builds it: a hook that fails blocks the call
            hook = dict(type="command", command=" ".join(shlex.quote(x) for x in (sys.executable, reader_guard(), ROOT, project.LABREL, notes, "reader")) + " || exit 2", timeout=30)
            settings = os.path.join(empty, "settings.json")   # in the folder of the owner's own: every account sees a command line (ps)
            with os.fdopen(os.open(settings, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as f:
                json.dump(dict(autoMemoryEnabled=False, disableSkillShellExecution=True, hooks=dict(PreToolUse=[dict(matcher="*", hooks=[dict(hook, onFailure="block")])], SessionStart=[dict(hooks=[hook])]), **(dict(permissions=dict(deny=list(deny))) if deny else {})), f)
            cmd += ["--settings", settings, "--strict-mcp-config"]
        r = provider_text(cmd, family="claude", prompt=prompt, timeout=timeout, cwd=ROOT if read else empty, env=env, before_start=before_start)
        armed = not read or os.path.exists(notes) and '{"armed": true' in open(notes, encoding="utf-8").read()
    except ProviderBlocked as e:
        return dict(out, error=str(e))
    except FileNotFoundError:
        return dict(out, error=claude_problem() or "the claude command line could not be started")
    except subprocess.TimeoutExpired:
        return dict(out, error=f"no answer within {timeout} seconds")
    except (OSError, ValueError) as e:
        return dict(out, error=repr(e)[:300])
    finally:
        shutil.rmtree(empty, ignore_errors=True)
    from agy_stream import unique_keys
    try:
        ev = json.loads((r.stdout or "").strip().rsplit("\n", 1)[-1], object_pairs_hook=unique_keys, parse_constant=no_constant)
    except json.JSONDecodeError:
        ev = None
    except (ValueError, RecursionError):
        return dict(out, error="Claude returned ambiguous or invalid JSON.")
    if not isinstance(ev, dict):
        return dict(out, error=((r.stderr or r.stdout or "").strip().splitlines() or ["no answer"])[-1][:300])
    mu, u = ev.get("modelUsage") or {}, ev.get("usage") or {}
    def counts(row, fields):
        return isinstance(row, dict) and all(type(row.get(k, 0)) is int and 0 <= row.get(k, 0) <= sys.maxsize for k in fields)

    if mu and isinstance(mu, dict) and all(counts(row, ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "outputTokens")) for row in mu.values()):
        out["model"] = max(mu, key=lambda m: mu[m].get("outputTokens") or 0)
        out["tokens_in"] = sum((m.get(k) or 0) for m in mu.values() for k in ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens"))
        out["tokens_out"] = sum(m.get("outputTokens") or 0 for m in mu.values())
    elif u and counts(u, ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")):
        out["tokens_in"] = sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        out["tokens_out"] = u.get("output_tokens") or 0
    text = str(ev.get("result") or "").strip()
    said = ((r.stderr or "").strip().splitlines() or [""])[-1]   # when the answer says nothing, the reason may be what it printed on the side
    if ev.get("is_error"):
        return dict(out, error=(text or str(ev.get("subtype") or said or "it ended with an error"))[:300])
    if not armed and (text or ev.get("structured_output") is not None):   # Claude Code did not load the guard: what it read is not known, so the answer is not used
        return dict(out, error="the Lab's check of the steps could not be switched on")
    if r.returncode:   # A result printed before a failed exit may be a partial draft.
        return dict(out, error=(said or f"Claude exited with status {r.returncode}.")[:300])
    if not schema:
        return dict(out, answer=text or None, error=None if text else (said or "the answer was empty")[:300])
    got = ev.get("structured_output")
    if got is None:
        try:
            got = json.loads(text, object_pairs_hook=unique_keys, parse_constant=no_constant)
        except (ValueError, RecursionError):
            pass
    got = fits(got, schema)
    return dict(out, answer=got, error=None if got is not None else "the answer did not have the form that was asked for")


# ------------------------------------------------------------------ the second model: the calls that belong to no character
def second_model():
    """{"family": "chatgpt" | "claude" | "metacentrum" | "gemini", "model": name or ""} from lab.json; ChatGPT through Codex when it is not set.
    Its "fallback", with the default model, when only its own family has a problem (family_now)."""
    s = project.config()["second_model"]
    family = family_now(s, gemini_ok=True)[0]
    return s if family == s["family"] else dict(family=family, model=CLAUDE_MODEL if family == "claude" else "")


def second_words(s=None):
    """The second model (s as second_model() gave it, or the setting now) as the subject of a sentence: "the ChatGPT model", or "Claude (claude-opus-5-6)"."""
    s = s or second_model()
    if s["family"] == "gemini":
        return "Gemini" + (f" ({s['model']})" if s["model"] else "")
    return f"Claude ({s['model']})" if s["family"] == "claude" else ("the MetaCentrum model" if s["family"] == "metacentrum" else "the ChatGPT model") + (f" ({s['model']})" if s["model"] else "")


if __name__ == "__main__":
    for cid, c in registry().items():
        print(f"{cid:16s}{c['name']:18s}{len(log_read(cid)):4d} runs  {len(lessons(cid)):3d} lessons  {time.strftime('%H:%M')}")
