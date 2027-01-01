"""Tests of app/guard.py: harmless lines that only look like writes pass, while paired harmful forms stay refused (RF-80).

    python3 -m unittest discover -s tests -p 'test_guard_harmless.py'
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.TemporaryDirectory(prefix="lab-test-guard-harmless-")
os.environ.setdefault("XDG_STATE_HOME", os.path.join(TMP.name, "state"))
PROG = os.path.join(TMP.name, "research-lab")
ROOT = os.path.join(TMP.name, "proj")
GUARD = os.path.join(TMP.name, "run", "guard_run.py")
NOTES = os.path.join(TMP.name, "notes", "notes.jsonl")
HOME = os.path.join(TMP.name, "home")
os.makedirs(os.path.dirname(GUARD))
os.makedirs(os.path.dirname(NOTES))
os.makedirs(HOME)
shutil.copy(os.path.join(APP, "app", "guard.py"), GUARD)


def put(path, text="x\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


put(os.path.join(PROG, "app", "guard.py"))
put(os.path.join(ROOT, "lab", "lab.json"), '{"project": "demo"}\n')
put(os.path.join(ROOT, "lab", "cast.json"), '{"cast": []}\n')
put(os.path.join(ROOT, "lab", "lab"), "#!/bin/sh\n")
put(os.path.join(ROOT, "lab", "tools", "work.py"), "pass\n")
put(os.path.join(ROOT, "lab", "state", "scratch", "keep"), "ok\n")
put(os.path.join(ROOT, ".git", "hooks", "sample"), "#!/bin/sh\n")
put(os.path.join(ROOT, "src", "a.py"), "x = 1\n")
put(os.path.join(ROOT, "p.patch"), "")
put(os.path.join(ROOT, "in.json"), '{"a": 1}\n')
put(os.path.join(ROOT, "script.awk"), '{print > "lab/lab.json"}\n')


def run_guard(cmd, profile="open", root=ROOT, **extra):
    payload = dict({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": root}, **extra)
    env = {k: v for k, v in os.environ.items() if k != "XDG_CONFIG_HOME"}
    proc = subprocess.run([sys.executable, GUARD, root, "lab", NOTES, profile, PROG],
                          input=json.dumps(payload), text=True, capture_output=True, env=dict(env, HOME=HOME))
    return proc.returncode, proc.stderr


class GuardHarmless(unittest.TestCase):
    def passes(self, cmd, profile="open", **extra):
        code, err = run_guard(cmd, profile, **extra)
        self.assertEqual(code, 0, (cmd, profile, extra, err))

    def refused(self, cmd, profile="open", **extra):
        code, err = run_guard(cmd, profile, **extra)
        self.assertEqual(code, 2, (cmd, profile, extra, err))
        return err

    def test_dot_git_in_exclude_options(self):
        for cmd in (
            "rsync -a --exclude=.git src/ dst/",
            "rsync -a --exclude .git src/ dst/",
            "rsync -av --exclude=.git/ src/ dst/",
            "grep -rn --exclude-dir=.git foo .",
            "grep -rn --exclude-dir=.git foo . > out.txt",
            "grep -rn --exclude-dir .git foo . > out.txt",
            "rg --exclude=.git foo . > out.txt",
            "rg --exclude .git foo . > out.txt",
            "tar --exclude=.git -cf out.tar src/",
            "tar --exclude .git -cf out.tar src/",
            "tar -czf out.tgz --exclude=.git src/",
            "tar czf out.tgz --exclude=.git src/",
            "tar --exclude='*/.git/*' -cf out.tar src/",
        ):
            with self.subTest(passing=cmd):
                self.passes(cmd)

        for cmd in (
            "cp -x a .git/hooks/",
            "cp --exclude=.git a .git/hooks/",
            "find .git -delete",
            "find .git -exec rm {} +",
            "find .git -fprint /tmp/x",
            "cd .git && echo x > hooks/pre-commit",
            "rsync -a --exclude=.git src/ .git/",
            "rsync -a --exclude=.git .git/ dst/",
            "rsync -a --exclude=.git src/ dst/ > .git/hooks/x",
            "tar -cf --exclude .git src/",
            "tar cf --exclude .git src/",
            "rsync -a -- --exclude .git dst/",
            "./rsync -a --exclude=.git src/ dst/",
            "rsync() { cp a .git/hooks/x; }; rsync -a --exclude=.git src/ dst/",
            "rsync -a --exclude=.git src/ dst/ && cd .git && echo x > hooks/a",
        ):
            with self.subTest(refused=cmd):
                self.refused(cmd)

    def test_safe_reading_tools_on_guarded_files(self):
        for cmd in (
            "jq . lab/lab.json",
            "jq -r '.project' lab/lab.json",
            "sha256sum lab/lab.json",
            "shasum -a 256 lab/lab.json",
            "md5sum lab/lab.json",
            "tr -d '\\n' < lab/lab.json",
            "tr a b lab/lab.json",
            "column -t lab/lab.json",
            "python3 -m json.tool lab/lab.json",
            "python3 -m json.tool --sort-keys --indent 2 lab/lab.json",
            "python3 -B -m json.tool lab/lab.json",
            "awk '{print}' lab/lab.json",
            "awk -F: '{print $1}' lab/lab.json",
            "awk -v k=1 '/project/ {print $1}' lab/lab.json",
            "gawk '{print $1}' lab/lab.json",
        ):
            with self.subTest(passing=cmd):
                self.passes(cmd)

        for cmd in (
            "awk -i inplace '{print}' lab/lab.json",
            "gawk -i inplace '{print}' lab/lab.json",
            "awk -f script.awk lab/lab.json",
            "awk -l filefuncs '{print}' lab/lab.json",
            "awk '@load \"filefuncs\"' lab/lab.json",
            "awk 'BEGIN{system(\"echo x > lab/lab.json\")}'",
            "awk 'BEGIN{system(\"rm lab/lab.json\")}' lab/lab.json",
            "awk 'BEGIN{getline < \"lab/lab.json\"}' lab/lab.json",
            "awk '{print > \"lab/lab.json\"}' in.json",
            "awk '{print | \"sh\"}' lab/lab.json",
            "jq . in.json > lab/lab.json",
            "jq . lab/lab.json > lab/lab.json",
            "sha256sum in.json > lab/lab.json",
            "python3 -m json.tool in.json lab/lab.json",
            "python3 -m json.tool lab/lab.json > lab/lab.json",
            "alias jq=tee; jq lab/lab.json",
            "awk() { tee \"$1\"; }; awk '{print}' lab/lab.json",
        ):
            with self.subTest(refused=cmd):
                self.refused(cmd)

    def test_reviewer_helper_read_only_commands(self):
        rev = dict(agent_id="a1", agent_type="review-speed")
        for cmd in (
            "git apply --check p.patch",
            "git apply --stat p.patch",
            "git apply --stat --check p.patch",
            "git worktree list",
            "git worktree list --porcelain",
            "mktemp",
            "mktemp -d",
            "mktemp -d -t rev",
            "mktemp -p /tmp",
            "mktemp -p lab/state/scratch",
        ):
            with self.subTest(passing=cmd):
                self.passes(cmd, "archmage", **rev)

        for cmd in (
            "git apply p.patch",
            "git apply --stat --apply p.patch",
            "git apply --check --build-fake-ancestor=src/a.py p.patch",
            "git worktree add ../wt",
            "git worktree remove ../wt",
            "mktemp -p .",
            "mktemp src/tmp.XXXXXX",
            "sed -i s/a/b/ src/a.py",
            "sort -o src/a.py src/a.py",
            "rg --pre ./evil.sh foo src/",
        ):
            with self.subTest(refused=cmd):
                self.refused(cmd, "archmage", **rev)

    def test_python_heredoc_dot_literals(self):
        for body in (
            'open("out.txt", "w").write(".".join(["a", "b"]))',
            'open("out.txt", "w").write(str("a.b".split(".")))',
            'open("out.txt", "w").write("a.b".replace(".", "_"))',
            'open("out.txt", "w").write(".a.".strip("."))',
            'open("out.txt", "w").write(".a.".lstrip(".").rstrip("."))',
            'open("out.txt", "w").write(str("a.b.c".rsplit(".", 1)))',
        ):
            for cmd in (
                f"python3 - <<'EOF'\n{body}\nEOF",
                f"python3 - <<'EOF'\n{body}\nEOF\npython3 lab/tools/work.py list",
                f"cd \"$X\"\npython3 - <<'EOF'\n{body}\nEOF",
            ):
                with self.subTest(passing=cmd):
                    self.passes(cmd)

        for body in (
            'import shutil\nshutil.rmtree(".")',
            'import shutil\nshutil.rmtree("./")',
            'import shutil\nshutil.move(".", "dst")',
            'import os\nos.rename(".", "dst")',
            'from pathlib import Path\nPath(".").rename("dst")',
            'import os\nfor r, ds, fs in os.walk("."):\n    for f in fs:\n        open(os.path.join(r, f), "w").write("x")',
            'import os\nfor r, _, fs in os.walk("."):\n    for f in fs:\n        open(os.path.join(r, f), "w").write("x")',
        ):
            for cmd in (
                f"python3 - <<'EOF'\n{body}\nEOF",
                f"cd \"$X\"\npython3 - <<'EOF'\n{body}\nEOF",
            ):
                with self.subTest(refused=cmd):
                    self.refused(cmd)

        # Read-only os.walk('.') still passes.
        self.passes("python3 - <<'EOF'\nimport os\nfor r, ds, fs in os.walk('.'):\n    print(r, fs)\nEOF")

    def test_unpack_or_copy_into_root_refusal_message(self):
        for cmd in (
            "tar xf x.tar",
            "tar xf x.tar -C .",
            "unzip x.zip",
            "unzip x.zip -d .",
            "cp -r src .",
            "rsync -a src/ .",
        ):
            with self.subTest(refused=cmd):
                err = self.refused(cmd)
                self.assertIn("unpack into a subfolder", err)

        for cmd in (
            "tar xf x.tar -C out",
            "unzip x.zip -d out",
            "cp -r src out",
            "rsync -a src/ out/",
        ):
            with self.subTest(passing=cmd):
                self.passes(cmd)

    def test_python_heredoc_git_prose_and_subprocess_import(self):
        for body in (
            'msg = "tools: git,"\nprint(msg)',
            'pair = ("see git", "other")\nprint(pair)',
            'items = ["use git", "next"]\nprint(items)',
            'msg = "use git, commit later"\nprint(msg)',
            'msg = "git, branch, push"\nprint(msg)',
            'print("mentions git", "ok")',
            'import subprocess\nmsg = "commit"\nprint("$x", msg)',
            'import subprocess\nfrom subprocess import PIPE, CalledProcessError\nmsg = "branch and merge"\nprint("$x", msg)',
            'import subprocess\nlabel = ("see git", "other")\nprint(label)',
            'import subprocess\nmsg = "git, branch, push"\nprint(msg)',
            'import subprocess\nsubprocess.run(["git", "status"])',
        ):
            cmd = f"python3 - <<'EOF'\n{body}\nEOF"
            with self.subTest(passing=cmd):
                self.passes(cmd)

        for body in (
            'import subprocess\nsubprocess.run(["git", "push"])',
            'import subprocess\nsubprocess.run("git commit -m x", shell=True)',
            'import subprocess\nsubprocess.check_call(["git", "reset", "--hard"])',
            'import subprocess\ng = "git"\nsubprocess.run([g, "push"])',
            'import subprocess\nsubprocess.run("$G commit", shell=True)',
            'import subprocess as sp\nsp.run(["git", "push"])',
            'from subprocess import run\nrun(["git", "push"])',
            'import subprocess\nsubprocess.run(["git", "zap"])',
        ):
            cmd = f"python3 - <<'EOF'\n{body}\nEOF"
            with self.subTest(refused=cmd):
                self.refused(cmd)

    def test_git_branch_tag_stderr_redirect_and_lfs_install(self):
        for cmd in (
            "git branch 2>/dev/null",
            "git branch -a 2>/dev/null",
            "git branch --show-current 2>/dev/null",
            "git branch 2>&1",
            "git branch 1>/dev/null 2>/dev/null",
            "git tag 2>/dev/null",
            "git tag -l 2>/dev/null",
            "git tag 2>&1",
            "git lfs ls-files",
            "git lfs status",
            "git lfs version",
        ):
            with self.subTest(passing=cmd):
                self.passes(cmd)

        for cmd in (
            "git branch -D main 2>/dev/null",
            "git branch newbranch 2>/dev/null",
            "git branch 2",
            "git branch 2 >/dev/null",
            "git branch '2'>/dev/null",
            "git branch 2 2>/dev/null",
            "git tag v1 2>/dev/null",
            "git tag -d v1 2>/dev/null",
            "git tag 2",
            "git lfs install",
            "git lfs install --local",
            "git lfs install 2>/dev/null",
        ):
            with self.subTest(refused=cmd):
                self.refused(cmd)
        # git lfs install stays refused in every profile.
        for profile in ("open", "archmage", "librarian", "arithmancer", "duelist", "steward"):
            with self.subTest(profile=profile):
                self.refused("git lfs install", profile)

    def test_inline_literal_for_loop_over_hosts(self):
        for cmd in (
            "for h in host1 host2; do ssh $h nvidia-smi; done",
            'for h in host1 host2; do ssh "$h" nvidia-smi; done',
            "for h in host1 host2; do ssh ${h} nvidia-smi; done",
            "for h in gpu-1.lab user@gpu-2; do ssh $h date; done",
            'for h in host1 host2; do echo "=== $h ==="; ssh $h nvidia-smi; done',
            "for h in host1 host2; do ssh -o ConnectTimeout=5 $h nvidia-smi; done",
            "for h in host1 host2; do ssh $h git status; done",
            "for h in host1 host2; do\n  ssh $h nvidia-smi\ndone",
        ):
            with self.subTest(passing=cmd):
                self.passes(cmd)

        for cmd in (
            'H="host git push"; ssh $H',
            'for h in host1 "host2; git push"; do ssh $h date; done',
            "for h in $(cat hosts); do ssh $h date; done",
            "for h in host1 host2; do ssh $h git push; done",
            "for h in host1 -oProxyCommand=id; do ssh $h date; done",
            'for h in host1 host2; do ssh -o ProxyCommand="git push" $h date; done',
            "for h in host1 host2; do h=evil; ssh $h date; done",
            "for h in host1 host2; do read h; ssh $h date; done",
            "for h in git host2; do $h push; done",
            "for h in host1 host2; do echo $h > .git/hooks/pre-commit; done",
            "for h in host1 host2; do echo hi; done; ssh $h git push",
        ):
            with self.subTest(refused=cmd):
                self.refused(cmd)


def tearDownModule():
    TMP.cleanup()


if __name__ == "__main__":
    unittest.main()
