"""Read-only multi-project overview (`lab hub`): discovers projects from CLI paths or an owner registry file,
reads each project's lab.json and state files without modifying anything, and formats terminal text or HTML.

    discover(paths=None, registry_path=None)   ordered, deduplicated project paths
    summarize_project(root)                    read-only summary dict of one project
    format_text(rows)                          aligned plain-text table for the terminal
    render_html(rows)                          standalone HTML overview (all values escaped)
"""
import html
import json
import os
import stat
from collections import Counter

import budget
import worktrees

E = html.escape
DEFAULT_REGISTRY = os.path.join("~", ".local", "state", "research-lab", "hub.json")


def _registry_path(registry_path=None):
    return os.path.expanduser(registry_path or os.environ.get("LAB_HUB_FILE") or DEFAULT_REGISTRY)


def _read_json(path, default):
    """Read a regular JSON file without blocking on pipes; return default on any error."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return default, False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return default, False
        with os.fdopen(fd, "rb") as f:
            fd = None
            return json.loads(f.read().decode("utf-8")), True
    except (OSError, ValueError, UnicodeDecodeError):
        return default, False
    finally:
        if fd is not None:
            os.close(fd)


def _dedup_paths(raw_paths):
    out, seen = [], set()
    for p in raw_paths:
        if not isinstance(p, str) or not p.strip() or "\0" in p:
            continue
        full = os.path.abspath(os.path.expanduser(p.strip()))
        key = os.path.realpath(_resolve_lab(full)[1])
        if key in seen:
            continue
        seen.add(key)
        out.append(full)
    return out


def discover(paths=None, registry_path=None):
    """Return ordered project paths from explicit args or the owner registry file."""
    if paths:
        return _dedup_paths(paths)
    reg, ok = _read_json(_registry_path(registry_path), None)
    if not ok:
        return []
    entries = reg if isinstance(reg, list) else reg.get("projects", []) if isinstance(reg, dict) else []
    if not isinstance(entries, list):
        return []
    raw = []
    for item in entries:
        if isinstance(item, str):
            raw.append(item)
        elif isinstance(item, dict):
            val = item.get("path") or item.get("root") or item.get("lab")
            if isinstance(val, str):
                raw.append(val)
    return _dedup_paths(raw)


def _pid_alive(pid):
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False


def _server_alive(state_dir, pid):
    if not _pid_alive(pid):
        return False
    lock = os.path.join(state_dir, worktrees.SERVE_LOCK_FILE)
    if not os.path.lexists(lock):
        return True  # Older servers did not have a lock.
    if not os.path.isfile(lock):
        return False
    try:
        worktrees.probe_serve_lock(state_dir)
    except worktrees.ServeLockError as exc:
        return exc.pid == pid
    except OSError:
        return False
    return False


def _resolve_lab(root):
    root = os.path.abspath(os.path.expanduser(str(root)))
    if os.path.isfile(os.path.join(root, "lab.json")) or os.path.isfile(os.path.join(root, "cast.json")):
        return os.path.dirname(root), root
    return root, os.path.join(root, "lab")


def _valid_port(val):
    return val if isinstance(val, int) and not isinstance(val, bool) and 1024 <= val <= 65535 else None


def summarize_project(root, today=None):
    """Read-only summary of one project's lab.json, server, needs, work/rules, experiments and budget."""
    project_root, lab_dir = _resolve_lab(root)
    state_dir = os.path.join(lab_dir, "state")
    fallback_name = os.path.basename(project_root) or project_root

    cfg_raw, cfg_ok = _read_json(os.path.join(lab_dir, "lab.json"), {})
    cfg = cfg_raw if isinstance(cfg_raw, dict) else {}
    ok = cfg_ok and isinstance(cfg_raw, dict)
    error = None if ok else ("missing or invalid lab.json" if os.path.isdir(project_root) else "folder not found")

    name = str(cfg.get("project") or fallback_name)[:80]
    port = _valid_port(cfg.get("port")) or 8000

    srv_raw, _ = _read_json(os.path.join(state_dir, "server.json"), {})
    srv = srv_raw if isinstance(srv_raw, dict) else {}
    srv_port = _valid_port(srv.get("port"))
    pid = srv.get("pid")
    alive = ok and srv_port is not None and _server_alive(state_dir, pid)
    if alive:
        port = srv_port

    needs_raw, _ = _read_json(os.path.join(state_dir, "needs.json"), {})
    dismissed, handed = set(), set()
    needs_from_file = 0
    if isinstance(needs_raw, list):
        needs_from_file = len(needs_raw)
    elif isinstance(needs_raw, dict):
        if isinstance(needs_raw.get("dismissed"), dict):
            dismissed = set(needs_raw["dismissed"])
        if isinstance(needs_raw.get("handed"), dict):
            handed = set(needs_raw["handed"])
        if isinstance(needs_raw.get("items"), list):
            needs_from_file = len(needs_raw["items"])
        elif isinstance(needs_raw.get("open"), list):
            needs_from_file = len(needs_raw["open"])

    work_raw, _ = _read_json(os.path.join(state_dir, "work.json"), [])
    work_items = [w for w in work_raw if isinstance(w, dict)] if isinstance(work_raw, list) else []
    work_running = 0
    work_needs = 0
    for w in work_items:
        st = str(w.get("status") or "")
        if st == "running":
            work_running += 1
        elif st == "waiting" or "fail" in st or "time" in st:
            wname = str(w.get("name") or "")
            wid = str(w.get("id") or "")
            keys = {wname, f"w|{wname}", wid, f"w|{wid}"}
            if not (keys & (dismissed | handed)):
                work_needs += 1

    rules_raw, _ = _read_json(os.path.join(state_dir, "rules.json"), [])
    rule_items = [r for r in rules_raw if isinstance(r, dict)] if isinstance(rules_raw, list) else []
    rules_running = sum(1 for r in rule_items if r.get("status") == "running")
    rules_queued = sum(1 for r in rule_items if r.get("status") == "waiting")

    exp_raw, _ = _read_json(os.path.join(state_dir, "experiments.json"), {})
    exp_map = exp_raw if isinstance(exp_raw, dict) else {}
    exp_total = exp_open = exp_ready = 0
    for rec in exp_map.values():
        if not isinstance(rec, dict):
            continue
        exp_total += 1
        withdrawn = bool(rec.get("withdrawn"))
        ready_obj = rec.get("ready")
        if isinstance(ready_obj, dict) and not ready_obj.get("done") and not withdrawn:
            exp_ready += 1
        if not rec.get("scored") and not withdrawn and not rec.get("stopped"):
            exp_open += 1

    bud = budget.status(cfg, state_dir, today=today)

    return dict(
        root=project_root,
        lab_dir=lab_dir,
        name=name,
        port=port,
        url=f"http://127.0.0.1:{port}/",
        alive=alive,
        pid=pid if alive else None,
        needs=needs_from_file + work_needs,
        running=work_running + rules_running,
        queued=rules_queued,
        experiments=dict(total=exp_total, open=exp_open, ready=exp_ready),
        budget=bud,
        ok=ok,
        error=error,
    )


def summarize_projects(paths):
    """Suggest distinct serve ports for offline projects without writing their configs."""
    rows = [summarize_project(path) for path in paths]
    reserved = {row["port"] for row in rows if row["ok"]}
    live = Counter(row["port"] for row in rows if row["alive"])
    claimed = set(live)
    available = (p for ports in (range(8000, 65536), range(1024, 8000))
                 for p in ports if p not in reserved)
    for row in sorted(rows, key=lambda r: r["lab_dir"]):
        # A stale legacy PID can still exist after another project takes its port.
        if row["alive"] and live[row["port"]] > 1:
            row.update(ok=False, alive=False, pid=None, url=None, error=f"multiple projects claim live port {row['port']}")
        if not row["ok"] or row["alive"]:
            continue
        if row["port"] in claimed:
            port = next(available, None)
            if port is None:
                row.update(ok=False, error="no distinct port available")
                continue
            row.update(configured_port=row["port"], port=port, url=f"http://127.0.0.1:{port}/")
        claimed.add(row["port"])
    return rows


def _fmt_budget(b):
    spent = float((b or {}).get("spent") or 0.0)
    limit = (b or {}).get("limit")
    if limit is None:
        return f"${spent:.2f}"
    mark = " !" if b.get("reached") else " ~" if b.get("warn") else ""
    return f"${spent:.2f}/${float(limit):.2f}{mark}"


def _fmt_status(row):
    if not row.get("ok"):
        return f"error ({row.get('error') or 'unreadable'})"
    if "configured_port" in row:
        return f"down (serve with --port {row['port']})"
    return f"up (:{row['port']})" if row.get("alive") else f"down (:{row['port']})"


def format_text(rows):
    """Render project summaries as an aligned terminal table."""
    if not rows:
        return "No projects found. Pass project directories or configure ~/.local/state/research-lab/hub.json."
    headers = ("Project", "Status", "Needs", "Run", "Queue", "Experiments", "Budget", "Path")
    body = []
    for r in rows:
        exp = r.get("experiments") or {}
        body.append((
            str(r.get("name") or ""),
            _fmt_status(r),
            str(r.get("needs", 0)),
            str(r.get("running", 0)),
            str(r.get("queued", 0)),
            f"{exp.get('open', 0)} open / {exp.get('ready', 0)} ready",
            _fmt_budget(r.get("budget")),
            str(r.get("root") or ""),
        ))
    widths = [max(len(headers[i]), *(len(row[i]) for row in body)) for i in range(len(headers))]
    fmt = "  ".join(f"{{:{w}}}" for w in widths)
    lines = [fmt.format(*headers), "  ".join("-" * w for w in widths)]
    lines.extend(fmt.format(*row) for row in body)
    return "\n".join(lines)


def render_html(rows):
    """Render a standalone, HTML-escaped multi-project overview page."""
    trs = []
    for r in rows:
        name = E(str(r.get("name") or ""), quote=True)
        status = E(_fmt_status(r), quote=True)
        cls = "up" if r.get("alive") and r.get("ok") else "err" if not r.get("ok") else "down"
        url = r.get("url")
        link = f'<a href="{E(url, quote=True)}">{name}</a>' if r.get("alive") and url else name
        exp = r.get("experiments") or {}
        exp_txt = E(f"{exp.get('open', 0)} open / {exp.get('ready', 0)} ready", quote=True)
        bud = r.get("budget") or {}
        bud_txt = E(_fmt_budget(bud), quote=True)
        bud_cls = "bad" if bud.get("reached") else "warn" if bud.get("warn") else ""
        root_txt = E(str(r.get("root") or ""), quote=True)
        trs.append(
            f"<tr>"
            f"<td>{link}</td>"
            f'<td><span class="st {cls}">{status}</span></td>'
            f'<td class="num">{int(r.get("needs", 0))}</td>'
            f'<td class="num">{int(r.get("running", 0))}</td>'
            f'<td class="num">{int(r.get("queued", 0))}</td>'
            f"<td>{exp_txt}</td>"
            f'<td class="{bud_cls}">{bud_txt}</td>'
            f"<td><code>{root_txt}</code></td>"
            f"</tr>"
        )
    table = (
        "<table><thead><tr>"
        "<th>Project</th><th>Status</th><th>Needs</th><th>Run</th><th>Queue</th>"
        "<th>Experiments</th><th>Budget</th><th>Path</th>"
        "</tr></thead><tbody>" + "".join(trs) + "</tbody></table>"
        if trs else '<p class="muted">No projects found.</p>'
    )
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<title>Research Lab Hub</title>"
        "<style>"
        "body{font:14px/1.45 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;margin:24px;color:#1f2328;background:#fff}"
        "h1{font-size:18px;margin:0 0 12px}"
        "table{border-collapse:collapse;width:100%}"
        "th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #e5e7eb;vertical-align:top}"
        "th{font-weight:600;color:#57606a;font-size:12px;text-transform:uppercase;letter-spacing:.03em}"
        ".num{text-align:right;font-variant-numeric:tabular-nums}"
        ".st{display:inline-block;padding:1px 7px;border-radius:10px;font-size:12px}"
        ".up{background:#dafbe1;color:#116329}.down{background:#f3f4f6;color:#57606a}.err{background:#ffebe9;color:#cf222e}"
        ".warn{color:#9a6700;font-weight:600}.bad{color:#cf222e;font-weight:600}.muted{color:#57606a}"
        "code{font-size:12px;color:#57606a}"
        "</style></head><body><h1>Research Lab Hub</h1>"
        + table
        + "</body></html>\n"
    )
