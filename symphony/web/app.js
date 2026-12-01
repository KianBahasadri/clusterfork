const byId = (id) => document.getElementById(id);
const repos = byId("repos");
const backlog = byId("backlog");
const statusIssues = byId("status-issues");
const backlogPane = backlog.closest("aside");
const statusPane = statusIssues.closest("aside");
const main = document.querySelector("main");
const backlogToggle = byId("backlog-toggle");
const queueToggle = byId("queue-toggle");
const backlogScroll = new Map();
const statusScroll = new Map();
let backlogCollapsed = false;
let queueCollapsed = false;
const messages = byId("messages");
const queuedMessagesEl = byId("queued-messages");
const pendingPlanActionsEl = byId("pending-plan-actions");
const adhocPreviewsEl = byId("adhoc-previews");
let renderedAdhocPreviewsKey = "";
const chatLog = byId("chat-log");
const composer = byId("composer");
const messageField = byId("message");
const attachmentList = byId("attachments");
const commandList = byId("command-list");
const interrupt = byId("interrupt");
const configButton = byId("config-open");
const configDialog = byId("config-dialog");
const repoEnvButton = byId("repo-env-open");
const repoEnvDialog = byId("repo-env-dialog");
const repoEnvRows = new Map();
let repoEnvSequence = 0;
let repoEnvRequest = null;
const configControlStatus = byId("config-control-status");
const configControlActive = byId("config-control-active");
const configControlPause = byId("config-control-pause");
const configControlResume = byId("config-control-resume");
const configControlHardStop = byId("config-control-hard-stop");
const configControlOutcome = byId("config-control-outcome");
const configControlFeedback = byId("config-control-feedback");
const configAppearanceTimestamps = byId("config-appearance-timestamps");
const configAppearanceTheme = byId("config-appearance-theme");
const configAppearanceSyntaxTheme = byId("config-appearance-syntax-theme");
const configAppearanceFeedback = byId("config-appearance-feedback");
const configAutoUpdate = byId("config-auto-update");
const hardStopDialog = byId("hard-stop-dialog");
const hardStopWorkList = byId("hard-stop-work-list");
const hardStopCancel = byId("hard-stop-cancel");
const hardStopConfirm = byId("hard-stop-confirm");
const configOpenCodeStatus = byId("config-opencode-status");
const configOpenCodeForm = byId("config-opencode-form");
const configOpenCodeKey = byId("config-opencode-key");
const configOpenCodeSave = byId("config-opencode-save");
const configOpenCodeClear = byId("config-opencode-clear");
const configOpenCodeFeedback = byId("config-opencode-feedback");
const configAntigravityStatus = byId("config-antigravity-status");
const configAntigravityDetails = byId("config-antigravity-details");
const configAntigravityLogin = byId("config-antigravity-login");
const configAntigravityCodeForm = byId("config-antigravity-code-form");
const configAntigravityCode = byId("config-antigravity-code");
const configAntigravitySubmit = byId("config-antigravity-submit");
const configAntigravitySignin = byId("config-antigravity-signin");
const configAntigravityCancel = byId("config-antigravity-cancel");
const configAntigravitySignout = byId("config-antigravity-signout");
const configAntigravityAccounts = byId("config-antigravity-accounts");
const configAntigravityAccountsRow = byId("config-antigravity-accounts-row");
const configAntigravityRenameForm = byId("config-antigravity-rename-form");
const configAntigravityName = byId("config-antigravity-name");
const configAntigravityRename = byId("config-antigravity-rename");
const configAntigravityFeedback = byId("config-antigravity-feedback");
const configContent = byId("config-agents-content");
const configStatus = byId("config-agents-status");
let configRequest = 0;
let configDataRequest = 0;
let configData = null;
let configPending = false;
let configAuthKey = "";
let renderedAccountsKey = "";
let renderedRenameAccountId = "";
const pendingImages = [];
const imageTypes = new Set(["image/png", "image/jpeg", "image/webp"]);
const imageCount = 4;
const imageBytes = 5 * 1024 * 1024;
const imagesBytes = 10 * 1024 * 1024;
const ISSUE_DISCLOSURES_KEY = "symphony.issue-disclosures";
const savedIssueDisclosures = loadIssueDisclosures();
const expandedPlans = new Set(savedIssueDisclosures.plans);
const collapsedGroups = new Set(savedIssueDisclosures.groups);
const pendingPlans = new Set();
const planPreviewChoices = new Map();
const approvingPlans = new Set();
const approvedPlans = new Set();
const submittedBatches = new Set();
let heldIssues = new Set();
let planCardPopup = null;
const proposalErrors = new Map();
const priorityIcons = ["ellipsis", "zap", "signal", "signal-medium", "signal-low"];
let issueCache = new Map();
const activeWorkerPhases = new Set(["working", "publishing", "ci", "finishing"]);
const issueMoves = new Map();
const issueMoveErrors = new Map();
let issueDrag = null;
let panesNeedRender = false;
let projectCache = new Map();
let projectRepos = new Map();
let currentProjects = [];
const projectGroupsOpen = {sleeping: false, paused: false};
let projectDrag = null;
let suppressProjectClick = false;
const PROJECT_ORDER_KEY = "symphony.projectOrder";
const SHORTCUTS_KEY = "symphony.shortcuts";
const COMPOSER_DRAFTS_KEY = "symphony.composerDrafts";
const SELECTED_PROJECT_KEY = "symphony.selectedProject";
const APPEARANCE_KEY = "symphony.appearance";
const spotlightTrigger = byId("spotlight-open");
const spotlightTriggerKeys = byId("spotlight-trigger-keys");
const spotlightDialog = byId("spotlight-dialog");
const spotlightInput = byId("spotlight-input");
const spotlightResults = byId("spotlight-results");
const spotlightEmpty = byId("spotlight-empty");
const spotlightStatus = byId("spotlight-status");
const spotlightError = byId("spotlight-error");
const shortcutDialog = byId("shortcut-dialog");
const shortcutList = byId("shortcut-list");
const shortcutFeedback = byId("shortcut-feedback");
const shortcutReset = byId("shortcut-reset");
const shortcutClose = byId("shortcut-close");
const isApplePlatform = /mac|iphone|ipad|ipod/i.test(
  globalThis.navigator?.userAgentData?.platform || globalThis.navigator?.platform || ""
);
const SHORTCUT_DEFINITIONS = [
  {id: "spotlight", label: "Open search"},
  {id: "shortcuts", label: "Keyboard shortcuts"},
  {id: "config", label: "Open Config"},
  {id: "toggle-backlog", label: "Toggle Backlog panel"},
  {id: "toggle-queue", label: "Toggle Queue panel"},
  {id: "focus-composer", label: "Focus message composer"},
  {id: "prev-project", label: "Previous project"},
  {id: "next-project", label: "Next project"},
  {id: "edit-queued", label: "Edit queued message"},
];
let shortcuts = loadShortcuts();
let spotlightItems = [];
let activeSpotlightIndex = -1;
let spotlightReturnFocus = null;
let shortcutReturnFocus = null;
let recordingShortcutId = "";
let repoButtons = [];
const armedButtons = new Map();
let mermaidLoader = null;
let diagramKey = "";
let diagramBlobUrl = "";
let diagramSeq = 0;
let diagramRequest = 0;
let currentDiagram = null;
const dismissedDiagrams = new Map();
let issueRevision = "";
const initialSavedProject = loadSelectedProject();
let hasSavedSelectedProject = initialSavedProject !== null;
let selected = initialSavedProject ?? "";
let selectedRepo = null;
const composerDrafts = new Map(Object.entries(loadComposerDrafts()));
let draftHydrated = false;
let lastMessage = 0;
let tasks = [];
let workByRepo = {};
let repoWorkDetail = {};
let repoAttention = {};
let initialCoordinatorAttention = null;
const acknowledgedChipAttention = new Map();
const unseenAttentionRepos = new Set();
const lastProjectStatuses = new Map();
let projectStatusesInitialized = false;
let appearanceState = loadCachedAppearance();
let projectsKey = "";
let renderedChipOrderKey = "";
let issueDay = new Date().toDateString();
let stream = "";
let renderedStream = "";
let streamActivity = [];
let renderedActivityKey = "";
let pendingStream = null;
let showThinking = false;
let showTools = true;
const expandedActivity = new Set();
let pendingMessages = [];
let pendingMessageIds = new Set();
let shownMessageIds = new Set();
let queuedMessages = [];
let renderedQueuedKey = "";
let editingQueuedId = null;
let editingQueuedText = "";
let editingQueuedSaving = false;
let editingQueuedError = "";
let pendingPlanKey = "";
let chatFrame = null;
const chatScroll = new Map();
let pendingChatScrollRepo = null;
const seenRepoMessage = new Map();
const unreadRepos = new Set();
let repoActivityInitialized = false;
let pollTimer = null;
let polling = false;
let pollAgain = false;
let pollStarted = false;
let following = true;
let coordinator = {};
let canInterrupt = false;
let compacting = "";
let updateState = {updateAvailable: false, draining: false, update: null};
let updatePending = false;
let updateError = "";
const SAFE_COMPARE_URL = /^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/compare\/[0-9a-f]{40}\.\.\.[0-9a-f]{40}$/;
let loadedVersion = "";
let pendingReloadVersion = "";
let reloading = false;
const BASE_TITLE = document.title || "Symphony";
let usageAlertActive = false;
let usageNotifiedKey = "";
let lastUsageAlert = null;
const TURN_ANIMATIONS = ["rainbow", "spinner", "pulse", "shimmer"];
let activeTurnKey = "";
let activeTurnAnimation = "";
let wasTimingWorking = false;
let projectsHydrated = false;
const elementMotion = new WeakMap();

function prefersReducedMotion() {
  return Boolean(globalThis.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
}

function clearMotionStyles(el, props = ["overflow", "transform", "height"]) {
  if (!el?.style) return;
  for (const prop of props) el.style[prop] = "";
}

function cancelElementMotion(el, props = ["overflow", "transform", "height"]) {
  if (!el) return;
  const animation = elementMotion.get(el);
  if (animation) {
    elementMotion.delete(el);
    animation.cancel();
  }
  clearMotionStyles(el, props);
}

function springAnimate(el, keyframes, options = {}, onDone = null, cleanupProps = ["overflow", "transform", "height"]) {
  if (!el) {
    onDone?.("skipped");
    return null;
  }
  cancelElementMotion(el, cleanupProps);
  if (prefersReducedMotion() || typeof el.animate !== "function") {
    onDone?.("skipped");
    return null;
  }
  const animation = el.animate(keyframes, {
    duration: options.duration ?? 280,
    easing: options.easing ?? "ease-out",
    fill: options.fill ?? "none",
  });
  elementMotion.set(el, animation);
  const settle = (reason) => {
    if (elementMotion.get(el) !== animation) return;
    elementMotion.delete(el);
    clearMotionStyles(el, cleanupProps);
    onDone?.(reason);
    if (reason === "finish" && options.fill === "forwards") animation.cancel();
  };
  animation.onfinish = () => settle("finish");
  animation.oncancel = () => settle("cancel");
  return animation;
}

function springEnter(el, {distance = 6, scale = 0.985, duration = 260} = {}) {
  return springAnimate(el, [
    {opacity: 0.72, transform: `translateY(${distance}px) scale(${scale})`},
    {opacity: 1, transform: "translateY(-1.5px) scale(1.006)", offset: 0.62},
    {opacity: 1, transform: "translateY(0.5px) scale(0.998)", offset: 0.84},
    {opacity: 1, transform: "none"},
  ], {duration}, null, ["transform", "opacity"]);
}

function springPop(el, {scale = 1.05, duration = 240} = {}) {
  return springAnimate(el, [
    {transform: "scale(0.94)"},
    {transform: `scale(${scale})`, offset: 0.56},
    {transform: "scale(0.985)", offset: 0.82},
    {transform: "none"},
  ], {duration}, null, ["transform"]);
}

function bindBouncyDetails(details, onStateChange = null) {
  const summary = details?.querySelector?.(":scope > summary") || details?.children?.[0];
  if (!details || !summary || summary.dataset?.bouncyBound === "1") return;
  if (summary.dataset) summary.dataset.bouncyBound = "1";
  summary.addEventListener("click", (event) => {
    if (event.target?.closest?.("button, a, input, select, textarea")) return;
    event.preventDefault();
    const start = details.getBoundingClientRect().height;
    const opening = details.dataset.closing === "true" ? true : !details.open;
    if (opening) delete details.dataset.closing;
    else details.dataset.closing = "true";
    onStateChange?.(opening, details);
    if (prefersReducedMotion() || typeof details.animate !== "function") {
      delete details.dataset.closing;
      cancelElementMotion(details, ["overflow", "height", "transform"]);
      details.open = opening;
      return;
    }
    details.open = true;
    const end = opening ? details.getBoundingClientRect().height : summary.getBoundingClientRect().height;
    const isGroup = details.classList?.contains?.("issue-group");
    const delta = Math.abs(end - start);
    const over = isGroup ? 16 : Math.min(14, Math.max(4, Math.round(delta * 0.12)));
    const under = isGroup ? 6 : Math.min(6, Math.max(2, Math.round(delta * 0.05)));
    const bounce = isGroup ? 12 : Math.min(10, Math.max(3, Math.round(delta * 0.09)));
    const animation = springAnimate(details, [
      {height: start + "px", transform: "translateY(0)"},
      {height: Math.max(0, opening ? end + over : end) + "px", transform: "translateY(3px)", offset: 0.55},
      {height: Math.max(0, opening ? end - under : end + bounce) + "px", transform: "translateY(-1.5px)", offset: 0.78},
      {height: end + "px", transform: "translateY(0)"},
    ], {duration: isGroup ? 480 : 340}, (reason) => {
      if (reason === "finish" || reason === "skipped") {
        delete details.dataset.closing;
        details.open = opening;
      }
    }, ["overflow", "height", "transform"]);
    if (animation) details.style.overflow = "clip";
  });
}

function openModal(dialog) {
  if (!dialog) return;
  for (const other of document.querySelectorAll?.('dialog[data-closing="true"]') || []) {
    if (other !== dialog) closeModal(other, {immediate: true});
  }
  if (dialog.dataset) delete dialog.dataset.closing;
  planCardPopup?.close();
  cancelElementMotion(dialog, ["transform", "opacity"]);
  if (!dialog.open) dialog.showModal?.();
  springAnimate(dialog, [
    {opacity: 0, transform: "translateY(10px) scale(0.95)"},
    {opacity: 1, transform: "translateY(-2px) scale(1.015)", offset: 0.62},
    {opacity: 1, transform: "translateY(1px) scale(0.996)", offset: 0.84},
    {opacity: 1, transform: "none"},
  ], {duration: 280}, null, ["transform", "opacity"]);
}

function closeModal(dialog, {immediate = false} = {}) {
  if (!dialog?.open) return;
  if (immediate || prefersReducedMotion() || typeof dialog.animate !== "function") {
    if (dialog.dataset) delete dialog.dataset.closing;
    cancelElementMotion(dialog, ["transform", "opacity"]);
    dialog.close?.();
    return;
  }
  if (dialog.dataset?.closing === "true") return;
  if (dialog.dataset) dialog.dataset.closing = "true";
  springAnimate(dialog, [
    {opacity: 1, transform: "none"},
    {opacity: 1, transform: "translateY(-3px) scale(1.015)", offset: 0.25},
    {opacity: 0, transform: "translateY(8px) scale(0.95)"},
  ], {duration: 180, fill: "forwards"}, (reason) => {
    if (dialog.dataset?.closing !== "true") return;
    delete dialog.dataset.closing;
    if (reason === "finish" || reason === "skipped") {
      dialog.close?.();
      cancelElementMotion(dialog, ["transform", "opacity"]);
    }
  }, ["transform", "opacity"]);
}

function bindAnimatedDialog(dialog, {backdropClose = false, canCancel = null} = {}) {
  if (!dialog || dialog.dataset?.modalBound === "1") return;
  if (dialog.dataset) dialog.dataset.modalBound = "1";
  dialog.addEventListener("cancel", (event) => {
    if (canCancel && !canCancel()) {
      event.preventDefault();
      return;
    }
    if (prefersReducedMotion() || typeof dialog.animate !== "function") return;
    event.preventDefault();
    closeModal(dialog);
  });
  if (backdropClose) {
    let backdropPressed = false;
    const outside = (event) => {
      if (event.target !== dialog) return false;
      const bounds = dialog.getBoundingClientRect?.();
      if (!bounds || (bounds.width === 0 && bounds.height === 0)) return true;
      return event.clientX < bounds.left || event.clientX > bounds.right
        || event.clientY < bounds.top || event.clientY > bounds.bottom;
    };
    dialog.addEventListener("pointerdown", (event) => {
      backdropPressed = outside(event);
    });
    dialog.addEventListener("pointercancel", () => {
      backdropPressed = false;
    });
    dialog.addEventListener("click", (event) => {
      if (backdropPressed && outside(event)) closeModal(dialog);
      backdropPressed = false;
    });
  }
  dialog.addEventListener("close", () => {
    if (dialog.dataset) delete dialog.dataset.closing;
    cancelElementMotion(dialog, ["transform", "opacity"]);
  });
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function icon(name, namespace = "lucide") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  use.setAttribute("href", "#" + namespace + "-" + name);
  svg.append(use);
  return svg;
}

function stateIcon(state) {
  const iconName = state.name?.toLowerCase() === "duplicate" ? "duplicate" : state.type;
  const svg = icon(iconName, "workflow");
  svg.classList.add("status-icon");
  svg.style.setProperty("--status-color", state.color);
  return svg;
}

function issuePill(text, description, iconName) {
  const pill = element("span", "", "issue-pill");
  pill.title = description;
  if (iconName) pill.append(icon(iconName));
  pill.append(element("span", text || description, text ? "" : "sr-only"));
  return pill;
}

function projectLabel(project) {
  const label = element("span", "", "project-label");
  const glyph = project.icon ? element("span", project.icon, "project-emoji") : icon("folder");
  glyph.setAttribute("aria-hidden", "true");
  label.append(glyph, element("span", project.name, "project-name"));
  return label;
}

function loadProjectOrder() {
  try {
    const raw = globalThis.localStorage?.getItem(PROJECT_ORDER_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function saveProjectOrder(ids) {
  try {
    globalThis.localStorage?.setItem(PROJECT_ORDER_KEY, JSON.stringify(ids));
  } catch {
    // Ignore storage unavailability.
  }
}

function loadComposerDrafts() {
  try {
    const raw = globalThis.localStorage?.getItem(COMPOSER_DRAFTS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const clean = {};
    for (const [k, v] of Object.entries(parsed)) {
      if (typeof v === "string" && v) clean[k] = v;
    }
    return clean;
  } catch {
    return {};
  }
}

function saveComposerDrafts() {
  try {
    const obj = {};
    for (const [k, v] of composerDrafts.entries()) {
      if (typeof v === "string" && v) obj[k] = v;
    }
    globalThis.localStorage?.setItem(COMPOSER_DRAFTS_KEY, JSON.stringify(obj));
  } catch {
    // Ignore storage unavailability.
  }
}

function loadSelectedProject() {
  try {
    const saved = globalThis.localStorage?.getItem(SELECTED_PROJECT_KEY);
    return typeof saved === "string" ? saved : null;
  } catch {
    return null;
  }
}

function saveSelectedProject(project) {
  hasSavedSelectedProject = true;
  try {
    globalThis.localStorage?.setItem(SELECTED_PROJECT_KEY, project || "");
  } catch {
    // Ignore storage unavailability.
  }
}

function loadCachedAppearance() {
  const defaults = {showTimestamps: false, theme: "system", syntaxTheme: "neutral"};
  try {
    const raw = globalThis.localStorage?.getItem(APPEARANCE_KEY);
    if (!raw) return defaults;
    const parsed = JSON.parse(raw);
    const theme = ["system", "light", "dark"].includes(parsed?.theme) ? parsed.theme : "system";
    const syntaxTheme = ["neutral", "github", "nord"].includes(parsed?.syntaxTheme) ? parsed.syntaxTheme : "neutral";
    return {showTimestamps: Boolean(parsed?.showTimestamps), theme, syntaxTheme};
  } catch {
    return defaults;
  }
}

function loadIssueDisclosures() {
  try {
    const saved = JSON.parse(globalThis.localStorage?.getItem(ISSUE_DISCLOSURES_KEY) || "{}");
    return {plans: Array.isArray(saved?.plans) ? saved.plans : [], groups: Array.isArray(saved?.groups) ? saved.groups : []};
  } catch {
    return {plans: [], groups: []};
  }
}

function saveIssueDisclosures() {
  try {
    globalThis.localStorage?.setItem(ISSUE_DISCLOSURES_KEY,
      JSON.stringify({plans: [...expandedPlans], groups: [...collapsedGroups]}));
  } catch {
    // Keep in-page state when browser storage is unavailable.
  }
}

function applyAppearance(next, persistLocal = true) {
  if (!next || typeof next !== "object") return;
  const theme = ["system", "light", "dark"].includes(next.theme) ? next.theme : appearanceState.theme;
  const showTimestamps = typeof next.showTimestamps === "boolean"
    ? next.showTimestamps : appearanceState.showTimestamps;
  const syntaxTheme = ["neutral", "github", "nord"].includes(next.syntaxTheme)
    ? next.syntaxTheme : appearanceState.syntaxTheme;
  appearanceState = {showTimestamps, theme, syntaxTheme};
  if (persistLocal) {
    try {
      globalThis.localStorage?.setItem(APPEARANCE_KEY, JSON.stringify(appearanceState));
    } catch {
      // Ignore storage unavailability.
    }
  }
  const root = document.documentElement;
  if (root?.dataset) {
    if (theme === "light" || theme === "dark") root.dataset.theme = theme;
    else delete root.dataset.theme;
    root.dataset.syntaxTheme = syntaxTheme;
  }
  if (chatLog?.dataset) {
    chatLog.dataset.showTimestamps = showTimestamps ? "true" : "false";
  }
  if (configAppearanceTimestamps) configAppearanceTimestamps.checked = showTimestamps;
  if (configAppearanceTheme) configAppearanceTheme.value = theme;
  if (configAppearanceSyntaxTheme) configAppearanceSyntaxTheme.value = syntaxTheme;
}

applyAppearance(appearanceState, false);

function activeDraftKey() {
  if (typeof selectedRepo === "string") return selectedRepo;
  return repoForProject(selected);
}

function storeRepoDraft(repo, value) {
  const key = typeof repo === "string" ? repo : "";
  if (value) composerDrafts.set(key, value);
  else composerDrafts.delete(key);
  saveComposerDrafts();
}

function restoreRepoDraft(repo) {
  const key = typeof repo === "string" ? repo : "";
  const draft = composerDrafts.get(key) || "";
  messageField.value = draft;
  messageField.setSelectionRange?.(draft.length, draft.length);
  historyIndex = history.length;
  dismissedDraft = null;
  renderCommands();
}

function projectTabs() {
  return [...(repos.querySelectorAll?.('button[role="tab"]') || [])];
}

function visibleProjectTabs() {
  return projectTabs().filter((tab) => !tab.closest?.("[hidden]"));
}

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || response.statusText);
  return body;
}

function renderControlOutcome(outcome) {
  if (!configControlOutcome) return;
  if (!outcome || typeof outcome !== "object") {
    configControlOutcome.replaceChildren();
    configControlOutcome.hidden = true;
    return;
  }
  const coords = Array.isArray(outcome.interruptedCoordinators) ? outcome.interruptedCoordinators : [];
  const workers = Array.isArray(outcome.interruptedWorkers) ? outcome.interruptedWorkers : [];
  const failed = Array.isArray(outcome.failed) ? outcome.failed : [];
  const nodes = [element("p", "Last hard stop outcome:", "config-outcome-heading")];
  const summaryParts = [];
  if (coords.length) summaryParts.push(coords.length + " coordinator turn(s) interrupted");
  if (workers.length) summaryParts.push(workers.length + " worker task(s) parked");
  if (!coords.length && !workers.length) summaryParts.push("No active work was running");
  nodes.push(element("p", summaryParts.join(" · ") + ". Queued work, worktrees, and logs preserved.", "muted"));
  if (coords.length || workers.length) {
    const list = element("ul", "", "config-outcome-list");
    for (const item of coords) list.append(element("li", "Coordinator: " + (item.label || item.repo || "All repositories")));
    for (const item of workers) {
      const detail = [item.issue, item.phase, item.tier, item.repo].filter(Boolean).join(" · ");
      list.append(element("li", "Worker: " + detail));
    }
    nodes.push(list);
  }
  if (failed.length) {
    const errHeading = element("p", "Could not interrupt cleanly:", "config-outcome-error");
    const errList = element("ul", "", "config-outcome-list config-outcome-error");
    for (const item of failed) {
      errList.append(element("li", [item.kind, item.id, item.error].filter(Boolean).join(" · ")));
    }
    nodes.push(errHeading, errList);
  }
  configControlOutcome.replaceChildren(...nodes);
  configControlOutcome.hidden = false;
}

function renderControlSection(control) {
  if (!configControlStatus) return;
  if (!control) {
    configControlStatus.textContent = "Loading Symphony control state…";
    configControlStatus.dataset.state = "";
    if (configControlActive) configControlActive.hidden = true;
    if (configControlPause) configControlPause.disabled = true;
    if (configControlResume) configControlResume.hidden = true;
    if (configControlHardStop) configControlHardStop.disabled = true;
    renderControlOutcome(null);
    return;
  }
  const stateLabel = {
    running: "Running — accepting new coordinator turns and worker dispatches.",
    draining: "Draining — holding new work while active work finishes.",
    paused: "Paused — new coordinator turns and worker dispatches are held.",
    hard_stopped: "Hard Stopped — paused after interrupting active work.",
  }[control.state] || "Running.";
  configControlStatus.textContent = stateLabel;
  configControlStatus.dataset.state = control.state || "running";
  const work = control.activeWork || {};
  const coords = Array.isArray(work.coordinators) ? work.coordinators : [];
  const workers = Array.isArray(work.workers) ? work.workers : [];
  const summaryParts = [];
  if (coords.length) summaryParts.push(coords.length + " active coordinator turn(s)");
  if (workers.length) summaryParts.push(workers.length + " active worker/CI task(s)");
  if (work.queuedMessages) summaryParts.push(work.queuedMessages + " queued chat message(s)");
  if (work.queuedTasks) summaryParts.push(work.queuedTasks + " queued worker task(s)");
  if (configControlActive) {
    configControlActive.textContent = summaryParts.length ? summaryParts.join(" · ") : "No active or queued work.";
    configControlActive.hidden = false;
  }
  const holding = Boolean(control.holding);
  if (configControlPause) {
    configControlPause.hidden = holding;
    configControlPause.disabled = configPending;
  }
  if (configControlResume) {
    configControlResume.hidden = !holding;
    configControlResume.disabled = configPending;
  }
  if (configControlHardStop) {
    configControlHardStop.disabled = configPending;
  }
  renderControlOutcome(control.lastStopOutcome || null);
}

function renderControlNotice(control) {
  const notice = byId("control-notice");
  const text = byId("control-notice-text");
  if (!notice || !text) return;
  if (!control?.manualPause) {
    notice.hidden = true;
    text.textContent = "";
    return;
  }
  notice.hidden = false;
  notice.dataset.tone = control.state === "hard_stopped" ? "danger" : "draining";
  text.textContent = control.state === "draining"
    ? "Symphony is draining: new coordinator turns and worker dispatches are held while active work finishes."
    : control.state === "hard_stopped"
    ? "Symphony is paused after a hard stop. Open Config to review the outcome or resume."
    : "Symphony is paused: new coordinator turns and worker dispatches are held until resumed.";
}

function openHardStopConfirmation() {
  if (!hardStopDialog || !hardStopWorkList) return;
  const work = configData?.control?.activeWork || {};
  const coords = Array.isArray(work.coordinators) ? work.coordinators : [];
  const workers = Array.isArray(work.workers) ? work.workers : [];
  const nodes = [];
  if (!coords.length && !workers.length) {
    nodes.push(element("p", "No active coordinator turns, workers, publications, or CI waits are currently running. Confirming will pause Symphony immediately.", "muted"));
  } else {
    nodes.push(element("p", "Work that will be interrupted across all repositories:", "confirm-work-heading"));
    const list = element("ul", "", "confirm-work-items");
    for (const item of coords) {
      const label = (item.label || item.repo || "All repositories") + (item.compacting ? " (compacting)" : "");
      list.append(element("li", "Coordinator turn · " + label));
    }
    for (const item of workers) {
      const phaseLabel = String(item.phase || "working").replaceAll("_", " ");
      const tier = item.tier ? " (" + item.tier + ")" : "";
      list.append(element("li", item.issue + " · " + phaseLabel + tier + (item.repo ? " · " + item.repo : "") + (item.title ? " — " + item.title : "")));
    }
    nodes.push(list);
  }
  if (work.queuedTasks || work.queuedMessages) {
    const kept = [];
    if (work.queuedTasks) kept.push(work.queuedTasks + " queued worker task(s)");
    if (work.queuedMessages) kept.push(work.queuedMessages + " queued chat message(s)");
    nodes.push(element("p", "Preserved for recovery: " + kept.join(" and ") + ".", "muted"));
  }
  hardStopWorkList.replaceChildren(...nodes);
  openModal(hardStopDialog);
  hardStopCancel?.focus?.({preventScroll: true});
}

function renderConfigProviders() {
  const data = configData;
  const secretNames = byId("config-secret-names");
  if (secretNames) {
    const names = data?.coordinatorSecrets || [];
    secretNames.textContent = names.length ? names.join(", ") : data ? "No variables saved." : "";
    byId("config-secret-options").replaceChildren(...names.map((name) => {
      const option = element("option");
      option.value = name;
      return option;
    }));
    for (const formId of ["config-secret-form", "config-mcp-form"]) {
      for (const control of byId(formId).querySelectorAll("input, textarea, button")) {
        control.disabled = !data || configPending;
      }
    }
    const template = byId("config-mcp-template");
    if (data && !template.dataset.loaded) {
      template.value = JSON.stringify(data.customMcpServers || {}, null, 2);
      template.dataset.loaded = "1";
    }
  }
  renderControlSection(data?.control || null);
  if (data?.appearance) applyAppearance(data.appearance);
  if (configAppearanceTimestamps) configAppearanceTimestamps.disabled = configPending;
  if (configAppearanceTheme) configAppearanceTheme.disabled = configPending;
  if (configAppearanceSyntaxTheme) configAppearanceSyntaxTheme.disabled = configPending;
  if (configAutoUpdate) {
    configAutoUpdate.checked = data?.autoUpdate !== false;
    configAutoUpdate.disabled = !data || configPending;
  }
  const skillsStatus = byId("config-skills-status");
  const skillsList = byId("config-skills-list");
  if (skillsStatus && skillsList) {
    if (!data) {
      skillsStatus.textContent = "Loading available skills…";
      skillsList.hidden = true;
      skillsList.replaceChildren();
    } else {
      const skills = Array.isArray(data.skills) ? data.skills : [];
      skillsStatus.textContent = skills.length
        ? `${skills.length} skill${skills.length === 1 ? "" : "s"} available to the coordinator.`
        : "No skills are currently available.";
      skillsList.hidden = !skills.length;
      skillsList.replaceChildren(...skills.map((skill) => {
        const item = element("li", "", "config-skill-item");
        const head = element("div", "", "config-skill-head");
        head.append(element("span", skill.name || "", "config-skill-name"));
        if (skill.scope) head.append(element("span", skill.scope, "config-skill-scope"));
        item.append(head);
        if (skill.description) item.append(element("p", skill.description, "config-skill-desc"));
        return item;
      }));
    }
  }
  const openCode = data?.opencodeGo;
  if (!openCode) {
    configOpenCodeStatus.textContent = "Loading OpenCode Go status…";
    configOpenCodeStatus.dataset.error = "";
    configOpenCodeKey.disabled = true;
    configOpenCodeSave.disabled = true;
    configOpenCodeClear.disabled = true;
  } else {
    configOpenCodeStatus.dataset.error = openCode.malformed ? "true" : "";
    configOpenCodeStatus.textContent = openCode.malformed
      ? "Stored auth file is unreadable. Wait for idle before replacing or removing it."
      : (openCode.configured ? "API key configured on PVC." : "Not configured.")
        + (openCode.busy ? " Worker active; changes are paused until idle." : "");
    const disabled = configPending || Boolean(openCode.busy);
    configOpenCodeKey.disabled = disabled;
    configOpenCodeSave.disabled = disabled;
    configOpenCodeClear.disabled = disabled || (!openCode.configured && !openCode.malformed);
  }
  const agyCfg = data?.antigravity;
  if (!agyCfg) {
    configAntigravityStatus.textContent = "Loading Antigravity account…";
    configAntigravityDetails.hidden = true;
    configAntigravityLogin.hidden = true;
    configAntigravityCodeForm.hidden = true;
    configAntigravitySignin.hidden = false;
    configAntigravityCancel.hidden = true;
    configAntigravitySignout.hidden = true;
    configAntigravitySignin.disabled = true;
    configAntigravityAccountsRow.hidden = true;
    if (configAntigravityRenameForm) configAntigravityRenameForm.hidden = true;
    return;
  }
  const account = agyCfg.account || {};
  const busy = Boolean(agyCfg.busy);
  configAntigravityStatus.textContent = (agyCfg.signedIn ? "Signed in." : "Signed out.")
    + (busy ? " Active account is in use; removal waits until idle." : "");
  const accountLabel = account.label || account.name || account.email || "";
  const parts = [
    accountLabel,
    account.email && account.email !== accountLabel ? account.email : "",
    account.plan,
  ].filter(Boolean);
  configAntigravityDetails.textContent = parts.join(" · ");
  configAntigravityDetails.hidden = !parts.length;
  if (agyCfg.login?.url) {
    const link = element("a", "Open Google sign-in");
    link.href = agyCfg.login.url;
    link.target = "_blank";
    link.rel = "noreferrer";
    configAntigravityLogin.replaceChildren(
      link,
      document.createTextNode(" and paste the authorization code below within 60 seconds."),
    );
    configAntigravityLogin.hidden = false;
    configAntigravityCodeForm.hidden = false;
  } else {
    configAntigravityLogin.replaceChildren();
    configAntigravityLogin.hidden = true;
    configAntigravityCodeForm.hidden = true;
  }
  const accounts = agyCfg.accounts || [];
  configAntigravityAccountsRow.hidden = !accounts.length;
  if (configAntigravityRenameForm) configAntigravityRenameForm.hidden = !accounts.length;
  const accountRows = accounts.map((saved) => {
    const limits = saved.rateLimits || {};
    const quota = ["5h", "weekly"].filter((key) => limits[key])
      .map((key) => key + " " + limits[key].left + "%");
    const display = saved.label || saved.name || saved.email || saved.id;
    const text = [
      display,
      saved.email && saved.email !== display ? saved.email : "",
      saved.plan,
      ...quota,
    ].filter(Boolean).join(" · ");
    return {id: saved.id, name: saved.name || "", active: Boolean(saved.active), text};
  });
  const nextAccountsKey = JSON.stringify(accountRows);
  if (nextAccountsKey !== renderedAccountsKey) {
    renderedAccountsKey = nextAccountsKey;
    const accountOptions = accountRows.map((saved) => {
      const option = element("option", saved.text);
      option.value = saved.id;
      option.selected = saved.active;
      return option;
    });
    configAntigravityAccounts.replaceChildren(...accountOptions);
  }
  const activeSaved = accountRows.find((saved) => saved.active) || accountRows[0] || null;
  if (activeSaved && configAntigravityAccounts.value !== activeSaved.id) {
    configAntigravityAccounts.value = activeSaved.id;
  }
  if (configAntigravityName && activeSaved && renderedRenameAccountId !== activeSaved.id) {
    renderedRenameAccountId = activeSaved.id;
    configAntigravityName.value = activeSaved.name;
  } else if (configAntigravityName && !activeSaved) {
    renderedRenameAccountId = "";
    configAntigravityName.value = "";
  }
  const loginOpen = Boolean(agyCfg.login);
  configAntigravityAccounts.disabled = configPending || loginOpen;
  if (configAntigravityName) configAntigravityName.disabled = configPending || loginOpen;
  if (configAntigravityRename) configAntigravityRename.disabled = configPending || loginOpen;
  configAntigravitySignin.hidden = loginOpen;
  configAntigravityCancel.hidden = !loginOpen;
  configAntigravitySignout.hidden = !agyCfg.signedIn;
  configAntigravitySignin.disabled = configPending;
  configAntigravityCancel.disabled = configPending;
  configAntigravitySignout.disabled = configPending || busy || loginOpen;
  configAntigravityCode.disabled = configPending;
  configAntigravitySubmit.disabled = configPending;
}

async function loadConfigState() {
  const request = ++configDataRequest;
  renderConfigProviders();
  try {
    const result = await api("/api/config", {signal: AbortSignal.timeout(15000)});
    if (request !== configDataRequest || !configDialog.open) return;
    configData = result;
    renderConfigProviders();
  } catch (error) {
    if (request !== configDataRequest || !configDialog.open) return;
    configOpenCodeStatus.textContent = "Could not load configuration: " + error.message;
    configOpenCodeStatus.dataset.error = "true";
    configAntigravityStatus.textContent = "Could not load configuration: " + error.message;
  }
}

async function mutateConfig(payload, feedbackNode, successText, clearInput = false) {
  if (configPending) return;
  configPending = true;
  feedbackNode.textContent = "";
  feedbackNode.dataset.error = "";
  renderConfigProviders();
  try {
    const result = await api("/api/config", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(55000),
    });
    configData = result;
    if (clearInput) {
      configOpenCodeKey.value = "";
      configAntigravityCode.value = "";
    }
    feedbackNode.textContent = successText;
    feedbackNode.dataset.error = "";
    wakePoll();
    return true;
  } catch (error) {
    feedbackNode.textContent = error.message;
    feedbackNode.dataset.error = "true";
    loadConfigState();
  } finally {
    configPending = false;
    renderConfigProviders();
  }
}

async function loadConfigAgents() {
  const request = ++configRequest;
  configContent.replaceChildren();
  configStatus.textContent = "Loading global AGENTS.md…";
  configStatus.dataset.error = "";
  try {
    const result = await api("/api/agents");
    if (request !== configRequest || !configDialog.open) return;
    const content = typeof result.content === "string" ? result.content : "";
    configContent.innerHTML = content && typeof result.html === "string" ? result.html : "";
    configStatus.textContent = content ? "" : "No global defaults are currently defined.";
  } catch (error) {
    if (request !== configRequest || !configDialog.open) return;
    configStatus.textContent = "Could not load global AGENTS.md: " + error.message;
    configStatus.dataset.error = "true";
  }
}

function openConfig() {
  configButton.setAttribute("aria-expanded", "true");
  configOpenCodeKey.value = "";
  configOpenCodeFeedback.textContent = "";
  configOpenCodeFeedback.dataset.error = "";
  configAntigravityCode.value = "";
  if (configAntigravityName) configAntigravityName.value = "";
  renderedAccountsKey = "";
  renderedRenameAccountId = "";
  configAntigravityFeedback.textContent = "";
  configAntigravityFeedback.dataset.error = "";
  if (configControlFeedback) {
    configControlFeedback.textContent = "";
    configControlFeedback.dataset.error = "";
  }
  configData = null;
  byId("config-secret-name").value = "";
  byId("config-secret-value").value = "";
  const template = byId("config-mcp-template");
  template.value = "";
  delete template.dataset.loaded;
  template.removeAttribute("aria-invalid");
  template.setAttribute("aria-describedby", "config-mcp-hint");
  byId("config-secret-feedback").textContent = "";
  byId("config-mcp-feedback").textContent = "";
  openModal(configDialog);
  byId("config-close").focus();
  loadConfigState();
  loadConfigAgents();
}

function closeConfig() {
  closeModal(configDialog);
}

function renderRepoEnvButton() {
  if (repoEnvButton) repoEnvButton.hidden = !selectedRepo;
}

function setRepoEnvFeedback(text, error = false) {
  const feedback = byId("repo-env-feedback");
  feedback.textContent = text;
  feedback.dataset.error = error ? "true" : "";
}

function addRepoEnvRow(name = "", initialValue = "") {
  const row = element("div", "", "repo-env-entry");
  const nameField = element("div", "", "repo-env-field");
  const valueField = element("div", "", "repo-env-field");
  const nameLabel = element("label", "Variable name");
  const valueLabel = element("label", "Value");
  const key = element("input");
  const masked = element("input");
  const revealed = element("textarea");
  const id = ++repoEnvSequence;
  key.id = "repo-env-name-" + id;
  key.required = true;
  key.autocomplete = "off";
  key.spellcheck = false;
  nameLabel.htmlFor = key.id;
  key.value = name;
  key.addEventListener("input", () => {
    key.removeAttribute("aria-invalid");
    key.removeAttribute("aria-describedby");
    setRepoEnvFeedback("");
  });
  masked.id = "repo-env-value-" + id;
  masked.type = "password";
  masked.autocomplete = "new-password";
  revealed.id = "repo-env-revealed-" + id;
  revealed.rows = 3;
  revealed.spellcheck = false;
  const actions = element("div", "", "repo-env-row-actions");
  const toggle = element("button", "Show value");
  const remove = element("button", "Remove variable");
  toggle.type = remove.type = "button";
  let value = initialValue;
  const display = (show) => {
    masked.hidden = show;
    revealed.hidden = !show;
    toggle.textContent = show ? "Hide value" : "Show value";
    valueLabel.htmlFor = show ? revealed.id : masked.id;
    if (show) {
      revealed.value = value;
      masked.value = "";
    } else {
      masked.readOnly = /[\r\n]/.test(value);
      masked.value = masked.readOnly ? "••••••••" : value;
      revealed.value = "";
    }
  };
  masked.addEventListener("input", () => { value = masked.value; });
  revealed.addEventListener("input", () => { value = revealed.value; });
  toggle.addEventListener("click", () => display(revealed.hidden));
  remove.addEventListener("click", () => {
    const next = row.nextElementSibling || row.previousElementSibling;
    repoEnvRows.delete(row);
    row.remove();
    (repoEnvRows.get(next)?.key || byId("repo-env-add")).focus();
  });
  display(false);
  nameField.append(nameLabel, key);
  valueField.append(valueLabel, masked, revealed);
  actions.append(toggle, remove);
  row.append(nameField, valueField, actions);
  repoEnvRows.set(row, {key, value: () => value});
  byId("repo-env-rows").append(row);
  return key;
}

function setRepoEnvBusy(busy, canSave = true) {
  const rows = byId("repo-env-rows");
  for (const control of rows.querySelectorAll("input, textarea, button")) control.disabled = busy;
  byId("repo-env-add").disabled = busy || !canSave;
  byId("repo-env-save").disabled = busy || !canSave;
  const form = byId("repo-env-form");
  form.setAttribute("aria-busy", String(busy));
}

repoEnvButton?.addEventListener("click", async () => {
  if (!selectedRepo || (repoEnvDialog.open && repoEnvDialog.dataset?.closing !== "true")) return;
  repoEnvRequest?.abort();
  repoEnvRows.clear();
  byId("repo-env-rows").replaceChildren();
  const repo = selectedRepo;
  const request = new AbortController();
  repoEnvRequest = request;
  repoEnvDialog.dataset.repo = repo;
  byId("repo-env-title").textContent = repo + " .env";
  setRepoEnvFeedback("Loading .env…");
  setRepoEnvBusy(true);
  openModal(repoEnvDialog);
  try {
    const data = await api("/api/repo-env?repo=" + encodeURIComponent(repo), {
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(55000)]),
    });
    if (request !== repoEnvRequest || !repoEnvDialog.open) return;
    for (const entry of data.entries) addRepoEnvRow(entry.name, entry.value);
    setRepoEnvBusy(false);
    setRepoEnvFeedback("");
    if (document.activeElement === byId("repo-env-cancel")) {
      (repoEnvRows.values().next().value?.key || byId("repo-env-add")).focus();
    }
  } catch (error) {
    if (request !== repoEnvRequest || !repoEnvDialog.open) return;
    setRepoEnvBusy(false, false);
    setRepoEnvFeedback(error.message, true);
  }
});

byId("repo-env-add")?.addEventListener("click", () => addRepoEnvRow().focus());
byId("repo-env-cancel")?.addEventListener("click", () => closeModal(repoEnvDialog));
bindAnimatedDialog(repoEnvDialog, {backdropClose: true});
repoEnvDialog?.addEventListener("close", () => {
  repoEnvRequest?.abort();
  repoEnvRequest = null;
  repoEnvRows.clear();
  byId("repo-env-rows").replaceChildren();
  delete repoEnvDialog.dataset.repo;
  repoEnvButton.focus({preventScroll: true});
  maybeAutoReload();
});

byId("repo-env-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (byId("repo-env-save").disabled) return;
  const entries = [];
  const names = new Set();
  for (const {key, value} of repoEnvRows.values()) {
    const name = key.value;
    const valid = /^[A-Za-z_][A-Za-z0-9_]*$/.test(name);
    if (!valid || names.has(name)) {
      setRepoEnvFeedback(valid ? "Use each variable name once" : "Enter a valid variable name", true);
      key.setAttribute("aria-invalid", "true");
      key.setAttribute("aria-describedby", "repo-env-feedback");
      key.focus();
      return;
    }
    names.add(name);
    entries.push({name, value: value()});
  }
  const request = repoEnvRequest;
  setRepoEnvBusy(true);
  setRepoEnvFeedback("Saving .env…");
  try {
    await api("/api/repo-env", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      body: JSON.stringify({repo: repoEnvDialog.dataset.repo, entries}),
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(55000)]),
    });
    if (request === repoEnvRequest && repoEnvDialog.open) closeModal(repoEnvDialog);
  } catch (error) {
    if (request !== repoEnvRequest || !repoEnvDialog.open) return;
    setRepoEnvFeedback(error.message, true);
    setRepoEnvBusy(false);
  }
});

function issueDeadline(value, today) {
  if (!value) return null;
  const date = new Date(value + "T00:00:00");
  if (!Number.isFinite(date.getTime())) return null;
  const days = Math.round((date - today) / 86400000);
  const formatted = date.toLocaleDateString([], {month: "short", day: "numeric",
    year: date.getFullYear() === today.getFullYear() ? undefined : "numeric"});
  const label = days < 0 ? "Overdue · " + formatted : days === 0 ? "Today" : days === 1 ? "Tomorrow" : formatted;
  const time = element("time", "", "issue-pill issue-deadline");
  time.append(icon("calendar-days"), element("span", label));
  time.dateTime = value;
  time.title = "Due " + formatted;
  time.dataset.tone = days < 0 ? "danger" : days <= 1 ? "caution" : "";
  return time;
}

function issueStagePill(issue) {
  const stage = issue.stage || {};
  const pill = issuePill("Unavailable", stage.reason || "Stage duration is unavailable.", "clock");
  if (!stage.startedAt) {
    pill.dataset.tone = "caution";
    return pill;
  }
  pill.dataset.stageStart = stage.startedAt;
  pill.dataset.stageName = stage.name || issue.state.name;
  pill.dataset.stageCoverage = stage.coverage || "complete";
  pill.dataset.stageReason = stage.reason || "";
  updateStagePill(pill);
  return pill;
}

function issueDragAllowed(identifier) {
  return !issueMoves.get(identifier)?.pending
    && !tasks.some((task) => task.issue === identifier && activeWorkerPhases.has(task.phase));
}

function renderIssue(issue, today, cardOnly = false) {
  const row = element("article", "", "issue");
  const preview = element("button", "", "issue-preview");
  preview.type = "button";
  let dragged = false;
  if (!cardOnly) {
    row.dataset.issueCard = issue.identifier;
    preview.id = "issue-open-" + issue.identifier;
    preview.draggable = issueDragAllowed(issue.identifier);
    preview.addEventListener("dragstart", (event) => {
      if (!issueDragAllowed(issue.identifier)) {
        event.preventDefault();
        return;
      }
      dragged = true;
      startIssueDrag(event, issue, row);
    });
    preview.addEventListener("dragend", endIssueDrag);
    preview.addEventListener("pointerdown", () => { dragged = false; });
  }
  preview.setAttribute("aria-haspopup", "dialog");
  preview.setAttribute("aria-controls", "issue-dialog");
  preview.addEventListener("click", (event) => {
    if (dragged && event.detail !== 0) return;
    if (cardOnly) planCardPopup?.close();
    openIssue(issue.identifier);
  });
  const link = element("span", issue.identifier, "issue-link");
  if (!cardOnly) link.id = "issue-link-" + issue.identifier;
  const deadline = issueDeadline(issue.dueDate, today);

  const task = tasks.find((item) => item.issue === issue.identifier);
  const stateName = (task?.phase || issue.state.name).replaceAll("_", " ");
  const blocked = ["parked", "blocked", "finish_failed"].includes(task?.phase || "")
    || stateName.toLowerCase() === "blocked";
  const state = element("span", "", "issue-state");
  state.title = stateName;
  state.setAttribute("role", "img");
  state.setAttribute("aria-label", stateName);
  state.append(blocked ? icon("octagon-alert") : stateIcon(issue.state));
  if (blocked) state.dataset.tone = "danger";
  const heading = element("span", "", "issue-heading");
  heading.append(state, element("span", issue.title, "issue-title"));

  const meta = element("span", "", "issue-meta");
  const priority = issuePill("", issue.priorityLabel, priorityIcons[issue.priority]);
  if (issue.priority === 1) priority.dataset.tone = "danger";
  meta.append(priority, issueStagePill(issue));
  if (deadline) meta.append(deadline);
  if (issue.blockedBy?.length && !["completed", "canceled", "duplicate"].includes(issue.state?.type)) {
    const [first, ...others] = issue.blockedBy;
    const pill = issuePill(`Blocked by ${first}${others.length ? ` +${others.length}` : ""}`,
      `Blocked by ${issue.blockedBy.join(", ")}`);
    pill.dataset.tone = "caution";
    meta.append(pill);
  }
  if (issue.estimate != null) meta.append(issuePill(String(issue.estimate), "Estimate " + issue.estimate, "triangle"));
  for (const label of issue.labels) {
    const pill = issuePill(label.name, label.name);
    const dot = element("span", "", "label-dot");
    dot.style.backgroundColor = label.color;
    pill.prepend(dot);
    meta.append(pill);
  }
  const held = heldIssues.has(issue.identifier) && issue.state.name === "Todo";
  if (held) {
    meta.append(issuePill("Paused", "Symphony dispatch paused"));
  } else if (task) {
    const tierSuffix = task.tier ? " · " + task.tier : "";
    const phase = issuePill(stateName + tierSuffix, "Worker " + stateName + tierSuffix);
    if (blocked) phase.dataset.tone = "danger";
    meta.append(phase);
  }
  if (!selected && (issue.projectId || issue.project)) {
    const project = projectCache.get(issue.projectId) || {name: issue.project, icon: ""};
    const pill = element("span", "", "issue-pill issue-project");
    pill.title = project.name;
    pill.append(projectLabel(project));
    meta.append(pill);
  }
  preview.append(link, heading, meta);
  const cardRow = element("div", "", "issue-card-row");
  cardRow.append(preview);
  if (task?.phase === "preview") {
    const open = element("button", "Open preview", "issue-walkthrough-action");
    open.type = "button";
    open.id = "issue-walkthrough-" + issue.identifier;
    open.setAttribute("aria-haspopup", "dialog");
    open.setAttribute("aria-controls", "issue-dialog");
    open.addEventListener("click", () => openIssue(issue.identifier, true));
    cardRow.append(open);
  }
  if (held) {
    const resume = element("button", "Resume", "plan-secondary-button");
    resume.type = "button";
    resume.setAttribute("aria-label", "Resume " + issue.identifier);
    resume.addEventListener("click", () => resumePlan(issue.identifier, resume));
    cardRow.append(resume);
  }
  if (issue.state.name === "Backlog" && !task) {
    const propose = element("button", "", "issue-plan-action");
    propose.type = "button";
    if (!cardOnly) propose.id = "issue-propose-" + issue.identifier;
    const label = "Propose a plan for " + issue.identifier;
    propose.title = label;
    propose.setAttribute("aria-label", label);
    propose.disabled = pendingPlans.has(issue.identifier);
    propose.append(icon("arrow-right"));
    propose.addEventListener("click", () => proposePlan(issue, propose));
    cardRow.append(propose);
  }
  row.append(cardRow);
  if (cardOnly) return row;
  const moveError = issueMoveErrors.get(issue.identifier);
  if (moveError) {
    const error = element("p", moveError, "issue-move-error");
    error.setAttribute("role", "status");
    row.append(error);
  }
  if (task?.detail) row.append(element("p", task.detail, "detail"));
  if (issue.plan) {
    const plan = element("details");
    const summary = element("summary", "Proposed plan");
    summary.id = "plan-summary-" + issue.identifier;
    plan.dataset.issue = issue.identifier;
    plan.open = expandedPlans.has(issue.identifier);
    const body = element("div", "", "plan issue-markdown");
    body.innerHTML = issue.planHtml;
    plan.append(summary, body);
    bindBouncyDetails(plan, (opening) => {
      if (opening) expandedPlans.add(issue.identifier);
      else expandedPlans.delete(issue.identifier);
      saveIssueDisclosures();
    });
    if (!task && (!issue.state?.type || issue.state.type === "backlog")) {
      if (issue.planHash) {
        const actions = element("div", "", "plan-proposal-actions");
        const accept = element("button", "", "plan-accept-button");
        accept.type = "button";
        const key = "card:" + issue.identifier + ":" + issue.planHash;
        const alreadyApproved = approvedPlans.has(issue.identifier);
        const busy = approvingPlans.has(issue.identifier);
        accept.textContent = alreadyApproved ? "Approved" : busy ? "Approving…" : acceptPlanLabel(issue.identifier);
        accept.disabled = alreadyApproved || busy;
        accept.dataset.state = alreadyApproved ? "approved" : busy ? "pending" : "active";
        const err = element("p", proposalErrors.get(key) || "", "plan-accept-error");
        err.setAttribute("role", "status");
        err.hidden = !proposalErrors.has(key);
        actions.append(accept);
        const preview = appendPlanOptions(actions, issue.identifier, issue.planHash, key,
          issue.planPreview || hasLinearPreview(issue), alreadyApproved || busy,
          issue.state?.name === "Backlog" && !queuedMessages.length ? issue.batchIssues : []);
        accept.addEventListener("click", () => acceptPlan(issue.identifier, issue.planHash, key, false, preview.checked));
        actions.append(err);
        plan.append(actions);
      }
    }
    row.append(plan);
  }
  return row;
}

async function acceptPlan(issueId, planHash, errorKey, pause = false, preview = false) {
  if (!issueId || !planHash || approvingPlans.has(issueId) || approvedPlans.has(issueId)) return;
  approvingPlans.add(issueId);
  proposalErrors.delete(errorKey);
  syncApproveButtons();
  renderPanes();
  try {
    await api("/api/approve", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      signal: AbortSignal.timeout(55000),
      body: JSON.stringify({issue: issueId, planHash, preview, ...(pause ? {pause} : {})}),
    });
    approvedPlans.add(issueId);
    planPreviewChoices.delete(issueId + ":" + planHash);
    wakePoll();
  } catch (error) {
    proposalErrors.set(errorKey, error.message);
  } finally {
    approvingPlans.delete(issueId);
    syncApproveButtons();
    renderPanes();
  }
}

async function resumePlan(issue, button) {
  button.disabled = true;
  try {
    await api("/api/approve", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      body: JSON.stringify({issue, action: "resume"}),
    });
    heldIssues.delete(issue);
    renderPanes();
  } catch (error) {
    setComposerError(error.message);
    button.disabled = false;
  }
  wakePoll();
}

function hasLinearPreview(issue) {
  return issue?.labels?.some((label) => label.name === "Preview") || false;
}

function appendPlanOptions(actions, issue, planHash, errorKey, preview, disabled = false, candidates = []) {
  const planKey = issue + ":" + planHash;
  const input = element("input", "", "plan-preview-input");
  input.type = "checkbox";
  input.checked = planPreviewChoices.get(planKey) ?? Boolean(preview);
  input.disabled = disabled;
  input.dataset.planKey = planKey;
  input.addEventListener("change", () => {
    planPreviewChoices.set(planKey, input.checked);
    for (const peer of document.querySelectorAll(".plan-preview-input")) {
      if (peer.dataset.planKey === planKey) peer.checked = input.checked;
    }
  });
  const pause = element("button", "Accept plan and pause", "plan-secondary-button plan-pause-button");
  pause.type = "button";
  pause.disabled = disabled;
  pause.addEventListener("click", () => acceptPlan(issue, planHash, errorKey, true, input.checked));
  actions.append(pause);
  if (candidates.length && !submittedBatches.has(planKey)) {
    const batch = batchPlanButton(issue, candidates, planKey);
    batch.disabled = disabled;
    actions.append(batch);
  }
  const toggle = element("label", "", "plan-preview-toggle");
  toggle.append(input, element("span", "Preview"));
  actions.append(toggle);
  return input;
}

function batchPlanButton(issue, candidates, key) {
  const button = element("button", "Batch with " + candidates.join(", "), "plan-secondary-button plan-batch-button");
  button.type = "button";
  bindPlanCardPopup(button, candidates);
  button.addEventListener("click", async () => {
    if (submittedBatches.has(key)) return;
    submittedBatches.add(key);
    syncApproveButtons();
    renderPanes();
    const project = liveIssueIndex().get(issue)?.projectId || selected;
    if (!selected && project && projectRepos.has(project)) selectProject(project);
    const result = await submit(
      `Batch ${candidates.join(", ")} into ${issue}. Recheck eligibility, fold their scope and acceptance criteria into ${issue}'s description and Proposed Plan, and mark the absorbed issues Duplicate of ${issue}. Leave the primary issue in Backlog for review.`,
      [], project,
    );
    if (!result.ok) submittedBatches.delete(key);
    syncApproveButtons();
    renderPanes();
  });
  return button;
}

function bindPlanCardPopup(button, identifiers) {
  if (!globalThis.HTMLElement?.prototype.showPopover) return;
  const issueIds = Array.isArray(identifiers) ? identifiers : [identifiers];
  const open = () => {
    if (button.disabled || planCardPopup?.anchor === button) return;
    const index = liveIssueIndex();
    const issues = issueIds.map((id) => index.get(id)).filter((issue) => issue?.state?.type === "backlog");
    if (!issues.length) return;
    planCardPopup?.close();
    const popup = element("div", "", "plan-card-popup");
    popup.id = "plan-card-popup";
    popup.setAttribute("popover", "auto");
    popup.setAttribute("role", "group");
    popup.setAttribute("aria-label", issues.length === 1 ? "Backlog card for " + issues[0].identifier : "Batch candidates");
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    popup.append(...issues.map((issue) => renderIssue(issue, today, true)));
    button.after(popup);
    popup.showPopover({source: button});
    button.setAttribute("aria-controls", popup.id);
    button.setAttribute("aria-expanded", "true");
    positionPopover(button, popup);
    springAnimate(popup, [
      {opacity: 0, transform: "translateY(6px) scale(0.95)"},
      {opacity: 1, transform: "translateY(-1.5px) scale(1.015)", offset: 0.62},
      {opacity: 1, transform: "none"},
    ], {duration: 240}, null, ["transform", "opacity"]);
    let closeTimer;
    const cancelClose = () => clearTimeout(closeTimer);
    const closeOnScroll = (event) => {
      if (!popup.contains(event.target)) close();
    };
    const close = () => {
      if (planCardPopup?.node !== popup) return;
      cancelClose();
      cancelElementMotion(popup, ["transform", "opacity"]);
      button.removeEventListener("pointerleave", maybeClose);
      button.removeEventListener("blur", maybeClose);
      window.removeEventListener("resize", close);
      document.removeEventListener("scroll", closeOnScroll, true);
      button.removeAttribute("aria-controls");
      button.setAttribute("aria-expanded", "false");
      if (popup.matches(":popover-open")) popup.hidePopover();
      popup.remove();
      planCardPopup = null;
    };
    const maybeClose = () => {
      cancelClose();
      closeTimer = setTimeout(() => {
        if (!button.matches(":hover, :focus-visible") && !popup.matches(":hover, :focus-within")) close();
      }, 150);
    };
    button.addEventListener("pointerleave", maybeClose);
    button.addEventListener("blur", maybeClose);
    popup.addEventListener("pointerleave", maybeClose);
    popup.addEventListener("focusout", maybeClose);
    popup.addEventListener("pointerenter", cancelClose);
    window.addEventListener("resize", close);
    document.addEventListener("scroll", closeOnScroll, {capture: true, passive: true});
    popup.addEventListener("toggle", (event) => {
      if (event.newState === "closed") close();
    });
    planCardPopup = {anchor: button, node: popup, close};
  };
  button.setAttribute("aria-expanded", "false");
  button.addEventListener("pointerenter", open);
  button.addEventListener("focus", open);
}

function acceptPlanLabel(issueId) {
  return issueId ? `Accept plan for ${issueId}` : "Accept plan";
}

function positionPopover(trigger, popup) {
  const anchor = trigger.getBoundingClientRect();
  const {width, height} = popup.getBoundingClientRect();
  popup.style.left = Math.max(12, Math.min(anchor.left, window.innerWidth - width - 12)) + "px";
  popup.style.top = Math.max(12, Math.min(anchor.top >= height + 16 ? anchor.top - height - 4 : anchor.bottom + 4,
    window.innerHeight - height - 12)) + "px";
}

function liveIssueIndex() {
  const index = new Map();
  for (const project of currentProjects) {
    for (const issue of project.issues || []) {
      if (issue?.identifier) index.set(issue.identifier, issue);
    }
  }
  return index;
}

function planProposalState(issueId, msgId, latestByIssue, liveIssues) {
  if (!issueId) return "superseded";
  const live = liveIssues.get(issueId);
  if (live) {
    const stateType = live.state?.type || "";
    if (stateType === "canceled") return "closed";
    if (stateType && stateType !== "backlog") return "approved";
  } else if (currentProjects.length > 0) {
    return "approved";
  }
  if (approvedPlans.has(issueId) || tasks.some((item) => item.issue === issueId)) {
    return "approved";
  }
  if (msgId !== latestByIssue.get(issueId)) return "superseded";
  return "active";
}

function renderPendingPlanActions(containers, latestByIssue, liveIssues) {
  if (!pendingPlanActionsEl) return;
  const children = [...(messages.children || [])];
  let latestBarrierId = 0;
  for (const node of children) {
    if (node.dataset?.role === "user" || node.dataset?.sessionBoundary === "1" || node.dataset?.sessionCollapse === "1") {
      const msgId = Number(node.dataset?.endId || node.dataset?.messageId) || 0;
      if (msgId > latestBarrierId) latestBarrierId = msgId;
    }
  }
  const lastChild = children[children.length - 1];
  const lastId = Number(lastChild?.dataset?.endId || lastChild?.dataset?.messageId) || 0;
  const hasAfterChat = Boolean(renderedStream || renderedActivityKey);
  const pending = queuedMessages.length > 0
    ? []
    : containers
      .filter((box) => {
        if (box.dataset?.collapsedSession === "1") return false;
        const issue = box.dataset.issue || "";
        const msgId = Number(box.dataset.messageId) || 0;
        if (!issue || !msgId || !box.dataset.planHash) return false;
        if (msgId <= latestBarrierId) return false;
        if (planProposalState(issue, msgId, latestByIssue, liveIssues) !== "active") return false;
        return lastId > msgId || hasAfterChat;
      })
      .sort((a, b) => (Number(a.dataset.messageId) || 0) - (Number(b.dataset.messageId) || 0));
  if (!pending.length) {
    pendingPlanActionsEl.hidden = true;
    pendingPlanActionsEl.replaceChildren?.();
    pendingPlanKey = "";
    return;
  }
  const signature = pending.map((box) => {
    const msgId = Number(box.dataset.messageId) || 0;
    const key = "chat:" + msgId;
    return [
      box.dataset.issue || "",
      msgId,
      box.dataset.planHash || "",
      liveIssues.get(box.dataset.issue)?.state?.name || "",
      hasLinearPreview(liveIssues.get(box.dataset.issue)),
      approvingPlans.has(box.dataset.issue) ? 1 : 0,
      submittedBatches.has(box.dataset.issue + ":" + box.dataset.planHash) ? 1 : 0,
      proposalErrors.get(key) || "",
    ];
  });
  const nextKey = JSON.stringify(signature);
  pendingPlanActionsEl.hidden = false;
  if (nextKey === pendingPlanKey) return;
  pendingPlanKey = nextKey;
  const nodes = pending.map((box) => {
    const issue = box.dataset.issue || "";
    const planHash = box.dataset.planHash || "";
    const msgId = Number(box.dataset.messageId) || 0;
    const key = "chat:" + msgId;
    const busy = approvingPlans.has(issue);
    const actions = element("div", "", "plan-proposal-actions");
    const accept = element("button", busy ? "Approving…" : acceptPlanLabel(issue), "plan-accept-button");
    accept.type = "button";
    accept.disabled = busy;
    accept.dataset.state = busy ? "pending" : "active";
    bindPlanCardPopup(accept, issue);
    const err = element("p", proposalErrors.get(key) || "", "plan-accept-error");
    err.setAttribute("role", "status");
    err.hidden = !proposalErrors.has(key);
    actions.append(accept);
    const live = liveIssues.get(issue);
    const candidates = live?.state?.name === "Backlog" ? (box.dataset.batchIssues || "").split(" ").filter(Boolean) : [];
    const preview = appendPlanOptions(actions, issue, planHash, key,
      box.dataset.planPreview === "true" || hasLinearPreview(live), busy, candidates);
    accept.addEventListener("click", () => acceptPlan(issue, planHash, key, false, preview.checked));
    actions.append(err);
    return actions;
  });
  pendingPlanActionsEl.replaceChildren(...nodes);
}

function syncApproveButtons() {
  const containers = [...(messages.querySelectorAll?.(".plan-proposal-actions") || [])];
  const latestUser = [...(messages.children || [])].reduce((latest, node) =>
    node.dataset?.role === "user" ? Math.max(latest, Number(node.dataset.messageId) || 0) : latest, 0);
  const latestByIssue = new Map();
  for (const box of containers) {
    const issue = box.dataset.issue || "";
    const msgId = Number(box.dataset.messageId) || 0;
    if (issue && msgId >= (latestByIssue.get(issue) || 0)) latestByIssue.set(issue, msgId);
  }
  const liveIssues = liveIssueIndex();
  for (const box of containers) {
    const issue = box.dataset.issue || "";
    const planHash = box.dataset.planHash || "";
    const msgId = Number(box.dataset.messageId) || 0;
    const key = "chat:" + msgId;
    const button = box.querySelector(".plan-accept-button");
    const err = box.querySelector(".plan-accept-error");
    if (!button || !err) continue;
    const state = planProposalState(issue, msgId, latestByIssue, liveIssues);
    const busy = state === "active" && approvingPlans.has(issue);
    button.textContent = state === "approved" ? "Approved"
      : state === "closed" ? "Closed"
      : state === "superseded" ? "Superseded"
      : busy ? "Approving…"
      : acceptPlanLabel(issue);
    button.disabled = state !== "active" || busy;
    if (button.disabled && planCardPopup?.anchor === button) planCardPopup.close();
    button.dataset.state = busy ? "pending" : state;
    const pause = box.querySelector(".plan-pause-button");
    if (pause) {
      pause.hidden = state !== "active";
      pause.disabled = busy;
    }
    const toggle = box.querySelector(".plan-preview-toggle");
    const preview = toggle?.querySelector(".plan-preview-input");
    if (preview) {
      toggle.hidden = state !== "active";
      preview.disabled = busy;
      preview.checked = planPreviewChoices.get(issue + ":" + planHash)
        ?? (box.dataset.planPreview === "true" || hasLinearPreview(liveIssues.get(issue)));
    }
    const batch = box.querySelector(".plan-batch-button");
    if (batch) {
      batch.hidden = state !== "active" || liveIssues.get(issue)?.state?.name !== "Backlog"
        || msgId <= latestUser || box.dataset.collapsedSession === "1"
        || queuedMessages.length > 0 || submittedBatches.has(issue + ":" + planHash);
      batch.disabled = busy;
    }
    if (state !== "active") proposalErrors.delete(key);
    const errText = proposalErrors.get(key) || "";
    err.textContent = errText;
    err.hidden = !errText;
    if (planHash && state === "active" && button.dataset.bound !== "1") {
      button.dataset.bound = "1";
      button.addEventListener("click", () => acceptPlan(issue, planHash, key, false, preview?.checked ?? false));
    }
  }
  renderPendingPlanActions(containers, latestByIssue, liveIssues);
  if (planCardPopup && !planCardPopup.anchor.isConnected) planCardPopup.close();
}

function postPreviewAction(issue, revision, action, feedback) {
  return api("/api/preview", {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Symphony": "1"},
    body: JSON.stringify({issue, revision, action, feedback}),
  });
}

function confirmPreviewDiscard(issue) {
  const branches = /^ADHOC-\d+$/.test(issue) ? "preview and parked branches" : "preview branch";
  return window.confirm(`Discard the preview for ${issue}? This deletes its recording and ${branches}.`);
}

function previewCard(issue, revision, refresh = wakePoll) {
  const card = element("div", "", "walkthrough-card");
  const video = element("video", "", "walkthrough-video");
  video.controls = true;
  video.muted = true;
  video.playsInline = true;
  video.preload = "metadata";
  video.setAttribute("aria-label", "Walkthrough for " + issue);
  const actions = element("div", "", "walkthrough-actions");
  const feedback = element("textarea", "", "walkthrough-feedback");
  feedback.rows = 2;
  feedback.maxLength = 2000;
  feedback.placeholder = "Describe the changes you want";
  feedback.setAttribute("aria-label", "Preview feedback");
  const status = element("p", "", "muted walkthrough-status");
  status.setAttribute("role", "status");
  const actionsByName = [["approve", "Approve & merge"], ["feedback", "Request changes"], ["discard", "Discard"]];
  for (const [action, label] of actionsByName) {
    const button = element("button", label, action === "discard" ? "button-danger" : "");
    button.type = "button";
    button.addEventListener("click", async () => {
      const text = feedback.value.trim();
      if (action === "feedback" && !text) {
        status.textContent = "Enter feedback to request changes.";
        feedback.focus();
        return;
      }
      if (action === "discard" && !confirmPreviewDiscard(issue)) return;
      for (const control of actions.children) control.disabled = true;
      feedback.disabled = true;
      status.textContent = "Submitting…";
      try {
        await postPreviewAction(issue, revision, action, action === "feedback" ? text : undefined);
        status.textContent = "Submitted.";
        refresh();
      } catch (error) {
        status.textContent = error.message;
        feedback.disabled = false;
        for (const control of actions.children) control.disabled = false;
      }
    });
    actions.append(button);
  }
  const videoError = element("p", "", "muted");
  videoError.hidden = true;
  video.addEventListener("error", () => {
    videoError.textContent = "Walkthrough unavailable. Request a fresh recording to review it.";
    videoError.hidden = false;
  });
  video.src = "/api/preview-video?" + new URLSearchParams({id: issue, revision});
  card.append(video, videoError, feedback, actions, status);
  return card;
}

function syncChatPreviews() {
  const ready = new Map();
  for (const box of messages.querySelectorAll?.(".message-preview") || []) {
    const {issue, revision} = box.dataset;
    const active = tasks.some((task) => task.issue === issue && task.phase === "preview"
      && task.preview_revision === revision);
    if (active && !box.firstChild) box.append(previewCard(issue, revision));
    else if (!active && box.firstChild) box.replaceChildren();
    if (active) ready.set(issue, box);
  }
  renderAdhocPreviews(ready);
}

function renderAdhocPreviews(ready) {
  if (!adhocPreviewsEl) return;
  const previews = tasks.filter((task) => selectedRepo && task.repo === selectedRepo && task.preview
    && /^ADHOC-\d+$/.test(task.issue) && (task.phase === "parked" || ready.has(task.issue)));
  const key = JSON.stringify(previews.map(({issue, phase, preview_revision, title}) => [issue, phase, preview_revision, title]));
  if (key === renderedAdhocPreviewsKey) return;
  renderedAdhocPreviewsKey = key;
  adhocPreviewsEl.hidden = !previews.length;
  adhocPreviewsEl.replaceChildren(...previews.map(({issue, phase, preview_revision: revision, title}) => {
    const row = element("div", "", "adhoc-preview");
    const label = `${issue} · ${title}`;
    row.append(element("span", label));
    if (phase === "preview") {
      const open = element("button", "Open preview");
      open.type = "button";
      open.addEventListener("click", () => {
        const card = ready.get(issue);
        const session = card.closest(".session-collapse");
        if (session) session.open = true;
        card.focus({preventScroll: true});
        chatLog.scrollTop += card.getBoundingClientRect().top - chatLog.getBoundingClientRect().top - 12;
      });
      row.append(open);
    } else {
      const discard = element("button", "Discard preview", "button-danger");
      discard.type = "button";
      const status = element("p", "", "muted walkthrough-status");
      status.setAttribute("role", "status");
      discard.addEventListener("click", async () => {
        if (!confirmPreviewDiscard(issue)) return;
        discard.disabled = true;
        try {
          await postPreviewAction(issue, revision, "discard");
          wakePoll();
        } catch (error) {
          status.textContent = error.message;
          discard.disabled = false;
        }
      });
      row.append(discard, status);
    }
    return row;
  }));
}

async function proposePlan(issue, button) {
  if (pendingPlans.has(issue.identifier)) return;
  pendingPlans.add(issue.identifier);
  button.disabled = true;
  const project = issue.projectId || selected;
  if (!selected && project && projectRepos.has(project)) selectProject(project);
  try {
    await submit("Propose a plan for " + issue.identifier + ".", [], project);
  } finally {
    pendingPlans.delete(issue.identifier);
    button.disabled = false;
    const current = byId("issue-propose-" + issue.identifier);
    if (current) current.disabled = false;
  }
}

const issueGroupTypes = {
  Unsure: "backlog", Backlog: "backlog", Todo: "unstarted", "In Progress": "started",
  Done: "completed", Canceled: "canceled", Duplicate: "duplicate",
};

function startIssueDrag(event, issue, row) {
  row.dataset.issueDragging = "true";
  const placeholder = element("div", "", "issue-drop-placeholder");
  placeholder.setAttribute("aria-hidden", "true");
  issueDrag = {issue, row, placeholder, target: null};
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", issue.identifier);
  }
}

function shiftIssueCards(list, update) {
  if (prefersReducedMotion()) {
    update();
    return;
  }
  const cards = [...list.children].filter((node) => node.dataset.issueCard);
  const positions = cards.map((card) => card.getBoundingClientRect().top);
  for (const card of cards) cancelElementMotion(card, ["transform"]);
  update();
  cards.forEach((card, index) => {
    const offset = positions[index] - card.getBoundingClientRect().top;
    if (offset) springAnimate(card, [{transform: `translateY(${offset}px)`}, {transform: "none"}],
      {duration: 180, easing: "cubic-bezier(.2,.8,.2,1)"}, null, ["transform"]);
  });
}

function clearIssueDropTarget() {
  const target = issueDrag?.target;
  if (!target) return;
  issueDrag.target = null;
  delete target.group.dataset.issueDropTarget;
  shiftIssueCards(target.list, () => issueDrag.placeholder.remove());
  target.group.open = target.wasOpen;
}

function endIssueDrag() {
  if (!issueDrag) return;
  clearIssueDropTarget();
  delete issueDrag.row.dataset.issueDragging;
  issueDrag = null;
  if (panesNeedRender) renderPanes();
}

function previewIssueDrop(group, list, rows, state) {
  if (issueDrag.target?.group === group) return;
  clearIssueDropTarget();
  issueDrag.target = {group, list, wasOpen: group.open};
  group.open = true;
  group.dataset.issueDropTarget = "true";
  const now = new Date().toISOString();
  const dropped = {...issueDrag.issue, state, completedAt: now, canceledAt: now};
  const compare = issueGroupOrder(state.name);
  const index = rows.findIndex((issue) => compare(dropped, issue) < 0);
  const anchor = rows.length ? list.children[index < 0 ? rows.length : index] : list.firstElementChild;
  shiftIssueCards(list, () => list.insertBefore(issueDrag.placeholder, anchor || null));
}

async function moveIssue(issue, state, targetGroup) {
  const identifier = issue.identifier;
  issueMoveErrors.delete(identifier);
  if (!issueDragAllowed(identifier)) {
    issueMoveErrors.set(identifier, `Cannot move ${identifier} while a worker is active.`);
    renderPanes();
    return;
  }
  const wasCollapsed = collapsedGroups.delete(targetGroup);
  const previousMove = issueMoves.get(identifier);
  const at = new Date().toISOString();
  const move = {pending: true, fields: {state, updatedAt: at,
    ...(state.name === "Done" && {completedAt: at}),
    ...(["Canceled", "Duplicate"].includes(state.name) && {canceledAt: at}),
    ...(issue.stage && {stage: {name: state.name, startedAt: at}}),
  }};
  issueMoves.set(identifier, move);
  renderPanes();
  settleIssueMove(identifier);
  try {
    const result = await api("/api/issue-status", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      signal: AbortSignal.timeout(55000),
      body: JSON.stringify({issue: identifier, state: state.name}),
    });
    move.pending = false;
    move.fields.state = result.state;
    move.fields.updatedAt = result.updatedAt || at;
  } catch (error) {
    issueMoves.delete(identifier);
    const current = issueCache.get("")?.find((row) => row.identifier === identifier);
    if (previousMove && !issueMoveConfirmed(current, previousMove)) {
      issueMoves.set(identifier, previousMove);
    }
    issueMoveErrors.set(identifier, `Could not move ${identifier}. ${error.message}`);
    if (wasCollapsed) collapsedGroups.add(targetGroup);
  }
  renderPanes();
  wakePoll();
}

function settleIssueMove(identifier) {
  const card = byId("issue-open-" + identifier)?.closest?.(".issue");
  if (!card) return;
  springAnimate(card, [
    {transform: "translateY(-8px)"},
    {transform: "translateY(2px)", offset: .65},
    {transform: "none"},
  ], {duration: 260}, null, ["transform"]);
}

function issueMoveConfirmed(issue, move) {
  return !issue || issue.updatedAt >= move.fields.updatedAt || issue.state.name === move.fields.state.name;
}

function renderIssueGroup(name, rows, today) {
  const group = element("details", "", "issue-group");
  group.dataset.group = JSON.stringify([selected, name]);
  group.open = !collapsedGroups.has(group.dataset.group);
  const summary = element("summary");
  summary.id = "status-summary-" + encodeURIComponent(name);
  const heading = element("span", "", "issue-group-heading");
  if (rows.length) heading.append(stateIcon(rows[0].state));
  heading.append(element("span", name, "issue-group-name"),
                 element("span", String(rows.length), "issue-count"));
  summary.append(heading);
  const list = element("div", "", "issue-group-list");
  if (rows.length) list.append(...rows.map((issue) => renderIssue(issue, today)));
  else list.append(element("p", "No " + name + " issues.", "muted"));
  const state = {name, type: issueGroupTypes[name], color: rows[0]?.state.color || ""};
  group.addEventListener("dragover", (event) => {
    if (!issueDrag || issueDrag.issue.state.name === name) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    previewIssueDrop(group, list, rows, state);
  });
  group.addEventListener("dragleave", (event) => {
    if (issueDrag?.target?.group === group && !group.contains(event.relatedTarget)
        && !group.contains(document.elementFromPoint(event.clientX, event.clientY))) clearIssueDropTarget();
  });
  group.addEventListener("drop", (event) => {
    if (issueDrag?.target?.group !== group) return;
    event.preventDefault();
    const issue = issueDrag.issue;
    endIssueDrag();
    moveIssue(issue, state, group.dataset.group);
  });
  group.append(summary, list);
  bindBouncyDetails(group, (opening) => {
    if (opening) collapsedGroups.delete(group.dataset.group);
    else collapsedGroups.add(group.dataset.group);
    saveIssueDisclosures();
  });
  return group;
}

function capturePaneScroll(project = selected) {
  if (!backlogCollapsed) backlogScroll.set(project, backlog.scrollTop);
  if (!queueCollapsed) statusScroll.set(project, statusIssues.scrollTop);
}

function restorePaneScroll(project = selected) {
  if (!backlogCollapsed) backlog.scrollTop = backlogScroll.get(project) || 0;
  if (!queueCollapsed) statusIssues.scrollTop = statusScroll.get(project) || 0;
}

function applyPaneState() {
  main.toggleAttribute("data-backlog-collapsed", backlogCollapsed);
  main.toggleAttribute("data-queue-collapsed", queueCollapsed);
  backlog.hidden = backlogCollapsed;
  statusIssues.hidden = queueCollapsed;
  for (const [button, collapsed, label] of [
    [backlogToggle, backlogCollapsed, "Backlog"],
    [queueToggle, queueCollapsed, "Queue"],
  ]) {
    button.setAttribute("aria-expanded", String(!collapsed));
    button.title = (collapsed ? "Expand " : "Collapse ") + label + " panel";
    button.setAttribute("aria-label", button.title);
  }
}

function setPaneCollapsed(kind, collapsed) {
  if (kind === "backlog") {
    if (collapsed && !backlogCollapsed) backlogScroll.set(selected, backlog.scrollTop);
    const changed = backlogCollapsed !== collapsed;
    backlogCollapsed = collapsed;
    applyPaneState();
    if (!collapsed) backlog.scrollTop = backlogScroll.get(selected) || 0;
    if (changed) {
      springAnimate(backlogToggle, [
        {transform: "scale(1)"},
        {transform: "scale(1.08)", offset: 0.45},
        {transform: "none"},
      ], {duration: 240}, null, ["transform"]);
      if (!collapsed) springEnter(backlog, {distance: 6, duration: 260});
    }
    return;
  }
  if (collapsed && !queueCollapsed) statusScroll.set(selected, statusIssues.scrollTop);
  const changed = queueCollapsed !== collapsed;
  queueCollapsed = collapsed;
  applyPaneState();
  if (!collapsed) statusIssues.scrollTop = statusScroll.get(selected) || 0;
  if (changed) {
    springAnimate(queueToggle, [
      {transform: "scale(1)"},
      {transform: "scale(1.08)", offset: 0.45},
      {transform: "none"},
    ], {duration: 240}, null, ["transform"]);
    if (!collapsed) springEnter(statusIssues, {distance: 6, duration: 260});
  }
}

function renderPanes() {
  if (issueDrag) {
    panesNeedRender = true;
    return;
  }
  panesNeedRender = false;
  for (const plan of document.querySelectorAll("details[data-issue]")) {
    if (plan.open && plan.dataset?.closing !== "true") expandedPlans.add(plan.dataset.issue);
    else expandedPlans.delete(plan.dataset.issue);
  }
  const focused = [backlogPane, statusPane].some((pane) => pane.contains(document.activeElement))
    ? document.activeElement.id : "";
  const rows = (issueCache.get(selected) || []).map((issue) => {
    const move = issueMoves.get(issue.identifier);
    return move ? {...issue, ...move.fields} : issue;
  });
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const {backlogGroups, groups} = partitionIssues(rows);
  backlog.replaceChildren(...backlogGroups.map((group) => renderIssueGroup(group.name, group.issues, today)));
  statusIssues.replaceChildren(...groups.map((group) => renderIssueGroup(group.name, group.issues, today)));
  if (focused) byId(focused)?.focus({preventScroll: true});
}

function chipAttentionState(project, tab) {
  const repo = tab?.dataset?.repo || project?.repo || "";
  const work = workByRepo[repo];
  const detail = repoWorkDetail[repo] || {};
  const paused = tab?.dataset?.paused === "true"
    || (typeof isPausedProject === "function" && isPausedProject(project));
  if (work === "working" || detail.worker || detail.coordinator) {
    const kind = detail.worker && detail.coordinator ? "both"
      : detail.coordinator && !detail.worker ? "coordinator" : "worker";
    return {status: "working", workKind: kind, errored: false};
  }
  if (work === "stopped" || detail.stopped) {
    return {status: "stopped", workKind: "", errored: true};
  }
  if (paused) {
    return {status: "stopped", workKind: "", errored: false};
  }
  if (work === "waiting" || detail.waiting) {
    return {status: "waiting", workKind: "", errored: false};
  }
  return {status: "idle", workKind: "", errored: false};
}

function renderProjectIndicators() {
  let pausedHasUnread = false;
  unseenAttentionRepos.clear();
  for (const tab of projectTabs()) {
    const repo = tab.dataset.repo || "";
    const project = projectCache.get(tab.dataset.project);
    let needsAttention = false;
    if (project) {
      const info = chipAttentionState(project, tab);
      const {status, workKind, errored} = info;
      const events = [...(repoAttention[repo] || [])];
      if (status === "waiting" || errored) events.push(`status:${status}`);
      const seen = acknowledgedChipAttention.get(project.id);
      const observed = events.filter((token) => project.id === selected || seen?.has(token)
        || initialCoordinatorAttention?.has(token));
      if (observed.length) acknowledgedChipAttention.set(project.id, new Set(observed));
      else acknowledgedChipAttention.delete(project.id);
      needsAttention = observed.length < events.length;
      if (needsAttention && repo) unseenAttentionRepos.add(repo);
      if (needsAttention) tab.dataset.attention = errored ? "error" : "waiting";
      else delete tab.dataset.attention;
      tab.toggleAttribute("data-worker-outline", workKind === "worker" || workKind === "both");
      const indicator = tab.querySelector(".project-status");
      if (indicator.dataset.status !== status || (indicator.dataset.workKind || "") !== workKind) {
        indicator.dataset.status = status;
        if (workKind) indicator.dataset.workKind = workKind;
        else delete indicator.dataset.workKind;
        indicator.textContent = status === "idle" ? "Zzz" : "";
        if (status === "stopped") indicator.append(icon("octagon-alert"));
        const description = status === "working"
          ? (workKind === "both" ? "Coordinator & worker working"
            : workKind === "coordinator" ? "Coordinator working" : "Worker working")
          : ({waiting: "Waiting for attention", idle: "Idle", stopped: "Work stopped"}[status]);
        tab.title = [...new Set([project.name, project.status?.name, description].filter(Boolean))].join(" · ");
      }
    }
    const unread = Boolean(repo && repo !== selectedRepo && unreadRepos.has(repo));
    tab.toggleAttribute("data-unread", unread);
    tab.setAttribute("aria-label", tab.title + (needsAttention ? " (needs attention)" : unread ? " (unread activity)" : ""));
    if ((unread || needsAttention) && tab.dataset.paused === "true") pausedHasUnread = true;
  }
  const toggle = byId("paused-projects-toggle");
  if (toggle) toggle.toggleAttribute("data-unread", !projectGroupsOpen.paused && pausedHasUnread);
}

function repoForProject(project = selected) {
  return projectRepos.has(project) ? (projectRepos.get(project) || "") : (selectedRepo || "");
}

function armedSetFor(repo) {
  let set = armedButtons.get(repo);
  if (!set) {
    set = new Set();
    armedButtons.set(repo, set);
  }
  return set;
}

function armedButtonsFor(repo) {
  const set = armedButtons.get(repo);
  if (!set?.size) return [];
  return repoButtons.filter((btn) => btn.repo === repo && btn.mode === "attach" && set.has(btn.label));
}

function renderRepoButtons(buttons = repoButtons, activeRepo = selectedRepo || "") {
  repoButtons = Array.isArray(buttons) ? buttons : [];
  const bar = byId("repo-buttons");
  if (!bar) return;
  const visible = repoButtons.filter((btn) => btn.repo === activeRepo);
  bar.hidden = !visible.length;
  if (!visible.length) {
    bar.replaceChildren();
    return;
  }
  const armed = armedButtons.get(activeRepo);
  bar.replaceChildren(...visible.map((btn) => {
    const button = element("button", btn.label, "repo-prompt-button");
    button.type = "button";
    button.dataset.mode = btn.mode;
    button.title = (btn.mode === "attach" ? "Attach to next message: " : "Send: ") + btn.prompt;
    if (btn.mode === "attach") {
      button.setAttribute("aria-pressed", String(Boolean(armed?.has(btn.label))));
    }
    button.addEventListener("click", () => handleRepoButtonClick(btn, activeRepo));
    return button;
  }));
}

async function handleRepoButtonClick(btn, activeRepo) {
  if (btn.mode === "attach") {
    const set = armedSetFor(activeRepo);
    if (set.has(btn.label)) set.delete(btn.label);
    else set.add(btn.label);
    renderRepoButtons(repoButtons, activeRepo);
    messageField.focus({preventScroll: true});
    return;
  }
  if (sending) return;
  sending = true;
  setComposerError("");
  setSendStatus("Sending…");
  try {
    await submit(btn.prompt, [], selected);
  } finally {
    setSendStatus("");
    sending = false;
  }
}

function loadMermaid() {
  if (globalThis.mermaid) return Promise.resolve(globalThis.mermaid);
  if (mermaidLoader) return mermaidLoader;
  mermaidLoader = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "/mermaid.min.js";
    script.addEventListener("load", () => {
      if (globalThis.mermaid) resolve(globalThis.mermaid);
      else reject(new Error("Mermaid bundle did not initialize."));
    });
    script.addEventListener("error", () => {
      mermaidLoader = null;
      reject(new Error("Could not load Mermaid renderer (/mermaid.min.js)."));
    });
    document.head.append(script);
  });
  return mermaidLoader;
}

function clearDiagramPanel(hide = true) {
  if (diagramBlobUrl) {
    URL?.revokeObjectURL?.(diagramBlobUrl);
    diagramBlobUrl = "";
  }
  byId("diagram-canvas")?.replaceChildren();
  const err = byId("diagram-error");
  if (err) {
    err.textContent = "";
    err.hidden = true;
  }
  if (hide) {
    const panel = byId("diagram-panel");
    if (panel) panel.hidden = true;
    currentDiagram = null;
  }
  diagramKey = "";
}

async function renderDiagramPanel(diagram, activeRepo = selectedRepo || "") {
  const panel = byId("diagram-panel");
  if (!panel) return;
  if (!diagram || dismissedDiagrams.get(activeRepo) === diagram.updated) {
    clearDiagramPanel(true);
    return;
  }
  currentDiagram = {repo: activeRepo, updated: diagram.updated};
  const key = JSON.stringify([activeRepo, diagram.updated, diagram.title, diagram.source]);
  panel.hidden = false;
  byId("diagram-title").textContent = diagram.title || "Diagram";
  byId("diagram-source").textContent = diagram.source || "";
  if (key === diagramKey) return;
  diagramKey = key;
  const req = ++diagramRequest;
  const err = byId("diagram-error");
  err.textContent = "";
  err.hidden = true;
  try {
    const renderer = await loadMermaid();
    if (req !== diagramRequest || currentDiagram?.updated !== diagram.updated) return;
    const dark = globalThis.matchMedia?.("(prefers-color-scheme: dark)")?.matches;
    renderer.initialize({
      startOnLoad: false,
      securityLevel: "strict",
      htmlLabels: false,
      theme: dark ? "dark" : "default",
    });
    const rendered = await renderer.render("symphony-diagram-" + (++diagramSeq), diagram.source);
    if (req !== diagramRequest || currentDiagram?.updated !== diagram.updated) return;
    const svg = rendered?.svg;
    if (typeof svg !== "string" || !svg.trim()) {
      throw new Error("Mermaid returned empty SVG output.");
    }
    const blobUrl = URL.createObjectURL(new Blob([svg], {type: "image/svg+xml"}));
    if (diagramBlobUrl) URL?.revokeObjectURL?.(diagramBlobUrl);
    diagramBlobUrl = blobUrl;
    const image = element("img", "", "diagram-svg");
    image.src = blobUrl;
    image.alt = diagram.title || "Mermaid diagram";
    byId("diagram-canvas").replaceChildren(image);
  } catch (error) {
    if (req !== diagramRequest) return;
    if (diagramBlobUrl) {
      URL?.revokeObjectURL?.(diagramBlobUrl);
      diagramBlobUrl = "";
    }
    byId("diagram-canvas").replaceChildren();
    err.textContent = "Mermaid render error: " + (error?.message || "Invalid diagram syntax.");
    err.hidden = false;
  }
}

function updateRepoActivity(activity, activeRepo) {
  if (!activity || typeof activity !== "object") {
    renderProjectIndicators();
    return;
  }
  if (!repoActivityInitialized) {
    repoActivityInitialized = true;
    for (const [repo, id] of Object.entries(activity)) {
      seenRepoMessage.set(repo, Number(id) || 0);
    }
    unreadRepos.delete(activeRepo);
    renderProjectIndicators();
    return;
  }
  for (const [repo, raw] of Object.entries(activity)) {
    const id = Number(raw) || 0;
    const previous = seenRepoMessage.get(repo) || 0;
    if (id > previous) {
      seenRepoMessage.set(repo, id);
      if (repo !== activeRepo) unreadRepos.add(repo);
    }
  }
  unreadRepos.delete(activeRepo);
  renderProjectIndicators();
}

function resetChatView(repo) {
  if (chatFrame !== null) {
    if (typeof cancelAnimationFrame === "function") cancelAnimationFrame(chatFrame);
    else clearTimeout(chatFrame);
    chatFrame = null;
  }
  lastMessage = 0;
  latestSummaryMessage = 0;
  pendingMessages = [];
  pendingMessageIds.clear();
  shownMessageIds.clear();
  pendingStream = null;
  stream = "";
  renderedStream = "";
  streamActivity = [];
  renderedActivityKey = "";
  queuedMessages = [];
  renderedQueuedKey = "";
  editingQueuedId = null;
  editingQueuedText = "";
  editingQueuedSaving = false;
  editingQueuedError = "";
  compacting = "";
  clearDiagramPanel(false);
  messages.replaceChildren();
  renderKubectlApprovals([]);
  renderAdhocPreviews(new Map());
  queuedMessagesEl?.replaceChildren?.();
  if (pendingPlanActionsEl) {
    pendingPlanActionsEl.replaceChildren?.();
    pendingPlanActionsEl.hidden = true;
  }
  pendingPlanKey = "";
  updateStream("", "", []);
  byId("welcome").hidden = false;
  following = !chatScroll.has(repo);
  pendingChatScrollRepo = repo;
}

const kubectlApprovals = byId("kubectl-approvals");
let renderedKubectlKey = "";

function renderKubectlApprovals(cards) {
  if (!kubectlApprovals) return;
  const key = JSON.stringify(cards);
  if (key === renderedKubectlKey) return;
  renderedKubectlKey = key;
  const openManifests = new Set(
    [...kubectlApprovals.querySelectorAll("details[open]")].map((details) => details.dataset.id)
  );
  const labels = {
    pending: "Approval required", running: "Running", rejected: "Rejected", expired: "Approval expired",
    interrupted: "Interrupted", completed: "Completed", failed: "Failed",
  };
  const nodes = [];
  for (const item of cards) {
    const card = element("article", "", "kubectl-card");
    const status = element("p", labels[item.status], "kubectl-status");
    status.dataset.status = item.status;
    const command = element("pre", item.command, "kubectl-command");
    card.append(status, command);
    if (item.reason) card.append(element("p", item.reason, "kubectl-reason"));
    if (item.manifest) {
      const details = element("details");
      details.dataset.id = item.id;
      details.open = openManifests.has(item.id);
      details.append(element("summary", "Manifest"), element("pre", item.manifest));
      bindBouncyDetails(details);
      card.append(details);
    }
    if (item.status === "pending") {
      const actions = element("div", "", "editor-actions");
      const reject = element("button", "Reject", "plan-secondary-button");
      const approve = element("button", "Approve", "plan-accept-button");
      reject.type = approve.type = "button";
      const feedback = element("p", "", "config-feedback");
      feedback.setAttribute("role", "alert");
      feedback.hidden = true;
      const decide = async (decision) => {
        reject.disabled = approve.disabled = true;
        feedback.hidden = true;
        try {
          await api("/api/kubectl-approval", {
            method: "POST",
            headers: {"Content-Type": "application/json", "X-Symphony": "1"},
            body: JSON.stringify({id: item.id, decision}),
            signal: AbortSignal.timeout(10000),
          });
        } catch (error) {
          feedback.hidden = false;
          feedback.dataset.error = "true";
          feedback.textContent = error.message;
          reject.disabled = approve.disabled = false;
        } finally {
          wakePoll();
        }
      };
      reject.addEventListener("click", () => decide("reject"));
      approve.addEventListener("click", () => decide("approve"));
      actions.append(reject, approve);
      card.append(actions, feedback);
    }
    if (item.error) card.append(element("p", item.error, "kubectl-reason"));
    if (Number.isInteger(item.exitCode)) {
      card.append(element("p", "Exit code " + item.exitCode, "muted"));
      if (item.stdout) card.append(element("pre", item.stdout));
      if (item.stderr) card.append(element("pre", item.stderr));
    }
    nodes.push(card);
  }
  kubectlApprovals.replaceChildren(...nodes);
  kubectlApprovals.hidden = nodes.length === 0;
  if (following && nodes.length) chatLog.scrollTop = chatLog.scrollHeight;
}

function syncProjectTabSelection() {
  for (const tab of projectTabs()) {
    const active = tab.dataset.project === selected;
    tab.setAttribute("aria-selected", active);
    tab.tabIndex = active ? 0 : -1;
    if (active) {
      backlog.setAttribute("aria-labelledby", tab.id);
      statusIssues.setAttribute("aria-labelledby", tab.id);
    }
  }
}

function buildAllRepositoriesTab() {
  const tab = element("button", "", "project-chip");
  const label = element("span", "", "project-label");
  label.append(icon("layers"), element("span", "All repositories", "project-name"));
  tab.append(label);
  tab.id = "project-tab-all";
  tab.type = "button";
  tab.setAttribute("role", "tab");
  tab.setAttribute("aria-controls", "backlog status-issues");
  tab.dataset.project = "";
  tab.dataset.repo = "";
  tab.title = "All repositories";
  tab.setAttribute("aria-label", "All repositories");
  tab.addEventListener("click", () => selectProject("", {focusComposer: true}));
  return tab;
}

function projectChipGroup(tab) {
  return visibleProjectTabs().filter((chip) => chip.dataset.chipGroup === tab.dataset.chipGroup);
}

function orderWithChipAt(tabs, source, index) {
  const order = tabs.filter((tab) => tab !== source);
  order.splice(index, 0, source);
  return order;
}

function saveChipOrder(tabs, source, index) {
  const order = orderWithChipAt(tabs, source, index);
  saveProjectOrder(projectTabs().filter((tab) => tab.dataset.project)
    .map((tab) => (tabs.includes(tab) ? order.shift() : tab).dataset.project));
  renderProjectChips();
  syncProjectTabSelection();
  renderProjectIndicators();
}

let dragCanceledByEscape = false;
let suppressProjectClickTimer = 0;

function previewChipOrder(drag, index) {
  if (drag.index === index) return;
  drag.index = index;
  const animate = !prefersReducedMotion();
  const before = animate ? drag.tabs.map((tab) => tab.getBoundingClientRect()) : [];
  for (const tab of drag.tabs) {
    if (tab !== drag.source) cancelElementMotion(tab, ["transform"]);
  }
  orderWithChipAt(drag.tabs, drag.source, index).forEach((tab, i) => { tab.style.order = i + 1; });
  const prevTransform = drag.source.style.transform;
  drag.source.style.transform = "";
  drag.layoutRects = drag.tabs.map((tab) => tab.getBoundingClientRect());
  drag.source.style.transform = prevTransform;
  if (!animate) return;
  const after = drag.layoutRects;
  drag.tabs.forEach((tab, i) => {
    if (tab === drag.source) return;
    const x = before[i].left - after[i].left;
    const y = before[i].top - after[i].top;
    if (x || y) {
      springAnimate(tab, [
        {transform: `translate(${x}px, ${y}px)`},
        {transform: `translate(${-x * 0.08}px, ${-y * 0.08}px)`, offset: 0.68},
        {transform: "none"},
      ], {duration: 240}, null, ["transform"]);
    }
  });
}

function beginProjectPointerDrag(event, source) {
  if (event.isPrimary === false) return;
  if (event.pointerType === "mouse" && event.button !== 0) return;
  if (event.button && event.button !== 0) return;
  endProjectDrag(false);
  const tabs = projectChipGroup(source);
  if (tabs.length < 2) return;
  const originalIndex = tabs.indexOf(source);
  if (originalIndex < 0) return;
  try { source.setPointerCapture?.(event.pointerId); } catch {}
  projectDrag = {
    source,
    tabs,
    originalIndex,
    index: originalIndex,
    pointerId: event.pointerId ?? 0,
    downX: event.clientX,
    downY: event.clientY,
    started: false,
    singleRow: true,
    sourceWidth: 0,
    sourceHeight: 0,
    initialLeft: 0,
    initialTop: 0,
    groupMinLeft: 0,
    groupMaxRight: 0,
    groupMinTop: 0,
    groupMaxBottom: 0,
    layoutRects: null,
  };
}

function activateProjectPointerDrag(drag) {
  drag.started = true;
  dragCanceledByEscape = false;
  clearTimeout(suppressProjectClickTimer);
  suppressProjectClick = true;
  for (const tab of drag.tabs) cancelElementMotion(tab, ["transform"]);
  const rects = drag.tabs.map((tab) => tab.getBoundingClientRect());
  const sourceRect = rects[drag.originalIndex];
  drag.sourceWidth = sourceRect.width;
  drag.sourceHeight = sourceRect.height;
  drag.initialLeft = sourceRect.left;
  drag.initialTop = sourceRect.top;
  drag.groupMinLeft = Math.min(...rects.map((r) => r.left));
  drag.groupMaxRight = Math.max(...rects.map((r) => r.right));
  drag.groupMinTop = Math.min(...rects.map((r) => r.top));
  drag.groupMaxBottom = Math.max(...rects.map((r) => r.bottom));
  drag.singleRow = (drag.groupMaxBottom - drag.groupMinTop) <= (sourceRect.height + 6);
  drag.layoutRects = rects;
  drag.tabs.forEach((tab, i) => { tab.style.order = i + 1; });
  repos.dataset.dragGroup = drag.source.dataset.chipGroup;
  drag.source.dataset.dragging = "true";
}

function moveProjectPointerDrag(event) {
  const drag = projectDrag;
  if (!drag || (event.pointerId ?? 0) !== drag.pointerId) return;
  if (!drag.started) {
    if (Math.hypot(event.clientX - drag.downX, event.clientY - drag.downY) < 5) return;
    activateProjectPointerDrag(drag);
  }
  const rawLeft = drag.initialLeft + (event.clientX - drag.downX);
  const clampedLeft = Math.max(drag.groupMinLeft, Math.min(drag.groupMaxRight - drag.sourceWidth, rawLeft));
  const clampedRight = clampedLeft + drag.sourceWidth;
  let clampedTop = drag.initialTop;
  if (!drag.singleRow) {
    const rawTop = drag.initialTop + (event.clientY - drag.downY);
    clampedTop = Math.max(drag.groupMinTop, Math.min(drag.groupMaxBottom - drag.sourceHeight, rawTop));
  }
  for (let step = 0; step < drag.tabs.length; step++) {
    const ordered = orderWithChipAt(drag.tabs, drag.source, drag.index);
    let nextIndex = drag.index;
    if (drag.index < ordered.length - 1) {
      const rightTab = ordered[drag.index + 1];
      const nr = drag.layoutRects[drag.tabs.indexOf(rightTab)];
      const neighborMid = nr.left + nr.width / 2;
      const onLowerRow = !drag.singleRow && nr.top > clampedTop + drag.sourceHeight * 0.6;
      const sameRow = drag.singleRow || (nr.bottom >= clampedTop && nr.top <= clampedTop + drag.sourceHeight);
      if (onLowerRow ? (clampedTop + drag.sourceHeight / 2 > nr.top) : (sameRow && clampedRight > neighborMid)) {
        nextIndex = drag.index + 1;
      }
    }
    if (nextIndex === drag.index && drag.index > 0) {
      const leftTab = ordered[drag.index - 1];
      const lr = drag.layoutRects[drag.tabs.indexOf(leftTab)];
      const neighborMid = lr.left + lr.width / 2;
      const onUpperRow = !drag.singleRow && lr.bottom < clampedTop + drag.sourceHeight * 0.4;
      const sameRow = drag.singleRow || (lr.bottom >= clampedTop && lr.top <= clampedTop + drag.sourceHeight);
      if (onUpperRow ? (clampedTop + drag.sourceHeight / 2 < lr.bottom) : (sameRow && clampedLeft < neighborMid)) {
        nextIndex = drag.index - 1;
      }
    }
    if (nextIndex === drag.index) break;
    previewChipOrder(drag, nextIndex);
  }
  const slotRect = drag.layoutRects[drag.originalIndex];
  const tx = clampedLeft - slotRect.left;
  const ty = drag.singleRow ? 0 : (clampedTop - slotRect.top);
  drag.source.style.transform = ty ? `translate(${tx}px, ${ty}px)` : `translateX(${tx}px)`;
}

function endProjectDrag(commit = false, {fromEscape = false} = {}) {
  const drag = projectDrag;
  if (!drag) return;
  projectDrag = null;
  try {
    if (drag.source.hasPointerCapture?.(drag.pointerId)) {
      drag.source.releasePointerCapture(drag.pointerId);
    }
  } catch {}
  if (!drag.started) return;
  const fromRect = drag.source.getBoundingClientRect();
  const projectId = drag.source.dataset.project;
  delete repos.dataset.dragGroup;
  delete drag.source.dataset.dragging;
  drag.source.style.transform = "";
  clearTimeout(suppressProjectClickTimer);
  if (fromEscape) {
    dragCanceledByEscape = true;
    suppressProjectClick = true;
    suppressProjectClickTimer = setTimeout(() => {
      dragCanceledByEscape = false;
      if (!projectDrag) suppressProjectClick = false;
    }, 1000);
  } else {
    suppressProjectClickTimer = setTimeout(() => {
      if (!projectDrag && !dragCanceledByEscape) suppressProjectClick = false;
    }, 0);
  }
  if (commit && drag.index !== drag.originalIndex) {
    saveChipOrder(drag.tabs, drag.source, drag.index);
    const settled = projectTabs().find((tab) => tab.dataset.project === projectId);
    if (settled) {
      const toRect = settled.getBoundingClientRect();
      const dx = fromRect.left - toRect.left;
      const dy = fromRect.top - toRect.top;
      springAnimate(settled, [
        {transform: `translate(${dx}px, ${dy}px)`},
        {transform: "scale(1.05)", offset: 0.62},
        {transform: "scale(0.985)", offset: 0.84},
        {transform: "none"},
      ], {duration: 280}, null, ["transform"]);
    }
  } else {
    previewChipOrder(drag, drag.originalIndex);
    for (const tab of drag.tabs) tab.style.order = "";
    const toRect = drag.source.getBoundingClientRect();
    const dx = fromRect.left - toRect.left;
    const dy = fromRect.top - toRect.top;
    if (dx || dy) {
      springAnimate(drag.source, [
        {transform: `translate(${dx}px, ${dy}px)`},
        {transform: "scale(1.03)", offset: 0.65},
        {transform: "none"},
      ], {duration: 260}, null, ["transform"]);
    }
  }
}

function buildProjectTab(project, index, group) {
  const tab = element("button", "", "project-chip");
  const label = projectLabel(project);
  const indicator = element("span", "", "project-status");
  indicator.setAttribute("aria-hidden", "true");
  label.append(indicator);
  tab.append(label);
  tab.id = "project-tab-" + index;
  tab.type = "button";
  tab.setAttribute("role", "tab");
  tab.setAttribute("aria-controls", "backlog status-issues");
  tab.setAttribute("aria-keyshortcuts", "Shift+ArrowLeft Shift+ArrowRight");
  tab.dataset.project = project.id;
  tab.dataset.repo = project.repo || "";
  tab.dataset.chipGroup = group;
  if (group === "paused") tab.dataset.paused = "true";
  tab.addEventListener("click", () => {
    if (suppressProjectClick) return;
    selectProject(project.id, {focusComposer: true});
  });
  tab.addEventListener("pointerdown", (event) => beginProjectPointerDrag(event, tab));
  return tab;
}

function orderedProjects() {
  const ordered = typeof orderProjects === "function"
    ? orderProjects(currentProjects, loadProjectOrder())
    : {active: currentProjects, paused: []};
  const active = [];
  const sleeping = [];
  for (const project of ordered.active) {
    const group = chipAttentionState(project).status === "idle" && !unreadRepos.has(project.repo)
      && !unseenAttentionRepos.has(project.repo)
      ? sleeping : active;
    group.push(project);
  }
  return {active, sleeping, paused: ordered.paused};
}

function projectChipOrderKey(ordered) {
  return JSON.stringify([
    ordered.active.map((project) => project.id),
    ordered.sleeping.map((project) => project.id),
    ordered.paused.map((project) => project.id),
  ]);
}

function syncProjectChipOrder() {
  if (projectDrag || !currentProjects.length) return;
  if (typeof projectChipStatusBucket === "function" && typeof applyProjectStatusTriggers === "function") {
    const attention = {workByRepo, unreadRepos: new Set([...unreadRepos, ...unseenAttentionRepos])};
    const nextStatuses = new Map();
    for (const project of currentProjects) {
      nextStatuses.set(project.id, projectChipStatusBucket(project, attention));
    }
    if (projectStatusesInitialized) {
      const triggered = applyProjectStatusTriggers(
        currentProjects, loadProjectOrder(), lastProjectStatuses, nextStatuses,
      );
      if (triggered.changed) saveProjectOrder(triggered.order);
    } else {
      projectStatusesInitialized = true;
    }
    lastProjectStatuses.clear();
    for (const [id, status] of nextStatuses.entries()) lastProjectStatuses.set(id, status);
  }
  const ordered = orderedProjects();
  if (projectChipOrderKey(ordered) === renderedChipOrderKey) return;
  renderProjectChips();
  syncProjectTabSelection();
  renderProjectIndicators();
}

function syncProjectGroup(group, toggle = byId(`${group}-projects-toggle`), list = byId(`${group}-projects-list`), animate = false) {
  const label = toggle?.querySelector(".project-group-label");
  if (!label || !list) return;
  const open = projectGroupsOpen[group];
  const wasOpen = toggle.getAttribute?.("aria-expanded") === "true";
  const title = `${open ? "Hide" : "Show"} ${group} projects`;
  toggle.setAttribute("aria-expanded", String(open));
  toggle.setAttribute("aria-label", title);
  toggle.title = title;
  label.hidden = open;
  for (const tab of list.children) {
    tab.hidden = !open && !(group === "sleeping" && tab.dataset.project === selected);
  }
  list.hidden = Array.from(list.children).every((tab) => tab.hidden);
  if (!animate || open === wasOpen) return;
  springPop(toggle, {scale: 1.07, duration: 260});
  if (open && !list.hidden) {
    const visible = Array.from(list.children).filter((tab) => !tab.hidden);
    visible.forEach((tab, idx) => {
      springAnimate(tab, [
        {opacity: 0, transform: "translateX(-8px) scale(0.92)"},
        {opacity: 1, transform: "translateX(2px) scale(1.03)", offset: 0.6},
        {opacity: 1, transform: "none"},
      ], {duration: 260 + Math.min(idx, 5) * 20}, null, ["transform", "opacity"]);
    });
  } else if (!open) {
    springPop(label, {scale: 1.06, duration: 240});
  }
}

function renderProjectChips() {
  endProjectDrag();
  const focusedProject = repos.contains(document.activeElement)
    ? document.activeElement?.dataset?.project : null;
  const focusedToggle = document.activeElement?.matches?.(".project-group-toggle")
    ? document.activeElement.id : "";
  const ordered = orderedProjects();
  renderedChipOrderKey = projectChipOrderKey(ordered);
  const {active, sleeping, paused} = ordered;
  const nodes = [buildAllRepositoriesTab()];
  let index = 0;
  for (const project of active) nodes.push(buildProjectTab(project, index++, "active"));
  for (const [group, projects] of [["sleeping", sleeping], ["paused", paused]]) {
    if (!projects.length) continue;
    const section = element("div", "", "project-group-section");
    section.style.order = nodes.length;
    const toggle = element("button", "", "project-group-toggle");
    toggle.id = `${group}-projects-toggle`;
    toggle.type = "button";
    const list = element("div", "", "project-group-list");
    list.id = `${group}-projects-list`;
    toggle.setAttribute("aria-controls", list.id);
    const label = group === "paused" ? "Paused" : "Sleeping";
    toggle.append(element("span", `${label} ${projects.length}`, "project-group-label"), icon("chevron-left"));
    for (const project of projects) list.append(buildProjectTab(project, index++, group));
    syncProjectGroup(group, toggle, list);
    toggle.addEventListener("click", () => {
      projectGroupsOpen[group] = !projectGroupsOpen[group];
      syncProjectGroup(group, toggle, list, true);
      renderProjectIndicators();
    });
    section.append(toggle, list);
    nodes.push(section);
  }
  repos.replaceChildren(...nodes);
  if (focusedToggle) {
    (byId(focusedToggle) || repos.querySelector('[aria-selected="true"]') || nodes[0]).focus({preventScroll: true});
  } else if (focusedProject != null) {
    const tab = projectTabs().find((chip) => chip.dataset.project === focusedProject);
    (tab?.hidden ? byId(`${tab.dataset.chipGroup}-projects-toggle`) : tab)?.focus({preventScroll: true});
  }
}

function updateProjects(projects, redraw) {
  const previous = issueCache.get(selected);
  currentProjects = projects;
  projectCache = new Map(projects.map((project) => [project.id, project]));
  projectRepos = new Map([["", ""], ...projects.map((project) => [project.id, project.repo || ""])]);
  issueCache = new Map(projects.map((project) => [project.id, project.issues]));
  issueCache.set("", projects.flatMap((project) => project.issues));
  if (issueMoves.size) {
    const index = liveIssueIndex();
    for (const [identifier, move] of issueMoves) {
      if (!move.pending && issueMoveConfirmed(index.get(identifier), move)) {
        issueMoves.delete(identifier);
        redraw = true;
      }
    }
  }
  preloadIssueDetails(issueCache.get(""));
  const key = JSON.stringify(projects.map((project) => [
    project.id, project.repo, project.name, project.icon,
    project.status?.name || "", project.status?.type || "",
  ]));
  if (key === projectsKey) {
    if (redraw || JSON.stringify(previous) !== JSON.stringify(issueCache.get(selected))) renderPanes();
    return;
  }
  const initialHydration = !projectsHydrated;
  projectsHydrated = true;
  projectsKey = key;
  const focused = repos.contains(document.activeElement);
  renderProjectChips();
  selectProject(selectableProject(projects, selected), {animate: !initialHydration, focusComposer: false});
  if (focused) repos.querySelector('[aria-selected="true"]')?.focus({preventScroll: true});
}

function focusComposerOnProjectSwitch() {
  if (!messageField || messageField.disabled) return;
  if (spotlightDialog?.open && spotlightDialog.dataset?.closing === "true") {
    spotlightReturnFocus = messageField;
    return;
  }
  if (document.querySelector?.("dialog[open]")) return;
  messageField.focus?.({preventScroll: true});
}

function selectProject(project, {animate = true, focusComposer = false} = {}) {
  if (project !== selected && issueDrag) endIssueDrag();
  const prevSelected = selected;
  capturePaneScroll();
  if (project !== selected) resetComposerSummary();
  selected = project;
  if (currentProjects.length) saveSelectedProject(project);
  const hasRepo = projectRepos.has(project);
  const nextRepo = hasRepo ? projectRepos.get(project) : selectedRepo;
  const switchedRepo = hasRepo && selectedRepo !== null && nextRepo !== selectedRepo;
  if (switchedRepo) {
    storeRepoDraft(selectedRepo, messageField.value);
    chatScroll.set(selectedRepo, chatLog.scrollTop);
    selectedRepo = nextRepo;
    unreadRepos.delete(nextRepo);
    resetChatView(nextRepo);
    restoreRepoDraft(nextRepo);
    draftHydrated = true;
  } else if (hasRepo && selectedRepo === null) {
    selectedRepo = nextRepo;
    unreadRepos.delete(nextRepo);
    if (!draftHydrated && !messageField.value) restoreRepoDraft(nextRepo);
    draftHydrated = true;
  }
  const tab = projectTabs().find((chip) => chip.dataset.project === project);
  if (tab?.dataset.chipGroup === "paused") projectGroupsOpen.paused = true;
  syncProjectGroup("paused");
  syncProjectGroup("sleeping");
  syncProjectTabSelection();
  renderProjectIndicators();
  syncProjectChipOrder();
  renderRepoButtons(repoButtons, selectedRepo || "");
  renderRepoEnvButton();
  renderPanes();
  restorePaneScroll(project);
  if (animate && projectsHydrated && (project !== prevSelected || switchedRepo)) {
    const selectedTab = projectTabs().find((chip) => chip.dataset.project === project);
    if (selectedTab) springPop(selectedTab, {scale: 1.05, duration: 300});
    if (!backlogCollapsed) springEnter(backlog, {distance: 6, duration: 250});
    if (!queueCollapsed) springEnter(statusIssues, {distance: 6, duration: 250});
    if (switchedRepo) springEnter(chatLog, {distance: 6, duration: 260});
  }
  if (switchedRepo) wakePoll();
  if (focusComposer) focusComposerOnProjectSwitch();
}

function imageUrl(name) {
  return "/api/chat-image?name=" + encodeURIComponent(name);
}

const repoFileDialog = byId("repo-file-dialog");
const repoFileContent = byId("repo-file-content");
const repoFileOutline = byId("repo-file-outline");
const repoFileStatus = byId("repo-file-status");
const repoFileCopyPath = byId("repo-file-copy-path");
const repoFileCopyContent = byId("repo-file-copy-content");
let repoFilePopup = null;
let repoFileTrigger = null;
let openRepoFile = null;

function fetchRepoFile(link, signal) {
  const query = new URLSearchParams({repo: link.dataset.fileRepo, path: link.dataset.repoFile});
  return api(`/api/repo-file?${query}`, {signal: AbortSignal.any([signal, AbortSignal.timeout(10000)])});
}

function closeRepoFilePopup() {
  if (!repoFilePopup) return;
  const {node, request} = repoFilePopup;
  repoFilePopup = null;
  request.abort();
  node.remove();
}

async function previewRepoFile(link) {
  if (!link || repoFileDialog?.open || !globalThis.HTMLElement?.prototype.showPopover || repoFilePopup?.link === link) return;
  closeRepoFilePopup();
  const node = element("div", "", "plan-card-popup repo-file-popover");
  const snippet = element("pre", "Loading file…");
  node.setAttribute("popover", "manual");
  node.append(element("strong", link.dataset.repoFile), snippet);
  document.body.append(node);
  node.showPopover();
  positionPopover(link, node);
  const popup = {node, link, request: new AbortController()};
  repoFilePopup = popup;
  try {
    const file = await fetchRepoFile(link, popup.request.signal);
    if (repoFilePopup !== popup || !link.isConnected) {
      if (repoFilePopup === popup) closeRepoFilePopup();
      return;
    }
    const lines = file.text.split(/\r?\n/);
    const start = Math.max(0, Math.min(lines.length - 1, Number(link.dataset.lineStart || 1) - 1) - 2);
    snippet.textContent = lines.slice(start, start + 7).map((line, index) => `${start + index + 1}  ${line.slice(0, 200)}`).join("\n");
    positionPopover(link, node);
  } catch (error) {
    if (repoFilePopup === popup) snippet.textContent = error.message || "File unavailable.";
  }
}

function showRepoFileStatus(message) {
  repoFileStatus.textContent = message;
  repoFileStatus.hidden = !message;
}

function scrollRepoFileTo(id, center = false) {
  const row = byId(id);
  if (!row) return;
  const top = repoFileContent.scrollTop + row.getBoundingClientRect().top - repoFileContent.getBoundingClientRect().top;
  repoFileContent.scrollTo({top: top - (center ? repoFileContent.clientHeight / 2 : 0),
    behavior: center || prefersReducedMotion() ? "instant" : "smooth"});
}

async function showRepoFile(link) {
  closeRepoFilePopup();
  openRepoFile?.request.abort();
  repoFileTrigger = link;
  const view = {request: new AbortController(), file: null};
  openRepoFile = view;
  repoFileContent.replaceChildren();
  repoFileOutline.replaceChildren();
  repoFileOutline.hidden = true;
  repoFileCopyPath.disabled = repoFileCopyContent.disabled = true;
  byId("repo-file-title").textContent = link.dataset.repoFile;
  showRepoFileStatus("Loading file…");
  openModal(repoFileDialog);
  try {
    const file = await fetchRepoFile(link, view.request.signal);
    if (openRepoFile !== view) return;
    view.file = file;
    byId("repo-file-title").textContent = file.path;
    const isMarkdown = file.kind === "markdown";
    repoFileContent.className = isMarkdown ? "repo-file-markdown issue-markdown" : "repo-file-code";
    const first = Number(link.dataset.lineStart || 0);
    const last = Number(link.dataset.lineEnd || first);
    if (isMarkdown) {
      repoFileContent.innerHTML = file.html;
    } else {
      const lines = file.text.split(/\r\n?|\n/);
      if (lines.length > 1 && lines.at(-1) === "") lines.pop();
      const fragment = document.createDocumentFragment();
      for (const [index, line] of lines.entries()) {
        const number = index + 1;
        const row = element("div", "", "repo-file-line");
        row.id = `repo-file-line-${number}`;
        row.toggleAttribute("data-selected-line", number >= first && number <= last);
        const label = element("span", String(number), "repo-file-line-number");
        label.setAttribute("aria-hidden", "true");
        const code = element("code", line || " ");
        if (file.codeHtml?.[index]) code.innerHTML = file.codeHtml[index];
        row.append(label, code);
        fragment.append(row);
      }
      repoFileContent.append(fragment);
    }
    if (file.outline.length) {
      repoFileOutline.append(element("h3", isMarkdown ? "Contents" : "Outline"));
      for (const item of file.outline) {
        const button = element("button", item.label, "repo-file-outline-link");
        button.type = "button";
        if (item.level > 2) button.style.paddingInlineStart = `${8 + 10 * (item.level - 2)}px`;
        const id = item.id || `repo-file-line-${item.line}`;
        button.addEventListener("click", () => scrollRepoFileTo(id));
        repoFileOutline.append(button);
      }
      repoFileOutline.hidden = false;
    }
    repoFileContent.scrollTop = 0;
    if (first && !isMarkdown) scrollRepoFileTo(`repo-file-line-${first}`, true);
    repoFileCopyPath.disabled = repoFileCopyContent.disabled = false;
    showRepoFileStatus("");
  } catch (error) {
    if (openRepoFile === view) showRepoFileStatus(error.message || "File unavailable.");
  }
}

bindAnimatedDialog(repoFileDialog, {backdropClose: true});
byId("repo-file-close")?.addEventListener("click", () => closeModal(repoFileDialog));
repoFileDialog?.addEventListener("close", () => {
  openRepoFile?.request.abort();
  openRepoFile = null;
  if (repoFileTrigger?.isConnected) repoFileTrigger.focus({preventScroll: true});
  repoFileTrigger = null;
});
for (const [button, field] of [[repoFileCopyPath, "path"], [repoFileCopyContent, "text"]]) {
  button?.addEventListener("click", async () => {
    const view = openRepoFile;
    if (!view?.file) return;
    let status = "Copied.";
    try {
      await copyTextToClipboard(view.file[field]);
    } catch (error) {
      status = error.message || "Could not copy the file.";
    }
    if (openRepoFile === view) showRepoFileStatus(status);
  });
}
for (const [enter, leave] of [["pointerover", "pointerout"], ["focusin", "focusout"]]) {
  chatLog.addEventListener(enter, (event) => previewRepoFile(event.target.closest?.("a[data-repo-file]")));
  chatLog.addEventListener(leave, (event) => {
    const link = event.target.closest?.("a[data-repo-file]");
    if (link && repoFilePopup?.link === link && !link.contains(event.relatedTarget)) closeRepoFilePopup();
  });
}
chatLog.addEventListener("click", (event) => {
  const link = event.target.closest?.("a[data-repo-file]");
  if (!link) return;
  event.preventDefault();
  showRepoFile(link);
});
chatLog.addEventListener("scroll", closeRepoFilePopup, {passive: true});
globalThis.addEventListener?.("resize", closeRepoFilePopup);

let imageTrigger = null;

function openImageModal(src, alt, trigger = null) {
  const dialog = byId("image-dialog");
  const img = byId("image-dialog-img");
  const caption = byId("image-dialog-caption");
  if (!dialog || !img) return;
  imageTrigger = trigger || document.activeElement || null;
  img.src = src;
  img.alt = alt || "Attached image preview";
  if (caption) caption.textContent = alt || "Image preview";
  openModal(dialog);
  byId("image-close")?.focus?.({preventScroll: true});
}

function imageGallery(images, className) {
  const gallery = element("div", "", className);
  images.forEach((image, index) => {
    const button = element("button", "", "message-image");
    button.type = "button";
    const alt = "Attached image " + (index + 1);
    const src = imageUrl(image.name);
    button.setAttribute("aria-haspopup", "dialog");
    button.setAttribute("aria-controls", "image-dialog");
    button.setAttribute("aria-label", "Preview " + alt);
    const preview = element("img");
    preview.src = src;
    preview.alt = alt;
    preview.loading = "lazy";
    preview.addEventListener("load", keepBottom);
    preview.addEventListener("error", keepBottom);
    button.addEventListener("click", () => openImageModal(src, alt, button));
    button.append(preview);
    gallery.append(button);
  });
  return gallery;
}

function keepBottom() {
  if (following) chatLog.scrollTop = chatLog.scrollHeight;
}

function applyActivityVisibility() {
  if (!chatLog?.dataset) return;
  chatLog.dataset.showThinking = showThinking ? "true" : "false";
  chatLog.dataset.showTools = showTools ? "true" : "false";
}

function renderActivityItem(item) {
  if (!item || typeof item !== "object") return null;
  const kind = item.kind;
  const id = String(item.id || "");
  if (kind === "text") {
    const block = element("div", "", "activity-item activity-text issue-markdown");
    if (id) block.dataset.activityId = id;
    block.innerHTML = item.html || "";
    return block;
  }
  if (kind === "notice") {
    const level = item.level || "warning";
    const block = element("div", "", "activity-item activity-notice");
    if (id) block.dataset.activityId = id;
    block.dataset.level = level;
    const labelMap = {retry: "Retry", warning: "Warning", error: "Error", info: "Info"};
    block.append(
      element("span", labelMap[level] || "Notice", "activity-badge"),
      element("span", item.text || "", "activity-notice-text"),
    );
    return block;
  }
  if (kind === "thinking") {
    const details = element("details", "", "activity-item activity-thinking");
    if (id) details.dataset.activityId = id;
    details.dataset.state = item.state || "done";
    details.open = item.state === "active" || (id && expandedActivity.has(id));
    details.addEventListener("toggle", () => {
      if (!id || details.dataset.closing === "true") return;
      if (details.open) expandedActivity.add(id);
      else expandedActivity.delete(id);
    });
    const summary = element("summary", "", "activity-summary");
    summary.append(element("span", item.state === "active" ? "Thinking…" : "Thought", "activity-label"));
    const body = element("pre", item.text || "", "activity-body");
    details.append(summary, body);
    bindBouncyDetails(details, (opening) => {
      if (!id) return;
      if (opening) expandedActivity.add(id);
      else expandedActivity.delete(id);
    });
    return details;
  }
  if (kind === "tool") {
    const details = element("details", "", "activity-item activity-tool");
    if (id) details.dataset.activityId = id;
    details.dataset.state = item.state || "done";
    details.open = id ? expandedActivity.has(id) : false;
    details.addEventListener("toggle", () => {
      if (!id || details.dataset.closing === "true") return;
      if (details.open) expandedActivity.add(id);
      else expandedActivity.delete(id);
    });
    const summary = element("summary", "", "activity-summary");
    summary.append(element("code", item.name || "tool", "activity-tool-name"));
    if (item.summary) summary.append(element("span", item.summary, "activity-tool-summary"));
    const statusText = item.state === "active" ? "running"
      : item.state === "error" ? "error"
      : item.duration != null ? item.duration + "s" : "done";
    const stateBadge = element("span", statusText, "activity-state");
    stateBadge.dataset.state = item.state || "done";
    summary.append(stateBadge);
    details.append(summary);
    const body = element("div", "", "activity-tool-body");
    if (item.input) {
      body.append(element("p", "Input", "activity-section-label"), element("pre", item.input, "activity-body"));
    }
    if (item.output) {
      body.append(element("p", "Output", "activity-section-label"), element("pre", item.output, "activity-body"));
    }
    if (!item.input && !item.output) {
      body.append(element("p", item.state === "active" ? "Running…" : "No output.", "muted"));
    }
    details.append(body);
    bindBouncyDetails(details, (opening) => {
      if (!id) return;
      if (opening) expandedActivity.add(id);
      else expandedActivity.delete(id);
    });
    return details;
  }
  return null;
}

function formatMessageTimestamp(epochSeconds) {
  if (typeof epochSeconds !== "number" || !Number.isFinite(epochSeconds) || epochSeconds <= 0) return "";
  const date = new Date(epochSeconds * 1000);
  if (Number.isNaN(date.getTime())) return "";
  try {
    return date.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
  } catch {
    return date.toISOString().slice(11, 16);
  }
}

function createMessage(item) {
  const role = item.role;
  const label = {user: "You", assistant: "Coordinator", system: "Symphony", worker: "Worker"};
  const entry = element("article", "", "message " + role);
  entry.dataset.role = role;
  if (Number.isFinite(Number(item.id))) entry.dataset.messageId = String(item.id);
  const heading = element("h2", label[role] || "Symphony");
  const stamp = formatMessageTimestamp(item.createdAt);
  if (stamp) {
    const timeEl = element("time", stamp, "message-timestamp");
    timeEl.setAttribute("datetime", new Date(item.createdAt * 1000).toISOString());
    heading.append(timeEl);
  }
  const compaction = item.meta?.compactionHtml || item.meta?.compactionText;
  if (compaction) {
    const details = element("details", "", "compaction-details");
    const summary = element("summary", item.text || "Coordinator context compacted.");
    const body = element("div", item.meta.compactionHtml ? "" : (item.meta.compactionText || ""), "compaction-body issue-markdown");
    if (item.meta.compactionHtml) body.innerHTML = item.meta.compactionHtml;
    details.append(summary, body);
    bindBouncyDetails(details);
    entry.append(heading, details);
  } else {
    entry.append(heading);
    if (role === "assistant" && Array.isArray(item.meta?.activity) && item.meta.activity.length) {
      const activityBox = element("div", "", "turn-activity");
      for (const act of item.meta.activity) {
        const node = renderActivityItem(act);
        if (node) activityBox.append(node);
      }
      if (activityBox.childNodes.length) entry.append(activityBox);
    }
    const content = element("div", role === "assistant" ? "" : item.text || "", "message-text");
    if (role === "assistant") {
      content.classList.add("issue-markdown");
      content.innerHTML = item.html || "";
    }
    if (role !== "assistant" || item.html || item.text) entry.append(content);
  }
  if (item.meta?.kind === "plan_proposal" && item.meta.issue && item.meta.planHash) {
    const actions = element("div", "", "plan-proposal-actions");
    actions.dataset.issue = item.meta.issue;
    actions.dataset.planHash = item.meta.planHash;
    actions.dataset.planPreview = String(item.meta.preview === true);
    actions.dataset.messageId = String(item.id || 0);
    const key = "chat:" + actions.dataset.messageId;
    const accept = element("button", acceptPlanLabel(item.meta.issue), "plan-accept-button");
    accept.type = "button";
    bindPlanCardPopup(accept, item.meta.issue);
    const err = element("p", "", "plan-accept-error");
    err.setAttribute("role", "status");
    err.hidden = true;
    const candidates = Array.isArray(item.meta.batchIssues) ? item.meta.batchIssues : [];
    if (candidates.length) actions.dataset.batchIssues = candidates.join(" ");
    actions.append(accept);
    appendPlanOptions(actions, item.meta.issue, item.meta.planHash, key, item.meta.preview === true, false, candidates);
    actions.append(err);
    entry.append(actions);
  }
  if (item.meta?.kind === "preview") {
    const box = element("div", "", "message-preview");
    box.tabIndex = -1;
    box.dataset.issue = item.meta.issue;
    box.dataset.revision = item.meta.revision;
    entry.append(box);
  }
  if (item.images?.length) entry.append(imageGallery(item.images, "message-images"));
  return entry;
}

function isSessionBoundary(item) {
  if (!item) return false;
  if (item.meta?.kind === "new_session") return true;
  return item.role === "system" && (item.text || "").trim() === "Started a new coordinator session.";
}

function sessionResetBadgeText(reason) {
  if (reason === "tools_updated") return "Reset · tools updated";
  if (reason === "session_lost") return "Reset · context lost";
  if (reason === "compaction") return "Compacted";
  return "";
}

function markCollapsedPlanActions(node) {
  if (!node) return;
  if (node.className && String(node.className).includes("plan-proposal-actions") && node.dataset) {
    node.dataset.collapsedSession = "1";
  }
  for (const child of node.children || []) markCollapsedPlanActions(child);
}

function copyTextToClipboard(text) {
  if (globalThis.navigator?.clipboard?.writeText) {
    return globalThis.navigator.clipboard.writeText(text);
  }
  return Promise.reject(new Error("Clipboard access is unavailable."));
}

const summaryCopies = new WeakMap();
let latestSummaryMessage = 0;

function resetComposerSummary() {
  const button = byId("copy-context-btn");
  if (!button || !summaryCopies.delete(button)) return;
  button.disabled = false;
  button.textContent = button.dataset.defaultLabel;
  button.title = button.dataset.defaultTitle;
  button.dataset.state = "";
  button.removeAttribute("aria-busy");
}

async function summarizeAndCopyContext(button, range = null) {
  if (!button || button.disabled) return;
  button.dataset.defaultLabel ??= button.textContent || "Copy summary";
  button.dataset.defaultTitle ??= button.title || "";
  const {defaultLabel, defaultTitle} = button.dataset;
  const project = selected;
  const cached = summaryCopies.get(button);
  const reuse = cached?.project === project && (range || cached.endId >= latestSummaryMessage);
  const copy = {project, summary: reuse ? cached.summary : "", endId: reuse ? cached.endId : latestSummaryMessage};
  summaryCopies.set(button, copy);
  const isCurrent = () => summaryCopies.get(button) === copy;
  const showResult = (label, state, delay) => {
    button.textContent = label;
    button.dataset.state = state;
    setTimeout(() => {
      if (isCurrent()) {
        button.textContent = defaultLabel;
        button.title = defaultTitle;
        button.dataset.state = "";
      }
    }, delay);
  };
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  button.textContent = "Summarizing…";
  button.dataset.state = "loading";
  try {
    let summary = copy.summary;
    let clipboardWrite;
    if (!summary) {
      const payload = {project};
      if (range) Object.assign(payload, range);
      const request = api("/api/chat/summarize", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-Symphony": "1"},
        signal: globalThis.AbortSignal?.timeout(110000),
        body: JSON.stringify(payload),
      }).then((result) => {
        if (Number.isFinite(result?.endId)) copy.endId = result.endId;
        const text = String(result?.summary || "").trim();
        if (!text) throw new Error(result?.error || "No summary is available for this session.");
        return text;
      });
      if (globalThis.ClipboardItem && globalThis.navigator?.clipboard?.write) {
        // Start the clipboard write during the click, before the model request resolves.
        const blob = request.then((text) => new Blob([text], {type: "text/plain"}));
        blob.catch(() => {});
        try {
          const item = new ClipboardItem({"text/plain": blob});
          clipboardWrite = navigator.clipboard.write([item]).then(() => true, () => false);
        } catch {
          clipboardWrite = null;
        }
      }
      summary = await request;
    }
    const copied = await clipboardWrite;
    if (!isCurrent()) return;
    if (!copied) {
      try {
        await copyTextToClipboard(summary);
      } catch (error) {
        if (!isCurrent()) return;
        if (!range && copy.endId < latestSummaryMessage) {
          resetComposerSummary();
          return;
        }
        copy.summary = summary;
        button.textContent = "Copy generated summary";
        button.title = error.message || "Click to copy the generated summary.";
        button.dataset.state = "";
        return;
      }
    }
    if (!isCurrent()) return;
    copy.summary = "";
    button.title = defaultTitle;
    showResult("Copied!", "copied", 2000);
  } catch (error) {
    if (!isCurrent()) return;
    button.title = error?.message || "Could not summarize context.";
    showResult(range ? "Summary unavailable" : "Summary failed", "error", 3000);
  } finally {
    if (isCurrent()) {
      button.disabled = false;
      button.removeAttribute("aria-busy");
    }
  }
}

function renderSessionCollapseActions(actions, startId, endId) {
  if (!actions) return;
  const btn = element("button", "Copy summary", "session-copy-btn copy-context-btn");
  btn.type = "button";
  btn.dataset.startId = String(startId);
  btn.dataset.endId = String(endId);
  btn.title = "Copy the previous session’s saved summary";
  btn.setAttribute("aria-live", "polite");
  btn.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    summarizeAndCopyContext(btn, {startId, endId});
  });
  actions.replaceChildren(btn);
}

function buildCollapsedSession(priorNodes, meaningful, reason) {
  const ids = meaningful.map((node) => Number(node.dataset?.messageId)).filter(Number.isFinite);
  const startId = ids.length ? Math.min(...ids) : 0;
  const endId = ids.length ? Math.max(...ids) : 0;
  const details = element("details", "", "session-collapse");
  details.dataset.sessionCollapse = "1";
  details.dataset.startId = String(startId);
  details.dataset.endId = String(endId);
  details.dataset.count = String(meaningful.length);
  details.dataset.reason = reason || "manual";
  const summary = element("summary", "", "session-collapse-summary");
  const labelText = "Previous session (" + meaningful.length + (meaningful.length === 1 ? " message)" : " messages)");
  summary.append(element("span", labelText, "session-collapse-label"));
  const badge = sessionResetBadgeText(reason);
  if (badge) summary.append(element("span", badge, "session-collapse-reason"));
  const actions = element("span", "", "session-collapse-actions");
  actions.dataset.startId = String(startId);
  actions.dataset.endId = String(endId);
  if (typeof renderSessionCollapseActions === "function") {
    renderSessionCollapseActions(actions, startId, endId);
  }
  summary.append(actions);
  const body = element("div", "", "session-collapse-body");
  for (const node of priorNodes) {
    markCollapsedPlanActions(node);
    body.append(node);
  }
  details.append(summary, body);
  bindBouncyDetails(details);
  return details;
}

function insertMessage(item) {
  const id = Number(item.id);
  if (shownMessageIds.has(id)) return;
  if (id > latestSummaryMessage) {
    latestSummaryMessage = id;
    const copy = summaryCopies.get(byId("copy-context-btn"));
    if (copy?.summary && copy.endId < id) resetComposerSummary();
  }
  const entry = createMessage(item);
  const boundary = isSessionBoundary(item);
  const reason = item.meta?.reason || "manual";
  if (boundary) {
    entry.classList.add("session-boundary");
    entry.dataset.sessionBoundary = "1";
    entry.dataset.resetReason = reason;
  }
  const existing = [...(messages.children || [])];
  const nextIndex = existing.findIndex((node) => {
    const other = Number(node.dataset?.endId || node.dataset?.messageId);
    return Number.isFinite(other) && other > id;
  });
  if (boundary && nextIndex === -1) {
    let lastCollapseIdx = -1;
    for (let i = existing.length - 1; i >= 0; i -= 1) {
      if (existing[i].dataset?.sessionCollapse === "1") {
        lastCollapseIdx = i;
        break;
      }
    }
    const priorNodes = existing.slice(lastCollapseIdx + 1);
    const meaningful = priorNodes.filter((node) => node.dataset?.sessionBoundary !== "1");
    if (meaningful.length) {
      const collapsed = buildCollapsedSession(priorNodes, meaningful, reason);
      messages.replaceChildren(...existing.slice(0, lastCollapseIdx + 1), collapsed, entry);
      shownMessageIds.add(id);
      return;
    }
  }
  if (nextIndex >= 0 && typeof messages.insertBefore === "function") {
    messages.insertBefore(entry, existing[nextIndex]);
  } else if (nextIndex >= 0) {
    messages.replaceChildren(...existing.slice(0, nextIndex), entry, ...existing.slice(nextIndex));
  } else {
    messages.append(entry);
  }
  shownMessageIds.add(id);
}

function patchAttributes(current, next) {
  for (const attribute of [...next.attributes]) {
    if (current.getAttribute(attribute.name) !== attribute.value) {
      current.setAttribute(attribute.name, attribute.value);
    }
  }
  for (const attribute of [...current.attributes]) {
    if (!next.hasAttribute(attribute.name)) current.removeAttribute(attribute.name);
  }
}

function patchChildren(current, next) {
  const existing = [...(current.childNodes || [])];
  const incoming = [...(next.childNodes || [])];
  const length = Math.max(existing.length, incoming.length);
  for (let index = 0; index < length; index += 1) {
    const oldChild = existing[index];
    const newChild = incoming[index];
    if (!oldChild) {
      current.append(newChild);
    } else if (!newChild) {
      current.removeChild(oldChild);
    } else {
      const kept = patchNode(oldChild, newChild);
      if (kept !== oldChild) current.replaceChild(kept, oldChild);
    }
  }
}

function patchNode(current, next) {
  if (!current || !next) return next || current;
  if (current.nodeType !== next.nodeType) return next;
  if (current.nodeType === 3) {
    if (current.nodeValue !== next.nodeValue) current.nodeValue = next.nodeValue;
    return current;
  }
  if (current.nodeType !== 1) {
    if (current.nodeValue !== next.nodeValue) current.nodeValue = next.nodeValue;
    return current;
  }
  if (current.tagName !== next.tagName) return next;
  patchAttributes(current, next);
  patchChildren(current, next);
  return current;
}

function captureSelection(target) {
  if (typeof target.contains !== "function") return null;
  const selection = globalThis.getSelection?.();
  if (!selection || !selection.rangeCount
      || !target.contains(selection.anchorNode) || !target.contains(selection.focusNode)) return null;
  return {
    anchor: selection.anchorNode, anchorOffset: selection.anchorOffset,
    focus: selection.focusNode, focusOffset: selection.focusOffset,
  };
}

function restoreSelection(saved) {
  if (!saved || saved.anchor.isConnected === false || saved.focus.isConnected === false) return;
  const selection = globalThis.getSelection?.();
  if (!selection) return;
  const limit = (node) => node.nodeType === 3 ? node.nodeValue.length : node.childNodes.length;
  const anchor = Math.min(saved.anchorOffset, limit(saved.anchor));
  const focus = Math.min(saved.focusOffset, limit(saved.focus));
  try {
    selection.setBaseAndExtent(saved.anchor, anchor, saved.focus, focus);
  } catch {
    // A replaced node no longer supports the old selection offsets.
  }
}

function updateStream(text, html, activity = []) {
  const items = Array.isArray(activity) ? activity : [];
  const nextActivityKey = items.length ? JSON.stringify(items) : "";
  if (items.length) {
    if (nextActivityKey === renderedActivityKey) return;
    const target = byId("stream");
    const saved = captureSelection(target);
    const nodes = items.map(renderActivityItem).filter(Boolean);
    target.replaceChildren(...nodes);
    restoreSelection(saved);
    renderedActivityKey = nextActivityKey;
    renderedStream = text;
    return;
  }
  if (renderedActivityKey) {
    renderedActivityKey = "";
    if (!text) {
      byId("stream").replaceChildren();
      renderedStream = "";
      return;
    }
  }
  if (text === renderedStream) return;
  const target = byId("stream");
  if (!text) {
    target.replaceChildren();
    renderedStream = "";
    return;
  }
  const saved = captureSelection(target);
  const source = document.createElement("div");
  source.innerHTML = html || "";
  patchChildren(target, source);
  restoreSelection(saved);
  renderedStream = text;
}

function queueMessage(item) {
  const id = Number(item?.id);
  if (item?.id == null || !Number.isFinite(id)
      || shownMessageIds.has(id) || pendingMessageIds.has(id)) return;
  pendingMessageIds.add(id);
  pendingMessages.push(item);
  scheduleChatFrame();
}

function queueStream(text, html, activity = []) {
  const activityKey = Array.isArray(activity) && activity.length ? JSON.stringify(activity) : "";
  if (pendingStream?.text === text && pendingStream?.html === html && pendingStream?.activityKey === activityKey) return;
  pendingStream = {text, html, activity: Array.isArray(activity) ? activity : [], activityKey};
  scheduleChatFrame();
}

function flushChat() {
  chatFrame = null;
  if (pendingMessages.length) {
    const batch = pendingMessages.toSorted((a, b) => Number(a.id) - Number(b.id));
    pendingMessages = [];
    for (const item of batch) {
      pendingMessageIds.delete(Number(item.id));
      insertMessage(item);
    }
    syncApproveButtons();
  }
  if (pendingStream) {
    const next = pendingStream;
    pendingStream = null;
    updateStream(next.text, next.html, next.activity);
  }
  syncApproveButtons();
  syncChatPreviews();
  byId("welcome").hidden = shownMessageIds.size > 0 || queuedMessages.length > 0 || streamActivity.length > 0 || Boolean(stream);
  if (pendingChatScrollRepo !== null && pendingChatScrollRepo === selectedRepo) {
    const target = pendingChatScrollRepo;
    pendingChatScrollRepo = null;
    if (chatScroll.has(target)) chatLog.scrollTop = chatScroll.get(target) || 0;
    else keepBottom();
  } else {
    keepBottom();
  }
}

function startEditingQueued(item) {
  if (!item) return;
  editingQueuedId = item.id;
  editingQueuedText = item.text || "";
  editingQueuedSaving = false;
  editingQueuedError = "";
  renderQueuedMessages(queuedMessages, true);
  const field = queuedMessagesEl?.querySelector?.(".queued-edit-input");
  if (field) {
    field.focus?.({preventScroll: true});
    field.setSelectionRange?.(field.value.length, field.value.length);
  }
}

function cancelEditingQueued() {
  editingQueuedId = null;
  editingQueuedText = "";
  editingQueuedSaving = false;
  editingQueuedError = "";
  renderQueuedMessages(queuedMessages, true);
}

async function cancelQueuedMessage(item, button) {
  button.disabled = true;
  try {
    await api("/api/chat/queued", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      body: JSON.stringify({id: item.id, action: "cancel"}),
    });
    renderQueuedMessages(queuedMessages.filter((entry) => entry.id !== item.id));
  } catch (error) {
    setComposerError(error.message || "Could not cancel queued message.");
    button.disabled = false;
  }
  wakePoll();
}

async function saveEditingQueued(queuedId) {
  if (editingQueuedSaving || editingQueuedId !== queuedId) return;
  const nextText = editingQueuedText.trim();
  if (!nextText) {
    editingQueuedError = "Queued message cannot be empty.";
    renderQueuedMessages(queuedMessages, true);
    return;
  }
  editingQueuedSaving = true;
  editingQueuedError = "";
  renderQueuedMessages(queuedMessages, true);
  try {
    const result = await api("/api/chat/queued", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      body: JSON.stringify({id: queuedId, text: nextText, project: selected}),
    });
    if (result?.queued) {
      queuedMessages = queuedMessages.map((entry) => (entry.id === queuedId ? result.queued : entry));
    }
    editingQueuedId = null;
    editingQueuedText = "";
    editingQueuedError = "";
    editingQueuedSaving = false;
    renderQueuedMessages(queuedMessages, true);
    wakePoll();
  } catch (error) {
    editingQueuedSaving = false;
    editingQueuedError = error.message || "Could not update queued message.";
    renderQueuedMessages(queuedMessages, true);
  }
}

function renderQueuedMessages(items, force = false) {
  const next = Array.isArray(items) ? items : [];
  queuedMessages = next;
  if (editingQueuedId !== null && !next.some((item) => item.id === editingQueuedId)) {
    editingQueuedId = null;
    editingQueuedText = "";
    editingQueuedSaving = false;
    editingQueuedError = "";
  }
  const key = JSON.stringify([next, editingQueuedId, editingQueuedSaving, editingQueuedError]);
  if (!force && key === renderedQueuedKey) return;
  renderedQueuedKey = key;
  if (queuedMessagesEl) {
    const nodes = next.map((item) => {
      const entry = createMessage({...item, role: "user"});
      entry.classList.add("queued");
      entry.dataset.queuedId = String(item.id || "");
      const heading = entry.querySelector?.("h2");
      if (heading) {
        heading.append(element("span", "Queued", "queued-badge"));
        if (editingQueuedId !== item.id) {
          const editBtn = element("button", "Edit", "queued-edit-button");
          editBtn.type = "button";
          editBtn.dataset.queuedId = String(item.id || "");
          editBtn.addEventListener("click", () => startEditingQueued(item));
          const cancelBtn = element("button", "Cancel", "queued-remove-button");
          cancelBtn.type = "button";
          cancelBtn.setAttribute("aria-label", "Cancel queued message");
          cancelBtn.addEventListener("click", () => cancelQueuedMessage(item, cancelBtn));
          heading.append(editBtn, cancelBtn);
        }
      }
      if (editingQueuedId === item.id) {
        const body = entry.querySelector?.(".message-text");
        if (body) body.hidden = true;
        const editor = element("div", "", "queued-editor");
        const input = element("textarea", "", "queued-edit-input");
        input.rows = 2;
        input.value = editingQueuedText;
        input.disabled = editingQueuedSaving;
        input.addEventListener("input", () => { editingQueuedText = input.value; });
        input.addEventListener("keydown", (event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            cancelEditingQueued();
          } else if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            saveEditingQueued(item.id);
          }
        });
        const controls = element("div", "", "queued-edit-actions");
        const saveBtn = element("button", editingQueuedSaving ? "Saving…" : "Save", "queued-save-button");
        saveBtn.type = "button";
        saveBtn.disabled = editingQueuedSaving;
        saveBtn.addEventListener("click", () => saveEditingQueued(item.id));
        const cancelBtn = element("button", "Cancel", "queued-cancel-button");
        cancelBtn.type = "button";
        cancelBtn.disabled = editingQueuedSaving;
        cancelBtn.addEventListener("click", cancelEditingQueued);
        controls.append(saveBtn, cancelBtn);
        editor.append(input, controls);
        if (editingQueuedError) {
          const err = element("p", editingQueuedError, "queued-edit-error");
          err.setAttribute("role", "alert");
          editor.append(err);
        }
        entry.append(editor);
      }
      return entry;
    });
    queuedMessagesEl.replaceChildren(...nodes);
  }
  byId("welcome").hidden = shownMessageIds.size > 0 || queuedMessages.length > 0;
  keepBottom();
}

function scheduleChatFrame() {
  if (chatFrame !== null) return;
  chatFrame = typeof requestAnimationFrame === "function"
    ? requestAnimationFrame(flushChat) : setTimeout(flushChat, 0);
}

chatLog.addEventListener("scroll", () => {
  following = chatLog.scrollHeight - chatLog.scrollTop - chatLog.clientHeight < 80;
});

function setComposerError(message) {
  byId("request-error").textContent = message;
}

function setSendStatus(message) {
  byId("send-status").textContent = message;
}

function renderAttachments() {
  attachmentList.hidden = !pendingImages.length;
  attachmentList.replaceChildren(...pendingImages.map((image, index) => {
    const item = element("div", "", "composer-attachment");
    item.setAttribute("role", "listitem");
    const preview = element("img");
    preview.src = image.url;
    preview.alt = "Pasted image " + (index + 1);
    const remove = element("button", "", "attachment-remove");
    remove.type = "button";
    remove.title = "Remove attached image";
    remove.setAttribute("aria-label", "Remove attached image " + (index + 1));
    remove.append(icon("x"));
    remove.addEventListener("click", () => removeAttachment(image));
    item.append(preview, remove);
    return item;
  }));
}

function attachImage(file) {
  if (!file || !imageTypes.has(file.type)) {
    setComposerError("Attach PNG, JPEG, or WebP images.");
    return;
  }
  if (pendingImages.length >= imageCount) {
    setComposerError("Attach at most four images.");
    return;
  }
  if (file.size > imageBytes) {
    setComposerError("Each image must be at most 5 MiB.");
    return;
  }
  const total = pendingImages.reduce((sum, image) => sum + image.file.size, 0);
  if (total + file.size > imagesBytes) {
    setComposerError("Attached images must total at most 10 MiB.");
    return;
  }
  pendingImages.push({file, url: URL.createObjectURL(file)});
  setComposerError("");
  renderAttachments();
}

function removeAttachment(image) {
  const index = pendingImages.indexOf(image);
  if (index < 0) return;
  pendingImages.splice(index, 1);
  URL.revokeObjectURL(image.url);
  renderAttachments();
  maybeAutoReload();
}

function clearAttachments(images) {
  for (const image of images) {
    const index = pendingImages.indexOf(image);
    if (index >= 0) pendingImages.splice(index, 1);
    URL.revokeObjectURL(image.url);
  }
  renderAttachments();
  maybeAutoReload();
}

function imagePayload(image) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Could not read an attached image."));
    reader.onload = () => {
      const result = String(reader.result || "");
      const comma = result.indexOf(",");
      if (comma < 0) {
        reject(new Error("Could not read an attached image."));
        return;
      }
      resolve({type: image.file.type, data: result.slice(comma + 1)});
    };
    reader.readAsDataURL(image.file);
  });
}

function showLogin(state) {
  const login = byId("login");
  login.hidden = state.signedIn;
  if (state.signedIn) {
    login.dataset.loginUrl = "";
    return;
  }
  if (state.login?.url) {
    if (login.dataset.loginUrl === state.login.url) return;
    login.dataset.loginUrl = state.login.url;
    const link = element("a", "Open Google sign-in");
    link.href = state.login.url;
    link.target = "_blank";
    link.rel = "noreferrer";
    const form = element("form", "", "config-controls");
    const input = element("input");
    input.type = "text";
    input.placeholder = "Paste authorization code";
    input.autocomplete = "off";
    input.spellcheck = false;
    const done = element("button", "Complete sign-in");
    done.type = "submit";
    const feedback = element("span", "", "muted");
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      done.disabled = true;
      feedback.textContent = "Completing sign-in…";
      try {
        await api("/api/config", {
          method: "POST",
          headers: {"Content-Type": "application/json", "X-Symphony": "1"},
          body: JSON.stringify({action: "antigravity_complete_login", code: input.value}),
        });
        input.value = "";
        feedback.textContent = "";
        wakePoll();
      } catch (error) {
        feedback.textContent = error.message;
        done.disabled = false;
      }
    });
    form.append(input, done, feedback);
    login.replaceChildren(link, document.createTextNode(" and paste the code: "), form);
  } else if (!login.querySelector("button") || login.dataset.loginUrl) {
    login.dataset.loginUrl = "";
    const button = element("button", "Sign in to Antigravity");
    button.type = "button";
    button.addEventListener("click", () => submit("/login"));
    login.replaceChildren(button);
  }
}

function renderUpdateNotice() {
  const notice = byId("update-notice");
  const text = byId("update-text");
  const details = byId("update-details");
  const action = byId("update-action");
  const permission = byId("update-permission");
  const error = byId("update-error");
  const visible = updateState.draining || updateState.updateAvailable || updateState.updateBuilding;
  notice.hidden = !visible;
  if (!visible) {
    if (details) {
      details.replaceChildren();
      details.hidden = true;
    }
    error.hidden = true;
    return;
  }
  notice.dataset.tone = updateState.draining ? "draining" : (updateState.updateBuilding ? "building" : "");
  text.textContent = updateState.draining
    ? (updateState.updateBuilding
      ? "New Symphony version building… New tasks are held until it publishes and current work finishes."
      : "New tasks are held until current work finishes.")
    : (updateState.updateBuilding
      ? "New Symphony version building…"
      : "New Symphony version available.");
  const auto = updateState.autoUpdate !== false;
  const allowed = updateState.updateAllowed !== false;
  if (!allowed) text.textContent += " Updates are held.";
  else if (!auto) text.textContent += " Manual update requested.";
  if (details) {
    const release = (updateState.updateAvailable || updateState.updateBuilding) ? updateState.update : null;
    const compareUrl = typeof release?.compareUrl === "string" && SAFE_COMPARE_URL.test(release.compareUrl)
      ? release.compareUrl : "";
    const commits = Array.isArray(release?.commits)
      ? release.commits.filter((item) => typeof item === "string" && item.trim())
      : [];
    if (compareUrl || commits.length) {
      const children = [];
      if (compareUrl) {
        const shortRun = typeof release.runningCommit === "string" ? release.runningCommit.slice(0, 7) : "";
        const shortAvail = typeof release.availableCommit === "string" ? release.availableCommit.slice(0, 7) : "";
        const range = shortRun && shortAvail ? shortRun + "\u2192" + shortAvail : "Compare release";
        const link = element("a", range, "update-compare");
        link.href = compareUrl;
        link.target = "_blank";
        link.rel = "noreferrer";
        children.push(link);
        if (Number.isInteger(release.commitCount) && release.commitCount > 0) {
          const noun = release.commitCount === 1 ? "commit" : "commits";
          children.push(element("span", "(" + release.commitCount + " " + noun + ")", "muted"));
        }
      }
      if (commits.length === 1 && (!Number.isInteger(release?.commitCount) || release.commitCount <= 1)) {
        children.push(element("span", commits[0], "update-commit-single"));
      } else if (commits.length) {
        const list = element("ul", "", "update-commits");
        for (const subject of commits) list.append(element("li", subject));
        if (Number.isInteger(release?.commitCount) && release.commitCount > commits.length) {
          list.append(element("li", "(+" + (release.commitCount - commits.length) + " more)", "muted"));
        }
        children.push(list);
      }
      details.replaceChildren(...children);
      details.hidden = false;
    } else {
      details.replaceChildren();
      details.hidden = true;
    }
  }
  action.textContent = updateState.draining ? "Cancel" : (updateState.updateBuilding ? "Hold work" : "Update");
  action.disabled = updatePending || !allowed;
  if (permission) {
    permission.textContent = auto ? "Don't update" : "Send update";
    permission.setAttribute("aria-pressed", String(auto ? !allowed : allowed));
    permission.disabled = updatePending;
  }
  error.textContent = updateError;
  error.hidden = !updateError;
}

async function toggleUpdatePermission() {
  if (updatePending) return;
  updatePending = true;
  updateError = "";
  renderUpdateNotice();
  try {
    const result = await api("/api/drain", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      signal: AbortSignal.timeout(10000),
      body: JSON.stringify({updateAllowed: updateState.updateAllowed === false}),
    });
    updateState = {...updateState, updateAllowed: result.updateAllowed, draining: result.draining};
  } catch (error) {
    updateError = error.message;
  } finally {
    updatePending = false;
    renderUpdateNotice();
    wakePoll();
  }
}

async function toggleDrain() {
  if (updatePending || updateState.updateAllowed === false) return;
  const draining = !updateState.draining;
  updatePending = true;
  updateError = "";
  renderUpdateNotice();
  try {
    const result = await api("/api/drain", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      signal: AbortSignal.timeout(10000),
      body: JSON.stringify({draining}),
    });
    if (draining && result.draining !== true) {
      updateState = {...updateState, updateAvailable: false, updateBuilding: false, updateState: "", draining: false, update: null};
    } else {
      updateState = {...updateState, draining: result.draining === true};
    }
  } catch (error) {
    updateError = error.message;
  } finally {
    updatePending = false;
    renderUpdateNotice();
  }
}

function formatTurnDuration(seconds) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  return [hours && hours + "h", minutes && minutes + "m", seconds % 60 + "s"].filter(Boolean).join(" ");
}

function showCoordinatorStatus() {
  byId("status-model").textContent = [coordinator.model || "No model selected", coordinator.effort].filter(Boolean).join(" ");
  byId("status-model").title = coordinator.account || "";
  byId("status-account").textContent = coordinator.account || "";
  byId("status-account").hidden = !coordinator.account;
  const context = byId("status-context");
  context.hidden = coordinator.contextUsed == null;
  if (!context.hidden) context.textContent = "Context " + coordinator.contextUsed + "% used";
  for (const label of ["5h", "weekly"]) {
    const part = byId("status-" + label);
    const limit = coordinator.rateLimits?.[label];
    part.hidden = !limit;
    if (!limit) continue;
    part.textContent = label + " " + limit.left + "% left";
    part.dataset.level = limit.left <= 10 ? "danger" : limit.left <= 35 ? "caution" : "";
    part.title = limit.resetsAt ? "Resets " + formatResetTime(limit.resetsAt) : "";
  }
  const timing = byId("turn-timing");
  const {startedAt, completedAt, durationMs} = coordinator.turnTiming || {};
  const working = Boolean(canInterrupt && startedAt);
  const compactTiming = compacting === "running" && startedAt && completedAt == null && durationMs == null;
  const elapsedSeconds = working || compactTiming
    ? Math.max(0, Math.floor(Date.now() / 1000 - startedAt)) : 0;
  if (compacting === "running") {
    timing.hidden = false;
    timing.textContent = compactTiming
      ? "Compacting for " + formatTurnDuration(elapsedSeconds) : "Compacting context…";
  } else if (compacting === "queued") {
    timing.hidden = false;
    timing.textContent = working
      ? "Working for " + formatTurnDuration(elapsedSeconds) + " · Compaction queued"
      : "Compaction queued";
  } else {
    timing.hidden = !working && durationMs == null;
    if (!timing.hidden) {
      const duration = formatTurnDuration(working ? elapsedSeconds : Math.max(0, Math.floor(durationMs / 1000)));
      timing.textContent = (working ? "Working for " : "Worked for ") + duration
        + (!working && completedAt ? " · " + clockTime(completedAt) : "");
    }
  }
  const activeWork = Boolean(working || compacting === "running");
  if (activeWork) timing.dataset.working = "true";
  else delete timing.dataset.working;
  const animateWorking = working && compacting !== "running";
  if (animateWorking) {
    const turnKey = String(startedAt);
    if (turnKey !== activeTurnKey) {
      activeTurnKey = turnKey;
      activeTurnAnimation = TURN_ANIMATIONS[Math.floor(Math.random() * TURN_ANIMATIONS.length)] || TURN_ANIMATIONS[0];
    }
    if (timing.dataset.animation !== activeTurnAnimation) timing.dataset.animation = activeTurnAnimation;
  } else {
    activeTurnKey = "";
    activeTurnAnimation = "";
    if (timing.dataset.animation) timing.dataset.animation = "";
  }
  if (activeWork && !wasTimingWorking) {
    springAnimate(timing, [
      {opacity: 0, transform: "translateY(6px) scale(0.92)"},
      {opacity: 1, transform: "translateY(-1.5px) scale(1.05)", offset: 0.58},
      {opacity: 1, transform: "translateY(0) scale(0.99)", offset: 0.82},
      {opacity: 1, transform: "none"},
    ], {duration: 300}, null, ["transform", "opacity"]);
  }
  wasTimingWorking = activeWork;
  interrupt.hidden = !canInterrupt;
}

function clockTime(seconds) {
  return new Date(seconds * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
}

function formatResetTime(seconds, now = new Date()) {
  if (typeof seconds === "string") return seconds;
  if (!Number.isFinite(seconds)) return "";
  const date = new Date(seconds * 1000);
  if (!Number.isFinite(date.getTime())) return "";
  if (date.toDateString() === now.toDateString()) return clockTime(seconds);
  return date.toLocaleString([], {month: "short", day: "numeric", hour: "numeric", minute: "2-digit"});
}

function renderUsageAlert(alert) {
  lastUsageAlert = alert || null;
  const box = byId("usage-alert");
  const textNode = byId("usage-alert-text");
  const enableButton = byId("usage-notify-enable");
  if (!alert?.active) {
    box.hidden = true;
    textNode.textContent = "";
    enableButton.hidden = true;
    usageNotifiedKey = "";
    if (usageAlertActive) {
      document.title = BASE_TITLE;
      usageAlertActive = false;
    }
    return;
  }
  const windows = Array.isArray(alert.windows) ? alert.windows : [];
  const parts = [windows.length
    ? "Coordinator out of usage (" + windows.join(", ") + " at 0%)."
    : "Coordinator out of usage."];
  if (alert.resetsAt != null) {
    const formatted = formatResetTime(alert.resetsAt);
    if (formatted) parts.push("Resets " + formatted + ".");
  }
  if (alert.detail) parts.push(alert.detail);
  const message = parts.join(" ");
  textNode.textContent = message;
  box.hidden = false;
  usageAlertActive = true;
  document.title = "\u26a0 Out of usage \u00b7 " + BASE_TITLE;
  const notifier = globalThis.Notification;
  if (typeof notifier === "function") {
    enableButton.hidden = notifier.permission !== "default";
    const key = JSON.stringify([alert.source || "", windows, alert.resetsAt ?? null, alert.detail || ""]);
    if (notifier.permission === "granted" && key !== usageNotifiedKey) {
      usageNotifiedKey = key;
      const unfocused = document.hidden || (typeof document.hasFocus === "function" && !document.hasFocus());
      if (unfocused) {
        try {
          new notifier("Symphony coordinator out of usage", {body: message, tag: "symphony-usage-alert"});
        } catch {
          // Ignore browsers that block constructing Notification directly.
        }
      }
    }
  } else {
    enableButton.hidden = true;
  }
}

function canAutoReload() {
  const openDialog = document.querySelector?.("dialog[open]");
  const hasOpenDialog = Boolean(
    byId("config-dialog")?.open
    || byId("hard-stop-dialog")?.open
    || byId("spotlight-dialog")?.open
    || byId("shortcut-dialog")?.open
    || byId("issue-dialog")?.open
    || byId("image-dialog")?.open
    || (openDialog && openDialog.id !== "main" && openDialog.tag !== "main")
  );
  return !sending
    && !messageField.value.trim()
    && !pendingImages.length
    && !hasOpenDialog;
}

function triggerReload() {
  if (reloading) return;
  reloading = true;
  globalThis.location?.reload?.();
}

function maybeAutoReload() {
  if (!pendingReloadVersion || reloading) return;
  if (canAutoReload()) {
    triggerReload();
    return;
  }
  const notice = byId("reload-notice");
  if (notice) notice.hidden = false;
}

function checkServerVersion(version) {
  if (typeof version !== "string" || !version) return;
  if (!loadedVersion) {
    loadedVersion = version;
    return;
  }
  if (version !== loadedVersion) {
    pendingReloadVersion = version;
    maybeAutoReload();
  }
}

function schedulePoll(delay) {
  if (pollTimer !== null) clearTimeout(pollTimer);
  pollTimer = setTimeout(poll, delay);
}

function wakePoll() {
  if (!pollStarted) return;
  if (polling) {
    pollAgain = true;
    return;
  }
  schedulePoll(0);
}

async function poll() {
  pollTimer = null;
  pollStarted = true;
  if (polling) {
    pollAgain = true;
    return;
  }
  polling = true;
  const pollProject = selected;
  const pollRepo = selectedRepo;
  let delay = 3000;
  try {
    const projectQuery = (issueRevision || hasSavedSelectedProject || pollProject)
      ? "&project=" + encodeURIComponent(pollProject) : "";
    const state = await api(
      "/api/state?after=" + lastMessage
      + "&issues=" + encodeURIComponent(issueRevision)
      + projectQuery
    );
    if (selectedRepo !== null && selectedRepo !== pollRepo) {
      pollAgain = true;
      return;
    }
    const activeRepo = typeof state.repo === "string" ? state.repo : (selectedRepo || "");
    if (selectedRepo === null && typeof state.repo === "string") {
      selectedRepo = state.repo;
      if (!draftHydrated && !messageField.value) restoreRepoDraft(selectedRepo);
      draftHydrated = true;
    }
    renderRepoEnvButton();
    for (const item of state.messages) {
      if (item.repo !== undefined && item.repo !== activeRepo) continue;
      queueMessage(item);
    }
    renderKubectlApprovals(state.kubectlApprovals || []);
    if (state.messages.length) {
      const latest = Number(state.messages[state.messages.length - 1].id);
      if (Number.isFinite(latest) && latest > lastMessage) lastMessage = latest;
    }
    const nextActivity = Array.isArray(state.streamActivity) ? state.streamActivity : [];
    const nextActivityKey = JSON.stringify(nextActivity);
    if (stream !== state.stream || nextActivityKey !== JSON.stringify(streamActivity)) {
      stream = state.stream;
      streamActivity = nextActivity;
      queueStream(stream, state.streamHtml, streamActivity);
    }
    if (typeof state.showThinking === "boolean") showThinking = state.showThinking;
    if (typeof state.showTools === "boolean") showTools = state.showTools;
    applyActivityVisibility();
    renderQueuedMessages(state.queuedMessages || []);
    const nextCoordinator = state.coordinator || {};
    const nextHeld = state.heldIssues || [];
    const tasksChanged = JSON.stringify(tasks) !== JSON.stringify(state.tasks)
      || nextHeld.length !== heldIssues.size || nextHeld.some((issue) => !heldIssues.has(issue));
    heldIssues = new Set(nextHeld);
    const choicesChanged = JSON.stringify([coordinator.models, coordinator.efforts])
      !== JSON.stringify([nextCoordinator.models, nextCoordinator.efforts]);
    const today = new Date().toDateString();
    const redrawIssues = tasksChanged || today !== issueDay;
    issueDay = today;
    tasks = state.tasks;
    if (tasksChanged) syncChatPreviews();
    workByRepo = state.workByRepo || {};
    repoWorkDetail = state.repoWorkDetail || {};
    repoAttention = state.repoAttention || {};
    if (initialCoordinatorAttention === null) {
      initialCoordinatorAttention = new Set(Object.values(repoAttention).flat().filter((token) => token.startsWith("turn:")));
    }
    if (state.appearance) applyAppearance(state.appearance);
    if (state.projects) {
      if (!issueRevision) {
        const preferred = (hasSavedSelectedProject || selected) ? selected : state.view;
        selected = selectableProject(state.projects, preferred);
      }
      updateProjects(state.projects, redrawIssues);
      issueRevision = state.issueRevision;
    } else if (redrawIssues) {
      renderPanes();
    }
    syncApproveButtons();
    updateRepoActivity(state.repoActivity, selectedRepo ?? activeRepo);
    syncProjectChipOrder();
    renderRepoButtons(state.buttons || [], selectedRepo ?? activeRepo);
    renderDiagramPanel(state.diagram || null, selectedRepo ?? activeRepo);
    const notice = byId("project-error");
    if (notice.textContent !== state.issueError) notice.textContent = state.issueError;
    notice.hidden = !state.issueError;
    coordinator = nextCoordinator;
    canInterrupt = state.canInterrupt;
    compacting = typeof state.compacting === "string" ? state.compacting : "";
    updateState = {
      updateAvailable: Boolean(state.updateAvailable),
      updateBuilding: Boolean(state.updateBuilding),
      updateState: typeof state.updateState === "string" ? state.updateState : "",
      draining: Boolean(state.draining),
      update: state.update || null,
      autoUpdate: state.autoUpdate !== false,
      updateAllowed: state.updateAllowed !== false,
    };
    if (choicesChanged || tasksChanged) renderCommands();
    showCoordinatorStatus();
    renderUpdateNotice();
    renderControlNotice(state.control || null);
    renderUsageAlert(state.usageAlert || null);
    checkServerVersion(state.version);
    byId("connection-error").hidden = true;
    byId("paused").hidden = !state.paused;
    byId("paused").textContent = state.paused ? "Dispatch paused. " + state.paused : "";
    showLogin(state);
    const nextAuthKey = JSON.stringify([
      Boolean(state.signedIn),
      state.login?.url || "",
      state.coordinator?.account || "",
      Boolean(state.busy),
      state.control?.state || "",
      state.control?.activeWork?.activeCount || 0,
    ]);
    if (nextAuthKey !== configAuthKey) {
      configAuthKey = nextAuthKey;
      if (configDialog.open) loadConfigState();
    } else if (!state.signedIn && configAuthKey === "") {
      configAuthKey = nextAuthKey;
    }
    delay = pollDelay(state, document.hidden);
  } catch {
    byId("connection-error").hidden = false;
  } finally {
    polling = false;
    if (pollAgain) {
      pollAgain = false;
      delay = 0;
    }
    schedulePoll(delay);
  }
}

async function submit(text, images = [], project = selected) {
  const errorField = byId("request-error");
  errorField.textContent = "";
  try {
    const result = await api("/api/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      body: JSON.stringify({text, project, images}),
    });
    if (typeof result.showThinking === "boolean") showThinking = result.showThinking;
    if (typeof result.showTools === "boolean") showTools = result.showTools;
    applyActivityVisibility();
    if (result.message && (result.message.repo === undefined || selectedRepo === null || result.message.repo === selectedRepo)) {
      queueMessage(result.message);
    }
    if (result.reply && (result.reply.repo === undefined || selectedRepo === null || result.reply.repo === selectedRepo)) {
      queueMessage(result.reply);
    } else if (result.queued && (result.queued.repo === undefined || selectedRepo === null || result.queued.repo === selectedRepo)) {
      if (!queuedMessages.some((item) => item.id === result.queued.id)) {
        renderQueuedMessages([...queuedMessages, result.queued]);
      }
    }
    wakePoll();
    return {ok: true, message: result.message || null, queued: result.queued || null};
  } catch (error) {
    errorField.textContent = error.message;
    return {ok: false, message: null};
  }
}

async function interruptTurn() {
  if (!canInterrupt || interrupt.disabled) return;
  interrupt.disabled = true;
  try {
    await submit("/interrupt");
  } finally {
    interrupt.disabled = false;
  }
}

document.addEventListener("pointermove", moveProjectPointerDrag);
document.addEventListener("pointerup", (event) => {
  if (dragCanceledByEscape) {
    dragCanceledByEscape = false;
    clearTimeout(suppressProjectClickTimer);
    suppressProjectClickTimer = setTimeout(() => {
      if (!projectDrag) suppressProjectClick = false;
    }, 0);
    return;
  }
  if (projectDrag && (event.pointerId ?? 0) === projectDrag.pointerId) {
    endProjectDrag(true);
  }
});
document.addEventListener("pointercancel", (event) => {
  if (projectDrag && (event.pointerId ?? 0) === projectDrag.pointerId) {
    endProjectDrag(false);
  }
});
globalThis.addEventListener?.("blur", () => {
  if (projectDrag) endProjectDrag(false);
});

repos.addEventListener("keydown", (event) => {
  if (event.altKey || event.ctrlKey || event.metaKey
      || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  const tabs = visibleProjectTabs();
  if (!tabs.length) return;
  const current = tabs.indexOf(event.target);
  if (current < 0) return;
  const offset = event.key === "ArrowLeft" ? -1 : 1;
  if (event.shiftKey && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
    const source = event.target;
    const group = projectChipGroup(source);
    const from = group.indexOf(source);
    const to = from + offset;
    if (from < 0) return;
    event.preventDefault();
    if (to >= 0 && to < group.length) saveChipOrder(group, source, to);
    return;
  }
  let index = (current + offset + tabs.length) % tabs.length;
  if (event.key === "Home") index = 0;
  if (event.key === "End") index = tabs.length - 1;
  event.preventDefault();
  selectProject(tabs[index].dataset.project || "", {focusComposer: false});
  tabs[index].focus({preventScroll: true});
});
const commands = [
  ["/run ", "Queue an ad-hoc Flash worker task"],
  ["/preview ", "Queue a walkthrough for review before merging"],
  ["/stats", "Show Flash vs. Hydrogen escalation stats"],
  ["/model ", "Choose the Antigravity model"],
  ["/new", "Start a fresh session for this repository"],
  ["/compact", "Compact the conversation context"],
  ["/status", "Show Antigravity usage and active work"],
  ["/mcp", "Show all coordinator and MCP tools"],
  ["/thinking", "Toggle thinking output visibility"],
  ["/show-thinking", "Toggle thinking output visibility"],
  ["/show-tools", "Toggle tool activity visibility"],
  ["/interrupt", "Stop the current Antigravity turn"],
  ["/login", "Sign in to Antigravity"],
  ["/continue", "Resume worker dispatch"],
  ["/retry ", "Re-queue a parked task"],
];
const history = [];
let historyIndex = 0;
let historyDraft = "";
let sending = false;
let commandOptions = [];
let activeOption = 0;
let dismissedDraft = null;

function matchingCommands() {
  const match = /^(\/[\w-]*)(?: +(\S*))?$/.exec(messageField.value.toLowerCase());
  if (!match) return [];
  const [, command, prefix] = match;
  if (prefix === undefined) return commands.filter(([value]) => value.startsWith(command));
  let options = [];
  if (command === "/model") options = Object.entries(coordinator.models || {});
  if (command === "/retry") {
    options = tasks.filter((task) => ["parked", "blocked", "finish_failed"].includes(task.phase))
      .map((task) => [task.issue, task.phase.replaceAll("_", " ")]);
  }
  return options.filter(([value]) => value.toLowerCase().startsWith(prefix))
    .map(([value, label]) => [command + " " + value, label === value ? "" : label]);
}

function hideCommands() {
  cancelElementMotion(commandList, ["transform", "opacity"]);
  commandList.hidden = true;
  messageField.removeAttribute("aria-activedescendant");
}

function highlightOption(index) {
  activeOption = (index + commandOptions.length) % commandOptions.length;
  for (const [index, option] of [...commandList.children].entries()) {
    option.setAttribute("aria-selected", index === activeOption);
  }
  const option = commandList.children[activeOption];
  messageField.setAttribute("aria-activedescendant", option.id);
  const top = option.offsetTop || 0;
  const bottom = top + (option.offsetHeight || 0);
  if (top < commandList.scrollTop) commandList.scrollTop = top;
  else if (bottom > commandList.scrollTop + commandList.clientHeight) {
    commandList.scrollTop = bottom - commandList.clientHeight;
  }
}

function renderCommands() {
  if (document.activeElement !== messageField || messageField.value === dismissedDraft) {
    hideCommands();
    return;
  }
  const previous = commandOptions[activeOption]?.[0];
  commandOptions = matchingCommands();
  if (!commandOptions.length) {
    hideCommands();
    return;
  }
  const rows = commandOptions.map(([value, description], index) => {
    const option = element("li");
    option.id = "command-option-" + index;
    option.setAttribute("role", "option");
    option.append(element("code", value.trimEnd()));
    if (description) option.append(element("span", description));
    option.addEventListener("mousedown", (event) => event.preventDefault());
    option.addEventListener("click", () => chooseCommand(index, true));
    return option;
  });
  const wasHidden = commandList.hidden;
  commandList.replaceChildren(...rows);
  commandList.hidden = false;
  highlightOption(Math.max(0, commandOptions.findIndex(([value]) => value === previous)));
  if (wasHidden) {
    springAnimate(commandList, [
      {opacity: 0, transform: "translateY(8px) scale(0.97)"},
      {opacity: 1, transform: "translateY(-2px) scale(1.01)", offset: 0.62},
      {opacity: 1, transform: "none"},
    ], {duration: 220}, null, ["transform", "opacity"]);
  }
}

function writeDraft(value, suggest = false) {
  messageField.value = value;
  messageField.setSelectionRange(value.length, value.length);
  storeRepoDraft(activeDraftKey(), value);
  dismissedDraft = suggest ? null : value;
  renderCommands();
}

function chooseCommand(index, run) {
  const [value] = commandOptions[index];
  const needsArgument = value.endsWith(" ");
  messageField.focus({preventScroll: true});
  writeDraft(value, needsArgument);
  if (run && !needsArgument) composer.requestSubmit();
}

function recallHistory(direction) {
  if (!history.length || messageField.selectionStart !== messageField.selectionEnd) return false;
  if (historyIndex === history.length) {
    if (direction > 0 || messageField.selectionStart !== 0) return false;
    historyDraft = messageField.value;
  }
  historyIndex = Math.min(history.length, Math.max(0, historyIndex + direction));
  writeDraft(history[historyIndex] ?? historyDraft);
  return true;
}

composer.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = messageField.value;
  const project = selected;
  const repo = repoForProject(project);
  const attachedPrompts = !text.trim().startsWith("/") ? armedButtonsFor(repo) : [];
  if (sending || (!text.trim() && !pendingImages.length && !attachedPrompts.length)) return;
  if (pendingImages.length && text.trim().startsWith("/")) {
    setComposerError("Images cannot be sent with slash commands.");
    return;
  }
  const outgoing = attachedPrompts.length
    ? attachedPrompts.map((btn) => btn.prompt).concat(text.trim() ? [text] : []).join("\n\n")
    : text;
  setComposerError("");
  sending = true;
  setSendStatus("Sending…");
  const accepted = [...pendingImages];
  let images = [];
  try {
    images = await Promise.all(accepted.map(imagePayload));
  } catch (error) {
    setComposerError(error.message);
    setSendStatus("");
    sending = false;
    return;
  }
  if (messageField.value === text) writeDraft("");
  const result = await submit(outgoing, images, project);
  if (result.ok) {
    if (text.trim()) {
      history.push(text);
      if (history.length > 100) history.shift();
      historyIndex = history.length;
    }
    if (attachedPrompts.length) {
      const set = armedButtons.get(repo);
      for (const btn of attachedPrompts) set?.delete(btn.label);
      renderRepoButtons(repoButtons, selectedRepo ?? repo);
    }
    clearAttachments(accepted);
  } else if (!messageField.value) {
    writeDraft(text);
  }
  setSendStatus("");
  sending = false;
  maybeAutoReload();
});

messageField.addEventListener("paste", (event) => {
  const items = [...(event.clipboardData?.items || [])];
  const files = items
    .filter((item) => item.kind === "file" && item.type.startsWith("image/"))
    .map((item) => item.getAsFile())
    .filter(Boolean);
  if (!files.length) return;
  event.preventDefault();
  for (const file of files) attachImage(file);
});

messageField.addEventListener("input", () => {
  historyIndex = history.length;
  dismissedDraft = null;
  storeRepoDraft(activeDraftKey(), messageField.value);
  renderCommands();
  maybeAutoReload();
});
messageField.addEventListener("focus", renderCommands);
messageField.addEventListener("pointerdown", () => messageField.classList.add("pointer-focus"));
messageField.addEventListener("blur", () => {
  messageField.classList.remove("pointer-focus");
  hideCommands();
});
messageField.addEventListener("keydown", (event) => {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.repeat && event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    return;
  }
  if (event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return;
  if (!commandList.hidden && ["Enter", "Tab"].includes(event.key)) {
    event.preventDefault();
    chooseCommand(activeOption, event.key === "Enter");
  } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
    const direction = event.key === "ArrowUp" ? -1 : 1;
    if (!commandList.hidden) {
      event.preventDefault();
      highlightOption(activeOption + direction);
    } else if (recallHistory(direction)) {
      event.preventDefault();
    }
  } else if (event.key === "Enter") {
    event.preventDefault();
    composer.requestSubmit();
  }
});
interrupt.addEventListener("click", interruptTurn);
byId("diagram-close").addEventListener("click", () => {
  if (currentDiagram) dismissedDiagrams.set(currentDiagram.repo, currentDiagram.updated);
  clearDiagramPanel(true);
});
byId("update-action").addEventListener("click", toggleDrain);
byId("update-permission")?.addEventListener("click", toggleUpdatePermission);
byId("reload-action").addEventListener("click", triggerReload);
byId("usage-notify-enable").addEventListener("click", async () => {
  const notifier = globalThis.Notification;
  if (typeof notifier !== "function" || typeof notifier.requestPermission !== "function") return;
  try {
    await notifier.requestPermission();
  } finally {
    renderUsageAlert(lastUsageAlert);
  }
});
configButton.addEventListener("click", openConfig);
byId("control-notice-config")?.addEventListener("click", openConfig);
byId("config-close").addEventListener("click", closeConfig);
byId("config-secret-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = byId("config-secret-name").value;
  const input = byId("config-secret-value");
  if (await mutateConfig({action: "set_coordinator_secret", name, value: input.value},
    byId("config-secret-feedback"), "Variable saved.")) input.value = "";
});
byId("config-secret-remove")?.addEventListener("click", () => {
  const input = byId("config-secret-name");
  if (input.reportValidity()) {
    mutateConfig({action: "delete_coordinator_secret", name: input.value},
      byId("config-secret-feedback"), "Variable removed.");
  }
});
byId("config-mcp-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = byId("config-mcp-template");
  const feedback = byId("config-mcp-feedback");
  let servers;
  try {
    servers = JSON.parse(input.value);
  } catch {
    feedback.textContent = "Enter valid JSON";
    feedback.dataset.error = "true";
    input.setAttribute("aria-invalid", "true");
    input.setAttribute("aria-describedby", "config-mcp-hint config-mcp-feedback");
    input.focus();
    return;
  }
  await mutateConfig({action: "set_custom_mcp_servers", servers}, feedback, "Servers saved.");
});
byId("config-mcp-template")?.addEventListener("input", (event) => {
  event.target.removeAttribute("aria-invalid");
  event.target.setAttribute("aria-describedby", "config-mcp-hint");
  byId("config-mcp-feedback").textContent = "";
});
configControlPause?.addEventListener("click", () => {
  mutateConfig(
    {action: "pause_symphony"},
    configControlFeedback,
    "Symphony paused. New turns and worker dispatches are held while active work finishes.",
  );
});
configControlResume?.addEventListener("click", () => {
  mutateConfig(
    {action: "resume_symphony"},
    configControlFeedback,
    "Symphony resumed.",
  );
});
configControlHardStop?.addEventListener("click", async () => {
  if (configPending) return;
  try {
    configData = await api("/api/config");
    renderConfigProviders();
  } catch {
    // Fall back to the last loaded snapshot if refresh fails.
  }
  openHardStopConfirmation();
});
hardStopCancel?.addEventListener("click", () => closeModal(hardStopDialog));
hardStopConfirm?.addEventListener("click", () => {
  closeModal(hardStopDialog);
  mutateConfig(
    {action: "hard_stop_symphony"},
    configControlFeedback,
    "Symphony hard stopped and paused.",
  );
});
bindAnimatedDialog(hardStopDialog, {backdropClose: true});
hardStopDialog?.addEventListener("close", () => {
  if (configDialog.open) configControlHardStop?.focus?.({preventScroll: true});
  maybeAutoReload();
});
configOpenCodeForm.addEventListener("submit", (event) => {
  event.preventDefault();
  mutateConfig(
    {action: "set_opencode_key", apiKey: configOpenCodeKey.value},
    configOpenCodeFeedback,
    "OpenCode Go API key saved.",
    true,
  );
});
configOpenCodeClear.addEventListener("click", () => {
  mutateConfig({action: "clear_opencode_key"}, configOpenCodeFeedback, "OpenCode Go API key removed.", true);
});
configAntigravitySignin.addEventListener("click", () => {
  mutateConfig({action: "antigravity_login"}, configAntigravityFeedback, "Open Google sign-in and paste the code below.");
});
configAntigravityCodeForm.addEventListener("submit", (event) => {
  event.preventDefault();
  mutateConfig(
    {action: "antigravity_complete_login", code: configAntigravityCode.value},
    configAntigravityFeedback,
    "Signed in to Antigravity.",
    true,
  );
});
configAntigravityCancel.addEventListener("click", () => {
  mutateConfig({action: "antigravity_cancel_login"}, configAntigravityFeedback, "Antigravity sign-in canceled.", true);
});
configAntigravitySignout.addEventListener("click", () => {
  mutateConfig({action: "antigravity_logout"}, configAntigravityFeedback, "Account removed.", true);
});
configAntigravityAccounts.addEventListener("change", () => {
  renderedRenameAccountId = "";
  mutateConfig(
    {action: "antigravity_select_account", accountId: configAntigravityAccounts.value},
    configAntigravityFeedback,
    "Active account changed.",
  );
});
configAntigravityRenameForm?.addEventListener("submit", (event) => {
  event.preventDefault();
  renderedRenameAccountId = "";
  mutateConfig(
    {
      action: "antigravity_rename_account",
      accountId: configAntigravityAccounts.value,
      name: configAntigravityName.value,
    },
    configAntigravityFeedback,
    "Account name saved.",
  );
});
configDialog.addEventListener("keydown", (event) => {
  if (event.key !== "Tab" || event.ctrlKey || event.altKey || event.metaKey) return;
  const controls = [...configDialog.querySelectorAll(
    "button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), a[href], [tabindex='0']"
  )].filter((control) => control.checkVisibility());
  const first = controls[0];
  const last = controls.at(-1);
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
});
bindAnimatedDialog(configDialog, {backdropClose: true});
configDialog.addEventListener("close", () => {
  if (configDialog.open) return;
  configRequest++;
  configDataRequest++;
  configOpenCodeKey.value = "";
  configAntigravityCode.value = "";
  byId("config-secret-value").value = "";
  configButton.setAttribute("aria-expanded", "false");
  configButton.focus({preventScroll: true});
  maybeAutoReload();
});
byId("issue-dialog")?.addEventListener("close", maybeAutoReload);
const imageDialog = byId("image-dialog");
byId("image-close")?.addEventListener("click", () => closeModal(imageDialog));
bindAnimatedDialog(imageDialog, {backdropClose: true});
imageDialog?.addEventListener("close", () => {
  const img = byId("image-dialog-img");
  if (img) img.src = "";
  imageTrigger?.focus?.({preventScroll: true});
  imageTrigger = null;
  maybeAutoReload();
});
bindBouncyDetails(document.querySelector?.(".diagram-source-wrap"));
backlogToggle.addEventListener("click", () => setPaneCollapsed("backlog", !backlogCollapsed));
queueToggle.addEventListener("click", () => setPaneCollapsed("queue", !queueCollapsed));
applyPaneState();
applyActivityVisibility();
function loadShortcuts() {
  let overrides = null;
  try {
    const raw = globalThis.localStorage?.getItem(SHORTCUTS_KEY);
    if (raw) overrides = JSON.parse(raw);
  } catch {
    overrides = null;
  }
  return typeof resolveShortcuts === "function" ? resolveShortcuts(overrides) : {...(overrides || {})};
}

function saveShortcuts(next) {
  shortcuts = typeof resolveShortcuts === "function" ? resolveShortcuts(next) : {...next};
  try {
    globalThis.localStorage?.setItem(SHORTCUTS_KEY, JSON.stringify(shortcuts));
  } catch {
    // Ignore storage unavailability.
  }
  renderShortcutTrigger();
}

function renderKeyCaps(container, binding) {
  if (!container) return;
  const parts = typeof formatShortcutParts === "function"
    ? formatShortcutParts(binding, isApplePlatform) : (binding ? [binding] : []);
  container.replaceChildren(...parts.map((label) => element("kbd", label)));
}

function renderShortcutTrigger() {
  if (!spotlightTriggerKeys) return;
  renderKeyCaps(spotlightTriggerKeys, shortcuts.spotlight || "Mod+K");
}

function buildSpotlightCatalog() {
  const items = [
    {
      id: "cmd-shortcuts", category: "Command", label: "Keyboard shortcuts",
      search: "keyboard shortcuts keybindings hotkeys", shortcutId: "shortcuts",
      run: () => openShortcutDialog(),
    },
    {
      id: "cmd-config", category: "Command", label: "Open Config",
      search: "config settings pause hard stop accounts opencode antigravity", shortcutId: "config",
      run: () => openConfig(),
    },
    {
      id: "cmd-new", category: "Command", label: "New coordinator session",
      search: "new session reset /new",
      run: () => submit("/new"),
    },
    {
      id: "cmd-compact", category: "Command", label: "Compact context",
      search: "compact context /compact",
      run: () => submit("/compact"),
    },
    {
      id: "cmd-toggle-backlog", category: "Command",
      label: backlogCollapsed ? "Expand Backlog panel" : "Collapse Backlog panel",
      search: "toggle backlog panel sidebar", shortcutId: "toggle-backlog",
      run: () => setPaneCollapsed("backlog", !backlogCollapsed),
    },
    {
      id: "cmd-toggle-queue", category: "Command",
      label: queueCollapsed ? "Expand Queue panel" : "Collapse Queue panel",
      search: "toggle queue panel sidebar", shortcutId: "toggle-queue",
      run: () => setPaneCollapsed("queue", !queueCollapsed),
    },
    {
      id: "cmd-focus-composer", category: "Command", label: "Focus message composer",
      search: "focus composer message chat input", shortcutId: "focus-composer",
      run: () => messageField.focus({preventScroll: true}),
    },
    {
      id: "proj-all", category: "Project", label: "Switch to All repositories",
      meta: selected === "" ? "Current" : "",
      search: "switch project all repositories global",
      run: () => selectProject("", {focusComposer: true}),
    },
  ];
  for (const project of currentProjects) {
    items.push({
      id: "proj-" + project.id,
      category: "Project",
      label: "Switch to " + project.name,
      meta: project.id === selected ? "Current" : (project.repo || ""),
      search: ["switch project", project.name, project.repo || ""].join(" "),
      run: () => selectProject(project.id, {focusComposer: true}),
    });
  }
  const activeTaskIds = new Set(tasks.filter((t) => activeWorkerPhases.has(t.phase)).map((t) => t.issue));
  const candidateIssues = (issueCache.get(selected) || issueCache.get("") || [])
    .filter((issue) => ["Backlog", "Unsure"].includes(issue.state?.name) && !activeTaskIds.has(issue.identifier));
  for (const issue of candidateIssues) {
    items.push({
      id: "start-" + issue.identifier,
      category: "Start issue",
      label: "Start " + issue.identifier + " — " + issue.title,
      meta: issue.project || issue.state?.name || "",
      search: ["start issue todo dispatch", issue.identifier, issue.title, issue.project || ""].join(" "),
      keepOpenOnError: true,
      run: () => startIssueFromSpotlight(issue),
    });
  }
  return items;
}

async function startIssueFromSpotlight(issue) {
  try {
    await api("/api/issue-status", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      body: JSON.stringify({issue: issue.identifier, state: "Todo"}),
    });
    closeSpotlight(true);
    wakePoll();
  } catch (error) {
    if (spotlightError) {
      spotlightError.textContent = "Could not start " + issue.identifier + ": " + error.message;
      spotlightError.hidden = false;
    }
  }
}

function setActiveSpotlight(index) {
  const options = [...(spotlightResults?.querySelectorAll?.(".spotlight-option") || [])];
  if (!options.length) {
    activeSpotlightIndex = -1;
    spotlightInput?.removeAttribute?.("aria-activedescendant");
    return;
  }
  activeSpotlightIndex = (index + options.length) % options.length;
  options.forEach((opt, i) => {
    const active = i === activeSpotlightIndex;
    opt.classList.toggle("active", active);
    opt.setAttribute("aria-selected", active ? "true" : "false");
  });
  const chosen = options[activeSpotlightIndex];
  spotlightInput?.setAttribute?.("aria-activedescendant", chosen.id);
  const top = chosen.offsetTop || 0;
  const bottom = top + (chosen.offsetHeight || 0);
  if (spotlightResults && top < spotlightResults.scrollTop) spotlightResults.scrollTop = top;
  else if (spotlightResults && bottom > spotlightResults.scrollTop + spotlightResults.clientHeight) {
    spotlightResults.scrollTop = bottom - spotlightResults.clientHeight;
  }
}

function renderSpotlightResults() {
  if (!spotlightResults || !spotlightInput) return;
  const query = spotlightInput.value.trim().toLowerCase();
  const catalog = buildSpotlightCatalog();
  spotlightItems = query
    ? catalog.filter((item) => (item.label + " " + item.category + " " + (item.meta || "") + " " + (item.search || "")).toLowerCase().includes(query))
    : catalog;
  const nodes = spotlightItems.map((item, index) => {
    const row = element("div", "", "spotlight-option");
    row.id = "spotlight-opt-" + index;
    row.setAttribute("role", "option");
    row.setAttribute("aria-selected", "false");
    const mainSpan = element("span", "", "spotlight-option-main");
    mainSpan.append(
      element("span", item.category, "spotlight-option-category"),
      element("span", item.label, "spotlight-option-label"),
    );
    row.append(mainSpan);
    if (item.shortcutId && shortcuts[item.shortcutId]) {
      const keys = element("span", "", "shortcut-keys spotlight-shortcut");
      renderKeyCaps(keys, shortcuts[item.shortcutId]);
      row.append(keys);
    } else if (item.meta) {
      row.append(element("span", item.meta, "spotlight-option-meta"));
    }
    row.addEventListener("mousedown", (event) => event.preventDefault());
    row.addEventListener("mousemove", () => setActiveSpotlight(index));
    row.addEventListener("click", () => activateSpotlightItem(index));
    return row;
  });
  spotlightResults.replaceChildren(...nodes);
  if (spotlightEmpty) spotlightEmpty.hidden = spotlightItems.length > 0;
  if (spotlightStatus) {
    spotlightStatus.textContent = spotlightItems.length === 1
      ? "1 result available" : spotlightItems.length + " results available";
  }
  setActiveSpotlight(spotlightItems.length ? 0 : -1);
}

function activateSpotlightItem(index) {
  const item = spotlightItems[index];
  if (!item) return;
  if (spotlightError) {
    spotlightError.textContent = "";
    spotlightError.hidden = true;
  }
  if (!item.keepOpenOnError) closeSpotlight(false);
  item.run();
}

function openSpotlight() {
  if (!spotlightDialog || !spotlightInput) return;
  if (shortcutDialog?.open) closeModal(shortcutDialog, {immediate: true});
  spotlightReturnFocus = document.activeElement || spotlightTrigger;
  if (spotlightError) {
    spotlightError.textContent = "";
    spotlightError.hidden = true;
  }
  spotlightInput.value = "";
  openModal(spotlightDialog);
  spotlightTrigger?.setAttribute?.("aria-expanded", "true");
  spotlightInput.setAttribute("aria-expanded", "true");
  renderSpotlightResults();
  spotlightInput.focus?.({preventScroll: true});
}

function closeSpotlight(restoreFocus = true, immediate = false) {
  if (!spotlightDialog?.open) return;
  if (!restoreFocus) spotlightReturnFocus = null;
  closeModal(spotlightDialog, {immediate});
}

function setShortcutFeedback(text, isError = false) {
  if (!shortcutFeedback) return;
  shortcutFeedback.textContent = text;
  shortcutFeedback.dataset.error = isError ? "true" : "";
  shortcutFeedback.hidden = !text;
}

function renderShortcutList() {
  if (!shortcutList) return;
  const rows = SHORTCUT_DEFINITIONS.map((def) => {
    const row = element("div", "", "shortcut-row");
    const label = element("span", def.label, "shortcut-label");
    const right = element("div", "", "shortcut-row-controls");
    const keys = element("span", "", "shortcut-keys");
    renderKeyCaps(keys, shortcuts[def.id] || "");
    const btn = element("button", recordingShortcutId === def.id ? "Press keys…" : "Change", "shortcut-edit-btn");
    btn.type = "button";
    btn.dataset.shortcutId = def.id;
    btn.setAttribute("aria-pressed", String(recordingShortcutId === def.id));
    btn.addEventListener("click", () => {
      recordingShortcutId = recordingShortcutId === def.id ? "" : def.id;
      setShortcutFeedback(
        recordingShortcutId ? "Press a new shortcut for " + def.label + " (Esc to cancel)." : "",
        false,
      );
      renderShortcutList();
    });
    right.append(keys, btn);
    row.append(label, right);
    return row;
  });
  shortcutList.replaceChildren(...rows);
}

function openShortcutDialog() {
  if (!shortcutDialog) return;
  shortcutReturnFocus = spotlightDialog?.open
    ? spotlightTrigger : (document.activeElement || spotlightTrigger);
  closeSpotlight(false, true);
  recordingShortcutId = "";
  setShortcutFeedback("");
  renderShortcutList();
  openModal(shortcutDialog);
  shortcutClose?.focus?.({preventScroll: true});
}

function stepSelectedProject(direction) {
  const tabs = visibleProjectTabs();
  if (!tabs.length) return;
  const currentIndex = tabs.findIndex((tab) => tab.dataset.project === selected);
  const base = currentIndex >= 0 ? currentIndex : 0;
  const nextIndex = (base + direction + tabs.length) % tabs.length;
  const inProjectBar = repos.contains(document.activeElement);
  selectProject(tabs[nextIndex].dataset.project || "", {focusComposer: !inProjectBar});
  if (inProjectBar) repos.querySelector('[aria-selected="true"]')?.focus({preventScroll: true});
}

function runShortcutAction(id) {
  if (id === "spotlight") {
    if (spotlightDialog?.open) closeSpotlight(true);
    else openSpotlight();
  } else if (id === "shortcuts") {
    openShortcutDialog();
  } else if (id === "config") {
    openConfig();
  } else if (id === "toggle-backlog") {
    setPaneCollapsed("backlog", !backlogCollapsed);
  } else if (id === "toggle-queue") {
    setPaneCollapsed("queue", !queueCollapsed);
  } else if (id === "focus-composer") {
    messageField.focus({preventScroll: true});
  } else if (id === "prev-project") {
    stepSelectedProject(-1);
  } else if (id === "next-project") {
    stepSelectedProject(1);
  } else if (id === "edit-queued") {
    if (queuedMessages.length) startEditingQueued(queuedMessages[queuedMessages.length - 1]);
  }
}

async function saveAppearanceChange(patch) {
  applyAppearance({...appearanceState, ...patch});
  if (configAppearanceFeedback) {
    configAppearanceFeedback.textContent = "Saving…";
    configAppearanceFeedback.dataset.error = "";
  }
  try {
    const result = await api("/api/config", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Symphony": "1"},
      signal: AbortSignal.timeout(10000),
      body: JSON.stringify({action: "set_appearance", ...patch}),
    });
    configData = result;
    if (result?.appearance) applyAppearance(result.appearance);
    if (configAppearanceFeedback) configAppearanceFeedback.textContent = "Appearance saved.";
  } catch (error) {
    if (configAppearanceFeedback) {
      configAppearanceFeedback.textContent = error.message || "Could not save appearance.";
      configAppearanceFeedback.dataset.error = "true";
    }
  }
}

configAppearanceTimestamps?.addEventListener("change", () => {
  springPop(configAppearanceTimestamps.closest?.(".config-toggle-row") || configAppearanceTimestamps, {scale: 1.03, duration: 220});
  saveAppearanceChange({showTimestamps: Boolean(configAppearanceTimestamps.checked)});
});
configAppearanceTheme?.addEventListener("change", () => {
  springPop(configAppearanceTheme, {scale: 1.03, duration: 220});
  saveAppearanceChange({theme: configAppearanceTheme.value});
});
configAppearanceSyntaxTheme?.addEventListener("change", () => {
  saveAppearanceChange({syntaxTheme: configAppearanceSyntaxTheme.value});
});
configAutoUpdate?.addEventListener("change", () => {
  mutateConfig({action: "set_auto_update", autoUpdate: configAutoUpdate.checked},
    byId("config-updates-feedback"), "Update setting saved.");
});

byId("copy-context-btn")?.addEventListener("click", () => {
  summarizeAndCopyContext(byId("copy-context-btn"), null);
});

spotlightTrigger?.addEventListener("click", openSpotlight);
spotlightInput?.addEventListener("input", renderSpotlightResults);
spotlightInput?.addEventListener("keydown", (event) => {
  if (event.key === "ArrowDown" && spotlightItems.length) {
    event.preventDefault();
    setActiveSpotlight(activeSpotlightIndex + 1);
  } else if (event.key === "ArrowUp" && spotlightItems.length) {
    event.preventDefault();
    setActiveSpotlight(activeSpotlightIndex - 1);
  } else if (event.key === "Enter" && activeSpotlightIndex >= 0) {
    event.preventDefault();
    activateSpotlightItem(activeSpotlightIndex);
  } else if (event.key === "Escape") {
    event.preventDefault();
    closeSpotlight(true);
  }
});
bindAnimatedDialog(spotlightDialog, {backdropClose: true});
spotlightDialog?.addEventListener("close", () => {
  spotlightTrigger?.setAttribute?.("aria-expanded", "false");
  spotlightInput?.setAttribute?.("aria-expanded", "false");
  if (spotlightReturnFocus && typeof spotlightReturnFocus.focus === "function") {
    spotlightReturnFocus.focus({preventScroll: true});
  }
  spotlightReturnFocus = null;
  maybeAutoReload();
});
shortcutClose?.addEventListener("click", () => closeModal(shortcutDialog));
shortcutReset?.addEventListener("click", () => {
  recordingShortcutId = "";
  saveShortcuts(typeof DEFAULT_SHORTCUTS === "object" ? DEFAULT_SHORTCUTS : {});
  setShortcutFeedback("Keyboard shortcuts reset to defaults.");
  renderShortcutList();
});
bindAnimatedDialog(shortcutDialog, {backdropClose: true, canCancel: () => !recordingShortcutId});
shortcutDialog?.addEventListener("close", () => {
  recordingShortcutId = "";
  if (shortcutReturnFocus && typeof shortcutReturnFocus.focus === "function") {
    shortcutReturnFocus.focus({preventScroll: true});
  }
  shortcutReturnFocus = null;
  maybeAutoReload();
});
renderShortcutTrigger();

document.addEventListener("keydown", (event) => {
  if (projectDrag && event.key === "Escape") {
    event.preventDefault();
    endProjectDrag(false, {fromEscape: true});
    return;
  }
  if (recordingShortcutId && shortcutDialog?.open) {
    if (event.key === "Escape") {
      event.preventDefault();
      recordingShortcutId = "";
      setShortcutFeedback("Shortcut edit canceled.");
      renderShortcutList();
      return;
    }
    const combo = typeof shortcutFromEvent === "function" ? shortcutFromEvent(event) : "";
    if (!combo) return;
    event.preventDefault();
    const conflict = SHORTCUT_DEFINITIONS.find((def) => def.id !== recordingShortcutId && shortcuts[def.id] === combo);
    if (conflict) {
      setShortcutFeedback(combo + " is already assigned to " + conflict.label + ".", true);
      return;
    }
    const targetDef = SHORTCUT_DEFINITIONS.find((def) => def.id === recordingShortcutId);
    saveShortcuts({...shortcuts, [recordingShortcutId]: combo});
    recordingShortcutId = "";
    setShortcutFeedback((targetDef?.label || "Shortcut") + " updated to " + combo + ".");
    renderShortcutList();
    return;
  }
  if (typeof shortcutMatchesEvent === "function" && shortcutMatchesEvent(shortcuts.spotlight, event)) {
    event.preventDefault();
    runShortcutAction("spotlight");
    return;
  }
  if (document.querySelector("dialog[open]")) return;
  if (typeof shortcutMatchesEvent === "function") {
    const editable = event.target && typeof event.target.closest === "function"
      && Boolean(event.target.closest("input, textarea, select, [contenteditable]:not([contenteditable='false'])"));
    for (const def of SHORTCUT_DEFINITIONS) {
      if (def.id === "spotlight") continue;
      if (shortcutMatchesEvent(shortcuts[def.id], event)) {
        if (editable && !event.altKey && !event.ctrlKey && !event.metaKey) continue;
        event.preventDefault();
        runShortcutAction(def.id);
        return;
      }
    }
  }
  if (event.key !== "Escape" || event.defaultPrevented || event.repeat || event.isComposing
      || event.keyCode === 229 || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return;
  if (commandList.hidden) return;
  dismissedDraft = messageField.value;
  hideCommands();
  event.preventDefault();
});

setInterval(() => {
  for (const pill of document.querySelectorAll("[data-stage-start]")) updateStagePill(pill);
}, 30000);
