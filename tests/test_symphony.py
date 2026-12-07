"""Exercise Symphony's Antigravity coordinator, 2-tier Flash-to-Hydrogen runner, and HTTP/webhook boundaries."""

import asyncio
import base64
from datetime import datetime, timezone
from email.message import Message
import hashlib
import hmac
import http.server
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from symphony.__main__ import (
    BODY_LIMIT, CONFIG_BODY_LIMIT, ISSUE_REFRESH_SECONDS, REFRESH_COALESCE_SECONDS, WEBHOOK_BODY_LIMIT,
    Handler, Symphony, WebhookHandler, issue_summary, resolve_team_state, serve,
)
from symphony.antigravity import (
    Antigravity, CREATE_ISSUE_SCHEMA, ESCALATION_MODEL, INSTRUCTIONS,
    LINEAR_MCP_URL, TOOLS, TOOLS_HASH, _clip_activity_text, _tool_summary,
    fetch_code_assist_quota,
)
from symphony.execution import execution_payload
from symphony.mcp_bridge import handle_message as mcp_handle_message
from symphony.preview import PENDING_VIDEO, VIDEO_KEEP, VIDEO_LIMIT, VIDEO_NAME, WEBM_HEADER, open_video, prune_videos
from symphony.runner import (
    AGENTS_BYTES, BusyError, CLOSED_IN_LINEAR_DETAIL, DISPATCH_TIER_PREFIX, ESCALATION_MODEL as RUNNER_ESCALATION_MODEL,
    NOTES_LINES, Runner, install_agent_instructions, shared_agents, worker_prompt,
)
from symphony.services import (
    CreatedIssueError, Linear, ci_workflows, estimate_scale, git as symphony_git,
    matches_filter, proposed_plan, stop_process, with_plan,
)


ISSUE = "KIAN-101"
REPO = "owner/project"
PROJECT = {"id": "project", "name": "Fixture", "archivedAt": None,
           "teams": [{"id": "team", "name": "Kian", "key": "KIAN", "archivedAt": None}]}
TEAM = {
    "id": "team", "name": "Kian", "key": "KIAN", "archivedAt": None,
    "issueEstimationType": "fibonacci", "issueEstimationExtended": False,
    "issueEstimationAllowZero": False,
    "states": [
        {"id": "triage", "name": "Triage", "type": "triage", "archivedAt": None},
        {"id": "unsure", "name": "Unsure", "type": "backlog", "archivedAt": None},
        {"id": "backlog", "name": "Backlog", "type": "backlog", "archivedAt": None},
        {"id": "todo", "name": "Todo", "type": "unstarted", "archivedAt": None},
    ],
}
CREATED_ISSUE = {
    "id": "new-issue", "identifier": "KIAN-200",
    "url": "https://linear.app/fixture/issue/KIAN-200",
    "state": {"id": "backlog", "name": "Backlog", "type": "backlog"},
    "team": {"id": "team"}, "project": {"id": "project"},
    "parent": None, "priority": 2, "estimate": 3,
}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
WEBP = b"RIFF" + (16).to_bytes(4, "little") + b"WEBP" + b"\x00" * 8


def image_payload(data=PNG, mime="image/png"):
    return {"type": mime, "data": base64.b64encode(data).decode()}


class LinearFixture:
    def __init__(self):
        self.state = {"name": "Todo", "type": "unstarted"}
        self.issues = {}
        self.state_calls = []

    def configure(self, identifier, *, state=None, project="project", priority=2,
                  title="Fixture change", description="## Proposed Plan\n\nWrite one verification file.",
                  labels=()):
        self.issues[identifier] = {
            "identifier": identifier,
            "project": {"id": project},
            "state": dict(state or self.state),
            "priority": priority,
            "title": title,
            "description": description,
            "labels": {"nodes": [{"name": name} for name in labels]},
        }

    async def issue(self, identifier):
        return self.issues.setdefault(identifier, {
            "identifier": identifier,
            "project": {"id": "project"},
            "state": self.state,
            "priority": 2,
            "title": "Fixture change",
            "description": "## Proposed Plan\n\nWrite one verification file.",
        })

    async def set_state(self, issue, name, kind, *, preview=None):
        self.state_calls.append((issue, name, kind))
        entry = await self.issue(issue)
        if preview is not None:
            labels = entry.setdefault("labels", {"nodes": []})
            labels["nodes"] = [label for label in labels["nodes"] if label["name"] != "Preview"]
            if preview:
                labels["nodes"].append({"id": "preview", "name": "Preview"})
        entry["state"] = {"name": name, "type": kind}
        self.state = entry["state"]


FAKE_OPENCODE = r"""#!/usr/bin/env python3
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

if len(sys.argv) >= 3 and sys.argv[1] == "auth":
    sub = sys.argv[2]
    data_dir = Path(os.environ["XDG_DATA_HOME"]) / "opencode"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "opencode.db"
    fresh = not db_path.exists()
    con = sqlite3.connect(db_path)
    con.execute('''CREATE TABLE IF NOT EXISTS credential (
        id TEXT PRIMARY KEY, integration_id TEXT, label TEXT NOT NULL,
        value TEXT NOT NULL, connector_id TEXT, method_id TEXT,
        active INTEGER, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL
    )''')
    legacy = data_dir / "auth.json"
    if fresh and legacy.is_file():
        for integ, entry in json.loads(legacy.read_text()).items():
            if isinstance(entry, dict) and entry.get("key"):
                con.execute(
                    "INSERT OR IGNORE INTO credential VALUES (?,?,?,?,NULL,NULL,1,0,0)",
                    (f"cred_{integ}", integ, "API key", json.dumps({"type": "key", "key": entry["key"]})),
                )
        con.commit()
    pos = [a for a in sys.argv[3:] if not a.startswith("-")]
    if sub == "export":
        target = pos[0] if pos else None
        q = "SELECT id, integration_id, label, active, value FROM credential"
        rows = con.execute(q + (" WHERE integration_id=?" if target else ""), (target,) if target else ()).fetchall()
        print(json.dumps([{"id": r[0], "integrationID": r[1], "label": r[2], "active": bool(r[3]), "value": json.loads(r[4])} for r in rows]))
    elif sub == "import":
        for item in json.loads(sys.stdin.read()):
            con.execute(
                "INSERT OR IGNORE INTO credential VALUES (?,?,?,?,NULL,NULL,1,0,0)",
                (item["id"], item["integrationID"], item.get("label", "API key"), json.dumps(item["value"])),
            )
        con.commit()
    elif sub == "logout":
        con.execute("DELETE FROM credential WHERE integration_id=? AND id=?", (pos[0], pos[1]))
        con.commit()
    con.close()
    os.chmod(db_path, 0o600)
    sys.exit(0)

prompt = sys.argv[-1]
match = re.search(r"Implement ([A-Z]+-\d+) ", prompt)
issue_id = match.group(1) if match else "KIAN-101"
workspace = Path(os.environ["FIXTURE_ROOT"]) / "runs" / issue_id
workspace.mkdir(parents=True, exist_ok=True)
config = json.loads(os.environ.get("OPENCODE_CONFIG_CONTENT", "{}"))
agents_path = Path(os.environ["XDG_CONFIG_HOME"]) / "opencode" / "AGENTS.md"
agents = agents_path.read_text() if agents_path.is_file() else None
assert "Do not push, change Linear, or open a pull request." in prompt
assert sys.argv[sys.argv.index("--model") + 1] == "opencode-go/deepseek-v4.1-flash#max"
assert "GITHUB_TOKEN" not in os.environ
with (workspace / "worker-envs.jsonl").open("a") as stream:
    stream.write(json.dumps({
        "args": sys.argv,
        "config": config,
        "github": "GITHUB_TOKEN" in os.environ,
        "gh": "GH_TOKEN" in os.environ,
        "linear": "LINEAR_API_KEY" in os.environ,
        "openai": "OPENAI_API_KEY" in os.environ,
        "api_key": "OPENCODE_GO_API_KEY" in os.environ,
        "webhook": "LINEAR_WEBHOOK_SECRET" in os.environ,
        "webhook_path": "LINEAR_WEBHOOK_PATH_TOKEN" in os.environ,
        "internal": "SYMPHONY_INTERNAL_TOKEN" in os.environ,
        "agents": agents,
    }) + "\n")

if os.environ.get("FIXTURE_FLASH_SLEEP"):
    Path("flash-dirty.txt").write_text("dirty-from-flash\n")
    time.sleep(float(os.environ["FIXTURE_FLASH_SLEEP"]))

print(json.dumps({"type": "text", "sessionID": "ses_fixture"}))
print(json.dumps({
    "type": "step_finish", "sessionID": "ses_fixture",
    "part": {"tokens": {"input": 100, "output": 20, "total": 120}, "cost": 0.001},
}))

if os.environ.get("FIXTURE_FLASH_429"):
    print(json.dumps({"type": "error", "error": {"type": "provider.api", "message": "Rate limited", "status": 429}}))
    sys.exit(1)
if os.environ.get("FIXTURE_FLASH_ERROR"):
    Path("flash-dirty.txt").write_text("dirty-from-flash\n")
    print(json.dumps({"type": "error", "error": {"type": "provider.network", "message": os.environ["FIXTURE_FLASH_ERROR"]}}))
    sys.exit(1)

if not os.environ.get("FIXTURE_NO_CHANGES"):
    Path("verified.txt").write_text(os.environ.get("FIXTURE_CONTENT", "Tested\n"))
if os.environ.get("FIXTURE_DIRTY_FILE"):
    Path("flash-dirty.txt").write_text("dirty-from-flash\n")
if not os.environ.get("FIXTURE_SKIP_NOTES"):
    notes = os.environ.get("FIXTURE_NOTES", "None")
    if not notes.endswith("\n"):
        notes += "\n"
    (workspace / "notes.md").write_text(notes)
if os.environ.get("FIXTURE_BLOCK"):
    (workspace / "blocked.txt").write_text(os.environ["FIXTURE_BLOCK"])
    sys.exit(0)
if not os.environ.get("FIXTURE_SKIP_CHECKS"):
    checks = "echo flash-check-fail; exit 2\n" if os.environ.get("FIXTURE_CHECKS_FAIL") else 'test "$(cat verified.txt)" = Tested\n'
    (workspace / "checks.sh").write_text(checks)
"""

FAKE_AGY = r"""#!/usr/bin/env python3
import json
import os
from pathlib import Path
import re
import sys
import time

home = Path(os.environ["HOME"])
token_path = home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
fixture_root = Path(os.environ.get("FIXTURE_ROOT", str(home)))

if len(sys.argv) >= 2 and sys.argv[1] == "models":
    print("gemini-4-neon-high         Gemini 4 Neon (High)")
    print("gemini-4-hydrogen-xhigh    Gemini 4 Hydrogen (XHigh)")
    sys.exit(0)

# Log every non-models invocation for assertions.
with (fixture_root / "agy-calls.jsonl").open("a") as stream:
    stream.write(json.dumps({
        "args": sys.argv,
        "cwd": os.getcwd(),
        "dbus": os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""),
        "github": "GITHUB_TOKEN" in os.environ,
        "linear": "LINEAR_API_KEY" in os.environ,
        "internal": "SYMPHONY_INTERNAL_TOKEN" in os.environ,
        "pythonpath": os.environ.get("PYTHONPATH", ""),
        "account": json.loads(token_path.read_text()).get("email") if token_path.exists() else "",
    }) + "\n")

if not token_path.exists():
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("Error: authentication required. Run 'agy' to log in, then retry.", flush=True)
        sys.exit(1)
    print("Authentication required. Please visit the URL to log in:", flush=True)
    print("  https://accounts.google.com/o/oauth2/auth?client_id=fixture&state=abc123", flush=True)
    print("Or, paste the authorization code here and press Enter:", flush=True)
    code = sys.stdin.readline().strip()
    if not code or code == "bad-code":
        print("Authorization failed", flush=True)
        sys.exit(1)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(json.dumps({
        "token": {"access_token": "fixture-access-token", "refresh_token": "fixture-refresh-token"},
        "email": code.removeprefix("email:") if code.startswith("email:") else "kian@example.test",
    }))
    os.chmod(token_path, 0o600)
    print(json.dumps({"conversation_id": "conv-login", "status": "SUCCESS", "response": "ok\n"}))
    sys.exit(0)

prompt = sys.argv[sys.argv.index("--print") + 1] if "--print" in sys.argv else ""
conv = sys.argv[sys.argv.index("--conversation") + 1] if "--conversation" in sys.argv else "conv-1"

email = json.loads(token_path.read_text()).get("email", "")
if os.environ.get("FIXTURE_AGY_QUOTA_ACCOUNT") in {email, "*"}:
    print(json.dumps({"event": "result", "result": {
        "conversation_id": "conv-quota", "status": "ERROR", "error": "RESOURCE_EXHAUSTED: quota exceeded",
    }}), flush=True)
    sys.exit(1)

if os.environ.get("FIXTURE_AGY_SLEEP"):
    print(json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "Working..."}}), flush=True)
    time.sleep(float(os.environ["FIXTURE_AGY_SLEEP"]))

if os.environ.get("FIXTURE_AGY_ERROR"):
    print(json.dumps({"event": "result", "result": {"status": "ERROR", "error": os.environ["FIXTURE_AGY_ERROR"]}}), flush=True)
    sys.exit(1)

if "Prior Tier-1 (DeepSeek-V4.1-Flash) failure receipt" in prompt:
    match = re.search(r"Implement ([A-Z]+-\d+) ", prompt)
    issue_id = match.group(1) if match else "KIAN-101"
    workspace = fixture_root / "runs" / issue_id
    # Prove cold reset wiped any dirty file left by Flash.
    assert not Path("flash-dirty.txt").exists(), "Worktree was not cold-reset before escalation!"
    (workspace / "escalation-prompt.txt").write_text(prompt)
    Path("verified.txt").write_text("Escalated\n")
    if os.environ.get("FIXTURE_ESC_BLOCK"):
        (workspace / "blocked.txt").write_text(os.environ["FIXTURE_ESC_BLOCK"])
    elif os.environ.get("FIXTURE_ESC_FAIL"):
        print(json.dumps({"event": "result", "result": {"status": "ERROR", "error": "Hydrogen failed"}}), flush=True)
        sys.exit(1)
    elif not os.environ.get("FIXTURE_ESC_SKIP_CHECKS"):
        (workspace / "checks.sh").write_text('test "$(cat verified.txt)" = Escalated\n')
    print(json.dumps({
        "event": "result",
        "result": {
            "conversation_id": "conv-esc",
            "status": "SUCCESS",
            "response": "Escalation completed.",
            "usage": {"input_tokens": 500, "output_tokens": 80, "total_tokens": 580},
        },
    }), flush=True)
    sys.exit(0)

if prompt == "/compact":
    print(json.dumps({
        "event": "result",
        "result": {"conversation_id": conv, "status": "SUCCESS", "response": "Compacted."},
    }), flush=True)
    sys.exit(0)

step_usage = json.loads(os.environ["FIXTURE_AGY_STEP_USAGE"]) if os.environ.get("FIXTURE_AGY_STEP_USAGE") else None
print(json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "Hello "}}), flush=True)
second_step = {"step_type": "agent_response", "text_delta": "world"}
if step_usage is not None:
    second_step["usage"] = step_usage
print(json.dumps({"event": "step_update", "step_update": second_step}), flush=True)
print(json.dumps({
    "event": "result",
    "result": {
        "conversation_id": conv,
        "status": "SUCCESS",
        "response": "Hello world",
        "usage": {"input_tokens": 250, "output_tokens": 40, "total_tokens": 290},
    },
}), flush=True)
"""


class SymphonyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.remote = self.root / "remote.git"
        self.linear = LinearFixture()
        self.runner = Runner(self.root, self.linear)
        auth = self.runner.opencode_auth_path()
        auth.parent.mkdir(parents=True, exist_ok=True)
        auth.write_text(json.dumps({"opencode-go": {"type": "api", "key": "fixture-opencode-key"}}))
        auth.chmod(0o600)
        self.addAsyncCleanup(self.close)
        self.repo = self.runner.repo_dir(REPO)
        self.repo.parent.mkdir(parents=True)
        self.git(self.root, "init", "--bare", "--initial-branch=main", str(self.remote))
        self.git(self.repo.parent, "clone", str(self.remote), str(self.repo))
        (self.repo / "README.md").write_text("Fixture repository\n")
        workflows = self.repo / ".github/workflows"
        workflows.mkdir(parents=True)
        (workflows / "test.yml").write_text(
            "on:\n  push:\n    branches: [main]\n"
            "    paths: ['**/*.txt', '!verified.txt', 'verified.txt']\n"
        )
        (workflows / "ignore-text.yml").write_text("on:\n  push:\n    paths-ignore: ['**/*.txt']\n")
        (workflows / "nightly.yml").write_text("on: schedule\n")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                 "commit", "-m", "Initial fixture")
        self.git(self.repo, "push", "origin", "main")

        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        worker = fake_bin / "opencode"
        worker.write_text(FAKE_OPENCODE)
        worker.chmod(0o755)
        agy = fake_bin / "agy"
        agy.write_text(FAKE_AGY)
        agy.chmod(0o755)

        context = patch.dict(os.environ, {
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GITHUB_TOKEN": "fixture",
            "LINEAR_WEBHOOK_SECRET": "fixture-webhook-secret",
            "FIXTURE_ROOT": str(self.root),
        })
        context.start()
        self.addCleanup(context.stop)

    async def close(self):
        jobs = list(self.runner.jobs)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        self.runner.db.close()

    @staticmethod
    def git(cwd, *args):
        prefix = (["-c", "user.name=Fixture", "-c", "user.email=fixture@example.test"]
                  if args and args[0] == "commit" else [])
        return subprocess.check_output(["git", *prefix, *args], cwd=cwd,
                                       stderr=subprocess.PIPE, text=True, timeout=10).strip()

    def seed_agy_token(self, home=None, *, email="kian@example.test"):
        target = (home or self.home) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({
            "token": {"access_token": "fixture-access", "refresh_token": "fixture-refresh"},
            "email": email,
        }))
        target.chmod(0o600)
        return target

    def add_repo(self, repo, rules=None):
        path = self.runner.repo_dir(repo)
        remote = self.root / (repo.replace("/", "-") + ".git")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.git(self.root, "init", "--bare", "--initial-branch=main", str(remote))
        self.git(path.parent, "clone", str(remote), str(path))
        (path / "README.md").write_text("Second fixture repository\n")
        if rules is not None:
            (path / "AGENTS.md").write_text(rules)
        self.git(path, "add", ".")
        self.git(path, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                 "commit", "-m", "Initial fixture")
        self.git(path, "push", "origin", "main")
        return path

    async def phase(self, expected, issue=ISSUE):
        async with asyncio.timeout(10):
            while self.runner.task(issue)["phase"] != expected:
                await asyncio.sleep(0.01)

    async def poll_once(self, app):
        async def sleep(_):
            return None

        async def stop(awaitable, timeout):
            awaitable.close()
            raise asyncio.CancelledError

        with patch("symphony.__main__.asyncio.sleep", side_effect=sleep), \
             patch("symphony.__main__.asyncio.wait_for", side_effect=stop):
            with self.assertRaises(asyncio.CancelledError):
                await app.poll_issues()

    def proposed_issue(self, identifier=ISSUE):
        return {
            "identifier": identifier, "title": "Fixture change", "state": self.linear.state,
            "project": {"id": "project"}, "description": "## Proposed Plan\n\nWrite one verification file.",
        }

    def app(self, runner=None):
        runner = runner or self.runner
        with patch.dict(os.environ, {"LINEAR_API_KEY": "fixture"}), \
             patch("symphony.__main__.Runner", return_value=runner):
            return Symphony(self.root)

    def queue_linear_todo(self, identifier=ISSUE, *, repo=REPO, project="project",
                          title="Fixture change", plan="Write one verification file.", priority=2):
        snapshot = [{
            "id": project,
            "repo": repo,
            "issues": [{
                "identifier": identifier,
                "title": title,
                "plan": plan,
                "priority": priority,
                "state": {"name": "Todo", "type": "unstarted"},
            }],
        }]
        return self.runner.sync_todo_issues(snapshot)

    def queue_task(self, repo=REPO, prompt="Write one verification file.", title="", *,
                   preview=False, identifier=None, project="project"):
        if identifier is None:
            self._task_seq = getattr(self, "_task_seq", 0) + 1
            identifier = f"KIAN-{self._task_seq}"
        clean_title = (title or prompt.splitlines()[0]).strip()
        self.linear.configure(
            identifier,
            state={"name": "Todo", "type": "unstarted"},
            project=project,
            title=clean_title,
            description=prompt,
            labels=("Preview",) if preview else (),
        )
        return self.runner.enqueue_linear(
            identifier, project, repo, clean_title, prompt, preview=preview,
        )

    @staticmethod
    def create_issue_args(**overrides):
        args = {"repo": REPO, "title": "Cross-repository change",
                "description": "Implement the fixture change.", "priority": 2, "estimate": 3}
        args.update(overrides)
        return args

    def create_issue_fixture(self, *, repos=None, project=None, team=None, labels=None,
                             create=None, relation=None, live=None):
        app = self.app()
        mocks = SimpleNamespace(
            create=create or AsyncMock(return_value=CREATED_ISSUE),
            relation=relation or AsyncMock(),
            project=AsyncMock(return_value=project or PROJECT),
            team=AsyncMock(return_value=team or TEAM),
            labels=AsyncMock(return_value=(
                [{"id": "bug", "name": "Bug"}, {"id": "ui", "name": "UI"}]
                if labels is None else labels)),
            live=live or AsyncMock(return_value=({"id": "related-issue", "identifier": "KIAN-150"}, REPO)),
            refresh=Mock(side_effect=self.runner.request_issue_refresh),
        )
        patches = [
            patch.object(app, "refresh_projects", new_callable=AsyncMock,
                         return_value=repos or {REPO: [{"id": "project", "name": "Fixture"}]}),
            patch.object(app.linear, "project_context", new=mocks.project),
            patch.object(app.linear, "team_context", new=mocks.team),
            patch.object(app.linear, "team_labels", new=mocks.labels),
            patch.object(app.linear, "create_issue", new=mocks.create),
            patch.object(app.linear, "create_blocks_relation", new=mocks.relation),
            patch.object(app, "live_issue", new=mocks.live),
            patch.object(self.runner, "request_issue_refresh", new=mocks.refresh),
        ]
        for patcher in patches:
            patcher.start()
        self.addCleanup(lambda: [patcher.stop() for patcher in patches])
        return app, mocks

    async def pump_until(self, app, predicate):
        pump = asyncio.create_task(app.pump())
        self.addAsyncCleanup(self._cancel_task, pump)
        app.runner.wake.set()
        async with asyncio.timeout(5):
            while not predicate():
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        return pump

    # --- Chat & UI State ---

    async def test_chat_state_renders_saved_and_streaming_assistant_markdown(self):
        app = self.app()
        reply = (
            "**KIAN-1077** is now **In Progress**.\n\n"
            "[Linear issue](https://linear.app/acme/issue/KIAN-1077)\n\n"
            "[CI run](https://github.com/acme/project/actions/runs/123)\n\n"
            "[documented work](../docs/symphony.md#plan-and-execute)\n\n"
            "- List item with `inline code`\n\n"
            "```text\ncode block\n```"
        )
        self.runner.chat("user", "**plain text**")
        app.coordinator.streams[""] = reply

        live = await app.state(0)
        self.assertEqual(live["messages"][0]["text"], "**plain text**")
        self.assertNotIn("html", live["messages"][0])
        for expected in (
            '<a href="https://linear.app/acme/issue/KIAN-1077">Linear issue</a>',
            '<a href="https://github.com/acme/project/actions/runs/123">CI run</a>',
            '<a href="../docs/symphony.md#plan-and-execute">documented work</a>',
            "<strong>In Progress</strong>",
        ):
            self.assertIn(expected, live["streamHtml"])
        self.assertEqual(live["streamHtml"].count("<p>"), 4)
        self.assertIn("<ul>", live["streamHtml"])
        self.assertIn("<code>inline code</code>", live["streamHtml"])
        self.assertIn("<pre><code", live["streamHtml"])
        stream_html = live["streamHtml"]

        app.coordinator.streams.pop("", None)
        self.runner.chat("assistant", reply)
        complete = await app.state(0)
        self.assertEqual(complete["stream"], "")
        self.assertEqual(complete["streamHtml"], "")
        assistant_messages = [item for item in complete["messages"] if item["role"] == "assistant"]
        self.assertEqual(len(assistant_messages), 1)
        self.assertEqual(assistant_messages[0]["text"], reply)
        self.assertEqual(assistant_messages[0]["html"], stream_html)

    async def test_chat_submit_acknowledges_the_saved_row_in_server_order(self):
        app = self.app()
        app.repos["owner/second"] = [{"id": "beta", "name": "Beta"}]
        self.runner.save_setting("view", "project")
        self.runner.chat("system", "Earlier notice")
        image = image_payload(WEBP, "image/webp")
        result = await app.submit({"project": "beta", "text": "Use this mockup.", "images": [image]})
        saved = result["message"]
        rows = self.runner.rows("SELECT * FROM chat ORDER BY id")
        self.assertEqual(saved["id"], rows[-1]["id"])
        self.assertEqual(saved["role"], "user")
        self.assertEqual(saved["text"], "Use this mockup.")
        self.assertEqual(saved["repo"], "owner/second")
        self.assertEqual([item["type"] for item in saved["images"]], ["image/webp"])

        app.repo_queues.clear()
        first = await app.submit({"project": "beta", "text": "Repeat"})
        app.repo_queues.clear()
        second = await app.submit({"project": "beta", "text": "Repeat"})
        self.assertNotEqual(first["message"]["id"], second["message"]["id"])
        state = await app.state(0)
        self.assertEqual([message["id"] for message in state["messages"]],
                         [saved["id"], first["message"]["id"], second["message"]["id"]])

        app.repo_queues.clear()
        image_only = await app.submit({"project": "beta", "images": [image_payload(PNG)]})
        self.assertEqual(image_only["message"]["text"], "")
        self.assertEqual([item["type"] for item in image_only["message"]["images"]], ["image/png"])

    async def test_chat_live_markdown_renders_only_when_the_stream_changes(self):
        app = self.app()
        with patch("symphony.__main__.coordinator_markdown", return_value="<p>cached</p>") as render:
            app.coordinator.streams[""] = "Draft one"
            first = await app.state(0)
            second = await app.state(0)
            self.assertEqual(render.call_count, 1)
            self.assertEqual(first["streamHtml"], "<p>cached</p>")
            self.assertEqual(second["streamHtml"], "<p>cached</p>")

            app.coordinator.streams[""] = "Draft one and two"
            await app.state(0)
            self.assertEqual(render.call_count, 2)

            app.coordinator.streams[""] = ""
            cleared = await app.state(0)
            self.assertEqual(render.call_count, 2)
            self.assertEqual((cleared["stream"], cleared["streamHtml"]), ("", ""))

    async def test_chat_images_store_attach_to_history_and_serve(self):
        app = self.app()
        payloads = [image_payload(PNG), image_payload(JPEG, "image/jpeg"),
                    image_payload(WEBP, "image/webp")]
        accepted = await app.submit({"text": "Screenshot", "images": payloads})

        entry = app.queue_for("").popleft()
        repo, text, message, images = entry["repo"], entry["text"], entry["message"], entry["images"]
        self.assertEqual((repo, text, message), ("", "Screenshot", "Screenshot"))
        self.assertEqual([image["type"] for image in images],
                         ["image/png", "image/jpeg", "image/webp"])
        for image, expected in zip(images, (PNG, JPEG, WEBP)):
            self.assertRegex(image["name"], r"^[0-9a-f]{32}\.(?:png|jpg|webp)$")
            path = app.runner.chat_image_path(image["name"])
            self.assertEqual(path.read_bytes(), expected)
            self.assertEqual(app.chat_image(image["name"]), (expected, image["type"]))

        handler = object.__new__(Handler)
        handler.path = "/api/chat-image?name=" + images[0]["name"]
        handler.server = SimpleNamespace(app=app)
        handler.wfile = BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.do_GET()
        headers = dict(call.args for call in handler.send_header.call_args_list)
        self.assertEqual(headers["Content-Type"], "image/png")
        self.assertEqual(handler.wfile.getvalue(), PNG)
        handler.send_response.assert_called_once_with(200)
        self.assertEqual(accepted["message"]["images"], images)

    async def test_chat_images_reject_invalid_uploads_and_slash_commands(self):
        app = self.app()
        cases = [
            ({"text": "x", "images": [image_payload()] * 5}, "at most four"),
            ({"text": "x", "images": [{"type": "image/gif", "data": "R0lGODlh"}]}, "PNG, JPEG, or WebP"),
            ({"text": "x", "images": [{"type": "image/png", "data": "!!!"}]}, "Invalid image encoding"),
            ({"text": "x", "images": [image_payload(JPEG)]}, "does not match its type"),
            ({"text": "/status", "images": [image_payload()]}, "slash commands"),
            ({"text": "x" * 23001}, "23,000"),
        ]
        for body, message in cases:
            with self.subTest(body=body, message=message):
                before = len(self.runner.rows("SELECT * FROM chat"))
                with self.assertRaisesRegex(ValueError, message):
                    await app.submit(body)
                self.assertEqual(len(self.runner.rows("SELECT * FROM chat")), before)
        self.assertFalse(app.runner.chat_image_dir().exists())

        with patch("symphony.__main__.IMAGE_BYTES", len(PNG) - 1):
            with self.assertRaisesRegex(ValueError, "5 MiB"):
                await app.submit({"text": "x", "images": [image_payload()]})
        with patch("symphony.__main__.IMAGES_BYTES", len(PNG) + len(JPEG) - 1):
            with self.assertRaisesRegex(ValueError, "10 MiB"):
                await app.submit({"text": "x", "images": [image_payload(PNG), image_payload(JPEG, "image/jpeg")]})

    async def test_chat_images_are_removed_when_saving_the_chat_entry_fails(self):
        app = self.app()
        with patch.object(app.runner, "chat", side_effect=RuntimeError("Database unavailable")):
            with self.assertRaisesRegex(RuntimeError, "Database unavailable"):
                await app.submit({"text": "Screenshot", "images": [image_payload()]})
        self.assertEqual(list(app.runner.chat_image_dir().iterdir()), [])

    async def test_chat_images_cross_a_project_switch_in_the_queue(self):
        app = self.app()
        app.repos[REPO] = [{"id": "project", "name": "Fixture"}]
        app.repos["owner/second"] = [{"id": "beta", "name": "Beta"}]
        self.runner.save_setting("view", "project")
        await app.submit({"project": "beta", "text": "Use this mockup.",
                          "images": [image_payload(WEBP, "image/webp")]})
        entry = app.queue_for("owner/second").popleft()
        repo, text, message, images = entry["repo"], entry["text"], entry["message"], entry["images"]
        self.assertEqual((repo, text, message), ("owner/second", "Use this mockup.", "Use this mockup."))
        self.assertEqual(images[0]["type"], "image/webp")
        self.assertEqual(app.runner.setting("view"), "beta")

    async def test_chat_image_paths_are_contained_and_traversal_is_rejected(self):
        app = self.app()
        directory = app.runner.chat_image_dir()
        directory.mkdir(parents=True)
        outside = self.root / "outside.png"
        outside.write_bytes(PNG)
        link = directory / ("a" * 32 + ".png")
        link.symlink_to(outside)
        for name in ("../outside.png", str(outside), "A" * 32 + ".png", link.name):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Image not found"):
                app.runner.chat_image_path(name)
        handler = object.__new__(Handler)
        handler.path = "/api/chat-image?name=..%2Foutside.png"
        handler.server = SimpleNamespace(app=app)
        handler.wfile = BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.do_GET()
        handler.send_response.assert_called_once_with(404)

    # --- Antigravity Coordinator, OAuth, MCP Bridge, Quota, Usage Alerts ---

    async def test_repo_env_round_trip_ignore_refresh_and_worker_worktree(self):
        from symphony.execution import redact

        app = self.app()
        app.repos = {REPO: []}
        app.fetched_projects = time.monotonic()
        self.assertEqual((await app.repo_env(REPO))["entries"], [])
        entries = [
            {"name": "API_TOKEN", "value": 'repo-env-canary # "$(printf 1)"\nline two \\ $KEEP 🐙'},
            {"name": "SHELL_LITERAL", "value": '\x60printf 1\x60 $(printf 1) $HOME'},
            {"name": "SHORT", "value": "yep"},
            {"name": "EMPTY", "value": ""},
        ]
        self.assertEqual((await app.repo_env(REPO, entries))["entries"], entries)
        await app.repo_env(REPO, entries)
        path = self.repo / ".env"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        shell_value = subprocess.check_output(
            ["bash", "-c", 'source "$1"; printf "%s" "$SHELL_LITERAL"', "fixture", str(path)],
            timeout=5, text=True,
        )
        self.assertEqual(shell_value, entries[1]["value"])
        self.assertEqual(redact(path.read_text()), 'API_TOKEN="[redacted]"\nSHELL_LITERAL="[redacted]"\nSHORT="yep"\nEMPTY=""\n')
        self.assertEqual((self.repo / ".git/info/exclude").read_text().splitlines().count("/.env"), 1)
        self.git(self.repo, "add", "-A")
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(self.git(self.repo, "ls-files", "--", ".env"), "")
        await self.runner.checkout(REPO, refresh=True)
        self.assertEqual((await app.repo_env(REPO))["entries"], entries)
        tree = self.runner.worktree("KIAN-139")
        await self.runner._reset_worktree_clean(self.repo, tree, "KIAN-139", repo=REPO)
        self.assertFalse((tree / ".env").exists())
        self.assertEqual(redact(entries[0]["value"]), "[redacted]")
        self.assertEqual(redact("yep"), "yep")
        self.assertNotIn("API_TOKEN", self.runner.opencode_auth_env())
        self.assertNotIn("API_TOKEN", app.coordinator.agy_env(worker=True))

    async def test_repo_env_clones_enrolled_repository_on_first_use(self):
        app = self.app()
        repo = "owner/uncloned"
        app.repos = {repo: []}
        app.fetched_projects = time.monotonic()
        with patch.dict(os.environ, {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"url.{self.remote.as_uri()}.insteadOf",
            "GIT_CONFIG_VALUE_0": f"https://github.com/{repo}.git",
        }):
            async with asyncio.timeout(5):
                saved = await app.repo_env(repo, [{"name": "TOKEN", "value": "local-clone-canary"}])
        self.assertEqual(saved["repo"], repo)
        path = self.runner.repo_dir(repo)
        self.assertTrue((path / "README.md").is_file())
        self.assertEqual((path / ".env").read_text(), 'TOKEN="local-clone-canary"\n')

    async def test_kubectl_approval_runs_exact_argv_and_redacts_output_for_same_turn(self):
        app = self.app()
        agy = app.coordinator
        app.repos = {REPO: [], "owner/other": []}
        app.fetched_projects = time.monotonic()
        agy.turns.update({REPO: "turn-one", "owner/other": "turn-two"})
        agy.save_coordinator_secret("CLUSTER_SECRET", "kubectl-coordinator-canary")
        await app.repo_env(REPO, [{"name": "APP_SECRET", "value": "kubectl-repo-canary"}])
        receipt = self.root / "kubectl-receipt"
        stub = self.root / "bin" / "kubectl"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            f"Path({str(receipt)!r}).write_text(json.dumps([sys.argv[1:], sys.stdin.read(), "
            "{k: os.environ.get(k) for k in ('POD_NAMESPACE', 'LINEAR_API_KEY', 'SYMPHONY_INTERNAL_TOKEN')}]))\n"
            "print('kubectl-coordinator-canary')\n"
            "print('kubectl-repo-canary', file=sys.stderr)\n"
        )
        stub.chmod(0o755)
        self.enterContext(patch("symphony.antigravity.KUBECTL_BIN_DIR", str(stub.parent)))
        args = ["apply", "-f", "-"]
        manifest = """\
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: allow-dns
  namespace: demo
spec:
  podSelector: {}
  policyTypes: [Egress]
  egress:
    - to:
        - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: kube-system}}
          podSelector: {matchLabels: {k8s-app: kube-dns}}
      ports:
        - {protocol: UDP, port: 53}
        - {protocol: TCP, port: 53}
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo
  namespace: demo
spec:
  selector: {matchLabels: {app: demo}}
  template:
    metadata: {labels: {app: demo}}
    spec:
      containers:
        - name: demo
          image: example.test/demo:1
          env:
            - {name: ROLE, value: monitoring}
            - {name: TOKEN, value: kubectl-repo-canary}
"""
        request = asyncio.create_task(app.tool(
            "kubectl", {"args": args, "stdin": manifest, "reason": "Inspect kubectl-coordinator-canary"},
            turn_id="turn-one",
        ))
        self.addAsyncCleanup(self.cancel_test_request, request)
        async with asyncio.timeout(5):
            while REPO not in agy.kubectl_active:
                await asyncio.sleep(.01)
        state = await app.state(0, repo=REPO)
        card, = state["kubectlApprovals"]
        self.assertEqual(card["status"], "pending")
        self.assertEqual(card["turnId"], "turn-one")
        self.assertEqual(card["command"], "kubectl apply -f -")
        self.assertIn("[redacted]", card["manifest"])
        self.assertIn("kubernetes.io/metadata.name: kube-system", card["manifest"])
        self.assertIn("name: ROLE", card["manifest"])
        self.assertEqual(card["reason"], "Inspect [redacted]")
        self.assertFalse(receipt.exists())
        self.assertEqual((await app.state(0, repo="owner/other"))["kubectlApprovals"], [])
        decision = {"id": card["id"], "decision": "approve"}
        self.assertEqual((await app.approve_kubectl(decision))["status"], "running")
        with self.assertRaises(BusyError):
            await app.approve_kubectl(decision)
        result = await asyncio.wait_for(request, 5)
        self.assertEqual(result, {"exitCode": 0, "stdout": "[redacted]\n", "stderr": "[redacted]\n"})
        self.assertEqual(json.loads(receipt.read_text()), [
            args, manifest, {"POD_NAMESPACE": None, "LINEAR_API_KEY": None, "SYMPHONY_INTERNAL_TOKEN": None},
        ])
        completed, = (await app.state(0, repo=REPO))["kubectlApprovals"]
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["exitCode"], 0)
        self.assertFalse(agy.kubectl_active)

    @staticmethod
    async def cancel_test_request(request):
        if not request.done():
            request.cancel()
        async with asyncio.timeout(5):
            await asyncio.gather(request, return_exceptions=True)

    async def test_kubectl_reject_timeout_and_interrupt_clean_up_waiters(self):
        app = self.app()
        agy = app.coordinator
        agy.turns[REPO] = "turn"

        with patch("symphony.antigravity.run_approved_kubectl", new_callable=AsyncMock) as run:
            for action, expected_error, expected_status in (
                ("reject", "rejected", "rejected"),
                ("expire", "timed out", "expired"),
                ("interrupt", "turn ended", "interrupted"),
                ("shutdown", "turn ended", "interrupted"),
            ):
                agy.interrupted_repos.clear()
                agy.kubectl_approval_seconds = .1 if action == "expire" else 5
                task = asyncio.create_task(app.tool("kubectl", {"args": ["get", "pods"]}, turn_id="turn"))
                self.addAsyncCleanup(self.cancel_test_request, task)
                async with asyncio.timeout(2):
                    while REPO not in agy.kubectl_active:
                        await asyncio.sleep(.01)
                card = agy.kubectl_cards[REPO][-1]
                self.assertEqual(card["command"], "kubectl --namespace=default get pods")
                if action == "reject":
                    await app.approve_kubectl({"id": card["id"], "decision": "reject"})
                elif action == "interrupt":
                    await agy.interrupt(REPO)
                elif action == "shutdown":
                    await agy.close()
                with self.assertRaisesRegex(ValueError, expected_error):
                    await asyncio.wait_for(task, 2)
                self.assertEqual(card["status"], expected_status)
                with self.assertRaises(BusyError):
                    await app.approve_kubectl({"id": card["id"], "decision": "approve"})
                self.assertFalse(agy.kubectl_active)
            run.assert_not_awaited()

    async def test_kubectl_validation_and_coordinator_only_config(self):
        app = self.app()
        agy = app.coordinator
        agy.turns[REPO] = "turn"
        for args, error in (
            ([], "non-empty"), (["get", 1], "strings"), (["get", "pods", "--namespace=kube-system"], "Protected"),
            (["get", "pods", "-nkube-public"], "Protected"), (["delete", "ns/monitoring"], "Protected"),
            (["get", "-w", "-o", "name", "namespace", "monitoring"], "Protected"),
            (["get", "pods", "-wnkube-system"], "Protected"), (["get", "pods", "-n", ""], "strings"),
            (["get", "clusterrolebindings"], "RBAC"), (["get", "roles.rbac.authorization.k8s.io"], "RBAC"),
            (["create", "clusterrolebinding", "sample"], "RBAC"), (["get", "pods", "-A"], "all namespaces"),
            (["api-resources", "--api-group", "rbac.authorization.k8s.io"], "RBAC"),
            (["get", "pods", "--kubeconfig=/tmp/foo"], "connection"), (["plugin", "exec"], "supported"),
            (["apply", "-f", "mutable-file.yaml"], "stdin"),
            (["create", "configmap", "demo", "--from-file=/tmp/data"], "local files"),
            (["create", "configmap", "demo", "--from-env-file", "/tmp/data"], "local files"),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, error):
                await app.tool("kubectl", {"args": args}, turn_id="turn")
        for manifest, error in (
            ("apiVersion: v1\nkind: Namespace\nmetadata: {name: openebs}", "protected"),
            ("apiVersion: v1\nkind: ConfigMap\nmetadata: {namespace: kube-system}", "protected"),
            ("apiVersion: v1\nkind: RoleBinding", "RBAC"),
            ("apiVersion: rbac.authorization.k8s.io/v1\nkind: Other", "RBAC"),
            ("apiVersion: v1\nkind: Secret\nmetadata: {namespace: demo}\n"
             "type: kubernetes.io/service-account-token", "service account token"),
            ("[{kind: ConfigMap}]", "mapping"),
            ("apiVersion: v1\nkind: [", "valid Kubernetes YAML"),
            ("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: config}", r"metadata\.namespace"),
            ("apiVersion: v1\nkind: ConfigMap\nmetadata: {namespace: demo}\n"
             "---\napiVersion: v1\nkind: ConfigMap", r"metadata\.namespace"),
        ):
            with self.subTest(manifest=manifest), self.assertRaisesRegex(ValueError, error):
                await app.tool("kubectl", {"args": ["apply", "-f", "-"], "stdin": manifest}, turn_id="turn")
        with self.assertRaisesRegex(ValueError, "protected"):
            await app.tool("kubectl", {
                "args": ["apply", "-n", "demo", "-f", "-"],
                "stdin": ("apiVersion: v1\nkind: List\nitems:\n"
                          "  - {apiVersion: v1, kind: Namespace, metadata: {name: openebs}}"),
            }, turn_id="turn")
        for turn_id in ("", "wrong-turn"):
            with self.assertRaisesRegex(ValueError, "active coordinator"):
                await app.tool("kubectl", {"args": ["get", "pods"]}, turn_id=turn_id)
        self.assertFalse(agy.kubectl_cards)
        agy.install_mcp_config()
        mcp_tools = (await agy.mcp_servers())[-1]["tools"]
        self.assertTrue(any(tool["name"] == "kubectl" for tool in mcp_tools))
        kube_env = {"KUBERNETES_SERVICE_HOST": "test", "KUBERNETES_SERVICE_PORT": "443",
                    "KUBECONFIG": "/protected", "SYMPHONY_TURN_ID": "turn", "POD_NAMESPACE": "symphony"}
        with patch.dict(os.environ, kube_env):
            flash = self.runner.opencode_auth_env()
            hydrogen = agy.agy_env(worker=True)
            for env in (flash, hydrogen):
                self.assertTrue(kube_env.keys().isdisjoint(env))
                self.assertFalse((Path(env["HOME"]) / ".gemini/config/mcp_config.json").exists())

    def test_kubectl_validation_adds_default_only_when_no_namespace_or_manifest(self):
        from symphony.antigravity import validate_kubectl

        for args in (
            ["get", "pods", "monitoring", "-l", "role"],
            ["create", "configmap", "sample", "--from-literal=monitoring=true"],
            ["create", "configmap", "sample", "--from-literal", "monitoring=true"],
        ):
            with self.subTest(args=args):
                self.assertEqual(validate_kubectl({"args": args}), (["--namespace=default", *args], "", ""))
        for flag in (["-ndemo"], ["-n", "demo"], ["-n=demo"], ["--namespace", "demo"], ["--namespace=demo"]):
            args = ["get", *flag, "pods"]
            with self.subTest(flag=flag):
                self.assertEqual(validate_kubectl({"args": args}), (args, "", ""))
        for args, manifest in (
            (["apply", "-f", "-"], "apiVersion: v1\nkind: Namespace\nmetadata: {name: demo}"),
            (["apply", "-f", "-"], "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: sample, namespace: demo}"),
            (["apply", "-n", "demo", "-f", "-"], "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: sample}"),
            (["apply", "-n", "demo", "-f", "-"],
             "apiVersion: v1\nkind: List\nitems:\n  - {apiVersion: v1, kind: ConfigMap, metadata: {name: sample}}"),
        ):
            with self.subTest(args=args, manifest=manifest):
                self.assertEqual(validate_kubectl({"args": args, "stdin": manifest}), (args, manifest, ""))

    async def test_approved_kubectl_bounds_output_and_process_time(self):
        from symphony.antigravity import KUBECTL_BYTES, run_approved_kubectl, validate_kubectl
        from symphony.execution import register_secrets

        register_secrets(["kubectl-truncation-canary"])
        stub = self.root / "bin" / "kubectl"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "print(' '.join(sys.argv[1:]))\n"
            "print('kubectl-truncation-canary')\n"
            f"print('é' * {KUBECTL_BYTES})\n"
            f"print('Stderr prefix' + 'x' * {KUBECTL_BYTES}, file=sys.stderr)\n"
            "raise SystemExit(7)\n"
        )
        stub.chmod(0o755)
        self.enterContext(patch("symphony.antigravity.KUBECTL_BIN_DIR", str(stub.parent)))
        args, stdin, _ = validate_kubectl({"args": ["get", "pods"]})
        result = await asyncio.wait_for(run_approved_kubectl(args, stdin, self.home), 5)
        self.assertEqual(result["exitCode"], 7)
        self.assertTrue(result["stdout"].startswith("--namespace=default get pods\n[redacted]\né"))
        self.assertTrue(result["stderr"].startswith("Stderr prefix"))
        for stream in ("stdout", "stderr"):
            self.assertTrue(result[stream].endswith("\n[output truncated at 32 KiB]"))
            self.assertLessEqual(len(result[stream].encode()), KUBECTL_BYTES)
        self.assertNotIn("kubectl-truncation-canary", result["stdout"])
        stub.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n")
        with patch("symphony.antigravity.KUBECTL_COMMAND_SECONDS", .1):
            with self.assertRaises(TimeoutError):
                async with asyncio.timeout(3):
                    await run_approved_kubectl(args, stdin, self.home)

    async def test_repo_env_rejects_unenrolled_tracked_and_symlink_paths(self):
        app = self.app()
        app.repos = {REPO: []}
        app.fetched_projects = time.monotonic()
        for repo in ("", "other/unknown", "../outside"):
            with self.subTest(repo=repo), self.assertRaisesRegex(ValueError, "enrolled"):
                await app.repo_env(repo)
        for entries in ([{"name": "NO-DASH", "value": ""}], [{"name": "A", "value": 3}],
                        [{"name": "A", "value": ""}, {"name": "A", "value": "x"}]):
            with self.assertRaises(ValueError):
                await app.repo_env(REPO, entries)
        outside = self.root / "outside"
        outside.write_text("CANARY=safe\n")
        path = self.repo / ".env"
        path.symlink_to(outside)
        with self.assertRaises(OSError):
            await app.repo_env(REPO)
        with self.assertRaises(OSError):
            await app.repo_env(REPO, [])
        self.assertEqual(outside.read_text(), "CANARY=safe\n")
        path.unlink()
        path.write_text("TOKEN=example\n")
        self.git(self.repo, "add", ".env")
        with self.assertRaisesRegex(ValueError, "Git index"):
            await app.repo_env(REPO, [])
        self.git(self.repo, "reset", "HEAD", "--", ".env")
        (self.repo / ".gitignore").write_text("!.env\n")
        with self.assertRaisesRegex(ValueError, "Git does not ignore"):
            await app.repo_env(REPO, [])
        self.assertEqual(path.read_text(), "TOKEN=example\n")
        exclude = self.repo / ".git/info/exclude"
        exclude.unlink()
        exclude.symlink_to(outside)
        with self.assertRaises(OSError):
            await app.repo_env(REPO, [])
        self.assertEqual(outside.read_text(), "CANARY=safe\n")

    async def test_repo_env_parser_handles_existing_dotenv_without_evaluation(self):
        from symphony.runner import parse_repo_env

        data = r"""# local settings
export TOKEN = bare#value  # comment
SINGLE='escaped\' quote'
DOUBLE="two
lines" # comment
RAW=$(printf secret)
EMPTY= # comment
"""
        self.assertEqual(parse_repo_env(data), {
            "TOKEN": "bare#value", "SINGLE": "escaped' quote", "DOUBLE": "two\nlines",
            "RAW": "$(printf secret)", "EMPTY": "",
        })

    async def test_coordinator_secrets_and_custom_mcp_are_private_and_reload(self):
        from symphony.execution import redact, redact_value

        app = self.app()
        agy = app.coordinator
        value = 'private-canary "quoted"\nsecond-secret-line'
        template = {
            "remote": {"serverUrl": "https://example.test/mcp", "headers": {"Authorization": "Bearer ${CANARY}"}},
            "local": {"command": "example", "args": ["prefix-${CANARY}"], "env": {"API_KEY": "${CANARY}"}},
        }
        await app.update_config({"action": "set_custom_mcp_servers", "servers": template})
        generated = lambda: json.loads(agy.mcp_config_path.read_text())["mcpServers"]
        self.assertTrue(generated()["remote"]["disabled"])
        state = await app.update_config({"action": "set_coordinator_secret", "name": "CANARY", "value": value})
        self.assertEqual(state["coordinatorSecrets"], ["CANARY"])
        self.assertEqual(state["customMcpServers"], template)
        self.assertNotIn("private-canary", json.dumps(await app.config_state()))
        self.assertEqual(json.loads(agy.custom_mcp_path.read_text()), template)
        self.assertEqual(generated()["remote"]["headers"]["Authorization"], f"Bearer {value}")
        self.assertEqual(generated()["local"]["args"], [f"prefix-{value}"])
        for path in (agy.coordinator_env_path, agy.custom_mcp_path, agy.mcp_config_path):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with patch.dict(os.environ, {"CANARY": "ambient"}):
            self.assertEqual(agy.agy_env()["CANARY"], value)
            self.assertNotIn("CANARY", agy.agy_env(worker=True))
            flash_env = app.runner.opencode_auth_env()
            self.assertNotIn("CANARY", flash_env)
            self.assertNotEqual(Path(flash_env["HOME"]), agy.home_dir)
        restarted = Antigravity(app.runner, app.tool, home_dir=agy.home_dir)
        await restarted.connect()
        self.assertEqual(restarted.agy_env()["CANARY"], value)
        self.assertEqual(redact(value), "[redacted]")
        self.assertEqual(redact(json.dumps(value)), '"[redacted]"')
        self.assertEqual(redact_value({"output": ["second-secret-line"]}), {"output": ["[redacted]"]})
        agy.streams[REPO] = "response " + value
        agy.activities[REPO] = [{"kind": "text", "id": "text-1", "text": value}]
        self.assertEqual(agy.stream_for(REPO), "response [redacted]")
        self.assertEqual(agy.activity_for(REPO)[0]["text"], "[redacted]")
        await app.update_config({"action": "delete_coordinator_secret", "name": "CANARY"})
        self.assertTrue(generated()["remote"]["disabled"])
        self.assertEqual((await app.config_state())["coordinatorSecrets"], [])
        self.assertEqual(redact(value), "[redacted]")
        for name in ("HOME", "PATH", "PYTHONPATH", "SYMPHONY_INTERNAL_TOKEN", "SYMPHONY_INTERNAL_URL",
                     "LINEAR_API_KEY", "GITHUB_TOKEN", "GH_TOKEN", "BAD-NAME"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                await app.update_config({"action": "set_coordinator_secret", "name": name, "value": "bad"})
        for servers in ([], {"symphony": {"command": "evil"}}, {"Linear": {"command": "evil"}},
                        {"bad": {"args": []}}, {"bad": {"command": "x", "args": [3]}}):
            with self.subTest(servers=servers), self.assertRaises(ValueError):
                await app.update_config({"action": "set_custom_mcp_servers", "servers": servers})

    async def test_coordinator_discovers_skills_and_preserves_local_directories(self):
        app = self.app()
        agy = app.coordinator
        bundled = self.root / "bundled"
        checkout = app.runner.repo_dir("kianbahasadri/clusterfork") / "skills"
        installed = agy.home_dir / ".gemini/antigravity-cli/skills"
        for directory in (bundled / "discovered", bundled / "guaranine", checkout / "discovered",
                          checkout / "extra", installed / "guaranine", installed / "personal"):
            directory.mkdir(parents=True)
            (directory / "SKILL.md").write_text(f"skill from {directory}")
        (bundled / "no-skill").mkdir()
        with patch("symphony.antigravity.SKILL_ROOT", bundled):
            agy.install_skills()
            config_skills = (await app.config_state())["skills"]
        self.assertEqual((installed / "discovered").resolve(), checkout / "discovered")
        self.assertEqual((installed / "extra").resolve(), checkout / "extra")
        self.assertFalse((installed / "guaranine").is_symlink())
        self.assertFalse((installed / "personal").is_symlink())
        self.assertFalse((installed / "no-skill").exists())
        self.assertEqual([item["name"] for item in config_skills],
                         ["discovered", "extra", "guaranine", "personal"])
        self.assertEqual({item["name"]: item["scope"] for item in config_skills}, {
            "discovered": "coordinator",
            "extra": "coordinator",
            "guaranine": "coordinator + workers",
            "personal": "coordinator",
        })
        (installed / "personal" / "SKILL.md").write_text(
            "---\nname: personal-skill\ndescription: Custom local helper.\n---\nBody\n"
        )
        with patch("symphony.antigravity.SKILL_ROOT", bundled):
            parsed = {item["name"]: item for item in (await app.config_state())["skills"]}
        self.assertEqual(parsed["personal-skill"]["description"], "Custom local helper.")
        worker_skills = agy._prepare_worker_home("") / ".gemini/antigravity-cli/skills"
        self.assertEqual({path.name for path in worker_skills.iterdir()}, {"guaranine", "design-guide"})

    async def test_antigravity_env_mcp_config_and_tool_schemas(self):
        app = self.app()
        agy = app.coordinator
        with patch.dict(os.environ, {
            "GITHUB_TOKEN": "gh-tok",
            "LINEAR_API_KEY": "lin-tok",
            "OPENAI_API_KEY": "oa-secret",
            "OPENCODE_GO_API_KEY": "go-secret",
            "LINEAR_WEBHOOK_SECRET": "wh-secret",
            "DISPLAY": ":0",
        }, clear=True):
            coord_env = agy.agy_env(worker=False)
            worker_env = agy.agy_env(worker=True)
        self.assertEqual(coord_env["HOME"], str(self.home))
        self.assertEqual(coord_env["DBUS_SESSION_BUS_ADDRESS"], f"unix:path={self.home}/.no-dbus")
        self.assertEqual(coord_env["GH_TOKEN"], "gh-tok")
        self.assertEqual(coord_env["GITHUB_TOKEN"], "gh-tok")
        self.assertEqual(coord_env["LINEAR_API_KEY"], "lin-tok")
        self.assertEqual(coord_env["SYMPHONY_INTERNAL_TOKEN"], app.internal_token)
        self.assertIn(str(Path(__file__).resolve().parents[1]), coord_env["PYTHONPATH"].split(os.pathsep))
        self.assertEqual(worker_env["HOME"], str(agy.worker_account_home("")))
        self.assertFalse((agy.worker_account_home("") / ".gemini" / "config" / "mcp_config.json").exists())
        for secret in ("OPENAI_API_KEY", "OPENCODE_GO_API_KEY", "LINEAR_WEBHOOK_SECRET", "DISPLAY"):
            self.assertNotIn(secret, coord_env)
            self.assertNotIn(secret, worker_env)
        for secret in ("GITHUB_TOKEN", "GH_TOKEN", "LINEAR_API_KEY", "SYMPHONY_INTERNAL_TOKEN"):
            self.assertNotIn(secret, worker_env)

        # The template is the source of truth for custom servers.
        agy.save_custom_servers({"other": {"command": "other"}})
        with patch.dict(os.environ, {"LINEAR_API_KEY": "lin-tok"}, clear=False):
            agy.install_mcp_config()
            listed = await agy.mcp_servers()
        self.assertEqual(agy.mcp_config_path.stat().st_mode & 0o777, 0o600)
        saved_cfg = json.loads(agy.mcp_config_path.read_text())
        self.assertEqual(saved_cfg["mcpServers"]["other"], {"command": "other"})
        self.assertEqual(saved_cfg["mcpServers"]["symphony"]["args"], ["-m", "symphony.mcp_bridge"])
        self.assertEqual(saved_cfg["mcpServers"]["linear"], {
            "serverUrl": LINEAR_MCP_URL,
            "headers": {"Authorization": "Bearer lin-tok"},
        })
        self.assertIn("linear", [server["name"] for server in listed])
        self.assertNotIn("lin-tok", json.dumps(listed))

        # Missing or whitespace-only keys remove stale linear entries without touching others.
        with patch.dict(os.environ, {"LINEAR_API_KEY": "   "}, clear=False):
            agy.install_mcp_config()
        saved_cfg = json.loads(agy.mcp_config_path.read_text())
        self.assertNotIn("linear", saved_cfg["mcpServers"])
        self.assertEqual(saved_cfg["mcpServers"]["other"], {"command": "other"})
        self.assertEqual(agy.mcp_config_path.stat().st_mode & 0o777, 0o600)
        with patch.dict(os.environ, {"LINEAR_API_KEY": ""}, clear=False):
            agy.install_mcp_config()
        self.assertNotIn("linear", json.loads(agy.mcp_config_path.read_text())["mcpServers"])

        # Single-account worker homes isolate mcp_config, coordinator skills, and the bearer key.
        self.seed_agy_token()
        await agy.connect()
        first = agy.active_account
        with patch.dict(os.environ, {"LINEAR_API_KEY": "lin-tok", "GITHUB_TOKEN": "gh-tok"}, clear=False):
            coordinator_home = agy._prepare_account_home(first)
            default_env = agy.agy_env(worker=True)
            worker_env = agy.agy_env(worker=True, account_id=first)
        default_home = Path(default_env["HOME"])
        worker_home = Path(worker_env["HOME"])
        self.assertEqual(default_home, agy.worker_account_home(""))
        self.assertEqual(worker_home, agy.worker_account_home(first))
        for home in (default_home, worker_home):
            self.assertFalse((home / ".gemini" / "config" / "mcp_config.json").exists())
            self.assertFalse((home / ".gemini" / "antigravity-cli" / "skills" / "linear").exists())
            self.assertTrue((home / ".gemini/antigravity-cli/skills/design-guide/references").is_dir())
            self.assertEqual(
                (home / ".gemini" / "antigravity-cli" / "skills" / "guaranine").resolve(),
                (Path(__file__).resolve().parents[1] / "skills" / "guaranine").resolve(),
            )
            token = home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
            self.assertTrue(token.is_file())
            self.assertEqual(token.stat().st_mode & 0o777, 0o600)
            self.assertEqual(
                (home / ".gemini" / "antigravity-cli" / "brain").resolve(),
                (agy.home_dir / ".symphony-worker-accounts" / "brain").resolve(),
            )
        for env in (default_env, worker_env):
            self.assertNotIn("LINEAR_API_KEY", env)
            self.assertNotIn("GITHUB_TOKEN", env)
            self.assertNotIn("SYMPHONY_INTERNAL_TOKEN", env)
            self.assertIn("PIXI_CACHE_DIR", env)
            self.assertIn("RATTLER_CACHE_DIR", env)
        self.assertEqual(
            (coordinator_home / ".gemini" / "config" / "mcp_config.json").resolve(),
            agy.mcp_config_path.resolve(),
        )
        self.assertEqual(
            (coordinator_home / ".gemini" / "antigravity-cli" / "skills").resolve(),
            (agy.home_dir / ".gemini" / "antigravity-cli" / "skills").resolve(),
        )
        self.assertTrue((coordinator_home / ".gemini/antigravity-cli/skills/design-guide/assets").is_dir())
        self.assertEqual(
            (coordinator_home / ".gemini" / "antigravity-cli" / "skills" / "linear").resolve(),
            (Path(__file__).resolve().parents[1] / "skills" / "linear").resolve(),
        )
        self.assertEqual(
            (coordinator_home / ".gemini" / "antigravity-cli" / "skills" / "guaranine").resolve(),
            (Path(__file__).resolve().parents[1] / "skills" / "guaranine").resolve(),
        )

        # Stale worker config and disallowed skill links are removed before a worker run.
        stray_config = worker_home / ".gemini" / "config" / "mcp_config.json"
        stray_config.parent.mkdir(parents=True, exist_ok=True)
        stray_config.write_text("{}")
        stray_linear = worker_home / ".gemini" / "antigravity-cli" / "skills" / "linear"
        stray_linear.parent.mkdir(parents=True, exist_ok=True)
        stray_linear.mkdir()
        agy._prepare_worker_home(first)
        self.assertFalse(stray_config.exists())
        self.assertFalse(stray_linear.exists())
        self.assertTrue((worker_home / ".gemini" / "antigravity-cli" / "skills" / "guaranine").is_symlink())

        # Multi-account workers get distinct isolated homes; coordinator homes stay linked.
        second = await self.add_agy_account(agy, "second@example.test")
        with patch.dict(os.environ, {"LINEAR_API_KEY": "lin-tok", "GITHUB_TOKEN": "gh-tok"}, clear=False):
            second_worker = Path(agy.agy_env(worker=True, account_id=second)["HOME"])
            second_coordinator = agy._prepare_account_home(second)
        self.assertEqual(second_worker, agy.worker_account_home(second))
        self.assertNotEqual(second_worker, worker_home)
        self.assertFalse((second_worker / ".gemini" / "config" / "mcp_config.json").exists())
        self.assertFalse((second_worker / ".gemini" / "antigravity-cli" / "skills" / "linear").exists())
        self.assertTrue((second_worker / ".gemini" / "antigravity-cli" / "skills" / "guaranine").is_symlink())
        second_token = second_worker / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        self.assertEqual(second_token.stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(
            second_token.read_text(),
            (worker_home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").read_text(),
        )
        self.assertEqual(
            (second_coordinator / ".gemini" / "config" / "mcp_config.json").resolve(),
            agy.mcp_config_path.resolve(),
        )
        self.assertEqual(
            (second_coordinator / ".gemini" / "antigravity-cli" / "skills").resolve(),
            (agy.home_dir / ".gemini" / "antigravity-cli" / "skills").resolve(),
        )

        # A token refreshed in the worker home syncs back to the active account.
        refreshed = {
            "token": {"access_token": "refreshed-access", "refresh_token": "refreshed-refresh"},
            "email": "second@example.test",
        }
        second_token.write_text(json.dumps(refreshed))
        second_token.chmod(0o600)
        agy._sync_account_token(second, second_token)
        self.assertEqual(agy.accounts[second]["token"], refreshed)
        self.assertEqual(json.loads(agy.token_path.read_text()), refreshed)

        # Removing an account also removes its isolated worker home.
        agy.select_account(second)
        await agy.logout()
        self.assertFalse(second_worker.exists())

        # Tool schemas enforce strict validation and no longer expose pure-read duplicates.
        self.assertEqual(ESCALATION_MODEL, "gemini-4-hydrogen-high")
        self.assertEqual(RUNNER_ESCALATION_MODEL, "gemini-4-hydrogen-high")
        tools = {tool["name"]: tool for tool in TOOLS}
        self.assertEqual(tools["create_issue"]["inputSchema"], CREATE_ISSUE_SCHEMA)
        for name in ("set_plan", "set_issue_state", "create_issue", "list_repos", "worker_status",
                     "retry_task", "request_preview_changes", "list_repo_buttons", "set_repo_button",
                     "delete_repo_button", "render_diagram"):
            self.assertIn(name, tools)
        self.assertIn("state", CREATE_ISSUE_SCHEMA["properties"])
        self.assertIn("set_issue_state", INSTRUCTIONS)
        self.assertIn("set_plan", INSTRUCTIONS)
        self.assertIn("create_issue", INSTRUCTIONS)
        self.assertIn("official `linear` MCP server", INSTRUCTIONS)
        self.assertIn("https://api.linear.app/graphql", INSTRUCTIONS)
        self.assertIn("LINEAR_API_KEY", INSTRUCTIONS)
        self.assertIn("entityExternalLinkUpdate", INSTRUCTIONS)
        self.assertNotIn("enqueue_task", tools)
        self.assertNotIn("enqueue_task", INSTRUCTIONS)
        self.assertNotIn("list_issues", tools)
        self.assertNotIn("get_issue", tools)
        self.assertNotIn("approve_issue", tools)
        self.assertNotIn("spawn_worker", tools)
        self.assertNotIn("ship_worker", tools)
        for name, args in [
            ("set_plan", {"issue_id": ISSUE, "plan": 1}),
            ("set_issue_state", {"issue_id": "kian-101", "state": "Todo"}),
        ]:
            with self.subTest(name=name, args=args), \
                 self.assertRaisesRegex(ValueError, "Invalid|uppercase|required"):
                await app.tool(name, args)
        for name, args in [
            ("enqueue_task", {"repo": REPO, "prompt": "Fix menu"}),
            ("list_issues", {"repo": REPO}),
            ("get_issue", {"issue_id": ISSUE}),
            ("missing_tool", {}),
        ]:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Unknown tool"):
                await app.tool(name, args)

        # Activity text and tool summaries never persist or stream the Linear token.
        secret = "lin-secret-token-value"
        with patch.dict(os.environ, {"LINEAR_API_KEY": secret}, clear=False):
            clipped = _clip_activity_text(
                f"curl -H 'Authorization: Bearer {secret}' https://api.linear.app/graphql"
            )
            summary = _tool_summary(
                "run_command",
                {"CommandLine": f"curl -H 'Authorization: Bearer {secret}' https://api.linear.app/graphql"},
            )
        for text in (clipped, summary):
            self.assertNotIn(secret, text)
            self.assertIn("[redacted]", text)

    async def test_antigravity_context_usage_defaults_tracks_steps_and_persists(self):
        self.seed_agy_token()
        app = self.app()
        await app.coordinator.connect()
        self.assertEqual(app.coordinator.status(REPO)["contextUsed"], 0)
        step_usage = json.dumps({"input_tokens": 20_000, "cache_read_tokens": 230_000, "output_tokens": 10_000})
        with patch.dict(os.environ, {"FIXTURE_AGY_STEP_USAGE": step_usage}):
            await app.coordinator.respond(REPO, "Check context", self.repo)
        self.assertEqual(app.coordinator.status(REPO)["contextUsed"], 26)
        self.assertEqual(self.runner.thread(REPO)["context_used"], 26)

        restarted = Antigravity(self.runner, app.tool, home_dir=self.home)
        await restarted.connect()
        self.assertEqual(restarted.status(REPO)["contextUsed"], 26)

        await restarted.new_session(REPO)
        self.assertEqual(restarted.status(REPO)["contextUsed"], 0)

    async def test_antigravity_headless_oauth_login_cancel_and_logout_preserve_threads(self):
        app = self.app()
        self.runner.save_thread(REPO, "conv-keep", TOOLS_HASH, 10)

        # Start login via /login, confirm config action reuses active pending login.
        await app.handle(REPO, "/login", "/login")
        cfg = await app.update_config({"action": "antigravity_login"})
        self.assertEqual(
            cfg["antigravity"]["login"],
            {"url": "https://accounts.google.com/o/oauth2/auth?client_id=fixture&state=abc123"},
        )
        self.assertFalse(cfg["antigravity"]["signedIn"])

        # Cancel clears pending login and terminates child process cleanly.
        cancelled = await app.update_config({"action": "antigravity_cancel_login"})
        self.assertIsNone(cancelled["antigravity"]["login"])

        # Signed out status omits model name and model list cleanly.
        signed_out_status = (await app.state(0))["coordinator"]
        self.assertEqual(signed_out_status["model"], "")
        self.assertEqual(signed_out_status["models"], {})

        # Start again and submit valid authorization code -> saves 0600 token & signs in.
        await app.update_config({"action": "antigravity_login"})
        completed = await app.update_config({"action": "antigravity_complete_login", "code": "4/0A-fixture-code"})
        self.assertTrue(completed["antigravity"]["signedIn"])
        self.assertEqual(completed["antigravity"]["account"]["email"], "kian@example.test")
        self.assertIsNone(completed["antigravity"]["login"])
        self.assertEqual(app.coordinator.token_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual((await app.state(0))["coordinator"]["model"], "Gemini 4 Neon (High)")

        # Active turn blocks logout with BusyError.
        app.coordinator.turns[REPO] = "turn-busy"
        with self.assertRaises(BusyError):
            await app.update_config({"action": "antigravity_logout"})
        app.coordinator.turns.clear()

        # Logout removes token while preserving saved SQLite conversation rows.
        logged_out = await app.update_config({"action": "antigravity_logout"})
        self.assertFalse(logged_out["antigravity"]["signedIn"])
        self.assertFalse(app.coordinator.token_path.exists())
        self.assertEqual(self.runner.thread(REPO)["thread_id"], "conv-keep")

    async def test_antigravity_respond_streams_persists_conversation_handles_images_and_interrupts(self):
        self.seed_agy_token()
        app = self.app()
        app.repos[REPO] = [{"id": "project", "name": "Fixture"}]
        await app.coordinator.connect()

        name = self.runner.save_chat_image("png", PNG)
        images = [{"name": name, "type": "image/png"}]
        outcome = await app.respond(REPO, "Inspect this layout.", attachments=images)
        self.assertEqual(outcome, "completed")
        self.assertEqual(self.runner.thread(REPO)["thread_id"], "conv-1")
        rows = self.runner.rows("SELECT role, text FROM chat WHERE repo=? ORDER BY id", (REPO,))
        self.assertEqual(rows[-1], {"role": "assistant", "text": "Hello world"})
        calls = [json.loads(line) for line in (self.root / "agy-calls.jsonl").read_text().splitlines()]
        self.assertEqual(len(calls), 1)
        self.assertNotIn("--conversation", calls[0]["args"])
        prompt_arg = calls[0]["args"][calls[0]["args"].index("--print") + 1]
        self.assertIn(str(self.runner.chat_image_path(name)), prompt_arg)
        self.assertEqual(
            calls[0]["dbus"],
            f"unix:path={app.coordinator.account_home(app.coordinator.active_account)}/.no-dbus",
        )
        usage = self.runner.rows("SELECT * FROM token_usage WHERE source='coordinator'")
        self.assertEqual((usage[0]["input_tokens"], usage[0]["output_tokens"], usage[0]["total_tokens"]), (250, 40, 290))

        # Second turn resumes existing conversation ID via --conversation.
        await app.respond(REPO, "Follow-up")
        calls = [json.loads(line) for line in (self.root / "agy-calls.jsonl").read_text().splitlines()]
        self.assertIn("--conversation", calls[1]["args"])
        self.assertEqual(calls[1]["args"][calls[1]["args"].index("--conversation") + 1], "conv-1")

        # /interrupt kills a live agy turn cleanly and clears active turn state.
        with patch.dict(os.environ, {"FIXTURE_AGY_SLEEP": "10"}):
            turn_task = asyncio.create_task(app.respond(REPO, "Long running turn"))
            async with asyncio.timeout(3):
                while not app.coordinator.turn_for(REPO):
                    await asyncio.sleep(0.01)
            await app.submit({"project": "project", "text": "/interrupt"})
            result = await turn_task
        self.assertEqual(result, "interrupted")
        self.assertFalse((await app.state(0, project="project"))["canInterrupt"])

    async def add_agy_account(self, agy, email):
        await agy.login()
        await agy.complete_login("email:" + email)
        return agy.active_account

    async def test_antigravity_saved_accounts_survive_login_failures_refresh_restart_and_removal(self):
        self.seed_agy_token()
        app = self.app()
        agy = app.coordinator
        await agy.connect()
        first = agy.active_account
        second = await self.add_agy_account(agy, "second@example.test")
        self.assertEqual(len(agy.accounts), 2)
        self.assertNotEqual(first, second)
        self.assertEqual(agy.accounts_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(agy.token_path.stat().st_mode & 0o777, 0o600)
        cfg = await app.config_state()
        self.assertEqual(len(cfg["antigravity"]["accounts"]), 2)
        self.assertNotIn("access_token", json.dumps(cfg))
        self.assertNotIn("refresh_token", json.dumps(cfg))

        # Adding an account leaves the previous login available, including on failure/cancel.
        pending = await app.update_config({"action": "antigravity_login"})
        self.assertIsNotNone(pending["antigravity"]["login"])
        with self.assertRaisesRegex(RuntimeError, "did not complete"):
            await app.update_config({"action": "antigravity_complete_login", "code": "bad-code"})
        self.assertEqual(agy._read_token_data()["email"], "second@example.test")
        await agy.login()
        await agy.cancel_login()
        self.assertEqual(agy._read_token_data()["email"], "second@example.test")

        # agy refreshes its own native token; switching must snapshot the latest value.
        data = agy._read_token_data()
        data["token"]["access_token"] = "refreshed-canary"
        agy.token_path.write_text(json.dumps(data))
        await app.update_config({"action": "antigravity_select_account", "accountId": first})
        await app.update_config({"action": "antigravity_select_account", "accountId": second})
        self.assertEqual(agy._read_token_data()["token"]["access_token"], "refreshed-canary")
        agy.token_path.unlink()  # Simulate restart during an unfinished add-account flow.
        restarted = Antigravity(self.runner, None, home_dir=self.home)
        await restarted.connect()
        self.assertEqual(restarted.active_account, second)
        self.assertEqual(restarted._read_token_data()["token"]["access_token"], "refreshed-canary")
        await restarted.logout()
        self.assertEqual(restarted.active_account, first)
        self.assertEqual(restarted._read_token_data()["email"], "kian@example.test")
        self.assertNotIn(second, restarted.accounts)

    async def test_antigravity_rotates_by_model_quota_and_waits_for_active_jobs(self):
        self.seed_agy_token()
        app = self.app()
        agy = app.coordinator
        await agy.connect()
        first = agy.active_account
        second = await self.add_agy_account(agy, "second@example.test")
        third = await self.add_agy_account(agy, "third@example.test")
        future = int(time.time()) + 3600
        agy.accounts[second]["limits"] = {"weekly": {"left": 0, "resetsAt": future}}
        agy.select_account(first)
        agy.rate_limits = {"5h": {"left": 0, "resetsAt": future},
                           "other5h": {"left": 80, "resetsAt": future}}
        self.assertFalse(agy.rotate_account("claude-sonnet-5-5-high"))
        agy._begin_account_use(first)
        # Per-account isolation lets selecting/adding accounts proceed while active account removal waits.
        with self.assertRaises(BusyError):
            await agy.logout()
        agy.select_account(third)
        self.assertEqual(agy.active_account, third)
        agy.select_account(first)
        agy._end_account_use(first)
        self.assertTrue(agy.rotate_account())
        self.assertEqual(agy.active_account, third)

        # Quota errors without reset metadata have a bounded cooldown that survives restart.
        agy.record_usage_error("quota exceeded")
        agy._save_accounts()
        restarted = Antigravity(self.runner, None, home_dir=self.home)
        await restarted.connect()
        self.assertFalse(restarted.rotate_account())  # All three accounts unavailable.
        with self.assertRaisesRegex(RuntimeError, "saved accounts"):
            restarted.prepare_account(restarted.current_model())
        restarted.accounts[first]["limits"]["5h"]["resetsAt"] = time.time() - 1
        self.assertTrue(restarted.rotate_account())
        self.assertEqual(restarted.active_account, first)

    async def test_antigravity_account_names_persist_validate_and_alternate_new_sessions(self):
        self.seed_agy_token()
        app = self.app()
        agy = app.coordinator
        await agy.connect()
        first = agy.active_account
        second = await self.add_agy_account(agy, "second@example.test")

        # Fallback label before custom names are set.
        self.assertEqual(agy.account_label(first), "kian@example.test")
        self.assertEqual(agy.account_label(second), "second@example.test")

        # Rename both accounts via config endpoint; stored in SQLite settings, not credential files.
        cfg = await app.update_config({"action": "antigravity_rename_account", "accountId": first, "name": "  Work  "})
        self.assertEqual(next(a for a in cfg["antigravity"]["accounts"] if a["id"] == first)["label"], "Work")
        await app.update_config({"action": "antigravity_rename_account", "accountId": second, "name": "Personal"})
        self.assertNotIn("Work", agy.accounts_path.read_text(encoding="utf-8"))
        self.assertNotIn("Work", agy.token_path.read_text(encoding="utf-8"))

        # Validation rejects empty, too-long, control chars, and case-insensitive duplicates.
        for bad_name, pattern in [
            ("", "1 and 40"),
            ("   ", "1 and 40"),
            ("x" * 41, "1 and 40"),
            ("bad\nname", "1 and 40"),
            ("work", "already in use"),
            ("kian@example.test", "already in use"),
        ]:
            with self.subTest(name=bad_name), self.assertRaisesRegex(ValueError, pattern):
                await app.update_config({"action": "antigravity_rename_account", "accountId": second, "name": bad_name})

        # Custom names survive restart.
        restarted = Antigravity(self.runner, app.tool, home_dir=self.home)
        await restarted.connect()
        self.assertEqual(restarted.account_label(first), "Work")
        self.assertEqual(restarted.account_label(second), "Personal")

        # New sessions alternate through saved accounts and show the custom name in status().
        restarted.select_account(first)
        second_repo = "owner/second"
        self.add_repo(second_repo)
        (self.root / "agy-calls.jsonl").unlink(missing_ok=True)
        await restarted.respond(REPO, "Hello repo 1", self.repo)
        self.assertEqual(restarted.status(REPO)["account"], "Work")
        await restarted.respond(second_repo, "Hello repo 2", self.runner.repo_dir(second_repo))
        self.assertEqual(restarted.status(second_repo)["account"], "Personal")

        # /new alternates the repo's session to the next account immediately.
        await restarted.new_session(REPO)
        self.assertEqual(restarted.status(REPO)["account"], "Work")
        await restarted.new_session(REPO)
        self.assertEqual(restarted.status(REPO)["account"], "Personal")
        await restarted.respond(REPO, "Hello new session", self.repo)
        calls = [json.loads(line) for line in (self.root / "agy-calls.jsonl").read_text().splitlines()]
        self.assertEqual([c["account"] for c in calls], ["kian@example.test", "second@example.test", "second@example.test"])

        # Removing an account cleans up its stored display name.
        restarted.select_account(second)
        await restarted.logout()
        self.assertNotIn(second, restarted.account_names())

    async def test_unlimited_concurrent_coordinators_and_workers(self):
        self.seed_agy_token()
        app = self.app()
        await app.coordinator.connect()
        second_repo = "owner/second"
        self.add_repo(second_repo)
        app.repos[REPO] = [{"id": "project", "name": "Fixture"}]
        app.repos[second_repo] = [{"id": "beta", "name": "Beta"}]

        # 1. Two repositories run coordinator turns simultaneously in parallel.
        started = {REPO: asyncio.Event(), second_repo: asyncio.Event()}
        release = asyncio.Event()

        async def parallel_respond(repo, text, cwd, attachments=()):
            app.coordinator.turns[repo] = f"turn-{repo}"
            started[repo].set()
            await asyncio.wait_for(release.wait(), 5)
            app.coordinator.turns.pop(repo, None)
            self.runner.chat("assistant", f"Done {repo}", repo=repo)
            return "completed"

        pump = asyncio.create_task(app.pump())
        try:
            with patch.object(app.coordinator, "respond", side_effect=parallel_respond):
                await app.submit({"project": "project", "text": "Hi A"})
                await app.submit({"project": "beta", "text": "Hi B"})
                await asyncio.wait_for(asyncio.gather(started[REPO].wait(), started[second_repo].wait()), 5)
                mid = await app.state(0, project="project")
                self.assertEqual(mid["workByRepo"].get(REPO), "working")
                self.assertEqual(mid["workByRepo"].get(second_repo), "working")
                release.set()
                async with asyncio.timeout(5):
                    while app.any_busy() or app.any_queued():
                        await asyncio.sleep(0.01)
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

        # 2. More than 3 workers across distinct repos dispatch simultaneously without a cap,
        # while multiple tasks in the same repo stay strictly sequential.
        for i in range(4):
            self.queue_task(f"owner/repo-{i}", f"Task R{i}")
        self.queue_task(second_repo, "Task B1")
        self.queue_task(REPO, "Task A1")
        seventh = self.queue_task(REPO, "Task A2")["issue"]
        started_workers = []

        async def fake_worker(issue):
            started_workers.append(issue)
            self.runner.change(issue, phase="done")

        with patch.object(self.runner, "run_worker", side_effect=fake_worker):
            dispatched = await self.runner.dispatch_queued()
        self.assertEqual(len(dispatched), 6)
        self.assertEqual(self.runner.task(seventh)["phase"], "queued")
        await asyncio.gather(*list(self.runner.jobs))
        with patch.object(self.runner, "run_worker", side_effect=fake_worker):
            dispatched_next = await self.runner.dispatch_queued()
        self.assertEqual(dispatched_next, [seventh])
        await asyncio.gather(*list(self.runner.jobs))
        self.assertEqual(len(started_workers), 7)

    async def test_dispatch_queued_holds_issues_with_open_linear_blockers(self):
        self.queue_linear_todo(ISSUE)
        blocker_state = {"name": "In Progress", "type": "started"}
        original_issue = self.linear.issue

        async def issue_with_blocker(identifier):
            data = await original_issue(identifier)
            data["inverseRelations"] = {
                "nodes": [
                    {"type": "blocks", "issue": {"id": "blk-1", "identifier": "KIAN-900", "state": dict(blocker_state)}},
                    {"type": "related", "issue": {"id": "rel-1", "identifier": "KIAN-901", "state": {"name": "Backlog", "type": "backlog"}}},
                ]
            }
            return data

        with patch.object(self.linear, "issue", side_effect=issue_with_blocker):
            self.assertEqual(await self.runner.dispatch_queued(), [])
            self.assertEqual(self.runner.task(ISSUE)["phase"], "queued")
            self.assertIn("KIAN-900", self.runner.task(ISSUE)["detail"] or "")
            self.assertEqual(self.linear.state["name"], "Todo")

            blocker_state["name"] = "Done"
            blocker_state["type"] = "completed"
            with patch.object(self.runner, "run_worker", new_callable=AsyncMock):
                self.assertEqual(await self.runner.dispatch_queued(), [ISSUE])
            await asyncio.gather(*list(self.runner.jobs))
            self.assertEqual(self.linear.state["name"], "In Progress")

    async def test_migrate_schema_requeues_duplicate_active_repo_rows_and_enforces_lock(self):
        with self.runner.db:
            self.runner.db.execute("DROP INDEX IF EXISTS repo_active_lock")
            self.runner.db.execute(
                """INSERT INTO tasks(issue,project,repo,title,plan,phase,updated)
                   VALUES ('KIAN-10','project',?,'First','Plan','working',1),
                          ('KIAN-11','project',?,'Second','Plan','working',2)""",
                (REPO, REPO),
            )
        self.runner._migrate_schema()
        self.assertEqual(self.runner.task("KIAN-10")["phase"], "working")
        self.assertEqual(self.runner.task("KIAN-11")["phase"], "queued")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.runner.db:
                self.runner.db.execute(
                    "UPDATE tasks SET phase='working' WHERE issue='KIAN-11'"
                )

    async def test_session_reset_boundaries_for_new_tools_hash_and_lost_conversation(self):
        app = self.app()
        first = self.runner.chat("user", "Earlier question", repo=REPO)
        last = self.runner.chat("assistant", "Earlier answer", repo=REPO)
        self.runner.save_thread(REPO, "conv-old", "stale-tools-hash")

        with patch.object(self.runner, "summarize_chat", return_value="Earlier context") as worker:
            reset = app.coordinator.reconcile_stale_threads()
            await asyncio.wait_for(self.runner.summary_jobs[(REPO, first, last)], 3)
            worker.assert_awaited_once()
        self.assertEqual(reset, [REPO])
        self.assertIsNone(self.runner.thread(REPO))
        latest = self.runner.latest_chat(REPO)
        meta = json.loads(latest["meta"])
        self.assertEqual(meta["kind"], "new_session")
        self.assertEqual(meta["reason"], "tools_updated")

        # Calling reconcile again or on an empty repo does not duplicate reset notices.
        self.runner.save_thread("owner/empty", "conv-empty", "stale-tools-hash")
        app.coordinator.reconcile_stale_threads()
        self.assertIsNone(self.runner.latest_chat("owner/empty"))

        # Explicit /new records a structured manual session boundary.
        await app.handle(REPO, "/new", "/new")
        after_new = self.runner.latest_chat(REPO)
        self.assertEqual(after_new["text"], "Started a new coordinator session.")
        self.assertEqual(json.loads(after_new["meta"]), {"kind": "new_session", "reason": "manual"})

    async def test_appearance_config_chat_timestamps_and_chip_work_details(self):
        app = self.app()
        app.repos = {REPO: [{"id": "p1", "name": "Fixture"}]}
        app.issue_snapshot = [{
            "id": "p1", "repo": REPO, "name": "Fixture",
            "issues": [{"identifier": ISSUE, "state": {"name": "Backlog", "type": "backlog"}}],
        }]
        self.runner.chat("user", "Plan it", repo=REPO)
        self.runner.chat(
            "system", "Proposed plan", repo=REPO,
            meta={"kind": "plan_proposal", "issue": ISSUE, "planHash": "h1"},
        )
        cfg = await app.update_config({"action": "set_appearance", "showTimestamps": True, "theme": "dark",
                                       "syntaxTheme": "nord"})
        appearance = {"showTimestamps": True, "theme": "dark", "syntaxTheme": "nord"}
        self.assertEqual(cfg["appearance"], appearance)
        reloaded = Runner(self.root, self.linear)
        self.addCleanup(reloaded.db.close)
        self.assertEqual(self.app(reloaded).appearance_state(), appearance)
        with self.assertRaisesRegex(ValueError, "syntaxTheme"):
            await app.update_config({"action": "set_appearance", "theme": "light", "syntaxTheme": "invalid"})
        state = await app.state(0, project="p1")
        self.assertEqual(state["appearance"], appearance)
        self.assertEqual(state["workByRepo"].get(REPO), "waiting")
        self.assertTrue(state["repoWorkDetail"][REPO]["waiting"])
        self.assertIsInstance(state["messages"][0]["createdAt"], float)

        # Coordinator + worker simultaneously working populates both flags in repoWorkDetail.
        app.coordinator.turns[REPO] = "turn-1"
        with self.runner.db:
            self.runner.db.execute(
                "INSERT INTO tasks(issue,project,repo,title,plan,phase,updated) VALUES ('KIAN-99','project',?, 'W','P','working',1)",
                (REPO,),
            )
        state2 = await app.state(0, project="p1")
        self.assertEqual(state2["workByRepo"][REPO], "working")
        self.assertTrue(state2["repoWorkDetail"][REPO]["worker"])
        self.assertTrue(state2["repoWorkDetail"][REPO]["coordinator"])

    async def test_antigravity_quota_response_cannot_cross_account_switches(self):
        self.seed_agy_token()
        agy = self.app().coordinator
        await agy.connect()
        first = agy.active_account
        second = await self.add_agy_account(agy, "second@example.test")
        started = threading.Event()
        release = threading.Event()

        def fetch(_):
            started.set()
            if not release.wait(5):
                raise RuntimeError("Fixture quota fetch stalled.")
            return {"5h": {"left": 0, "resetsAt": time.time() + 3600}}, "Wrong plan"

        with patch("symphony.antigravity.fetch_code_assist_quota", side_effect=fetch):
            pending = asyncio.create_task(agy.refresh_quota())
            try:
                async with asyncio.timeout(3):
                    while not started.is_set():
                        await asyncio.sleep(0.01)
                agy.select_account(first)
                agy.select_account(second)  # Even switching away and back invalidates the response.
            finally:
                release.set()
                await asyncio.wait_for(pending, 5)
        self.assertEqual(agy.rate_limits, {})
        self.assertNotEqual(agy.account_info.get("plan"), "Wrong plan")
        started.clear()
        release.clear()
        with patch("symphony.antigravity.fetch_code_assist_quota", side_effect=fetch):
            pending = asyncio.create_task(agy.refresh_quota())
            try:
                async with asyncio.timeout(3):
                    while not started.is_set():
                        await asyncio.sleep(0.01)
                await agy.logout()
                await agy.logout()
            finally:
                release.set()
                await asyncio.wait_for(pending, 5)
        self.assertEqual(agy.accounts, {})
        self.assertEqual(agy.rate_limits, {})

    async def test_antigravity_quota_failure_resumes_once_per_account_without_replaying_request(self):
        self.seed_agy_token()
        agy = self.app().coordinator
        await agy.connect()
        first = agy.active_account
        second = await self.add_agy_account(agy, "second@example.test")
        agy.select_account(first)
        (self.root / "agy-calls.jsonl").unlink(missing_ok=True)
        with patch.dict(os.environ, {"FIXTURE_AGY_QUOTA_ACCOUNT": "kian@example.test"}):
            self.assertEqual(await agy.respond(REPO, "Perform this action exactly once", self.repo), "completed")
        calls = [json.loads(line) for line in (self.root / "agy-calls.jsonl").read_text().splitlines()]
        self.assertEqual([c["account"] for c in calls], ["kian@example.test", "second@example.test"])
        self.assertEqual(calls[1]["args"][-2:], ["--conversation", "conv-quota"])
        retry_prompt = calls[1]["args"][calls[1]["args"].index("--print") + 1]
        self.assertIn("Continue the previous request", retry_prompt)
        self.assertNotIn("Perform this action exactly once", retry_prompt)
        self.assertEqual(agy.active_account, second)
        self.assertEqual(agy.account_users, 0)

        # Both accounts now reject requests: bounded attempts, no rotation loop.
        agy.accounts[first]["blocked"] = {}
        (self.root / "agy-calls.jsonl").unlink()
        with patch.dict(os.environ, {"FIXTURE_AGY_QUOTA_ACCOUNT": "*"}):
            with self.assertRaisesRegex(RuntimeError, "RESOURCE_EXHAUSTED"):
                await asyncio.wait_for(agy.respond(REPO, "More work", self.repo), 5)
        self.assertEqual(len((self.root / "agy-calls.jsonl").read_text().splitlines()), 2)
        self.assertEqual(agy.account_users, 0)

    async def test_antigravity_escalation_resumes_on_next_account_and_releases_pin(self):
        self.seed_agy_token()
        agy = self.app().coordinator
        await agy.connect()
        first = agy.active_account
        second = await self.add_agy_account(agy, "second@example.test")
        agy.select_account(first)
        issue = self.queue_task(REPO, "Test worker")["issue"]
        with patch.dict(os.environ, {"FIXTURE_AGY_QUOTA_ACCOUNT": "kian@example.test"}):
            with BytesIO() as log:
                result = await agy.run_escalation_worker(issue, REPO, "Worker task", self.repo, log, timeout=5)
        self.assertEqual(result, ESCALATION_MODEL)
        self.assertEqual(agy.active_account, second)
        self.assertEqual(agy.account_users, 0)

        entered = asyncio.Event()
        release = asyncio.Event()

        async def running(*args, **kwargs):
            entered.set()
            await asyncio.wait_for(release.wait(), 5)
            return ESCALATION_MODEL

        with patch.object(agy, "_run_escalation_worker", side_effect=running):
            task = asyncio.create_task(agy.run_escalation_worker(issue, REPO, "Worker task", self.repo, BytesIO(), timeout=5))
            try:
                await asyncio.wait_for(entered.wait(), 3)
                self.assertTrue(agy.accounts_busy())
                # Switching default account still works; removing the in-use account is refused.
                agy.select_account(first)
                self.assertEqual(agy.active_account, first)
            finally:
                release.set()
                await asyncio.wait_for(task, 5)
        self.assertFalse(agy.accounts_busy())

    async def test_antigravity_login_expiry_restores_account_and_spawn_failure_releases_pin(self):
        self.seed_agy_token()
        agy = self.app().coordinator
        await agy.connect()
        await agy.login()
        process = agy.login_process
        agy.login_expires = time.monotonic() - 1
        with patch.object(agy, "refresh_models", new_callable=AsyncMock), \
             patch.object(agy, "refresh_quota", new_callable=AsyncMock):
            poll = asyncio.create_task(agy.poll_status())
            try:
                async with asyncio.timeout(3):
                    while agy.login_pending or agy.login_process is not None:
                        await asyncio.sleep(0.01)
            finally:
                poll.cancel()
                await asyncio.gather(poll, return_exceptions=True)
        self.assertIsNotNone(process.returncode)
        self.assertEqual(agy._read_token_data()["email"], "kian@example.test")
        with patch("symphony.antigravity.asyncio.create_subprocess_exec", side_effect=OSError("spawn failed")):
            with self.assertRaisesRegex(OSError, "spawn failed"):
                await agy.respond(REPO, "Test", self.repo)
        self.assertFalse(agy.accounts_busy())

    async def test_antigravity_missing_conversation_never_replays_a_failed_action(self):
        self.seed_agy_token()
        agy = self.app().coordinator
        await agy.connect()
        first = agy.active_account
        await self.add_agy_account(agy, "second@example.test")
        agy.select_account(first)
        with patch.dict(os.environ, {"FIXTURE_AGY_ERROR": "quota exceeded"}):
            with self.assertRaisesRegex(RuntimeError, "quota exceeded"):
                await agy.respond(REPO, "Perform an action", self.repo)
        self.assertIsNone(self.runner.thread(REPO))
        self.assertEqual(agy.active_account, first)
        self.assertTrue(agy.rotate_account())

    async def test_antigravity_poll_does_not_restore_old_token_while_login_finishes(self):
        self.seed_agy_token()
        agy = self.app().coordinator
        await agy.connect()
        await agy.login()
        process = agy.login_process
        at_eof = asyncio.Event()
        release = asyncio.Event()
        polled = asyncio.Event()
        read_chunk = agy._read_pty_chunk

        async def hold_eof(fd):
            chunk = await read_chunk(fd)
            if chunk is None:
                await asyncio.wait_for(process.wait(), 3)
                at_eof.set()
                await asyncio.wait_for(release.wait(), 3)
            return chunk

        with patch.object(agy, "_read_pty_chunk", side_effect=hold_eof), \
             patch.object(agy, "refresh_models", new_callable=AsyncMock), \
             patch.object(agy, "refresh_quota", side_effect=lambda: polled.set()):
            completing = asyncio.create_task(agy.complete_login("email:second@example.test"))
            poll = None
            try:
                await asyncio.wait_for(at_eof.wait(), 3)
                poll = asyncio.create_task(agy.poll_status())
                await asyncio.wait_for(polled.wait(), 3)
                self.assertTrue(agy.login_pending)
                login_token = agy.login_home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
                self.assertEqual(agy._read_token_data(login_token)["email"], "second@example.test")
                self.assertEqual(agy._read_token_data()["email"], "kian@example.test")
            finally:
                release.set()
                await asyncio.wait_for(completing, 5)
                if poll:
                    poll.cancel()
                    await asyncio.gather(poll, return_exceptions=True)
        self.assertEqual(agy.account_info["email"], "second@example.test")
        self.assertEqual(len(agy.accounts), 2)

    async def test_antigravity_quota_parsing_and_80_percent_escalation_guard(self):
        future_short = "2099-01-01T00:00:00Z"
        responses = [
            {"cloudaicompanionProject": "proj-1", "currentTier": {"name": "Pro"}},
            {"groups": [
                {"groupId": "gemini", "buckets": [
                    {"bucketId": "gemini-5h", "remainingFraction": 0.72, "resetTime": future_short},
                    {"bucketId": "gemini-weekly", "remainingFraction": 0.45, "resetTime": future_short},
                ]},
                {"buckets": [
                    {"bucketId": "3p-5h", "remainingFraction": 0.87, "resetTime": future_short},
                    {"bucketId": "3p-weekly", "remainingFraction": 0.90, "resetTime": future_short},
                ]},
            ]},
        ]
        with patch("symphony.antigravity._code_assist_post", side_effect=responses):
            limits, tier = fetch_code_assist_quota("fixture-token")
        self.assertEqual(tier, "Pro")
        self.assertEqual(limits["5h"]["left"], 72)
        self.assertEqual(limits["weekly"]["left"], 45)
        self.assertEqual(limits["other5h"]["left"], 87)
        self.assertEqual(limits["otherWeekly"]["left"], 90)

        agy = Antigravity(self.runner, None, home_dir=self.home)
        self.assertEqual(agy.can_auto_escalate()[0], False)
        agy.account = "antigravity"
        agy.quota_checked_at = time.time()
        agy.rate_limits = {"5h": {"left": 21, "resetsAt": None}, "weekly": {"left": 50, "resetsAt": None}}
        self.assertEqual(agy.can_auto_escalate(), (True, ""))
        agy.rate_limits = {"5h": {"left": 20, "resetsAt": None}, "weekly": {"left": 50, "resetsAt": None}}
        allowed, reason = agy.can_auto_escalate()
        self.assertFalse(allowed)
        self.assertIn("20% left", reason)
        agy.rate_limits = {"5h": {"left": 80, "resetsAt": None}, "weekly": {"left": 15, "resetsAt": None}}
        allowed, reason = agy.can_auto_escalate()
        self.assertFalse(allowed)
        self.assertIn("weekly", reason)
        agy.rate_limits["weekly"]["resetsAt"] = time.time() - 1
        self.assertEqual(agy.can_auto_escalate(), (True, ""))

    async def test_antigravity_usage_exhaustion_alerts_once_recovers_and_handles_turn_failures(self):
        self.seed_agy_token()
        app = self.app()
        app.repos[REPO] = [{"id": "project", "name": "Fixture"}]
        agy = app.coordinator
        await agy.connect()
        self.runner.save_setting("view", "project")

        exhausted_limits = ({
            "5h": {"left": 0, "resetsAt": 1800000000}, "weekly": {"left": 40, "resetsAt": 1800500000},
            "other5h": {"left": 87, "resetsAt": 1800007200}, "otherWeekly": {"left": 94, "resetsAt": 1800507200},
        }, "Pro")
        with patch("symphony.antigravity.fetch_code_assist_quota", return_value=exhausted_limits):
            await agy.refresh_quota()
            await agy.refresh_quota()
        state = await app.state(0, project="project")
        self.assertTrue(state["usageAlert"]["active"])
        self.assertEqual(state["usageAlert"]["windows"], ["5h"])
        self.assertEqual(state["usageAlert"]["resetsAt"], 1800000000)
        notices = [m for m in state["messages"] if m["role"] == "system"]
        self.assertEqual(len(notices), 1)
        self.assertIn("5h at 0%", notices[0]["text"])
        self.runner.save_setting("model", "claude-sonnet-5-5-low")
        claude = await app.state(0, project="project")
        self.assertEqual(claude["coordinator"]["rateLimits"], {
            "5h": exhausted_limits[0]["other5h"], "weekly": exhausted_limits[0]["otherWeekly"],
        })
        self.assertIsNone(claude["usageAlert"])
        self.assertFalse(agy.can_auto_escalate()[0])
        self.runner.save_setting("model", "gemini-4-neon-high")

        recovered_limits = ({"5h": {"left": 65, "resetsAt": 1800000000}, "weekly": {"left": 40, "resetsAt": 1800500000}}, "Pro")
        with patch("symphony.antigravity.fetch_code_assist_quota", return_value=recovered_limits):
            await agy.refresh_quota()
        self.assertIsNone((await app.state(0, project="project"))["usageAlert"])

        # Turn hitting quota records usageAlert once without pausing OpenCode Go Flash workers.
        with patch.object(app, "respond", new_callable=AsyncMock,
                          side_effect=RuntimeError("RESOURCE_EXHAUSTED: quota exceeded")):
            await app.submit({"project": "project", "text": "Hello"})
            await self.pump_until(app, lambda: app.coordinator.usage_error is not None)
        err_state = await app.state(0, project="project")
        self.assertTrue(err_state["usageAlert"]["active"])
        self.assertEqual(err_state["usageAlert"]["source"], "turn_error")
        self.assertEqual(self.runner.setting("paused"), "")
        self.assertFalse(agy.can_auto_escalate()[0])

        await agy.logout()
        self.assertIsNone((await app.state(0, project="project"))["usageAlert"])

    async def test_quota_display_ignores_expired_windows_and_old_snapshots(self):
        self.seed_agy_token()
        agy = self.app().coordinator
        await agy.connect()
        now = time.time()
        limits = {"5h": {"left": 3, "resetsAt": now - 1}, "weekly": {"left": 19, "resetsAt": now + 3600}}
        with patch("symphony.antigravity.fetch_code_assist_quota", return_value=(limits, "Pro")):
            await agy.refresh_quota()
        self.assertEqual(agy.status()["rateLimits"], {"weekly": limits["weekly"]})
        self.assertFalse(agy.can_auto_escalate()[0])
        agy.accounts[agy.active_account]["checkedAt"] = now - 121
        self.assertEqual(agy.status()["rateLimits"], {})
        self.assertEqual(agy.saved_accounts()[0]["rateLimits"], {})
        self.assertEqual(agy.can_auto_escalate(), (True, ""))

    async def test_mcp_bridge_and_internal_tool_endpoint_enforce_bearer_auth(self):
        init = mcp_handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "symphony")
        listed = mcp_handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertNotIn("enqueue_task", tool_names)
        self.assertIn("create_issue", tool_names)
        self.assertIn("kubectl", tool_names)
        self.assertIsNone(mcp_handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}))

        created_todo = {**CREATED_ISSUE, "identifier": "KIAN-201",
                        "state": {"id": "todo", "name": "Todo", "type": "unstarted"}}
        app, _mocks = self.create_issue_fixture(
            labels=[{"id": "preview", "name": "Preview"}],
            create=AsyncMock(return_value=created_todo),
        )
        app.repos = {REPO: [{"id": "project", "name": "Fixture"}]}
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.loop = asyncio.get_running_loop()
        server.app = app
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/internal/tool"

        # Wrong token fails closed with isError=True.
        with patch.dict(os.environ, {"SYMPHONY_INTERNAL_URL": url, "SYMPHONY_INTERNAL_TOKEN": "wrong"}):
            denied = await asyncio.to_thread(mcp_handle_message, {
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "worker_status", "arguments": {}},
            })
        self.assertTrue(denied["result"]["isError"])

        # Valid token dispatches create_issue(state="Todo", labels=["Preview"]) into Symphony's runner immediately.
        with patch.dict(os.environ, {"SYMPHONY_INTERNAL_URL": url, "SYMPHONY_INTERNAL_TOKEN": app.internal_token}):
            ok = await asyncio.to_thread(mcp_handle_message, {
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "create_issue", "arguments": {
                    "repo": REPO, "title": "Widen the dropdown",
                    "description": "Widen the dropdown shown in the screenshot",
                    "priority": 3, "estimate": 1, "state": "Todo", "labels": ["Preview"],
                }},
            })
        self.assertFalse(ok["result"]["isError"])
        payload = json.loads(ok["result"]["content"][0]["text"])
        self.assertEqual(payload["identifier"], "KIAN-201")
        self.assertEqual(self.runner.task("KIAN-201")["phase"], "queued")
        self.assertTrue(self.runner.task("KIAN-201")["preview"])

        call = {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {"name": "kubectl", "arguments": {"args": ["get", "pods"]}}}
        app.coordinator.turns[REPO] = "turn-kube"
        app.coordinator.kubectl_approval_seconds = 2
        with patch.dict(os.environ, {"SYMPHONY_INTERNAL_URL": url, "SYMPHONY_INTERNAL_TOKEN": app.internal_token}):
            no_turn = await asyncio.wait_for(asyncio.to_thread(mcp_handle_message, call), 3)
            self.assertTrue(no_turn["result"]["isError"])
            self.assertFalse(app.coordinator.kubectl_active)
            with patch.dict(os.environ, {"SYMPHONY_TURN_ID": "turn-kube"}):
                pending = asyncio.create_task(asyncio.to_thread(mcp_handle_message, call))
                self.addAsyncCleanup(self.cancel_test_request, pending)
                async with asyncio.timeout(2):
                    while REPO not in app.coordinator.kubectl_active:
                        await asyncio.sleep(.01)
                card = app.coordinator.kubectl_cards[REPO][-1]
                await app.approve_kubectl({"id": card["id"], "decision": "reject"})
                denied = await asyncio.wait_for(pending, 3)
                self.assertTrue(denied["result"]["isError"])
                self.assertIn("rejected", denied["result"]["content"][0]["text"])

    async def test_mcp_command_lists_symphony_and_configured_servers(self):
        app = self.app()
        await app.coordinator.connect()
        await app.handle(REPO, "/mcp", "/mcp")
        output = self.runner.rows("SELECT text, repo FROM chat ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(output["repo"], REPO)
        for name in ("list_repos", "set_plan", "worker_status", "retry_task",
                     "create_issue", "set_issue_state"):
            self.assertIn(name, output["text"])
        self.assertNotIn("enqueue_task", output["text"])
        self.assertIn("symphony [configured]", output["text"])

    async def test_per_repo_sessions_isolate_threads_chat_and_new_command(self):
        second = "owner/second"
        second_path = self.add_repo(second, "# Second rules\n\n- ONLY-SECOND-RULE\n")
        (self.repo / "AGENTS.md").write_text("# First rules\n\n- ONLY-FIRST-RULE\n")
        self.git(self.repo, "add", "AGENTS.md")
        self.git(self.repo, "commit", "-m", "Add first rules")
        self.git(self.repo, "push", "origin", "main")

        app = self.app()
        app.repos = {
            REPO: [{"id": "alpha", "name": "Alpha"}, {"id": "alpha-2", "name": "Alpha Two"}],
            second: [{"id": "beta", "name": "Beta"}],
        }
        self.runner.chat("system", "Legacy global entry", repo="")
        await app.submit({"project": "alpha", "text": "Hello first"})
        await app.submit({"project": "beta", "text": "Hello second"})
        self.runner.chat("assistant", "Reply first", repo=REPO)
        self.runner.chat("assistant", "Reply second", repo=second)

        first_state = await app.state(0, project="alpha")
        shared_state = await app.state(0, project="alpha-2")
        second_state = await app.state(0, project="beta")
        self.assertEqual([m["text"] for m in first_state["messages"]], ["Hello first", "Reply first"])
        self.assertEqual([m["text"] for m in shared_state["messages"]], ["Hello first", "Reply first"])
        self.assertEqual([m["text"] for m in second_state["messages"]], ["Hello second", "Reply second"])
        self.assertEqual(first_state["repoActivity"][REPO], first_state["messages"][-1]["id"])
        self.assertEqual(first_state["repoActivity"][second], second_state["messages"][-1]["id"])

        self.runner.save_thread(REPO, "conv-a1", TOOLS_HASH)
        self.runner.save_thread(second, "conv-b1", TOOLS_HASH)
        await app.handle(REPO, "/new", "/new")
        self.assertIsNone(self.runner.thread(REPO))
        self.assertEqual(self.runner.thread(second)["thread_id"], "conv-b1")
        self.assertEqual((await app.state(0, project="alpha"))["messages"][-1]["text"],
                         "Started a new coordinator session.")
        self.assertTrue(second_path.is_dir())

    async def test_lean_turns_omit_unchanged_rules_and_include_compaction_reminder(self):
        (self.repo / "AGENTS.md").write_text("# Repo rules\n\n- INITIAL-REPO-RULE\n")
        self.git(self.repo, "add", "AGENTS.md")
        self.git(self.repo, "commit", "-m", "Add initial rules")
        self.git(self.repo, "push", "origin", "main")
        shared = self.root / "shared-lean-AGENTS.md"
        shared.write_text("# Global\n\n- LEAN-GLOBAL-RULE\n")
        app = self.app()
        turns = []

        async def capture(repo, text, cwd, attachments=()):
            turns.append(text)
            return "completed"

        with patch("symphony.runner.SHARED_AGENTS", shared), \
             patch.object(app.coordinator, "respond", new_callable=AsyncMock, side_effect=capture):
            await app.respond(REPO, "First turn")
            await app.respond(REPO, "Second turn")
            (self.repo / "AGENTS.md").write_text("# Repo rules\n\n- UPDATED-REPO-RULE\n")
            self.git(self.repo, "add", "AGENTS.md")
            self.git(self.repo, "commit", "-m", "Update rules")
            self.git(self.repo, "push", "origin", "main")
            await app.respond(REPO, "Third turn")
            await app.respond(REPO, "Fourth turn")
            app.coordinator.compacted_repos.add(REPO)
            await app.respond(REPO, "Post-compaction turn")
            await app.respond(REPO, "After recovery turn")

        self.assertIn("INITIAL-REPO-RULE", turns[0])
        self.assertEqual(turns[1], "Second turn")
        self.assertIn("UPDATED-REPO-RULE", turns[2])
        self.assertEqual(turns[3], "Fourth turn")
        self.assertIn("Context was compacted. Call worker_status", turns[4])
        self.assertEqual(turns[5], "After recovery turn")

    async def test_compact_reports_queued_and_running_status(self):
        app = self.app()
        app.repos[REPO] = [{"id": "project", "name": "Fixture"}]
        app.busy_repos.add(REPO)
        app.coordinator.turns[REPO] = "turn-1"

        await app.submit({"project": "project", "text": "/compact"})
        queued_state = await app.state(0, project="project")
        self.assertEqual(queued_state["compacting"], "queued")
        self.assertEqual([item["text"] for item in queued_state["queuedMessages"]], ["/compact"])

        app.repo_queues.clear()
        app.busy_repos.clear()
        app.coordinator.turns.clear()
        started = asyncio.Event()
        release = asyncio.Event()

        async def blocking_compact(repo, cwd):
            started.set()
            await release.wait()
            return "completed"

        with patch.object(app.coordinator, "compact", side_effect=blocking_compact):
            task = asyncio.create_task(app.handle(REPO, "/compact", "/compact"))
            await started.wait()
            self.assertEqual((await app.state(0, project="project"))["compacting"], "running")
            release.set()
            await task
        self.assertEqual((await app.state(0, project="project"))["compacting"], "")

    async def test_queued_user_messages_stay_below_previous_turn_response(self):
        self.seed_agy_token()
        app = self.app()
        await app.coordinator.connect()
        app.repos[REPO] = [{"id": "project", "name": "Fixture"}]
        started = asyncio.Event()
        release = asyncio.Event()
        turn_count = 0

        async def fake_respond(repo, text, cwd, attachments=()):
            nonlocal turn_count
            turn_count += 1
            if turn_count == 1:
                app.coordinator.turns[repo] = "turn-1"
                app.coordinator.streams[repo] = "Partial reply 1"
                started.set()
                await release.wait()
                app.coordinator.turns.pop(repo, None)
                app.coordinator.streams.pop(repo, None)
                self.runner.chat("assistant", "Reply 1", repo=repo)
            else:
                self.runner.chat("assistant", "Reply 2", repo=repo)
            return "completed"

        pump = asyncio.create_task(app.pump())
        try:
            with patch.object(app.coordinator, "respond", side_effect=fake_respond):
                first = await app.submit({"project": "project", "text": "Message 1"})
                self.assertIn("message", first)
                await asyncio.wait_for(started.wait(), timeout=5)

                second = await app.submit({"project": "project", "text": "Message 2"})
                self.assertIn("queued", second)
                self.assertNotIn("message", second)
                mid = await app.state(0, project="project")
                self.assertEqual([(m["role"], m["text"]) for m in mid["messages"]], [("user", "Message 1")])
                self.assertEqual([q["text"] for q in mid["queuedMessages"]], ["Message 2"])

                release.set()
                async with asyncio.timeout(5):
                    while len(self.runner.rows("SELECT id FROM chat WHERE repo=?", (REPO,))) < 4:
                        await asyncio.sleep(0.01)
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

        final = await app.state(0, project="project")
        self.assertEqual(final["queuedMessages"], [])
        self.assertEqual(
            [(m["role"], m["text"]) for m in final["messages"]],
            [("user", "Message 1"), ("assistant", "Reply 1"), ("user", "Message 2"), ("assistant", "Reply 2")],
        )

    async def test_compact_captures_checkpoint_text_and_escapes_markdown_in_state(self):
        self.seed_agy_token()
        app = self.app()
        app.repos[REPO] = [{"id": "project", "name": "Fixture"}]
        conv_id = "conv-compact-1"
        self.runner.save_thread(REPO, conv_id, TOOLS_HASH)
        first = self.runner.chat("user", "Before compaction", repo=REPO)
        logs = self.home / ".gemini" / "antigravity-cli" / "brain" / conv_id / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        (logs / "transcript_full.jsonl").write_text("\n".join([
            json.dumps({"step_index": 1, "type": "USER_INPUT", "content": "hi"}),
            json.dumps({"step_index": 2, "type": "CHECKPOINT", "content": "Old summary"}),
        ]) + "\n")

        async def append_checkpoint(repo, prompt, cwd, *, conv_id="", record_chat=True):
            with (logs / "transcript_full.jsonl").open("a") as stream:
                stream.write(json.dumps({
                    "step_index": 5, "type": "CHECKPOINT",
                    "content": "**New summary**\n\n<script>alert(1)</script>",
                }) + "\n")
            app.coordinator.last_replies[repo] = "Compacted."
            return "completed"

        with patch.object(app.coordinator, "_run_turn", side_effect=append_checkpoint), \
             patch.object(self.runner, "summarize_chat", return_value="Previous context") as worker:
            await app.handle(REPO, "/compact", "/compact")
            await asyncio.wait_for(self.runner.summary_jobs[(REPO, first, first)], 3)
            worker.assert_awaited_once()
        msgs = (await app.state(0, project="project"))["messages"]
        self.assertEqual(msgs[-1]["text"], "Coordinator context compacted.")
        self.assertEqual(msgs[-1]["meta"]["kind"], "new_session")
        self.assertEqual(msgs[-1]["meta"]["reason"], "compaction")
        self.assertIn("**New summary**", msgs[-1]["meta"]["compactionText"])
        self.assertIn("<strong>New summary</strong>", msgs[-1]["meta"]["compactionHtml"])
        self.assertNotIn("<script>", msgs[-1]["meta"]["compactionHtml"])
        self.assertIn("&lt;script&gt;", msgs[-1]["meta"]["compactionHtml"])

    async def test_linear_started_issue_does_not_mark_project_working_without_worker_row(self):
        app = self.app()
        app.issue_snapshot = [{"id": "project", "repo": REPO, "issues": [
            {"identifier": ISSUE, "state": {"name": "In Progress", "type": "started"}},
        ]}]
        state = await app.state(0)
        self.assertNotIn(REPO, state["workByRepo"])
        self.assertNotIn(REPO, state["repoWorkDetail"])
        self.queue_linear_todo()
        self.runner.change(ISSUE, phase="working", detail="Implementing")
        working = await app.state(0)
        self.assertEqual(working["workByRepo"][REPO], "working")
        self.assertTrue(working["repoWorkDetail"][REPO]["worker"])
        self.runner.change(ISSUE, phase="parked", detail="Needs attention")
        self.assertEqual((await app.state(0))["workByRepo"][REPO], "stopped")

    async def test_all_repositories_project_resolution_and_linear_project_status(self):
        app = self.app()
        app.repos = {REPO: [{"id": "alpha", "name": "Alpha", "status": {"name": "In Progress", "type": "started", "color": "#0f0"}}]}
        self.runner.save_setting("view", "alpha")
        self.runner.chat("system", "Global notice", repo="")
        self.runner.chat("user", "Alpha msg", repo=REPO)
        # Omitted project uses saved view; explicit project="" selects global cross-repo session.
        self.assertEqual((await app.state(0))["repo"], REPO)
        global_state = await app.state(0, project="")
        self.assertEqual(global_state["repo"], "")
        self.assertEqual([m["text"] for m in global_state["messages"]], ["Global notice"])
        self.assertIn(REPO, global_state["repoActivity"])

        with patch.object(self.runner, "status", return_value=[
            {"repo": REPO, "phase": "parked", "issue": "KIAN-1"}, {"repo": REPO, "phase": "ci", "issue": "KIAN-2"},
            {"repo": "owner/stopped", "phase": "finish_failed", "issue": "KIAN-3"},
            {"repo": "owner/waiting", "phase": "queued", "issue": "KIAN-4"},
        ]):
            app.coordinator.turns["owner/chat"] = "turn"
            state = await app.state(0, project="")
            self.assertEqual(state["workByRepo"], {REPO: "working", "owner/stopped": "stopped", "owner/chat": "working"})
            self.runner.save_setting("paused", "Quota exhausted")
            self.assertEqual((await app.state(0, project=""))["workByRepo"]["owner/waiting"], "stopped")

        handler = object.__new__(Handler)
        handler.path = "/api/state?after=0&issues=r1&project="
        sentinel = object()
        handler.server = SimpleNamespace(app=SimpleNamespace(state=Mock(return_value=sentinel)))
        handler.wfile = BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        with patch.object(Handler, "run_async", return_value={"messages": []}) as run_async:
            handler.do_GET()
        handler.server.app.state.assert_called_once_with(0, "r1", project="", repo="")
        run_async.assert_called_once_with(sentinel)

        linear = Linear("fixture")
        with patch.object(linear, "query", AsyncMock(return_value={
            "projects": {
                "nodes": [{
                    "id": "p1", "name": "Clusterfork", "icon": ":rocket:", "description": "https://github.com/o/r",
                    "archivedAt": None, "status": {"id": "s1", "name": "Paused", "type": "backlog", "color": "#999"},
                    "externalLinks": {"nodes": [], "pageInfo": {"hasNextPage": False}},
                }],
                "pageInfo": {"hasNextPage": False, "endCursor": None},
            }
        })):
            repos, _ = await linear.projects()
        self.assertEqual(repos["o/r"][0]["status"], {"name": "Paused", "type": "backlog", "color": "#999"})

    async def test_update_issue_status_validates_guards_active_workers_and_mutates_linear(self):
        app = self.app()
        app.repos = {REPO: [{"id": "project", "name": "Fixture"}]}
        live_issue = {
            "id": "issue-uuid", "identifier": ISSUE, "updatedAt": "2026-11-28T10:00:00Z",
            "state": {"id": "backlog", "name": "Backlog", "type": "backlog", "color": "#bbb"},
            "team": {"id": "team"}, "project": {"id": "project"},
        }
        updated_issue = {
            **live_issue, "updatedAt": "2026-11-28T10:01:00Z",
            "state": {"id": "todo", "name": "Todo", "type": "unstarted", "color": "#ccc"},
        }
        with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos), \
             patch.object(app.linear, "issue", new_callable=AsyncMock, return_value=live_issue), \
             patch.object(app.linear, "team_context", new_callable=AsyncMock, return_value=TEAM), \
             patch.object(app.linear, "update", new_callable=AsyncMock, return_value=updated_issue) as update:
            res = await app.update_issue_status({"issue": ISSUE, "stateId": "todo"})
        self.assertEqual(res["issue"], ISSUE)
        self.assertEqual(res["state"]["id"], "todo")
        self.assertTrue(app.runner.issue_refresh.is_set())
        update.assert_awaited_once_with("issue-uuid", stateId="todo")

        with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos), \
             patch.object(app.linear, "issue", new_callable=AsyncMock, return_value=live_issue), \
             patch.object(app.linear, "team_context", new_callable=AsyncMock, return_value=TEAM), \
             patch.object(app.linear, "update", new_callable=AsyncMock, return_value=updated_issue) as update_by_name:
            res_by_name = await app.update_issue_status({"issue": ISSUE, "state": "Todo"})
        self.assertEqual(res_by_name["state"]["id"], "todo")
        update_by_name.assert_awaited_once_with("issue-uuid", stateId="todo")

        with self.assertRaisesRegex(ValueError, "Unknown Linear workflow state"):
            with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos), \
                 patch.object(app.linear, "issue", new_callable=AsyncMock, return_value=live_issue), \
                 patch.object(app.linear, "team_context", new_callable=AsyncMock, return_value=TEAM):
                await app.update_issue_status({"issue": ISSUE, "stateId": "nonexistent"})

        with self.runner.db:
            self.runner.db.execute(
                "INSERT INTO tasks(issue,project,repo,title,plan,phase,updated) VALUES (?,'project',?,'T','P','working',1)",
                (ISSUE, REPO),
            )
        with self.assertRaises(BusyError):
            await app.update_issue_status({"issue": ISSUE, "stateId": "todo"})

    # --- Shared AGENTS.md ---

    async def test_shared_defaults_precede_conflicting_repository_rules(self):
        second = "owner/second"
        self.add_repo(second, "# Second rules\n\n- REPO-B-RULE\n")
        (self.repo / "AGENTS.md").write_text("# First rules\n\n- REPO-A-RULE\n")
        self.git(self.repo, "add", "AGENTS.md")
        self.git(self.repo, "commit", "-m", "Add first repository rules")
        self.git(self.repo, "push", "origin", "main")
        shared = self.root / "shared-AGENTS.md"
        shared.write_text("# Shared defaults\n\n- GLOBAL-RULE\n")
        app = self.app()
        with patch("symphony.runner.SHARED_AGENTS", shared), \
             patch.object(app.coordinator, "respond", new_callable=AsyncMock) as respond:
            await app.respond(REPO, "First repository turn")
            first = respond.await_args.args[1]
            await app.respond(second, "Second repository turn")
            second_text = respond.await_args.args[1]
        for text, own, other in ((first, "REPO-A-RULE", "REPO-B-RULE"),
                                 (second_text, "REPO-B-RULE", "REPO-A-RULE")):
            self.assertLess(text.index("GLOBAL-RULE"), text.index(own))
            self.assertNotIn(other, text)

    async def test_empty_shared_defaults_leave_repository_rules_only(self):
        (self.repo / "AGENTS.md").write_text("# First rules\n\n- REPO-ONLY-RULE\n")
        self.git(self.repo, "add", "AGENTS.md")
        self.git(self.repo, "commit", "-m", "Add repository rules")
        self.git(self.repo, "push", "origin", "main")
        shared = self.root / "empty-AGENTS.md"
        shared.write_text("")
        app = self.app()
        with patch("symphony.runner.SHARED_AGENTS", shared):
            _, text = await app.context(REPO)
        self.assertIn("REPO-ONLY-RULE", text)
        self.assertNotIn("Global AGENTS.md defaults:", text)

    async def test_changed_or_removed_shared_defaults_do_not_linger(self):
        shared = self.root / "changing-AGENTS.md"
        shared.write_text("# Shared\n\n- OLD-GLOBAL-RULE\n")
        app = self.app()
        with patch("symphony.runner.SHARED_AGENTS", shared), \
             patch.object(app.coordinator, "respond", new_callable=AsyncMock) as respond:
            await app.respond(REPO, "First coordinator turn")
            first = respond.await_args.args[1]
            shared.write_text("# Shared\n\n- NEW-GLOBAL-RULE\n")
            await app.respond(REPO, "Second coordinator turn")
            second = respond.await_args.args[1]
            shared.unlink()
            with self.assertRaisesRegex(RuntimeError, "Global AGENTS.md is missing"):
                await app.respond(REPO, "Third coordinator turn")
        self.assertIn("OLD-GLOBAL-RULE", first)
        self.assertIn("NEW-GLOBAL-RULE", second)
        self.assertNotIn("OLD-GLOBAL-RULE", second)

    def test_agent_homes_link_the_canonical_shared_file(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            shared = root / "shared-AGENTS.md"
            shared.write_text("# Shared\n\n- GLOBAL-LINK-RULE\n")
            with patch("symphony.runner.SHARED_AGENTS", shared):
                runner = Runner(root / "data", self.linear)
            try:
                path = root / "data/worker-config/opencode/AGENTS.md"
                self.assertTrue(path.is_symlink())
                self.assertEqual(path.resolve(), shared.resolve())
                self.assertIn("GLOBAL-LINK-RULE", path.read_text())
                self.assertFalse((root / "data/codex/AGENTS.md").exists())
            finally:
                runner.db.close()

    def test_missing_and_unreadable_shared_defaults_are_reported(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            missing = root / "missing-AGENTS.md"
            with patch("symphony.runner.SHARED_AGENTS", missing), \
                 self.assertRaisesRegex(RuntimeError, "Global AGENTS.md is missing"):
                Runner(root / "data", self.linear)
            unreadable = root / "unreadable-AGENTS.md"
            unreadable.write_text("# Shared\n")
            unreadable.chmod(0)
            try:
                with patch("symphony.runner.SHARED_AGENTS", unreadable), \
                     self.assertRaisesRegex(RuntimeError, "could not be read"):
                    Runner(root / "other", self.linear)
            finally:
                unreadable.chmod(0o600)
            with patch("symphony.runner.SHARED_AGENTS", unreadable), \
                 patch("symphony.runner.AGENTS_BYTES", 1), \
                 self.assertRaisesRegex(RuntimeError, "too large"):
                shared_agents()

    def test_nonregular_shared_defaults_fail_without_blocking(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("FIFOs are unavailable on this platform.")
        root = Path(__file__).resolve().parents[1]
        script = """
import sys
from pathlib import Path
import symphony.runner as runner
runner.SHARED_AGENTS = Path(sys.argv[1])
try:
    runner.shared_agents()
except RuntimeError as error:
    print(error)
else:
    raise SystemExit("shared_agents unexpectedly succeeded")
"""
        with TemporaryDirectory() as temp:
            temp = Path(temp)
            fifo = temp / "fifo-AGENTS.md"
            os.mkfifo(fifo)
            directory = temp / "directory-AGENTS.md"
            directory.mkdir()
            target = temp / "target-AGENTS.md"
            target.write_text("# Shared\n")
            link = temp / "symlink-AGENTS.md"
            link.symlink_to(target)
            for path in (fifo, directory, link):
                with self.subTest(path=path.name):
                    result = subprocess.run(
                        [sys.executable, "-c", script, str(path)],
                        cwd=root, text=True, capture_output=True, timeout=2,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        result.stdout.strip(),
                        f"Global AGENTS.md is unavailable: {path.name} must be a regular file.",
                    )

    # --- Linear Snapshots, Refresh Loop, Create Issue, Set Plan, Buttons, Diagrams ---

    async def test_issue_snapshots_batch_projects_and_auto_queue_todos(self):
        app = self.app()
        repos = {REPO: [{"id": "alpha", "name": "Alpha", "icon": "🌱"}],
                 "owner/second": [{"id": "beta", "name": "Beta", "icon": ""}]}
        plan = "### Steps\n\n- **Read** the [Linear issue](https://linear.app/fixture/issue/KIAN-101)\n"
        alpha = {"identifier": ISSUE, "title": "Alpha issue", "url": "https://linear.app/fixture/issue/KIAN-101",
                 "state": {**self.linear.state, "position": 1}, "description": "## Proposed Plan\n\n" + plan,
                 "project": {"id": "alpha", "name": "Alpha"}, "priority": 2, "priorityLabel": "High",
                 "estimate": 3, "dueDate": "2026-11-23", "updatedAt": "2026-11-20T12:00:00Z",
                 "completedAt": None, "labels": {"nodes": [{"name": "Feature", "color": "#bb87fc"}]}}
        beta = {**alpha, "identifier": "KIAN-102", "title": "Beta issue", "description": "",
                "state": {"name": "Backlog", "type": "backlog", "position": 2},
                "project": {"id": "beta", "name": "Beta"}}
        first = {"issues": {"nodes": [alpha], "pageInfo": {"hasNextPage": True, "endCursor": "more"}}}
        second = {"issues": {"nodes": [beta], "pageInfo": {"hasNextPage": False}}}
        cutoff = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
        with patch.object(app, "refresh_projects", return_value=repos), \
             patch.object(app.linear, "query") as query, \
             patch("symphony.__main__.done_cutoff", return_value=cutoff):
            query.side_effect = [first, second]
            await app.refresh_issue_snapshot()
            state = await app.state(0)
            revision = state["issueRevision"]
            self.assertEqual(self.runner.task(ISSUE)["phase"], "queued")
            with self.assertRaises(ValueError):
                self.runner.task("KIAN-102")  # Backlog issue is NOT auto-queued.

            # Moving KIAN-101 out of Todo removes the unstarted queued row cleanly.
            dispatch_key = DISPATCH_TIER_PREFIX + ISSUE
            self.runner.save_setting(dispatch_key, "tier2")
            alpha["state"] = {"name": "Backlog", "type": "backlog", "position": 1}
            query.side_effect = [first, second]
            await app.refresh_issue_snapshot()
            with self.assertRaises(ValueError):
                self.runner.task(ISSUE)
            self.assertIsNone(self.runner.setting(dispatch_key, None))

            query.side_effect = RuntimeError("Linear is unavailable")
            await self.poll_once(app)
            stale = await app.state(0)
            self.assertEqual(stale["issueError"], "Linear is unavailable")
            self.assertNotEqual(stale["issueRevision"], revision)

    async def test_recent_done_and_canceled_use_24h_cutoff_and_expire_without_edits(self):
        app = self.app()
        repos = {REPO: [{"id": "alpha", "name": "Alpha", "icon": ""}]}
        cutoff = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)

        def card(identifier, state, completed=None, canceled=None):
            return {"identifier": identifier, "title": identifier, "url": "https://linear.app/fixture/issue/" + identifier,
                    "state": {**state, "position": 5}, "description": "", "project": {"id": "alpha", "name": "Alpha"},
                    "priority": 3, "priorityLabel": "Normal", "estimate": None, "dueDate": None,
                    "updatedAt": "2026-11-20T12:00:00Z", "completedAt": completed, "canceledAt": canceled,
                    "labels": {"nodes": []}}

        nodes = [card("KIAN-100", {"name": "Unsure", "type": "backlog"}),
                 card("KIAN-101", {"name": "Backlog", "type": "backlog"}),
                 card("KIAN-102", {"name": "Todo", "type": "unstarted"}),
                 card("KIAN-103", {"name": "Done", "type": "completed"}, completed="2026-11-20T12:00:00Z"),
                 card("KIAN-104", {"name": "Done", "type": "completed"}, completed="2026-11-20T11:59:59Z"),
                 card("KIAN-105", {"name": "Canceled", "type": "canceled"}, canceled="2026-11-20T12:00:00Z"),
                 card("KIAN-106", {"name": "Duplicate", "type": "canceled"}, canceled="2026-11-20T12:00:00Z"),
                 card("KIAN-107", {"name": "Canceled", "type": "canceled"}, canceled="2026-11-20T11:59:59Z")]
        response = {"issues": {"nodes": nodes, "pageInfo": {"hasNextPage": False}}}
        with patch.object(app, "refresh_projects", return_value=repos), \
             patch.object(app.linear, "query", return_value=response), \
             patch("symphony.__main__.done_cutoff", return_value=cutoff):
            await app.refresh_issue_snapshot()
            first = await app.state(0)
            self.assertEqual([issue["identifier"] for issue in first["projects"][0]["issues"]],
                             ["KIAN-100", "KIAN-101", "KIAN-102", "KIAN-103", "KIAN-105", "KIAN-106"])
            later = datetime(2026, 11, 20, 14, 0, tzinfo=timezone.utc)
            with patch("symphony.__main__.done_cutoff", return_value=later):
                await app.refresh_issue_snapshot()
            aged = await app.state(0, first["issueRevision"])
            self.assertEqual([issue["identifier"] for issue in aged["projects"][0]["issues"]],
                             ["KIAN-100", "KIAN-101", "KIAN-102"])

    async def test_sync_todo_issues_clears_stopped_tasks_closed_in_linear(self):
        app = self.app()
        scenarios = []
        number = 201
        for phase in ("parked", "blocked", "finish_failed"):
            for name, kind in (("Done", "completed"), ("Canceled", "canceled"),
                               ("Duplicate", "canceled"), ("Duplicate", "duplicate")):
                scenarios.append((f"KIAN-{number}", phase, {"name": name, "type": kind}))
                number += 1
        with self.runner.db:
            for identifier, phase, _ in scenarios:
                self.runner.db.execute(
                    """INSERT INTO tasks(issue,project,repo,title,plan,phase,attempts,branch,
                                         detail,updated,tier,escalated,trigger)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (identifier, "project", REPO, "Fixture", "Plan", phase, 2,
                     f"symphony/parked-{identifier}", "Old failure", 1.0, "agy", 1, "timeout"),
                )
                self.runner.db.execute(
                    "INSERT INTO events(issue,detail,phase) VALUES (?,?,?)",
                    (identifier, "Parked.", phase),
                )
        identifiers = {identifier for identifier, _, _ in scenarios}
        self.assertEqual({task["issue"] for task in self.runner.status()}, identifiers)
        self.assertEqual((await app.state(0))["workByRepo"].get(REPO), "stopped")
        chat_count = len(self.runner.rows("SELECT id FROM chat"))
        snapshot = [{
            "id": "project", "repo": REPO,
            "issues": [
                {"identifier": identifier, "title": "Fixture", "plan": "Plan",
                 "priority": 2, "state": state}
                for identifier, _, state in scenarios
            ],
        }]
        self.assertEqual(self.runner.sync_todo_issues(snapshot), [])
        for identifier, _, _ in scenarios:
            with self.subTest(issue=identifier):
                task = self.runner.task(identifier)
                self.assertEqual(task["phase"], "done")
                self.assertEqual(task["branch"], "")
                self.assertEqual(task["detail"], CLOSED_IN_LINEAR_DETAIL)
                self.assertGreater(task["updated"], 1.0)
                self.assertEqual(
                    self.runner.rows(
                        "SELECT 1 FROM events WHERE issue=? AND delivered=0", (identifier,)),
                    [],
                )
        self.assertFalse({task["issue"] for task in self.runner.status()} & identifiers)
        self.assertNotIn(REPO, (await app.state(0))["workByRepo"])
        self.assertEqual(len(self.runner.rows("SELECT id FROM chat")), chat_count)

    async def test_sync_todo_issues_leaves_active_and_open_stopped_tasks_untouched(self):
        rows = [
            ("KIAN-301", "project", REPO, "working", {"name": "Done", "type": "completed"}),
            ("KIAN-302", "project-2", "owner/other", "ci", {"name": "Canceled", "type": "canceled"}),
            ("KIAN-303", "project", REPO, "parked", {"name": "Backlog", "type": "backlog"}),
            ("KIAN-304", "project", REPO, "blocked", {"name": "Todo", "type": "unstarted"}),
            ("KIAN-305", "project", REPO, "finish_failed",
             {"name": "In Progress", "type": "started"}),
        ]
        with self.runner.db:
            for identifier, project, repo_name, phase, _ in rows:
                self.runner.db.execute(
                    """INSERT INTO tasks(issue,project,repo,title,plan,phase,branch,detail,
                                         updated,tier,escalated,trigger)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (identifier, project, repo_name, "Fixture", "Plan", phase,
                     f"symphony/parked-{identifier}", "Keep me", 1.0, "agy", 1, "timeout"),
                )
                self.runner.db.execute(
                    "INSERT INTO events(issue,detail,phase) VALUES (?,?,?)",
                    (identifier, "Parked.", phase),
                )
        snapshot = [{
            "id": "project", "repo": REPO,
            "issues": [
                {"identifier": identifier, "title": "Fixture", "plan": "Plan",
                 "priority": 2, "state": state}
                for identifier, _, repo_name, _, state in rows if repo_name == REPO
            ],
        }, {
            "id": "project-2", "repo": "owner/other",
            "issues": [
                {"identifier": identifier, "title": "Fixture", "plan": "Plan",
                 "priority": 2, "state": state}
                for identifier, _, repo_name, _, state in rows if repo_name == "owner/other"
            ],
        }]
        self.runner.sync_todo_issues(snapshot)
        for identifier, _, _, phase, _ in rows:
            with self.subTest(issue=identifier):
                task = self.runner.task(identifier)
                self.assertEqual(task["phase"], phase)
                self.assertEqual(task["branch"], f"symphony/parked-{identifier}")
                self.assertEqual(task["detail"], "Keep me")
                self.assertEqual(task["updated"], 1.0)
                self.assertEqual(
                    len(self.runner.rows(
                        "SELECT 1 FROM events WHERE issue=? AND delivered=0", (identifier,))),
                    1,
                )

    async def test_reopened_auto_cleared_task_requeues_from_todo(self):
        with self.runner.db:
            self.runner.db.execute(
                """INSERT INTO tasks(issue,project,repo,title,plan,phase,branch,detail,updated)
                   VALUES ('KIAN-401','project',?,'Old title','Old plan','parked',?,'Old failure',1)""",
                (REPO, "symphony/parked-KIAN-401"),
            )
        closed = [{
            "id": "project", "repo": REPO,
            "issues": [{"identifier": "KIAN-401", "title": "Old title", "plan": "Old plan",
                        "priority": 2, "state": {"name": "Done", "type": "completed"}}],
        }]
        self.runner.sync_todo_issues(closed)
        self.assertEqual(self.runner.task("KIAN-401")["phase"], "done")
        reopened = [{
            "id": "project", "repo": REPO,
            "issues": [{"identifier": "KIAN-401", "title": "Reopened", "plan": "New plan",
                        "priority": 1, "state": {"name": "Todo", "type": "unstarted"}}],
        }]
        self.assertEqual(self.runner.sync_todo_issues(reopened), ["KIAN-401"])
        task = self.runner.task("KIAN-401")
        self.assertEqual(task["phase"], "queued")
        self.assertEqual(task["branch"], "")
        self.assertIsNone(task["detail"])
        self.assertEqual((task["tier"], task["escalated"], task["trigger"]), ("", 0, ""))
        self.assertEqual((task["title"], task["plan"], task["priority"]),
                         ("Reopened", "New plan", 1))

    async def test_retry_in_progress_reconciles_and_dispatches_with_live_plan(self):
        self.queue_linear_todo()
        self.runner.change(ISSUE, phase="parked", attempts=1)
        app = self.app()
        await app.handle(REPO, f"/retry {ISSUE}", f"/retry {ISSUE}")
        live = {
            "identifier": ISSUE, "title": "Updated title", "project": {"id": "project"},
            "state": {"name": "In Progress", "type": "started"},
            "description": "## Context\n\nContext.\n\n## Proposed Plan\n\nUpdated plan.",
            "labels": {"nodes": [{"name": "Preview"}]},
        }
        self.runner.sync_todo_issues([{"id": "project", "repo": REPO, "issues": [live]}])
        self.assertEqual(self.runner.task(ISSUE)["phase"], "queued")
        with patch.object(self.linear, "issue", return_value=live), \
             patch("symphony.runner.open_blockers", return_value=["KIAN-999"]), \
             patch.object(self.linear, "set_state") as set_state:
            self.assertEqual(await self.runner.dispatch_queued(), [])
            self.assertEqual(self.runner.task(ISSUE)["detail"], "Waiting on blockers: KIAN-999")
            pending = []
            with patch("symphony.runner.open_blockers", return_value=[]), \
                 patch.object(self.runner, "job", side_effect=pending.append):
                self.assertEqual(await self.runner.dispatch_queued(), [ISSUE])
            for coroutine in pending:
                coroutine.close()
            set_state.assert_not_called()
        task = self.runner.task(ISSUE)
        self.assertEqual((task["title"], task["plan"], task["attempts"]), ("Updated title", "Updated plan.", 2))
        self.assertTrue(task["preview"])

    async def test_stats_excludes_tasks_cleared_by_linear_reconciliation(self):
        with self.runner.db:
            self.runner.db.execute(
                """INSERT INTO tasks(issue,project,repo,title,plan,phase,tier,escalated,trigger,updated)
                   VALUES ('KIAN-601','project',?,'A','P','parked','flash',0,'',1),
                          ('KIAN-602','project',?,'B','P','parked','agy',1,'timeout',2),
                          ('KIAN-604','project',?,'C','P','parked','flash',0,'',3),
                          ('KIAN-603','project',?,'D','P','done','flash',0,'',4)""",
                (REPO, REPO, REPO, REPO),
            )
        self.runner.clear_closed_tasks({"KIAN-601", "KIAN-602"})
        stats = self.runner.stats()
        self.assertIn("Last 2 finished tasks", stats)
        self.assertIn("1 passed on Flash", stats)
        self.assertIn("0 auto-escalated & passed on Hydrogen", stats)
        self.assertIn("1 parked", stats)

    async def test_refresh_issue_snapshot_reconciles_stopped_tasks_aged_out_of_window(self):
        app = self.app()
        app.repos = {REPO: [{"id": "project", "name": "Fixture", "icon": ""}]}
        phases = {
            "KIAN-501": ("parked", "project"),
            "KIAN-502": ("parked", "project"),
            "KIAN-503": ("blocked", "project"),
            "KIAN-504": ("finish_failed", "project"),
            "KIAN-505": ("parked", "project"),
            "KIAN-506": ("parked", "project"),
            "KIAN-507": ("working", "project"),
        }
        with self.runner.db:
            for identifier, (phase, project) in phases.items():
                self.runner.db.execute(
                    """INSERT INTO tasks(issue,project,repo,title,plan,phase,branch,detail,updated)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (identifier, project, REPO, "Fixture", "Plan", phase,
                     f"symphony/parked-{identifier}", "Old failure", 1.0),
                )
        snapshot_issue = {
            "identifier": "KIAN-501", "title": "Still open",
            "url": "https://linear.app/fixture/issue/KIAN-501",
            "state": {"name": "Backlog", "type": "backlog"}, "description": "",
            "project": {"id": "project", "name": "Fixture"}, "priority": 2,
            "priorityLabel": "Normal", "estimate": None, "dueDate": None,
            "createdAt": "2026-11-20T10:00:00Z", "updatedAt": "2026-11-20T12:00:00Z",
            "completedAt": None, "canceledAt": None, "labels": {"nodes": []},
        }
        lookups = []

        async def live(identifier):
            lookups.append(identifier)
            states = {
                "KIAN-502": {"name": "Done", "type": "completed"},
                "KIAN-503": {"name": "Canceled", "type": "canceled"},
                "KIAN-504": {"name": "Duplicate", "type": "canceled"},
                "KIAN-505": {"name": "Todo", "type": "unstarted"},
            }
            if identifier in states:
                return {"state": states[identifier]}
            raise RuntimeError("Linear is unavailable")

        with patch.object(app, "refresh_projects", new_callable=AsyncMock,
                          return_value=app.repos), \
             patch.object(app.linear, "issues", new_callable=AsyncMock,
                          return_value=[snapshot_issue]), \
             patch.object(app.linear, "issue", new=AsyncMock(side_effect=live)):
            await app.refresh_issue_snapshot()
        for identifier in ("KIAN-502", "KIAN-503", "KIAN-504"):
            with self.subTest(issue=identifier):
                task = self.runner.task(identifier)
                self.assertEqual(task["phase"], "done")
                self.assertEqual(task["branch"], "")
                self.assertEqual(task["detail"], CLOSED_IN_LINEAR_DETAIL)
        for identifier in ("KIAN-501", "KIAN-505", "KIAN-506", "KIAN-507"):
            with self.subTest(issue=identifier):
                self.assertEqual(self.runner.task(identifier)["phase"], phases[identifier][0])
        self.assertEqual(sorted(lookups),
                         ["KIAN-502", "KIAN-503", "KIAN-504", "KIAN-505", "KIAN-506"])

    async def test_refresh_loop_coalesces_bursts_and_keeps_requests_during_fetch(self):
        app = self.app()
        refreshes, sleeps, waits = [], [], []

        async def refresh():
            refreshes.append(ISSUE)
            if len(refreshes) == 1:
                app.runner.request_issue_refresh()

        async def sleep(duration):
            sleeps.append(duration)
            if len(sleeps) == 3:
                raise asyncio.CancelledError

        async def wait(awaitable, timeout):
            waits.append(timeout)
            awaitable.close()
            return False

        app.runner.request_issue_refresh()
        app.runner.request_issue_refresh()
        with patch.object(app, "refresh_issue_snapshot", side_effect=refresh), \
             patch("symphony.__main__.asyncio.sleep", side_effect=sleep), \
             patch("symphony.__main__.asyncio.wait_for", side_effect=wait):
            with self.assertRaises(asyncio.CancelledError):
                await app.poll_issues()
        self.assertEqual(refreshes, [ISSUE, ISSUE])
        self.assertEqual(sleeps, [REFRESH_COALESCE_SECONDS] * 3)
        self.assertEqual(waits, [ISSUE_REFRESH_SECONDS, ISSUE_REFRESH_SECONDS])

    async def test_project_events_invalidate_the_mapping_cache(self):
        app = self.app()
        app.fetched_projects = time.monotonic()
        app.repos = {"owner/old": [{"id": "old", "name": "Old"}]}
        repos = {"owner/new": [{"id": "new", "name": "New"}]}
        with patch.object(app.linear, "projects", new_callable=AsyncMock, return_value=(repos, {})) as projects:
            app.request_issue_refresh(projects=True)
            self.assertEqual(await app.refresh_projects(), repos)
            projects.assert_awaited_once()
            await app.refresh_projects()
            projects.assert_awaited_once()

    async def test_closed_state_transitions_are_rejected_and_noops_are_allowed(self):
        linear = Linear("fixture")
        for kind in ("completed", "canceled", "duplicate"):
            with self.subTest(state=kind):
                state = {"name": kind.title(), "type": kind}
                with patch.object(linear, "issue", return_value={"state": state}), \
                     patch.object(linear, "query", side_effect=AssertionError("Unexpected state update")) as query:
                    with self.assertRaisesRegex(ValueError, "already " + state["name"]):
                        await linear.set_state(ISSUE, "In Progress", "started")
                    await linear.set_state(ISSUE, state["name"], kind)
                    query.assert_not_awaited()

    async def test_linear_approval_changes_preview_and_status_in_one_update(self):
        linear = Linear("fixture")
        tag = {"id": "preview-id", "name": "Preview"}
        other = {"id": "bug-id", "name": "Bug"}
        todo = {"id": "todo", "name": "Todo", "type": "unstarted"}
        for enabled, field in ((True, "addedLabelIds"), (False, "removedLabelIds")):
            with self.subTest(enabled=enabled):
                issue = {"id": "issue", "team": {"id": "team"}, "state": {"name": "Backlog", "type": "backlog"},
                         "labels": {"nodes": [other] if enabled else [other, tag]}}
                updated = {"state": todo, "labels": {"nodes": [other, tag] if enabled else [other]}}
                with patch.object(linear, "issue", return_value=issue), \
                     patch.object(linear, "query", return_value={"team": {"states": {"nodes": [todo]}}}), \
                     patch.object(linear, "team_labels", return_value=[tag, other]) as labels, \
                     patch.object(linear, "update", return_value=updated) as update:
                    await linear.set_state(ISSUE, "Todo", "unstarted", preview=enabled)
                    update.assert_awaited_once_with("issue", stateId="todo", **{field: ["preview-id"]})
                    self.assertEqual(labels.await_count, int(enabled))

    def test_resolve_team_state_filters_invalid_states_and_prefers_exact_names(self):
        team = {"states": [
            {"id": "backlog", "name": " Backlog ", "archivedAt": None},
            {"id": "todo", "name": "Todo", "archivedAt": None},
            {"id": "todo-alt", "name": "TODO", "archivedAt": None},
            {"id": "archived", "name": "Archive", "archivedAt": "2026-01-01T00:00:00Z"},
            {"id": "", "name": "No ID"},
            {"id": "nameless"},
            "not-a-state",
        ]}
        self.assertEqual(resolve_team_state(team, "Backlog")["id"], "backlog")
        self.assertEqual(resolve_team_state(team, "Todo")["id"], "todo")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            resolve_team_state(team, "todo")
        with self.assertRaisesRegex(ValueError, "Unknown Linear workflow state: Archive"):
            resolve_team_state(team, "Archive")
        with self.assertRaisesRegex(ValueError, "Available states: Backlog, TODO, Todo"):
            resolve_team_state(team, "Missing")

    async def test_create_issue_supports_default_and_custom_workflow_states(self):
        async def create(_project, _team, state_id, *_args, **_kwargs):
            todo = state_id == "todo"
            return {**CREATED_ISSUE, "state": {
                "id": state_id, "name": "Todo" if todo else "Backlog",
                "type": "unstarted" if todo else "backlog",
            }}

        app, mocks = self.create_issue_fixture(create=AsyncMock(side_effect=create))
        default = await app.tool("create_issue", self.create_issue_args())
        self.assertEqual(default["state"], "Backlog")
        self.assertEqual(default["message"], f"Created {CREATED_ISSUE['identifier']} in Backlog for {REPO}.")
        self.assertEqual(mocks.create.await_args.args[2], "backlog")
        self.assertTrue(app.runner.issue_refresh.is_set())

        for name in ("Todo", "todo"):
            with self.subTest(state=name):
                result = await app.tool("create_issue", self.create_issue_args(state=name))
                self.assertEqual(result["state"], "Todo")
                self.assertEqual(result["message"], f"Created {CREATED_ISSUE['identifier']} in Todo for {REPO}.")
                self.assertEqual(mocks.create.await_args.args[2], "todo")

        for state in ("", "   ", 5, None):
            with self.subTest(state=state), self.assertRaisesRegex(ValueError, "state"):
                await app.tool("create_issue", self.create_issue_args(state=state))
        with self.assertRaisesRegex(ValueError, "Unknown Linear workflow state"):
            await app.tool("create_issue", self.create_issue_args(state="Missing"))

        ambiguous = {**TEAM, "states": TEAM["states"] + [
            {"id": "todo-alt", "name": "TODO", "type": "unstarted", "archivedAt": None},
        ]}
        ambiguous_app, _ = self.create_issue_fixture(team=ambiguous)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            await ambiguous_app.tool("create_issue", self.create_issue_args(state="todo"))

    async def test_linear_create_issue_accepts_requested_state_and_rejects_mismatch(self):
        linear = Linear("fixture")
        created = {**CREATED_ISSUE, "state": {"id": "todo", "name": "Todo", "type": "unstarted"}}
        with patch.object(linear, "query", new_callable=AsyncMock,
                          return_value={"issueCreate": {"success": True, "issue": created}}):
            issue = await linear.create_issue("project", "team", "todo", "Title", "Body", 2, 3)
        self.assertEqual(issue["state"]["name"], "Todo")
        with patch.object(linear, "query", new_callable=AsyncMock,
                          return_value={"issueCreate": {"success": True, "issue": CREATED_ISSUE}}):
            with self.assertRaisesRegex(CreatedIssueError, "wrong workflow state"):
                await linear.create_issue("project", "team", "todo", "Title", "Body", 2, 3)

    async def test_set_issue_state_moves_enrolled_issue_and_enforces_guards(self):
        app = self.app()
        app.repos = {REPO: [{"id": "project", "name": "Fixture"}]}
        live_issue = {
            "id": "issue-uuid", "identifier": ISSUE, "updatedAt": "2026-11-28T10:00:00Z",
            "state": {"id": "backlog", "name": "Backlog", "type": "backlog", "color": "#bbb"},
            "team": {"id": "team"}, "project": {"id": "project"},
        }
        updated_issue = {
            **live_issue, "updatedAt": "2026-11-28T10:01:00Z",
            "state": {"id": "todo", "name": "Todo", "type": "unstarted", "color": "#ccc"},
        }
        with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos), \
             patch.object(app.linear, "issue", new_callable=AsyncMock, return_value=live_issue), \
             patch.object(app.linear, "team_context", new_callable=AsyncMock, return_value=TEAM), \
             patch.object(app.linear, "set_issue_state", new_callable=AsyncMock,
                          return_value=updated_issue) as set_state:
            app.runner.issue_refresh.clear()
            result = await app.tool("set_issue_state", {"issue_id": ISSUE, "state": "todo"})
            self.assertEqual(result, {
                "issue": ISSUE, "state": updated_issue["state"],
                "updatedAt": updated_issue["updatedAt"], "repo": REPO,
            })
            set_state.assert_awaited_once_with(ISSUE, "todo")
            self.assertTrue(app.runner.issue_refresh.is_set())
            for args, message in [
                ({"issue_id": ISSUE, "state": " "}, "state"),
                ({"issue_id": ISSUE, "state": 5}, "Invalid tool arguments"),
                ({"issue_id": ISSUE, "state": "Missing"}, "Unknown Linear workflow state"),
                ({"issue_id": "kian-101", "state": "Todo"}, "uppercase"),
            ]:
                with self.subTest(args=args), self.assertRaisesRegex(ValueError, message):
                    await app.tool("set_issue_state", args)
            self.assertEqual(set_state.await_count, 1)

            ambiguous = {**TEAM, "states": TEAM["states"] + [
                {"id": "todo-alt", "name": "TODO", "type": "unstarted", "archivedAt": None},
            ]}
            with patch.object(app.linear, "team_context", new_callable=AsyncMock, return_value=ambiguous):
                with self.assertRaisesRegex(ValueError, "ambiguous"):
                    await app.tool("set_issue_state", {"issue_id": ISSUE, "state": "todo"})
            self.assertEqual(set_state.await_count, 1)

        with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos), \
             patch.object(app.linear, "issue", new_callable=AsyncMock,
                          return_value={**live_issue, "project": {"id": "other"}}), \
             patch.object(app.linear, "set_issue_state", new_callable=AsyncMock) as set_state:
            with self.assertRaisesRegex(ValueError, "not in a mapped Linear project"):
                await app.tool("set_issue_state", {"issue_id": ISSUE, "state": "Todo"})
            set_state.assert_not_awaited()

        with self.runner.db:
            self.runner.db.execute(
                "INSERT INTO tasks(issue,project,repo,title,plan,phase,updated) VALUES (?,'project',?,'T','P','working',1)",
                (ISSUE, REPO),
            )
        with patch.object(app, "live_issue", new_callable=AsyncMock) as live, \
             patch.object(app.linear, "set_issue_state", new_callable=AsyncMock) as set_state:
            with self.assertRaises(BusyError):
                await app.tool("set_issue_state", {"issue_id": ISSUE, "state": "Todo"})
        live.assert_not_awaited()
        set_state.assert_not_awaited()

    async def test_create_issue_validates_metadata_scale_labels_and_relations(self):
        app, mocks = self.create_issue_fixture()
        result = await app.tool("create_issue", self.create_issue_args(labels=["Bug", "UI", "Bug"]))
        self.assertEqual(result["identifier"], CREATED_ISSUE["identifier"])
        self.assertEqual(result["state"], "Backlog")
        self.assertEqual(mocks.create.await_args.kwargs["label_ids"], ["bug", "ui"])
        self.assertEqual(self.runner.rows("SELECT * FROM tasks"), [])

        for overrides, message in [
            ({"priority": True}, "priority"),
            ({"priority": 5}, "priority"),
            ({"estimate": 4}, "estimate must be one of"),
            ({"title": "   "}, "title"),
            ({"description": "   "}, "description"),
            ({"parent_id": "kian-1"}, "uppercase"),
            ({"labels": ["Missing"]}, "Unknown"),
        ]:
            with self.subTest(overrides=overrides), self.assertRaisesRegex(ValueError, message):
                await app.tool("create_issue", self.create_issue_args(**overrides))

        team = {**TEAM, "issueEstimationExtended": True, "issueEstimationAllowZero": True}
        self.assertEqual(estimate_scale(team), [0, 1, 2, 3, 5, 8, 13, 21])

        # Parent and blocker relations report partial failures without recreating the issue.
        relation = AsyncMock(side_effect=[{"id": "rel-1"}, RuntimeError("Linear rejected link.")])
        live_map = {"KIAN-150": "parent-issue", "KIAN-151": "blocker-one", "KIAN-152": "blocker-two"}
        app2, mocks2 = self.create_issue_fixture(
            live=AsyncMock(side_effect=lambda i: ({"id": live_map[i], "identifier": i}, REPO)),
            relation=relation,
        )
        linked = await app2.tool("create_issue", self.create_issue_args(
            parent_id="KIAN-150", blocked_by=["KIAN-151", "KIAN-152"],
        ))
        self.assertEqual(linked["blockedBy"]["succeeded"], ["KIAN-151"])
        self.assertEqual(linked["blockedBy"]["failed"][0]["identifier"], "KIAN-152")
        self.assertEqual(mocks2.create.await_count, 1)

    async def test_set_plan_emits_proposal_and_api_approve_moves_backlog_to_todo(self):
        app = self.app()
        live_issue = {
            "id": "lin-101", "identifier": ISSUE, "title": "Proposal card",
            "state": {"name": "Backlog", "type": "backlog"},
            "project": {"id": "project"}, "description": "Original body",
        }
        plan = "### Steps\n\n- Ship it.\n- Verify it."
        saved_plan = "### Steps\n\n* Ship it.\n* Verify it."

        async def fake_update(_id, *, description):
            normalized = description.replace("\n- ", "\n* ")
            live_issue["description"] = normalized
            return {**live_issue, "description": normalized}

        app.repos[REPO] = [{"id": "project", "name": "Fixture"}]
        with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos), \
             patch.object(app.linear, "issue", new_callable=AsyncMock, return_value=live_issue), \
             patch.object(app.linear, "update", side_effect=fake_update):
            await app.tool("set_plan", {"issue_id": ISSUE, "plan": plan})

        expected_hash = hashlib.sha256(saved_plan.encode()).hexdigest()
        self.assertNotEqual(expected_hash, hashlib.sha256(plan.encode()).hexdigest())
        self.assertEqual(proposed_plan(live_issue["description"]), saved_plan)
        msgs = (await app.state(0, project="project"))["messages"]
        self.assertEqual(msgs[-1]["meta"], {
            "kind": "plan_proposal", "issue": ISSUE, "title": "Proposal card", "planHash": expected_hash,
        })
        live_issue["labels"] = {"nodes": []}
        self.assertEqual(issue_summary(live_issue)["planHash"], expected_hash)

        with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos), \
             patch.object(app.linear, "issue", new_callable=AsyncMock, return_value=live_issue):
            with self.assertRaisesRegex(BusyError, "changed"):
                await app.approve_plan({"issue": ISSUE, "planHash": "0" * 64})

        with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos), \
             patch.object(app.linear, "issue", new_callable=AsyncMock, return_value=live_issue), \
             patch.object(app.linear, "set_state", new_callable=AsyncMock) as set_state, \
             patch.object(app.coordinator, "respond", new_callable=AsyncMock) as coord_respond:
            self.runner.save_setting(DISPATCH_TIER_PREFIX + ISSUE, "tier2")
            result = await app.approve_plan({"issue": ISSUE, "planHash": expected_hash})
        self.assertEqual(result, {"approved": ISSUE, "repo": REPO})
        self.assertIsNone(self.runner.setting(DISPATCH_TIER_PREFIX + ISSUE, None))
        set_state.assert_awaited_once_with(ISSUE, "Todo", "unstarted")
        coord_respond.assert_not_awaited()

    async def test_plan_routes_to_coordinator_and_carries_preview_requirement(self):
        app = self.app()
        app.linear = self.linear
        app.repos[REPO] = [{"id": "project", "name": "Fixture"}]
        issue = await self.linear.issue(ISSUE)
        issue["id"] = "lin-101"
        issue["state"] = {"name": "Backlog", "type": "backlog"}

        async def update(_id, *, description):
            issue["description"] = description
            return issue

        with (patch.object(app, "refresh_projects", AsyncMock(return_value=app.repos)),
              patch.object(self.linear, "update", AsyncMock(side_effect=update), create=True)):
            await app.tool("set_plan", {"issue_id": ISSUE, "plan": "Check the permissions.",
                                        "dispatch_target": "coordinator", "preview": True})
            meta = (await app.state(0, project="project"))["messages"][-1]["meta"]
            self.assertEqual(meta["dispatchTarget"], "coordinator")
            self.assertTrue(meta["preview"])
            result = await app.approve_plan({"issue": ISSUE, "planHash": meta["planHash"], "preview": True})
        self.assertEqual(result["dispatchTarget"], "coordinator")
        self.assertEqual(self.linear.state_calls[-1], (ISSUE, "In Progress", "started"))
        self.assertEqual(await self.runner.dispatch_queued(), [])
        with patch.object(app, "respond", AsyncMock()) as respond:
            await asyncio.wait_for(app._drain_repo(REPO), 3)
        self.assertIn("Check the permissions.", respond.await_args.args[1])
        self.assertIn("Record a visual walkthrough and wait", respond.await_args.args[1])
        self.assertEqual(issue["labels"]["nodes"], [{"id": "preview", "name": "Preview"}])
        self.assertEqual(respond.await_args.args[2], (ISSUE,))

    async def test_plan_routes_to_saved_worker_and_applies_preview_override_before_dispatch(self):
        app = self.app()
        app.linear = self.linear
        plan = "Review the updated dialog."
        for number, selected in enumerate((True, False), start=1):
            with self.subTest(preview=selected):
                identifier = f"KIAN-{number}"
                live = await self.linear.issue(identifier)
                live.update(id=f"lin-{number}", state={"name": "Backlog", "type": "backlog"},
                            labels={"nodes": [] if selected else [{"id": "preview", "name": "Preview"}]})

                async def save_plan(_id, *, description):
                    live["description"] = description
                    return live

                with patch.object(app, "live_issue", return_value=(live, REPO)), \
                     patch.object(self.linear, "update", side_effect=save_plan, create=True):
                    args = {"issue_id": identifier, "plan": plan, "dispatch_target": "tier2"}
                    with self.assertRaisesRegex(ValueError, "preview must be a boolean"):
                        await app.tool("set_plan", {**args, "preview": "true"})
                    await app.tool("set_plan", {**args, "preview": True})
                    plan_hash = hashlib.sha256(plan.encode()).hexdigest()
                    self.assertTrue(app.plan_options(identifier, plan_hash)["preview"])
                    self.assertEqual(app.plan_options(identifier, "stale-hash"), {})
                    result = await app.approve_plan({"issue": identifier, "planHash": plan_hash, "preview": selected})
                self.assertEqual(result["dispatchTarget"], "tier2")
                self.runner.sync_todo_issues([{"id": "project", "repo": REPO, "issues": [live]}])
                self.assertEqual(self.runner.task(identifier)["preview"], int(selected))
                with patch.object(self.runner, "run_worker", AsyncMock()) as worker:
                    self.assertEqual(await self.runner.dispatch_queued(), [identifier])
                    await asyncio.wait_for(self.runner.task_jobs[identifier], 3)
                    worker.assert_awaited_once_with(identifier)
                task = self.runner.task(identifier)
                self.assertEqual((task["tier"], task["preview"]), ("agy", int(selected)))
                self.runner.change(identifier, phase="done")

    async def test_set_plan_validates_and_records_batch_candidates(self):
        app = self.app()
        schema = next(tool["inputSchema"] for tool in TOOLS if tool["name"] == "set_plan")
        self.assertEqual(schema["required"], ["issue_id", "plan"])
        self.assertEqual(schema["properties"]["batch_issues"]["items"], {"type": "string"})
        primary = {"id": "primary", "description": "Original", "title": "Primary",
                   "state": {"name": "Backlog", "type": "backlog"}}
        candidate = {"state": {"name": "Unsure", "type": "backlog"}}
        candidate_id = "KIAN-202"
        args = {"issue_id": ISSUE, "plan": "Combined scope"}
        with patch.object(app, "live_issue", side_effect=lambda identifier:
                          (primary if identifier == ISSUE else candidate, REPO)), \
             patch.object(app.linear, "update", return_value=None) as update:
            for batch in (ISSUE, [ISSUE], ["invalid"], [candidate_id, candidate_id], [42]):
                with self.subTest(batch=batch), self.assertRaises(ValueError):
                    await app.tool("set_plan", {**args, "batch_issues": batch})
            candidate["labels"] = {"nodes": [{"name": "Preview"}]}
            with self.assertRaisesRegex(ValueError, "same Preview"):
                await app.tool("set_plan", {**args, "batch_issues": [candidate_id]})
            update.assert_not_awaited()
            candidate["labels"] = {"nodes": []}
            await app.tool("set_plan", {**args, "batch_issues": [candidate_id]})
            update.assert_awaited_once()
        self.assertEqual(json.loads(self.runner.latest_chat(REPO)["meta"])["batchIssues"], [candidate_id])

    async def test_accept_and_pause_holds_before_linear_moves_and_survives_restart(self):
        app = self.app()
        plan = "Write a verification file."
        live = {"state": {"name": "Backlog", "type": "backlog"},
                "description": f"## Proposed Plan\n\n{plan}"}

        async def move(*_args):
            self.assertIsNone(self.runner.setting(DISPATCH_TIER_PREFIX + ISSUE, None))
            live["state"] = {"name": "Todo", "type": "unstarted"}
            self.queue_linear_todo()
            self.assertEqual(await self.runner.dispatch_queued(), [])

        with patch.object(app, "live_issue", return_value=(live, REPO)), \
             patch.object(app.linear, "set_state", side_effect=move):
            with self.assertRaisesRegex(ValueError, "plan hash"):
                await app.approve_plan({"issue": ISSUE, "pause": True})
            self.runner.save_setting(DISPATCH_TIER_PREFIX + ISSUE, "tier2")
            plan_hash = hashlib.sha256(plan.encode()).hexdigest()
            accepted = await app.approve_plan({"issue": ISSUE, "planHash": plan_hash, "pause": True})
            self.assertTrue(accepted["paused"])
            restarted = Runner(self.root, self.linear)
            self.addCleanup(restarted.db.close)
            self.assertEqual(restarted.held_plans(), [ISSUE])
            self.assertEqual(await restarted.dispatch_queued(), [])
            self.assertEqual(restarted.task(ISSUE)["attempts"], 0)
            self.assertEqual((await app.state(0))["heldIssues"], [ISSUE])
            self.assertEqual(await app.approve_plan({"issue": ISSUE, "action": "resume"}), {"resumed": ISSUE})
        self.assertEqual(restarted.held_plans(), [])
        self.assertTrue(self.runner.wake.is_set())

    async def test_accept_and_pause_rolls_back_if_linear_rejects_the_state_change(self):
        app = self.app()
        plan = "Write a verification file."
        live = {"state": {"name": "Backlog", "type": "backlog"},
                "description": f"## Proposed Plan\n\n{plan}"}

        async def move(*_args):
            self.assertEqual(self.runner.held_plans(), [ISSUE])
            raise RuntimeError("Linear update failed")

        with patch.object(app, "live_issue", return_value=(live, REPO)), \
             patch.object(app.linear, "set_state", side_effect=move):
            plan_hash = hashlib.sha256(plan.encode()).hexdigest()
            with self.assertRaisesRegex(RuntimeError, "Linear update failed"):
                await app.approve_plan({"issue": ISSUE, "planHash": plan_hash, "pause": True})
        self.assertEqual(self.runner.held_plans(), [])

    async def test_plan_hold_clears_after_a_queued_issue_leaves_todo(self):
        for name, kind, attempts in [("Backlog", "backlog", 0), ("Unsure", "backlog", 0),
                                     ("In Progress", "started", 1)]:
            with self.subTest(state=name):
                snapshot = [{"id": "project", "repo": REPO, "issues": [
                    {"identifier": ISSUE, "state": {"name": name, "type": kind}},
                ]}]
                self.runner.set_plan_hold(ISSUE, True)
                self.runner.sync_todo_issues(snapshot)
                self.assertEqual(self.runner.held_plans(), [ISSUE])
                self.queue_linear_todo()
                self.runner.change(ISSUE, attempts=attempts)
                self.runner.sync_todo_issues(snapshot)
                self.assertEqual(self.runner.held_plans(), [])
                self.assertEqual(self.runner.status(), [])
        self.assertEqual(self.queue_linear_todo(), [ISSUE])

    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    async def test_plan_proposal_stays_hidden_after_task_completes_and_page_reloads(self):
        app = self.app()
        live_issue = {
            "id": "lin-202", "identifier": ISSUE, "title": "Completed proposal",
            "url": "https://linear.app/test/issue/KIAN-1",
            "state": {"name": "Backlog", "type": "backlog", "color": "#999"},
            "project": {"id": "project"}, "description": "Original body",
            "labels": {"nodes": []},
        }
        plan = "### Steps\n\n- Implement.\n- Verify."

        async def fake_update(_id, *, description):
            live_issue["description"] = description
            return dict(live_issue)

        app.repos[REPO] = [{"id": "project", "name": "Fixture", "icon": "", "repo": REPO}]
        app.runner.chat("user", f"Propose a plan for {ISSUE}.", repo=REPO)
        with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos), \
             patch.object(app.linear, "issue", new_callable=AsyncMock, return_value=live_issue), \
             patch.object(app.linear, "update", side_effect=fake_update):
            await app.tool("set_plan", {"issue_id": ISSUE, "plan": plan})
        app.runner.chat("assistant", "Plan saved and ready.", repo=REPO)

        plan_hash = issue_summary(live_issue)["planHash"]
        with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos), \
             patch.object(app.linear, "issue", new_callable=AsyncMock, return_value=live_issue), \
             patch.object(app.linear, "set_state", new_callable=AsyncMock):
            await app.approve_plan({"issue": ISSUE, "planHash": plan_hash})

        # Simulate worker completion: task moves to phase='done' (dropped from runner.status())
        # and Linear transitions the issue to Done before the browser reloads.
        with app.runner.db:
            app.runner.db.execute(
                """INSERT INTO tasks(issue,project,repo,title,plan,phase,updated)
                   VALUES (?,?,?,?,?,'done',1)""",
                (ISSUE, "project", REPO, live_issue["title"], plan),
            )
        live_issue["state"] = {"name": "Done", "type": "completed", "color": "#0a0"}
        app.issue_snapshot = [{
            "id": "project", "name": "Fixture", "icon": "", "repo": REPO,
            "issues": [issue_summary(live_issue)],
        }]
        app.issue_revision = "rev-done"

        state = await app.state(0, project="project")
        self.assertEqual(state["tasks"], [])

        probe = r"""
const fs = require("fs");
const vm = require("vm");
const state = JSON.parse(fs.readFileSync(0, "utf8"));
const nodes = new Map();
const makeNode = (tag = "div", id = "") => {
  const node = {
    tag, id, textContent: "", innerHTML: "", value: "", hidden: false, disabled: false, open: false,
    dataset: {}, style: {setProperty() {}}, listeners: {}, children: [],
    classList: {add() {}, remove() {}, toggle() {}},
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
  activeElement: null,
};
const fetch = async () => ({ok: true, json: async () => state});
const ctx = vm.createContext({
  document: doc, fetch, setInterval: () => 0, setTimeout: () => 0, clearTimeout() {},
  requestAnimationFrame: (fn) => fn(), console,
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
(async () => {
  await vm.runInContext("poll()", ctx);
  vm.runInContext("flushChat()", ctx);
  const pendingBox = doc.getElementById("pending-plan-actions");
  const inline = doc.getElementById("messages").querySelectorAll(".plan-accept-button")
    .map((b) => ({text: b.textContent, disabled: b.disabled, state: b.dataset.state}));
  const queueButtons = doc.getElementById("queue").querySelectorAll(".plan-accept-button").length;
  console.log(JSON.stringify({
    pendingHidden: pendingBox.hidden,
    pendingCount: pendingBox.children.length,
    inline,
    queueButtons,
  }));
})();
"""
        panes = Path(__file__).resolve().parents[1] / "symphony/web/panes.js"
        app_js = Path(__file__).resolve().parents[1] / "symphony/web/app.js"
        proc = subprocess.run(
            ["node", "-e", probe, str(panes), str(app_js)],
            input=json.dumps(state), text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout)
        self.assertEqual(res, {
            "pendingHidden": True,
            "pendingCount": 0,
            "inline": [{"text": "Approved", "disabled": True, "state": "approved"}],
            "queueButtons": 0,
        })

    async def test_repo_buttons_and_diagram_persist_and_scope_per_repo_state(self):
        app = self.app()
        second = "owner/second"
        app.repos = {REPO: [{"id": "alpha", "name": "Alpha"}], second: [{"id": "beta", "name": "Beta"}]}
        with patch.object(app, "refresh_projects", new_callable=AsyncMock, return_value=app.repos):
            with self.assertRaisesRegex(ValueError, "Unknown repository"):
                await app.tool("set_repo_button", {"repo": "owner/missing", "label": "X", "prompt": "Y", "mode": "attach"})
            await app.tool("set_repo_button", {
                "repo": REPO.upper(), "label": "Idle reload",
                "prompt": "Keep workers idle.", "mode": "attach",
            })
            await app.tool("render_diagram", {
                "repo": REPO.upper(), "title": "Flow", "mermaid": "flowchart LR\nA-->B",
            })
            state_a = await app.state(0, project="alpha")
            state_b = await app.state(0, project="beta")
            self.assertEqual([b["label"] for b in state_a["buttons"]], ["Idle reload"])
            self.assertEqual(state_b["buttons"], [])
            self.assertEqual(state_a["diagram"]["title"], "Flow")
            self.assertIsNone(state_b["diagram"])
            await app.tool("delete_repo_button", {"repo": REPO, "label": "Idle reload"})
            self.assertEqual((await app.state(0, project="alpha"))["buttons"], [])

    # --- Unified Sequential Queue + 2-Tier Flash -> Hydrogen Pipeline ---

    async def test_linear_todo_auto_queues_and_runs_flash_to_main_with_zero_agy_calls(self):
        self.seed_agy_token()
        app = self.app()
        await app.coordinator.connect()
        self.queue_linear_todo(ISSUE, plan="")  # No ## Proposed Plan required!
        with patch("symphony.runner.ci_runs", AsyncMock(return_value=[
                {"path": ".github/workflows/test.yml", "status": "completed", "conclusion": "success"}])):
            dispatched = await self.runner.dispatch_queued()
            self.assertEqual(dispatched, [ISSUE])
            await self.phase("done")

        self.assertEqual(self.linear.state["name"], "Done")
        self.assertEqual(self.git(self.remote, "show", "main:verified.txt"), "Tested")
        self.assertFalse(self.runner.worktree(ISSUE).exists())
        task = self.runner.task(ISSUE)
        self.assertEqual((task["tier"], task["escalated"], task["detail"]), ("flash", 0, "Done (Flash)."))
        # Zero agy subprocess calls occurred!
        self.assertFalse((self.root / "agy-calls.jsonl").exists())

    async def test_run_and_create_issue_todo_create_linear_issues_and_ship_sequentially(self):
        created = []

        async def create_linear(project_id, team_id, state_id, title, description, priority, estimate,
                                parent_id=None, label_ids=()):
            identifier = f"KIAN-{210 + len(created)}"
            created.append((project_id, team_id, state_id, title, description, priority, estimate, list(label_ids)))
            self.linear.configure(
                identifier,
                state={"name": "Todo", "type": "unstarted"},
                project=project_id,
                priority=priority,
                title=title,
                description=description,
                labels=("Preview",) if "preview" in label_ids else (),
            )
            return {
                "id": f"id-{identifier}", "identifier": identifier,
                "url": f"https://linear.app/fixture/issue/{identifier}",
                "state": {"id": state_id, "name": "Todo", "type": "unstarted"},
                "team": {"id": team_id}, "project": {"id": project_id},
                "parent": None, "priority": priority, "estimate": estimate,
            }

        app, mocks = self.create_issue_fixture(
            labels=[{"id": "preview", "name": "Preview"}],
            create=AsyncMock(side_effect=create_linear),
        )
        await app.handle(REPO, "/run Write one verification file.", "/run Write one verification file.", project="project")
        self.assertEqual(self.runner.task("KIAN-210")["phase"], "queued")
        self.assertFalse(self.runner.task("KIAN-210")["preview"])
        self.assertEqual(created[0][5:8], (3, 1, []))

        second = await app.tool("create_issue", {
            "repo": REPO, "title": "Second", "description": "Second task",
            "priority": 3, "estimate": 2, "state": "Todo",
        })
        self.assertEqual(second["identifier"], "KIAN-211")
        self.assertEqual(self.runner.task("KIAN-211")["phase"], "queued")
        self.assertFalse(self.runner.task("KIAN-211")["preview"])

        with patch("symphony.runner.ci_runs", AsyncMock(return_value=[
                {"path": ".github/workflows/test.yml", "status": "completed", "conclusion": "success"}])):
            # Same-repo Linear tasks run strictly sequentially and transition through Linear states.
            self.assertEqual(await self.runner.dispatch_queued(), ["KIAN-210"])
            self.assertEqual(await self.runner.dispatch_queued(), [])
            await self.phase("done", issue="KIAN-210")
            self.assertEqual(await self.runner.dispatch_queued(), ["KIAN-211"])
            await self.phase("done", issue="KIAN-211")

        self.assertEqual(self.linear.state_calls, [
            ("KIAN-210", "In Progress", "started"), ("KIAN-210", "Done", "completed"),
            ("KIAN-211", "In Progress", "started"), ("KIAN-211", "Done", "completed"),
        ])
        self.assertEqual(self.git(self.remote, "show", "main:verified.txt"), "Tested")

    async def test_optional_checks_allows_omitted_checks_sh(self):
        self.queue_linear_todo(ISSUE)
        with patch.dict(os.environ, {"FIXTURE_SKIP_CHECKS": "1"}), \
             patch("symphony.runner.ci_runs", AsyncMock(return_value=[
                 {"path": ".github/workflows/test.yml", "status": "completed", "conclusion": "success"}])):
            await self.runner.dispatch_queued()
            await self.phase("done")
        self.assertEqual(self.runner.task(ISSUE)["check_exit"], 0)
        self.assertEqual(self.linear.state["name"], "Done")

    async def record_fixture_preview(self, issue, args, cwd, env, log):
        prompt = args[-1]
        self.assertIn("record_video_dir", prompt)
        artifacts = self.runner.artifacts(issue)
        if "Make the menu wider" in prompt:
            self.assertEqual((cwd / "verified.txt").read_text(), "first pass\n")
            (cwd / "verified.txt").write_text("feedback applied\n")
        else:
            (cwd / "verified.txt").write_text("first pass\n")
        (artifacts / PENDING_VIDEO).write_bytes(WEBM_HEADER + (cwd / "verified.txt").read_bytes())
        (artifacts / "checks.sh").write_text("test -s verified.txt\n")

    async def test_preview_label_added_during_run_routes_verified_changes_to_review(self):
        for from_refresh in (False, True):
            issue = ISSUE if not from_refresh else "KIAN-2"
            self.linear.state = {"name": "Todo", "type": "unstarted"}
            self.queue_linear_todo(issue)
            original = self.git(self.remote, "rev-parse", "main")

            async def opencode(_issue, args, cwd, _env, _log):
                live = await self.linear.issue(issue)
                if "already verified changes" in args[-1]:
                    self.assertEqual((cwd / "verified.txt").read_text(), "Verified work\n")
                    (self.runner.artifacts(issue) / PENDING_VIDEO).write_bytes(WEBM_HEADER + b"fixture")
                else:
                    self.assertNotIn("record_video_dir", args[-1])
                    (cwd / "verified.txt").write_text("Verified work\n")
                    if from_refresh:
                        self.runner.sync_todo_issues([{"id": "project", "repo": REPO, "issues": [
                            {"identifier": issue, "state": {"type": "started"}, "labels": [{"name": "Preview"}]}]}])
                        self.assertTrue(self.runner.task(issue)["preview"])
                    else:
                        live["labels"] = {"nodes": [{"name": "Preview"}]}

            with patch.object(self.runner, "run_opencode", side_effect=opencode) as worker:
                self.assertEqual(await self.runner.dispatch_queued(), [issue])
                await self.phase("preview", issue=issue)
                self.assertEqual(worker.await_count, 2)
            self.assertEqual(self.git(self.remote, "rev-parse", "main"), original)
            self.assertEqual(self.git(self.remote, "show", f"symphony/preview-{issue}:verified.txt"), "Verified work")
            self.assertTrue(self.runner.task(issue)["preview"])

    async def test_coordinator_queues_only_preview_feedback_for_linear_tasks(self):
        app = self.app()
        self.queue_linear_todo()
        second = self.queue_task(REPO, "Preview", preview=True)["issue"]
        for issue in (ISSUE, second):
            args = {"task_id": f" {issue.lower()} ", "feedback": "Make the menu wider"}
            with self.assertRaises(BusyError):
                await app.tool("request_preview_changes", args)
            self.runner.change(issue, phase="preview", preview=1, preview_revision="a" * 40)
            for feedback in ("  ", "x" * 25_000):
                with self.assertRaises(ValueError):
                    await app.tool("request_preview_changes", {**args, "feedback": feedback})
            for action in ("approve", "discard"):
                with self.assertRaises(ValueError):
                    await app.tool("request_preview_changes", {**args, "action": action})
                with self.assertRaisesRegex(ValueError, "Unknown tool"):
                    await app.tool(f"{action}_preview", args)
            self.assertEqual(await app.tool("request_preview_changes", args),
                             {"issue": issue, "phase": "preview_queued"})
            self.assertEqual(self.runner.task(issue)["preview_feedback"], args["feedback"])

    async def test_preview_feedback_checks_remote_revision_before_starting_worker(self):
        issue = self.queue_task(REPO, "Change the menu", preview=True)["issue"]
        with patch.object(self.runner, "run_opencode", self.record_fixture_preview):
            await self.runner.dispatch_queued()
            await self.phase("preview", issue=issue)
        preview = self.runner.task(issue)
        branch = preview["branch"]
        self.runner.preview_action(issue, preview["preview_revision"], "feedback", "Widen the menu")

        self.git(self.repo, "fetch", "origin", f"refs/heads/{branch}")
        self.git(self.repo, "switch", "--detach", "FETCH_HEAD")
        self.git(self.repo, "commit", "--allow-empty", "-m", "Advance remote preview")
        self.git(self.repo, "push", "origin", f"HEAD:refs/heads/{branch}")
        remote_head = self.git(self.remote, "rev-parse", branch)

        with patch.object(self.runner, "run_opencode", AsyncMock()) as flash:
            self.assertEqual(await self.runner.dispatch_queued(), [issue])
            await asyncio.wait_for(self.runner.task_jobs[issue], 10)
        flash.assert_not_awaited()
        self.assertEqual(self.runner.task(issue)["phase"], "parked")
        self.assertIn("The remote preview branch changed", self.runner.task(issue)["detail"])
        self.assertEqual(self.git(self.remote, "rev-parse", branch), remote_head)

    async def test_preview_iteration_persists_releases_lock_and_approves_via_rebase_and_ci(self):
        app = self.app()
        app.repos = {REPO: [{"id": "project", "name": "Fixture"}]}
        self.queue_linear_todo()
        live = await self.linear.issue(ISSUE)
        live["labels"] = {"nodes": [{"name": "Preview"}]}
        original = self.git(self.remote, "rev-parse", "main")
        ref = f"symphony/preview-{ISSUE}"
        with patch.object(self.runner, "run_opencode", self.record_fixture_preview), \
             patch("symphony.runner.ci_runs", AsyncMock(return_value=[
                 {"path": ".github/workflows/test.yml", "status": "completed", "conclusion": "success"}])) as ci:
            self.assertEqual(await self.runner.dispatch_queued(), [ISSUE])
            await self.phase("preview")
            revision = self.git(self.remote, "rev-parse", ref)
            self.assertIn("[skip ci]", self.git(self.remote, "log", "-1", "--format=%s", ref))
            self.assertEqual(self.git(self.remote, "rev-parse", "main"), original)
            self.assertFalse(self.runner.worktree(ISSUE).exists())
            self.assertFalse(self.runner._repo_busy(REPO))
            self.assertEqual((await app.state(0, project="project"))["workByRepo"], {REPO: "waiting"})
            self.runner.draining = True
            self.assertTrue(await app.idle())
            self.runner.draining = False
            restarted = Runner(self.root, self.linear)
            self.addCleanup(restarted.db.close)
            restarted.recover()
            self.assertEqual(restarted.task(ISSUE)["phase"], "preview")
            self.assertEqual(restarted.task(ISSUE)["preview_revision"], revision)

            other = self.queue_task(REPO, "Unrelated task")["issue"]
            self.runner.change(other, phase="working")
            await app.preview_action({"issue": ISSUE, "revision": revision, "action": "feedback",
                                      "feedback": "Make the menu wider"})
            self.assertEqual(await self.runner.dispatch_queued(), [])
            self.runner.change(other, phase="done")
            self.assertEqual(await self.runner.dispatch_queued(), [ISSUE])
            await self.phase("preview")
            updated = self.git(self.remote, "rev-parse", ref)
            self.assertNotEqual(updated, revision)
            self.assertEqual((self.runner.artifacts(ISSUE) / VIDEO_NAME).read_bytes(),
                             WEBM_HEADER + b"feedback applied\n")
            self.assertEqual(self.git(self.remote, "rev-parse", "main"), original)
            ci.assert_not_awaited()
            with self.assertRaises(BusyError):
                self.runner.preview_action(ISSUE, revision, "approve")

            (self.repo / "on-main.txt").write_text("new on main\n")
            self.git(self.repo, "add", "on-main.txt")
            self.git(self.repo, "commit", "-m", "Advance main")
            self.git(self.repo, "push", "origin", "main")
            (self.runner.artifacts(ISSUE) / "checks.sh").write_text("test -s on-main.txt && test -s verified.txt\n")
            self.runner.preview_action(ISSUE, updated, "approve")
            self.assertEqual(await self.runner.dispatch_queued(), [ISSUE])
            await self.phase("done")

        self.assertEqual(self.git(self.remote, "show", "main:verified.txt"), "feedback applied")
        self.assertEqual(self.git(self.remote, "show", "main:on-main.txt"), "new on main")
        self.assertNotIn("[skip ci]", self.git(self.remote, "log", "-1", "--format=%s", "main"))
        self.assertEqual(self.git(self.remote, "branch", "--list", ref), "")
        self.assertEqual(self.linear.state_calls, [(ISSUE, "In Progress", "started"), (ISSUE, "Done", "completed")])
        self.assertEqual(len(self.runner.rows("SELECT 1 FROM execution WHERE issue=? AND kind='verification'", (ISSUE,))), 3)
        ci.assert_awaited_once()

    async def test_preview_discard_and_linear_close_remove_branch_and_video(self):
        async def create_preview(project_id, team_id, state_id, title, description, priority, estimate,
                                 parent_id=None, label_ids=()):
            self.assertEqual(list(label_ids), ["preview"])
            self.linear.configure(
                "KIAN-220", state={"name": "Todo", "type": "unstarted"}, project=project_id,
                priority=priority, title=title, description=description, labels=("Preview",),
            )
            return {
                "id": "id-220", "identifier": "KIAN-220",
                "url": "https://linear.app/fixture/issue/KIAN-220",
                "state": {"id": state_id, "name": "Todo", "type": "unstarted"},
                "team": {"id": team_id}, "project": {"id": project_id},
                "parent": None, "priority": priority, "estimate": estimate,
            }

        app, _mocks = self.create_issue_fixture(
            labels=[{"id": "preview", "name": "Preview"}],
            create=AsyncMock(side_effect=create_preview),
        )
        await app.handle(REPO, "/preview Change the menu", "/preview Change the menu", project="project")
        with patch.object(self.runner, "run_opencode", self.record_fixture_preview):
            self.assertEqual(await self.runner.dispatch_queued(), ["KIAN-220"])
            await self.phase("preview", issue="KIAN-220")
            self.linear.configure(ISSUE, state={"name": "Todo", "type": "unstarted"}, labels=("Preview",))
            self.queue_linear_todo()
            self.assertEqual(await self.runner.dispatch_queued(), [ISSUE])
            await self.phase("preview")
        self.runner.preview_action("KIAN-220", self.runner.task("KIAN-220")["preview_revision"], "discard")
        self.runner.clear_closed_tasks({ISSUE})
        self.runner.start_preview_cleanup()
        for issue in ("KIAN-220", ISSUE):
            await self.phase("done", issue=issue)
            self.assertEqual(self.git(self.remote, "branch", "--list", f"symphony/preview-{issue}"), "")
            self.assertFalse((self.runner.artifacts(issue) / VIDEO_NAME).exists())
        self.assertEqual(self.runner.task(ISSUE)["detail"], CLOSED_IN_LINEAR_DETAIL)

    async def test_preview_missing_walkthrough_parks_without_publishing(self):
        issue = self.queue_task(REPO, "Change the menu", preview=True)["issue"]
        initial = self.git(self.remote, "rev-parse", "main")
        await self.runner.dispatch_queued()
        await self.phase("parked", issue=issue)
        self.assertIn("No valid walkthrough", self.runner.task(issue)["detail"])
        self.assertEqual(self.git(self.remote, "rev-parse", "main"), initial)
        self.assertEqual(self.git(self.remote, "branch", "--list", f"symphony/preview-{issue}"), "")

    async def test_preview_approval_conflict_retries_from_current_main(self):
        issue = self.queue_task(REPO, "Change the menu", preview=True)["issue"]
        with patch.object(self.runner, "run_opencode", self.record_fixture_preview):
            await self.runner.dispatch_queued()
            await self.phase("preview", issue=issue)
        (self.repo / "verified.txt").write_text("conflicts from main\n")
        self.git(self.repo, "add", "verified.txt")
        self.git(self.repo, "commit", "-m", "Conflicting main change")
        self.git(self.repo, "push", "origin", "main")
        revision = self.runner.task(issue)["preview_revision"]
        self.runner.preview_action(issue, revision, "approve")
        await self.runner.dispatch_queued()
        await self.phase("parked", issue=issue)
        self.assertIn("merge conflict", self.runner.task(issue)["detail"])
        self.assertEqual(self.git(self.remote, "rev-parse", f"symphony/preview-{issue}"), revision)
        self.assertEqual(self.git(self.remote, "show", "main:verified.txt"), "conflicts from main")

        async def reconcile(task_issue, args, cwd, env, log):
            self.assertIn("Retry against current origin/main", args[-1])
            self.assertEqual((cwd / "verified.txt").read_text(), "conflicts from main\n")
            await self.record_fixture_preview(task_issue, args, cwd, env, log)

        current_main = self.git(self.remote, "rev-parse", "main")
        await self.app().handle(REPO, f"/retry {issue}", f"/retry {issue}")
        with patch.object(self.runner, "run_opencode", reconcile):
            self.assertEqual(await self.runner.dispatch_queued(), [issue])
            await self.phase("preview", issue=issue)
        self.assertEqual(self.git(self.remote, "rev-parse", f"symphony/preview-{issue}^"), current_main)
        updated = self.runner.task(issue)["preview_revision"]
        self.assertNotEqual(updated, revision)
        self.runner.preview_action(issue, updated, "approve")
        with patch("symphony.runner.ci_runs", AsyncMock(return_value=[{
            "path": ".github/workflows/test.yml", "status": "completed", "conclusion": "success",
        }])):
            await self.runner.dispatch_queued()
            await self.phase("done", issue=issue)

    async def test_preview_approval_rechecks_without_rebase_and_parks_on_failed_ci(self):
        self.queue_linear_todo()
        (await self.linear.issue(ISSUE))["labels"] = {"nodes": [{"name": "Preview"}]}
        with patch.object(self.runner, "run_opencode", self.record_fixture_preview):
            await self.runner.dispatch_queued()
            await self.phase("preview")
        revision = self.runner.task(ISSUE)["preview_revision"]
        self.runner.preview_action(ISSUE, revision, "approve")
        with patch("symphony.runner.ci_runs", AsyncMock(return_value=[{
            "path": ".github/workflows/test.yml", "status": "completed", "conclusion": "failure",
            "html_url": "https://github.com/owner/project/actions/runs/42",
        }])), patch.object(self.runner, "has_opencode_go_key", return_value=False):
            self.assertEqual(await self.runner.dispatch_queued(), [ISSUE])
            await self.phase("parked")
        self.assertIn("ended with failure", self.runner.task(ISSUE)["detail"])
        self.assertEqual(self.git(self.remote, "rev-parse", f"symphony/preview-{ISSUE}"), revision)
        self.assertEqual(self.linear.state_calls, [(ISSUE, "In Progress", "started")])
        self.assertEqual(len(self.runner.rows("SELECT 1 FROM execution WHERE issue=? AND kind='verification'", (ISSUE,))), 2)
        landed = self.git(self.remote, "rev-parse", "main")
        self.assertEqual(landed, self.runner.task(ISSUE)["revision"])

        async def repair(issue, args, cwd, env, log):
            self.assertEqual(self.git(cwd, "rev-parse", "HEAD"), landed)
            self.assertEqual((cwd / "verified.txt").read_text(), "first pass\n")
            await self.record_fixture_preview(issue, args, cwd, env, log)
            (cwd / "verified.txt").write_text("fixed CI\n")

        self.runner.retry(ISSUE)
        with patch.object(self.runner, "run_opencode", repair):
            self.assertEqual(await self.runner.dispatch_queued(), [ISSUE])
            await self.phase("preview")
        self.assertEqual(self.git(self.remote, "rev-parse", f"symphony/preview-{ISSUE}^"), landed)
        self.assertEqual(self.git(self.remote, "rev-parse", "main"), landed)
        self.assertEqual(self.git(self.remote, "show", f"symphony/preview-{ISSUE}:verified.txt"), "fixed CI")

    async def test_parked_preview_feedback_retry_preserves_baseline_and_closes_cleanly(self):
        issue = self.queue_task(REPO, "Change the menu", preview=True)["issue"]
        with patch.object(self.runner, "run_opencode", self.record_fixture_preview):
            await self.runner.dispatch_queued()
            await self.phase("preview", issue=issue)

        async def failed_feedback(task, args, cwd, env, log):
            self.assertIn("Make the menu wider", args[-1])
            self.assertEqual((cwd / "verified.txt").read_text(), "first pass\n")
            self.assertFalse((cwd / "main-only.txt").exists())
            (cwd / "verified.txt").write_text("incomplete change\n")
            raise RuntimeError("Worker died before recording.")

        (self.repo / "main-only.txt").write_text("Main moved while previewing.\n")
        self.git(self.repo, "add", "main-only.txt")
        self.git(self.repo, "commit", "-m", "Advance main")
        self.git(self.repo, "push", "origin", "main")
        revision = self.runner.task(issue)["preview_revision"]
        preview_branch = f"symphony/preview-{issue}"
        parked_branch = f"symphony/parked-{issue}"
        self.runner.preview_action(issue, revision, "feedback", "Make the menu wider")
        with patch.object(self.runner, "run_opencode", failed_feedback):
            await self.runner.dispatch_queued()
            await self.phase("parked", issue=issue)
            self.runner.retry(issue)
            await self.runner.dispatch_queued()
            await self.phase("parked", issue=issue)
        self.assertEqual(self.git(self.remote, "rev-parse", preview_branch), revision)
        self.assertEqual(self.git(self.remote, "show", f"{parked_branch}:verified.txt"), "incomplete change")
        self.assertIn("Worker died before recording", self.runner.task(issue)["detail"])
        with self.assertRaises(BusyError):
            self.runner.preview_action(issue, revision, "discard")
        with self.assertRaises(BusyError):
            self.runner.preview_action(issue, revision, "approve")
        self.runner.clear_closed_tasks({issue})
        self.runner.start_preview_cleanup()
        await self.phase("done", issue=issue)
        self.assertEqual(self.git(self.remote, "branch", "--list", preview_branch), "")
        self.assertFalse((self.runner.artifacts(issue) / VIDEO_NAME).exists())
        self.assertNotIn(issue, [task["issue"] for task in self.runner.status()])

    async def test_worker_env_strips_secrets_sets_mcp_and_denies_websearch_and_push(self):
        shared = self.root / "shared-AGENTS.md"
        shared.write_text("# Shared\n\n- GLOBAL-WORKER-RULE\n")
        self.queue_linear_todo(ISSUE)
        with patch("symphony.runner.SHARED_AGENTS", shared), \
             patch.dict(os.environ, {
                 "GITHUB_TOKEN": "gh-secret",
                 "GH_TOKEN": "gh-cli-secret",
                 "LINEAR_API_KEY": "lin-secret",
                 "OPENAI_API_KEY": "oa-secret",
                 "OPENCODE_GO_API_KEY": "go-secret",
                 "LINEAR_WEBHOOK_SECRET": "webhook-secret",
                 "LINEAR_WEBHOOK_PATH_TOKEN": "webhook-path-token-0123456789abcdef0123",
                 "SYMPHONY_INTERNAL_TOKEN": "internal-secret",
             }), \
             patch("symphony.runner.ci_runs", AsyncMock(return_value=[
                 {"path": ".github/workflows/test.yml", "status": "completed", "conclusion": "success"}])):
            install_agent_instructions(self.root)
            await self.runner.dispatch_queued()
            await self.phase("done")

        record = json.loads((self.runner.artifacts(ISSUE) / "worker-envs.jsonl").read_text().splitlines()[0])
        for key in ("github", "gh", "linear", "openai", "api_key", "webhook", "webhook_path", "internal"):
            self.assertFalse(record[key], key)
        self.assertIn("GLOBAL-WORKER-RULE", record["agents"])
        permissions = record["config"]["permissions"]
        self.assertIn({"action": "websearch", "resource": "*", "effect": "deny"}, permissions)
        self.assertIn({"action": "shell", "resource": "git push *", "effect": "deny"}, permissions)
        self.assertIn({"action": "shell", "resource": "gh pr create *", "effect": "deny"}, permissions)
        self.assertIn({"action": "subagent", "resource": "*", "effect": "deny"}, permissions)

    async def test_auto_rebase_pushes_cleanly_and_parks_on_merge_conflict(self):
        # 1. Clean auto-rebase when origin/main advances on a non-conflicting file.
        first = self.queue_task(REPO, "Write verified.txt")["issue"]
        original_publish = self.runner.publish

        async def advance_then_publish(issue):
            other = self.root / "other-clone"
            self.git(self.root, "clone", str(self.remote), str(other))
            self.git(other, "config", "user.name", "Other")
            self.git(other, "config", "user.email", "other@example.test")
            (other / "CHANGELOG.md").write_text("Unrelated upstream commit\n")
            self.git(other, "add", "CHANGELOG.md")
            self.git(other, "commit", "-m", "Upstream change")
            self.git(other, "push", "origin", "main")
            return await original_publish(issue)

        with patch.object(self.runner, "publish", side_effect=advance_then_publish), \
             patch("symphony.runner.ci_runs", AsyncMock(return_value=[
                 {"path": ".github/workflows/test.yml", "status": "completed", "conclusion": "success"}])):
            await self.runner.dispatch_queued()
            await self.phase("done", issue=first)
        self.assertEqual(self.git(self.remote, "show", "main:verified.txt"), "Tested")
        self.assertEqual(self.git(self.remote, "show", "main:CHANGELOG.md"), "Unrelated upstream commit")

        # 2. Merge conflict on verified.txt -> aborts rebase, pushes symphony/parked-<id>, parks.
        second = self.queue_task(REPO, "Conflicting update")["issue"]

        async def conflict_then_publish(issue):
            other = self.root / "conflict-clone"
            self.git(self.root, "clone", str(self.remote), str(other))
            self.git(other, "config", "user.name", "Other")
            self.git(other, "config", "user.email", "other@example.test")
            (other / "verified.txt").write_text("Upstream conflict\n")
            self.git(other, "add", "verified.txt")
            self.git(other, "commit", "-m", "Conflicting commit")
            self.git(other, "push", "origin", "main")
            return await original_publish(issue)

        with patch.dict(os.environ, {"FIXTURE_CONTENT": "Worker conflict\n", "FIXTURE_SKIP_CHECKS": "1"}), \
             patch.object(self.runner, "publish", side_effect=conflict_then_publish):
            await self.runner.dispatch_queued()
            await self.phase("parked", issue=second)
        task = self.runner.task(second)
        self.assertIn("merge conflict", task["detail"])
        self.assertIn("verified.txt", task["detail"])
        self.assertEqual(task["branch"], f"symphony/parked-{second}")
        self.assertEqual(self.git(self.remote, "show", f"symphony/parked-{second}:verified.txt"), "Worker conflict")

        # 3. Non-conflict git rebase failure preserves the real git error instead of blaming a merge conflict.
        third = self.queue_task(REPO, "Rebase error test")["issue"]

        async def advance_and_fail_rebase(issue):
            other = self.root / "error-clone"
            self.git(self.root, "clone", str(self.remote), str(other))
            (other / "NOTES.md").write_text("Another upstream commit\n")
            self.git(other, "add", "NOTES.md")
            self.git(other, "-c", "user.name=Other", "-c", "user.email=other@example.test",
                     "commit", "-m", "Upstream notes")
            self.git(other, "push", "origin", "main")

            async def failing_git(path, *args):
                if args and args[0] == "rebase" and args[1:] != ("--abort",):
                    raise RuntimeError("fatal: unable to create lockfile")
                return await symphony_git(path, *args)

            with patch("symphony.runner.git", side_effect=failing_git):
                return await original_publish(issue)

        with patch.dict(os.environ, {"FIXTURE_CONTENT": "Worker non-conflict\n", "FIXTURE_SKIP_CHECKS": "1"}), \
             patch.object(self.runner, "publish", side_effect=advance_and_fail_rebase):
            await self.runner.dispatch_queued()
            await self.phase("parked", issue=third)
        task = self.runner.task(third)
        self.assertIn("unable to create lockfile", task["detail"])
        self.assertNotIn("merge conflict", task["detail"])
        self.assertEqual(task["branch"], f"symphony/parked-{third}")
        self.assertEqual(self.git(self.remote, "show", f"symphony/parked-{third}:verified.txt"), "Worker non-conflict")

    async def test_flash_failures_cold_reset_and_auto_escalate_to_hydrogen(self):
        self.seed_agy_token()
        app = self.app()
        await app.coordinator.connect()

        for index, (env_patch, expected_trigger) in enumerate([
            ({"FIXTURE_CHECKS_FAIL": "1", "FIXTURE_DIRTY_FILE": "1"}, "check_failed"),
            ({"FIXTURE_BLOCK": "Need deeper reasoning", "FIXTURE_DIRTY_FILE": "1"}, "blocked"),
        ], start=1):
            with self.subTest(trigger=expected_trigger):
                task_id = self.queue_task(REPO, f"Task {index}")["issue"]
                with patch.dict(os.environ, env_patch), \
                     patch("symphony.runner.ci_runs", AsyncMock(return_value=[
                         {"path": ".github/workflows/test.yml", "status": "completed", "conclusion": "success"}])):
                    await self.runner.dispatch_queued()
                    await self.phase("done", issue=task_id)

                task = self.runner.task(task_id)
                self.assertEqual(task["tier"], "agy")
                self.assertEqual(task["escalated"], 1)
                self.assertEqual(task["trigger"], expected_trigger)
                self.assertEqual(task["detail"], "Done (Hydrogen).")
                self.assertEqual(self.git(self.remote, "show", "main:verified.txt"), "Escalated")
                esc_prompt = (self.runner.artifacts(task_id) / "escalation-prompt.txt").read_text()
                self.assertIn(f"Trigger: {expected_trigger}", esc_prompt)
                self.assertIn("flash-dirty.txt", esc_prompt)

        # Verify worker escalation agy call used ESCALATION_MODEL and stripped secrets.
        calls = [json.loads(line) for line in (self.root / "agy-calls.jsonl").read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        for call_rec in calls:
            self.assertEqual(call_rec["args"][call_rec["args"].index("--model") + 1], ESCALATION_MODEL)
            self.assertFalse(call_rec["github"])
            self.assertFalse(call_rec["linear"])
            self.assertFalse(call_rec["internal"])

    async def test_flash_timeout_parks_wip_and_hands_back_without_escalating(self):
        app = self.app()
        issue = self.queue_task(REPO, "Slow task")["issue"]
        self.runner.escalator = Mock()
        with patch("symphony.runner.FLASH_TIMEOUT_SECONDS", 0.5), patch.dict(os.environ, {"FIXTURE_FLASH_SLEEP": "5"}):
            await self.runner.dispatch_queued()
            await self.phase("parked", issue=issue)
        parked = self.runner.task(issue)
        self.assertEqual((parked["tier"], parked["trigger"], parked["attempts"]), ("flash", "timeout", 1))
        self.assertEqual(self.git(self.remote, "show", f"symphony/parked-{issue}:flash-dirty.txt"), "dirty-from-flash")
        self.runner.escalator.run_escalation_worker.assert_not_called()
        event, = self.runner.rows("SELECT detail FROM events WHERE delivered=0 AND issue=?", (issue,))
        self.assertIn("explicitly dispatch Tier 2", event["detail"])
        self.assertIn("flash-dirty.txt", event["detail"])
        with patch.object(app, "respond", AsyncMock()) as respond:
            self.runner.wake.set()
            pump = asyncio.create_task(app.pump())
            try:
                async with asyncio.timeout(3):
                    while not respond.await_count:
                        await asyncio.sleep(.01)
                self.assertEqual(respond.await_args.args[0], REPO)
                self.assertIn(f"WIP branch: symphony/parked-{issue}", respond.await_args.args[1])
            finally:
                pump.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(pump, 3)

    async def test_worker_timeout_uses_linear_estimate(self):
        from symphony.runner import worker_timeout_seconds

        self.assertEqual([worker_timeout_seconds(size) for size in (None, 1, 2, 3, 5, 8)],
                         [1800, 1800, 1800, 2700, 3600, 3600])
        self.queue_linear_todo()
        (await self.linear.issue(ISSUE))["estimate"] = 5
        with patch.object(self.runner, "run_worker", AsyncMock()):
            self.assertEqual(await self.runner.dispatch_queued(), [ISSUE])
        self.assertEqual(self.runner.task(ISSUE)["estimate"], 5)

    async def test_timeout_retry_auto_escalates_from_current_main(self):
        issue = self.queue_task(REPO, "Slow task")["issue"]

        async def timeout(_issue, _args, cwd, _env, _log):
            (cwd / "timeout.txt").write_text("Saved work")
            raise TimeoutError

        with patch.object(self.runner, "run_opencode", timeout):
            await self.runner.dispatch_queued()
            await self.phase("parked", issue=issue)
        parked_head = self.git(self.remote, "rev-parse", f"symphony/parked-{issue}")
        (self.repo / "README.md").write_text("Fresh main")
        self.git(self.repo, "commit", "-am", "Advance main")
        self.git(self.repo, "push", "origin", "main")
        main_head = self.git(self.remote, "rev-parse", "main")
        attempts = []

        def inspect_start(cwd):
            attempts.append((self.git(cwd, "rev-parse", "HEAD"), (cwd / "timeout.txt").exists(),
                             self.runner.task(issue)["branch"]))

        async def fail_checks(_issue, _args, cwd, _env, _log):
            inspect_start(cwd)
            (self.runner.artifacts(issue) / "checks.sh").write_text("exit 1")

        async def escalate(_issue, _repo, _prompt, cwd, _log, *, timeout):
            inspect_start(cwd)

        self.runner.escalator = Mock(can_auto_escalate=Mock(return_value=(True, "")),
                                     run_escalation_worker=AsyncMock(side_effect=escalate))
        self.runner.retry(issue, tier="tier1")
        with patch.object(self.runner, "run_opencode", fail_checks):
            self.assertEqual(await self.runner.dispatch_queued(), [issue])
            await asyncio.wait_for(self.runner.task_jobs[issue], 10)
        self.assertEqual(attempts, [(parked_head, True, ""), (main_head, False, "")])
        self.assertEqual(self.runner.task(issue)["trigger"], "check_failed")
        self.assertEqual(self.runner.task(issue)["phase"], "done")

    async def test_explicit_tier_two_retry_resumes_parked_timeout_without_flash(self):
        app = self.app()
        issue = self.queue_task(REPO, "Parked task")["issue"]
        branch = f"symphony/parked-{issue}"
        (self.repo / "README.md").write_text("Saved work")
        self.git(self.repo, "commit", "-am", "Park the timed-out work")
        self.git(self.repo, "push", "origin", f"HEAD:refs/heads/{branch}")
        self.runner.change(issue, phase="parked", trigger="timeout", tier="flash", branch=branch)

        async def escalate(task, _repo, _prompt, cwd, _log, *, timeout):
            self.assertEqual((cwd / "README.md").read_text(), "Saved work")
            self.assertEqual(self.runner.task(task)["branch"], "")

        self.runner.escalator = Mock(run_escalation_worker=AsyncMock(side_effect=escalate))
        await app.tool("retry_task", {"task_id": issue, "tier": "tier2", "direction": "Use the new API"})
        with patch.object(self.runner, "run_opencode", AsyncMock()) as flash, \
             patch.object(self.runner, "publish", AsyncMock()) as publish:
            self.assertEqual(await self.runner.dispatch_queued(), [issue])
            await asyncio.wait_for(self.runner.task_jobs[issue], 10)
            flash.assert_not_awaited()
            publish.assert_awaited_once_with(issue)
        self.assertIn("Use the new API", self.runner.escalator.run_escalation_worker.await_args.args[2])
        self.assertEqual(self.runner.task(issue)["escalated"], 0)

    async def test_both_tiers_failing_pushes_parked_branch_and_unblocks_next_queued_task(self):
        self.seed_agy_token()
        app = self.app()
        await app.coordinator.connect()
        first = self.queue_task(REPO, "Failing task")["issue"]

        with patch.dict(os.environ, {"FIXTURE_CHECKS_FAIL": "1", "FIXTURE_ESC_FAIL": "1"}):
            self.assertEqual(await self.runner.dispatch_queued(), [first])
            await self.phase("parked", issue=first)

        parked = self.runner.task(first)
        self.assertEqual(parked["phase"], "parked")
        self.assertEqual(parked["branch"], f"symphony/parked-{first}")
        self.assertEqual(self.git(self.remote, "show", f"symphony/parked-{first}:verified.txt"), "Escalated")
        self.assertFalse(self.runner.worktree(first).exists())

        # Parked task does not block subsequent tasks from dispatching and shipping cleanly!
        second = self.queue_task(REPO, "Next healthy task")["issue"]
        with patch("symphony.runner.ci_runs", AsyncMock(return_value=[
                {"path": ".github/workflows/test.yml", "status": "completed", "conclusion": "success"}])):
            self.assertEqual(await self.runner.dispatch_queued(), [second])
            await self.phase("done", issue=second)
        self.assertEqual(self.git(self.remote, "show", "main:verified.txt"), "Tested")

    async def test_ci_failure_after_push_parks_without_duplicate_wip_branch(self):
        issue = self.queue_task(REPO, "CI failing task")["issue"]
        with patch("symphony.runner.ci_runs", AsyncMock(return_value=[{
            "id": 99, "run_attempt": 1, "name": "test",
            "path": ".github/workflows/test.yml", "status": "completed",
            "conclusion": "failure", "html_url": "https://github.com/owner/project/actions/runs/99",
        }])), patch("symphony.runner.ci_jobs", AsyncMock(return_value=[])):
            await self.runner.dispatch_queued()
            await self.phase("parked", issue=issue)
        parked = self.runner.task(issue)
        self.assertEqual(parked["branch"], "")
        self.assertIn("ended with failure", parked["detail"])
        branches = self.git(self.remote, "branch", "--list", "symphony/parked-*")
        self.assertEqual(branches, "")

    async def test_quota_guard_and_provider_pause_prevent_unwanted_escalation(self):
        self.seed_agy_token()
        app = self.app()
        await app.coordinator.connect()

        # 1. Antigravity quota <= 20% left -> skips Hydrogen escalation and parks cleanly.
        app.coordinator.rate_limits = {"5h": {"left": 15, "resetsAt": None}, "weekly": {"left": 80, "resetsAt": None}}
        app.coordinator.accounts[app.coordinator.active_account]["checkedAt"] = time.time()
        first = self.queue_task(REPO, "Low quota task")["issue"]
        with patch.dict(os.environ, {"FIXTURE_CHECKS_FAIL": "1"}):
            await self.runner.dispatch_queued()
            await self.phase("parked", issue=first)
        self.assertIn("Auto-escalation skipped", self.runner.task(first)["detail"])
        self.assertEqual(self.runner.task(first)["escalated"], 0)
        self.assertFalse((self.root / "agy-calls.jsonl").exists())

        # 2. OpenCode Go 429 pauses Go and parks WITHOUT wasting Antigravity escalation.
        app.coordinator.rate_limits = {"5h": {"left": 90, "resetsAt": None}, "weekly": {"left": 90, "resetsAt": None}}
        second = self.queue_task(REPO, "Throttled task")["issue"]
        with patch.dict(os.environ, {"FIXTURE_FLASH_429": "1"}):
            await self.runner.dispatch_queued()
            await self.phase("parked", issue=second)
        self.assertIn("OpenCode Go", self.runner.setting("paused"))
        self.assertEqual(self.runner.task(second)["escalated"], 0)
        self.assertFalse((self.root / "agy-calls.jsonl").exists())

    async def test_stats_and_retry_commands_report_and_requeue_tasks(self):
        app = self.app()
        with self.runner.db:
            self.runner.db.execute(
                """INSERT INTO tasks(issue,project,repo,title,plan,phase,tier,escalated,trigger,updated)
                   VALUES ('KIAN-1','p',?,'A','P','done','flash',0,'',1),
                          ('KIAN-2','p',?,'B','P','done','agy',1,'timeout',2),
                          ('KIAN-3','p',?,'C','P','parked','agy',1,'check_failed',3)""",
                (REPO, REPO, REPO),
            )
        await app.handle(REPO, "/stats", "/stats")
        stats_msg = self.runner.rows("SELECT text FROM chat WHERE repo=? ORDER BY id DESC LIMIT 1", (REPO,))[0]["text"]
        self.assertIn("1 passed on Flash", stats_msg)
        self.assertIn("1 auto-escalated & passed on Hydrogen", stats_msg)
        self.assertIn("1 parked", stats_msg)
        self.assertIn("timeout: 1", stats_msg)

        await app.handle(REPO, "/retry KIAN-3", "/retry KIAN-3")
        retried = self.runner.task("KIAN-3")
        self.assertEqual((retried["phase"], retried["escalated"], retried["trigger"]), ("queued", 0, ""))

    async def test_direct_tier2_hydrogen_reported_accurately_in_finish_and_stats(self):
        with self.runner.db:
            self.runner.db.execute(
                """INSERT INTO tasks(issue,project,repo,title,plan,phase,tier,escalated,trigger,updated)
                   VALUES ('KIAN-701','p',?,'Flash task','P','done','flash',0,'',1),
                          ('KIAN-702','p',?,'Direct H2','P','finishing','agy',0,'',2)""",
                (REPO, REPO),
            )
        await self.runner.finish("KIAN-702")
        finished = self.runner.task("KIAN-702")
        self.assertEqual(finished["phase"], "done")
        self.assertEqual(finished["detail"], "Done (Hydrogen).")

        stats = self.runner.stats()
        self.assertIn("1 passed on Flash", stats)
        self.assertIn("0 auto-escalated & passed on Hydrogen", stats)
        self.assertIn("1 passed directly on Hydrogen", stats)

    async def test_push_without_matching_workflows_finishes_immediately(self):
        (self.repo / ".github/workflows/test.yml").write_text("on:\n  push:\n    paths: ['docs/**']\n")
        self.git(self.repo, "commit", "-am", "Filter tests to docs")
        self.git(self.repo, "push", "origin", "main")
        self.queue_linear_todo(ISSUE)
        with patch("symphony.runner.ci_runs") as ci:
            await self.runner.dispatch_queued()
            await self.phase("done")
            ci.assert_not_awaited()
        self.assertEqual(self.linear.state["name"], "Done")
        self.assertEqual(self.git(self.remote, "show", "main:verified.txt"), "Tested")

    async def test_workflow_run_image_workflow_does_not_block_push_ci(self):
        (self.repo / ".github/workflows/image.yml").write_text(
            "name: image\non:\n  workflow_run:\n    workflows: ['test']\n    types: [completed]\n"
        )
        self.git(self.repo, "add", ".github/workflows/image.yml")
        self.git(self.repo, "commit", "-m", "Add workflow_run image workflow")
        (self.repo / "verified.txt").write_text("Triggered\n")
        self.git(self.repo, "add", "verified.txt")
        self.git(self.repo, "commit", "-m", "Change verified file")
        base = self.git(self.repo, "rev-parse", "HEAD~1")
        head = self.git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(await ci_workflows(self.repo, base, head), [".github/workflows/test.yml"])

    async def test_draining_holds_new_dispatch_and_continue_clears_pause_only(self):
        app = self.app()
        self.queue_linear_todo(ISSUE)
        self.runner.save_setting("paused", "OpenCode Go: quota")
        self.runner.draining = True
        await app.handle(REPO, "/continue", "/continue")
        self.assertEqual(self.runner.setting("paused"), "")
        self.assertTrue(self.runner.draining)
        self.assertEqual(await self.runner.dispatch_queued(), [])
        self.assertEqual(self.runner.task(ISSUE)["attempts"], 0)

        await app.set_draining(False)
        pending = []
        with patch.object(self.runner, "job", side_effect=pending.append):
            self.assertEqual(await self.runner.dispatch_queued(), [ISSUE])
        for coroutine in pending:
            coroutine.close()
        self.assertEqual(self.runner.task(ISSUE)["phase"], "working")

    async def test_database_schema_migration_upgrades_legacy_phases_and_index(self):
        legacy = self.root / "legacy"
        legacy.mkdir()
        with sqlite3.connect(legacy / "symphony.sqlite3") as db:
            db.executescript("""
                CREATE TABLE tasks (
                    issue TEXT PRIMARY KEY, project TEXT NOT NULL, repo TEXT NOT NULL,
                    title TEXT NOT NULL, plan TEXT NOT NULL, phase TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, session TEXT, pid INTEGER,
                    base TEXT, tree TEXT, audit TEXT, check_exit INTEGER, detail TEXT,
                    revision TEXT, workflows TEXT, updated REAL NOT NULL
                );
                CREATE UNIQUE INDEX repository_owner
                    ON tasks(repo)
                    WHERE phase IN ('working', 'review', 'blocked', 'publishing', 'ci', 'finishing', 'finish_failed');
                CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO settings(key, value) VALUES
                    ('model', 'gpt-6.1-sol'),
                    ('effort', 'high'),
                    ('thread', 'old-codex-thread'),
                    ('tools_hash', 'old-hash'),
                    ('view', 'proj-keep');
                INSERT INTO tasks(issue,project,repo,title,plan,phase,updated) VALUES
                    ('KIAN-1','p','owner/a','A','P','approved',1),
                    ('KIAN-2','p','owner/a','B','P','review',2),
                    ('KIAN-3','p','owner/b','C','P','blocked',3);
            """)
        migrated = Runner(legacy, self.linear)
        self.addCleanup(migrated.db.close)
        self.assertEqual(migrated.task("KIAN-1")["phase"], "queued")
        self.assertEqual(migrated.task("KIAN-2")["phase"], "parked")
        self.assertEqual(migrated.task("KIAN-3")["phase"], "parked")
        self.assertEqual(migrated.setting("model"), "")
        self.assertEqual(migrated.setting("effort"), "")
        self.assertEqual(migrated.setting("thread"), "")
        self.assertEqual(migrated.setting("view"), "proj-keep")
        agy = Antigravity(migrated, None, home_dir=self.home)
        self.assertEqual(agy.current_model(), "gemini-4-neon-high")
        migrated.save_setting("model", "gpt-5.4")
        self.assertEqual(agy.current_model(), "gemini-4-neon-high")
        # Two parked tasks in the same repo are allowed now (repo_active_lock only guards active phases).
        with migrated.db:
            migrated.db.execute(
                """INSERT INTO tasks(issue,project,repo,title,plan,phase,updated)
                   VALUES ('KIAN-4','p','owner/a','D','P','parked',4)"""
            )

    async def test_opencode_error_reporting_and_dispatch_pause(self):
        self.queue_linear_todo(ISSUE)
        expired = "This API key has expired."
        throttled = "Too many requests."
        quota = "OpenCode Go quota exhausted."
        for payload, message, pauses in [
            ({"type": "provider.auth", "message": expired, "status": 401}, expired, True),
            ({"type": "provider.api", "message": throttled, "status": 429}, throttled, True),
            ({"type": "provider.api", "message": quota}, quota, True),
            ({"type": "provider.network"}, "provider.network", False),
            ("Worker disconnected.", "Worker disconnected.", False),
            (None, "OpenCode error", False),
        ]:
            with self.subTest(payload=payload):
                self.runner.save_setting("paused", "")
                event = json.dumps({"type": "error", "error": payload})
                args = [sys.executable, "-c", f"print({event!r})"]
                with (self.root / "worker.log").open("wb") as log:
                    with self.assertRaises(RuntimeError) as failure:
                        await self.runner.run_opencode(ISSUE, args, self.root, os.environ, log)
                self.assertEqual(str(failure.exception), f"{message} See worker.log.")
                self.assertEqual(self.runner.setting("paused"), f"OpenCode Go: {message}" if pauses else "")

    async def test_opencode_go_pvc_credentials_lifecycle_and_admission_guards(self):
        canary = "canary-opencode-secret-999"
        replacement = "canary-opencode-secret-next"
        auth = self.runner.opencode_auth_path()
        db_path = self.runner.opencode_db_path()
        auth.unlink()
        self.assertEqual(self.runner.opencode_go_status(), {"configured": False, "malformed": False})

        self.queue_linear_todo(ISSUE)
        self.assertEqual(await self.runner.dispatch_queued(), [])

        auth.parent.mkdir(parents=True, exist_ok=True)
        auth.write_text(json.dumps({"anthropic": {"type": "api", "key": "keep-other-provider"}}))
        await self.runner.set_opencode_go_key(f"  {canary}  ")
        self.assertEqual(db_path.stat().st_mode & 0o777, 0o600)
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            creds = {r[0]: json.loads(r[1])["key"] for r in con.execute(
                "SELECT integration_id, value FROM credential"
            ).fetchall()}
        finally:
            con.close()
        self.assertEqual(creds, {"anthropic": "keep-other-provider", "opencode-go": canary})

        app = self.app()
        cfg = await app.config_state()
        self.assertEqual(cfg["opencodeGo"], {"configured": True, "malformed": False, "busy": False})
        self.assertNotIn(canary, json.dumps(cfg))

        self.runner.save_setting("paused", "Existing pause reason")
        await app.update_config({"action": "set_opencode_key", "apiKey": replacement})
        self.assertEqual(self.runner.setting("paused"), "Existing pause reason")

        await app.update_config({"action": "clear_opencode_key"})
        with patch.dict(os.environ, {"OPENCODE_GO_API_KEY": "env-ignored-canary"}):
            restarted = Runner(self.root, self.linear)
            self.addCleanup(restarted.db.close)
            self.assertFalse(restarted.has_opencode_go_key())
            self.assertEqual(await restarted.dispatch_queued(), [])

        # Active worker blocks key mutation with BusyError.
        await app.update_config({"action": "set_opencode_key", "apiKey": canary})
        with self.runner.db:
            self.runner.db.execute("UPDATE tasks SET phase='working' WHERE issue=?", (ISSUE,))
        self.assertTrue(self.runner.opencode_go_busy())
        with self.assertRaises(BusyError):
            await app.update_config({"action": "clear_opencode_key"})

    async def test_pinned_opencode_reads_pvc_auth_and_ignores_env(self):
        real_path = os.pathsep.join(
            entry for entry in os.environ["PATH"].split(os.pathsep) if Path(entry) != self.root / "bin"
        )
        opencode_bin = shutil.which("opencode", path=real_path)
        if not opencode_bin:
            self.skipTest("OpenCode CLI is required for PVC store verification.")

        seen_auth = []

        class ProbeHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                seen_auth.append(self.headers.get("Authorization"))
                body = b'{"error":{"message":"probe-stop"}}'
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ProbeHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        auth = self.runner.opencode_auth_path()
        auth.unlink()
        auth.parent.mkdir(parents=True, exist_ok=True)
        auth.write_text(json.dumps({"anthropic": {"type": "api", "key": "preserve-unrelated"}}))
        auth.chmod(0o600)

        canary_1 = "canary-real-opencode-1"
        canary_2 = "canary-real-opencode-2"
        env = self.runner.opencode_auth_env()
        env["HOME"] = str(self.root / "home")
        env["PATH"] = real_path
        env["OPENCODE_GO_API_KEY"] = "env-fallback-must-not-be-used"
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps({"provider": {"opencode-go": {
            "options": {"baseURL": f"http://127.0.0.1:{server.server_port}/v1"},
        }}})

        with patch.dict(os.environ, {"PATH": real_path, "HOME": str(self.root / "home")}):
            await self.runner.set_opencode_go_key(canary_1)
            subprocess.run(
                [opencode_bin, "run", "--standalone", "--auto", "--format", "json",
                 "--model", "opencode-go/deepseek-v4.1-flash#max", "ping"],
                env=env, capture_output=True, text=True, check=False, timeout=20,
            )
            self.assertIn(f"Bearer {canary_1}", seen_auth)
            seen_auth.clear()

            await self.runner.set_opencode_go_key(canary_2)
            subprocess.run(
                [opencode_bin, "run", "--standalone", "--auto", "--format", "json",
                 "--model", "opencode-go/deepseek-v4.1-flash#max", "ping"],
                env=env, capture_output=True, text=True, check=False, timeout=20,
            )
            self.assertIn(f"Bearer {canary_2}", seen_auth)
            self.assertNotIn(f"Bearer {canary_1}", seen_auth)
            await self.runner.clear_opencode_go_key()
            self.assertFalse(self.runner.has_opencode_go_key())

    async def test_state_exposes_commit_or_static_asset_hash_version(self):
        sha = "a" * 40
        with patch.dict(os.environ, {"SYMPHONY_COMMIT": sha.upper()}):
            app = self.app()
        self.assertEqual((await app.state(0))["version"], sha)

        with TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SYMPHONY_COMMIT", None)
            web = Path(temp)
            for name in ("index.html", "app.js", "issue.js", "panes.js", "style.css", "favicon.ico"):
                (web / name).write_text(f"v1-{name}")
            with patch("symphony.__main__.WEB", web):
                app_v1 = self.app()
                (web / "app.js").write_text("v2-app.js")
                app_v2 = self.app()
        self.assertTrue(app_v1.version.startswith("web-"))
        self.assertNotEqual(app_v1.version, app_v2.version)

    async def test_live_activity_stream_and_visibility_slash_commands(self):
        app = self.app()
        app.repos = {REPO: [{"id": "project", "name": "Fixture"}]}
        fake_home = self.root / "agy-activity-home"
        token_path = fake_home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(json.dumps({"access_token": "tok-1", "email": "act@example.com"}))
        gate = self.root / "activity-gate"
        fake_agy = self.root / "fake-agy-activity"
        fake_agy.write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys, time\n"
            "from pathlib import Path\n"
            "def emit(obj):\n"
            "    print(json.dumps(obj), flush=True)\n"
            "emit({'event': 'init', 'conversation_id': 'conv-act'})\n"
            "emit({'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'ACTIVE', 'step_type': 'agent_response', 'thinking_delta': 'Checking repo state...'}})\n"
            "emit({'event': 'step_update', 'step_update': {'step_index': 2, 'state': 'ACTIVE', 'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'name': 'run_command', 'parameters': {'CommandLine': 'git status'}}}})\n"
            "emit({'event': 'step_update', 'step_update': {'step_index': 3, 'state': 'ACTIVE', 'step_type': 'api_retry', 'api_retry': {'attempt': 1, 'max_attempts': 3, 'reason': 'transient 503'}}})\n"
            "print('Warning: slow upstream response', file=sys.stderr, flush=True)\n"
            f"gate = Path({str(gate)!r})\n"
            "deadline = time.monotonic() + 10\n"
            "while not gate.exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.02)\n"
            "emit({'event': 'step_update', 'step_update': {'step_index': 2, 'state': 'DONE', 'step_type': 'tool', 'tool_name': 'run_command', 'duration_seconds': 0.25, 'tool_info': {'name': 'run_command', 'parameters': {'CommandLine': 'git status'}, 'output': 'clean'}}})\n"
            "emit({'event': 'step_update', 'step_update': {'step_index': 4, 'state': 'DONE', 'step_type': 'agent_response', 'text_delta': 'All **clean**.'}})\n"
            "emit({'event': 'result', 'result': {'conversation_id': 'conv-act', 'status': 'SUCCESS', 'response': 'All **clean**.'}})\n"
        )
        fake_agy.chmod(0o755)
        app.coordinator = Antigravity(
            self.runner, app.tool, alert_repo=app.resolve_repo, home_dir=fake_home, agy_bin=str(fake_agy),
        )
        await app.coordinator.connect()

        # Defaults: thinking hidden, tools visible.
        initial = await app.state(0, project="project")
        self.assertFalse(initial["showThinking"])
        self.assertTrue(initial["showTools"])

        turn = asyncio.create_task(app.coordinator.respond(REPO, "check repo", self.repo))
        try:
            deadline = time.monotonic() + 5
            live = None
            while time.monotonic() < deadline:
                state = await app.state(0, project="project")
                kinds = [item["kind"] for item in state["streamActivity"]]
                if "thinking" in kinds and "tool" in kinds and kinds.count("notice") >= 2:
                    live = state
                    break
                await asyncio.sleep(0.03)
            self.assertIsNotNone(live, "Expected live thinking, tool, and notice activity during turn")
            self.assertEqual([item["kind"] for item in live["streamActivity"][:3]], ["thinking", "tool", "notice"])
            tool_item = live["streamActivity"][1]
            self.assertEqual(tool_item["name"], "run_command")
            self.assertEqual(tool_item["state"], "active")
            self.assertIn("git status", tool_item["input"])

            # Mid-turn visibility commands execute immediately without queueing behind the active turn.
            t1 = await app.submit({"text": "/thinking", "project": "project"})
            self.assertTrue(t1["showThinking"])
            self.assertIn("on", t1["reply"]["text"].lower())
            t2 = await app.submit({"text": "/show-thinking", "project": "project"})
            self.assertFalse(t2["showThinking"])
            self.assertIn("off", t2["reply"]["text"].lower())
            t3 = await app.submit({"text": "/show-tools", "project": "project"})
            self.assertFalse(t3["showTools"])
            self.assertIn("off", t3["reply"]["text"].lower())
            t4 = await app.submit({"text": "/show-tools on", "project": "project"})
            self.assertTrue(t4["showTools"])
            self.assertEqual(len(app.queue_for(REPO)), 0)

            gate.write_text("go")
            self.assertEqual(await turn, "completed")
        finally:
            gate.write_text("go")
            if not turn.done():
                await self._cancel_task(turn)

        done_state = await app.state(0, project="project")
        self.assertEqual(done_state["streamActivity"], [])
        assistant_msgs = [m for m in done_state["messages"] if m["role"] == "assistant"]
        self.assertEqual(len(assistant_msgs), 1)
        self.assertEqual(assistant_msgs[0]["text"], "All **clean**.")
        saved_activity = assistant_msgs[0]["meta"]["activity"]
        self.assertEqual([item["kind"] for item in saved_activity[:3]], ["thinking", "tool", "notice"])
        self.assertEqual(saved_activity[1]["state"], "done")
        self.assertEqual(saved_activity[1]["output"], "clean")
        self.assertEqual(saved_activity[1]["duration"], 0.25)

    async def test_pause_resume_holds_turns_and_workers_and_survives_restart(self):
        app = self.app()
        app.repos = {REPO: [{"id": "project", "name": "Fixture"}]}
        self.queue_task(REPO, "Queued work")
        with patch.object(self.runner, "has_opencode_go_key", return_value=True):
            # Mark an active turn first so Pause enters draining state, then paused once idle.
            app.coordinator.turns[REPO] = "turn-active"
            cfg = await app.update_config({"action": "pause_symphony"})
            self.assertEqual(cfg["control"]["state"], "draining")
            self.assertEqual(cfg["control"]["manualPause"], "paused")
            self.assertEqual(len(cfg["control"]["activeWork"]["coordinators"]), 1)

            app.coordinator.turns.clear()
            cfg_idle = await app.config_state()
            self.assertEqual(cfg_idle["control"]["state"], "paused")

            # New coordinator turn is held (queued deferred) and worker dispatch is held.
            submitted = await app.submit({"text": "hello while paused", "project": "project"})
            self.assertIn("queued", submitted)
            self.assertEqual(await self.runner.dispatch_queued(), [])

            # /continue clears provider pause only, not manual pause.
            await app.handle(REPO, "/continue", "/continue")
            self.assertEqual(self.runner.manual_pause(), "paused")
            self.assertEqual(await self.runner.dispatch_queued(), [])

            # Simulate Symphony restart against the same SQLite DB.
            restarted_runner = Runner(self.root, self.linear)
            self.addCleanup(restarted_runner.db.close)
            with patch.dict(os.environ, {"LINEAR_API_KEY": "fixture"}), \
                 patch("symphony.__main__.Runner", return_value=restarted_runner):
                restarted = Symphony(self.root)
            self.assertEqual(restarted_runner.manual_pause(), "paused")
            self.assertEqual((await restarted.config_state())["control"]["state"], "paused")
            with patch.object(restarted_runner, "has_opencode_go_key", return_value=True):
                self.assertEqual(await restarted_runner.dispatch_queued(), [])

            # Resume explicitly releases manual pause and wakes dispatch.
            restarted_runner.wake.clear()
            resumed = await restarted.update_config({"action": "resume_symphony"})
            self.assertEqual(resumed["control"]["state"], "running")
            self.assertEqual(resumed["control"]["manualPause"], "")
            self.assertTrue(restarted_runner.wake.is_set())

    async def test_hard_stop_cancels_active_work_and_preserves_recovery_artifacts(self):
        app = self.app()
        app.repos = {REPO: [{"id": "project", "name": "Fixture"}]}
        fake_home = self.root / "agy-hard-stop-home"
        token_path = fake_home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(json.dumps({"access_token": "tok-1", "email": "stop@example.com"}))
        fake_agy = self.root / "fake-agy-sleep"
        fake_agy.write_text(
            "#!/usr/bin/env python3\n"
            "import json, time\n"
            "print(json.dumps({'event': 'init', 'conversation_id': 'conv-stop'}), flush=True)\n"
            "time.sleep(30)\n"
        )
        fake_agy.chmod(0o755)
        app.coordinator = Antigravity(
            self.runner, app.tool, alert_repo=app.resolve_repo, home_dir=fake_home, agy_bin=str(fake_agy),
        )
        await app.coordinator.connect()

        # Prepare active worker task with real worktree, log file, and live subprocess.
        work_issue = "KIAN-701"
        ci_issue = "KIAN-702"
        queued_issue = "KIAN-703"
        with self.runner.db:
            for task_id, repo_name, phase, tier in (
                (work_issue, REPO, "working", "flash"),
                (ci_issue, "owner/other", "ci", "flash"),
                (queued_issue, REPO, "queued", ""),
            ):
                self.runner.db.execute(
                    """INSERT INTO tasks(issue,project,repo,title,plan,phase,tier,updated)
                       VALUES (?,'project',?,?,'Plan',?,?,1)""",
                    (task_id, repo_name, f"Task {task_id}", phase, tier),
                )
        worktree = self.runner.worktree(work_issue)
        worktree.mkdir(parents=True, exist_ok=True)
        (worktree / "wip.txt").write_text("keep me")
        artifacts = self.runner.artifacts(work_issue)
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "worker.log").write_text("important worker log\n")

        worker_proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "import time; time.sleep(30)",
            start_new_session=True,
        )
        self.runner.active_procs[work_issue] = worker_proc

        async def _fake_worker():
            await asyncio.sleep(30)

        async def _fake_ci():
            await asyncio.sleep(30)

        self.runner.issue_job(work_issue, _fake_worker())
        self.runner.issue_job(ci_issue, _fake_ci())

        # Start an active coordinator turn via _drain_repo and queue a second follow-up message.
        app.queue_for(REPO).append({
            "id": None, "repo": REPO, "text": "run forever", "message": "run forever", "images": (), "deferred": False,
        })
        app.queue_for(REPO).append({
            "id": 99, "repo": REPO, "text": "queued follow-up", "message": "queued follow-up", "images": (), "deferred": True,
        })
        coord_task = asyncio.create_task(app._drain_repo(REPO))
        app.repo_workers[REPO] = coord_task

        try:
            deadline = time.monotonic() + 5
            while REPO not in app.coordinator.active_procs and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            self.assertIn(REPO, app.coordinator.active_procs)
            coord_proc = app.coordinator.active_procs[REPO]

            before = await app.config_state()
            self.assertEqual(len(before["control"]["activeWork"]["coordinators"]), 1)
            self.assertEqual({w["issue"] for w in before["control"]["activeWork"]["workers"]}, {work_issue, ci_issue})
            self.assertEqual(before["control"]["activeWork"]["queuedTasks"], 1)
            self.assertEqual(before["control"]["activeWork"]["queuedMessages"], 1)

            after = await app.update_config({"action": "hard_stop_symphony"})
            control = after["control"]
            self.assertEqual(control["state"], "hard_stopped")
            self.assertEqual(control["manualPause"], "hard_stopped")
            self.assertIsNotNone(coord_proc.returncode)
            self.assertIsNotNone(worker_proc.returncode)

            # Interrupted active tasks are parked; queued task, worktree, log, and queued chat message remain intact.
            self.assertEqual(self.runner.task(work_issue)["phase"], "parked")
            self.assertEqual(self.runner.task(ci_issue)["phase"], "parked")
            self.assertEqual(self.runner.task(queued_issue)["phase"], "queued")
            self.assertEqual((worktree / "wip.txt").read_text(), "keep me")
            self.assertEqual((artifacts / "worker.log").read_text(), "important worker log\n")
            self.assertEqual(len(app.queue_for(REPO)), 1)
            self.assertEqual(app.queue_for(REPO)[0]["text"], "queued follow-up")

            outcome = control["lastStopOutcome"]
            self.assertEqual([c["repo"] for c in outcome["interruptedCoordinators"]], [REPO])
            self.assertEqual({w["issue"] for w in outcome["interruptedWorkers"]}, {work_issue, ci_issue})
            self.assertEqual(outcome["failed"], [])
        finally:
            await stop_process(worker_proc)
            if not coord_task.done():
                await self._cancel_task(coord_task)

    @staticmethod
    async def _cancel_task(task):
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


class ChatHttpTests(unittest.TestCase):
    def test_kubectl_approval_http_enforces_origin_body_limit_and_conflict(self):
        app = SimpleNamespace(approve_kubectl=AsyncMock(side_effect=BusyError("Decision already resolved.")))

        def post(raw, same_origin=True):
            handler = self.get_handler("/api/kubectl-approval")
            handler.server.app = app
            handler.headers["Content-Length"] = str(len(raw))
            handler.headers["Content-Type"] = "application/json"
            handler.headers["Host"] = "symphony.tail"
            handler.headers["Origin"] = "https://symphony.tail" if same_origin else "https://evil.example"
            handler.headers["X-Symphony"] = "1"
            handler.rfile = BytesIO(raw)
            with patch.object(Handler, "run_async", side_effect=asyncio.run):
                handler.do_POST()
            return handler.send_response.call_args.args[0]

        good = json.dumps({"id": "a" * 32, "decision": "approve"}).encode()
        self.assertEqual(post(good, same_origin=False), 403)
        self.assertEqual(post(b"x" * 1025), 400)
        self.assertEqual(post(b'{"id":'), 400)
        app.approve_kubectl.assert_not_called()
        self.assertEqual(post(good), 409)

    def test_repo_env_http_validates_origin_body_and_scope_parameter(self):
        app = SimpleNamespace(repo_env=AsyncMock(return_value={"entries": []}))

        def post(raw, origin="https://symphony.tail"):
            handler = self.get_handler("/api/repo-env")
            handler.server.app = app
            handler.headers["Content-Length"] = str(len(raw))
            handler.headers["Content-Type"] = "application/json"
            handler.headers["Host"] = "symphony.tail"
            handler.headers["Origin"] = origin
            handler.headers["X-Symphony"] = "1"
            handler.rfile = BytesIO(raw)
            with patch.object(Handler, "run_async", side_effect=asyncio.run):
                handler.do_POST()
            return handler.send_response.call_args.args[0]

        good = b'{"repo":"owner/repo","entries":[]}'
        self.assertEqual(post(good, origin="https://evil.example"), 403)
        self.assertEqual(post(b"{" + b"x" * (128 * 1024)), 400)
        self.assertEqual(post(b'{"repo":"owner/repo","entries":null}'), 400)
        app.repo_env.assert_not_called()
        self.assertEqual(post(good), 200)
        app.repo_env.assert_awaited_once_with("owner/repo", [])
        handler = self.get_handler("/api/repo-env?repo=a/b&repo=c/d")
        handler.server.app = app
        handler.do_GET()
        handler.send_response.assert_called_once_with(400)

    def test_walkthrough_http_serves_bounded_ranges(self):
        media = WEBM_HEADER + b"123456789"
        checks = [(None, 200, media, None), ("bytes=2-5", 206, media[2:6], "bytes 2-5/13"),
                  ("bytes=-2", 206, b"89", "bytes 11-12/13"), ("bytes=12-", 206, b"9", "bytes 12-12/13"),
                  ("bytes=13-", 416, b"", "bytes */13"), ("bytes=0-1,4-5", 416, b"", "bytes */13")]
        for header, status, body, content_range in checks:
            with self.subTest(header=header):
                handler = self.get_handler("/api/preview-video?id=KIAN-101&revision=fixture")
                handler.connection = Mock()
                handler.server.app.preview_video = AsyncMock(return_value=(BytesIO(media), len(media)))
                if header:
                    handler.headers["Range"] = header
                with patch.object(Handler, "run_async", side_effect=lambda task, timeout: asyncio.run(task)):
                    handler.do_GET()
                handler.send_response.assert_called_once_with(status)
                handler.server.app.preview_video.assert_awaited_once_with("KIAN-101", "fixture")
                headers = dict(call.args for call in handler.send_header.call_args_list)
                self.assertEqual(headers.get("Content-Range"), content_range)
                self.assertEqual(headers["Accept-Ranges"], "bytes")
                self.assertEqual(headers["Content-Length"], str(len(body)))
                if body:
                    self.assertEqual(headers["Content-Type"], "video/webm")
                    self.assertEqual(headers["Content-Security-Policy"], "sandbox; default-src 'none'")
                self.assertEqual(handler.wfile.getvalue(), body)

    def test_walkthrough_refuses_traversal_links_invalid_and_oversized_files_and_prunes_oldest(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "other"
            target.mkdir()
            (target / VIDEO_NAME).write_bytes(WEBM_HEADER + b"outside")
            runs = root / "runs"
            runs.mkdir()
            (runs / "KIAN-1").symlink_to(target, target_is_directory=True)
            issue = runs / "KIAN-2"
            issue.mkdir()
            path = issue / VIDEO_NAME
            path.symlink_to(target / VIDEO_NAME)
            with self.assertRaises(ValueError):
                open_video(root, "../other")
            for candidate in ("KIAN-1", "KIAN-2"):
                with self.assertRaises(OSError):
                    open_video(root, candidate)
            path.unlink()
            path.write_bytes(b"not WebM")
            with self.assertRaises(ValueError):
                open_video(root, "KIAN-2")
            with path.open("wb") as file:
                file.write(WEBM_HEADER)
                file.truncate(VIDEO_LIMIT + 1)
            with self.assertRaises(ValueError):
                open_video(root, "KIAN-2")
            os.utime(path, (1, 1))
            (issue / PENDING_VIDEO).write_bytes(b"incomplete")
            for number in range(3, 3 + VIDEO_KEEP):
                video = runs / f"KIAN-{number}" / VIDEO_NAME
                video.parent.mkdir()
                video.write_bytes(WEBM_HEADER + b"recent")
            prune_videos(root, startup=True)
            self.assertFalse(path.exists())
            self.assertFalse((issue / PENDING_VIDEO).exists())
            self.assertTrue((target / VIDEO_NAME).exists())
            self.assertEqual(sum(video.is_file() and not video.parent.is_symlink()
                                 for video in runs.glob(f"*/{VIDEO_NAME}")), VIDEO_KEEP)

    def test_chat_http_policy_allows_blob_previews_without_weakening_sources(self):
        handler = object.__new__(Handler)
        handler.wfile = BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.respond(b"ok", "text/plain")
        headers = dict(call.args for call in handler.send_header.call_args_list)
        policy = headers["Content-Security-Policy"]
        self.assertIn("img-src 'self' https: data: blob:", policy)
        for rule in ("default-src 'none'", "script-src 'self'", "style-src 'self'",
                     "connect-src 'self'", "base-uri 'none'", "frame-ancestors 'none'"):
            self.assertIn(rule, policy)
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")

    def test_chat_http_returns_the_accepted_message(self):
        headers = Message()
        payload = {"message": {"id": 7, "role": "user", "text": "Saved text", "images": []}}
        raw = json.dumps({"text": "Saved text", "project": ""}).encode()
        headers["Content-Length"] = str(len(raw))
        headers["X-Symphony"] = "1"
        headers["Content-Type"] = "application/json"
        headers["Sec-Fetch-Site"] = "same-origin"
        handler = object.__new__(Handler)
        handler.path = "/api/chat"
        handler.headers = headers
        handler.rfile = BytesIO(raw)
        handler.server = SimpleNamespace(app=SimpleNamespace(submit=Mock()))
        handler.wfile = BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        with patch.object(Handler, "run_async", return_value=payload):
            handler.do_POST()
        handler.send_response.assert_called_once_with(202)
        self.assertEqual(json.loads(handler.wfile.getvalue()), payload)

    @staticmethod
    def get_handler(path):
        handler = object.__new__(Handler)
        handler.path = path
        handler.headers = Message()
        handler.server = SimpleNamespace(app=SimpleNamespace())
        handler.wfile = BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        return handler

    def test_agents_http_serves_only_the_fixed_canonical_file(self):
        content = "# Global\n\n<script>alert('literal')</script>\n- *not emphasis*\n"
        handler = self.get_handler("/api/agents?path=/etc/passwd")
        with patch("symphony.__main__.shared_agents", return_value=content) as load:
            handler.do_GET()
        load.assert_called_once_with()
        handler.send_response.assert_called_once_with(200)
        payload = json.loads(handler.wfile.getvalue())
        self.assertEqual(payload["content"], content)
        self.assertIn("&lt;script&gt;", payload["html"])
        self.assertNotIn("<script>", payload["html"])

        handler = self.get_handler("/api/agents/../../etc/passwd")
        with patch("symphony.__main__.shared_agents") as load:
            handler.do_GET()
        load.assert_not_called()
        handler.send_response.assert_called_once_with(404)

    def test_agents_http_reports_empty_missing_and_oversized_files(self):
        handler = self.get_handler("/api/agents")
        with patch("symphony.__main__.shared_agents", return_value=""):
            handler.do_GET()
        self.assertEqual(json.loads(handler.wfile.getvalue()), {"content": "", "html": ""})

        handler = self.get_handler("/api/agents")
        with patch("symphony.__main__.shared_agents",
                   side_effect=RuntimeError("Global AGENTS.md is missing at /app/agents/AGENTS.md.")):
            handler.do_GET()
        handler.send_response.assert_called_once_with(503)

        with TemporaryDirectory() as temp:
            path = Path(temp) / "AGENTS.md"
            path.write_text("x" * (AGENTS_BYTES + 1))
            handler = self.get_handler("/api/agents")
            with patch("symphony.runner.SHARED_AGENTS", path):
                handler.do_GET()
        handler.send_response.assert_called_once_with(503)

    def test_chat_http_rejects_bodies_above_the_bound_before_reading(self):
        headers = Message()
        headers["Content-Length"] = str(BODY_LIMIT + 1)
        headers["X-Symphony"] = "1"
        headers["Content-Type"] = "application/json"
        headers["Sec-Fetch-Site"] = "same-origin"
        handler = object.__new__(Handler)
        handler.path = "/api/chat"
        handler.headers = headers
        handler.server = SimpleNamespace(app=SimpleNamespace(submit=Mock()))
        handler.wfile = BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.do_POST()
        handler.server.app.submit.assert_not_called()
        handler.send_response.assert_called_once_with(400)

    def test_config_http_enforces_origin_size_actions_busy_and_redaction(self):
        canary = "canary-secret-never-echo"
        handler = self.get_handler("/api/config")
        handler.server = SimpleNamespace(app=SimpleNamespace(
            config_state=AsyncMock(return_value={
                "opencodeGo": {"configured": True, "malformed": False, "busy": False},
                "antigravity": {"signedIn": False, "account": {}, "login": None, "busy": False},
            }),
        ))
        with patch.object(Handler, "run_async", side_effect=asyncio.run):
            handler.do_GET()
        handler.send_response.assert_called_once_with(200)
        self.assertNotIn("canary", handler.wfile.getvalue().decode())

        def post(raw, *, origin=None, host="symphony.tail:443", sym="1", app=None):
            h = self.get_handler("/api/config")
            h.headers["Content-Length"] = str(len(raw))
            h.headers["Content-Type"] = "application/json"
            h.headers["Sec-Fetch-Site"] = "same-origin"
            h.headers["Host"] = host
            if sym is not None:
                h.headers["X-Symphony"] = sym
            if origin is not None:
                h.headers["Origin"] = origin
            h.rfile = BytesIO(raw)
            h.server = SimpleNamespace(app=app or SimpleNamespace(approve_plan=Mock()))
            h.do_POST()
            return h.send_response.call_args.args[0], h.wfile.getvalue().decode()

        raw_ok = json.dumps({"action": "set_opencode_key", "apiKey": canary}).encode()
        self.assertEqual(post(raw_ok, sym=None)[0], 403)
        self.assertEqual(post(raw_ok, origin="https://evil.example")[0], 403)
        bad_json = b'{"action":"set_opencode_key","apiKey":"' + canary.encode()
        status, body = post(bad_json)
        self.assertEqual(status, 400)
        self.assertNotIn(canary, body)
        self.assertEqual(post(b"x" * (CONFIG_BODY_LIMIT + 1))[0], 400)

        busy_app = SimpleNamespace(update_config=AsyncMock(side_effect=BusyError("Worker running.")))
        with patch.object(Handler, "run_async", side_effect=BusyError("Worker running.")):
            status, body = post(raw_ok, origin="https://symphony.tail:443", app=busy_app)
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body), {"error": "Worker running."})

    def test_approve_http_enforces_csrf_and_handles_conflicts(self):
        def post(raw, *, origin=None, host="symphony.tail:443", sym="1", app=None):
            h = self.get_handler("/api/approve")
            h.headers["Content-Length"] = str(len(raw))
            h.headers["Content-Type"] = "application/json"
            h.headers["Sec-Fetch-Site"] = "same-origin"
            h.headers["Host"] = host
            if sym is not None:
                h.headers["X-Symphony"] = sym
            if origin is not None:
                h.headers["Origin"] = origin
            h.rfile = BytesIO(raw)
            h.server = SimpleNamespace(app=app or SimpleNamespace(approve_plan=Mock()))
            h.do_POST()
            return h.send_response.call_args.args[0], json.loads(h.wfile.getvalue())

        raw = json.dumps({"issue": ISSUE, "planHash": "a" * 64}).encode()
        self.assertEqual(post(raw, sym=None)[0], 403)
        self.assertEqual(post(raw, origin="https://evil.example")[0], 403)
        with patch.object(Handler, "run_async", return_value={"approved": ISSUE, "repo": REPO}):
            status, body = post(raw, origin="https://symphony.tail:443")
        self.assertEqual((status, body), (200, {"approved": ISSUE, "repo": REPO}))
        with patch.object(Handler, "run_async", side_effect=BusyError("Already closed.")):
            status, body = post(raw)
        self.assertEqual((status, body), (409, {"error": "Already closed."}))

    def test_mermaid_asset_route_serves_when_present_and_404_otherwise(self):
        with TemporaryDirectory() as temp:
            web = Path(temp)
            handler = self.get_handler("/mermaid.min.js")
            with patch("symphony.__main__.WEB", web):
                handler.do_GET()
            handler.send_response.assert_called_once_with(404)
            (web / "mermaid.min.js").write_text("globalThis.mermaid = {};")
            handler2 = self.get_handler("/mermaid.min.js")
            with patch("symphony.__main__.WEB", web):
                handler2.do_GET()
            handler2.send_response.assert_called_once_with(200)

    def test_static_ui_assets_never_cache(self):
        for route in ("/", "/app.js", "/issue.js", "/panes.js", "/style.css"):
            with self.subTest(route=route):
                handler = self.get_handler(route)
                handler.do_GET()
                handler.send_response.assert_called_once_with(200)
                headers = dict(call.args for call in handler.send_header.call_args_list)
                self.assertEqual(headers["Cache-Control"], "no-store")


class ServeStartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_services_start_without_a_webhook_secret(self):
        servers = []

        class FakeServer:
            def __init__(self, address, handler):
                self.address = address
                self.handler = handler
                self.app = None
                servers.append(self)
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def serve_forever(self): pass
            def shutdown(self): pass

        class ImmediateEvent:
            def set(self): pass
            async def wait(self): return None

        class FakeApp:
            webhook_secret = ""
            def __init__(self):
                self.runner = SimpleNamespace(jobs=set(), db=SimpleNamespace(close=Mock()), job=lambda c: c.close())
                self.coordinator = SimpleNamespace(close=AsyncMock())
            async def pump(self): return None
            async def start(self): return None

        app = FakeApp()
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = {key: value for key, value in os.environ.items() if key != "LINEAR_WEBHOOK_SECRET"}
        env.update({"SYMPHONY_DATA": temp.name, "HOME": str(Path(temp.name) / "home"), "LINEAR_API_KEY": "fixture"})
        with patch.dict(os.environ, env, clear=True), \
             patch("symphony.__main__.ThreadingHTTPServer", FakeServer), \
             patch("symphony.__main__.Symphony", return_value=app), \
             patch("symphony.__main__.asyncio.Event", return_value=ImmediateEvent()):
            await serve()
        self.assertEqual([server.address for server in servers], [
            ("127.0.0.1", 8080), ("0.0.0.0", 8081), ("0.0.0.0", 8082),
        ])
        self.assertIs(servers[2].handler, WebhookHandler)

    async def test_serve_leaves_pvc_opencode_auth_untouched_when_env_canary_set(self):
        class FakeServer:
            def __init__(self, *_): self.app = None
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def serve_forever(self): pass
            def shutdown(self): pass

        class ImmediateEvent:
            def set(self): pass
            async def wait(self): return None

        fake_app = SimpleNamespace(
            runner=SimpleNamespace(jobs=set(), db=SimpleNamespace(close=Mock()), job=lambda c: c.close()),
            coordinator=SimpleNamespace(close=AsyncMock()),
            pump=AsyncMock(), start=AsyncMock(),
        )
        for existing in (None, '{"anthropic":{"type":"api","key":"keep"},"opencode-go":{"type":"api","key":"pvc-key"}}'):
            temp = TemporaryDirectory()
            self.addCleanup(temp.cleanup)
            auth = Path(temp.name) / "worker-data/opencode/auth.json"
            if existing is not None:
                auth.parent.mkdir(parents=True, exist_ok=True)
                auth.write_text(existing)
            env = {
                "SYMPHONY_DATA": temp.name,
                "HOME": str(Path(temp.name) / "home"),
                "LINEAR_API_KEY": "fixture",
                "OPENCODE_GO_API_KEY": "env-canary-must-never-seed-or-overwrite",
            }
            with patch.dict(os.environ, env, clear=True), \
                 patch("symphony.__main__.ThreadingHTTPServer", FakeServer), \
                 patch("symphony.__main__.Symphony", return_value=fake_app), \
                 patch("symphony.__main__.asyncio.Event", return_value=ImmediateEvent()):
                await serve()
            if existing is None:
                self.assertFalse(auth.exists())
            else:
                self.assertEqual(auth.read_text(), existing)


class WebhookTests(unittest.TestCase):
    secret = "fixture-webhook-secret"
    token = "a_valid_opaque_webhook_path_token_0123456789"
    route = f"/webhooks/linear/{token}"

    def make_app(self, *, secret=None, token=None):
        from collections import deque
        from threading import Lock
        return SimpleNamespace(
            webhook_secret=self.secret if secret is None else secret,
            webhook_path_token=self.token if token is None else token,
            webhook_lock=Lock(),
            webhook_hits=deque(),
            webhook_seen={},
            request_issue_refresh=Mock(),
        )

    def payload(self, **changes):
        payload = {
            "action": "update", "type": "Issue",
            "data": {"id": "2174add1-f7c8-44e3-bbf3-2d60b5ea8bc9", "identifier": ISSUE},
            "webhookTimestamp": int(time.time() * 1000),
        }
        payload.update(changes)
        return payload

    def signature(self, raw):
        return hmac.new(self.secret.encode(), raw, hashlib.sha256).hexdigest()

    def send(self, raw, *, signature="missing", length=None, reader=None,
             path=None, method="POST", app=None, content_type="application/json",
             headers=None):
        app = app or self.make_app()
        handler = object.__new__(WebhookHandler)
        handler.path = self.route if path is None else path
        handler.headers = Message()
        if content_type is not None:
            handler.headers["Content-Type"] = content_type
        for name, value in (headers or {}).items():
            handler.headers[name] = value
        handler.headers["Content-Length"] = str(len(raw) if length is None else length)
        if signature != "missing":
            handler.headers["Linear-Signature"] = signature
        handler.rfile = reader or BytesIO(raw)
        handler.wfile = BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        loop = SimpleNamespace(call_soon_threadsafe=Mock(side_effect=lambda cb, *a: cb(*a)))
        handler.server = SimpleNamespace(app=app, loop=loop)
        if method == "POST":
            handler.do_POST()
        else:
            handler.do_GET()
        return handler, handler.send_response.call_args.args[0], app

    def test_valid_issue_and_project_webhooks_signal_refresh_and_dedupe_replays(self):
        for kind, projects in (("Issue", False), ("Project", True)):
            with self.subTest(kind=kind):
                app = self.make_app()
                raw = json.dumps(self.payload(type=kind)).encode()
                sig = self.signature(raw)
                _, status, app = self.send(raw, signature=sig, app=app, headers={"Linear-Delivery": f"del-{kind}"})
                self.assertEqual(status, 200)
                app.request_issue_refresh.assert_called_once_with(projects)
                _, dup_status, app = self.send(raw, signature=sig, app=app, headers={"Linear-Delivery": f"del-{kind}"})
                self.assertEqual(dup_status, 200)
                app.request_issue_refresh.assert_called_once_with(projects)

    def test_rejected_webhooks_never_signal_refresh(self):
        now = int(time.time() * 1000)
        valid = json.dumps(self.payload()).encode()
        cases = [
            ("missing signature", valid, "missing", {}, 401),
            ("invalid signature", valid, "0" * 64, {}, 401),
            ("short signature", valid, "00", {}, 401),
            ("stale timestamp", json.dumps(self.payload(webhookTimestamp=now - 61_000)).encode(), None, {}, 400),
            ("future timestamp", json.dumps(self.payload(webhookTimestamp=now + 61_000)).encode(), None, {}, 400),
            ("malformed json", b"{", None, {}, 400),
            ("nan constant", b'{"type":"Issue","action":"update","data":{"id":"x"},"webhookTimestamp":NaN}', None, {}, 400),
            ("unsupported type", json.dumps(self.payload(type="Comment")).encode(), None, {}, 400),
            ("oversized body", b"{}", "missing", {"length": WEBHOOK_BODY_LIMIT + 1}, 413),
            ("wrong content type", valid, None, {"content_type": "text/plain"}, 415),
            ("transfer encoding", valid, None, {"headers": {"Transfer-Encoding": "chunked"}}, 400),
        ]
        for name, raw, signature, options, expected in cases:
            with self.subTest(name=name):
                sig = self.signature(raw) if signature is None else signature
                _, status, app = self.send(raw, signature=sig, **options)
                self.assertEqual(status, expected)
                app.request_issue_refresh.assert_not_called()

    def test_wrong_route_method_rate_limit_and_missing_config_are_rejected(self):
        raw = json.dumps(self.payload()).encode()
        for method, path, status in (
            ("POST", "/webhooks/linear", 404),
            ("POST", "/webhooks/linear/wrong", 404),
            ("POST", "/other", 404),
            ("GET", "/webhooks/linear", 404),
            ("GET", self.route, 405),
        ):
            with self.subTest(method=method, path=path):
                _, observed, app = self.send(raw, signature=self.signature(raw), path=path, method=method)
                self.assertEqual(observed, status)
                app.request_issue_refresh.assert_not_called()
        for secret, token in (("", self.token), (self.secret, ""), (self.secret, "too-short")):
            app = self.make_app(secret=secret, token=token)
            _, status, app = self.send(raw, signature=self.signature(raw), app=app)
            self.assertEqual(status, 404)
        app = self.make_app()
        app.webhook_hits.extend([time.monotonic()] * 60)
        _, limited_status, app = self.send(raw, signature=self.signature(raw), app=app)
        self.assertEqual(limited_status, 429)
        app.request_issue_refresh.assert_not_called()


class PaneTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is required for JavaScript checks.")
    def test_backlog_and_status_panes_partition_and_order_issues(self):
        rows = [
            {"identifier": "KIAN-11", "state": {"name": "Unsure"}, "priority": 3},
            {"identifier": "KIAN-1", "state": {"name": "Unsure"}, "priority": 1},
            {"identifier": "KIAN-10", "state": {"name": "Backlog"}, "priority": 4},
            {"identifier": "KIAN-2", "state": {"name": "Backlog"}, "priority": 1},
            {"identifier": "KIAN-3", "state": {"name": "Todo"}, "priority": 3},
            {"identifier": "KIAN-4", "state": {"name": "Todo"}, "priority": 2},
            {"identifier": "KIAN-5", "state": {"name": "In Progress"}, "priority": 2},
            {"identifier": "KIAN-6", "state": {"name": "Done"}, "priority": 0, "completedAt": "2026-11-20T12:00:00Z"},
            {"identifier": "KIAN-7", "state": {"name": "Done"}, "priority": 1, "completedAt": "2026-11-20T13:00:00Z"},
            {"identifier": "KIAN-8", "state": {"name": "Canceled"}, "priority": 1, "canceledAt": "2026-11-20T14:00:00Z"},
            {"identifier": "KIAN-9", "state": {"name": "Canceled"}, "priority": 2, "updatedAt": "2026-11-20T15:00:00Z"},
            {"identifier": "KIAN-12", "state": {"name": "Duplicate"}, "priority": 1, "canceledAt": "2026-11-20T16:00:00Z"},
        ]
        script = """const fs = require("fs");
const vm = require("vm");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
const rows = JSON.parse(fs.readFileSync(0, "utf8"));
const projects = [{id: "alpha"}, {id: "beta"}];
const partition = vm.runInContext("partitionIssues", context);
const select = vm.runInContext("selectableProject", context);
const delay = vm.runInContext("pollDelay", context);
process.stdout.write(JSON.stringify({
  panes: partition(rows), empty: select(projects, ""), invalid: select(projects, "missing"),
  valid: select(projects, "beta"), none: select([], ""),
  delays: [
    delay({messages: [], busy: false}, false),
    delay({messages: [], busy: false}, true),
    delay({messages: [], busy: true}, false),
    delay({messages: [], busy: false, canInterrupt: true}, false),
    delay({messages: [], busy: false, stream: "live"}, false),
    delay({messages: [], busy: true}, true),
    delay({messages: [], busy: false, canInterrupt: true}, true),
    delay({messages: [], busy: false, stream: "live"}, true),
    delay({messages: new Array(200), busy: false}, false),
    delay({messages: new Array(200), busy: true}, true),
  ],
}));
"""
        panes = Path(__file__).resolve().parents[1] / "symphony/web/panes.js"
        run = subprocess.run(["node", "-e", script, str(panes)], input=json.dumps(rows),
                             text=True, capture_output=True, check=True, timeout=15)
        result = json.loads(run.stdout)
        self.assertEqual([group["name"] for group in result["panes"]["backlogGroups"]], ["Unsure", "Backlog"])
        self.assertEqual([group["name"] for group in result["panes"]["groups"]],
                         ["Todo", "In Progress", "Done", "Canceled", "Duplicate"])
        self.assertEqual(result["empty"], "")
        self.assertEqual(result["invalid"], "")
        self.assertEqual(result["valid"], "beta")
        self.assertEqual(result["none"], "")
        self.assertEqual(result["delays"], [1000, 2000, 200, 200, 200, 2000, 2000, 2000, 0, 0])

        order_script = """const fs = require("fs");
const vm = require("vm");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
const projects = [
  {id: "a", repo: "o/a", name: "Alpha", status: {name: "In Progress", type: "started", color: "#0f0"}},
  {id: "p1", repo: "o/p1", name: "Paused One", status: {name: "Paused", type: "backlog", color: "#888"}},
  {id: "b", repo: "o/b", name: "Beta", status: {name: "Backlog", type: "backlog", color: "#fa0"}},
  {id: "c", repo: "o/c", name: "Gamma", status: null},
  {id: "p2", repo: "o/p2", name: "Paused Two", status: {name: "Backlog", type: "paused", color: "#777"}},
];
const orderProjects = vm.runInContext("orderProjects", context);
const isPaused = vm.runInContext("isPausedProject", context);
const saved = ["b", "p2", "a"];
process.stdout.write(JSON.stringify({
  pausedFlags: projects.map(isPaused),
  ordered: orderProjects(projects, saved),
  promoted: orderProjects(projects, saved, {workByRepo: {"o/c": "working", "o/p1": "working"}, unreadRepos: new Set(["o/a"])}),
  stopped: orderProjects(projects, saved, {workByRepo: {"o/c": "stopped"}, unreadRepos: new Set()}),
  restored: orderProjects(projects, saved, {workByRepo: {}, unreadRepos: new Set()}),
}));
"""
        order_run = subprocess.run(["node", "-e", order_script, str(panes)],
                                   text=True, capture_output=True, check=True, timeout=15)
        order_res = json.loads(order_run.stdout)
        self.assertEqual(order_res["pausedFlags"], [False, True, False, False, True])
        self.assertEqual([p["id"] for p in order_res["ordered"]["active"]], ["b", "a", "c"])
        self.assertEqual([p["id"] for p in order_res["ordered"]["paused"]], ["p2", "p1"])
        self.assertEqual([p["id"] for p in order_res["promoted"]["active"]], ["a", "c", "b"])
        self.assertEqual([p["id"] for p in order_res["promoted"]["paused"]], ["p2", "p1"])
        self.assertEqual([p["id"] for p in order_res["stopped"]["active"]], ["c", "b", "a"])
        self.assertEqual([p["id"] for p in order_res["restored"]["active"]], ["b", "a", "c"])

        root = Path(__file__).resolve().parents[1] / "symphony/web"
        html = (root / "index.html").read_text()
        self.assertLess(html.index('id="backlog"'), html.index('class="chat"'))
        self.assertLess(html.index('class="chat"'), html.index('id="status-issues"'))
        self.assertIn('id="coordinator-status"', html)
        self.assertIn('id="config-antigravity-signin"', html)
        self.assertIn('id="config-antigravity-code-form"', html)
        self.assertNotIn("codex", html.lower())
        app = (root / "app.js").read_text()
        self.assertIn("pollDelay(state, document.hidden)", app)
        self.assertIn('"/run "', app)
        self.assertIn('"/stats"', app)
        self.assertNotIn("Awaiting approval", app)
        self.assertNotIn("scrollIntoView", app)
        css = (root / "style.css").read_text()
        self.assertIn("html { height: 100%; overflow: clip;", css)
        self.assertIn("position: fixed;", css)


class SharedAgentsImageTests(unittest.TestCase):
    def test_image_ships_the_canonical_shared_file_and_agy(self):
        root = Path(__file__).resolve().parents[1]
        dockerfile = (root / "symphony/Dockerfile").read_text()
        self.assertIn("COPY agents/AGENTS.md /app/agents/AGENTS.md", dockerfile)
        self.assertIn("COPY skills /app/skills", dockerfile)
        self.assertIn("conky-all", dockerfile)
        self.assertIn("fontconfig", dockerfile)
        self.assertIn("fonts-noto-color-emoji", dockerfile)
        self.assertIn("lua5.3", dockerfile)
        self.assertIn("require('cairo')", dockerfile)
        self.assertIn("pixi --version", dockerfile)
        self.assertIn("PIXI_CACHE_DIR=", dockerfile)
        self.assertIn("RATTLER_CACHE_DIR=", dockerfile)
        self.assertIn("agy --version", dockerfile)
        self.assertNotIn("@openai/codex", dockerfile)
        ignore = (root / ".dockerignore").read_text()
        self.assertIn("!agents/", ignore)
        self.assertIn("!agents/AGENTS.md", ignore)
        self.assertIn("!skills/", ignore)
        self.assertIn("!skills/**", ignore)
        self.assertIn("!symphony/*.py", ignore)
        self.assertIn("!symphony/linear-agent.md", ignore)
        self.assertIn("!symphony/linear-search.js", ignore)
        self.assertTrue((root / "symphony/linear-agent.md").is_file())
        self.assertTrue((root / "symphony/linear-search.js").is_file())
        canonical = (root / "agents/AGENTS.md").read_text()
        self.assertIn("# Symphony global AGENTS.md", canonical)
        self.assertIn("billing", canonical)
        self.assertIn("sensitive security", canonical)
        from symphony.antigravity import INSTRUCTIONS
        self.assertIn("billing", INSTRUCTIONS)
        self.assertIn("sensitive security", INSTRUCTIONS)

    def test_worker_prompts_and_opencode_skills_support_headless_and_pixi(self):
        from symphony.antigravity import INSTRUCTIONS
        from symphony.runner import escalation_prompt, worker_prompt
        row = {"issue": "KIAN-1", "title": "Fix overlay", "plan": "Render PNG"}
        w = worker_prompt(row, Path("/tmp/a"))
        e = escalation_prompt(row, Path("/tmp/a"), "receipt")
        for text in (w, e):
            self.assertIn("headless Linux container", text)
            self.assertIn("pixi exec", text)
            self.assertIn("blocked.txt", text)
        self.assertIn("symphony/Dockerfile", INSTRUCTIONS)
        self.assertIn("Clusterfork", INSTRUCTIONS)

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            from symphony.runner import install_agent_instructions
            install_agent_instructions(root)
            oc_skills = root / "worker-config" / "opencode" / "skills"
            self.assertTrue((oc_skills / "guaranine").is_symlink())
            self.assertTrue((oc_skills / "design-guide").is_symlink())
            self.assertTrue((oc_skills / "design-guide/SKILL.md").is_file())
            self.assertFalse((oc_skills / "linear").exists())

    def test_every_dockerfile_copy_source_is_allowed_by_dockerignore(self):
        root = Path(__file__).resolve().parents[1]
        ignore_lines = {
            line.strip()
            for line in (root / ".dockerignore").read_text().splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        for line in (root / "symphony/Dockerfile").read_text().splitlines():
            stripped = line.strip()
            if not stripped.startswith("COPY ") or "--from=" in stripped:
                continue
            src = stripped.split()[1].rstrip("/")
            self.assertTrue((root / src).exists(), f"Missing Dockerfile COPY source: {src}")
            parts = Path(src).parts
            for depth in range(1, len(parts)):
                parent = "/".join(parts[:depth]) + "/"
                self.assertIn(f"!{parent}", ignore_lines, f".dockerignore missing !{parent} for {src}")
            allowed = (
                f"!{src}" in ignore_lines
                or f"!{src}/" in ignore_lines
                or (len(parts) > 1 and f"!{parts[0]}/" in ignore_lines and f"!{parts[0]}/**" in ignore_lines)
            )
            self.assertTrue(allowed, f".dockerignore does not allow Dockerfile COPY source {src}")


class PlanTests(unittest.TestCase):
    def test_replaces_only_proposed_plan(self):
        original = "## Context\n\nKeep these lines.\n\n## Proposed Plan\n\nOld\n\n## Acceptance\n\nKeep this too."
        updated = with_plan(original, "New plan\n\n### Details\n\nRun the checks.")
        self.assertEqual(proposed_plan(updated), "New plan\n\n### Details\n\nRun the checks.")
        self.assertTrue(updated.startswith("## Context\n\nKeep these lines."))
        self.assertTrue(updated.endswith("## Acceptance\n\nKeep this too."))


class WorkflowFilterTests(unittest.TestCase):
    def test_path_patterns_use_github_globs(self):
        for value, patterns, expected in [
            ("README.md", ["**/README.md"], True),
            ("src/README.md", ["**/README.md"], True),
            ("src/nested/README.md", ["src/*.md"], False),
            ("docs/a/b.md", ["docs/**/*.md"], True),
            ("src/button.js", ["src/*.jsx?"], True),
            ("src/button.jsx", ["src/*.jsx?"], True),
            ("src/button.jst", ["src/*.jsx?"], False),
            ("release/v12.3", ["release/v[0-9]+.[0-9]+"], True),
            ("package[old].json", [r"package\[old\].json"], True),
            ("docs/draft.md", ["**/*.md", "!docs/**"], False),
        ]:
            with self.subTest(value=value, patterns=patterns):
                self.assertEqual(matches_filter(value, patterns), expected)


class IntakeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.env_patch = patch.dict(os.environ, {
            "LINEAR_API_KEY": "lin-intake-token",
            "OPENCODE_GO_API_KEY": "go-intake-token",
            "HOME": str(self.home),
        })
        self.env_patch.start()
        self.app = Symphony(self.root / "data")

    async def asyncTearDown(self):
        self.app.runner.db.close()
        self.env_patch.stop()
        self.tmp.cleanup()

    def _post_intake(self, payload, *, headers=None):
        import email.message
        import io
        body = json.dumps(payload).encode("utf-8")
        req_headers = {"Content-Type": "application/json", "Content-Length": str(len(body)), "X-Symphony": "1"}
        if headers:
            req_headers.update(headers)
        raw = io.BytesIO(body)
        out = io.BytesIO()
        responses = []

        handler = Handler.__new__(Handler)
        handler.path = "/api/intake"
        handler.headers = email.message.Message()
        for key, value in req_headers.items():
            handler.headers[key] = value
        handler.rfile = raw
        handler.wfile = out
        handler.server = SimpleNamespace(app=self.app, loop=asyncio.get_running_loop())

        def fake_json_response(data, status=200):
            responses.append((status, data))

        handler.json_response = fake_json_response
        handler.run_async = lambda coro, timeout=60: coro
        return handler, responses

    async def test_intake_endpoint_files_issues_refreshes_cache_and_isolates_config(self):
        from symphony.intake import IntakeAgentResult

        observed = {}

        async def fake_run(prompt, env, *, model, session_id=None):
            observed["prompt"] = prompt
            observed["env"] = env
            observed["model"] = model
            observed["session_id"] = session_id
            observed["idle_during_run"] = await self.app.idle()
            return IntakeAgentResult(
                text="Filed KIAN-901.",
                session_id="ses_intake123",
                notifications=({
                    "title": "Created KIAN-901",
                    "issueTitle": "Add voice intake",
                    "message": "Created in Backlog.",
                    "url": "https://linear.app/kian/issue/KIAN-901/add-voice-intake",
                    "project": "Clusterfork",
                    "priority": 3,
                    "estimate": 2,
                    "status": "Backlog",
                },),
                usage=((120, 45, 165, 0.002),),
            )

        with patch.object(self.app.intake, "_run_opencode_intake", side_effect=fake_run):
            result = await self.app.submit_intake({"text": "In Clusterfork add phone voice intake", "project": "Clusterfork"})

        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["sessionId"], "ses_intake123")
        self.assertEqual(result["url"], "https://linear.app/kian/issue/KIAN-901/add-voice-intake")
        self.assertIn("Created KIAN-901: Add voice intake", result["summary"])
        self.assertFalse(observed["idle_during_run"])
        self.assertTrue(await self.app.idle())
        self.assertTrue(self.app.runner.issue_refresh.is_set())
        # Verify worker-config/opencode/AGENTS.md is NOT loaded into intake XDG_CONFIG_HOME.
        self.assertNotEqual(observed["env"]["XDG_CONFIG_HOME"], str(self.app.runner.directory / "worker-config"))
        self.assertEqual(observed["env"]["XDG_DATA_HOME"], str(self.app.runner.directory / "worker-data"))
        self.assertEqual(observed["env"]["LINEAR_API_KEY"], "lin-intake-token")
        self.assertIn("Suggested project (non-binding hint): Clusterfork", observed["prompt"])
        self.assertIn("Android HTTP Shortcuts", observed["prompt"])
        self.assertEqual(len(self.app.intake.load_history()), 1)

    async def test_intake_clarification_needs_reply_and_session_continuation(self):
        from symphony.intake import IntakeAgentResult

        calls = []

        async def fake_run(prompt, env, *, model, session_id=None):
            calls.append((prompt, session_id))
            if session_id is None:
                return IntakeAgentResult(
                    text="Which project should I use?",
                    session_id="ses_reply42",
                    notifications=(),
                    reply_question="Which project should this issue belong to?",
                )
            return IntakeAgentResult(
                text="Created in Symphony.",
                session_id="ses_reply42",
                notifications=({
                    "title": "Created KIAN-902",
                    "issueTitle": "Clarified task",
                    "message": "Saved.",
                    "url": "https://linear.app/kian/issue/KIAN-902/clarified-task",
                },),
            )

        with patch.object(self.app.intake, "_run_opencode_intake", side_effect=fake_run):
            first = await self.app.submit_intake({"text": "Fix the widget"})
            self.assertEqual(first["status"], "needs_reply")
            self.assertEqual(first["sessionId"], "ses_reply42")
            self.assertIn("Which project", first["question"])

            second = await self.app.submit_intake({
                "text": "Symphony",
                "sessionId": "ses_reply42",
                "question": first["question"],
            })
            self.assertEqual(second["status"], "completed")
            self.assertEqual(second["url"], "https://linear.app/kian/issue/KIAN-902/clarified-task")
        self.assertEqual(calls[1][1], "ses_reply42")
        self.assertIn("Follow-up question", calls[1][0])
        self.assertIn("Follow-up answer", calls[1][0])

    async def test_intake_http_handler_enforces_csrf_and_optional_bearer_token(self):
        from symphony.intake import IntakeAgentResult

        async def fake_run(_prompt, _env, *, model, session_id=None):
            return IntakeAgentResult(
                text="Done.",
                session_id="ses_http1",
                notifications=({
                    "title": "Created KIAN-903",
                    "message": "Done.",
                    "url": "https://linear.app/kian/issue/KIAN-903/done",
                },),
            )

        with patch.object(self.app.intake, "_run_opencode_intake", side_effect=fake_run):
            # Missing X-Symphony header -> 403.
            handler, responses = self._post_intake({"text": "Hello"}, headers={"X-Symphony": "0"})
            handler.do_POST()
            self.assertEqual(responses[0][0], 403)

            # Cross-site Origin -> 403.
            handler, responses = self._post_intake(
                {"text": "Hello"},
                headers={"Origin": "https://evil.example", "Host": "symphony.tailnet.ts.net"},
            )
            handler.do_POST()
            self.assertEqual(responses[0][0], 403)

            # Valid Android HTTP Shortcuts request (no Origin, X-Symphony: 1) -> 200.
            handler, responses = self._post_intake({"text": "Hello"})
            handler.do_POST()
            self.assertEqual(responses[0][0], 200)
            res = await responses[0][1]
            self.assertEqual(res["status"], "completed")

            # Optional SYMPHONY_INTAKE_TOKEN requires matching Bearer token.
            with patch.dict(os.environ, {"SYMPHONY_INTAKE_TOKEN": "secret-phone-token"}):
                handler, responses = self._post_intake({"text": "Hello"})
                handler.do_POST()
                self.assertEqual(responses[0][0], 401)

                handler, responses = self._post_intake(
                    {"text": "Hello"},
                    headers={"Authorization": "Bearer secret-phone-token"},
                )
                handler.do_POST()
                self.assertEqual(responses[0][0], 200)
                res2 = await responses[0][1]
                self.assertEqual(res2["status"], "completed")

    async def test_intake_response_parser_validates_urls_and_handles_errors(self):
        from symphony.intake import parse_intake_response

        good_lines = [
            json.dumps({"sessionID": "ses_abc123", "type": "tool_use", "part": {
                "id": "call1", "tool": "hex_notify",
                "state": {"status": "completed", "input": {
                    "title": "Created KIAN-10", "message": "Ok",
                    "url": "https://linear.app/team/issue/KIAN-10/test",
                }},
            }}),
            json.dumps({"type": "text", "part": {"messageID": "m1", "text": "Saved."}}),
            json.dumps({"type": "step_finish", "part": {"messageID": "m1", "reason": "stop", "tokens": {"input": 10, "output": 5, "total": 15}}}),
        ]
        parsed = parse_intake_response("\n".join(good_lines).encode("utf-8"))
        self.assertIsNone(parsed.error)
        self.assertEqual(parsed.session_id, "ses_abc123")
        self.assertEqual(len(parsed.notifications), 1)
        self.assertEqual(parsed.usage, ((10, 5, 15, None),))

        bad_url_lines = [
            json.dumps({"type": "tool_use", "part": {
                "id": "call2", "tool": "hex_notify",
                "state": {"status": "completed", "input": {
                    "title": "Bad", "message": "Bad", "url": "https://evil.example/issue/1",
                }},
            }}),
            json.dumps({"type": "step_finish", "part": {"messageID": "m1", "reason": "stop"}}),
        ]
        bad = parse_intake_response("\n".join(bad_url_lines).encode("utf-8"))
        self.assertIsNotNone(bad.error)
        self.assertEqual(bad.notifications, ())
