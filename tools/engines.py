"""Engines: one read-only call of the second model (second_model in lab.json) that returns JSON, whatever its family.

Used by the reading check for flags (cards.py) and by the second derivation of equations (app/server.py), and by the
rule runs of reviewers whose family is not Claude (app/server.py rule_cmd).

    run_json(prompt, schema, effort, second, timeout=900)   the dict of cast.claude_json (answer, error, model, tokens_in, tokens_out); never raises
    gemini_readonly_problem(cid)                            None when read-only Gemini review is allowed for cid, else a reason
    run_readonly_gemini(cid, prompt, files, *, schema, ...) one isolated read-only Gemini bundle call for a role in GEMINI_READONLY_ROLES
    off_claude(item, c)   does this rule run of the character c go to tools/engine_run.py instead of Claude Code?
    rule_cmd(item, c)     the command of such a run
    families(c)           the families the runner of the character c supports
    ignored_family(c)     the family cast.json names for c when its runner starts Claude whatever it says, else None
"""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

import cast
from agy_stream import unique_keys

# ponytail: two calls at once for the whole process, whatever the family; a limit per family if one is ever too slow
SLOTS = threading.BoundedSemaphore(2)


def codex_output(result, path):
    """A failed Codex process can leave valid JSON in its output file. Never use that draft."""
    result.check_returncode()
    with open(path, encoding="utf-8") as f:
        return json.load(f, object_pairs_hook=unique_keys, parse_constant=cast.no_constant)


def run_json(prompt, schema, effort, second, timeout=900):
    """Make one call with only the supplied prompt in an empty folder. The batch keeps its chosen model,
    but each call checks the current provider policy. Private words trigger a notice for ChatGPT,
    MetaCentrum and Gemini without changing which providers are available."""
    with SLOTS:
        out = dict(answer=None, error=None, model=second["model"] or None, tokens_in=None, tokens_out=None)
        problem = cast.family_problem(second["family"], gemini_ok=True)   # asked at each call: the project may have become private since a batch began
        if problem:
            return dict(out, error=problem)
        if second["family"] == "gemini":
            import agy
            return agy.agy_json(prompt, schema, second["model"] or None, timeout=timeout, effort=effort, notice_for="second-model")
        if second["family"] == "claude":
            try:
                return cast.claude_json(prompt, schema, second["model"], effort, timeout=timeout)
            except Exception as e:  # noqa: BLE001   never raises: each equation of a batch gets its row
                return dict(out, error=repr(e)[:300])
        d, r = tempfile.mkdtemp(prefix="lab-second-"), None
        sch, path = os.path.join(d, "schema.json"), os.path.join(d, "out.json")
        try:
            json.dump(schema, open(sch, "w"))
            # as for claude_json, and nothing that names the project's folders; the MetaCentrum key for that family only
            env = {k: v for k, v in cast.codex_env(second["family"]).items() if k not in ("CLAUDECODE", "LAB_DIR", "PWD", "OLDPWD")}
            # the prompt goes in on standard input ("-"): an argument shows in ps and may hold 128 KB only
            r = cast.provider_text(["codex", "exec", "-s", "read-only", "--ephemeral", "--skip-git-repo-check", "--color", "never", "--json", "-C", d,
                                *cast.second_codex_args(second, effort),
                                "--output-schema", sch, "-o", path, "-"], family=second["family"], prompt=prompt, notice=("second-model", prompt), timeout=timeout, cwd=d, env=env)
            got, (tin, tout) = cast.fits(codex_output(r, path), schema), cast.codex_usage(r.stdout)
            return dict(out, answer=got, tokens_in=tin, tokens_out=tout, error=None if got is not None else "the answer did not have the form that was asked for")
        except cast.ProviderBlocked as e:
            return dict(out, error=str(e))
        except subprocess.TimeoutExpired:
            return dict(out, error=f"no answer within {timeout} seconds")
        except Exception as e:  # noqa: BLE001
            tin, tout = cast.codex_usage(r.stdout if r else "")
            return dict(out, tokens_in=tin, tokens_out=tout, error=(cast.codex_error(r.stdout, r.stderr) if r else repr(e))[:300])
        finally:
            shutil.rmtree(d, ignore_errors=True)


CLAUDE_ONLY = ("editor", "steward", "viewer", "citations", "proof",   # reviewers that write project files or check as advisors: always under the guard
               "speed", "resources")   # they record an end estimate, flags and resource cards with the Lab's tools, and replace time.md / resources.md


ANY_FAMILY = ("owl", "writer", "herald")   # with the reviewers not in CLAUDE_ONLY, those whose runner follows the family


def families(c):
    if c.get("kind") == "reviewer":
        # Commit reviews need diffs and imports. Experiment reviews and second opinions need code and data.
        return ("claude",) if c.get("id") in CLAUDE_ONLY else cast.VOICE_FAMILIES
    return cast.voice_families(c) if c.get("id") in ANY_FAMILY else ("claude",)


def ignored_family(c):
    f = c.get("family")
    return f if f not in (None, "", "claude") and families(c) == ("claude",) else None


def off_claude(item, c):
    # by cast.json alone, so that the command and the guard's check of one run agree; a fallback to Claude is not taken here.
    # Only a missing or empty family means Claude: any other value goes on, and the server refuses it by name
    return item.get("kind") != "job" and c.get("kind") == "reviewer" and c.get("id") not in CLAUDE_ONLY and c.get("family") not in (None, "", "claude")


def rule_cmd(item, c):
    f = cast.family_now(c)[0]   # not a fallback to Claude: engine_run then says why the run's own family cannot run
    return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "engine_run.py"), f if f != "claude" else c["family"], c["id"], item["id"]]


# Owner chat only. Neither cast settings nor a saved pick can authorize a Gemini turn.
ADVISOR_BRIEFS = {"citations": "guide/briefs/librarian.md", "proof": "guide/briefs/arithmancer.md",
                  "skeptic": "reviews/briefs/skeptic.md"}
ADVISOR_AGY_VERIFIED = False


def advisor_problem(cid):
    if cid not in ADVISOR_BRIEFS:
        return "Gemini cannot take this role."
    if why := cast.forbidden("gemini"):
        return why
    if not ADVISOR_AGY_VERIFIED:
        return "P0-8 pending. Gemini's bundle isolation, home access and schema handling are unverified."
    return cast.family_problem("gemini", gemini_ok=True)


# Read-only reviewer & Chatelaine bundle runner (PV-18). Writing/visual roles (editor, viewer) stay excluded,
# and CLAUDE_ONLY remains intact until the owner flips READER_AGY_VERIFIED after live P0-8 verification.
READER_AGY_VERIFIED = False
GEMINI_READONLY_ROLES = frozenset({
    "referee", "maintainability", "skeptic", "citations", "proof",
    "audit", "speed", "resources", "steward",
})


def gemini_readonly_problem(cid):
    if not isinstance(cid, str) or cid not in GEMINI_READONLY_ROLES:
        return "Gemini read-only review is not available for this role."
    if why := cast.forbidden("gemini"):
        return why
    if not READER_AGY_VERIFIED:
        return "P0-8 pending. Gemini's read-only bundle isolation, home access and schema handling are unverified."
    import agy
    return agy.problem()


def _validate_readonly_files(files):
    """Verify every requested input is a safe, regular, unlinked file inside the project before staging."""
    import agy
    if isinstance(files, (str, bytes)) or not hasattr(files, "__iter__"):
        return None, "Review inputs must be a list of project file paths."
    root = Path(agy.ROOT)
    rel_files, seen, total = [], set(), 0
    for item in files:
        if len(rel_files) >= 128:
            return None, "Too many files for a Gemini read-only bundle."
        if not isinstance(item, (str, os.PathLike)):
            return None, "Every Gemini input must be a file path inside the project."
        raw = os.fspath(item)
        if not raw or "\0" in raw:
            return None, "A Gemini input path is empty or invalid."
        path = Path(raw)
        if path.is_absolute():
            if not path.is_relative_to(root):
                return None, "A Gemini input lies outside the project."
            path = path.relative_to(root)
        if not agy.allowed(path):
            return None, "A Gemini input is excluded by the Gemini file policy."
        rel = str(path)
        if rel in seen:
            continue
        size = agy.project_bytes(path, agy.MAX_BUNDLE, size_only=True)
        if size is None:
            return None, "A required Gemini input is missing, linked, or unreadable inside the project."
        total += size
        if total > agy.MAX_BUNDLE:
            return None, "Selected Gemini inputs exceed the bundle byte limit."
        seen.add(rel)
        rel_files.append(rel)
    return rel_files, None


def _schema_error(value, schema, at="answer"):
    """Strictly validate a parsed JSON value against the Lab's subset of JSON Schema."""
    kind = schema.get("type")
    if kind == "object":
        if type(value) is not dict:
            return f"{at} must be a JSON object."
        props = schema.get("properties") or {}
        for req in schema.get("required") or ():
            if req not in value:
                return f"{at} is missing required field {req!r}."
        if schema.get("additionalProperties") is False:
            extra = sorted(set(value) - set(props))
            if extra:
                return f"{at} has unexpected field {extra[0]!r}."
        for k, v in value.items():
            if k in props:
                if err := _schema_error(v, props[k], f"{at}.{k}"):
                    return err
        return None
    if kind == "array":
        if type(value) is not list:
            return f"{at} must be a JSON array."
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for i, item in enumerate(value):
                if err := _schema_error(item, item_schema, f"{at}[{i}]"):
                    return err
        return None
    if kind == "string":
        if type(value) is not str:
            return f"{at} must be a string."
    elif kind == "boolean":
        if type(value) is not bool:
            return f"{at} must be a boolean."
    elif kind == "integer":
        if type(value) is not int:
            return f"{at} must be an integer."
    elif kind == "number":
        if type(value) not in (int, float) or not math.isfinite(value):
            return f"{at} must be a finite number."
    elif kind == "null":
        if value is not None:
            return f"{at} must be null."
    if "enum" in schema and value not in schema["enum"]:
        return f"{at} must be one of {', '.join(map(repr, schema['enum']))}."
    return None


def run_readonly_gemini(cid, prompt, files, *, schema, model=None, effort=None, timeout=240):
    """Run one isolated read-only Gemini bundle call for a role in GEMINI_READONLY_ROLES. Never records anything."""
    out = dict(answer=None, error=None, model=model or "gemini", tokens_in=None, tokens_out=None)
    if why := gemini_readonly_problem(cid):
        return dict(out, error=why)
    if not isinstance(prompt, str) or not prompt.strip():
        return dict(out, error="Prompt must be a non-empty string.")
    if not isinstance(schema, dict) or not schema:
        return dict(out, error="A JSON schema is required for read-only Gemini review.")
    rel_files, why = _validate_readonly_files(files)
    if why:
        return dict(out, error=why)
    import agy
    with SLOTS:
        result = agy.agy_json(prompt, schema=schema, model=model, files=rel_files, timeout=timeout,
                              effort=effort, strict=True, notice_for=cid)
    if result.get("error"):
        return dict(result, answer=None)
    answer = result.get("answer")
    try:
        json.dumps(answer, allow_nan=False)
    except (TypeError, ValueError):
        return dict(result, answer=None, error="Malformed Gemini response: non-JSON value.")
    if err := _schema_error(answer, schema):
        return dict(result, answer=None, error=f"Malformed Gemini response: {err}")
    return result
