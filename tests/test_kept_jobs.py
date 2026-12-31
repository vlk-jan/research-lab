"""Tests of a finished job that fell out of the queue: send.py still finds it, and a report not yet told is never dropped.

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
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-keptjobs-")
    atexit.register(shutil.rmtree, TMP, True)   # at the end of the process: the modules after this one use this Lab too
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import project  # noqa: E402
import rules  # noqa: E402
import send  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings


class KeptJobs(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}),   # no real claude
                  mock.patch.object(server, "arch_inbox", lambda: None)):   # no turn of the Archmage
            p.start(); self.addCleanup(p.stop)
        self.kept = rules.load()
        self.addCleanup(lambda: rules.change(lambda items: (items.clear(), items.extend(self.kept))))
        rules.change(lambda items: items.clear())

    def job(self, jid, **kw):
        t = time.time() - 3600
        return dict(dict(id=jid, kind="job", who="worker", name="old job", request="look", queued=t, started=t, ended=t + 60, seconds=60,
                         status="done", session="0b1c2d3e-0000-4000-8000-0" + jid[1:] + "0000", wake="told"), **kw)

    def bury(self, t):
        """130 finished rule runs queued after time t."""
        rules.change(lambda items: items.extend(dict(id=f"r{n}", who="referee", queued=t + 1 + n, status="done") for n in range(130)))

    def send(self, *args):
        p = subprocess.run([sys.executable, os.path.join(APP, "tools", "send.py"), *args], env=dict(os.environ, LAB_DIR=project.LAB), capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def close(self, jid, events=None):
        """A running job ended by job_close, as the server ends it."""
        rules.change(lambda items: items.append(self.job(jid, status="running", ended=None, seconds=None, wake=None)))
        out = os.path.join(send.DIR, jid + ".jsonl")
        os.makedirs(send.DIR, exist_ok=True)
        cast.write_atomic(out, events if events is not None else json.dumps(dict(type="result", result="The old report.")) + "\n")
        self.addCleanup(lambda: [os.remove(f) for f in (out, send.report_file(jid), os.path.join(send.DIR, jid + ".json")) if os.path.exists(f)])
        server.job_close(send.find(jid), out, False, None)

    def test_only_a_top_level_result_completes_the_job(self):
        self.close("j1a2b3d1", '{"type":"assistant","data":{"type":"result"}}\n')
        self.assertEqual(send.find("j1a2b3d1")["status"], "failed")
        self.close("j1a2b3d2", '{"type" : "result","result":"All done."}\n' + '{}\n' * 6)
        self.assertEqual(send.find("j1a2b3d2")["status"], "done")
        self.assertEqual(send.find("j1a2b3d2")["report"], "All done.")

    def test_a_buried_job_is_still_found_and_continued(self):
        self.close("j1a2b3c4")
        rules.change(lambda items: [i.update(wake="told") for i in items])
        self.bury(send.find("j1a2b3c4")["queued"])
        self.assertIsNone(next((i for i in rules.load() if i.get("id") == "j1a2b3c4"), None))
        code, out, err = self.send("status", "j1a2b3c4")
        self.assertEqual(code, 0, err)
        self.assertIn("done after", out)
        self.assertIn("The old report.", out)
        code, out, err = self.send("continue", "j1a2b3c4", "A follow-up message for the Hand.")
        self.assertEqual(code, 0, err)
        new = [i for i in rules.load() if i.get("kind") == "job"]
        self.assertEqual([(i["session"], i["parent"], i["resume"]) for i in new], [(self.job("j1a2b3c4")["session"], "j1a2b3c4", True)])

    def test_a_follow_up_stopped_before_it_started_leaves_the_original(self):
        self.close("j1a2b3c5")
        rules.change(lambda items: [i.update(wake="told") for i in items])
        self.bury(send.find("j1a2b3c5")["queued"])
        self.assertEqual(self.send("continue", "j1a2b3c5", "A follow-up message for the Hand.")[0], 0)
        rules.change(lambda items: [i.update(status="stopped", started=None) for i in items if i.get("kind") == "job"])
        code, out, err = self.send("continue", "j1a2b3c5", "Another follow-up message for the Hand.")
        self.assertEqual(code, 0, err)

    def test_rollover_keeps_the_final_delivery_state_and_note(self):
        jid = "j0000a03"
        self.close(jid)
        rules.change(lambda items: items[0].update(wake="told", told_t=123, note="Reviewed in the chat."))
        final = send.find(jid)
        self.bury(final["queued"])
        self.assertNotIn(jid, [i.get("id") for i in send.jobs()])
        self.assertEqual(send.find(jid), final)
        code, out, err = self.send("status", jid)
        self.assertEqual(code, 0, err)
        self.assertIn("Reviewed in the chat.", out)
        self.assertIn("The old report.", out)

    def test_a_new_job_cannot_take_a_buried_jobs_id(self):
        jid = "j0000a04"
        self.close(jid)
        rules.change(lambda items: items[0].update(wake="told"))
        self.bury(send.find(jid)["queued"])
        with mock.patch.object(cast, "new_run", return_value=jid[1:]), mock.patch.dict(os.environ, LAB_CALLER=""):
            for kept in (True, False):
                if not kept:   # the report still belongs to the old job even if its record is gone
                    os.remove(os.path.join(send.DIR, jid + ".json"))
                with self.assertRaisesRegex(SystemExit, "Job id already in use"):
                    send.put("new", "New request", "new-session")
        self.assertFalse(send.jobs())

    def test_a_job_whose_kept_copy_was_lost_is_kept_when_it_leaves(self):
        self.close("j0000004")
        rules.change(lambda items: [i.update(wake="told") for i in items])
        os.remove(os.path.join(send.DIR, "j0000004.json"))
        self.bury(send.find("j0000004")["queued"])
        self.assertIsNone(next((i for i in rules.load() if i.get("id") == "j0000004"), None))
        self.assertEqual(send.find("j0000004")["status"], "done")

    def test_a_linked_archive_cannot_supply_a_buried_job(self):
        jid = "j0000a05"
        os.makedirs(send.DIR, exist_ok=True)
        path = os.path.join(send.DIR, jid + ".json")
        with tempfile.TemporaryDirectory(dir=project.STATE) as folder:
            outside = os.path.join(folder, "other.json")
            cast.write_atomic(outside, json.dumps(self.job(jid)))
            for link in (os.symlink, os.link):
                with self.subTest(link=link.__name__):
                    link(outside, path)
                    try:
                        self.assertIsNone(send.find(jid))
                    finally:
                        os.unlink(path)

    def test_archive_cannot_follow_a_replaced_jobs_folder(self):
        import jobkeep
        with tempfile.TemporaryDirectory() as lab:
            state = os.path.join(lab, "state")
            jobs = os.path.join(state, "jobs")
            os.mkdir(state)
            os.symlink(lab, jobs)
            with open(os.path.join(lab, "j0000a06.md"), "w") as f:
                f.write("Outside the jobs folder")
            with mock.patch.multiple(jobkeep, LAB=lab, DIR=jobs), self.assertRaises(OSError):
                send.read_kept(os.path.join(jobs, "j0000a06.md"))

    def test_a_forged_kept_record_is_not_continued(self):
        import jobkeep
        good = self.job("j0000005", wake="told")
        for bad in (dict(good, who="citations"), dict(good, session="the-archmage-session"), dict(good, id="j0000006")):
            cast.write_atomic(os.path.join(jobkeep.DIR, "j0000005.json"), json.dumps(bad))
            self.addCleanup(lambda: os.path.exists(os.path.join(jobkeep.DIR, "j0000005.json")) and os.remove(os.path.join(jobkeep.DIR, "j0000005.json")))
            code, out, err = self.send("continue", "j0000005", "A follow-up message for the Hand.")
            self.assertNotEqual(code, 0, bad)
        self.assertEqual([i for i in rules.load() if i.get("kind") == "job"], [])

    def test_a_report_not_told_is_not_dropped(self):
        job = self.job("j0000001", wake="pending")
        rules.change(lambda items: items.append(job))
        self.bury(job["queued"])
        self.assertIn("j0000001", [i.get("id") for i in rules.load()])

    def test_the_list_comes_first(self):
        self.close("j0000002")
        rules.change(lambda items: [i.update(name="from the list") for i in items if i.get("id") == "j0000002"])
        self.assertEqual(send.find("j0000002")["name"], "from the list")

    def test_job_close_keeps_the_ended_entry(self):
        self.close("j0000003")
        got = json.load(open(os.path.join(send.DIR, "j0000003.json"), encoding="utf-8"))
        self.assertEqual((got["status"], got["report"]), ("done", "The old report."))

    def test_a_path_is_not_an_id(self):
        import jobkeep
        p = os.path.join(project.STATE, "x.json")   # where ../x would land without the check
        cast.write_atomic(p, "{}\n")
        self.addCleanup(lambda: os.path.exists(p) and os.remove(p))
        self.assertIsNone(jobkeep.load("../x"))
        os.remove(p)
        jobkeep.keep(dict(id="../x", status="done"))
        self.assertFalse(os.path.exists(p))

    def test_a_queue_entry_with_a_path_for_an_id_shows_no_file(self):
        for ext, text in ((".md", "A file that is no report."), (".jsonl", json.dumps(dict(type="result", result="x")))):   # where ../x would land without the check
            p = os.path.join(project.STATE, "x" + ext)
            cast.write_atomic(p, text + "\n")
            self.addCleanup(lambda p=p: os.path.exists(p) and os.remove(p))
        rules.change(lambda items: items.append(self.job("../x")))
        code, out, err = self.send("status", "../x")
        self.assertEqual(code, 0, err)
        self.assertIn("No final report was kept.", out)
        self.assertNotIn("no report", out)
        rules.change(lambda items: [i.update(status="running", started=time.time()) for i in items])
        code, out, err = self.send("status", "../x")
        self.assertEqual(code, 0, err)
        self.assertNotIn("finishing", out)

    def test_two_follow_ups_at_once_queue_one(self):
        self.close("j0000007")
        old = send.find("j0000007")
        got = [send.put("f", "A follow-up message for the Hand.", old["session"], resume=True, parent="j0000007") for _ in range(2)]   # as two that both passed the check of cmd_continue
        self.assertIsNotNone(got[0])
        self.assertIsNone(got[1])
        self.assertEqual(len([i for i in rules.load() if i.get("parent") == "j0000007"]), 1)

    def test_a_report_or_log_that_is_a_link_is_not_read(self):
        outside = os.path.join(os.path.dirname(project.ROOT), "outside.md")
        with open(outside, "w", encoding="utf-8") as f:   # not by cast.write_atomic, which writes no file outside the project
            f.write(json.dumps(dict(type="assistant", message=dict(content=[dict(type="tool_use", name="WebSearch")]))) + "\n")
        self.addCleanup(os.remove, outside)   # after the links, which close() takes away
        self.close("j0000008")
        for f in (send.report_file("j0000008"), send.log_file("j0000008")):
            if os.path.exists(f):
                os.remove(f)
            os.symlink(outside, f)
        code, out, err = self.send("status", "j0000008")
        self.assertEqual(code, 0, err)
        self.assertIn("No final report was kept.", out)
        self.assertNotIn("tool_use", out)
        self.assertIsNone(send.last_step("j0000008"))

    def test_an_entry_with_a_time_that_is_no_number_stops_nothing(self):
        for bad in ("NOT_A_NUMBER", [1], {"a": 1}, None, True):
            rules.change(lambda items: (items.clear(), items.extend([dict(id="rbad", who="referee", status="waiting", queued=bad, not_before=bad, limit_s=bad),
                                                                     self.job("j0000009", status="waiting", started=None, ended=None, queued=bad if bad is True else 5)])))
            with mock.patch.object(server, "rule_follow", lambda *a: None), mock.patch.dict(server.RULE_LIVE, clear=True):
                server.rules_tick()
            self.assertEqual(send.find("j0000009")["status"], "running", bad)
            code, out, err = self.send("list")
            self.assertEqual(code, 0, err)
            # a run a server before this one left, its process gone: both kinds end, and neither holds a place of run_limit
            rules.change(lambda items: (items.clear(), items.extend([dict(id="rbad", who="referee", status="running", pid=999999, queued=1, started=bad, limit_s=bad),
                                                                     self.job("j0000009", status="running", pid=999998, started=bad, ended=None, seconds=None, wake=None)])))
            self.addCleanup(lambda: [os.remove(f) for f in (send.report_file("j0000009"), os.path.join(send.DIR, "j0000009.json")) if os.path.exists(f)])
            with mock.patch.dict(server.RULE_LIVE, clear=True), mock.patch.object(cast, "log_put") as put, mock.patch.object(server.subprocess, "run"):   # the reviewer's log and the list of work stay as they are
                server.rules_tick()
                for t in list(server.RULE_LIVE.values()):
                    t.join(30)
                self.assertEqual(server.RULE_LIVE, {}, bad)
            self.assertIsNone(put.call_args[0][0]["started"], bad)
            ended = {i["id"]: i["status"] for i in rules.load()}
            self.assertEqual((ended["rbad"], ended["j0000009"]), ("failed", "failed"), bad)
            # an ended entry: the queue of the status answer, the wake-up of the Archmage and the list of jobs still come
            rules.change(lambda items: (items.clear(), items.extend([dict(id="rbad", who="referee", status="done", queued=bad, started=bad, ended=bad),
                                                                     self.job("j0000009", queued=bad, started=bad, ended=bad, seconds=bad, wake="pending")])))
            self.assertEqual(server.rules_view(), [], bad)   # it did not end today
            self.assertIn("j0000009", server.job_wake_text(send.jobs()))
            server.jobs_view()
            code, out, err = self.send("list")
            self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
