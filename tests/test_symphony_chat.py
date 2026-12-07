"""Exercise Symphony chat rendering and scheduling in managed Chromium."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit

from symphony.issue_details import markdown

try:
    from playwright.sync_api import sync_playwright
except Exception:  # pragma: no cover - Playwright is optional outside the image.
    sync_playwright = None


ROOT = Path(__file__).resolve().parents[1] / "symphony/web"


def browser_available():
    if sync_playwright is None:
        return False
    managed = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if managed and list(Path(managed).glob("chromium-*")):
        return True
    return bool(shutil.which("chromium") or shutil.which("chromium-browser")
                or shutil.which("google-chrome") or shutil.which("chrome"))


@unittest.skipUnless(browser_available(), "A local Playwright Chromium is required.")
class ChatBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = None
        try:
            cls.playwright = sync_playwright().start()
            cls.browser = cls.playwright.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
                timeout=10000,
            )
        except Exception as error:  # pragma: no cover - environment-dependent skip.
            if cls.playwright is not None:
                cls.playwright.stop()
            raise unittest.SkipTest(f"Chromium could not start: {error}") from error

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 1200, "height": 800})
        self.load_app(self.page)

    def load_app(self, page):
        html = (ROOT / "index.html").read_text()
        html = re.sub(r'<script src="[^"]+" defer></script>\s*', "", html)
        html = html.replace('<link rel="stylesheet" href="/style.css">', "")
        page.set_content(html, wait_until="domcontentloaded")
        page.add_style_tag(path=str(ROOT / "style.css"))
        page.add_script_tag(path=str(ROOT / "panes.js"))
        page.add_script_tag(path=str(ROOT / "app.js"))
        page.add_script_tag(path=str(ROOT / "issue.js"))

    def issue(self, identifier, state="Backlog", project="project-a", **extra):
        state_type = {"Backlog": "backlog", "Todo": "unstarted",
                      "In Progress": "started", "Done": "completed"}[state]
        data = {
            "identifier": identifier, "title": "Title for " + identifier,
            "url": "https://linear.app/issue/" + identifier, "description": "",
            "priority": 2, "priorityLabel": "High", "estimate": 2, "dueDate": None,
            "createdAt": "2026-11-01T00:00:00Z", "updatedAt": "2026-11-01T00:00:00Z",
            "completedAt": None, "labels": [], "plan": None, "planHtml": "",
            "state": {"name": state, "type": state_type, "color": "#888888"},
            "project": "Project A", "projectId": project,
        }
        data.update(extra)
        return data

    def render_cards(self, projects, tasks=()):
        self.page.evaluate("""({projects, taskRows}) => {
          tasks = taskRows;
          expandedPlans.clear();
          selected = projects[0][0];
          issueCache = new Map(projects);
          issueCache.set("", projects.flatMap(([, rows]) => rows));
          renderPanes();
        }""", {"projects": projects, "taskRows": list(tasks)})

    def test_repo_env_editor_masks_saves_and_restores_after_reload(self):
        page = self.page
        page.set_default_timeout(5000)
        entries = [{"name": "BEFORE", "value": "first line\nsecond line"}]
        writes = []
        project = {"id": "project-a", "name": "Project A", "repo": "owner/project", "issues": []}

        def respond(route):
            url = urlsplit(route.request.url)
            if url.path == "/api/repo-env":
                if route.request.method == "POST":
                    writes.append(route.request.post_data_json)
                    entries[:] = writes[-1]["entries"]
                else:
                    self.assertEqual(parse_qs(url.query), {"repo": ["owner/project"]})
                return route.fulfill(json={"repo": "owner/project", "entries": entries})
            if url.path == "/api/state":
                query = parse_qs(url.query)
                repo = "owner/project" if query.get("project") == ["project-a"] else ""
                return route.fulfill(json={
                    "repo": repo, "projects": [project], "issueRevision": "fixture",
                    "messages": [], "stream": "", "tasks": [], "signedIn": True,
                })
            if url.path in {"/", "/app.js", "/issue.js", "/panes.js", "/style.css"}:
                return route.fulfill(path=ROOT / (url.path.lstrip("/") or "index.html"))
            route.fulfill(status=404)

        page.route("http://symphony.test/**", respond)
        page.goto("http://symphony.test/", timeout=10000)
        button = page.get_by_role("button", name=".env", exact=True)
        self.assertTrue(button.is_hidden())
        page.get_by_role("button", name="Show sleeping projects").click()
        page.get_by_role("tab", name="Project A").click()
        button.click()
        dialog = page.get_by_role("dialog", name="owner/project .env")
        key = dialog.get_by_label("Variable name")
        self.assertEqual(key.input_value(), "BEFORE")
        self.assertEqual(dialog.get_by_label("Value").get_attribute("type"), "password")
        dialog.get_by_role("button", name="Show value").click()
        self.assertEqual(dialog.get_by_label("Value").input_value(), "first line\nsecond line")
        dialog.get_by_role("button", name="Remove variable").click()
        dialog.get_by_role("button", name="Add variable").click()
        key.fill("bad-name")
        dialog.get_by_role("button", name="Save", exact=True).click()
        self.assertEqual(key.get_attribute("aria-invalid"), "true")
        self.assertFalse(writes)
        key.fill("TOKEN")
        dialog.get_by_label("Value").fill("updated-token-fixture")
        dialog.get_by_role("button", name="Save", exact=True).click()
        dialog.wait_for(state="hidden")
        self.assertEqual(writes, [{"repo": "owner/project", "entries": entries}])
        self.assertEqual(page.evaluate("document.activeElement.id"), "repo-env-open")
        page.reload(timeout=10000)
        button.click()
        self.assertEqual(key.input_value(), "TOKEN")
        self.assertEqual(dialog.get_by_label("Value").get_attribute("type"), "password")
        dialog.get_by_role("button", name="Show value").click()
        self.assertEqual(dialog.get_by_label("Value").input_value(), "updated-token-fixture")
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden")
        page.get_by_role("tab", name="All repositories").click()
        button.wait_for(state="hidden")

    def test_kubectl_approval_card_submits_decisions_and_renders_outcome(self):
        self.page.set_default_timeout(5000)
        self.page.evaluate("""() => {
          selectedRepo = "owner/project";
          window.approvalRequests = [];
          const cards = [{
            id: "request-one", status: "pending", command: "kubectl apply -n demo -f -",
            reason: "Install the demo", manifest: "kind: ConfigMap\\nmetadata:\\n  name: demo",
          }];
          window.nextKubectlCard = () => {
            cards.push({id: "request-two", status: "pending", command: "kubectl get pods"});
            renderKubectlApprovals(cards);
          };
          window.fetch = async (path, options) => {
            if (path === "/api/kubectl-approval") {
              const body = JSON.parse(options.body);
              window.approvalRequests.push(body);
              const card = cards.find((card) => card.id === body.id);
              if (body.decision === "approve") {
                Object.assign(card, {status: "completed", exitCode: 0, stdout: "configmap/demo created"});
              } else {
                card.status = "rejected";
              }
              return {ok: true, json: async () => ({id: card.id, status: card.status})};
            }
            if (path.startsWith("/api/state")) {
              return {ok: true, json: async () => ({
                repo: selectedRepo, kubectlApprovals: cards, messages: [], stream: "",
                tasks: [], signedIn: true,
              })};
            }
            throw new Error("Unexpected request " + path);
          };
          renderKubectlApprovals(cards);
        }""")
        card = self.page.locator(".kubectl-card").first
        self.assertEqual(card.locator(".kubectl-command").text_content(), "kubectl apply -n demo -f -")
        self.assertTrue(card.get_by_text("Install the demo").is_visible())
        self.assertTrue(card.get_by_text("kind: ConfigMap", exact=False).is_hidden())
        card.get_by_text("Manifest", exact=True).click()
        self.assertTrue(card.get_by_text("kind: ConfigMap", exact=False).is_visible())
        card.get_by_role("button", name="Approve", exact=True).click()
        card.get_by_text("Exit code 0").wait_for()
        self.assertTrue(card.get_by_text("configmap/demo created").is_visible())
        self.assertTrue(card.get_by_role("button", name="Approve", exact=True).is_hidden())
        self.page.evaluate("window.nextKubectlCard()")
        read_card = self.page.locator(".kubectl-card").last
        read_card.get_by_role("button", name="Reject", exact=True).click()
        read_card.get_by_text("Rejected", exact=True).wait_for()
        self.assertEqual(self.page.evaluate("window.approvalRequests"), [
            {"id": "request-one", "decision": "approve"}, {"id": "request-two", "decision": "reject"},
        ])

    def test_preview_button_opens_issue_at_walkthrough_and_preserves_video_on_refresh(self):
        self.page.set_default_timeout(5000)
        issue = self.issue("KIAN-1226", "In Progress")
        task = {"issue": issue["identifier"], "phase": "preview", "preview_revision": "reviewed"}
        self.render_cards([["project-a", [issue]]], [task])
        self.page.evaluate("""({issue, task}) => {
          const preview = {issue: task.issue, revision: task.preview_revision};
          const detail = {...issue, project: null, team: {name: "Kian"}};
          for (const field of ["children", "relations", "inverseRelations", "releases", "subscribers",
            "previousIdentifiers", "attachments", "documents", "comments", "history", "reactions"]) detail[field] = [];
          const execution = {
            generatedAt: new Date().toISOString(), preview,
            stages: {coverage: "unavailable", stages: [], transitions: []},
            execution: {coverage: "unavailable", breakdown: {}, events: [], worker: {attempts: []},
              ci: {coverage: "unavailable", runs: []},
              diagnostics: {checks: {}, workerLog: {}, verification: {}}},
          };
          window.previewRequests = [];
          window.fetch = async (path, options) => {
            if (path.startsWith("/api/issue?")) return {ok: true, json: async () => detail};
            if (path.startsWith("/api/execution?")) return {ok: true, json: async () => execution};
            if (path === "/api/preview") {
              window.previewRequests.push(JSON.parse(options.body));
              execution.preview = null;
              return {ok: true, json: async () => ({phase: "preview_queued"})};
            }
            throw new Error("Unexpected request " + path);
          };
          insertMessage({id: 314, role: "worker", text: "Preview ready", meta: {kind: "preview", ...preview}});
          syncChatPreviews();
        }""", {"issue": issue, "task": task})
        self.assertTrue(self.page.locator("#messages video[controls]").is_visible())
        self.page.get_by_role("button", name="Open preview").click()
        section = self.page.get_by_role("region", name="Preview walkthrough")
        section.wait_for()
        self.assertTrue(section.evaluate("node => document.activeElement === node"))
        self.assertEqual(self.page.get_by_role("tab", name="Execution").get_attribute("aria-selected"), "true")
        video = section.locator("video")
        self.assertTrue(video.evaluate("node => node.controls && node.muted && node.playsInline"))
        feedback = section.get_by_role("textbox", name="Preview feedback")
        feedback.fill("Wider menu, please")
        self.page.evaluate("""async () => {
          window.beforeRefresh = document.querySelector(".execution-preview video");
          await loadExecutionPanel("KIAN-1226");
        }""")
        self.assertTrue(video.evaluate("node => node === window.beforeRefresh"))
        self.assertEqual(feedback.input_value(), "Wider menu, please")
        section.get_by_role("button", name="Request changes").click()
        section.wait_for(state="hidden")
        self.assertEqual(self.page.evaluate("window.previewRequests"), [{
            "issue": "KIAN-1226", "revision": "reviewed", "action": "feedback", "feedback": "Wider menu, please",
        }])
        self.page.locator("#issue-close").click()
        self.page.wait_for_function("!document.getElementById('issue-dialog').open")
        self.assertTrue(self.page.locator("#issue-walkthrough-KIAN-1226")
                        .evaluate("node => document.activeElement === node"))
        self.page.locator("#issue-open-KIAN-1226").click()
        self.page.get_by_role("tab", name="Issue").wait_for()
        self.assertEqual(self.page.get_by_role("tab", name="Issue").get_attribute("aria-selected"), "true")

    def test_chat_preview_card_confirms_discard_and_omits_adhoc_region(self):
        self.page.set_default_timeout(5000)
        self.page.evaluate("""() => {
          selectedRepo = "owner/project";
          insertMessage({id: 12, role: "worker", text: "Preview ready", meta: {
            kind: "preview", issue: "KIAN-1227", revision: "reviewed",
          }});
          tasks = [
            {issue: "KIAN-1227", title: "Widen the menu", repo: selectedRepo, phase: "preview",
              preview: 1, preview_revision: "reviewed"},
          ];
          window.previewRequests = [];
          window.fetch = async (path, options) => {
            if (path !== "/api/preview") throw new Error("Unexpected request " + path);
            const body = JSON.parse(options.body);
            window.previewRequests.push(body);
            tasks = tasks.filter((task) => task.issue !== body.issue);
            syncChatPreviews();
            return {ok: true, json: async () => ({phase: "preview_cleanup"})};
          };
          syncChatPreviews();
        }""")
        self.assertEqual(self.page.locator("#adhoc-previews").count(), 0)
        walkthrough = self.page.locator(".message-preview")
        self.assertTrue(walkthrough.locator("video").is_visible())

        discard = walkthrough.get_by_role("button", name="Discard", exact=True)
        self.assertIn("button-danger", discard.get_attribute("class"))
        prompts = []
        self.page.once("dialog", lambda dialog: (prompts.append(dialog.message), dialog.dismiss()))
        discard.click()
        self.assertEqual(self.page.evaluate("window.previewRequests"), [])
        self.assertEqual(prompts, ["Discard the preview for KIAN-1227? This deletes its recording and preview branch."])
        self.page.once("dialog", lambda dialog: dialog.accept())
        discard.click()
        walkthrough.locator("video").wait_for(state="hidden")
        self.assertEqual(self.page.evaluate("window.previewRequests"), [
            {"issue": "KIAN-1227", "revision": "reviewed", "action": "discard"},
        ])

    def hold_chat_requests(self):
        self.page.evaluate("""() => {
          window.__requests = [];
          window.__pending = [];
          window.__opened = [];
          window.openIssue = (identifier) => window.__opened.push(identifier);
          window.fetch = (path, options) => {
            const body = JSON.parse(options.body);
            const request = {path, body};
            window.__requests.push(request);
            return new Promise((resolve) => {
              window.__pending.push({...request, resolve});
            });
          };
          window.__respond = (index, id, text, images = []) => {
            const item = window.__pending.splice(index, 1)[0];
            item.resolve({ok: true, json: async () => ({message: {
              id, role: "user", text: text ?? item.body.text,
              images,
            }})});
          };
          window.__reject = (index, message) => {
            const item = window.__pending.splice(index, 1)[0];
            item.resolve({ok: false, json: async () => ({error: message})});
          };
        }""")

    @staticmethod
    def stub_config_fetch(page, agents=None, error="", config=None):
        cfg = config or {
            "opencodeGo": {"configured": False, "malformed": False, "busy": False},
            "antigravity": {"signedIn": True, "account": {"type": "antigravity"}, "login": None, "busy": False},
        }
        page.evaluate("""({agents, html, error, cfg}) => {
          window.fetch = async (path, options) => {
            if (path === "/api/agents") {
              return error
                ? {ok: false, json: async () => ({error})}
                : {ok: true, json: async () => ({content: agents, html})};
            }
            if (path === "/api/config") {
              if ((options?.method || "GET") === "POST") {
                return {ok: true, json: async () => cfg};
              }
              return {ok: true, json: async () => cfg};
            }
            return {ok: true, json: async () => ({
              messages: [], busy: false, canInterrupt: false, stream: "", streamHtml: "",
              tasks: [], signedIn: true, login: null, paused: "", view: "",
              coordinator: {}, issueError: "", updateAvailable: false, draining: false,
            })};
          };
        }""", {"agents": agents, "html": markdown(agents or "") if agents else "", "error": error, "cfg": cfg})

    def tearDown(self):
        self.page.close()

    def test_live_stream_preserves_nodes_and_completes_once(self):
        result = self.page.evaluate("""() => {
          updateStream("Hello", "<p>Hello</p>");
          const first = document.querySelector("#stream p");
          const text = first.firstChild;
          updateStream("Hello world", "<p>Hello world</p>");
          const preserved = document.querySelector("#stream p") === first
            && first.firstChild === text;
          updateStream("Hello world\\n\\n- one\\n- two",
            "<p>Hello world</p>\\n<ul>\\n<li>one</li>\\n<li>two</li>\\n</ul>");
          const listPreserved = document.querySelector("#stream p") === first;
          updateStream("Hello world\\n\\n- one\\n- two\\n\\n| A | B |\\n| - | - |\\n| 1 | 2 |",
            "<p>Hello world</p>\\n<ul>\\n<li>one</li>\\n<li>two</li>\\n</ul>\\n"
            + "<table>\\n<thead>\\n<tr>\\n<th>A</th>\\n<th>B</th>\\n</tr>\\n</thead>\\n"
            + "<tbody>\\n<tr>\\n<td>1</td>\\n<td>2</td>\\n</tr>\\n</tbody>\\n</table>");
          updateStream("Hello world\\n\\n- one\\n- two\\n\\n| A | B |\\n| - | - |\\n| 1 | 2 |\\n| 3 | 4 |",
            "<p>Hello world</p>\\n<ul>\\n<li>one</li>\\n<li>two</li>\\n</ul>\\n"
            + "<table>\\n<thead>\\n<tr>\\n<th>A</th>\\n<th>B</th>\\n</tr>\\n</thead>\\n"
            + "<tbody>\\n<tr>\\n<td>1</td>\\n<td>2</td>\\n</tr>\\n<tr>\\n<td>3</td>\\n<td>4</td>\\n</tr>\\n"
            + "</tbody>\\n</table>");
          const tableRows = document.querySelectorAll("#stream tbody tr").length;
          const tablePreserved = document.querySelector("#stream p") === first;
          updateStream("```text\\n" + "line\\n".repeat(8) + "```",
            "<pre><code class=\\"language-text\\">" + "line\\n".repeat(8) + "</code></pre>");
          const style = document.createElement("style");
          style.textContent = "#stream pre { max-height: 40px; overflow: auto; }";
          document.head.append(style);
          const pre = document.querySelector("#stream pre");
          pre.scrollTop = 12;
          updateStream("```text\\n" + "line\\n".repeat(9) + "```",
            "<pre><code class=\\"language-text\\">" + "line\\n".repeat(9) + "</code></pre>");
          return {
            preserved, listPreserved, tableRows, tablePreserved,
            prePreserved: document.querySelector("#stream pre") === pre,
            code: document.querySelector("#stream pre code").textContent,
            codeScroll: pre.scrollTop,
          };
        }""")
        self.assertEqual(result, {
            "preserved": True, "listPreserved": True,
            "tableRows": 2, "tablePreserved": True,
            "prePreserved": True,
            "code": "line\n" * 9,
            "codeScroll": 12,
        })

        final = self.page.evaluate("""() => {
          const text = "First paragraph.\\n\\nSecond paragraph with `code`.";
          const html = "<p>First paragraph.</p>\\n<p>Second paragraph with <code>code</code>.</p>";
          queueStream(text, html);
          flushChat();
          const live = document.querySelector("#stream");
          const before = live.textContent;
          queueMessage({id: 1, role: "assistant", text, html});
          queueStream("", "");
          flushChat();
          return {
            before,
            after: document.querySelector("#stream").textContent,
            responses: document.querySelectorAll("#messages .message.assistant").length,
            message: document.querySelector("#messages .message.assistant .message-text").textContent,
          };
        }""")
        self.assertEqual(final["after"], "")
        self.assertEqual(final["responses"], 1)
        self.assertEqual(final["message"], "First paragraph.\nSecond paragraph with code.")
        self.assertIn("Second paragraph", final["before"])

        interrupted = self.page.evaluate("""() => {
          queueStream("stale partial", "<p>stale partial</p>");
          flushChat();
          queueStream("", "");
          flushChat();
          return {
            text: document.querySelector("#stream").textContent,
            pending: pendingStream,
            frame: chatFrame,
          };
        }""")
        self.assertEqual(interrupted, {"text": "", "pending": None, "frame": None})

    def test_acknowledgements_reconcile_by_id_without_moving_the_cursor(self):
        result = self.page.evaluate("""() => {
          lastMessage = 0;
          queueMessage({id: 5, role: "user", text: "acknowledged"});
          flushChat();
          const afterAck = {cursor: lastMessage, ids: [...document.querySelectorAll("#messages .message")]
            .map((node) => node.dataset.messageId)};
          queueMessage({id: 2, role: "system", text: "earlier"});
          queueMessage({id: 3, role: "worker", text: "same"});
          queueMessage({id: 4, role: "worker", text: "same"});
          queueMessage({id: 5, role: "user", text: "acknowledged"});
          queueMessage({id: 3, role: "worker", text: "same"});
          flushChat();
          const nodes = [...document.querySelectorAll("#messages .message")];
          return {
            afterAck,
            ids: nodes.map((node) => node.dataset.messageId),
            texts: nodes.map((node) => node.querySelector(".message-text").textContent),
          };
        }""")
        self.assertEqual(result["afterAck"]["cursor"], 0)
        self.assertEqual(result["afterAck"]["ids"], ["5"])
        self.assertEqual(result["ids"], ["2", "3", "4", "5"])
        self.assertEqual(result["texts"], ["earlier", "same", "same", "acknowledged"])

        duplicate = self.page.evaluate("""() => {
          queueMessage({id: 7, role: "user", text: "poll first"});
          flushChat();
          queueMessage({id: 7, role: "user", text: "poll first"});
          flushChat();
          return document.querySelectorAll("#messages .message").length;
        }""")
        self.assertEqual(duplicate, 5)

    def test_scrolling_up_stops_following_stream_and_acceptance(self):
        result = self.page.evaluate("""() => {
          for (let id = 1; id <= 40; id += 1) {
            queueMessage({id, role: "user", text: "message " + id + "\\nline\\nline\\nline"});
          }
          flushChat();
          chatLog.scrollTop = chatLog.scrollHeight;
          chatLog.dispatchEvent(new Event("scroll"));
          const atBottom = following;
          queueMessage({id: 41, role: "user", text: "next"});
          flushChat();
          const followed = chatLog.scrollHeight - chatLog.scrollTop - chatLog.clientHeight < 2;
          chatLog.scrollTop = 0;
          chatLog.dispatchEvent(new Event("scroll"));
          const stopped = following;
          queueStream("new reply", "<p>new reply</p>");
          flushChat();
          queueMessage({id: 42, role: "user", text: "another"});
          flushChat();
          const held = chatLog.scrollTop;
          keepBottom();
          return {atBottom, followed, stopped, held, afterKeep: chatLog.scrollTop};
        }""")
        self.assertTrue(result["atBottom"])
        self.assertTrue(result["followed"])
        self.assertFalse(result["stopped"])
        self.assertEqual(result["held"], 0)
        self.assertEqual(result["afterKeep"], 0)

    def test_sending_and_error_live_regions_stay_outside_busy_ancestors(self):
        session = self.page.context.new_cdp_session(self.page)
        try:
            tree = session.send("Accessibility.getFullAXTree")
        finally:
            session.detach()
        roles = {node.get("role", {}).get("value") for node in tree["nodes"]}
        self.assertIn("status", roles)
        self.assertIn("alert", roles)
        result = self.page.evaluate("""async () => {
          const status = document.getElementById("send-status");
          const error = document.getElementById("request-error");
          const composer = document.getElementById("composer");
          const visible = (node) => node.isConnected && node.checkVisibility()
            && getComputedStyle(node).display !== "none"
            && getComputedStyle(node).visibility !== "hidden"
            && !node.closest('[aria-busy="true"]');
          const initial = {
            status: status.textContent,
            error: error.textContent,
            statusRole: status.getAttribute("role"),
            errorRole: error.getAttribute("role"),
            statusVisible: visible(status),
            errorVisible: visible(error),
            composerBusy: composer.getAttribute("aria-busy"),
          };
          const originalFetch = window.fetch;
          let release = null;
          let requests = 0;
          window.fetch = () => {
            requests += 1;
            return new Promise((resolve) => { release = resolve; });
          };
          const message = document.getElementById("message");
          try {
            message.value = "Accessible send";
            composer.requestSubmit();
            await new Promise((resolve) => setTimeout(resolve, 0));
            const pending = {
              status: status.textContent,
              statusVisible: visible(status),
              error: error.textContent,
              errorVisible: visible(error),
              busyAncestor: Boolean(status.closest('[aria-busy="true"]')),
              requests,
            };
            composer.requestSubmit();
            await new Promise((resolve) => setTimeout(resolve, 0));
            pending.requestsAfterDuplicate = requests;
            release({ok: true, json: async () => ({message: {
              id: 1, role: "user", text: "Accessible send", images: [],
            }})});
            await new Promise((resolve) => setTimeout(resolve, 50));
            const accepted = {
              status: status.textContent,
              statusVisible: visible(status),
              error: error.textContent,
              errorVisible: visible(error),
              message: document.querySelector("#messages .message.user .message-text").textContent,
              busyAncestor: Boolean(status.closest('[aria-busy="true"]')),
            };
            window.fetch = async () => ({
              ok: false, json: async () => ({error: "Fixture rejected the message."}),
            });
            message.value = "Failed send";
            composer.requestSubmit();
            await new Promise((resolve) => setTimeout(resolve, 50));
            const failed = {
              status: status.textContent,
              statusVisible: visible(status),
              error: error.textContent,
              errorVisible: visible(error),
              draft: message.value,
              busyAncestor: Boolean(error.closest('[aria-busy="true"]')),
            };
            return {initial, pending, accepted, failed};
          } finally {
            window.fetch = originalFetch;
          }
        }""")
        self.assertEqual(result["initial"], {
            "status": "", "error": "", "statusRole": "status", "errorRole": "alert",
            "statusVisible": True, "errorVisible": True, "composerBusy": None,
        })
        self.assertEqual({key: value for key, value in result["pending"].items()
                          if key != "requestsAfterDuplicate"}, {
            "status": "Sending…", "statusVisible": True, "error": "",
            "errorVisible": True, "busyAncestor": False, "requests": 1,
        })
        self.assertEqual(result["pending"]["requestsAfterDuplicate"], 1)
        self.assertEqual(result["accepted"], {
            "status": "", "statusVisible": True, "error": "", "errorVisible": True,
            "message": "Accessible send", "busyAncestor": False,
        })
        self.assertEqual(result["failed"], {
            "status": "", "statusVisible": True,
            "error": "Fixture rejected the message.", "errorVisible": True,
            "draft": "Failed send", "busyAncestor": False,
        })

    def test_selection_survives_in_place_stream_updates(self):
        result = self.page.evaluate("""() => {
          updateStream("Hello", "<p>Hello</p>");
          const liveText = document.querySelector("#stream p").firstChild;
          const selection = window.getSelection();
          const range = document.createRange();
          range.setStart(liveText, 0);
          range.setEnd(liveText, 4);
          selection.removeAllRanges();
          selection.addRange(range);
          queueMessage({id: 1, role: "assistant", text: "Alpha beta",
            html: "<p>Alpha beta</p>"});
          flushChat();
          const messageText = document.querySelector("#messages .message-text p").firstChild;
          updateStream("Hello world", "<p>Hello world</p>");
          return {
            selected: selection.toString(),
            liveNode: document.querySelector("#stream p").firstChild === liveText,
            messageText: messageText.nodeValue,
          };
        }""")
        self.assertEqual(result, {
            "selected": "Hell", "liveNode": True, "messageText": "Alpha beta",
        })

    def test_poll_cursor_never_skips_history_ahead_of_an_acknowledgement(self):
        result = self.page.evaluate("""async () => {
          const originalFetch = window.fetch;
          const originalTimeout = window.setTimeout;
          const scheduled = [];
          let response = null;
          window.fetch = () => Promise.resolve({ok: true, json: async () => response});
          window.setTimeout = (callback, delay) => {
            scheduled.push(delay);
            return scheduled.length;
          };
          const state = (messages) => ({
            messages, busy: false, canInterrupt: false, stream: "", streamHtml: "",
            tasks: [], coordinator: {models: {}, efforts: []}, projects: null, issueError: "",
            updateAvailable: false, draining: false, paused: "", view: "", signedIn: true,
            login: null,
          });
          try {
            lastMessage = 0;
            issueRevision = "";
            pollStarted = true;
            polling = false;
            pollAgain = false;
            pollTimer = 0;
            queueMessage({id: 5, role: "user", text: "acknowledged"});
            flushChat();
            const ackCursor = lastMessage;
            response = state([
              {id: 2, role: "system", text: "earlier"},
              {id: 3, role: "worker", text: "same"},
              {id: 4, role: "worker", text: "same"},
              {id: 5, role: "user", text: "acknowledged"},
            ]);
            await poll();
            flushChat();
            const afterHistory = {
              cursor: lastMessage,
              ids: [...document.querySelectorAll("#messages .message")]
                .map((node) => node.dataset.messageId),
            };
            response = state([{id: 6, role: "user", text: "poll first"}]);
            await poll();
            flushChat();
            queueMessage({id: 6, role: "user", text: "poll first"});
            flushChat();
            const afterDuplicateAck = {
              cursor: lastMessage,
              count: document.querySelectorAll("#messages .message").length,
            };
            return {ackCursor, afterHistory, afterDuplicateAck, scheduled};
          } finally {
            window.fetch = originalFetch;
            window.setTimeout = originalTimeout;
          }
        }""")
        self.assertEqual(result["ackCursor"], 0)
        self.assertEqual(result["afterHistory"], {
            "cursor": 5, "ids": ["2", "3", "4", "5"],
        })
        self.assertEqual(result["afterDuplicateAck"], {"cursor": 6, "count": 5})
        self.assertTrue(result["scheduled"])

    def test_poll_scheduler_keeps_one_request_and_one_successor(self):
        result = self.page.evaluate("""async () => {
          const originalFetch = window.fetch;
          const originalTimeout = window.setTimeout;
          const requests = [];
          const scheduled = [];
          let resolveRequest;
          window.fetch = (path) => {
            requests.push(path);
            return new Promise((resolve) => { resolveRequest = resolve; });
          };
          window.setTimeout = (callback, delay) => {
            scheduled.push(delay);
            return scheduled.length;
          };
          lastMessage = 0;
          issueRevision = "";
          pollStarted = false;
          polling = false;
          pollAgain = false;
          pollTimer = 0;
          const state = {
            messages: [], busy: true, canInterrupt: false, stream: "", streamHtml: "",
            tasks: [], coordinator: {models: {}, efforts: []}, projects: null, issueError: "",
            updateAvailable: false, draining: false, paused: "", view: "", signedIn: true,
            login: null,
          };
          try {
            const first = poll();
            const started = {requests: requests.length, polling};
            const second = poll();
            wakePoll();
            wakePoll();
            const whilePending = {requests: requests.length, pollAgain};
            resolveRequest({ok: true, json: async () => state});
            await first;
            await second;
            return {
              started, whilePending, scheduled,
              polling, pollAgain,
              paths: requests,
            };
          } finally {
            window.fetch = originalFetch;
            window.setTimeout = originalTimeout;
          }
        }""")
        self.assertEqual(result["started"], {"requests": 1, "polling": True})
        self.assertEqual(result["whilePending"], {"requests": 1, "pollAgain": True})
        self.assertEqual(result["scheduled"], [0])
        self.assertFalse(result["polling"])
        self.assertFalse(result["pollAgain"])
        self.assertTrue(all(path.startswith("/api/state?") for path in result["paths"]))

    def test_long_stream_appends_without_rebuilding_earlier_blocks(self):
        result = self.page.evaluate("""() => {
          const paragraphs = Array.from({length: 150}, (_, index) =>
            "Paragraph " + index + " with enough text to wrap in the chat column.");
          const text = paragraphs.join("\\n\\n");
          const html = paragraphs.map((paragraph) => "<p>" + paragraph + "</p>").join("\\n");
          updateStream(text, html);
          const first = document.querySelector("#stream p");
          const last = document.querySelector("#stream p:last-child");
          const before = document.querySelectorAll("#stream p").length;
          const grown = text + "\\n\\nParagraph 150 is new.";
          updateStream(grown, html + "\\n<p>Paragraph 150 is new.</p>");
          return {
            before,
            after: document.querySelectorAll("#stream p").length,
            first: document.querySelector("#stream p") === first,
            last: document.querySelector("#stream p:nth-child(150)") === last,
            tail: document.querySelector("#stream p:last-child").textContent,
            text: document.querySelector("#stream").textContent,
          };
        }""")
        self.assertEqual(result["before"], 150)
        self.assertEqual(result["after"], 151)
        self.assertTrue(result["first"])
        self.assertTrue(result["last"])
        self.assertEqual(result["tail"], "Paragraph 150 is new.")
        self.assertTrue(result["text"].startswith("Paragraph 0 with enough text"))
        self.assertTrue(result["text"].endswith("Paragraph 150 is new."))

    def test_quick_plan_action_renders_on_unrecorded_backlog_cards_only(self):
        long_title = "Investigate " + "an-unbroken-description-" * 12
        rows = [
            self.issue("KIAN-1", title=long_title),
            self.issue("KIAN-2", plan="Keep this plan.", planHtml="<p>Keep this plan.</p>"),
            self.issue("KIAN-3"),
            self.issue("KIAN-4", state="Todo"),
            self.issue("KIAN-5", state="In Progress"),
            self.issue("KIAN-6", state="Done"),
        ]
        self.render_cards([["project-a", rows]],
                          [{"issue": "KIAN-3", "phase": "working", "detail": "Worker running."}])
        result = self.page.evaluate("""() => {
          const action = (id) => document.getElementById("issue-propose-" + id);
          const preview = (id) => document.getElementById("issue-open-" + id);
          const card = (id) => preview(id).closest("article");
          const first = preview("KIAN-1");
          const quick = action("KIAN-1");
          const box = quick.getBoundingClientRect();
          const style = getComputedStyle(quick);
          return {
            backlog: [...document.querySelectorAll("#backlog .issue-link")].map((node) => node.textContent),
            actions: [...document.querySelectorAll(".issue-plan-action")].map((node) => node.id),
            sibling: first.parentElement === quick.parentElement && first.nextElementSibling === quick,
            row: first.parentElement.className,
            types: [first.type, quick.type],
            label: quick.getAttribute("aria-label"),
            title: quick.title,
            icon: quick.querySelector("use").getAttribute("href"),
            nested: document.querySelectorAll("button button").length,
            size: [box.width, box.height],
            radius: style.borderRadius,
            overflow: card("KIAN-1").scrollWidth > card("KIAN-1").clientWidth + 1,
            plan: Boolean(document.querySelector("details[data-issue='KIAN-2']")),
            planOpen: document.querySelector("details[data-issue='KIAN-2']").open,
          };
        }""")
        self.assertEqual(result["backlog"], ["KIAN-1", "KIAN-2", "KIAN-3"])
        self.assertEqual(result["actions"], ["issue-propose-KIAN-1", "issue-propose-KIAN-2"])
        self.assertTrue(result["sibling"])
        self.assertEqual(result["row"], "issue-card-row")
        self.assertEqual(result["types"], ["button", "button"])
        self.assertEqual(result["label"], "Propose a plan for KIAN-1")
        self.assertEqual(result["title"], "Propose a plan for KIAN-1")
        self.assertEqual(result["icon"], "#lucide-arrow-right")
        self.assertEqual(result["nested"], 0)
        self.assertEqual(result["size"], [34, 34])
        self.assertEqual(result["radius"], "50%")
        self.assertFalse(result["overflow"])
        self.assertTrue(result["plan"])
        self.assertFalse(result["planOpen"])

        self.assertEqual(self.page.get_by_role(
            "button", name="Propose a plan for KIAN-1", exact=True).count(), 1)
        self.assertEqual(self.page.get_by_role(
            "button", name="Propose a plan for KIAN-2", exact=True).count(), 1)
        self.assertEqual(self.page.get_by_role(
            "button", name="Propose a plan for KIAN-3", exact=True).count(), 0)
        for identifier in ("KIAN-4", "KIAN-5", "KIAN-6"):
            self.assertEqual(self.page.locator("#issue-propose-" + identifier).count(), 0)

        self.page.locator("#plan-summary-KIAN-2").click()
        self.assertTrue(self.page.locator(
            "details[data-issue='KIAN-2']").evaluate("node => node.open"))

        self.page.locator("#issue-open-KIAN-1").focus()
        self.page.keyboard.press("Tab")
        focus = self.page.evaluate("""() => ({
          id: document.activeElement.id,
          outline: getComputedStyle(document.activeElement).outlineWidth,
        })""")
        self.assertEqual(focus["id"], "issue-propose-KIAN-1")
        self.assertNotEqual(focus["outline"], "0px")
        self.page.evaluate("renderPanes()")
        self.assertEqual(self.page.evaluate("document.activeElement.id"),
                         "issue-propose-KIAN-1")

    def test_quick_plan_request_captures_project_and_survives_redraws(self):
        self.render_cards([
            ["project-a", [self.issue("KIAN-10")]],
            ["project-b", [self.issue("KIAN-11", project="project-b"),
                           self.issue("KIAN-12", project="")]],
        ])
        self.hold_chat_requests()
        self.page.evaluate("""() => {
          messageField.value = "Unsent draft";
          messageField.setSelectionRange(2, 7);
          history.push("Earlier");
        }""")
        self.page.locator("#issue-propose-KIAN-10").click()
        self.page.wait_for_function("window.__requests.length === 1")
        pending = self.page.evaluate("""() => ({
          request: window.__requests[0],
          selected,
          disabled: document.getElementById("issue-propose-KIAN-10").disabled,
          draft: messageField.value,
          selection: [messageField.selectionStart, messageField.selectionEnd],
          history: history.slice(),
          opened: window.__opened.slice(),
        })""")
        self.assertEqual(pending["request"], {
            "path": "/api/chat",
            "body": {"text": "Propose a plan for KIAN-10.", "project": "project-a", "images": []},
        })
        self.assertEqual(pending["selected"], "project-a")
        self.assertTrue(pending["disabled"])
        self.assertEqual(pending["draft"], "Unsent draft")
        self.assertEqual(pending["selection"], [2, 7])
        self.assertEqual(pending["history"], ["Earlier"])
        self.assertEqual(pending["opened"], [])

        self.page.evaluate('selectProject("project-b")')
        switched = self.page.evaluate("""() => ({
          selected,
          absent: document.getElementById("issue-propose-KIAN-10") === null,
          requests: window.__requests.length,
        })""")
        self.assertEqual(switched, {"selected": "project-b", "absent": True, "requests": 1})
        self.page.evaluate('selectProject("project-a")')
        redrawn = self.page.evaluate("""() => {
          const current = document.getElementById("issue-propose-KIAN-10");
          const first = current;
          first.disabled = false;
          first.click();
          renderPanes();
          const replacement = document.getElementById("issue-propose-KIAN-10");
          replacement.disabled = false;
          replacement.click();
          return {
            disabled: replacement.disabled,
            replaced: replacement !== first,
            requests: window.__requests.length,
            pending: pendingPlans.has("KIAN-10"),
          };
        }""")
        self.assertEqual(redrawn, {
            "disabled": False, "replaced": True, "requests": 1, "pending": True,
        })
        self.page.evaluate("renderPanes()")
        self.assertTrue(self.page.locator("#issue-propose-KIAN-10").is_disabled())

        self.page.evaluate("__respond(0, 100)")
        self.page.wait_for_function(
            "document.getElementById('issue-propose-KIAN-10').disabled === false")
        self.page.wait_for_function(
            "document.querySelectorAll('#messages .message').length === 1")
        acknowledged = self.page.evaluate("""() => ({
          text: document.querySelector("#messages .message.user .message-text").textContent,
          error: document.getElementById("request-error").textContent,
          pending: pendingPlans.has("KIAN-10"),
        })""")
        self.assertEqual(acknowledged, {
            "text": "Propose a plan for KIAN-10.", "error": "", "pending": False,
        })
        self.page.evaluate("""() => {
          queueMessage({id: 100, role: "user", text: "Propose a plan for KIAN-10.", images: []});
          flushChat();
        }""")
        self.assertEqual(self.page.locator("#messages .message").count(), 1)

        self.page.evaluate('selectProject("project-b")')
        self.page.locator("#issue-propose-KIAN-12").click()
        self.page.wait_for_function("window.__requests.length === 2")
        self.assertEqual(self.page.evaluate("window.__requests[1]"), {
            "path": "/api/chat",
            "body": {"text": "Propose a plan for KIAN-12.", "project": "project-b", "images": []},
        })
        self.page.evaluate("__respond(0, 101)")
        self.page.wait_for_function(
            "document.getElementById('issue-propose-KIAN-12').disabled === false")

    def test_quick_plan_action_handles_keyboard_errors_and_deliberate_retry(self):
        self.render_cards([["project-a", [self.issue("KIAN-20")]]])
        self.hold_chat_requests()
        for index, activation in enumerate(("mouse", "Enter", "Space"), start=1):
            action = self.page.locator("#issue-propose-KIAN-20")
            if activation == "mouse":
                action.click()
            else:
                action.press(activation)
            self.page.wait_for_function(f"window.__requests.length === {index}")
            self.page.evaluate(f"__respond(0, {100 + index})")
            self.page.wait_for_function(
                "document.getElementById('issue-propose-KIAN-20').disabled === false")
            self.page.wait_for_function(
                f"document.querySelectorAll('#messages .message').length === {index}")
        requests = self.page.evaluate("window.__requests.map((item) => item.body)")
        self.assertEqual(requests, [
            {"text": "Propose a plan for KIAN-20.", "project": "project-a", "images": []},
        ] * 3)
        self.assertEqual(self.page.evaluate("window.__opened"), [])

        self.page.locator("#issue-propose-KIAN-20").click()
        self.page.wait_for_function("window.__requests.length === 4")
        self.page.evaluate("__reject(0, 'Fixture rejected the plan.')")
        self.page.wait_for_function(
            "document.getElementById('request-error').textContent === 'Fixture rejected the plan.'")
        failed = self.page.evaluate("""() => ({
          disabled: document.getElementById("issue-propose-KIAN-20").disabled,
          pending: pendingPlans.has("KIAN-20"),
          messages: document.querySelectorAll("#messages .message").length,
          error: document.getElementById("request-error").textContent,
        })""")
        self.assertEqual(failed, {
            "disabled": False, "pending": False, "messages": 3,
            "error": "Fixture rejected the plan.",
        })

        self.page.locator("#issue-propose-KIAN-20").click()
        self.page.wait_for_function("window.__requests.length === 5")
        self.page.evaluate("__respond(0, 105)")
        self.page.wait_for_function(
            "document.getElementById('issue-propose-KIAN-20').disabled === false")
        self.page.wait_for_function(
            "document.querySelectorAll('#messages .message').length === 4")
        retried = self.page.evaluate("""() => ({
          error: document.getElementById("request-error").textContent,
          texts: [...document.querySelectorAll("#messages .message-text")]
            .map((node) => node.textContent),
        })""")
        self.assertEqual(retried, {
            "error": "",
            "texts": ["Propose a plan for KIAN-20."] * 4,
        })
        self.page.evaluate("""() => {
          queueMessage({id: 105, role: "user", text: "Propose a plan for KIAN-20.", images: []});
          flushChat();
        }""")
        self.assertEqual(self.page.locator("#messages .message").count(), 4)

        self.page.locator("#issue-open-KIAN-20").click()
        self.assertEqual(self.page.evaluate("window.__opened"), ["KIAN-20"])
        self.assertEqual(self.page.evaluate("window.__requests.length"), 5)

    def test_quick_plan_action_preserves_composer_drafts_and_concurrent_send(self):
        self.render_cards([["project-a", [self.issue("KIAN-30")]]])
        self.hold_chat_requests()
        self.page.evaluate("""() => {
          window.__revoked = [];
          const revoke = URL.revokeObjectURL.bind(URL);
          URL.revokeObjectURL = (url) => {
            window.__revoked.push(url);
            revoke(url);
          };
          messageField.value = "Draft survives";
          messageField.setSelectionRange(1, 5);
          history.push("Earlier");
          attachImage(new File([new Uint8Array([1, 2, 3])], "one.png", {type: "image/png"}));
        }""")
        initial_urls = self.page.evaluate("pendingImages.map((image) => image.url)")
        self.page.locator("#issue-propose-KIAN-30").click()
        self.page.wait_for_function("window.__requests.length === 1")
        self.page.evaluate("""() => {
          messageField.value = "Edited during request";
          messageField.setSelectionRange(3, 9);
          attachImage(new File([new Uint8Array([4, 5, 6])], "two.png", {type: "image/png"}));
        }""")
        edited_urls = self.page.evaluate("pendingImages.map((image) => image.url)")
        self.assertEqual(len(edited_urls), 2)
        self.assertEqual(edited_urls[:1], initial_urls)

        self.page.evaluate("__reject(0, 'Fixture rejected the plan.')")
        self.page.wait_for_function(
            "document.getElementById('request-error').textContent === 'Fixture rejected the plan.'")
        failed = self.page.evaluate("""() => ({
          disabled: document.getElementById("issue-propose-KIAN-30").disabled,
          draft: messageField.value,
          selection: [messageField.selectionStart, messageField.selectionEnd],
          urls: pendingImages.map((image) => image.url),
          attachments: document.querySelectorAll(".composer-attachment").length,
          revoked: window.__revoked.slice(),
          history: history.slice(),
          opened: window.__opened.slice(),
        })""")
        self.assertEqual(failed, {
            "disabled": False, "draft": "Edited during request", "selection": [3, 9],
            "urls": edited_urls, "attachments": 2, "revoked": [],
            "history": ["Earlier"], "opened": [],
        })

        self.page.locator("#issue-propose-KIAN-30").click()
        self.page.wait_for_function("window.__requests.length === 2")
        self.page.evaluate("""() => {
          messageField.value = "Edited again";
          messageField.setSelectionRange(0, 6);
          attachImage(new File([new Uint8Array([7, 8, 9])], "three.png", {type: "image/png"}));
        }""")
        self.page.evaluate("__respond(0, 201)")
        self.page.wait_for_function(
            "document.getElementById('issue-propose-KIAN-30').disabled === false")
        self.page.wait_for_function(
            "document.querySelectorAll('#messages .message').length === 1")
        succeeded = self.page.evaluate("""() => ({
          draft: messageField.value,
          selection: [messageField.selectionStart, messageField.selectionEnd],
          urls: pendingImages.map((image) => image.url),
          attachments: document.querySelectorAll(".composer-attachment").length,
          revoked: window.__revoked.slice(),
          history: history.slice(),
          error: document.getElementById("request-error").textContent,
        })""")
        self.assertEqual(succeeded["draft"], "Edited again")
        self.assertEqual(succeeded["selection"], [0, 6])
        self.assertEqual(len(succeeded["urls"]), 3)
        self.assertEqual(succeeded["urls"][:2], edited_urls)
        self.assertEqual(succeeded["attachments"], 3)
        self.assertEqual(succeeded["revoked"], [])
        self.assertEqual(succeeded["history"], ["Earlier"])
        self.assertEqual(succeeded["error"], "")

        self.page.evaluate("""() => {
          messageField.value = "Composer alongside plan";
          messageField.setSelectionRange(0, 0);
        }""")
        self.page.locator("#issue-propose-KIAN-30").click()
        self.page.wait_for_function("window.__requests.length === 3")
        self.page.evaluate("document.getElementById('composer').requestSubmit()")
        self.page.wait_for_function("window.__requests.length === 4")
        concurrent = self.page.evaluate("""() => ({
          requests: window.__requests.map((item) => item.body),
          sending,
          status: document.getElementById("send-status").textContent,
          disabled: document.getElementById("issue-propose-KIAN-30").disabled,
        })""")
        self.assertEqual(concurrent["requests"][2], {
            "text": "Propose a plan for KIAN-30.", "project": "project-a", "images": [],
        })
        self.assertEqual(concurrent["requests"][3]["text"], "Composer alongside plan")
        self.assertEqual(concurrent["requests"][3]["project"], "project-a")
        self.assertEqual(len(concurrent["requests"][3]["images"]), 3)
        self.assertTrue(concurrent["sending"])
        self.assertEqual(concurrent["status"], "Sending…")
        self.assertTrue(concurrent["disabled"])

        self.page.evaluate("""() => {
          messageField.value = "Next unsent draft";
          messageField.setSelectionRange(0, 4);
        }""")
        self.page.evaluate("__respond(0, 202)")
        self.page.wait_for_function(
            "document.getElementById('issue-propose-KIAN-30').disabled === false")
        self.page.wait_for_function(
            "document.querySelectorAll('#messages .message').length === 2")
        after_quick = self.page.evaluate("""() => ({
          draft: messageField.value,
          sending,
          status: document.getElementById("send-status").textContent,
          images: pendingImages.length,
          history: history.slice(),
          messages: document.querySelectorAll("#messages .message").length,
        })""")
        self.assertEqual(after_quick, {
            "draft": "Next unsent draft", "sending": True, "status": "Sending…",
            "images": 3, "history": ["Earlier"], "messages": 2,
        })

        self.page.evaluate("__respond(0, 203)")
        self.page.wait_for_function("sending === false")
        self.page.wait_for_function(
            "document.querySelectorAll('#messages .message').length === 3")
        final = self.page.evaluate("""() => ({
          draft: messageField.value,
          sending,
          status: document.getElementById("send-status").textContent,
          images: pendingImages.length,
          attachmentsHidden: document.getElementById("attachments").hidden,
          revoked: window.__revoked.length,
          history: history.slice(),
          texts: [...document.querySelectorAll("#messages .message-text")]
            .map((node) => node.textContent),
        })""")
        self.assertEqual(final, {
            "draft": "Next unsent draft", "sending": False, "status": "",
            "images": 0, "attachmentsHidden": True, "revoked": 3,
            "history": ["Earlier", "Composer alongside plan"],
            "texts": ["Propose a plan for KIAN-30.",
                      "Propose a plan for KIAN-30.", "Composer alongside plan"],
        })

    def test_quick_plan_action_fits_desktop_and_coarse_narrow_layouts(self):
        long_title = "A long issue title " + "that keeps wrapping " * 16
        self.render_cards([["project-a", [
            self.issue("KIAN-40", title=long_title),
            self.issue("KIAN-41", plan="A detailed plan.", planHtml="<p>A detailed plan.</p>"),
        ]]])
        desktop = {}
        for scheme in ("light", "dark"):
            self.page.emulate_media(color_scheme=scheme)
            desktop[scheme] = self.page.evaluate("""() => {
              const action = document.getElementById("issue-propose-KIAN-40");
              const card = action.closest("article");
              const box = action.getBoundingClientRect();
              return {
                size: [box.width, box.height],
                overflow: card.scrollWidth > card.clientWidth + 1,
                border: getComputedStyle(action).borderStyle,
              };
            }""")
        for scheme in ("light", "dark"):
            self.assertEqual(desktop[scheme], {
                "size": [34, 34], "overflow": False, "border": "solid",
            })

        coarse = self.browser.new_page(
            viewport={"width": 390, "height": 844}, has_touch=True)
        try:
            self.load_app(coarse)
            coarse.evaluate("""({rows}) => {
              tasks = [];
              selected = "project-a";
              issueCache = new Map([["project-a", rows], ["", rows]]);
              renderPanes();
            }""", {"rows": [
                self.issue("KIAN-40", title=long_title),
                self.issue("KIAN-41", plan="A detailed plan.",
                           planHtml="<p>A detailed plan.</p>"),
            ]})
            narrow = coarse.evaluate("""() => {
              const action = document.getElementById("issue-propose-KIAN-40");
              const card = action.closest("article");
              const box = action.getBoundingClientRect();
              const plan = document.querySelector("details[data-issue='KIAN-41']");
              plan.open = true;
              return {
                size: [box.width, box.height],
                cardOverflow: card.scrollWidth > card.clientWidth + 1,
                backlogOverflow: document.getElementById("backlog").scrollWidth
                  > document.getElementById("backlog").clientWidth + 1,
                planOverflow: plan.scrollWidth > plan.clientWidth + 1,
                composerVisible: document.getElementById("composer")
                  .getBoundingClientRect().bottom <= window.innerHeight + 1,
              };
            }""")
            self.assertEqual(narrow, {
                "size": [44, 44], "cardOverflow": False, "backlogOverflow": False,
                "planOverflow": False, "composerVisible": True,
            })
        finally:
            coarse.close()

    def test_panel_collapse_controls_are_independent_and_accessible(self):
        self.render_cards([["project-a", [
            self.issue("KIAN-1"), self.issue("KIAN-2"),
            self.issue("KIAN-3", state="Todo"),
            self.issue("KIAN-4", state="In Progress"),
        ]]], [{"issue": "KIAN-4", "phase": "working", "detail": "Worker running."}])
        self.page.evaluate("""() => {
          window.__requests = [];
          window.fetch = (...args) => {
            window.__requests.push(args[0]);
            return Promise.reject(new Error("Unexpected request"));
          };
          window.__tasksBefore = JSON.stringify(tasks);
        }""")
        initial = self.page.evaluate("""() => {
          const toggle = (id) => {
            const node = document.getElementById(id);
            return {
              type: node.type,
              expanded: node.getAttribute("aria-expanded"),
              controls: node.getAttribute("aria-controls"),
              label: node.getAttribute("aria-label"),
              title: node.title,
              icon: node.querySelector("use").getAttribute("href"),
            };
          };
          return {
            collapsed: [backlogCollapsed, queueCollapsed],
            hidden: [backlog.hidden, statusIssues.hidden],
            headings: [document.getElementById("backlog-heading").textContent,
                       document.getElementById("queue-heading").textContent],
            toggles: [toggle("backlog-toggle"), toggle("queue-toggle")],
            selected,
            messages: document.querySelectorAll("#messages .message").length,
          };
        }""")
        self.assertEqual(initial, {
            "collapsed": [False, False],
            "hidden": [False, False],
            "headings": ["Backlog", "Queue"],
            "toggles": [
                {"type": "button", "expanded": "true", "controls": "backlog",
                 "label": "Collapse Backlog panel", "title": "Collapse Backlog panel",
                 "icon": "#lucide-chevron-left"},
                {"type": "button", "expanded": "true", "controls": "status-issues",
                 "label": "Collapse Queue panel", "title": "Collapse Queue panel",
                 "icon": "#lucide-chevron-left"},
            ],
            "selected": "project-a", "messages": 0,
        })

        def state():
            return self.page.evaluate("""() => ({
              collapsed: [backlogCollapsed, queueCollapsed],
              hidden: [backlog.hidden, statusIssues.hidden],
              expanded: [backlogToggle.getAttribute("aria-expanded"),
                         queueToggle.getAttribute("aria-expanded")],
              labels: [backlogToggle.getAttribute("aria-label"),
                       queueToggle.getAttribute("aria-label")],
              focus: document.activeElement.id,
            })""")

        self.page.locator("#backlog-toggle").click()
        self.assertEqual(state(), {
            "collapsed": [True, False], "hidden": [True, False],
            "expanded": ["false", "true"],
            "labels": ["Expand Backlog panel", "Collapse Queue panel"],
            "focus": "backlog-toggle",
        })
        self.page.locator("#backlog-toggle").press("Enter")
        self.assertEqual(state(), {
            "collapsed": [False, False], "hidden": [False, False],
            "expanded": ["true", "true"],
            "labels": ["Collapse Backlog panel", "Collapse Queue panel"],
            "focus": "backlog-toggle",
        })
        self.page.locator("#backlog-toggle").press("Space")
        self.page.locator("#queue-toggle").press("Enter")
        self.assertEqual(state(), {
            "collapsed": [True, True], "hidden": [True, True],
            "expanded": ["false", "false"],
            "labels": ["Expand Backlog panel", "Expand Queue panel"],
            "focus": "queue-toggle",
        })
        self.page.locator("#queue-toggle").press("Space")
        self.assertEqual(state(), {
            "collapsed": [True, False], "hidden": [True, False],
            "expanded": ["false", "true"],
            "labels": ["Expand Backlog panel", "Collapse Queue panel"],
            "focus": "queue-toggle",
        })
        self.page.locator("#backlog-toggle").click()
        self.page.locator("#queue-toggle").click()
        self.assertEqual(state()["collapsed"], [False, True])
        self.page.locator("#backlog-toggle").click()
        self.assertEqual(state()["collapsed"], [True, True])

        excluded = self.page.evaluate("""() => {
          const card = document.getElementById("issue-open-KIAN-1");
          card.focus();
          return {
            focusedInBacklog: Boolean(document.activeElement.closest("#backlog")),
            contentVisible: backlog.checkVisibility(),
            cardVisible: card.checkVisibility(),
          };
        }""")
        self.assertEqual(excluded, {
            "focusedInBacklog": False, "contentVisible": False, "cardVisible": False,
        })
        self.assertFalse(self.page.locator("#issue-open-KIAN-1").is_visible())
        self.assertEqual(self.page.get_by_role(
            "button", name="Propose a plan for KIAN-1", exact=True).count(), 0)
        self.assertEqual(self.page.evaluate("""() => ({
          requests: window.__requests,
          tasksUnchanged: JSON.stringify(tasks) === window.__tasksBefore,
          selected,
          messages: document.querySelectorAll("#messages .message").length,
          draft: messageField.value,
        })"""), {
            "requests": [], "tasksUnchanged": True, "selected": "project-a",
            "messages": 0, "draft": "",
        })

        for scheme in ("light", "dark"):
            self.page.emulate_media(color_scheme=scheme)
            self.page.locator("#backlog-toggle").focus()
            self.page.keyboard.press("Tab")
            self.page.keyboard.press("Shift+Tab")
            focus = self.page.evaluate("""() => ({
              id: document.activeElement.id,
              outline: getComputedStyle(document.activeElement).outlineWidth,
            })""")
            self.assertEqual(focus["id"], "backlog-toggle")
            self.assertNotEqual(focus["outline"], "0px")

        reloaded = self.browser.new_page(viewport={"width": 1200, "height": 800})
        try:
            self.load_app(reloaded)
            fresh = reloaded.evaluate("""() => ({
              collapsed: [backlogCollapsed, queueCollapsed],
              hidden: [backlog.hidden, statusIssues.hidden],
              expanded: [backlogToggle.getAttribute("aria-expanded"),
                         queueToggle.getAttribute("aria-expanded")],
              labels: [backlogToggle.getAttribute("aria-label"),
                       queueToggle.getAttribute("aria-label")],
            })""")
        finally:
            reloaded.close()
        self.assertEqual(fresh, {
            "collapsed": [False, False], "hidden": [False, False],
            "expanded": ["true", "true"],
            "labels": ["Collapse Backlog panel", "Collapse Queue panel"],
        })

    def test_issue_drag_crosses_panes_and_updates_status_optimistically(self):
        page = self.page
        page.set_default_timeout(3500)
        rows = [self.issue("KIAN-1", priority=1), self.issue("KIAN-2", "Todo")]
        self.render_cards([["project-a", rows]])
        page.evaluate("""() => {
          window.moves = [];
          window.fetch = (path, options) => new Promise(resolve => {
            if (path !== "/api/issue-status") return resolve({ok: false, json: async () => ({})});
            moves.push(JSON.parse(options.body));
            window.finishMove = (state, error = "") => resolve({ok: !error, json: async () => ({
              state, error, updatedAt: "2026-11-29T14:00:00Z",
            })});
          });
        }""")
        source = page.locator("#issue-open-KIAN-1")
        todo = page.locator("#status-summary-Todo")
        start = source.bounding_box()
        target = todo.bounding_box()
        page.mouse.move(start["x"] + 20, start["y"] + 12)
        page.mouse.down()
        page.mouse.move(target["x"] + 20, target["y"] + 8, steps=12)
        page.mouse.move(target["x"] + 22, target["y"] + 8)
        highlight = page.locator("#status-issues .issue-group[data-issue-drop-target]")
        highlight.wait_for(timeout=2000)
        self.assertEqual(highlight.locator(".issue-group-list > :first-child").get_attribute("class"),
                         "issue-drop-placeholder")
        self.assertTrue(highlight.locator("#issue-open-KIAN-2").is_visible())
        page.mouse.up()

        page.locator("#status-issues #issue-open-KIAN-1").wait_for(timeout=2000)
        self.assertEqual(page.evaluate("moves"), [{"issue": "KIAN-1", "state": "Todo"}])
        self.assertFalse(source.evaluate("node => node.draggable"))
        self.assertFalse(page.locator("#issue-dialog").evaluate("node => node.open"))
        page.evaluate('finishMove({id: "todo", name: "Todo", type: "unstarted"})')
        page.wait_for_function('document.getElementById("issue-open-KIAN-1").draggable', timeout=2000)

        source.drag_to(page.locator("#status-summary-Backlog"), timeout=3000)
        page.locator("#backlog #issue-open-KIAN-1").wait_for(timeout=2000)
        self.assertEqual(page.evaluate("moves.at(-1)"), {"issue": "KIAN-1", "state": "Backlog"})
        page.evaluate('finishMove(null, "Cannot change status of KIAN-1 while a worker is working.")')
        page.locator("#status-issues #issue-open-KIAN-1").wait_for(timeout=2000)
        error = page.locator("#status-issues [data-issue-card=KIAN-1] .issue-move-error")
        self.assertIn("Cannot change status", error.inner_text())
        self.assertEqual(highlight.count(), 0)

    def test_active_worker_card_cannot_drag_and_canceled_drag_does_not_click(self):
        page = self.page
        page.set_default_timeout(3500)
        page.emulate_media(reduced_motion="reduce")
        rows = [self.issue("KIAN-1"), self.issue("KIAN-2", "In Progress")]
        self.render_cards([["project-a", rows]], tasks=[{"issue": "KIAN-2", "phase": "working"}])
        page.evaluate("() => { window.openedIssues = []; openIssue = id => openedIssues.push(id); }")
        worker = page.locator("#issue-open-KIAN-2")
        self.assertFalse(worker.evaluate("node => node.draggable"))
        worker.evaluate("node => node.dispatchEvent(new DragEvent('dragstart', {cancelable: true}))")
        self.assertIsNone(page.evaluate("issueDrag"))
        worker.click()
        self.assertEqual(page.evaluate("openedIssues"), ["KIAN-2"])

        card = page.locator("#issue-open-KIAN-1")
        todo = page.locator("#status-summary-Todo")
        todo.click()
        self.assertFalse(todo.evaluate("node => node.parentElement.open"))
        start, target = card.bounding_box(), todo.bounding_box()
        page.mouse.move(start["x"] + 20, start["y"] + 12)
        page.mouse.down()
        page.mouse.move(target["x"] + 20, target["y"] + 8, steps=12)
        page.mouse.move(target["x"] + 22, target["y"] + 8)
        page.locator(".issue-drop-placeholder").wait_for(timeout=2000)
        self.assertTrue(todo.evaluate("node => node.parentElement.open"))
        page.keyboard.press("Escape")
        page.mouse.up()
        page.wait_for_function("issueDrag === null", timeout=2000)
        self.assertFalse(todo.evaluate("node => node.parentElement.open"))
        card.dispatch_event("click", {"detail": 1})
        self.assertEqual(page.evaluate("openedIssues"), ["KIAN-2"])
        card.click()
        self.assertEqual(page.evaluate("openedIssues"), ["KIAN-2", "KIAN-1"])

    def test_panel_collapse_preserves_scroll_disclosures_and_pending_plan(self):
        self.page.set_viewport_size({"width": 1200, "height": 480})
        self.page.emulate_media(reduced_motion="reduce")
        rows = [self.issue("KIAN-A1", plan="Plan A1.", planHtml="<p>Plan A1.</p>")]
        rows += [self.issue("KIAN-A" + str(index)) for index in range(2, 31)]
        rows += [self.issue("KIAN-T" + str(index), state="Todo") for index in range(1, 21)]
        rows += [self.issue("KIAN-P" + str(index), state="In Progress") for index in range(1, 11)]
        rows_b = [self.issue("KIAN-B" + str(index), project="project-b")
                  for index in range(1, 31)]
        rows_b += [self.issue("KIAN-BT" + str(index), state="Todo", project="project-b")
                   for index in range(1, 16)]
        self.render_cards([["project-a", rows], ["project-b", rows_b]])

        self.page.locator("#plan-summary-KIAN-A1").click()
        self.assertTrue(self.page.locator(
            "details[data-issue='KIAN-A1']").evaluate("node => node.open"))
        self.page.evaluate(
            "document.getElementById('status-summary-In%20Progress').click()")
        self.assertFalse(self.page.evaluate("""() => {
          return [...document.querySelectorAll("#status-issues .issue-group")]
            .find((node) => node.dataset.group === JSON.stringify(["project-a", "In Progress"]))
            .open;
        }"""))

        self.hold_chat_requests()
        self.page.locator("#issue-propose-KIAN-A1").click()
        self.page.wait_for_function("window.__requests.length === 1")

        offsets = self.page.evaluate("""() => {
          backlog.scrollTop = 140;
          statusIssues.scrollTop = 70;
          return [backlog.scrollTop, statusIssues.scrollTop,
                  backlog.scrollHeight > backlog.clientHeight,
                  statusIssues.scrollHeight > statusIssues.clientHeight];
        }""")
        self.assertEqual(offsets, [140, 70, True, True])
        self.page.evaluate('selectProject("project-b")')
        self.page.evaluate("""() => {
          backlog.scrollTop = 45;
          statusIssues.scrollTop = 25;
        }""")
        self.page.evaluate('selectProject("project-a")')
        self.assertEqual(self.page.evaluate(
            "[backlog.scrollTop, statusIssues.scrollTop]"), [140, 70])

        self.page.locator("#backlog-toggle").click()
        self.page.locator("#queue-toggle").click()
        saved = self.page.evaluate("""() => ({
          collapsed: [backlogCollapsed, queueCollapsed],
          scrolls: [backlogScroll.get("project-a"), statusScroll.get("project-a"),
                    backlogScroll.get("project-b"), statusScroll.get("project-b")],
        })""")
        self.assertEqual(saved, {
            "collapsed": [True, True], "scrolls": [140, 70, 45, 25],
        })

        self.page.evaluate('selectProject("project-b")')
        self.page.evaluate('selectProject("project-a")')
        self.assertEqual(self.page.evaluate(
            "[backlogScroll.get('project-a'), statusScroll.get('project-a')]"), [140, 70])

        self.page.evaluate("""({issue}) => {
          const rows = issueCache.get("project-a").slice();
          rows.push(issue);
          issueCache.set("project-a", rows);
          issueCache.set("", [...issueCache.get(""), issue]);
          renderPanes();
        }""", {"issue": self.issue("KIAN-NEW")})
        refreshed = self.page.evaluate("""() => {
          const group = [...document.querySelectorAll("#status-issues .issue-group")]
            .find((node) => node.dataset.group === JSON.stringify(["project-a", "In Progress"]));
          return {
            collapsed: [backlogCollapsed, queueCollapsed],
            hidden: [backlog.hidden, statusIssues.hidden],
            newIssue: Boolean(document.getElementById("issue-open-KIAN-NEW")),
            planOpen: document.querySelector("details[data-issue='KIAN-A1']").open,
            groupOpen: group.open,
            scrolls: [backlogScroll.get("project-a"), statusScroll.get("project-a")],
            pending: pendingPlans.has("KIAN-A1"),
            disabled: document.getElementById("issue-propose-KIAN-A1").disabled,
            requests: window.__requests.length,
          };
        }""")
        self.assertEqual(refreshed, {
            "collapsed": [True, True], "hidden": [True, True], "newIssue": True,
            "planOpen": True, "groupOpen": False, "scrolls": [140, 70],
            "pending": True, "disabled": True, "requests": 1,
        })

        self.page.evaluate("__respond(0, 301)")
        self.page.wait_for_function("pendingPlans.has('KIAN-A1') === false")
        self.page.wait_for_function(
            "document.querySelectorAll('#messages .message').length === 1")
        self.page.locator("#backlog-toggle").click()
        self.page.locator("#queue-toggle").click()
        restored = self.page.evaluate("""() => ({
          collapsed: [backlogCollapsed, queueCollapsed],
          hidden: [backlog.hidden, statusIssues.hidden],
          scrolls: [backlog.scrollTop, statusIssues.scrollTop],
          newIssue: Boolean(document.getElementById("issue-open-KIAN-NEW")),
          planOpen: document.querySelector("details[data-issue='KIAN-A1']").open,
          groupOpen: [...document.querySelectorAll("#status-issues .issue-group")]
            .find((node) => node.dataset.group === JSON.stringify(["project-a", "In Progress"]))
            .open,
          disabled: document.getElementById("issue-propose-KIAN-A1").disabled,
          message: document.querySelector("#messages .message .message-text").textContent,
          requests: window.__requests.length,
        })""")
        self.assertEqual(restored, {
            "collapsed": [False, False], "hidden": [False, False], "scrolls": [140, 70],
            "newIssue": True, "planOpen": True, "groupOpen": False, "disabled": False,
            "message": "Propose a plan for KIAN-A1.", "requests": 1,
        })

        self.page.evaluate(
            'issueCache.set("project-empty", []); selectProject("project-empty")')
        self.page.locator("#backlog-toggle").click()
        self.page.locator("#queue-toggle").click()
        self.page.locator("#backlog-toggle").click()
        self.page.locator("#queue-toggle").click()
        self.assertEqual(self.page.evaluate("""() => ({
          backlog: [...document.querySelectorAll("#backlog .issue-group-list")]
            .map((node) => node.textContent),
          groups: [...document.querySelectorAll("#status-issues .issue-group-list")]
            .map((node) => node.textContent),
          collapsed: [backlogCollapsed, queueCollapsed],
        })"""), {
            "backlog": ["No Unsure issues.", "No Backlog issues."],
            "groups": [
                "No Todo issues.", "No In Progress issues.", "No Done issues.",
                "No Canceled issues.", "No Duplicate issues.",
            ],
            "collapsed": [False, False],
        })

    def test_panel_collapse_reclaims_space_across_breakpoints(self):
        self.render_cards([["project-a", [
            self.issue("KIAN-" + str(index)) for index in range(1, 16)
        ]]])

        def metrics():
            return self.page.evaluate("""() => {
              const box = (selector) => {
                const rect = document.querySelector(selector).getBoundingClientRect();
                return {width: rect.width, height: rect.height,
                        top: rect.top, bottom: rect.bottom};
              };
              return {
                chat: box(".chat"),
                backlog: box(".backlog-pane"),
                queue: box(".status-pane"),
                composer: box("#composer"),
                toggles: ["backlog-toggle", "queue-toggle"].map((id) => {
                  const node = document.getElementById(id);
                  const rect = node.getBoundingClientRect();
                  return {visible: node.checkVisibility(), width: rect.width,
                          height: rect.height, bottom: rect.bottom};
                }),
                hidden: [backlog.hidden, statusIssues.hidden],
                collapsed: [backlogCollapsed, queueCollapsed],
                overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
              };
            }""")

        self.page.set_viewport_size({"width": 1200, "height": 800})
        expanded = metrics()
        self.page.locator("#backlog-toggle").click()
        left_rail = metrics()
        self.page.locator("#queue-toggle").click()
        both_rails = metrics()
        self.page.locator("#backlog-toggle").click()
        right_rail = metrics()
        self.assertGreater(left_rail["chat"]["width"], expanded["chat"]["width"] + 150)
        self.assertGreater(both_rails["chat"]["width"], left_rail["chat"]["width"] + 150)
        self.assertGreater(right_rail["chat"]["width"], expanded["chat"]["width"] + 150)
        self.assertLessEqual(left_rail["backlog"]["width"], 57)
        self.assertLessEqual(both_rails["backlog"]["width"], 57)
        self.assertLessEqual(both_rails["queue"]["width"], 57)
        self.assertLessEqual(right_rail["queue"]["width"], 57)

        self.page.evaluate('setPaneCollapsed("backlog", false)')
        self.page.evaluate('setPaneCollapsed("queue", false)')
        self.page.set_viewport_size({"width": 900, "height": 800})
        stacked = metrics()
        self.page.locator("#backlog-toggle").click()
        stacked_left = metrics()
        self.page.locator("#queue-toggle").click()
        stacked_both = metrics()
        self.page.locator("#backlog-toggle").click()
        stacked_right = metrics()
        self.assertGreater(stacked_left["chat"]["height"], stacked["chat"]["height"] + 40)
        self.assertGreater(stacked_both["chat"]["height"], stacked_left["chat"]["height"] + 40)
        self.assertGreater(stacked_right["chat"]["height"], stacked["chat"]["height"] + 40)
        self.assertLessEqual(stacked_left["backlog"]["height"], 70)
        self.assertLessEqual(stacked_both["queue"]["height"], 70)
        self.assertLessEqual(stacked_right["queue"]["height"], 70)
        self.page.locator("#backlog-toggle").click()

        for width in (681, 680, 390, 901, 1200):
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": 844})
                current = metrics()
                self.assertEqual(current["collapsed"], [True, True])
                self.assertEqual(current["hidden"], [True, True])
                self.assertTrue(all(toggle["visible"] for toggle in current["toggles"]))
                self.assertLessEqual(current["composer"]["bottom"], 845)
                self.assertFalse(current["overflow"])
                if width > 900:
                    self.assertLessEqual(current["backlog"]["width"], 57)
                    self.assertLessEqual(current["queue"]["width"], 57)
                    self.assertGreater(current["chat"]["width"], width - 120)
                else:
                    self.assertLessEqual(current["backlog"]["height"], 70)
                    self.assertLessEqual(current["queue"]["height"], 70)
                    self.assertGreater(current["chat"]["height"], 600)

    def test_sparse_panes_keep_cards_and_groups_at_natural_height(self):
        self.render_cards([["project-a", [
            self.issue("KIAN-1", title="One short issue"),
        ]]])
        sparse = self.page.evaluate("""() => {
          const pane = document.getElementById("backlog");
          const queue = document.getElementById("status-issues");
          const card = pane.querySelector(".issue");
          const row = card.querySelector(".issue-card-row");
          const meta = card.querySelector(".issue-meta");
          const cardRect = card.getBoundingClientRect();
          return {
            paneHeight: pane.clientHeight,
            cardHeight: cardRect.height,
            rowHeight: row.getBoundingClientRect().height,
            trailing: cardRect.bottom - meta.getBoundingClientRect().bottom,
            alignContent: getComputedStyle(pane).alignContent,
            queueAlignContent: getComputedStyle(queue).alignContent,
            emptyGroups: [...queue.querySelectorAll(".issue-group")]
              .map((group) => group.getBoundingClientRect().height),
            queueScroll: queue.scrollHeight,
            queueClient: queue.clientHeight,
          };
        }""")
        self.assertEqual(sparse["alignContent"], "start")
        self.assertEqual(sparse["queueAlignContent"], "start")
        self.assertGreater(sparse["paneHeight"], 600)
        self.assertLess(sparse["cardHeight"], 160)
        self.assertLess(sparse["rowHeight"], 130)
        self.assertLess(sparse["trailing"], 40)
        self.assertTrue(all(height < 120 for height in sparse["emptyGroups"]))
        self.assertLessEqual(sparse["queueScroll"], sparse["queueClient"] + 1)

        self.render_cards([["project-a", [
            self.issue("KIAN-1", title="One short issue"),
            self.issue("KIAN-2"), self.issue("KIAN-3"),
        ]]])
        short_cards = self.page.evaluate("""() => {
          const pane = document.getElementById("backlog");
          return {
            heights: [...pane.querySelectorAll(".issue")]
              .map((card) => card.getBoundingClientRect().height),
            scroll: pane.scrollHeight,
            client: pane.clientHeight,
          };
        }""")
        self.assertTrue(all(height < 160 for height in short_cards["heights"]))
        self.assertLessEqual(short_cards["scroll"], short_cards["client"] + 1)

        self.render_cards([["project-a", [
            self.issue("KIAN-1", title="One short issue"),
            self.issue("KIAN-T1", state="Todo"),
            self.issue("KIAN-T2", state="Todo"),
        ]]])
        queue = self.page.evaluate("""() => {
          const pane = document.getElementById("status-issues");
          const groups = [...pane.querySelectorAll(".issue-group")];
          return {
            heights: groups.map((group) => group.getBoundingClientRect().height),
            cards: [...pane.querySelectorAll(".issue")]
              .map((card) => card.getBoundingClientRect().height),
            scroll: pane.scrollHeight,
            client: pane.clientHeight,
          };
        }""")
        self.assertLess(queue["heights"][0], 420)
        self.assertTrue(all(height < 120 for height in queue["heights"][1:]))
        self.assertTrue(all(height < 160 for height in queue["cards"]))
        self.assertLessEqual(queue["scroll"], queue["client"] + 1)

        self.render_cards([["project-a", [
            self.issue("KIAN-" + str(index)) for index in range(1, 41)
        ]]])
        overflow = self.page.evaluate("""() => {
          const pane = document.getElementById("backlog");
          const before = {scroll: pane.scrollHeight, client: pane.clientHeight};
          pane.scrollTop = 200;
          return {
            before,
            after: pane.scrollTop,
            cardHeight: pane.querySelector(".issue").getBoundingClientRect().height,
          };
        }""")
        self.assertGreater(overflow["before"]["scroll"], overflow["before"]["client"])
        self.assertEqual(overflow["after"], 200)
        self.assertLess(overflow["cardHeight"], 160)

        long_title = "Long issue title " + ("that keeps wrapping " * 60)
        self.render_cards([["project-a", [
            self.issue("KIAN-LONG", title=long_title),
        ]]])
        wrapped = self.page.evaluate("""() => {
          const pane = document.getElementById("backlog");
          const card = pane.querySelector(".issue");
          pane.scrollTop = 100;
          return {
            cardHeight: card.getBoundingClientRect().height,
            titleHeight: card.querySelector(".issue-title").getBoundingClientRect().height,
            horizontalOverflow: pane.scrollWidth > pane.clientWidth + 1,
            scroll: pane.scrollHeight,
            client: pane.clientHeight,
            scrollTop: pane.scrollTop,
          };
        }""")
        self.assertGreater(wrapped["cardHeight"], 300)
        self.assertGreater(wrapped["titleHeight"], 100)
        self.assertFalse(wrapped["horizontalOverflow"])
        self.assertGreater(wrapped["scroll"], wrapped["client"])
        self.assertGreater(wrapped["scrollTop"], 0)

    def test_panel_collapse_controls_fit_coarse_narrow_layout(self):
        coarse = self.browser.new_page(
            viewport={"width": 390, "height": 844}, has_touch=True)
        try:
            self.load_app(coarse)
            coarse.evaluate("""({rows}) => {
              tasks = [];
              selected = "project-a";
              issueCache = new Map([["project-a", rows], ["", rows]]);
              renderPanes();
            }""", {"rows": [
                self.issue("KIAN-1"), self.issue("KIAN-2"),
                self.issue("KIAN-3", state="Todo"),
            ]})
            before = coarse.evaluate("""() => ({
              chat: document.querySelector(".chat").getBoundingClientRect().height,
              row: document.querySelector(".backlog-pane").getBoundingClientRect().height,
            })""")
            coarse.locator("#backlog-toggle").tap()
            coarse.locator("#queue-toggle").tap()
            narrow = coarse.evaluate("""() => {
              const toggle = (id) => {
                const node = document.getElementById(id);
                const rect = node.getBoundingClientRect();
                return {visible: node.checkVisibility(), width: rect.width,
                        height: rect.height, label: node.getAttribute("aria-label")};
              };
              return {
                chat: document.querySelector(".chat").getBoundingClientRect().height,
                rows: [document.querySelector(".backlog-pane").getBoundingClientRect().height,
                       document.querySelector(".status-pane").getBoundingClientRect().height],
                hidden: [backlog.hidden, statusIssues.hidden],
                toggles: [toggle("backlog-toggle"), toggle("queue-toggle")],
                composer: document.querySelector("#composer")
                  .getBoundingClientRect().bottom,
                overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
              };
            }""")
            self.assertTrue(all(
                toggle["visible"] and toggle["width"] >= 44 and toggle["height"] >= 44
                for toggle in narrow["toggles"]))
            self.assertEqual(narrow["hidden"], [True, True])
            self.assertLessEqual(max(narrow["rows"]), 70)
            self.assertGreater(narrow["chat"], before["chat"] + 150)
            self.assertLess(before["row"], 180)
            self.assertLessEqual(narrow["composer"], 845)
            self.assertFalse(narrow["overflow"])
            self.assertEqual([toggle["label"] for toggle in narrow["toggles"]],
                             ["Expand Backlog panel", "Expand Queue panel"])
        finally:
            coarse.close()

    def test_composer_remains_reachable_at_narrow_and_desktop_widths(self):
        for width, height in ((390, 844), (1200, 800)):
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": height})
                self.page.evaluate("""() => {
                  for (let id = 1; id <= 12; id += 1) {
                    queueMessage({id, role: "assistant", text: "short",
                      html: "<p>" + "long response ".repeat(20) + "</p>"});
                  }
                  flushChat();
                }""")
                box = self.page.locator("#composer").bounding_box()
                self.assertIsNotNone(box)
                self.assertLessEqual(box["x"] + box["width"], width + 1)
                self.assertLessEqual(box["y"] + box["height"], height + 1)
                self.assertTrue(self.page.locator("#message").is_visible())

    def test_config_dialog_viewer_matches_the_file_and_preserves_drafts(self):
        content = ("# Global AGENTS.md\n\n<script>alert('literal')</script>\n"
                   "- *not emphasis*\n" + "default line\n" * 90)
        self.stub_config_fetch(self.page, content)
        self.page.fill("#message", "Unsent composer draft")
        self.page.evaluate("""() => {
          attachImage(new File([new Uint8Array([1, 2, 3])], "draft.png", {type: "image/png"}));
        }""")
        self.page.locator("#config-open").click()
        self.page.wait_for_function(
            "document.getElementById('config-agents-content').textContent.includes('default line')")
        opened = self.page.evaluate("""() => {
          const dialog = document.getElementById("config-dialog");
          const pre = document.getElementById("config-agents-content");
          return {
            open: dialog.open,
            title: document.getElementById("config-dialog-title").textContent,
            content: pre.textContent,
            heading: pre.querySelector("h1")?.textContent || "",
            script: pre.querySelector("script") !== null,
            emphasis: pre.querySelector("em") !== null,
            selectable: getComputedStyle(pre).userSelect,
            overflow: getComputedStyle(pre).overflowY,
            scrollable: pre.scrollHeight > pre.clientHeight,
          };
        }""")
        self.assertEqual(opened["title"], "Config")
        self.assertTrue(opened["open"])
        self.assertIn("default line", opened["content"])
        self.assertEqual(opened["heading"], "Global AGENTS.md")
        self.assertFalse(opened["script"])
        self.assertTrue(opened["emphasis"])
        self.assertEqual(opened["selectable"], "text")
        self.assertEqual(opened["overflow"], "auto")
        self.assertTrue(opened["scrollable"])

        before = self.page.evaluate("""() => ({
          draft: document.getElementById("message").value,
          images: pendingImages.length,
        })""")
        self.page.evaluate("async () => { await poll(); }")
        live = self.page.evaluate("""() => ({
          open: document.getElementById("config-dialog").open,
          content: document.getElementById("config-agents-content").textContent,
          draft: document.getElementById("message").value,
          images: pendingImages.length,
        })""")
        self.assertEqual(live, {**before, "open": True, "content": opened["content"]})

        self.page.keyboard.press("Escape")
        self.page.wait_for_function("!document.getElementById('config-dialog').open")
        closed = self.page.evaluate("""() => ({
          open: document.getElementById("config-dialog").open,
          focus: document.activeElement.id,
          draft: document.getElementById("message").value,
          images: pendingImages.length,
        })""")
        self.assertEqual(closed, {"open": False, "focus": "config-open",
                                  "draft": "Unsent composer draft", "images": 1})

        self.page.locator("#config-open").focus()
        self.page.keyboard.press("Enter")
        self.page.wait_for_function("document.getElementById('config-dialog').open")
        keyboard = self.page.evaluate("""() => ({
          focus: document.activeElement.id,
          expanded: document.getElementById("config-open").getAttribute("aria-expanded"),
        })""")
        self.assertEqual(keyboard, {"focus": "config-close", "expanded": "true"})
        self.page.keyboard.press("Tab")
        focus_ring = self.page.evaluate("""() => ({
          focus: document.activeElement.id,
          outline: getComputedStyle(document.activeElement).outlineStyle,
        })""")
        self.assertEqual(focus_ring, {"focus": "config-appearance-timestamps", "outline": "solid"})
        self.page.locator("#config-agents-content").focus()
        pre_ring = self.page.evaluate("""() => ({
          focus: document.activeElement.id,
          outline: getComputedStyle(document.activeElement).outlineStyle,
        })""")
        self.assertEqual(pre_ring, {"focus": "config-agents-content", "outline": "solid"})
        self.page.locator("#config-close").click()
        self.page.wait_for_function("!document.getElementById('config-dialog').open")
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "config-open")

        self.stub_config_fetch(self.page, error="Fixture could not read the file.")
        self.page.locator("#config-open").click()
        self.page.wait_for_function(
            "document.getElementById('config-agents-status').textContent.includes('Fixture could not read')")
        failed = self.page.evaluate("""() => ({
          status: document.getElementById("config-agents-status").textContent,
          error: document.getElementById("config-agents-status").dataset.error,
          content: document.getElementById("config-agents-content").textContent,
        })""")
        self.assertIn("Could not load global AGENTS.md: Fixture could not read the file.",
                      failed["status"])
        self.assertEqual(failed["error"], "true")
        self.assertEqual(failed["content"], "")
        self.page.keyboard.press("Escape")

        self.stub_config_fetch(self.page, "")
        self.page.locator("#config-open").click()
        self.page.wait_for_function(
            "document.getElementById('config-agents-status').textContent.includes('No global defaults')")
        recovered = self.page.evaluate("""() => ({
          content: document.getElementById("config-agents-content").textContent,
          status: document.getElementById("config-agents-status").textContent,
          error: document.getElementById("config-agents-status").dataset.error,
          draft: document.getElementById("message").value,
          images: pendingImages.length,
        })""")
        self.assertEqual(recovered, {
          "content": "", "status": "No global defaults are currently defined.",
          "error": "", "draft": "Unsent composer draft", "images": 1,
        })

    def test_config_dialog_reopen_ignores_stale_close_event(self):
        self.page.evaluate("""() => {
          window.__agentRequests = 0;
          window.__agentResolvers = [];
          window.fetch = (path) => {
            if (path === "/api/agents") {
              window.__agentRequests += 1;
              return new Promise((resolve) => window.__agentResolvers.push(resolve));
            }
            return Promise.resolve({ok: true, json: async () => ({
              messages: [], busy: false, canInterrupt: false, stream: "", streamHtml: "",
              tasks: [], signedIn: true, login: null, paused: "", view: "",
              coordinator: {}, issueError: "", updateAvailable: false, draining: false,
            })});
          };
        }""")
        self.page.evaluate("""() => {
          openConfig();
          closeConfig();
          openConfig();
        }""")
        self.assertEqual(self.page.evaluate("() => window.__agentRequests"), 2)
        self.page.evaluate("""() => new Promise((resolve) => {
          requestAnimationFrame(() => requestAnimationFrame(resolve));
        })""")
        stale = self.page.evaluate("""() => ({
          open: document.getElementById("config-dialog").open,
          expanded: document.getElementById("config-open").getAttribute("aria-expanded"),
          focus: document.activeElement.id,
          requests: window.__agentRequests,
        })""")
        self.assertEqual(stale, {"open": True, "expanded": "true",
                                 "focus": "config-close", "requests": 2})
        self.page.evaluate("""() => {
          window.__agentResolvers[0]({ok: true, json: async () => ({content: "stale", html: "<p>stale</p>"})});
          window.__agentResolvers[1]({ok: true, json: async () => ({content: "current", html: "<p>current</p>"})});
        }""")
        self.page.wait_for_function(
            "() => document.getElementById('config-agents-content').textContent === 'current'")
        loaded = self.page.evaluate("""() => ({
          open: document.getElementById("config-dialog").open,
          expanded: document.getElementById("config-open").getAttribute("aria-expanded"),
          focus: document.activeElement.id,
          content: document.getElementById("config-agents-content").textContent,
          requests: window.__agentRequests,
        })""")
        self.assertEqual(loaded, {"open": True, "expanded": "true",
                                  "focus": "config-close", "content": "current",
                                  "requests": 2})
        self.page.keyboard.press("Escape")
        self.page.wait_for_function("""() => {
          return !document.getElementById("config-dialog").open
            && document.getElementById("config-open").getAttribute("aria-expanded") === "false"
            && document.activeElement.id === "config-open";
        }""")
        closed = self.page.evaluate("""() => ({
          open: document.getElementById("config-dialog").open,
          expanded: document.getElementById("config-open").getAttribute("aria-expanded"),
          focus: document.activeElement.id,
        })""")
        self.assertEqual(closed, {"open": False, "expanded": "false",
                                  "focus": "config-open"})

    def test_config_dialog_fits_light_dark_and_coarse_narrow_layouts(self):
        content = "# Global AGENTS.md\n\n" + "default line\n" * 90
        desktop = {}
        for scheme in ("light", "dark"):
            self.page.emulate_media(color_scheme=scheme)
            self.stub_config_fetch(self.page, content)
            self.page.locator("#config-open").click()
            self.page.wait_for_function(
                "document.getElementById('config-agents-content').textContent.includes('default line')")
            desktop[scheme] = self.page.evaluate("""() => {
              const dialog = document.getElementById("config-dialog");
              const button = document.getElementById("config-open");
              const pre = document.getElementById("config-agents-content");
              const box = dialog.getBoundingClientRect();
              const target = button.getBoundingClientRect();
              return {
                inside: box.left >= 0 && box.top >= 0
                  && box.right <= window.innerWidth + 1 && box.bottom <= window.innerHeight + 1,
                overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
                buttonSize: [target.width, target.height],
              };
            }""")
            self.page.keyboard.press("Escape")
        for scheme in ("light", "dark"):
            self.assertTrue(desktop[scheme]["inside"])
            self.assertFalse(desktop[scheme]["overflow"])

        coarse = self.browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True)
        try:
            self.load_app(coarse)
            self.stub_config_fetch(coarse, content)
            coarse.locator("#config-open").tap()
            coarse.wait_for_function(
                "document.getElementById('config-agents-content').textContent.includes('default line') && document.getElementById('config-dialog').getAnimations().length === 0")
            narrow = coarse.evaluate("""() => {
              const dialog = document.getElementById("config-dialog");
              const button = document.getElementById("config-open");
              const pre = document.getElementById("config-agents-content");
              const box = dialog.getBoundingClientRect();
              const target = button.getBoundingClientRect();
              return {
                inside: box.left >= 0 && box.top >= 0
                  && box.right <= window.innerWidth + 1 && box.bottom <= window.innerHeight + 1,
                overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
                buttonSize: [target.width, target.height],
                scrollable: pre.scrollHeight > pre.clientHeight,
                closeSize: (() => {
                  const close = document.getElementById("config-close").getBoundingClientRect();
                  return [close.width, close.height];
                })(),
              };
            }""")
            self.assertTrue(narrow["inside"])
            self.assertFalse(narrow["overflow"])
            self.assertGreaterEqual(narrow["buttonSize"][1], 44)
            self.assertGreaterEqual(narrow["closeSize"][1], 44)
            self.assertTrue(narrow["scrollable"])
            coarse.keyboard.press("Escape")
            coarse.wait_for_function("!document.getElementById('config-dialog').open")
            self.assertEqual(coarse.evaluate("document.activeElement.id"), "config-open")
        finally:
            coarse.close()

    def test_served_app_uses_production_headers_and_fixed_agents_endpoint(self):
        from symphony.__main__ import CONTENT_SECURITY_POLICY

        content = (Path(__file__).resolve().parents[1] / "agents/AGENTS.md").read_text()
        static = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/app.js": ("app.js", "application/javascript; charset=utf-8"),
            "/issue.js": ("issue.js", "application/javascript; charset=utf-8"),
            "/panes.js": ("panes.js", "application/javascript; charset=utf-8"),
            "/style.css": ("style.css", "text/css; charset=utf-8"),
            "/favicon.ico": ("favicon.ico", "image/vnd.microsoft.icon"),
        }

        class Handler(BaseHTTPRequestHandler):
            mode = "ok"
            state_requests = 0

            def log_message(self, *_):
                pass

            def respond(self, body, content_type, status=200):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = urlsplit(self.path).path
                if path in static:
                    name, content_type = static[path]
                    self.respond((ROOT / name).read_bytes(), content_type)
                elif path == "/api/config":
                    self.respond(json.dumps({
                        "opencodeGo": {"configured": False, "malformed": False, "busy": False},
                        "antigravity": {"signedIn": True, "account": {"type": "antigravity"}, "login": None, "busy": False},
                    }).encode(), "application/json; charset=utf-8")
                elif path == "/api/agents":
                    if type(self).mode == "error":
                        self.respond(json.dumps({"error": "Fixture read failed."}).encode(),
                                     "application/json; charset=utf-8", 503)
                    else:
                        body = "" if type(self).mode == "empty" else content
                        self.respond(json.dumps({"content": body, "html": markdown(body) if body else ""}).encode(),
                                     "application/json; charset=utf-8")
                elif path == "/api/state":
                    type(self).state_requests += 1
                    self.respond(json.dumps({
                        "messages": [], "busy": False, "canInterrupt": False,
                        "stream": "", "streamHtml": "", "tasks": [], "signedIn": True,
                        "login": None, "paused": "", "view": "", "coordinator": {},
                        "issueError": "", "updateAvailable": False, "draining": False,
                    }).encode(), "application/json; charset=utf-8")
                else:
                    self.respond(b'{"error":"Not found."}',
                                 "application/json; charset=utf-8", 404)

        def wait_until(predicate, timeout=5):
            deadline = time.time() + timeout
            while time.time() < deadline:
                if predicate():
                    return True
                time.sleep(.05)
            return False

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/"
        page = self.browser.new_page(viewport={"width": 1200, "height": 800})
        self.addCleanup(page.close)
        page.goto(url, wait_until="load")
        page.wait_for_selector("#config-open")
        self.assertTrue(wait_until(lambda: Handler.state_requests > 0))
        page.fill("#message", "Unsent served draft")
        page.evaluate("""() => {
          attachImage(new File([new Uint8Array([1, 2, 3])], "draft.png",
            {type: "image/png"}));
        }""")

        page.locator("#config-open").focus()
        page.keyboard.press("Enter")
        self.assertTrue(wait_until(lambda: page.evaluate(
            "() => document.getElementById('config-dialog').open")))
        self.assertTrue(wait_until(lambda: page.evaluate(
            "() => document.getElementById('config-agents-content').querySelector('h1')?.textContent")
            == "Symphony global AGENTS.md"))
        before = Handler.state_requests
        self.assertTrue(wait_until(lambda: Handler.state_requests > before, timeout=4))
        state = page.evaluate("""() => {
          const dialog = document.getElementById("config-dialog");
          const pre = document.getElementById("config-agents-content");
          const box = dialog.getBoundingClientRect();
          return {
            open: dialog.open,
            script: pre.querySelector("script") !== null,
            emphasis: pre.querySelector("em") !== null,
            selectable: getComputedStyle(pre).userSelect,
            overflow: getComputedStyle(pre).overflowY,
            inside: box.left >= 0 && box.top >= 0
              && box.right <= window.innerWidth + 1
              && box.bottom <= window.innerHeight + 1,
            horizontalOverflow: document.documentElement.scrollWidth
              > window.innerWidth + 1,
            draft: document.getElementById("message").value,
            images: pendingImages.length,
          };
        }""")
        self.assertEqual(state, {
            "open": True, "script": False, "emphasis": False,
            "selectable": "text", "overflow": "auto", "inside": True,
            "horizontalOverflow": False, "draft": "Unsent served draft", "images": 1,
        })
        page.keyboard.press("Escape")
        self.assertTrue(wait_until(lambda: not page.evaluate(
            "() => document.getElementById('config-dialog').open")))
        self.assertEqual(page.evaluate("() => document.activeElement.id"), "config-open")

        Handler.mode = "error"
        page.locator("#config-open").click()
        self.assertTrue(wait_until(lambda: "Fixture read failed." in page.evaluate(
            "() => document.getElementById('config-agents-status').textContent")))
        error = page.evaluate("""() => ({
          content: document.getElementById("config-agents-content").textContent,
          draft: document.getElementById("message").value,
        })""")
        self.assertEqual(error, {"content": "", "draft": "Unsent served draft"})
        page.keyboard.press("Escape")

        Handler.mode = "empty"
        page.locator("#config-open").click()
        self.assertTrue(wait_until(lambda: "No global defaults" in page.evaluate(
            "() => document.getElementById('config-agents-status').textContent")))
        self.assertEqual(page.evaluate(
            "() => document.getElementById('config-agents-content').textContent"), "")
        page.keyboard.press("Escape")

        Handler.mode = "ok"
        fixed = page.evaluate("""async () => {
          const same = await fetch("/api/agents?path=/etc/passwd");
          const body = await same.json();
          const rejected = await fetch("/api/agents/../../etc/passwd");
          return {sameStatus: same.status, sameContent: body.content,
                  rejectedStatus: rejected.status};
        }""")
        self.assertEqual(fixed, {"sameStatus": 200, "sameContent": content,
                                 "rejectedStatus": 404})

        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme)
            page.locator("#config-open").click()
            self.assertTrue(wait_until(lambda: page.evaluate(
                "() => document.getElementById('config-dialog').open")))
            self.assertTrue(page.evaluate("""() => {
              const box = document.getElementById("config-dialog").getBoundingClientRect();
              return box.left >= 0 && box.top >= 0
                && box.right <= window.innerWidth + 1
                && box.bottom <= window.innerHeight + 1;
            }"""))
            page.keyboard.press("Escape")

        coarse = self.browser.new_page(
            viewport={"width": 390, "height": 844}, has_touch=True)
        try:
            coarse.emulate_media(color_scheme="dark")
            coarse.goto(url, wait_until="load")
            coarse.wait_for_selector("#config-open")
            coarse.locator("#config-open").tap()
            self.assertTrue(wait_until(lambda: coarse.evaluate(
                "() => document.getElementById('config-dialog').open && document.getElementById('config-dialog').getAnimations().length === 0")))
            narrow = coarse.evaluate("""() => {
              const box = document.getElementById("config-dialog").getBoundingClientRect();
              return {
                inside: box.left >= 0 && box.top >= 0
                  && box.right <= window.innerWidth + 1
                  && box.bottom <= window.innerHeight + 1,
                overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
                buttonHeight: document.getElementById("config-open")
                  .getBoundingClientRect().height,
                closeHeight: document.getElementById("config-close")
                  .getBoundingClientRect().height,
              };
            }""")
            self.assertTrue(narrow["inside"])
            self.assertFalse(narrow["overflow"])
            self.assertGreaterEqual(narrow["buttonHeight"], 44)
            self.assertGreaterEqual(narrow["closeHeight"], 44)
        finally:
            coarse.close()

    def test_config_dialog_manages_opencode_go_and_antigravity_accounts(self):
        self.page.fill("#message", "Keep composer draft")
        self.page.evaluate("""() => {
          window.__cfg = {
            opencodeGo: {configured: false, malformed: false, busy: false},
            antigravity: {signedIn: false, account: {}, accounts: [], login: null, busy: false},
          };
          window.__cfgPosts = [];
          window.__failNextKey = true;
          window.fetch = async (path, options = {}) => {
            if (path === "/api/agents") return {ok: true, json: async () => ({content: "global rules"})};
            if (path === "/api/config") {
              if ((options.method || "GET") === "POST") {
                const body = JSON.parse(options.body);
                window.__cfgPosts.push(body);
                if (body.action === "set_opencode_key") {
                  if (window.__failNextKey) {
                    window.__failNextKey = false;
                    return {ok: false, json: async () => ({error: "Rejected key."})};
                  }
                  window.__cfg.opencodeGo.configured = true;
                } else if (body.action === "clear_opencode_key") {
                  window.__cfg.opencodeGo.configured = false;
                } else if (body.action === "antigravity_login") {
                  window.__cfg.antigravity.login = {url: "https://accounts.google.com/o/oauth2/auth?fixture=1"};
                } else if (body.action === "antigravity_complete_login") {
                  window.__cfg.antigravity.login = null;
                  window.__cfg.antigravity.signedIn = true;
                  const accounts = window.__cfg.antigravity.accounts;
                  accounts.forEach((account) => { account.active = false; });
                  const account = {id: body.code, email: body.code, active: true, rateLimits: {
                    "5h": {left: 75}, weekly: {left: 90},
                  }};
                  accounts.push(account);
                  window.__cfg.antigravity.account = {type: "antigravity", email: account.email};
                } else if (body.action === "antigravity_cancel_login") {
                  window.__cfg.antigravity.login = null;
                } else if (body.action === "antigravity_select_account") {
                  window.__cfg.antigravity.accounts.forEach((account) => {
                    account.active = account.id === body.accountId;
                    if (account.active) window.__cfg.antigravity.account = {email: account.email, label: account.label || account.email};
                  });
                } else if (body.action === "antigravity_rename_account") {
                  window.__cfg.antigravity.accounts.forEach((account) => {
                    if (account.id === body.accountId) {
                      account.name = body.name.trim();
                      account.label = account.name || account.email;
                      if (account.active) window.__cfg.antigravity.account = {email: account.email, name: account.name, label: account.label};
                    }
                  });
                } else if (body.action === "antigravity_logout") {
                  const accounts = window.__cfg.antigravity.accounts.filter((account) => !account.active);
                  window.__cfg.antigravity.accounts = accounts;
                  window.__cfg.antigravity.signedIn = accounts.length > 0;
                  if (accounts.length) accounts[0].active = true;
                  window.__cfg.antigravity.account = accounts.length ? {email: accounts[0].email} : {};
                }
                return {ok: true, json: async () => window.__cfg};
              }
              return {ok: true, json: async () => window.__cfg};
            }
            return {ok: true, json: async () => ({
              messages: [], busy: false, canInterrupt: false, stream: "", streamHtml: "",
              tasks: [], signedIn: window.__cfg.antigravity.signedIn, login: window.__cfg.antigravity.login,
              paused: "", view: "", coordinator: {}, issueError: "", updateAvailable: false, draining: false,
            })};
          };
        }""")
        self.page.locator("#config-open").click()
        self.page.wait_for_function(
            "document.getElementById('config-opencode-status').textContent.includes('Not configured.')")
        self.page.fill("#config-opencode-key", "canary-bad")
        self.page.locator("#config-opencode-save").click()
        self.page.wait_for_function(
            "document.getElementById('config-opencode-feedback').textContent.includes('Rejected key.')")
        self.assertEqual(self.page.input_value("#config-opencode-key"), "canary-bad")
        self.page.fill("#config-opencode-key", "canary-good")
        self.page.locator("#config-opencode-save").click()
        self.page.wait_for_function(
            "document.getElementById('config-opencode-status').textContent.includes('API key configured on PVC.')")
        self.assertEqual(self.page.input_value("#config-opencode-key"), "")
        self.page.locator("#config-antigravity-signin").click()
        self.page.wait_for_function(
            "document.getElementById('config-antigravity-login').hidden === false")
        self.page.locator("#config-antigravity-cancel").click()
        self.page.wait_for_function(
            "document.getElementById('config-antigravity-login').hidden === true")
        for email in ("one@example.test", "two@example.test"):
            self.page.locator("#config-antigravity-signin").click(timeout=3000)
            self.page.fill("#config-antigravity-code", email, timeout=3000)
            self.page.locator("#config-antigravity-submit").click(timeout=3000)
            self.page.wait_for_function(
                "email => document.getElementById('config-antigravity-details').textContent.includes(email)",
                arg=email, timeout=3000,
            )
        self.assertEqual(self.page.locator("#config-antigravity-accounts option").count(), 2)
        self.assertIn("5h 75%", self.page.locator("#config-antigravity-accounts").text_content())
        self.page.locator("#config-antigravity-accounts").select_option("one@example.test", timeout=3000)
        self.page.wait_for_function(
            "window.__cfg.antigravity.account.email === 'one@example.test'", timeout=3000)
        self.assertEqual(self.page.evaluate("window.__cfgPosts.at(-1)"), {
            "action": "antigravity_select_account", "accountId": "one@example.test",
        })
        self.page.fill("#config-antigravity-name", "Work Account", timeout=3000)
        self.page.locator("#config-antigravity-rename").click(timeout=3000)
        self.page.wait_for_function(
            "document.getElementById('config-antigravity-accounts').textContent.includes('Work Account')",
            timeout=3000,
        )
        self.assertEqual(self.page.evaluate("window.__cfgPosts.at(-1)"), {
            "action": "antigravity_rename_account", "accountId": "one@example.test", "name": "Work Account",
        })
        self.page.evaluate("window.__cfg.antigravity.busy = true; configData = window.__cfg; renderConfigProviders();")
        # Dropdown and Add account stay usable while active account removal waits for idle.
        self.assertFalse(self.page.locator("#config-antigravity-accounts").is_disabled())
        self.assertFalse(self.page.locator("#config-antigravity-signin").is_disabled())
        self.assertTrue(self.page.locator("#config-antigravity-signout").is_disabled())
        self.page.evaluate("window.__cfg.antigravity.busy = false; renderConfigProviders();")
        self.assertFalse(self.page.locator("#config-antigravity-signout").is_disabled())
        self.page.locator("#config-antigravity-signout").click(timeout=3000)
        self.page.wait_for_function("window.__cfg.antigravity.accounts.length === 1", timeout=3000)
        self.assertEqual(self.page.locator("#config-antigravity-accounts").input_value(), "two@example.test")
        self.page.keyboard.press("Escape")
        self.assertEqual(self.page.input_value("#message"), "Keep composer draft")


    def test_per_repo_chat_isolation_scroll_and_unread_chip_dots(self):
        self.page.evaluate("""() => {
          const projects = [
            {id: "proj-a", name: "Repo A", icon: "", repo: "owner/a", issues: []},
            {id: "proj-b", name: "Repo B", icon: "", repo: "owner/b", issues: []},
            {id: "proj-b2", name: "Repo B Two", icon: "", repo: "owner/b", issues: []},
          ];
          window.__repoChats = {
            "owner/a": Array.from({length: 30}, (_, i) => ({
              id: i + 1, role: "user", text: "Message A" + (i + 1) + "\\nline\\nline", images: [], repo: "owner/a",
            })),
            "owner/b": [{id: 100, role: "assistant", text: "Hello B", html: "<p>Hello B</p>", images: [], repo: "owner/b"}],
          };
          window.__repoActivity = {"owner/a": 30, "owner/b": 100};
          window.fetch = async (path) => {
            const url = new URL(path, "https://example.test");
            const proj = url.searchParams.get("project") || "proj-a";
            const after = Number(url.searchParams.get("after") || "0");
            const repo = proj === "proj-a" ? "owner/a" : "owner/b";
            const msgs = (window.__repoChats[repo] || []).filter((m) => m.id > after);
            return {ok: true, json: async () => ({
              messages: msgs, busy: false, canInterrupt: false, stream: "", streamHtml: "",
              tasks: [], signedIn: true, login: null, paused: "", view: "proj-a",
              repo, repoActivity: {...window.__repoActivity}, coordinator: {}, issueError: "",
              updateAvailable: false, draining: false, projects, issueRevision: "rev1",
            })};
          };
        }""")
        self.page.evaluate("async () => { await poll(); flushChat(); }")
        self.assertEqual(self.page.evaluate("""() => ({
          selected, selectedRepo,
          msgs: document.querySelectorAll("#messages .message").length,
          unreadA: document.querySelector('[data-project="proj-a"]').hasAttribute("data-unread"),
          unreadB: document.querySelector('[data-project="proj-b"]').hasAttribute("data-unread"),
        })"""), {"selected": "proj-a", "selectedRepo": "owner/a", "msgs": 30, "unreadA": False, "unreadB": False})

        # Scroll repo A partway up, switch to repo B, verify repo B chat + /new command suggestion.
        self.page.evaluate("() => { chatLog.scrollTop = 120; }")
        self.page.locator("#sleeping-projects-toggle").click(timeout=3000)
        self.page.locator('[data-project="proj-b"]').click(timeout=3000)
        self.page.wait_for_function("document.querySelectorAll('#messages .message').length === 1")
        self.assertEqual(self.page.evaluate("""() => ({
          selected, selectedRepo,
          firstText: document.querySelector("#messages .message-text").textContent,
        })"""), {"selected": "proj-b", "selectedRepo": "owner/b", "firstText": "Hello B"})

        # Switching to proj-b2 (same repo owner/b) keeps chat intact.
        self.page.locator('[data-project="proj-b2"]').click()
        self.assertEqual(self.page.evaluate("() => document.querySelectorAll('#messages .message').length"), 1)

        # New activity in owner/a marks proj-a chip unread while viewing owner/b.
        self.page.evaluate("""async () => {
          window.__repoChats["owner/a"].push({id: 101, role: "worker", text: "KIAN-1 · Review", images: [], repo: "owner/a"});
          window.__repoActivity["owner/a"] = 101;
          await poll();
        }""")
        self.assertTrue(self.page.locator('[data-project="proj-a"]').evaluate("n => n.hasAttribute('data-unread')"))

        # Selecting proj-a clears unread dot, fetches owner/a messages, and restores scrollTop.
        self.page.locator('[data-project="proj-a"]').click()
        self.page.wait_for_function("document.querySelectorAll('#messages .message').length === 31")
        self.assertEqual(self.page.evaluate("""() => ({
          unreadA: document.querySelector('[data-project="proj-a"]').hasAttribute("data-unread"),
          scrollTop: chatLog.scrollTop,
          commands: (messageField.value = "/", matchingCommands().map(c => c[0])),
        })"""), {
            "unreadA": False, "scrollTop": 120,
            "commands": ["/run ", "/preview ", "/stats", "/model ", "/new", "/compact", "/status", "/mcp",
                         "/thinking", "/show-thinking", "/show-tools", "/interrupt", "/login", "/continue", "/retry "],
        })

    def test_reopening_repo_file_dialog_clears_the_close_animation(self):
        self.page.evaluate("""() => {
          window.fetch = async (path) => ({
            ok: true, json: async () => path.startsWith("/api/repo-file?")
              ? {path: "Guide.md", text: "# Guide", kind: "markdown", html: "<h1 id='guide'>Guide</h1>",
                 outline: [{label: "Guide", id: "guide"}]} : {},
          });
          insertMessage({id: 1, role: "assistant",
            html: `<p><a href="#" data-file-repo="owner/a" data-repo-file="Guide.md">Guide</a></p>`});
        }""")
        link = self.page.get_by_role("link", name="Guide", exact=True)
        dialog = self.page.locator("#repo-file-dialog[open]")
        for _ in range(2):
            link.click()
            dialog.get_by_role("heading", name="Contents").wait_for(timeout=2000)
            self.page.wait_for_function("""() => {
              const dialog = document.querySelector("#repo-file-dialog[open]");
              return dialog?.matches(":modal") && getComputedStyle(dialog).opacity === "1"
                && !dialog.getAnimations().some(animation => animation.playState === "running");
            }""", timeout=2000)
            self.page.keyboard.press("Escape")
            dialog.wait_for(state="detached", timeout=2000)

    def test_plan_proposal_accept_button_in_chat_and_card_details(self):
        hash1 = "1" * 64
        hash2 = "2" * 64
        self.page.evaluate("""({hash1, hash2}) => {
          window.__approveCalls = [];
          window.__failApproveOnce = true;
          const projects = [{
            id: "proj-a", name: "Repo A", icon: "", repo: "owner/a",
            issues: [{
              identifier: "KIAN-50", title: "Accept card", url: "https://example.test/50",
              state: {name: "Backlog", type: "backlog", color: "#999"},
              priority: 2, priorityLabel: "High", estimate: 2, dueDate: null,
              labels: [{name: "Preview", color: "#7893a0"}], plan: "### Plan v2",
              planHtml: "<p>Plan v2</p>", planHash: hash2,
            }],
          }];
          window.fetch = async (path, options = {}) => {
            if (path === "/api/approve") {
              const body = JSON.parse(options.body);
              window.__approveCalls.push(body);
              if (window.__failApproveOnce) {
                window.__failApproveOnce = false;
                return {ok: false, json: async () => ({error: "Plan hash changed."})};
              }
              return {ok: true, json: async () => ({approved: body.issue, repo: "owner/a"})};
            }
            return {ok: true, json: async () => ({
              messages: [
                {id: 1, role: "system", text: "Proposed plan v1", images: [], repo: "owner/a",
                 meta: {kind: "plan_proposal", issue: "KIAN-50", title: "Accept card", planHash: hash1}},
                {id: 2, role: "system", text: "Proposed plan v2", images: [], repo: "owner/a",
                 meta: {kind: "plan_proposal", issue: "KIAN-50", title: "Accept card", planHash: hash2}},
                {id: 3, role: "assistant", text: "Follow-up after the plan.", html: "<p>Follow-up after the plan.</p>",
                 images: [], repo: "owner/a"},
              ],
              busy: false, canInterrupt: false, stream: "", streamHtml: "", tasks: [],
              signedIn: true, login: null, paused: "", view: "proj-a", repo: "owner/a",
              repoActivity: {"owner/a": 3}, coordinator: {}, issueError: "",
              updateAvailable: false, draining: false, projects, issueRevision: "rev-approve",
            })};
          };
        }""", {"hash1": hash1, "hash2": hash2})
        self.page.evaluate("async () => { await poll(); flushChat(); }")
        self.page.locator("#backlog .plan-accept-button").wait_for(state="attached", timeout=2000)
        pending_btn = self.page.locator("#pending-plan-actions .plan-accept-button")
        pending_btn.wait_for(state="visible", timeout=2000)
        inline_btns = self.page.locator("#messages .plan-accept-button")
        self.assertEqual(inline_btns.nth(0).text_content(), "Superseded")
        self.assertTrue(inline_btns.nth(0).is_disabled())
        self.assertEqual(inline_btns.nth(1).text_content(), "Accept plan for KIAN-50")
        self.assertEqual(self.page.locator("#backlog .plan-accept-button").text_content(), "Accept plan for KIAN-50")
        self.assertEqual(pending_btn.text_content(), "Accept plan for KIAN-50")
        pending_btn.hover()
        popup = self.page.locator("#plan-card-popup")
        popup.wait_for(state="visible", timeout=2000)
        self.assertEqual(popup.locator(".issue-card-row").inner_text(),
                         self.page.locator("#backlog .issue-card-row").inner_text())
        self.page.keyboard.press("Escape")
        popup.wait_for(state="detached", timeout=2000)
        self.page.locator("#plan-summary-KIAN-50").click()
        self.page.locator("#backlog .plan-accept-button").hover()
        self.assertEqual(popup.count(), 0)
        pending_btn.hover()
        popup.wait_for(state="visible", timeout=2000)
        self.page.locator("#chat-log").dispatch_event("scroll")
        popup.wait_for(state="detached", timeout=2000)
        self.page.mouse.move(0, 0)
        pending_btn.focus()
        popup.locator(".issue-preview").click()
        self.assertTrue(self.page.locator("#issue-dialog").is_visible())
        self.assertEqual(popup.count(), 0)
        self.page.locator("#issue-close").click()
        inline_preview = self.page.locator("#messages .plan-preview-input:visible")
        pending_preview = self.page.locator("#pending-plan-actions .plan-preview-input")
        card_preview = self.page.locator("#backlog .plan-preview-input")
        for toggle in (inline_preview, pending_preview, card_preview):
            self.assertTrue(toggle.is_checked())
        card_preview.uncheck()
        for toggle in (inline_preview, pending_preview, card_preview):
            self.assertFalse(toggle.is_checked())
        self.assertEqual(self.page.locator(".plan-dispatch-option").count(), 0)
        # The trailing button shares errors with the inline button and retries after a failure.
        pending_btn.click()
        self.page.wait_for_function(
            "document.querySelectorAll('#messages .plan-accept-error')[1].textContent.includes('Plan hash changed.')")
        self.page.wait_for_function(
            "document.querySelector('#pending-plan-actions .plan-accept-error').textContent.includes('Plan hash changed.')")
        self.assertFalse(pending_btn.is_disabled())
        self.assertFalse(pending_preview.is_checked())
        self.assertEqual(pending_btn.text_content(), "Accept plan for KIAN-50")
        pending_btn.click()
        self.page.wait_for_function(
            "document.querySelectorAll('#messages .plan-accept-button')[1].textContent === 'Approved'")
        self.assertEqual(inline_btns.nth(0).text_content(), "Approved")
        self.assertEqual(self.page.locator("#backlog .plan-accept-button").text_content(), "Approved")
        self.assertTrue(self.page.locator("#backlog .plan-accept-button").is_disabled())
        self.assertTrue(self.page.locator("#pending-plan-actions").is_hidden())
        self.assertEqual(self.page.locator("#pending-plan-actions .plan-accept-button").count(), 0)
        self.assertEqual(self.page.evaluate("window.__approveCalls"), [
            {"issue": "KIAN-50", "planHash": hash2, "preview": False},
            {"issue": "KIAN-50", "planHash": hash2, "preview": False},
        ])

    def test_plan_batch_preserves_draft_and_paused_plan_can_be_resumed(self):
        issue = self.issue("KIAN-50", plan="Implement", planHtml="<p>Implement</p>", planHash="a" * 64)
        self.page.evaluate("""({issue, candidates}) => {
          window.planRequests = [];
          window.fetch = async (path, options) => {
            const body = JSON.parse(options.body);
            window.planRequests.push({path, body});
            return {ok: true, json: async () => path === "/api/chat"
              ? {message: {id: 4, role: "user", text: body.text, repo: "owner/a"}}
              : {approved: issue.identifier}};
          };
          updateProjects([{id: issue.projectId, name: "Repo", repo: "owner/a", issues: [issue, ...candidates]}], true);
          selectProject(issue.projectId);
          messageField.value = "Leave this draft intact";
          insertMessage({id: 1, role: "user", text: "Propose a plan"});
          insertMessage({id: 2, role: "system", text: "Proposed plan", meta: {
            kind: "plan_proposal", issue: issue.identifier, planHash: issue.planHash, batchIssues: ["KIAN-51", "KIAN-52"],
          }});
          insertMessage({id: 3, role: "assistant", text: "These affect the same files"});
          syncApproveButtons();
        }""", {"issue": issue, "candidates": [self.issue("KIAN-51"), self.issue("KIAN-52")]})
        button = self.page.locator("#pending-plan-actions .plan-batch-button")
        self.assertEqual(button.inner_text(), "Batch with KIAN-51, KIAN-52")
        button.hover()
        popup = self.page.locator("#plan-card-popup")
        popup.wait_for(timeout=2000)
        self.assertEqual(popup.locator(".issue-link").all_text_contents(), ["KIAN-51", "KIAN-52"])
        self.page.mouse.move(0, 0)
        popup.wait_for(state="detached", timeout=2000)
        button.click()
        self.page.wait_for_function("window.planRequests.length === 1", timeout=2000)
        posted = self.page.evaluate("window.planRequests[0]")
        self.assertEqual(posted["path"], "/api/chat")
        self.assertIn("Batch KIAN-51, KIAN-52 into KIAN-50", posted["body"]["text"])
        self.assertEqual(self.page.locator("#message").input_value(), "Leave this draft intact")
        self.assertEqual(self.page.locator(".plan-batch-button:visible").count(), 0)

        self.page.evaluate("""issue => {
          insertMessage({id: 5, role: "system", text: "Revised plan", meta: {
            kind: "plan_proposal", issue: issue.identifier, planHash: issue.planHash, preview: true,
          }});
          syncApproveButtons();
        }""", issue)
        self.assertTrue(self.page.locator("#messages .plan-preview-input:visible").is_checked())
        self.page.locator("#messages .plan-pause-button:visible").click()
        self.page.wait_for_function("window.planRequests.length === 2", timeout=2000)
        self.assertEqual(self.page.evaluate("window.planRequests[1].body"),
                         {"issue": "KIAN-50", "planHash": "a" * 64, "pause": True, "preview": True})
        self.page.evaluate("""issue => {
          heldIssues = new Set([issue.identifier]);
          updateProjects([{id: issue.projectId, name: "Repo", repo: "owner/a", issues: [
            {...issue, state: {name: "Todo", type: "unstarted"}},
          ]}], true);
        }""", issue)
        self.page.get_by_role("button", name="Resume KIAN-50").click()
        self.page.wait_for_function("window.planRequests.length === 3", timeout=2000)
        self.assertEqual(self.page.evaluate("window.planRequests[2].body"), {"issue": "KIAN-50", "action": "resume"})

    def test_collapsed_summary_starts_clipboard_write_before_the_response(self):
        self.page.evaluate("""() => {
          window.summaryWrites = [];
          window.fetch = (_path, options) => new Promise(resolve => {
            window.summaryRequest = JSON.parse(options.body);
            window.finishSummary = () => resolve({ok: true, json: async () => ({summary: "Old session"})});
          });
          window.ClipboardItem = class { constructor(items) { this.text = items["text/plain"]; } };
          Object.defineProperty(navigator, "clipboard", {value: {write: async ([item]) => {
            summaryWrites.push("started");
            summaryWrites.push(await (await item.text).text());
          }}});
          insertMessage({id: 1, role: "user", text: "Old question"});
          insertMessage({id: 2, role: "assistant", text: "Old answer"});
          insertMessage({id: 3, role: "system", text: "Tools updated", meta: {kind: "new_session", reason: "tools_updated"}});
        }""")
        button = self.page.locator(".session-copy-btn")
        button.click()
        self.assertEqual(self.page.evaluate("window.summaryWrites"), ["started"])
        self.assertEqual(self.page.evaluate("window.summaryRequest"), {"project": "", "startId": 1, "endId": 2})
        self.page.evaluate("window.finishSummary()")
        self.page.wait_for_function("document.querySelector('.session-copy-btn').textContent === 'Copied!'", timeout=2000)
        self.assertEqual(self.page.evaluate("window.summaryWrites"), ["started", "Old session"])

    def test_composer_summary_resets_on_project_switch(self):
        self.page.evaluate("""() => {
          window.summaryRequests = [];
          window.ClipboardItem = undefined;
          Object.defineProperty(navigator, "clipboard", {value: {
            writeText: async () => { throw Error("Clipboard denied"); },
          }});
          window.fetch = (_path, options) => new Promise(resolve => {
            summaryRequests.push({
              project: JSON.parse(options.body).project,
              finish: () => resolve({ok: true, json: async () => ({summary: "Generated summary"})}),
            });
          });
          selectProject("project-a");
        }""")
        button = self.page.locator("#copy-context-btn")
        button.click()
        self.page.evaluate("summaryRequests[0].finish()")
        self.page.wait_for_function("document.getElementById('copy-context-btn').textContent === 'Copy generated summary'",
                                    timeout=2000)

        self.page.evaluate('selectProject("project-b")')
        self.assertEqual(button.text_content(), "Copy summary")
        self.assertNotIn("Clipboard denied", button.get_attribute("title"))
        button.click()
        self.assertEqual(self.page.evaluate("summaryRequests.map(request => request.project)"), ["project-a", "project-b"])
        self.page.evaluate("""async () => {
          selectProject("project-a");
          summaryRequests[1].finish();
          await new Promise(requestAnimationFrame);
        }""")
        self.assertEqual(button.text_content(), "Copy summary")
        self.assertTrue(button.is_enabled())

    def test_previous_summary_shows_progress_and_reports_unavailable(self):
        page = self.page
        page.evaluate("""() => {
          window.summaryPayloads = [];
          window.fetch = async (_path, options) => {
            summaryPayloads.push(JSON.parse(options.body));
            return new Promise(resolve => {
              window.finishSummary = () => resolve({ok: true, json: async () => ({status: "unavailable"})});
            });
          };
          insertMessage({id: 5, role: "user", text: "Old question"});
          insertMessage({id: 6, role: "system", text: "Context compacted", meta: {kind: "new_session", reason: "compaction"}});
        }""")
        button = page.locator(".session-copy-btn")
        button.click(timeout=3000)
        page.get_by_role("button", name="Summarizing…").wait_for(timeout=2000)
        self.assertTrue(button.is_disabled())
        page.evaluate("finishSummary()")
        page.get_by_role("button", name="Summary unavailable").wait_for(timeout=2000)
        self.assertTrue(button.is_enabled())
        self.assertEqual(page.evaluate("window.summaryPayloads"), [{"project": "", "startId": 5, "endId": 5}])
        self.assertFalse(page.locator(".session-collapse").evaluate("node => node.open"))

    def test_composer_summary_clipboard_retry_expires_when_a_new_message_arrives(self):
        page = self.page
        page.evaluate("""() => {
          window.summaryFetches = 0;
          window.ClipboardItem = undefined;
          Object.defineProperty(navigator, "clipboard", {value: {
            writeText: async () => { throw Error("Clipboard denied"); },
          }});
          window.fetch = async () => {
            summaryFetches += 1;
            return {ok: true, json: async () => ({status: "ready", summary: "Cached summary", endId: summaryFetches})};
          };
          insertMessage({id: 1, role: "user", text: "First"});
        }""")
        button = page.locator("#copy-context-btn")
        button.click(timeout=3000)
        page.get_by_role("button", name="Copy generated summary").wait_for(timeout=2000)
        button.click(timeout=3000)
        self.assertEqual(page.evaluate("window.summaryFetches"), 1)
        page.evaluate('insertMessage({id: 2, role: "assistant", text: "New message"})')
        self.assertEqual(button.text_content(), "Copy summary")
        button.click(timeout=3000)
        self.assertEqual(page.evaluate("window.summaryFetches"), 2)

    def test_repo_prompt_buttons_render_per_repo_and_prepend_on_submit(self):
        self.page.evaluate("""() => {
          window.__postedTexts = [];
          const projects = [
            {id: "proj-a", name: "Repo A", icon: "", repo: "owner/a", issues: []},
            {id: "proj-b", name: "Repo B", icon: "", repo: "owner/b", issues: []},
          ];
          const buttonsByRepo = {
            "owner/a": [
              {repo: "owner/a", label: "Idle note", prompt: "[Keep idle]", mode: "attach"},
              {repo: "owner/a", label: "Quick ping", prompt: "Ping", mode: "send"},
            ],
            "owner/b": [{repo: "owner/b", label: "Only B", prompt: "B prompt", mode: "attach"}],
          };
          window.fetch = async (path, options = {}) => {
            if (path === "/api/chat") {
              const body = JSON.parse(options.body);
              window.__postedTexts.push(body.text);
              return {ok: true, json: async () => ({message: {id: window.__postedTexts.length, role: "user", text: body.text, images: []}})};
            }
            const url = new URL(path, "https://example.test");
            const proj = url.searchParams.get("project") || "proj-a";
            const repo = proj === "proj-a" ? "owner/a" : "owner/b";
            return {ok: true, json: async () => ({
              messages: [], busy: false, canInterrupt: false, stream: "", streamHtml: "",
              tasks: [], signedIn: true, login: null, paused: "", view: "proj-a",
              repo, repoActivity: {}, buttons: buttonsByRepo[repo] || [],
              coordinator: {}, issueError: "", updateAvailable: false, draining: false,
              projects, issueRevision: "rev-btn",
            })};
          };
        }""")
        self.page.evaluate("async () => { await poll(); }")
        self.page.locator(".repo-prompt-button").first.wait_for(state="visible")
        self.assertEqual(
            [btn.text_content() for btn in self.page.locator(".repo-prompt-button").all()],
            ["Idle note", "Quick ping"],
        )
        attach_btn = self.page.locator(".repo-prompt-button").first
        attach_btn.click()
        self.assertEqual(attach_btn.get_attribute("aria-pressed"), "true")
        self.page.fill("#message", "Go ahead")
        self.page.locator("#message").press("Enter")
        self.page.wait_for_function("window.__postedTexts.length === 1")
        self.assertEqual(self.page.evaluate("() => window.__postedTexts"), ["[Keep idle]\n\nGo ahead"])
        self.assertEqual(attach_btn.get_attribute("aria-pressed"), "false")

    def test_diagram_panel_renders_outside_chat_and_reports_parse_errors(self):
        self.page.evaluate("""() => {
          window.mermaid = {
            initialize() {},
            async render(id, src) {
              if (src.includes("INVALID")) throw new Error("Parse error");
              return {svg: "<svg id='" + id + "' xmlns='http://www.w3.org/2000/svg'></svg>"};
            },
          };
          window.__diagram = {repo: "owner/a", title: "System Architecture", source: "graph LR; A-->B;", updated: 10};
          window.fetch = async () => ({ok: true, json: async () => ({
            messages: [{id: 1, role: "assistant", text: "Hi", html: "<p>Hi</p>", images: [], repo: "owner/a"}],
            busy: false, canInterrupt: false, stream: "", streamHtml: "",
            tasks: [], signedIn: true, login: null, paused: "", view: "proj-a",
            repo: "owner/a", repoActivity: {"owner/a": 1}, diagram: window.__diagram,
            coordinator: {}, issueError: "", updateAvailable: false, draining: false,
            projects: [{id: "proj-a", name: "Repo A", icon: "", repo: "owner/a", issues: []}],
            issueRevision: "rev-diag",
          })});
        }""")
        self.page.evaluate("async () => { await poll(); }")
        self.page.locator("#diagram-panel .diagram-svg").wait_for(state="visible")
        self.assertEqual(self.page.locator("#diagram-title").text_content(), "System Architecture")
        self.assertEqual(self.page.locator("#messages .diagram-panel").count(), 0)
        self.page.evaluate("""async () => {
          window.__diagram = {repo: "owner/a", title: "Bad", source: "INVALID", updated: 11};
          await poll();
        }""")
        self.page.wait_for_function(
            "document.getElementById('diagram-error').textContent.includes('Parse error')")
        self.assertFalse(self.page.locator("#diagram-error").is_hidden())
        self.assertEqual(self.page.locator("#diagram-canvas .diagram-svg").count(), 0)

    def test_all_repositories_status_symbols_paused_section_and_image_modal(self):
        self.page.evaluate("""() => {
          const projects = [
            {id: "proj-a", name: "Repo A", icon: "", repo: "owner/a", status: {name: "In Progress", type: "started", color: "#f2c94c"}, issues: [
              {identifier: "KIAN-1", title: "Alpha", url: "https://example.test/1", state: {name: "Backlog", type: "backlog", color: "#999"}, priority: 2, priorityLabel: "High", estimate: 2, dueDate: null, labels: [], plan: null, planHtml: "", project: "Repo A", projectId: "proj-a"},
            ]},
            {id: "proj-paused", name: "Sleeping", icon: "", repo: "owner/p", status: {name: "Paused", type: "backlog", color: "#888"}, issues: []},
          ];
          window.chipWork = {};
          window.fetch = async (path) => {
            const url = new URL(path, "https://example.test");
            const proj = url.searchParams.get("project");
            const repo = proj === "proj-a" ? "owner/a" : proj === "proj-paused" ? "owner/p" : "";
            return {ok: true, json: async () => ({
              messages: [{id: 1, role: "system", text: "Coordinator context compacted.", images: [], repo,
                          meta: {kind: "compaction", compactionText: "Summary", compactionHtml: "<p>Summary</p>"}}],
              busy: false, canInterrupt: false, stream: "", streamHtml: "", tasks: [],
              signedIn: true, login: null, paused: "", view: "proj-a", repo, repoActivity: {},
              coordinator: {}, issueError: "", updateAvailable: false, draining: false,
              projects, issueRevision: "rev-chips", workByRepo: window.chipWork,
            })};
          };
        }""")
        self.page.evaluate("async () => { await poll(); flushChat(); }")
        self.assertEqual(self.page.locator("#project-tab-all").count(), 1)
        indicator = self.page.locator('[data-project="proj-a"] .project-status')
        self.assertEqual(indicator.text_content(), "Zzz")
        self.page.evaluate('async () => { window.chipWork = {"owner/a": "working"}; await poll(); }')
        self.assertEqual(indicator.get_attribute("data-status"), "working")
        chip = self.page.locator('[data-project="proj-a"]')
        self.assertEqual(chip.evaluate('el => getComputedStyle(el, "::before").animationName'),
                         "symphony-chip-outline")
        chip.evaluate('el => cancelElementMotion(el)')
        self.assertEqual(chip.evaluate('el => getComputedStyle(el, "::before").animationName'),
                         "symphony-chip-outline")
        self.page.emulate_media(reduced_motion="reduce")
        self.assertEqual(chip.evaluate('el => getComputedStyle(el, "::before").animationName'), "none")
        self.assertTrue(self.page.locator("#paused-projects-list").is_hidden())
        self.page.locator("#paused-projects-toggle").click()
        self.assertFalse(self.page.locator("#paused-projects-list").is_hidden())
        self.assertEqual(self.page.locator('#paused-projects-list .project-status use').get_attribute('href'),
                         "#lucide-octagon-alert")
        self.page.locator("#project-tab-all").click()
        self.page.wait_for_function("selected === ''")
        self.assertGreaterEqual(self.page.locator("#backlog .issue-project").count(), 1)

        # Compaction details start collapsed and expand on click.
        compaction = self.page.locator(".compaction-details").first
        self.assertFalse(compaction.evaluate("el => el.open"))
        compaction.locator("summary").click()
        self.assertTrue(compaction.evaluate("el => el.open"))

        # Image modal opens instead of new tab, fits viewport, and Escape closes + restores focus.
        self.page.evaluate("""() => {
          queueMessage({id: 2, role: "user", text: "Pic", images: [{name: "a.png", type: "image/png"}]});
          flushChat();
        }""")
        img_btn = self.page.locator("button.message-image").first
        img_btn.click()
        self.assertTrue(self.page.evaluate("() => document.getElementById('image-dialog').open"))
        self.page.keyboard.press("Escape")
        self.assertFalse(self.page.evaluate("() => document.getElementById('image-dialog').open"))
        self.assertTrue(self.page.evaluate("() => document.activeElement.classList.contains('message-image')"))

    def test_project_chip_disclosures_keep_attention_and_selected_sleeper_visible(self):
        self.page.evaluate("""() => {
          workByRepo = {"owner/work": "working", "owner/wait": "waiting", "owner/error": "stopped"};
          unreadRepos.add("owner/unread");
          updateProjects(["work", "wait", "error", "unread", "sleep", "nap", "paused"].map(id => ({
            id, name: id, repo: "owner/" + id, issues: [],
            status: {name: id === "paused" ? "Paused" : "Backlog"},
          })), true);
        }""")
        page = self.page
        for group, label, ids in (("sleeping", "Sleeping 2", ["sleep", "nap"]),
                                  ("paused", "Paused 1", ["paused"])):
            toggle = page.locator(f"#{group}-projects-toggle")
            caption = toggle.locator(".project-group-label")
            members = page.locator(f"#{group}-projects-list")
            self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
            self.assertEqual(toggle.get_attribute("aria-controls"), f"{group}-projects-list")
            self.assertEqual(toggle.get_attribute("aria-label"), f"Show {group} projects")
            self.assertEqual(caption.inner_text(), label)
            self.assertTrue(members.is_hidden())
            toggle.click(timeout=3000)
            self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
            self.assertEqual(toggle.get_attribute("title"), f"Hide {group} projects")
            self.assertTrue(caption.is_hidden())
            self.assertEqual(toggle.locator("svg use").get_attribute("href"), "#lucide-chevron-left")
            self.assertEqual(members.get_by_role("tab").evaluate_all("tabs => tabs.map(t => t.dataset.project)"), ids)
            toggle.click(timeout=3000)
        self.assertEqual(page.locator("#repos > .project-chip").evaluate_all("tabs => tabs.map(t => t.dataset.project)"),
                         ["", "work", "wait", "error", "unread"])

        page.evaluate('selectProject("sleep")')  # Spotlight and saved selection use this path.
        sleeping = page.locator('[data-project="sleep"]')
        self.assertTrue(sleeping.is_visible())
        self.assertEqual(sleeping.get_attribute("aria-selected"), "true")
        sleeping.press("Alt+ArrowLeft", timeout=3000)
        self.assertEqual(page.evaluate("selected"), "unread")
        self.assertEqual(page.evaluate("document.activeElement.dataset.project"), "unread")
        self.assertTrue(sleeping.is_hidden())
        page.evaluate('workByRepo["owner/sleep"] = "working"; syncProjectChipOrder()')
        self.assertTrue(sleeping.is_visible())
        self.assertEqual(sleeping.get_attribute("data-chip-group"), "active")
        self.assertEqual(page.locator("#repos .project-group-toggle").last.get_attribute("id"),
                         "paused-projects-toggle")

    def test_project_header_chevrons_stay_inline_and_chips_span_under_actions(self):
        self.page.evaluate("""() => {
          const projects = [
            ...Array.from({length: 8}, (_, i) => ({
              id: `sleep-${i}`, name: `sleeping-project-${i}`, repo: `owner/s${i}`, issues: [],
            })),
            ...Array.from({length: 3}, (_, i) => ({
              id: `paused-${i}`, name: `paused-project-${i}`, repo: `owner/p${i}`, issues: [],
              status: {name: "Paused", type: "backlog"},
            })),
          ];
          updateProjects(projects, true);
        }""")
        page = self.page
        page.locator("#sleeping-projects-toggle").click(timeout=3000)
        page.locator("#paused-projects-toggle").click(timeout=3000)
        layout = page.evaluate("""() => {
          const rect = sel => {
            const r = document.querySelector(sel).getBoundingClientRect();
            return {left: r.left, right: r.right, top: r.top, bottom: r.bottom};
          };
          const allRepos = rect('[data-project=""]');
          const sleepToggle = rect('#sleeping-projects-toggle');
          const firstSleep = rect('[data-project="sleep-0"]');
          const actions = rect('.page-header-actions');
          const row2MaxRight = Math.max(...[...document.querySelectorAll('#repos .project-chip, #repos .project-group-toggle')]
            .map(el => el.getBoundingClientRect())
            .filter(r => r.top > actions.bottom - 2)
            .map(r => r.right));
          return {allRepos, sleepToggle, firstSleep, actions, row2MaxRight};
        }""")
        self.assertLess(abs(layout["sleepToggle"]["top"] - layout["allRepos"]["top"]), 2)
        self.assertLess(abs(layout["firstSleep"]["top"] - layout["sleepToggle"]["top"]), 2)
        self.assertGreater(layout["row2MaxRight"], layout["actions"]["left"])

    def test_project_chip_drag_moves_neighbors_before_drop_and_cancels_cleanly(self):
        self.page.evaluate("""() => {
          const storage = new Map();
          Object.defineProperty(window, "localStorage", {value: {
            getItem: key => storage.get(key) || null,
            setItem: (key, value) => storage.set(key, value),
          }});
          updateProjects(["alpha", "beta", "gamma"].map(id => ({id, name: id, repo: "owner/" + id, issues: []})), true);
        }""")
        self.page.locator("#sleeping-projects-toggle").click(timeout=3000)
        alpha = self.page.locator('[data-project="alpha"]')
        beta = self.page.locator('[data-project="beta"]')
        origin = alpha.bounding_box(timeout=2000)
        neighbor = beta.bounding_box(timeout=2000)
        x, y = origin["x"] + origin["width"] / 2, origin["y"] + origin["height"] / 2
        destination = neighbor["x"] + neighbor["width"] * .75

        def drag_over_neighbor():
            self.page.mouse.move(x, y)
            self.page.mouse.down()
            self.page.mouse.move(destination, y, steps=12)
            self.page.mouse.move(destination + 1, y)
            self.page.wait_for_function(
                "document.querySelector('[data-project=beta]').style.order === '1'", timeout=2000)

        drag_over_neighbor()
        self.assertIsNone(self.page.evaluate('localStorage.getItem("symphony.projectOrder")'))
        self.page.wait_for_function(
            "x => Math.abs(document.querySelector('[data-project=beta]').getBoundingClientRect().left - x) < 1",
            arg=origin["x"], timeout=2000)
        self.page.keyboard.press("Escape")
        self.page.mouse.up()
        self.page.wait_for_function(
            "projectDrag === null && document.querySelector('[data-project=alpha]').getAnimations().length === 0",
            timeout=2000)
        self.assertEqual(beta.evaluate("el => el.style.order"), "")
        self.assertIsNone(self.page.evaluate('localStorage.getItem("symphony.projectOrder")'))

        drag_over_neighbor()
        self.page.mouse.up()
        self.assertEqual(self.page.evaluate('JSON.parse(localStorage.getItem("symphony.projectOrder"))'),
                         ["beta", "alpha", "gamma"])
        self.assertEqual(self.page.locator('#repos .project-chip').evaluate_all('tabs => tabs.map(t => t.dataset.project)'),
                         ["", "beta", "alpha", "gamma"])
        alpha.focus(timeout=2000)
        alpha.press("Shift+ArrowLeft", timeout=2000)
        self.assertEqual(self.page.evaluate('JSON.parse(localStorage.getItem("symphony.projectOrder"))'),
                         ["alpha", "beta", "gamma"])
        self.assertTrue(alpha.evaluate('el => document.activeElement === el'))

        # Mixed chip widths, bidirectional halfway swaps, vertical downward tracking lock,
        # clamping past All repositories / header right edge, normal click, and persistence across reload.
        mixed_projects = [
            {"id": "s", "name": "S", "repo": "owner/s", "issues": []},
            {"id": "wide-middle", "name": "Very Wide Middle Project", "repo": "owner/w", "issues": []},
            {"id": "end", "name": "End", "repo": "owner/e", "issues": []},
            {"id": "paused-p", "name": "Paused One", "repo": "owner/p",
             "status": {"name": "Paused", "type": "backlog"}, "issues": []},
        ]
        state_payload = {
            "messages": [], "busy": False, "canInterrupt": False, "stream": "", "streamHtml": "",
            "tasks": [], "signedIn": True, "login": None, "paused": "", "view": "", "repo": "",
            "repoActivity": {}, "coordinator": {}, "issueError": "", "updateAvailable": False,
            "draining": False, "projects": mixed_projects, "issueRevision": "rev-drag-mixed",
            "workByRepo": {"owner/s": "working", "owner/w": "working", "owner/e": "working"},
        }
        drag_page = self.browser.new_page(viewport={"width": 1200, "height": 800})
        try:
            def handle_route(route):
                url = route.request.url
                if url == "http://symphony.test/":
                    route.fulfill(status=200, content_type="text/html", body=(ROOT / "index.html").read_text())
                elif url == "http://symphony.test/style.css":
                    route.fulfill(status=200, content_type="text/css", body=(ROOT / "style.css").read_text())
                elif url == "http://symphony.test/panes.js":
                    route.fulfill(status=200, content_type="application/javascript", body=(ROOT / "panes.js").read_text())
                elif url == "http://symphony.test/app.js":
                    route.fulfill(status=200, content_type="application/javascript", body=(ROOT / "app.js").read_text())
                elif url == "http://symphony.test/issue.js":
                    route.fulfill(status=200, content_type="application/javascript", body=(ROOT / "issue.js").read_text())
                elif "/api/state" in url:
                    route.fulfill(status=200, content_type="application/json", body=json.dumps(state_payload))
                else:
                    route.fulfill(status=200, content_type="application/json", body="{}")

            drag_page.route("http://symphony.test/**", handle_route)
            drag_page.goto("http://symphony.test/", wait_until="load")
            drag_page.wait_for_selector('[data-project="wide-middle"]')

            s_chip = drag_page.locator('[data-project="s"]')
            w_chip = drag_page.locator('[data-project="wide-middle"]')
            e_chip = drag_page.locator('[data-project="end"]')
            self.assertIsNone(s_chip.get_attribute("draggable"))

            # Normal click (<5px) selects project cleanly without dragging.
            s_chip.click(timeout=2000)
            drag_page.wait_for_function("selected === 's'", timeout=2000)

            s_box = s_chip.bounding_box(timeout=2000)
            w_box = w_chip.bounding_box(timeout=2000)
            sx = s_box["x"] + s_box["width"] / 2
            sy = s_box["y"] + s_box["height"] / 2
            w_mid = w_box["x"] + w_box["width"] / 2

            # Drag narrow chip 's' across 'wide-middle' midpoint, verify no swap before midpoint and swap after midpoint.
            drag_page.mouse.move(sx, sy)
            drag_page.mouse.down()
            before_half_dx = (w_mid - 6) - (s_box["x"] + s_box["width"])
            drag_page.mouse.move(sx + before_half_dx, sy, steps=6)
            self.assertEqual(w_chip.evaluate("el => el.style.order"), "2")
            past_half_dx = (w_mid + 6) - (s_box["x"] + s_box["width"])
            drag_page.mouse.move(sx + past_half_dx, sy, steps=6)
            drag_page.wait_for_function(
                "document.querySelector('[data-project=\"wide-middle\"]').style.order === '1'", timeout=2000)

            # Moving pointer vertically downward (+180px) keeps chip vertically locked in header bar.
            drag_page.mouse.move(sx + past_half_dx, sy + 180, steps=4)
            dragged_y = s_chip.bounding_box(timeout=2000)["y"]
            self.assertLess(abs(dragged_y - s_box["y"]), 2)

            # Dragging back left past 'wide-middle' midpoint swaps cleanly back to index 0 without jitter.
            drag_page.mouse.move(sx + before_half_dx, sy + 180, steps=6)
            drag_page.wait_for_function(
                "document.querySelector('[data-project=\"wide-middle\"]').style.order === '1'", timeout=2000)
            drag_page.mouse.move(sx - 20, sy + 180, steps=6)
            drag_page.wait_for_function(
                "document.querySelector('[data-project=\"s\"]').style.order === '1'", timeout=2000)

            # Dragging past Paused / Config / header right edge locks to last position (index 2) and commits on release.
            drag_page.mouse.move(1190, sy + 180, steps=10)
            drag_page.wait_for_function(
                "document.querySelector('[data-project=\"s\"]').style.order === '3'", timeout=2000)
            drag_page.mouse.up()
            drag_page.wait_for_function("projectDrag === null", timeout=2000)
            self.assertEqual(
                drag_page.locator("#repos > .project-chip").evaluate_all("tabs => tabs.map(t => t.dataset.project)"),
                ["", "wide-middle", "end", "s"],
            )

            # Reload persists the reordered chips.
            drag_page.reload(wait_until="load")
            drag_page.wait_for_selector('[data-project="s"]')
            self.assertEqual(
                drag_page.locator("#repos > .project-chip").evaluate_all("tabs => tabs.map(t => t.dataset.project)"),
                ["", "wide-middle", "end", "s"],
            )

            # Dragging 'end' left past All repositories (x=2) locks to index 0 and persists across reload.
            e_box = e_chip.bounding_box(timeout=2000)
            ex = e_box["x"] + e_box["width"] / 2
            ey = e_box["y"] + e_box["height"] / 2
            drag_page.mouse.move(ex, ey)
            drag_page.mouse.down()
            drag_page.mouse.move(2, ey, steps=10)
            drag_page.wait_for_function(
                "document.querySelector('[data-project=\"end\"]').style.order === '1'", timeout=2000)
            drag_page.mouse.up()
            drag_page.wait_for_function("projectDrag === null", timeout=2000)
            drag_page.reload(wait_until="load")
            drag_page.wait_for_selector('[data-project="end"]')
            self.assertEqual(
                drag_page.locator("#repos > .project-chip").evaluate_all("tabs => tabs.map(t => t.dataset.project)"),
                ["", "end", "wide-middle", "s"],
            )
        finally:
            drag_page.close()

    def test_bouncy_motion_default_buttons_and_active_turn_indicator(self):
        projects = [
            {
                "id": "proj-a", "name": "Alpha", "icon": "", "repo": "owner/a",
                "status": {"name": "In Progress", "type": "started", "color": "#f2c94c"},
                "issues": [
                    self.issue("KIAN-1", title="Backlog item", plan="Plan text", planHtml="<p>Plan text</p>"),
                    self.issue("KIAN-2", state="Todo", title="Todo item"),
                ],
            },
            {
                "id": "proj-b", "name": "Beta", "icon": "", "repo": "owner/b",
                "status": {"name": "Backlog", "type": "backlog", "color": "#888"},
                "issues": [self.issue("KIAN-3", project="proj-b", title="Beta item")],
            },
        ]
        self.page.evaluate("""({projects}) => {
          window.__turnWorking = true;
          window.__compacting = "";
          window.__statusUpdates = [];
          const issueDetail = {
            identifier: "KIAN-1", title: "Backlog item", url: "https://linear.app/issue/KIAN-1",
            descriptionHtml: "<p>Body</p>", priority: 2, priorityLabel: "High", estimate: 2,
            dueDate: null, createdAt: "2026-11-01T00:00:00Z", updatedAt: "2026-11-01T00:00:00Z",
            assignee: null, delegate: null, labels: [], project: null,
            team: {name: "Kian", states: [
              {id: "st-backlog", name: "Backlog", type: "backlog", color: "#999"},
              {id: "st-todo", name: "Todo", type: "unstarted", color: "#08f"},
            ]},
            state: {id: "st-backlog", name: "Backlog", type: "backlog", color: "#999"},
            cycle: null, projectMilestone: null, parent: null, children: [],
            relations: [], inverseRelations: [], releases: [], subscribers: [],
            attachments: [], documents: [],
            comments: [], history: [{id: "h1", createdAt: "2026-11-01T00:00:00Z", actor: {name: "Kian"}}],
            reactions: [], previousIdentifiers: [], creator: {name: "Kian"},
          };
          const execDetail = {
            generatedAt: "2026-11-01T00:00:00Z",
            stages: {coverage: "complete", reason: "", stages: [], current: null, transitions: []},
            execution: {
              coverage: "recorded", reason: "", breakdown: {}, measuredSeconds: 10, wallSeconds: 10, overlapSeconds: 0,
              lowerBound: false, worker: {coverage: "recorded", attemptCount: 1, attempts: []},
              ci: {coverage: "unavailable", reason: "", workflowSeconds: 0, wallSeconds: 0, jobSeconds: 0,
                   jobWallSeconds: 0, waitingSeconds: 0, attemptCount: 0, failureCount: 0, jobCount: 0, runs: []},
              events: [],
              diagnostics: {
                verification: {available: true, exit: 0, detail: "ok"},
                checks: {available: false, detail: "none"},
                workerLog: {available: true, truncated: false, text: "passed"},
              },
            },
          };
          window.fetch = async (path, opts = {}) => {
            if (path.startsWith("/api/state")) {
              return {ok: true, json: async () => ({
                messages: [
                  {id: 1, role: "user", text: "Hi", images: [], repo: "owner/a"},
                  {id: 2, role: "system", text: "Started a new coordinator session.", images: [], repo: "owner/a",
                   meta: {kind: "new_session", reason: "manual"}},
                  {id: 3, role: "assistant", text: "Proposed", html: "<p>Proposed</p>", images: [], repo: "owner/a",
                   meta: {
                     kind: "plan_proposal", issue: "KIAN-1", planHash: "h1",
                     activity: [{kind: "tool", id: "tool-1", name: "read_file", summary: "app.js", state: "done", output: "ok"}],
                   }},
                ],
                busy: window.__turnWorking, canInterrupt: window.__turnWorking, compacting: window.__compacting,
                stream: "", streamHtml: "", tasks: [], signedIn: true, login: null, paused: "",
                view: "proj-a", repo: "owner/a", repoActivity: {"owner/a": 3},
                coordinator: {
                  model: "gemini-4-neon-high",
                  turnTiming: window.__turnWorking
                    ? {startedAt: Math.floor(Date.now() / 1000) - 5}
                    : {startedAt: 100, completedAt: 112, durationMs: 12000},
                },
                issueError: "", updateAvailable: false, draining: false,
                projects, issueRevision: "rev-motion",
                workByRepo: {"owner/a": "working", "owner/b": "working"},
              })};
            }
            if (path.startsWith("/api/config")) {
              const body = opts.body ? JSON.parse(opts.body) : {};
              return {ok: true, json: async () => ({
                control: {state: "running", holding: false, activeWork: {}},
                appearance: {showTimestamps: Boolean(body.showTimestamps), theme: body.theme || "system"},
                opencodeGo: {configured: true, malformed: false, busy: false},
                antigravity: {signedIn: true, busy: false, account: {name: "Main"}, accounts: []},
                coordinatorSecrets: [], customMcpServers: {},
              })};
            }
            if (path.startsWith("/api/agents")) return {ok: true, json: async () => ({content: "# Rules", html: "<h1>Rules</h1>"})};
            if (path.startsWith("/api/repo-env")) return {ok: true, json: async () => ({entries: [{name: "FOO", value: "bar"}]})};
            if (path.startsWith("/api/issue?")) return {ok: true, json: async () => issueDetail};
            if (path.startsWith("/api/execution?")) return {ok: true, json: async () => execDetail};
            if (path.startsWith("/api/issue-status")) {
              const body = JSON.parse(opts.body);
              window.__statusUpdates.push(body);
              return {ok: true, json: async () => ({issue: body.issue, state: {id: "st-todo", name: "Todo", type: "unstarted", color: "#08f"}, updatedAt: "2026-11-02T00:00:00Z"})};
            }
            return {ok: true, json: async () => ({})};
          };
        }""", {"projects": projects})
        self.page.evaluate("async () => { await poll(); flushChat(); }")

        # 1. Unified default button style across light and dark themes vs primary and quiet buttons.
        for theme in ("light", "dark"):
            self.page.evaluate("t => applyAppearance({theme: t}, false)", theme)
            self.page.wait_for_function("""() => {
              const ids = ["repo-env-open", "copy-context-btn", "config-open", "spotlight-open"];
              return ids.every(id => document.getElementById(id).getAnimations().length === 0);
            }""", timeout=2000)
            styles = self.page.evaluate("""() => {
              const pick = (el) => {
                const s = getComputedStyle(el);
                return {bg: s.backgroundColor, border: s.borderTopColor, color: s.color, radius: s.borderRadius, weight: s.fontWeight};
              };
              return {
                envBtn: pick(document.getElementById("repo-env-open")),
                copyBtn: pick(document.getElementById("copy-context-btn")),
                configBtn: pick(document.getElementById("config-open")),
                spotlightBtn: pick(document.getElementById("spotlight-open")),
                primaryBtn: pick(document.querySelector(".plan-accept-button")),
                quietToggle: pick(document.getElementById("backlog-toggle")),
                interruptBtn: pick(document.getElementById("interrupt")),
              };
            }""")
            for key in ("copyBtn", "configBtn", "spotlightBtn"):
                self.assertEqual(styles["envBtn"]["bg"], styles[key]["bg"], f"{theme} {key} bg")
                self.assertEqual(styles["envBtn"]["border"], styles[key]["border"], f"{theme} {key} border")
                self.assertEqual(styles["envBtn"]["color"], styles[key]["color"], f"{theme} {key} color")
                self.assertEqual(styles[key]["radius"], "6px")
                self.assertEqual(styles[key]["weight"], "500")
            self.assertNotEqual(styles["primaryBtn"]["bg"], styles["configBtn"]["bg"])
            self.assertEqual(styles["primaryBtn"]["border"], "rgba(0, 0, 0, 0)")
            self.assertEqual(styles["primaryBtn"]["weight"], "600")
            self.assertEqual(styles["quietToggle"]["bg"], "rgba(0, 0, 0, 0)")
            self.assertEqual(styles["interruptBtn"]["radius"], "0px")

        # 2. Active #turn-timing indicator: data-working="true", larger/bolder than "Worked for ...", all variants in light/dark + reduced motion.
        active_metrics = self.page.evaluate("""() => {
          const el = document.getElementById("turn-timing");
          const s = getComputedStyle(el);
          return {
            working: el.dataset.working, text: el.textContent, size: parseFloat(s.fontSize),
            weight: Number(s.fontWeight), padding: s.paddingLeft, radius: s.borderRadius,
            background: s.backgroundColor,
          };
        }""")
        self.assertEqual(active_metrics["working"], "true")
        self.assertIn("Working for", active_metrics["text"])
        self.assertGreaterEqual(active_metrics["size"], 15)
        self.assertGreaterEqual(active_metrics["weight"], 600)
        self.assertEqual(active_metrics["padding"], "0px")
        self.assertEqual(active_metrics["radius"], "0px")
        self.assertEqual(active_metrics["background"], "rgba(0, 0, 0, 0)")

        # Entering the working state must not cancel the turn indicator's CSS animation.
        self.page.wait_for_function("""() => document.getAnimations().some(animation =>
          animation.effect?.target?.id === "turn-timing"
          && String(animation.animationName || "").startsWith("symphony-turn-")
          && animation.playState === "running")""", timeout=2000)
        self.page.wait_for_timeout(120)
        css_motion = self.page.evaluate("""() => document.getAnimations()
          .filter(animation => animation.effect?.target?.id === "turn-timing"
            && String(animation.animationName || "").startsWith("symphony-turn-"))
          .map(animation => ({name: animation.animationName, playState: animation.playState}))""")
        self.assertTrue(css_motion, css_motion)
        self.assertTrue(all(animation["playState"] == "running" for animation in css_motion), css_motion)

        for theme in ("light", "dark"):
            self.page.evaluate("t => applyAppearance({theme: t}, false)", theme)
            for variant in ("rainbow", "spinner", "pulse", "shimmer"):
                info = self.page.evaluate("""v => {
                  const el = document.getElementById("turn-timing");
                  el.dataset.animation = v;
                  const s = getComputedStyle(el);
                  const before = getComputedStyle(el, "::before");
                  return {anim: s.animationName, bg: s.backgroundImage, beforeAnim: before.animationName, beforeWidth: before.width};
                }""", variant)
                if variant == "spinner":
                    self.assertEqual(info["beforeAnim"], "symphony-turn-spin")
                    self.assertEqual(info["beforeWidth"], "14px")
                else:
                    self.assertNotEqual(info["anim"], "none")
                if variant in ("rainbow", "shimmer"):
                    self.assertNotEqual(info["bg"], "none")

        self.page.emulate_media(reduced_motion="reduce")
        reduced_turn = self.page.evaluate("""() => {
          const el = document.getElementById("turn-timing");
          el.dataset.animation = "rainbow";
          const s = getComputedStyle(el);
          return {anim: s.animationName, bg: s.backgroundImage};
        }""")
        self.assertEqual(reduced_turn, {"anim": "none", "bg": "none"})
        self.page.emulate_media(reduced_motion="no-preference")

        self.page.evaluate("async () => { window.__turnWorking = false; await poll(); }")
        done_metrics = self.page.evaluate("""() => {
          const el = document.getElementById("turn-timing");
          const s = getComputedStyle(el);
          return {working: el.dataset.working || "", text: el.textContent, size: parseFloat(s.fontSize)};
        }""")
        self.assertEqual(done_metrics["working"], "")
        self.assertIn("Worked for", done_metrics["text"])
        self.assertLess(done_metrics["size"], active_metrics["size"])

        # 3. Modals: open/close, rapid reopen mid-close, backdrop click, Escape, and reduced motion.
        for trigger, dialog_id, close_sel in (
            ("#config-open", "config-dialog", "#config-close"),
            ("#repo-env-open", "repo-env-dialog", "#repo-env-cancel"),
            ("#spotlight-open", "spotlight-dialog", ""),
        ):
            self.page.locator(trigger).click(timeout=2000)
            self.page.wait_for_function("id => document.getElementById(id).open", arg=dialog_id)
            if close_sel:
                self.page.locator(close_sel).click(timeout=2000)
            else:
                self.page.keyboard.press("Escape")
            # Reopen immediately mid-close and verify it stays open cleanly.
            self.page.evaluate("id => { if (id === 'config-dialog') openConfig(); else if (id === 'spotlight-dialog') openSpotlight(); }", dialog_id)
            if dialog_id in ("config-dialog", "spotlight-dialog"):
                self.assertTrue(self.page.evaluate("id => document.getElementById(id).open", dialog_id))
                self.page.keyboard.press("Escape")
            self.page.wait_for_function("id => !document.getElementById(id).open", arg=dialog_id, timeout=2000)

        # 4. Disclosures, slash menu, option toggles, issue modal tabs/status picker, and project switch under default + reduced motion.
        for motion in ("no-preference", "reduce"):
            self.page.emulate_media(reduced_motion=motion)
            # Rapid repeated clicks on issue group, session collapse, activity item, and plan disclosure.
            summary = self.page.locator("#status-summary-Backlog")
            summary.click()
            summary.click()
            self.page.wait_for_function("document.querySelector('[data-group*=\"Backlog\"]').open === true", timeout=2000)
            session = self.page.locator(".session-collapse > summary")
            session.click()
            self.page.wait_for_function("document.querySelector('.session-collapse').open === true", timeout=2000)
            session.click()
            self.page.wait_for_function("document.querySelector('.session-collapse').open === false", timeout=2000)

            # Slash command menu opens and closes cleanly.
            self.page.locator("#message").focus()
            self.page.fill("#message", "/st")
            self.page.wait_for_function("!document.getElementById('command-list').hidden", timeout=2000)
            self.page.keyboard.press("Escape")
            self.assertTrue(self.page.evaluate("document.getElementById('command-list').hidden"))
            self.page.fill("#message", "")

            # Config appearance checkbox & theme select.
            self.page.locator("#config-open").click()
            self.page.wait_for_function("document.getElementById('config-dialog').open")
            self.page.locator("#config-appearance-timestamps").click()
            self.page.select_option("#config-appearance-theme", "dark")
            self.assertEqual(self.page.evaluate("document.documentElement.dataset.theme"), "dark")
            self.page.keyboard.press("Escape")
            self.page.wait_for_function("!document.getElementById('config-dialog').open", timeout=2000)

            # Issue modal: Execution tab switch + issue history disclosure + status picker change.
            self.page.locator("#issue-open-KIAN-1").click()
            self.page.wait_for_function("document.getElementById('issue-dialog').open && document.getElementById('issue-tab-execution') !== null")
            self.page.locator("#issue-tab-execution").click()
            self.assertEqual(self.page.locator("#issue-tab-execution").get_attribute("aria-selected"), "true")
            self.page.locator("#issue-tab-issue").click()
            history_summary = self.page.locator(".issue-history > summary")
            history_summary.click()
            self.page.wait_for_function("document.querySelector('.issue-history').open === true", timeout=2000)
            history_summary.click()
            self.page.wait_for_function("document.querySelector('.issue-history').open === false", timeout=2000)
            self.page.locator("#issue-status-trigger").click()
            self.page.locator('.issue-status-option[data-state-name="Todo"]').click()
            self.page.wait_for_function("document.getElementById('issue-status-trigger').textContent.includes('Todo')", timeout=2000)
            self.page.locator("#issue-close").click()
            self.page.wait_for_function("!document.getElementById('issue-dialog').open", timeout=2000)

            # Project switch preserves scroll and clears inline transform cleanly.
            self.page.evaluate("() => { chatScroll.set('owner/a', 0); }")
            self.page.locator('[data-project="proj-b"]').click()
            self.page.wait_for_function("selected === 'proj-b'", timeout=2000)
            self.page.locator('[data-project="proj-a"]').click()
            self.page.wait_for_function("selected === 'proj-a'", timeout=2000)
            self.page.wait_for_function(
                "document.getElementById('backlog').getAnimations().length === 0 && document.getElementById('backlog').style.transform === ''",
                timeout=2000)
        self.page.emulate_media(reduced_motion="no-preference")

    def test_config_skills_scrollbar_gutter_and_outside_click_closes_modals(self):
        self.page.set_viewport_size({"width": 1280, "height": 760})
        self.page.evaluate("""() => {
          currentProjects = [{
            id: "proj-a", name: "Alpha", repo: "owner/a", icon: "🚀",
            status: {name: "In Progress", type: "started"},
            issues: [{
              id: "iss-1", identifier: "KIAN-1", title: "Demo issue",
              state: {name: "Backlog", type: "backlog", color: "#999"},
              priority: 2, priorityLabel: "High", estimate: 2, labels: [],
              updatedAt: "2026-11-30T10:00:00Z", projectId: "proj-a",
            }],
          }];
          projectCache = new Map(currentProjects.map((project) => [project.id, project]));
          projectRepos = new Map([["proj-a", "owner/a"]]);
          selected = "proj-a";
          selectedRepo = "owner/a";
          renderRepoEnvButton();
          window.fetch = async (url) => {
            const path = String(url);
            if (path.startsWith("/api/config")) {
              return {ok: true, status: 200, json: async () => ({
                control: {mode: "", active: []},
                appearance: {showTimestamps: false, theme: "dark", syntaxTheme: "neutral"},
                autoUpdate: true,
                coordinatorSecrets: [],
                customMcpServers: {},
                skills: [
                  {name: "guaranine", description: "Cluster context for K3s.", scope: "coordinator + workers"},
                  {name: "linear", description: "Workspace issue conventions.", scope: "coordinator"},
                ],
                opencodeGo: {configured: true, malformed: false, busy: false},
                antigravity: {signedIn: true, account: {name: "kian"}, accounts: [], login: null, busy: false},
              })};
            }
            if (path.startsWith("/api/agents")) {
              return {ok: true, status: 200, json: async () => ({content: "# Rules", html: "<h1>Rules</h1>"})};
            }
            if (path.startsWith("/api/repo-env")) {
              return {ok: true, status: 200, json: async () => ({repo: "owner/a", keys: []})};
            }
            return {ok: true, status: 200, json: async () => ({})};
          };
        }""")

        # 1. Config opens repeatedly with full opacity, lists skills, and keeps scrollbar clear of content.
        for _ in range(3):
            self.page.locator("#config-open").click()
            self.page.wait_for_function(
                "document.getElementById('config-dialog').open && !document.getElementById('config-skills-list').hidden",
                timeout=2000)
            self.page.wait_for_function("document.getElementById('config-dialog').getAnimations().length === 0", timeout=2000)
            info = self.page.evaluate("""() => {
              const dialog = document.getElementById("config-dialog");
              const body = dialog.querySelector(".config-dialog-body");
              const bodyRect = body.getBoundingClientRect();
              const controlNote = document.getElementById("config-control-note").getBoundingClientRect();
              const themeSelect = document.getElementById("config-appearance-theme").getBoundingClientRect();
              const style = getComputedStyle(body);
              const items = [...document.querySelectorAll("#config-skills-list .config-skill-name")].map((el) => el.textContent);
              return {
                opacity: getComputedStyle(dialog).opacity,
                skills: items,
                gutter: style.scrollbarGutter,
                paddingRight: parseFloat(style.paddingRight),
                overflowX: body.scrollWidth > body.clientWidth,
                noteClearance: bodyRect.right - controlNote.right,
                selectClearance: bodyRect.right - themeSelect.right,
              };
            }""")
            self.assertEqual(info["opacity"], "1")
            self.assertEqual(info["skills"], ["guaranine", "linear"])
            self.assertEqual(info["gutter"], "stable")
            self.assertGreaterEqual(info["paddingRight"], 12)
            self.assertFalse(info["overflowX"])
            self.assertGreaterEqual(info["noteClearance"], 10)
            self.assertGreaterEqual(info["selectClearance"], 10)

            # Clicking inside dialog padding must NOT close it.
            box = self.page.locator("#config-dialog").bounding_box()
            self.page.mouse.click(box["x"] + 6, box["y"] + 6)
            self.assertTrue(self.page.evaluate("document.getElementById('config-dialog').open"))

            # Clicking outside on the backdrop MUST close it.
            self.page.mouse.click(5, 5)
            self.page.wait_for_function("!document.getElementById('config-dialog').open", timeout=2000)

        # 2. Clicking outside also closes the .env modal.
        self.page.locator("#repo-env-open").click()
        self.page.wait_for_function("document.getElementById('repo-env-dialog').open", timeout=2000)
        self.page.mouse.click(5, 5)
        self.page.wait_for_function("!document.getElementById('repo-env-dialog').open", timeout=2000)

    def test_project_switch_focuses_composer_all_repos_survives_reload_and_idle_in_progress(self):
        page = self.browser.new_page(viewport={"width": 1280, "height": 760})
        page.set_default_timeout(5000)
        projects = [
            {
                "id": "proj-tvb", "name": "Tab Volume Booster", "repo": "owner/tvb", "icon": "🔊",
                "status": {"name": "In Progress", "type": "started"},
                "issues": [self.issue("KIAN-1", state="In Progress", project="proj-tvb")],
            },
            {
                "id": "proj-b", "name": "Beta", "repo": "owner/beta", "icon": "🧪",
                "status": {"name": "In Progress", "type": "started"},
                "issues": [self.issue("KIAN-2", state="Backlog", project="proj-b")],
            },
        ]
        state_queries = []
        active_worker = {"running": False}

        def respond(route):
            url = urlsplit(route.request.url)
            if url.path == "/api/state":
                query = parse_qs(url.query, keep_blank_values=True)
                state_queries.append(query)
                req_proj = query["project"][0] if "project" in query else "proj-tvb"
                repo = {"proj-tvb": "owner/tvb", "proj-b": "owner/beta", "": ""}.get(req_proj, "")
                work = {"owner/tvb": "working"} if active_worker["running"] else {}
                detail = {"owner/tvb": {"worker": True, "coordinator": False, "stopped": False, "waiting": False}} if active_worker["running"] else {}
                return route.fulfill(json={
                    "repo": repo, "view": "proj-tvb", "projects": projects,
                    "issueRevision": "rev-b2", "messages": [], "stream": "",
                    "tasks": [], "signedIn": True, "workByRepo": work, "repoWorkDetail": detail,
                })
            if url.path in {"/", "/app.js", "/issue.js", "/panes.js", "/style.css"}:
                return route.fulfill(path=ROOT / (url.path.lstrip("/") or "index.html"))
            return route.fulfill(json={})

        page.route("http://symphony.test/**", respond)
        try:
            # 1. Fresh browser with no saved selection adopts server view ("proj-tvb"),
            # does NOT steal focus on hydration, and keeps manual Linear In Progress project idle/Sleeping.
            page.goto("http://symphony.test/", wait_until="domcontentloaded")
            page.wait_for_function("selected === 'proj-tvb' && projectsHydrated", timeout=3000)
            self.assertNotEqual(page.evaluate("document.activeElement.id"), "message")
            tvb_chip = page.locator('[data-project="proj-tvb"]')
            self.assertEqual(tvb_chip.get_attribute("data-chip-group"), "sleeping")
            self.assertIsNone(tvb_chip.get_attribute("data-worker-outline"))

            # 2. Clicking All repositories focuses the composer and saves "" explicitly.
            page.locator('[data-project=""]').click()
            page.wait_for_function("selected === ''", timeout=2000)
            self.assertEqual(page.evaluate("document.activeElement.id"), "message")
            self.assertEqual(page.evaluate("localStorage.getItem('symphony.selectedProject')"), "")

            # 3. Hard reload preserves All repositories instead of snapping back to server view ("proj-tvb").
            state_queries.clear()
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("projectsHydrated", timeout=3000)
            self.assertEqual(page.evaluate("selected"), "")
            self.assertEqual(page.locator('[data-project=""]').get_attribute("aria-selected"), "true")
            self.assertTrue(any(q.get("project") == [""] for q in state_queries), state_queries)
            self.assertNotEqual(page.evaluate("document.activeElement.id"), "message")

            # 4. Opening sleeping chips and clicking Beta focuses the composer.
            page.locator("#sleeping-projects-toggle").click()
            page.locator('[data-project="proj-b"]').click()
            page.wait_for_function("selected === 'proj-b'", timeout=2000)
            self.assertEqual(page.evaluate("document.activeElement.id"), "message")

            # 5. ArrowRight inside the tab bar keeps tab focus; Shift+ArrowLeft reorders without stealing focus.
            beta_chip = page.locator('[data-project="proj-b"]')
            beta_chip.focus()
            beta_chip.press("Shift+ArrowLeft")
            self.assertEqual(page.evaluate("document.activeElement.dataset.project"), "proj-b")
            beta_chip.press("ArrowRight")
            self.assertEqual(page.evaluate("document.activeElement.dataset.project"), "proj-tvb")

            # 6. Spotlight project switch focuses the composer once Spotlight finishes closing.
            page.locator("#spotlight-open").click()
            page.wait_for_function("document.getElementById('spotlight-dialog').open", timeout=2000)
            page.fill("#spotlight-input", "Beta")
            page.keyboard.press("Enter")
            page.wait_for_function(
                "!document.getElementById('spotlight-dialog').open && selected === 'proj-b' && document.activeElement.id === 'message'",
                timeout=3000,
            )

            # 7. Active worker promotes the project out of Sleeping and applies data-worker-outline.
            active_worker["running"] = True
            page.evaluate("poll()")
            page.wait_for_function(
                "document.querySelector('[data-project=\"proj-tvb\"]')?.hasAttribute('data-worker-outline')",
                timeout=3000,
            )
            self.assertEqual(page.locator('[data-project="proj-tvb"]').get_attribute("data-chip-group"), "active")
        finally:
            page.close()


if __name__ == "__main__":
    unittest.main()
