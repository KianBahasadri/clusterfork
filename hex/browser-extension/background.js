'use strict';

const NATIVE_HOST_NAME = 'io.github.kianbahasadri.hex_typing';
const updateCacheKey = 'updateStatus';
const updateSuccessTtlMs = 60 * 60 * 1000;
const updateFailureTtlMs = 5 * 60 * 1000;
const updateTimeoutMs = 5000;
const readyTimeoutMs = 5000;
const keepaliveIntervalMs = 20_000;
const progressBroadcastMs = 150;

let updateCheckPromise = null;
let activeSession = null;

function parseVersion(value) {
  if (typeof value !== 'string' || !/^\d+(?:\.\d+)*$/.test(value)) return null;
  return value.split('.').map(Number);
}

function compareVersions(left, right) {
  const a = parseVersion(left);
  const b = parseVersion(right);
  if (!a || !b) return 0;

  const length = Math.max(a.length, b.length);
  for (let i = 0; i < length; i += 1) {
    const difference = (a[i] ?? 0) - (b[i] ?? 0);
    if (difference !== 0) return difference < 0 ? -1 : 1;
  }
  return 0;
}

function updateStatusResult(version, latestVersion) {
  if (!parseVersion(latestVersion)) {
    return { version, status: 'unknown', latestVersion: null };
  }
  return {
    version,
    status: compareVersions(version, latestVersion) < 0 ? 'update-available' : 'up-to-date',
    latestVersion,
  };
}

async function readUpdateCache() {
  try {
    const data = await browser.storage.session.get([updateCacheKey]);
    const cache = data[updateCacheKey];
    if (cache && typeof cache === 'object') return cache;
  } catch {
    // Fall through to a fresh check when session storage is unavailable.
  }
  return null;
}

async function writeUpdateCache(cache) {
  try {
    await browser.storage.session.set({ [updateCacheKey]: cache });
  } catch {
    // Update status still resolves when session storage is unavailable.
  }
}

async function fetchLatestVersion(updateUrl, geckoId) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), updateTimeoutMs);

  try {
    const response = await fetch(updateUrl, { cache: 'no-cache', signal: controller.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);

    const data = await response.json();
    const updates = data?.addons?.[geckoId]?.updates;
    if (!Array.isArray(updates)) throw new Error('Malformed update manifest');

    let latestVersion = null;
    for (const entry of updates) {
      const version = entry?.version;
      if (!parseVersion(version)) continue;
      if (!latestVersion || compareVersions(version, latestVersion) > 0) latestVersion = version;
    }

    if (!latestVersion) throw new Error('No valid update versions');
    return latestVersion;
  } finally {
    clearTimeout(timeout);
  }
}

async function runUpdateCheck(updateUrl, geckoId) {
  try {
    if (!updateUrl || !geckoId) throw new Error('Missing update metadata');
    const latestVersion = await fetchLatestVersion(updateUrl, geckoId);
    await writeUpdateCache({ checkedAt: Date.now(), latestVersion, failed: false });
    return latestVersion;
  } catch {
    await writeUpdateCache({ checkedAt: Date.now(), latestVersion: null, failed: true });
    return null;
  }
}

async function getUpdateStatus() {
  const manifest = browser.runtime.getManifest();
  const version = manifest.version;
  const gecko = manifest.browser_specific_settings?.gecko ?? {};
  const now = Date.now();
  const cache = await readUpdateCache();

  if (cache && typeof cache.checkedAt === 'number') {
    const ttl = cache.failed ? updateFailureTtlMs : updateSuccessTtlMs;
    if (now - cache.checkedAt < ttl) {
      return updateStatusResult(version, cache.failed ? null : cache.latestVersion);
    }
  }

  updateCheckPromise ??= runUpdateCheck(gecko.update_url, gecko.id).finally(() => {
    updateCheckPromise = null;
  });

  return updateStatusResult(version, await updateCheckPromise);
}

async function sendNative(payload) {
  let response;
  try {
    response = await browser.runtime.sendNativeMessage(NATIVE_HOST_NAME, payload);
  } catch (err) {
    throw new Error(
      err?.message || 'Could not reach Hex native host. Run ./install-clusterfork.sh.',
    );
  }
  if (!response || typeof response !== 'object') {
    throw new Error('Empty response from Hex native host.');
  }
  if (!response.ok) {
    throw new Error(response.error || 'Hex native host returned an error.');
  }
  return response;
}

let badgeQueue = Promise.resolve();

function updateBadge(tabId, session) {
  if (!Number.isInteger(tabId) || !browser.action) return Promise.resolve();
  const active = Boolean(session && (session.state === 'running' || session.state === 'paused'));
  const text = !active
    ? ''
    : session.state === 'paused'
      ? 'PAUS'
      : `${Math.round((session.progress || 0) * 100)}%`;
  const color = session?.state === 'paused' ? '#8a5a00' : '#2456a3';
  badgeQueue = badgeQueue.then(async () => {
    try {
      if (!active) {
        await browser.action.setBadgeText({ tabId, text: '' });
        return;
      }
      await browser.action.setBadgeBackgroundColor({ tabId, color });
      await browser.action.setBadgeTextColor({ tabId, color: '#ffffff' });
      await browser.action.setBadgeText({ tabId, text });
    } catch {
      // Ignore tabs that closed before the badge update finished.
    }
  });
  return badgeQueue;
}

function broadcastSession() {
  const snapshot = activeSession ? activeSession.snapshot() : null;
  browser.runtime.sendMessage({ type: 'session-changed', session: snapshot }).catch(() => {});
}

function sleep(ms, signal) {
  return new Promise((resolve) => {
    if (ms <= 0 || signal?.aborted) {
      resolve();
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      resolve();
    };
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

class TypingSession {
  constructor(options) {
    this.tabId = options.tabId;
    this.frameId = Number.isInteger(options.frameId) ? options.frameId : 0;
    this.targetLabel = options.targetLabel || 'editor';
    this.profile = options.profile || 'thoughts';
    this.focusBreaks = Boolean(options.focusBreaks);
    this.events = options.events || [];
    this.duration = Number(options.duration || 0);
    this.now = options.now || (() => Date.now());
    this.sleepFn = options.sleepFn || sleep;
    this.keepaliveMs = options.keepaliveMs ?? keepaliveIntervalMs;

    this.state = 'idle'; // idle | running | paused | completed | stopped | error
    this.error = '';
    this.index = 0;
    this.total = this.events.length;
    this.startedAt = 0;
    this.pausedAt = 0;
    this.port = null;
    this._abort = new AbortController();
    this._pauseWaiters = [];
    this._keepalive = null;
    this._pressed = new Set();
    this._lastBadgeText = '';
    this._lastBroadcastAt = 0;
    this._runPromise = null;
  }

  snapshot() {
    const progress = this.total > 0 ? Math.min(1, this.index / this.total) : 1;
    let elapsedSec = 0;
    if (this.state === 'running' && this.startedAt > 0) {
      elapsedSec = Math.max(0, (this.now() - this.startedAt) / 1000);
    } else if (this.state === 'paused' && this.startedAt > 0 && this.pausedAt > 0) {
      elapsedSec = Math.max(0, (this.pausedAt - this.startedAt) / 1000);
    } else if (this.state === 'completed') {
      elapsedSec = this.duration;
    }
    return {
      state: this.state,
      tabId: this.tabId,
      frameId: this.frameId,
      targetLabel: this.targetLabel,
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

  async connect() {
    let port;
    try {
      port = browser.tabs.connect(this.tabId, {
        frameId: this.frameId,
        name: 'hex-typing',
      });
    } catch {
      throw new Error('Could not connect to the target page. Reload the tab and try again.');
    }
    this.port = port;

    return await new Promise((resolve, reject) => {
      let settled = false;
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        this._disconnectPort();
        reject(new Error('Target page did not respond in time.'));
      }, readyTimeoutMs);

      const finish = (err, label) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (err) {
          this._disconnectPort();
          reject(err);
        } else {
          if (label) this.targetLabel = label;
          resolve();
        }
      };

      port.onMessage.addListener((message) => {
        if (!message || typeof message !== 'object') return;
        if (message.type === 'ready') {
          finish(null, message.label);
        } else if (message.type === 'error') {
          const errMsg = message.error || 'Target editor error.';
          if (!settled) {
            finish(new Error(errMsg));
          } else {
            this.stop(errMsg);
          }
        }
      });

      port.onDisconnect.addListener(() => {
        this.port = null;
        if (!settled) {
          finish(new Error('Click inside a text box on the page first.'));
        } else if (this.state === 'running' || this.state === 'paused') {
          this.stop('Target tab navigated or closed.');
        }
      });

      try {
        port.postMessage({ type: 'begin' });
      } catch (err) {
        finish(new Error(err?.message || 'Could not reach target page.'));
      }
    });
  }

  start() {
    this.state = 'running';
    this.startedAt = this.now();
    void updateBadge(this.tabId, this.snapshot());
    broadcastSession();
    this._runPromise = this._run();
    return this._runPromise;
  }

  pause() {
    if (this.state !== 'running') return false;
    this.state = 'paused';
    this.pausedAt = this.now();
    this._lastBadgeText = 'PAUS';
    void updateBadge(this.tabId, this.snapshot());
    broadcastSession();
    return true;
  }

  resume() {
    if (this.state !== 'paused') return false;
    const pausedDuration = Math.max(0, this.now() - this.pausedAt);
    this.startedAt += pausedDuration;
    this.pausedAt = 0;
    this.state = 'running';
    this._lastBadgeText = '';
    void updateBadge(this.tabId, this.snapshot());
    broadcastSession();
    const waiters = this._pauseWaiters.splice(0);
    for (const wake of waiters) wake();
    return true;
  }

  stop(reason = '') {
    if (this.state === 'completed' || this.state === 'stopped' || this.state === 'error') {
      return;
    }
    this.state = reason ? 'error' : 'stopped';
    if (reason) this.error = reason;
    this._abort.abort();
    const waiters = this._pauseWaiters.splice(0);
    for (const wake of waiters) wake();
    void updateBadge(this.tabId, this.snapshot());
    broadcastSession();
  }

  async _waitWhilePaused() {
    while (this.state === 'paused' && !this._abort.signal.aborted) {
      await new Promise((resolve) => this._pauseWaiters.push(resolve));
    }
  }

  _disconnectPort() {
    const port = this.port;
    this.port = null;
    if (!port) return;
    try {
      port.disconnect();
    } catch {
      // Port may already be disconnected.
    }
  }

  _releasePressedAndClose() {
    if (this.port) {
      for (const key of this._pressed) {
        try {
          this.port.postMessage({ type: 'key', key, pressed: false });
        } catch {
          break;
        }
      }
      try {
        this.port.postMessage({ type: 'end' });
      } catch {
        // Ignore teardown send errors.
      }
    }
    this._pressed.clear();
    this._disconnectPort();
  }

  _maybePublishProgress() {
    const now = this.now();
    const snap = this.snapshot();
    const badgeText = `${Math.round(snap.progress * 100)}%`;
    if (badgeText !== this._lastBadgeText) {
      this._lastBadgeText = badgeText;
      void updateBadge(this.tabId, snap);
    }
    if (now - this._lastBroadcastAt >= progressBroadcastMs) {
      this._lastBroadcastAt = now;
      broadcastSession();
    }
  }

  async _run() {
    try {
      if (this.keepaliveMs > 0 && typeof browser.runtime?.getPlatformInfo === 'function') {
        this._keepalive = setInterval(() => {
          try {
            Promise.resolve(browser.runtime.getPlatformInfo()).catch(() => {});
          } catch {
            // Keepalive ping is best-effort.
          }
        }, this.keepaliveMs);
      }

      for (let i = 0; i < this.events.length; i += 1) {
        this.index = i;
        if (this._abort.signal.aborted) break;
        await this._waitWhilePaused();
        if (this._abort.signal.aborted) break;

        const [timeSec, key, pressed] = this.events[i];
        let remainingMs = this.startedAt + timeSec * 1000 - this.now();
        while (remainingMs > 0 && !this._abort.signal.aborted) {
          await this.sleepFn(Math.min(remainingMs, 50), this._abort.signal);
          if (this._abort.signal.aborted) break;
          if (this.state === 'paused') {
            await this._waitWhilePaused();
            if (this._abort.signal.aborted) break;
          }
          remainingMs = this.startedAt + timeSec * 1000 - this.now();
        }
        if (this._abort.signal.aborted || !this.port) break;

        this.port.postMessage({ type: 'key', key, pressed });
        if (pressed) {
          this._pressed.add(key);
        } else {
          this._pressed.delete(key);
        }
        this._maybePublishProgress();
      }

      if (!this._abort.signal.aborted && this.state === 'running') {
        this.index = this.events.length;
        this.state = 'completed';
      }
    } catch (err) {
      if (!this._abort.signal.aborted) {
        this.state = 'error';
        this.error = err?.message || String(err);
      }
    } finally {
      if (this._keepalive !== null) {
        clearInterval(this._keepalive);
        this._keepalive = null;
      }
      this._releasePressedAndClose();
      await updateBadge(this.tabId, this.snapshot());
      broadcastSession();
    }
  }
}

browser.tabs.onRemoved.addListener((tabId) => {
  if (activeSession && activeSession.tabId === tabId) {
    activeSession.stop('Target tab closed.');
  }
});

browser.runtime.onMessage.addListener((message) => {
  if (!message || typeof message !== 'object') return;

  if (message.type === 'get-update-status') return getUpdateStatus();

  if (message.type === 'get-session') {
    return Promise.resolve({
      ok: true,
      session: activeSession ? activeSession.snapshot() : null,
    });
  }

  if (message.type === 'get-native-state') {
    return sendNative({ action: 'get_state' }).catch((err) => ({
      ok: false,
      error: err?.message || String(err),
    }));
  }

  if (message.type === 'set-options') {
    return sendNative({
      action: 'set_options',
      selected: message.selected,
      focus_breaks: message.focus_breaks,
    }).catch((err) => ({
      ok: false,
      error: err?.message || String(err),
    }));
  }

  if (message.type === 'pause-typing') {
    if (!activeSession || !activeSession.pause()) {
      return Promise.resolve({ ok: false, error: 'No active typing session to pause.' });
    }
    return Promise.resolve({ ok: true, session: activeSession.snapshot() });
  }

  if (message.type === 'resume-typing') {
    if (!activeSession || !activeSession.resume()) {
      return Promise.resolve({ ok: false, error: 'No paused typing session to resume.' });
    }
    return Promise.resolve({ ok: true, session: activeSession.snapshot() });
  }

  if (message.type === 'stop-typing') {
    if (activeSession) activeSession.stop();
    return Promise.resolve({
      ok: true,
      session: activeSession ? activeSession.snapshot() : null,
    });
  }

  if (message.type === 'start-typing') {
    return (async () => {
      if (activeSession && (activeSession.state === 'running' || activeSession.state === 'paused')) {
        return { ok: false, error: 'Hex is already typing in another tab. Stop it first.' };
      }
      const tabId = message.tabId;
      const frameId = Number.isInteger(message.frameId) ? message.frameId : 0;
      if (!Number.isInteger(tabId)) {
        return { ok: false, error: 'Open a regular web page tab before starting background typing.' };
      }

      const plan = await sendNative({
        action: 'plan',
        text: message.text,
        profile: message.profile,
        focus_breaks: message.focus_breaks,
      });

      const session = new TypingSession({
        tabId,
        frameId,
        targetLabel: message.targetLabel || 'editor',
        profile: plan.profile,
        focusBreaks: plan.focus_breaks,
        events: plan.events,
        duration: plan.duration,
      });

      await session.connect();
      activeSession = session;
      void session.start();
      return { ok: true, session: session.snapshot() };
    })().catch((err) => ({
      ok: false,
      error: err?.message || String(err),
    }));
  }
});
