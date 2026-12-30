import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE / "tools"), str(BASE / "app")]
import package_request
import package_web


class Packages(unittest.TestCase):
    def test_refused(self):
        for spec in ("./pkg", "../x", "/tmp/x", "a.whl", "a.tar.gz", "git+ssh://x", "https://x",
                     "file:x", "a@https://x", "-r", "requirements.txt", "--index-url=x", "a --target=x",
                     "a>=2", "x==1\n", "аbc", "x[extra]", "a;echo", "x==1+local"):
            with self.subTest(spec=spec):
                self.assertFalse(package_request.valid(["good", spec]))

    def test_request(self):
        work = Mock()
        with patch.dict(sys.modules, work=work):
            package_request.main(["my_lib==1.2.3", "other", "--why", "missing import", "--who", "hand"])
        args = work.main.call_args.args[0]
        self.assertEqual(args[:2], ["wait", "Package request: my_lib==1.2.3 other"])
        self.assertIn("--note=missing import", args)
        with tempfile.TemporaryDirectory() as root:
            p = Path(root, "pyproject.toml")
            p.write_text('[project]\ndependencies=["My-lib[extra]>=1"]')
            self.assertEqual(package_web.review(args[1], lambda: package_web.declared(root)), [
                "my_lib==1.2.3 — declared", "other — not listed"])
            p.unlink()
            p.symlink_to("elsewhere")
            self.assertIn("unknown", package_web.review(args[1], lambda: package_web.declared(root))[0])
            self.assertFalse(package_web.review("Package request: --index-url x", self.fail))
