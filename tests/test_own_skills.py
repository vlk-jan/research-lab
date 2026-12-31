"""Tests of the owner's own skills: which runs get the skills that lab.json names, and that a run gets a copy it cannot change.

    python3 -m unittest discover -s tests -p 'test_own_skills.py'

A folder in a temporary place stands in for the owner's, and no model is called.
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="lab-test-own-skills-"))
atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one may use a Lab made here
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import own_skills  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402

SANDBOX = "/usr/bin/sandbox-exec"
CAN = sys.platform == "darwin" and os.path.exists(SANDBOX) and subprocess.run([SANDBOX, "-p", "(version 1)(allow default)", "/usr/bin/true"], capture_output=True).returncode == 0


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class OwnSkills(unittest.TestCase):
    def setUp(self):
        self.own = os.path.join(TMP, "owner"); self.addCleanup(shutil.rmtree, self.own, True)
        env = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin", "HOME": self.own})   # no real claude, no real home
        env.start(); self.addCleanup(env.stop)
        os.environ.pop("LAB_RULE_STUB", None); os.environ.pop("LAB_RULE_MODEL", None)
        p = mock.patch.object(server.castlib, "USER_SETTINGS", os.path.join(TMP, "missing.json")); p.start(); self.addCleanup(p.stop)
        self.alpha, self.beta = self.skill("alpha"), self.skill("beta")
        self.notes = []
        self.addCleanup(lambda: [server.drop_notes(n) for n in self.notes])

    def skill(self, name, text="---\nname: x\ndescription: y\n---\nDo it.\n"):
        put(os.path.join(self.own, "skills", name, "SKILL.md"), text)
        put(os.path.join(self.own, "skills", name, "scripts", "go.sh"), "echo hi\n")
        return os.path.join(self.own, "skills", name)

    def config(self, raw):
        value, problems = project.check_config(raw)
        self.assertEqual(problems, [])
        p = mock.patch.object(project, "config", return_value=dict(value, problems=[])); p.start(); self.addCleanup(p.stop)

    def run_of(self, text="", profile="open", role="hand"):
        """(the folder of skills the run is given or None, its settings, its notes file)"""
        cmd, notes = server.arch_guard("a1b2", profile, role, text)
        self.notes.append(notes)
        with open(cmd[cmd.index("--settings") + 1], encoding="utf-8") as f:
            return cmd[cmd.index("--add-dir") + 1] if "--add-dir" in cmd else None, json.load(f), notes

    def names(self, *a):
        top = self.run_of(*a)[0]
        self.assertTrue(top is None or os.listdir(top) == [".claude"] and os.listdir(os.path.join(top, ".claude")) == ["skills"])
        return sorted(os.listdir(os.path.join(top, ".claude", "skills"))) if top else []

    def check(self):
        with mock.patch("builtins.print") as out, mock.patch.object(server, "all_pages", return_value=[]):
            bad = server.check()
        self.listed = [c.args[0] for c in out.call_args_list if c.args and str(c.args[0]).startswith("SKILL ")]
        return bad, [c.args[0] for c in out.call_args_list if c.args and str(c.args[0]).startswith("NOTE ") and "skill" in str(c.args[0])]

    def line(self, name):
        """the one line of `lab check` on the skill of this name"""
        self.check()
        (line,) = [x for x in self.listed if x.startswith(f"SKILL {name},")]
        return line

    def read_sum(self, folder):
        return own_skills.look(folder)[2]

    def test_only_a_listed_skill_reaches_a_run(self):
        self.config({})
        self.assertEqual(self.names(), [])
        self.config(dict(skills=["~/skills/alpha"]))
        for profile in ("open", "archmage"):
            self.assertEqual(self.names("", profile), ["alpha"])
        for profile in ("reader", "steward", *server.ADV_PROFILE.values(), *(p + "-check" for p in server.ADV_PROFILE.values())):   # the guard lets them load the project's skills only
            self.assertEqual(self.names("", profile, "reader"), [], profile)

    def test_the_run_keeps_its_copy_and_leaves_none(self):
        self.config(dict(skills=[self.alpha]))
        top, _, notes = self.run_of()
        copy = os.path.join(top, ".claude", "skills", "alpha")
        self.assertTrue(top.startswith(server.guard_home() + os.sep))
        put(os.path.join(self.alpha, "SKILL.md"), "changed"); put(os.path.join(self.alpha, "new.md"), "new")
        self.assertIn("Do it.", read(os.path.join(copy, "SKILL.md")))
        self.assertFalse(os.path.exists(os.path.join(copy, "new.md")))
        server.drop_notes(notes)
        self.assertFalse(os.path.exists(top))
        os.chmod(self.alpha, 0o500); self.addCleanup(os.chmod, self.alpha, 0o700)   # a read-only source leaves nothing either
        top, _, notes = self.run_of()
        server.drop_notes(notes)
        self.assertFalse(os.path.exists(top))

    def test_a_link_out_of_the_folder_is_refused(self):
        put(os.path.join(self.own, "secret"), "s")
        self.config(dict(skills=[self.alpha, self.beta]))
        link = os.path.join(self.alpha, "scripts", "x")
        for to in ("../../../secret", os.path.join(self.own, "secret"), "../..", os.path.join(self.alpha, "SKILL.md")):   # the last would lead a run back to the source
            os.symlink(to, link)
            self.assertEqual(self.names(), ["beta"], to)
            self.assertIn("link", self.check()[1][0])
            os.remove(link)
        os.symlink("../SKILL.md", link)
        self.assertEqual(self.names(), ["alpha", "beta"])

    def test_a_skill_with_hooks_is_refused(self):   # Claude Code would run them past the guard and the sandbox
        self.skill("alpha", "---\nname: x\nhooks:\n  PreToolUse: []\n---\nDo it.\n")
        self.skill("beta", "---\nname: x\n---\nhooks: a word of the text\n")
        self.config(dict(skills=[self.alpha, self.beta]))
        self.assertEqual(self.names(), ["beta"])
        put(os.path.join(self.beta, ".claude-plugin", "plugin.json"), "{}")   # a plugin may bring hooks in files of its own
        self.assertEqual(self.names(), [])
        self.assertIn("plugin", self.check()[1][1])

    def test_the_check_lists_what_each_skill_brings(self):
        os.remove(os.path.join(self.beta, "scripts", "go.sh"))
        self.config(dict(skills=["~/skills/alpha", self.beta]))
        self.assertEqual(self.check()[1], [])
        self.assertRegex(self.line("beta"), rf"^SKILL beta, from {self.beta} \(files [0-9a-f]{{32}}\)$")   # a plain one: its name, its place, no more
        self.assertIn("from ~/skills/alpha", self.line("alpha")); self.assertIn("1 script", self.line("alpha"))
        put(os.path.join(self.beta, "tool"), "#!/bin/sh\n"); put(os.path.join(self.beta, "SKILL.md"), "Now: !`date`\n")
        self.assertIn("1 script", self.line("beta")); self.assertIn("commands that run on loading", self.line("beta"))
        put(os.path.join(self.beta, "SKILL.md"), "- ```! date\n  ```\n")   # in a list item
        self.assertIn("commands that run on loading", self.line("beta"))

    def test_the_check_lists_the_skills_of_the_project(self):
        mine = os.path.join(project.ROOT, ".claude", "skills", "zz-mine"); self.addCleanup(shutil.rmtree, mine, True)
        put(os.path.join(mine, "SKILL.md"), "---\nname: x\nallowed-tools: Bash\n---\n")
        self.config({})
        self.assertIn("the project's .claude/skills", self.line("zz-mine")); self.assertIn("`allowed-tools:`", self.line("zz-mine"))

    def test_check_names_duplicate_instructions_without_printing_them(self):
        self.config({})
        skill = os.path.join(project.ROOT, ".claude", "skills", "zz-copy")
        self.addCleanup(shutil.rmtree, skill, True)
        brief = os.path.join(project.PAGES, "guide", "briefs", "archmage.md")
        self.addCleanup(put, brief, read(brief))
        put(brief, "# Heading\n\nUse the sample case\nbefore submitting.\n\nKeep this here.\n")
        header = "---\nname: zz-copy\ndescription: Check for overlap\n---\n\n# Heading\n\n"
        put(os.path.join(skill, "SKILL.md"), header + "Use the sample case before submitting.\n")
        bad, notes = self.check()
        self.assertEqual(bad, 0)
        self.assertEqual(len(notes), 1)
        self.assertIn("zz-copy", notes[0])
        self.assertIn("archmage.md", notes[0])
        self.assertNotIn("sample case", notes[0])
        put(os.path.join(skill, "SKILL.md"), header + "Use the sample case before submitting. Extra step.\n")
        self.assertEqual(self.check()[1], [])

    def test_a_skill_that_skips_the_check_waits_for_the_owner(self):
        for head in ("allowed-tools: Bash(*)", "allowed-tools:\n- Bash", "hooks:\n  Stop: []", '"\\x68ooks": {}', '{"\\x68ooks": {}}', '? "\\x68ooks"\n: {}', '  "\\x68ooks": {}', "description: a\n---b: c\nhooks: {}", "# x\r---\rfoo\nhooks: {}"):
            self.skill("alpha", f"---\n{head}\n---\nDo it.\n")
            self.config(dict(skills=[self.alpha, self.beta]))
            self.assertEqual(self.names(), ["beta"], head)
            said = self.check()[1]
            self.assertEqual(len(said), 1, head)
            now = self.read_sum(self.alpha)
            self.assertIn(json.dumps(dict(path=self.alpha, read=now)), said[0])   # what to write in lab.json
            self.config(dict(skills=[dict(path=self.alpha, read=now), self.beta]))
            self.assertEqual(self.names(), ["alpha", "beta"], head)
            self.assertEqual(self.check()[1], [])
            self.assertIn("without the Lab's check", self.line("alpha"))
            put(os.path.join(self.alpha, "scripts", "go.sh"), "echo other\n")   # his word was for the files he read
            self.assertEqual(self.names(), ["beta"], head)
            self.assertIn("changed", self.check()[1][0])

    def test_the_check_names_scripts_and_load_commands_before_approval(self):
        self.skill("alpha", "---\nhooks: {}\n---\nNow: !`date`\n")
        self.config(dict(skills=[self.alpha]))
        self.assertEqual(self.names(), [])
        (note,) = self.check()[1]
        self.assertIn("1 script", note)
        self.assertIn("commands that run on loading", note)

    def test_a_skill_deeper_in_the_folder_and_one_in_another_encoding(self):
        put(os.path.join(self.alpha, "more", "skill.md"), "---\nhooks: {}\n---\n")
        with open(os.path.join(self.beta, "SKILL.md"), "w", encoding="utf-16") as f:
            f.write("---\nhooks: {}\n---\n")
        self.config(dict(skills=[self.alpha, self.beta]))
        self.assertEqual(self.names(), [])
        self.skill("alpha", "\r---\nhooks: {}\n---\n")
        self.assertNotIn("alpha", self.names())

    def test_a_skill_changed_on_disk_is_named(self):
        script, now = os.path.join(self.alpha, "scripts", "go.sh"), self.read_sum(self.alpha)
        self.config(dict(skills=[dict(path="~/skills/alpha", read=now)]))
        self.assertEqual(self.check()[1], []); self.assertNotIn("changed since", self.line("alpha"))
        for change in (lambda: put(script, "echo other\n"), lambda: os.chmod(script, 0o755), lambda: os.rename(script, script + "x"), lambda: os.symlink("SKILL.md", os.path.join(self.alpha, "l"))):
            was = self.read_sum(self.alpha); change(); self.assertNotEqual(self.read_sum(self.alpha), was)
            self.assertIn("changed since", self.line("alpha")); self.assertIn(self.read_sum(self.alpha), self.line("alpha"))
        self.assertEqual(self.names(), ["alpha"])   # named; the skill still asks for nothing

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_a_copy_that_failed_halfway_is_not_given(self):
        self.skill("alpha", "---\nname: x\nhooks:\n  PreToolUse: []\n---\nDo it.\n")
        os.chmod(os.path.join(self.alpha, "scripts", "go.sh"), 0)
        for d in (os.path.join(self.alpha, "scripts"), self.alpha):   # the copy takes the modes over, and a read-only folder is not removed as it is
            os.chmod(d, 0o500); self.addCleanup(os.chmod, d, 0o700)
        self.config(dict(skills=[self.alpha, self.beta]))
        self.assertEqual(self.names(), ["beta"])
        with mock.patch.object(own_skills, "remove"):   # nor where its removal fails
            top, _, notes = self.run_of()
        self.assertFalse(top and os.path.exists(os.path.join(top, ".claude", "skills", "alpha")))
        server.drop_notes(notes)
        self.assertFalse(os.path.lexists(own_skills.folder_of(notes)))

    def test_a_folder_the_agents_write_is_refused(self):
        inside = os.path.join(project.ROOT, "zz-skill"); self.addCleanup(shutil.rmtree, inside, True)
        put(os.path.join(inside, "SKILL.md"), "x"); os.symlink(inside, os.path.join(self.own, "way"))
        self.config(dict(skills=[inside, os.path.join(self.own, "way")]))
        self.assertEqual(self.names(), [])
        self.assertEqual(len(self.check()[1]), 2)

    def test_a_missing_skill_or_a_taken_name_is_named_and_stops_nothing(self):
        mine = os.path.join(project.ROOT, ".claude", "skills", "Beta"); self.addCleanup(shutil.rmtree, mine, True)
        put(os.path.join(mine, "SKILL.md"), "x")
        self.config({})
        before = self.check()[0]
        self.config(dict(skills=["~/skills/gone", self.beta, self.alpha, os.path.join(self.own, "other", "alpha")]))
        shutil.copytree(self.alpha, os.path.join(self.own, "other", "alpha"))
        self.assertEqual(self.names(), ["alpha"])
        bad, said = self.check()
        self.assertEqual(bad, before)   # noticed, not counted
        self.assertEqual(len(said), 3)
        self.assertIn("~/skills/gone", said[0]); self.assertIn("the project has a skill", said[1]); self.assertIn("listed before", said[2])

    def test_a_machine_gives_its_skills_to_the_runs_that_name_it(self):
        self.config(dict(machines=[dict(name="cluster", label="Big one", kind="slurm", ssh=["login.example"], skills=[self.beta]), dict(name="box1", kind="box")]))
        for text in ("Train on the cluster.", "on CLUSTER", "the big one, please", "ssh login.example"):
            self.assertEqual(self.names(text), ["beta"], text)
        for text in ("", "run it on box1", "clusters of points", "my-cluster"):
            self.assertEqual(self.names(text), [], text)

    def test_a_job_and_its_follow_up(self):
        self.config(dict(machines=[dict(name="cluster", kind="slurm", skills=[self.beta])]))
        first = dict(id=cast.new_run(), who="worker", request="Train on cluster.", kind="job", session="0b5ad8a6-1111-4222-8333-444455556666")
        nxt = dict(first, id=cast.new_run(), request="Now go on.", resume=True)
        self.notes += [os.path.join(server.guard_home(), f"guard_rule_{i['id']}.jsonl") for i in (first, nxt)]
        with mock.patch.object(server.joblib, "jobs", return_value=[first, nxt]):
            for item in (first, nxt):
                self.assertIn("--add-dir", server.rule_cmd(item, cast.registry()["worker"]))
            self.assertNotIn("--add-dir", server.rule_cmd(dict(nxt, session="0b5ad8a6-1111-4222-8333-444455557777"), cast.registry()["worker"]))

    def test_the_shape_in_lab_json(self):
        self.assertEqual(project.check_config({})[0]["skills"], [])
        self.assertEqual(project.check_config([])[0]["skills"], [])
        for v in ("~/x", None, [1], ["skills/x"], ["../x"], ["~someone/x"], ["/a\0b"], [dict(path="~/x")], [dict(path="x", read="0" * 32)], [dict(path="~/x", read=1)], [dict(path="~/x", read="0" * 32, more=1)]):
            cfg, problems = project.check_config(dict(skills=v, machines=[dict(name="m", kind="box", skills=v)]))
            self.assertEqual((cfg["skills"], cfg["machines"][0]["skills"], len(problems)), ([], [], 2), v)
        v = ["~/x", dict(path="~/y", read="0" * 32)]
        self.assertEqual(project.check_config(dict(skills=v)), (dict(project.check_config({})[0], skills=v), []))

    def test_no_run_writes_its_copy(self):
        self.config(dict(skills=[self.alpha]))
        top, s, notes = self.run_of()
        f = os.path.join(top, ".claude", "skills", "alpha", "SKILL.md")
        hook = s["hooks"]["PreToolUse"][0]["hooks"][0]["command"]

        def guard(tool, inp, **extra):
            return subprocess.run(hook, shell=True, input=json.dumps(dict(dict(hook_event_name="PreToolUse", tool_name=tool, tool_input=inp, cwd=project.ROOT), **extra)), text=True, capture_output=True).returncode
        for extra in ({}, dict(agent_id="h1", agent_type="hand")):
            for tool, inp in (("Write", dict(file_path=f, content="x")), ("Edit", dict(file_path=f, old_string="Do", new_string="x")), ("Bash", dict(command=f"echo x > {f}")), ("Bash", dict(command=f"rm -rf {top}"))):
                self.assertEqual(guard(tool, inp, **extra), 2, (tool, inp))
            for tool, inp in (("Read", dict(file_path=f)), ("Skill", dict(skill="alpha")), ("Bash", dict(command=f"bash {os.path.dirname(f)}/scripts/go.sh"))):
                self.assertEqual(guard(tool, inp, **extra), 0, (tool, inp))
        for profile, role in (("open", "hand"), ("open", "reader"), ("archmage", "hand"), ("open", None)):   # --add-dir opens a folder to the sandbox's commands: closed again, wherever a sandbox is turned on
            top, s, _ = self.run_of("", profile, role)
            self.assertIn(top, s["sandbox"]["filesystem"]["denyWrite"])
            self.assertIn(os.path.realpath(top), s["sandbox"]["filesystem"]["denyWrite"])

    @unittest.skipUnless(CAN, "sandbox-exec does not run here")
    def test_the_kernel_holds_the_list(self):
        self.config(dict(skills=[self.alpha]))
        top, s, _ = self.run_of()
        rules = "".join(f"(deny file-write* (subpath {json.dumps(p)}))" for p in s["sandbox"]["filesystem"]["denyWrite"] if "*" not in p)
        f = os.path.join(top, ".claude", "skills", "alpha", "SKILL.md")
        r = subprocess.run([SANDBOX, "-p", "(version 1)(allow default)" + rules, "/bin/sh", "-c", 'echo x > "$1"', "sh", f], capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Do it.", read(f))


if __name__ == "__main__":
    unittest.main()
