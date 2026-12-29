"""The owl's menu of provider, model and effort: a pick holds for the question it comes with, and each answer names its model.

    python3 -m unittest discover -s tests        (from the top of the app; no model is called)

The stand-ins for `claude` and `codex` are those of test_second_model.py. The browser test runs only with LAB_CHROMIUM.
"""
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_second_model as sm  # noqa: E402  its Lab (or the one made before it) and its stand-ins
from test_second_model import cast, project, server  # noqa: E402

import owner  # noqa: E402


def words(value):
    raw = json.load(open(project.CONFIG, encoding="utf-8"))
    raw["private_words"] = value
    cast.write_atomic(project.CONFIG, json.dumps(raw))
    project._CACHE["mtime"] = None


# runs in the page after app.js: the owner opens the menu, takes ChatGPT, asks, and presses Forget
DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {}, posts = [];
  window.fetch = (u, o) => u === "/api/choices/owl" ? Promise.resolve({ok: true, json: async () => (CHOICES)}) : u === "/api/ask" ? (posts.push(JSON.parse(o.body)), Promise.resolve({ok: true, json: async () => ({text: "t", html: "t", family: "chatgpt", model: "<i>gpt-x"})}))
    : Promise.resolve({ok: true, json: async () => ({})});
  await sleep(300); openDrawer("owl"); await sleep(300);
  const menu = () => document.querySelector("#owl-form .pick"), sel = i => menu().querySelectorAll("select")[i], sum = () => menu().querySelector("summary").textContent;
  const put = (i, v) => { sel(i).value = v; sel(i).dispatchEvent(new Event("change", {bubbles: true})); };
  const ask = async t => { $("owl-in").value = t; await owlAsk(); await sleep(50); };
  got.first = sum(); await ask("q0");
  menu().open = true; await sleep(300);
  got.off = [...sel(0).options].filter(o => o.disabled).map(o => o.textContent); got.at = [sel(0).value, sel(1).value, sel(2).value];
  put(0, "chatgpt"); got.models = [...sel(1).options].map(o => o.value); put(1, "gpt-x"); put(2, "high"); got.picked = sum();
  got.kept = JSON.parse(sessionStorage.getItem("nb-owl-pick"));
  await ask("q1"); got.log = [...document.querySelectorAll("#owl-log .owl-a .muted")].map(x => x.textContent); got.markup = !!document.querySelector("#owl-log i");
  put(0, "claude"); put(1, ""); put(2, ""); got.back = sum();
  put(2, "low"); $("owl-forget").click(); got.forgot = [sum(), menu().open, sessionStorage.getItem("nb-owl-pick")];
  got.posts = posts;
  document.body.insertAdjacentHTML("beforeend", "<pre id=res></pre>"); document.getElementById("res").textContent = JSON.stringify(got);
})()</script>"""

# Forget while a question waits, once for an answer that comes late and once for one that fails late
FORGET_DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), got = {history: []}, open = [];
  window.fetch = (u, o) => u === "/api/ask" ? new Promise((yes, no) => { const q = JSON.parse(o.body); got.history.push(q.history); open.push({ok: () => yes({ok: true, json: async () => ({text: "to " + q.question, html: "t", family: "claude", model: "opus"})}), no}); })
    : Promise.resolve({ok: true, json: async () => ({})});
  await sleep(300); openDrawer("owl"); await sleep(300);
  const ask = t => { $("owl-in").value = t; owlAsk(); }, rows = l => l.map(m => [m.role, m.text]);
  ask("old"); await sleep(50); $("owl-forget").click(); got.cleared = [OWL.length, OWL_BUSY, sessionStorage.getItem("nb-owl-pick")];
  ask("new"); await sleep(50); open[0].ok(); await sleep(50); open[1].ok(); await sleep(50);
  got.log = rows(OWL); got.kept = rows(JSON.parse(sessionStorage.getItem("nb-owl")));
  ask("private thought"); await sleep(50); got.history.pop(); $("owl-forget").click(); open[2].no(new TypeError("Failed to fetch")); await sleep(50);
  got.failed = rows(OWL); got.draft = $("owl-in").value + draftGet("owl");
  document.body.insertAdjacentHTML("beforeend", "<pre id=res></pre>"); document.getElementById("res").textContent = JSON.stringify(got);
})()</script>"""

# the settings form of the owl's page: saved untouched, then with another effort, then with another provider
FORM_DRIVE = """<script>(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms)), posts = [];
  window.fetch = (u, o) => { if (o && o.method === "POST") posts.push([u, JSON.parse(o.body)]); return Promise.resolve({ok: false, json: async () => ({error: "no"})}); };
  await sleep(300); const f = document.getElementById("settings-form"), save = async () => { f.querySelector("[type=submit]").click(); await sleep(100); };
  await save(); f.effort.value = "high"; await save(); f.family.value = "claude"; await save();
  document.body.insertAdjacentHTML("beforeend", "<pre id=res></pre>"); document.getElementById("res").textContent = JSON.stringify(posts);
})()</script>"""


class Pick(sm.Base):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.dict(server.CODEX_MODELS, t=time.time(), items=["gpt-x"]), mock.patch.dict(os.environ)):
            p.start(); self.addCleanup(p.stop)
        os.environ.pop("METACENTRUM_API_KEY", None)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        self.base = f"http://127.0.0.1:{httpd.server_address[1]}"
        owner.SESSIONS.append("pick-test"); self.addCleanup(owner.SESSIONS.remove, "pick-test")
        sm.herald("claude", cid="owl", model="claude-own", effort="low")
        sm.answer(result="It loops.")

    def get(self, path, body=None, **headers):
        r = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(), headers=headers)
        return json.loads(urllib.request.urlopen(r).read())

    def browse(self, drive, path="/"):
        """What the script `drive`, run in the home page (or the page at path) after app.js, wrote into #res."""
        exe = os.environ.get("LAB_CHROMIUM")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set LAB_CHROMIUM to a chromium or chrome-headless-shell")
        page = urllib.request.urlopen(self.base + path).read().decode()
        page = page.replace("<head>", f'<head><base href="{self.base}/">', 1).replace("</body>", drive + "</body>")
        with tempfile.TemporaryDirectory(prefix="lab-test-pick-") as d:
            with open(os.path.join(d, "page.html"), "w", encoding="utf-8") as f:
                f.write(page)
            p = subprocess.run([exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={d}/profile", "--window-size=1400,900",
                                "--virtual-time-budget=20000", "--dump-dom", "file://" + os.path.join(d, "page.html")], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r'<pre id="res">(.*?)</pre>', p.stdout, re.S)
        self.assertTrue(m, p.stderr[-500:])
        return json.loads(html.unescape(m.group(1)))

    def ask(self, history=(), **more):
        return self.get("/api/ask", dict(question="What is this?", history=list(history), **more), **{"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin", "X-Lab-Owner": "pick-test"})

    def refused(self, pick, says):
        d = self.ask(pick=pick)
        self.assertIn(says, d.get("error", ""), pick)
        self.assertEqual(sm.calls(), [], pick)

    def test_a_pick_of_chatgpt_runs_codex(self):
        sm.write("By Codex.")
        d = self.ask(pick=dict(family="chatgpt", model="gpt-x", effort="high"))
        self.assertEqual((d.get("text"), d.get("model"), d.get("family")), ("By Codex.", "gpt-x", "chatgpt"), d)
        c, = sm.calls()
        self.assertEqual((c["name"], c["args"][c["args"].index("-m") + 1]), ("codex", "gpt-x"))
        self.assertIn('model_reasoning_effort="high"', c["args"])
        self.assertEqual(self.ask(pick=dict(family="chatgpt")).get("model"), "Codex's default")
        self.assertNotIn("-m", sm.calls()[-1]["args"])   # the model of her page is a name of Claude
        self.assertEqual(cast.registry()["owl"]["family"], "claude")

    def test_text_never_goes_where_the_privacy_settings_forbid(self):
        os.environ["METACENTRUM_API_KEY"] = "k"; sm.private(True)
        for pick in (dict(family="chatgpt", model="gpt-x"), dict(family="metacentrum")):
            self.refused(pick, "This project is private: only Claude is used.")
        self.assertEqual(self.ask(pick=dict(family="claude")).get("text"), "It loops.")

    def test_with_private_words_every_provider_can_be_picked_and_answers(self):
        os.environ["METACENTRUM_API_KEY"] = "k"; sm.write("By Codex.")
        for value in (["secret"], "secret"):   # a list that is not one stops web calls only
            words(value)
            self.assertEqual({f["id"]: f["why"] for f in self.get("/api/choices/owl")["families"]}, dict(claude=None, chatgpt=None, metacentrum=None, gemini="not yet"))
            for family in ("chatgpt", "metacentrum"):
                d = self.ask(pick=dict(family=family))
                self.assertEqual((d.get("text"), d.get("family")), ("By Codex.", family), d)
        self.assertEqual([c["name"] for c in sm.calls()], ["codex"] * 4)

    def test_in_a_private_project_she_answers_on_claude_and_the_menu_says_so(self):
        sm.private(True); os.environ["METACENTRUM_API_KEY"] = "k"
        for family in ("chatgpt", "metacentrum"):
            sm.herald(family, cid="owl", model="", effort="low"); sm.fallback("owl", None)
            self.assertEqual(self.get("/api/choices/owl")["default"]["family"], "claude")
            sm.answer(result="It loops.")
            d = self.get("/api/ask", dict(question="What is the secret?"), **{"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin", "X-Lab-Owner": "pick-test"})
            self.assertEqual((d.get("text"), d.get("family")), ("It loops.", "claude"), d)
        self.assertEqual([c["name"] for c in sm.calls()], ["claude", "claude"])
        self.assertEqual(self.ask(pick=dict(family="claude")).get("text"), "It loops.")

    def test_a_pick_that_is_not_offered_is_refused(self):
        for pick, says in ((dict(family="gemini"), "Gemini cannot be chosen"), (dict(family="other"), "cannot be chosen"), ({}, "cannot be chosen"), ("chatgpt", "cannot be read"),
                           (dict(family=["claude"]), "cannot be read"), (dict(family="claude", model="--help"), "not in the list"), (dict(family="chatgpt", model="gpt-other"), "not in the list"),
                           (dict(family="claude", effort="max"), "low, medium or high"), (dict(family="metacentrum"), "METACENTRUM_API_KEY is not set")):
            self.refused(pick, says)
        os.environ["METACENTRUM_API_KEY"] = "k"
        for model in ("a b", "-x"):
            self.refused(dict(family="metacentrum", model=model), "not in the list")

    def test_a_pick_of_the_effort_alone_keeps_the_model_of_her_page(self):
        d = self.ask(pick=dict(family="claude", model="", effort="high"))
        self.assertEqual((d.get("model"), d.get("family")), ("claude-test", "claude"), d)
        a = sm.calls()[0]["args"]
        self.assertEqual((a[a.index("--model") + 1], a[a.index("--effort") + 1]), ("claude-own", "high"))

    def test_without_a_pick_her_page_decides(self):
        d = self.ask()
        self.assertEqual((d.get("text"), d.get("model"), d.get("family")), ("It loops.", "claude-test", "claude"), d)
        a = sm.calls()[0]["args"]
        self.assertEqual((a[a.index("--model") + 1], a[a.index("--effort") + 1]), ("claude-own", "low"))

    def test_an_answer_of_another_provider_is_named_as_such(self):
        self.ask([dict(role="you", text="q1"), dict(role="owl", text="a1", family="chatgpt", model="gpt-x"), dict(role="owl", text="a2", family="claude", model="opus"), dict(role="owl", text="a3")])
        got = sm.calls()[0]["prompt"]
        self.assertIn("\nYou (on chatgpt, gpt-x): a1\nYou: a2\nYou: a3", got)

    def test_the_newest_eight_messages_go_along(self):
        self.ask([dict(role="you" if i % 2 else "owl", text=f"m{i}.") for i in range(12)])
        got = sm.calls()[0]["prompt"]
        self.assertEqual([i for i in range(12) if f" m{i}.\n" in got], list(range(4, 12)))

    def test_what_may_be_chosen(self):
        def why():
            return {f["id"]: f["why"] for f in self.get("/api/choices/owl")["families"]}
        d = self.get("/api/choices/owl")
        self.assertEqual({f["id"]: f["models"] for f in d["families"]}, dict(claude=["opus", "sonnet", "haiku"], chatgpt=["gpt-x"], metacentrum=[], gemini=[]))
        self.assertEqual((d["default"]["family"], d["default"]["model"], d["efforts"]), ("claude", "claude-own", ["low", "medium", "high"]))
        self.assertEqual(why(), dict(claude=None, chatgpt=None, metacentrum="no key", gemini="not yet"))
        cast._CODEX.update(t=time.time(), problem="Codex is installed but not signed in. Run `codex login` in a terminal.")
        self.assertEqual(why()["chatgpt"], "Codex is not signed in")
        cast._CODEX.update(t=0, problem=None); words(["secret"])
        self.assertEqual((why()["claude"], why()["chatgpt"]), (None, None))
        sm.private(True)
        self.assertEqual((why()["claude"], why()["chatgpt"], why()["metacentrum"]), (None, "private project", "private project"))
        self.assertEqual(sm.calls(), [])

    def set_family(self, cid, family, **more):
        return self.get(f"/api/cast/{cid}/settings", dict(family=family, **more), **{"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin", "X-Lab-Owner": "pick-test"})

    def test_her_page_sets_the_default_provider(self):
        sm.herald("chatgpt", cid="owl", model="gpt-x", effort="high")
        sm.fallback("owl", "claude")
        d = self.set_family("owl", "claude", model="gpt-x", effort="high")   # the form still holds the model of the old family
        self.assertTrue(d.get("ok"), d)
        her = cast.registry()["owl"]
        self.assertEqual((her["family"], her["settings"], "fallback" in her), ("claude", dict(model="", effort="high"), False))
        self.assertEqual(self.ask().get("family"), "claude")
        self.assertEqual(sm.calls()[-1]["name"], "claude")
        sm.fallback("writer", "chatgpt")
        self.assertTrue(self.set_family("writer", "claude").get("ok"))
        self.assertEqual((cast.registry()["writer"]["family"], cast.registry()["writer"]["fallback"]), ("claude", "chatgpt"))

    def test_a_default_that_may_not_be_used_is_refused(self):
        def refused(cid, family, says, **more):
            before = open(cast.REGISTRY, encoding="utf-8").read()
            self.assertIn(says, self.set_family(cid, family, **more).get("error", ""), (cid, family))
            self.assertEqual(open(cast.REGISTRY, encoding="utf-8").read(), before)
        refused("owl", "gemini", "Gemini cannot be chosen")
        refused("owl", ["chatgpt"], "cannot be read")
        refused("herald", "claude", "cannot be chosen")
        refused("owl", "chatgpt", "The effort is", effort="max")
        sm.private(True); refused("owl", "chatgpt", "This project is private: only Claude is used.")
        self.assertTrue(self.set_family("owl", "claude", effort="high").get("ok"))   # the family she has may be saved again
        sm.private(False); words(["secret"]); self.assertTrue(self.set_family("owl", "chatgpt", effort="high").get("ok"))   # private words say nothing of providers

    def test_two_saves_of_a_page_at_once_both_hold(self):
        real, both = json.load, threading.Barrier(2)

        def slow(f, *a, **k):   # the two saves would read cast.json before either has written it
            got = real(f, *a, **k)
            if getattr(f, "name", "") == cast.REGISTRY and threading.current_thread().name == "save":
                try:
                    both.wait(0.3)
                except threading.BrokenBarrierError:
                    pass
            return got
        with mock.patch.object(cast.json, "load", slow):
            ts = [threading.Thread(name="save", target=cast.set_settings, args=("owl", c, "claude")) for c in (dict(effort="high"), dict(model="opus"))]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        self.assertEqual({k: cast.registry()["owl"]["settings"][k] for k in ("model", "effort")}, dict(model="opus", effort="high"))

    def test_a_save_judged_by_a_provider_he_no_longer_has_is_refused(self):
        sm.fallback("writer", "claude"); sm.herald("chatgpt", cid="writer", model="gpt-x", effort="low")
        real = cast.set_settings

        def meanwhile(*a, **k):   # another tab saves between the check and the write
            real("writer", {}, "chatgpt", family="claude")
            return real(*a, **k)
        for more in (dict(model="gpt-x"), dict(family="metacentrum"), dict(may_interrupt=False)):
            os.environ["METACENTRUM_API_KEY"] = "k"
            sm.herald("chatgpt", cid="writer", model="gpt-x", effort="low")
            with mock.patch.object(cast, "set_settings", meanwhile):
                d = self.get("/api/cast/writer/settings", more, **{"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin", "X-Lab-Owner": "pick-test"})
            self.assertIn("changed meanwhile", d.get("error", ""), more)
            self.assertEqual((cast.registry()["writer"]["family"], cast.registry()["writer"]["settings"]["model"]), ("claude", ""))

    def test_the_form_sends_what_was_changed_only(self):
        sm.herald("chatgpt", cid="owl", model="gpt-x", effort="low")
        got = self.browse(FORM_DRIVE, "/cast/owl")
        self.assertEqual(got, [["/api/cast/owl/settings", dict(was="chatgpt", **b)] for b in ({}, dict(effort="high"), dict(effort="high", family="claude"))])

    def test_a_form_built_for_another_provider_saves_nothing(self):
        save = lambda **q: self.get("/api/cast/writer/settings", q, **{"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin", "X-Lab-Owner": "pick-test"})  # noqa: E731
        sm.herald("chatgpt", cid="writer", model="gpt-x", effort="low")
        self.assertIn('data-was="chatgpt"', server.settings_html(cast.registry()["writer"]))
        self.assertTrue(save(was="chatgpt", family="claude").get("ok"))   # another tab
        before = open(cast.REGISTRY, encoding="utf-8").read()
        for more in (dict(model="gpt-x"), dict(effort="high"), dict(family="claude"), dict(may_interrupt=False)):
            self.assertIn("changed meanwhile", save(was="chatgpt", **more).get("error", ""), more)
        self.assertEqual(open(cast.REGISTRY, encoding="utf-8").read(), before)
        self.assertTrue(save(was="claude", model="opus").get("ok"))

    def test_a_model_begins_with_a_letter_or_a_digit(self):
        os.environ["METACENTRUM_API_KEY"] = "k"
        save = lambda cid, model: self.get(f"/api/cast/{cid}/settings", dict(model=model), **{"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin", "X-Lab-Owner": "pick-test"})  # noqa: E731
        for bad in ("-x", "--help", ".x", "[x"):
            for cid, family in (("owl", "metacentrum"), ("herald", "claude"), ("main", "claude")):
                sm.herald(family, cid=cid, model="")
                self.assertIn("model", save(cid, bad).get("error", ""), (cid, bad))
                self.assertEqual(cast.registry()[cid]["settings"]["model"], "")
            self.assertNotIn(bad, cast.codex_args("owl", s=dict(model=bad), family="metacentrum"))
            self.assertIsNone(server.model_now(dict(cast.registry()["owl"], settings=dict(model=bad)))["model"])
            self.assertIn("not the name of a model", cast.claude_json("Q", None, bad)["error"])
            for family in ("claude", "chatgpt"):
                sm.herald(family, cid="writer", model=bad)
                r = subprocess.run([sys.executable, os.path.join(sm.APP, "tools", "write.py"), "Write.", "--quiet"], capture_output=True, text=True, env=dict(os.environ, LAB_DIR=project.LAB))
                self.assertIn("not the name of a model", r.stderr); self.assertNotEqual(r.returncode, 0)
        self.assertEqual(sm.calls(), [])
        self.assertTrue(save("main", "claude-x[1m]").get("ok"))

    def test_only_the_owner_sets_it(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.get("/api/cast/owl/settings", dict(family="chatgpt"), **{"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"})
        self.assertEqual((e.exception.code, cast.registry()["owl"]["family"]), (403, "claude"))

    def test_the_select_on_the_pages(self):
        words(["secret"])   # they leave every provider open
        for cid in ("owl", "writer"):
            sm.private(False)
            self.assertIn('<option value="chatgpt"%s>ChatGPT through Codex</option>' % (" selected" if cid == "writer" else ""), server.settings_html(cast.registry()[cid]))
            sm.private(True)
            form = server.settings_html(cast.registry()[cid])
            self.assertIn('<select name="family">', form)
            self.assertIn('<option value="gemini" disabled>Gemini (not yet)</option>', form)
            self.assertIn('<option value="chatgpt"%s disabled>ChatGPT through Codex (private project)</option>' % (" selected" if cid == "writer" else ""), form)
        self.assertIn("tools/write.py", server.settings_html(cast.registry()["writer"]))
        self.assertNotIn('name="family"', server.settings_html(cast.registry()["herald"]))

    def test_an_answer_after_forget_is_dropped(self):
        got = self.browse(FORGET_DRIVE)
        self.assertEqual(got["cleared"], [0, False, None])   # nothing of it in the box, and she can be asked at once
        self.assertEqual((got["log"], got["history"]), ([["you", "new"], ["owl", "to new"]], [[], []]))
        self.assertEqual(got["kept"], got["log"])
        self.assertEqual((got["failed"], got["draft"]), ([], ""))

    def test_the_menu(self):
        got = self.browse(DRIVE.replace("CHOICES", json.dumps(self.get("/api/choices/owl"))))
        default = "The owl's default: Claude · claude-own · effort low"
        self.assertEqual((got["first"], got["back"], got["forgot"]), (default, default, [default, False, None]))
        self.assertEqual((got["off"], got["at"]), (["MetaCentrum through Codex (no key)", "Gemini (not yet)"], ["claude", "", ""]))
        self.assertEqual((got["models"], got["picked"]), (["", "gpt-x"], "ChatGPT · gpt-x · effort high"))
        self.assertEqual(got["kept"], dict(family="chatgpt", model="gpt-x", effort="high"))
        self.assertEqual((got["log"], got["markup"]), (["ChatGPT · <i>gpt-x"] * 2, False))
        self.assertNotIn("pick", got["posts"][0])
        self.assertEqual(got["posts"][1]["pick"], got["kept"])
        self.assertEqual(got["posts"][1]["history"], [dict(role="you", text="q0"), dict(role="owl", text="t", family="chatgpt", model="<i>gpt-x")])


if __name__ == "__main__":
    unittest.main()
