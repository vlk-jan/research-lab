"""Gemini second look at one picture. The Painter stays on Claude.

    available()                                     (ok, reason) checking privacy, P0-8 verification gate, and agy
    bundle(image_path, caption, rules_text, dest)   stage only the verified image, its caption, and figure rules
    schema()                                        JSON schema for structured visual findings
    parse_findings(raw)                             strict validator for Gemini's structured findings
    run(image_path, caption, *, page=None, rules_text="", record=False)
                                                    run one isolated Gemini second look and clean up its bundle

The Painter (viewer) remains in engines.CLAUDE_ONLY. This module only asks Gemini for a separate, clearly attributed
second look on a single verified picture inside the project, with no other project files staged.
"""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time

import agy
from agy_stream import unique_keys
import cast
import project

VERIFIED = False   # P0-8 gate: bundle isolation, image handling and schema handling must be verified before live use
WHO = "gemini"
ATTRIBUTION = "Gemini second look"
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")
SEVERITIES = ("high", "medium", "low")
MAX_FINDINGS = 20
MAX_TEXT = 1000
MAX_SUMMARY = 2000
MAX_META_BYTES = 128 * 1024
_BAD_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\ud800-\udfff]")


def _relative_image(image_path):
    """Project-relative Path for image_path, or raise ValueError if outside the project or not an image."""
    if not isinstance(image_path, (str, os.PathLike)):
        raise ValueError("Image path must be a path inside the project.")
    raw = os.fspath(image_path)
    if not raw or "\0" in raw:
        raise ValueError("Image path is empty or invalid.")
    path = Path(raw)
    root = Path(project.ROOT)
    if path.is_absolute():
        if not path.is_relative_to(root):
            raise ValueError("Image lies outside the project.")
        path = path.relative_to(root)
    if ".." in path.parts or not agy.allowed(path):
        raise ValueError("Image path is not allowed in a Gemini bundle.")
    if path.suffix.casefold() not in IMAGE_EXTS:
        raise ValueError(f"Unsupported image type {path.suffix or '(none)'!r}.")
    return path


def _write_new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def bundle(image_path, caption, rules_text, dest):
    """Stage ONLY the single verified image, its caption, and the figure rules into dest."""
    rel = _relative_image(image_path)
    caption_bytes = (str(caption or "").strip() + "\n").encode("utf-8")
    rules_bytes = (str(rules_text or "").strip() + "\n").encode("utf-8")
    if len(caption_bytes) + len(rules_bytes) > MAX_META_BYTES:
        raise ValueError("Caption and figure rules exceed the bundle text limit.")
    limit = agy.MAX_BUNDLE - len(caption_bytes) - len(rules_bytes)
    if limit <= 0:
        raise ValueError("Bundle byte limit leaves no room for the image.")
    data = agy.project_bytes(rel, limit)
    if data is None:
        raise ValueError("Image must be a regular, unlinked file inside the project.")
    if not data:
        raise ValueError("Image file is empty.")
    if len(data) > limit:
        raise ValueError("Image exceeds the Gemini bundle byte limit.")
    dest_path = Path(dest)
    if dest_path.is_symlink():
        raise ValueError("Bundle destination cannot be a symbolic link.")
    dest_path.mkdir(parents=True, exist_ok=True)
    image_name = "picture" + rel.suffix.casefold()
    inputs = {image_name: data, "caption.txt": caption_bytes, "rules.md": rules_bytes}
    for name, content in inputs.items():
        _write_new(dest_path / name, content)

    def current(folder=None):
        if folder is not None:
            if set(os.listdir(folder)) != inputs.keys():
                return False
            for name, content in inputs.items():
                fd = os.open(Path(folder, name), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as f:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or f.read(len(content) + 1) != content:
                        return False
        try:
            return agy.project_bytes(rel, len(data)) == data
        except OSError:
            return False

    return dict(dir=str(dest_path), image=image_name, caption="caption.txt", rules="rules.md",
                files=list(inputs), source=str(rel), current=current)


def schema():
    """JSON schema for structured visual findings."""
    finding = dict(
        type="object",
        additionalProperties=False,
        required=["severity", "issue", "suggestion"],
        properties=dict(
            severity=dict(type="string", enum=list(SEVERITIES)),
            issue=dict(type="string"),
            suggestion=dict(type="string"),
        ),
    )
    return dict(
        type="object",
        additionalProperties=False,
        required=["findings", "summary"],
        properties=dict(
            findings=dict(type="array", items=finding),
            summary=dict(type="string"),
        ),
    )


def _check_text(value, label, limit, *, allow_empty=False):
    if type(value) is not str:
        raise ValueError(f"{label} must be a string.")
    if len(value) > limit:
        raise ValueError(f"{label} exceeds {limit} characters.")
    if _BAD_CHARS.search(value):
        raise ValueError(f"{label} contains an invalid character.")
    trimmed = value.strip()
    if not trimmed and (not allow_empty or value):
        raise ValueError(f"{label} must not be blank.")
    return trimmed


def parse_findings(raw):
    """Strictly validate a structured second-look response without silently dropping points."""
    if isinstance(raw, str):
        try:
            data = json.loads(raw, object_pairs_hook=unique_keys, parse_constant=cast.no_constant)
        except (ValueError, RecursionError) as e:
            raise ValueError(f"Invalid JSON response: {e}") from None
    else:
        data = raw
    if type(data) is not dict or set(data) != {"findings", "summary"}:
        raise ValueError("Response must be a JSON object with exactly 'findings' and 'summary'.")
    summary = _check_text(data["summary"], "summary", MAX_SUMMARY)
    items = data["findings"]
    if type(items) is not list:
        raise ValueError("findings must be a list.")
    if len(items) > MAX_FINDINGS:
        raise ValueError(f"findings exceeds the limit of {MAX_FINDINGS}.")
    parsed = []
    for i, item in enumerate(items):
        if type(item) is not dict or set(item) != {"severity", "issue", "suggestion"}:
            raise ValueError(f"findings[{i}] must be an object with exactly 'severity', 'issue', and 'suggestion'.")
        severity = item["severity"]
        if type(severity) is not str or severity not in SEVERITIES:
            raise ValueError(f"findings[{i}].severity must be one of {', '.join(SEVERITIES)}.")
        issue = _check_text(item["issue"], f"findings[{i}].issue", MAX_TEXT)
        suggestion = _check_text(item["suggestion"], f"findings[{i}].suggestion", MAX_TEXT, allow_empty=True)
        parsed.append(dict(severity=severity, issue=issue, suggestion=suggestion))
    return dict(summary=summary, findings=parsed)


def available():
    """(True, None) when a Gemini second look may run, else (False, reason)."""
    if why := cast.forbidden("gemini"):
        return False, why
    if not VERIFIED:
        return False, "P0-8 pending. Gemini's bundle isolation, image handling and schema handling are unverified."
    if why := cast.family_problem("gemini", gemini_ok=True):
        return False, why
    return True, None


def _prompt(staged):
    return (
        f"Give a second look at the figure `{staged['image']}` using its caption in `{staged['caption']}` "
        f"and the figure rules in `{staged['rules']}`. Inspect only the files in this folder. "
        "Report visual, layout, legibility, label, or caption-agreement issues in the required JSON schema."
    )


def run(image_path, caption, *, page=None, rules_text="", record=False, model=None, effort=None, timeout=240):
    """Run one isolated Gemini second look on a single verified image and clean up its bundle."""
    out = dict(ok=False, findings=[], summary="", who=WHO, attribution=ATTRIBUTION, page=page,
               model="gemini", tokens_in=None, tokens_out=None, error=None)
    ok, why = available()
    if not ok:
        return dict(out, error=why)
    started = time.time()
    dest = tempfile.mkdtemp(prefix="lab-second-look-")
    try:
        try:
            staged = bundle(image_path, caption, rules_text, dest)
        except (OSError, ValueError) as e:
            return dict(out, error=str(e))
        res = agy.agy_json(_prompt(staged), schema=schema(), model=model, files=staged["files"], timeout=timeout,
                           effort=effort, strict=True, bundle_dir=dest, verify_bundle=staged["current"], notice_for="second-look")
        out.update(model=res.get("model") or "gemini", tokens_in=res.get("tokens_in"), tokens_out=res.get("tokens_out"))
        if res.get("error"):
            return dict(out, error=res["error"])
        if not staged["current"]():
            return dict(out, error="The picture changed during review. No findings were recorded.")
        try:
            parsed = parse_findings(res.get("answer"))
        except ValueError as e:
            return dict(out, error=f"Malformed Gemini second look response: {e}")
        findings = [dict(f, who=WHO, attribution=ATTRIBUTION) for f in parsed["findings"]]
        out.update(ok=True, findings=findings, summary=parsed["summary"], error=None)
        if record:
            cast.log_put(cast.record(
                run=cast.new_run(), who=WHO, name=ATTRIBUTION, page=page, started=started, ended=time.time(),
                status="done", model=out["model"], tokens_in=out["tokens_in"], tokens_out=out["tokens_out"],
                result=parsed["summary"][:200],
            ))
        return out
    finally:
        shutil.rmtree(dest, ignore_errors=True)
