"""Chat files are read only for an owner preview, never by scanning a message."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from test_run_log import APP, project, server
import agy
import chat_files
import owner
import write


class ChatFile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()
        (self.root / "Lab" / "state").mkdir(parents=True)
        for obj in (project, agy, write, server):
            p = mock.patch.object(obj, "ROOT", str(self.root))
            p.start()
            self.addCleanup(p.stop)
        for p in (mock.patch.object(project, "STATE", str(self.root / "Lab" / "state")),
                  mock.patch.object(server, "writer_deny", return_value=["Read(**/blocked.txt)", "Read(**/kept/**)"])):
            p.start()
            self.addCleanup(p.stop)

    def put(self, path, text="data"):
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(text if isinstance(text, bytes) else text.encode())
        return f

    def post(self, name, token="owner", site="same-origin", raw=None):
        h = mock.Mock()
        h.local.return_value = True
        h.path = "/api/chat-file"
        data = raw if raw is not None else json.dumps({"path": name}).encode()
        h.headers = {"Content-Length": str(len(data)), "X-Lab-Owner": token, "Sec-Fetch-Site": site}
        h.rfile = io.BytesIO(data)
        with mock.patch.object(owner, "SESSIONS", ["owner"]), mock.patch.object(owner, "SAVED", {}), \
                mock.patch.object(server, "peer_pid", return_value=None):
            server.H.do_POST(h)
        args, kw = h.send.call_args
        return kw.get("code", 200), json.loads(args[0])

    def test_owner_only_and_exact_preview(self):
        name = "src/část A.py"
        self.put(name, "Řádek 1\r\n@other.txt\n</pre><script>")
        with mock.patch.object(agy, "project_bytes", wraps=agy.project_bytes) as read:
            for token, site in (("", "same-origin"), ("wrong", "same-origin"), ("owner", "cross-site")):
                self.assertEqual(self.post(name, token, site)[0], 403)
            self.assertEqual(self.post(name, raw=b"x" * 4097)[0], 413)
            read.assert_not_called()
            self.assertEqual(self.post(name), (200, {"path": name, "text": "Řádek 1\n@other.txt\n</pre><script>"}))
            read.assert_called_once()

    def test_malformed_requests_and_sensitive_paths(self):
        for bad in (None, {}, [], 0, "", "/etc/passwd", "\\file", "./a", "a//b", "a/../b", "../x", "a\nb", "\0", "é" * 513):
            self.assertEqual(self.post(bad)[1], {"error": chat_files.REFUSED})
        for raw in (b'{', b'{"path":"a","path":"b"}', b'{"path":"a","more":true}', b'null'):
            self.assertIn("error", self.post("", raw=raw)[1])
        for path in ("Lab/lab.json", "Lab/cast.json", "Lab/state/history.md", ".git/config", ".env", ".ssh/key",
                     "keys/id_ed25519", "auth.json", "temp/app.pem", "work/secrets.txt", "api-key.csv", "blocked.txt", "kept/main.py"):
            self.put(path)
            self.assertEqual(self.post(path)[1], {"error": chat_files.REFUSED}, path)
        self.put("a.txt")
        with mock.patch.object(server, "writer_deny", side_effect=ValueError("private path")):
            self.assertEqual(self.post("a.txt")[1], {"error": chat_files.REFUSED})

    def test_equivalent_spellings_cannot_evade_read_denies(self):
        for file, denied in (("café", "cafe\u0301"), ("cafe\u0301", "café")):
            path = "docs/" + file + ".txt"
            self.put(path)
            self.assertIn("text", self.post(path)[1])
            with mock.patch.object(server, "writer_deny", return_value=["Read(**/" + denied + ".txt)"]):
                with mock.patch.object(agy, "project_bytes") as read:
                    self.assertIn("error", self.post(path)[1])
                    read.assert_not_called()
        self.assertFalse(write.denied(self.root / "other.txt", ["Read(**/[À-ž].txt)"]))
        for name in ("cafe\u0301.txt", "café.txt"):
            self.assertTrue(write.denied(self.root / name, ["Read(**/cafe?.txt)"]))
            for folder in ("café", "cafe\u0301"):
                self.assertTrue(write.denied(self.root / folder / name, ["Read(**/café/cafe?.txt)"]))

    def test_links_and_special_files(self):
        outside = self.put("../outside/a.txt")
        inside = self.put("folder/good.txt")
        (self.root / "external").symlink_to(outside.parent)
        (self.root / "internal").symlink_to(inside.parent)
        (self.root / "link").symlink_to(inside)
        (self.root / "outside").symlink_to(outside)
        os.mkfifo(self.root / "pipe")
        for path in ("external/a.txt", "internal/good.txt", "link", "outside", "pipe", "folder"):
            self.assertIn("error", self.post(path)[1], path)
        os.link(inside, self.root / "other")
        self.assertIn("error", self.post("folder/good.txt")[1])

    def test_utf8_byte_limit_controls_and_credentials(self):
        limit = chat_files.LIMIT
        self.put("note", "ě" * (limit // 2))
        self.assertEqual(len(self.post("note")[1]["text"]), limit // 2)
        for data in ("ě" * (limit // 2 + 1), b"\xff", b"data\x00", "\u202efake", "-----BEGIN OPENSSH PRIVATE KEY-----",
                     'export API_KEY="sample"', '{"password":"sample"}', "ghp_" + "x" * 30):
            self.put("note", data)
            self.assertEqual(self.post("note")[1], {"error": chat_files.REFUSED})

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_paper_send_preserves_edits_while_waiting(self):
        js = (Path(APP) / "app" / "assets" / "app.js").read_text()
        start = js.index('const ta = form.querySelector("textarea"), key = "paper:"')
        block = js[start:js.index('chatKeys(form.querySelector("textarea")', start)]
        script = r"""
const assert = require("node:assert/strict");
const LAB = {project:"test"}, storage = {}, localStorage = {getItem:k => storage[k], setItem:(k,v) => storage[k] = v};
""" + js[js.index("const objGet ="):js.index("// Enter sends")] + r"""
const field = {addEventListener(name, fn) { this[name] = fn; }};
const send = {}, msg = {}, box = {dataset:{paper:"a.md"}}, poll = () => {};
draftSet("paper:a.md", "old question");
draftSet("paper:b.md", "unrelated");
const form = {querySelector: () => field, addEventListener(name, fn) { this[name] = fn; }};
let finish;
const advPost = () => new Promise(resolve => finish = (result = {thread:"abc"}) => resolve(result));
""" + block + r"""
(async () => {
  const type = value => { ta.value = value; ta.input({target:ta}); };
  assert.equal(ta.value, "old question");
  type("failed");
  const failed = form.submit({preventDefault() {}});
  finish({error:"offline"}); await failed;
  assert.equal(draftGet("paper:a.md"), "failed");
  const other = form.submit({preventDefault() {}});
  draftSet("paper:a.md", "other tab");
  finish(); await other;
  assert.equal(draftGet("paper:a.md"), "other tab");
  for (const newer of ["question", " question ", "question\n~~~\nFile note.txt\ntext\n~~~"]) {
    type("question");
    send.disabled = false;
    const pending = form.submit({preventDefault() {}});
    type(newer);
    finish();
    await pending;
    assert.equal(ta.value, newer === "question" ? "" : newer);
    assert.equal(draftGet("paper:a.md"), ta.value);
    assert.equal(draftGet("paper:b.md"), "unrelated");
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
        subprocess.run(["node", "-e", script], check=True, timeout=10)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_preview_and_insert_are_separate_explicit_actions(self):
        js = (Path(APP) / "app" / "assets" / "app.js").read_text()
        start = js.index("(function chatFilePreview()")
        block = js[start:js.index("\n})();", start) + len("\n})();")]
        script = r"""
const assert = require("node:assert/strict");
const events = {}, calls = [];
let agent = false, finish;
const mine = e => !e.agent, pressed = () => agent;
class Element {
  constructor() { this.controls = []; this.isConnected = true; }
  setAttribute() {}
  append(el) { this.controls.push(el); el.closest = () => this; }
  after(el) { this.next = el; el.previousElementSibling = this; }
  remove() { this.isConnected = false; }
  addEventListener(name, fn) { this[name] = fn; }
  focus() { document.activeElement = this; }
}
class HTMLTextAreaElement extends Element {
  matches(sel) { return sel.includes(this.id); }
  setRangeText(t, s, e) { this.value = this.value.slice(0, s) + t + this.value.slice(e); }
  dispatchEvent(e) { events[e.type]({target:this}); }
}
const document = {addEventListener:(name, fn) => events[name] = fn, createElement:() => new Element()};
function fetch(url, opts) {
  calls.push([url, JSON.parse(opts.body).path]);
  return new Promise(resolve => finish = () => resolve({ok:true, json:async () => ({path:calls.at(-1)[1], text:"~~~\n</pre>@other.txt"})}));
}
""" + block + r"""
(async () => {
  for (const id of ["#owl-in", "#adv-in", "#arch-in", ".pd-form textarea"]) {
    const box = new HTMLTextAreaElement();
    box.id = id;
    function input(text, inputType="insertText", isTrusted=true) {
      box.value = text; box.selectionStart = box.selectionEnd = text.length;
      events.input({target:box, inputType, isTrusted});
    }
    input("@paste.txt", "insertFromPaste");
    input("@agent.txt", "insertText", false);
    input("user@example.com");
    assert.equal(box.next, undefined);
    function escape(target, expected) {
      let prevented = false, stopped = false;
      events.keydown({target, isTrusted:true, key:"Escape", preventDefault() { prevented = true; }, stopPropagation() { stopped = true; }});
      assert.equal(prevented, expected);
      assert.equal(stopped, expected);
    }
    input("@cancel.txt");
    escape(box, true);
    assert.equal(box.next.isConnected, false);
    escape(box, false);
    input("@cancel.txt");
    box.next.controls[1].focus();
    escape(document.activeElement, true);
    assert.equal(document.activeElement, box);
    assert.equal(box.next.isConnected, false);
    const before = calls.length;
    input("@typo.txtt");
    const typo = box.next;
    input("@typo.txt", "deleteContentBackward");
    assert(!typo.isConnected);
    assert(box.next.isConnected);
    assert.equal(box.next.controls[1].textContent, "Preview typo.txt");
    for (const extra of [{keyCode:229}, {isComposing:true}, {altKey:true}, {metaKey:true}, {shiftKey:true}]) {
      events.keydown({target:box, isTrusted:true, ctrlKey:true, code:"Space", ...extra,
                      preventDefault(){throw Error("intercepted another shortcut");}});
    }
    assert.equal(calls.length, before);
    input('Read @"docs/my note.md"');
    const panel = box.next, show = panel.controls[1];
    show.click({isTrusted:false});
    agent = true; show.click({isTrusted:true}); agent = false;
    assert.equal(calls.length, before);
    show.click({isTrusted:true});
    assert.deepEqual(calls.at(-1), ["/api/chat-file", "docs/my note.md"]);
    finish(); await new Promise(setImmediate);
    assert.equal(box.value, 'Read @"docs/my note.md"');
    assert.equal(panel.controls[0].next.textContent, "~~~\n</pre>@other.txt");
    panel.controls.at(-1).click({isTrusted:true});
    assert.equal(box.value, "Read \n\n~~~~\nFile docs/my note.md\n~~~\n</pre>@other.txt\n~~~~\n\n");
    assert.equal(calls.length, before + 1);
    input("@old.txt");
    const old = box.next;
    old.controls[1].focus();
    old.controls[1].click({isTrusted:true});
    assert.equal(document.activeElement, old.controls[2]);
    escape(document.activeElement, true);
    assert.equal(document.activeElement, box);
    finish(); await new Promise(setImmediate);
    assert.equal(old.controls.length, 3);
    for (const key of ["ArrowUp", "ArrowDown", "Enter"]) {
      input("@pending.txt");
      const pending = box.next;
      pending.controls[1].click({isTrusted:true});
      // History and send handlers replace the value without firing an input event.
      box.value = key === "Enter" ? "" : "older message";
      events.keydown({target:box, key, isTrusted:true, defaultPrevented:true});
      assert(!pending.isConnected);
      box.value = "@pending.txt";
      finish(); await new Promise(setImmediate);
      assert.equal(pending.controls.length, 3);
    }
    input("@shortcut.txt");
    events.keydown({target:box, isTrusted:true, ctrlKey:true, code:"Space", preventDefault(){}});
    assert.deepEqual(calls.at(-1), ["/api/chat-file", "shortcut.txt"]);
    escape(box, true);
    finish(); await new Promise(setImmediate);
    input("@stale.txt");
    const stale = box.next;
    stale.controls[1].click({isTrusted:true});
    input("new text");
    finish(); await new Promise(setImmediate);
    assert.equal(stale.controls.length, 3);
    assert.equal(box.value, "new text");
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
        subprocess.run(["node", "-e", script], check=True, timeout=10)
