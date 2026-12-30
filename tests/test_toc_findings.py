"""The findings contents list leads only to sections that exist."""
import unittest
from unittest import mock

from test_owl_page import server


class FindingsContents(unittest.TestCase):
    def test_only_visible_categories_have_links(self):
        findings = server.findings_web
        records = {}
        with mock.patch.object(findings, "all_findings", return_value=records), \
                mock.patch.object(findings, "order", return_value=dict(seq=records, num={"a": 1, "b": 2})), \
                mock.patch.object(server, "shell", side_effect=lambda title, path, body, toc: (body, toc)):
            records["a"] = dict(slug="a", gone=False, level="tentative", status="", statement="Result", f=dict(paper="Claim"))
            records["b"] = dict(records["a"], slug="b", gone=True, status="withdrawn", f=dict(paper="limit"))
            for gone, expected in ((True, ["claim", "taken-back", "earlier"]), (False, ["claim", "limit", "earlier"])):
                records["b"]["gone"] = gone
                body, toc = findings.list_page()
                self.assertEqual([key for key, _ in toc], expected)
                for key, _ in toc:
                    self.assertIn(f'id="{key}"', body)
