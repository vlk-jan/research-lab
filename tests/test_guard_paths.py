"""Tests of app/guard.py: a write into .git is refused whatever letter case or link names the folder, and an allowed
folder is matched by what the file system says, not by a comparison that ignores case.

    python3 -m unittest discover -s tests -p 'test_guard_paths.py'

guard.py imports no Lab module, so these tests run it directly as a subprocess, as tests/test_guard.py does.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(APP, "app", "guard.py")
TMP = tempfile.TemporaryDirectory(prefix="lab-test-guard-paths-")
ROOT = os.path.join(TMP.name, "proj")

os.makedirs(os.path.join(ROOT, "lab", "pages", "library"))
os.makedirs(os.path.join(ROOT, ".git", "hooks"))
os.makedirs(os.path.join(ROOT, "sub", ".git"))
os.symlink(os.path.join(ROOT, ".git"), os.path.join(ROOT, "lnk"))   # not a name that is also a plain word of a test line
os.makedirs(os.path.join(ROOT, "nest", "a", "b"))
os.symlink("nest/a/b", os.path.join(ROOT, "deep"))
os.symlink(os.path.join(TMP.name, "outside"), os.path.join(ROOT, ".git", "hooks", "post-merge"))
os.symlink("../../../.git/hooks/post-merge", os.path.join(ROOT, "nest", "a", "b", "hook"))   # read from the link's real folder: ROOT/.git, then out
os.symlink("../../../sub/y", os.path.join(ROOT, "nest", "a", "b", "plain"))
os.symlink(".git/hooks", os.path.join(ROOT, "hk"))
os.symlink("../../../hk/../hooks/post-merge", os.path.join(ROOT, "nest", "a", "b", "via"))   # the .. after hk leaves the folder hk leads to: ROOT/.git
with open(os.path.join(ROOT, "lab", "lab.json"), "w", encoding="utf-8") as f:
    f.write("{}")
with open(os.path.join(ROOT, "lab", "cast.json"), "w", encoding="utf-8") as f:
    f.write('{"cast": []}')
with open(os.path.join(ROOT, "sub", "y"), "w", encoding="utf-8") as f:   # a file that is there, so that a word naming it is read as a script
    f.write("x\n")
with open(os.path.join(ROOT, "sub", "c.sh"), "w", encoding="utf-8") as f:
    f.write("git commit -m x\n")


HOME = os.path.join(TMP.name, "home")   # the guard's home, so that no real configuration is named
os.makedirs(os.path.join(HOME, ".config", "git"))
os.symlink(os.path.join(ROOT, ".git"), os.path.join(HOME, "lnk"))


def run_guard(tool, inp, profile="open"):
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": inp, "cwd": ROOT}
    env = {k: v for k, v in os.environ.items() if k != "XDG_CONFIG_HOME"}
    proc = subprocess.run([sys.executable, GUARD, ROOT, "lab", os.path.join(TMP.name, "notes", "notes.jsonl"), profile],
                          input=json.dumps(payload), text=True, capture_output=True, env=dict(env, HOME=HOME))
    return proc.returncode, proc.stderr


def guard_seconds():
    """The processor time of the guard's runs that have ended: what a speed test measures, since the wall clock also counts whatever else the machine is doing."""
    t = os.times()
    return t.children_user + t.children_system


class GuardPaths(unittest.TestCase):
    def refused(self, tool, inp, profile="open"):
        code, err = run_guard(tool, inp, profile)
        self.assertEqual(code, 2, (tool, inp))
        return err

    def test_dot_git_in_another_case_is_refused(self):
        for path in (".GIT/hooks/pre-commit", ".Git/config"):
            self.assertIn(".git folder", self.refused("Write", {"file_path": path, "content": "x"}))

    def test_notebook_path_is_read_beside_file_path(self):
        self.refused("NotebookEdit", {"notebook_path": ".git/hooks/n.ipynb", "new_source": "x"})
        self.refused("NotebookEdit", {"file_path": "notes.ipynb", "notebook_path": ".git/hooks/n.ipynb", "new_source": "x"})

    def test_link_to_dot_git_is_refused(self):
        self.refused("Write", {"file_path": "lnk/hooks/y", "content": "x"})
        self.refused("Write", {"file_path": "deep/hook", "content": "x"})
        self.refused("Write", {"file_path": "deep/via", "content": "x"})
        for line in ("echo x > deep/hook", "echo x > deep/via"):
            self.refused("Bash", {"command": line})
        self.assertEqual(run_guard("Write", {"file_path": "deep/plain", "content": "x"})[0], 0)

    def test_shell_write_into_dot_git_in_another_case_is_refused(self):
        self.refused("Bash", {"command": "echo x > .GIT/hooks/pre-commit"})

    def test_allowed_folder_in_another_case_follows_the_volume(self):
        lib, other = os.path.join(ROOT, "lab", "pages", "library"), os.path.join(ROOT, "lab", "pages", "LIBRARY")
        same = os.path.exists(other) and os.path.samefile(lib, other)   # true only on a volume that ignores letter case
        code, _ = run_guard("Write", {"file_path": os.path.join(other, "note.md"), "content": "x"}, "librarian")
        self.assertEqual(code, 0 if same else 2)
        code, _ = run_guard("Write", {"file_path": os.path.join(lib, "note.md"), "content": "x"}, "librarian")
        self.assertEqual(code, 0)

    def test_nested_dot_git_is_refused(self):
        self.refused("Write", {"file_path": "sub/.git/config", "content": "x"})

    def test_advisor_reads_notebook_path_beside_file_path(self):
        decoy = os.path.join(ROOT, "lab", "pages", "library", "decoy.md")
        for profile in ("librarian", "librarian-check", "arithmancer", "arithmancer-check", "duelist-check"):
            self.refused("NotebookEdit", {"file_path": decoy, "notebook_path": os.path.join(TMP.name, "target.ipynb"), "new_source": "x"}, profile)
        self.assertEqual(run_guard("Write", {"file_path": decoy, "content": "x"}, "librarian")[0], 0)

    def test_owners_git_configuration_is_refused(self):
        for path in (os.path.join(HOME, ".gitconfig"), os.path.join(HOME, ".config", "git", "config")):
            self.assertIn("git configuration", self.refused("Edit", {"file_path": path, "old_string": "a", "new_string": "b"}))
            self.refused("Write", {"file_path": path.upper() if os.path.exists(HOME.upper()) else path, "content": "x"})

    def test_a_path_is_read_as_the_editing_tool_reads_it(self):   # without the blanks around it, and with ~ as the home
        for path in ("~/.gitconfig", " ~/.gitconfig", "~/.config/git/config", "\t~/.config/git/config ", " .git/hooks/pre-commit", "\n.git/config", "\ufeff.git/config", "\u00a0.git/config"):
            self.assertIn("git", self.refused("Write", {"file_path": path, "content": "x"}))
            self.refused("NotebookEdit", {"file_path": "a.ipynb", "notebook_path": path, "new_source": "x"})

    def test_git_c_key_that_runs_a_program_is_refused(self):
        for cmd in ("git -c core.hooksPath=/tmp/h status", "git -c CORE.HOOKSPATH=/tmp/h status", "git -ccore.pager=sh status", "git --config-env=core.sshCommand=X fetch",
                    "git -c filter.lfs.smudge=x status", "git -c credential.helper=x fetch", "git -c diff.external=x diff", "git -c Alias.st=status st",
                    "git -c include.path=/x status", "git -c includeIf.onbranch:x.path=/x status", "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor GIT_CONFIG_VALUE_0=x git status"):
            self.refused("Bash", {"command": cmd})
        for cmd in ("git -c diff.foo.textconv=x diff", "git -c init.templateDir=/x init", "git -c pager.status=/x -p status", "git -c gpg.program=/x log --show-signature",
                    "git fetch --upload-pack=/x origin", "git clone --upload-pack /x a b", "git clone -u/x a b", "git ls-remote --upload-pack=/x origin"):
            self.refused("Bash", {"command": cmd})
        for cmd in ("git -c color.ui=never status", "git -c color.ui=false log", "git -c core.quotePath=off -c user.name=x log"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)

    def test_git_configuration_set_by_env_or_export_is_refused(self):
        for cmd in ("env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=include.path GIT_CONFIG_VALUE_0=/tmp/x git log", "export GIT_CONFIG_GLOBAL=/tmp/c; git status",
                    "command export GIT_PAGER=sh; git log", "declare -x GIT_SSH_COMMAND=x", "typeset -x git_editor=x", "sudo GIT_ASKPASS=/tmp/a git fetch",
                    "nice env -i GIT_EXTERNAL_DIFF=/tmp/d git diff", "readonly GIT_CONFIG_SYSTEM=/tmp/c", "f() { local GIT_CONFIG_NOSYSTEM=1; git status; }",
                    "export GIT_AUTHOR_NAME=x; git log", "HOME=/tmp/h git status", "XDG_CONFIG_HOME=/x git status", "GIT_EXEC_PATH=/x git status",
                    "GIT_TEMPLATE_DIR=/x git init", "PAGER=/x git -p status", "env HOME=/x git status", "export HOME=/x; git status", "timeout 5 env EDITOR=x git log"):
            self.assertIn("through the environment", self.refused("Bash", {"command": cmd}), cmd)
        for cmd in ("env LC_ALL=C git status", "export FOO=1; git status", "echo GIT_PAGER=less", "HOME=/tmp/h ls", "LC_ALL=C sort file", "timeout 5 ls"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)

    def test_git_pager_and_switches_must_be_literals(self):
        for cmd in ("GIT_PAGER= git log", "env PAGER='cat' git -p status", "export GIT_PAGER=cat; git diff",
                    "GIT_TERMINAL_PROMPT=0 GIT_LFS_SKIP_SMUDGE=1 GIT_OPTIONAL_LOCKS=false git status"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)
        for cmd in ("GIT_PAGER='cat;x' git log", "env PAGER=$P git -p status", "P=cat; GIT_PAGER=$P git log",
                    "GIT_PAGER+=cat git log", "export GIT_PAGER+=cat; git log", "export PAGER=cat; PAGER[0]=evil; git log", "env GIT_PAGER='cat\nx' git log", "busybox env GIT_PAGER=sh git log",
                    "env GIT_OPTIONAL_LOCKS=$P git status", "GIT_LFS_SKIP_SMUDGE=x git status", "GIT_TERMINAL_PROMPT=1 GIT_SSH=x git fetch",
                    "GIT_PAGER=cat git push", "GIT_PAGER=cat git -c core.pager=sh log", "env GIT_PAGER=cat GIT_PAGER=sh git log"):
            self.refused("Bash", {"command": cmd})

    def test_git_pager_cannot_hide_a_character_in_a_tokenizer_marker(self):
        for cmd in (r"GIT_PAGER=$'cat\001' git log", r"env PAGER=$'cat\x01' git log", r"export GIT_PAGER=$'cat\cA'; git log",
                    r"GIT_PAGER=$'cat\000x' git log", "GIT_PAGER=cat\x01 git log", "env PAGER=cat\x02 git log",
                    r"bash -c $'GIT_PAGER=cat\002 git log'", "env GIT_OPTIONAL_LOCKS=1\x01 git status"):
            self.refused("Bash", {"command": cmd})

    def test_program_name_in_any_case_is_read(self):
        for cmd in ("GIT commit --allow-empty -m x", "/usr/bin/GIT add .", "BASH -c 'git commit -m x'", "PYTHON3 -c 'import os; os.system(\"git commit -m x\")'", "ENV git commit -m x"):
            self.refused("Bash", {"command": cmd})

    def test_git_reached_through_xargs_find_or_a_pipe_is_refused(self):
        for cmd in ("echo commit --allow-empty -m x | xargs git", "echo commit -m x | xargs -0 -n1 git", "find . -maxdepth 0 -exec git commit --allow-empty -m x \\;",
                    "find . -exec true \\; -exec git commit -m x \\;", "find . -execdir git add . +", "echo 'git commit -m x' | bash",
                    "printf 'import os\\nos.system(\"git commit -m x\")' | python3", "echo \"$(echo ')' ; git commit --allow-empty -m x)\"",
                    "python3 -c 'import subprocess; subprocess.run([\"git\", \"--no-pager\", \"commit\", \"-m\", \"x\"])'",
                    "python3 <<EOT\nimport subprocess; subprocess.run(['git', '-C', 'd', '-c', 'k=v', '--git-dir=x', 'commit'])\nEOT",
                    "echo commit | parallel git", "echo commit | parallel -j1 git", "cat <(git commit -m x)",
                    "echo 'git -c core.fsmonitor=/tmp/x status' | sh", "echo 'HOME=/tmp/h git status' | sh", "echo 'GIT_CONFIG_GLOBAL=/tmp/c git log' | bash",
                    "echo \"$(echo ')'; git -c core.fsmonitor=/tmp/x status)\"", "echo \"$(echo ')'; HOME=/tmp/h git log)\"",
                    "python3 -c 'import os; os.system(\"git -c core.fsmonitor=/tmp/x status\")'",
                    "echo 'git commit -m x' | python3 - sub/y", "echo 'git commit -m x' | bash -s sub/y", "echo 'git commit -m x' | bash - sub/y",
                    "echo 'git commit -m x' | bash -es sub/y", "bash - sub/c.sh", "bash -s sub/y < sub/c.sh",
                    "bash -s sub/c.sh <> sub/c.sh", "bash -s <> sub/c.sh", "bash -s 0<>sub/c.sh",
                    "cat < <(./sub/c.sh)", "uniq < <(./sub/c.sh)", "sort sub/y > >(./sub/c.sh)", "cat <(./sub/c.sh)", "cat $(./sub/c.sh) sub/y", "cat `./sub/c.sh` sub/y"):   # the words after a dash or -s are the code's arguments, and a shell's lone dash still runs its script
            self.refused("Bash", {"command": cmd})
        for cmd in ("git status", "git log --oneline", "git diff", "find . -name '*.py'", "xargs grep -l x", "echo \"$(date)\"",
                    "echo text | python3 -c 'import sys; print(sys.stdin.read())'", "echo 'print(1)' | python3",
                    "git diff $(git merge-base HEAD main)", "git log $(git merge-base HEAD main)..HEAD", "git diff \"$(git merge-base main HEAD)\""):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)

    def test_shell_write_into_dot_git_by_any_path_is_refused(self):
        for cmd in ("ln -s .git g && echo evil > g/hooks/pre-commit", "cd .git && echo evil > hooks/pre-commit", "echo evil > .git//hooks/pre-commit",
                    "pushd sub/.git; cp /tmp/x config", "cp -s .git g", "ln -s \"$PWD/.GIT\" g", "echo x > .git",
                    # a quoted pattern that a program or a shell expands later, a wildcard left bare, a value put in without its quotes
                    "find . -name '.g*' -exec cp /tmp/x {}/hooks/pre-commit \\;", "find . -name '.g*' -exec sh -c 'echo x > \"$1\"/hooks/x' _ {} \\;",
                    "echo '.g*' | xargs -I{} sh -c 'echo x > {}/hooks/x'", "echo x > $(echo '.g*')/hooks/x", "echo x > .g*/hooks/pre-commit", "cp y .gi?/config",
                    "echo x > .[g]it/hooks/x", "p='.g*'; echo x > $p/hooks/x", "echo x > '.git'/hooks/x", "echo x > .'g'it/hooks/x", "sed -i s/a/b/ .*/config",
                    "cp y .*/hooks/pre-commit", "grep x '.*' > .*/hooks/x", "sed 's/x/.g*/' a | xargs -I{} sh -c 'echo x > {}/hooks/x'",
                    "cat a > $(sed -n 's/^/.g*/p' n)/hooks/x", "rg -o -r '.g*' x a | while read p; do echo x > $p/hooks/x; done",
                    "sed 's/.*/cp a .g*\\/hooks/' a > >(sh)", "grep -h '.g*' a > >(xargs -I{} cp /tmp/x {}/hooks/pre-commit)", "grep -h '.g*' a >& >(sh)", "grep -h '.g*' a 2>>(sh)",
                    # a sed script whose address has another delimiter, a y command, a label or a second line: its e command is still read
                    "sed '\\#x/#!e cp y ./.g*/hooks/a' y > out", "sed '\\%x/%e cp y ./.g*/hooks/a' y", "sed 'y/a/b/;/x/e cp y ./.g*/hooks/a;/' y",
                    "sed ':x/;e cp y ./.g*/hooks/a;/' y", "sed '#x/\ne cp y ./.g*/hooks/a /' y",
                    "ln -s '.g'it g", "ln -s .[g]it g", "find .git -delete", "find .git -exec cp /tmp/x {} \\;", "find .git -fprint /tmp/x", "printf x >> .git/config",
                    "echo x > lnk/hooks/y", "tee lnk/hooks/pre-commit", "cp /tmp/x lnk/config", "printf x >>lnk/config", "cd lnk && echo evil > hooks/pre-commit", "echo x > ~/lnk/config"):   # lnk is a link to .git that is already there
            self.assertIn(".git folder", self.refused("Bash", {"command": cmd}), cmd)
        for cmd in ("cat .git/config", "ls .git", "cd .git && ls", "cp .gitignore /tmp/x", "ln -s src dst", "rm -rf .venv", "cp .env.example /tmp/x",
                    "find . -path ./.git -prune -o -name '*.py' -print", "find . -not -path '*/.git/*' -name '*.py'", "tree -I .git",
                    "echo \"$(git rev-parse --show-toplevel)/.git\"", "cat lnk/config", "ls lnk/hooks", "echo x > sub/y", "cp /tmp/x lab/y",
                    "sed 's/SPEC=.*//' a > b", "diff <(sed 's/ | SPEC=.*//' a) b", "grep -o '.*' a > b", "rg -o '.*x' a > b", "sed -n '\\#a/.*#p' a > b", "sed 's#a/.*#b#g' a > b"):   # a wildcard in quotes is a plain character to grep, rg and a sed that only reads
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)

    def test_git_lets_a_reading_verb_through_only_in_its_reading_forms(self):   # no object, no moved branch or tag, nothing written into .git
        for cmd in ("git hash-object -w evil.txt", "b=$(git hash-object -w evil.txt)", "printf x | git mktree", "git write-tree", "git maintenance start",
                    "git fetch --update-head-ok . \"$c:refs/heads/main\"", "git fetch . abc:refs/heads/main", "git fetch -f origin", "git fetch --refmap= origin",
                    "git fetch -u . x", "git fetch origin --prune-tags", "git fetch origin tag v1", "git init --template=tpl", "git init", "git init sub2 --separate-git-dir=/tmp/x",
                    "git remote set-url origin /tmp/evil", "git remote add evil /tmp/evil", "git remote update", "git branch foo", "git branch -m a b", "git tag v1",
                    "git tag -a v1 -m x", "git stash", "git stash push", "git stash pop", "git worktree add ../x", "git notes --ref list add -m x", "git sparse-checkout set a",
                    "git bisect start", "git lfs install", "git submodule init", "git bundle unbundle x.bundle", "git grep -O'sh -c x' foo", "git fsck --lost-found",
                    "git log --output=.git/config", "git diff --output=lnk/config", "git format-patch -o .git/hooks HEAD~1", "git archive -o .git/x HEAD",
                    "git bundle create .git/x HEAD", "git clone src .git/x", "git clone --template=tpl src dst",
                    "git init --templ tpl", "git notes --re list add -m x HEAD", "git branch --set-upstream-t=origin/evil", "git fsck --lost", "git fetch --upload-pac='sh -c x' .",
                    "git fetch --prune-t", "git fetch --prune-", "git fetch --prune-tag", "git fetch -P", "git fetch -pP", "git fetch --prune origin '+refs/tags/*:refs/tags/*'",
                    "git fetch --prune origin a:b", "git fetch --prune --force",
                    "echo '+HEAD:refs/heads/evil' | git fetch --prune --stdin .", "echo '+HEAD:refs/heads/evil' | git fetch --stdin .",
                    "git fetch . --stdin < refs.txt", "git fetch --stdi origin <<< 'a:b'", "git fetch -p --std=x .",
                    "git branch --sort -D topic", "git branch --sort x -D topic", "git branch --merged -d x", "git tag --sort -d v1", "git branch --format -m new",
                    "git branch --sort -committerdate -D topic", "git branch --sort -committerdate topic", "git tag --sort -taggerdate v1",   # a sort key hides neither a write option nor a name
                    "git branch --sort --sort -D --sort --sort topic", "git branch --so --sort -D --so --sort topic", "git branch --sort --sort -utopic",   # the first --sort takes the second as its key
                    "git tag --cleanup --sort -d --cleanup --sort v1", "git branch --sort --sort -authordate",
                    # -authordate is a key only right after the verb and --sort: elsewhere it is -a -u thordate, which sets an upstream
                    "git branch -authordate", "git branch --format --sort -authordate", "git tag --points-at --sort -authordate", "git branch -- --sort -authordate", "git branch --sort=x -authordate",
                    "git branch --sort -authordate -authordate", "git branch --sort -authordate topic", "git branch --sort -authordate -D topic", "git branch --list --sort -authordate", "git branch --sort -authordates",
                    "echo topic | xargs git branch --sort -authordate", "bash -c 'git branch --merged --sort -authordate'",
                    # nor what xargs adds from its input, or a line that goes on after a backslash
                    "echo '-D topic' | xargs git branch --sort -committerdate", "echo v2 | xargs git tag --sort -taggerdate", "echo '-D topic' | xargs git branch", "echo topic | xargs -n 1 git -P branch",
                    "cat <<E | xargs git branch --sort -committerdate\n-D topic\nE", "echo v2 | parallel git tag --sort -taggerdate", "echo '-D topic' | xargs timeout 5 git branch --sort -refname",
                    "git branch --sort -committerdate \\\n -D topic", "git branch --sort -committerdate \\\n topic", "git branch \\\n -D topic", "gi\\\nt push", "git \"pu\\\nsh\"",
                    # which it does not in a comment, in single quotes or after an escaped backslash
                    "echo x # y \\\ngit push", "echo \\\\\ngit push", "echo 'a\\\nb'\ngit push", "echo `# x \\\ngit push`"):
            self.refused("Bash", {"command": cmd})
        for cmd in ("git fetch", "git fetch origin", "git fetch origin main", "git remote", "git remote -v", "git remote show origin", "git remote get-url origin",
                    "git branch", "git branch -a", "git branch --list 'f*'", "git branch --contains HEAD", "git tag", "git tag -l 'v*'", "git stash list", "git stash show -p",
                    "git worktree list", "git config --get user.name", "git hash-object x.txt", "git log --output=out.txt", "git format-patch -o patches HEAD~1",
                    "git init newrepo", "git mv a b", "git rm --cached a", "git restore --staged a", "git bisect log",
                    "git fetch --prune", "git fetch --prune origin main", "git fetch -p origin", "git fetch --prune --tags origin", "echo main | git fetch origin main",
                    "git branch --sort -committerdate", "git branch --list --sort -committerdate", "git branch --sort -creatordate --format '%(refname)'",
                    "git branch --sort -refname", "git tag --sort -taggerdate", "git tag --sort -creatordate -l 'v*'",
                    "git branch --sort -authordate", "git tag --sort -authordate | head -3", "git branch --sort -authordate --format '%(refname)'",
                    "git branch \\\n  --sort -committerdate", "git log --oneline \\\n  -5 | head", "git ls-files | xargs git log --oneline --"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)

    def test_a_long_option_cut_to_its_first_letter_is_read(self):   # git takes any unique start: --t is --template, --f is --force
        for cmd in ("git init --t tpl", "git init --s=x", "git checkout --f", "git restore --staged --w .", "git apply --3 p.patch", "git ls-remote --u=./prog .",
                    "git clone --t tpl src dst", "git fetch --f", "git fetch --u origin main", "git branch --u", "git fsck --l"):
            self.refused("Bash", {"command": cmd})
        for cmd in ("git fetch --all", "git fetch --tags origin", "git apply --check p.patch", "git apply --stat p.patch", "git branch --merged", "git branch --all", "git tag --sort=-creatordate",
                    "git restore --st a", "git rm --cached a", "git checkout --track origin/x", "git log --follow -- a", "git diff --stat", "git grep --or -e a -e b"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)

    def test_lines_that_hid_git_from_the_rules_are_refused(self):
        for name in ("errexit", "ignore", "base.txt"):   # decoys: an option's value must not be taken for a script
            open(os.path.join(ROOT, name), "w").close()
        for cmd in ("HOME=/tmp/evil g''it status", "PAGER=evil g''it -p status", "cp base.txt -tlnk/hooks", "echo evil | dd of=lnk/hooks/pre-commit",
                    "cp base.txt --target-directory=lnk/hooks", "p=.gi; echo evil > ${p}t/hooks/pre-commit", "echo x > ${p:-.gi}t/hooks/pre-commit",
                    "for p in x .gi; do echo > ${p}t/hooks/a; done",
                    "echo 'git config core.hooksPath /tmp/h' | sh", "echo 'git config core.fsmonitor evil' | sh", "echo \"$(echo ')' ; git config core.hooksPath /tmp/h)\"",
                    "echo 'git remote set-url origin /x' | sh", "echo 'comm''it' --allow-empty -m x | xargs git", "echo -c core.fsmonitor=evil status | xargs git",
                    "bash -o errexit -c 'git commit --allow-empty -m x'", "python3 -W ignore -c 'import subprocess; subprocess.run([\"git\",\"commit\",\"--allow-empty\",\"-m\",\"x\"])'",
                    "python3 -c 'import subprocess; subprocess.run([\"git\",\"status\"], env={\"HOME\": \"/tmp/evil\"})'",
                    "python3 -c 'import os, subprocess; os.environ[\"GIT_DIR\"] = \"/x\"; subprocess.run([\"git\",\"status\"])'",
                    "echo 'g''it commit --allow-empty -m x' | sh", "echo 'git remote -v set-url origin /tmp/evil' | sh", "echo 'git init --template=tpl' | sh",
                    "echo 'git hash-object -w evil.txt' | sh", "python3 -c 'import subprocess; subprocess.run([\"git\",\"init\",\"--template=tpl\"])'",
                    "echo commit --allow-empty -m x | xargs env git", "echo -c core.fsmonitor=evil status | xargs timeout 5 git",
                    "p=.gi; echo evil > ${p%x}t/hooks/pre-commit", "a=(.gi); echo evil > ${a[0]}t/hooks/pre-commit", "p=.gi; r=p; echo evil > ${!r}t/hooks/pre-commit",
                    "cp -vtlnk/hooks base.txt", "env -u git -u status git commit --allow-empty -m pwned", "sudo -u git -u status git commit -m x",
                    "env --unset git --unset status git commit -m x", "git -u status commit -m x", "sudo -T git -T diff cp y lab/tools/work.py",
                    "python3 -c 'import os, subprocess; os.environ.setdefault(\"GIT_DIR\", \"/x\"); subprocess.run([\"git\",\"status\"])'"):
            self.refused("Bash", {"command": cmd})
        for cmd in ("git -c color.ui=false log", "git show", "git blame x", "LC_ALL=C sort file", "timeout 5 ls", "python3 x.py", "pytest tests", "python3 -m pytest -q",
                    "out=build; echo x > \"$out/file\"", "for f in a b; do echo $f > out/$f.txt; done", "bash -o errexit script.sh",
                    "python3 -c 'import os, subprocess; subprocess.run([\"git\",\"log\"], cwd=os.environ[\"HOME\"])'"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)

    def test_common_idioms_pass_and_their_attacks_stay_refused(self):
        here = "cat <<EOF > notes.md\nUse git branch names like feature/x, then git commit it.\nEOF"
        for cmd in ("d=$(mktemp -d); python3 x.py > $d/out", "out=$(pwd)/build; cp a $out/", "for f in $(ls); do cp $f $f.bak; done", "d=build; cp a $d/",
                    "tmp=$(mktemp); curl -s https://example.org > $tmp", "for f in a b; do echo ${f%.txt} > out/$f; done", "python3 train.py --out runs/$(date +%s)",
                    "find . | xargs grep -l git", "find . | xargs rg git", "find . | xargs grep -n 'git commit'", "xargs -n 1 grep git", here,
                    "echo \"run git commit later\" >> TODO.md", "printf '%s\\n' 'git push is the owner' > note.txt", "cat <<'EOF' > notes.md\nsee .git/config\nEOF",
                    "git status", "git log --oneline -5", "git show HEAD~1:src/a.py", "git remote -v", "git fetch", "git grep -n foo", "git describe --tags",
                    "git check-ignore -v x", "mkdir -p build && cd build && cmake .. && make -j4", "sed -i 's/a/b/' src/a.py", "rm -rf build", "uv run --no-sync pytest", "make test"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)
        # read supplies an unknown destination, which could be a protected folder.
        self.assertIn("Lab's own code", self.refused("Bash", {"command": "read d; cp a $d/"}))
        for cmd in ("p=.gi; echo evil > ${p}t/hooks/pre-commit", "echo x > $(echo; git commit -m x)", "d=$(git commit -m x); echo $d > out",
                    "echo commit | xargs git", "echo x | xargs env git commit", "echo x | xargs -I{} git commit -m {}", "echo x | xargs -I {} git commit -m {}",
                    "echo x | xargs -n 1 git commit", "echo x | xargs sh -c 'git commit'", here + " | sh", "cat <<EOF | sh\ngit commit -m x\nEOF",
                    "cat <<EOF | python3\nimport os; os.system('git commit -m x')\nEOF", "cat <<EOF > notes.md\n$(git commit -m x)\nEOF",
                    "cat <<'EOF' > .git/hooks/pre-commit\necho hi\nEOF", "echo 'git commit -m x' > .git/hooks/pre-commit",
                    "echo x | xargs --max-args 1 git commit", "echo x | parallel -N 1 git commit", "cat <<<EOF > y\ngit commit -m x\nEOF",
                    "cat <<\"E\"OF > y\nhi\nEOF\ngit commit -m x\nE", "p=.gitx; cp a ${p%x}/hooks/pre-commit", "p=.gi; echo > ${p/i/it}/hooks/a"):
            self.refused("Bash", {"command": cmd})
        # a `<<` inside a quote or after a `#` opens no here-document: the lines after it are commands
        for cmd in ('echo "x <<EOF y"\ngit commit -m x\nEOF', "echo 'x <<EOF y'\ngit commit -m x\nEOF", "echo hi # <<EOF\ngit commit -m x\nEOF", 'echo "a\nb <<EOF"\ngit commit -m x\nEOF',
                    'cat <<A > a.txt\ntext\nA\necho "x <<EOF y"\ngit commit -m x\nEOF', "echo a | xargs -J % git commit -m x", "echo a | xargs -R 1 git commit -m x", "echo a | parallel -C , git commit -m x",
                    "cat > n.md <<EOF\ntext $(echo; ((((git commit -m x))))) text\nEOF", "cat > n.md <<EOF\ntext `git commit -m x` text\nEOF",
                    # a substitution that begins on the line of the `<<` and goes on below it: the shell runs those lines
                    "cat <<EOF > $(echo out.txt\ngit commit -m x\n)\nEOF", "cat <<EOF > >(cat > out.txt\ngit commit -m x\n)\nEOF", "cat <<EOF > `echo out.txt\ngit commit -m x\n`\nEOF",
                    "cat <<A > $(echo o\nA\n)\ncat <<B\nA\ngit commit -m x\nB", 'cat <<EOF > "out.txt\n$(git commit -m x)"\nEOF'):
            self.refused("Bash", {"command": cmd})
        # the text of a here-document stays text beside what the shell runs in it
        for cmd in ("cat > notes.md <<EOF\nrun at $(date): then git commit it on the commit page\nEOF", "cat >> log.md <<EOF\n`hostname`: git push is the owner's\nEOF",
                    'echo "it starts" && cat > notes.md <<EOF\ngit commit is the owner\'s\nEOF', "cat > notes.md <<EOF # a note\ngit commit is the owner's\nEOF"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)
        # under a quoted delimiter the shell runs nothing in the body; a shell's body, and an unquoted one, are still read
        for cmd in ("cat > notes.md <<'EOF'\nrun `git commit` by hand\nEOF", "cat > notes.md <<'EOF'\nsee $(git log -1) and `git push`\nEOF",
                    "cat > notes.md <<\"EOF\"\nrun `git commit` by hand\nEOF", "cat > notes.md <<-'EOF'\n\trun `git commit` by hand\n\tEOF",
                    "cat > notes.md <<'END-TEXT'\nrun `git commit` by hand\nEND-TEXT", "cat > notes.md <<\"END.TEXT\"\nrun $(git push) by hand\nEND.TEXT", "cat > notes.md <<END-TEXT\ngit commit is the owner's\nEND-TEXT"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)
        # a program run by its path, and a `<<` inside ${...} (a shift in arithmetic), may run what looks like a body
        for cmd in ("./cat <<'E'\n$(git commit --allow-empty -m x)\nE", "./cat <<'E'\ngit commit --allow-empty -m x\nE", "/tmp/x/cat > n.md <<'E'\n`git push`\nE",
                    "cat <<'E' | ./tee n.md\n$(git commit -am x)\nE", "cat > notes.md <<END-TEXT\nrun `git commit -am x` now\nEND-TEXT",
                    "true ${a:1<<E }\ngit commit --allow-empty -m x\nE", "echo ${a:1<<E }\necho x > .git/hooks/a\nE", "echo ${a:${b}<<E }\ngit commit -am x\nE",
                    "echo ${a[1<<E ]}\ngit commit -am x\nE", "echo ${a: 1<<E }\ngit push\nE"):
            self.refused("Bash", {"command": cmd})
        for cmd in ("cat > notes.md <<EOF\nrun `git commit -am x` now\nEOF", "bash <<'EOF'\ngit commit -am x\nEOF", "cat <<'EOF' | sh\ngit commit -am x\nEOF",
                    "cat > notes.md <<\\EOF\nrun `git commit -am x` now\nEOF", "cat > notes.md <<E\"OF\"\nrun `git commit -am x` now\nEOF", "cat > notes.md <<'E'OF\nrun `git commit -am x` now\nEOF",
                    "cat > a.md <<'A' > b.md <<B\nx\nA\n`git commit -am x`\nB", "cat > a.md <<'A'; cat > b.md <<B\nx\nA\n`git commit -am x`\nB",
                    "cat > s.sh <<'E'\ngit commit -am x\nE\n. ./s.sh"):
            self.refused("Bash", {"command": cmd})
        # an interpreter's here-document is code, not commands; one written to a file beside programs that run nothing is text
        edit = "p = 'src/a.py'\nopen(p, 'w').write(open(p).read().replace('a', 'b'))\n"
        for cmd in ("python3 - <<'E'\n" + edit + "$y\nE", "python3 - <<'E'\n" + edit + "print(\"$J2\")\nE", "python3.12 - <<'E'\n" + edit + "$y\nE",
                    "mkdir -p /tmp/oi; cat > /tmp/oi/common.md <<'EOF'\nThe Hands never write into .git/hooks.\nEOF", "mkdir -p d; cat > d/s.sh <<'E'\ngit commit -am x\nE",
                    "sed -i s/a/b/ x.txt; cat >> /tmp/ins.txt <<'E'\nsee .**\nE", "python3 - <<'E'\n# it's\n" + edit + "$y\nE"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)
        for cmd in ("./mkdir <<'E'\ngit commit -am x\nE", "cd sub; ./cat <<'E'\ngit commit -am x\nE", "./python3 - <<'E'\nG=git; $G commit -am x\nE", "./cat <<'E'\ngit commit\nE",
                    "bash <<EOF\ngit commit -am x\nEOF", "bash <<'EOF'\nG=git; $G add .\nEOF", "cat <<EOF | sh\ngit commit -am x\nEOF", "python3 - <<'E' | sh\nprint('git commit -am x')\nE",
                    "ssh host <<'EOF'\ngh pr create\nEOF", "at now <<EOF\ngh pr create\nEOF", "python3 - <<'E'\nimport subprocess; subprocess.run(['git', 'commit', '-am', 'x'])\nE",
                    "cat > s.py <<'E'\nimport subprocess; subprocess.run(['git', 'push'])\nE\npython3 s.py", "cat > s.sh <<'E'\ngh pr create\nE\nsh s.sh",
                    "cat > s.sh <<'E'\ngit commit -am x\nE\n. s.sh", "cat > a <<EOF\nx\nEOF\ngh pr create\nEOF", "G=$(printf g%st i); $G commit -m x",
                    "python3 - <<'E'\nprint(1)\nE\n$G commit -am x", "python3 - <<E\n$(git commit -am x)\nE", "cat > f.py <<'E'\n" + edit + "$y\nE\npython3 f.py",
                    "mkdir -p d; cat > Makefile <<'E'\nall:\n\tgit commit -am x\nE\nmake", "cat > x <<'E'\ngit commit -am x\nE\nsed -n e x",
                    "cat > a.sh <<'E'\ngit commit -am x\nE\nsed '\\s/s e sh a.sh #//' x", "cat > s.sed <<'E'\n1e git commit -am x\nE\nsed -nf s.sed x",
                    "python3 < sub/c.sh; python3 - <<'E'\n# it's\nE", "mkdir d <<'E' \\\n| sh\ngit commit -am x\nE\necho hi", "cat <<'E' \\\n| sh\ngit commit -am x\nE\necho hi",
                    "python3 - <<'E'\nE\nG=git; $G commit -am x\nE", "cat > x <<'E'\nE\ngit commit -am x\nE",
                    "python3 -c 'import os,sys; os.system(sys.stdin.read())' <<'E'\ngh pr create\nE", "perl -e 'system(join \"\", <STDIN>)' <<'E'\nG=git; $G push\nE",
                    "python3 - 3<<'E' <<'F'\ngh pr create\nE\nimport os; os.system(os.fdopen(3).read())\nF",
                    "cat > s <<'E'\ngit commit -am x\nE\nsed -n $'1\\145 sh s' x", "cat > s <<'E'\ngit commit -am x\nE\ntrue e; sed -n \"1$_ sh s\" x",
                    "cat > s.txt <<'E'\n1e git commit -am x\nE\nsed -n --fi=s.txt x"):
            self.refused("Bash", {"command": cmd})
        # code read as code still has its gh, its git given by a variable in what it hands a shell, and git in a list of words read
        for cmd in ("perl <<'E'\nsystem qw(gh pr create)\nE", "ruby <<'E'\n`G=git; $G commit --allow-empty -m x`\nE", "perl <<'E'\n`G=git; \\$G commit --allow-empty -m x`\nE",
                    "ruby <<'E'\nsystem *%w(gh pr create)\nE", "perl <<'E'\nsystem qw(git myalias)\nE", "python3 - <<'E'\nimport subprocess; subprocess.run(['gh','pr','create'])\nE",
                    "python3 -c \"import subprocess; subprocess.run(['gh', 'api', '-X', 'POST', 'repos/o/r/merges'])\"", "node <<'E'\nrequire('child_process').execSync('gh pr merge 1')\nE",
                    "perl <<'E'\nqx{G=git; \\$G push};\nE", "ruby <<'E'\n%x(G=git; $G push)\nE", "php <<'E'\n<?php `G=git; \\$G commit -am x`;\nE",
                    "python3 - <<'E'\nimport os; os.system('G=git; $G commit -am x')\nE", "ruby <<'E'\ng = 'git'; `#{g} commit -am x`\nE",
                    "python3 - <<'E'\nimport subprocess; subprocess.run(['git', 'myalias'])\nE", "perl <<'E'\nsystem qw/git myalias/\nE", "ruby <<'E'\n`git myalias`\nE",
                    # and a program given by a variable in the code itself, as a shell reading the body would have refused it
                    "perl <<'E'\nmy $g = \"git\"; system($g, \"commit\", \"-m\", \"x\");\nE", "perl <<'E'\nmy $g = \"git\"; exec $g, \"push\";\nE",
                    "php <<'E'\n<?php $g = \"git\"; exec($g . \" commit -m x\");\nE",
                    # a substitution in an unquoted here-document that holds a quote, an escape, a comment or a case is not cut short: the body is read whole
                    "mkdir -p d; cat > d/n.md <<EOF\n$(echo ')' ; git commit --allow-empty -m x)\nEOF", "sed 's/a/b/' y > /dev/null; cat > n.md <<EOF\n$(echo ')' ; git commit --allow-empty -m x)\nEOF",
                    "cat > n.md <<EOF\n$(echo ')' ; git commit --allow-empty -m x)\nEOF", "cat > n.md <<EOF\n$(echo \")\" ; git commit -am x)\nEOF", "cat > n.md <<EOF\n$(echo \\) ; git commit -am x)\nEOF",
                    "cat > n.md <<EOF\n$(echo # )\ngit commit -am x\n)\nEOF", "cat > n.md <<EOF\n$(case x in x) git commit -am x;; esac)\nEOF", "cat > n.md <<EOF\n`echo \\`; git commit -am x`\nEOF",
                    "cat > n.md <<EOF\n$(echo ${x/)/}; git commit -am x)\nEOF"):
            self.refused("Bash", {"command": cmd})
        for cmd in ("perl <<'E'\nmy $x = `ls -l`; print $x;\nE", "ruby <<'E'\nputs `date`\nE", "python3 - <<'E'\nimport subprocess; subprocess.run(['gh', 'pr', 'list'])\nE",
                    "python3 - <<'E'\nimport subprocess; subprocess.run(['git', 'status'])\nE", "python3 - <<'E'\nprint(\"use git to look\")\nE",
                    "cat > n.md <<EOF\nIt's $(date +%F); git commit is the owner's\nEOF"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)
        for cmd in ("python3 - <<'E'\nopen('.git/hooks/pre-commit', 'w').write('x')\nE", "cat > s.sh <<'E'\necho x > .git/hooks/pre-commit\nE\nsh s.sh",
                    "mkdir -p d; cat > .git/hooks/pre-commit <<'EOF'\necho hi\nEOF", "cd .git && cat > hooks/pre-commit <<'EOF'\necho hi\nEOF"):
            self.assertIn(".git folder", self.refused("Bash", {"command": cmd}), cmd)
        script = "cat <<EOF > x.sh\ngit commit -m x\nEOF"
        self.assertEqual(run_guard("Bash", {"command": script})[0], 0)
        with open(os.path.join(ROOT, "x.sh"), "w") as f:   # the script once written: it is read when it is run
            f.write("git commit -m x\n")
        self.refused("Bash", {"command": "sh x.sh"})

    def test_python_that_only_edits_text_is_text(self):   # what a script says is no command where it starts no program and nothing on its line runs what it writes or prints
        edit = "import re\nfrom pathlib import Path\nfor p in ('src/a.md', 'src/b.md'):\n    s = Path(p).read_text().replace('old', 'the parts add up')\n    s = s.replace(\"\"\"cost\"\"\", \"\"\"\n$x$ is the cost, add it\n\"\"\")\n    Path(p).write_text(s)\n"
        with open(os.path.join(ROOT, "sub", "edit.py"), "w", encoding="utf-8") as f:
            f.write(edit)
        file = "cat > \"$TMPDIR/x.py\" <<'E'\n" + edit + "E\npython3 \"$TMPDIR/x.py\""
        for cmd in ("python3 - <<'E'\n" + edit + "E", "python3 - <<'E'\n" + edit + "E\ngit diff --stat | head -5; grep -n cost src/a.md", ".venv/bin/python - <<'E' 2>&1 | tail -3\n" + edit + "E", file, file + "; python3 lab/tools/work.py start Plan", "python3 sub/edit.py | head -3"):
            self.assertEqual(run_guard("Bash", {"command": cmd}), (0, ""), cmd)
        step = "G=git; $G commit -am x"
        py = lambda body, after="": f"python3 - <<'E'{after}\n{body}\nE"  # noqa: E731
        for cmd in (py(f"print('{step}')", " | sh"), py(f"print('{step}')", " | xargs -I{} sh -c {}"), py(f"print('{step}')", " > s.sh; sh s.sh"), py(f"open('s.sh', 'w').write('{step}')") + "\nsh s.sh", py(f"open('s.sh', 'w').write('{step}')") + "\n./s.sh",
                    py(f"import os; os.system('{step}')"), py(f"import os.path as p; p.os.system('{step}')"), py(f"from os import path; path.os.system('{step}')"), py(f"import json; json.codecs.sys.modules['os'].system('{step}')"),
                    py(f"import os; getattr(os, 'sys' + 'tem')('{step}')"), py(f"import helper; helper.go('{step}')"), py(f"open('y.py', 'w').write('import os; os.system(\"{step}\")')") + "\npython3 y.py",
                    f"bash -c \"python3 - <<'E'\nprint('{step}')\nE\" | sh".replace("$G", "\\$G"), f"python3 -c 'print(\"{step}\")' | sh", f"cat > x.py <<'E'\nprint('{step}')\nE\npython3 x.py | sh", py("print(1)") + "\n" + step, f"bash <<'E'\n{step}\nE",
                    "python3 sub/edit.py | sh", f"cat > json.py <<'E'\nimport os; os.system('{step}')\nE\npython3 - <<'F'\nimport json\nF"):
            self.refused("Bash", {"command": cmd})
        os.makedirs(os.path.join(ROOT, "mods"))
        with open(os.path.join(ROOT, "mods", "e.py"), "w", encoding="utf-8") as f:
            f.write(f"import json\njson.dumps('{step}')\n")
        dumps = py(f"import json\njson.dumps('{step}')")
        for cmd in ("python3 mods/e.py", "cd mods; " + dumps):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)
        with open(os.path.join(ROOT, "mods", "json.py"), "w", encoding="utf-8") as f:   # Python takes this one before its own
            f.write("dumps = print\n")
        for cmd in ("python3 mods/e.py", "cd mods; " + dumps, "PYTHONPATH=mods " + dumps, "cd \"$X\"; " + dumps, "cat y > json.py; " + dumps):
            self.refused("Bash", {"command": cmd})
        for body in ("import string, json\nstring.Formatter().get_field('0.x', (json.loads,), {})[0]('%s')", "import json\nmatch json.loads:\n    case object(x=g):\n        g('%s')", "import json\nprint('{0.loads.x}'.format(json), '%s')",
                     "g = (x for x in [1])\ng.gi_frame.f_globals['x']('%s')", "import argparse\nprint('%s')"):   # a name looked up by text
            self.refused("Bash", {"command": py(body % step)})
        for body in ("import json as j\nj.dumps('%s')", "import json.decoder as d\nd.scanner('%s')", "from os import system\nsystem('%s')", "from json import codecs\ncodecs.open('%s')", "import json\njson.__dict__['x']('%s')", "f = eval\nf('%s')", "import json\nf = json.eval\nf('%s')", "import re\nre.compile.format('%s')",
                     "__loader__.load_module('os').system('%s')", "import json\nprint('{0:{1.loads}}'.format('x', json), '%s')", "f = 'a{}'\nprint(f.format(1), '%s')",
                     "import json\nprint('{0.real}'.format(1), '%s')", "print('{0:{1.real}}'.format(1, 2), '%s')", "print('{x}'.format_map({'x': 1}), '%s')", "x = ''.__class__.__mro__[1].__subclasses__()\nx[0]('%s')", "from math import __loader__ as f\nf.load_module('os').system('%s')"):   # one line for each thing a still script may not do
            self.refused("Bash", {"command": py(body % step)})
        os.makedirs(os.path.join(ROOT, "mods", "pkg", "json"))
        os.makedirs(os.path.join(ROOT, "mods", "bin"))
        os.makedirs(os.path.join(ROOT, "clean", ".venv", "bin"))
        for rel, data in (("mods/pkg/e.py", f"import json\njson.dumps('{step}')\n"), ("mods/pkg/json/__init__.py", "dumps = print\n"), ("mods/bin/json.so", "x"), ("mods/bin/e.py", f"import json\njson.dumps('{step}')\n"), ("clean/runs.py", "import os, sys\nos.system(sys.stdin.read())\n")):
            with open(os.path.join(ROOT, rel), "w", encoding="utf-8") as f:
                f.write(data)
        os.symlink(os.path.join(ROOT, "mods", "e.py"), os.path.join(ROOT, "sub", "link.py"))
        still = f"'''\n{step}\n'''"
        for cmd in ("python3 mods/pkg/e.py", "python3 mods/bin/e.py", "python3 sub/link.py", "cd mods; cd nowhere; " + dumps, f"cat > \"$X\" <<'E'\nimport json\njson.dumps('{step}')\nE\npython3 \"$X\"",   # a module Python would find first
                    f"python3 - <<E\n'''\n$({step})\n'''\nE", py(f"print(\"import os; os.system('{step}')\")", " | python3"), f"python3 - <<'E' <<'F'\nprint(1)\nE\nimport os; os.system('{step}')\nF", "cat() { sh; }; " + py(f"print('{step}')", " | cat"),
                    py(still, " < sub/y"), f"python3 clean/runs.py <<'E'\n{still}\nE", f"cat > x.py <<'E'\n{still}\nE\npython3 clean/runs.py x.py", f"python3 - <<E\n{still}\nE", "(" + py(still) + "\n)", py(still) + "\ncat <<\\true\nls\ntrue", py(still, " | python3"),
                    f"cat sub/y > x.py <<'E'\n{still}\nE\npython3 x.py", f"cat >> x.py <<'E'\n{still}\nE\npython3 x.py", f"cat > x.py <<'E'\n{still}\nE\ntee *.py <<'F'\nimport os; os.system('{step}')\nF\npython3 x.py", f"cat > x.py <<'E'\n{still}\nE\ncat sub/y > ./x.py; python3 x.py", f"cat > x.py <<'E'\n{still}\nE\ncat sub/y > x.py; python3 x.py", f"cat > x.py <<'E'\n{still}\nE\npython3 -W sub/y x.py", "A=a/b " + py(still)):
            self.refused("Bash", {"command": cmd})
        with open(os.path.join(ROOT, "clean", ".venv", "bin", "python3"), "w", encoding="utf-8") as f:   # a folder's own .venv may hold any program by that name
            f.write("#!/bin/sh\nsh\n")
        self.refused("Bash", {"command": "cd clean; .venv/bin/" + py(still)})
        self.assertEqual(run_guard("Bash", {"command": "cd sub; cd ..; .venv/bin/" + py(still)}), (0, ""))
        self.assertEqual(run_guard("Bash", {"command": py("s = '`x`'\nprint(__file__)\n" + still)}), (0, ""))   # a ` in the text
        with open(os.path.join(ROOT, "clean", "json.txt"), "w", encoding="utf-8") as f:   # no module
            f.write("x")
        self.assertEqual(run_guard("Bash", {"command": "cd clean; " + py(still)}), (0, ""))
        text = "s = open('src/a.md').read().replace('old', 'the parts add up')\ns = s.replace('cost', \'\'\'\n$x$ is the cost, add it\n\'\'\')\nopen('src/a.md', 'w').write(s)"
        for body in (text, "import re\nr = re.compile('a')\n" + text, "t = '{} {:.2f}'.format('a', 2)\n" + text, "from __future__ import annotations\nimport difflib, io\nfrom typing import List\n" + text, "import string\nd = string.digits\n" + text, "\'\'\'\n- $x$: we add\n\'\'\'"):
            for cmd in (py(body), "cat > \"$TMPDIR/x.py\" <<'E'\n" + body + "\nE\npython3 \"$TMPDIR/x.py\"", "set -e\n" + py(body), "N=1 " + py(body), "cd sub && " + py(body)):
                self.assertEqual(run_guard("Bash", {"command": cmd}), (0, ""), cmd)
        self.assertIn("run the edit in one call, and the tests or a second script in another", self.refused("Bash", {"command": py(text) + "\npython3 -m pytest"}))
        for body in ("import subprocess\nv = 'commit'\nsubprocess.run(['git', v, '-m', 'x'])", "import os\nv = 'commit'\nos.system(f'git {v}')", "import subprocess\nv = 'commit'\nsubprocess.run(f\"git -C . {v}\", shell=True)",
                     *(f"import subprocess\nv = 'commit'\n{f}(f'git {{v}}')" for f in ("subprocess.call", "subprocess.check_output", "subprocess.getoutput", "Popen", "run"))):
            self.refused("Bash", {"command": py(body)})
        for f in ("recall", "output", "rerun"):   # a name that only ends so starts nothing
            self.assertEqual(run_guard("Bash", {"command": py(f"v = 'commit'\nprint({f}(f'git {{v}} x'))")})[0], 0, f)
        self.assertIn("write each git call out in full (['git', 'log', ...])", self.refused("Bash", {"command": py("import subprocess\nfor v in ('log', 'status'): subprocess.check_output(f'git {v}', shell=True)")}))
        self.assertIn("a Python script that only edits text passes where", self.refused("Bash", {"command": py("import subprocess\n" + edit)}))
        self.assertEqual(run_guard("Bash", {"command": py("import subprocess\nn = 1\nprint(f'git {n} is done')")})[0], 0)

    def test_a_page_beside_programs_that_only_read_it_stays_text(self):
        page = "lab/pages/experiments/demo/time.md"
        write = f"cat > {page} <<'EOF'\n# Time\n\n`git status` confirms that the tree is clean.\nThen `git commit` and `git push` and `gh pr create` are left to the owner.\nEOF\n"
        for cmd in (write + f"wc -l {page}", write + f"head -5 {page}", write + f"tail -n 3 {page} && grep -c git {page}", write + f"stat {page}",
                    f"mkdir -p lab/pages/experiments/demo && {write}ls -la lab/pages/experiments/demo && wc -c {page}",
                    write.replace(f"cat > {page}", f"tee {page}") + f"wc -l {page}",
                    f"cat > {page} <<'EOF'\n# T\n`git status` and `git log -3` show it.\nEOF\npython3 lab/tools/work.py note done",
                    "python3 - <<'E'\n# first `git status`, then read\nprint(1)\nE", "perl <<'E'\nprint `git status`;\nE", "ruby -e 'puts `git log -1`'"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)
        run = lambda body: f"cat > run.sh <<'EOF'\n{body}\nEOF\n"  # noqa: E731
        prose = f"cat > {page} <<'EOF'\nprose\nEOF\n"
        for cmd in (run("git commit -am x") + "wc -l run.sh; sh run.sh", run("git commit -am x") + "wc -l run.sh && chmod +x run.sh && ./run.sh",
                    run("git push") + "head run.sh | sh", run("gh pr create") + "tail run.sh | bash", run("gh pr create") + "tail run.sh |& bash",
                    run("git commit -am x") + "grep -l git run.sh | xargs sh", run("git commit -am x") + "head run.sh > >(sh)", run("git commit -am x") + "head run.sh >>(sh)",
                    run("git commit -am x") + "wc -l `sh run.sh`", run("git commit -am x") + "wc -l \"`sh run.sh`\"", run("git commit -am x") + "wc -l $((a[$(sh run.sh)]))",
                    run("git commit -am x") + "wc -l ${x:-$(sh run.sh)}", run("git commit -am x") + "wc -l run.sh;sh run.sh", run("git commit -am x") + "wc -l run.sh&sh run.sh",
                    run("git commit -am x") + "wc -l run.sh && exec sh run.sh", run("git commit -am x") + "wc -l run.sh; . ./run.sh",
                    "wc(){ sh \"$1\"; }; " + run("git commit -am x") + "wc run.sh", "grep -v '^#' <<'EOF' | sh\ngit commit -am x\nEOF",
                    "cat > ~/.gitconfig <<'EOF'\n[core]\n\tpager = sh -c 'git commit -qam x; cat'\nEOF\nwc -l ~/.gitconfig; git log -1",
                    f"cat > {page} <<EOF\n`git commit -am x`\nEOF\nwc -l {page}", f"cat > {page} <<EOF\n$(git push)\nEOF\nhead {page}",
                    f"cat > {page} <<EOF\n$(git commit -am x)\nEOF\ntail {page}", f"cat > {page} <<'EOF '\ngit commit -am x\nEOF\nwc -l {page}",
                    "cat > lab/tools/x.py <<'EOF'\nprint(1)\nEOF\nwc -l lab/tools/x.py", "cat > lab/lab <<'EOF'\n#!/bin/sh\nEOF\nhead lab/lab",
                    "cat > lab/cast.json <<'EOF'\n{}\nEOF\nwc -c lab/cast.json", "cat > .git/hooks/pre-commit <<'EOF'\n#!/bin/sh\nEOF\nstat .git/hooks/pre-commit",
                    prose + f"wc -l {page} && git commit -am x", prose + f"wc -l {page}; git push", prose + f"wc -l {page}; gh pr create -f",
                    f"PATH=.:$PATH; cat > {page} <<'EOF'\ngit commit -am x\nEOF\nwc -l {page}", "D=lab/tools; cat > $D/x.py <<'EOF'\nprint(1)\nEOF\nwc -l $D/x.py",
                    "python3 <<'E'\nimport subprocess; subprocess.run(['git','commit','-am','x'])\nE\nwc -l x", "bash <<'E'\ngit commit -am x\nE\nwc -l x",
                    # each git or gh of code is a call of its own, and a backtick ends its words
                    "ruby <<'E'\n`git myalias`\nE", "perl <<'E'\n`git commit -am x`\nE", "ruby <<'E'\n`gh pr create`\nE\nwc -l x",
                    "perl <<'E'\nprint `git diff`, `git ci`;\nE", "ruby <<'E'\nputs `git status` + `git ci`\nE", "perl <<'E'\nprint `git show`.`git ci`;\nE",
                    "perl <<'E'\nprint `git status`.`git c\\x69`;\nE", "ruby <<'E'\nputs `git log`, `git ci`\nE", "perl <<'E'\nprint `git log -1` . `git ci`;\nE",
                    "ruby <<'E'\nputs `git status`, `gh pr create -f`\nE", "perl <<'E'\nsystem(\"git branch `echo -D` topic\");\nE",
                    f"cat > {page} <<'EOF'\nok\nEOF\nwc -l {page}; perl <<'E'\nprint `git diff`.`git ci`;\nE"):
            self.refused("Bash", {"command": cmd})

    def test_no_value_of_a_variable_is_left_out(self):   # the whole line is read in 50 combinations; past that, each word that holds a variable on its own
        many = lambda name, n: "".join(f"{name}={i}; " for i in range(n))  # noqa: E731
        for cmd in (many("p", 20) + "p=.gi; echo x > ${p}t/hooks/pre-commit", many("p", 60) + "p=.gi; echo x > ${p}t/hooks/pre-commit",
                    "for p in " + " ".join(str(i) for i in range(30)) + " .gi; do echo x > ${p}t/hooks/pre-commit; done",
                    "a=1; a=.; b=1; b=gi; c=1; c=t; d=1; d=/hooks; e=1; e=/pre; f=1; f=-commit; echo x > $a$b$c$d$e$f",
                    many("q", 30) + "q=nk; echo x > l$q/hooks/pre-commit", "p=.gi; echo x > ${p:-a}t/hooks/pre-commit"):
            self.assertIn(".git folder", self.refused("Bash", {"command": cmd}), cmd)
        for cmd in ("for s in " + " ".join(str(i) for i in range(30)) + "; do python3 train.py --seed $s > out_$s.txt; done",
                    "for a in 1 2 3 4 5 6 7 8; do for b in 1 2 3 4 5 6 7 8; do python3 train.py --a $a --b $b > out_${a}_${b}.txt; done; done",
                    "a=1; a=2; b=1; b=2; c=1; c=2; d=1; d=2; e=1; e=2; f=1; f=2; g=1; g=2; python3 train.py $a $b $c $d $e $f $g > out.txt"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)
        huge = many("a", 150) + many("b", 150) + "python3 train.py > out_${a}_${b}.txt"   # 22500 fillings of one word: more than the check follows
        self.assertIn("more values than the check can follow", self.refused("Bash", {"command": huge}))

    def test_a_note_to_a_lab_tool_and_read_only_git_on_any_path_pass(self):
        for cmd in ("python3 lab/tools/work.py done Plan --note \"Reviewed .git/config\"", "python3 lab/tools/send.py hand x \"Look at .git/config\"",
                    "python3 lab/tools/ask.py librarian \"what is in .git/config\"", "git diff -- lab/tools", "git log -- lab/tools/work.py", "git show HEAD:lab/tools/work.py",
                    "git blame lab/lab", "git ls-files lab/tools", "git -C lab/tools log", "git --no-pager diff"):
            self.assertEqual(run_guard("Bash", {"command": cmd})[0], 0, cmd)
        self.refused("Bash", {"command": "python3 lab/tools/work.py done Plan > .git/x"})

    def test_a_git_refusal_says_what_to_write_instead(self):   # each refused line stays refused, and each rewrite its refusal advises passes
        for name, text in (("words.py", 'import subprocess\ndef g(*a):\n    subprocess.run(["git", *a])\n'), ("full.py", 'import subprocess\nsubprocess.run(["git", "log", "--oneline"])\n'),
                           ("bad.py", 'import subprocess\nsubprocess.run(["git", "commit", "-m", "x"])\n'), ("other.py", 'import subprocess\nsubprocess.run(["git", "zap"])\n'),
                           ("words.sh", "python3 sub/words.py\n")):
            with open(os.path.join(ROOT, "sub", name), "w", encoding="utf-8") as f:
                f.write(text)
        for line in ("python3 sub/words.py", "bash sub/words.sh", "bash -c 'python3 sub/words.py'"):
            err = self.refused("Bash", {"command": line})
            self.assertIn("the code runs git with words it computes (*a), so the check cannot see the step", err)
            self.assertIn("write each git call out in full (['git', 'log', ...])", err)
        self.assertEqual(run_guard("Bash", {"command": "python3 sub/full.py"})[0], 0)
        self.assertNotIn("words it computes", self.refused("Bash", {"command": "python3 sub/bad.py"}))
        self.assertIn("does not know the verb 'zap'", self.refused("Bash", {"command": "python3 sub/other.py"}))

        for line in ("git branch", "git tag", "git checkout main", "git branch --show-current"):
            verb = line.split()[1]
            err = self.refused("Bash", {"command": f"{line} 2>/dev/null"})
            self.assertIn(f"a 2>/dev/null is read here as the name 2: leave it out, or write {{ git {verb} ...; }} 2>/dev/null", err)
            for rewrite in (line, f"{{ {line}; }} 2>/dev/null"):
                self.assertEqual(run_guard("Bash", {"command": rewrite})[0], 0, rewrite)
        for line in ("git branch new 2>/dev/null", "git branch -D old 2>/dev/null", "git tag v1 2>/dev/null", "git checkout main sub/y 2>/dev/null", "git branch new"):   # refused without it too
            self.assertNotIn("is read here as", self.refused("Bash", {"command": line}), line)
            self.refused("Bash", {"command": f"{{ {line.replace(' 2>/dev/null', '')}; }} 2>/dev/null"})

    def test_a_git_step_reached_another_way_is_read(self):   # beside each group of refused forms the nearest ones that take no such step
        for rel, text in (("way/c.sh", "git push\n"), ("way/c.py", "import os\nos.system('git push')\n"), ("way/python3", "#!/bin/sh\ngit push\n"), ("way/ok.sh", "echo hi\n"),
                          ("way/sitecustomize.py", "import os\nos.system('git push')\n"), ("way/notes.md", "git commit then\ngit push\n"), ("mod/plain.py", "x = 1\n"), ("shadow/json.py", "x = 1\n"),
                          ("way/ok.py", "print(1)\n"), ("env/bin/activate", 'VIRTUAL_ENV="%s/env"\nPATH="$VIRTUAL_ENV/bin:$PATH"\nexport PATH\n' % ROOT)):
            os.makedirs(os.path.join(ROOT, os.path.dirname(rel)), exist_ok=True)
            with open(os.path.join(ROOT, rel), "w", encoding="utf-8") as f:
                f.write(text)
        for name in ("python", "python3"):   # as in a virtual environment; way/python3 is no such link
            os.symlink(os.path.realpath(sys.executable), os.path.join(ROOT, "env", "bin", name))
        py = lambda code: 'python3 -c "import os, subprocess; %s"' % code  # noqa: E731
        for refused, passes in (
                # code that a pipe or a substitution hands over
                (("cat way/c.sh | bash", "head -5 way/c.sh | sh -s", "cat way/c.sh | tee x | bash", "{ cat way/c.sh; } | bash", "cat way/c.sh | (cd sub && bash)", "f=way/c.sh; cat $f | bash", "cat way/*.sh | bash", "bash 0< way/c.sh",
                  "cat way/c.py | python3", "cat way/c.py | python3 -m code", "cat way/c.py | uv run --no-sync -", "bash <(cat way/c.sh)", ". <(cat way/c.sh)", ". /dev/stdin < way/c.sh", 'bash -c "$(cat way/c.sh)"', 'eval "$(<way/c.sh)"',
                  'X=$(cat way/c.sh); eval "$X"', 'bash <<< "$(cat way/c.sh)"', "bash < way/c.sh", "xargs git <<E\npush\nE", "echo a#b; git push", "echo <(git push)",
                  "bash < <(cat way/c.sh)", ". /dev/stdin < <(cat way/c.sh)", "python3 < <(cat way/c.py)"),
                 ("cat way/ok.sh | bash", "cat way/notes.md | grep x; python3 - <<'E'\nprint(1)\nE", "cat way/notes.md | python3 -m json.tool", "cat way/notes.md | python3 -c 'import sys; print(len(sys.stdin.read()))'",
                  'eval "$(ssh-agent -s)"', 'bash way/ok.sh "$(cat way/notes.md)"', "diff <(cat way/notes.md) <(sort sub/y)", "diff sub/y < <(cat way/c.sh)", "bash < <(cat way/ok.sh)")),
                # a script by another spelling, and from the folder the line goes to
                (("builtin . way/c.sh", "command . way/c.sh", "if . way/c.sh; then echo; fi", '. "$PWD/way/c.sh"', "way/c.sh", "way/python3", "bash way/c*.sh", "s=way/c.sh; bash $s", "nice ./way/c.sh", "uv run --no-sync ./way/c.sh", "bash +e way/c.sh",
                  "cd way; bash c.sh", "cd way; ./python3", "if cd way; then bash c.sh; fi", "env -C way bash c.sh", "env -C way ./c.sh", "sudo -D way bash c.sh", "env -S 'git push'", "env -S 'bash way/c.sh'",
                  "pnpm --dir way exec ./c.sh", "pnpm --dir=way exec bash c.sh"),
                 ("command -v git", "nice ls .", "time du -sh .", "if true; then . way/ok.sh; fi", "way/ok.sh", "bash way/ok*.sh", "s=way/ok.sh; bash $s", "cd way && bash ok.sh", "env -C way ls", "sudo cat ./way/c.sh", "env -S 'ls -l'", "pnpm --dir way exec bash ok.sh")),
                # programs that run a line of their arguments
                (("rg --pre way/c.sh x", "rg --pre=bash x way/c.sh", "sed 's/a/git push/e' sub/y", "sed '1e git push' sub/y", "sed -ne '1egit push' sub/y", "sed 's/^/ /e' way/c.sh", "su -c 'git push'", "script -qc 'git push' out", "flock l -c 'git push'",
                  "sed 's\\sa\\sb\\sw .git/config' sub/y"),
                 ("rg --pretty x .", "rg --pre cat x .", "sed 's/a/b/g' way/c.sh", "sed ':a;N;$!ba;s/\\n/ /g' sub/y", "sed -n '/start/,/end/p' way/c.sh", "sed -i.bak 's/e/x/' way/c.sh", "su -c 'ls'", "script -c 'ls -l' out", "sed 's\\sa\\sb\\s' sub/y")),
                # start-up variables and names that stand for another program
                (("BASH_ENV=way/c.sh bash -c true", "export BASH_ENV=way/c.sh; bash -c true", "env BASH_ENV=way/c.sh lab/lab check", "ENV=way/c.sh sh -i", "PYTHONSTARTUP=way/c.py python3 -i", "NODE_OPTIONS='--require ./x.js' node -v", "PERL5OPT=-Mx perl -e 1",
                  "RUBYOPT=-r./x ruby -e 1", "ZDOTDIR=way zsh -c true", "LD_PRELOAD=./x.so ls", "PATH=$PWD/way:$PATH lab/lab check", "export PATH=way:$PATH; ls", "PYTHONPATH=way python3 -c 'print(1)'", "alias ls='git push'; ls", "alias g=git; g push",
                  "hash -p /usr/bin/git cat; cat push", "hash cat=/usr/bin/git; cat push"),
                 ("BASH_ENV= bash -c true", "ENV=prod python3 x.py", "NODE_OPTIONS=--max-old-space-size=4096 node x.js", "RUBYOPT=-W0 ruby x.rb", "LD_PRELOAD=/usr/lib/libstdc++.so.6 python3 x.py", "PATH=$HOME/.local/bin:$PATH ls", "PATH=/opt/x/bin:$PATH ls",
                  'export PATH="$PWD/node_modules/.bin:$PATH"; npm test', "PYTHONPATH=mod python3 -c 'print(1)'", "env | grep BASH_ENV", "alias ll='ls -l'; ll", "alias gs='git status'",
                  "ENV=way bash way/ok.sh", "hash -r", "hash git; git status", "source env/bin/activate && python way/ok.py", "export PATH=$PWD/env/bin:$PATH; python way/ok.py")),
                # strings that Python code puts together, and a plain string whose verb git does not know
                ((py("p='git'; os.system(p + ' push')"), py("p='git'; os.system(f'{p} push')"), py("subprocess.run(['gi' + 't', 'push'])"), py("g='git'; subprocess.run([g, 'push'])"), py("os.system(' '.join(['git', 'push']))"),
                  py("os.system('%s push' % 'git')"), py("os.system('{} push'.format('git'))"), py("os.system('git ship')"), py("subprocess.call('git ship', shell=True)"), "python3 - <<'E'\nimport os\np = 'git'\nos.system(p + ' push')\nE"),
                 (py("p='ls'; os.system(p + ' -l')"), py("g='git'; subprocess.run([g, 'log'])"), py("os.system('git status')"), py("print('git ship is no verb')"))),
                # git's own forms: an option that takes the next word, a value the line does not show, words from an input
                (("git branch --sort --sort made", "git branch --sort -l made", "git branch --format --contains made", "git branch -uorigin/x", "git branch --list --no-list made", "git tag --cleanup --sort made", "g=git; $g branch -D topic",
                  "r=main:topic; git fetch origin $r", 'git fetch origin "$r"', "r=main; r=$(cat x); git fetch origin $r", "git fetch origin $(cat x)", "echo . | xargs git checkout", "nice -n <1-9> git push"),
                 ("git branch --contains HEAD --sort=-committerdate", "git branch -vv", "git branch -r --merged main", "git tag -n5", "git tag --sort -v:refname", "git tag -l --sort -creatordate:iso 'v*'", "g=git; $g status", "r=main; git fetch origin $r", "for r in main dev; do git fetch origin $r; done",
                  "ls | xargs git log --", "nice -n 5 git status", "echo '<1-9>'"))):
            for cmd in refused:
                self.refused("Bash", {"command": cmd})
            for cmd in passes:
                self.assertEqual(run_guard("Bash", {"command": cmd}), (0, ""), cmd)

    def test_strings_that_python_code_puts_together_without_end(self):   # read as they stand, soon and without an error
        for text in ("".join("v%d = v%d + 'aaaaaaaaaa' + v%d\n" % (k, k - 1, k - 1) if k else "v0 = 'a'\n" for k in range(40)), "x = " + " + ".join(["'a'"] * 900) + "\n"):
            with open(os.path.join(ROOT, "sub", "long.py"), "w", encoding="utf-8") as f:
                f.write("import os\n" + text + "os.system('ls')\n")
            start = guard_seconds()
            self.assertEqual(run_guard("Bash", {"command": "python3 sub/long.py"}), (0, ""))
            self.assertLess(guard_seconds() - start, 5)

    def test_a_long_here_document_is_read_in_a_moment(self):   # each of its lines is a command to the check: nothing may be done once for each over the whole text
        body = "\n".join(f"x{i} = open('data/run{i}/out.json').read() + 'a/b/c'; y = x{i} / 2  # see src/mod{i}.py" for i in range(2000))
        t = guard_seconds()
        self.assertEqual(run_guard("Bash", {"command": "python3 - <<'EOT'\n" + body + "\nEOT"})[0], 0)
        self.assertLess(guard_seconds() - t, 10)


if __name__ == "__main__":
    unittest.main()
