"""Offline stdio MCP server for the Lab's typed commands (JSON-RPC 2.0, one message per line).

    python3 -I app/labmcp.py --profile <name> [--tools a,b]

    PROFILES                  allowed tool names for each guard profile (unknown profiles allow none)
    allowed_tools(profile, tools)
                              resolve the permitted tool set; fails closed on unknown names
    caller()                  authenticate LAB_CALLER against the owner's guard folder, or None
    tool_env(me)              sanitized environment for a Lab command (strips PYTHON*, LAB_WRITE*, CLAUDE*, keys)
    list_tools(allowed)       MCP tools/list entries backed by app/tool_schema.py
    call(name, args, allowed, get_caller)
                              validate, translate with tool_schema.command_input and run without a shell
    handle(msg, allowed, get_caller)
                              dispatch one JSON-RPC request dict (returns None for notifications)
    serve(stdin, stdout, allowed, get_caller)
                              newline-delimited JSON-RPC 2.0 loop over binary streams
    config(python_exe, tools, *, profile, env)
                              build a Claude Code --mcp-config dict (offline until wired in server.py)
    start(text)               whether a run has its typed tools, from the lines of its events: True, why not, or None

Every tool call is checked against the configured allowlist and validated by app/tool_schema.py before
executing tools/<script> directly with subprocess.run(..., shell=False). Caller identity comes only from
the Lab's run record (LAB_CALLER), never from tool arguments or the command line.
"""
import argparse
import hashlib
import hmac
import json
import os
import subprocess
import sys
import threading

APP_DIR = os.path.dirname(os.path.abspath(__file__))
COMMANDS = os.path.join(os.path.dirname(APP_DIR), "tools")   # beside this app/, also in the copy of server.labmcp_install
for _path in (COMMANDS, APP_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import project  # noqa: E402
import rules  # noqa: E402
import tool_schema  # noqa: E402
from agy_stream import unique_keys  # noqa: E402
from cast import no_constant  # noqa: E402

VERSIONS = ("2025-11-25", "2025-06-18", "2024-11-05")
TIMEOUT = 1200   # ask.py and write.py may wait minutes for an advisor or the Writer
STRIP_PREFIXES = ("PYTHON", "LAB_WRITE", "CLAUDE")
STRIP_KEYS = frozenset({
    "METACENTRUM_API_KEY", "UV_RUN_RECURSION_DEPTH", "LAB_RULE_STUB",
    "LAB_RULE_KEEP", "LAB_DEV", "LAB_RULE_MODEL", "LAB_HAND_SCRATCH",
})

TOOLS = tool_schema.TOOLS

COMMON = frozenset({"work", "ask", "discuss_add", "discuss_list", "discuss_done"})
ARITHMANCER_ONLY = frozenset({"algebra_check"})
ADVISORS = {
    "librarian": COMMON | {"library_check", "library_found"},
    "arithmancer": COMMON | {"edit_finding", "edit_equation", "edit_symbol",
                             "notation_check", "notation_propose", "notation_list", "notation_show"} | ARITHMANCER_ONLY,
    "duelist": COMMON | {"propose_experiment", "propose_list"},
}
PROFILES = {
    "archmage": frozenset({"work", "ask", "write", "send_hand", "send_continue", "send_list", "send_status",
                           "line_list", "line_propose", "line_assign", "line_close_proposal", "line_merge",
                           "experiment_status"}),
    "steward": frozenset({"work", "chatelaine_check", "chatelaine_list", "line_list",
                          "experiment_status", "experiment_approved", "experiment_flag_list"}),
    "open": frozenset(tool_schema.TOOLS) - ARITHMANCER_ONLY,
    "reader": frozenset(),
    **{who + mode: frozenset(tools) for who, tools in ADVISORS.items() for mode in ("", "-check")},
}


def allowed_tools(profile=None, tools=None):
    """Permitted tool names for a profile and/or explicit allowlist. Fails closed on unknown inputs."""
    known = frozenset(tool_schema.TOOLS)
    if profile is None and tools is None:
        return frozenset()
    base = PROFILES.get(profile, frozenset()) if profile is not None else known
    if tools is None:
        return base & known
    picked = frozenset(name for name in tools if isinstance(name, str) and name in known)
    return base & picked


def shell_to_typed(tool_script, verb, profile):
    """Map a (script, verb) shell invocation to its allowed mcp__lab__<name> tool for profile, or None."""
    script = os.path.basename(str(tool_script or ""))
    if not script:
        return None
    allowed = allowed_tools(profile=profile)
    if not allowed:
        return None
    if isinstance(verb, (list, tuple)):
        tokens = [str(v) for v in verb if v is not None]
    elif verb is None:
        tokens = []
    else:
        tokens = str(verb).split()
    if script == "machine.py":
        if "--log" in tokens:
            name = "machine_log"
        elif "--fetch" in tokens:
            name = "machine_fetch"
        else:
            name = "machine_status"
        return f"mcp__lab__{name}" if name in allowed else None
    best_name, best_len = None, -1
    for name, spec in tool_schema.TOOLS.items():
        if name not in allowed:
            continue
        parts = spec[0].split()
        if parts[0] != script:
            continue
        sub = parts[1:]
        if sub:
            if len(tokens) >= len(sub) and tokens[:len(sub)] == sub:
                if name == "experiment_flag_close" and tokens[1:2] in (["list"], ["add"], ["edit"]):
                    continue
                if len(sub) > best_len:
                    best_name, best_len = name, len(sub)
        elif best_len < 0:
            best_name, best_len = name, 0
    return f"mcp__lab__{best_name}" if best_name else None


def coverage_problems(guard_mod=None):
    """Audit parity between tool_schema.TOOLS, labmcp.PROFILES, and guard.LAB_TOOLS / guard.typed."""
    problems = []
    schema_names = set(tool_schema.TOOLS)
    if set(TOOLS) != schema_names:
        problems.append("labmcp.TOOLS does not match tool_schema.TOOLS")
    assigned = set()
    for profile, names in sorted(PROFILES.items()):
        extra = sorted(set(names) - schema_names)
        if extra:
            problems.append(f"profile {profile} lists unknown tools: {', '.join(extra)}")
        assigned |= set(names)
    unassigned = sorted(schema_names - assigned)
    if unassigned:
        problems.append(f"tools with no labmcp profile assignment: {', '.join(unassigned)}")
    if guard_mod is not None:
        guard_names = set(guard_mod.LAB_TOOLS)
        missing_in_guard = sorted(schema_names - guard_names)
        extra_in_guard = sorted(guard_names - schema_names)
        if missing_in_guard:
            problems.append(f"guard.LAB_TOOLS missing tools: {', '.join(missing_in_guard)}")
        if extra_in_guard:
            problems.append(f"guard.LAB_TOOLS has unknown tools: {', '.join(extra_in_guard)}")
        for profile in sorted(PROFILES):
            expected = allowed_tools(profile=profile)
            actual = {n for n in schema_names if guard_mod.typed("mcp__lab__" + n, profile)}
            if actual != expected:
                problems.append(f"guard.typed disagrees with labmcp.PROFILES for {profile}")
    return problems


def _guard_home():
    """Owner's private guard folder for this project (matches app/server.py:guard_home without importing server)."""
    root = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    tag = hashlib.sha256(os.path.realpath(project.ROOT).encode()).hexdigest()[:16]
    return os.path.join(root, "research-lab", "notes", tag)


def caller():
    """Authenticate LAB_CALLER against the owner's guard folder, or return None."""
    rid, _, secret = os.environ.get("LAB_CALLER", "").partition(".")
    if not rules.ID.fullmatch(rid) or not secret:
        return None
    record_path = os.path.join(_guard_home(), f"caller_{rid}.json")
    try:
        fd = os.open(record_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            me = json.load(fh)
    except (OSError, ValueError):   # the Lab removes the record when the run ends
        return None
    if not isinstance(me, dict) or not isinstance(me.get("mark"), str):
        return None
    digest = hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()
    return me if hmac.compare_digest(digest, me["mark"]) else None


def _valid_port(value):
    """Validate a TCP port from LAB_PORT or config(port=...): strict ASCII digits in 1..65535."""
    if isinstance(value, bool):
        raise ValueError(f"Invalid LAB_PORT: {value!r}")
    if isinstance(value, int):
        num = value
    elif isinstance(value, str) and value.isascii() and value.isdigit():
        num = int(value)
    else:
        raise ValueError(f"Invalid LAB_PORT: {value!r}")
    if not 1 <= num <= 65535:
        raise ValueError(f"Invalid LAB_PORT: {value!r}")
    return str(num)


def state_path_problem(state_dir=None, lab_dir=None):
    """Verify state/ and any state lock files or subdirectories are not symlinks escaping or redirecting writes."""
    lab = os.path.abspath(lab_dir or project.LAB)
    state = os.path.abspath(state_dir or project.STATE)
    if os.path.islink(state):
        return "state directory is a symlink"
    if not os.path.lexists(state):
        return None
    if not os.path.isdir(state):
        return "state path is not a directory"
    if not project.inside(os.path.realpath(state), lab):
        return "state directory resolves outside the Lab folder"
    stack, seen = [state], 0
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            return "state directory could not be verified"
        for entry in entries:
            seen += 1
            if seen > 20000:
                return "state directory has too many entries to verify"
            rel = os.path.relpath(entry.path, lab)
            if entry.is_symlink():
                if entry.name == ".lock" or entry.name.endswith(".lock"):
                    return f"lock file {rel} is a symlink"
                real = os.path.realpath(entry.path)
                if not project.inside(real, lab) and not project.inside(real, project.ROOT):
                    return f"state path {rel} is a symlink escaping the project"
                if os.path.isdir(entry.path):
                    return f"state directory {rel} is a symlink"
            elif entry.is_dir(follow_symlinks=False):
                stack.append(entry.path)
    return None


def tool_env(me, port=None):
    """Sanitized environment for a Lab command: strips Python hooks, Writer overrides, Claude vars and API keys."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(STRIP_PREFIXES) and k not in STRIP_KEYS}
    env.pop("LAB_PORT", None)
    if port is not None:
        env["LAB_PORT"] = _valid_port(port)
    elif "LAB_PORT" in os.environ:
        env["LAB_PORT"] = _valid_port(os.environ["LAB_PORT"])
    env["LAB_DIR"] = project.LAB
    # Without LAB_SENT_BY a command treats the caller as the owner at a terminal.
    env["LAB_SENT_BY"] = me.get("sent_by") or "archmage"
    return env


def list_tools(allowed):
    """MCP tools/list entries for the allowed tools, in schema order."""
    return [
        dict(name=name, description=spec[2], inputSchema=tool_schema.input_schema(name))
        for name, spec in tool_schema.TOOLS.items()
        if name in allowed
    ]


def call(name, args, allowed, get_caller=caller, port=None):
    """Validate and execute one Lab tool directly without a shell: (is_error, stdout, stderr)."""
    me = get_caller()
    if not me:
        return True, "Refused: the run this server was started for is over. Nothing was done.", ""
    if not isinstance(name, str) or name not in tool_schema.TOOLS:
        return True, "Refused: Unknown tool. Nothing was done.", ""
    if name not in allowed:
        return True, f"Refused: {name} is not allowed for this profile. Nothing was done.", ""
    why = tool_schema.problem(name, args)
    if why:
        return True, f"Refused: {why}. Nothing was done.", ""
    s_why = state_path_problem()
    if s_why:
        return True, f"Refused: {s_why}. Nothing was done.", ""
    try:
        words, stdin_text = tool_schema.command_input(name, args, kind=me.get("kind"), who=me.get("who"))
        env = tool_env(me, port=port)
    except ValueError as exc:
        return True, f"Refused: {exc}. Nothing was done.", ""
    script = os.path.join(APP_DIR, words[0]) if words[0] == "algebra.py" else os.path.join(COMMANDS, words[0])
    try:
        proc = subprocess.run(
            [sys.executable, script, *words[1:]],
            input=stdin_text,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            cwd=project.ROOT,
            env=env,
            timeout=TIMEOUT,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        return True, f"Refused: {name} timed out after {TIMEOUT} seconds.", ""
    except OSError as exc:
        return True, f"{name} could not be run: {type(exc).__name__}", ""
    # ask.py exits with 3 while the advisor is still working; that is not an error.
    failed = proc.returncode != 0 and (name, proc.returncode) != ("ask", 3)
    return failed, proc.stdout, proc.stderr


def _tool_result(name, failed, stdout, stderr):
    parts = [dict(type="text", text=text.strip()) for text in (stdout, stderr) if text and text.strip()]
    if not parts:
        parts = [dict(type="text", text=f"{name} failed." if failed else "")]
    return dict(content=parts, isError=bool(failed))


def handle(msg, allowed, get_caller=caller, port=None):
    """Handle one parsed JSON-RPC 2.0 message dict; returns a response dict or None for notifications."""
    if not isinstance(msg, dict):
        return dict(jsonrpc="2.0", id=None, error=dict(code=-32600, message="Invalid Request"))
    rid, method, params = msg.get("id"), msg.get("method"), msg.get("params")
    if rid is None or method is None:   # notification or stray response
        return None
    if msg.get("jsonrpc") != "2.0" or type(rid) not in (str, int):
        return dict(jsonrpc="2.0", id=None, error=dict(code=-32600, message="Invalid Request"))
    if not isinstance(method, str):
        return dict(jsonrpc="2.0", id=rid, error=dict(code=-32600, message="Invalid Request"))
    if params is not None and not isinstance(params, dict):
        return dict(jsonrpc="2.0", id=rid, error=dict(code=-32602, message="Invalid params"))
    params = params or {}
    if method == "initialize":
        version = params.get("protocolVersion")
        chosen = version if version in VERSIONS else VERSIONS[0]
        return dict(jsonrpc="2.0", id=rid, result=dict(
            protocolVersion=chosen,
            capabilities=dict(tools={}),
            serverInfo=dict(name="lab", version="1"),
        ))
    if method == "ping":
        return dict(jsonrpc="2.0", id=rid, result={})
    if method == "tools/list":
        return dict(jsonrpc="2.0", id=rid, result=dict(tools=list_tools(allowed)))
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        try:
            failed, stdout, stderr = call(name, args, allowed, get_caller, port=port)
        except Exception as exc:  # noqa: BLE001  every request gets a structured answer
            failed, stdout, stderr = True, f"{name} could not be run: {type(exc).__name__}", ""
        return dict(jsonrpc="2.0", id=rid, result=_tool_result(name, failed, stdout, stderr))
    return dict(jsonrpc="2.0", id=rid, error=dict(code=-32601, message="Method not found"))


def serve(stdin, stdout, allowed, get_caller=caller, port=None):
    """Run the newline-delimited JSON-RPC 2.0 loop over binary streams."""
    lock = threading.Lock()
    workers = []

    def send(payload):
        if payload is None:
            return
        line = (json.dumps(payload) + "\n").encode("utf-8")
        with lock:
            stdout.write(line)
            stdout.flush()

    def run_call(msg):
        send(handle(msg, allowed, get_caller, port=port))

    for raw in stdin:
        if not raw.strip():
            continue
        try:
            msg = json.loads(raw, object_pairs_hook=unique_keys, parse_constant=no_constant)
        except (ValueError, RecursionError):
            send(dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error")))
            continue
        if isinstance(msg, dict) and msg.get("id") is not None and msg.get("method") == "tools/call":
            # A slow advisor or Writer call must not block ping or other calls in the same run.
            workers = [t for t in workers if t.is_alive()]
            thread = threading.Thread(target=run_call, args=(msg,))
            thread.start()
            workers.append(thread)
        else:
            send(handle(msg, allowed, get_caller, port=port))
    for thread in workers:
        thread.join()


def config(python_exe, tools=None, *, profile=None, env=None, port=None, server_path=None):
    """Return a Claude Code --mcp-config dict for this server (kept offline until MT-2 wiring)."""
    args = ["-I", os.path.abspath(server_path or __file__)]
    if profile is not None:
        args += ["--profile", profile]
    if tools is not None:
        picked = sorted(allowed_tools(profile=profile, tools=tools))
        args += ["--tools", ",".join(picked)]
    entry = dict(command=python_exe, args=args)
    merged_env = dict(env) if env else {}
    if port is not None:
        merged_env["LAB_PORT"] = _valid_port(port)
    elif "LAB_PORT" in merged_env:
        merged_env["LAB_PORT"] = _valid_port(merged_env["LAB_PORT"])
    if merged_env:
        entry["env"] = merged_env
    return dict(mcpServers=dict(lab=entry))


NOT_STARTED = ("the Lab's typed tools did not start (Claude Code could not start app/labmcp.py; `lab check` tries it), "
               "so the run was stopped and what it did does not count")


def start(text):
    """Whether this server started, by the events of a run (lines of JSON): True once its first event lists the server as
    connected, NOT_STARTED when that says otherwise or a step or an answer came without it, None as long as nothing is said."""
    for ln in text.splitlines():
        try:
            ev = json.loads(ln)
        except (ValueError, RecursionError):   # a line still being written
            continue
        if not isinstance(ev, dict):
            continue
        if (ev.get("type"), ev.get("subtype")) == ("system", "init"):
            rows = ev.get("mcp_servers")
            states = [r.get("status") for r in rows if isinstance(r, dict) and r.get("name") == "lab"] if isinstance(rows, list) else []
            if "connected" in states:
                return True
            if "pending" not in states:   # one whose entry Claude Code did not accept is not in the list. A pending one may be connected by the next such event
                return NOT_STARTED
        elif ev.get("type") in ("assistant", "user") or ev.get("type") == "result" and not ev.get("is_error"):   # a run that ends with an error says its own
            return NOT_STARTED
    return None


def _parse_tools(values):
    if values is None:
        return None
    out = []
    for item in values:
        out.extend(part.strip() for part in item.split(",") if part.strip())
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Offline stdio MCP server for the Lab's typed commands.")
    ap.add_argument("--profile", help="guard profile name (e.g. archmage, steward, open, librarian)")
    ap.add_argument("--tools", action="append", help="comma-separated allowlist of tool names")
    args = ap.parse_args(argv)

    me = caller()
    if not me:
        sys.exit("This server serves a run that the Lab started and that is still going; LAB_CALLER names none.")

    startup_port = None
    if "LAB_PORT" in os.environ:
        try:
            startup_port = _valid_port(os.environ["LAB_PORT"])
        except ValueError as exc:
            sys.exit(str(exc))

    profile = args.profile if args.profile is not None else os.environ.get("LAB_MCP_PROFILE")
    tools = _parse_tools(args.tools)
    if tools is None and "LAB_MCP_TOOLS" in os.environ:
        tools = _parse_tools([os.environ["LAB_MCP_TOOLS"]])
    if profile is None and tools is None and me.get("profile"):
        profile = me["profile"]

    serve(sys.stdin.buffer, sys.stdout.buffer, allowed_tools(profile=profile, tools=tools), port=startup_port)


if __name__ == "__main__":
    main()
