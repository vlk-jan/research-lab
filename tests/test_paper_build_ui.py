"""Paper build controls with synthetic source folders and server replies."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_papers import papers_web, server


class PaperBuildUI(unittest.TestCase):
    def test_only_a_source_folder_gets_a_build_button_bound_to_its_name(self):
        with tempfile.TemporaryDirectory(dir=server.ROOT) as folder:
            Path(folder, "main.tex").write_text("Draft")
            rows = [("draft", folder, None, []), ("planned", None, None, [])]
            with mock.patch.object(papers_web, "papers", return_value=rows), \
                    mock.patch.object(server, "shell", side_effect=lambda title, path, body, *rest: body), \
                    mock.patch.object(server, "approve_token", return_value='a"b') as token:
                self.assertNotIn("data-paper-build", papers_web.page("planned"))
                self.assertIn('data-paper-build="draft" data-once="a&quot;b"', papers_web.page("draft"))
                token.assert_called_once_with("paper-build:draft")
                token.return_value = ""
                self.assertNotIn("data-paper-build", papers_web.page("draft"))

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_owner_click_only_retries_with_a_fresh_token(self):
        js = (Path(__file__).parents[1] / "app/assets/app.js").read_text()
        code = js[js.index("// ---- rebuild a paper"):js.index("// ---- the left panel: the one search")]
        subprocess.run(["node", "-e", """
const assert = require("node:assert/strict"), calls = [], log = {};
const status = {classList:{add(){},remove(){}},nextElementSibling:log};
const b = {dataset:{paperBuild:"draft",once:"first"}, nextElementSibling:status, addEventListener(_,fn){this.click=fn;}};
const own = () => b, mine = () => true, pressed = () => false, location = {reload(){this.done=true;}};
let reply;
async function fetch(url, opts) {
  calls.push([url,opts.method,JSON.parse(opts.body)]);
  if (reply instanceof Error) throw reply;
  return {ok:true, json:async () => reply};
}
""" + code + """
(async () => {
  const click = (isTrusted=true) => b.click({currentTarget:b,isTrusted});
  await click(false); assert.equal(calls.length,0);
  reply={error:"TeX failed",once:"next",steps:[{tool:"pdflatex",code:1}],facts:{errors:["<img>"],tail:["tail"]}};
  const first=click(); assert.equal(status.textContent,"Building…"); await click(); await first;
  assert.deepEqual(calls,[["/api/paper/draft/build","POST",{once:"first"}]]);
  assert.equal(status.textContent,"TeX failed"); assert(!b.disabled && !log.hidden);
  assert(log.textContent.includes("<img>") && log.textContent.includes("tail")); assert(!location.done);
  reply={steps:[{tool:"pdflatex",code:0}],facts:null};
  await click(); assert.deepEqual(calls[1][2],{once:"next"});
  assert(!location.done && b.disabled); assert.match(status.textContent,/did not confirm/);
  b.disabled=false; reply=new Error("connection lost"); await click();
  assert(!location.done && b.disabled && log.hidden); assert.match(status.textContent,/did not confirm/);
  b.disabled=false; reply={published:true,steps:Array(3).fill({tool:"pdflatex",code:0})};
  await click(); assert(location.done && b.disabled); assert.match(status.textContent,/PDF rebuilt/);
  b.disabled=false; location.done=false; reply={error:"Refused"};
  await click(); assert(!location.done && b.disabled && log.hidden); assert.match(status.textContent,/Reload/);
})();
"""], check=True)
