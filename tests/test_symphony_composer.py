"""Exercise the real composer submit listener with controlled encoding delays."""

import json
from pathlib import Path
import shutil
import subprocess
import unittest


SCRIPT = r"""
const fs = require("fs");
const vm = require("vm");

class FakeNode {
  constructor(tag = "div", id = "") {
    this.tag = tag;
    this.id = id;
    this.listeners = {};
    this.children = [];
    this.classList = {add() {}, remove() {}};
    this.style = {setProperty() {}};
    this.dataset = {};
    this.hidden = false;
    this.value = "";
    this.textContent = "";
    this.className = "";
    this.title = "";
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.selectionStart = 0;
    this.selectionEnd = 0;
    this.disabled = false;
  }
  addEventListener(type, handler) {
    (this.listeners[type] ||= []).push(handler);
  }
  append(...nodes) { this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this[name] = String(value); }
  removeAttribute(name) { delete this[name]; }
  getAttribute(name) { return this[name]; }
  toggleAttribute(name, force) { if (force) this[name] = ""; else delete this[name]; }
  closest() { return new FakeNode("aside"); }
  focus() {}
  setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
  requestSubmit() {}
}

const nodes = new Map();
const document = {
  activeElement: null,
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, new FakeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return new FakeNode(tag); },
  createElementNS(_namespace, tag) { return new FakeNode(tag); },
  querySelector(selector) {
    if (selector !== "main") return null;
    if (!nodes.has("main")) nodes.set("main", new FakeNode("main", "main"));
    return nodes.get("main");
  },
  querySelectorAll() { return []; },
  addEventListener() {},
};

const revoked = [];
let sequence = 0;
const URL = {
  createObjectURL() { return "blob:fixture-" + (++sequence); },
  revokeObjectURL(url) { revoked.push(url); },
};
const sent = [];
let failNext = false;
let nextId = 0;
let holdNext = false;
let releasePost = null;
const fetch = async (_path, options) => {
  if (failNext) {
    failNext = false;
    return {ok: false, json: async () => ({error: "Fixture rejected the message."})};
  }
  if (holdNext) {
    holdNext = false;
    await new Promise((resolve) => { releasePost = resolve; });
  }
  const body = JSON.parse(options.body);
  sent.push(body);
  return {ok: true, json: async () => ({message: {
    id: ++nextId, role: "user", text: body.text, images: body.images || [],
  }})};
};
const context = vm.createContext({
  document, URL, fetch, console,
  setInterval: () => 0, setTimeout, clearTimeout,
  __encoders: [],
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(
  "imagePayload = () => new Promise((resolve) => __encoders.push(resolve));",
  context,
);

const run = (code) => vm.runInContext(code, context);
const handler = nodes.get("composer").listeners.submit[0];
const tick = () => new Promise((resolve) => setImmediate(resolve));
const settle = async () => {
  await tick();
  await new Promise((resolve) => setTimeout(resolve, 0));
};

async function reset() {
  run('pendingImages.length = 0; messageField.value = ""; selected = "project-a"; history.length = 0;')
  run('messages.children.length = 0; shownMessageIds.clear(); pendingMessageIds.clear(); pendingMessages.length = 0; pendingStream = null; renderedStream = ""; byId("stream").replaceChildren(); byId("welcome").hidden = false;')
  context.__encoders = [];
  sent.length = 0;
  revoked.length = 0;
  failNext = false;
  nextId = 0;
  holdNext = false;
  releasePost = null;
}

(async () => {
  const results = {};

  await reset();
  run('messageField.value = "First message"; attachImage({type: "image/png", size: 10, name: "one.png"});')
  const first = handler({preventDefault() {}});
  await tick();
  results.encoding = {
    status: run('byId("send-status").textContent'),
    hidden: run('byId("send-status").hidden'),
    busy: run('composer["aria-busy"]') || null,
  };
  const duplicate = await handler({preventDefault() {}});
  results.duplicate = {
    sent: sent.length,
    encoders: context.__encoders.length,
  };
  run('messageField.value = "Second draft"; selected = "project-b"; attachImage({type: "image/png", size: 20, name: "two.png"});')
  context.__encoders[0]({type: "image/png", data: "AAAA"});
  await first;
  await settle();
  results.delayed = {
    sent: sent[0],
    draft: run("messageField.value"),
    pending: run("pendingImages.length"),
    revoked: revoked.slice(),
    status: run('byId("send-status").textContent'),
    statusHidden: run('byId("send-status").hidden'),
    busy: run('composer["aria-busy"]') || null,
    messages: run('[...messages.children].map((node) => ({id: node.dataset.messageId, text: node.children[1].textContent}))'),
    history: run("history.slice()"),
  };

  await reset();
  holdNext = true;
  run('messageField.value = "Delayed message";')
  const delayedPost = handler({preventDefault() {}});
  await tick();
  const waiting = {
    sent: sent.length,
    sending: run("sending"),
    status: run('byId("send-status").textContent'),
    hidden: run('byId("send-status").hidden'),
    busy: run('composer["aria-busy"]') || null,
  };
  releasePost();
  await delayedPost;
  await settle();
  results.delayedPost = {
    waiting,
    messages: run('[...messages.children].map((node) => ({id: node.dataset.messageId, text: node.children[1].textContent}))'),
    sending: run("sending"),
    status: run('byId("send-status").textContent'),
    hidden: run('byId("send-status").hidden'),
  };

  await reset();
  run('messageField.value = ""; attachImage({type: "image/png", size: 10, name: "only.png"});')
  const imageOnly = handler({preventDefault() {}});
  await tick();
  context.__encoders[0]({type: "image/png", data: "DDDD"});
  await imageOnly;
  await settle();
  results.imageOnly = {
    sent: sent[0],
    draft: run("messageField.value"),
    pending: run("pendingImages.length"),
    messages: run('[...messages.children].map((node) => ({id: node.dataset.messageId, text: node.children[1].textContent}))'),
  };

  await reset();
  run('messageField.value = "Keep me"; attachImage({type: "image/png", size: 10, name: "keep.png"}); imagePayload = () => Promise.reject(new Error("Read failed"));')
  await handler({preventDefault() {}});
  await settle();
  results.readFailure = {
    sent: sent.length,
    draft: run("messageField.value"),
    pending: run("pendingImages.length"),
    error: run('byId("request-error").textContent'),
    status: run('byId("send-status").textContent'),
    statusHidden: run('byId("send-status").hidden'),
    messages: run("messages.children.length"),
  };
  run('imagePayload = () => new Promise((resolve) => __encoders.push(resolve));')

  await reset();
  failNext = true;
  run('messageField.value = "Retry me"; attachImage({type: "image/png", size: 10, name: "retry.png"});')
  const failed = handler({preventDefault() {}});
  await tick();
  context.__encoders[0]({type: "image/png", data: "BBBB"});
  await failed;
  await settle();
  results.failed = {
    sent: sent.length,
    draft: run("messageField.value"),
    pending: run("pendingImages.length"),
    error: run('byId("request-error").textContent'),
    status: run('byId("send-status").textContent'),
    statusHidden: run('byId("send-status").hidden'),
    messages: run("messages.children.length"),
  };
  run('messageField.value = "Retry with changes"; selected = "project-c";')
  const retried = handler({preventDefault() {}});
  await tick();
  context.__encoders[1]({type: "image/png", data: "CCCC"});
  await retried;
  await settle();
  results.retried = {
    sent: sent[sent.length - 1],
    draft: run("messageField.value"),
    pending: run("pendingImages.length"),
    status: run('byId("send-status").textContent'),
    statusHidden: run('byId("send-status").hidden'),
    messages: run('[...messages.children].map((node) => ({id: node.dataset.messageId, text: node.children[1].textContent}))'),
  };

  console.log(JSON.stringify(results));
})().catch((error) => {
  console.error(error.stack || error);
  process.exit(1);
});
"""


class ComposerWebTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_delayed_encoding_preserves_destination_edits_and_retries(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        run = subprocess.run(["node", "-e", SCRIPT, str(app)], text=True,
                             capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)

        delayed = result["delayed"]
        self.assertEqual(result["encoding"], {
            "status": "Sending…", "hidden": False, "busy": None,
        })
        self.assertEqual(result["duplicate"], {"sent": 0, "encoders": 1})
        self.assertEqual(delayed["sent"], {
            "text": "First message", "project": "project-a",
            "images": [{"type": "image/png", "data": "AAAA"}],
        })
        self.assertEqual(delayed["draft"], "Second draft")
        self.assertEqual(delayed["pending"], 1)
        self.assertEqual(delayed["revoked"], ["blob:fixture-1"])
        self.assertEqual((delayed["status"], delayed["statusHidden"], delayed["busy"]),
                         ("", False, None))
        self.assertEqual(delayed["messages"], [{"id": "1", "text": "First message"}])
        self.assertEqual(delayed["history"], ["First message"])

        self.assertEqual(result["delayedPost"], {
            "waiting": {"sent": 0, "sending": True, "status": "Sending…",
                        "hidden": False, "busy": None},
            "messages": [{"id": "1", "text": "Delayed message"}],
            "sending": False, "status": "", "hidden": False,
        })
        self.assertEqual(result["imageOnly"], {
            "sent": {"text": "", "project": "project-a",
                     "images": [{"type": "image/png", "data": "DDDD"}]},
            "draft": "", "pending": 0,
            "messages": [{"id": "1", "text": ""}],
        })

        self.assertEqual(result["readFailure"], {
            "sent": 0, "draft": "Keep me", "pending": 1, "error": "Read failed",
            "status": "", "statusHidden": False, "messages": 0,
        })
        self.assertEqual(result["failed"], {
            "sent": 0, "draft": "Retry me", "pending": 1,
            "error": "Fixture rejected the message.",
            "status": "", "statusHidden": False, "messages": 0,
        })
        self.assertEqual(result["retried"], {
            "sent": {
                "text": "Retry with changes", "project": "project-c",
                "images": [{"type": "image/png", "data": "CCCC"}],
            },
            "draft": "", "pending": 0, "status": "", "statusHidden": False,
            "messages": [{"id": "1", "text": "Retry with changes"}],
        })

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_status_displays_zero_context_usage_when_signed_in(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, {
      id, textContent: "", hidden: true, dataset: {}, style: {setProperty() {}},
      listeners: {}, addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
      classList: {add() {}, remove() {}}, querySelector() { return null; },
      querySelectorAll() { return []; }, setAttribute() {}, removeAttribute() {},
      toggleAttribute() {}, focus() {}, closest() { return this; }, replaceChildren() {},
    });
    return nodes.get(id);
  },
  createElement() { return this.getElementById("tmp-" + Math.random()); },
  createElementNS() { return this.getElementById("svg-" + Math.random()); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const ctx = vm.createContext({document: doc, setInterval: () => 0, setTimeout, clearTimeout, console});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext('coordinator = {model: "gemini-4-neon-high", contextUsed: 0, rateLimits: {}, turnTiming: {}}; canInterrupt = false; showCoordinatorStatus();', ctx);
const el = doc.getElementById("status-context");
console.log(JSON.stringify({hidden: el.hidden, text: el.textContent}));
"""
        run = subprocess.run(["node", "-e", probe, str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), {"hidden": False, "text": "Context 0% used"})

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_urgent_priority_icon_is_distinct_from_blocked_and_parked(self):
        root = Path(__file__).resolve().parents[1] / "symphony/web"
        html = (root / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="lucide-zap"', html)
        self.assertIn('id="lucide-octagon-alert"', html)
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
function makeNode(tag) {
  return {
    tag, id: "", textContent: "", hidden: false, dataset: {}, style: {setProperty() {}},
    attrs: {}, children: [], className: "", title: "",
    listeners: {}, addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    classList: {add() {}, remove() {}}, querySelector() { return null; },
    querySelectorAll() { return []; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    removeAttribute(k) { delete this.attrs[k]; },
    toggleAttribute() {}, focus() {}, closest() { return this; },
    append(...items) { this.children.push(...items); },
    prepend(...items) { this.children.unshift(...items); },
    replaceChildren(...items) { this.children = items; },
  };
}
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) { const n = makeNode("div"); n.id = id; nodes.set(id, n); }
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const ctx = vm.createContext({document: doc, setInterval: () => 0, setTimeout, clearTimeout, console});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const out = vm.runInContext(`
  tasks = [{issue: "KIAN-2", phase: "parked"}];
  const today = new Date();
  const urgentCard = renderIssue({
    identifier: "KIAN-1", title: "Urgent", priority: 1, priorityLabel: "Urgent",
    state: {name: "Todo", type: "unstarted", color: "#fff"}, labels: [],
  }, today);
  const parkedCard = renderIssue({
    identifier: "KIAN-2", title: "Parked", priority: 3, priorityLabel: "Medium",
    state: {name: "In Progress", type: "started", color: "#fff"}, labels: [],
  }, today);
  function collectHrefs(node, out = []) {
    if (!node) return out;
    if (node.tag === "use" && node.attrs.href) out.push(node.attrs.href);
    for (const child of node.children || []) collectHrefs(child, out);
    return out;
  }
  ({
    urgentIcon: priorityIcons[1],
    urgentHrefs: collectHrefs(urgentCard),
    parkedHrefs: collectHrefs(parkedCard),
  });
`, ctx);
console.log(JSON.stringify(out));
"""
        run = subprocess.run(["node", "-e", probe, str(root / "app.js")],
                             text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result["urgentIcon"], "zap")
        self.assertNotEqual(result["urgentIcon"], "octagon-alert")
        self.assertIn("#lucide-zap", result["urgentHrefs"])
        self.assertNotIn("#lucide-octagon-alert", result["urgentHrefs"])
        self.assertIn("#lucide-octagon-alert", result["parkedHrefs"])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_status_displays_queued_and_running_compaction(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, {
      id, textContent: "", hidden: true, dataset: {}, style: {setProperty() {}},
      listeners: {}, addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
      classList: {add() {}, remove() {}}, querySelector() { return null; },
      querySelectorAll() { return []; }, setAttribute() {}, removeAttribute() {},
      toggleAttribute() {}, focus() {}, closest() { return this; }, replaceChildren() {},
    });
    return nodes.get(id);
  },
  createElement() { return this.getElementById("tmp-" + Math.random()); },
  createElementNS() { return this.getElementById("svg-" + Math.random()); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const RealDate = Date;
const FakeDate = class extends RealDate {
  static now() { return 100000; }
};
const ctx = vm.createContext({document: doc, Date: FakeDate, setInterval: () => 0, setTimeout, clearTimeout, console});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const timing = doc.getElementById("turn-timing");
const snap = (code) => { vm.runInContext(code, ctx); return {hidden: timing.hidden, text: timing.textContent}; };
const results = {
  queuedIdle: snap('coordinator = {rateLimits: {}, turnTiming: {}}; canInterrupt = false; compacting = "queued"; showCoordinatorStatus();'),
  queuedWorking: snap('coordinator = {rateLimits: {}, turnTiming: {startedAt: 95}}; canInterrupt = true; compacting = "queued"; showCoordinatorStatus();'),
  runningFallback: snap('coordinator = {rateLimits: {}, turnTiming: {startedAt: 80, completedAt: 85, durationMs: 5000}}; canInterrupt = false; compacting = "running"; showCoordinatorStatus();'),
  runningTimed: snap('coordinator = {rateLimits: {}, turnTiming: {startedAt: 92}}; canInterrupt = false; compacting = "running"; showCoordinatorStatus();'),
  finished: snap('coordinator = {rateLimits: {}, turnTiming: {startedAt: 92, durationMs: 8000}}; canInterrupt = false; compacting = ""; showCoordinatorStatus();'),
};
console.log(JSON.stringify(results));
"""
        run = subprocess.run(["node", "-e", probe, str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), {
            "queuedIdle": {"hidden": False, "text": "Compaction queued"},
            "queuedWorking": {"hidden": False, "text": "Working for 5s · Compaction queued"},
            "runningFallback": {"hidden": False, "text": "Compacting context…"},
            "runningTimed": {"hidden": False, "text": "Compacting for 8s"},
            "finished": {"hidden": False, "text": "Worked for 8s"},
        })

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_config_dialog_clears_key_on_save_remove_close_and_keeps_on_error(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (id) => ({
  id, textContent: "", value: "", hidden: false, disabled: false, open: false,
  dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
  addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
  classList: {add() {}, remove() {}}, querySelector() { return null; },
  querySelectorAll() { return []; }, setAttribute() {}, removeAttribute() {},
  toggleAttribute() {}, focus() {}, closest() { return makeNode("aside"); },
  append(...n) { this.children.push(...n); }, prepend(...n) { this.children.unshift(...n); },
  replaceChildren(...n) { this.children = n; },
  showModal() { this.open = true; },
  close() { this.open = false; for (const h of this.listeners.close || []) h(); },
});
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode(id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
let failNext = false;
const posts = [];
let state = {
  opencodeGo: {configured: false, malformed: false, busy: false},
  antigravity: {signedIn: false, account: {}, login: null, busy: false},
};
const fetch = async (path, options = {}) => {
  if (path === "/api/agents") return {ok: true, json: async () => ({content: "rules", html: "<p>rules</p>"})};
  if (path === "/api/config") {
    if ((options.method || "GET") === "POST") {
      if (failNext) {
        failNext = false;
        return {ok: false, json: async () => ({error: "Rejected key."})};
      }
      const body = JSON.parse(options.body);
      posts.push(body);
      if (body.action === "set_opencode_key") state.opencodeGo.configured = true;
      if (body.action === "clear_opencode_key") state.opencodeGo.configured = false;
      if (body.action === "antigravity_login") state.antigravity.login = {url: "https://example.test/auth"};
      if (body.action === "antigravity_cancel_login") state.antigravity.login = null;
      return {ok: true, json: async () => state};
    }
    return {ok: true, json: async () => state};
  }
  return {ok: true, json: async () => ({messages: [], busy: false, canInterrupt: false, stream: "", streamHtml: "", tasks: [], signedIn: false, login: null, paused: "", view: "", coordinator: {rateLimits: {}, turnTiming: {}}, issueError: ""})};
};
const ctx = vm.createContext({document: doc, fetch, AbortSignal, setInterval: () => 0, setTimeout, clearTimeout, console});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
(async () => {
  const draft = doc.getElementById("message");
  draft.value = "Keep my draft";
  vm.runInContext('openConfig();', ctx);
  await new Promise((r) => setTimeout(r, 10));
  const input = doc.getElementById("config-opencode-key");
  input.value = "canary-bad-key";
  failNext = true;
  await doc.getElementById("config-opencode-form").listeners.submit[0]({preventDefault() {}});
  await new Promise((r) => setTimeout(r, 10));
  const afterError = {value: input.value, feedback: doc.getElementById("config-opencode-feedback").textContent};
  input.value = "canary-good-key";
  await doc.getElementById("config-opencode-form").listeners.submit[0]({preventDefault() {}});
  await new Promise((r) => setTimeout(r, 10));
  const afterSave = {value: input.value, status: doc.getElementById("config-opencode-status").textContent};
  input.value = "stray-unsaved";
  vm.runInContext('closeConfig();', ctx);
  const afterClose = input.value;
  vm.runInContext('openConfig();', ctx);
  await new Promise((r) => setTimeout(r, 10));
  await doc.getElementById("config-opencode-clear").listeners.click[0]();
  await new Promise((r) => setTimeout(r, 10));
  const afterClear = {status: doc.getElementById("config-opencode-status").textContent, draft: draft.value};
  console.log(JSON.stringify({posts, afterError, afterSave, afterClose, afterClear}));
})();
"""
        run = subprocess.run(["node", "-e", probe, str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result["afterError"], {"value": "canary-bad-key", "feedback": "Rejected key."})
        self.assertEqual(result["afterSave"], {"value": "", "status": "API key configured on PVC."})
        self.assertEqual(result["afterClose"], "")
        self.assertEqual(result["afterClear"], {"status": "Not configured.", "draft": "Keep my draft"})

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_plan_proposal_accept_buttons_render_superseded_and_approved_states(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, textContent: "", innerHTML: "", value: "", hidden: false, disabled: false, open: false,
    dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
    classList: {add() {}, remove() {}},
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute() {}, removeAttribute() {}, toggleAttribute() {}, focus() {},
    contains() { return false; },
    closest() { return makeNode("aside"); },
    append(...items) { this.children.push(...items); node._relink(); },
    prepend(...items) { this.children.unshift(...items); node._relink(); },
    replaceChildren(...items) { this.children = items; node._relink(); },
    _relink() { for (const c of this.children) if (c && typeof c === "object") c.parentNode = this; },
    querySelector(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      for (const c of this.children) {
        if (!c || typeof c !== "object") continue;
        if (cls && String(c.className || "").split(/\s+/).includes(cls)) return c;
        const nested = c.querySelector?.(sel);
        if (nested) return nested;
      }
      return null;
    },
    querySelectorAll(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      const out = [];
      for (const c of this.children) {
        if (!c || typeof c !== "object") continue;
        if (cls && String(c.className || "").split(/\s+/).includes(cls)) out.push(c);
        if (c.querySelectorAll) out.push(...c.querySelectorAll(sel));
      }
      return out;
    },
  };
  return node;
};
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const approved = [];
const fetch = async (path, options = {}) => {
  if (path === "/api/approve") {
    approved.push(JSON.parse(options.body));
    return {ok: true, json: async () => ({approved: "KIAN-1", repo: "owner/repo"})};
  }
  return {ok: true, json: async () => ({})};
};
const ctx = vm.createContext({document: doc, fetch, AbortSignal, setInterval: () => 0, setTimeout, clearTimeout, console});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
(async () => {
  const hash1 = "1".repeat(64);
  const hash2 = "2".repeat(64);
  vm.runInContext(`
    tasks = [];
    insertMessage({id: 1, role: "system", text: "Proposed v1", meta: {kind: "plan_proposal", issue: "KIAN-1", title: "One", planHash: "${hash1}"}});
    insertMessage({id: 2, role: "system", text: "Proposed v2", meta: {kind: "plan_proposal", issue: "KIAN-1", title: "One", planHash: "${hash2}"}});
    syncApproveButtons();
  `, ctx);
  const msgs = doc.getElementById("messages");
  const btns = msgs.querySelectorAll(".plan-accept-button");
  const before = btns.map((b) => ({text: b.textContent, disabled: b.disabled, state: b.dataset.state}));
  await btns[1].listeners.click[0]();
  await new Promise((r) => setTimeout(r, 10));
  const after = btns.map((b) => ({text: b.textContent, disabled: b.disabled, state: b.dataset.state}));
  console.log(JSON.stringify({before, after, approved}));
})();
"""
        panes = Path(__file__).resolve().parents[1] / "symphony/web/panes.js"
        run = subprocess.run(["node", "-e", probe, str(panes), str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["before"], [
            {"text": "Superseded", "disabled": True, "state": "superseded"},
            {"text": "Accept plan for KIAN-1", "disabled": False, "state": "active"},
        ])
        self.assertEqual(res["after"], [
            {"text": "Approved", "disabled": True, "state": "approved"},
            {"text": "Approved", "disabled": True, "state": "approved"},
        ])
        self.assertEqual(res["approved"], [{"issue": "KIAN-1", "planHash": "2" * 64, "preview": False}])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_pending_plan_actions_follow_latest_planning_turn(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, textContent: "", innerHTML: "", value: "", hidden: false, disabled: false, open: false,
    dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
    classList: {add() {}, remove() {}},
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute() {}, removeAttribute() {}, toggleAttribute() {}, focus() {},
    contains() { return false; },
    closest() { return makeNode("aside"); },
    append(...items) { this.children.push(...items); },
    prepend(...items) { this.children.unshift(...items); },
    replaceChildren(...items) { this.children = items; },
    querySelector(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      for (const c of this.children) {
        if (!c || typeof c !== "object") continue;
        if (cls && String(c.className || "").split(/\s+/).includes(cls)) return c;
        const nested = c.querySelector?.(sel);
        if (nested) return nested;
      }
      return null;
    },
    querySelectorAll(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      const out = [];
      for (const c of this.children) {
        if (!c || typeof c !== "object") continue;
        if (cls && String(c.className || "").split(/\s+/).includes(cls)) out.push(c);
        if (c.querySelectorAll) out.push(...c.querySelectorAll(sel));
      }
      return out;
    },
  };
  return node;
};
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const fetch = async () => ({ok: true, json: async () => ({})});
const ctx = vm.createContext({document: doc, fetch, setInterval: () => 0, setTimeout, clearTimeout, console});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const pendingSnapshot = () => {
  const box = doc.getElementById("pending-plan-actions");
  return {
    hidden: box.hidden,
    labels: box.children.map((child) => child.querySelector(".plan-accept-button")?.textContent || ""),
  };
};
const inlineLabels = () => doc.getElementById("messages").querySelectorAll(".plan-accept-button")
  .map((button) => button.textContent);
(async () => {
  const run = (code) => vm.runInContext(code, ctx);
  const hash1 = "1".repeat(64);
  const hash2 = "2".repeat(64);
  const hash3 = "3".repeat(64);
  run(`resetChatView("owner/a");
    approvedPlans.clear(); approvingPlans.clear(); proposalErrors.clear(); tasks = [];
    insertMessage({id: 1, role: "user", text: "Plan both issues."});
    insertMessage({id: 2, role: "system", text: "Plan A", meta: {kind: "plan_proposal", issue: "KIAN-1", title: "A", planHash: "${hash1}"}});
    syncApproveButtons();`);
  const proposalLast = pendingSnapshot();
  run(`insertMessage({id: 3, role: "system", text: "Plan B", meta: {kind: "plan_proposal", issue: "KIAN-2", title: "B", planHash: "${hash2}"}});
    insertMessage({id: 4, role: "assistant", text: "Both plans ready.", html: "<p>Both plans ready.</p>"});
    syncApproveButtons();`);
  const sameTurn = pendingSnapshot();
  run(`insertMessage({id: 5, role: "user", text: "Plan only KIAN-1 again."});
    insertMessage({id: 6, role: "system", text: "Plan A v2", meta: {kind: "plan_proposal", issue: "KIAN-1", title: "A", planHash: "${hash3}"}});
    insertMessage({id: 7, role: "assistant", text: "Updated KIAN-1.", html: "<p>Updated KIAN-1.</p>"});
    syncApproveButtons();`);
  const nextTurn = pendingSnapshot();
  console.log(JSON.stringify({proposalLast, sameTurn, nextTurn, inline: inlineLabels()}));
})();
"""
        panes = Path(__file__).resolve().parents[1] / "symphony/web/panes.js"
        run = subprocess.run(["node", "-e", probe, str(panes), str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["proposalLast"], {"hidden": True, "labels": []})
        self.assertEqual(res["sameTurn"], {
            "hidden": False,
            "labels": ["Accept plan for KIAN-1", "Accept plan for KIAN-2"],
        })
        self.assertEqual(res["nextTurn"], {"hidden": False, "labels": ["Accept plan for KIAN-1"]})
        self.assertEqual(res["inline"], ["Superseded", "Accept plan for KIAN-2", "Accept plan for KIAN-1"])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_pending_plan_actions_approve_shared_state_and_clear_on_reset(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, textContent: "", innerHTML: "", value: "", hidden: false, disabled: false, open: false,
    dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
    classList: {add() {}, remove() {}},
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute() {}, removeAttribute() {}, toggleAttribute() {}, focus() {},
    contains() { return false; },
    closest() { return makeNode("aside"); },
    append(...items) { this.children.push(...items); },
    prepend(...items) { this.children.unshift(...items); },
    replaceChildren(...items) { this.children = items; },
    querySelector(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      for (const c of this.children) {
        if (!c || typeof c !== "object") continue;
        if (cls && String(c.className || "").split(/\s+/).includes(cls)) return c;
        const nested = c.querySelector?.(sel);
        if (nested) return nested;
      }
      return null;
    },
    querySelectorAll(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      const out = [];
      for (const c of this.children) {
        if (!c || typeof c !== "object") continue;
        if (cls && String(c.className || "").split(/\s+/).includes(cls)) out.push(c);
        if (c.querySelectorAll) out.push(...c.querySelectorAll(sel));
      }
      return out;
    },
  };
  return node;
};
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const approved = [];
const fetch = async (path, options = {}) => {
  if (path === "/api/approve") {
    approved.push(JSON.parse(options.body));
    return {ok: true, json: async () => ({approved: "KIAN-1", repo: "owner/a"})};
  }
  return {ok: true, json: async () => ({})};
};
const ctx = vm.createContext({document: doc, fetch, AbortSignal, setInterval: () => 0, setTimeout, clearTimeout, console});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const pendingSnapshot = () => {
  const box = doc.getElementById("pending-plan-actions");
  return {
    hidden: box.hidden,
    children: box.children.length,
    labels: box.children.map((child) => child.querySelector(".plan-accept-button")?.textContent || ""),
  };
};
const inlineLabels = () => doc.getElementById("messages").querySelectorAll(".plan-accept-button")
  .map((button) => button.textContent);
(async () => {
  const run = (code) => vm.runInContext(code, ctx);
  const hash1 = "1".repeat(64);
  const hash2 = "2".repeat(64);
  run(`resetChatView("owner/a");
    approvedPlans.clear(); approvingPlans.clear(); proposalErrors.clear(); tasks = [];
    insertMessage({id: 1, role: "user", text: "Plan please."});
    insertMessage({id: 2, role: "system", text: "Plan v1", meta: {kind: "plan_proposal", issue: "KIAN-1", title: "One", planHash: "${hash1}"}});
    insertMessage({id: 3, role: "system", text: "Plan v2", meta: {kind: "plan_proposal", issue: "KIAN-1", title: "One", planHash: "${hash2}"}});
    insertMessage({id: 4, role: "assistant", text: "Here is the plan.", html: "<p>Here is the plan.</p>"});
    syncApproveButtons();`);
  const before = {pending: pendingSnapshot(), inline: inlineLabels()};
  const button = doc.getElementById("pending-plan-actions").querySelector(".plan-accept-button");
  await button.listeners.click[0]();
  await new Promise((resolve) => setTimeout(resolve, 10));
  const after = {
    pending: pendingSnapshot(),
    inline: inlineLabels(),
    approved,
    pendingPlanKey: vm.runInContext("pendingPlanKey", ctx),
  };
  run(`approvedPlans.clear(); approvingPlans.clear(); proposalErrors.clear(); tasks = [];
    resetChatView("owner/a");
    insertMessage({id: 1, role: "user", text: "Another plan."});
    insertMessage({id: 2, role: "system", text: "Another", meta: {kind: "plan_proposal", issue: "KIAN-7", title: "Seven", planHash: "${hash1}"}});
    insertMessage({id: 3, role: "assistant", text: "Follow-up.", html: "<p>Follow-up.</p>"});
    syncApproveButtons();`);
  const beforeReset = pendingSnapshot();
  run('resetChatView("owner/a");');
  const afterReset = {
    pending: pendingSnapshot(),
    pendingPlanKey: vm.runInContext("pendingPlanKey", ctx),
  };
  console.log(JSON.stringify({before, after, beforeReset, afterReset}));
})();
"""
        panes = Path(__file__).resolve().parents[1] / "symphony/web/panes.js"
        run = subprocess.run(["node", "-e", probe, str(panes), str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["before"], {
            "pending": {"hidden": False, "children": 1, "labels": ["Accept plan for KIAN-1"]},
            "inline": ["Superseded", "Accept plan for KIAN-1"],
        })
        self.assertEqual(res["after"], {
            "pending": {"hidden": True, "children": 0, "labels": []},
            "inline": ["Approved", "Approved"],
            "approved": [{"issue": "KIAN-1", "planHash": "2" * 64, "preview": False}],
            "pendingPlanKey": "",
        })
        self.assertEqual(res["beforeReset"], {
            "hidden": False, "children": 1, "labels": ["Accept plan for KIAN-7"],
        })
        self.assertEqual(res["afterReset"], {
            "pending": {"hidden": True, "children": 0, "labels": []},
            "pendingPlanKey": "",
        })

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_pending_plan_actions_hide_on_new_turn_stream_queued_and_post_reload_linear_states(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, textContent: "", innerHTML: "", value: "", hidden: false, disabled: false, open: false,
    dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
    classList: {add() {}, remove() {}},
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute() {}, removeAttribute() {}, toggleAttribute() {}, focus() {},
    contains() { return false; },
    closest() { return makeNode("aside"); },
    append(...items) { this.children.push(...items); },
    prepend(...items) { this.children.unshift(...items); },
    replaceChildren(...items) { this.children = items; },
    querySelector(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      for (const c of this.children) {
        if (!c || typeof c !== "object") continue;
        if (cls && String(c.className || "").split(/\s+/).includes(cls)) return c;
        const nested = c.querySelector?.(sel);
        if (nested) return nested;
      }
      return null;
    },
    querySelectorAll(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      const out = [];
      for (const c of this.children) {
        if (!c || typeof c !== "object") continue;
        if (cls && String(c.className || "").split(/\s+/).includes(cls)) out.push(c);
        if (c.querySelectorAll) out.push(...c.querySelectorAll(sel));
      }
      return out;
    },
  };
  return node;
};
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const fetch = async () => ({ok: true, json: async () => ({})});
const ctx = vm.createContext({document: doc, fetch, setInterval: () => 0, setTimeout, clearTimeout, console});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const pendingSnapshot = () => {
  const box = doc.getElementById("pending-plan-actions");
  return {
    hidden: box.hidden,
    labels: box.children.map((child) => child.querySelector(".plan-accept-button")?.textContent || ""),
  };
};
const inlineButtons = () => doc.getElementById("messages").querySelectorAll(".plan-accept-button")
  .map((button) => ({text: button.textContent, disabled: button.disabled, state: button.dataset.state}));
const hash1 = "1".repeat(64);
const hash2 = "2".repeat(64);
const run = (code) => vm.runInContext(code, ctx);
run(`resetChatView("owner/a");
  currentProjects = [{
    id: "proj-a", name: "Repo A", icon: "", repo: "owner/a",
    issues: [
      {identifier: "KIAN-1197", title: "Drain fix", url: "https://example.test/1197",
       state: {name: "Backlog", type: "backlog", color: "#999"}, labels: [],
       plan: "### Fix", planHtml: "<p>Fix</p>", planHash: "${hash1}"},
      {identifier: "KIAN-1209", title: "Linear MCP", url: "https://example.test/1209",
       state: {name: "Backlog", type: "backlog", color: "#999"}, labels: []},
    ],
  }];
  approvedPlans.clear(); approvingPlans.clear(); proposalErrors.clear(); tasks = []; queuedMessages = [];
  insertMessage({id: 1, role: "user", text: "Plan KIAN-1197."});
  insertMessage({id: 2, role: "system", text: "Plan 1197", meta: {kind: "plan_proposal", issue: "KIAN-1197", title: "Drain fix", planHash: "${hash1}"}});
  insertMessage({id: 3, role: "assistant", text: "Summary for 1197.", html: "<p>Summary for 1197.</p>"});
  syncApproveButtons();`);
const activeInTurn = pendingSnapshot();
run(`queuedMessages = [{id: "q1", role: "user", text: "Plan KIAN-1209", images: [], repo: "owner/a"}];
  syncApproveButtons();`);
const whileQueued = pendingSnapshot();
run(`queuedMessages = [];
  insertMessage({id: 4, role: "user", text: "Propose a plan for KIAN-1209."});
  updateStream("", "", [{kind: "tool", name: "call_mcp_tool", summary: "set_plan", state: "running"}]);
  syncApproveButtons();`);
const duringNextTurnStream = pendingSnapshot();
run(`insertMessage({id: 5, role: "system", text: "Plan 1209", meta: {kind: "plan_proposal", issue: "KIAN-1209", title: "Linear MCP", planHash: "${hash2}"}});
  insertMessage({id: 6, role: "assistant", text: "Summary for 1209.", html: "<p>Summary for 1209.</p>"});
  updateStream("", "", []);
  syncApproveButtons();`);
const afterNextPlan = pendingSnapshot();
run(`resetChatView("owner/a");
  approvedPlans.clear(); approvingPlans.clear(); proposalErrors.clear(); tasks = []; queuedMessages = [];
  currentProjects = [{
    id: "proj-a", name: "Repo A", icon: "", repo: "owner/a",
    issues: [
      {identifier: "KIAN-1197", title: "Drain fix", url: "https://example.test/1197",
       state: {name: "Done", type: "completed", color: "#0a0"}, labels: [],
       plan: "### Fix", planHtml: "<p>Fix</p>", planHash: "${hash1}"},
      {identifier: "KIAN-1200", title: "Dropped", url: "https://example.test/1200",
       state: {name: "Canceled", type: "canceled", color: "#666"}, labels: [],
       plan: "### Old", planHtml: "<p>Old</p>", planHash: "${hash2}"},
    ],
  }];
  insertMessage({id: 10, role: "user", text: "Plan them."});
  insertMessage({id: 11, role: "system", text: "Plan 1197", meta: {kind: "plan_proposal", issue: "KIAN-1197", title: "Drain fix", planHash: "${hash1}"}});
  insertMessage({id: 12, role: "system", text: "Plan 1200", meta: {kind: "plan_proposal", issue: "KIAN-1200", title: "Dropped", planHash: "${hash2}"}});
  insertMessage({id: 13, role: "system", text: "Plan 999", meta: {kind: "plan_proposal", issue: "KIAN-999", title: "Archived", planHash: "${hash1}"}});
  insertMessage({id: 14, role: "assistant", text: "Done planning.", html: "<p>Done planning.</p>"});
  syncApproveButtons();`);
const afterReload = {
  pending: pendingSnapshot(),
  inline: inlineButtons(),
  doneCardButtons: run(`renderIssue(currentProjects[0].issues[0], new Date().toDateString()).querySelectorAll(".plan-accept-button").length`),
};
console.log(JSON.stringify({activeInTurn, whileQueued, duringNextTurnStream, afterNextPlan, afterReload}));
"""
        panes = Path(__file__).resolve().parents[1] / "symphony/web/panes.js"
        run = subprocess.run(["node", "-e", probe, str(panes), str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["activeInTurn"], {"hidden": False, "labels": ["Accept plan for KIAN-1197"]})
        self.assertEqual(res["whileQueued"], {"hidden": True, "labels": []})
        self.assertEqual(res["duringNextTurnStream"], {"hidden": True, "labels": []})
        self.assertEqual(res["afterNextPlan"], {"hidden": False, "labels": ["Accept plan for KIAN-1209"]})
        self.assertEqual(res["afterReload"], {
            "pending": {"hidden": True, "labels": []},
            "inline": [
                {"text": "Approved", "disabled": True, "state": "approved"},
                {"text": "Closed", "disabled": True, "state": "closed"},
                {"text": "Approved", "disabled": True, "state": "approved"},
            ],
            "doneCardButtons": 0,
        })

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_repo_prompt_buttons_attach_toggle_prepend_and_send(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, textContent: "", innerHTML: "", value: "", hidden: false, disabled: false, open: false,
    dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
    classList: {add() {}, remove() {}},
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute(n, v) { this[n] = String(v); }, removeAttribute(n) { delete this[n]; },
    toggleAttribute() {}, focus() {}, setSelectionRange() {}, contains() { return false; },
    closest() { return makeNode("aside"); },
    append(...items) { this.children.push(...items); },
    prepend(...items) { this.children.unshift(...items); },
    replaceChildren(...items) { this.children = items; },
    querySelector() { return null; }, querySelectorAll() { return []; },
  };
  return node;
};
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const sent = [];
const fetch = async (path, options = {}) => {
  if (path === "/api/chat") {
    const body = JSON.parse(options.body);
    sent.push(body);
    return {ok: true, json: async () => ({message: {id: sent.length, role: "user", text: body.text, images: []}})};
  }
  return {ok: true, json: async () => ({})};
};
const ctx = vm.createContext({document: doc, fetch, setInterval: () => 0, setTimeout, clearTimeout, console});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
(async () => {
  vm.runInContext(`
    projectRepos = new Map([["alpha", "owner/a"], ["beta", "owner/b"]]);
    selected = "alpha"; selectedRepo = "owner/a";
    renderRepoButtons([
      {repo: "owner/a", label: "Idle note", prompt: "[Note: keep idle]", mode: "attach"},
      {repo: "owner/a", label: "Ship now", prompt: "Ship all ready", mode: "send"},
      {repo: "owner/b", label: "Other repo", prompt: "Other", mode: "attach"},
    ], "owner/a");
  `, ctx);
  const bar = doc.getElementById("repo-buttons");
  const visibleLabels = bar.children.map((b) => b.textContent);
  // Arm attach button, submit message, verify prompt prepended and disarmed afterward.
  bar.children[0].listeners.click[0]();
  const armedAttr = bar.children[0]["aria-pressed"];
  doc.getElementById("message").value = "Continue please.";
  await doc.getElementById("composer").listeners.submit[0]({preventDefault() {}});
  const disarmedAttr = bar.children[0]["aria-pressed"];
  // Toggle attach on then off, then click send button.
  bar.children[0].listeners.click[0]();
  bar.children[0].listeners.click[0]();
  const toggledOffAttr = bar.children[0]["aria-pressed"];
  await bar.children[1].listeners.click[0]();
  console.log(JSON.stringify({visibleLabels, armedAttr, disarmedAttr, toggledOffAttr, sent}));
})();
"""
        run = subprocess.run(["node", "-e", probe, str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["visibleLabels"], ["Idle note", "Ship now"])
        self.assertEqual(res["armedAttr"], "true")
        self.assertEqual(res["disarmedAttr"], "false")
        self.assertEqual(res["toggledOffAttr"], "false")
        self.assertEqual([s["text"] for s in res["sent"]], [
            "[Note: keep idle]\n\nContinue please.",
            "Ship all ready",
        ])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_diagram_panel_renders_svg_blob_and_surfaces_mermaid_errors_loudly(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, textContent: "", innerHTML: "", value: "", hidden: true, disabled: false, open: false,
    dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
    classList: {add() {}, remove() {}},
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute(n, v) { this[n] = String(v); }, removeAttribute(n) { delete this[n]; },
    toggleAttribute() {}, focus() {}, setSelectionRange() {}, contains() { return false; },
    closest() { return makeNode("aside"); },
    append(...items) { this.children.push(...items); },
    prepend(...items) { this.children.unshift(...items); },
    replaceChildren(...items) { this.children = items; },
    querySelector() { return null; }, querySelectorAll() { return []; },
  };
  return node;
};
const doc = {
  head: makeNode("head"),
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
let seq = 0;
const revoked = [];
class FakeBlob { constructor(parts, opts) { this.parts = parts; this.type = opts?.type; } }
const URL = {
  createObjectURL() { return "blob:svg-" + (++seq); },
  revokeObjectURL(url) { revoked.push(url); },
};
let failRender = false;
const mermaid = {
  initialize() {},
  async render(id, src) {
    if (failRender) throw new Error("Syntax error on line 2");
    return {svg: "<svg id='" + id + "'>" + src + "</svg>"};
  },
};
const ctx = vm.createContext({document: doc, URL, Blob: FakeBlob, mermaid, setInterval: () => 0, setTimeout, clearTimeout, console});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
(async () => {
  await ctx.renderDiagramPanel({title: "Arch", source: "graph TD; A-->B;", updated: 1}, "owner/a");
  const panel = doc.getElementById("diagram-panel");
  const canvas = doc.getElementById("diagram-canvas");
  const err = doc.getElementById("diagram-error");
  const okSnap = {hidden: panel.hidden, imgSrc: canvas.children[0]?.src, errHidden: err.hidden};
  failRender = true;
  await ctx.renderDiagramPanel({title: "Broken", source: "graph ???", updated: 2}, "owner/a");
  const errSnap = {hidden: panel.hidden, imgs: canvas.children.length, errHidden: err.hidden, errText: err.textContent};
  doc.getElementById("diagram-close").listeners.click[0]();
  const closedHidden = panel.hidden;
  failRender = false;
  // Same updated timestamp stays hidden; newer timestamp reopens panel.
  await ctx.renderDiagramPanel({title: "Broken", source: "graph ???", updated: 2}, "owner/a");
  const stillHidden = panel.hidden;
  await ctx.renderDiagramPanel({title: "Fixed", source: "graph TD; B-->C;", updated: 3}, "owner/a");
  const reopenedSnap = {hidden: panel.hidden, imgSrc: canvas.children[0]?.src, title: doc.getElementById("diagram-title").textContent};
  doc.getElementById("diagram-close").listeners.click[0]();
  console.log(JSON.stringify({okSnap, errSnap, closedHidden, stillHidden, reopenedSnap, revoked}));
})();
"""
        run = subprocess.run(["node", "-e", probe, str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["okSnap"], {"hidden": False, "imgSrc": "blob:svg-1", "errHidden": True})
        self.assertEqual(res["errSnap"], {"hidden": False, "imgs": 0, "errHidden": False, "errText": "Mermaid render error: Syntax error on line 2"})
        self.assertTrue(res["closedHidden"])
        self.assertTrue(res["stillHidden"])
        self.assertEqual(res["reopenedSnap"], {"hidden": False, "imgSrc": "blob:svg-2", "title": "Fixed"})
        self.assertEqual(res["revoked"], ["blob:svg-1", "blob:svg-2"])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_panes_format_duration_not_shadowed_by_app_turn_duration(self):
        web = Path(__file__).resolve().parents[1] / "symphony/web"
        panes = web / "panes.js"
        app = web / "app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => ({
  tag, id, textContent: "", innerHTML: "", value: "", hidden: true, disabled: false, open: false,
  dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
  classList: {add() {}, remove() {}},
  addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
  setAttribute(n, v) { this[n] = String(v); }, removeAttribute(n) { delete this[n]; },
  toggleAttribute() {}, focus() {}, setSelectionRange() {}, contains() { return false; },
  closest() { return makeNode("aside"); },
  append(...items) { this.children.push(...items); },
  prepend(...items) { this.children.unshift(...items); },
  replaceChildren(...items) { this.children = items; },
  querySelector() { return null; }, querySelectorAll() { return []; },
});
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const ctx = vm.createContext({document: doc, setInterval: () => 0, setTimeout, clearTimeout, Date});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const now = Date.parse("2026-11-22T00:30:00Z");
const labelNode = {textContent: ""};
const pill = {
  dataset: {stageStart: "2026-11-22T00:00:00Z", stageName: "Backlog", stageCoverage: "complete"},
  lastChild: labelNode,
  title: "",
};
ctx.updateStagePill(pill, now);
vm.runInContext('coordinator = {model: "gemini-4-neon-high", turnTiming: {startedAt: ' + Math.floor((now - 5000) / 1000) + '}}; canInterrupt = true;', ctx);
const origNow = Date.now;
Date.now = () => now;
try {
  ctx.showCoordinatorStatus();
} finally {
  Date.now = origNow;
}
console.log(JSON.stringify({
  fmtMs: ctx.formatDuration(90000),
  stage: ctx.stageDuration("2026-11-22T00:00:00Z", now),
  pillText: pill.lastChild.textContent,
  turnTimingText: doc.getElementById("turn-timing").textContent,
}));
"""
        run = subprocess.run(["node", "-e", probe, str(panes), str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["fmtMs"], "1m")
        self.assertEqual(res["stage"], "30m")
        self.assertEqual(res["pillText"], "30m")
        self.assertEqual(res["turnTimingText"], "Working for 5s")

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_usage_alert_banner_reset_date_title_and_background_notification(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => ({
  tag, id, textContent: "", innerHTML: "", value: "", hidden: true, disabled: false, open: false,
  dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
  classList: {add() {}, remove() {}},
  addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
  setAttribute(n, v) { this[n] = String(v); }, removeAttribute(n) { delete this[n]; },
  toggleAttribute() {}, focus() {}, setSelectionRange() {}, contains() { return false; },
  closest() { return makeNode("aside"); },
  append(...items) { this.children.push(...items); },
  prepend(...items) { this.children.unshift(...items); },
  replaceChildren(...items) { this.children = items; },
  querySelector() { return null; }, querySelectorAll() { return []; },
});
const doc = {
  title: "Symphony",
  hidden: true,
  hasFocus() { return false; },
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const sentNotifications = [];
function FakeNotification(title, opts) {
  sentNotifications.push({title, body: opts.body, tag: opts.tag});
}
FakeNotification.permission = "default";
FakeNotification.requestPermission = async () => {
  FakeNotification.permission = "granted";
  return "granted";
};
const ctx = vm.createContext({
  document: doc,
  Notification: FakeNotification,
  setInterval: () => 0, setTimeout, clearTimeout, Date,
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const box = doc.getElementById("usage-alert");
const text = doc.getElementById("usage-alert-text");
const btn = doc.getElementById("usage-notify-enable");
const sameDay = ctx.formatResetTime(1700001000, new Date(1700000000 * 1000));
const multiDay = ctx.formatResetTime(1700300000, new Date(1700000000 * 1000));
const resetEpoch = Math.floor(Date.now() / 1000) + 4 * 86400;

ctx.renderUsageAlert({active: true, source: "rate_limit", windows: ["weekly"], resetsAt: resetEpoch, detail: ""});
const beforePerm = {
  hidden: box.hidden,
  text: text.textContent,
  btnHidden: btn.hidden,
  title: doc.title,
  notifCount: sentNotifications.length,
};
(async () => {
  await btn.listeners.click[0]();
  const afterGrant = {btnHidden: btn.hidden, notifCount: sentNotifications.length};
  // Identical poll does NOT fire duplicate Notification.
  ctx.renderUsageAlert({active: true, source: "rate_limit", windows: ["weekly"], resetsAt: resetEpoch, detail: ""});
  const afterRepeat = sentNotifications.length;
  // Recovery clears banner, button, and document.title.
  ctx.renderUsageAlert(null);
  const cleared = {hidden: box.hidden, text: text.textContent, title: doc.title, btnHidden: btn.hidden};
  console.log(JSON.stringify({
    sameDayHasComma: sameDay.includes(","),
    multiDay,
    beforePerm,
    afterGrant,
    afterRepeat,
    sentNotifications,
    cleared,
  }));
})();
"""
        run = subprocess.run(["node", "-e", probe, str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertFalse(res["beforePerm"]["hidden"])
        self.assertIn("weekly at 0%", res["beforePerm"]["text"])
        self.assertIn("Resets ", res["beforePerm"]["text"])
        self.assertFalse(res["beforePerm"]["btnHidden"])
        self.assertTrue(res["beforePerm"]["title"].startswith("\u26a0 Out of usage \u00b7 Symphony"))
        self.assertEqual(res["beforePerm"]["notifCount"], 0)
        self.assertEqual(res["afterGrant"], {"btnHidden": True, "notifCount": 1})
        self.assertEqual(res["afterRepeat"], 1)
        self.assertEqual(len(res["sentNotifications"]), 1)
        self.assertTrue(res["cleared"]["hidden"])
        self.assertEqual(res["cleared"]["title"], "Symphony")
        self.assertTrue(any(c.isalpha() for c in res["multiDay"]))

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_update_notice_renders_safe_compare_link_and_commit_summary(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => ({
  tag, id, textContent: "", innerHTML: "", value: "", hidden: true, disabled: false, open: false,
  dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
  classList: {add() {}, remove() {}},
  addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
  setAttribute(n, v) { this[n] = String(v); }, removeAttribute(n) { delete this[n]; },
  toggleAttribute() {}, focus() {}, setSelectionRange() {}, contains() { return false; },
  closest() { return makeNode("aside"); },
  append(...items) { this.children.push(...items); },
  prepend(...items) { this.children.unshift(...items); },
  replaceChildren(...items) { this.children = items; },
  querySelector() { return null; }, querySelectorAll() { return []; },
});
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const ctx = vm.createContext({document: doc, setInterval: () => 0, setTimeout, clearTimeout});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const run = (code) => vm.runInContext(code, ctx);
const details = doc.getElementById("update-details");
const shaA = "1".repeat(40);
const shaB = "2".repeat(40);

// Unsafe compareUrl is rejected; plain banner still shows cleanly.
run(`updateState = {updateAvailable: true, draining: false, update: {runningCommit: "${shaA}", availableCommit: "${shaB}", compareUrl: "javascript:alert(1)", commits: []}}; renderUpdateNotice();`);
const unsafeHidden = details.hidden;

// Valid single-commit release renders safe link + subject.
run(`updateState = {updateAvailable: true, draining: false, update: {runningCommit: "${shaA}", availableCommit: "${shaB}", compareUrl: "https://github.com/KianBahasadri/clusterfork/compare/${shaA}...${shaB}", commitCount: 1, commits: ["<script>KIAN-1132</script> Fix"]}}; renderUpdateNotice();`);
const single = {
  hidden: details.hidden,
  href: details.children[0]?.href,
  rel: details.children[0]?.rel,
  target: details.children[0]?.target,
  linkText: details.children[0]?.textContent,
  commitText: details.children.map((n) => n.textContent),
};

// Multi-commit release renders list + remaining count.
run(`updateState = {updateAvailable: true, draining: false, update: {runningCommit: "${shaA}", availableCommit: "${shaB}", compareUrl: "https://github.com/KianBahasadri/clusterfork/compare/${shaA}...${shaB}", commitCount: 4, commits: ["C4", "C3"]}}; renderUpdateNotice();`);
const multi = {
  listItems: details.children[2]?.children?.map((n) => n.textContent),
};

run(`updateState = {updateAvailable: false, draining: false, update: null}; renderUpdateNotice();`);
console.log(JSON.stringify({unsafeHidden, single, multi, clearedHidden: details.hidden}));
"""
        run = subprocess.run(["node", "-e", probe, str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertTrue(res["unsafeHidden"])
        self.assertFalse(res["single"]["hidden"])
        self.assertEqual(res["single"]["target"], "_blank")
        self.assertEqual(res["single"]["rel"], "noreferrer")
        self.assertEqual(res["single"]["linkText"], "1111111\u21922222222")
        self.assertIn("<script>KIAN-1132</script> Fix", res["single"]["commitText"])
        self.assertEqual(res["multi"]["listItems"], ["C4", "C3", "(+2 more)"])
        self.assertTrue(res["clearedHidden"])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_drain_action_respects_update_permission_and_clears_a_stale_notice(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => ({
  tag, id, textContent: "", innerHTML: "", value: "", hidden: true, disabled: false, open: false,
  dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
  classList: {add() {}, remove() {}},
  addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
  setAttribute(n, v) { this[n] = String(v); }, removeAttribute(n) { delete this[n]; },
  toggleAttribute() {}, focus() {}, setSelectionRange() {}, contains() { return false; },
  closest() { return makeNode("aside"); },
  append(...items) { this.children.push(...items); },
  prepend(...items) { this.children.unshift(...items); },
  replaceChildren(...items) { this.children = items; },
  querySelector() { return null; }, querySelectorAll() { return []; },
});
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const sent = [];
const fetch = async (_path, options) => {
  sent.push(JSON.parse(options.body));
  return {ok: true, json: async () => ({draining: false})};
};
const ctx = vm.createContext({document: doc, fetch, AbortSignal, setInterval: () => 0, setTimeout, clearTimeout});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const run = (code) => vm.runInContext(code, ctx);
(async () => {
  const action = doc.getElementById("update-action");
  const permission = doc.getElementById("update-permission");
  const held = [];
  for (const autoUpdate of [true, false]) {
    run(`updateState = {updateBuilding: true, draining: false, autoUpdate: ${autoUpdate}, updateAllowed: false}; renderUpdateNotice();`);
    held.push({label: action.textContent, disabled: action.disabled, permission: permission.textContent,
      permissionDisabled: permission.disabled});
    await run('toggleDrain()');
  }
  run('updateState = {updateAvailable: true, draining: false, update: {runningCommit: "1".repeat(40), availableCommit: "2".repeat(40), compareUrl: "", commits: []}}; renderUpdateNotice();');
  const before = {hidden: doc.getElementById("update-notice").hidden, disabled: action.disabled};
  await run('toggleDrain()');
  const after = {
    hidden: doc.getElementById("update-notice").hidden,
    state: run('updateState'),
  };
  console.log(JSON.stringify({held, before, after, sent}));
})().catch((error) => { console.error(error.stack || error); process.exit(1); });
"""
        run = subprocess.run(["node", "-e", probe, str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["held"], [
            {"label": "Hold work", "disabled": True, "permission": "Don't update", "permissionDisabled": False},
            {"label": "Hold work", "disabled": True, "permission": "Send update", "permissionDisabled": False},
        ])
        self.assertEqual(res["before"], {"hidden": False, "disabled": False})
        self.assertTrue(res["after"]["hidden"])
        self.assertEqual(
            res["after"]["state"],
            {"updateAvailable": False, "updateBuilding": False, "updateState": "", "draining": False, "update": None},
        )
        self.assertEqual(res["sent"], [{"draining": True}])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_auto_reload_triggers_when_idle_and_defers_for_draft_image_dialog_or_send(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");

function boot(opts = {}) {
  const nodes = new Map();
  const makeNode = (tag = "div", id = "") => ({
    tag, id, textContent: "", innerHTML: "", value: "", hidden: true, disabled: false, open: false,
    dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
    classList: {add() {}, remove() {}},
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute(n, v) { this[n] = String(v); }, removeAttribute(n) { delete this[n]; },
    toggleAttribute() {}, focus() {}, setSelectionRange() {}, contains() { return false; },
    closest() { return makeNode("aside"); },
    append(...items) { this.children.push(...items); },
    prepend(...items) { this.children.unshift(...items); },
    replaceChildren(...items) { this.children = items; },
    querySelector() { return null; }, querySelectorAll() { return []; },
  });
  let reloads = 0;
  let releaseFetch = null;
  const doc = {
    activeElement: null,
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, makeNode(id.endsWith("dialog") ? "dialog" : "div", id));
      return nodes.get(id);
    },
    createElement(tag) { return makeNode(tag); },
    createElementNS(_ns, tag) { return makeNode(tag); },
    querySelector(sel) {
      if (sel === "dialog[open]") {
        const cfg = this.getElementById("config-dialog");
        if (cfg.open) return cfg;
        const issue = this.getElementById("issue-dialog");
        if (issue.open) return issue;
        return null;
      }
      return this.getElementById("main");
    },
    querySelectorAll() { return []; },
    addEventListener() {},
  };
  const fetchFn = opts.holdSubmit
    ? async () => {
        await new Promise((r) => { releaseFetch = r; });
        return {ok: true, json: async () => ({message: {id: 1, role: "user", text: "hi", images: []}})};
      }
    : async () => ({ok: true, json: async () => ({})});
  const ctx = vm.createContext({
    document: doc,
    location: {reload() { reloads += 1; }},
    URL: {createObjectURL: () => "blob:1", revokeObjectURL() {}},
    fetch: fetchFn,
    setInterval: () => 0, setTimeout, clearTimeout,
  });
  vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
  return {ctx, doc, getReloads: () => reloads, releaseFetch: () => releaseFetch?.()};
}

(async () => {
  // 1. Missing/unchanged version never reloads; mismatch reloads once when idle.
  const b1 = boot();
  b1.ctx.checkServerVersion("");
  b1.ctx.checkServerVersion(null);
  b1.ctx.checkServerVersion("v1");
  b1.ctx.checkServerVersion("v1");
  const unchanged = b1.getReloads();
  b1.ctx.checkServerVersion("v2");
  b1.ctx.checkServerVersion("v2");
  b1.ctx.checkServerVersion("v3");
  const idleOnce = b1.getReloads();

  // 2. Draft text defers reload and shows notice; clearing text auto-reloads.
  const b2 = boot();
  b2.ctx.checkServerVersion("v1");
  b2.doc.getElementById("message").value = "unsent";
  b2.ctx.checkServerVersion("v2");
  const draftDeferred = {reloads: b2.getReloads(), noticeHidden: b2.doc.getElementById("reload-notice").hidden};
  b2.doc.getElementById("message").value = "   ";
  b2.doc.getElementById("message").listeners.input[0]();
  const afterDraftClear = b2.getReloads();

  // 3. Open dialog defers reload; closing dialog auto-reloads.
  const b3 = boot();
  b3.ctx.checkServerVersion("v1");
  b3.doc.getElementById("issue-dialog").open = true;
  b3.ctx.checkServerVersion("v2");
  const dialogDeferred = {reloads: b3.getReloads(), noticeHidden: b3.doc.getElementById("reload-notice").hidden};
  b3.doc.getElementById("issue-dialog").open = false;
  b3.doc.getElementById("issue-dialog").listeners.close[0]();
  const afterDialogClose = b3.getReloads();

  // 4. Pending image defers reload; removing image auto-reloads.
  const b4 = boot();
  b4.ctx.checkServerVersion("v1");
  b4.ctx.attachImage({type: "image/png", size: 10, name: "a.png"});
  b4.ctx.checkServerVersion("v2");
  const imgDeferred = b4.getReloads();
  vm.runInContext("removeAttachment(pendingImages[0]);", b4.ctx);
  const afterImgClear = b4.getReloads();

  // 5. In-flight submit defers reload (even after draft cleared) until submit finishes.
  const b5 = boot({holdSubmit: true});
  b5.ctx.checkServerVersion("v1");
  b5.doc.getElementById("message").value = "send me";
  const sub = b5.doc.getElementById("composer").listeners.submit[0]({preventDefault() {}});
  await new Promise((r) => setImmediate(r));
  b5.ctx.checkServerVersion("v2");
  const sendingDeferred = b5.getReloads();
  b5.releaseFetch();
  await sub;
  const afterSubmit = b5.getReloads();

  // 6. Manual Reload now works even while draft is non-empty.
  const b6 = boot();
  b6.ctx.checkServerVersion("v1");
  b6.doc.getElementById("message").value = "keep";
  b6.ctx.checkServerVersion("v2");
  b6.doc.getElementById("reload-action").listeners.click[0]();
  const manualReload = b6.getReloads();

  console.log(JSON.stringify({
    unchanged, idleOnce, draftDeferred, afterDraftClear,
    dialogDeferred, afterDialogClose, imgDeferred, afterImgClear,
    sendingDeferred, afterSubmit, manualReload,
  }));
})();
"""
        run = subprocess.run(["node", "-e", probe, str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["unchanged"], 0)
        self.assertEqual(res["idleOnce"], 1)
        self.assertEqual(res["draftDeferred"], {"reloads": 0, "noticeHidden": False})
        self.assertEqual(res["afterDraftClear"], 1)
        self.assertEqual(res["dialogDeferred"], {"reloads": 0, "noticeHidden": False})
        self.assertEqual(res["afterDialogClose"], 1)
        self.assertEqual(res["imgDeferred"], 0)
        self.assertEqual(res["afterImgClear"], 1)
        self.assertEqual(res["sendingDeferred"], 0)
        self.assertEqual(res["afterSubmit"], 1)
        self.assertEqual(res["manualReload"], 1)

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_working_turn_timer_picks_stable_css_animation_and_clears_when_idle(self):
        app = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (id) => ({
  id, textContent: "", value: "", hidden: true, disabled: false, open: false,
  dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
  addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
  classList: {add() {}, remove() {}}, querySelector() { return null; },
  querySelectorAll() { return []; }, setAttribute() {}, removeAttribute() {},
  toggleAttribute() {}, focus() {}, closest() { return makeNode("aside"); },
  append(...n) { this.children.push(...n); }, prepend(...n) { this.children.unshift(...n); },
  replaceChildren(...n) { this.children = n; },
});
const doc = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode(id));
    return nodes.get(id);
  },
  createElement() { return makeNode("tmp"); },
  createElementNS() { return makeNode("svg"); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
let nowMs = 100000;
const RealDate = Date;
const FakeDate = class extends RealDate {
  static now() { return nowMs; }
};
const rolls = [0.05, 0.30, 0.60, 0.90, 0.35, 0.85];
let rollIdx = 0;
const fakeMath = Object.create(Math);
fakeMath.random = () => rolls[rollIdx++] ?? 0;

let writes = 0;
const rawTiming = makeNode("turn-timing");
let animValue;
Object.defineProperty(rawTiming.dataset, "animation", {
  configurable: true,
  enumerable: true,
  get() { return animValue; },
  set(v) { writes += 1; animValue = v; },
});
nodes.set("turn-timing", rawTiming);

const ctx = vm.createContext({
  document: doc,
  Date: FakeDate,
  Math: fakeMath,
  setInterval: () => 0,
  setTimeout,
  clearTimeout,
  console,
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);

const snap = () => ({
  hidden: rawTiming.hidden, text: rawTiming.textContent,
  anim: rawTiming.dataset.animation || "", working: rawTiming.dataset.working || "", writes,
});

// Turn 1 (startedAt=95): picks index 0 ("rainbow"), stays stable across polls, elapsed seconds, and project switches.
vm.runInContext('coordinator = {rateLimits: {}, turnTiming: {startedAt: 95}}; canInterrupt = true; compacting = ""; showCoordinatorStatus();', ctx);
const t1Start = snap();
nowMs = 104000;
vm.runInContext('showCoordinatorStatus();', ctx);
const t1Poll = snap();
vm.runInContext('resetChatView("other"); showCoordinatorStatus();', ctx);
const t1Switch = snap();

// Completed ("Worked for"): clears animation.
vm.runInContext('coordinator = {rateLimits: {}, turnTiming: {startedAt: 95, completedAt: 105, durationMs: 10000}}; canInterrupt = false; showCoordinatorStatus();', ctx);
const afterComplete = snap();

// Same startedAt after idle poll picks a fresh random animation -> index 1 ("spinner").
vm.runInContext('coordinator = {rateLimits: {}, turnTiming: {startedAt: 95}}; canInterrupt = true; showCoordinatorStatus();', ctx);
const sameStartAfterIdle = snap();

// Interrupted / canInterrupt=false without durationMs clears animation.
vm.runInContext('canInterrupt = false; showCoordinatorStatus();', ctx);
const afterInterrupt = snap();

// New active turn -> index 2 ("pulse"), then direct jump to startedAt=120 with no idle poll -> index 3 ("shimmer").
vm.runInContext('coordinator = {rateLimits: {}, turnTiming: {startedAt: 110}}; canInterrupt = true; showCoordinatorStatus();', ctx);
const turnPulse = snap();
vm.runInContext('coordinator = {rateLimits: {}, turnTiming: {startedAt: 120}}; canInterrupt = true; showCoordinatorStatus();', ctx);
const turnShimmer = snap();

// Missing turnTiming clears animation.
vm.runInContext('coordinator = {rateLimits: {}}; canInterrupt = true; showCoordinatorStatus();', ctx);
const missingTiming = snap();

// Compaction running clears animation even if canInterrupt/startedAt happen to be set; queued still animates.
vm.runInContext('coordinator = {rateLimits: {}, turnTiming: {startedAt: 130}}; canInterrupt = true; compacting = "queued"; showCoordinatorStatus();', ctx);
const queuedAnim = snap();
vm.runInContext('compacting = "running"; showCoordinatorStatus();', ctx);
const compactingClears = snap();
vm.runInContext('compacting = ""; showCoordinatorStatus();', ctx);
const afterCompactingIdleStillStarted = snap();

console.log(JSON.stringify({
  t1Start, t1Poll, t1Switch, afterComplete, sameStartAfterIdle,
  afterInterrupt, turnPulse, turnShimmer, missingTiming,
  queuedAnim, compactingClears, afterCompactingIdleStillStarted,
}));
"""
        run = subprocess.run(["node", "-e", probe, str(app)], text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["t1Start"]["anim"], "rainbow")
        self.assertEqual(res["t1Start"]["working"], "true")
        self.assertEqual(res["t1Start"]["writes"], 1)
        self.assertEqual(res["t1Poll"]["text"], "Working for 9s")
        self.assertEqual(res["t1Poll"]["anim"], "rainbow")
        self.assertEqual(res["t1Poll"]["working"], "true")
        self.assertEqual(res["t1Poll"]["writes"], 1)
        self.assertEqual(res["t1Switch"]["anim"], "rainbow")
        self.assertEqual(res["t1Switch"]["writes"], 1)
        self.assertEqual(res["afterComplete"]["anim"], "")
        self.assertEqual(res["afterComplete"]["working"], "")
        self.assertTrue(res["afterComplete"]["text"].startswith("Worked for 10s"))
        self.assertEqual(res["sameStartAfterIdle"]["anim"], "spinner")
        self.assertEqual(res["afterInterrupt"]["anim"], "")
        self.assertEqual(res["afterInterrupt"]["working"], "")
        self.assertEqual(res["turnPulse"]["anim"], "pulse")
        self.assertEqual(res["turnShimmer"]["anim"], "shimmer")
        self.assertEqual(res["missingTiming"]["anim"], "")
        self.assertEqual(res["queuedAnim"]["anim"], "spinner")
        self.assertEqual(res["queuedAnim"]["working"], "true")
        self.assertEqual(res["queuedAnim"]["text"], "Working for 0s · Compaction queued")
        self.assertEqual(res["compactingClears"]["anim"], "")
        self.assertEqual(res["compactingClears"]["working"], "true")
        self.assertEqual(res["afterCompactingIdleStillStarted"]["anim"], "shimmer")

    def test_turn_timing_css_defines_tabular_nums_all_animations_and_reduced_motion(self):
        css = (Path(__file__).resolve().parents[1] / "symphony/web/style.css").read_text(encoding="utf-8")
        self.assertIn("font-variant-numeric: tabular-nums;", css)
        for variant in ("rainbow", "spinner", "pulse", "shimmer"):
            self.assertIn(f'#turn-timing[data-animation="{variant}"]', css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        self.assertIn("-webkit-background-clip: border-box;", css)

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_header_chips_image_modal_compaction_and_issue_status_ui(self):
        web = Path(__file__).resolve().parents[1] / "symphony/web"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, textContent: "", innerHTML: "", value: "", hidden: false, disabled: false, open: false,
    draggable: false, tabIndex: -1, href: "", src: "", alt: "", title: "", className: "", scrollLeft: 0,
    dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
    classList: {add(...c) { node.className = [node.className, ...c].filter(Boolean).join(" "); }, remove() {}},
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute(n, v) { this[n] = String(v); },
    getAttribute(n) { return this[n]; },
    removeAttribute(n) { delete this[n]; },
    toggleAttribute(n, f) { if (f) this[n] = ""; else delete this[n]; },
    focus() { doc.activeElement = this; },
    setSelectionRange() {},
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    },
    closest(sel) {
      if (sel === "aside") return this._aside ||= makeNode("aside");
      if (sel === ".project-chip" && this.className.includes("project-chip")) return this;
      return this.hidden ? this : null;
    },
    getBoundingClientRect() { return {left: 0, right: 100, top: 0, bottom: 30, width: 100, height: 30}; },
    append(...items) { this.children.push(...items); node._relink(); },
    prepend(...items) { this.children.unshift(...items); node._relink(); },
    replaceChildren(...items) { this.children = items; node._relink(); },
    _relink() { for (const c of this.children) if (c && typeof c === "object") c.parentNode = this; },
    showModal() { this.open = true; },
    close() { this.open = false; for (const h of this.listeners.close || []) h(); },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    querySelectorAll(sel) {
      const out = [];
      const match = (n) => {
        if (!n || typeof n !== "object") return false;
        if (sel === 'button[role="tab"]') return n.tag === "button" && n.role === "tab";
        if (sel === '[role="option"]') return n.role === "option";
        if (sel === '[aria-selected="true"]') return n["aria-selected"] === "true";
        if (sel.startsWith(".")) return String(n.className || "").split(/\s+/).includes(sel.slice(1));
        if (sel.startsWith("#")) return n.id === sel.slice(1);
        return false;
      };
      for (const c of this.children) {
        if (!c || typeof c !== "object") continue;
        if (match(c)) out.push(c);
        if (c.querySelectorAll) out.push(...c.querySelectorAll(sel));
      }
      return out;
    },
  };
  return node;
};
const docListeners = {};
const doc = {
  activeElement: null,
  getElementById(id) {
    if (!nodes.has(id)) {
      const created = nodes.get("repos")?.querySelector?.("#" + id);
      if (created) return created;
      nodes.set(id, makeNode(id.endsWith("dialog") ? "dialog" : "div", id));
    }
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector() { return this.getElementById("main"); },
  querySelectorAll() { return []; },
  addEventListener(t, h) { (docListeners[t] ||= []).push(h); },
};
const store = new Map();
const localStorage = {
  getItem(k) { return store.has(k) ? store.get(k) : null; },
  setItem(k, v) { store.set(k, String(v)); },
};
const statusPosts = [];
const fetch = async (path, options = {}) => {
  if (path === "/api/issue-status") {
    statusPosts.push(JSON.parse(options.body));
    return {ok: true, json: async () => ({issue: "KIAN-1", state: {id: "s-todo", name: "Todo", type: "unstarted", color: "#00f"}, updatedAt: "2026-11-28T13:00:00Z"})};
  }
  return {ok: true, json: async () => ({
    messages: [], busy: false, canInterrupt: false, stream: "", streamHtml: "",
    tasks: [], signedIn: true, login: null, paused: "", view: "", repo: "",
    repoActivity: {}, coordinator: {}, issueError: "", updateAvailable: false, draining: false,
  })};
};
const ctx = vm.createContext({
  document: doc, localStorage, fetch, URL: globalThis.URL, URLSearchParams: globalThis.URLSearchParams,
  location: {origin: "https://symphony.test"}, setInterval: () => 0, setTimeout, clearTimeout, console,
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
ctx.poll = () => {};
vm.runInContext(fs.readFileSync(process.argv[3], "utf8"), ctx);
(async () => {
  const projects = [
    {id: "proj-a", name: "Alpha", icon: "", repo: "owner/a", status: {name: "In Progress", type: "started", color: "#f2c94c"}, issues: [
      {identifier: "KIAN-1", title: "One", url: "https://linear.app/a", state: {name: "Backlog", type: "backlog", color: "#bbb"}, priority: 2, priorityLabel: "High", estimate: 2, dueDate: null, labels: [], plan: null, planHtml: "", project: "Alpha", projectId: "proj-a"},
    ]},
    {id: "proj-paused", name: "Sleeping", icon: "", repo: "owner/p", status: {name: "Paused", type: "backlog", color: "#888"}, issues: []},
    {id: "proj-b", name: "Beta", icon: "", repo: "owner/b", status: {name: "Backlog", type: "backlog", color: "#f2994a"}, issues: []},
  ];
  vm.runInContext('workByRepo = {"owner/a": "working", "owner/b": "waiting"}', ctx);
  ctx.updateProjects(projects, true);
  const reposEl = doc.getElementById("repos");
  const allTabs = reposEl.querySelectorAll('button[role="tab"]').map((t) => ({
    id: t.id, project: t.dataset.project, paused: t.dataset.paused || "",
    status: t.querySelector(".project-status")?.dataset.status || "",
    symbol: t.querySelector(".project-status")?.textContent || "",
  }));
  const pausedListHiddenBefore = doc.getElementById("paused-projects-list").hidden;
  doc.getElementById("paused-projects-toggle").listeners.click[0]();
  const pausedListHiddenAfter = doc.getElementById("paused-projects-list").hidden;

  // Drag Beta before Alpha via pointer events
  const alphaTab = reposEl.querySelectorAll('button[role="tab"]').find((t) => t.dataset.project === "proj-a");
  const betaTab = reposEl.querySelectorAll('button[role="tab"]').find((t) => t.dataset.project === "proj-b");
  const chipRect = (tab) => {
    const slot = Number(tab.style.order) || (tab === alphaTab ? 1 : 2);
    const left = slot === 1 ? 100 : 190;
    return {left, right: left + 80, top: 0, bottom: 30, width: 80, height: 30};
  };
  alphaTab.getBoundingClientRect = () => chipRect(alphaTab);
  betaTab.getBoundingClientRect = () => chipRect(betaTab);
  betaTab.listeners.pointerdown[0]({pointerId: 1, button: 0, pointerType: "mouse", clientX: 230, clientY: 15});
  for (const h of docListeners.pointermove || []) h({pointerId: 1, clientX: 120, clientY: 15});
  for (const h of docListeners.pointerup || []) h({pointerId: 1, clientX: 120, clientY: 15});
  const savedOrder = JSON.parse(localStorage.getItem("symphony.projectOrder") || "[]");

  // Switching to All repositories keeps combined issue + project pill
  ctx.selectProject("");
  const projectPills = doc.getElementById("backlog").querySelectorAll(".issue-project").length;

  // Image modal opens and restores focus on close
  const gallery = ctx.imageGallery([{name: "abc.png", type: "image/png"}], "message-images");
  const imgBtn = gallery.children[0];
  imgBtn.focus();
  imgBtn.listeners.click[0]();
  const imgOpen = doc.getElementById("image-dialog").open;
  doc.getElementById("image-close").listeners.click[0]();
  const imgClosed = !doc.getElementById("image-dialog").open;
  const restoredImgFocus = doc.activeElement === imgBtn;

  // Expandable compaction message
  const compactEl = ctx.createMessage({
    id: 10, role: "system", text: "Coordinator context compacted.",
    meta: {kind: "compaction", compactionText: "Summary line", compactionHtml: "<p>Summary line</p>"},
  });
  const compactDetails = compactEl.querySelector(".compaction-details");

  // Issue status picker updates Linear status via /api/issue-status
  const layout = ctx.issueLayout({
    identifier: "KIAN-1", title: "One", descriptionHtml: "", priority: 2, priorityLabel: "High",
    assignee: null, labels: [], project: null, team: {name: "Kian", states: [
      {id: "s-back", name: "Backlog", type: "backlog", color: "#bbb"},
      {id: "s-todo", name: "Todo", type: "unstarted", color: "#00f"},
    ]},
    state: {id: "s-back", name: "Backlog", type: "backlog", color: "#bbb"},
    children: [], relations: [], inverseRelations: [], releases: [], subscribers: [],
    attachments: [], documents: [], comments: [], history: [], reactions: [], previousIdentifiers: [],
    creator: null,
  });
  const trigger = layout.querySelector("#issue-status-trigger");
  trigger.listeners.click[0]();
  const options = layout.querySelectorAll('[role="option"]');
  await options[1].listeners.click[0]();

  console.log(JSON.stringify({
    allTabs, pausedListHiddenBefore, pausedListHiddenAfter, savedOrder, projectPills,
    imgOpen, imgClosed, restoredImgFocus,
    compactSummary: compactDetails?.children?.[0]?.textContent || "",
    compactHtml: compactDetails?.children?.[1]?.innerHTML || "",
    compactOpen: compactDetails?.open,
    statusPosts,
    triggerAfter: trigger.textContent || trigger.querySelector(".issue-status-current")?.children?.[1]?.textContent || "",
  }));
})();
"""
        run = subprocess.run(
            ["node", "-e", probe, str(web / "panes.js"), str(web / "app.js"), str(web / "issue.js")],
            text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["allTabs"][0], {
            "id": "project-tab-all", "project": "", "paused": "", "status": "", "symbol": "",
        })
        self.assertEqual([t["project"] for t in res["allTabs"][1:]], ["proj-a", "proj-b", "proj-paused"])
        self.assertEqual([t["status"] for t in res["allTabs"][1:]], ["working", "waiting", "stopped"])
        self.assertTrue(res["pausedListHiddenBefore"])
        self.assertFalse(res["pausedListHiddenAfter"])
        self.assertEqual(res["savedOrder"], ["proj-b", "proj-a", "proj-paused"])
        self.assertEqual(res["projectPills"], 1)
        self.assertTrue(res["imgOpen"])
        self.assertTrue(res["imgClosed"])
        self.assertTrue(res["restoredImgFocus"])
        self.assertEqual(res["compactSummary"], "Coordinator context compacted.")
        self.assertEqual(res["compactHtml"], "<p>Summary line</p>")
        self.assertFalse(res["compactOpen"])
        self.assertEqual(res["statusPosts"], [{"issue": "KIAN-1", "stateId": "s-todo"}])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_live_activity_rendering_and_thinking_tool_visibility_toggles(self):
        web = Path(__file__).resolve().parents[1] / "symphony/web"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, tagName: tag.toUpperCase(), nodeType: 1, textContent: "", innerHTML: "", value: "",
    hidden: false, disabled: false, open: false, dataset: {}, style: {setProperty() {}},
    listeners: {}, children: [], get childNodes() { return this.children; },
    className: "",
    classList: {
      add(...c) { node.className = [...new Set([...(node.className ? node.className.split(" ") : []), ...c])].join(" "); },
      remove(...c) { node.className = (node.className || "").split(" ").filter((x) => !c.includes(x)).join(" "); },
    },
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute(n, v) { this[n] = String(v); }, removeAttribute(n) { delete this[n]; },
    toggleAttribute() {}, focus() {}, setSelectionRange() {}, contains() { return false; },
    closest() { return makeNode("aside"); },
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    querySelectorAll(sel) {
      const out = [];
      const visit = (n) => {
        for (const c of n.children || []) {
          if (sel.startsWith(".") && (c.className || "").split(" ").includes(sel.slice(1))) out.push(c);
          visit(c);
        }
      };
      visit(this);
      return out;
    },
  };
  return node;
};
const doc = {
  activeElement: null,
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  querySelector(sel) { return sel === "main" ? this.getElementById("main") : null; },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const fetch = async (path, options = {}) => {
  if (path === "/api/chat") {
    const body = JSON.parse(options.body);
    if (body.text === "/thinking") {
      return {ok: true, json: async () => ({
        message: {id: 1, role: "user", text: "/thinking", images: []},
        reply: {id: 2, role: "system", text: "Thinking output is now on.", images: []},
        showThinking: true, showTools: true,
      })};
    }
    if (body.text === "/show-tools") {
      return {ok: true, json: async () => ({
        message: {id: 3, role: "user", text: "/show-tools", images: []},
        reply: {id: 4, role: "system", text: "Tool activity is now off.", images: []},
        showThinking: true, showTools: false,
      })};
    }
  }
  return {ok: true, json: async () => ({})};
};
const ctx = vm.createContext({
  document: doc, fetch, setInterval: () => 0, setTimeout, clearTimeout, console,
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
(async () => {
  const chatLog = doc.getElementById("chat-log");
  const defaults = {thinking: chatLog.dataset.showThinking, tools: chatLog.dataset.showTools};
  vm.runInContext(`
    updateStream("Checking", "<p>Checking</p>", [
      {id: "t1", kind: "thinking", text: "Let me inspect", state: "active"},
      {id: "tool1", kind: "tool", name: "read_file", summary: "app.js", state: "active", input: "{}", output: ""},
      {id: "n1", kind: "notice", level: "retry", text: "Retry 1/3"},
      {id: "txt1", kind: "text", text: "Checking", html: "<p>Checking</p>"},
    ]);
  `, ctx);
  const streamEl = doc.getElementById("stream");
  const streamClasses = streamEl.children.map((c) => c.className);
  await ctx.submit("/thinking");
  const afterThinking = {thinking: chatLog.dataset.showThinking, tools: chatLog.dataset.showTools};
  await ctx.submit("/show-tools");
  const afterTools = {thinking: chatLog.dataset.showThinking, tools: chatLog.dataset.showTools};
  const msgField = doc.getElementById("message");
  doc.activeElement = msgField;
  msgField.value = "/show";
  const showMatches = ctx.matchingCommands().map(([cmd]) => cmd);
  msgField.value = "/think";
  const thinkMatches = ctx.matchingCommands().map(([cmd]) => cmd);
  console.log(JSON.stringify({defaults, streamClasses, afterThinking, afterTools, showMatches, thinkMatches}));
})();
"""
        run = subprocess.run(
            ["node", "-e", probe, str(web / "panes.js"), str(web / "app.js")],
            text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["defaults"], {"thinking": "false", "tools": "true"})
        self.assertEqual(res["streamClasses"], [
            "activity-item activity-thinking",
            "activity-item activity-tool",
            "activity-item activity-notice",
            "activity-item activity-text issue-markdown",
        ])
        self.assertEqual(res["afterThinking"], {"thinking": "true", "tools": "true"})
        self.assertEqual(res["afterTools"], {"thinking": "true", "tools": "false"})
        self.assertEqual(res["showMatches"], ["/show-thinking", "/show-tools"])
        self.assertEqual(res["thinkMatches"], ["/thinking"])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_config_control_pause_resume_and_confirmed_hard_stop_modal(self):
        web = Path(__file__).resolve().parents[1] / "symphony/web"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, tagName: tag.toUpperCase(), nodeType: 1, textContent: "", innerHTML: "", value: "",
    hidden: false, disabled: false, open: false, dataset: {}, style: {setProperty() {}},
    listeners: {}, children: [], get childNodes() { return this.children; },
    className: "",
    classList: {add() {}, remove() {}},
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute(n, v) { this[n] = String(v); }, removeAttribute(n) { delete this[n]; },
    toggleAttribute() {}, focus() { doc.activeElement = this; }, setSelectionRange() {},
    showModal() { this.open = true; },
    close() { this.open = false; (this.listeners.close || []).forEach((h) => h()); },
    contains() { return false; }, closest() { return makeNode("aside"); },
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    querySelector() { return null; }, querySelectorAll() { return []; },
  };
  return node;
};
const doc = {
  activeElement: null,
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  createTextNode(text) { return {nodeType: 3, textContent: text}; },
  querySelector(sel) { return sel === "main" ? this.getElementById("main") : null; },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const actions = [];
let serverControl = {
  state: "running", manualPause: "", draining: false, holding: false,
  activeWork: {
    coordinators: [{repo: "owner/repo", label: "Fixture (owner/repo)", compacting: false}],
    workers: [{issue: "KIAN-42", repo: "owner/repo", title: "Fix thing", phase: "working", tier: "flash"}],
    queuedMessages: 1, queuedTasks: 2, activeCount: 2,
  },
  lastStopOutcome: null,
};
const configPayload = () => ({
  control: serverControl,
  opencodeGo: {configured: true, malformed: false, busy: false},
  antigravity: {signedIn: true, account: {}, accounts: [], login: null, busy: false},
});
const fetch = async (path, options = {}) => {
  if (path === "/api/config" && !options.method) {
    return {ok: true, json: async () => configPayload()};
  }
  if (path === "/api/config" && options.method === "POST") {
    const body = JSON.parse(options.body);
    actions.push(body.action);
    if (body.action === "pause_symphony") {
      serverControl = {...serverControl, state: "draining", manualPause: "paused", holding: true};
    } else if (body.action === "hard_stop_symphony") {
      serverControl = {
        state: "hard_stopped", manualPause: "hard_stopped", draining: false, holding: true,
        activeWork: {coordinators: [], workers: [], queuedMessages: 1, queuedTasks: 2, activeCount: 0},
        lastStopOutcome: {
          at: 1,
          interruptedCoordinators: [{repo: "owner/repo", label: "Fixture (owner/repo)"}],
          interruptedWorkers: [{issue: "KIAN-42", repo: "owner/repo", title: "Fix thing", phase: "working", tier: "flash"}],
          failed: [{kind: "worker", id: "KIAN-99", error: "still exiting"}],
        },
      };
    } else if (body.action === "resume_symphony") {
      serverControl = {...serverControl, state: "running", manualPause: "", holding: false, lastStopOutcome: null};
    }
    return {ok: true, json: async () => configPayload()};
  }
  return {ok: true, json: async () => ({content: "", html: ""})};
};
const ctx = vm.createContext({
  document: doc, fetch, AbortSignal, setInterval: () => 0, setTimeout, clearTimeout, console,
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
(async () => {
  ctx.openConfig();
  await new Promise((r) => setTimeout(r, 10));
  const initialPauseHidden = doc.getElementById("config-control-pause").hidden;
  const initialResumeHidden = doc.getElementById("config-control-resume").hidden;

  // Pause enters draining while active work exists.
  await doc.getElementById("config-control-pause").listeners.click[0]();
  await new Promise((r) => setTimeout(r, 10));
  const drainingStatus = doc.getElementById("config-control-status").textContent;
  const drainingResumeHidden = doc.getElementById("config-control-resume").hidden;

  // Hard Stop opens confirmation modal listing active work and focusing Cancel.
  await doc.getElementById("config-control-hard-stop").listeners.click[0]();
  const modalOpen = doc.getElementById("hard-stop-dialog").open;
  const focusedId = doc.activeElement?.id || "";
  const collectText = (n) => (n.textContent || "") + (n.children || []).map(collectText).join(" ");
  const modalText = collectText(doc.getElementById("hard-stop-work-list"));

  // Cancel closes without invoking hard_stop_symphony.
  doc.getElementById("hard-stop-cancel").listeners.click[0]();
  const afterCancelOpen = doc.getElementById("hard-stop-dialog").open;
  const actionsAfterCancel = [...actions];

  // Confirming Hard Stop runs hard_stop_symphony and displays outcome + failure in Config.
  await doc.getElementById("config-control-hard-stop").listeners.click[0]();
  await doc.getElementById("hard-stop-confirm").listeners.click[0]();
  await new Promise((r) => setTimeout(r, 10));
  const outcomeHidden = doc.getElementById("config-control-outcome").hidden;
  const outcomeText = collectText(doc.getElementById("config-control-outcome"));

  // Resume clears pause and outcome.
  await doc.getElementById("config-control-resume").listeners.click[0]();
  await new Promise((r) => setTimeout(r, 10));
  const resumedState = doc.getElementById("config-control-status").dataset.state;
  const outcomeHiddenAfterResume = doc.getElementById("config-control-outcome").hidden;

  console.log(JSON.stringify({
    initialPauseHidden, initialResumeHidden, drainingStatus, drainingResumeHidden,
    modalOpen, focusedId, modalText, afterCancelOpen, actionsAfterCancel,
    actions, outcomeHidden, outcomeText, resumedState, outcomeHiddenAfterResume,
  }));
})();
"""
        run = subprocess.run(
            ["node", "-e", probe, str(web / "panes.js"), str(web / "app.js")],
            text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertFalse(res["initialPauseHidden"])
        self.assertTrue(res["initialResumeHidden"])
        self.assertIn("Draining", res["drainingStatus"])
        self.assertFalse(res["drainingResumeHidden"])
        self.assertTrue(res["modalOpen"])
        self.assertEqual(res["focusedId"], "hard-stop-cancel")
        self.assertIn("KIAN-42", res["modalText"])
        self.assertIn("Fixture (owner/repo)", res["modalText"])
        self.assertFalse(res["afterCancelOpen"])
        self.assertEqual(res["actionsAfterCancel"], ["pause_symphony"])
        self.assertEqual(res["actions"], ["pause_symphony", "hard_stop_symphony", "resume_symphony"])
        self.assertFalse(res["outcomeHidden"])
        self.assertIn("KIAN-42", res["outcomeText"])
        self.assertIn("KIAN-99", res["outcomeText"])
        self.assertEqual(res["resumedState"], "running")
        self.assertTrue(res["outcomeHiddenAfterResume"])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_spotlight_command_bar_and_shortcut_menu_rebind_conflict_and_reset(self):
        web = Path(__file__).resolve().parents[1] / "symphony/web"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const nodes = new Map();
const docListeners = {};
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, tagName: tag.toUpperCase(), nodeType: 1, textContent: "", innerHTML: "", value: "",
    hidden: false, disabled: false, open: false, dataset: {}, style: {setProperty() {}},
    listeners: {}, children: [], get childNodes() { return this.children; },
    className: "", scrollTop: 0, clientHeight: 200, offsetTop: 0, offsetHeight: 36,
    classList: {
      add(...c) { node.className = [...new Set([...(node.className ? node.className.split(" ") : []), ...c])].join(" "); },
      remove(...c) { node.className = (node.className || "").split(" ").filter((x) => !c.includes(x)).join(" "); },
      toggle(c, on) { if (on) this.add(c); else this.remove(c); },
    },
    addEventListener(t, h) { (this.listeners[t] ||= []).push(h); },
    setAttribute(n, v) { this[n] = String(v); }, removeAttribute(n) { delete this[n]; },
    toggleAttribute() {}, focus() { doc.activeElement = this; }, setSelectionRange() {},
    showModal() { this.open = true; },
    close() { this.open = false; (this.listeners.close || []).forEach((h) => h()); },
    contains() { return false; }, closest() { return makeNode("aside"); },
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    querySelectorAll(sel) {
      const out = [];
      const visit = (n) => {
        for (const c of n.children || []) {
          if (sel.startsWith(".") && (c.className || "").split(" ").includes(sel.slice(1))) out.push(c);
          visit(c);
        }
      };
      visit(this);
      return out;
    },
  };
  return node;
};
const doc = {
  activeElement: null,
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode("div", id));
    return nodes.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  createTextNode(text) { return {nodeType: 3, textContent: text}; },
  querySelector(sel) {
    if (sel === "main") return this.getElementById("main");
    if (sel === "dialog[open]") {
      for (const n of nodes.values()) {
        if (n.id.endsWith("-dialog") && n.open) return n;
      }
      return null;
    }
    return null;
  },
  querySelectorAll() { return []; },
  addEventListener(t, h) { (docListeners[t] ||= []).push(h); },
};
const storage = new Map();
const localStorage = {
  getItem(k) { return storage.has(k) ? storage.get(k) : null; },
  setItem(k, v) { storage.set(k, String(v)); },
};
const statusPosts = [];
const fetch = async (path, options = {}) => {
  if (path === "/api/issue-status") {
    statusPosts.push(JSON.parse(options.body));
    return {ok: true, json: async () => ({issue: "KIAN-10", state: {id: "todo", name: "Todo", type: "unstarted"}})};
  }
  return {ok: true, json: async () => ({content: "", html: ""})};
};
const ctx = vm.createContext({
  document: doc, fetch, AbortSignal, localStorage, navigator: {platform: "Linux"},
  setInterval: () => 0, setTimeout, clearTimeout, console,
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
(async () => {
  vm.runInContext(`
    currentProjects = [
      {id: "p1", repo: "o/one", name: "Alpha", issues: [
        {identifier: "KIAN-10", title: "Ship feature", project: "Alpha", projectId: "p1", state: {name: "Backlog", type: "backlog", color: "#999"}, priority: 2, priorityLabel: "High", labels: []},
      ]},
      {id: "p2", repo: "o/two", name: "Beta", issues: []},
    ];
    projectCache = new Map(currentProjects.map((p) => [p.id, p]));
    projectRepos = new Map([["", ""], ["p1", "o/one"], ["p2", "o/two"]]);
    issueCache = new Map([["", currentProjects[0].issues], ["p1", currentProjects[0].issues], ["p2", []]]);
    selected = ""; selectedRepo = "";
  `, ctx);

  const fireDocKey = (e) => {
    const ev = {key: "", ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, isComposing: false,
      preventDefault() { this.defaultPrevented = true; }, ...e};
    for (const h of docListeners.keydown || []) h(ev);
    return ev;
  };

  // Ctrl+K opens Spotlight and focuses input.
  fireDocKey({ctrlKey: true, key: "k"});
  const openedByCtrlK = doc.getElementById("spotlight-dialog").open && doc.activeElement?.id === "spotlight-input";

  // Filter for Beta project and press Enter to switch.
  const input = doc.getElementById("spotlight-input");
  input.value = "Beta";
  input.listeners.input[0]();
  input.listeners.keydown[0]({key: "Enter", preventDefault() {}});
  const selectedAfterSwitch = vm.runInContext("selected", ctx);

  // Switch back to All, open Spotlight, filter for Start KIAN-10, press Enter.
  ctx.selectProject("");
  fireDocKey({ctrlKey: true, key: "k"});
  input.value = "KIAN-10";
  input.listeners.input[0]();
  input.listeners.keydown[0]({key: "Enter", preventDefault() {}});
  await new Promise((r) => setTimeout(r, 10));

  // Open Keyboard Shortcuts from Spotlight, test conflict rejection, valid rebind, trigger, and reset.
  fireDocKey({ctrlKey: true, key: "k"});
  input.value = "Keyboard shortcuts";
  input.listeners.input[0]();
  input.listeners.keydown[0]({key: "Enter", preventDefault() {}});
  const shortcutDialogOpen = doc.getElementById("shortcut-dialog").open;
  const editBtns = doc.getElementById("shortcut-list").querySelectorAll(".shortcut-edit-btn");
  const configBtn = editBtns.find((b) => b.dataset.shortcutId === "config");
  configBtn.listeners.click[0]();
  // Try assigning conflicting Mod+K (already used by spotlight)
  fireDocKey({ctrlKey: true, key: "k"});
  const conflictErr = doc.getElementById("shortcut-feedback").textContent;
  // Assign Mod+P to config
  fireDocKey({ctrlKey: true, key: "p"});
  const savedBinding = JSON.parse(localStorage.getItem("symphony.shortcuts")).config;
  // Close shortcut dialog and press Ctrl+P to open Config
  doc.getElementById("shortcut-close").listeners.click[0]();
  fireDocKey({ctrlKey: true, key: "p"});
  const configOpenedByCustom = doc.getElementById("config-dialog").open;
  doc.getElementById("config-close").listeners.click[0]();

  // Reset defaults
  ctx.openShortcutDialog();
  doc.getElementById("shortcut-reset").listeners.click[0]();
  const resetBinding = JSON.parse(localStorage.getItem("symphony.shortcuts")).config;

  console.log(JSON.stringify({
    openedByCtrlK, selectedAfterSwitch, statusPosts, shortcutDialogOpen,
    conflictErr, savedBinding, configOpenedByCustom, resetBinding,
  }));
})();
"""
        run = subprocess.run(
            ["node", "-e", probe, str(web / "panes.js"), str(web / "app.js")],
            text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertTrue(res["openedByCtrlK"])
        self.assertEqual(res["selectedAfterSwitch"], "p2")
        self.assertEqual(res["statusPosts"], [{"issue": "KIAN-10", "state": "Todo"}])
        self.assertTrue(res["shortcutDialogOpen"])
        self.assertIn("already assigned", res["conflictErr"])
        self.assertEqual(res["savedBinding"], "Mod+P")
        self.assertTrue(res["configOpenedByCustom"])
        self.assertEqual(res["resetBinding"], "Alt+,")

    def test_composer_drafts_and_collapsed_sessions_on_context_reset(self):
        web = Path(__file__).resolve().parents[1] / "symphony/web"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
class Node {
  constructor(tag = "div", id = "") {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.children = [];
    this.childNodes = this.children;
    this.listeners = {};
    this.classList = {
      _set: new Set(),
      add(...c) { c.forEach((x) => this._set.add(x)); this.className = [...this._set].join(" "); },
      remove(...c) { c.forEach((x) => this._set.delete(x)); this.className = [...this._set].join(" "); },
      toggle(c, force) { if (force ?? !this._set.has(c)) this._set.add(c); else this._set.delete(c); },
      contains(c) { return this._set.has(c); },
    };
    this.style = {setProperty() {}};
    this.dataset = {};
    this.hidden = false;
    this.value = "";
    this.textContent = "";
    this.className = "";
    this.title = "";
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.selectionStart = 0;
    this.selectionEnd = 0;
    this.disabled = false;
    this.open = false;
    this.attributes = {};
  }
  addEventListener(t, h) { (this.listeners[t] ||= []).push(h); }
  append(...n) { for (const x of n) this.children.push(x); }
  prepend(...n) { this.children.unshift(...n); }
  replaceChildren(...n) { this.children = [...n]; this.childNodes = this.children; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  removeAttribute(k) { delete this.attributes[k]; }
  getAttribute(k) { return this.attributes[k] ?? null; }
  toggleAttribute(k, f) { if (f) this.attributes[k] = ""; else delete this.attributes[k]; }
  closest(sel) { return sel === "aside" ? new Node("aside") : null; }
  focus() {}
  setSelectionRange(a, b) { this.selectionStart = a; this.selectionEnd = b; }
  contains() { return false; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const out = [];
    const walk = (n) => {
      for (const c of n.children || []) {
        if (sel.startsWith(".") && String(c.className || "").split(/\s+/).includes(sel.slice(1))) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
}
const store = new Map();
const localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
function boot() {
  const nodes = new Map();
  const get = (id, tag = "div") => { if (!nodes.has(id)) nodes.set(id, new Node(tag, id)); return nodes.get(id); };
  const doc = {
    hidden: false, activeElement: null, title: "Symphony",
    getElementById: (id) => get(id),
    createElement: (tag) => new Node(tag),
    createElementNS: (_ns, tag) => new Node(tag),
    querySelector: (s) => (s === "main" ? get("main", "main") : null),
    querySelectorAll: () => [],
    addEventListener() {},
  };
  const ctx = vm.createContext({
    document: doc, localStorage, console,
    URL: {createObjectURL: () => "", revokeObjectURL() {}},
    fetch: async () => ({ok: true, json: async () => ({})}),
    setInterval: () => 0, setTimeout: () => 0, clearTimeout() {},
    preloadIssueDetails() {},
  });
  ctx.globalThis = ctx;
  vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
  vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
  return {ctx, doc};
}
const projects = [
  {id: "p1", repo: "o/repo1", name: "Repo 1", icon: "", status: {name: "In Progress", type: "started"}, issues: [
    {identifier: "KIAN-50", title: "Draft", labels: [], state: {name: "Backlog", type: "backlog"}, planHash: "h1", plan: "Plan"},
  ]},
  {id: "p2", repo: "o/repo2", name: "Repo 2", icon: "", status: {name: "In Progress", type: "started"}, issues: []},
];
const a = boot();
a.ctx.updateProjects(projects, true);
a.ctx.selectProject("p1");
a.doc.getElementById("message").value = "draft for repo1";
a.doc.getElementById("message").listeners.input[0]();
a.ctx.selectProject("p2");
const draftOnRepo2 = a.doc.getElementById("message").value;
a.doc.getElementById("message").value = "draft for repo2";
a.doc.getElementById("message").listeners.input[0]();
a.ctx.selectProject("");
const draftOnAll = a.doc.getElementById("message").value;
a.doc.getElementById("message").value = "draft for all";
a.doc.getElementById("message").listeners.input[0]();
a.ctx.selectProject("p1");
const restoredRepo1 = a.doc.getElementById("message").value;

// Simulate reload with persisted localStorage
const b = boot();
const initialSelectedOnReload = vm.runInContext("selected", b.ctx);
b.ctx.updateProjects(projects, true);
const draftAfterReload = b.doc.getElementById("message").value;

// Collapsed sessions on /new and tools_updated boundaries + hidden trailing plan action
b.ctx.insertMessage({id: 1, role: "user", text: "Plan KIAN-50"});
b.ctx.insertMessage({id: 2, role: "system", text: "Proposed plan", meta: {kind: "plan_proposal", issue: "KIAN-50", planHash: "h1"}});
b.ctx.insertMessage({id: 3, role: "assistant", text: "Here is the plan"});
b.ctx.insertMessage({id: 4, role: "system", text: "Started a new coordinator session.", meta: {kind: "new_session", reason: "manual"}});
b.ctx.insertMessage({id: 5, role: "user", text: "Second session question"});
b.ctx.insertMessage({id: 6, role: "system", text: "Coordinator session reset (Symphony tools updated).", meta: {kind: "new_session", reason: "tools_updated"}});
b.ctx.syncApproveButtons();
const children = b.doc.getElementById("messages").children;
const collapses = children.filter((c) => c.dataset.sessionCollapse === "1");
const pendingHidden = b.doc.getElementById("pending-plan-actions").hidden;
console.log(JSON.stringify({
  draftOnRepo2, draftOnAll, restoredRepo1, initialSelectedOnReload, draftAfterReload,
  collapseCount: collapses.length,
  firstCollapse: {count: collapses[0]?.dataset.count, start: collapses[0]?.dataset.startId, end: collapses[0]?.dataset.endId, reason: collapses[0]?.dataset.reason},
  secondCollapse: {count: collapses[1]?.dataset.count, start: collapses[1]?.dataset.startId, end: collapses[1]?.dataset.endId, reason: collapses[1]?.dataset.reason},
  trailingBoundary: children[children.length - 1]?.dataset.sessionBoundary,
  pendingHidden,
}));
"""
        run = subprocess.run(
            ["node", "-e", probe, str(web / "panes.js"), str(web / "app.js")],
            text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertEqual(res["draftOnRepo2"], "")
        self.assertEqual(res["draftOnAll"], "")
        self.assertEqual(res["restoredRepo1"], "draft for repo1")
        self.assertEqual(res["initialSelectedOnReload"], "p1")
        self.assertEqual(res["draftAfterReload"], "draft for repo1")
        self.assertEqual(res["collapseCount"], 2)
        self.assertEqual(res["firstCollapse"], {"count": "3", "start": "1", "end": "3", "reason": "manual"})
        self.assertEqual(res["secondCollapse"], {"count": "1", "start": "5", "end": "5", "reason": "tools_updated"})
        self.assertEqual(res["trailingBoundary"], "1")
        self.assertTrue(res["pendingHidden"])

    def test_batch3_queued_edit_collapsed_copy_summary_and_building_banner(self):
        web = Path(__file__).resolve().parents[1] / "symphony/web"
        probe = r"""
const fs = require("fs");
const vm = require("vm");
class Node {
  constructor(tag = "div", id = "") {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.children = [];
    this.childNodes = this.children;
    this.listeners = {};
    this.classList = {
      _set: new Set(),
      add(...c) { c.forEach((x) => this._set.add(x)); this.className = [...this._set].join(" "); },
      remove(...c) { c.forEach((x) => this._set.delete(x)); this.className = [...this._set].join(" "); },
      toggle(c, force) { if (force ?? !this._set.has(c)) this._set.add(c); else this._set.delete(c); },
    };
    this.style = {setProperty() {}};
    this.dataset = {};
    this.hidden = false;
    this.value = "";
    this.textContent = "";
    this.className = "";
    this.title = "";
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.disabled = false;
    this.attributes = {};
  }
  addEventListener(t, h) { (this.listeners[t] ||= []).push(h); }
  append(...n) { for (const x of n) this.children.push(x); }
  prepend(...n) { this.children.unshift(...n); }
  replaceChildren(...n) { this.children = [...n]; this.childNodes = this.children; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  removeAttribute(k) { delete this.attributes[k]; }
  getAttribute(k) { return this.attributes[k] ?? null; }
  toggleAttribute(k, f) { if (f) this.attributes[k] = ""; else delete this.attributes[k]; }
  closest(sel) { return sel === "aside" ? new Node("aside") : null; }
  focus() {}
  setSelectionRange() {}
  contains() { return false; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const out = [];
    const walk = (n) => {
      for (const c of n.children || []) {
        if (sel.startsWith(".") && String(c.className || "").split(/\s+/).includes(sel.slice(1))) out.push(c);
        else if (c.tagName === sel.toUpperCase()) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
}
const nodes = new Map();
const get = (id, tag = "div") => { if (!nodes.has(id)) nodes.set(id, new Node(tag, id)); return nodes.get(id); };
const doc = {
  hidden: false, activeElement: null, title: "Symphony",
  getElementById: (id) => get(id),
  createElement: (tag) => new Node(tag),
  createElementNS: (_ns, tag) => new Node(tag),
  querySelector: (s) => (s === "main" ? get("main", "main") : null),
  querySelectorAll: () => [],
  addEventListener() {},
};
const calls = [];
const copied = [];
const ctx = vm.createContext({
  document: doc, console,
  navigator: {clipboard: {writeText: async (t) => { copied.push(t); }}},
  URL: {createObjectURL: () => "", revokeObjectURL() {}},
  fetch: async (url, opts) => {
    const body = opts?.body ? JSON.parse(opts.body) : null;
    calls.push({url, body});
    if (url === "/api/chat/queued") return {ok: true, json: async () => ({queued: {id: body.id, role: "user", text: body.text, images: [], repo: ""}})};
    if (url === "/api/chat/summarize") return {ok: true, json: async () => ({summary: "Summary for " + (body.startId ?? "active")})};
    return {ok: true, json: async () => ({})};
  },
  setInterval: () => 0, setTimeout: () => 0, clearTimeout() {},
  preloadIssueDetails() {},
});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);

(async () => {
  // 1. Building banner
  vm.runInContext('updateState = {updateAvailable: false, updateBuilding: true, updateState: "building", draining: false, update: {runningCommit: "1111111", availableCommit: "2222222", compareUrl: "https://github.com/KianBahasadri/clusterfork/compare/1111111...2222222", commitCount: 1, commits: ["KIAN-1214"]}}; renderUpdateNotice();', ctx);
  const buildingText = doc.getElementById("update-text").textContent;
  const buildingBtn = doc.getElementById("update-action").textContent;
  const buildingTone = doc.getElementById("update-notice").dataset.tone;

  // 2. Edit queued message via shortcut and save
  ctx.renderQueuedMessages([{id: 5, role: "user", text: "typo text", images: []}]);
  ctx.runShortcutAction("edit-queued");
  const editInput = doc.getElementById("queued-messages").querySelector(".queued-edit-input");
  editInput.value = "fixed text";
  editInput.listeners.input[0]();
  const saveBtn = doc.getElementById("queued-messages").querySelector(".queued-save-button");
  await saveBtn.listeners.click[0]();

  // 3. Collapsed session Copy summary button (with stopPropagation)
  ctx.insertMessage({id: 1, role: "user", text: "First"});
  ctx.insertMessage({id: 2, role: "assistant", text: "Second"});
  ctx.insertMessage({id: 3, role: "system", text: "Started a new coordinator session.", meta: {kind: "new_session", reason: "manual"}});
  const collapseCopy = doc.getElementById("messages").querySelector(".session-copy-btn");
  let prevented = false, stopped = false;
  collapseCopy.listeners.click[0]({preventDefault() { prevented = true; }, stopPropagation() { stopped = true; }});
  doc.getElementById("copy-context-btn").listeners.click[0]();
  await new Promise((r) => setTimeout(r, 15));

  console.log(JSON.stringify({buildingText, buildingBtn, buildingTone, calls, copied, prevented, stopped}));
})();
"""
        run = subprocess.run(
            ["node", "-e", probe, str(web / "panes.js"), str(web / "app.js")],
            text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertIn("building", res["buildingText"].lower())
        self.assertEqual(res["buildingBtn"], "Hold work")
        self.assertEqual(res["buildingTone"], "building")
        self.assertTrue(res["prevented"])
        self.assertTrue(res["stopped"])
        self.assertEqual(res["copied"], ["Summary for 1", "Summary for active"])
        self.assertEqual(res["calls"][0]["url"], "/api/chat/queued")
        self.assertEqual(res["calls"][0]["body"]["text"], "fixed text")

    def test_batch4_chips_triggers_blink_work_kinds_nav_appearance_and_controls(self):
        web = Path(__file__).resolve().parents[1] / "symphony/web"
        html = (web / "index.html").read_text()
        css = (web / "style.css").read_text()
        # KIAN-1206: "Commands" removed from search trigger/placeholder; visible borders on top-right controls
        self.assertNotIn(">Commands<", html)
        self.assertNotIn("Search commands", html)
        self.assertIn("border: 1px solid var(--line-strong);", css)
        # KIAN-1196: Pause button styled yellow via button-caution
        self.assertIn('id="config-control-pause" class="button-caution"', html)
        self.assertIn(".button-caution", css)
        # KIAN-1216: Appearance section in Config dialog
        self.assertIn("config-appearance-timestamps", html)
        self.assertIn("config-appearance-theme", html)
        self.assertIn(':root[data-theme="dark"]', css)
        self.assertIn('#chat-log[data-show-timestamps="true"] .message-timestamp', css)

        probe = r"""
const fs = require("fs");
const vm = require("vm");
class Node {
  constructor(tag = "div", id = "") {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.children = [];
    this.childNodes = this.children;
    this.listeners = {};
    this.classList = {
      _set: new Set(),
      add(...c) { c.forEach((x) => this._set.add(x)); this.className = [...this._set].join(" "); },
      remove(...c) { c.forEach((x) => this._set.delete(x)); this.className = [...this._set].join(" "); },
      toggle(c, force) { if (force ?? !this._set.has(c)) this._set.add(c); else this._set.delete(c); },
    };
    this.style = {setProperty() {}};
    this.dataset = {};
    this.hidden = false;
    this.value = "";
    this.checked = false;
    this.textContent = "";
    this.className = "";
    this.title = "";
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.disabled = false;
    this.attributes = {};
  }
  addEventListener(t, h) { (this.listeners[t] ||= []).push(h); }
  append(...n) { for (const x of n) this.children.push(x); }
  prepend(...n) { this.children.unshift(...n); }
  replaceChildren(...n) { this.children = [...n]; this.childNodes = this.children; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  removeAttribute(k) { delete this.attributes[k]; }
  getAttribute(k) { return this.attributes[k] ?? null; }
  toggleAttribute(k, f) { if (f) this.attributes[k] = ""; else delete this.attributes[k]; }
  closest(sel) { return sel === "aside" ? new Node("aside") : null; }
  focus() {}
  setSelectionRange() {}
  contains() { return false; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const out = [];
    const walk = (n) => {
      for (const c of n.children || []) {
        if (sel.startsWith(".") && String(c.className || "").split(/\s+/).includes(sel.slice(1))) out.push(c);
        else if (sel === 'button[role="tab"]' && c.tagName === "BUTTON" && c.attributes.role === "tab") out.push(c);
        else if (c.tagName === sel.toUpperCase()) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
}
const store = new Map();
const localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
const nodes = new Map();
const get = (id, tag = "div") => { if (!nodes.has(id)) nodes.set(id, new Node(tag, id)); return nodes.get(id); };
const docEl = new Node("html");
const doc = {
  documentElement: docEl, hidden: false, activeElement: null, title: "Symphony",
  getElementById: (id) => get(id),
  createElement: (tag) => new Node(tag),
  createElementNS: (_ns, tag) => new Node(tag),
  querySelector: (s) => (s === "main" ? get("main", "main") : null),
  querySelectorAll: () => [],
  addEventListener() {},
};
const configPosts = [];
const serverAppearance = {showTimestamps: false, theme: "system", syntaxTheme: "neutral"};
const ctx = vm.createContext({
  document: doc, localStorage, console, AbortSignal,
  URL: {createObjectURL: () => "", revokeObjectURL() {}},
  fetch: async (url, opts) => {
    const body = opts?.body ? JSON.parse(opts.body) : null;
    if (url === "/api/config") {
      configPosts.push(body);
      if (typeof body.showTimestamps === "boolean") serverAppearance.showTimestamps = body.showTimestamps;
      if (typeof body.theme === "string") serverAppearance.theme = body.theme;
      if (typeof body.syntaxTheme === "string") serverAppearance.syntaxTheme = body.syntaxTheme;
      return {ok: true, json: async () => ({appearance: {...serverAppearance}})};
    }
    return {ok: true, json: async () => ({})};
  },
  setInterval: () => 0, setTimeout: () => 0, clearTimeout() {},
  preloadIssueDetails() {},
});
ctx.globalThis = ctx;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);

(async () => {
  // KIAN-1207: no slash command shortcuts; prev/next project navigation exists
  const shortcutIds = vm.runInContext("SHORTCUT_DEFINITIONS.map((d) => d.id)", ctx);
  const projects = [
    {id: "p1", repo: "o/r1", name: "One", icon: "", status: {name: "In Progress", type: "started"}, issues: []},
    {id: "p2", repo: "o/r2", name: "Two", icon: "", status: {name: "In Progress", type: "started"}, issues: []},
    {id: "p3", repo: "o/r3", name: "Three", icon: "", status: {name: "In Progress", type: "started"}, issues: []},
  ];
  ctx.updateProjects(projects, true);

  // KIAN-1217: an error moves p2 to the front, then a manual reorder within the visible group sticks.
  vm.runInContext('workByRepo = {"o/r1": "working", "o/r2": "stopped"}; repoWorkDetail = {"o/r2": {worker: false, coordinator: false, stopped: true, waiting: false}}; syncProjectChipOrder(); renderProjectIndicators();', ctx);
  const orderAfterTrigger = doc.getElementById("repos").querySelectorAll('button[role="tab"]').map((t) => t.dataset.project);
  // Manual reorder: move errored p2 to right of working p1.
  vm.runInContext('saveProjectOrder(["p1", "p2", "p3"]); renderProjectChips(); syncProjectTabSelection(); renderProjectIndicators(); syncProjectChipOrder();', ctx);
  const orderAfterManual = doc.getElementById("repos").querySelectorAll('button[role="tab"]').map((t) => t.dataset.project);

  // Viewed events stay acknowledged until a new attention event arrives.
  ctx.selectProject("p1");
  vm.runInContext('workByRepo = {"o/r1": "waiting", "o/r2": "stopped", "o/r3": "working"}; repoWorkDetail = {"o/r1": {waiting: true}, "o/r2": {stopped: true}, "o/r3": {worker: true, coordinator: true}}; renderProjectIndicators();', ctx);
  const tab1 = doc.getElementById("repos").querySelectorAll('button[role="tab"]').find((t) => t.dataset.project === "p1");
  const tab2 = doc.getElementById("repos").querySelectorAll('button[role="tab"]').find((t) => t.dataset.project === "p2");
  const tab3 = doc.getElementById("repos").querySelectorAll('button[role="tab"]').find((t) => t.dataset.project === "p3");
  const beforeAck = {
    p1Status: tab1.querySelector(".project-status").dataset.status,
    p1Attention: tab1.dataset.attention ?? null,
    p2Attention: tab2.dataset.attention ?? null,
    p3WorkKind: tab3.querySelector(".project-status").dataset.workKind,
  };
  ctx.selectProject("p2");
  const afterAckP2 = {
    p2Status: tab2.querySelector(".project-status").dataset.status,
    p2Attention: tab2.dataset.attention ?? null,
  };

  // KIAN-1207: next/prev project follows current visible chip bar order
  const visibleOrder = doc.getElementById("repos").querySelectorAll('button[role="tab"]').map((t) => t.dataset.project);
  const startIdx = visibleOrder.indexOf("p2");
  const expectedNext = visibleOrder[(startIdx + 1) % visibleOrder.length];
  ctx.runShortcutAction("next-project");
  const afterNext = vm.runInContext("selected", ctx);
  ctx.runShortcutAction("prev-project");
  const afterPrev = vm.runInContext("selected", ctx);
  ctx.selectProject("p1");
  const currentTab2 = doc.getElementById("repos").querySelectorAll('button[role="tab"]').find((t) => t.dataset.project === "p2");
  const stillAcknowledged = currentTab2.dataset.attention ?? null;
  vm.runInContext('repoAttention = {"o/r2": ["turn:22"]}; renderProjectIndicators();', ctx);
  const newEvent = currentTab2.dataset.attention ?? null;

  // KIAN-1216: Appearance timestamps + theme
  doc.getElementById("config-appearance-timestamps").checked = true;
  doc.getElementById("config-appearance-timestamps").listeners.change[0]();
  doc.getElementById("config-appearance-theme").value = "light";
  doc.getElementById("config-appearance-theme").listeners.change[0]();
  doc.getElementById("config-appearance-syntax-theme").value = "nord";
  doc.getElementById("config-appearance-syntax-theme").listeners.change[0]();
  await new Promise((r) => setTimeout(r, 15));
  ctx.insertMessage({id: 10, role: "user", text: "Hello", createdAt: 1700000000});
  const msgHasTime = Boolean(doc.getElementById("messages").querySelector(".message-timestamp"));

  console.log(JSON.stringify({
    shortcutIds, orderAfterTrigger, orderAfterManual, beforeAck, afterAckP2,
    expectedNext, afterNext, afterPrev, stillAcknowledged, newEvent, themeAttr: docEl.dataset.theme,
    syntaxThemeAttr: docEl.dataset.syntaxTheme,
    showTsAttr: doc.getElementById("chat-log").dataset.showTimestamps,
    msgHasTime, configPosts,
  }));
})();
"""
        run = subprocess.run(
            ["node", "-e", probe, str(web / "panes.js"), str(web / "app.js")],
            text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        res = json.loads(run.stdout)
        self.assertNotIn("new-session", res["shortcutIds"])
        self.assertIn("prev-project", res["shortcutIds"])
        self.assertIn("next-project", res["shortcutIds"])
        self.assertEqual(res["orderAfterTrigger"], ["", "p2", "p1", "p3"])
        self.assertEqual(res["orderAfterManual"], ["", "p1", "p2", "p3"])
        self.assertEqual(res["beforeAck"], {
            "p1Status": "waiting", "p1Attention": None,
            "p2Attention": "error",
            "p3WorkKind": "both",
        })
        self.assertEqual(res["afterAckP2"], {"p2Status": "stopped", "p2Attention": None})
        self.assertIsNone(res["stillAcknowledged"])
        self.assertEqual(res["newEvent"], "error")
        self.assertEqual(res["afterNext"], res["expectedNext"])
        self.assertEqual(res["afterPrev"], "p2")
        self.assertEqual(res["themeAttr"], "light")
        self.assertEqual(res["syntaxThemeAttr"], "nord")
        self.assertEqual(res["showTsAttr"], "true")
        self.assertTrue(res["msgHasTime"])
        self.assertEqual(res["configPosts"][0], {"action": "set_appearance", "showTimestamps": True})
        self.assertEqual(res["configPosts"][1], {"action": "set_appearance", "theme": "light"})
        self.assertEqual(res["configPosts"][2], {"action": "set_appearance", "syntaxTheme": "nord"})

    def test_motion_scaffolding_and_shared_default_button_css(self):
        web = Path(__file__).resolve().parents[1] / "symphony/web"
        css = (web / "style.css").read_text(encoding="utf-8")
        app = (web / "app.js").read_text(encoding="utf-8")
        issue = (web / "issue.js").read_text(encoding="utf-8")
        self.assertIn("function springAnimate(", app)
        self.assertIn("function openModal(", app)
        self.assertIn("function closeModal(", app)
        self.assertIn("function bindBouncyDetails(", app)
        self.assertIn("function beginProjectPointerDrag(", app)
        self.assertNotIn("tab.draggable = true", app)
        self.assertIn("bindAnimatedDialog(issueDialog", issue)
        self.assertIn('#turn-timing[data-working="true"]', css)
        self.assertIn(':root[data-theme="dark"] #turn-timing[data-animation="rainbow"]', css)
        self.assertIn(':root:not([data-theme="light"]) #turn-timing[data-animation="rainbow"]', css)
        self.assertIn("background: var(--surface-raised);", css)
        self.assertIn("border: 1px solid var(--line);", css)
        self.assertIn("transform: scale(0.98);", css)
        self.assertIn("border-radius: var(--radius-sm);", css)
        self.assertNotIn("color-mix(in srgb, var(--line) 25%, transparent)", css)


if __name__ == "__main__":
    unittest.main()
