"""Tests of the log row of an advisor's run: a consultation says that it is one and who asked. Without a page it stays out
of the reviews of every page; about a page it fills the cell of its reviewer there, with the ruling only from the line the
advisor wrote for it, and it satisfies no gate.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The turn itself (claude_follow) is stood in for.
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    TMP = tempfile.mkdtemp(prefix="lab-test-consult-")
    atexit.register(shutil.rmtree, TMP, True)
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import cast  # noqa: E402
import experiment  # noqa: E402
import server  # noqa: E402
server.castlib.USER_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-user-settings.json")   # never the developer's own settings

WHO = "proof"
NAME = "2026-12-21-consult-run"
PAGE = f"experiments/{NAME}/index.md"


class ConsultRow(unittest.TestCase):
    def setUp(self):
        files = [f(c) for c in cast.ADVISORS.values() for f in (server.adv_file, cast.log_path)] + [cast.log_path(c) for c, e in cast.registry().items() if e.get("kind") == "reviewer"] + [experiment.FILE]
        kept = {p: open(p, encoding="utf-8").read() if os.path.exists(p) else None for p in files}

        def put_back():
            for p, text in kept.items():
                if text is not None:
                    cast.write_atomic(p, text)
                elif os.path.exists(p):
                    os.remove(p)
        self.addCleanup(put_back)
        got = dict(answer="hello", err=None, model="claude-fake-1", tin=10, tout=5, cost=0.25)
        for p in (mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}),   # no real claude
                  mock.patch.object(server, "claude_follow", return_value=got)):
            p.start(); self.addCleanup(p.stop)

    def run_once(self, kind, by, consult=None, who=WHO, page=None, stopped=False, **got):
        """One run of the advisor; the rows of the log that it added."""
        had = {r["run"] for r in cast.log_read(who)}
        server.claude_follow.return_value = dict(server.claude_follow.return_value, **got)
        t = server.adv_new(who, "a test", kind=kind, by=None if by == "you" else by, page=page)
        server.ADV_RUNS[t["id"]] = dict(busy=True, who=who, activity="", partial="", proc=None, since=0, stopped=stopped, trace=[], refused=0,
                                          consult=kind == "consult" if consult is None else consult)   # as adv_start marks a question of ask.py
        self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
        server.adv_run(who, t["id"], "Is this right?", by)
        return [r for r in cast.log_read(who) if r["run"] not in had]

    def test_a_consultation_says_why_and_who(self):
        [r] = self.run_once("consult", "archmage")
        self.assertEqual((r["because"], r["sent_by"], r["asked_by"]), ("a consultation through ask.py", "archmage", "archmage"))
        self.assertEqual(r["cost_usd"], 0.25)
        self.assertIsNone(r["page"])
        [r] = self.run_once("consult", "terminal")   # not one who sends work: only asked_by names it
        self.assertEqual((r["sent_by"], r["asked_by"]), (None, "terminal"))

    def test_a_job_asks_as_its_own_role_not_the_one_who_sent_it(self):
        import ask
        job = dict(kind="job", id="j1234567", who="worker")
        with mock.patch.dict(os.environ, LAB_JOB=job["id"], LAB_SENT_BY="archmage", LAB_ADVISOR=""), \
                mock.patch.object(ask.rules, "load", return_value=[job]):
            self.assertEqual(ask.asker("terminal"), "terminal")
            [row] = self.run_once("consult", ask.asker(None))
            self.assertEqual(row["asked_by"], "worker")
            self.assertIn("Asked by a Hand", server.run_html(cast.registry()[WHO], row))
            job.update(who="referee")
            self.assertEqual(ask.asker(None), "referee")

    def test_history_distinguishes_a_page_consultation_from_the_owners_reply(self):
        self.page()
        [row] = self.run_once("consult", "terminal", page=PAGE)
        history = server.run_html(cast.registry()[WHO], row)
        self.assertIn("Asked by someone at a terminal", history)
        self.assertIn(PAGE, history)
        [reply] = self.run_once("consult", "you", page=PAGE, consult=False)
        self.assertEqual(reply["name"], "Chat")
        self.assertIsNone(reply["page"])
        self.assertNotIn(PAGE, server.run_html(cast.registry()[WHO], reply))

    def test_it_is_not_a_review_of_a_page(self):
        name = "zz-consult"
        folder = os.path.join(server.PAGES, "experiments", name)
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder)
        page = f"experiments/{name}/index.md"
        cast.write_atomic(os.path.join(server.PAGES, page), "# A test\n\nWith a formula \\(x\\).\n")

        def cells():
            st = experiment.status(name)
            return experiment.reviews(page), server.sr_reviews(name, st, cast.registry())
        before = cells()
        self.run_once("consult", "archmage")
        self.assertEqual(cells(), before)

    def test_a_run_that_breaks_off_is_closed_as_failed(self):
        self.page()
        had = {r["run"] for r in cast.log_read(WHO)}
        for broken in ("claude_follow", "guard_notes"):   # while the advisor works, and after his answer
            t = server.adv_new(WHO, "a test", kind="consult", by="archmage", page=PAGE)
            server.ADV_RUNS[t["id"]] = dict(busy=True, who=WHO, activity="", partial="", proc=None, since=0, stopped=False, trace=[], refused=0, consult=True)
            self.addCleanup(server.ADV_RUNS.pop, t["id"], None)
            with mock.patch.object(server, broken, side_effect=RuntimeError("it broke")):
                server.adv_turn(WHO, t["id"], "Is this right?", "archmage")
            [r] = [r for r in cast.log_read(WHO) if r["run"] not in had]
            had.add(r["run"])
            self.assertEqual((r["status"], bool(r["ended"]), r["asked_by"]), ("failed", True, "archmage"))
            self.assertIn("it broke", r["result"])
            self.assertEqual(self.tag("Formulas")["url"], "/cast/proof#consultations")
            self.assertFalse(server.adv_busy(t["id"]))

    def test_a_run_that_breaks_off_after_the_answer_is_closed_before_it_is_free(self):
        real_log, real_change, seen = cast.log_change, server.adv_change, []

        def follow(cmd, env, run, *a):   # as the real one leaves the run when Claude Code has ended
            run["turn"] = None
            return dict(answer="hello", err=None, model="claude-fake-1", tin=1, tout=1, cost=0.1)
        for lost in (False, True):   # with the thread kept, and with a thread that cannot be written either
            t = server.adv_new(WHO, "a test")
            run = server.ADV_RUNS[t["id"]] = dict(busy=True, who=WHO, activity="", partial="", proc=None, since=0, stopped=False, trace=[], refused=0, consult=False)
            self.addCleanup(server.ADV_RUNS.pop, t["id"], None)

            def change(cid, fn, tid=t["id"]):
                if lost and server.adv_thread(server.adv_state(cid), tid)["chat"]:   # the message is there, what follows it is not written
                    raise OSError("disk full")
                return real_change(cid, fn)
            with mock.patch.object(server, "claude_follow", side_effect=follow), mock.patch.object(server, "guard_notes", side_effect=RuntimeError("it broke")), \
                    mock.patch.object(server, "adv_change", change), mock.patch.object(cast, "log_change", side_effect=lambda *a, **k: (seen.append(run["busy"]), real_log(*a, **k))[1]):
                server.adv_turn(WHO, t["id"], "Is this right?", "you")
            r = cast.log_read(WHO)[-1]
            self.assertEqual((r["thread"], r["status"], bool(r["ended"])), (t["id"], "failed", True))
            self.assertIn("it broke", r["result"])
            self.assertEqual((run["busy"], seen[-1]), (False, True))   # its place is free only when its row is closed

    def test_a_chat_of_the_owner(self):
        [r] = self.run_once("owner", "you")
        self.assertEqual((r["because"], r["sent_by"]), ("a chat with the owner", None))
        [r] = self.run_once("consult", "you", consult=False)   # the owner writes on in a consultation's thread
        self.assertEqual((r["because"], r["sent_by"]), ("a chat with the owner", None))

    # ---- a consultation about a page
    def page(self, text="# A test\n\nWith a formula \\(x\\).\n"):
        folder = os.path.join(server.PAGES, "experiments", NAME)
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder)
        cast.write_atomic(os.path.join(folder, "index.md"), text)

    def consult(self, answer, who="skeptic", **kw):
        [r] = self.run_once("consult", "archmage", who=who, page=PAGE, answer=answer, **kw)
        return r

    def review(self, ruling, who="skeptic", **kw):
        t = time.time()
        cast.log_put(cast.record(**dict(dict(run=cast.new_run(), who=who, name="a review", page=PAGE, started=t, ended=t, status="done", ruling=ruling, reason="From a review."), **kw)))

    def tag(self, name):
        return next((t for t in server.sr_reviews(NAME, experiment.status(NAME), cast.registry()) if t["name"] == name), None)

    def points(self):
        return server.open_points(experiment.reviews(PAGE))

    def test_oversized_messages_never_start_a_thread_or_send_a_prefix(self):
        text = "🔬" * 20001
        with mock.patch.object(server, "adv_new") as new, mock.patch.object(server, "adv_start") as start:
            for action in ("ask", "paper", "send"):
                reply = server.adv_post("citations", action, dict(text=text, question=text), session=True)
                self.assertIn("20,000", reply["error"])
            new.assert_not_called()
            start.assert_not_called()

    def test_the_page_is_an_existing_page_of_the_project(self):
        self.page()
        with mock.patch.object(server, "adv_start", return_value=None) as start:
            for page in (NAME, "experiments/" + NAME, "pages/" + PAGE, "/" + PAGE, f"experiments//{NAME}/./index.md"):
                d = server.adv_post("skeptic", "ask", dict(question="q", page=page, by="archmage"))
                self.assertEqual(server.adv_thread(server.adv_state("skeptic"), d["thread"])["page"], PAGE)
            d = server.adv_post("skeptic", "ask", dict(question="q", page=None))   # as ask.py sends it without --page
            self.assertIsNone(server.adv_thread(server.adv_state("skeptic"), d["thread"])["page"])
            n, calls = len(server.adv_state("skeptic")["threads"]), start.call_count
            os.symlink("/etc", os.path.join(server.PAGES, "experiments", "zz-link")); self.addCleanup(os.remove, os.path.join(server.PAGES, "experiments", "zz-link"))
            for page in ("experiments/nope", "nope", "../../etc/passwd", f"experiments/{NAME}/../../../lab.json", "experiments/zz-link/index.md", " ", "a\0b", ["x"], "x" * 5000):
                d = server.adv_post("skeptic", "ask", dict(question="q", page=page, by="archmage"))
                self.assertIn("There is no page", d.get("error", ""), page)
            self.assertEqual((len(server.adv_state("skeptic")["threads"]), start.call_count), (n, calls))

    def test_a_page_that_cannot_be_read_is_refused_and_not_waited_on(self):
        folder = os.path.join(server.PAGES, "experiments", "zz-odd")
        os.makedirs(folder); self.addCleanup(shutil.rmtree, folder)
        os.mkfifo(os.path.join(folder, "index.md")); os.makedirs(os.path.join(folder, "folder.md"))
        with open(os.path.join(folder, "bytes.md"), "wb") as f:
            f.write(b"# A test\n\xff\xfe\n")
        got = []
        with mock.patch.object(server, "adv_start", return_value=None) as start:
            for page in ("zz-odd", "experiments/zz-odd/folder.md", "experiments/zz-odd/bytes.md"):
                got.clear()
                t = threading.Thread(target=lambda: got.append(server.adv_post("skeptic", "ask", dict(question="q", page=page, by="archmage"))), daemon=True); t.start(); t.join(10)
                waited = t.is_alive()
                if waited:   # a reader still waiting gets its end of file
                    os.close(os.open(os.path.join(folder, "index.md"), os.O_WRONLY | os.O_NONBLOCK)); t.join(10)
                self.assertFalse(waited, page)
                self.assertEqual(len(got), 1, page)   # a reader that raised has answered nothing
                self.assertIn("There is no page", got[0].get("error", ""), page)
        self.assertFalse(start.called)

    def test_the_advisor_is_asked_for_a_ruling_line_only_about_a_page(self):
        t = dict(kind="consult", title="t", page=PAGE)
        for who in cast.ADVISORS.values():
            with self.subTest(who):
                self.assertIn("`Ruling: flag`", server.adv_prompt(who, t, "q"))
                self.assertNotIn("Ruling:", server.adv_prompt(who, dict(t, page=None), "q"))
                self.assertNotIn("Ruling:", server.adv_prompt(who, dict(t, kind="owner"), "q"))

    def test_a_ruling_line_fills_the_cell(self):
        self.page()
        r = self.consult("It stands with a limit.\n\nRuling: flag\nReason: one control run is untested.\n")
        self.assertEqual((r["page"], r["ruling"], r["reason"], r["link"]), (PAGE, "flag", "one control run is untested.", "/cast/skeptic#consultations"))
        t = self.tag("Second opinion")
        self.assertEqual((t["mark"], t["word"], t["finding"], t["url"]), ("warn", "flag, consulted", "one control run is untested.", "/cast/skeptic#consultations"))

    def test_the_cell_says_running_while_it_works(self):
        self.page()
        seen = []
        got = server.claude_follow.return_value
        server.claude_follow.side_effect = lambda *a: seen.append(self.tag("Second opinion")) or got
        self.consult("Yes.")
        self.assertEqual([(t["word"], t["url"]) for t in seen], [("running", "/cast/skeptic#consultations")])
        cast.log_put(cast.record(run=cast.new_run(), who="proof", page=PAGE, started=time.time(), status="running", thread="gone"))
        self.assertIsNone(self.tag("Formulas"))   # cut by a restart of the Lab: not running for ever
        server.ADV_RUNS["gone"] = dict(busy=True, turn="another run"); self.addCleanup(server.ADV_RUNS.pop, "gone")
        self.assertIsNone(self.tag("Formulas"))   # nor when its thread is used again

    def test_a_later_completed_review_does_not_hide_a_live_consultation(self):
        self.page()
        turn = cast.new_run()
        self.review(None, started=time.time() - 10, ended=None, status="running", thread="active", run=turn)
        self.review("flag")
        with mock.patch.dict(server.ADV_RUNS, active=dict(busy=True, turn=turn)):
            self.assertEqual(self.tag("Second opinion")["word"], "running")
            self.assertEqual(self.points(), {"skeptic": 1})
        self.assertEqual(self.tag("Second opinion")["word"], "flag")

    def test_without_a_ruling_line_nothing_is_guessed(self):
        self.page()
        answer = "The claim stands with two named limits."
        r = self.consult(answer)
        self.assertEqual((r["page"], r["ruling"], r["reason"]), (PAGE, None, "The consultation gave no ruling line."))
        t = self.tag("Second opinion")
        self.assertEqual((t["mark"], t["word"], t["finding"]), ("info", "consulted, no ruling", answer))
        self.consult(answer, who="citations")
        self.assertEqual(self.tag("Citations")["word"], "consulted, no ruling")

    def test_only_one_plain_line_at_the_end_is_a_ruling(self):
        self.page()
        for answer in ("Ruling: fine\nRuling: flag", "Ruling: fine\nRuling: fine", "**Ruling: return**\nRuling: fine", "Ruling: fine-ish", "Ruling: Fine", "ruling: fine", "Ruling: may launch",
                       "My Ruling: fine", "> Ruling: fine", "```\nRuling: fine\n```", "End with a line\nRuling: fine\nwhen it holds. This one does not.", "Ruling: fine or flag", ""):
            self.assertIsNone(self.consult(answer)["ruling"], answer)
        self.assertIsNone(self.consult("Ruling: fine", stopped=True)["ruling"])
        self.assertIsNone(self.consult("Ruling: fine", err="it broke")["ruling"])
        r = self.consult("Yes.\nRuling: fine\nReason: " + "x" * 500, err=None)
        self.assertEqual((r["ruling"], len(r["reason"])), ("fine", 300))

    def test_a_consultation_does_not_settle_what_a_review_left_open(self):
        self.page()
        self.review("return")
        self.consult("Ruling: fine")
        self.assertEqual(self.points(), {"skeptic": 1})
        self.assertEqual(self.tag("Second opinion")["word"], "return")
        self.consult("Ruling: flag")
        self.consult("Ruling: fine")   # nor by way of a flag of its own
        self.assertEqual(self.points(), {"skeptic": 1})
        self.assertEqual(self.tag("Second opinion")["word"], "return")
        self.review("fine")
        self.assertEqual(self.points(), {})
        self.review("return", "citations")
        for answer in ("Ruling: fine", "Yes."):
            self.consult(answer, who="citations")
            self.assertEqual(self.tag("Citations")["word"], "return")

    def test_a_consultations_fine_leaves_a_flag_of_a_review_open(self):
        self.page()
        self.review("flag")
        self.consult("Ruling: fine")
        self.assertEqual((self.points(), self.tag("Second opinion")["word"]), ({"skeptic": 1}, "flag"))

    def test_the_ruling_that_ended_last_counts_whichever_run_began_first(self):
        self.page()
        t = time.time()
        for first, ruled, points, word in ((dict(thread="t1"), "flag", {"skeptic": 1}, "flag, consulted"), ({}, "fine", {}, "fine")):
            with self.subTest(first=first):
                cast.write_atomic(cast.log_path("skeptic"), "")
                self.review("fine" if first else "flag", started=t - 50, ended=t - 40, **({} if first else dict(thread="t1")))   # began later, ended first
                self.review(ruled, started=t - 60, ended=t - 30, **first)
                self.assertEqual((self.points(), self.tag("Second opinion")["word"]), (points, word))
                self.review(None, started=t - 20, ended=None, status="running")
                self.assertEqual((self.points(), self.tag("Second opinion")["word"]), (points, "running"))

    def test_a_reviewer_the_page_does_not_expect_keeps_a_ruling_over_a_failed_run(self):
        self.page()
        who = next(c for c, e in cast.registry().items() if e.get("kind") == "reviewer" and c not in {w for w, *_ in server.SR_REVIEWS})
        self.review("return", who, reason="An unplaced finding.", thread="t1")
        self.review(None, who, status="failed")
        self.assertIn("An unplaced finding.", [t["finding"] for t in server.sr_reviews(NAME, experiment.status(NAME), cast.registry())])

    def test_review_and_consultation_points_are_counted_and_settled_separately(self):
        self.page()
        self.review("flag")
        consultation = self.consult("Ruling: flag\nReason: Another issue.")
        self.assertEqual(self.points(), {"skeptic": 2})
        with mock.patch.object(server.REQ, "browser", True, create=True):
            controls = server.point_controls(NAME, experiment.reviews(PAGE), cast.registry())
            self.assertEqual(controls.count('class="sr-settle"'), 2)
            self.assertIn(" · Consultation · Another issue.", controls)
            server.ownernote.set_level(consultation["run"], "next", by="owner", review=consultation)
            self.assertEqual(self.points(), {"skeptic": 1})
            controls = server.point_controls(NAME, experiment.reviews(PAGE), cast.registry())
            self.assertEqual(controls.count('class="sr-settle"'), 1)
            self.assertIn(" · Consultation · Another issue. · Settled by you", controls)
            self.assertIn("From a review.", controls)
            self.assertEqual(self.tag("Second opinion")["finding"], "From a review.")

    def test_a_consultations_flag_does_not_soften_an_open_return(self):
        self.page()
        self.review("return")
        self.consult("Ruling: flag\nReason: small.")
        t = self.tag("Second opinion")
        self.assertEqual((t["mark"], t["word"], t["finding"]), ("bad", "return", "From a review."))
        with mock.patch.object(server.ownernote, "of", side_effect=lambda r, state: dict(level="fine") if r and not r.get("thread") else None):   # the owner settled the return
            self.assertEqual(self.tag("Second opinion")["word"], "flag, consulted")

    def test_a_consultations_fine_does_not_stand_in_for_a_failed_review(self):
        self.page()
        self.consult("Ruling: fine")
        self.review(None, status="failed")
        self.assertEqual(self.tag("Second opinion")["word"], "review failed")
        self.consult("A follow-up without a verdict.")
        self.assertEqual(self.tag("Second opinion")["word"], "review failed")
        self.consult("Ruling: flag")
        self.assertEqual(self.tag("Second opinion")["word"], "flag, consulted")

    def test_a_report_logged_on_another_page_keeps_the_cell(self):
        self.page()
        report = os.path.join(server.PAGES, "reviews", "zz-second-look.md")
        os.makedirs(os.path.dirname(report), exist_ok=True)
        cast.write_atomic(report, f"# A second look\n\nThe claim of experiments/{NAME} is not supported.\n")
        self.addCleanup(os.remove, report)
        self.review("flag", page="findings/x.md", link="/reviews/zz-second-look.md")
        for answer in ("B1 is the first bar.", "Ruling: fine"):
            self.consult(answer)
            t = self.tag("Second opinion")
            self.assertEqual((t["word"], t["url"]), ("report", "/reviews/zz-second-look.md"), answer)
        self.consult("Ruling: flag")   # an open point shows
        self.assertEqual(self.tag("Second opinion")["word"], "flag, consulted")

    def test_a_flag_of_a_consultation_is_open_until_a_later_ruling(self):
        self.page()
        self.consult("Ruling: flag")
        self.assertEqual(self.points(), {"skeptic": 1})
        self.review("fine")
        self.assertEqual(self.points(), {})
        self.consult("Ruling: return")
        self.assertEqual(self.points(), {"skeptic": 1})
        self.consult("Ruling: fine")
        self.assertEqual(self.points(), {})

    def test_the_other_two_advisors_fill_their_cells(self):
        self.page()
        self.consult("Ruling: return", who="proof")
        self.assertEqual((self.tag("Formulas")["mark"], self.tag("Formulas")["word"]), ("bad", "return, consulted"))
        self.consult("Ruling: fine", who="citations")
        self.assertEqual((self.tag("Citations")["mark"], self.tag("Citations")["word"]), ("good", "fine, consulted"))

    def test_no_gate_changes(self):
        self.page("# A test\n\n## Bars\n\n- **B1** it holds.\n\n## Setup\n\n- script: a.py\n")
        experiment.save({NAME: dict(ready=dict(t=time.time(), argv=["echo", "run"]))})
        self.review("may launch", "referee")
        cast.log_change("referee", cast.log_read("referee")[-1]["run"], lambda r: dict(r, **experiment.marks_of(PAGE)))

        def gates():
            st = experiment.status(NAME)
            return {k: st[k] for k in ("judge_ok", "offer", "needs_approval", "returned", "audit", "pending", "older")}
        before = gates()
        self.assertTrue(before["offer"])   # it waits for the owner
        for ruling in ("fine", "return"):
            for who in cast.ADVISORS.values():
                self.consult("Ruling: " + ruling, who=who)
            self.assertEqual(gates(), before)

    def test_a_page_older_than_the_records_stays_so(self):
        self.page("# A test\n\n## Bars\n\n- **B1** it holds.\n\n## Results\n\nIt held.\n")
        self.consult("Ruling: fine")
        st = experiment.status(NAME)
        self.assertEqual((st["older"], st["needs_approval"]), (True, False))


if __name__ == "__main__":
    unittest.main()
