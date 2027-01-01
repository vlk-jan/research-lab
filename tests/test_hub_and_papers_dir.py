"""Tests for outside/non-git papers_dir containment and `lab hub` multi-project overview.

    PYTHONPATH=tests python3 -W ignore::ResourceWarning -m unittest tests/test_hub_and_papers_dir.py
"""
import atexit
import json
import os
from pathlib import Path
import shutil
import socket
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
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools"))
sys.path.insert(0, os.path.join(APP, "app"))

if "project" not in sys.modules:
    TMP = tempfile.mkdtemp(prefix="lab-test-phase3-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run(
        [sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Phase3Test"],
        check=True,
        capture_output=True,
    )
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")

import hub  # noqa: E402
import papers_web  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402

server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")


class OutsidePapersDirTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get(self, path):
        url = f"http://127.0.0.1:{self.httpd.server_address[1]}{path}"
        try:
            with urllib.request.urlopen(url) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""

    def test_valid_outside_papers_dir_discovers_and_serves_pdf_safely(self):
        with tempfile.TemporaryDirectory(prefix="lab-ext-papers-") as ext_root:
            ext_papers = Path(ext_root, "non-git-papers")
            paper_a = ext_papers / "alpha"
            paper_a.mkdir(parents=True)
            (paper_a / "main.tex").write_text(r"\documentclass{article}\begin{document}Hi\end{document}")
            (paper_a / "main.pdf").write_bytes(b"%PDF-1.7 outside-ok")
            (paper_a / "main.log").write_text("Output written on main.pdf (4 pages, 123 bytes).\n")

            cfg, problems = project.check_config(dict(papers_dir=str(ext_papers)))
            self.assertEqual(problems, [])
            self.assertEqual(cfg["papers_dir"], str(ext_papers))

            with mock.patch.object(server.project, "config", return_value=dict(cfg, problems=[])):
                listed = papers_web.folders()
                self.assertEqual(len(listed), 1)
                self.assertEqual(listed[0][0], "alpha")
                self.assertEqual(os.path.realpath(listed[0][1]), os.path.realpath(paper_a))

                pdf_path = papers_web.pdf("alpha")
                self.assertIsNotNone(pdf_path)
                self.assertEqual(papers_web.read(pdf_path), b"%PDF-1.7 outside-ok")

                status, body = self._get("/paper/alpha/main.pdf")
                self.assertEqual((status, body), (200, b"%PDF-1.7 outside-ok"))

                p_status, p_html = self._get("/paper/alpha")
                self.assertEqual(p_status, 200)
                self.assertIn(b"pages 4,", p_html)
                self.assertIn(b"/paper/alpha/main.pdf", p_html)

    def test_tilde_outside_papers_dir_accepted_and_resolved(self):
        home = os.path.expanduser("~")
        with tempfile.TemporaryDirectory(prefix="lab-tilde-papers-") as fake_home:
            sub = Path(fake_home, "my-papers")
            (sub / "beta").mkdir(parents=True)
            (sub / "beta" / "main.tex").write_text("x")
            (sub / "beta" / "main.pdf").write_bytes(b"%PDF-tilde")

            with mock.patch.dict(os.environ, {"HOME": fake_home}):
                cfg, problems = project.check_config(dict(papers_dir="~/my-papers"))
                self.assertEqual(problems, [])
                self.assertEqual(cfg["papers_dir"], "~/my-papers")
                with mock.patch.object(server.project, "config", return_value=dict(cfg, problems=[])):
                    self.assertEqual([n for n, _ in papers_web.folders()], ["beta"])
                    self.assertEqual(papers_web.read(papers_web.pdf("beta")), b"%PDF-tilde")
        self.assertEqual(os.path.expanduser("~"), home)

    def test_symlinks_escaping_outside_papers_dir_are_refused(self):
        with tempfile.TemporaryDirectory(prefix="lab-ext-papers-") as ext_root, \
                tempfile.TemporaryDirectory(prefix="lab-secret-") as secret_dir:
            ext_papers = Path(ext_root, "papers")
            ext_papers.mkdir()
            secret_pdf = Path(secret_dir, "secret.pdf")
            secret_pdf.write_bytes(b"%PDF-SECRET")
            secret_tex = Path(secret_dir, "main.tex")
            secret_tex.write_text("secret")
            secret_log = Path(secret_dir, "main.log")
            secret_log.write_text("! SECRET LOG")

            # 1. Symlinked paper folder pointing outside papers_dir
            os.symlink(secret_dir, ext_papers / "escaped_dir")

            # 2. Real paper folder with symlinked main.pdf and main.log pointing outside
            paper_b = ext_papers / "beta"
            paper_b.mkdir()
            (paper_b / "main.tex").write_text("ok")
            os.symlink(secret_pdf, paper_b / "main.pdf")
            os.symlink(secret_log, paper_b / "main.log")

            # 3. Real paper folder whose main.tex is a symlink outside
            paper_c = ext_papers / "gamma"
            paper_c.mkdir()
            os.symlink(secret_tex, paper_c / "main.tex")

            cfg, problems = project.check_config(dict(papers_dir=str(ext_papers)))
            self.assertEqual(problems, [])
            with mock.patch.object(server.project, "config", return_value=dict(cfg, problems=[])):
                names = [n for n, _ in papers_web.folders()]
                self.assertEqual(names, ["beta"])
                self.assertIsNone(papers_web.pdf("beta"))
                self.assertIsNone(papers_web.read(str(paper_b / "main.pdf")))
                self.assertEqual(papers_web.log_facts(str(paper_b)), {})
                self.assertEqual(self._get("/paper/beta/main.pdf")[0], 404)
                self.assertEqual(self._get("/paper/escaped_dir")[0], 404)
                self.assertEqual(self._get("/paper/escaped_dir/main.pdf")[0], 404)
                self.assertEqual(self._get("/paper/gamma")[0], 404)

    def test_forbidden_paths_rejected_by_check_config(self):
        forbidden = [
            "~",
            "~/",
            "~/.ssh",
            "~/.ssh/papers",
            "~/.gnupg",
            "~/.aws",
            "~/.kube",
            "~/.claude",
            "~/.codex",
            "/",
            "/tmp",
            project.ROOT,
            os.path.dirname(project.ROOT),
            project.LAB,
            os.path.join(project.LAB, "pages"),
            project.APP,
            os.path.join(project.APP, "app"),
            "/var/tmp/repo/.git",
            ".git",
            "../outside",
            "papers/../other",
        ]
        for bad in forbidden:
            with self.subTest(papers_dir=bad):
                cfg, problems = project.check_config(dict(papers_dir=bad))
                self.assertEqual(cfg["papers_dir"], "papers")
                self.assertTrue(any("papers_dir" in p for p in problems), f"Expected rejection for {bad!r}")


class HubTests(unittest.TestCase):
    def _make_project(self, root, name="Demo", port=8100, daily_budget=10.0, alive=False,
                      needs=None, work=None, rules=None, experiments=None, log_cost=None):
        lab_dir = Path(root, "lab")
        state_dir = lab_dir / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        cfg = dict(project=name, port=port)
        if daily_budget is not None:
            cfg["daily_budget"] = daily_budget
        (lab_dir / "lab.json").write_text(json.dumps(cfg), encoding="utf-8")
        if alive:
            (state_dir / "server.json").write_text(json.dumps(dict(port=port, pid=os.getpid(), started=time.time())))
        else:
            (state_dir / "server.json").write_text(json.dumps(dict(port=port, pid=99999999, started=1.0)))
        if needs is not None:
            (state_dir / "needs.json").write_text(json.dumps(needs))
        if work is not None:
            (state_dir / "work.json").write_text(json.dumps(work))
        if rules is not None:
            (state_dir / "rules.json").write_text(json.dumps(rules))
        if experiments is not None:
            (state_dir / "experiments.json").write_text(json.dumps(experiments))
        if log_cost is not None:
            log_dir = state_dir / "log"
            log_dir.mkdir(exist_ok=True)
            rec = dict(started=time.time(), ended=time.time(), cost_usd=log_cost)
            (log_dir / "archmage.jsonl").write_text(json.dumps(rec) + "\n")
        return str(root)

    def test_summarize_multiple_projects_and_format_text(self):
        with tempfile.TemporaryDirectory(prefix="lab-hub-") as tmp:
            p1 = self._make_project(
                Path(tmp, "proj1"),
                name="Alpha",
                port=8101,
                daily_budget=10.0,
                alive=True,
                needs={"dismissed": {"w|Dismissed item": 1234.0}, "handed": {}},
                work=[
                    {"name": "Running task", "status": "running"},
                    {"name": "Approval: exp1", "status": "waiting"},
                    {"name": "Dismissed item", "status": "waiting"},
                    {"name": "Broken run", "status": "failed"},
                ],
                rules=[
                    {"id": "r1", "status": "running"},
                    {"id": "r2", "status": "waiting"},
                    {"id": "r3", "status": "waiting"},
                    {"id": "r4", "status": "done"},
                ],
                experiments={
                    "exp1": {"ready": {"t": 100.0}},
                    "exp2": {"launch": {"t": 200.0}},
                    "exp3": {"scored": 300.0},
                    "exp4": {"ready": {"t": 400.0}, "withdrawn": {"t": 401.0}},
                },
                log_cost=8.5,
            )
            p2 = self._make_project(
                Path(tmp, "proj2"),
                name="Beta",
                port=8102,
                daily_budget=5.0,
                alive=False,
                log_cost=6.0,
            )

            s1 = hub.summarize_project(p1)
            self.assertTrue(s1["ok"])
            self.assertEqual(s1["name"], "Alpha")
            self.assertTrue(s1["alive"])
            self.assertEqual(s1["pid"], os.getpid())
            self.assertEqual(s1["port"], 8101)
            self.assertEqual(s1["needs"], 2)       # Approval: exp1 + Broken run (Dismissed item excluded)
            self.assertEqual(s1["running"], 2)     # 1 work + 1 rule
            self.assertEqual(s1["queued"], 2)      # 2 waiting rules
            self.assertEqual(s1["experiments"], {"total": 4, "open": 2, "ready": 1})
            self.assertTrue(s1["budget"]["warn"])
            self.assertFalse(s1["budget"]["reached"])
            self.assertAlmostEqual(s1["budget"]["spent"], 8.5, places=4)

            s2 = hub.summarize_project(p2)
            self.assertTrue(s2["ok"])
            self.assertFalse(s2["alive"])
            self.assertIsNone(s2["pid"])
            self.assertTrue(s2["budget"]["reached"])

            txt = hub.format_text([s1, s2])
            self.assertIn("Alpha", txt)
            self.assertIn("up (:8101)", txt)
            self.assertIn("$8.50/$10.00 ~", txt)
            self.assertIn("Beta", txt)
            self.assertIn("down (:8102)", txt)
            self.assertIn("$6.00/$5.00 !", txt)

            self.assertIn("No projects found", hub.format_text([]))

    def test_render_html_escapes_untrusted_values(self):
        row = dict(
            root='/tmp/proj-<script>alert("x")</script>',
            lab_dir="/tmp/proj/lab",
            name='<img src=x onerror=alert(1)> & "Proj"',
            port=8123,
            url="http://127.0.0.1:8123/",
            alive=True,
            pid=1234,
            needs=1,
            running=2,
            queued=3,
            experiments=dict(total=3, open=2, ready=1),
            budget=dict(limit=10.0, spent=2.5, ratio=0.25, warn=False, reached=False),
            ok=True,
            error=None,
        )
        out = hub.render_html([row])
        self.assertNotIn("<script>", out)
        self.assertNotIn("<img ", out)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt; &amp; &quot;Proj&quot;", out)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;", out)
        self.assertIn('href="http://127.0.0.1:8123/"', out)

    def test_corrupt_and_missing_state_resilience(self):
        with tempfile.TemporaryDirectory(prefix="lab-hub-corrupt-") as tmp:
            # Missing directory completely
            missing = hub.summarize_project(Path(tmp, "does-not-exist"))
            self.assertFalse(missing["ok"])
            self.assertEqual(missing["error"], "folder not found")
            self.assertEqual(missing["needs"], 0)

            # Corrupt lab.json and every state file
            bad_proj = Path(tmp, "corrupt")
            state = bad_proj / "lab" / "state"
            state.mkdir(parents=True)
            for fname in ("server.json", "needs.json", "work.json", "rules.json", "experiments.json"):
                (state / fname).write_text("{not valid json", encoding="utf-8")
            (bad_proj / "lab" / "lab.json").write_text("[]", encoding="utf-8")
            (state / "log").mkdir()
            (state / "log" / "bad.jsonl").write_text("not-json\n{}\n")

            s = hub.summarize_project(bad_proj)
            self.assertFalse(s["ok"])
            self.assertFalse(s["alive"])
            self.assertEqual(s["needs"], 0)
            self.assertEqual(s["running"], 0)
            self.assertEqual(s["queued"], 0)
            self.assertEqual(s["experiments"], {"total": 0, "open": 0, "ready": 0})
            self.assertEqual(s["budget"]["spent"], 0.0)

    def test_stale_server_record_does_not_override_project_port_or_create_a_link(self):
        import worktrees
        with tempfile.TemporaryDirectory() as tmp:
            p = self._make_project(Path(tmp, "proj"), port=8100)
            state = Path(p, "lab", "state")
            server_file = state / "server.json"
            server_file.write_text(json.dumps(dict(port=8200, pid=10**100)))
            self.assertEqual(hub.summarize_project(p)["port"], 8100)
            server_file.write_text(json.dumps(dict(port=8200, pid=os.getpid())))
            with worktrees.acquire_serve_lock(state):
                self.assertEqual(hub.summarize_project(p)["port"], 8200)
            summary = hub.summarize_project(p)
            self.assertFalse(summary["alive"])
            self.assertEqual(summary["port"], 8100)
            self.assertNotIn("<a href=", hub.render_html([summary]))

    def test_hub_assigns_distinct_ports_without_changing_project_config(self):
        import worktrees
        with tempfile.TemporaryDirectory() as tmp:
            first = self._make_project(Path(tmp, "one"), port=8000)
            second = self._make_project(Path(tmp, "two"), port=8000, alive=True)
            third = self._make_project(Path(tmp, "three"), port=8001)
            cmd = [sys.executable, os.path.join(APP, "lab.py"), "hub", first, second, third, "--json"]
            with worktrees.acquire_serve_lock(Path(second, "lab", "state")):
                rows = json.loads(subprocess.check_output(cmd, text=True))
            self.assertEqual([row["port"] for row in rows], [8002, 8000, 8001])
            self.assertEqual(rows[0]["url"], "http://127.0.0.1:8002/")
            self.assertIn("--port 8002", hub.format_text(rows))
            self.assertNotIn(rows[0]["url"], hub.render_html(rows))
            self.assertEqual(hub.summarize_project(first)["port"], 8000)
            # With both offline the assignment stays stable across registry reordering.
            for paths in ([first, second], [second, first]):
                ports = {row["root"]: row["port"] for row in hub.summarize_projects(paths)}
                self.assertEqual(ports, {first: 8000, second: 8001})

    def test_hub_withholds_ambiguous_live_links_until_stale_record_clears(self):
        import worktrees
        with tempfile.TemporaryDirectory() as tmp:
            one, two, three = [self._make_project(Path(tmp, name), port=8100, alive=name != "three")
                               for name in ("one", "two", "three")]
            with worktrees.acquire_serve_lock(Path(one, "lab", "state")):
                rows = hub.summarize_projects([one, two, three])
                for row in rows[:2]:
                    self.assertFalse(row["ok"])
                    self.assertFalse(row["alive"])
                    self.assertIsNone(row["url"])
                self.assertIn("multiple projects claim live port 8100", hub.format_text(rows))
                self.assertNotIn("<a href=", hub.render_html(rows))
                self.assertNotEqual(rows[2]["port"], 8100)
                Path(two, "lab/state/server.json").unlink()
                rows = hub.summarize_projects([one, two, three])
                self.assertTrue(rows[0]["alive"])
                self.assertEqual(hub.render_html(rows).count("<a href="), 1)

    def test_hub_tracks_two_live_servers_and_independent_shutdown(self):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", 0))
            except PermissionError:
                self.skipTest("local loopback listening is disabled")
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="lab-live-hub-"))
        env = dict(PATH="/usr/bin:/bin", HOME=tmp, XDG_STATE_HOME=os.path.join(tmp, "xdg"))
        cli = [sys.executable, os.path.join(APP, "lab.py")]
        roots = [Path(tmp, name) for name in ("One", "Two")]
        servers = []
        for root in roots:
            root.mkdir()
            subprocess.run(cli + ["init", root, "--name", root.name], env=env, check=True, capture_output=True)
            proc = self.enterContext(subprocess.Popen(
                cli + ["serve", root / "lab", "--port", "0"], env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            ))
            self.addCleanup(proc.kill)
            servers.append(proc)
            deadline = time.monotonic() + 10
            while not (root / "lab/state/server.json").exists():
                if proc.poll() is not None:
                    self.fail(proc.stderr.read())
                self.assertLess(time.monotonic(), deadline, "Lab did not publish its port")
                time.sleep(0.05)

        rows = json.loads(subprocess.check_output(cli + ["hub", *roots, "--json"], env=env))
        self.assertEqual([r["pid"] for r in rows], [p.pid for p in servers])
        self.assertNotEqual(rows[0]["port"], rows[1]["port"])
        for row in rows:
            with socket.create_connection(("127.0.0.1", row["port"]), timeout=2):
                pass
        servers[0].terminate()
        servers[0].wait(timeout=5)
        first, second = hub.summarize_projects(roots)
        self.assertFalse(first["alive"])
        self.assertEqual(second["pid"], servers[1].pid)
        self.assertEqual(second["url"], rows[1]["url"])

    def test_discover_registry_and_cli_json_and_html(self):
        with tempfile.TemporaryDirectory(prefix="lab-hub-cli-") as tmp:
            p1 = self._make_project(Path(tmp, "p1"), name="One", port=8201, alive=True)
            p2 = self._make_project(Path(tmp, "p2"), name="Two", port=8202, alive=False)

            reg = Path(tmp, "hub.json")
            lab = os.path.join(p1, "lab")
            alias = Path(tmp, "alias")
            alias.symlink_to(lab)
            self.assertEqual(hub.discover([lab, p2, p1, str(alias)]), [lab, p2])
            reg.write_text(json.dumps({"projects": [p1, {"path": p2}, {"lab": lab}, p1]}))
            self.assertEqual(hub.discover(registry_path=str(reg)), [p1, p2])

            # Corrupt registry returns empty list
            bad_reg = Path(tmp, "bad_hub.json")
            bad_reg.write_text("{broken")
            self.assertEqual(hub.discover(registry_path=str(bad_reg)), [])

            # CLI --json via LAB_HUB_FILE
            env = dict(os.environ, LAB_HUB_FILE=str(reg))
            r = subprocess.run(
                [sys.executable, os.path.join(APP, "lab.py"), "hub", "--json"],
                capture_output=True,
                text=True,
                check=True,
                env=env,
            )
            data = json.loads(r.stdout)
            self.assertEqual([d["name"] for d in data], ["One", "Two"])
            self.assertEqual([d["port"] for d in data], [8201, 8202])

            # CLI explicit args + --html
            html_out = Path(tmp, "overview.html")
            r2 = subprocess.run(
                [sys.executable, os.path.join(APP, "lab.py"), "hub", p1, p2, "--html", str(html_out)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("Wrote hub overview", r2.stdout)
            html_text = html_out.read_text(encoding="utf-8")
            self.assertIn("One", html_text)
            self.assertIn("Two", html_text)
            self.assertIn("Research Lab Hub", html_text)


if __name__ == "__main__":
    unittest.main()
