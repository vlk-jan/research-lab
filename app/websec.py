"""The headers that keep a page of the Lab from running scripts it did not write itself.

    nonce()             the nonce of the request this thread is answering, made on first use
    nonced(s)           s with the nonce on its leading script tag; only for HTML the server writes, never a page's text
    local_katex(dir)    True when vendor/katex under dir holds the pinned KaTeX files and fonts, unchanged
    katex_problem(dir)  what is wrong with them, in words; None when nothing is
    install_katex(dir)  download them there; nothing is written unless every file has its pinned hash
    headers(h, ...)     the CSP, nosniff and referrer headers of a response; a raw file of the project (h.raw_file: its type) is sandboxed unless inert
"""
import base64
import hashlib
import os
import secrets
import stat
import threading
import urllib.request

KATEX = "https://cdn.jsdelivr.net/npm/katex@0.16.11/"
KATEX_SRI = {
    "katex.min.css": "sha384-nB0miv6/jRmo5UMMR1wu3Gz6NLsoTkbqJghGIsx//Rlm+ZU03BU6SQNC66uf4l5+",
    "katex.min.js": "sha384-7zkQWkzuo3B5mTepMUcHkMB5jZaolc2xDwL6VFqjFALcbeS9Ggm/Yr2r3Dy4lfFg",
    "auto-render.min.js": "sha384-43gviWU0YVjaDtb/GhzOouOXtZMP/7XUzwPTstBeZFe/+rCMvRwr4yROQP43s0Xk",
    # the fonts of katex.min.css, woff2 only: a browser that reads it asks for no other format
    "fonts/KaTeX_AMS-Regular.woff2": "sha384-PY9KakbvJJoGRFr9TsImY6e9PzVmMRFtphQ0xTPhQj7VgIR9nnPXP2nA4P49sNux",
    "fonts/KaTeX_Caligraphic-Bold.woff2": "sha384-GhFwF3Lk94gRRX3fKvK8qVRIaPRKBawaOWoLpTeJCC1rYaTrY7A8sjVjyaJCdvb0",
    "fonts/KaTeX_Caligraphic-Regular.woff2": "sha384-0LpsQdZ8FRkW+0vIhMl+kNMsgYPhTA7pbCJDt43k6AHTpq7dv67sLl+bIaMuOiON",
    "fonts/KaTeX_Fraktur-Bold.woff2": "sha384-23N9yDc6628Shv+2pdeDIDYIXemJPKfZaANtneHGjhBoaxqeQsZQFBRLj+0/drG9",
    "fonts/KaTeX_Fraktur-Regular.woff2": "sha384-N4B5/o3aSwC8EE7MIGghu2mB6cSIwYHNyiY9bhuVnozyLoHpYT+VEEjdYqJ+7mN7",
    "fonts/KaTeX_Main-Bold.woff2": "sha384-MnzwPa3V5+Sly78huHTxfNszB+vQQmvhX4O4+m3UZ7LzQoA9wxEhsgxQsvW1y8dV",
    "fonts/KaTeX_Main-BoldItalic.woff2": "sha384-XtHiL6YLLShFl6oq2ZOcqTQBsloU+AvJDaGE7Xz/76bt4BWZuJn8tsj7dHnKndKi",
    "fonts/KaTeX_Main-Italic.woff2": "sha384-pZ+saBD2/qiUjsKqk1z1NqixWQMZGxYCRcit0Dqfscp5Mj2xUX8bxMm8iKOYsAsQ",
    "fonts/KaTeX_Main-Regular.woff2": "sha384-K4rU/m6R4ygdFA2s4iphVuNOm4ksiQlo7BPut2DKbuGQFsmOTsh1vie2QdS8+qD/",
    "fonts/KaTeX_Math-BoldItalic.woff2": "sha384-/bG/IuB65SsDidFgz28e7vwT1pxHih+EkPgQpjqmDVtOaSsPi/CXI7uT4nJnozAI",
    "fonts/KaTeX_Math-Italic.woff2": "sha384-ahAgpD3waV7F+QiHuM0WaQnVF/FMS0RXhS0dsThbGBuwv3RPHoxvT/8UGwzyOATH",
    "fonts/KaTeX_SansSerif-Bold.woff2": "sha384-FWRmzdMUcxpbgWzOqA1THk/7QOuMshS6cTUeprW3TVnzjVrGnO9oCvWhE9lEwgGX",
    "fonts/KaTeX_SansSerif-Italic.woff2": "sha384-cIAn4buHZvRkXL5LFuK8pAPVzxv0niY78zTOBRHvRmalHZh9IYFAzZQPwNnHj05g",
    "fonts/KaTeX_SansSerif-Regular.woff2": "sha384-hFb2fFUxKsM3r80syP3hRUPdmRjMS09eYDF7almTU926xWabYjc1wdbrC7CaV5N/",
    "fonts/KaTeX_Script-Regular.woff2": "sha384-A6AdZ/mywRJao07EiGdwk4swWZyx+X1pi9aYMAdEYNUcIzbZzbrOlEnIBFn2tUvI",
    "fonts/KaTeX_Size1-Regular.woff2": "sha384-vXXP3yBdT6+htUbz5gNLFqA/PE6AUmW++GDGZTnxOaHX2IFPIG1ie1qo3Ra6QXHy",
    "fonts/KaTeX_Size2-Regular.woff2": "sha384-hCKAtKJzh4FhbOKEWInGgZoaS+sek0VFv7B866K51w2+KRZ5E6GJcpWQHbEPGPZz",
    "fonts/KaTeX_Size3-Regular.woff2": "sha384-dJES0vnXQqt06SV8gVM87Qsddvp2jjMCSjJ/jfADNWOP1feq4AqxkHeo/HZRTeya",
    "fonts/KaTeX_Size4-Regular.woff2": "sha384-N0i7aW7M3/ioHKtRjR78Td+YATjbmUh0waMuUQOjBtv/bp4qTWd58I4etzZ71USy",
    "fonts/KaTeX_Typewriter-Regular.woff2": "sha384-EwGF1si4JOX2592vVUMe7CnToRBlq2lo+w+8tVWLrJW5ZiwBuSry7Ozgs+cGHjmB",
}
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


CHECKED = {}   # path -> (what stat said, the hash then): a file is read again only when stat says something else


def sri(data):
    return "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode()


def katex_problem(assets_dir=None):
    """What is wrong with the local KaTeX under assets_dir, in words; None when all of it is there and unchanged."""
    base = assets_dir if assets_dir is not None else ASSETS_DIR
    for d in ("vendor", "vendor/katex", "vendor/katex/fonts"):
        try:
            if not stat.S_ISDIR(os.lstat(os.path.join(base, d)).st_mode):
                return f"{d} is not a folder"
        except OSError:
            return f"{d} is missing"
    for name, want in KATEX_SRI.items():
        p = os.path.join(base, "vendor", "katex", name)
        try:
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode):
                return f"{name} is not a regular file"
            if st.st_nlink != 1:   # server.read_inside does not send such a file
                return f"{name} has another name elsewhere (a hard link)"
            key = (st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino)
            if CHECKED.get(p, (None,))[0] != key:
                with open(p, "rb") as f:
                    CHECKED[p] = (key, sri(f.read()))
        except OSError:
            return f"{name} is missing or cannot be read"
        if CHECKED[p][1] != want:
            return f"{name} does not have the pinned hash"
    return None


def local_katex(assets_dir=None):
    """True when vendor/katex under assets_dir holds the pinned KaTeX files and fonts as regular, unchanged files."""
    return katex_problem(assets_dir) is None


def fetch_url(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


def install_katex(assets_dir=None, fetch=fetch_url):
    """Download the pinned KaTeX into vendor/katex. ValueError or OSError, with nothing written, when a file differs."""
    base = assets_dir if assets_dir is not None else ASSETS_DIR
    got = {}
    for name, want in KATEX_SRI.items():
        url = KATEX + "dist/" + ("contrib/" if name == "auto-render.min.js" else "") + name
        got[name] = fetch(url)
        if sri(got[name]) != want:
            raise ValueError(f"{url} does not have the pinned hash")
    out = os.path.join(base, "vendor", "katex")
    for d in (os.path.dirname(out), out, os.path.join(out, "fonts")):
        if os.path.islink(d):
            raise ValueError(f"{d} is a symlink")
        os.makedirs(d, exist_ok=True)
    for name, data in got.items():
        p = os.path.join(out, name)
        with open(p + ".part", "wb") as f:
            f.write(data)
        os.replace(p + ".part", p)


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
