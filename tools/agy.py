"""Gemini read-only adapter for the agy stream. The owl sees only the page in her bundle."""
from contextlib import contextmanager, ExitStack, nullcontext
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import stat
import subprocess
import tempfile
import time

import cast
from agy_stream import MAX_OUTPUT, results, unique_keys, valid_usage
from project import ROOT

MAX_BUNDLE = 4 * 1024 * 1024
MAX_SIDE = 1000   # bytes: the end of its standard error, which its error quotes


def allowed(path):
    """No hidden paths, repository metadata, key files or credential stores in staged inputs."""
    return bool(path.name and not path.is_absolute() and not any(
        p.startswith(".") or re.search(r"(^|[._-])(secrets?|credentials?|passwords?|tokens?|id_rsa|id_ed25519|private_key|api_key)([._-]|$)", p.casefold())
        for p in path.parts) and path.suffix.casefold() not in (".key", ".pem", ".p12", ".pfx", ".jks", ".kdbx"))


def project_bytes(path, limit, *, size_only=False):
    """Read at most limit + 1 bytes for a bundle or owner preview, refusing links at every step."""
    if not allowed(path):
        return None
    with ExitStack() as stack:
        try:
            parent = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, parent)
            for part in path.parts[:-1]:
                parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                stack.callback(os.close, parent)
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            stack.callback(os.close, fd)
        except (OSError, ValueError):
            return None
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None
        if size_only:   # Polls check the bundle without reading its contents.
            return info.st_size
        with os.fdopen(fd, "rb", closefd=False) as src:
            return src.read(limit + 1)


@contextmanager
def bundle(files):
    """Stage selected regular files at project-relative paths. Never follow a link."""
    with tempfile.TemporaryDirectory(prefix="lab-agy-") as folder:
        remaining = MAX_BUNDLE
        for index, name in enumerate(files):
            if index >= 128:
                raise ValueError("too many agy bundle files")
            path = Path(name)
            if path.is_absolute():
                if not path.is_relative_to(ROOT):
                    continue
                path = path.relative_to(ROOT)
            data = project_bytes(path, remaining)
            if data is None:
                continue
            if len(data) > remaining:
                raise ValueError("agy bundle exceeds its byte limit")
            target = Path(folder, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            remaining -= len(data)
        yield folder


def complete(folder, files):
    return all(allowed(Path(name)) and Path(folder, name).is_file() for name in files)


def problem():
    return None if shutil.which("agy") else "agy (Gemini) is not installed on this computer."


def _run(args, folder, timeout, run=None, notice=None):
    env = {k: v for k, v in cast.codex_env(None).items() if not k.startswith(("LAB_", "CLAUDE")) and k not in ("PWD", "OLDPWD")}
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "1"
    cmd = ["agy", *args]
    deadline = time.monotonic() + timeout
    # ponytail: a file, so that a child left holding standard error delays nothing; its size is bounded only by the timeout
    with tempfile.TemporaryFile() as side, cast.provider_start("gemini", cmd, cwd=folder, env=env, start_new_session=run is not None, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=side) as proc, selectors.DefaultSelector() as selector:
        try:
            if run is not None:
                run["proc"] = proc
                if run["stopped"]:
                    proc.kill()
            # A failed preflight, version check or process start sent no prompt.
            if notice:
                cast.private_notice(*notice)
            selector.register(proc.stdout, selectors.EVENT_READ)
            data = bytearray()
            while True:
                left = deadline - time.monotonic()
                if left <= 0 or not selector.select(left):
                    raise subprocess.TimeoutExpired(cmd, timeout)
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                if len(data) + len(chunk) > MAX_OUTPUT:
                    raise ValueError("agy output exceeds its byte limit")
                data.extend(chunk)
            code = proc.wait(timeout=max(0, deadline - time.monotonic()))
            side.seek(max(0, side.seek(0, os.SEEK_END) - MAX_SIDE))
            return subprocess.CompletedProcess(cmd, code, data.decode(), " ".join(side.read(MAX_SIDE).decode("utf-8", "replace").split()))
        finally:
            if run is not None:
                run["proc"] = None
            if proc.poll() is None:
                proc.kill()


@lru_cache(maxsize=1)
def version():
    try:
        with bundle(()) as folder:
            r = _run(["--version"], folder, 10)
            if not r.returncode and r.stdout.strip():
                return r.stdout.strip().splitlines()[0][:80]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return "unknown"


def agy_json(prompt, schema=None, model=None, files=(), timeout=900, *, effort=None, strict=False, advisor_run=None, verify_bundle=None, notice_for=None, bundle_dir=None):
    """Return the same fields as cast.claude_json. P0-8 still needs to confirm live schema and sandbox behavior."""
    out = dict(answer=None, error=None, model="gemini", tokens_in=None, tokens_out=None)
    side = ""
    try:
        if why := cast.forbidden("gemini") or problem():
            return dict(out, error=why)
        out["model"] = f"gemini (agy {version()})"
        deny = ["command(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "mcp(*)"]
        has_files = bool(files or bundle_dir)
        if not has_files:
            deny.append("read_file(*)")
        settings = dict(toolPermission="request-review" if has_files else "strict", permissions=dict(deny=deny))
        args = ["-p", prompt, "--mode", "plan", "--sandbox", "--no-server", "--disable-slash-commands",
                "--settings", json.dumps(settings), "--output-format", "stream-json"]
        if effort in cast.EFFORTS:
            args += ["--effort", effort]
        if model:
            if not cast.CLAUDE_MODEL_NAME.fullmatch(model):
                return dict(out, error="Invalid Gemini model name.")
            args += ["--model", model]
        if schema:
            args += ["--json-schema", json.dumps(schema)]
        with (nullcontext(bundle_dir) if bundle_dir is not None else bundle(files)) as folder:
            if why := cast.forbidden("gemini"):
                return dict(out, error=why)
            if bundle_dir is not None and (os.path.islink(folder) or not os.path.isdir(folder)):
                return dict(out, error="A required Gemini input could not be staged. Nothing was sent.")
            if (strict or advisor_run is not None) and not complete(folder, files):
                return dict(out, error="A required Gemini input could not be staged. Nothing was sent.")
            if advisor_run is not None and advisor_run["stopped"]:
                return dict(out, error="Stopped.")
            if verify_bundle and not verify_bundle(folder):
                return dict(out, error="The review inputs changed. Nothing was sent.")
            r = _run(args, folder, timeout, advisor_run, (notice_for, "gemini", prompt) if notice_for else None)
        side = " It wrote: " + r.stderr if r.stderr else ""   # where a usage limit can show
        result = next(results(r.stdout), {})
        usage = result.get("usage", {})
        if not valid_usage(usage):
            return dict(out, error="agy returned invalid token counts.")
        if usage:
            out.update(tokens_in=usage.get("input_tokens", 0) + usage.get("cache_read_tokens", 0), tokens_out=usage.get("output_tokens"))
        if r.returncode or result.get("status") != "SUCCESS":
            return dict(out, error=f"agy failed ({result.get('status') or 'no result'}, exit {r.returncode}).{side}")
        text = result.get("response")
        if not isinstance(text, str) or not text.strip():
            return dict(out, error="agy returned no usable answer.")
        text.encode("utf-8")   # Escaped lone surrogates cannot be shown or saved.
        answer = json.loads(text, object_pairs_hook=unique_keys) if schema else text.strip()
        if schema and not strict:   # strict reviewers check the entire original object in engine_run.record
            answer = cast.fits(answer, schema)
        if answer is None or answer == "":
            return dict(out, error="agy returned no usable answer.")
        return dict(out, answer=answer)
    except cast.ProviderBlocked as e:
        return dict(out, error=str(e))
    except subprocess.TimeoutExpired:
        return dict(out, error="agy timed out.")
    except Exception as e:  # noqa: BLE001  a broken stream or file must not stop the Lab
        return dict(out, error=f"agy failed ({type(e).__name__}).{side}")


def ask_owl(prompt, files, model, effort, *, running=None, ran=None):
    """The owl's read-only chat. Never store the chat in the log."""
    if why := cast.family_problem("gemini", gemini_ok=True):
        return None, why
    started, result = time.time(), {}
    if running is not None:
        running.append(started)
    try:
        result = agy_json(prompt, model=model or None, files=files, timeout=240, effort=effort, notice_for="owl")
        if ran is not None:
            ran.update(family="gemini", model=model or result["model"])
        return result["answer"], result["error"]
    finally:
        if running is not None:
            running.remove(started)
        try:
            cast.log_put(cast.record(run=cast.new_run(), who="owl", name="Question", started=started, ended=time.time(),
                                     status="done" if result.get("answer") else "failed", model=result.get("model") or "gemini",
                                     tokens_in=result.get("tokens_in"), tokens_out=result.get("tokens_out")))
        except Exception:  # noqa: BLE001  an unavailable log must not hide an answer
            pass
