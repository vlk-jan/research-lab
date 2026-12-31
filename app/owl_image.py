"""One owner's pasted raster, carried only with this owl question. The server accepts pixels, never a path or a container."""
import base64
import os
from pathlib import Path
import struct
import tempfile
import zlib

LIMIT = 2 * 1024 * 1024
REFUSED = "Paste a single PNG of up to 2,097,152 pixels and at most 4096 pixels per side."


def png(image):
    if not isinstance(image, dict) or set(image) != {"width", "height", "rgba"}:
        raise ValueError(REFUSED)
    width, height, rgba = image["width"], image["height"], image["rgba"]
    if not all(type(n) is int and 0 < n <= 4096 for n in (width, height)) or width * height > LIMIT:
        raise ValueError(REFUSED)
    size = 4 * width * height
    if not isinstance(rgba, str) or len(rgba) != 4 * ((size + 2) // 3):
        raise ValueError(REFUSED)
    pixels = base64.b64decode(rgba, validate=True)
    if len(pixels) != size:
        raise ValueError(REFUSED)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    stride = 4 * width
    rows = b"".join(b"\0" + pixels[i:i + stride] for i in range(0, size, stride))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b"")


def answer(sv, parts, settings, pixels):
    home = Path(sv.guard_home())
    if home.resolve() != home or home.is_relative_to(Path(sv.ROOT).resolve()) or home.stat().st_mode & 0o077 or home.stat().st_uid != os.getuid():
        return None, "A private folder outside the project is needed for an image.", None
    with tempfile.TemporaryDirectory(dir=home) as folder:
        path, out = Path(folder, "paste.png"), Path(folder, "answer.md")
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "wb") as f:
            f.write(pixels)
        cast = sv.castlib
        args = cast.codex_args("owl", s=settings, family="chatgpt")
        cmd = ["codex", "exec", "-s", "read-only", "--ephemeral", "--color", "never", "--json", "-C", sv.ROOT,
               *args, "-c", 'model_provider="openai"', "--image", str(path), "-o", str(out), "-"]
        r = cast.provider_text(cmd, family="chatgpt", notice=("owl", parts), timeout=240, env=cast.codex_env("chatgpt"), prompt="\n\n".join(parts))
        text = (sv.read_inside(str(out), folder, head=1 << 20) or b"").decode("utf-8", "replace").strip()
        if r.returncode or not text:
            return None, "No answer to the image. Choose a ChatGPT model that accepts images and paste it again.", r
        return text, None, r
