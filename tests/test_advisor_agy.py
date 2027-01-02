"""Run directly in a fresh interpreter. No git setup, user settings or real providers."""
import json
import os
from pathlib import Path
import shutil
import sys
import subprocess
import unittest
import tempfile
import time
from unittest.mock import patch

class AdvisorGemini(unittest.TestCase):
    def test_synthetic_lab(self):
        # Lab paths are resolved once on import. Keep them out of the parent test process.
        subprocess.run([sys.executable, __file__], check=True)


    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_draft_until_confirmed(self):
        js = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        code = js[js.index("const objGet ="):js.index("// Enter sends")]
        code += js[js.index("function settleGeminiDraft("):js.index("function advBuild(")]
        subprocess.run(["node", "-e", """
const assert = require("node:assert/strict"), LAB = {project:"test"};
const storage = {}, localStorage = {getItem:k=>storage[k], setItem:(k,v)=>storage[k]=v};
const box = {}, $ = () => box, CAST = {proof:{}}, advSt = () => state, advHere = () => true;
const advLog = () => {}, pressed = () => {}, own = () => null, advPost = async () => ({turn:"new"}), advOf = () => null;
let state;
""" + code + """
(async () => {
  const key = advKey("proof","tid"), typed = " draft ", success = {role:"advisor", family:"gemini", turn:"new"};
  for (const gemini of [true, false]) {
    const pending = {quote:"selected"}, previous = {role:"advisor",text:"earlier"};
    state = {tid:"tid", draft:{tid:draftSet(key, typed)}, thread:{chat:[previous], pending, gemini:{}}};
    box.value = typed;
    PICKING[key] = Promise.resolve({error:"Selection changed"});
    await advSend("proof", gemini);
    delete PICKING[key];
    assert.deepEqual(state.thread.chat, [previous]);
    assert.equal(state.thread.pending, pending);
    assert.equal(box.value, typed);
    assert.equal(state.thread.busy, false);
  }
  for (const mode of ["success","failed","stopped","edited","cleared","other tab"]) {
    box.value = typed;
    state = {tid:"tid", draft:{tid:draftSet(key, typed)}, thread:{chat:[], gemini:{}}};
    await advSend("proof", true);
    settleGeminiDraft("proof","tid",state,{chat:[{...success, turn:"old"}], turn:"old"});
    assert.equal(draftGet(key), typed);
    assert.equal(box.value, typed);
    if (mode === "edited" || mode === "cleared") box.value = state.draft.tid = draftSet(key, mode === "edited" ? "edit" : "");
    if (mode === "other tab") draftSet(key, "elsewhere");
    const fail = mode === "failed" || mode === "stopped";
    settleGeminiDraft("proof","tid",state,{chat:fail ? [] : [success], turn:"new", busy:false, gemini:{failure:fail ? mode : null}});
    assert.equal(box.value, fail ? typed : mode === "edited" ? "edit" : "");
    assert.equal(draftGet(key), mode === "other tab" ? "elsewhere" : box.value);
    assert.equal(state.geminiPending.tid, undefined);
  }
})().catch(err=>{console.error(err); process.exitCode = 1});
"""], check=True)


if __name__ == "__main__":
    app = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(app / "app"), str(app / "tools")]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        lab = root / "lab"
        shutil.copytree(app / "template", lab)
        (lab / "state/advisors").mkdir(parents=True)
        (lab / "pages/sample.md").write_text("Sample")
        os.environ.update(HOME=str(root), XDG_STATE_HOME=str(root / "state"), LAB_DIR=str(lab), PATH=str(root))
        import server
        import agy
        import cast
        import engines
        import project
        import verified

        calls = root / "calls"
        reply = root / "reply"
        exe = root / "agy"
        exe.write_text(f"""#!{sys.executable}
import json, sys
from pathlib import Path
args = sys.argv[1:]
with open({str(calls)!r}, "a") as f:
    print(json.dumps([args, sorted(str(p) for p in Path('.').rglob('*') if p.is_file())]), file=f)
print("test" if args == ["--version"] else json.dumps(dict(event="result", status="SUCCESS", response=Path({str(reply)!r}).read_text())))
    """)
        exe.chmod(0o700)

        def config(**kw):
            (lab / "lab.json").write_text(json.dumps(kw))
            project._CACHE["mtime"] = None

        def send(session=True, text="orchid"):
            result = server.adv_post(cid, "send", dict(thread=tid, text=text, gemini=True, page="sample.md"), session=session)
            for _ in range(500):
                if not server.adv_busy(tid):
                    return result
                time.sleep(.01)
            raise AssertionError("advisor stayed busy")

        config(private_words=["orchid"])
        cid = "proof"
        tid = server.adv_new(cid, page="sample.md")["id"]
        assert "P0-8" in server.adv_thread_view(cid, tid)["gemini"]["why"]
        assert "P0-8" in send()["error"]
        assert not calls.exists()
        with patch.object(verified, "ok", {"agy-advisor"}.__contains__):
            assert "error" in send(False)
            assert engines.advisor_problem("writer")
            assert server.advisor_bundle(cid, dict(kind="owner")) == (["lab/pages/guide/briefs/arithmancer.md"], None)
            for page in ("credentials.md", "../other.md", "notes.txt"):
                files, why = server.advisor_bundle(cid, dict(kind="owner", page=page))
                assert not files and why
            assert "error" in server.adv_post(cid, "ask", dict(gemini=True, question="ask"))
            assert "error" in server.adv_post(cid, "pick", dict(thread=tid, pick=dict(family="gemini")), session=True)
            assert "error" in server.adv_post(cid, "send", dict(thread=tid, text="stale", gemini=True, page="wrong.md"), session=True)
            tid = server.adv_new(cid, kind="consult", page="sample.md")["id"]
            assert "error" in send()
            tid = server.adv_new(cid, page="sample.md")["id"]
            for key in ("private", "private_images"):
                config(**{key: True})
                assert "private" in send()["error"]
            assert not calls.exists()
            config(private_words=["orchid"])
            reply.write_text(json.dumps(dict(answer="OK", proposal="Try this")))
            for cid, brief in [("proof", "guide/briefs/arithmancer"), ("citations", "guide/briefs/librarian"), ("skeptic", "reviews/briefs/skeptic")]:
                tid = server.adv_new(cid, page="sample.md", chat=[dict(role="you", text="earlier"), dict(role="advisor", text="prior answer", trace=[dict(k="tool", desc="unrelated-path")])])["id"]
                preview = server.adv_thread_view(cid, tid)["gemini"]
                assert not preview["why"]
                assert send()["ok"]
                args, files = json.loads(calls.read_text().splitlines()[-1])
                assert files == sorted(preview["files"]) == sorted(["lab/pages/sample.md", f"lab/pages/{brief}.md"]), files
                assert "prior answer" in args[1] and "unrelated-path" not in args[1]
                assert "earlier" in args[1] and "orchid" in args[1] and "--json-schema" in args
                t = server.adv_thread(server.adv_state(cid), tid)
                assert not t["started"] and t["chat"][-1]["family"] == "gemini" and "Try this" in t["chat"][-1]["text"]
            def claude_turn(error=None):
                got = dict(answer="back", err=error, model="claude-test", tin=2, tout=3, cost=.5)
                with patch.object(server, "claude_follow", return_value=got) as follow, patch.object(server, "arch_guard", return_value=([], None)):
                    assert server.adv_post(cid, "send", dict(thread=tid, text="next question"), session=True)["ok"]
                    for _ in range(500):
                        if not server.adv_busy(tid):
                            break
                        time.sleep(.01)
                    assert not server.adv_busy(tid) and follow.called
                    return follow.call_args.args[0]

            # Gemini first, before a Claude session exists.
            assert "Try this" in claude_turn()[2]
            tid = server.adv_new(cid, page="sample.md", quote="Original passage")["id"]
            assert send()["ok"]
            view = server.adv_thread_view(cid, tid)
            assert not view["pending"]
            assert view["chat"][0]["quote"] == "Original passage" and view["chat"][0]["page"] == "sample.md"
            assert send()["ok"]
            prompt = json.loads(calls.read_text().splitlines()[-1])[0][1]
            assert prompt.count("Original passage") == 1
            assert "Original passage" not in prompt.split("[End of the earlier messages.")[-1]
            assert "Original passage" in claude_turn()[2]
            chat = server.adv_thread_view(cid, tid)["chat"]
            assert [i for i, m in enumerate(chat) if m.get("quote") or m.get("page")] == [0]
            # Older threads stored the passage on the thread alone.
            tid = server.adv_new(cid, page="sample.md", quote="Legacy passage", started=True,
                                 chat=[dict(role="you", text="First question"), dict(role="advisor", text="Old reply")])["id"]
            assert send()["ok"]
            prompt = json.loads(calls.read_text().splitlines()[-1])[0][1]
            assert prompt.count("Legacy passage") == 1
            assert prompt.index("Legacy passage") < prompt.index("First question") < prompt.index("Old reply")
            assert not any(m.get("quote") for m in server.adv_thread_view(cid, tid)["chat"])
            # The entire prompt travels as one argument. Keep the current question whole,
            # skipping oversized history entries even when the character count would fit.
            tid = server.adv_new(cid, page="sample.md", chat=[
                dict(role="you", text="old" * 19000), dict(role="advisor", text="recent reply")])["id"]
            question = "🔬" * 20000
            assert send(text=question)["ok"]
            prompt = json.loads(calls.read_text().splitlines()[-1])[0][1]
            assert len(prompt.encode()) <= 120000 and prompt.endswith(question)
            assert "recent reply" in prompt and "oldold" not in prompt
            assert "1 of 2" in server.adv_thread_view(cid, tid)["chat"][-1]["handoff"]
            tid = server.adv_new(cid, page="sample.md", preface="x" * 120000)["id"]
            count = calls.read_bytes()
            assert send()["ok"] and calls.read_bytes() == count
            view = server.adv_thread_view(cid, tid)
            assert "too long" in view["gemini"]["failure"] and not view["chat"]
            prior = server.adv_new(cid, page="sample.md", started=True,
                                   chat=[dict(role="you", text="known"), dict(role="advisor", text="old answer")])
            tid = prior["id"]
            for answer in ("first reply", "second reply"):
                reply.write_text(json.dumps(dict(answer=answer, proposal="")))
                accepted = send()
                assert server.adv_thread_view(cid, tid)["chat"][-1]["turn"] == accepted["turn"]
            for error in ("interrupted", None):
                cmd = claude_turn(error)
                assert "--resume" in cmd and prior["session"] in cmd
                assert "first reply" in cmd[2] and "second reply" in cmd[2] and "old answer" not in cmd[2], cmd[2]
            assert "second reply" not in claude_turn()[2]
            before = Path(server.adv_file(cid)).read_bytes()
            def cancelled(*args, advisor_run, **kwargs):
                advisor_run["stopped"] = True
                return dict(answer=dict(answer="late", proposal=""), error=None)

            with patch.object(agy, "agy_json", cancelled):
                stopped = send()
                view = server.adv_thread_view(cid, tid)
                assert view["turn"] == stopped["turn"] and view["gemini"]["failure"] and not view["busy"]
                assert Path(server.adv_file(cid)).read_bytes() == before
            with patch.object(agy, "agy_json", return_value=dict(answer=None, error="agy failed (no result, exit 1). It wrote: RESOURCE_EXHAUSTED")):
                send()
            assert list(server.usage_resume.active(server.STATE)) == ["gemini"]
            assert server.usage_unpause("gemini") is None and not server.usage_resume.reported(server.STATE)
            reply.write_text('{"answer":"no","proposal":"","ruling":"accept"}')
            assert send()["ok"] and Path(server.adv_file(cid)).read_bytes() == before
            start = cast.provider_start
            def flip(*args, **kw):
                config(private=True)
                return start(*args, **kw)

            count = calls.read_bytes()
            (lab / "pages/sample.md").unlink()
            (lab / "pages/sample.md").symlink_to(lab / "lab.json")
            assert server.adv_thread_view(cid, tid)["gemini"]["why"]
            assert "error" in send() and calls.read_bytes() == count
            (lab / "pages/sample.md").unlink()
            assert "error" in send() and calls.read_bytes() == count
            (lab / "pages/sample.md").write_text("Sample")
            with patch.object(agy, "MAX_BUNDLE", (lab / "pages" / engines.ADVISOR_BRIEFS[cid]).stat().st_size):
                assert "exceed" in server.adv_thread_view(cid, tid)["gemini"]["why"]
                assert "error" in send() and calls.read_bytes() == count
            with patch.object(cast, "provider_start", flip):
                assert send()["ok"]
            assert project.config()["private"] and calls.read_bytes() == count
            assert Path(server.adv_file(cid)).read_bytes() == before
