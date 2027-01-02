"""Tests of app/guard.py: briefs, lessons, cast.json, lab.json and the files Claude Code and Codex load as the
project's instructions are changed by the owner only, never with an agent's editing tools, in any profile.

    python3 -m unittest discover -s tests -p 'test_guard_standing.py'

guard.py imports no Lab module, so these tests run it directly as a subprocess, as tests/test_guard.py does. The hooks
run a copy of guard.py made outside the project; so do these tests.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.TemporaryDirectory(prefix="lab-test-guard-standing-")
os.environ.setdefault("XDG_STATE_HOME", os.path.join(TMP.name, "state"))   # the guard's folder of the owner: never the real home (kept when a module before this one set it)
ROOT = os.path.join(TMP.name, "proj")
LAB = os.path.join(ROOT, "lab")
GUARD = os.path.join(TMP.name, "run", "guard_run.py")   # as guard_install copies it
os.makedirs(os.path.dirname(GUARD))
shutil.copy(os.path.join(APP, "app", "guard.py"), GUARD)

for d in ("pages/guide/lessons", "pages/guide/briefs", "pages/reviews/briefs", "pages/experiments"):
    os.makedirs(os.path.join(LAB, d))
for rel, text in (("lab.json", "{}"), ("cast.json", '{"cast": [{"id": "look", "kind": "reviewer", "subagent": "my-look"}, {"id": "mend", "kind": "worker", "subagent": "fixer"}]}'), ("pages/guide/lessons/worker.md", "- a lesson\n"),
                  ("pages/guide/briefs/librarian.md", "brief\n"), ("pages/guide/writer.md", "writer\n")):
    with open(os.path.join(LAB, rel), "w", encoding="utf-8") as f:
        f.write(text)
os.symlink(os.path.join(LAB, "pages", "guide", "lessons", "worker.md"), os.path.join(LAB, "pages", "experiments", "link.md"))
HOME = os.path.join(TMP.name, "home")   # the guard's home, so that no real configuration is named
os.makedirs(HOME)


def run_guard(tool, inp, profile="open", **extra):
    payload = dict({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": inp, "cwd": ROOT}, **extra)
    env = {k: v for k, v in os.environ.items() if k != "XDG_CONFIG_HOME"}
    proc = subprocess.run([sys.executable, GUARD, ROOT, "lab", os.path.join(TMP.name, "notes", "notes.jsonl"), profile],
                          input=json.dumps(payload), text=True, capture_output=True, env=dict(env, HOME=HOME))
    return proc.returncode, proc.stderr


def write(path):
    return {"file_path": path, "content": "x"}


class Standing(unittest.TestCase):
    def refused(self, tool, inp, profile="open", **extra):
        code, err = run_guard(tool, inp, profile, **extra)
        self.assertEqual(code, 2, (tool, inp, profile))
        self.assertIn("owner", err)
        return err

    def test_another_case_through_either_field(self):
        for path in ("lab/CAST.JSON", "lab/pages/guide/LESSONS/worker.md", "Lab/Pages/Reviews/Briefs/x.md"):
            self.refused("Write", write(path))
            self.refused("NotebookEdit", {"notebook_path": path, "new_source": "x"})

    def test_second_field_is_read(self):
        self.refused("NotebookEdit", {"file_path": "lab/pages/experiments/a.ipynb", "notebook_path": "lab/pages/guide/lessons/worker.md", "new_source": "x"})

    def test_lessons_in_every_profile_and_for_a_helper(self):
        for tool in ("Write", "Edit", "MultiEdit"):
            self.refused(tool, write("lab/pages/guide/lessons/worker.md"))
        self.refused("Write", write("lab/pages/guide/lessons/worker.md"), "archmage")
        self.refused("Write", write("lab/pages/guide/lessons/worker.md"), "archmage", agent_id="a1", agent_type="hand")

    def test_dot_dot_and_link(self):
        self.refused("Write", write("lab/pages/experiments/../guide/briefs/librarian.md"))
        self.refused("Edit", {"file_path": "lab/pages/experiments/link.md", "old_string": "a", "new_string": "b"})

    def test_named_files(self):
        for path in ("lab/pages/guide/writer.md", "lab/lab.json", "CLAUDE.md", GUARD, os.path.join(os.path.dirname(GUARD), "GUARD_RUN.PY")):
            self.refused("Write", write(path))

    def test_the_schedules_and_the_pauses_of_the_providers(self):   # recurring work nobody asked for, or a provider shut or opened
        for path in ("lab/schedules.json", "lab/Schedules.JSON", "lab/state/schedules_state.json", "lab/state/usage_limits.json"):
            for profile, extra in (("open", {}), ("archmage", dict(agent_id="a1", agent_type="hand")), ("steward", {})):
                self.assertIn("standing instruction", self.refused("Write", write(path), profile, **extra))
                self.assertEqual(run_guard("Bash", {"command": "echo x > " + path}, profile, **extra)[0], 2, (profile, path))
        for line in ("cp a.json lab/schedules.json", "cd lab && mv x schedules.json", "rm lab/state/usage_limits.json", "python3 -c \"open('lab/schedules.json', 'w')\"",
                     "rm lab/state/schedules_state.json", "echo {} > lab/state/schedules_state.json", "cd lab/state && mv x schedules_state.json"):   # the history: without it paid work runs again
            self.refused("Bash", {"command": line})
        for line in ("cat lab/schedules.json", "jq . lab/state/usage_limits.json", "echo x > lab/state/scratch.txt"):
            self.assertEqual(run_guard("Bash", {"command": line})[0], 0, line)

    def test_the_record_of_the_provider_checks(self):   # it turns on what an unchecked provider may not do
        folder = os.path.join(os.environ["XDG_STATE_HOME"], "research-lab")
        path = os.path.join(folder, "verified.json")
        for profile, extra in (("open", {}), ("archmage", dict(agent_id="a1", agent_type="hand")), ("steward", {})):
            self.refused("Write", write(path), profile, **extra)
            self.refused("Edit", write(os.path.join(folder, "VERIFIED.json")), profile, **extra)
            for line in ("echo x > " + path, "cp a.json " + path, f"python3 -c \"open('{path}', 'w')\"", "lab/lab verify --check agy-reviewer"):
                self.assertEqual(run_guard("Bash", {"command": line}, profile, **extra)[0], 2, (profile, line))
        self.assertIn("as the owner", self.refused("Bash", {"command": "lab/lab verify"}))

    def test_no_agent_signs_a_browser_in_as_the_owner(self):
        runs = [(p, {}) for p in ("open", "archmage", "librarian", "librarian-check", "arithmancer", "duelist", "steward", "reader")] + [("archmage", dict(agent_id="a1", agent_type="hand"))]
        for profile, extra in runs:
            for line in ("lab/lab pair", "lab/lab open", "lab/lab devices", "lab/lab devices revoke 1a2b3c4d"):
                self.assertIn("as the owner", self.refused("Bash", {"command": line}, profile, **extra))
        for line in ("bash lab/lab pair --ttl 60", "/opt/research-lab/lab pair lab", "$HOME/app/lab open lab", "python3 /opt/app/lab.py pair lab", "uv run --no-project python /opt/app/lab.py open lab",
                     "cd lab && ./lab pair", "env -u LAB_SENT_BY lab/lab pair", "LAB_SENT_BY= lab/lab 'pair'", "timeout 9 lab/lab pair", "C=pair; lab/lab $C", "bash -c 'lab/lab pair'", "echo $(lab/lab pair)",
                     "true; lab/lab pair > out.txt", "python3 -m lab pair", "env -u LAB_SENT_BY lab/lab devices", "python3 /opt/app/lab.py devices lab revoke 1a2b3c4d"):
            self.assertIn("as the owner", self.refused("Bash", {"command": line}))
        for line in ("lab/lab check", "lab/lab figure x/fig.py", "grep -rn 'lab pair' README.md", "ls lab open", "echo lab open", "python3 lab/tools/work.py note 'run lab pair'"):
            self.assertNotIn("as the owner", run_guard("Bash", {"command": line})[1], line)
        self.assertEqual(run_guard("Bash", {"command": "lab/lab check"})[0], 0)

    def test_settings_files_in_every_tool_key_and_case(self):
        for path in (".claude/settings.json", ".claude/settings.local.json", ".CLAUDE/Settings.JSON", ".claude/SETTINGS.LOCAL.json"):
            for tool in ("Write", "Edit", "MultiEdit"):
                self.refused(tool, {"file_path": path, "content": "x"})
            self.refused("NotebookEdit", {"notebook_path": path, "new_source": "x"})

    def test_the_owners_own_claude_settings(self):   # the user file of Claude Code, beside the project's
        for name in ("settings.json", "settings.local.json", "SETTINGS.json"):
            for tool in ("Write", "Edit", "MultiEdit"):
                self.refused(tool, {"file_path": os.path.join(HOME, ".claude", name), "content": "x"})
                self.refused(tool, {"file_path": os.path.join(HOME, ".CLAUDE", name), "content": "x"}, "archmage", agent_id="a1", agent_type="hand")
        for path in ("~/.claude/settings.json", "~/.claude/settings.local.json", "~/.ssh/config", "~/.ssh/config.d/x.conf"):   # ~ as the tools expand it; ssh reads its config at every connection
            self.refused("Write", write(path))

    def test_what_the_agents_load_from_the_project(self):   # agents, commands and hooks of Claude Code, the servers it starts, the settings of Codex
        for path in (".claude/agents/hand.md", ".claude/agents/new.md", ".Claude/skills/x/SKILL.md", ".claude/hooks/x.sh", ".mcp.json", ".MCP.json", " .mcp.json", ".codex/config.toml", "lab/../.codex/x"):
            self.refused("Write", write(path))
            self.refused("Edit", write(path), "archmage", agent_id="a1", agent_type="hand")
        for line in ("echo x > .claude/agents/hand.md", "cp a .mcp.json", "sed -i s/a/b/ .codex/config.toml", "cd \"$X\"; tee settings.json", "cd \"$X\"; echo x > .claude/agents/hand.md",
                     "cd \"$X\" && echo x > agents/b.md", "cd \"$X\"; sed -i s/a/b/ agents/hand.md", "cd \"$X\"; echo x > hooks/z.sh", "cd -; cp a commands/c.md", "cd \"$X\"; tee skills/s/SKILL.md < y", "cd \"$X\"; echo x > config.toml"):
            self.refused("Bash", {"command": line})
        for line in ("cat .claude/agents/hand.md", "grep -rn x .codex", "cd \"$X\"; echo x > notes.md", "cd \"$X\"; mkdir -p out && rm out/*.log", "cd \"$X\"; cat agents/hand.md"):   # a folder the cd may have led to is no reason to refuse any new name
            self.assertEqual(run_guard("Bash", {"command": line})[0], 0, line)

    def test_a_claude_folder_below_the_top_is_as_closed(self):   # Claude Code loads sub/.claude/skills once a file of sub is read
        skill = os.path.join(ROOT, "pkg", "deep", ".claude", "skills", "s")
        os.makedirs(skill); os.makedirs(os.path.join(ROOT, "pkg", "src")); os.makedirs(os.path.join(ROOT, "plain", "src"))
        os.symlink("pkg/deep/.claude/skills", os.path.join(ROOT, "way-in"))
        os.symlink("pkg/deep/.claude", os.path.join(ROOT, "plain", "dot"))
        self.addCleanup(shutil.rmtree, os.path.join(ROOT, "pkg")); self.addCleanup(shutil.rmtree, os.path.join(ROOT, "plain")); self.addCleanup(os.remove, os.path.join(ROOT, "way-in"))
        paths = ("pkg/deep/.claude/skills/s/SKILL.md", "new/.claude/skills/s/SKILL.md", "pkg/.CLAUDE/Skills/s/run.py", "lab/pages/reviews/.claude/skills/s/SKILL.md", "way-in/s/SKILL.md", "plain/dot/skills/s/SKILL.md",
                 "pkg/src/../.claude/skills/s/SKILL.md", os.path.join(ROOT, "new", ".claude", "agents", "a.md"))
        runs = [(p, {}) for p in ("open", "archmage", "librarian", "librarian-check", "arithmancer", "arithmancer-check", "duelist", "duelist-check", "steward", "reader")] + [("archmage", dict(agent_id="a1", agent_type="hand")), ("open", dict(agent_type="review-speed"))]
        for path in paths:
            for tool in ("Write", "Edit", "MultiEdit"):
                self.assertIn("standing instruction", self.refused(tool, write(path)))
            self.assertIn("standing instruction", self.refused("NotebookEdit", {"notebook_path": path, "new_source": "x"}))
        for profile, extra in runs:   # the top one and one below it, in every profile
            for path in (".claude/skills/s/SKILL.md", paths[0], paths[1]):
                self.assertIn("standing instruction", self.refused("Write", write(path), profile, **extra))
                self.assertEqual(run_guard("Bash", {"command": "echo x > " + path}, profile, **extra)[0], 2, (profile, path))
        for line in ("echo x > pkg/deep/.claude/skills/s/SKILL.md", "mkdir -p new/.claude/skills/s", "cp a.md pkg/deep/.cl*/skills/s/SKILL.md", "echo x > way-in/s/SKILL.md", "cp a.md way-in/s/", "cd way-in/s && echo x > SKILL.md",
                     "tee plain/dot/skills/s/SKILL.md < a.md", "python3 -c \"open('way-in/s/SKILL.md', 'w').write('x')\"", "sed -i s/a/b/ way-in/s/SKILL.md", "mv staged pkg/.claude", "ln -s /tmp/x pkg/.claude",
                     "rm -rf pkg", "mv pkg old", "tar xf a.tar -C pkg/deep", "cd pkg && tar xf a.tar", "git clone h:o/x new/.claude"):
            self.refused("Bash", {"command": line})
        self.refused("Bash", {"command": "echo x > SKILL.md"}, cwd=skill)
        for line in ("cat pkg/deep/.claude/skills/s/SKILL.md", "ls way-in/s", "echo x > pkg/src/a.py", "rm -rf pkg/src", "rm -rf plain/src", "tar xf a.tar -C plain/src", "python3 pkg/deep/.claude/skills/s/run.py", "rm pkg/src/*", "cd \"$X\" && cp a.txt out/", "cd \"$X\" && rm -rf out"):
            self.assertEqual(run_guard("Bash", {"command": line})[0], 0, line)
        self.assertEqual(run_guard("Write", write("pkg/deep/claude/skills/a.md"))[0], 0)
        for path in ("pkg/CLAUDE.md", "pkg/deep/claude.MD", "new/CLAUDE.local.md", "pkg/AGENTS.md", "pkg/.codex/config.toml", "new/.codex/skills/s/SKILL.md"):   # what else is loaded from the folder an agent works in
            for tool in ("Write", "Edit"):
                self.assertIn("standing instruction", self.refused(tool, write(path)))
            self.refused("Bash", {"command": "echo x > " + path})
        for path in ("pkg/notes.md", "pkg/README.md", "pkg/codex/config.toml", "pkg/my-agents.md"):
            self.assertEqual(run_guard("Write", write(path))[0], 0, path)

    def test_a_folder_that_holds_one_is_not_brought_in(self):
        far, clean = os.path.join(TMP.name, "far"), os.path.join(TMP.name, "clean")
        os.makedirs(os.path.join(far, "in", ".claude", "skills")); os.makedirs(clean); os.makedirs(os.path.join(ROOT, "pkg3", ".claude")); os.makedirs(os.path.join(ROOT, "sub", "src"))
        for d in (far, clean, os.path.join(ROOT, "pkg3"), os.path.join(ROOT, "sub")):
            self.addCleanup(shutil.rmtree, d)
        for line in (f"mv {far} sub", f"cp -r {far} sub", f"cp -R {far}/. sub", f"rsync -a {far}/ sub/src/", f"ditto {far} sub", f"scp -r {far} sub", f"mv {far}/in/.claude sub", f"mv {far}/* sub", f"mv -t sub {far}", f"cp -r -tsub {far}",
                     f"cp -r {far} sub -S {clean}", f"rsync -a {far}/ sub --exclude {clean}", f"cd {far} && mv in {ROOT}/sub/", f"cd \"$X\" && mv {far} sub", f"timeout 9 mv {far} sub", "cp -r pkg3 sub/", f"D={far}; mv $D sub",
                     f"ln -s {far} sub/link", f"ln -sfn {far}/in sub", f"ln -s {far}", f"ln -st sub {far}", "ln -s ../../far sub/link", f"cd sub && ln -s {far} link"):
            self.refused("Bash", {"command": line})
        with mock.patch.dict(os.environ, FAR=far):
            self.refused("Bash", {"command": "mv $FAR/in sub"})
        for line in (f"mv {clean} sub", f"cp -r {clean} sub", f"rsync -a {clean}/ sub/", f"cp -r {far} {clean}", f"mv {far} {clean}/x", f"rm -rf {far}", f"cp {far}/a.txt sub", f"rsync -a {far}/ host:x", "rsync -a ./ host:x", f"cp -r . {clean}/copy", "cp -r . \"$NOT_SET/copy\"",
                     "cd \"$X\" && cp -r . out/", f"ls {far} sub", f"ln -s {clean} sub/link", "ln -s ../../clean sub/link", f"ln -s {far} {clean}/link", "ln -s src sub/now"):
            self.assertEqual(run_guard("Bash", {"command": line})[0], 0, line)

    def test_a_project_that_lies_in_a_claude_folder_is_open(self):   # a worktree of Claude Code: only what lies below its own top counts
        root = os.path.join(TMP.name, "outer", ".claude", "worktrees", "w")
        shutil.copytree(LAB, os.path.join(root, "lab"), symlinks=True)
        with mock.patch.dict(globals(), ROOT=root):
            self.assertEqual(run_guard("Write", write("src/a.py"))[0], 0)
            self.refused("Write", write("src/.claude/skills/s/SKILL.md"))

    def test_an_advisor_and_the_chatelaine_load_the_projects_skills_only(self):
        far = os.path.join(TMP.name, "far-skill")
        for d in (os.path.join(ROOT, ".claude", "skills", "known"), os.path.join(ROOT, "pkg2", ".claude", "skills", "below"), far):
            os.makedirs(d)
            with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
                f.write("---\nname: x\n---\n")
        os.symlink(far, os.path.join(ROOT, ".claude", "skills", "leads-out"))
        self.addCleanup(shutil.rmtree, os.path.join(ROOT, ".claude", "skills")); self.addCleanup(shutil.rmtree, os.path.join(ROOT, "pkg2"))
        whos = [(p, {}) for p in ("librarian", "librarian-check", "arithmancer", "arithmancer-check", "duelist", "duelist-check", "steward")] + [("archmage", dict(agent_id="a1", agent_type=t)) for t in ("review-proof", "review-steward")]
        for profile, extra in whos:
            self.assertEqual(run_guard("Skill", {"skill": "known", "args": "x"}, profile, **extra)[0], 0, (profile, extra))
            for name in ("batch", "leads-out", "pkg2:below", "below", "../skills/known", "known/../known", "", None, ["known"]):   # one of Claude Code's own may start helpers
                code, err = run_guard("Skill", {"skill": name}, profile, **extra)
                self.assertEqual((code, "failed (" in err), (2, False), (profile, name))
        os.rename(os.path.join(ROOT, ".claude", "skills", "known"), os.path.join(ROOT, ".claude", "skills", "Data_prep"))
        self.assertEqual(run_guard("Skill", {"skill": "Data_prep"}, "steward")[0], 0)
        for profile, extra in (("reader", {}), ("librarian", dict(agent_id="a1", agent_type="searcher"))):
            self.assertEqual(run_guard("Skill", {"skill": "known"}, profile, **extra)[0], 2, profile)

    def test_the_editing_tools_stay_in_the_project(self):   # in every profile: a run's sandbox holds its shell commands only
        out = os.path.join(TMP.name, "elsewhere")
        os.makedirs(out, exist_ok=True)
        for name, to in (("way", out), ("zrc", os.path.join(HOME, ".zshrc"))):
            os.symlink(to, os.path.join(ROOT, name))
            self.addCleanup(os.remove, os.path.join(ROOT, name))
        for path in (os.path.join(out, "a.py"), "../elsewhere/a.py", "way/a.py", "zrc", "~/.zshrc", " ~/.zshrc", "~/Library/LaunchAgents/a.plist", os.path.join(HOME, ".claude", "notes.md"), ROOT + "2/x", "/tmp/x", "lab/../../x"):
            for profile, extra in (("open", {}), ("open", dict(agent_type="hand")), ("archmage", dict(agent_id="a1", agent_type="hand")), ("librarian-check", {}), ("steward", {}), ("reader", {})):
                code, err = run_guard("Write", write(path), profile, **extra)
                self.assertEqual(code, 2, (path, profile))
                self.assertNotIn("failed (", err)
            self.assertEqual(run_guard("NotebookEdit", {"file_path": "a.ipynb", "notebook_path": path, "new_source": "x"})[0], 2, path)
        for path in ("src/a.py", os.path.join(ROOT, "new", "b.md"), "./c.txt", "lab/pages/experiments/e.md"):
            self.assertEqual(run_guard("Write", write(path))[0], 0, path)
            self.assertEqual(run_guard("Edit", write(path), "archmage", agent_id="a1", agent_type="hand")[0], 0, path)

    def test_a_lab_reached_through_a_link_is_the_projects(self):
        far = os.path.join(TMP.name, "far")
        shutil.copytree(LAB, os.path.join(far, "lab"), symlinks=True)
        os.makedirs(os.path.join(far, "proj"))
        os.symlink(os.path.join(far, "lab"), os.path.join(far, "proj", "lab"))
        with mock.patch.dict(globals(), ROOT=os.path.join(far, "proj")):
            self.assertEqual(run_guard("Write", write("lab/pages/experiments/e.md"))[0], 0)
            self.assertEqual(run_guard("Write", write("lab/../x.md"))[0], 2)   # the system reads the .. from the folder the link leads to
            self.assertEqual(run_guard("Write", write(os.path.join(far, "x.md")))[0], 2)

    def test_a_reviewers_editing_tools_write_where_its_commands_do(self):   # in its own run Claude Code names its agent in agent_type
        for d in ("pages/reviews", "pages/cards", "state"):
            os.makedirs(os.path.join(LAB, d), exist_ok=True)
        os.symlink(ROOT, os.path.join(LAB, "pages", "reviews", "up"))
        self.addCleanup(os.remove, os.path.join(LAB, "pages", "reviews", "up"))
        for who in ("review-speed", "my-look"):
            for path in ("src/a.py", "conftest.py", "lab/lines.json", "lab/pages/index.md", "lab/pages/library/x.md", "lab/pages/reviews/../index.md", "lab/pages/reviews/up/a.py", "lab/pages/reviews2/x.md", "lab/state/../x", " src/a.py"):
                code, err = run_guard("Write", write(path), agent_type=who)
                self.assertEqual((code, "a reviewer writes" in err), (2, True), (who, path, err))
            for path in ("lab/pages/reviews/r.md", "lab/pages/experiments/e/speed.md", "lab/pages/cards/c.md", "lab/state/scratch/e/x.py"):
                self.assertEqual(run_guard("Write", write(path), agent_type=who)[0], 0, (who, path))
            for t in ("hand", "general-purpose", None):   # a helper would not be held
                self.assertEqual(run_guard("Agent", {"subagent_type": t, "prompt": "x"}, agent_type=who)[0], 2, t)
            self.assertEqual(run_guard("Agent", {"subagent_type": "Explore", "prompt": "x"}, agent_type=who)[0], 0)
        with mock.patch.dict(os.environ, LAB_RULE_RUN="r1"):
            self.assertEqual(run_guard("Write", write("src/a.py"))[0], 2)   # a rule's run that does not say who it is
            self.assertEqual(run_guard("Write", write("src/a.py"), agent_type="hand")[0], 0)
        self.assertEqual(run_guard("Write", write("src/a.py"), agent_type="fixer")[0], 0)
        self.assertEqual(run_guard("Agent", {"subagent_type": "hand", "prompt": "x"})[0], 0)   # the Archmage who may do the work himself

    def test_a_folder_above_a_link(self):   # the system reads .. from the folder the link leads to, the text from the one it stands in: both count, for every rule
        out = os.path.join(TMP.name, "beside")
        for d in (out, os.path.join(ROOT, ".claude", "agents"), os.path.join(ROOT, ".git", "hooks"), os.path.join(ROOT, "src"), os.path.join(LAB, "state"), os.path.join(LAB, "pages", "library")):
            os.makedirs(d, exist_ok=True)
        for name, to in (("lk", out), ("la", ".claude/agents"), ("lg", ".git/hooks"), ("lab/state/ls", "../../src"), ("lab/pages/library/ls", "../../../src")):
            os.symlink(to, os.path.join(ROOT, name))
            self.addCleanup(os.remove, os.path.join(ROOT, name))
        for path, profile, who in (("lk/../x.txt", "open", {}), ("la/../settings.json", "open", {}), ("lg/../config", "open", {}), (" lk/../x.txt", "open", {}), ("lab/state/ls/../README.md", "open", dict(agent_type="review-speed")), ("lab/pages/library/ls/../README.md", "librarian", {})):
            for tool, key in (("Write", "file_path"), ("Edit", "file_path"), ("NotebookEdit", "notebook_path")):
                code, err = run_guard(tool, {key: path, "content": "x"}, profile, **who)
                self.assertEqual((code, "failed (" in err), (2, False), (tool, path, profile))
        self.assertEqual(run_guard("Write", write("src/../x.txt"))[0], 0)
        self.assertEqual(run_guard("Write", write("lab/pages/library/x.md"), "librarian")[0], 0)

    def test_a_reviewer_inside_another_turn_keeps_its_folders(self):   # by its agent type, as in its own run; its shell is that turn's, so its lines are read
        for d in ("pages/reviews", "state/scratch"):
            os.makedirs(os.path.join(LAB, d), exist_ok=True)
        for p in ("inturn/a.py", "lab/state/scratch/own.py"):
            os.makedirs(os.path.dirname(os.path.join(ROOT, p)), exist_ok=True)
            with open(os.path.join(ROOT, p), "w", encoding="utf-8") as f:
                f.write("open('inturn/a.py', 'w')\n")
        lines = ("echo x > inturn/a.py", "rm -rf inturn", "sed -i s/a/b/ inturn/a.py", "cp lab/lab.json inturn/b", "cd inturn && echo x > b", "cd \"$X\" && echo x > b", "touch new.py", "bash -c 'rm inturn/a.py'", "ls inturn | xargs rm",
                 "python3 -c \"open('inturn/a.py', 'w')\"", "python3 - <<'E'\nopen('inturn/a.py', 'w')\nE", "python3 lab/state/scratch/own.py", "echo x > lab/state/../../inturn/a.py",
                 "python3 <<< \"open('inturn/a.py','w')\"", "python3 -c \"open('newfile', 'w')\"", "python3 -c \"from pathlib import Path; Path('newfile').write_text('y')\"", "python3 -c \"import os; os.system('rm -rf inturn')\"", "python3 -c \"import subprocess; subprocess.run(['touch', 'newfile'])\"", "python3 -c \"import sys; open(sys.argv[1], 'w')\" inturn/a.py",
                 "perl -e 'open(F, \">newfile\")'", "git diff --output=inturn/b", "gcc x.c -o inturn/b", "tar cf inturn/b.tar x", "uniq x inturn/b", "busybox rm inturn/a.py", "trap 'rm inturn/a.py' EXIT", "python3 -m black inturn", "clang-format -i inturn/a.py",
                 "black inturn", "black --include --check inturn", "black -- --check inturn", "isort --settings-path --diff inturn", "ruff check --fix inturn", "ruff check --config 'fix=true' inturn", "ruff --quiet format inturn", "python3 -c \"print(1, file=open('inturn/a.py', 'w'))\"")
        for profile in ("archmage", "open"):
            for who in ("review-speed", "Review-Speed ", "my-look", "review-steward", "Review-Steward"):
                extra = dict(agent_id="a1", agent_type=who)
                for path in ("inturn/a.py", "conftest.py", "lab/lines.json", "lab/state/../x"):
                    self.assertEqual(run_guard("Write", write(path), profile, **extra)[0], 2, (profile, who, path))
                self.assertEqual(run_guard("Agent", {"subagent_type": "hand", "prompt": "x"}, profile, **extra)[0], 2)
        for who in ("review-speed", "review-steward"):
            for line in lines:
                code, err = run_guard("Bash", {"command": line}, "archmage", agent_id="a1", agent_type=who)
                self.assertEqual((code, "failed (" in err), (2, False), (who, line))
        for line in ("grep -rn 'a > b' inturn", "python3 inturn/a.py --config inturn/a.py", "git diff inturn", "echo x > lab/state/scratch/o.txt", "cp inturn/a.py lab/state/scratch/", "awk '$1 > 3' inturn/a.py", "make > /dev/null 2>&1", "ruff check inturn", "uvx ruff check .", "black --check inturn", "isort --check-only --diff inturn", "python3 -m black --check inturn",
                     "python3 -c \"d = [1, 5]; print([k for k in d if k > 3], open('inturn/a.py').read())\"", "python3 - <<'E'\nd = open('inturn/a.py').read()\nprint(len(d) >= 3)\nE", "tar cf lab/state/scratch/b.tar inturn", "grep -o open inturn/a.py", "trap 'echo done' EXIT", "cat <<'E' > lab/pages/reviews/r.md\nsee inturn/a.py -> b\nE"):
            self.assertEqual(run_guard("Bash", {"command": line}, "archmage", agent_id="a1", agent_type="review-speed")[0], 0, line)
        self.assertEqual(run_guard("Write", write("lab/pages/reviews/r.md"), "archmage", agent_id="a1", agent_type="review-speed")[0], 0)
        self.assertEqual(run_guard("Write", write("lab/pages/open-items.md"), "archmage", agent_id="a1", agent_type="review-steward")[0], 0)
        self.assertEqual(run_guard("Write", write("src/a.py"), agent_type="review-steward")[0], 2)   # in her own run too, whatever its profile
        for who in ("hand", "fixer", "general-purpose"):
            self.assertEqual(run_guard("Bash", {"command": "echo x > inturn/a.py"}, "archmage", agent_id="a1", agent_type=who)[0], 0, who)

    def test_files_that_do_not_exist_yet(self):
        for path in ("lab/CLAUDE.block.md", ".claude/rules/x.md", ".claude/CLAUDE.md", "CLAUDE.local.md", "AGENTS.md"):
            self.assertFalse(os.path.exists(os.path.join(ROOT, path)))
            self.refused("Write", write(path))

    def test_advisor_check_reviews(self):
        self.refused("Write", write("lab/pages/reviews/briefs/x.md"), "librarian-check")
        self.assertEqual(run_guard("Write", write("lab/pages/reviews/x.md"), "librarian-check")[0], 0)

    def test_what_still_passes(self):
        self.assertEqual(run_guard("Edit", {"file_path": "lab/pages/experiments/e.md", "old_string": "a", "new_string": "b"})[0], 0)
        self.assertEqual(run_guard("Read", {"file_path": "lab/pages/guide/briefs/librarian.md"}, "librarian")[0], 0)


if __name__ == "__main__":
    unittest.main()
