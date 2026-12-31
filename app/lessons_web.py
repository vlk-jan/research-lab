"""A link from the Archmage's chat can offer a lesson. Only the owner's Add saves one."""
import hmac
import html
import re
import urllib.parse

import cast
import seal
import standing


def lesson_links(text):
    """Only a final line outside a fenced example is a suggestion."""
    before, _, line = text.rstrip().rpartition("\n")
    m = re.fullmatch(r"Lesson for ([^:\n]{1,80}):[ \t]+(.{1,1000})", line)
    if not m:
        return text
    fence = ""
    for row in before.splitlines():
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}[ \t]*", row):
                fence = ""
        elif start := re.match(r" {0,3}(```+|~~~+)", row):
            fence = start[1]
    if fence:
        return text
    role, sentence = m[1].casefold().removeprefix("the ").strip(), m[2].strip()
    for cid, c in cast.registry().items():
        if role and role in (cid, c.get("subagent"), c["name"].casefold().removeprefix("the ")):
            mark = seal.mark("lesson", cid, sentence)
            if mark:
                url = f"/cast/{cid}?lesson={urllib.parse.quote(sentence, safe='')}&mark={mark}&chat=closed#lesson-suggestion"
                label = re.sub(r"([\\\[\]`*_])", r"\\\1", line)
                return (before + "\n" if before else "") + f"[{label}]({url})"
    return text


def suggestion(cid, lesson, mark):
    """The mark binds a role and text, not the authorship of the stored chat or the owner's consent."""
    if not lesson or not mark or len(lesson) > 1000 or not mark.isascii():
        return ""
    expected = seal.mark("lesson", cid, lesson)
    if not expected or not hmac.compare_digest(mark, expected):
        return ""
    # A signed link can outlive an Add or Delete. Check the same line the owner would save.
    if why := standing.lesson_problem(cid, " ".join(lesson.split())):
        return f'<p id="lesson-suggestion">{html.escape(why)}</p>'
    text = html.escape(lesson)
    return (f'<p id="lesson-suggestion">Suggestion from a link. This lesson has not been added.</p><blockquote>{text}</blockquote>'
            f'<button type="button" class="vl" data-lesson="{text}">Copy to the lesson box</button>')
