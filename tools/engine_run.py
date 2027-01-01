"""A reviewer that runs on an engine other than Claude Code answers once, in a schema, and the Lab records it.

    REVIEW_SCHEMA               the answer: every field required, none other (empty strings and lists for what is not given)
    record(cid, item, answer)   record the answer of the reviewer `cid` for the rule run `item`: the report, the findings
                                (commit.py finding) and the end of the work (work.py done). Returns None, or the error in words.
    main(argv)                  engine_run.py <family> <id> <rule run id>: the server's command for a reviewer off Claude.
                                One read-only Codex or Gemini call, then record(); it prints an init and a result
                                line as Claude Code's stream-json does, so that the server closes the run as any other.

The answer must fit the schema exactly. report_file names a new .md file directly in pages/reviews, or in the folder
of the experiment when the item's page is one. Any other answer is refused whole, and nothing is recorded. The tools
run as in a rule run the server starts (LAB_SENT_BY=rule, LAB_RULE_RUN=<the item's id>), so the entries land in it.
"""
from functools import partial
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import cast
import commit
import experiment
import engines
import ownernote
import project
import rules
from project import PAGES, ROOT

TOOLS = os.path.dirname(os.path.abspath(__file__))
MAX_TEXT, MAX_REPORT, MAX_ITEMS = 2000, 200000, 20   # characters of a field, of the report; points or findings in a list
_S = dict(type="string")
FINDING = dict(type="object", additionalProperties=False, required=["title", "where", "size", "results", "what", "fix", "copies"],
               properties=dict(title=_S, where=_S, size=dict(type="string", enum=list(commit.SIZES)), results=dict(type="string", enum=["yes", "no"]),
                               what=_S, fix=_S, copies=dict(type="boolean")))
REVIEW_SCHEMA = dict(type="object", additionalProperties=False,
                     required=["name", "ruling", "reason", "verdict", "effect", "todo", "level", "blocking", "to_fix", "say", "report_file", "report", "findings"],
                     properties=dict(name=_S, ruling=dict(type="string", enum=list(experiment.RULINGS) + [""]), reason=_S, verdict=_S, effect=_S, todo=_S,
                                     level=dict(type="string", enum=list(ownernote.LEVELS) + [""]), blocking=dict(type="array", items=_S),
                                     to_fix=dict(type="array", items=_S), say=_S, report_file=_S, report=_S, findings=dict(type="array", items=FINDING)))

NO_TOOLS = ("You run without the Lab's tools and change no file: do not call work.py, commit.py or any other command. "
            "Read what you need, then give your whole answer once, in the JSON schema you are given; give a reason for every ruling and leave empty what does not apply.")


def run(argv, env=None):
    """Run a tool of the Lab; None, or the tail of its stderr when it refused."""
    try:
        p = subprocess.run([sys.executable] + argv, capture_output=True, text=True, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        return f"{os.path.basename(argv[0])} could not be run: {e}"
    return None if p.returncode == 0 else (p.stderr.strip() or p.stdout.strip())[-800:] or f"{argv[0]} failed"


def bad(v, s, at="the answer"):
    """Why `v` is not exactly of the schema `s` (no other keys, no other types, within the bounds), or None."""
    if s["type"] == "object":
        if type(v) is not dict or set(v) != set(s["required"]):
            return f"{at} is not an object with exactly the keys {', '.join(s['required'])}"
        return next(filter(None, (bad(v[k], s["properties"][k], f"{at}.{k}") for k in s["required"])), None)
    if s["type"] == "array":
        if type(v) is not list or len(v) > MAX_ITEMS:
            return f"{at} is not a list of at most {MAX_ITEMS}"
        if s["items"]["type"] == "string" and "" in v:
            return f"{at} contains an empty point"
        return next(filter(None, (bad(x, s["items"], f"{at}[{i}]") for i, x in enumerate(v))), None)
    if s["type"] == "boolean":
        return None if type(v) is bool else f"{at} is not true or false"
    # Reject findings that commit.py would silently truncate.
    n = MAX_REPORT if at == "the answer.report" else {"title": 200, "where": 300}.get(at.rpartition(".")[2], MAX_TEXT)
    if type(v) is not str or len(v) > n:
        return f"{at} is not a text of at most {n} characters"
    # a control character fails the tools later (NUL) or hides in the page; a blank text is neither given nor empty
    if re.search(r"[\x00-\x08\x0b-\x1f\ud800-\udfff]", v) or v and not v.strip() or not v.strip() and at.endswith((".title", ".where", ".what")):
        return f"{at} is blank or holds an invalid character"
    return None if v in s.get("enum", [v]) else f"{at} is not one of {', '.join(map(repr, s['enum']))}"


def builder_report_required(cid, item):
    return cid == "maintainability" and item.get("because") in (commit.RULE_COMMIT, commit.RULE_DAILY)


def record(cid, item, answer):
    # the answer is text of a model that read pages anyone may have written: checked whole before anything is written
    why = bad(answer, REVIEW_SCHEMA) or (None if item.get("id") else "the rule run has no id")
    if not why and answer["findings"] and cid != "maintainability":
        why = "only the Builder files findings"
    # what work.py done would refuse, refused here before anything is written (the Chatelaine alone closes without a ruling)
    a = answer if not why else {}
    note = [a[k] for k in ownernote.FIELDS] if a else []
    if a and not a["ruling"] and cid != "steward":
        why = "the answer has no ruling"
    elif a and a["ruling"] and not a["reason"]:
        why = "the ruling needs a reason"
    elif a and a["ruling"] in experiment.BEFORE and cid != "referee":
        why = f"only the Judge rules {a['ruling']!r}"
    elif a and (a["blocking"] or a["to_fix"]) and a["ruling"] not in experiment.BEFORE:
        why = "blocking points and notes to fix go with \"may launch\" or \"not yet\""
    elif a and (a["ruling"] == "not yet") != bool(a["blocking"]) and a["ruling"] in experiment.BEFORE:
        why = "\"not yet\" needs a blocking point, and \"may launch\" takes none"
    elif any(note) and ownernote.problems(ownernote.make(*note)):
        why = "the note for the owner is not kept: " + " ".join(ownernote.problems(ownernote.make(*note)))
    elif a and bool(a["report"]) != bool(a["report_file"]):
        why = "a report needs a file name, and a file name a report"
    elif a and builder_report_required(cid, item) and not a["report"]:
        why = "a queued Builder review needs a report and a file name"
    rel = answer["report_file"] if not why else ""
    folder, _, name = rel.rpartition("/")
    exp = experiment.name_of(item.get("page"))
    if rel and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.md", name) or name.lower() in ("index.md", "short.md")
                or folder not in ["reviews"] + (["experiments/" + exp] if exp else [])
                or os.path.realpath(os.path.join(PAGES, folder)) != os.path.join(os.path.realpath(PAGES), folder)
                # a name that differs only in case from one there is the same file on macOS
                or os.path.isdir(os.path.join(PAGES, folder)) and name.lower() in map(str.lower, os.listdir(os.path.join(PAGES, folder)))):
        why = f"the report {rel!r} is not a new .md file directly in pages/reviews or in the folder of the experiment"
    if why:
        return f"{why}; nothing was recorded"
    real = os.path.join(PAGES, folder, name)
    # the tools run as in a rule run the server starts, whatever this process carries
    rid = str(item["id"])
    env = {k: v for k, v in os.environ.items() if k not in ("LAB_TURN", "LAB_SUMMON", "LAB_JOB")}
    env.update(LAB_SENT_BY="rule", LAB_RULE_RUN=rid, LAB_BECAUSE=str(item.get("because") or ""))
    # work.py done runs last, so what was written before it is taken back: a failure leaves nothing, and a retry adds nothing twice
    fs, made, kept, err = answer["findings"], False, False, None
    try:
        if rel:
            with open(real, "x", encoding="utf-8") as f:   # never over a file that is there, nor through a link
                made = True
                f.write(answer["report"])
        if fs:
            # the history as it was: a new run may have pushed the oldest of 40 out
            old = commit.builder_load()
            kept = True
        for f in fs:
            # --opt=value, and the title after the verb with a space before it (commit.py strips it): never read as an option
            err = run([os.path.join(TOOLS, "commit.py"), "finding", " " + f["title"], "--where=" + f["where"], "--size=" + f["size"], "--results=" + f["results"], "--what=" + f["what"]]
                      + (["--fix=" + f["fix"]] if f["fix"] else []) + (["--copies"] if f["copies"] else []), env)
            if err:
                break
        if not err:
            argv = [os.path.join(TOOLS, "work.py"), "done", "--who=" + cid]
            for k in ("ruling", "reason", "verdict", "effect", "todo", "level", "say"):
                argv += ["--%s=%s" % (k, answer[k])] if answer[k] else []
            for k in ("blocking", "to_fix"):
                argv += ["--%s=%s" % (k.replace("_", "-"), x) for x in answer[k]]
            argv += (["--page=" + item["page"]] if item.get("page") else []) + (["--link=/" + folder + "/" + name] if rel else [])
            err = run(argv + ["--", answer["name"].strip() or item.get("who") or cid], env)
        if not err:
            # by its record in the permanent log the server closes the rule run: one it took without knowing the run does not name it
            if not any(r.get("rule_run") == rid and r.get("ended") for r in cast.review_log(cid)):
                return "the work was marked done, but its record in the permanent log was not written; the report and the findings were kept"
            return None
    except Exception as e:  # noqa: BLE001  whatever failed, what was written is taken back
        err = f"the report could not be written: {e}"
    left = []
    if kept:
        # only this run's entry is taken back: what other runs added meanwhile stays, and what ours pushed out comes back
        def back(d):
            d.update({k: v for k, v in old.items() if k not in d or k == rid})
            rid in old or d.pop(rid, None)
        try:
            commit.builder_change(back)
        except OSError as e:
            left.append(str(e))
    if made:
        try:
            os.remove(real)
        except OSError as e:
            left.append(str(e))
    if left:
        return f"{err}\n(and what was already written could not be taken back: {'; '.join(left)})"
    return f"{err}\nNothing was recorded."


def builder_evidence(item):
    """The rule request itself cannot authorize a file."""
    state = commit.load()
    because = item.get("because")
    if item.get("kind") == "job" or item.get("file") is not None or item.get("page") is not None:
        return None
    if because == commit.RULE_DAILY:
        d = commit.commit_queue.read(state)
        daily = d["daily"]
        if (not daily.get("run") or daily["run"] != item.get("id") or daily.get("day") != time.strftime("%Y-%m-%d")
                or daily["day"] in d["proposed_days"]):
            return None
        p = state["daily"]
        files = p.get("builder_files")
        if not isinstance(files, list) or not files or len(files) > 128 or not all(isinstance(x, str) and x and "\0" not in x for x in files):
            return None
    elif because == commit.RULE_COMMIT:
        raw = state.get("proposal")
        p = commit.commit_queue.fit(raw)
        if (not p or not p["builder_run"] or p["builder_run"] != item.get("id") or not p["builder_files"]
                or "head" not in raw or raw["head"] != p["head"] or raw.get("builder_files") != p["builder_files"] or raw.get("include") != p["include"]):
            return None
    else:
        return None
    if item.get("request") == commit.builder_request(because, p["builder_files"]):
        return p


def proposal_matches(proposal, ch, hashes):
    files = proposal["builder_files"]
    return not (ch["busy"] or ch["head"] != proposal["head"] or commit.builder_files(ch, proposal["include"]) != files
            or any(f["marks"] or not f["text"] for f in ch["files"] if f["path"] in files)
            or not all(name in hashes for name in files)
            or proposal.get("builder_hashes") != {name: hashes[name] for name in files})


def builder_current(item, proposal, folder=None, *, preview=False):
    """Check both the staged bytes and the working tree, then repeat the latter before recording."""
    hashes = {}
    daily = item.get("because") == commit.RULE_DAILY
    ch = commit.changes(builder_hashes=None if daily else hashes)
    files = proposal["builder_files"]
    if daily:
        if cast.forbidden("gemini"):
            return False
        current = commit.daily_evidence(ch, commit.changed_today(ch))
        if not current or any(k not in proposal or proposal[k] != v for k, v in current.items()):
            return False
        hashes = current["builder_hashes"]
    elif not proposal_matches(proposal, ch, hashes):
        return False
    if folder and any(hashlib.sha256(Path(folder, name).read_bytes()).hexdigest() != hashes[name] for name in files):
        return False
    live = next((i for i in rules.load() if i.get("id") == item["id"]), {})
    statuses = ("waiting", "running") if preview else ("running",)
    return (live.get("status") in statuses and live.get("who") == "maintainability" and not live.get("stop")
            and live.get("because") == item.get("because") and builder_evidence(live) == proposal)


def reviewer_body(path):
    return re.sub(r"\A---\n.*?\n---\n", "", Path(path).read_text(encoding="utf-8"), flags=re.S).strip()


def bundle_files(c, item, body=None):
    """Only paths named in the reviewer instructions and by the rule. Never follow references in the request or page."""
    if body is None:
        body = reviewer_body(Path(ROOT, c["agent"]))
    import agy
    pages = Path(PAGES).relative_to(ROOT)
    paths = [Path(p) for p in re.findall(r"`([^`\n]+\.md)`", body) if Path(p).is_relative_to(pages)]
    page = item.get("page")
    if page not in (None, ""):
        if not isinstance(page, str) or not agy.allowed(Path(page)):
            return []
        if re.fullmatch(r"experiments/[^/]+/?", page):
            page = experiment.page_of(page)
        if not page.endswith(".md"):
            return []
        paths.append(pages / page)
    # A queue entry alone cannot authorize an arbitrary project file. Check the owner's watch for this reviewer.
    file = item.get("file")
    if file not in (None, ""):
        if not isinstance(file, str) or not agy.allowed(Path(file)) or Path(file).is_relative_to(pages):
            return []
        for watch in project.config()["watch"]:
            if c["id"] in cast.resolve(watch["who"]) and file in glob.iglob(watch["glob"], root_dir=ROOT, recursive=True):
                paths.append(Path(file))
                break
        else:
            return []
    # The bundle reader checks every path component at staging time. A partial review must not count.
    return list(map(str, dict.fromkeys(paths)))


def reviewer_path(c, gemini):
    agents = os.path.realpath(os.path.join(ROOT, ".claude", "agents"))
    path = os.path.realpath(os.path.join(ROOT, str(c.get("agent") or "")))
    if gemini and not agents.startswith(os.path.realpath(ROOT) + os.sep):
        return None
    if path.endswith(".md") and path.startswith(agents + os.sep) and os.path.isfile(path):
        return path


def builder_bundle(c, item, body):
    import agy
    proposal = builder_evidence(item)
    if not proposal:
        return [], None, "The Builder request no longer matches the queued review."
    if not all(agy.allowed(Path(name)) for name in proposal["builder_files"]):
        return [], None, "A Builder file is excluded by the Gemini file policy."
    files = bundle_files(c, item, body)
    if not files:
        return [], None, "The Builder instructions name no review briefs."
    return files + proposal["builder_files"], partial(builder_current, item, proposal), None


def builder_preview(c):
    """Preview the active commit review locally, without probing or starting a provider."""
    import agy
    if why := cast.forbidden("gemini"):
        return [], why
    p = commit.commit_queue.fit(commit.load().get("proposal"))
    if not p:
        return [], "No active commit proposal."
    if not p["builder_files"]:
        return [], "The proposal contains no code for the Builder."
    item = next((i for i in rules.load() if i.get("id") == p["builder_run"]), None)
    if not p["builder_run"] or not item or item.get("because") != commit.RULE_COMMIT:
        return [], "The proposal has no matching Builder run."
    if item.get("who") != "maintainability" or item.get("kind") == "job" or item.get("stop") or item.get("status") not in ("waiting", "running"):
        return [], "The proposal needs a waiting or running Builder review."
    try:
        path = reviewer_path(c, True)
        if not path:
            return [], "The Builder agent file is missing or outside the project."
        files, verify, why = builder_bundle(c, item, reviewer_body(path))
        if why:
            return [], why
        with agy.bundle(files) as folder:
            if not agy.complete(folder, files):
                return [], "A required brief or source file is missing or excluded by the file policy."
            if not verify(folder, preview=True):
                return [], "The proposal is stale. Check its revision, source hashes and review status."
            if why := cast.forbidden("gemini"):
                return [], why
            return list(dict.fromkeys(files)), None
    except (OSError, ValueError):
        return [], "The review inputs could not be read within the bundle limits."


def review_guard(files, verify_builder):
    """Keep the exact staged evidence current through recording, including the briefs."""
    import agy
    staged = {}

    def current(folder=None):
        try:
            if cast.forbidden("gemini") or (verify_builder and not verify_builder(folder)):
                return False
            remaining = agy.MAX_BUNDLE
            for name in files:
                data = agy.project_bytes(Path(name), remaining)
                if data is None or len(data) > remaining:
                    return False
                remaining -= len(data)
                if folder is not None:
                    if Path(folder, name).read_bytes() != data:
                        return False
                    staged[name] = hashlib.sha256(data).digest()
                elif staged.get(name) != hashlib.sha256(data).digest():
                    return False
            return True
        except (OSError, ValueError):
            return False

    return current


def main(argv):
    family, cid, rid = argv
    if family != "metacentrum":
        os.environ.pop("METACENTRUM_API_KEY", None)   # the key reaches Codex for the MetaCentrum family only
    c, item = cast.registry().get(cid) or {}, next((i for i in rules.load() if i.get("id") == rid), None)
    s = (c.get("settings") or {}) if c.get("family") == family else {}   # the family the server chose, read once; a model named for another family is not one it knows
    # Codex does not say which model it chose: a run with none named is called by the family it goes to, as the other runs through Codex are
    print(json.dumps(dict(type="system", subtype="init", model="gemini" if family == "gemini" else cast.codex_model(cid, s) or (family if family in cast.CODEX_FAMILIES else None))), flush=True)
    # asked here, at the start: the project may have become private since the run was queued
    gemini = (family == "gemini" and "gemini" in (c.get("family"), c.get("fallback"))
              and item is not None and item.get("who") == cid and engines.off_claude(item, c)
              and "gemini" in engines.families(c))
    path = reviewer_path(c, gemini)
    why = cast.family_problem(family, gemini_ok=gemini)
    if not why and not gemini and family not in cast.CODEX_FAMILIES:
        why = f"the family {family!r} cannot run a reviewer here"
    if not why and not (item and path):
        why = "the reviewer's agent file is not in .claude/agents, or the rule run is not in the queue"
    tin = tout = None
    if not why:
        body = reviewer_body(path)
        prompt = "\n\n".join([body, item["request"], NO_TOOLS])
        if builder_report_required(cid, item):
            prompt += " Supply the Markdown report in report and a new path under reviews/ in report_file."
    if not why and gemini:
        import agy
        if cid == "maintainability":
            files, verify, why = builder_bundle(c, item, body)
        else:
            files, verify = bundle_files(c, item, body), None
        if not files:
            why = (why or "The review inputs are missing or outside the allowed bundle.") + " Nothing was recorded."
        else:
            verify = review_guard(files, verify)
            result = agy.agy_json(prompt, REVIEW_SCHEMA, s.get("model") or None, files=files, effort=s.get("effort"), strict=True, verify_bundle=verify, notice_for=cid)
            tin, tout = result["tokens_in"], result["tokens_out"]
            why = result["error"]
            if why:   # whole: the server cuts the result line, and a usage limit may stand at its end
                print(why, file=sys.stderr)
            if not why and not verify():
                why = "The review inputs or privacy settings changed during review. Nothing was recorded."
            if not why:
                why = record(cid, item, result["answer"])
    elif not why:
        d = tempfile.mkdtemp(prefix="lab-review-")
        sch, out = os.path.join(d, "schema.json"), os.path.join(d, "answer.json")
        try:
            with open(sch, "w") as f:
                json.dump(REVIEW_SCHEMA, f)
            r = cast.provider_text(["codex", "exec", "-s", "read-only", "--ephemeral", "--color", "never", "--json", "-C", ROOT, *cast.codex_args(cid, s=s, family=family), "--output-schema", sch, "-o", out,
                                prompt], family=family, notice=(cid, prompt),
                               env={k: v for k, v in os.environ.items() if k not in ("LAB_CALLER", "LAB_PORT")})   # the secret by which the Lab knows this run is for its tools below
            os.environ.pop("METACENTRUM_API_KEY", None)   # for Codex only, not for the Lab's tools below
            tin, tout = cast.codex_usage(r.stdout)
            try:
                got = engines.codex_output(r, out)
            except (OSError, ValueError, subprocess.CalledProcessError):
                why = cast.codex_error(r.stdout, r.stderr)
            else:
                why = record(cid, item, got)
        except cast.ProviderBlocked as e:
            why = str(e)
        finally:
            shutil.rmtree(d, ignore_errors=True)
    print(json.dumps(dict(type="result", is_error=bool(why), result=why or "recorded", usage=dict(input_tokens=tin or 0, output_tokens=tout or 0) if tin is not None else None)), flush=True)
    sys.exit(1 if why else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
