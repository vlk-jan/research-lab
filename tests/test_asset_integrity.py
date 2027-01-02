"""Tests for KaTeX Subresource Integrity (SRI) and optional local/offline vendor assets + tightened CSP.

    PYTHONPATH=tests python3 -W ignore::ResourceWarning -m unittest tests/test_asset_integrity.py
"""
import atexit
import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:
    TMP = tempfile.mkdtemp(prefix="lab-test-assets-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"],
                   check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import project  # noqa: E402
import server  # noqa: E402
import websec  # noqa: E402


FAKE = {   # stand-ins for the download; the pinned hashes are patched to theirs
    "katex.min.css": b"/* local katex css */\n",
    "katex.min.js": b"// local katex js\n",
    "auto-render.min.js": b"// local auto-render js\n",
    "fonts/KaTeX_Main-Regular.woff2": b"font",
}
FAKE_SRI = {name: websec.sri(data) for name, data in FAKE.items()}


def _fetch(url):
    return FAKE[url.split("/dist/", 1)[1].replace("contrib/", "")]


fake_pins = mock.patch.dict(websec.KATEX_SRI, FAKE_SRI, clear=True)


def _make_vendor_katex(assets_dir):
    websec.install_katex(assets_dir, fetch=_fetch)
    return os.path.join(assets_dir, "vendor", "katex")


class AssetIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        env_patch = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        os.environ.pop("LAB_OFFLINE_ASSETS", None)

    def get(self, path):
        try:
            r = urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}")
        except urllib.error.HTTPError as e:
            r = e
        return r.status, r.headers.get("Content-Security-Policy") or "", r.read().decode("utf-8", "replace")

    def _csp_from_headers(self, **kwargs):
        h = mock.Mock(raw_file=None)
        websec.headers(h, **kwargs)
        return dict(c.args for c in h.send_header.call_args_list)["Content-Security-Policy"]

    def test_default_shell_has_katex_sri_and_attributes(self):
        status, csp, body = self.get("/")
        self.assertEqual(status, 200)
        expected = {
            f"{websec.KATEX}dist/katex.min.css": (
                "link",
                "sha384-nB0miv6/jRmo5UMMR1wu3Gz6NLsoTkbqJghGIsx//Rlm+ZU03BU6SQNC66uf4l5+",
            ),
            f"{websec.KATEX}dist/katex.min.js": (
                "script",
                "sha384-7zkQWkzuo3B5mTepMUcHkMB5jZaolc2xDwL6VFqjFALcbeS9Ggm/Yr2r3Dy4lfFg",
            ),
            f"{websec.KATEX}dist/contrib/auto-render.min.js": (
                "script",
                "sha384-43gviWU0YVjaDtb/GhzOouOXtZMP/7XUzwPTstBeZFe/+rCMvRwr4yROQP43s0Xk",
            ),
        }
        for url, (tag, sri) in expected.items():
            attr = "href" if tag == "link" else "src"
            m = re.search(rf"<{tag}\b[^>]*\b{attr}=\"{re.escape(url)}\"[^>]*>", body)
            self.assertIsNotNone(m, f"Missing {tag} tag for {url}")
            el = m.group(0)
            self.assertIn(f'integrity="{sri}"', el)
            self.assertIn('crossorigin="anonymous"', el)
            self.assertIn('referrerpolicy="no-referrer"', el)
        self.assertIn(websec.KATEX, csp)
        self.assertIn("https://fonts.googleapis.com", csp)
        self.assertIn("https://fonts.gstatic.com", csp)

    @fake_pins
    def test_local_katex_detected_served_and_tightens_csp(self):
        tmp_assets = tempfile.mkdtemp(prefix="lab-local-katex-")
        self.addCleanup(shutil.rmtree, tmp_assets, True)
        _make_vendor_katex(tmp_assets)

        self.assertTrue(websec.local_katex(tmp_assets))

        csp_direct = self._csp_from_headers(assets_dir=tmp_assets)
        self.assertNotIn("cdn.jsdelivr.net", csp_direct)
        self.assertIn("https://fonts.googleapis.com", csp_direct)

        with mock.patch.object(server, "ASSETS", tmp_assets):
            status, csp, body = self.get("/")
            self.assertEqual(status, 200)
            self.assertNotIn("cdn.jsdelivr.net", body)
            self.assertNotIn("cdn.jsdelivr.net", csp)
            self.assertIn('href="/assets/vendor/katex/katex.min.css"', body)
            self.assertIn('src="/assets/vendor/katex/katex.min.js"', body)
            self.assertIn('src="/assets/vendor/katex/auto-render.min.js"', body)

            # Served directly from local vendor assets, even if pages/assets/vendor tries to shadow it
            shadow_dir = os.path.join(server.PAGES, "assets", "vendor", "katex")
            os.makedirs(shadow_dir, exist_ok=True)
            self.addCleanup(shutil.rmtree, os.path.join(server.PAGES, "assets"), True)
            with open(os.path.join(shadow_dir, "katex.min.js"), "w", encoding="utf-8") as f:
                f.write("// evil page shadow\n")
            st_js, _, js_body = self.get("/assets/vendor/katex/katex.min.js")
            self.assertEqual(st_js, 200)
            self.assertEqual(js_body, "// local katex js\n")

    @fake_pins
    def test_local_katex_rejects_missing_or_symlinked_files(self):
        tmp_assets = tempfile.mkdtemp(prefix="lab-symlink-katex-")
        self.addCleanup(shutil.rmtree, tmp_assets, True)
        self.assertFalse(websec.local_katex(tmp_assets))

        katex_dir = _make_vendor_katex(tmp_assets)
        self.assertTrue(websec.local_katex(tmp_assets))

        # Missing one file -> False
        js_path = os.path.join(katex_dir, "katex.min.js")
        os.remove(js_path)
        self.assertFalse(websec.local_katex(tmp_assets))

        # Symlinked file -> False
        real_target = os.path.join(tmp_assets, "real.js")
        with open(real_target, "w", encoding="utf-8") as f:
            f.write("// real\n")
        os.symlink(real_target, js_path)
        self.assertFalse(websec.local_katex(tmp_assets))

        # A file that also has a name elsewhere -> False: the server does not send it
        os.remove(js_path)
        with open(js_path, "wb") as f:
            f.write(FAKE["katex.min.js"])
        self.assertTrue(websec.local_katex(tmp_assets))
        os.link(js_path, os.path.join(tmp_assets, "elsewhere.js"))
        self.assertIn("katex.min.js has another name", websec.katex_problem(tmp_assets))

        # Symlinked vendor/katex directory -> False
        real_dir = tempfile.mkdtemp(prefix="lab-real-katex-dir-")
        self.addCleanup(shutil.rmtree, real_dir, True)
        shutil.copytree(katex_dir, real_dir, dirs_exist_ok=True, symlinks=False, ignore=shutil.ignore_patterns("katex.min.js"))
        with open(os.path.join(real_dir, "katex.min.js"), "wb") as f:
            f.write(FAKE["katex.min.js"])
        shutil.rmtree(katex_dir)
        os.symlink(real_dir, katex_dir)
        self.assertFalse(websec.local_katex(tmp_assets))

        # Symlinked vendor directory -> False
        vendor_dir = os.path.join(tmp_assets, "vendor")
        shutil.rmtree(vendor_dir)
        real_vendor = tempfile.mkdtemp(prefix="lab-real-vendor-")
        self.addCleanup(shutil.rmtree, real_vendor, True)
        websec.install_katex(os.path.join(real_vendor, "x"), fetch=_fetch)
        real_vendor = os.path.join(real_vendor, "x", "vendor")
        os.symlink(real_vendor, vendor_dir)
        self.assertFalse(websec.local_katex(tmp_assets))

    @fake_pins
    def test_a_changed_vendor_file_is_not_served(self):
        tmp_assets = tempfile.mkdtemp(prefix="lab-changed-katex-")
        self.addCleanup(shutil.rmtree, tmp_assets, True)
        katex_dir = _make_vendor_katex(tmp_assets)
        with open(os.path.join(katex_dir, "extra.js"), "w", encoding="utf-8") as f:
            f.write("// not pinned\n")
        server.asset_v()   # the app's own assets are read before ASSETS points away from them
        with mock.patch.object(server, "ASSETS", tmp_assets):
            self.assertEqual(self.get("/assets/vendor/katex/katex.min.js")[0], 200)
            self.assertEqual(self.get("/assets/vendor/katex/fonts/KaTeX_Main-Regular.woff2")[0], 200)
            self.assertEqual(self.get("/assets/vendor/katex/extra.js")[0], 404)
            with open(os.path.join(katex_dir, "katex.min.js"), "w", encoding="utf-8") as f:
                f.write("// changed after the check\n")   # the cached hash must not be trusted
            self.assertIn("katex.min.js does not have the pinned hash", websec.katex_problem(tmp_assets))
            self.assertEqual(self.get("/assets/vendor/katex/katex.min.js")[0], 404)
            self.assertEqual(self.get("/assets/vendor/KaTeX/katex.min.js")[0], 404)   # where case is ignored too
            self.assertNotIn("/assets/vendor/katex/", self.get("/")[2])

    @fake_pins
    def test_a_page_file_is_never_served_as_katex(self):
        tmp_assets = tempfile.mkdtemp(prefix="lab-page-katex-")
        self.addCleanup(shutil.rmtree, tmp_assets, True)
        self.addCleanup(shutil.rmtree, os.path.join(server.PAGES, "assets"), True)
        names = ("katex/katex.min.js", "katex/extra.js", "katex/index.md", "KaTeX/auto-render.min.js")
        for name in names:
            p = os.path.join(server.PAGES, "assets", "vendor", name)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write("// an agent wrote this\n")
        server.asset_v()
        with mock.patch.object(server, "ASSETS", tmp_assets):
            for installed in (False, True):
                if installed:
                    _make_vendor_katex(tmp_assets)
                for name in (*names, "katex/", "katex"):
                    status, _, body = self.get("/assets/vendor/" + name)
                    self.assertNotIn("an agent wrote this", body, name)
                    if not (installed and name == names[3]):   # the installed file by another case, where case is ignored
                        self.assertEqual(status, 200 if installed and name == names[0] else 404, name)

    @fake_pins
    def test_install_keeps_nothing_when_a_download_differs(self):
        tmp_assets = tempfile.mkdtemp(prefix="lab-bad-download-")
        self.addCleanup(shutil.rmtree, tmp_assets, True)
        seen = []

        def bad(url):
            seen.append(url)
            return b"tampered" if url.endswith(".woff2") else _fetch(url)

        with self.assertRaises(ValueError):
            websec.install_katex(tmp_assets, fetch=bad)
        self.assertEqual(os.listdir(tmp_assets), [])
        self.assertIn(websec.KATEX + "dist/contrib/auto-render.min.js", seen)

    @fake_pins
    def test_offline_mode_without_the_files_is_said_plainly(self):
        tmp_assets = tempfile.mkdtemp(prefix="lab-no-katex-")
        self.addCleanup(shutil.rmtree, tmp_assets, True)
        shutil.copytree(server.ASSETS, tmp_assets, dirs_exist_ok=True, ignore=shutil.ignore_patterns("vendor"))
        with mock.patch.object(server, "ASSETS", tmp_assets):
            self.assertIsNone(server.offline_katex_problem(dict(project.config(), offline_assets=False)))
            on = dict(project.config(), offline_assets=True)
            self.assertIn("vendor is missing", server.offline_katex_problem(on))
            out = io.StringIO()
            with mock.patch.object(project, "config", return_value=on), contextlib.redirect_stdout(out):
                self.assertTrue(server.check())
            self.assertIn("ASSETS offline assets are on", out.getvalue())
            _make_vendor_katex(tmp_assets)
            self.assertIsNone(server.offline_katex_problem(on))

    @fake_pins
    def test_offline_assets_mode_drops_all_external_cdns(self):
        tmp_assets = tempfile.mkdtemp(prefix="lab-offline-katex-")
        self.addCleanup(shutil.rmtree, tmp_assets, True)
        _make_vendor_katex(tmp_assets)

        # Direct websec.headers with offline_fonts=True
        csp_offline = self._csp_from_headers(assets_dir=tmp_assets, offline_fonts=True)
        for host in ("cdn.jsdelivr.net", "fonts.googleapis.com", "fonts.gstatic.com"):
            self.assertNotIn(host, csp_offline)
        self.assertIn("style-src 'self' 'unsafe-inline';", csp_offline)
        self.assertIn("font-src 'self';", csp_offline)

        # Via LAB_OFFLINE_ASSETS=1 environment variable
        with mock.patch.dict(os.environ, {"LAB_OFFLINE_ASSETS": "1"}), mock.patch.object(server, "ASSETS", tmp_assets):
            status, csp, body = self.get("/")
            self.assertEqual(status, 200)
            for host in ("cdn.jsdelivr.net", "fonts.googleapis.com", "fonts.gstatic.com"):
                self.assertNotIn(host, csp)
                self.assertNotIn(host, body)
            self.assertIn('href="/assets/vendor/katex/katex.min.css"', body)
            self.assertIn('src="/assets/vendor/katex/katex.min.js"', body)
            self.assertIn('src="/assets/vendor/katex/auto-render.min.js"', body)

        # Via lab.json offline_assets=True without local vendor files: still zero external CDNs
        cfg_offline = dict(project.config(), offline_assets=True)
        with mock.patch.object(project, "config", return_value=cfg_offline):
            status, csp, body = self.get("/")
            self.assertEqual(status, 200)
            for host in ("cdn.jsdelivr.net", "fonts.googleapis.com", "fonts.gstatic.com"):
                self.assertNotIn(host, csp)
                self.assertNotIn(host, body)

    def test_project_config_validates_offline_assets_key(self):
        cfg, problems = project.check_config({"offline_assets": True})
        self.assertTrue(cfg["offline_assets"])
        self.assertFalse(any("offline_assets" in p for p in problems))

        cfg_bad, problems_bad = project.check_config({"offline_assets": "yes"})
        self.assertFalse(cfg_bad["offline_assets"])
        self.assertTrue(any("offline_assets" in p for p in problems_bad))


if __name__ == "__main__":
    unittest.main()
