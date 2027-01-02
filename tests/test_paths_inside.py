"""Tests that a path or an id the Lab reads from its own state files stays inside the project: a check, a queue entry
or a session id written by hand with a way out makes the server write, copy, read into a prompt or remove nothing
outside, and the check or the entry says why.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-paths-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

C = server.checklib
SECRET = "the secret words stay here.\n"
REFUSED = "Refused: the file of this check lies outside the project or is one that only the owner changes."


class PathsInside(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp(prefix="outside-", dir=os.path.dirname(project.ROOT))   # beside the project
        self.addCleanup(shutil.rmtree, self.out, True)
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin", "XDG_STATE_HOME": os.path.join(self.out, "state")}); p.start(); self.addCleanup(p.stop)   # no real claude, nothing in the real home
        p = mock.patch.object(server, "tell", lambda *a, **k: None); p.start(); self.addCleanup(p.stop)
        self.secret = os.path.join(self.out, "secret.txt")
        with open(self.secret, "w", encoding="utf-8") as f:
            f.write(SECRET)
        self.rel = os.path.relpath(self.secret, project.ROOT)   # ../outside-.../secret.txt

    def check(self, kind, **kw):
        c = C.new(kind, **kw)
        self.addCleanup(lambda: (os.remove(C.path(c["id"])), shutil.rmtree(os.path.join(C.DIR, c["id"]), True)))
        return c

    def text(self, apply, target=None, **kw):
        return self.check("text", **dict(dict(who="editor", target=target or self.rel, page=None, scope="file", because="a test", apply=apply, tex=False, applied=[], proposed=[], passages=[],
                          findings=[dict(k=1, round=1, kind="mechanical", old="secret", new="open", where="the secret words", rule="r")], rounds=[dict(n=1, rule_run="none", opened=time.time())], round=1), **kw))

    def unchanged(self):
        self.assertEqual(open(self.secret, encoding="utf-8").read(), SECRET)

    def test_a_file_with_a_second_name_is_not_read(self):
        f = os.path.join(project.STATE, "paths-twin.txt")
        os.link(self.secret, f); self.addCleanup(lambda: os.path.exists(f) and os.remove(f))
        self.assertIsNone(server.read_inside(f, project.STATE))
        os.remove(f)
        with open(f, "w", encoding="utf-8") as fh:
            fh.write("own")
        self.assertEqual(server.read_inside(f, project.STATE), b"own")

    # ---- the Scribe
    def test_round1_changes_no_file_outside(self):
        for apply in (True, False):
            c = self.text(apply)
            with mock.patch.object(server, "run_ruling", return_value={}):
                server.text_round1(c)
            self.unchanged()
            f = C.load(c["id"])["findings"][0]
            self.assertEqual((f["status"], f["why"]), ("refused", "the file of this check lies outside the project or is one that only the owner changes, so nothing was changed"))
            self.assertEqual(C.load(c["id"])["proposed"], [])

    def test_the_lab_folder_and_git_are_refused_for_a_prepared_change(self):
        for t in (f"{project.LABREL}/lab.json", f"{project.LABREL.upper()}/state/rules.json", ".git/config", ".GIT/config", "docs/.claude/skills/s/SKILL.md", "/etc/hosts", f"{project.LABREL}/pages/../state/x"):
            self.assertIsNone(server.check_file(dict(target=t, apply=False)), t)
        os.makedirs(os.path.join(project.ROOT, "docs-nested", ".claude")); self.addCleanup(shutil.rmtree, os.path.join(project.ROOT, "docs-nested"))
        os.symlink(".claude", os.path.join(project.ROOT, "docs-nested", "way"))
        self.assertIsNone(server.check_file(dict(target="docs-nested/way/skills/s/SKILL.md", apply=False)))
        self.assertIsNone(server.check_file(dict(target="report.tex\0", apply=False)))
        self.assertIsNone(server.check_file(dict(target="report.tex", apply=True)))   # a fix is applied to a page only
        self.assertEqual(server.check_file(dict(target="report.tex", apply=False)), os.path.join(project.ROOT, "report.tex"))
        link = os.path.join(project.ROOT, "paths-link")
        os.symlink(self.out, link); self.addCleanup(os.remove, link)
        self.assertIsNone(server.check_file(dict(target="paths-link/secret.txt", apply=False)))

    def test_the_projects_venv_is_never_the_file_of_a_check(self):
        for t in (".venv/bin/tool", ".venv/pyvenv.cfg", ".VENV/lib/x.pth", "src/../.venv/x"):
            for apply in (True, False):
                self.assertIsNone(server.check_file(dict(target=t, apply=apply)), (t, apply))
        venv, out = os.path.join(project.ROOT, ".venv"), os.path.join(project.ROOT, "paths-env")
        os.mkdir(out); self.addCleanup(os.rmdir, out)
        os.symlink("paths-env", venv); self.addCleanup(os.remove, venv)
        self.assertIsNone(server.check_file(dict(target="paths-env/x.pth", apply=False)))   # the folder it leads to
        self.assertTrue(server.check_file(dict(target="docs/venv.md", apply=False)))

    def test_a_standing_instruction_is_never_the_file_of_a_check(self):
        L = project.LABREL
        for t in (f"{L}/pages/guide/briefs/hand.md", f"{L}/pages/guide/lessons/hand.md", f"{L}/pages/reviews/briefs/editor.md", f"{L}/pages/guide/writer.md", f"{L}/pages/GUIDE/Writer.md", f"{L}/cast.json", "CLAUDE.md",
                  "claude.local.md", "AGENTS.md", ".claude/settings.json", ".claude/rules/x.md"):
            for apply in (True, False):
                self.assertIsNone(server.check_file(dict(target=t, apply=apply)), (t, apply))
        self.assertIsNone(server.check_file(dict(target=f"{L}/pages/guide/notation.md", apply=True)))
        self.assertTrue(server.check_file(dict(target=f"{L}/pages/guide/writing.md", apply=False)))   # the owner's click on the change he sees
        link = os.path.join(project.PAGES, "paths-guide.md")
        os.symlink(os.path.join("guide", "writer.md"), link); self.addCleanup(os.remove, link)
        self.assertIsNone(server.check_file(dict(target=os.path.relpath(link, project.ROOT), apply=True)))

    def test_no_check_changes_the_bars_or_the_setup(self):
        d = os.path.join(project.PAGES, "experiments", "paths-bars"); os.makedirs(d); self.addCleanup(shutil.rmtree, d)
        page, body = os.path.join(d, "index.md"), "# One\n\nThe lead here.\n\n## Bars\n\n- at least 5 units\n\n## Setup\n\nThe small machine.\n\n## Results\n\nThe rezult stands.\n"
        rel, watched = os.path.relpath(page, project.ROOT), mock.patch.object(server, "watch_seen", lambda f: None)
        watched.start(); self.addCleanup(watched.stop)

        def fresh(**kw):
            with open(page, "w", encoding="utf-8") as f:
                f.write(body)
            return self.text(kw.pop("apply", True), target=rel, **kw)
        for old, new in (("at least 5", "at least 4"), ("small machine", "large machine"), ("The lead here.", "The lead.\n\n## Bars\n\n- at least 1 unit")):
            c = fresh()
            self.assertEqual(server.text_change(c, old, new, "mechanical", 1), ("refused", server.BARS))
            c = fresh(applied=[dict(k=1, before=new, after=old, before_ctx=new, after_ctx=old, t=1)])
            self.assertIn(server.BARS, server.text_actions.save(c["id"], "undo", 1, None).get("error", ""))
            c = fresh(apply=False, state="closed", proposed=[dict(before=old, after=new)])
            self.assertIn(server.BARS, server.text_actions.save(c["id"], "apply", None, None).get("error", ""))
            self.assertEqual(open(page, encoding="utf-8").read(), body)
        for name in ("experiments", "EXPERIMENTS", "experiment\u017f"):   # the last with a long s, the same letter on a Mac volume
            other = os.path.join(project.PAGES, name, "paths-bars", "index.md")
            if os.path.exists(other):
                c = fresh(); c["target"] = os.path.relpath(other, project.ROOT)
                self.assertEqual(server.text_change(c, "at least 5", "at least 4", "mechanical", 1), ("refused", server.BARS), name)
                self.assertEqual(server.rw_refusal(name + "/paths-bars/index.md", "at least 5", "at least 4")[0], server.BARS, name)
                self.assertEqual(open(page, encoding="utf-8").read(), body)
        c = fresh()
        self.assertEqual(server.text_change(c, "rezult", "result", "mechanical", 1), ("applied", ""))
        self.assertEqual(server.text_actions.save(c["id"], "undo", 1, None), dict(ok=True))
        self.assertEqual(open(page, encoding="utf-8").read(), body)

    def test_writer_is_not_started_on_a_file_outside(self):
        c = self.text(False, state="writer", passages=[dict(k=1, finding=1, where="the secret words", rule="r", aim="a")])
        calls = []
        with mock.patch.object(server.subprocess, "run", side_effect=lambda *a, **k: calls.append(a) or subprocess.CompletedProcess(a, 1, "", "")):
            server.text_writer(c["id"])
        self.assertEqual(calls, [])
        c = C.load(c["id"])
        self.assertEqual((c["state"], c["note"]), ("failed", REFUSED))

    def test_round2_places_nothing_outside(self):
        c = self.text(True, state="again", passages=[dict(k=1, finding=1, where="the secret words", rule="r", aim="a", rewrite="the open words")])
        server.text_round2(c)
        self.unchanged()
        c = C.load(c["id"])
        self.assertEqual((c["state"], c["note"]), ("failed", REFUSED))

    def test_round2_reads_no_target_swapped_to_outside(self):
        page = os.path.join(project.PAGES, "paths-round2.md")
        with open(page, "w", encoding="utf-8") as f:
            f.write("The first passage here.\n\nThe second passage here.\n")
        self.addCleanup(os.remove, page)
        c = self.text(True, target=os.path.relpath(page, project.ROOT), state="again", passages=[
            dict(k=k, finding=1, where=f"The {w} passage here.", rule="r", aim="a", rewrite=f"The {w} passage now.") for k, w in ((1, "first"), (2, "second"))])
        change, read, seen = server.text_change, server.read_text, []

        def swap(cur, *a):   # the check file is changed between the passages: its target now names a file outside
            r = change(cur, *a)
            C.change(c["id"], lambda d: d.update(target=self.rel))
            return r
        with mock.patch.object(server, "text_change", side_effect=swap), mock.patch.object(server, "read_text", side_effect=lambda f: seen.append(os.path.realpath(f)) or read(f)), \
                mock.patch.object(server, "watch_seen", lambda f: None):   # the watch rule's file of the shared test Lab stays as it is
            server.text_round2(c)
        self.assertNotIn(os.path.realpath(self.secret), seen)
        self.unchanged()
        c = C.load(c["id"])
        self.assertEqual((c["state"], c["note"]), ("failed", REFUSED))
        self.assertEqual(open(page, encoding="utf-8").read(), "The first passage now.\n\nThe second passage here.\n")

    def test_writer_sources_stay_inside(self):
        f = os.path.join(server.STATE, "writer_sources.json")
        kept = open(f, encoding="utf-8").read() if os.path.exists(f) else None
        self.addCleanup(lambda: server.castlib.write_atomic(f, kept) if kept is not None else os.remove(f))
        draft = os.path.join(server.STATE, "drafts", "paths-test.md")
        os.makedirs(os.path.dirname(draft), exist_ok=True)
        with open(draft, "w", encoding="utf-8") as fh:
            fh.write("an honest draft with its words\n")
        self.addCleanup(os.remove, draft)
        own = os.path.join(server.STATE, "paths-own.md")   # in the state folder, but no draft
        with open(own, "w", encoding="utf-8") as fh:
            fh.write("the own words\n")
        self.addCleanup(os.remove, own)
        server.castlib.write_atomic(f, json.dumps({self.secret: dict(task="out", sources=[self.rel], t=2), own: dict(task="own", sources=[], t=3), draft: dict(task="in", sources=[self.rel, f"{project.LABREL}/lab.json"], t=1)}))
        self.assertEqual(server.writer_sources("the secret words"), (None, []))
        self.assertEqual(server.writer_sources("the own words"), (None, []))
        self.assertEqual(server.writer_sources("an honest draft"), ("in", [f"{project.LABREL}/lab.json"]))

    # ---- the Arithmancer
    def test_second_derivation_sends_nothing_from_outside(self):
        c = self.check("proof", who="proof", target=self.rel, page=None, scope="file", because="a test", report=True, state="second", symbols=[], second=[],
                       equations=[dict(k=1, label="(1)", written="secret", derived="secret", agrees=True, note="")], rounds=[dict(closed=time.time())])
        sent = []
        with mock.patch.object(server, "second_json", side_effect=lambda *a: sent.append(a) or (None, 0, 0, "no", None)), \
                mock.patch.object(server.castlib, "second_model", return_value=dict(family="claude", model="m")), mock.patch.object(server.castlib, "family_problem", return_value=None):
            server.second_derivation(c["id"])
        self.assertEqual(sent, [])
        c = C.load(c["id"])
        self.assertEqual((c["state"], c["note"]), ("failed", REFUSED))

    # ---- the Painter
    def pictures(self, specs, before=None):
        c = self.check("look", who="viewer", look="figure", page=None, target=None, because="a test", specs=specs, script=None, pictures=[], state="pictures")
        if before:
            before(c)
        shots, runs = [], []
        with mock.patch.object(server, "shoot", side_effect=lambda url, *a: shots.append(url) or "no picture"), mock.patch.object(server, "page_height", side_effect=lambda url, w: shots.append(url) or 100), \
                mock.patch.object(server.shutil, "which", side_effect=lambda n: "/usr/bin/" + n), mock.patch.object(server.subprocess, "run", side_effect=lambda a, **k: runs.append(a) or subprocess.CompletedProcess(a, 1)):
            pics, notes = server.take_pictures(c["id"], 1)
        return c, pics, notes, shots, runs

    def test_pictures_take_nothing_outside(self):
        for n in ("a.png", "a.pdf"):
            with open(os.path.join(self.out, n), "wb") as f:
                f.write(b"SECRETPICTURE")
        o = os.path.relpath(self.out, project.ROOT)
        specs = [dict(kind="image", ref=f"{o}/a.png", what="i"), dict(kind="pdf", ref=f"{o}/a.pdf", what="p"), dict(kind="shot", ref="@other.example/x", what="s"),
                 dict(kind="shot", ref="//other.example/x", what="s2"), dict(kind="page", ref="x", what="g")]
        c, pics, notes, shots, runs = self.pictures(specs)
        d = os.path.join(C.DIR, c["id"])
        for root, _, fs in os.walk(d):
            for f in fs:
                self.assertNotIn(b"SECRETPICTURE", open(os.path.join(root, f), "rb").read())
        self.assertEqual((pics, shots, runs), ([], [], []))
        self.assertEqual(notes, ["i: not a file of the project", "p: not a file of the project", "s: not a page of the Lab", "s2: not a page of the Lab", "g: not a page of the Lab"])

    def test_an_honest_look_still_goes(self):
        png = os.path.join(project.PAGES, "paths-test.png")
        with open(png, "wb") as f:
            f.write(b"HONEST")
        self.addCleanup(os.remove, png)
        c, pics, notes, shots, runs = self.pictures([dict(kind="image", ref=f"{project.LABREL}/pages/paths-test.png", what="i"), dict(kind="shot", ref="/cast", what="s")])
        self.assertEqual(open(pics[0]["path"], "rb").read(), b"HONEST")
        self.assertEqual(len(shots), 1); self.assertTrue(shots[0].endswith("/cast"), shots[0])

    def test_a_linked_file_in_the_checks_folder_is_not_written_through(self):
        png = os.path.join(project.PAGES, "paths-test2.png")
        with open(png, "wb") as f:
            f.write(b"HONEST")
        self.addCleanup(os.remove, png)

        def plant(c):   # the names the pictures are written under, each a link to a file outside
            os.makedirs(os.path.join(C.DIR, c["id"]))
            for n in ("tmp.png", "tile-00.png", "r1-01.png", "pdf-1.png"):
                os.symlink(self.secret, os.path.join(C.DIR, c["id"], n))
        c, pics, notes, shots, runs = self.pictures([dict(kind="image", ref=f"{project.LABREL}/pages/paths-test2.png", what="i")], plant)
        self.unchanged()
        self.assertEqual(open(pics[0]["path"], "rb").read(), b"HONEST")
        d = os.path.join(C.DIR, c["id"])
        self.assertEqual([f for f in os.listdir(d) if os.path.islink(os.path.join(d, f))], [])

    def test_a_figure_hand_outside_starts_no_look(self):
        p = os.path.join(self.out, "p.md")
        open(p, "w").close()
        page = os.path.relpath(p, project.PAGES)
        started, seen = [], os.path.join(project.STATE, "paths-seen.json")
        self.addCleanup(lambda: os.path.exists(seen) and os.remove(seen))
        with mock.patch.object(server, "work_file", return_value=[dict(who="worker", task="figure", ended=1, run="r-paths", status="done", page=page)]), \
                mock.patch.object(server.experiment, "load", return_value={}), mock.patch.object(server, "seen_load", return_value=dict(scored={}, hands=[])), \
                mock.patch.object(server, "CHECK_SEEN", seen), mock.patch.object(server, "look_start", side_effect=lambda *a, **k: started.append(k)):
            server.moments_tick()
        self.assertEqual(started, [])

    def test_after_the_hand_no_folder_outside_is_listed(self):
        open(os.path.join(self.out, "fig.py"), "w").close()
        c = self.check("look", who="viewer", look="figure", page=None, target=None, because="a test", specs=[], script=os.path.relpath(os.path.join(self.out, "fig.py"), project.ROOT), pictures=[], state="hand")
        seen = []
        with mock.patch.object(server, "watch_seen", side_effect=seen.append), mock.patch.object(server, "look_round_start", lambda *a: None):
            server.look_after_hand(c)
        self.assertEqual(seen, [])

    # ---- the queue of rule runs and the guard
    def test_a_queue_entry_with_a_path_for_an_id_is_refused(self):
        for p in (mock.patch.dict(server.ADV_RUNS, clear=True), mock.patch.dict(server.RULE_LIVE, clear=True), mock.patch.dict(os.environ, LAB_RULE_STUB="true")):
            p.start(); self.addCleanup(p.stop)
        kept = rules.load()
        self.addCleanup(lambda: rules.change(lambda items: (items.clear(), items.extend(kept))))
        for f in (cast.log_path("referee"), os.path.join(server.STATE, "work.json")):   # the honest run is recorded in both
            was = open(f, encoding="utf-8").read() if os.path.exists(f) else None
            self.addCleanup(lambda f=f, was=was: server.castlib.write_atomic(f, was) if was is not None else os.path.exists(f) and os.remove(f))
        rules.change(lambda items: items.clear())
        os.makedirs(server.RULE_DIR, exist_ok=True)
        bad = os.path.relpath(os.path.join(self.out, "x"), server.RULE_DIR)
        good = rules.put("referee", "paths honest", "a.md", "look")
        self.addCleanup(lambda: [os.remove(os.path.join(server.RULE_DIR, f)) for f in os.listdir(server.RULE_DIR) if f.startswith(good["id"] + ".")])
        rules.put("referee", "paths bad", "a.md", "look")
        rules.put("referee", "paths number", "a.md", "look")
        rules.change(lambda items: [i.update(id=bad if i["because"] == "paths bad" else 5) for i in items if i["because"] in ("paths bad", "paths number")])
        server.rules_tick()
        for t in list(server.RULE_LIVE.values()):
            t.join(20)
        self.assertEqual(sorted(os.listdir(self.out)), ["secret.txt", "state"])   # state: the owner's folder of this test, where the honest run got its secret
        by = {i["because"]: i for i in rules.load()}
        self.assertEqual((by["paths bad"]["status"], by["paths bad"]["note"]), ("failed", "refused: its id is not one the Lab gives, so it was not started"))
        self.assertTrue(by["paths bad"]["ended"])
        self.assertEqual(by["paths number"]["status"], "failed")   # a number is no file name the Lab gives either
        self.assertTrue(any(f.startswith(good["id"] + ".") for f in os.listdir(server.RULE_DIR)))   # the honest one ran, with its file in the Lab

    def test_a_running_entry_whose_id_is_no_string_is_refused(self):
        for p in (mock.patch.dict(server.ADV_RUNS, clear=True), mock.patch.dict(server.RULE_LIVE, clear=True)):
            p.start(); self.addCleanup(p.stop)
        kept = rules.load()
        self.addCleanup(lambda: rules.change(lambda items: (items.clear(), items.extend(kept))))
        rules.change(lambda items: items.clear())
        rules.put("referee", "paths list", "a.md", "look")
        rules.change(lambda items: items[0].update(id=["x"], status="running", pid=1))
        server.rules_tick()
        self.assertEqual(rules.load()[0]["status"], "failed")

    def test_a_picture_whose_ref_is_no_string_is_refused(self):
        notes = self.pictures([dict(kind="image", ref=["x"], what="i"), dict(kind="shot", ref=5, what="s")])[2]
        self.assertEqual(notes, ["i: not a file of the project", "s: not a page of the Lab"])

    def test_the_ids_the_lab_gives_fit(self):
        for i in (cast.new_run(), "j" + uuid.uuid4().hex[:7], str(uuid.uuid4()), "rule_" + cast.new_run()):
            self.assertTrue(rules.ID.fullmatch(i), i)
        for i in ("../x", "a/b", "a.b", "a\0", "x" * 65, ""):
            self.assertFalse(rules.ID.fullmatch(i), i)

    def test_a_job_report_with_a_path_for_an_id_is_not_delivered(self):
        import jobwake
        bad = os.path.relpath(os.path.join(self.out, "secret"), server.joblib.DIR)   # its report file would be secret.md beside the project
        items = [dict(id=bad, wake="pending"), dict(id=5, wake="pending"), dict(id=["j1"], wake="telling"), dict(wake="pending"), dict(id="j1234567", wake="pending")]
        import chat_pick
        chat_pick.put("report/j1234567", route=dict(thread="main", turn=None, session=None, queued=None))
        jobwake.closed(items[-1], "")
        with mock.patch.object(jobwake.send, "jobs", return_value=items), mock.patch.object(jobwake, "HOLD", {}), mock.patch.object(jobwake, "HELD", set()), \
                mock.patch.object(jobwake, "FIRST", [False]):   # not the look at the start, which writes the queue
            self.assertEqual([i["id"] for i in jobwake.due()], ["j1234567"])

    def test_arch_guard_removes_nothing_outside(self):
        x = os.path.join(self.out, "x.jsonl")
        open(x, "w").close()
        hop = os.path.join(server.STATE, "guard_a")   # a folder an agent could make, so that guard_<sid> leads on
        os.makedirs(hop, exist_ok=True); self.addCleanup(os.rmdir, hop)
        with self.assertRaises(ValueError):
            server.arch_guard("a/" + os.path.relpath(os.path.join(self.out, "x"), hop))
        self.assertTrue(os.path.exists(x))
        self.assertTrue(server.arch_guard(str(uuid.uuid4()))[1].startswith(server.guard_home()))

    def test_the_profile_comes_from_the_character(self):
        got = []
        reg = server.castlib.registry()
        with mock.patch.object(server, "arch_guard", side_effect=lambda sid, profile, role=None, text="", *, checkout=None: got.append(profile) or ([], None)), mock.patch.dict(os.environ, LAB_RULE_MODEL="m"):
            for who in ("steward", "proof"):
                server.rule_cmd(dict(id=cast.new_run(), who=who, request="r", profile="open"), reg[who])
        self.assertEqual(got, ["steward", "arithmancer-check"])

    # ---- an experiment's name, a key of experiments.json
    def test_an_experiment_name_with_a_path_makes_nothing_outside(self):
        kept = open(server.experiment.FILE, encoding="utf-8").read() if os.path.exists(server.experiment.FILE) else None
        self.addCleanup(lambda: server.castlib.write_atomic(server.experiment.FILE, kept) if kept is not None else os.remove(server.experiment.FILE))
        bad = [os.path.join(self.out, "pwn"), os.path.relpath(os.path.join(self.out, "pwn2"), os.path.join(server.STATE, "experiments"))]
        rec = dict(ready=dict(argv=["true"], t=1), approval=dict(t=5, bars="x"), scored=5)
        for name in bad + ["paths-honest"]:
            pg = os.path.join(project.PAGES, f"experiments/{name}/index.md")
            os.makedirs(os.path.dirname(pg), exist_ok=True)
            with open(pg, "w", encoding="utf-8") as f:
                f.write("# x\n\n## Reading\n\nIt held.\n")
        self.addCleanup(shutil.rmtree, os.path.join(project.PAGES, "experiments", "paths-honest"), True)
        self.addCleanup(shutil.rmtree, os.path.join(server.STATE, "experiments", "paths-honest"), True)
        self.addCleanup(shutil.rmtree, os.path.join(project.PAGES, "experiments", self.out.lstrip(os.sep).split(os.sep)[0]), True)
        server.experiment.save({n: rec for n in bad + ["paths-honest"]})
        started = []
        import seal
        with mock.patch.object(seal, "approved", return_value=False), mock.patch.object(server.experiment, "settle", lambda n: None):
            server.exp_tick()
        with mock.patch.object(server, "seen_load", return_value=dict(scored={}, hands=[])), mock.patch.object(server, "work_file", return_value=[]), \
                mock.patch.object(server, "CHECK_SEEN", os.path.join(server.STATE, "paths-seen.json")), mock.patch.object(server, "text_start", side_effect=lambda *a, **k: started.append(k["page"])), \
                mock.patch.object(server, "proof_start", lambda *a, **k: None), mock.patch.object(server, "duel_start", lambda *a, **k: None):
            server.moments_tick()
        os.remove(os.path.join(server.STATE, "paths-seen.json"))
        self.assertEqual(sorted(os.listdir(self.out)), ["pwn2", "secret.txt"])   # pwn2 holds only its page
        self.assertEqual(os.listdir(os.path.join(self.out, "pwn2")), ["index.md"])
        self.assertTrue(os.path.exists(os.path.join(server.STATE, "experiments", "paths-honest", "run.log")))   # the honest one was looked at
        self.assertEqual(started, ["experiments/paths-honest/index.md"])
        for name in bad + ["", ".x", "a\n"]:
            with self.assertRaises(ValueError):
                server.experiment.state_dir(name)

    # ---- the Writer's command line and files
    def test_the_writer_writes_no_rewrite_outside(self):
        page = os.path.join(project.PAGES, "paths-test.md")
        with open(page, "w", encoding="utf-8") as f:
            f.write(SECRET)
        self.addCleanup(os.remove, page)
        ps = [dict(k="/../../../../x", finding=1, where="the secret words", rule="r", aim="a"), dict(k=2, finding=1, where="the secret words", rule="r", aim="a"),
              dict(k=3, finding=1, where="the secret words", rule="r", aim="a")]
        c = self.text(True, target=f"{project.LABREL}/pages/paths-test.md", state="writer", passages=ps)
        d = os.path.join(C.DIR, c["id"])
        os.makedirs(os.path.join(d, "rewrite-"))
        os.symlink(os.path.join(self.out, "r2.md"), os.path.join(d, "rewrite-2.md"))
        calls = []
        with mock.patch.object(server.subprocess, "run", side_effect=lambda a, **k: calls.append(a) or subprocess.CompletedProcess(a, 1, "", "")):
            server.text_writer(c["id"])
        self.assertEqual([a[a.index("--out") + 1] for a in calls], [os.path.join(d, "rewrite-3.md")])   # only the honest one
        self.assertEqual(os.listdir(self.out), ["secret.txt"])
        # a folder of the check that is a link, and a target the tool would read as an option
        shutil.rmtree(d)
        os.symlink(self.out, d)
        c2 = self.text(False, target="--by", state="writer", passages=ps[2:])
        calls.clear()
        with mock.patch.object(server.subprocess, "run", side_effect=lambda a, **k: calls.append(a) or subprocess.CompletedProcess(a, 1, "", "")):
            server.text_writer(c["id"])
            server.text_writer(c2["id"])
            self.assertEqual(server.take_pictures(c["id"], 1), ([], [server.LINKED]))
        os.remove(d)
        self.assertEqual(calls, [])
        self.assertEqual([C.load(x["id"])["note"] for x in (c, c2)], [server.LINKED, REFUSED])

    def test_a_source_is_never_read_as_an_option(self):
        f = os.path.join(server.STATE, "writer_sources.json")
        kept = open(f, encoding="utf-8").read() if os.path.exists(f) else None
        self.addCleanup(lambda: server.castlib.write_atomic(f, kept) if kept is not None else os.remove(f))
        draft = os.path.join(project.ROOT, "paths-draft.md")   # write.py's own example: --out draft.md at the top
        for n, text in ((draft, "a draft at the top\n"), (os.path.join(project.ROOT, "--by"), ""), (os.path.join(project.ROOT, "chatgpt"), "")):
            with open(n, "w", encoding="utf-8") as fh:
                fh.write(text)
            self.addCleanup(os.remove, n)
        server.castlib.write_atomic(f, json.dumps({draft: dict(task="top", sources=["--by", "chatgpt"], t=1)}))
        self.assertEqual(server.writer_sources("a draft at the top"), ("top", ["chatgpt"]))

    def test_write_refuses_an_out_outside(self):
        r = subprocess.run([sys.executable, os.path.join(APP, "tools", "write.py"), "Write one line.", "--quiet", "--out", os.path.join(self.out, "d.md")], capture_output=True, text=True,
                           cwd=project.ROOT, env=dict(os.environ, LAB_DIR=project.LAB))
        self.assertEqual(r.returncode, 1)
        self.assertIn("--out names", r.stderr); self.assertIn("which lies outside the project. Nothing was written.", r.stderr)
        self.assertEqual(os.listdir(self.out), ["secret.txt"])

    def test_a_lab_at_the_top_of_the_project_keeps_report_files(self):
        with mock.patch.object(project, "LAB", project.ROOT), mock.patch.object(server, "PAGES", os.path.join(project.ROOT, "pages")):
            self.assertEqual(server.check_file(dict(target="report.tex", apply=False)), os.path.join(project.ROOT, "report.tex"))
            self.assertEqual(server.check_file(dict(target="paper/method.tex", apply=False)), os.path.join(project.ROOT, "paper/method.tex"))
            for t in ("state/rules.json", "STATE/x", "tools/write.py", "cast.json", "Lab.json", "template.json", ".git/config"):
                self.assertIsNone(server.check_file(dict(target=t, apply=False)), t)
            self.assertIsNone(server.check_file(dict(target="report.tex", apply=True)))
            self.assertEqual(server.check_file(dict(target="pages/x.md", apply=True)), os.path.join(project.ROOT, "pages/x.md"))

    def test_an_honest_text_check_still_applies(self):
        page = os.path.join(project.PAGES, "paths-test.md")
        with open(page, "w", encoding="utf-8") as f:
            f.write(SECRET)
        self.addCleanup(os.remove, page)
        c = self.text(True, target=f"{project.LABREL}/pages/paths-test.md")
        with mock.patch.object(server, "run_ruling", return_value={}):
            server.text_round1(c)
        self.assertEqual(open(page, encoding="utf-8").read(), "the open words stay here.\n")

    # ---- the script of a ready record
    def test_the_reading_check_reads_no_script_outside(self):
        cards, ex = server.experiment.cards, server.experiment
        kept = open(ex.FILE, encoding="utf-8").read() if os.path.exists(ex.FILE) else None
        self.addCleanup(lambda: server.castlib.write_atomic(ex.FILE, kept) if kept is not None else os.remove(ex.FILE))
        link, honest = os.path.join(project.ROOT, "paths-link.py"), os.path.join(project.ROOT, "paths-honest.py")
        os.symlink(self.secret, link); self.addCleanup(os.remove, link)
        with open(honest, "w", encoding="utf-8") as f:
            f.write("import numpy\nprint('the honest words')\n")
        self.addCleanup(os.remove, honest)
        prompts = []
        flag = dict(id="paths-1", what="x", recognize="a loop")
        with mock.patch.object(cards, "open_flags", return_value=[flag]), mock.patch.object(cards.cast, "family_problem", return_value=None), \
                mock.patch("engines.run_json", side_effect=lambda p, *a, **k: prompts.append(p) or dict(answer=dict(applies=[]))), \
                mock.patch.object(ex, "flag_items", lambda n: None):
            for script in (self.rel, self.secret, "paths-link.py", "paths-honest.py"):
                ex.save({"paths-exp": dict(ready=dict(t=1, script=script, flags=[], reading="pending"))})
                ex.scan_reading("paths-exp")
                self.assertEqual(ex.load()["paths-exp"]["ready"]["reading"], "done" if script == "paths-honest.py" else "the script is not a file of the project", script)
                self.assertEqual(ex.script_modules(script), ["numpy"] if script == "paths-honest.py" else [], script)
        self.assertEqual(len(prompts), 1)
        self.assertIn("the honest words", prompts[0])
        self.assertNotIn("secret", "".join(prompts))
        outpy = os.path.join(self.out, "out.py")   # a Python file outside would be read without the check
        with open(outpy, "w", encoding="utf-8") as f:
            f.write("import outsidemod\n")
        for p in (outpy, os.path.relpath(outpy, project.ROOT)):
            self.assertEqual(ex.script_modules(p), [], p)
        with open(os.path.join(self.out, "card.json"), "w", encoding="utf-8") as f:
            json.dump(dict(flags=[dict(id="out-1", state="to fix")]), f)
        self.assertEqual(ex.to_fix(dict(family=os.path.relpath(os.path.join(self.out, "card"), cards.DIR), flags=[])), [])   # a family is never a path to a card

    def test_a_folder_name_the_lab_cannot_run_is_said_plainly(self):
        bad = server.experiment.BADNAME
        for name in ("2026-02-01-a.b", "2026-02-01-two words", "_test"):
            d = os.path.join(project.PAGES, "experiments", name)
            os.makedirs(d); self.addCleanup(shutil.rmtree, d, True)
            with open(os.path.join(d, "index.md"), "w", encoding="utf-8") as f:
                f.write("# x\n\n## Bars\n\nb\n")
            self.assertEqual(server.exp_header(name), (f'<section class="exp-head xt" data-exp="{server.E(name)}"><p class="exp-note warn">{server.E(bad)}</p></section>', ""))
            self.assertEqual(server.exp_index()[name]["sline"], bad)
            r = subprocess.run([sys.executable, os.path.join(APP, "tools", "experiment.py"), "status", name], capture_output=True, text=True, env=dict(os.environ, LAB_DIR=project.LAB))
            self.assertEqual((r.returncode, r.stderr.strip()), (1, f"{name}: {bad}"))
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            server.check()
        for name in ("2026-02-01-a.b", "2026-02-01-two words", "_test"):
            self.assertIn(f"NOTE experiments/{name}: {bad}", out.getvalue())
            self.assertNotIn(f"FAIL experiments/{name}/", out.getvalue())   # its page still renders


if __name__ == "__main__":
    unittest.main()
