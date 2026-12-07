'use strict';

const DRAFT_KEY = 'hexTypingDraft';
const inSidebar = browser.extension?.getViews?.({ type: 'sidebar' })?.includes(window) === true;

const stateLabel = document.getElementById('stateLabel');
const thoughtsButton = document.getElementById('thoughts');
const copyButton = document.getElementById('copy');
const breaksButton = document.getElementById('breaks');
const pinButton = document.getElementById('pin');
const draftInput = document.getElementById('draft');
const progressRow = document.getElementById('progressRow');
const progressBar = document.getElementById('progressBar');
const progressFill = document.getElementById('progressFill');
const progressText = document.getElementById('progressText');
const startButton = document.getElementById('start');
const pauseButton = document.getElementById('pause');
const stopButton = document.getElementById('stop');
const clearButton = document.getElementById('clear');
const statusElement = document.getElementById('status');
const repoLink = document.getElementById('repoLink');
const versionStatus = document.getElementById('versionStatus');
const versionLabel = document.getElementById('versionLabel');
const statusIconOk = document.getElementById('statusIconOk');
const statusIconUpdate = document.getElementById('statusIconUpdate');
const statusIconUnknown = document.getElementById('statusIconUnknown');

const manifest = browser.runtime.getManifest();
const extensionVersion = manifest.version;
const homepageUrl = typeof manifest.homepage_url === 'string' ? manifest.homepage_url : '';
const frameTargets = new Map();

let activeTabId;
let activeWindowId;
let unavailablePage = false;
let syncId = 0;
let starting = false;
let errorMessage = '';
let currentSession = null;
let nativeState = {
  selected: 'thoughts',
  focus_breaks: false,
  trained: { thoughts: false, copy: false },
  profiles: { thoughts: 'Thinking typing', copy: 'Copy typing' },
};

if (inSidebar) document.body.classList.add('sidebar');
pinButton.textContent = inSidebar ? 'Unpin' : 'Pin';
pinButton.title = inSidebar ? 'Close the sidebar' : 'Open in the sidebar';
versionLabel.textContent = `v${extensionVersion}`;
if (homepageUrl) repoLink.setAttribute('href', homepageUrl);
renderUpdateStatus('checking');

function renderUpdateStatus(status, latestVersion) {
  const latest = typeof latestVersion === 'string' ? latestVersion : '';
  let message = 'Could not check for updates';
  let activeIcon = statusIconUnknown;
  let href = '';

  if (status === 'checking') {
    message = 'Checking for updates…';
  } else if (status === 'up-to-date') {
    message = latest ? `Up to date (v${latest})` : 'Up to date';
    activeIcon = statusIconOk;
  } else if (status === 'update-available') {
    message = latest ? `Update available: v${latest}` : 'Update available';
    activeIcon = statusIconUpdate;
    if (homepageUrl) href = `${homepageUrl}/releases/latest`;
  }

  for (const icon of [statusIconOk, statusIconUpdate, statusIconUnknown]) {
    icon.hidden = icon !== activeIcon;
    icon.title = icon === activeIcon ? message : '';
  }
  versionStatus.title = message;
  if (href) versionStatus.setAttribute('href', href);
  else versionStatus.removeAttribute('href');
}

async function checkForUpdates() {
  const response = await browser.runtime
    .sendMessage({ type: 'get-update-status' })
    .catch(() => null);
  if (response?.status === 'up-to-date' || response?.status === 'update-available') {
    renderUpdateStatus(response.status, response.latestVersion);
  } else {
    renderUpdateStatus('unknown');
  }
}

function pickBestTarget() {
  let best = null;
  for (const [frameId, info] of frameTargets.entries()) {
    if (!info || !info.hasTarget) continue;
    if (
      !best ||
      (info.focused && !best.focused) ||
      (info.focused === best.focused && info.updatedAt > best.updatedAt)
    ) {
      best = { frameId, ...info };
    }
  }
  return best;
}

function isSessionActive(session) {
  return Boolean(session && (session.state === 'running' || session.state === 'paused'));
}

function render() {
  const running = isSessionActive(currentSession);
  const selected = nativeState.selected === 'copy' ? 'copy' : 'thoughts';
  const target = pickBestTarget();

  thoughtsButton.setAttribute('aria-pressed', String(selected === 'thoughts'));
  copyButton.setAttribute('aria-pressed', String(selected === 'copy'));
  breaksButton.setAttribute('aria-pressed', String(Boolean(nativeState.focus_breaks)));
  thoughtsButton.disabled = running;
  copyButton.disabled = running;
  breaksButton.disabled = running;

  draftInput.disabled = running;
  clearButton.disabled = running || !draftInput.value;

  const canStart =
    !running &&
    !starting &&
    !unavailablePage &&
    Number.isInteger(activeTabId) &&
    Boolean(draftInput.value);
  startButton.disabled = !canStart;
  startButton.hidden = running;
  pauseButton.hidden = !running;
  stopButton.hidden = !running;

  if (running) {
    pauseButton.textContent = currentSession.state === 'paused' ? 'Resume' : 'Pause';
    pauseButton.disabled = false;
    stopButton.disabled = false;
  }

  const showProgress =
    currentSession &&
    (currentSession.state === 'running' ||
      currentSession.state === 'paused' ||
      currentSession.state === 'completed');
  progressRow.hidden = !showProgress;
  if (showProgress) {
    const pct = Math.round((currentSession.progress || 0) * 100);
    progressBar.setAttribute('aria-valuenow', String(pct));
    progressFill.style.clipPath = `inset(0 ${100 - pct}% 0 0)`;
    progressText.value = `${pct}%`;
  }

  if (currentSession?.state === 'running') {
    stateLabel.value = 'Typing';
  } else if (currentSession?.state === 'paused') {
    stateLabel.value = 'Paused';
  } else if (currentSession?.state === 'completed') {
    stateLabel.value = 'Done';
  } else if (currentSession?.state === 'stopped') {
    stateLabel.value = 'Stopped';
  } else if (currentSession?.state === 'error') {
    stateLabel.value = 'Error';
  } else {
    stateLabel.value = 'Ready';
  }

  renderStatus(target, selected);
}

function renderStatus(target, selected) {
  let message = '';
  let isError = false;

  if (errorMessage) {
    message = errorMessage;
    isError = true;
  } else if (currentSession?.state === 'error' && currentSession.error) {
    message = currentSession.error;
    isError = true;
  } else if (currentSession?.state === 'running') {
    message = `Typing into ${currentSession.targetLabel} (${currentSession.elapsedSec.toFixed(1)}s / ${currentSession.durationSec.toFixed(1)}s).`;
  } else if (currentSession?.state === 'paused') {
    message = `Paused on ${currentSession.targetLabel} (${currentSession.elapsedSec.toFixed(1)}s / ${currentSession.durationSec.toFixed(1)}s).`;
  } else if (currentSession?.state === 'completed') {
    message = `Finished typing into ${currentSession.targetLabel}.`;
  } else if (unavailablePage) {
    message = 'Unavailable on this page.';
  } else if (!target) {
    message = 'Click inside a text box on the page before typing.';
  } else if (!nativeState.trained?.[selected]) {
    const profileLabel = nativeState.profiles?.[selected] || selected;
    message = `Target: ${target.label} · ${profileLabel} is untrained (using default BioCadence timing).`;
  } else {
    message = `Target: ${target.label}`;
  }

  statusElement.textContent = message;
  statusElement.classList.toggle('error', isError);
}

async function syncOptions(selected, focusBreaks) {
  errorMessage = '';
  nativeState = { ...nativeState, selected, focus_breaks: focusBreaks };
  render();
  const response = await browser.runtime
    .sendMessage({ type: 'set-options', selected, focus_breaks: focusBreaks })
    .catch((err) => ({ ok: false, error: err?.message || String(err) }));
  if (response?.ok) {
    nativeState = response;
  } else if (response?.error) {
    errorMessage = response.error;
  }
  render();
}

async function startTyping() {
  const text = draftInput.value;
  if (!text || !Number.isInteger(activeTabId) || unavailablePage || starting) return;
  errorMessage = '';
  starting = true;
  render();

  const target = pickBestTarget();
  const response = await browser.runtime
    .sendMessage({
      type: 'start-typing',
      tabId: activeTabId,
      frameId: target ? target.frameId : 0,
      targetLabel: target ? target.label : 'editor',
      text,
      profile: nativeState.selected === 'copy' ? 'copy' : 'thoughts',
      focus_breaks: Boolean(nativeState.focus_breaks),
    })
    .catch((err) => ({ ok: false, error: err?.message || String(err) }));

  starting = false;
  if (!response?.ok) {
    errorMessage = response?.error || 'Could not start background typing.';
    render();
    return;
  }
  currentSession = response.session;
  render();
}

async function syncTab(tabId, focusDraft = false) {
  const requestId = (syncId += 1);
  activeTabId = tabId;
  frameTargets.clear();

  try {
    await browser.tabs.sendMessage(tabId, { type: 'query-target' });
    if (requestId !== syncId) return;
    unavailablePage = false;
  } catch {
    if (requestId !== syncId) return;
    unavailablePage = true;
  }

  render();
  if (focusDraft && !draftInput.disabled) {
    draftInput.focus();
  }
}

browser.runtime.onMessage.addListener((message, sender) => {
  if (!message || typeof message !== 'object') return;

  if (message.type === 'session-changed') {
    currentSession = message.session || null;
    if (currentSession?.state === 'running') errorMessage = '';
    render();
    return;
  }

  if (message.type === 'frame-target') {
    if (sender.tab?.id !== activeTabId) return;
    frameTargets.set(sender.frameId ?? 0, message);
    render();
  }
});

thoughtsButton.addEventListener('click', () => {
  if (isSessionActive(currentSession)) return;
  void syncOptions('thoughts', Boolean(nativeState.focus_breaks));
});

copyButton.addEventListener('click', () => {
  if (isSessionActive(currentSession)) return;
  void syncOptions('copy', Boolean(nativeState.focus_breaks));
});

breaksButton.addEventListener('click', () => {
  if (isSessionActive(currentSession)) return;
  void syncOptions(nativeState.selected, !nativeState.focus_breaks);
});

pinButton.addEventListener('click', () => {
  if (inSidebar) {
    browser.sidebarAction.close();
  } else {
    browser.sidebarAction.open();
    window.close();
  }
});

draftInput.addEventListener('input', () => {
  browser.storage.local.set({ [DRAFT_KEY]: draftInput.value }).catch(() => {});
  render();
});

draftInput.addEventListener('keydown', (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !startButton.disabled) {
    event.preventDefault();
    void startTyping();
  }
});

startButton.addEventListener('click', () => void startTyping());

pauseButton.addEventListener('click', async () => {
  const type = currentSession?.state === 'paused' ? 'resume-typing' : 'pause-typing';
  const response = await browser.runtime
    .sendMessage({ type })
    .catch((err) => ({ ok: false, error: err?.message || String(err) }));
  if (response?.ok) {
    currentSession = response.session;
    errorMessage = '';
  } else if (response?.error) {
    errorMessage = response.error;
  }
  render();
});

stopButton.addEventListener('click', async () => {
  const response = await browser.runtime
    .sendMessage({ type: 'stop-typing' })
    .catch((err) => ({ ok: false, error: err?.message || String(err) }));
  if (response?.ok) {
    currentSession = response.session;
    errorMessage = '';
  } else if (response?.error) {
    errorMessage = response.error;
  }
  render();
});

clearButton.addEventListener('click', () => {
  draftInput.value = '';
  browser.storage.local.remove(DRAFT_KEY).catch(() => {});
  render();
  draftInput.focus();
});

browser.tabs.onActivated.addListener(({ tabId, windowId }) => {
  if (activeWindowId !== undefined && windowId !== undefined && windowId !== activeWindowId) return;
  void syncTab(tabId);
});

browser.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (tabId !== activeTabId) return;
  if (changeInfo.status !== 'loading' && changeInfo.status !== 'complete') return;
  void syncTab(tabId);
});

async function init() {
  void checkForUpdates();

  const [stored, stateRes, sessionRes, tabs] = await Promise.all([
    browser.storage.local.get(DRAFT_KEY).catch(() => ({})),
    browser.runtime.sendMessage({ type: 'get-native-state' }).catch(() => null),
    browser.runtime.sendMessage({ type: 'get-session' }).catch(() => null),
    browser.tabs.query({ active: true, currentWindow: true }).catch(() => []),
  ]);

  if (typeof stored?.[DRAFT_KEY] === 'string') {
    draftInput.value = stored[DRAFT_KEY];
  }
  if (stateRes?.ok) {
    nativeState = stateRes;
  } else if (stateRes?.error) {
    errorMessage = stateRes.error;
  }
  if (sessionRes?.ok) {
    currentSession = sessionRes.session || null;
  }

  const [tab] = tabs;
  if (!tab || !Number.isInteger(tab.id)) {
    unavailablePage = true;
    render();
    return;
  }

  activeWindowId = tab.windowId;
  await syncTab(tab.id, true);
}

void init();
