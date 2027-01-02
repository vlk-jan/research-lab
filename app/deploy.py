"""systemd --user unit generator (`lab systemd`).

    systemd_unit(root, *, labrel="lab", env=None, port=None, name=None)
        render a systemd --user .service unit for running `lab serve` on 127.0.0.1, with the PATH (and XDG_STATE_HOME)
        of env, by default this process's: a user manager knows neither

Refuses newlines and ASCII control characters in every input field, validates port and labrel,
and quotes/escapes paths safely for systemd directives.
"""
import os
import re

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LABREL_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")
_NAME_SLUG_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _reject_control(value, field):
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty string")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        raise ValueError(f"{field} must not contain newlines or control characters")
    return value


def _systemd_escape(value):
    """Escape a path or argument for systemd directives (including %% for specifier safety)."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    if any(ch in escaped for ch in (" ", '"', "'", "\\", ";", "$")):
        return f'"{escaped}"'
    return escaped


def _default_name(root):
    base = os.path.basename(root.rstrip("/\\")) or "project"
    slug = _NAME_SLUG_RE.sub("-", base).strip(".-") or "project"
    return f"research-lab-{slug[:48]}"


def systemd_unit(root, *, labrel="lab", env=None, port=None, name=None):
    """Render a systemd --user .service unit file for running `lab serve`."""
    _reject_control(root, "root")
    abs_root = os.path.abspath(os.path.expanduser(root))
    _reject_control(abs_root, "root")

    _reject_control(labrel, "labrel")
    if labrel.startswith(("/", "\\")) or os.path.isabs(labrel):
        raise ValueError("labrel must be a safe relative folder inside root")
    clean_labrel = labrel.rstrip("/").replace(os.sep, "/")
    if not _LABREL_RE.fullmatch(clean_labrel) or ".." in clean_labrel.split("/"):
        raise ValueError("labrel must be a safe relative folder inside root")

    env = os.environ if env is None else env
    settings = ["PATH=" + _reject_control(env.get("PATH"), "PATH")]
    if env.get("XDG_STATE_HOME"):   # the guard folder: `lab pair` in a terminal and the service must mean the same one
        settings.append("XDG_STATE_HOME=" + _reject_control(env["XDG_STATE_HOME"], "XDG_STATE_HOME"))

    if port is not None:
        if isinstance(port, bool) or not isinstance(port, int) or not (1024 <= port <= 65535):
            raise ValueError("port must be an integer between 1024 and 65535")

    if name is None:
        unit_name = _default_name(abs_root)
    else:
        _reject_control(name, "name")
        if "/" in name or "\\" in name or ".." in name or len(name) > 128:
            raise ValueError("name must not contain path separators or '..' and must be at most 128 chars")
        unit_name = name

    # the launcher, not this process's Python: that one is in an environment uv deletes when the command ends
    launcher = os.path.join(APP, "lab")
    _reject_control(launcher, "lab")
    lab_dir = os.path.join(abs_root, clean_labrel)

    exec_parts = ["/bin/bash", _systemd_escape(launcher), "serve", _systemd_escape(lab_dir)]
    if port is not None:
        exec_parts.extend(["--port", str(port)])
    exec_start = " ".join(exec_parts).replace("$", "$$")

    desc_name = unit_name.replace("%", "%%")
    # WorkingDirectory consumes the entire value, including any quotes.
    working_dir = abs_root.replace("%", "%%")
    if working_dir.endswith((" ", "\\")):
        working_dir += "/"

    lines = [
        "[Unit]",
        f"Description=Research Lab ({desc_name}) on 127.0.0.1",
        "After=network.target",
        "# A start that is refused (port busy, another server holds the lock) is tried five times, then left stopped.",
        "StartLimitIntervalSec=300",
        "StartLimitBurst=5",
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={working_dir}",
        *(f"Environment={_systemd_escape(s)}" for s in settings),
        "# The launcher then becomes the server's own Python: under `uv run` a stop could end uv and leave the server running.",
        "Environment=LAB_SERVICE=1",
        f"ExecStart={exec_start}",
        "Restart=on-failure",
        "RestartSec=5",
        "# Stop only the server: the jobs and experiments it started keep running, and the next start follows them again.",
        "# Check on the host: restart during a job; the job must go on and still be followed, and MainPID must be the python of `lab.py serve`:",
        "#   systemctl --user show -p MainPID --value <unit> | xargs ps -o args= -p",
        "KillMode=process",
        "# No ProtectSystem=, PrivateTmp= or ReadWritePaths=: a user manager may not be able to apply them, and they make the",
        "# homes of claude, codex and agy, ssh and the caches read-only.",
        "# The agents' sandbox (bwrap) must still start under NoNewPrivileges; a setuid bwrap or Apptainer does not. Check on the host:",
        "#   systemd-run --user --wait --pipe -p NoNewPrivileges=yes bwrap --ro-bind / / --dev /dev --unshare-net --unshare-pid --proc /proc true",
        "# If that fails and the same bwrap command works in a terminal, remove the next line.",
        "NoNewPrivileges=yes",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ]
    return "\n".join(lines)
