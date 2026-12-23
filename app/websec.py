"""The headers that keep a page of the Lab from running scripts it did not write itself.

    nonce()        the nonce of the request this thread is answering, made on first use
    nonced(s)      s with the nonce on its leading script tag; only for HTML the server writes, never a page's text
    headers(h)     the CSP, nosniff and referrer headers of a response; a raw file of the project (h.raw_file: its type) is sandboxed unless inert
"""
import secrets
import threading

KATEX = "https://cdn.jsdelivr.net/npm/katex@0.16.11/"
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


def headers(h):
    """Sent with every response. The nonce is dropped once sent, so the next request on this thread gets a new one."""
    raw = getattr(h, "raw_file", None)
    if raw == "application/pdf":   # the sandbox directive stops the browser's PDF viewer: a policy that allows nothing instead
        csp = "default-src 'none'; frame-ancestors 'none'"
    elif raw and raw not in INERT:   # a file of the project shown as it is: no script, no form, an origin of its own
        csp = "sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; frame-ancestors 'none'"
    else:   # the style attributes of the UI, the <style> in SVG figures and KaTeX need inline styles
        csp = (f"default-src 'none'; script-src 'nonce-{nonce()}'; img-src 'self' data:; connect-src 'self'; "
               f"style-src 'self' 'unsafe-inline' https://fonts.googleapis.com {KATEX}; "
               f"font-src 'self' https://fonts.gstatic.com {KATEX}; base-uri 'none'; form-action 'none'; object-src 'none'; frame-ancestors 'none'")
    h.send_header("Content-Security-Policy", csp)
    h.send_header("X-Content-Type-Options", "nosniff")
    h.send_header("Referrer-Policy", "no-referrer")
    LOCAL.nonce = None
