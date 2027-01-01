"""Safe import of an external Markdown or plain-text file into <Lab folder>/pages/.

    import_page(src_path, dest_rel, *, root=None, labrel=None, overwrite=False, strict_private=False)

Validates the source file (regular .md/.txt file, no symlink, size capped at 2 MiB, valid UTF-8)
and destination path (strictly relative .md path inside <lab>/pages/, refusing `..`, absolute
paths, symlinks, hidden segments, and standing Lab files). Sanitizes control characters, strips
dangerous raw HTML tags (<script>, <iframe>, <object>, <embed>, <style>, etc.), checks relative
Markdown links/images for escaping or missing targets, checks `private_words` from lab.json, and
writes atomically.
"""
import json
import os
import re
import stat
import tempfile
import unicodedata
import urllib.parse

MAX_BYTES = 2 * 1024 * 1024  # 2 MiB
ALLOWED_SRC_EXTS = (".md", ".txt")
# Standing files/folders under <lab>/pages/ (matching app/guard.py STANDING)
STANDING_PAGES = ("guide/lessons", "guide/briefs", "reviews/briefs", "guide/writer.md")

CONTROL_RX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Dangerous raw HTML blocks and standalone tags (aligned with app/scrub.py GONE)
DANGEROUS_BLOCK_TAGS = ("script", "iframe", "object", "applet", "style", "frameset")
DANGEROUS_SINGLE_TAGS = (*DANGEROUS_BLOCK_TAGS, "embed", "base", "meta")
DANGEROUS_BLOCK_RX = re.compile(
    r"<(" + "|".join(DANGEROUS_BLOCK_TAGS) + r")\b[^>]*>.*?</\1\s*>",
    re.I | re.S,
)
DANGEROUS_TAG_RX = re.compile(
    r"</?(" + "|".join(DANGEROUS_SINGLE_TAGS) + r")\b[^>]*/?>",
    re.I,
)

# Markdown links and images: [text](target "optional title") or ![alt](target)
MD_LINK_RX = re.compile(r"(!?\[[^\]]*\])\(([^)\n]+)\)")
WORD_SEP = r"(?:\s|[+_.\-/]|%20)+"


def _plainer(text):
    return "".join(ch for ch in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(ch)).casefold()


def _inside(path, base):
    if "\0" in path or "\0" in base:
        return False
    rp, rb = os.path.realpath(path), os.path.realpath(base)
    return rp == rb or rp.startswith(rb + os.sep)


def _resolve_lab(root, labrel):
    if root is None or labrel is None:
        import project
        if root is None:
            root = project.ROOT
        if labrel is None:
            labrel = project.LABREL
    if not isinstance(root, str) or not root or "\0" in root:
        raise ValueError("invalid project root")
    if not isinstance(labrel, str) or not labrel or "\0" in labrel or os.path.isabs(labrel) or ".." in labrel.replace("\\", "/").split("/"):
        raise ValueError(f"invalid labrel: {labrel!r}")
    root_real = os.path.realpath(root)
    lab_dir = os.path.join(root_real, labrel)
    if not _inside(lab_dir, root_real):
        raise ValueError(f"lab folder escapes project root: {labrel!r}")
    pages_dir = os.path.join(lab_dir, "pages")
    return root_real, labrel.strip("/"), lab_dir, pages_dir


def _read_source(src_path):
    if not isinstance(src_path, str) or not src_path.strip() or "\0" in src_path:
        raise ValueError("source path must be a non-empty path")
    _, ext = os.path.splitext(src_path)
    if ext.lower() not in ALLOWED_SRC_EXTS:
        raise ValueError(f"source file must have .md or .txt extension, got {ext or '(none)'!r}")
    if os.path.islink(src_path):
        raise ValueError(f"refusing to import symlinked source file: {src_path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(src_path, flags)
    except OSError as e:
        raise ValueError(f"cannot open source file {src_path!r}: {e.strerror or e}") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"source path is not a regular file: {src_path}")
        if st.st_size > MAX_BYTES:
            raise ValueError(f"source file exceeds {MAX_BYTES} byte limit ({st.st_size} bytes)")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_BYTES:
                raise ValueError(f"source file exceeds {MAX_BYTES} byte limit")
            chunks.append(chunk)
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"source file is not valid UTF-8: {src_path}") from None


def _validate_dest(dest_rel, pages_dir):
    if not isinstance(dest_rel, str) or not dest_rel.strip() or "\0" in dest_rel:
        raise ValueError("destination path must be a non-empty relative .md path")
    if "\\" in dest_rel or dest_rel.startswith(("/", "~")):
        raise ValueError(f"destination path must be a relative path inside pages/: {dest_rel!r}")
    if CONTROL_RX.search(dest_rel) or "\n" in dest_rel or "\r" in dest_rel:
        raise ValueError(f"destination path contains invalid control characters: {dest_rel!r}")
    parts = dest_rel.split("/")
    if any(not p or p in (".", "..") or p.startswith(".") or ":" in p for p in parts):
        raise ValueError(f"unsafe destination path: {dest_rel!r}")
    if not parts[-1].lower().endswith(".md"):
        raise ValueError(f"destination path must end with .md: {dest_rel!r}")

    norm_rel = "/".join(parts)
    folded = norm_rel.casefold()
    for st_path in STANDING_PAGES:
        if folded == st_path or folded.startswith(st_path + "/"):
            raise ValueError(f"refusing to write standing Lab file: {norm_rel}")

    if os.path.islink(pages_dir):
        raise ValueError("pages directory is a symlink; refusing import")

    pages_real = os.path.realpath(pages_dir)
    cur = pages_dir
    for i, part in enumerate(parts):
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            raise ValueError(f"refusing symlink in destination path: {norm_rel}")
        if i < len(parts) - 1 and os.path.exists(cur) and not os.path.isdir(cur):
            raise ValueError(f"destination parent is not a directory: {norm_rel}")

    dest = os.path.join(pages_dir, *parts)
    dest_parent_real = os.path.realpath(os.path.dirname(dest))
    dest_real = os.path.join(dest_parent_real, os.path.basename(dest))
    if not (dest_real.startswith(pages_real + os.sep)):
        raise ValueError(f"destination escapes pages/: {norm_rel}")
    return dest, norm_rel


def _sanitize_text(text, warnings):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text, ctrl_n = CONTROL_RX.subn("", text)
    if ctrl_n:
        warnings.append(f"removed {ctrl_n} control character(s)")

    stripped_tags = []

    def _drop_block(m):
        stripped_tags.append(m.group(1).lower())
        return ""

    def _drop_tag(m):
        stripped_tags.append(m.group(1).lower())
        return ""

    text = DANGEROUS_BLOCK_RX.sub(_drop_block, text)
    text = DANGEROUS_TAG_RX.sub(_drop_tag, text)
    if stripped_tags:
        names = ", ".join(sorted(set(stripped_tags)))
        warnings.append(f"stripped dangerous raw HTML tag(s): {names}")
    return text


def _extract_link_target(raw):
    s = raw.strip()
    if s.startswith("<"):
        end = s.find(">")
        if end != -1:
            return s[1:end].strip()
    # Strip optional markdown title after whitespace
    return s.split()[0] if s else ""


def _check_links(text, dest, pages_dir, labrel, warnings):
    pages_real = os.path.realpath(pages_dir)
    dest_dir = os.path.dirname(dest)
    seen = set()
    for m in MD_LINK_RX.finditer(text):
        target = _extract_link_target(m.group(2))
        if not target or target in seen:
            continue
        seen.add(target)
        low = target.lower()
        if low.startswith(("http://", "https://", "mailto:", "data:", "#")):
            continue
        if re.match(r"^[a-z][a-z0-9+.-]*:", low):
            warnings.append(f"suspicious link scheme in {target!r}")
            continue
        path_part = urllib.parse.unquote(re.split(r"[?#]", target, maxsplit=1)[0])
        if not path_part:
            continue
        if path_part.startswith("/"):
            warnings.append(f"escaping link target: {target!r} (absolute path outside {labrel}/pages/)")
            continue
        resolved = os.path.normpath(os.path.join(dest_dir, path_part))
        # Check containment using both lexical normpath and realpath
        norm_pages = os.path.normpath(pages_dir)
        in_lexical = resolved == norm_pages or resolved.startswith(norm_pages + os.sep)
        in_real = _inside(resolved, pages_real)
        if not in_lexical or not in_real:
            warnings.append(f"escaping link target: {target!r} (points outside {labrel}/pages/)")
        elif not os.path.exists(resolved):
            warnings.append(f"broken relative link target: {target!r} (not found)")


def _check_private_words(text, lab_dir, strict_private, warnings):
    cfg_path = os.path.join(lab_dir, "lab.json")
    if not os.path.isfile(cfg_path) or os.path.islink(cfg_path):
        return
    try:
        with open(cfg_path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        msg = f"could not read lab.json to check private_words: {e}"
        if strict_private:
            raise ValueError(msg) from None
        warnings.append(msg)
        return
    words = raw.get("private_words", []) if isinstance(raw, dict) else []
    if not isinstance(words, list) or not all(isinstance(w, str) and w.strip() for w in words):
        msg = "private_words in lab.json is not a valid list of words"
        if strict_private:
            raise ValueError(msg)
        warnings.append(msg)
        return
    if not words:
        return
    plain = _plainer(text)
    hits = []
    for w in words:
        parts = [re.escape(p) for p in _plainer(w).split()]
        if parts and re.search(r"(?<![a-z0-9])" + WORD_SEP.join(parts) + r"(?![a-z0-9])", plain):
            hits.append(w.strip())
    if hits:
        for h in hits:
            warnings.append(f"contains private_word {h!r} from lab.json")
        if strict_private:
            raise ValueError("refused by --strict-private: content contains private_word(s): " + ", ".join(repr(h) for h in hits))


def import_page(src_path, dest_rel, *, root=None, labrel=None, overwrite=False, strict_private=False):
    """Safely import a .md or .txt file into <PAGES>/<dest_rel>.

    Returns {"dest": <abs path>, "warnings": [...], "bytes": <int>}.
    Raises ValueError on validation/security/strict-private failures, or FileExistsError when
    the destination exists and overwrite=False.
    """
    _, labrel, lab_dir, pages_dir = _resolve_lab(root, labrel)
    text = _read_source(src_path)
    dest, norm_rel = _validate_dest(dest_rel, pages_dir)

    if os.path.lexists(dest):
        if os.path.islink(dest):
            raise ValueError(f"refusing to overwrite symlink: {norm_rel}")
        if os.path.isdir(dest):
            raise ValueError(f"destination is a directory: {norm_rel}")
        if not overwrite:
            raise FileExistsError(f"destination already exists: {norm_rel} (use overwrite=True or --overwrite)")

    warnings = []
    text = _sanitize_text(text, warnings)
    _check_links(text, dest, pages_dir, labrel, warnings)
    _check_private_words(text, lab_dir, strict_private, warnings)

    parent = os.path.dirname(dest)
    os.makedirs(parent, exist_ok=True)
    # Re-verify parent realpath after creation
    if not _inside(parent, pages_dir):
        raise ValueError(f"destination parent escapes pages/: {norm_rel}")
    if os.path.islink(dest):
        raise ValueError(f"refusing to write through symlink: {norm_rel}")

    encoded = text.encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=".import-", dir=parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(encoded)
        os.replace(tmp, dest)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

    return {"dest": dest, "warnings": warnings, "bytes": len(encoded)}
