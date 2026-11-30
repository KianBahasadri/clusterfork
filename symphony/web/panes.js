const BACKLOG_GROUPS = ["Unsure", "Backlog"];
const STATUS_GROUPS = ["Todo", "In Progress", "Done", "Canceled", "Duplicate"];

function pollDelay(state, hidden) {
  if (state.messages.length === 200) return 0;
  if (hidden) return 2000;
  if (state.busy || state.canInterrupt || state.stream || (state.streamActivity && state.streamActivity.length)) return 200;
  return 1000;
}

function issueOrder(a, b) {
  return (a.priority || 5) - (b.priority || 5)
    || a.identifier.localeCompare(b.identifier, undefined, {numeric: true});
}

function completedOrder(a, b) {
  return (Date.parse(b.completedAt) || 0) - (Date.parse(a.completedAt) || 0)
    || a.identifier.localeCompare(b.identifier, undefined, {numeric: true});
}

function canceledOrder(a, b) {
  return (Date.parse(b.canceledAt || b.updatedAt) || 0) - (Date.parse(a.canceledAt || a.updatedAt) || 0)
    || a.identifier.localeCompare(b.identifier, undefined, {numeric: true});
}

function issueGroupOrder(name) {
  if (name === "Done") return completedOrder;
  if (name === "Canceled" || name === "Duplicate") return canceledOrder;
  return issueOrder;
}

function selectableProject(projects, selected) {
  return selected && projects.some((project) => project.id === selected) ? selected : "";
}

function isPausedProject(project) {
  const name = String(project?.status?.name || "").trim().toLowerCase();
  const type = String(project?.status?.type || "").trim().toLowerCase();
  return name === "paused" || type === "paused";
}

function isPromotedProject(project, attention) {
  if (!attention || isPausedProject(project)) return false;
  const repo = project?.repo || "";
  if (!repo) return false;
  const work = attention.workByRepo?.[repo];
  if (work === "working" || work === "stopped" || work === "waiting") return true;
  const unread = attention.unreadRepos;
  if (typeof unread?.has === "function") return unread.has(repo);
  if (Array.isArray(unread)) return unread.includes(repo);
  return Boolean(unread && unread[repo]);
}

function projectChipStatusBucket(project, attention) {
  if (!attention || isPausedProject(project)) return "idle";
  const repo = project?.repo || "";
  if (!repo) return "idle";
  const work = attention.workByRepo?.[repo];
  if (work === "stopped") return "stopped";
  if (work === "working") return "working";
  if (work === "waiting") return "waiting";
  const unread = attention.unreadRepos;
  const hasUnread = typeof unread?.has === "function"
    ? unread.has(repo)
    : Array.isArray(unread) ? unread.includes(repo) : Boolean(unread && unread[repo]);
  return hasUnread ? "unread" : "idle";
}

function applyProjectStatusTriggers(projects, savedOrder, prevStatuses, nextStatuses) {
  const active = projects.filter((project) => !isPausedProject(project));
  const paused = projects.filter((project) => isPausedProject(project));
  const orderedActive = orderProjects(active, savedOrder).active.map((project) => project.id);
  const orderedPaused = orderProjects(paused, savedOrder).paused.map((project) => project.id);
  const current = [...orderedActive];
  let changed = false;
  for (const project of active) {
    const id = project.id;
    const prev = prevStatuses?.get ? prevStatuses.get(id) : prevStatuses?.[id];
    const next = nextStatuses?.get ? nextStatuses.get(id) : nextStatuses?.[id];
    if (!prev || !next || prev === next) continue;
    const index = current.indexOf(id);
    if (index < 0) continue;
    current.splice(index, 1);
    if (next !== "idle") {
      // Newly active/attention/error chip moves to the front.
      current.unshift(id);
    } else {
      // Newly sleeping chip moves right after currently non-idle active chips.
      let insertAt = 0;
      while (insertAt < current.length) {
        const otherStatus = nextStatuses?.get ? nextStatuses.get(current[insertAt]) : nextStatuses?.[current[insertAt]];
        if (otherStatus && otherStatus !== "idle") insertAt += 1;
        else break;
      }
      current.splice(insertAt, 0, id);
    }
    changed = true;
  }
  return {order: [...current, ...orderedPaused], changed};
}

function orderProjects(projects, savedOrder = [], attention = null) {
  const rank = new Map();
  if (Array.isArray(savedOrder)) {
    savedOrder.forEach((id, index) => {
      if (typeof id === "string" && id && !rank.has(id)) rank.set(id, index);
    });
  }
  const sortGroup = (items, promote) => items
    .map((project, index) => ({
      project,
      index,
      promoted: promote && isPromotedProject(project, attention) ? 0 : 1,
      saved: rank.has(project.id) ? rank.get(project.id) : Infinity,
    }))
    .toSorted((a, b) => a.promoted - b.promoted || a.saved - b.saved || a.index - b.index)
    .map((entry) => entry.project);
  return {
    active: sortGroup(projects.filter((project) => !isPausedProject(project)), true),
    paused: sortGroup(projects.filter((project) => isPausedProject(project)), false),
  };
}

function partitionIssues(rows) {
  const backlogGroups = BACKLOG_GROUPS.map((name) => ({
    name,
    issues: rows.filter((issue) => issue.state.name === name).toSorted(issueOrder),
  }));
  const unsure = backlogGroups[0].issues;
  const backlog = backlogGroups[1].issues;
  const groups = STATUS_GROUPS.map((name) => ({
    name,
    issues: rows.filter((issue) => issue.state.name === name).toSorted(issueGroupOrder(name)),
  }));
  return {unsure, backlog, backlogGroups, groups};
}

function formatDuration(milliseconds) {
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return "Unavailable";
  const seconds = Math.floor(milliseconds / 1000);
  if (seconds < 60) return seconds + "s";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return minutes + "m";
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return hours + "h " + (minutes % 60) + "m";
  return Math.floor(hours / 24) + "d " + (hours % 24) + "h";
}

function formatSeconds(seconds) {
  return Number.isFinite(seconds) ? formatDuration(seconds * 1000) : "Unavailable";
}

function stageDuration(startedAt, now = Date.now()) {
  const started = Date.parse(startedAt);
  return Number.isFinite(started) ? formatDuration(Math.max(0, now - started)) : "Unavailable";
}

function updateStagePill(pill, now = Date.now()) {
  const duration = stageDuration(pill.dataset.stageStart, now);
  const coverage = pill.dataset.stageCoverage || "complete";
  pill.lastChild.textContent = duration;
  pill.title = (pill.dataset.stageName || "Current stage") + " duration: " + duration
    + (coverage === "complete" ? "" : " · " + (pill.dataset.stageReason || coverage + " history"));
}

function nextIssueTab(tabs, current, key) {
  const index = tabs.indexOf(current);
  if (index < 0) return "";
  if (key === "Home") return tabs[0];
  if (key === "End") return tabs[tabs.length - 1];
  if (key === "ArrowLeft") return tabs[(index - 1 + tabs.length) % tabs.length];
  if (key === "ArrowRight") return tabs[(index + 1) % tabs.length];
  return "";
}

function executionNeedsLoad(tab, issue) {
  return tab === "execution" && Boolean(issue);
}

function executionShouldRefresh(open, tab, issue) {
  return Boolean(open && tab === "execution" && issue);
}

function executionRequestCurrent(request, expected, tab, open, identifier, currentIdentifier) {
  return request === expected && tab === "execution" && Boolean(open) && identifier === currentIdentifier;
}

function childPath(root, node) {
  const path = [];
  while (node && node !== root) {
    if (!node.parentNode) return null;
    path.unshift(Array.prototype.indexOf.call(node.parentNode.childNodes, node));
    node = node.parentNode;
  }
  return node === root ? path : null;
}

function childAtPath(root, path) {
  let node = root;
  for (const index of path || []) {
    node = node?.childNodes?.[index];
    if (!node) return null;
  }
  return node;
}

function executionViewKey(node, index, prefix) {
  return node?.dataset?.viewKey || prefix + ":" + index;
}

function executionViewAnchor(root, node) {
  const elementNode = node?.nodeType === 3 ? node.parentElement : node;
  const keyed = elementNode?.closest?.("[data-view-key]");
  if (!keyed || keyed === root || !root.contains(keyed)) return null;
  return {key: keyed.dataset.viewKey, path: childPath(keyed, node)};
}

function executionKeyedNode(root, key) {
  if (!key) return null;
  return [...root.querySelectorAll("[data-view-key]")]
    .find((item) => item.dataset.viewKey === key) || null;
}

function executionNodeAt(root, path, anchor) {
  if (anchor?.key) {
    if (!Array.isArray(anchor.path)) return null;
    return childAtPath(executionKeyedNode(root, anchor.key), anchor.path);
  }
  return childAtPath(root, path);
}

function captureExecutionView(panel, scrollContainer, selection = null, activeElement = null) {
  const state = {
    details: {},
    logs: {},
    scrollTop: scrollContainer?.scrollTop || 0,
    focus: childPath(panel, activeElement),
    focusAnchor: executionViewAnchor(panel, activeElement),
    selection: null,
  };
  [...panel.querySelectorAll("details")].forEach((item, index) => {
    state.details[executionViewKey(item, index, "details")] = Boolean(item.open && item.dataset?.closing !== "true");
  });
  [...panel.querySelectorAll(".execution-log")].forEach((item, index) => {
    state.logs[executionViewKey(item, index, "log")] = item.scrollTop;
  });
  if (selection?.rangeCount && panel.contains(selection.anchorNode) && panel.contains(selection.focusNode)) {
    const range = selection.getRangeAt(0);
    state.selection = {
      anchor: childPath(panel, range.startContainer),
      anchorOffset: range.startOffset,
      anchorAnchor: executionViewAnchor(panel, range.startContainer),
      focus: childPath(panel, range.endContainer),
      focusOffset: range.endOffset,
      focusAnchor: executionViewAnchor(panel, range.endContainer),
    };
  }
  return state;
}

function restoreExecutionView(panel, state, scrollContainer, selection = null) {
  if (!state) return;
  [...panel.querySelectorAll("details")].forEach((item, index) => {
    const key = executionViewKey(item, index, "details");
    if (state.details && Object.hasOwn(state.details, key)) item.open = state.details[key];
  });
  [...panel.querySelectorAll(".execution-log")].forEach((item, index) => {
    const key = executionViewKey(item, index, "log");
    if (state.logs && Object.hasOwn(state.logs, key)) item.scrollTop = state.logs[key];
  });
  if (scrollContainer) scrollContainer.scrollTop = state.scrollTop;
  const focus = executionNodeAt(panel, state.focus, state.focusAnchor);
  if (focus?.focus) focus.focus({preventScroll: true});
  if (state.selection && selection) {
    try {
      const anchor = executionNodeAt(panel, state.selection.anchor, state.selection.anchorAnchor);
      const end = executionNodeAt(panel, state.selection.focus, state.selection.focusAnchor);
      if (anchor && end) {
        const range = document.createRange();
        range.setStart(anchor, state.selection.anchorOffset);
        range.setEnd(end, state.selection.focusOffset);
        selection.removeAllRanges();
        selection.addRange(range);
      }
    } catch {
      // The refreshed content may no longer contain the old selection offsets.
    }
  }
}

function executionAttemptTotal(worker, unavailable) {
  if (unavailable) {
    return {value: "Unavailable", detail: "Execution records are unavailable."};
  }
  if (worker?.coverage === "recorded") {
    return {value: String(worker.attemptCount || 0), detail: "Retained attempt records"};
  }
  if (worker?.coverage === "not_started") {
    return {value: "0", detail: "No worker attempts have started."};
  }
  return {value: "Not recorded", detail: "No worker attempt records were captured."};
}

const DEFAULT_SHORTCUTS = {
  spotlight: "Mod+K",
  shortcuts: "Alt+/",
  config: "Alt+,",
  "toggle-backlog": "Alt+[",
  "toggle-queue": "Alt+]",
  "focus-composer": "Alt+L",
  "prev-project": "Alt+ArrowLeft",
  "next-project": "Alt+ArrowRight",
  "edit-queued": "Alt+E",
};

function normalizeShortcutKey(key) {
  if (!key || typeof key !== "string") return "";
  if (key === " ") return "Space";
  if (key.length === 1) return key.toUpperCase();
  const allowed = new Set([
    "Escape", "Enter", "Tab", "Backspace", "Delete", "Space",
    "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End",
    "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12",
  ]);
  return allowed.has(key) ? key : "";
}

function shortcutFromEvent(event) {
  if (!event || event.isComposing) return "";
  if (["Control", "Meta", "Alt", "Shift"].includes(event.key)) return "";
  const key = normalizeShortcutKey(event.key);
  if (!key) return "";
  const isFn = /^F(?:[1-9]|1[0-2])$/.test(key);
  const hasMod = Boolean(event.ctrlKey || event.metaKey);
  const hasAlt = Boolean(event.altKey);
  if (!hasMod && !hasAlt && !isFn) return "";
  const parts = [];
  if (hasMod) parts.push("Mod");
  if (hasAlt) parts.push("Alt");
  if (event.shiftKey && (key.length > 1 || /[A-Z]/.test(key))) parts.push("Shift");
  parts.push(key);
  return parts.join("+");
}

function shortcutMatchesEvent(binding, event) {
  if (!binding || typeof binding !== "string" || !event || event.isComposing) return false;
  const tokens = binding.split("+").filter(Boolean);
  if (!tokens.length) return false;
  const key = tokens[tokens.length - 1];
  const mods = new Set(tokens.slice(0, -1));
  const wantMod = mods.has("Mod");
  const wantAlt = mods.has("Alt");
  const wantShift = mods.has("Shift");
  const hasMod = Boolean(event.ctrlKey || event.metaKey);
  if (hasMod !== wantMod || Boolean(event.altKey) !== wantAlt) return false;
  const eventKey = normalizeShortcutKey(event.key);
  if (eventKey !== key) return false;
  // For punctuation keys like "/" or ",", Shift may differ across layouts; only enforce Shift for letters/named keys.
  if (key.length > 1 || /[A-Z]/.test(key)) {
    if (Boolean(event.shiftKey) !== wantShift) return false;
  }
  return true;
}

function formatShortcutParts(binding, isApple = false) {
  if (!binding || typeof binding !== "string") return [];
  return binding.split("+").filter(Boolean).map((part) => {
    if (part === "Mod") return isApple ? "⌘" : "Ctrl";
    if (part === "Alt") return isApple ? "⌥" : "Alt";
    if (part === "Shift") return isApple ? "⇧" : "Shift";
    return part;
  });
}

function resolveShortcuts(overrides) {
  const result = {...DEFAULT_SHORTCUTS};
  if (overrides && typeof overrides === "object") {
    for (const [id, value] of Object.entries(overrides)) {
      if (Object.hasOwn(DEFAULT_SHORTCUTS, id) && typeof value === "string" && value.trim()) {
        result[id] = value.trim();
      }
    }
  }
  return result;
}
