/**
 * Hex Background Typing MV3 Service Worker.
 *
 * Uses Native Messaging to call Hex's Python BioCadence engine and dispatches
 * trusted CDP Input.dispatchKeyEvent transitions to a target tab in the
 * background with Emulation.setFocusEmulationEnabled.
 */

export const NATIVE_HOST_NAME = "io.github.kianbahasadri.hex_typing";
const PROTOCOL_VERSION = "1.3";
const KEEPALIVE_INTERVAL_MS = 20_000;
const BLOCKED_URL_PREFIXES = ["chrome://", "edge://", "brave://", "chrome-extension://", "about:", "devtools://"];

const PUNCT_MAP = {
  " ": { code: "Space", vk: 32, shifted: false, unshifted: " " },
  "`": { code: "Backquote", vk: 192, shifted: false, unshifted: "`" },
  "~": { code: "Backquote", vk: 192, shifted: true, unshifted: "`" },
  "!": { code: "Digit1", vk: 49, shifted: true, unshifted: "1" },
  "@": { code: "Digit2", vk: 50, shifted: true, unshifted: "2" },
  "#": { code: "Digit3", vk: 51, shifted: true, unshifted: "3" },
  "$": { code: "Digit4", vk: 52, shifted: true, unshifted: "4" },
  "%": { code: "Digit5", vk: 53, shifted: true, unshifted: "5" },
  "^": { code: "Digit6", vk: 54, shifted: true, unshifted: "6" },
  "&": { code: "Digit7", vk: 55, shifted: true, unshifted: "7" },
  "*": { code: "Digit8", vk: 56, shifted: true, unshifted: "8" },
  "(": { code: "Digit9", vk: 57, shifted: true, unshifted: "9" },
  ")": { code: "Digit0", vk: 48, shifted: true, unshifted: "0" },
  "-": { code: "Minus", vk: 189, shifted: false, unshifted: "-" },
  "_": { code: "Minus", vk: 189, shifted: true, unshifted: "-" },
  "=": { code: "Equal", vk: 187, shifted: false, unshifted: "=" },
  "+": { code: "Equal", vk: 187, shifted: true, unshifted: "=" },
  "[": { code: "BracketLeft", vk: 219, shifted: false, unshifted: "[" },
  "{": { code: "BracketLeft", vk: 219, shifted: true, unshifted: "[" },
  "]": { code: "BracketRight", vk: 221, shifted: false, unshifted: "]" },
  "}": { code: "BracketRight", vk: 221, shifted: true, unshifted: "]" },
  "\\": { code: "Backslash", vk: 220, shifted: false, unshifted: "\\" },
  "|": { code: "Backslash", vk: 220, shifted: true, unshifted: "\\" },
  ";": { code: "Semicolon", vk: 186, shifted: false, unshifted: ";" },
  ":": { code: "Semicolon", vk: 186, shifted: true, unshifted: ";" },
  "'": { code: "Quote", vk: 222, shifted: false, unshifted: "'" },
  '"': { code: "Quote", vk: 222, shifted: true, unshifted: "'" },
  ",": { code: "Comma", vk: 188, shifted: false, unshifted: "," },
  "<": { code: "Comma", vk: 188, shifted: true, unshifted: "," },
  ".": { code: "Period", vk: 190, shifted: false, unshifted: "." },
  ">": { code: "Period", vk: 190, shifted: true, unshifted: "." },
  "/": { code: "Slash", vk: 191, shifted: false, unshifted: "/" },
  "?": { code: "Slash", vk: 191, shifted: true, unshifted: "/" },
};

const SHIFT_DOWN = {
  type: "rawKeyDown",
  key: "Shift",
  code: "ShiftLeft",
  windowsVirtualKeyCode: 16,
  nativeVirtualKeyCode: 16,
  modifiers: 8,
};

const SHIFT_UP = {
  type: "keyUp",
  key: "Shift",
  code: "ShiftLeft",
  windowsVirtualKeyCode: 16,
  nativeVirtualKeyCode: 16,
  modifiers: 0,
};

export function isDebuggableUrl(url) {
  if (typeof url !== "string" || !url) return false;
  return !BLOCKED_URL_PREFIXES.some((prefix) => url.startsWith(prefix));
}

export function keyEventsForTransition(key, pressed) {
  if (key === "Key.backspace") {
    return [{
      type: pressed ? "rawKeyDown" : "keyUp",
      key: "Backspace",
      code: "Backspace",
      windowsVirtualKeyCode: 8,
      nativeVirtualKeyCode: 8,
    }];
  }
  if (key === "Key.left") {
    return [{
      type: pressed ? "rawKeyDown" : "keyUp",
      key: "ArrowLeft",
      code: "ArrowLeft",
      windowsVirtualKeyCode: 37,
      nativeVirtualKeyCode: 37,
    }];
  }
  if (key === "Key.right") {
    return [{
      type: pressed ? "rawKeyDown" : "keyUp",
      key: "ArrowRight",
      code: "ArrowRight",
      windowsVirtualKeyCode: 39,
      nativeVirtualKeyCode: 39,
    }];
  }
  if (key === "\t") {
    return [{
      type: pressed ? "rawKeyDown" : "keyUp",
      key: "Tab",
      code: "Tab",
      windowsVirtualKeyCode: 9,
      nativeVirtualKeyCode: 9,
    }];
  }
  if (key === "\n") {
    if (pressed) {
      return [
        SHIFT_DOWN,
        {
          type: "keyDown",
          key: "Enter",
          code: "Enter",
          windowsVirtualKeyCode: 13,
          nativeVirtualKeyCode: 13,
          modifiers: 8,
          text: "\r",
          unmodifiedText: "\r",
        },
      ];
    }
    return [
      {
        type: "keyUp",
        key: "Enter",
        code: "Enter",
        windowsVirtualKeyCode: 13,
        nativeVirtualKeyCode: 13,
        modifiers: 8,
      },
      SHIFT_UP,
    ];
  }

  let mapped = null;
  if (key.length === 1 && key >= "a" && key <= "z") {
    const upper = key.toUpperCase();
    mapped = { code: `Key${upper}`, vk: upper.charCodeAt(0), shifted: false, unshifted: key };
  } else if (key.length === 1 && key >= "A" && key <= "Z") {
    mapped = { code: `Key${key}`, vk: key.charCodeAt(0), shifted: true, unshifted: key.toLowerCase() };
  } else if (key.length === 1 && key >= "0" && key <= "9") {
    mapped = { code: `Digit${key}`, vk: key.charCodeAt(0), shifted: false, unshifted: key };
  } else if (Object.prototype.hasOwnProperty.call(PUNCT_MAP, key)) {
    mapped = PUNCT_MAP[key];
  }

  if (mapped) {
    const modifiers = mapped.shifted ? 8 : 0;
    if (pressed) {
      const commands = [];
      if (mapped.shifted) commands.push(SHIFT_DOWN);
      commands.push({
        type: "keyDown",
        key,
        code: mapped.code,
        windowsVirtualKeyCode: mapped.vk,
        nativeVirtualKeyCode: mapped.vk,
        modifiers,
        text: key,
        unmodifiedText: mapped.unshifted,
      });
      return commands;
    }
    const commands = [{
      type: "keyUp",
      key,
      code: mapped.code,
      windowsVirtualKeyCode: mapped.vk,
      nativeVirtualKeyCode: mapped.vk,
      modifiers,
    }];
    if (mapped.shifted) commands.push(SHIFT_UP);
    return commands;
  }

  // Non-ASCII / Unicode characters.
  if (pressed) {
    return [{ type: "char", text: key, unmodifiedText: key }];
  }
  return [];
}

function sleep(ms, signal) {
  return new Promise((resolve) => {
    if (ms <= 0 || signal?.aborted) {
      resolve();
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      resolve();
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

export class TypingSession {
  constructor(api, options) {
    this.api = api;
    this.tabId = options.tabId;
    this.tabTitle = options.tabTitle || "Active tab";
    this.tabUrl = options.tabUrl || "";
    this.profile = options.profile || "thoughts";
    this.focusBreaks = Boolean(options.focusBreaks);
    this.events = options.events || [];
    this.duration = Number(options.duration || 0);
    this.now = options.now || (() => Date.now());
    this.sleepFn = options.sleepFn || sleep;
    this.keepaliveMs = options.keepaliveMs ?? KEEPALIVE_INTERVAL_MS;

    this.state = "idle"; // idle | running | paused | completed | stopped | error
    this.error = "";
    this.index = 0;
    this.total = this.events.length;
    this.startedAt = 0;
    this.pausedAt = 0;
    this.attached = false;
    this._abort = new AbortController();
    this._pauseWaiters = [];
    this._keepalive = null;
    this._pressed = new Map();
    this._runPromise = null;
  }

  snapshot() {
    const progress = this.total > 0 ? Math.min(1, this.index / this.total) : 1;
    let elapsedSec = 0;
    if (this.state === "running" && this.startedAt > 0) {
      elapsedSec = Math.max(0, (this.now() - this.startedAt) / 1000);
    } else if (this.state === "paused" && this.startedAt > 0 && this.pausedAt > 0) {
      elapsedSec = Math.max(0, (this.pausedAt - this.startedAt) / 1000);
    } else if (this.state === "completed") {
      elapsedSec = this.duration;
    }
    return {
      state: this.state,
      tabId: this.tabId,
      tabTitle: this.tabTitle,
      tabUrl: this.tabUrl,
      profile: this.profile,
      focusBreaks: this.focusBreaks,
      index: this.index,
      total: this.total,
      progress,
      elapsedSec: Number(elapsedSec.toFixed(1)),
      durationSec: Number(this.duration.toFixed(1)),
      error: this.error,
    };
  }

  start() {
    this._runPromise = this._run();
    return this._runPromise;
  }

  pause() {
    if (this.state !== "running") return false;
    this.state = "paused";
    this.pausedAt = this.now();
    return true;
  }

  resume() {
    if (this.state !== "paused") return false;
    const pausedDuration = Math.max(0, this.now() - this.pausedAt);
    this.startedAt += pausedDuration;
    this.pausedAt = 0;
    this.state = "running";
    const waiters = this._pauseWaiters.splice(0);
    for (const wake of waiters) wake();
    return true;
  }

  stop(reason = "") {
    if (this.state === "completed" || this.state === "stopped" || this.state === "error") {
      return;
    }
    this.state = reason ? "error" : "stopped";
    if (reason) this.error = reason;
    this._abort.abort();
    const waiters = this._pauseWaiters.splice(0);
    for (const wake of waiters) wake();
  }

  handleDetached(reason) {
    this.attached = false;
    if (this.state === "running" || this.state === "paused") {
      this.stop(reason ? `Detached from tab (${reason}).` : "Debugger detached from tab.");
    }
  }

  async _waitWhilePaused() {
    while (this.state === "paused" && !this._abort.signal.aborted) {
      await new Promise((resolve) => this._pauseWaiters.push(resolve));
    }
  }

  async _releasePressed() {
    if (!this.attached) {
      this._pressed.clear();
      return;
    }
    for (const key of this._pressed.keys()) {
      for (const command of keyEventsForTransition(key, false)) {
        try {
          await this.api.debugger.sendCommand({ tabId: this.tabId }, "Input.dispatchKeyEvent", command);
        } catch {
          // Best-effort key release on teardown.
        }
      }
    }
    this._pressed.clear();
  }

  async _run() {
    const target = { tabId: this.tabId };
    try {
      await this.api.debugger.attach(target, PROTOCOL_VERSION);
      this.attached = true;
      await this.api.debugger.sendCommand(target, "Emulation.setFocusEmulationEnabled", { enabled: true });
      this.state = "running";
      this.startedAt = this.now();
      if (this.keepaliveMs > 0 && typeof this.api.runtime?.getPlatformInfo === "function") {
        this._keepalive = setInterval(() => {
          try {
            this.api.runtime.getPlatformInfo(() => {});
          } catch {
            // Keepalive ping is best-effort.
          }
        }, this.keepaliveMs);
      }

      for (let i = 0; i < this.events.length; i++) {
        this.index = i;
        if (this._abort.signal.aborted) break;
        await this._waitWhilePaused();
        if (this._abort.signal.aborted) break;

        const [timeSec, key, pressed] = this.events[i];
        let remainingMs = this.startedAt + timeSec * 1000 - this.now();
        while (remainingMs > 0 && !this._abort.signal.aborted) {
          await this.sleepFn(Math.min(remainingMs, 50), this._abort.signal);
          if (this._abort.signal.aborted) break;
          if (this.state === "paused") {
            await this._waitWhilePaused();
            if (this._abort.signal.aborted) break;
          }
          remainingMs = this.startedAt + timeSec * 1000 - this.now();
        }
        if (this._abort.signal.aborted) break;

        const commands = keyEventsForTransition(key, pressed);
        for (const command of commands) {
          if (this._abort.signal.aborted || !this.attached) break;
          await this.api.debugger.sendCommand(target, "Input.dispatchKeyEvent", command);
        }
        if (pressed) {
          this._pressed.set(key, true);
        } else {
          this._pressed.delete(key);
        }
      }

      if (!this._abort.signal.aborted && this.state === "running") {
        this.index = this.events.length;
        this.state = "completed";
      }
    } catch (err) {
      if (!this._abort.signal.aborted) {
        this.state = "error";
        this.error = err?.message || String(err);
      }
    } finally {
      if (this._keepalive !== null) {
        clearInterval(this._keepalive);
        this._keepalive = null;
      }
      await this._releasePressed();
      if (this.attached) {
        try {
          await this.api.debugger.sendCommand(target, "Emulation.setFocusEmulationEnabled", { enabled: false });
        } catch {
          // Tab may already have navigated or closed.
        }
        try {
          await this.api.debugger.detach(target);
        } catch {
          // Already detached.
        }
        this.attached = false;
      }
    }
  }
}

let activeSession = null;

function sendNative(api, payload) {
  return new Promise((resolve, reject) => {
    api.runtime.sendNativeMessage(NATIVE_HOST_NAME, payload, (response) => {
      const lastError = api.runtime.lastError;
      if (lastError) {
        reject(new Error(lastError.message || "Could not reach Hex native host. Run ./install-clusterfork.sh."));
        return;
      }
      if (!response || typeof response !== "object") {
        reject(new Error("Empty response from Hex native host."));
        return;
      }
      if (!response.ok) {
        reject(new Error(response.error || "Hex native host returned an error."));
        return;
      }
      resolve(response);
    });
  });
}

export function registerListeners(api) {
  api.debugger.onDetach.addListener((source, reason) => {
    if (activeSession && source.tabId === activeSession.tabId) {
      activeSession.handleDetached(reason);
    }
  });

  api.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    (async () => {
      const action = message?.action;
      if (action === "get_session") {
        return { ok: true, session: activeSession ? activeSession.snapshot() : null };
      }
      if (action === "get_native_state") {
        return await sendNative(api, { action: "get_state" });
      }
      if (action === "set_options") {
        return await sendNative(api, {
          action: "set_options",
          selected: message.selected,
          focus_breaks: message.focus_breaks,
        });
      }
      if (action === "pause_typing") {
        if (!activeSession || !activeSession.pause()) {
          return { ok: false, error: "No active typing session to pause." };
        }
        return { ok: true, session: activeSession.snapshot() };
      }
      if (action === "resume_typing") {
        if (!activeSession || !activeSession.resume()) {
          return { ok: false, error: "No paused typing session to resume." };
        }
        return { ok: true, session: activeSession.snapshot() };
      }
      if (action === "stop_typing") {
        if (activeSession) {
          activeSession.stop();
        }
        return { ok: true, session: activeSession ? activeSession.snapshot() : null };
      }
      if (action === "start_typing") {
        if (activeSession && (activeSession.state === "running" || activeSession.state === "paused")) {
          return { ok: false, error: "Hex is already typing in another tab. Stop it first." };
        }
        const tabId = message.tabId;
        const tabUrl = message.tabUrl || "";
        if (!Number.isInteger(tabId) || !isDebuggableUrl(tabUrl)) {
          return { ok: false, error: "Open a regular web page tab before starting background typing." };
        }
        const planResponse = await sendNative(api, {
          action: "plan",
          text: message.text,
          profile: message.profile,
          focus_breaks: message.focus_breaks,
        });
        activeSession = new TypingSession(api, {
          tabId,
          tabTitle: message.tabTitle || "Active tab",
          tabUrl,
          profile: planResponse.profile,
          focusBreaks: planResponse.focus_breaks,
          events: planResponse.events,
          duration: planResponse.duration,
        });
        void activeSession.start();
        return { ok: true, session: activeSession.snapshot() };
      }
      return { ok: false, error: `Unknown action: ${action}` };
    })()
      .then((result) => sendResponse(result))
      .catch((err) => sendResponse({ ok: false, error: err?.message || String(err) }));
    return true;
  });
}

if (typeof chrome !== "undefined" && chrome.runtime && chrome.debugger) {
  registerListeners(chrome);
}
