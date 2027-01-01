"""The Writer's older proposals must follow changes on the server, including one-time button tokens."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "needs Node")
class WriterRefresh(unittest.TestCase):
    def test_equal_length_changes_and_a_spent_button(self):
        js = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        start = js.index("// in the drawer of an advisor:")
        code = js[js.index("function advLog("):js.index("function settleGeminiDraft(")] + js[start:js.index('document.addEventListener("submit"', start)]
        setup = """
        const assert = require("node:assert/strict"), CAST = {writer:{}}, FAMILY = {}, window = {};
        const log = {dataset:{}, querySelectorAll:()=>[]}, archive = {disabled:true}, rename = {disabled:true};
        const $ = id => ({"adv-log":log, "adv-arch":archive, "adv-ren":rename})[id];
        const thread = {id:"t1", chat:[{}, {html:"same last reply"}]}, advSt = () => ({thread, tid:thread.id});
        let paints = 0, click, recovery = false;
        const alerts = [], alert = text => alerts.push(text);
        const pic = () => "", modelLine = pic, traceHtml = pic, compactHtml = pic, TRACE_ASK = true, turnStop = pic;
        const logEnd = () => false, logAfter = () => paints++, mine = () => true;
        const document = {addEventListener(_, fn) { click = fn; }};
        const advPost = async (_, act, body) => {
          assert.equal(act, "place"); assert.equal(body.once, "bbb");
          return recovery ? {error:"Recover from /tmp/backup", recovery:true} : {error:"Check the proposal again."};
        };
        """
        test = """
        function poll(words, token) {
          thread.chat[0] = {html:'<button class="rw-b" data-rw="place" data-once="' + token + '">' + words + '</button>'};
          advLog("writer");
        }
        poll("old", "aaa"); poll("old", "aaa"); assert.equal(paints, 1);
        assert.equal(archive.textContent, "Archive");
        assert(!archive.disabled && !rename.disabled);
        thread.archived = true; poll("old", "aaa");
        assert.equal(archive.textContent, "Restore");
        assert.equal(paints, 1, "archive changes leave the conversation alone");
        poll("new", "aaa"); assert.match(log.innerHTML, />new</);
        poll("new", "bbb"); assert.match(log.innerHTML, /data-once="bbb"/);
        assert.equal(paints, 3);
        const msg = {classList:{add(){}}};
        const button = {dataset:{rw:"place", once:"bbb", msg:"0", k:"0"}, parentNode:{querySelector:()=>msg},
          closest(s) { return s === "[data-adv-panel]" ? {dataset:{advPanel:"writer"}} : s === "button.rw-b" ? this : null; }};
        (async () => {
          await click({target:button});
          assert.equal(msg.textContent,"Check the proposal again.");
          poll("new", "ccc"); assert.match(log.innerHTML, /data-once="ccc"/);
          assert.equal(paints, 4);
          assert.deepEqual(alerts, []);
          recovery = true;
          await click({target:button});
          poll("new", "ddd");
          assert.deepEqual(alerts, ["Recover from /tmp/backup"]);
        })().catch(e => { console.error(e); process.exitCode = 1; });
        """
        result = subprocess.run(["node", "-e", setup + code + test], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
