"""Links made from file names round-trip through the Lab's route parser."""
import os
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from test_owner import server


class Links(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.links = {}
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "a" and "href" in dict(attrs):
            self.links[dict(attrs)["href"]] = dict(attrs)


class QuotedAddresses(unittest.TestCase):
    def page(self, rel):
        p = Path(server.PAGES, rel)
        if not p.parent.exists():
            p.parent.mkdir(parents=True)
            self.addCleanup(p.parent.rmdir)
        with p.open("x") as f:
            f.write("# A note\n")
        self.addCleanup(p.unlink)
        return "/" + rel

    def opens(self, body, path):
        links = Links(body).links
        address = quote(path)
        self.assertIn(address, links.keys())
        self.assertNotIn(path, links.keys())
        h = object.__new__(server.H)
        h.path, h.headers, h.local, h.send = address, {}, lambda: True, mock.Mock()
        with mock.patch.object(server, "render_md", return_value=("body", [], "title")) as render, \
                mock.patch.object(server, "page_extras", return_value=""), mock.patch.object(server, "shell"):
            h.do_GET()
            render.assert_called_once_with(path[1:])
        return links[address]

    def test_experiment_folder(self):
        path = self.page("experiments/a?b#c/index.md")
        e = server.exp_index()["a?b#c"]
        self.assertEqual(e["url"], path)
        self.opens(server.nav_html(path), path)

    def test_library_note(self):
        path = self.page("library/x y%.md")
        self.assertEqual(server.lib_note(path[1:])["url"], path)
        self.opens(server.library_front(""), path)
        self.opens(server.nav_html(path), path)

    def test_html_characters_in_a_file_name(self):
        path = self.page('reviews/a"<&?#.md')
        self.opens(server.settings_page(), path)

    def test_current_row_uses_the_plain_path_and_file_time(self):
        path = self.page("findings/x y.md")
        os.utime(Path(server.PAGES, path[1:]), (123, 123))
        row = self.opens(server.nav_html(path), path)
        self.assertIn("on", row["class"].split())
        self.assertEqual(row["data-ch"], "123")
