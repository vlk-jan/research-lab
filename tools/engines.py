"""Engines: one read-only call of the second model (second_model in lab.json) that returns JSON, whatever its family.

Used by the reading check for flags (cards.py) and by the second derivation of equations (app/server.py), and by the
rule runs of reviewers whose family is not Claude (app/server.py rule_cmd).

    run_json(prompt, schema, effort, second, timeout=900)   the dict of cast.claude_json (answer, error, model, tokens_in, tokens_out); never raises
    off_claude(item, c)   does this rule run of the character c go to tools/engine_run.py instead of Claude Code?
    rule_cmd(item, c)     the command of such a run
    families(c)           the families the runner of the character c supports
    ignored_family(c)     the family cast.json names for c when its runner starts Claude whatever it says, else None
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading

import cast
import verified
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
        if c.get("id") in CLAUDE_ONLY:
            return ("claude",)
        # Commit reviews need diffs and imports. Experiment reviews and second opinions need code and data. The bundle of
        # tools/engine_run.py holds none of these, which the owner accepts with this check
        return cast.FAMILIES if verified.ok("agy-reviewer") else cast.VOICE_FAMILIES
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


def advisor_problem(cid):
    if cid not in ADVISOR_BRIEFS:
        return "Gemini cannot take this role."
    if why := cast.forbidden("gemini"):
        return why
    if not verified.ok("agy-advisor"):
        return "P0-8 pending. Gemini's bundle isolation, home access and schema handling are unverified."
    return cast.family_problem("gemini", gemini_ok=True)
