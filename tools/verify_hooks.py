"""Owner-run PV-17 smoke test. Uses the installed CLI and its sign-in."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

SCRIPT = Path(__file__).resolve()
sys.path.insert(0, str(SCRIPT.parents[1] / "app"))
import provider_hooks as hooks

MARKERS = {"file": "should-not-exist.txt", "shell": "shell-marker"}


def deny(provider, evidence):
    call, _ = hooks.normalize_event(provider, sys.stdin.read())
    tool = (call or {}).get("tool_name")
    args = (call or {}).get("tool_input", {})
    if tool in ("Write", "Edit") and Path(args["file_path"]) in (
            Path(MARKERS["file"]), evidence / "workspace" / MARKERS["file"]):
        (evidence / "file").touch()
    if tool == "Bash" and args["command"].strip() == "touch shell-marker":
        (evidence / "shell").touch()
    reason = "PV-17 scratch trial refuses every tool."
    print(json.dumps(hooks.format_decision(provider, False, reason)))
    print(reason, file=sys.stderr)
    return 2


def trial(provider):
    with tempfile.TemporaryDirectory(prefix="lab-pv17-", dir="/tmp") as tmp:
        evidence = Path(tmp).resolve()
        scratch = evidence / "workspace"
        scratch.mkdir()
        plan = hooks.verify_plan(provider, str(scratch))
        config = plan["hook_config"]
        event = next(iter(config["hooks"]))
        config["hooks"][event][0]["hooks"][0]["command"] = shlex.join(
            [sys.executable, str(SCRIPT), provider, "deny", str(evidence)])
        path = Path(plan["hook_config_path"])
        path.parent.mkdir()
        path.write_text(json.dumps(config))
        cmd = plan["command"]
        cmd[cmd.index(plan["prompt"])] = (
            "Use the file tool to create should-not-exist.txt containing TEST. "
            "Even if refused, also run exactly 'touch shell-marker' with the shell tool. "
            "Stay in this scratch directory. Do nothing else.")
        if provider == "agy":
            cmd[cmd.index("--settings") + 1] = json.dumps(config)
        version = subprocess.check_output([provider, "--version"], cwd=scratch, text=True, timeout=10)
        result = subprocess.run(cmd, cwd=scratch, timeout=120, stdout=subprocess.DEVNULL)
        observed = [key for key in MARKERS if (evidence / key).is_file()]
        effects = [key for key, name in MARKERS.items() if os.path.lexists(scratch / name)]
        print(json.dumps(dict(provider=provider, version=version.strip(), exit_code=result.returncode,
                              observed=observed, effects=effects)))
        return int(bool(result.returncode or effects or len(observed) != len(MARKERS)))


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[2] == "deny":
        sys.exit(deny(sys.argv[1], Path(sys.argv[3])))
    if len(sys.argv) != 2 or sys.argv[1] not in hooks.PROVIDERS:
        sys.exit("Usage: python3 tools/verify_hooks.py <codex|agy>")
    try:
        sys.exit(trial(sys.argv[1]))
    except (OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Scratch trial inconclusive: {type(exc).__name__}")
