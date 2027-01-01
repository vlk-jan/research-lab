"""Hardened systemd --user unit generator (`lab systemd`).

    systemd_unit(root, *, labrel="lab", python_exe=None, port=None, name=None)
        render a hardened systemd --user .service unit for running `lab serve` on 127.0.0.1

Refuses newlines and ASCII control characters in every input field, validates port and labrel,
and quotes/escapes paths safely for systemd directives.
"""
import os
import re
import sys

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


def systemd_unit(root, *, labrel="lab", python_exe=None, port=None, name=None):
    """Render a hardened systemd --user .service unit file for running `lab serve`."""
    _reject_control(root, "root")
    abs_root = os.path.abspath(os.path.expanduser(root))
    _reject_control(abs_root, "root")

    _reject_control(labrel, "labrel")
    if labrel.startswith(("/", "\\")) or os.path.isabs(labrel):
        raise ValueError("labrel must be a safe relative folder inside root")
    clean_labrel = labrel.rstrip("/").replace(os.sep, "/")
    if not _LABREL_RE.fullmatch(clean_labrel) or ".." in clean_labrel.split("/"):
        raise ValueError("labrel must be a safe relative folder inside root")

    py = sys.executable if python_exe is None else python_exe
    _reject_control(py, "python_exe")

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

    lab_py = os.path.join(APP, "lab.py")
    _reject_control(lab_py, "lab.py")
    lab_dir = os.path.join(abs_root, clean_labrel)

    exec_parts = [_systemd_escape(py), _systemd_escape(lab_py), "serve", _systemd_escape(lab_dir)]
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
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={working_dir}",
        f"ExecStart={exec_start}",
        "Restart=on-failure",
        "RestartSec=5",
        "NoNewPrivileges=yes",
        "PrivateTmp=yes",
        "ProtectSystem=strict",
        "StateDirectory=research-lab",
        "StateDirectoryMode=0700",
        f"ReadWritePaths={_systemd_escape(abs_root)}",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ]
    return "\n".join(lines)
