const DRAFT_KEY = "hex_typing_draft";

const els = {
  targetTab: document.getElementById("target-tab"),
  statusBadge: document.getElementById("status-badge"),
  errorBanner: document.getElementById("error-banner"),
  untrainedBanner: document.getElementById("untrained-banner"),
  profileThoughts: document.getElementById("profile-thoughts"),
  profileCopy: document.getElementById("profile-copy"),
  focusBreaks: document.getElementById("focus-breaks"),
  progressPanel: document.getElementById("progress-panel"),
  progressLabel: document.getElementById("progress-label"),
  progressTime: document.getElementById("progress-time"),
  progressBar: document.getElementById("progress-bar"),
  progressFill: document.getElementById("progress-fill"),
  pauseBtn: document.getElementById("pause-btn"),
  stopBtn: document.getElementById("stop-btn"),
  draftInput: document.getElementById("draft-input"),
  clearBtn: document.getElementById("clear-btn"),
  startBtn: document.getElementById("start-btn"),
};

let activeTab = null;
let nativeState = {
  selected: "thoughts",
  focus_breaks: false,
  trained: { thoughts: false, copy: false },
  profiles: { thoughts: "Thinking typing", copy: "Copy typing" },
};
let pollTimer = null;

function sendMessage(payload) {
  return new Promise((resolve) => {
    chrome.runtime.sendMessage(payload, (response) => {
      if (chrome.runtime.lastError) {
        resolve({ ok: false, error: chrome.runtime.lastError.message });
        return;
      }
      resolve(response || { ok: false, error: "No response from background worker." });
    });
  });
}

function showError(message) {
  if (!message) {
    els.errorBanner.hidden = true;
    els.errorBanner.textContent = "";
    return;
  }
  els.errorBanner.textContent = message;
  els.errorBanner.hidden = false;
}

function selectedProfile() {
  return els.profileCopy.checked ? "copy" : "thoughts";
}

function updateUntrainedBanner() {
  const profile = selectedProfile();
  const isTrained = Boolean(nativeState.trained?.[profile]);
  if (isTrained) {
    els.untrainedBanner.hidden = true;
    els.untrainedBanner.textContent = "";
  } else {
    const label = nativeState.profiles?.[profile] || profile;
    els.untrainedBanner.textContent = `${label} is untrained. Using default BioCadence timing.`;
    els.untrainedBanner.hidden = false;
  }
}

function setBadge(text, variant = "idle") {
  els.statusBadge.textContent = text;
  els.statusBadge.className = `badge badge-${variant}`;
}

function formatTabLabel(tab) {
  if (!tab) return "No active tab detected";
  try {
    const host = new URL(tab.url).host;
    return host ? `${tab.title || host} (${host})` : (tab.title || tab.url);
  } catch {
    return tab.title || tab.url || "Active tab";
  }
}

function renderSession(session) {
  const running = session && (session.state === "running" || session.state === "paused");
  if (!session || session.state === "idle") {
    els.progressPanel.hidden = true;
    setBadge("Ready", "idle");
    els.startBtn.disabled = !activeTab || !els.draftInput.value;
    return;
  }

  const pct = Math.round((session.progress || 0) * 100);
  els.progressBar.setAttribute("aria-valuenow", String(pct));
  els.progressFill.style.width = `${pct}%`;
  els.progressTime.textContent = `${session.elapsedSec.toFixed(1)}s / ${session.durationSec.toFixed(1)}s`;

  if (session.state === "running") {
    els.progressPanel.hidden = false;
    els.progressLabel.textContent = `Typing in ${session.tabTitle} (${pct}%)`;
    els.pauseBtn.textContent = "Pause";
    els.pauseBtn.disabled = false;
    els.stopBtn.disabled = false;
    els.startBtn.disabled = true;
    setBadge("Typing", "good");
    showError("");
  } else if (session.state === "paused") {
    els.progressPanel.hidden = false;
    els.progressLabel.textContent = `Paused on ${session.tabTitle} (${pct}%)`;
    els.pauseBtn.textContent = "Resume";
    els.pauseBtn.disabled = false;
    els.stopBtn.disabled = false;
    els.startBtn.disabled = true;
    setBadge("Paused", "caution");
  } else if (session.state === "completed") {
    els.progressPanel.hidden = false;
    els.progressLabel.textContent = `Finished typing in ${session.tabTitle}`;
    els.pauseBtn.disabled = true;
    els.stopBtn.disabled = true;
    els.startBtn.disabled = !activeTab || !els.draftInput.value;
    setBadge("Done", "good");
    stopPolling();
  } else if (session.state === "stopped") {
    els.progressPanel.hidden = true;
    els.startBtn.disabled = !activeTab || !els.draftInput.value;
    setBadge("Stopped", "caution");
    stopPolling();
  } else if (session.state === "error") {
    els.progressPanel.hidden = true;
    els.startBtn.disabled = !activeTab || !els.draftInput.value;
    setBadge("Error", "danger");
    showError(session.error || "Background typing stopped with an error.");
    stopPolling();
  }

  if (running) {
    startPolling();
  }
}

function startPolling() {
  if (pollTimer !== null) return;
  pollTimer = setInterval(async () => {
    const res = await sendMessage({ action: "get_session" });
    if (res.ok) renderSession(res.session);
  }, 300);
}

function stopPolling() {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function syncOptions() {
  const res = await sendMessage({
    action: "set_options",
    selected: selectedProfile(),
    focus_breaks: els.focusBreaks.checked,
  });
  if (res.ok) {
    nativeState = res;
    updateUntrainedBanner();
    showError("");
  } else if (res.error) {
    showError(res.error);
  }
}

async function startTyping() {
  const text = els.draftInput.value;
  if (!text || !activeTab) return;
  showError("");
  els.startBtn.disabled = true;
  const res = await sendMessage({
    action: "start_typing",
    tabId: activeTab.id,
    tabTitle: activeTab.title || "Active tab",
    tabUrl: activeTab.url || "",
    text,
    profile: selectedProfile(),
    focus_breaks: els.focusBreaks.checked,
  });
  if (!res.ok) {
    showError(res.error || "Could not start background typing.");
    els.startBtn.disabled = !els.draftInput.value;
    return;
  }
  renderSession(res.session);
}

async function init() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  activeTab = tab || null;
  els.targetTab.textContent = formatTabLabel(activeTab);

  const stored = await chrome.storage.local.get(DRAFT_KEY);
  if (typeof stored[DRAFT_KEY] === "string") {
    els.draftInput.value = stored[DRAFT_KEY];
  }

  const stateRes = await sendMessage({ action: "get_native_state" });
  if (stateRes.ok) {
    nativeState = stateRes;
    els.profileCopy.checked = stateRes.selected === "copy";
    els.profileThoughts.checked = stateRes.selected !== "copy";
    els.focusBreaks.checked = Boolean(stateRes.focus_breaks);
    updateUntrainedBanner();
  } else {
    showError(stateRes.error || "Could not load Hex typing profiles.");
  }

  const sessionRes = await sendMessage({ action: "get_session" });
  if (sessionRes.ok) {
    renderSession(sessionRes.session);
  }
}

els.draftInput.addEventListener("input", () => {
  void chrome.storage.local.set({ [DRAFT_KEY]: els.draftInput.value });
  if (els.progressPanel.hidden || els.pauseBtn.disabled) {
    els.startBtn.disabled = !activeTab || !els.draftInput.value;
  }
});

els.draftInput.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && !els.startBtn.disabled) {
    event.preventDefault();
    void startTyping();
  }
});

els.profileThoughts.addEventListener("change", () => void syncOptions());
els.profileCopy.addEventListener("change", () => void syncOptions());
els.focusBreaks.addEventListener("change", () => void syncOptions());

els.clearBtn.addEventListener("click", () => {
  els.draftInput.value = "";
  void chrome.storage.local.remove(DRAFT_KEY);
  els.startBtn.disabled = true;
  els.draftInput.focus();
});

els.startBtn.addEventListener("click", () => void startTyping());

els.pauseBtn.addEventListener("click", async () => {
  const action = els.pauseBtn.textContent === "Resume" ? "resume_typing" : "pause_typing";
  const res = await sendMessage({ action });
  if (res.ok) renderSession(res.session);
  else showError(res.error);
});

els.stopBtn.addEventListener("click", async () => {
  const res = await sendMessage({ action: "stop_typing" });
  if (res.ok) renderSession(res.session);
  else showError(res.error);
});

window.addEventListener("unload", stopPolling);
void init();
