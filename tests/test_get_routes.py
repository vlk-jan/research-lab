"""Every address do_GET answers is classified here: do_POST asks for the owner's session in one place, do_GET does not, so a
new route is open until someone decides otherwise. A route that is missing from the table, or gone from the server, fails.

    python3 -m unittest discover -s tests -p 'test_get_routes.py'
"""
import ast
import email.parser
import inspect
import io
import textwrap
import types
import unittest

from test_run_log import server

OPEN, OWNER = "open", "owner only"   # open: whoever reaches the address of the Lab on this computer is answered
ROUTES = {
    "/owner/": OPEN,   # spends a one-time address: the way in
    "/pair": OPEN,   # the same with a code of `lab pair`: a form, no data of the Lab
    "/": OPEN,
    r"/briefing(?:/(\d{4}-\d\d-\d\d))?/?": OPEN,
    "/open-items.md": OPEN, "/open-items": OPEN, "/open-items/": OPEN, "/open-items/old": OPEN,
    "/api/status": OPEN,
    "/api/events": OWNER,
    "/api/archmage": OPEN,   # the text of the chat
    "/api/choices/": OPEN,
    r"/api/advisor/([a-z]+)(?:/thread/([a-z0-9]+))?": OPEN,   # the text of the chats; only the buttons ask for the owner
    "/notation": OPEN,
    "/run/": OPEN,   # a page with the head of the run; its events come from /api/run/
    "/api/run/": OWNER,
    r"/flag/([a-z0-9][a-z0-9_-]*-\d+)/?": OPEN,
    "/machines": OPEN,
    r"/(text|proof|look)/([a-z0-9]+)/?": OPEN,
    r"/checks/([a-z0-9]+)/([a-z0-9-]+\.png)": OPEN,
    "/proposals": OPEN,
    "/settings": OPEN,   # empty until the owner's own read by POST
    "/manual": OPEN,
    r"/investigations/([a-z0-9-]+)(?:\.md)?/?": OPEN, r"/(?:line|investigations)/([a-z0-9-]+)(?:\.md)?/?": OPEN, "/investigations/": OPEN,
    "/line": OPEN, r"/line/([a-z0-9-]+)/?": OPEN,
    r"/finding/([a-z0-9-]+)/?": OPEN, r"/findings/([a-z0-9-]+)\.md": OPEN, "/findings": OPEN, "/findings/": OPEN, "/findings/index.md": OPEN,
    "/paper/": OPEN, r"/papers/([A-Za-z0-9][A-Za-z0-9_.-]*?)(?:\.md|/(?:index\.md)?)?": OPEN,
    r"/chat/([a-z]+)(?:/([a-z0-9]+))?/?": OPEN,   # a frame: the text comes from /api/archmage and /api/advisor/
    "/commit": OPEN, "/api/commit/diff": OPEN, "/api/commit/builder": OPEN,   # the changes not yet committed
    r"/launch/([A-Za-z0-9][A-Za-z0-9_-]*)(/diff)?": OPEN,
    "/api/cast": OPEN, "/cast": OPEN, "/cast/": OPEN,
    "/search": OPEN,
    r"/assets/cast/([A-Za-z0-9_]+?)(?:-(\d+))?\.(?:jpe?g|png|webp)": OPEN,
    r"(experiments/[^/]+)/short(?:\.md)?": OPEN,
    # what no route takes is a page or a file under pages/, or one of the app's assets: open
}
ASKED = {"/api/events": "/api/events", "/api/run/": "/api/run/r1"}   # an address of each route of the owner's


def routes():
    """The texts that do_GET holds the address against: path == X, path in (X, ...), path.startswith(X) and re.fullmatch(X, path)."""
    out = set()
    texts = lambda node: {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}  # noqa: E731
    asks = lambda node: any(isinstance(n, ast.Name) and n.id in ("path", "rel") for n in ast.walk(node))  # noqa: E731
    plain = lambda node: isinstance(node, ast.Name) and node.id == "path" or isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "rstrip" and asks(node.func.value)  # noqa: E731
    for n in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(server.H.do_GET)))):
        if isinstance(n, ast.Compare) and plain(n.left):
            out |= {t for c in n.comparators for t in texts(c)}
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            if n.func.attr == "startswith" and plain(n.func.value):
                out |= texts(n.args[0])
            elif n.func.attr in ("fullmatch", "match", "search") and len(n.args) > 1 and asks(n.args[1]):
                out |= texts(n.args[0])
    return out


def get(path):
    """The status and the body of a GET that carries no session."""
    h = object.__new__(server.H)
    h.rfile, h.wfile = io.BytesIO(), io.BytesIO()
    h.headers = email.parser.Parser().parsestr("Host: 127.0.0.1:8000\r\n\r\n")
    h.path, h.command, h.request_version, h.requestline = path, "GET", "HTTP/1.1", f"GET {path} HTTP/1.1"
    h.client_address, h.server = ("127.0.0.1", 50000), types.SimpleNamespace(server_address=("127.0.0.1", 8000))
    h._headers_buffer, h.close_connection = [], True
    h.do_GET()
    head, body = h.wfile.getvalue().split(b"\r\n\r\n", 1)
    return int(head.split(b" ", 2)[1]), body.decode("utf-8")


class GetRoutes(unittest.TestCase):
    def test_every_route_is_classified(self):
        self.assertEqual(sorted(routes() - set(ROUTES)), [], "classify the new route in ROUTES: open to any program of this computer, or the owner's only")
        self.assertEqual(sorted(set(ROUTES) - routes()), [], "no longer a route of do_GET")

    def test_the_owners_routes_refuse_a_request_without_a_session(self):
        self.assertEqual(set(ASKED), {r for r, who in ROUTES.items() if who == OWNER})
        for route, path in ASKED.items():
            self.assertEqual(get(path)[0], 403, route)
        self.assertEqual(get("/api/cast")[0], 200)

    def test_the_pairing_page_is_open_without_a_session(self):
        status, body = get("/pair")
        self.assertEqual(status, 200)
        self.assertIn("Pairing code", body)
        self.assertIn('fetch("/api/pair/redeem"', body)


if __name__ == "__main__":
    unittest.main()
