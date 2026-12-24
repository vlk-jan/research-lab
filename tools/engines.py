"""Engines: one read-only call of the second model (second_model in lab.json) that returns JSON, whatever its family.

Used by the reading check for flags (cards.py) and by the second derivation of equations (app/server.py).

    run_json(prompt, schema, effort, second, timeout=900)   the dict of cast.claude_json (answer, error, model, tokens_in, tokens_out); never raises
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading

import cast

# ponytail: two calls at once for the whole process, whatever the family; a limit per family if one is ever too slow
SLOTS = threading.BoundedSemaphore(2)


def run_json(prompt, schema, effort, second, timeout=900):
    """One call in an empty folder, so that the model sees nothing of the project but what the prompt holds. ChatGPT
    and MetaCentrum run through Codex; a family the Lab does not know, or any but Claude in a private project, calls nothing. second is
    second_model() as the caller read it once, so that a batch is answered and credited by one model."""
    with SLOTS:
        out = dict(answer=None, error=None, model=second["model"] or None, tokens_in=None, tokens_out=None)
        problem = cast.family_problem(second["family"])   # asked at each call: the project may have become private since a batch began
        if problem:
            return dict(out, error=problem)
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
            env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "LAB_DIR", "PWD", "OLDPWD") and (k != "METACENTRUM_API_KEY" or second["family"] == "metacentrum")}
            # the prompt goes in on standard input ("-"): an argument shows in ps and may hold 128 KB only
            r = subprocess.run(["codex", "exec", "-s", "read-only", "--ephemeral", "--skip-git-repo-check", "--color", "never", "--json", "-C", d, *(["-m", second["model"]] if second["model"] else []), "-c", f'model_reasoning_effort="{effort}"',
                                *(["-c", 'model_provider="metacentrum"'] if second["family"] == "metacentrum" else []),
                                "--output-schema", sch, "-o", path, "-"], input=prompt, capture_output=True, text=True, timeout=timeout, cwd=d, env=env)
            got, (tin, tout) = cast.fits(json.load(open(path, encoding="utf-8")), schema), cast.codex_usage(r.stdout)
            return dict(out, answer=got, tokens_in=tin, tokens_out=tout, error=None if got is not None else "the answer did not have the form that was asked for")
        except subprocess.TimeoutExpired:
            return dict(out, error=f"no answer within {timeout} seconds")
        except Exception as e:  # noqa: BLE001
            tin, tout = cast.codex_usage(r.stdout if r else "")
            return dict(out, tokens_in=tin, tokens_out=tout, error=(cast.codex_error(r.stdout, r.stderr) if r else repr(e))[:300])
        finally:
            shutil.rmtree(d, ignore_errors=True)
