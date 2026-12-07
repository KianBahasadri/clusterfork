"""Verify the Hex Firefox MV3 background typing extension, Native Messaging host, and installer wiring."""

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXT_DIR = ROOT / "hex/browser-extension"
sys.path.insert(0, str(ROOT / "hex"))
import install as hex_install  # noqa: E402


def encode_native_message(payload):
    body = json.dumps(payload).encode("utf-8")
    return struct.pack("<I", len(body)) + body


def decode_native_message(raw):
    length = struct.unpack("<I", raw[:4])[0]
    return json.loads(raw[4:4 + length].decode("utf-8")), raw[4 + length:]


class BrowserExtensionTests(unittest.TestCase):
    def test_manifest_firefox_metadata_matches_installer(self):
        manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
        gecko = manifest["browser_specific_settings"]["gecko"]
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(gecko["id"], hex_install.FIREFOX_ADDON_ID)
        self.assertEqual(gecko["strict_min_version"], "142.0")
        self.assertTrue(gecko["update_url"].endswith("/releases/latest/download/hex-typing-updates.json"))
        self.assertEqual(gecko["data_collection_permissions"], {"required": ["none"]})
        self.assertEqual(manifest["permissions"], ["nativeMessaging", "storage"])
        self.assertEqual(manifest["background"], {"scripts": ["background.js"]})
        self.assertEqual(manifest["content_scripts"][0]["js"], ["content.js"])
        self.assertTrue(manifest["content_scripts"][0]["all_frames"])
        self.assertEqual(manifest["action"]["default_popup"], "popup.html")
        self.assertEqual(manifest["sidebar_action"]["default_panel"], "popup.html")
        self.assertFalse(manifest["sidebar_action"]["open_at_install"])
        self.assertFalse((EXT_DIR / "popup.css").exists())
        self.assertTrue((EXT_DIR / "icon.svg").is_file())
        self.assertTrue((EXT_DIR / "sign.sh").is_file())

    def test_native_host_framing_options_and_exact_plan_reconstruction(self):
        text = "Hello (world) — test!\nSecond paragraph: because small birds watched early."
        with TemporaryDirectory() as state:
            env = {**os.environ, "XDG_STATE_HOME": state}
            requests = b"".join([
                encode_native_message({"action": "get_state"}),
                encode_native_message({"action": "set_options", "selected": "copy", "focus_breaks": True}),
                encode_native_message({"action": "plan", "text": text, "profile": "thoughts", "focus_breaks": False}),
                encode_native_message({"action": "plan", "text": "bad\x00nul"}),
            ])
            result = subprocess.run(
                [sys.executable, str(EXT_DIR / "native_host.py")],
                input=requests,
                env=env,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
            buf = result.stdout
            state_resp, buf = decode_native_message(buf)
            self.assertTrue(state_resp["ok"])
            self.assertEqual(state_resp["selected"], "thoughts")
            self.assertFalse(state_resp["focus_breaks"])

            opts_resp, buf = decode_native_message(buf)
            self.assertTrue(opts_resp["ok"])
            self.assertEqual(opts_resp["selected"], "copy")
            self.assertTrue(opts_resp["focus_breaks"])

            plan_resp, buf = decode_native_message(buf)
            self.assertTrue(plan_resp["ok"])
            self.assertEqual(plan_resp["profile"], "thoughts")
            self.assertGreater(plan_resp["duration"], 0)
            editor, cursor = [], 0
            for _t, key, pressed in plan_resp["events"]:
                if not pressed:
                    continue
                if key == "Key.backspace":
                    del editor[cursor - 1]
                    cursor -= 1
                elif key == "Key.left":
                    cursor -= 1
                elif key == "Key.right":
                    cursor += 1
                else:
                    editor.insert(cursor, key)
                    cursor += 1
            self.assertEqual("".join(editor), text)

            err_resp, buf = decode_native_message(buf)
            self.assertFalse(err_resp["ok"])
            self.assertIn("NUL", err_resp["error"])
            self.assertEqual(buf, b"")

    def test_installer_writes_firefox_native_host_and_cleans_retired_manifests(self):
        with TemporaryDirectory() as home_str:
            home = Path(home_str)
            # Seed retired Chrome manifests and obsolete popup.css to verify clean removal.
            obsolete_css = home / ".config/hex/browser-extension/popup.css"
            obsolete_css.parent.mkdir(parents=True, exist_ok=True)
            obsolete_css.write_text("/* old */", encoding="utf-8")
            retired_paths = []
            for rel_dir in hex_install.RETIRED_NATIVE_HOST_DIRS:
                retired = home / rel_dir / f"{hex_install.NATIVE_HOST_NAME}.json"
                retired.parent.mkdir(parents=True, exist_ok=True)
                retired.write_text("{}", encoding="utf-8")
                retired_paths.append(retired)

            changed = hex_install.install_browser_extension(home)
            self.assertTrue(changed)

            ext_target = home / ".config/hex/browser-extension"
            for name in ("manifest.json", "background.js", "content.js", "popup.html", "popup.js", "icon.svg"):
                self.assertEqual((ext_target / name).stat().st_mode & 0o777, 0o644)
            for name in ("native_host.py", "sign.sh"):
                self.assertEqual((ext_target / name).stat().st_mode & 0o777, 0o755)
            self.assertFalse(obsolete_css.exists())
            for retired in retired_paths:
                self.assertFalse(retired.exists())

            manifest_path = home / hex_install.FIREFOX_NATIVE_HOST_DIR / f"{hex_install.NATIVE_HOST_NAME}.json"
            self.assertTrue(manifest_path.is_file())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["name"], hex_install.NATIVE_HOST_NAME)
            self.assertEqual(manifest["path"], str(ext_target / "native_host.py"))
            self.assertEqual(manifest["type"], "stdio")
            self.assertEqual(manifest["allowed_extensions"], [hex_install.FIREFOX_ADDON_ID])
            self.assertNotIn("allowed_origins", manifest)

            # Idempotent second install reports no changes.
            self.assertFalse(hex_install.install_browser_extension(home))

    def test_background_and_content_scripts_end_to_end_in_node_vm(self):
        script = r"""
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const extDir = process.argv[2];
const manifest = JSON.parse(fs.readFileSync(path.join(extDir, 'manifest.json'), 'utf8'));
const bgSource = fs.readFileSync(path.join(extDir, 'background.js'), 'utf8');
const contentSource = fs.readFileSync(path.join(extDir, 'content.js'), 'utf8');

class FakeEvent {
  constructor(type, init = {}) {
    this.type = type;
    this.bubbles = Boolean(init.bubbles);
    this.cancelable = Boolean(init.cancelable);
    this.composed = Boolean(init.composed);
    this.defaultPrevented = false;
    this.key = init.key;
    this.code = init.code;
    this.shiftKey = Boolean(init.shiftKey);
    this.inputType = init.inputType;
    this.data = init.data ?? null;
  }
  preventDefault() {
    if (this.cancelable) this.defaultPrevented = true;
  }
}

class FakeNode {
  constructor(nodeType, tagName = '') {
    this.nodeType = nodeType;
    this.tagName = tagName;
    this.parentNode = null;
    this.childNodes = [];
    this.isConnected = true;
    this._listeners = [];
  }
  get parentElement() {
    return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null;
  }
  get nextSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    return idx >= 0 && idx + 1 < this.parentNode.childNodes.length ? this.parentNode.childNodes[idx + 1] : null;
  }
  contains(node) {
    let cur = node;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentNode;
    }
    return false;
  }
  appendChild(child) {
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }
  insertBefore(child, ref) {
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    if (!ref) {
      this.childNodes.push(child);
    } else {
      const idx = this.childNodes.indexOf(ref);
      this.childNodes.splice(idx >= 0 ? idx : this.childNodes.length, 0, child);
    }
    return child;
  }
  removeChild(child) {
    const idx = this.childNodes.indexOf(child);
    if (idx >= 0) this.childNodes.splice(idx, 1);
    child.parentNode = null;
    return child;
  }
  addEventListener(type, fn) {
    this._listeners.push({ type, fn });
  }
  dispatchEvent(ev) {
    for (const entry of [...this._listeners]) {
      if (entry.type === ev.type) entry.fn(ev);
    }
    return !ev.defaultPrevented;
  }
}

class FakeText extends FakeNode {
  constructor(data) {
    super(3);
    this.data = String(data);
  }
  insertData(offset, text) {
    this.data = this.data.slice(0, offset) + text + this.data.slice(offset);
  }
  deleteData(offset, count) {
    this.data = this.data.slice(0, offset) + this.data.slice(offset + count);
  }
  splitText(offset) {
    const tail = new FakeText(this.data.slice(offset));
    this.data = this.data.slice(0, offset);
    if (this.parentNode) {
      this.parentNode.insertBefore(tail, this.nextSibling);
    }
    return tail;
  }
}

class FakeElement extends FakeNode {
  constructor(tagName, attrs = {}) {
    super(1, tagName.toUpperCase());
    this.attrs = new Map(Object.entries(attrs));
    this.value = '';
    this.selectionStart = 0;
    this.selectionEnd = 0;
    this.disabled = false;
    this.readOnly = false;
    this.type = attrs.type || 'text';
    this.isContentEditable = attrs.contenteditable === 'true' || attrs.contenteditable === '';
  }
  getAttribute(name) {
    return this.attrs.has(name) ? this.attrs.get(name) : null;
  }
  setSelectionRange(start, end) {
    this.selectionStart = start;
    this.selectionEnd = end;
  }
}

class FakeRange {
  constructor() {
    this.startContainer = null;
    this.startOffset = 0;
    this.endContainer = null;
    this.endOffset = 0;
    this.collapsed = true;
  }
  setStart(node, offset) {
    this.startContainer = node;
    this.startOffset = offset;
    this.endContainer = node;
    this.endOffset = offset;
    this.collapsed = true;
  }
  collapse(toStart) {
    if (toStart) {
      this.endContainer = this.startContainer;
      this.endOffset = this.startOffset;
    } else {
      this.startContainer = this.endContainer;
      this.startOffset = this.endOffset;
    }
    this.collapsed = true;
  }
  cloneRange() {
    const copy = new FakeRange();
    copy.startContainer = this.startContainer;
    copy.startOffset = this.startOffset;
    copy.endContainer = this.endContainer;
    copy.endOffset = this.endOffset;
    copy.collapsed = this.collapsed;
    return copy;
  }
  insertNode(node) {
    if (this.startContainer.nodeType === 1) {
      const ref = this.startContainer.childNodes[this.startOffset] || null;
      this.startContainer.insertBefore(node, ref);
    } else if (this.startContainer.nodeType === 3) {
      const parent = this.startContainer.parentNode;
      const tail = this.startContainer.splitText(this.startOffset);
      parent.insertBefore(node, tail);
    }
  }
  deleteContents() {
    this.collapsed = true;
  }
}

function serializeEditable(root) {
  let out = '';
  for (const child of root.childNodes) {
    if (child.nodeType === 3) out += child.data;
    else if (child.nodeType === 1 && child.tagName === 'BR') out += '\n';
    else out += serializeEditable(child);
  }
  return out;
}

function createPortPair(name) {
  const leftListeners = { msg: [], disc: [] };
  const rightListeners = { msg: [], disc: [] };
  let closed = false;
  const left = {
    name,
    onMessage: { addListener: (fn) => leftListeners.msg.push(fn) },
    onDisconnect: { addListener: (fn) => leftListeners.disc.push(fn) },
    postMessage(msg) {
      if (closed) throw new Error('Port closed');
      queueMicrotask(() => {
        rightListeners.msg.forEach((fn) => fn(msg));
      });
    },
    disconnect() {
      if (closed) return;
      closed = true;
      queueMicrotask(() => rightListeners.disc.forEach((fn) => fn()));
    },
  };
  const right = {
    name,
    onMessage: { addListener: (fn) => rightListeners.msg.push(fn) },
    onDisconnect: { addListener: (fn) => rightListeners.disc.push(fn) },
    postMessage(msg) {
      if (closed) throw new Error('Port closed');
      queueMicrotask(() => {
        leftListeners.msg.forEach((fn) => fn(msg));
      });
    },
    disconnect() {
      if (closed) return;
      closed = true;
      queueMicrotask(() => leftListeners.disc.forEach((fn) => fn()));
    },
  };
  return [left, right];
}

function loadContentFrame(initialTarget) {
  let connectHandler = null;
  let messageHandler = null;
  const sentMessages = [];
  const docListeners = [];

  const doc = {
    activeElement: initialTarget,
    hasFocus: () => false,
    addEventListener(type, fn) {
      docListeners.push({ type, fn });
    },
    dispatchEvent(ev) {
      docListeners.filter((l) => l.type === ev.type).forEach((l) => l.fn(ev));
      return true;
    },
    createRange: () => new FakeRange(),
    createTextNode: (t) => new FakeText(t),
    createElement: (tag) => new FakeElement(tag),
  };

  const sandbox = {
    window: null,
    document: doc,
    KeyboardEvent: FakeEvent,
    InputEvent: FakeEvent,
    Event: FakeEvent,
    HTMLTextAreaElement: FakeElement,
    HTMLInputElement: FakeElement,
    Date,
    browser: {
      runtime: {
        onMessage: { addListener: (fn) => { messageHandler = fn; } },
        onConnect: { addListener: (fn) => { connectHandler = fn; } },
        sendMessage: (msg) => {
          sentMessages.push(msg);
          return Promise.resolve();
        },
      },
    },
  };
  sandbox.window = sandbox;
  sandbox.window.getSelection = () => ({ rangeCount: 0, removeAllRanges() {}, addRange() {} });
  vm.runInNewContext(contentSource, sandbox, { filename: 'content.js' });
  return { doc, sentMessages, messageHandler, connectHandler };
}

(async () => {
  // 1. Load background.js with mock Firefox APIs.
  const sessionStore = {};
  const badgeHistory = [];
  const broadcasts = [];
  let bgMessageHandler = null;
  let tabRemovedHandler = null;
  let nextNativePlan = null;
  let fetchResponseVersion = '1.2.0';
  let fetchCount = 0;
  let currentContentFrame = null;

  const bgSandbox = {
    console,
    Date,
    Math,
    Number,
    Set,
    Map,
    Promise,
    Error,
    AbortController,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    fetch: async () => {
      fetchCount += 1;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          addons: {
            [manifest.browser_specific_settings.gecko.id]: {
              updates: [{ version: fetchResponseVersion }],
            },
          },
        }),
      };
    },
    browser: {
      runtime: {
        getManifest: () => manifest,
        getPlatformInfo: async () => ({ os: 'linux' }),
        onMessage: { addListener: (fn) => { bgMessageHandler = fn; } },
        sendMessage: (msg) => {
          broadcasts.push(msg);
          return Promise.resolve();
        },
        sendNativeMessage: async (_host, payload) => {
          if (payload.action === 'get_state') {
            return { ok: true, selected: 'thoughts', focus_breaks: false, trained: { thoughts: true, copy: false }, profiles: { thoughts: 'Thinking typing', copy: 'Copy typing' } };
          }
          if (payload.action === 'plan') {
            return nextNativePlan;
          }
          return { ok: true };
        },
      },
      storage: {
        session: {
          get: async (keys) => {
            const out = {};
            for (const k of keys) if (k in sessionStore) out[k] = sessionStore[k];
            return out;
          },
          set: async (obj) => { Object.assign(sessionStore, obj); },
        },
      },
      action: {
        setBadgeText: async (opts) => { badgeHistory.push(opts); },
        setBadgeBackgroundColor: async () => {},
        setBadgeTextColor: async () => {},
      },
      tabs: {
        onRemoved: { addListener: (fn) => { tabRemovedHandler = fn; } },
        connect: (_tabId, opts) => {
          const [bgPort, contentPort] = createPortPair(opts.name);
          currentContentFrame.connectHandler(contentPort);
          return bgPort;
        },
      },
    },
  };
  vm.runInNewContext(bgSource, bgSandbox, { filename: 'background.js' });

  // 2. Verify update check + session cache.
  const upd1 = await bgMessageHandler({ type: 'get-update-status' });
  assert.equal(upd1.status, 'update-available');
  assert.equal(upd1.latestVersion, '1.2.0');
  assert.equal(fetchCount, 1);

  const upd2 = await bgMessageHandler({ type: 'get-update-status' });
  assert.equal(upd2.status, 'update-available');
  assert.equal(fetchCount, 1, 'second call should hit session cache');

  // 3. Test end-to-end typing into <textarea> (including Backspace, Left/Right, newline, Unicode).
  const textarea = new FakeElement('textarea', { 'aria-label': 'Essay draft' });
  let changeEvents = 0;
  textarea.addEventListener('change', () => { changeEvents += 1; });
  currentContentFrame = loadContentFrame(textarea);

  await currentContentFrame.messageHandler({ type: 'query-target' });
  assert.equal(currentContentFrame.sentMessages[0].type, 'frame-target');
  assert.equal(currentContentFrame.sentMessages[0].hasTarget, true);
  assert.equal(currentContentFrame.sentMessages[0].label, 'Essay draft');

  // Simulate user switching tabs (blurred page) before typing starts.
  currentContentFrame.doc.activeElement = null;

  const events = [
    [0.000, 'H', true], [0.002, 'H', false],
    [0.004, 'x', true], [0.006, 'x', false],
    [0.008, 'Key.backspace', true], [0.010, 'Key.backspace', false],
    [0.012, 'i', true], [0.014, 'i', false],
    [0.016, '!', true], [0.018, '!', false],
    [0.020, 'Key.left', true], [0.022, 'Key.left', false],
    [0.024, ' ', true], [0.026, ' ', false],
    [0.028, 'Key.right', true], [0.030, 'Key.right', false],
    [0.032, '\n', true], [0.034, '\n', false],
    [0.036, 'é', true], [0.038, 'é', false],
  ];
  nextNativePlan = { ok: true, profile: 'thoughts', focus_breaks: false, duration: 0.038, events };

  const startRes = await bgMessageHandler({
    type: 'start-typing',
    tabId: 7,
    frameId: 0,
    text: 'Hi !\né',
    profile: 'thoughts',
    focus_breaks: false,
  });
  assert.equal(startRes.ok, true, startRes.error);

  await new Promise((r) => setTimeout(r, 140));
  const doneRes = await bgMessageHandler({ type: 'get-session' });
  assert.equal(doneRes.session.state, 'completed');
  assert.equal(textarea.value, 'Hi !\né');
  assert.equal(changeEvents, 1);
  assert.equal(badgeHistory[badgeHistory.length - 1].text, '');

  // 4. Test end-to-end typing into contenteditable (including <br> and Left/Right crossing <br>).
  const editor = new FakeElement('div', { contenteditable: 'true', 'aria-label': 'Compose' });
  currentContentFrame = loadContentFrame(editor);
  await currentContentFrame.messageHandler({ type: 'query-target' });
  currentContentFrame.doc.activeElement = null;

  const ceEvents = [
    [0.000, 'A', true], [0.002, 'A', false],
    [0.004, '\n', true], [0.006, '\n', false],
    [0.008, 'C', true], [0.010, 'C', false],
    [0.012, 'Key.left', true], [0.014, 'Key.left', false],
    [0.016, 'Key.left', true], [0.018, 'Key.left', false],
    [0.020, 'B', true], [0.022, 'B', false],
    [0.024, 'Key.right', true], [0.026, 'Key.right', false],
    [0.028, 'Key.right', true], [0.030, 'Key.right', false],
    [0.032, '!', true], [0.034, '!', false],
  ];
  nextNativePlan = { ok: true, profile: 'thoughts', focus_breaks: false, duration: 0.034, events: ceEvents };

  const ceStart = await bgMessageHandler({
    type: 'start-typing',
    tabId: 8,
    frameId: 0,
    text: 'AB\nC!',
    profile: 'thoughts',
    focus_breaks: false,
  });
  assert.equal(ceStart.ok, true, ceStart.error);

  await new Promise((r) => setTimeout(r, 140));
  const ceDone = await bgMessageHandler({ type: 'get-session' });
  assert.equal(ceDone.session.state, 'completed');
  assert.equal(serializeEditable(editor), 'AB\nC!');

  // 5. Test beforeinput preventDefault() delegates cleanly to framework editor without double-mutating.
  const rich = new FakeElement('div', { contenteditable: 'true' });
  let richHandled = '';
  rich.addEventListener('beforeinput', (ev) => {
    ev.preventDefault();
    if (ev.inputType === 'insertText') richHandled += ev.data;
  });
  currentContentFrame = loadContentFrame(rich);
  nextNativePlan = {
    ok: true,
    profile: 'thoughts',
    focus_breaks: false,
    duration: 0.01,
    events: [[0.0, 'O', true], [0.002, 'O', false], [0.004, 'K', true], [0.006, 'K', false]],
  };
  const richStart = await bgMessageHandler({ type: 'start-typing', tabId: 9, frameId: 0, text: 'OK' });
  assert.equal(richStart.ok, true);
  await new Promise((r) => setTimeout(r, 80));
  assert.equal(richHandled, 'OK');
  assert.equal(serializeEditable(rich), '', 'content.js must not double-mutate when beforeinput is prevented');

  // 6. Test pause/resume + tab close stops cleanly.
  const input = new FakeElement('input', { type: 'text' });
  currentContentFrame = loadContentFrame(input);
  nextNativePlan = {
    ok: true,
    profile: 'thoughts',
    focus_breaks: false,
    duration: 1.0,
    events: [[0.0, 'a', true], [0.01, 'a', false], [0.5, 'b', true], [0.51, 'b', false]],
  };
  const s3 = await bgMessageHandler({ type: 'start-typing', tabId: 10, frameId: 0, text: 'ab' });
  assert.equal(s3.ok, true);
  const paused = await bgMessageHandler({ type: 'pause-typing' });
  assert.equal(paused.ok, true);
  assert.equal(paused.session.state, 'paused');
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(badgeHistory.some((b) => b.tabId === 10 && b.text === 'PAUS'));
  const resumed = await bgMessageHandler({ type: 'resume-typing' });
  assert.equal(resumed.ok, true);
  assert.equal(resumed.session.state, 'running');
  tabRemovedHandler(10);
  await new Promise((r) => setTimeout(r, 40));
  const afterClose = await bgMessageHandler({ type: 'get-session' });
  assert.equal(afterClose.session.state, 'error');
  assert.match(afterClose.session.error, /closed/i);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
        result = subprocess.run(
            ["node", "-", str(EXT_DIR)],
            input=script,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
