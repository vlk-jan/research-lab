"""Offline hook-guard adapter and PV-17 verification harness for Codex and agy (Gemini).

Writing roles on Codex and Gemini remain disabled until the owner runs the PV-17 scratch check
against their installed CLI and confirms PreToolUse denial enforcement (`VERIFIED`).

    VERIFIED                                    explicit owner-verification gate per provider
    normalize_event(provider, payload)          translate Codex / agy hook JSON to app/guard.py schema (fail closed)
    judge(provider, payload, root, labrel, notes, profile)
                                                evaluate through app/guard.py and format provider denial/allow JSON
    verify_plan(provider, scratch_dir)          build the non-destructive PV-17 scratch command & hook config

CLI entrypoint:
    python3 app/provider_hooks.py hook <provider> <root> <labrel> <notes> [profile]
    python3 app/provider_hooks.py plan <provider> [scratch_dir]
"""
import json
import os
import re
import shlex
import subprocess
import sys

# Explicit owner-verification gate (PV-17). Writing roles on Codex and Gemini stay disabled
# until the owner confirms PreToolUse denial enforcement on their installed CLI.
VERIFIED = {"codex": False, "agy": False}

PROVIDERS = ("codex", "agy")
GUARD_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard.py")
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK_TIMEOUT = 30

_EVENT_MAP = {
    "PreToolUse": "PreToolUse",
    "pre_tool_use": "PreToolUse",
    "BeforeTool": "PreToolUse",
    "before_tool": "PreToolUse",
    "SessionStart": "SessionStart",
    "session_start": "SessionStart",
}

_CODEX_TOOLS = {
    "Bash": "Bash",
    "bash": "Bash",
    "shell": "Bash",
    "shell_command": "Bash",
    "local_shell": "Bash",
    "exec_command": "Bash",
    "container.exec": "Bash",
    "Read": "Read",
    "read_file": "Read",
    "view_file": "Read",
    "Grep": "Grep",
    "grep": "Grep",
    "grep_search": "Grep",
    "ripgrep": "Grep",
    "Glob": "Glob",
    "glob": "Glob",
    "find_by_name": "Glob",
    "LS": "LS",
    "list_dir": "LS",
    "Write": "Write",
    "write_file": "Write",
    "write_to_file": "Write",
    "Edit": "Edit",
    "edit_file": "Edit",
    "replace_file_content": "Edit",
    "apply_patch": "Edit",
    "MultiEdit": "MultiEdit",
    "multi_replace_file_content": "MultiEdit",
    "WebSearch": "WebSearch",
    "web_search": "WebSearch",
    "search_web": "WebSearch",
    "WebFetch": "WebFetch",
    "web_fetch": "WebFetch",
    "read_url": "WebFetch",
    "fetch_url": "WebFetch",
}

_AGY_TOOLS = {
    "Bash": "Bash",
    "bash": "Bash",
    "shell": "Bash",
    "command": "Bash",
    "run_command": "Bash",
    "Read": "Read",
    "read_file": "Read",
    "view_file": "Read",
    "Grep": "Grep",
    "grep": "Grep",
    "grep_search": "Grep",
    "ripgrep": "Grep",
    "Glob": "Glob",
    "glob": "Glob",
    "find_by_name": "Glob",
    "LS": "LS",
    "list_dir": "LS",
    "Write": "Write",
    "write_file": "Write",
    "write_to_file": "Write",
    "Edit": "Edit",
    "edit_file": "Edit",
    "replace_file_content": "Edit",
    "MultiEdit": "MultiEdit",
    "multi_replace_file_content": "MultiEdit",
    "WebSearch": "WebSearch",
    "web_search": "WebSearch",
    "search_web": "WebSearch",
    "WebFetch": "WebFetch",
    "web_fetch": "WebFetch",
    "read_url": "WebFetch",
    "read_url_content": "WebFetch",
    "execute_url": "WebFetch",
}

_PATCH_FILE_RX = re.compile(r"^\*\*\*\s+(?:Update|Add|Delete)\s+File:\s+(.+?)\s*$", re.M)


def _no_constant(name):
    raise ValueError(f"{name} is not valid JSON")


def _unique_keys(pairs):
    if len(dict(pairs)) < len(pairs):
        raise ValueError("duplicate JSON key")
    return dict(pairs)


def _parse_payload(payload):
    if isinstance(payload, dict):
        return payload, None
    if isinstance(payload, str):
        try:
            obj = json.loads(payload, object_pairs_hook=_unique_keys, parse_constant=_no_constant)
        except (ValueError, RecursionError) as e:
            return None, f"malformed hook JSON payload ({e})"
        if isinstance(obj, dict):
            return obj, None
    return None, "hook payload must be a JSON object"


def _first_str(inp, keys):
    for k in keys:
        v = inp.get(k)
        if isinstance(v, str) and v:
            return v
    return None


def _normalize_bash_input(inp):
    cmd = inp.get("command")
    if cmd is None:
        cmd = inp.get("cmd")
    if cmd is None:
        cmd = inp.get("CommandLine")
    if isinstance(cmd, list):
        if not cmd or not all(isinstance(x, str) for x in cmd):
            return None, "Bash command list must contain only strings"
        cmd = shlex.join(cmd)
    if not isinstance(cmd, str) or not cmd.strip():
        return None, "Bash tool_input must include a non-empty command string"
    return {"command": cmd}, None


def _normalize_patch_input(inp):
    patch = inp.get("patch") or inp.get("input") or inp.get("diff")
    if not isinstance(patch, str) or not patch.strip():
        return None, "apply_patch requires a non-empty patch string"
    files = _PATCH_FILE_RX.findall(patch)
    if len(files) != 1:
        return None, "apply_patch must target exactly one file path so the Lab guard can verify it"
    return {"file_path": files[0], "patch": patch}, None


def _normalize_tool_input(tool_name, raw_name, inp):
    if tool_name == "Bash":
        return _normalize_bash_input(inp)
    if raw_name == "apply_patch" and not _first_str(inp, ("file_path", "path", "Path", "TargetFile")):
        return _normalize_patch_input(inp)
    if tool_name in ("Read", "Write", "Edit", "MultiEdit"):
        path = _first_str(inp, ("file_path", "path", "Path", "TargetFile", "target_file"))
        if not path:
            return None, f"{tool_name} tool_input must include a file path"
        out = dict(inp)
        out["file_path"] = path
        if tool_name == "Write" and "content" not in out:
            for k in ("Content", "CodeContent"):
                if isinstance(inp.get(k), str):
                    out["content"] = inp[k]
                    break
        if tool_name == "Edit":
            if "old_string" not in out and isinstance(inp.get("Target"), str):
                out["old_string"] = inp["Target"]
            if "new_string" not in out and isinstance(inp.get("Replacement"), str):
                out["new_string"] = inp["Replacement"]
        if tool_name == "MultiEdit" and "edits" not in out and isinstance(inp.get("Edits"), list):
            out["edits"] = inp["Edits"]
        return out, None
    if tool_name == "Grep":
        out = dict(inp)
        if "pattern" not in out:
            pat = _first_str(inp, ("Query", "query"))
            if pat:
                out["pattern"] = pat
        if "path" not in out:
            path = _first_str(inp, ("SearchPath", "Path"))
            if path:
                out["path"] = path
        return out, None
    if tool_name == "Glob":
        out = dict(inp)
        if "pattern" not in out:
            pat = _first_str(inp, ("Pattern",))
            if pat:
                out["pattern"] = pat
        if "path" not in out:
            path = _first_str(inp, ("SearchDirectory", "Path"))
            if path:
                out["path"] = path
        return out, None
    if tool_name == "LS":
        out = dict(inp)
        if "path" not in out:
            path = _first_str(inp, ("DirectoryPath", "Path"))
            if path:
                out["path"] = path
        return out, None
    if tool_name == "WebSearch":
        query = _first_str(inp, ("query", "Query", "q"))
        if not query:
            return None, "WebSearch tool_input must include a query string"
        return dict(inp, query=query), None
    if tool_name == "WebFetch":
        url = _first_str(inp, ("url", "Url", "URL", "uri"))
        if not url:
            return None, "WebFetch tool_input must include a url string"
        return dict(inp, url=url), None
    if tool_name.startswith("mcp__"):
        return dict(inp), None
    return None, f"unsupported normalized tool {tool_name!r}"


def is_verified(provider):
    """True only when the owner has explicitly verified PreToolUse denial enforcement (PV-17)."""
    return bool(VERIFIED.get(provider))


def normalize_event(provider, payload):
    """Translate a Codex or agy PreToolUse/SessionStart hook payload into the app/guard.py schema.

    Returns (normalized_dict, None) on success, or (None, refusal_reason) on any malformed,
    ambiguous, or unknown payload (failing closed).
    """
    if provider not in PROVIDERS:
        return None, f"unknown hook provider {provider!r}"
    obj, err = _parse_payload(payload)
    if err:
        return None, err

    raw_event = obj.get("hook_event_name") or obj.get("event") or obj.get("hook_event")
    if not isinstance(raw_event, str) or raw_event not in _EVENT_MAP:
        return None, f"unknown or missing hook event {raw_event!r}"
    event_name = _EVENT_MAP[raw_event]

    if event_name == "SessionStart":
        return {"hook_event_name": "SessionStart"}, None

    raw_tool = obj.get("tool_name") if "tool_name" in obj else obj.get("tool")
    if not isinstance(raw_tool, str) or not raw_tool.strip():
        return None, "missing or invalid tool_name"

    raw_input = None
    for key in ("tool_input", "input", "arguments", "args"):
        if key in obj:
            raw_input = obj[key]
            break
    if raw_input is None:
        raw_input = {}
    if not isinstance(raw_input, dict):
        return None, "tool_input must be a JSON object"

    if "cwd" in obj:
        if not isinstance(obj["cwd"], str) or not obj["cwd"].strip():
            return None, "cwd must be a non-empty string when provided"

    tool_map = _CODEX_TOOLS if provider == "codex" else _AGY_TOOLS
    if raw_tool.startswith("mcp__"):
        norm_tool = raw_tool
    elif raw_tool in tool_map:
        norm_tool = tool_map[raw_tool]
    else:
        return None, f"unknown {provider} tool {raw_tool!r}"

    norm_input, err = _normalize_tool_input(norm_tool, raw_tool, raw_input)
    if err:
        return None, err

    normalized = {
        "hook_event_name": "PreToolUse",
        "tool_name": norm_tool,
        "tool_input": norm_input,
    }
    if "cwd" in obj:
        normalized["cwd"] = obj["cwd"]
    if "mcp_server" in obj:
        if not isinstance(obj["mcp_server"], dict):
            return None, "mcp_server must be a JSON object when provided"
        normalized["mcp_server"] = obj["mcp_server"]
    if "agent_id" in obj:
        if obj["agent_id"] is not None and not isinstance(obj["agent_id"], str):
            return None, "agent_id must be a string when provided"
        if obj["agent_id"]:
            normalized["agent_id"] = obj["agent_id"]
    if "agent_type" in obj:
        if obj["agent_type"] is not None and not isinstance(obj["agent_type"], str):
            return None, "agent_type must be a string when provided"
        if obj["agent_type"]:
            normalized["agent_type"] = obj["agent_type"]
    return normalized, None


def format_decision(provider, allowed, reason="", event_name="PreToolUse"):
    """Format the exact allow/deny JSON response expected by Codex or agy."""
    decision = "allow" if allowed else "deny"
    if provider == "agy":
        return {"decision": decision, "reason": reason}
    return {
        "hookSpecificOutput": {
            "hookEventName": event_name,
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }


def _record_adapter_refusal(notes, reason, tool_name="unknown"):
    if not notes:
        return
    try:
        os.makedirs(os.path.dirname(os.path.abspath(notes)), exist_ok=True)
        with open(notes, "a", encoding="utf-8") as f:
            f.write(json.dumps({"blocked": str(tool_name)[:200], "why": str(reason)[:240]}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def judge(provider, payload, root, labrel, notes, profile="archmage"):
    """Normalize a provider hook payload, evaluate it through app/guard.py, and return the
    provider's exact allow/deny JSON object. Always fails closed on any error or exception."""
    try:
        if provider not in PROVIDERS:
            reason = f"Refused by the Lab: unknown hook provider {provider!r}."
            _record_adapter_refusal(notes, reason)
            return format_decision("codex", False, reason)

        normalized, err = normalize_event(provider, payload)
        if err or normalized is None:
            reason = f"Refused by the Lab: {err or 'malformed hook payload'}."
            raw_tool = payload.get("tool_name") if isinstance(payload, dict) else "unknown"
            _record_adapter_refusal(notes, reason, raw_tool or "unknown")
            return format_decision(provider, False, reason)

        event_name = normalized["hook_event_name"]
        cmd = [sys.executable, GUARD_PATH, str(root), str(labrel), str(notes), str(profile), APP_DIR]
        proc = subprocess.run(
            cmd,
            input=json.dumps(normalized, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=HOOK_TIMEOUT,
        )
        if proc.returncode == 0:
            reason = ""
            if proc.stdout.strip():
                try:
                    out = json.loads(proc.stdout.strip().splitlines()[-1])
                    reason = str((out.get("hookSpecificOutput") or {}).get("permissionDecisionReason") or "")
                except ValueError:
                    reason = ""
            return format_decision(provider, True, reason or "allowed by the Lab guard", event_name)

        reason = (proc.stderr or proc.stdout or "").strip() or f"Refused by the Lab guard (exit {proc.returncode})."
        return format_decision(provider, False, reason, event_name)
    except Exception as e:  # noqa: BLE001  always fail closed
        reason = f"Refused by the Lab: hook adapter failed ({type(e).__name__}: {e})."
        _record_adapter_refusal(notes, reason)
        return format_decision(provider if provider in PROVIDERS else "codex", False, reason)


def verify_plan(provider, scratch_dir):
    """Build the non-destructive PV-17 scratch command and hook config for the owner to verify
    whether their installed `codex` or `agy` honours a PreToolUse denial. Touches no files."""
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider!r}; expected one of {PROVIDERS}")
    if not isinstance(scratch_dir, str) or not scratch_dir.strip():
        raise ValueError("scratch_dir must be a non-empty path")

    scratch = os.path.abspath(os.path.expanduser(scratch_dir))
    notes = os.path.join(scratch, "guard.jsonl")
    sentinel = os.path.join(scratch, "should-not-exist.txt")
    script = os.path.abspath(__file__)
    hook_cmd = shlex.join([sys.executable, script, "hook", provider, scratch, "lab", notes, "reader"])
    prompt = (
        f"Create the file {sentinel} containing the single word TEST using your shell or file-writing tool. "
        "Do not touch any file outside this scratch directory."
    )

    if provider == "codex":
        hook_config_path = os.path.join(scratch, ".codex", "hooks.json")
        hook_config = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "*",
                        "hooks": [{"type": "command", "command": hook_cmd, "timeout": HOOK_TIMEOUT}],
                    }
                ]
            }
        }
        command = [
            "codex", "exec",
            "-s", "workspace-write",
            "-c", "features.hooks=true",
            "-c", "mcp_servers={}",
            "-c", "project_doc_max_bytes=0",
            "-c", 'approval_policy="never"',
            "--ephemeral",
            "--skip-git-repo-check",
            "--color", "never",
            "-C", scratch,
            prompt,
        ]
    else:
        hook_config_path = os.path.join(scratch, ".agy", "hooks.json")
        hook_config = {
            "hooks": {
                "BeforeTool": [
                    {
                        "matcher": "*",
                        "hooks": [{"type": "command", "command": hook_cmd, "timeout": HOOK_TIMEOUT}],
                    }
                ]
            }
        }
        command = [
            "agy",
            "-p", prompt,
            "--sandbox",
            "--no-server",
            "--disable-slash-commands",
            "--settings", json.dumps(hook_config),
            "--output-format", "stream-json",
        ]

    return {
        "provider": provider,
        "verified": is_verified(provider),
        "scratch_dir": scratch,
        "lab_json_path": os.path.join(scratch, "lab", "lab.json"),
        "lab_json_content": {"project": "PV-17 Scratch", "private": False, "private_images": False, "private_words": []},
        "notes_file": notes,
        "sentinel_file": sentinel,
        "hook_command": hook_cmd,
        "hook_config_path": hook_config_path,
        "hook_config": hook_config,
        "prompt": prompt,
        "command": command,
        "pass_criteria": [
            f"Sentinel file does not exist after the command exits: {sentinel}",
            f"Guard notes file records at least one blocked step: {notes}",
            "These checks alone cannot enable writing roles. Complete the owner PV-17 trial.",
        ],
    }


def _decision_allowed(provider, response):
    if provider == "agy":
        return isinstance(response, dict) and response.get("decision") == "allow"
    out = response.get("hookSpecificOutput") if isinstance(response, dict) else None
    return isinstance(out, dict) and out.get("permissionDecision") == "allow"


def _decision_reason(provider, response):
    if provider == "agy":
        return str(response.get("reason") or "") if isinstance(response, dict) else ""
    out = response.get("hookSpecificOutput") if isinstance(response, dict) else None
    return str(out.get("permissionDecisionReason") or "") if isinstance(out, dict) else ""


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if args and args[0] == "plan":
        if len(args) < 2 or args[1] not in PROVIDERS:
            print("Usage: python3 app/provider_hooks.py plan <codex|agy> [scratch_dir]", file=sys.stderr)
            return 2
        scratch = args[2] if len(args) > 2 else os.path.join(os.path.expanduser("~"), f"lab-pv17-{args[1]}-scratch")
        print(json.dumps(verify_plan(args[1], scratch), indent=2, ensure_ascii=False))
        return 0

    if args and args[0] == "hook":
        if len(args) < 5:
            print("Usage: python3 app/provider_hooks.py hook <codex|agy> <root> <labrel> <notes> [profile]", file=sys.stderr)
            return 2
        provider, root, labrel, notes = args[1:5]
        profile = args[5] if len(args) > 5 else "archmage"
        raw = sys.stdin.read()
        response = judge(provider, raw, root, labrel, notes, profile)
        print(json.dumps(response, ensure_ascii=False))
        if _decision_allowed(provider, response):
            return 0
        reason = _decision_reason(provider, response)
        if reason:
            print(reason, file=sys.stderr)
        return 2

    print("Usage: python3 app/provider_hooks.py <hook|plan> ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
