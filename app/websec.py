"""The headers that keep a page of the Lab from running scripts it did not write itself.

    nonce()             the nonce of the request this thread is answering, made on first use
    nonced(s)           s with the nonce on its leading script tag; only for HTML the server writes, never a page's text
    local_katex(dir)    True when vendor/katex under dir holds all three KaTeX files as regular, non-symlink files
    headers(h, ...)     the CSP, nosniff and referrer headers of a response; a raw file of the project (h.raw_file: its type) is sandboxed unless inert
"""
import os
import secrets
import stat
import threading

KATEX = "https://cdn.jsdelivr.net/npm/katex@0.16.11/"
KATEX_SRI = {
    "katex.min.css": "sha384-nB0miv6/jRmo5UMMR1wu3Gz6NLsoTkbqJghGIsx//Rlm+ZU03BU6SQNC66uf4l5+",
    "katex.min.js": "sha384-7zkQWkzuo3B5mTepMUcHkMB5jZaolc2xDwL6VFqjFALcbeS9Ggm/Yr2r3Dy4lfFg",
    "auto-render.min.js": "sha384-43gviWU0YVjaDtb/GhzOouOXtZMP/7XUzwPTstBeZFe/+rCMvRwr4yROQP43s0Xk",
}
KATEX_VENDOR_FILES = ("katex.min.css", "katex.min.js", "auto-render.min.js")
ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
INERT = ("image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp", "image/x-icon", "image/vnd.microsoft.icon",
         "audio/mpeg", "audio/ogg", "audio/wav", "audio/x-wav", "audio/webm", "video/mp4", "video/webm", "video/ogg",
         "font/woff2", "font/woff", "font/ttf", "font/otf", "text/plain", "text/csv")   # exact types a browser shows without running anything
LOCAL = threading.local()   # one request at a time per thread (ThreadingHTTPServer)


def nonce():
    if not getattr(LOCAL, "nonce", None):
        LOCAL.nonce = secrets.token_urlsafe(16)
    return LOCAL.nonce


def nonced(s):
    return s.replace("<script", f'<script nonce="{nonce()}"', 1)   # once: "<script" in its JSON data is text, not a tag


def offline_assets_env():
    """True when LAB_OFFLINE_ASSETS requests offline/local-only asset serving (no external CDNs)."""
    return os.environ.get("LAB_OFFLINE_ASSETS", "").strip().lower() in ("1", "true", "yes")


def local_katex(assets_dir=None):
    """True when vendor/katex under assets_dir holds all three KaTeX files as regular, non-symlink files."""
    base = assets_dir if assets_dir is not None else ASSETS_DIR
    if not base or not os.path.isdir(base):
        return False
    cur = base
    for part in ("vendor", "katex"):
        cur = os.path.join(cur, part)
        try:
            st = os.lstat(cur)
        except OSError:
            return False
        if not stat.S_ISDIR(st.st_mode):
            return False
    for name in KATEX_VENDOR_FILES:
        p = os.path.join(cur, name)
        try:
            st = os.lstat(p)
        except OSError:
            return False
        if not stat.S_ISREG(st.st_mode):
            return False
    return True


def headers(h, *, assets_dir=None, offline_fonts=None):
    """Sent with every response. The nonce is dropped once sent, so the next request on this thread gets a new one."""
    raw = getattr(h, "raw_file", None)
    if raw == "application/pdf":   # the sandbox directive stops the browser's PDF viewer: a policy that allows nothing instead
        ancestor = "self" if getattr(h, "paper_pdf", False) is True else "none"
        csp = f"default-src 'none'; frame-ancestors '{ancestor}'"
    elif raw and raw not in INERT:   # a file of the project shown as it is: no script, no form, an origin of its own
        csp = "sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; frame-ancestors 'none'"
    else:   # the style attributes of the UI, the <style> in SVG figures and KaTeX need inline styles
        env_offline = offline_assets_env()
        no_fonts = env_offline if offline_fonts is None else bool(offline_fonts)
        no_katex_cdn = no_fonts or local_katex(assets_dir)
        style_src = ["'self'", "'unsafe-inline'"]
        font_src = ["'self'"]
        if not no_fonts:
            style_src.append("https://fonts.googleapis.com")
            font_src.append("https://fonts.gstatic.com")
        if not no_katex_cdn:
            style_src.append(KATEX)
            font_src.append(KATEX)
        csp = (f"default-src 'none'; script-src 'nonce-{nonce()}'; img-src 'self' data:; connect-src 'self'; "
               f"style-src {' '.join(style_src)}; "
               f"font-src {' '.join(font_src)}; base-uri 'none'; form-action 'none'; object-src 'none'; frame-ancestors 'none'")
        if not raw and getattr(h, "paper_page", False) is True:
            csp += "; frame-src 'self'"
    h.send_header("Content-Security-Policy", csp)
    h.send_header("X-Content-Type-Options", "nosniff")
    h.send_header("Referrer-Policy", "no-referrer")
    LOCAL.nonce = None
