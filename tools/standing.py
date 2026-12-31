"""The standing text: what a character is always sent as instructions, before any task.

    python <Lab folder>/tools/standing.py    one row per character: files, characters

    files(cid)            [(absolute path, text)] that the character cid is always sent, by the family it runs on now
    problems()            lines for `lab check`: a hidden character (counted), a character sent more than LIMIT (a NOTE)
    lesson_problem(cid, line)   a sentence when a new lesson is already in the file or holds a hidden character; else None
"""
import os
import re
import stat
import unicodedata

import cast
import engines
from project import LABREL, OWN, PAGES, ROOT, inside

LIMIT = 28000   # a tenth above the heaviest character of a fresh project: a new project is quiet, one that grows is named


def read(path):
    try:
        if not any(inside(path, d) for d in OWN):
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8", errors="replace") as f:
            return f.read() if stat.S_ISREG(os.fstat(fd).st_mode) else None
    except OSError:
        return None


def files(cid, errors=None):
    c = cast.registry().get(cid) or {}
    also = c.get("also", [])
    names = [c[k] for k in ("instruction", "lessons", "agent") if c.get(k) is not None]
    extras = [a.get("path") if isinstance(a, dict) else None for a in also] if isinstance(also, list) else [None]
    names.extend(extras)
    if errors is not None and any(not isinstance(p, str) for p in names):
        errors.append(f"CAST {LABREL}/cast.json: {cid} has invalid instruction paths")
    if engines.off_claude({}, c):   # engine_run.py sends the agent body only
        if not isinstance(c.get("agent"), str):
            return []
        path = os.path.join(ROOT, c["agent"])
        text = read(path)
        return [] if text is None else [(os.path.realpath(path), re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S).strip())]
    paths = [os.path.join(ROOT, p) for p in names if isinstance(p, str) and p]
    if str(c.get("subagent") or "").startswith("review-"):
        paths += [os.path.join(PAGES, "reviews", "briefs", "common.md"), os.path.join(PAGES, "guide", "writing.md")]
    if cid == "herald":   # The morning briefing reads both fixed pages even with a custom cast.
        paths += [os.path.join(PAGES, "guide", "briefs", "herald.md"), os.path.join(PAGES, "guide", "what-matters.md")]
    if cid == "writer" and not any(isinstance(p, str) and p.endswith("/writer_chat.md") for p in extras):
        paths.append(os.path.join(PAGES, "guide", "briefs", "writer_chat.md"))
    if c.get("kind") == "writer":   # in the system prompt of his chat, and named to him by write.py
        paths.append(os.path.join(PAGES, "guide", "writing.md"))
    # Non-Claude reviewer runs returned above. Only voices follow the provider fallback here.
    family = cast.family_now(c)[0] if cid in engines.ANY_FAMILY else "claude"
    if family == "claude" and cast.tier(c) != "voice":   # a voice runs with --safe-mode (claude_json, the Writer's chat): no CLAUDE.md
        paths.append(os.path.join(ROOT, "CLAUDE.md"))
    elif family in cast.CODEX_FAMILIES:   # codex exec -C ROOT reads the AGENTS.md at the top; a family the Lab does not know runs nothing
        paths.append(os.path.join(ROOT, "AGENTS.md"))
    out = {}
    for p in paths:
        text = read(p)
        if text is not None:
            out.setdefault(os.path.realpath(p), text)
    return list(out.items())


BLANK = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2065, 0x2800, 0x3164, 0xFFA0}   # fillers, the blank braille pattern and other marks that show nothing


def emoji_part(line, i):
    def picture(j):
        if not 0 <= j < len(line):
            return False
        ch = line[j]
        return ch in "©®‼⁉™ℹ〰〽㊗㊙" or unicodedata.category(ch) in ("So", "Sm") and (0x2190 <= ord(ch) <= 0x2BFF or 0x1F000 <= ord(ch) <= 0x1FAFF)

    if line[i] in "\ufe0e\ufe0f":
        return picture(i - 1) or i > 0 and line[i - 1] in "#*0123456789" and line[i + 1:i + 2] == "\u20e3"
    if line[i] == "\u200d" and picture(i + 1):
        left = i - 1
        if left >= 0 and (line[left] == "\ufe0f" or "🏻" <= line[left] <= "🏿"):
            left -= 1
        return picture(left)
    return False


def hidden(text):
    """(line, code point) of each character that cannot be seen: category Cf (zero-width, bidirectional and tag
    characters), a control character other than tab, carriage return and form feed (an escape, a backspace, a line
    break other than \n), a variation selector, a filler, and the rest of the plane-14 block that has no picture."""
    return [(n, f"U+{ord(ch):04X}") for n, ln in enumerate(text.split("\n"), 1) for i, ch in enumerate(ln)   # only \n ends a line: splitlines() would hide the other breaks
            if (unicodedata.category(ch) == "Cf" or unicodedata.category(ch) == "Cc" and ch not in "\t\r\f"
            or 0xFE00 <= ord(ch) <= 0xFE0F or 0xE0000 <= ord(ch) <= 0xE0FFF or 0x180B <= ord(ch) <= 0x180F or ord(ch) in BLANK)
            and ch != "\u00ad" and not emoji_part(ln, i)]


def problems():
    out, seen = [], {}
    for cid in cast.registry():
        got = files(cid, out)
        seen.update((p, read(p) or "") for p, _ in got)   # the whole file on disk, frontmatter too, so the line numbers are right
        size = sum(len(t) for _, t in got)
        if size > LIMIT:
            out.append(f"NOTE {LABREL}/cast.json: {cid} is sent {size:,} characters of standing text, more than {LIMIT:,}")
    agents = read(os.path.join(ROOT, "AGENTS.md"))
    if agents is not None:
        seen.setdefault(os.path.realpath(os.path.join(ROOT, "AGENTS.md")), agents)
    for p, text in sorted(seen.items()):
        for n, code in hidden(text.removeprefix("\ufeff")):
            out.append(f"HIDDEN {os.path.relpath(p, os.path.realpath(ROOT))}:{n}: the character {code} is not visible and goes to a model as an instruction")
    return out


def lesson_problem(cid, line):
    if hidden(line):
        return "The lesson holds a character that cannot be seen, so it was not saved."
    if line in [re.sub(r"^[\d.]+: ", "", x) for x in cast.lessons(cid)]:   # the same sentence on another day is the same lesson
        return "That lesson is already in the file."
    return None


def main():
    for cid in cast.registry():
        got = files(cid)
        print(f"{cid:<16} {len(got):>2} files {sum(len(t) for _, t in got):>8,} characters")


if __name__ == "__main__":
    main()
