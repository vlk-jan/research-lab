"""Tests of the Papers tab of the left panel: it shows when the project has a paper, and not otherwise; and of the page
of a paper folder (papers/<name>/main.tex at the top of the project): its stale mark, and the names it refuses.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import warnings
from http.server import ThreadingHTTPServer
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
NODE = shutil.which("node")   # found before a test narrows PATH
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-papers-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import server  # noqa: E402
import papers_web  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings


class PapersDirectory(unittest.TestCase):
    def test_paper_tools_are_found_outside_the_project_without_running_them(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory(dir=server.ROOT) as local, tempfile.TemporaryDirectory() as external:
            for name in (Path(local, "bibtex"), Path(external, "pdflatex")):
                name.touch(mode=0o755)
            Path(external, "bibtex").symlink_to(Path(local, "bibtex"))
            Path(local, "pdflatex").symlink_to(Path(external, "pdflatex"))
            with mock.patch.dict(os.environ, PATH=os.pathsep.join([local, ".", external])), mock.patch.object(subprocess, "Popen", side_effect=AssertionError):
                self.assertEqual(papers_web.tex_program("pdflatex"), str(Path(external, "pdflatex")))
                self.assertIsNone(papers_web.tex_program("bibtex"))
                Path(external, "bibtex").unlink()
                self.assertIsNone(papers_web.tex_program("bibtex"))

    def test_dashboard_shows_review_status_for_partial_results_at_each_folder_url(self):
        for state in ("problems", "scored", "audited", "ready", "approval"):
            item = dict(title="Sweep", url="/experiments/sweep/index.md", state=state,
                        sline="partial result", partial="One task failed")
            with mock.patch.object(server, "exp_index", return_value={"sweep": item}), \
                    mock.patch.object(server.lines, "load", return_value={"lines": []}):
                for suffix in ("", "/", "/index.md"):
                    body = papers_web._related("paper", [], f'<a href="/experiments/sweep{suffix}#results">See results</a>')
                    self.assertIn('href="/experiments/sweep/index.md"', body)
                    self.assertIn(server.pill_raw("warn", "Partial result"), body)
                    self.assertIn(server.STATE_WORDS[state], body)
                    self.assertEqual(body.lower().count("partial result"), 1)
                self.assertEqual(papers_web._related("paper", [], '<a href="/experiments/sweep-other">Other</a>'), "")

    def test_invalid_folders_use_the_default(self):
        for raw in ({}, []):
            self.assertEqual(server.project.check_config(raw)[0]["papers_dir"], "papers")
        for value in ("/tmp", "a/../b", "", "a\0b", 1, None):
            conf, problems = server.project.check_config(dict(papers_dir=value))
            self.assertEqual(conf["papers_dir"], "papers")
            self.assertIn("papers_dir", problems[0])

    def test_sources_move_but_status_pages_stay_under_pages_papers(self):
        import contextlib
        import io
        from pathlib import Path
        with tempfile.TemporaryDirectory(dir=server.ROOT) as folder:
            source = Path(folder, "A&B")
            for name in ("registered", "absent", "backup"):
                (source / name).mkdir(parents=True)
                (source / name / "main.tex").write_text("x")
            (source / "registered" / "main.pdf").write_bytes(b"PDF")
            pages = Path(server.PAGES, "papers")
            if not pages.exists():
                pages.mkdir()
                self.addCleanup(pages.rmdir)
            status = pages / "draft-ui19.md"
            with status.open("x") as f:
                f.write("# Draft\n\nPaper: registered\n")
            self.addCleanup(status.unlink)
            key = str(source.relative_to(server.ROOT))
            cfg, problems = server.project.check_config(dict(papers_dir=key, papers=["registered", "absent"], report_dir="report"))
            self.assertEqual((cfg["report_dir"], problems), ("report", []))
            with mock.patch.object(server.project, "config", return_value=dict(cfg, problems=[])):
                self.assertEqual(papers_web.papers(), [("absent", str(source / "absent"), None, []),
                                                      ("registered", str(source / "registered"), "papers/draft-ui19.md", [])])
                self.assertEqual(papers_web.read(papers_web.pdf("registered")), b"PDF")
                self.assertIn("A&amp;B/absent", papers_web.page("absent"))
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    server.check()
                self.assertEqual([line for line in out.getvalue().splitlines() if "no status page" in line],
                                 [f"NOTE {key}/absent: no status page under pages/papers"])
                source.rename(source.with_name("old"))
                with tempfile.TemporaryDirectory() as external:
                    Path(external, "registered").mkdir()
                    Path(external, "registered", "main.tex").write_text("x")
                    Path(external, "registered", "main.pdf").write_bytes(b"outside")
                    source.symlink_to(external)
                    self.assertFalse(papers_web.folders())
                    self.assertIsNone(papers_web.read(str(source / "registered" / "main.pdf")))


class PaperBuild(unittest.TestCase):
    def setUp(self):
        papers = tempfile.TemporaryDirectory(dir=server.ROOT)
        tools = tempfile.TemporaryDirectory()
        self.addCleanup(papers.cleanup)
        self.addCleanup(tools.cleanup)
        self.paper = Path(papers.name, "sample")
        self.paper.mkdir()
        (self.paper / "main.tex").write_text("bibliography")
        (self.paper / "parts").mkdir()
        (self.paper / "parts/body.tex").write_text("Source")
        self.pdf = self.paper / "main.pdf"
        self.pdf.write_bytes(b"%PDF-previous")
        self.bin = Path(tools.name)
        self.calls = self.bin / "calls"
        for name in ("pdflatex", "bibtex"):
            exe = self.bin / name
            exe.write_text(f"#!{sys.executable}\n" + r"""
import json, os, sys, time
from pathlib import Path
exe = Path(__file__)
with exe.with_name("calls").open("a") as log:
    print(json.dumps([exe.name, sys.argv[1:], os.getcwd(), os.getenv("openin_any"), os.getenv("openout_any")]), file=log)
print("x" * 200000)
mode = Path("main.tex").read_text()
if exe.name == "bibtex":
    if mode == "bib-fail":
        Path("main.blg").write_bytes(b"old header\n" + b"x" * 250000 + b"\nI couldn't open database file <refs>.bib\xff\n" + b"stats\n" * 50)
        sys.exit(2)
    if mode == "bib-no-log":
        sys.exit(2)
    Path("main.blg").write_text("Bibliography")
    sys.exit(0)
if mode == "slow":
    time.sleep(5)
assert Path("parts/body.tex").is_file()
Path("parts/body.tex").write_text("Modified by the compiler")
Path("main.aux").write_text(r"\bibdata{refs}" if mode == "bibliography" or mode.startswith("bib-") else r"\relax")
if mode == "empty-last-pass" and len(exe.with_name("calls").read_text().splitlines()) == 3:
    Path("main.log").write_text("No pages of output.")
    sys.exit(0)
Path("main.log").write_text("! Bad command" if mode == "fail" else "Output written on main.pdf (2 pages, 42 bytes).")
Path("main.pdf").write_bytes(b"invalid" if mode == "invalid" else b"%PDF-built")
sys.exit(1 if mode == "fail" else 0)
""")
            exe.chmod(0o700)
        conf = dict(server.project.config(), papers_dir=os.path.basename(papers.name), papers=["sample"])
        for patch in (mock.patch.object(server.project, "config", return_value=conf), mock.patch.dict(os.environ, PATH=tools.name)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_build_uses_private_copy_and_fixed_commands(self):
        result = papers_web.build("sample")
        self.assertFalse(result.get("error"), result)
        tex = ["-interaction=nonstopmode", "-no-shell-escape", "-file-line-error", "main.tex"]
        commands = [("pdflatex", tex), ("bibtex", ["main"]), ("pdflatex", tex), ("pdflatex", tex)]
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertEqual([(c[0], c[1]) for c in calls], commands)
        self.assertEqual(result["steps"], [dict(tool=name, code=0) for name, _ in commands])
        self.assertEqual({tuple(c[3:]) for c in calls}, {("p", "p")})
        self.assertEqual({c[2] for c in calls}, {calls[0][2]})
        self.assertFalse(Path(calls[0][2]).exists())
        self.assertEqual((self.paper / "parts/body.tex").read_text(), "Source")
        self.assertFalse((self.paper / "main.aux").exists())
        self.assertIs(result["published"], True)
        self.assertEqual(self.pdf.read_bytes(), b"%PDF-built")
        self.assertEqual((self.paper / "main.blg").read_text(), "Bibliography")
        self.assertEqual(result["facts"], papers_web.log_facts(str(self.paper)))
        self.assertEqual(result["facts"]["pages"], "2")

    def test_bib_failure_only_reports_current_bounded_diagnostics(self):
        (self.paper / "main.tex").write_text("bib-fail")
        result = papers_web.build("sample")
        self.assertIn("bibtex", result["error"])
        self.assertEqual(result["steps"], [dict(tool="pdflatex", code=0), dict(tool="bibtex", code=2)])
        self.assertEqual(len(self.calls.read_text().splitlines()), 2)
        self.assertEqual(self.pdf.read_bytes(), b"%PDF-previous")
        self.assertIn("I couldn't open database file <refs>.bib\ufffd", result["facts"]["errors"])
        self.assertEqual(result["facts"]["tail"], ["stats"] * 40)
        self.assertNotIn("old header", json.dumps(result))
        self.assertLess(len(json.dumps(result)), 20000)

    def test_reopened_page_shows_current_bibtex_diagnostics_only(self):
        (self.paper / "main.tex").write_text("bib-fail")
        self.assertIn("bibtex", papers_web.build("sample")["error"])
        body = papers_web.page("sample")
        self.assertIn("I couldn&#x27;t open database file &lt;refs&gt;.bib", body)
        self.assertNotIn("<refs>", body)
        self.assertNotIn("old header", body)
        blg = self.paper / "main.blg"
        os.utime(blg, (1, 1))
        self.assertNotIn("database file", papers_web.page("sample"))
        blg.unlink()
        (self.paper / "other").write_text("Illegal secret")
        blg.symlink_to("other")
        self.assertNotIn("Illegal secret", papers_web.page("sample"))

    def test_bib_failure_without_log_ignores_old_files_and_first_tex_success(self):
        (self.paper / "main.tex").write_text("bib-no-log")
        (self.paper / "main.blg").write_text("I couldn't open OLD")
        (self.paper / "main.log").write_text("! OLD")
        result = papers_web.build("sample")
        self.assertIn("bibtex", result["error"])
        self.assertIsNone(result["facts"])
        self.assertEqual(self.pdf.read_bytes(), b"%PDF-previous")

    def test_missing_bibtex_does_not_report_previous_success(self):
        (self.bin / "bibtex").unlink()
        (self.paper / "main.blg").write_text("I couldn't open OLD")
        result = papers_web.build("sample")
        self.assertIn("bibtex was not found", result["error"])
        self.assertIsNone(result["facts"])
        self.assertEqual(self.pdf.read_bytes(), b"%PDF-previous")

    def test_no_bibliography_skips_bibtex_even_if_unavailable(self):
        (self.paper / "main.tex").write_text("plain")
        (self.bin / "bibtex").unlink()
        result = papers_web.build("sample")
        self.assertFalse(result.get("error"), result)
        self.assertEqual([s["tool"] for s in result["steps"]], ["pdflatex"] * 3)

    def test_error_or_invalid_pdf_preserves_previous_pdf(self):
        for mode in ("fail", "invalid"):
            with self.subTest(mode=mode):
                (self.paper / "main.tex").write_text(mode)
                result = papers_web.build("sample")
                self.assertTrue(result.get("error"), result)
                self.assertEqual(self.pdf.read_bytes(), b"%PDF-previous")
                if mode == "fail":
                    self.assertEqual(result["steps"][0], dict(tool="pdflatex", code=1))
                    self.assertEqual(result["facts"]["errors"], ["! Bad command"])

    def test_empty_last_pass_never_publishes_an_intermediate_pdf(self):
        (self.paper / "main.tex").write_text("empty-last-pass")
        result = papers_web.build("sample")
        self.assertEqual([step["code"] for step in result["steps"]], [0, 0, 0])
        self.assertEqual(result["facts"]["tail"], ["No pages of output."])
        self.assertFalse(result.get("published"))
        self.assertTrue(result.get("error"), result)
        self.assertEqual(self.pdf.read_bytes(), b"%PDF-previous")

    def test_timeout_preserves_previous_pdf_and_releases_lock(self):
        (self.paper / "main.tex").write_text("slow")
        with mock.patch.object(papers_web, "BUILD_TIMEOUT", .25):
            result = papers_web.build("sample")
        self.assertTrue(result.get("error"), result)
        self.assertEqual(self.pdf.read_bytes(), b"%PDF-previous")
        self.assertFalse(papers_web.BUILD_LOCK.locked())

    def test_unknown_paper_or_busy_builder_starts_nothing(self):
        self.assertTrue(papers_web.build("../sample").get("error"))
        with papers_web.BUILD_LOCK:
            self.assertTrue(papers_web.build("sample").get("error"))
        self.assertFalse(self.calls.exists())

    def test_linked_inputs_and_outputs_are_refused(self):
        for path in (self.paper / "parts" / "link", self.paper / "main.log"):
            path.symlink_to(self.pdf)
            self.assertTrue(papers_web.build("sample").get("error"))
            path.unlink()
        self.assertFalse(self.calls.exists())

    def test_edit_during_build_keeps_previous_pdf(self):
        def edit(work, steps):
            (work / "main.pdf").write_bytes(b"%PDF-stale")
            (self.paper / "parts/body.tex").write_text("New source")
            return None, None
        with mock.patch.object(papers_web, "_compile", side_effect=edit):
            self.assertIn("changed", papers_web.build("sample")["error"])
        self.assertEqual(self.pdf.read_bytes(), b"%PDF-previous")

    def test_project_program_or_link_is_never_run(self):
        with tempfile.TemporaryDirectory(dir=server.ROOT) as local, tempfile.TemporaryDirectory() as empty, \
                mock.patch.dict(os.environ, PATH=os.pathsep.join([local, empty])):
            exe = Path(local, "pdflatex")
            for linked in (False, True):
                if linked:
                    exe.symlink_to(self.bin / "pdflatex")
                else:
                    shutil.copy(self.bin / "pdflatex", exe)
                self.assertTrue(papers_web.build("sample").get("error"))
                self.assertFalse(Path(local, "calls").exists())
                self.assertFalse(self.calls.exists())
                exe.unlink()


class Papers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = os.path.join(server.PAGES, "papers")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        self.addCleanup(shutil.rmtree, self.dir, True)

    def get(self, path):
        return urllib.request.urlopen(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}").read().decode("utf-8", "replace")

    def test_no_tab_without_a_paper(self):
        os.makedirs(self.dir)
        for n, text in (("index.md", "# Papers\n"), ("x.md", "# Paper X\n\nzqpaperword\n")):
            with open(os.path.join(self.dir, n), "w", encoding="utf-8") as f:
                f.write(text)
        for url in ("/", "/papers/x.md"):   # pages that name no paper make no tab, as a project with no pages
            body = self.get(url)
            self.assertNotIn('data-sec="papers"', body)
            self.assertNotIn('data-tab="papers"', body)
        self.assertIn("zqpaperword", self.get("/papers/x.md"))   # the page still opens at its own address
        self.assertIn('href="/papers/x.md"', self.get("/search?q=zqpaperword"))   # and is found by search

    def test_tab_shows_papers_and_notes_only(self):
        os.makedirs(self.dir)
        for n, text in (("index.md", "# Papers\n"), ("x.md", "# Paper <b>X</b>\n\nPaper: x\n"), ("a#1.md", "# Hash\n\nNote on: x\n"), ("loose.md", "# Loose\n")):
            with open(os.path.join(self.dir, n), "w", encoding="utf-8") as f:
                f.write(text)
        for url in ("/", "/papers/a%231.md"):
            body = self.get(url)
            self.assertIn('data-tab="papers"', body)
            tab = body.split('data-sec="papers"', 1)[1].split("</section>")[0]
            self.assertIn('href="/papers/index.md"', tab)
            self.assertIn('href="/paper/x"', tab)
            self.assertIn('href="/papers/a%231.md"', tab)   # an odd name is escaped in its link
            self.assertNotIn("loose.md", tab)
            self.assertNotIn("Paper <b>X</b>", tab)
            self.assertIn("<i>1</i>", tab)   # the badge counts the papers only
        self.assertIn('data-cur-sec="papers"', self.get("/papers/a%231.md"))

    def test_no_tab_without_pages(self):
        body = self.get("/")
        self.assertNotIn('data-sec="papers"', body)
        self.assertNotIn('data-tab="papers"', body)


class PaperPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = os.path.join(server.ROOT, "papers")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        self.addCleanup(shutil.rmtree, self.base, True)
        self.addCleanup(shutil.rmtree, os.path.join(server.PAGES, "papers"), True)
        self.a = os.path.join(self.base, "a")
        os.makedirs(os.path.join(self.a, "figs"))
        for n in ("main.tex", "body.tex", "main.log"):
            self.put(n, "x")
        self.put("main.pdf", "%PDF")
        self.out = tempfile.mkdtemp(prefix="lab-test-outside-"); self.addCleanup(shutil.rmtree, self.out, True)
        with open(os.path.join(self.out, "main.tex"), "w") as f:
            f.write("x")

    def put(self, rel, text, t=1000000):
        with open(os.path.join(self.a, rel), "w") as f:
            f.write(text)
        os.utime(os.path.join(self.a, rel), (t, t))

    def get(self, path):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.httpd.server_address[1]}{path}")) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, ""

    def test_listed_and_stale(self):
        self.assertEqual([p[0] for p in papers_web.papers()], ["a"])
        self.assertIsNone(papers_web.stale(self.a))
        self.put("body.tex", "y", 2000000)
        self.assertEqual(papers_web.stale(self.a)[0], "body.tex")

    def test_figure_pdf_is_a_source(self):
        self.put("main.pdf", "%PDF", 3000000)
        self.assertIsNone(papers_web.stale(self.a))   # main.pdf itself is not a source
        self.put(os.path.join("figs", "f.pdf"), "%PDF", 4000000)
        self.assertEqual(papers_web.stale(self.a)[0], os.path.join("figs", "f.pdf"))

    def test_newest_nested_figure_or_bibliography_marks_pdf_stale(self):
        for i, suffix in enumerate(("bib", "PGF", "tikz", "webp", "gif"), 1):
            with self.subTest(suffix=suffix):
                rel = os.path.join("figs", "source." + suffix)
                self.put(rel, "changed", 1000000 + i)
                self.assertEqual(papers_web.stale(self.a), (rel, 1000000 + i))
        self.assertIn("older than figs/source.gif", self.get("/paper/a")[1])
        self.put("main.pdf", "%PDF", 2000000)
        self.assertIsNone(papers_web.stale(self.a))

    def test_page(self):
        self.put("body.tex", "y", 2000000)
        self.put(os.path.join("figs", "<b>.png"), "p", 1000000)
        code, body = self.get("/paper/a")
        self.assertEqual(code, 200)
        self.assertIn("older than body.tex", body)
        self.assertIn("&lt;b&gt;.png", body)
        self.assertNotIn("<b>.png", body)
        self.assertEqual(self.get("/paper/nope")[0], 404)
        self.assertIn('href="/paper/a"', self.get("/")[1])

    def test_status_page_redirects(self):
        os.makedirs(os.path.join(server.PAGES, "papers"))
        with open(os.path.join(server.PAGES, "papers", "a.md"), "w") as f:
            f.write("# Paper A\n\nDraft <script>x</script> 2.\n")
        with open(os.path.join(server.PAGES, "papers", "x.md"), "w") as f:
            f.write("# X\n")
        opener = urllib.request.build_opener(type("NoRedirect", (urllib.request.HTTPRedirectHandler,), {"redirect_request": lambda *a: None}))
        def head(p):
            try:
                return opener.open(f"http://127.0.0.1:{self.httpd.server_address[1]}{p}").status, None
            except urllib.error.HTTPError as e:
                return e.code, e.headers.get("Location")
        for p in ("/papers/a.md", "/papers/a", "/papers/a/"):
            self.assertEqual(head(p), (302, "/paper/a"), p)
        self.assertEqual(self.get("/papers/x.md")[0], 200)
        body = self.get("/paper/a")[1]
        self.assertIn("Draft", body)
        self.assertNotIn("<script>x", body)
        self.assertLess(body.index("main.pdf of"), body.index("Draft"))   # the Lab's facts above, outside the agent's box
        os.remove(os.path.join(server.PAGES, "papers", "a.md"))
        os.makedirs(os.path.join(server.PAGES, "papers", "a"))
        with open(os.path.join(server.PAGES, "papers", "a", "index.md"), "w") as f:
            f.write("# Paper A\n")
        self.assertEqual(head("/papers/a/index.md"), (302, "/paper/a"))

    def test_refused_names(self):
        os.symlink(self.out, os.path.join(self.base, "out"))
        os.symlink(os.path.join(self.out, "main.tex"), os.path.join(self.a, "leak.tex"))
        os.symlink(".", os.path.join(self.a, "self"))
        os.symlink("loop", os.path.join(self.a, "loop"))
        for n in (".hid", "a" * 65):
            os.makedirs(os.path.join(self.base, n))
            with open(os.path.join(self.base, n, "main.tex"), "w") as f:
                f.write("x")
        seen = []
        real_stat, real_scandir = os.stat, os.scandir
        def stat(p, *a, **k):
            seen.append(os.fspath(p)); return real_stat(p, *a, **k)
        def scandir(p=".", *a, **k):
            seen.append(os.fspath(p)); return real_scandir(p, *a, **k)
        with mock.patch("os.stat", stat), mock.patch("os.scandir", scandir):
            for p in ("/paper/..", "/paper/a%2F..%2F..", "/paper/a%2Fmain.tex", "/paper/.hid", "/paper/out", "/paper/" + "a" * 65, "/paper/a/"):
                self.assertEqual(self.get(p)[0], 404, p)
            code, body = self.get("/paper/a")
            self.assertEqual(code, 200)
            self.assertNotIn("leak.tex", body)
        out = os.path.realpath(self.out)
        self.assertFalse([p for p in seen if os.path.realpath(p).startswith(out)])
        self.assertEqual([p[0] for p in papers_web.papers()], ["a"])

    def test_link_bounce(self):
        """A linked folder outside whose main.tex links back to a real paper is not a paper; a linked folder inside a
        real paper that leads out is not listed."""
        with open(os.path.join(self.out, "secret.txt"), "w") as f:
            f.write("x")
        os.remove(os.path.join(self.out, "main.tex"))
        os.symlink(os.path.join(self.a, "main.tex"), os.path.join(self.out, "main.tex"))
        os.symlink(self.out, os.path.join(self.base, "escape"))
        os.symlink(self.out, os.path.join(self.a, "figs", "ext"))
        self.assertEqual([p[0] for p in papers_web.papers()], ["a"])
        self.assertEqual(self.get("/paper/escape")[0], 404)
        self.assertNotIn("secret.txt", self.get("/paper/a")[1])
        self.assertFalse([r for r, _ in papers_web.files(self.a)[0] if "ext" in r])
        self.assertNotIn("secret.txt", dict(papers_web.files(os.path.join(self.base, "escape"))[0]))

    def test_cut_listing(self):
        self.put("main.pdf", "%PDF", 3000000)
        with mock.patch.object(papers_web, "LIMIT", 2):
            fs, cut = papers_web.files(self.a)
            self.assertTrue(cut)
            self.assertIn("main.pdf", dict(fs))   # read by its name, whatever order the folder lists
            body = self.get("/paper/a")[1]
        self.assertIn("only the first 2 entries", body)
        self.assertIn("main.pdf of", body)

    def test_status_page_links_and_owl(self):
        os.makedirs(os.path.join(server.PAGES, "papers", "a"))
        with open(os.path.join(server.PAGES, "papers", "a", "index.md"), "w") as f:
            f.write("# Paper A\n\n[Appendix](appendix.md) ![Plot](fig.png) [Up](../../api/x)\n")
        body = self.get("/paper/a")[1]
        self.assertIn('href="/papers/a/appendix.md"', body)
        self.assertIn('src="/papers/a/fig.png"', body)
        self.assertNotIn("/api/x", body)   # the same link rule after the address is made whole
        self.assertIn('window.NB_MD = "papers/a/index.md";', body)
        if not NODE:
            self.skipTest("node is not installed: what app.js does with the page was not run")   # said, not passed over
        import json
        import re
        with open(os.path.join(APP, "app", "assets", "app.js"), encoding="utf-8") as f:
            fn = re.search(r"const owlPage = .*?\n(?=function owlLog)", f.read(), re.S).group(0)
        def ask(path, md):
            code = f"const window = {{}}; {'window.NB_MD = ' + json.dumps(md) + ';' if md else ''} const location = {{pathname: {json.dumps(path)}}};\n{fn}\nconsole.log(JSON.stringify(owlPage()));"
            return json.loads(subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(ask("/paper/a", "papers/a/index.md"), "papers/a/index.md")
        self.assertEqual(ask("/paper/a", None), "")
        self.assertEqual(ask("/findings/x.md", None), "findings/x.md")

    def test_check_still_finds_a_missing_picture(self):
        import contextlib
        import io
        os.makedirs(os.path.join(server.PAGES, "papers", "a"))
        with open(os.path.join(server.PAGES, "papers", "a", "index.md"), "w") as f:
            f.write("# Paper A\n\n![Plot](fig.png) ![Here](here.png) ![Face](../../assets/cast/no-such-face.jpg) ![Owl](../../assets/cast/owl.jpg)\n\n[look](../../assets/no-such.css) [real](../../assets/app.css)\n")
        with open(os.path.join(server.PAGES, "papers", "a", "here.png"), "w") as f:
            f.write("x")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            server.check()
        self.assertIn("MISSING PICTURE in papers/a/index.md: /papers/a/fig.png", out.getvalue())   # its address is whole now, the file is still looked for
        self.assertNotIn("here.png", out.getvalue())
        # a picture or a file that comes with the app is at /assets, which the pages folder need not hold: still looked for
        self.assertIn("MISSING PICTURE in papers/a/index.md: /assets/cast/no-such-face.jpg", out.getvalue())
        self.assertIn("BROKEN LINK in papers/a/index.md: /assets/no-such.css", out.getvalue())
        self.assertNotIn("owl", out.getvalue()); self.assertNotIn("app.css", out.getvalue())

    def test_the_pdf_viewer_in_a_browser(self):
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        url = f"http://127.0.0.1:{self.httpd.server_address[1]}/paper/a"
        with tempfile.TemporaryDirectory(prefix="lab-test-papers-browser-") as d:
            def load():
                p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile",
                                    "--enable-logging=stderr", "--virtual-time-budget=10000", "--dump-dom", url],
                                   capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
                self.assertIn('<iframe class="paper-pdf"', p.stdout, p.stderr[-500:])
                return p.stderr
            self.assertNotIn("Content Security Policy", load())
            import websec
            headers = websec.headers
            def unmarked(h, **kw):   # the control: without the page's own permission the browser says so
                h.paper_page = False
                headers(h, **kw)
            with mock.patch.object(websec, "headers", unmarked):
                self.assertIn("Content Security Policy", load())

    def test_pdf(self):
        url = f"http://127.0.0.1:{self.httpd.server_address[1]}/paper/a/main.pdf"
        with urllib.request.urlopen(url) as r:
            self.assertEqual((r.status, r.read()), (200, b"%PDF"))
            self.assertEqual(r.headers["Content-Type"], "application/pdf")
            self.assertEqual(r.headers["Content-Security-Policy"], "default-src 'none'; frame-ancestors 'self'")
            self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(r.headers["Cache-Control"], "no-store")
        status = Path(server.PAGES, "papers")
        status.mkdir(exist_ok=True)
        (status / "a.md").write_text('# A\n\n<iframe src="/websec.pdf"></iframe>\n\nPaper status.')
        body = self.get("/paper/a")[1]
        self.assertIn('href="/paper/a/main.pdf" target="_blank"', body)
        self.assertEqual(body.count("<iframe"), 1)
        self.assertIn('src="/paper/a/main.pdf?v=1000000.0" loading="lazy" title="PDF of a"', body)
        self.assertLess(body.index("</iframe>"), body.index("Paper status."))
        self.put("main.pdf", "%PDF", 2000000)
        self.assertIn('src="/paper/a/main.pdf?v=2000000.0"', self.get("/paper/a")[1])
        os.symlink(self.out, os.path.join(self.base, "out"))
        os.makedirs(os.path.join(self.base, "b"))
        with open(os.path.join(self.base, "b", "main.tex"), "w") as f:
            f.write("x")
        with open(os.path.join(self.out, "main.pdf"), "w") as f:
            f.write("%PDF secret")
        os.symlink(os.path.join(self.out, "main.pdf"), os.path.join(self.base, "b", "main.pdf"))
        self.assertIn("A linked PDF is not served.", self.get("/paper/b")[1])
        back = tempfile.mkdtemp(prefix="lab-test-outside-"); self.addCleanup(shutil.rmtree, back, True)
        with open(os.path.join(back, "main.pdf"), "w") as f:
            f.write("%PDF secret")
        os.symlink(os.path.join(self.a, "main.tex"), os.path.join(back, "main.tex"))   # no paper: the folder leads out, though its main.tex is inside
        os.symlink(back, os.path.join(self.base, "back"))
        for p in ("/paper/a/../../lab/lab.json", "/paper/a%2F..%2F..%2Flab%2Flab.json", "/paper/nope/main.pdf", "/paper/out/main.pdf",
                  "/paper/b/main.pdf", "/paper/back/main.pdf", "/paper/a/main.tex", "/paper/a/main.log", "/paper/a/figs/main.pdf", "/paper/./main.pdf", "/paper/a/main.pdf/"):
            self.assertEqual(self.get(p)[0], 404, p)
        os.makedirs(os.path.join(self.base, "c"))
        with open(os.path.join(self.base, "c", "main.tex"), "w") as f:
            f.write("x")
        os.symlink(os.path.join(self.a, "main.pdf"), os.path.join(self.base, "c", "main.pdf"))   # a link, though to a file inside
        self.assertEqual(self.get("/paper/c/main.pdf")[0], 404)
        c = self.get("/paper/c")[1]   # the page offers no link that would answer 404, and says why
        self.assertNotIn("/paper/c/main.pdf", c)
        self.assertIn("A linked PDF is not served.", c)
        os.remove(os.path.join(self.base, "c", "main.pdf"))
        os.link(os.path.join(self.out, "main.pdf"), os.path.join(self.base, "c", "main.pdf"))   # a second name of a file outside
        self.assertEqual(self.get("/paper/c/main.pdf")[0], 404)
        c = self.get("/paper/c")[1]
        self.assertNotIn("/paper/c/main.pdf", c)
        self.assertIn("A linked PDF is not served.", c)
        self.assertEqual(papers_web.read(os.path.join(self.a, "main.pdf")), b"%PDF")
        # a main.pdf swapped for a link after pdf() looked at it is not read, wherever the link leads
        for to in (os.path.join(self.out, "main.pdf"), os.path.join(self.a, "main.pdf")):
            ln = os.path.join(self.base, "c", "swapped.pdf")
            os.symlink(to, ln)
            self.assertIsNone(papers_web.read(ln), to)
            os.remove(ln)
        self.assertIsNone(papers_web.read(os.path.join(self.base, "back", "main.pdf")))   # a folder that leads out
        self.assertIsNone(papers_web.read(os.path.join(self.base, "c")))   # not a regular file

    def test_log_facts(self):
        self.put("main.log", "This is pdfTeX\n! Undefined control sequence.\nl.12 \\foo\nOutput written on main.pdf (12 pages, 3456 bytes).\n")
        f = papers_web.log_facts(self.a)
        self.assertEqual((f["pages"], f["errors"]), ("12", ["! Undefined control sequence."]))
        self.put("main.log", "(./main.tex\n./main.tex:12: Undefined control sequence.\nl.12 \\foo\n")   # pdflatex -file-line-error
        self.assertEqual(papers_web.log_facts(self.a)["errors"], ["./main.tex:12: Undefined control sequence."])
        self.put("main.log", "Output written on main.pdf (1 page, 999 bytes).\n")
        self.assertEqual(papers_web.log_facts(self.a)["pages"], "1")
        self.put("main.log", "! early\n" + "x" * 300 + "\n!pdfTeX error: pdflatex (file ./fig.pdf)\n")   # only the end is read
        with mock.patch.object(papers_web, "TAIL", 50):
            self.assertEqual(papers_web.log_facts(self.a)["errors"], ["!pdfTeX error: pdflatex (file ./fig.pdf)"])

    def test_build_summary_distinguishes_a_partial_log_from_a_clean_build(self):
        with mock.patch.object(papers_web, "TAIL", 50):
            for prefix in ("", "! Earlier error\n"):
                self.put("main.log", prefix + "x" * 50)
                body = self.get("/paper/a")[1].split("<details><summary>The end of main.log")[0]
                self.assertEqual("Last 50 bytes only" in body, bool(prefix))
                self.assertIn("pages unknown", body)
                self.assertNotIn("Earlier error", body)

    def test_log_facts_is_quick(self):
        # a log made of one repeated start must not make a pattern backtrack quadratically
        for text in ("Output written on " * 10000, "x:1: " * 40000, "LaTeX Warning: Citation " * 8000):
            self.put("main.log", text)
            t = time.time()
            papers_web.log_facts(self.a)
            self.assertLess(time.time() - t, 1, text[:20])

    def test_log_citations(self):
        self.put("main.log", "LaTeX Warning: Citation `a' on page 1 undefined on input line 3.\nLaTeX Warning: Citation `b' on page 1 undefined on input line 4.\n")
        self.assertEqual(papers_web.log_facts(self.a)["cites"], 2)
        self.put("main.log", "LaTeX Warning: Citation `a-very-long-key-that-makes-the-line-wrap-in-the-log' on page 1 \nundefined on input line 3.\n")   # TeX breaks a line at 79 characters
        self.assertEqual(papers_web.log_facts(self.a)["cites"], 1)

    def test_dashboard_counts_natbib_warnings_without_counting_the_summary(self):
        self.put("main.log", "Package natbib Warning: Citation `missing' on page 2 undefined on input line 3.\n"
                 "LaTeX Warning: Citation `other' on page 1 undefined on input line 4.\n"
                 "Package natbib Warning: There were undefined citations.\n")
        self.assertIn("undefined citations 2.", self.get("/paper/a")[1])

    def test_log_on_page(self):
        self.put("main.log", "<script>alert(1)</script>\n! Bad <b>thing</b>.\nOutput written on main.pdf (3 pages, 1 bytes).\n")
        body = self.get("/paper/a")[1]
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", body)
        self.assertIn("! Bad &lt;b&gt;thing&lt;/b&gt;.", body)
        self.assertNotIn("<script>alert", body); self.assertNotIn("<b>thing", body)
        self.assertIn("pages 3,", body)

    def test_first_error_is_visible_before_folded_log(self):
        for prefix in ("! ", "./main.tex:12: "):
            self.put("main.log", prefix + "Bad <cmd>\n! Second\n")
            body = self.get("/paper/a")[1]
            summary, details = body.split("<details><summary>The end of main.log")
            self.assertIn(prefix + "Bad &lt;cmd&gt;", summary)
            self.assertNotIn("! Second", summary)
            self.assertIn("! Second", details)
            self.assertNotIn("Bad <cmd>", body)

    def test_log_link_not_read(self):
        with open(os.path.join(self.out, "main.log"), "w") as f:
            f.write("SECRET-LOG ! secret\n")
        os.remove(os.path.join(self.a, "main.log"))
        os.symlink(os.path.join(self.out, "main.log"), os.path.join(self.a, "main.log"))
        self.assertEqual(papers_web.log_facts(self.a), {})
        body = self.get("/paper/a")[1]
        self.assertNotIn("SECRET-LOG", body)
        self.assertIn("main.log could not be read", body)
        os.symlink(self.out, os.path.join(self.base, "back"))   # a folder that leads out of the papers folder, put in since the listing
        self.assertEqual(papers_web.log_facts(os.path.join(self.base, "back")), {})

    def test_no_log(self):
        os.remove(os.path.join(self.a, "main.log"))
        self.assertIsNone(papers_web.log_facts(self.a))
        self.assertNotIn("main.log", self.get("/paper/a")[1])


class PaperRows(unittest.TestCase):
    """A `Paper:` row names the paper of a status page, a `Note on:` row puts a page under its paper, and lab.json's
    papers list keeps only the registered folders."""
    @classmethod
    def setUpClass(cls):
        cls.base, cls.dir = os.path.join(server.ROOT, "papers"), os.path.join(server.PAGES, "papers")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude
        self.addCleanup(shutil.rmtree, self.base, True)
        self.addCleanup(shutil.rmtree, self.dir, True)
        for n in ("ral-support-maps", "ral-support-maps-pre-edits"):
            os.makedirs(os.path.join(self.base, n))
            with open(os.path.join(self.base, n, "main.tex"), "w") as f:
                f.write("x")
        os.makedirs(self.dir)
        for n, text in (("support-maps.md", "# Support maps\n\nPaper: ral-support-maps\n\nDraft two.\n"), ("sm-review.md", "# Review\n\nNote on: ral-support-maps\n"),
                        ("second.md", "# Second\n\n**Paper:** second\n\nPlanned.\n"), ("loose.md", "# Loose\n\n## Later\n\nPaper: loose\n")):
            self.put(n, text)

    def put(self, n, text):
        with open(os.path.join(self.dir, n), "w", encoding="utf-8") as f:
            f.write(text)

    def get(self, p):
        opener = urllib.request.build_opener(type("NoRedirect", (urllib.request.HTTPRedirectHandler,), {"redirect_request": lambda *a: None}))
        try:
            with opener.open(f"http://127.0.0.1:{self.httpd.server_address[1]}{p}") as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Location")

    def test_papers(self):
        got = {p[0]: p for p in papers_web.papers()}
        self.assertEqual(got["ral-support-maps"][1:], (os.path.join(self.base, "ral-support-maps"), "papers/support-maps.md", ["papers/sm-review.md"]))
        self.assertEqual(got["second"][1:], (None, "papers/second.md", []))
        self.assertNotIn("loose", got)   # a row below a section is not a row

    def test_addresses(self):
        self.assertEqual(self.get("/papers/support-maps.md"), (302, "/paper/ral-support-maps"))
        self.assertEqual(self.get("/papers/sm-review.md")[0], 200)
        self.assertIn("Draft two", self.get("/paper/ral-support-maps")[1])
        code, body = self.get("/paper/second")
        self.assertEqual(code, 200)
        self.assertIn("No folder papers/second yet", body)
        self.assertIn("Planned", body)
        self.assertEqual(self.get("/paper/second/main.pdf")[0], 404)

    def test_tab(self):
        tab = self.get("/")[1].split('data-sec="papers"', 1)[1].split("</section>")[0]
        self.assertNotIn('href="/papers/support-maps.md"', tab)
        self.assertLess(tab.index('href="/paper/ral-support-maps"'), tab.index('href="/papers/sm-review.md"'))
        self.assertIn('class="r sub', tab.split('href="/papers/sm-review.md"')[0].rsplit("<a ", 1)[1])
        self.assertNotIn('href="/papers/loose.md"', tab)   # a page that names no paper is not in the tab
        self.assertIn("<i>3</i>", tab)   # the badge counts the papers only

    def test_refused_values(self):
        for v in ("../x", "a b", "[t](/paper/x)", "ral."):
            self.put("bad.md", f"# Bad\n\nPaper: {v}\n")
            self.assertEqual(sorted(p[0] for p in papers_web.papers()), ["ral-support-maps", "ral-support-maps-pre-edits", "second"], v)

    def test_note_named_like_its_folder(self):
        os.makedirs(os.path.join(self.base, "ral"))
        with open(os.path.join(self.base, "ral", "main.tex"), "w") as f:
            f.write("x")
        self.put("ral.md", "# A note\n\nNote on: ral\n")
        self.assertEqual(self.get("/papers/ral.md")[0], 200)

    def test_note_beside_a_status_page_of_the_same_name(self):
        self.put("dup.md", "# Dup\n\nPaper: dupe\n")
        os.makedirs(os.path.join(self.dir, "dup"))
        with open(os.path.join(self.dir, "dup", "index.md"), "w") as f:
            f.write("# Dup note\n\nNote on: ral-support-maps\n")
        for p in ("/papers/dup/index.md", "/papers/dup/", "/papers/dup"):   # the requested file is shown, not the paper of the other spelling
            self.assertEqual(self.get(p)[0], 200, p)
        self.assertEqual(self.get("/papers/dup.md"), (302, "/paper/dupe"))

    def test_status_page_that_is_not_utf8(self):
        with open(os.path.join(self.dir, "second.md"), "wb") as f:
            f.write(b"# Second\n\nPaper: second\n\xff\n")
        code, body = self.get("/paper/second")
        self.assertEqual(code, 200)
        self.assertIn("second", body)

    def dashboard(self):
        def shell(title, cur, body, toc, *a):
            self.dashboard_ids = [key for key, name in toc]
            self.dashboard_toc = [name for key, name in toc]
            return body

        with mock.patch.object(server, "shell", side_effect=shell), \
                mock.patch.object(server, "arch_start", side_effect=AssertionError), mock.patch.object(server.rules, "put", side_effect=AssertionError):
            return papers_web.page("ral-support-maps")

    def test_dashboard_prioritizes_recorded_questions_and_moves_raw_build_details_last(self):
        self.put("support-maps.md", "# Support maps\n\nPaper: ral-support-maps\n\nStatus: Draft two\n\n## Background\n\nLong history.\n\n"
                 "## Open questions\n\nWhich baseline?\n\n## Submission checklist\n\n- [ ] Collect data\n- [x] Edit abstract\n\n"
                 "## Owner decisions\n\nChoose a venue. <script>alert(1)</script>\n")
        self.put("sm-review.md", "# Review <img>\n\nNote on: ral-support-maps\n")
        with open(os.path.join(self.base, "ral-support-maps", "main.log"), "w") as log:
            log.write("! Error <tag>\nLaTeX Warning: Citation X undefined\nOutput written on main.pdf (2 pages, 40 bytes).")
        body = self.dashboard()
        self.assertEqual(self.dashboard_toc, ["Open questions", "Submission checklist", "Owner decisions", "Background"])
        for text in ("Draft two", "Which baseline?", "Collect data", "Edit abstract", "Choose a venue."):
            self.assertEqual(body.count(text), 1)
            self.assertLess(body.index(text), body.index("Long history."))
        self.assertIn('href="/papers/sm-review.md"', body)
        self.assertIn("Review &lt;img&gt;", body)
        self.assertNotIn("<script>alert", body)
        self.assertIn("pages 2, errors 1, undefined citations 1", body)
        self.assertLess(body.index("pages 2,"), body.index("Which baseline?"))
        self.assertLess(body.index("Long history."), body.index("<details><summary>2 files"))
        self.assertLess(body.index("Long history."), body.index("<details><summary>The end of main.log"))
        self.assertLess(body.index("! Error &lt;tag&gt;"), body.index("Which baseline?"))
        self.assertLess(body.index("<details><summary>The end of main.log"), body.rindex("! Error &lt;tag&gt;"))

    def test_dashboard_links_to_sections_without_a_markdown_title(self):
        self.put("support-maps.md", "Paper: ral-support-maps\n\n## Background\n\n### Earlier work\n\nHistory.\n\n"
                 "## Open **questions**\n\nWhich baseline?\n\n## Submission checklist\n\n- [ ] Collect data\n")
        body = self.dashboard()
        self.assertEqual(self.dashboard_toc, ["Open questions", "Submission checklist", "Background"])
        for anchor in self.dashboard_ids:
            self.assertIn(f'id="{anchor}"', body)

    def test_dashboard_surfaces_remaining_work_and_live_experiment_details(self):
        self.put("support-maps.md", "# Maps\n\nPaper: ral-support-maps\n\n## Background\n\nOld context.\n\n"
                 "## Text to address\n\nFix labels.\n\n## Data still needed\n\nAnother sequence.\n\n"
                 "## Experiments still needed\n\nRun the baseline.\n")
        stages = [("ready", "stuck: <problem>"), ("ready", "starting"), ("ran", "ended: cancelled"),
                  ("running", "running until 14:15"), ("audited", "scored")]
        index = {n: dict(paper="ral-support-maps", title=f"Test {n}", url=f"/experiments/{n}/index.md", state=state, sline=line)
                 for n, (state, line) in enumerate(stages)}
        with mock.patch.object(server, "exp_index", return_value=index):
            body = self.dashboard()
        self.assertEqual(self.dashboard_toc, ["Text to address", "Data still needed", "Experiments still needed", "Background"])
        for word in ("stuck: &lt;problem&gt;", "starting", "ended: cancelled", "running until 14:15", server.STATE_WORDS["audited"]):
            self.assertIn(f"<span>{word}</span>", body)

    def test_dashboard_offers_in_place_actions_only_for_open_points_on_linked_experiments(self):
        def item(name, paper):
            return dict(name=name, paper=paper, title="Test <" + name + ">", url=f"/experiments/{name}/index.md",
                        state="problems", open=[("Duelist", 1)], audit="none")

        index = {"sweep": item("sweep", "ral-support-maps"), "other": item("other", "second")}
        record = dict(who="skeptic", page="experiments/sweep/index.md", ended=2, run="123456789abc", ruling="flag", reason="Check <data>.")
        records = [dict(record, started=1), dict(record, run="aaaaaaaabbbb", started=0, reason="Superseded"),
                   dict(record, run="111111111111", page="experiments/other/index.md", reason="Unrelated")]
        with mock.patch.object(server, "exp_index", return_value=index), \
                mock.patch.object(server.castlib, "review_log", side_effect=lambda who: records if who == "skeptic" else []), \
                mock.patch.object(server.REQ, "browser", False, create=True):
            body = self.dashboard()
            self.assertIn("Duelist: 1 point", body)
            self.assertNotIn("sr-settle", body)
            with mock.patch.object(server.REQ, "browser", True):
                body = self.dashboard()
                with mock.patch.object(server.ownernote, "of", return_value={"level": "next"}):
                    self.assertNotIn("sr-settle", self.dashboard())   # settlement can be newer than the index
        self.assertIn('class="sr"', body)
        self.assertEqual(body.count('class="sr-settle"'), 1)
        self.assertIn('data-name="sweep" data-run="123456789abc" data-token="', body)
        self.assertIn("Check &lt;data&gt;.", body)
        self.assertIn("Test &lt;sweep&gt;", body)
        self.assertNotIn("Unrelated", body)
        self.assertNotIn("Superseded", body)

    def test_dashboard_follows_local_links_in_attached_notes_only(self):
        self.put("sm-review.md", "# Review\n\nNote on: ral-support-maps\n\n[Line](/line/check)\n\n"
                 "[Run](../experiments/run/index.md#results) [Again](/experiments/run/)\n\n"
                 "`[Example](/line/other)` [Offsite](https://elsewhere/line/other)")
        self.put("elsewhere.md", "# Other\n\nNote on: second\n\n[Line](/line/other)")
        lines = [dict(id=k, title="Line " + k, state="open") for k in ("check", "other")]
        run = dict(url="/experiments/run/index.md", title="Sweep", state="running")
        with mock.patch.object(server.lines, "load", return_value=dict(lines=lines)), \
                mock.patch.object(server, "exp_index", return_value={"run": run}):
            body = self.dashboard()
        self.assertIn("Line check", body)
        self.assertNotIn("Line other", body)
        self.assertEqual(body.count("Sweep"), 1)
        self.assertIn("running", body)
        self.assertNotIn("Offsite", body)

    def test_dashboard_links_only_recorded_research_with_current_status(self):
        from pathlib import Path
        self.put("support-maps.md", "# Maps\n\nPaper: ral-support-maps\n\n[Direct](/line/direct)\n\n"
                 "[Another](../experiments/paper-direct/index.md)\n\n[Offsite](https://elsewhere/line/other)")
        for name, head in (("paper-main", "Paper: ral-support-maps\nLine: related\nAlso: second"),
                           ("paper-direct", ""), ("paper-out", "Paper: second"), ("paper-late", "## History\nPaper: ral-support-maps")):
            folder = Path(server.PAGES, "experiments", name)
            folder.mkdir(parents=True)
            self.addCleanup(shutil.rmtree, folder)
            (folder / "index.md").write_text(f"# Name of {name} & result\n\n{head}\n")
        lines = [dict(id=k, title="Line " + k, state="closed" if k == "second" else "open") for k in ("related", "second", "direct", "other", "standalone")]
        inv = Path(server.PAGES, "investigations", "standalone.md")
        inv.parent.mkdir(exist_ok=True)
        inv.write_text("# Investigation\n\nPaper: ral-support-maps\n\n## Short status\n\n**Concluded.** Done.")
        self.addCleanup(inv.unlink)
        with mock.patch.object(server.lines, "load", return_value=dict(lines=lines, proposed={})), mock.patch.dict(server._EXPX, key=None), \
                mock.patch.object(server.experiment, "load", return_value={"paper-main": dict(launch=dict(t=1))}):
            body = self.dashboard()
            for word in ("Line related", "Line second", "Line direct", "Line standalone", "Concluded", "Closed", "Name of paper-main &amp; result",
                         "Name of paper-direct &amp; result", "running", "not started"):
                self.assertIn(word, body)
            for word in ("Line other", "paper-out", "paper-late"):
                self.assertNotIn(word, body)
            server._EXPX["key"] = None
            server.experiment.load.return_value["paper-main"].update(ended=2)
            self.assertIn("ran, not scored yet", self.dashboard())

    def test_headers_ignore_hard_links_and_code_examples(self):
        self.put("example.md", "# Example\n\n```\nPaper: pretend\n```\n")
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "secret")
            with open(src, "w") as f:
                f.write("Paper: private-paper\n")
            os.link(src, os.path.join(self.dir, "private.md"))
            self.assertIsNone(papers_web.row("papers/private.md"))
        self.assertIsNone(papers_web.row("papers/example.md"))
        self.assertIsNone(papers_web.row_text("    Paper: example"))

    def test_only_declarations_in_the_page_head_assign_a_paper(self):
        for label in ("Paper", "Note on"):
            self.assertIsNone(papers_web.row_text(f"# Maps\n\n## History <!-- generated -->\n\n{label}: old"))
        for example in ("# Paper: Maps", "> Paper: Maps", "- Paper: Maps", "<!-- Paper: Maps -->",
                        "<!--\nPaper: Maps\n-->", "<!-- hidden\nNote on: Maps\n-->", "Paper: Maps\n===="):
            with self.subTest(example=example):
                self.put("support-maps.md", example + "\n\nPaper: ral-support-maps\n")
                self.assertEqual(papers_web.row("papers/support-maps.md"), ("Paper", "ral-support-maps"))
        for label in ("Paper", "Note on"):
            for row in (f"{label}: Maps", f"**{label}:** Maps", f"**{label}**: `Maps`",
                        f"`{label}:` Maps", f"**{label}: Maps**"):
                with self.subTest(row=row):
                    self.assertEqual(papers_web.row_text(row), (label, "Maps"))

    def test_registered_only(self):
        conf = server.project.config()
        with mock.patch.object(server.project, "config", lambda: dict(conf, papers=["ral-support-maps", "second"])):
            self.assertEqual([p[0] for p in papers_web.papers()], ["ral-support-maps", "second"])   # the backup copy is not a paper
            self.assertNotIn('href="/paper/ral-support-maps-pre-edits"', self.get("/")[1])
        self.assertIn("ral-support-maps-pre-edits", [p[0] for p in papers_web.papers()])   # with no list, every folder with a main.tex
        self.assertIsNone(server.project.check_config({})[0]["papers"])
        self.assertEqual(server.project.check_config({"papers": ["a"]}), (server.project.check_config({})[0] | {"papers": ["a"]}, []))
        value, problems = server.project.check_config({"papers": ["../x"]})
        self.assertIsNone(value["papers"]); self.assertTrue(problems)


if __name__ == "__main__":
    unittest.main()
