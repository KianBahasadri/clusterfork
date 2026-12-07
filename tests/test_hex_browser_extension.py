"""Verify the Hex background browser extension, Native Messaging host, and installer wiring."""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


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
    def test_manifest_public_key_matches_installer_extension_id(self):
        manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
        der = base64.b64decode(manifest["key"])
        ext_id = hashlib.sha256(der).hexdigest()[:32].translate(
            str.maketrans("0123456789abcdef", "abcdefghijklmnop")
        )
        self.assertEqual(ext_id, hex_install.BROWSER_EXTENSION_ID)
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertIn("debugger", manifest["permissions"])
        self.assertIn("nativeMessaging", manifest["permissions"])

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
            # Reconstruct final text from returned events.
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

    def test_installer_writes_executable_native_host_and_browser_manifests(self):
        with TemporaryDirectory() as home_str:
            home = Path(home_str)
            changed = hex_install.install_browser_extension(home)
            self.assertTrue(changed)
            host_script = home / ".config/hex/browser-extension/native_host.py"
            self.assertTrue(host_script.is_file())
            self.assertEqual(host_script.stat().st_mode & 0o777, 0o755)
            for rel_dir in hex_install.NATIVE_HOST_DIRS:
                manifest_path = home / rel_dir / f"{hex_install.NATIVE_HOST_NAME}.json"
                self.assertTrue(manifest_path.is_file())
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                self.assertEqual(manifest["name"], hex_install.NATIVE_HOST_NAME)
                self.assertEqual(manifest["path"], str(host_script))
                self.assertEqual(manifest["type"], "stdio")
                self.assertEqual(
                    manifest["allowed_origins"],
                    [f"chrome-extension://{hex_install.BROWSER_EXTENSION_ID}/"],
                )
            # Idempotent second install reports no changes.
            self.assertFalse(hex_install.install_browser_extension(home))

    def test_background_worker_dispatches_cdp_events_pauses_and_cleans_up(self):
        script = r"""
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';

const bg = await import(pathToFileURL(process.argv[2]).href);

// 1. Validate URL guard.
assert.equal(bg.isDebuggableUrl('https://docs.google.com/document/d/1'), true);
assert.equal(bg.isDebuggableUrl('chrome://extensions'), false);
assert.equal(bg.isDebuggableUrl('brave://settings'), false);

// 2. Simulate full TypingSession with CDP commands, Backspace, Left/Right, Shift+Enter, Unicode.
const commands = [];
let attached = false;
let focusEmulated = false;
let clockMs = 1000;
const api = {
  debugger: {
    async attach(_target, version) { assert.equal(version, '1.3'); attached = true; },
    async detach() { attached = false; },
    async sendCommand(_target, method, params) {
      if (method === 'Emulation.setFocusEmulationEnabled') {
        focusEmulated = params.enabled;
        return;
      }
      if (method === 'Input.dispatchKeyEvent') {
        commands.push(params);
      }
    },
    onDetach: { addListener() {} },
  },
  runtime: {
    getPlatformInfo(cb) { cb({os: 'linux'}); },
  },
};

const events = [
  [0.00, 'H', true], [0.01, 'H', false],
  [0.02, 'x', true], [0.03, 'x', false],
  [0.04, 'Key.backspace', true], [0.05, 'Key.backspace', false],
  [0.06, 'i', true], [0.07, 'i', false],
  [0.08, '!', true], [0.09, '!', false],
  [0.10, 'Key.left', true], [0.11, 'Key.left', false],
  [0.12, ' ', true], [0.13, ' ', false],
  [0.14, 'Key.right', true], [0.15, 'Key.right', false],
  [0.16, '\n', true], [0.17, '\n', false],
  [0.18, 'é', true], [0.19, 'é', false],
];

const session = new bg.TypingSession(api, {
  tabId: 7,
  tabTitle: 'Essay',
  tabUrl: 'https://example.com',
  events,
  duration: 0.19,
  now: () => clockMs,
  sleepFn: async (ms) => { clockMs += ms; },
  keepaliveMs: 0,
});
await session.start();
assert.equal(session.state, 'completed');
assert.equal(attached, false);
assert.equal(focusEmulated, false);

// Reconstruct text from dispatched CDP commands.
const buf = [];
let cursor = 0;
for (const cmd of commands) {
  if (cmd.type === 'rawKeyDown' && cmd.key === 'Backspace') {
    buf.splice(cursor - 1, 1);
    cursor -= 1;
  } else if (cmd.type === 'rawKeyDown' && cmd.key === 'ArrowLeft') {
    cursor -= 1;
  } else if (cmd.type === 'rawKeyDown' && cmd.key === 'ArrowRight') {
    cursor += 1;
  } else if (cmd.type === 'keyDown' && cmd.key === 'Enter') {
    assert.equal(cmd.modifiers, 8);
    buf.splice(cursor, 0, '\n');
    cursor += 1;
  } else if ((cmd.type === 'keyDown' || cmd.type === 'char') && cmd.text) {
    buf.splice(cursor, 0, cmd.text);
    cursor += 1;
  }
}
assert.equal(buf.join(''), 'Hi !\né');

// 3. Test pause/resume shifts startedAt without bursting, and stop cleans up.
let stepCount = 0;
let pauseClock = 5000;
const session2 = new bg.TypingSession(api, {
  tabId: 8,
  events: [
    [0.0, 'a', true], [0.02, 'a', false],
    [0.2, 'b', true], [0.22, 'b', false],
  ],
  duration: 0.22,
  now: () => pauseClock,
  sleepFn: async (ms) => {
    stepCount++;
    if (stepCount === 2) {
      assert.equal(session2.pause(), true);
      pauseClock += 10_000; // 10 seconds paused
      assert.equal(session2.resume(), true);
    }
    pauseClock += ms;
  },
  keepaliveMs: 0,
});
await session2.start();
assert.equal(session2.state, 'completed');
assert.ok(session2.startedAt >= 15_000, `expected startedAt shift, got ${session2.startedAt}`);

// 4. Test detach stops active session cleanly.
let detachResolve;
const session3 = new bg.TypingSession(api, {
  tabId: 9,
  events: [[0.0, 'a', true], [5.0, 'a', false]],
  duration: 5.0,
  now: () => 1000,
  sleepFn: (_ms, signal) => new Promise((resolve) => {
    detachResolve = () => resolve();
    signal.addEventListener('abort', resolve, {once: true});
  }),
  keepaliveMs: 0,
});
const p3 = session3.start();
await new Promise((r) => setTimeout(r, 10));
session3.handleDetached('canceled_by_user');
await p3;
assert.equal(session3.state, 'error');
assert.match(session3.error, /canceled_by_user/);
"""
        result = subprocess.run(
            ["node", "--input-type=module", "-", str(EXT_DIR / "background.js")],
            input=script,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
