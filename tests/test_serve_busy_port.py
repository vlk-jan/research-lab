"""lab.py serve: a start that cannot have its port leaves the project as it found it."""
import hashlib, json, os, signal, socket, subprocess, sys, tempfile, time, unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def files(root):
    out = {}
    for d, dirs, names in os.walk(root):
        out[d] = None
        for n in names:
            p = os.path.join(d, n)
            with open(p, "rb") as f:
                out[p] = hashlib.sha256(f.read()).hexdigest()
    return out


class BusyPort(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "project")
        os.makedirs(self.root)
        # no real claude on PATH, and the guard's copy kept outside the owner's own state folder
        self.env = dict(os.environ, PATH="/usr/bin:/bin", XDG_STATE_HOME=os.path.join(self.tmp.name, "xdg"), HOME=os.path.join(self.tmp.name, "home"))
        self.env.pop("LAB_DIR", None); self.env.pop("RESEARCH_LAB_HOME", None)
        subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", self.root, "--name", "Test"], check=True, capture_output=True, env=self.env)
        self.lab = os.path.join(self.root, "lab")
        self.home = os.path.join(self.lab, "state", "lab_home")
        for path, text in ((self.home, "/another/copy\n"), (os.path.join(self.lab, "state", "guard_run.py"), "# an older Lab's hook\n")):
            with open(path, "w", encoding="utf-8") as f:   # as if another copy of the app were running
                f.write(text)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]

    def tearDown(self):
        self.sock.close()
        self.tmp.cleanup()

    def serve(self, port):
        return subprocess.Popen([sys.executable, os.path.join(APP, "lab.py"), "serve", self.lab, "--port", str(port)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env)

    def test_busy_port_changes_nothing(self):
        before = files(self.root)
        p = self.serve(self.port)
        out, err = p.communicate(timeout=60)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(f"could not start on port {self.port}", err)
        self.assertIn("Is another one running?", err)
        after = files(self.root)
        self.assertEqual(sorted(p for p in set(before) | set(after) if before.get(p, 0) != after.get(p, 0)), [])

    def test_a_log_gets_no_address_of_the_owner(self):
        self.sock.close()
        log = os.path.join(self.tmp.name, "serve.log")
        with open(log, "w") as f:
            p = subprocess.Popen([sys.executable, os.path.join(APP, "lab.py"), "serve", self.lab, "--port", str(self.port)], stdout=f, stderr=f, env=self.env)
        self.addCleanup(p.wait); self.addCleanup(p.kill)

        def wait(n):
            for _ in range(600):
                with open(log) as f:
                    text = f.read()
                if text.count("lab pair") >= n or p.poll() is not None:
                    break
                time.sleep(0.1)
            return text
        self.assertEqual(wait(1).count("lab pair"), 1)
        with open(os.path.join(self.lab, "state", "server.json")) as f:
            self.assertIsNone(json.load(f)["open_signal"])   # lab open then names lab pair and signals nothing
        os.kill(p.pid, signal.SIGUSR1)   # an agent can send the signal itself
        text = wait(2)
        self.assertEqual(text.count("lab pair"), 2)
        self.assertIsNone(p.poll())
        self.assertNotIn("/owner/", text)

    def test_free_port_writes_lab_home(self):
        self.sock.close()   # the port is free again
        p = self.serve(self.port)
        try:
            for _ in range(600):
                if os.path.exists(os.path.join(self.lab, "state", "server.json")) or p.poll() is not None:
                    break
                time.sleep(0.1)
            self.assertIsNone(p.poll())
        finally:
            p.terminate()
            try:
                p.communicate(timeout=60)
            except subprocess.TimeoutExpired:   # the server did not stop: it is not left running, and the test fails
                p.kill(); p.communicate()
                raise
        with open(self.home, encoding="utf-8") as f:
            self.assertEqual(f.read(), APP + "\n")


if __name__ == "__main__":
    unittest.main()
