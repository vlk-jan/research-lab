"""The owner sees private-list notices without the list itself."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "needs node to run app.js")
class Notices(unittest.TestCase):
    def test_notice_once_and_web_refusal(self):
        js = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        code = js[js.index("const shownNotices"):js.index("function render()")]
        i = js.index("function refusedAdv(")
        code += js[i:js.index("\n}", i)+2]
        code += """
const assert = require("node:assert/strict"), lines = [], CAST = {owl:{name:"Owl"}}, LAB = {opened:10};
const document = {createElement:()=>({setAttribute(){}})}, $ = () => ({before:p=>lines.push(p.textContent)});
const S = {notices:[{who:"owl",provider:"ChatGPT",t:9}]}, mono = String;
providerNotices(); assert.equal(lines.length, 0);
S.notices[0].t = 11;
providerNotices(); providerNotices();
assert.deepEqual(lines, ["Owl · This text holds words of your private list. It goes to ChatGPT."]);
S.notices = [{who:"second-model",provider:"Gemini",t:11},{who:"unknown",provider:"ChatGPT",t:12}];
const own = () => ({prepend:p=>lines.push(p.textContent)});
providerNotices(); providerNotices();
assert.deepEqual(lines.slice(1), ["Second model · This text holds words of your private list. It goes to Gemini."]);
const why = text => refusedAdv({tool:"WebSearch", private:true, why:text});
assert.match(why("the list of private words in lab/lab.json could not be read"), /lab.json could not be read/);
assert.match(why("this would send the private word"), /contained a private word/);
"""
        subprocess.run(["node", "-e", code], check=True)
