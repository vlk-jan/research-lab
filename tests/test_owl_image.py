"""No live providers. Exercise the owner POST and inspect only a temporary image of synthetic pixels."""
import base64
import io
import json
from pathlib import Path
import struct
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock
import zlib

from test_second_model import server as sv
import owner


class OwlImage(unittest.TestCase):
    def setUp(self):
        self.image = dict(width=2, height=1, rgba=base64.b64encode(bytes(range(8))).decode())
        self.enterContext(patch.object(owner, "SESSIONS", ["owner"]))
        self.dir = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(sv, "guard_home", return_value=str(Path(self.dir).resolve())))
        self.enterContext(patch.object(sv.castlib, "family_problem", return_value=None))
        self.enterContext(patch.object(sv.castlib, "provider_start", side_effect=AssertionError))
        self.gemini = self.enterContext(patch("agy.ask_owl", side_effect=AssertionError))
        self.log = self.enterContext(patch.object(sv.castlib, "log_put"))
        self.provider = self.enterContext(patch.object(sv.castlib, "provider_text"))
        self.claude = self.enterContext(patch.object(sv, "ask_owl_claude", side_effect=AssertionError))
        self.enterContext(patch("owl_page.about", return_value="No page."))

    def post(self, session="owner", site="same-origin", **kw):
        raw = json.dumps(dict(dict(question="What?", pick=dict(family="chatgpt"), image=self.image), **kw)).encode()
        h = Mock(path="/api/ask", rfile=io.BytesIO(raw),
                 headers={"Content-Length": str(len(raw)), "X-Lab-Owner": session, "Sec-Fetch-Site": site})
        sv.H.do_POST(h)
        return json.loads(h.send.call_args.args[0])

    def test_full_hd_fits_only_the_owl_route(self):
        image = dict(width=1920, height=1080, rgba=base64.b64encode(bytes(1920 * 1080 * 4)).decode())
        with patch.object(sv, "ask_owl", return_value=("received", None)) as owl:
            self.assertEqual(self.post(image=image).get("text"), "received")
            self.assertEqual(owl.call_args.kwargs["image"], image)
        for route, n in (("/api/archmage", 8 << 20), ("/api/ask", 12 << 20), ("/api/chat-file", 4096)):
            h = Mock(path=route, headers={"Content-Length": str(n + 1), "X-Lab-Owner": "owner", "Sec-Fetch-Site": "same-origin"})
            sv.H.do_POST(h)
            self.assertEqual(h.send.call_args.kwargs.get("code"), 413)
            h.rfile.read.assert_not_called()

    def test_text_answer_requires_a_successful_run_and_its_own_file(self):
        for mode in ("failed", "linked", "ok"):
            def answer(cmd, **kw):
                out = Path(cmd[cmd.index("-o") + 1])
                if mode == "linked":
                    target = Path(self.dir, "other")
                    target.write_text("unrelated")
                    out.symlink_to(target)
                else:
                    out.write_text("draft")
                return subprocess.CompletedProcess(cmd, int(mode == "failed"), stdout="", stderr="failed run")

            self.provider.side_effect = answer
            text, error = sv.ask_owl("", "", "What?", [], pick=dict(family="chatgpt"))
            self.assertEqual((text, error), ("draft", None) if mode == "ok" else (None, "failed run"))
            self.assertEqual(self.log.call_args.args[0]["status"], "done" if mode == "ok" else "failed")
            cmd = self.provider.call_args.args[0]
            self.assertFalse(Path(cmd[cmd.index("-o") + 1]).exists())

    def test_owner_only_fixed_attachment_cleaned_on_success(self):
        def answer(cmd, **kw):
            self.assertEqual(kw["family"], "chatgpt")
            self.assertEqual(cmd.count("--image"), 1)
            path = Path(cmd[cmd.index("--image") + 1])
            self.assertTrue(path.is_relative_to(Path(self.dir).resolve()))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            raw = path.read_bytes()
            self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", raw[16:24]), (2, 1))
            self.assertEqual(zlib.decompress(raw[41:41 + int.from_bytes(raw[33:37])]), b"\0" + bytes(range(8)))
            self.assertNotIn(str(path), cmd[-1])
            self.assertNotIn(self.image["rgba"], " ".join(cmd))
            out = Path(cmd[cmd.index("-o") + 1])
            self.assertEqual(out.parent, path.parent)
            out.write_text("A synthetic image.")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        self.provider.side_effect = answer
        self.assertEqual(self.post().get("text"), "A synthetic image.")
        self.assertEqual(list(Path(self.dir).iterdir()), [])
        self.assertNotIn(self.image["rgba"], str(self.log.call_args))
        self.assertNotIn("What?", str(self.log.call_args))

    def test_rejects_untrusted_formats_providers_and_wrong_origin_without_a_call(self):
        for bad in (dict(session=""), dict(site="none"), dict(pick=None), dict(pick={"family":"claude"}),
                    dict(pick={"family":"gemini"}), dict(pick={"family":"metacentrum"})):
            self.assertIn("error", self.post(**bad))
        for image in (None, "/tmp/test.png", {}, dict(self.image, path="x"), dict(self.image, width=True),
                      dict(self.image, height=0), dict(self.image, height=5000), dict(self.image, width=4096, height=4096),
                      dict(self.image, rgba="AA=="), dict(self.image, rgba="!" * 12), dict(self.image, rgba="x" * 8000)):
            self.assertIn("error", self.post(image=image))
        self.provider.assert_not_called()
        self.claude.assert_not_called()
        self.gemini.assert_not_called()

    def test_privacy_and_cleanup_on_timeout_or_policy_change(self):
        for k in ("private", "private_images"):
            with patch.object(sv.project, "config", return_value=dict(sv.project.config(), **{k:True})):
                self.assertIn("private", self.post()["error"].lower())
        self.provider.assert_not_called()
        self.claude.assert_not_called()
        self.gemini.assert_not_called()
        for error in (subprocess.TimeoutExpired("codex", 240), sv.castlib.ProviderBlocked("changed")):
            self.provider.side_effect = error
            self.assertIn("error", self.post())
            self.assertEqual(list(Path(self.dir).iterdir()), [])

    def test_refuse_a_private_folder_inside_project_and_a_linked_answer(self):
        with patch.object(sv, "guard_home", return_value=sv.ROOT):
            self.assertIn("error", self.post())
        self.provider.assert_not_called()
        def symlink(cmd, **kw):
            Path(cmd[cmd.index("-o") + 1]).symlink_to(__file__)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        self.provider.side_effect = symlink
        self.assertIn("error", self.post())
        self.assertEqual(list(Path(self.dir).iterdir()), [])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_paste_is_previewed_only_then_sent_once_and_removed_from_history(self):
        js = (Path(__file__).resolve().parents[1] / "app/assets/app.js").read_text()
        script = """
const assert = require("node:assert/strict"), posts = [], store = {}, text = {value:"Question"};
const sessionStorage = {getItem:k=>store[k],setItem:(k,v)=>store[k]=v,removeItem:k=>delete store[k]};
const view = {children:[],replaceChildren(){this.children=[];},append(...a){this.children.push(...a);}};
const $ = id=>id==="owl-image" ? view : text, CAST = {owl:{now:{family:"claude"}}}, location = {pathname:"/x"};
const owlLog = ()=>{}, owlQuote = ()=>{}, draftDrop = ()=>"", answered = ()=>true;
const document = {createElement:()=>({setAttribute(){},getContext:()=>({fillRect(){},drawImage(){},getImageData:()=>({data:new Uint8Array([0,1,2,3])})})})};
let closed = 0;
const createImageBitmap = async () => ({width:1,height:1,close(){closed++;}});
let release, hold = false;
const fetch = async (url, opts) => {posts.push(JSON.parse(opts.body)); if (hold) return new Promise((_,no)=>release=no); return {json:async()=>({text:"Answer"})};};
const draftGet = () => "", draftSet = () => {}, draftInput = (k,e) => e.target.value;
const h = new DataView(new ArrayBuffer(24));
[0x89504e47,0x0d0a1a0a,13,0x49484452,1,1].forEach((v,i)=>h.setUint32(i*4,v));
const file = {size:42,type:"image/png",slice:()=>({arrayBuffer:()=>h.buffer})};
const event = {preventDefault(){},clipboardData:{files:[file]}};
""" + js[js.index("let OWL ="):js.index("const owlPage =")] + js[js.index("let OWL_IMAGE ="):js.index("function owlBuild()")] + """
(async()=>{
  await owlPaste(event); assert.equal(closed,1); assert.ok(!view.hidden);
  await owlAsk(); assert.equal(posts.length,0); assert.equal(text.value,"Question");
  CAST.owl.now.family = "chatgpt"; await owlAsk(); assert.equal(posts.length,0);
  view.children.find(el => el.textContent === "Choose ChatGPT").onclick();
  await owlAsk();
  assert.equal(posts[0].image.rgba,"AAECAw=="); assert.equal(OWL_IMAGE,null);
  assert.ok(!JSON.stringify(store).includes("AAECAw=="));
  text.value="Again"; await owlAsk(); assert.ok(!JSON.stringify(posts[1]).includes("AAECAw=="));
  hold = true; OWL_QUOTE = "passage"; text.value = "original"; await owlPaste(event);
  const old = OWL_IMAGE, retry = owlAsk(); release(); await retry;
  assert.equal(OWL_IMAGE,old); assert.equal(OWL_QUOTE,"passage"); assert.equal(text.value,"original");
  text.value = "recalled from history"; await owlAsk();
  assert.equal(posts.length,3); assert.equal(OWL_IMAGE,old); assert.match(old.error,/failed question/);
  text.value = "original"; OWL_QUOTE = "different quote"; await owlAsk();
  assert.equal(posts.length,3); assert.equal(OWL_IMAGE,old);
  OWL_QUOTE = "passage";
  const stale = owlAsk(); text.value = "different"; owlEdited({target:text}); release(); await stale;
  assert.equal(OWL_IMAGE,null); assert.equal(OWL_QUOTE,""); assert.equal(text.value,"different");
  hold = false; await owlAsk(); assert.ok(!posts.at(-1).image);
  hold = true; await owlPaste(event); const replace = owlAsk(); await owlPaste(event); const newer = OWL_IMAGE;
  release(); await replace; assert.equal(OWL_IMAGE,newer);
  const forgotten = owlAsk(); OWL_GEN++; OWL_BUSY = false; release(); await forgotten; assert.equal(OWL_IMAGE,null);
  await owlPaste(event); OWL_QUOTE = "earlier"; text.value = "retry"; const resent = owlAsk(); release(); await resent;
  text.value = "new question"; owlEdited({target:text}); assert.equal(OWL_IMAGE,null); assert.equal(OWL_QUOTE,"");
  await owlPaste(event); OWL_QUOTE = "earlier"; const failed = owlAsk(); release(); await failed;
  OWL_QUOTE = "newly selected passage"; text.value = "about that passage"; owlEdited({target:text});
  assert.equal(OWL_IMAGE,null); assert.equal(OWL_QUOTE,"newly selected passage");
  const pending = owlPaste(event); view.children.at(-1).onclick(); await pending;
  assert.equal(OWL_IMAGE,null);
  h.setUint32(16, 5000); await owlPaste(event); text.value="keep"; await owlAsk();
  assert.equal(posts.length,9); assert.equal(text.value,"keep");
})().catch(err=>{console.error(err); process.exitCode=1;});
"""
        subprocess.run(["node", "-e", script], check=True)
