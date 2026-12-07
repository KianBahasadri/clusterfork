"""Serve Symphony on loopback behind the tailnet HTTPS proxy."""

import asyncio
import base64
import binascii
from collections import deque
from contextlib import suppress
from concurrent.futures import TimeoutError as RequestTimeout
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import sqlite3
from threading import Lock, Thread
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from .antigravity import Antigravity, KUBECTL_BRIDGE_SECONDS, TOOL_SPECS, is_usage_error
from .execution import card_stage, execution_payload, history_summary
from .intake import SESSION_ID_RE as INTAKE_SESSION_ID_RE, IntakeService
from .issue_details import coordinator_markdown, issue_details, markdown, open_asset, read_repo_file
from .metrics import render_metrics
from .preview import TASK_ID_RE, byte_range, open_video
from .runner import (
    BusyError, DISPATCH_TIER_PREFIX, LAST_STOP_OUTCOME_KEY, PREVIEW_CLOSE_PHASES, Runner, STOPPED_PHASES,
    open_blockers, rules_state, shared_agents,
)
from .services import (
    CLOSED_STATES, ISSUE_ID, CreatedIssueError, Linear, estimate_scale, has_preview_label, proposed_plan, with_plan,
)
from .updates import CHECK_SECONDS as UPDATE_CHECK_SECONDS, UpdateChecker, commit_tag


WEB = Path(__file__).parent / "web"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/issue.js": ("issue.js", "application/javascript; charset=utf-8"),
    "/panes.js": ("panes.js", "application/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/favicon.ico": ("favicon.ico", "image/vnd.microsoft.icon"),
}
BODY_LIMIT = 14 * 1024 * 1024
DRAIN_BODY_LIMIT = 1024
CONFIG_BODY_LIMIT = 32 * 1024
REPO_ENV_BODY_LIMIT = 128 * 1024
APPROVE_BODY_LIMIT = 1024
PREVIEW_BODY_LIMIT = 24576
INTAKE_BODY_LIMIT = 64 * 1024
INTAKE_TEXT_LIMIT = 20_000
TOOL_BODY_LIMIT = 256 * 1024
TEXT_LIMIT = 23000
APPEARANCE_THEMES = {"system", "light", "dark"}
SYNTAX_THEMES = {"neutral", "github", "nord"}
CONFIG_ACTION_FIELDS = {
    "set_opencode_key": {"action", "apiKey"},
    "clear_opencode_key": {"action"},
    "antigravity_login": {"action"},
    "antigravity_complete_login": {"action", "code"},
    "antigravity_cancel_login": {"action"},
    "antigravity_logout": {"action"},
    "antigravity_select_account": {"action", "accountId"},
    "antigravity_rename_account": {"action", "accountId", "name"},
    "pause_symphony": {"action"},
    "resume_symphony": {"action"},
    "hard_stop_symphony": {"action"},
}
ISSUE_TITLE_LIMIT = 255
ISSUE_DESCRIPTION_LIMIT = 24000
LABEL_NAME_LIMIT = 80
IMAGE_COUNT = 4
IMAGE_BYTES = 5 * 1024 * 1024
IMAGES_BYTES = 10 * 1024 * 1024
IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
IMAGE_MAGIC = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}
IMAGE_CONTENT_TYPES = {extension: mime for mime, extension in IMAGE_TYPES.items()}
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' https: data: blob:; media-src 'self'; base-uri 'none'; frame-ancestors 'none'"
)
ISSUE_REFRESH_SECONDS = 300
ISSUE_RETRY_SECONDS = 30
REFRESH_COALESCE_SECONDS = 0.25
PROJECT_REFRESH_SECONDS = 60
WEBHOOK_BODY_LIMIT = 256 * 1024
WEBHOOK_READ_SECONDS = 10
WEBHOOK_CLOCK_SKEW_MS = 60_000
WEBHOOK_RATE_LIMIT = 60
WEBHOOK_RATE_WINDOW_SECONDS = 60
WEBHOOK_REPLAY_MAX = 2048
WEBHOOK_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
WEBHOOK_TYPES = {"Issue", "Project"}
WEBHOOK_ACTIONS = {"create", "update", "remove"}
HISTORY_CONCURRENCY = 3
RECENT_DONE = timedelta(hours=24)
ACTIVE_PHASES = {"working", "publishing", "ci", "finishing"}
DRAINING_PHASES = {"finish_failed"}


def image_matches(mime, data):
    if mime == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return data.startswith(IMAGE_MAGIC[mime])


def decode_chat_images(images):
    if images is None:
        return []
    if not isinstance(images, list):
        raise ValueError("Invalid image attachments.")
    if len(images) > IMAGE_COUNT:
        raise ValueError("Attach at most four images.")
    decoded = []
    total = 0
    for image in images:
        if not isinstance(image, dict) or set(image) != {"type", "data"}:
            raise ValueError("Invalid image attachment.")
        mime, data = image["type"], image["data"]
        if not isinstance(mime, str) or mime not in IMAGE_TYPES:
            raise ValueError("Attach PNG, JPEG, or WebP images.")
        if not isinstance(data, str):
            raise ValueError("Invalid image encoding.")
        try:
            raw = base64.b64decode(data, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("Invalid image encoding.") from None
        if len(raw) > IMAGE_BYTES:
            raise ValueError("Each image must be at most 5 MiB.")
        total += len(raw)
        if total > IMAGES_BYTES:
            raise ValueError("Attached images must total at most 10 MiB.")
        if not raw or not image_matches(mime, raw):
            raise ValueError("Image data does not match its type.")
        decoded.append((mime, IMAGE_TYPES[mime], raw))
    return decoded


def project_list(repos):
    return [{"repo": repo, "label": ", ".join(p["name"] for p in projects), "projects": projects}
            for repo, projects in sorted(repos.items())]


def done_cutoff(now=None):
    return (now or datetime.now(timezone.utc)) - RECENT_DONE


def issue_timestamp(value):
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def current_issue(row, cutoff):
    kind = row["state"]["type"]
    if kind == "completed":
        completed = issue_timestamp(row.get("completedAt"))
        return completed is not None and completed >= cutoff
    if kind == "canceled":
        canceled = issue_timestamp(row.get("canceledAt"))
        return canceled is not None and canceled >= cutoff
    return kind not in CLOSED_STATES


def resolve_team_state(team, name):
    name = name.strip()
    states = []
    for state in team.get("states") or []:
        if not isinstance(state, dict) or state.get("archivedAt"):
            continue
        state_id = state.get("id")
        state_name = state.get("name")
        if not isinstance(state_id, str) or not state_id or not isinstance(state_name, str):
            continue
        state_name = state_name.strip()
        if state_name:
            states.append({**state, "id": state_id, "name": state_name})
    exact = [state for state in states if state["name"] == name]
    matches = exact or [state for state in states if state["name"].lower() == name.lower()]
    available = ", ".join(sorted({state["name"] for state in states})) or "none"
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ValueError(f"Linear workflow state {name} is ambiguous. Available states: {available}.")
    raise ValueError(f"Unknown Linear workflow state: {name}. Available states: {available}.")


def _reject_json_constant(token):
    raise ValueError(f"Invalid JSON constant: {token}")


def valid_webhook(payload, now_ms=None):
    if not isinstance(payload, dict):
        return False
    kind = payload.get("type")
    action = payload.get("action")
    if not isinstance(kind, str) or not isinstance(action, str):
        return False
    if kind not in WEBHOOK_TYPES or action not in WEBHOOK_ACTIONS:
        return False
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"].strip():
        return False
    timestamp = payload.get("webhookTimestamp")
    if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
        return False
    if isinstance(timestamp, float) and not math.isfinite(timestamp):
        return False
    now = time.time() * 1000 if now_ms is None else now_ms
    return now - WEBHOOK_CLOCK_SKEW_MS <= timestamp <= now + WEBHOOK_CLOCK_SKEW_MS


def _render_activity_items(items):
    rendered = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("kind") == "text":
            text = item.get("text") or ""
            rendered.append({**item, "html": markdown(text) if text else ""})
        else:
            rendered.append(dict(item))
    return rendered


def _queued_message_payload(entry):
    return {
        "id": entry["id"],
        "role": "user",
        "text": entry["message"],
        "images": entry["images"],
        "repo": entry["repo"],
    }


def chat_message(row, repo_roots=None):
    message = dict(row)
    created_at = message.pop("created_at", None)
    if isinstance(created_at, (int, float)) and not isinstance(created_at, bool):
        message["createdAt"] = created_at
    try:
        images = json.loads(message.pop("attachments") or "[]")
    except (TypeError, ValueError):
        images = []
    message["images"] = images if isinstance(images, list) else []
    try:
        meta = json.loads(message.pop("meta") or "{}")
    except (TypeError, ValueError):
        meta = {}
    if isinstance(meta, dict) and meta:
        if isinstance(meta.get("compactionText"), str) and meta["compactionText"].strip():
            meta = {**meta, "compactionHtml": coordinator_markdown(meta["compactionText"], repo_roots)}
        if isinstance(meta.get("activity"), list):
            meta = {**meta, "activity": _render_activity_items(meta["activity"])}
        message["meta"] = meta
    if message["role"] == "assistant":
        message["html"] = coordinator_markdown(message["text"], repo_roots)
    return message


def issue_summary(row, stage=None):
    plan = proposed_plan(row["description"])
    summary = {**{key: row.get(key) for key in ("identifier", "title", "url", "state", "priority",
                                                "priorityLabel", "estimate", "dueDate", "updatedAt",
                                                "createdAt", "completedAt", "canceledAt")},
               "project": (row["project"] or {}).get("name", ""),
               "projectId": (row["project"] or {}).get("id", ""),
               "labels": row["labels"]["nodes"],
               "plan": plan, "planHash": hashlib.sha256(plan.encode()).hexdigest() if plan else "",
               "planHtml": markdown(plan)}
    if (row.get("state") or {}).get("type") not in CLOSED_STATES:
        summary["blockedBy"] = open_blockers(row)
    if stage is not None:
        summary["stage"] = stage
    return summary


def web_version():
    tag = commit_tag()
    if tag:
        return tag
    hasher = hashlib.sha256()
    for name in sorted({*(name for name, _ in STATIC.values()), "mermaid.min.js"}):
        path = WEB / name
        if path.is_file():
            hasher.update(name.encode())
            hasher.update(b"\0")
            hasher.update(path.read_bytes())
    return "web-" + hasher.hexdigest()[:16]


class Symphony:
    def __init__(self, root):
        self.linear = Linear(os.environ["LINEAR_API_KEY"])
        self.internal_token = secrets.token_hex(32)
        self.runner = Runner(root, self.linear)
        self.coordinator = Antigravity(
            self.runner,
            self.tool,
            alert_repo=self.resolve_repo,
            internal_token=self.internal_token,
        )
        self.runner.escalator = self.coordinator
        self.repo_queues = {}
        self.repo_workers = {}
        self.approving_plans = set()
        self.busy_repos = set()
        self.queued_seq = 0
        self.compacting_repos = set()
        self.pending_rules = {}
        self.auth_config_lock = asyncio.Lock()
        self.login = None
        self.repos = {}
        self.link_problems = {}
        self.fetched_projects = 0
        self.projects_lock = asyncio.Lock()
        self.issue_snapshot = None
        self.issue_revision = ""
        self.issue_error = ""
        self.history_cache = {}
        self.stream_caches = {}
        self.activity_caches = {}
        self.webhook_secret = os.environ.get("LINEAR_WEBHOOK_SECRET", "")
        raw_path_token = os.environ.get("LINEAR_WEBHOOK_PATH_TOKEN", "").strip()
        self.webhook_path_token = raw_path_token if WEBHOOK_TOKEN_PATTERN.fullmatch(raw_path_token) else ""
        self.webhook_lock = Lock()
        self.webhook_hits = deque()
        self.webhook_seen = {}
        self.updates = UpdateChecker()
        self.update_override = None
        self.version = web_version()
        self.intake = IntakeService(root, self.runner, lambda: self.linear.token)
        self.active_intakes = 0

    async def refresh_projects(self):
        async with self.projects_lock:
            if self.runner.projects_changed:
                self.runner.projects_changed = False
                self.fetched_projects = 0
            if time.monotonic() - self.fetched_projects >= PROJECT_REFRESH_SECONDS or not self.fetched_projects:
                self.repos, self.link_problems = await self.linear.projects()
                self.fetched_projects = time.monotonic()
        return self.repos

    @staticmethod
    def history_key(row):
        state = row.get("state") or {}
        return (row["identifier"], row.get("updatedAt"), row.get("completedAt"),
                row.get("canceledAt"), state.get("name"), state.get("type"))

    async def history_for(self, row, *, fetch_missing=False):
        key = self.history_key(row)
        cached = self.history_cache.get(key)
        if cached is not None:
            return cached
        connection = row.get("history")
        if connection is None and not fetch_missing:
            result = {"entries": [], "complete": False,
                      "error": "Linear did not return issue history."}
        else:
            try:
                result = await self.linear.issue_history(
                    row.get("id") or row["identifier"], connection)
            except (OSError, RuntimeError, ValueError, TimeoutError) as error:
                nodes = connection.get("nodes") if isinstance(connection, dict) else None
                result = {"entries": nodes if isinstance(nodes, list) else [], "complete": False,
                          "error": str(error) or "Linear issue history is unavailable."}
        if result.get("complete"):
            self.history_cache[key] = result
        return result

    async def refresh_issue_snapshot(self):
        repos = await self.refresh_projects()
        repo_by_project = {project["id"]: repo for repo, projects in repos.items() for project in projects}
        cutoff = done_cutoff()
        rows_by_project = {project_id: [] for project_id in repo_by_project}
        done_since = cutoff.isoformat().replace("+00:00", "Z")
        accepted = []
        for row in await self.linear.issues(repo_by_project, done_since=done_since):
            project = (row["project"] or {}).get("id")
            if project in rows_by_project and current_issue(row, cutoff):
                accepted.append((project, row))
        semaphore = asyncio.Semaphore(HISTORY_CONCURRENCY)

        async def history(row):
            async with semaphore:
                return await self.history_for(row)

        histories = await asyncio.gather(*(history(row) for _, row in accepted))
        now = datetime.now(timezone.utc)
        keep = set()
        for (project, row), record in zip(accepted, histories):
            key = self.history_key(row)
            keep.add(key)
            stage = card_stage(row, history_summary(row, record, now))
            summary = issue_summary(row, stage)
            if summary["planHash"]:
                options = self.plan_options(row["identifier"], summary["planHash"])
                summary["planPreview"] = options.get("preview", False)
                if batch := options.get("batchIssues"):
                    summary["batchIssues"] = batch
            rows_by_project[project].append(summary)
        self.history_cache = {
            key: value for key, value in self.history_cache.items() if key in keep
        }
        snapshot = [{**project, "repo": repo, "issues": rows_by_project[project["id"]]}
                    for repo, projects in sorted(repos.items()) for project in projects]
        if snapshot != self.issue_snapshot:
            self.issue_snapshot = snapshot
            self.issue_revision = uuid4().hex
        self.runner.sync_todo_issues(snapshot)
        snapshot_issues = {
            issue.get("identifier")
            for project in snapshot
            for issue in project.get("issues") or []
        }
        placeholders = ", ".join("?" for _ in PREVIEW_CLOSE_PHASES)
        stopped = [
            row for row in self.runner.rows(
                f"""SELECT issue FROM tasks WHERE phase IN ({placeholders})
                    OR (phase='queued' AND preview=1 AND attempts>0)""",
                PREVIEW_CLOSE_PHASES,
            )
            if row["issue"] not in snapshot_issues
        ]
        closed_issues = set()
        for row in stopped:
            try:
                live = await self.linear.issue(row["issue"])
            except (OSError, RuntimeError, TimeoutError, ValueError):
                continue
            if (live.get("state") or {}).get("type") in CLOSED_STATES:
                closed_issues.add(row["issue"])
        self.runner.clear_closed_tasks(closed_issues)
        self.runner.start_preview_cleanup()
        if self.runner.rows("SELECT 1 FROM tasks WHERE phase='queued' LIMIT 1"):
            self.runner.wake.set()

    async def poll_issues(self):
        loop = asyncio.get_running_loop()
        delay = 0
        retry = ISSUE_RETRY_SECONDS
        not_before = 0.0
        while True:
            if not_before:
                remaining = not_before - loop.time()
                if remaining > 0:
                    with suppress(TimeoutError):
                        await asyncio.wait_for(self.runner.issue_refresh.wait(), timeout=remaining)
                    remaining = not_before - loop.time()
                    if remaining > 0:
                        await asyncio.sleep(remaining)
            elif delay:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.runner.issue_refresh.wait(), timeout=delay)
            else:
                self.runner.issue_refresh.set()
            try:
                await asyncio.sleep(REFRESH_COALESCE_SECONDS)
                self.runner.issue_refresh.clear()
                await self.refresh_issue_snapshot()
            except (OSError, RuntimeError, ValueError) as error:
                self.issue_error = str(error) or "Linear issue refresh timed out."
                delay = retry
                retry = min(retry * 2, ISSUE_REFRESH_SECONDS)
                not_before = loop.time() + delay
            else:
                self.issue_error = ""
                delay = ISSUE_REFRESH_SECONDS
                retry = ISSUE_RETRY_SECONDS
                not_before = 0.0

    def request_issue_refresh(self, projects=False):
        self.runner.request_issue_refresh(projects=projects)

    async def execution(self, identifier):
        if not ISSUE_ID.fullmatch(identifier):
            raise ValueError("Use a Linear issue ID such as KIAN-1077.")
        row = next((issue for project in self.issue_snapshot or []
                    for issue in project["issues"] if issue["identifier"] == identifier), None)
        if row is None:
            raise ValueError(f"{identifier} is not in the current issue list.")
        history = await self.history_for(row, fetch_missing=True)
        result = execution_payload(identifier, row, history, self.runner)
        result["preview"] = self.preview_details(identifier)
        return result

    def preview_details(self, issue):
        rows = self.runner.rows("SELECT preview_revision FROM tasks WHERE issue=? AND phase='preview'", (issue,))
        if not rows or not rows[0]["preview_revision"]:
            return None
        return {"issue": issue, "revision": rows[0]["preview_revision"]}

    async def preview_video(self, issue, revision):
        if not TASK_ID_RE.fullmatch(issue) or self.preview_details(issue) != {"issue": issue, "revision": revision}:
            raise ValueError("Preview not found.")
        return open_video(self.runner.directory, issue)

    async def preview_action(self, body):
        if (not isinstance(body, dict) or not {"issue", "revision", "action"} <= set(body)
                <= {"issue", "revision", "action", "feedback"}):
            raise ValueError("Expected a task, preview revision and action.")
        return self.runner.preview_action(body["issue"], body["revision"], body["action"], body.get("feedback"))

    def mapped_project(self, project_id):
        for repo, projects in self.repos.items():
            for project in projects:
                if project["id"] == project_id:
                    return repo, project
        return None

    async def live_issue(self, identifier):
        issue = await self.linear.issue(identifier)
        await self.refresh_projects()
        project = (issue["project"] or {}).get("id")
        found = self.mapped_project(project)
        if found:
            return issue, found[0]
        raise ValueError(self.link_problems.get(project, f"{identifier} is not in a mapped Linear project."))

    def save_chat_images(self, images):
        saved = []
        try:
            for mime, extension, data in images:
                name = self.runner.save_chat_image(extension, data)
                saved.append({"name": name, "type": mime})
        except (OSError, ValueError):
            self.remove_chat_images(saved)
            raise
        return saved

    def remove_chat_images(self, images):
        for image in images:
            with suppress(OSError, ValueError):
                self.runner.chat_image_path(image["name"]).unlink(missing_ok=True)

    def chat_image(self, name):
        path = self.runner.chat_image_path(name)
        content_type = IMAGE_CONTENT_TYPES.get(path.suffix.lstrip("."))
        if not content_type or not path.is_file():
            raise ValueError("Image not found.")
        return path.read_bytes(), content_type

    async def create_issue(self, args):
        return await self._create_issue(args)

    async def create_and_queue_task(self, repo, prompt, *, preview=False, project_id=""):
        clean_prompt = (prompt or "").strip()
        if not clean_prompt or len(clean_prompt) > ISSUE_DESCRIPTION_LIMIT:
            raise ValueError("The task prompt must contain between 1 and "
                             f"{ISSUE_DESCRIPTION_LIMIT:,} characters.")
        title = clean_prompt.splitlines()[0].strip()[:ISSUE_TITLE_LIMIT]
        args = {
            "repo": repo,
            "title": title,
            "description": clean_prompt,
            "priority": 3,
            "state": "Todo",
        }
        if project_id:
            args["project_id"] = project_id
        if preview:
            args["labels"] = ["Preview"]
        return await self._create_issue(args, default_estimate=True)

    async def _create_issue(self, args, *, default_estimate=False):
        required = {"repo", "title", "description", "priority"}
        if not default_estimate:
            required.add("estimate")
        optional = {"estimate", "project_id", "parent_id", "blocked_by", "labels", "state"}
        if not isinstance(args, dict) or not required <= set(args) <= required | optional:
            raise ValueError("Invalid create_issue arguments.")
        for key in ("repo", "title", "description"):
            if not isinstance(args[key], str):
                raise ValueError(f"{key} must be a string.")
        repo = args["repo"].strip().lower().removesuffix(".git")
        title = args["title"].strip()
        description = args["description"].strip()
        if not repo:
            raise ValueError("repo must name an enrolled GitHub repository.")
        if not title or len(title) > ISSUE_TITLE_LIMIT:
            raise ValueError(f"The title must contain between 1 and {ISSUE_TITLE_LIMIT} characters.")
        if not description or len(description) > ISSUE_DESCRIPTION_LIMIT:
            raise ValueError("The description must contain between 1 and "
                             f"{ISSUE_DESCRIPTION_LIMIT:,} characters.")
        priority = args["priority"]
        if isinstance(priority, bool) or not isinstance(priority, int) or not 1 <= priority <= 4:
            raise ValueError("The priority must be an integer from 1 to 4.")
        estimate = args.get("estimate")
        if estimate is not None and (isinstance(estimate, bool) or not isinstance(estimate, int)):
            raise ValueError("The estimate must be an integer from the target team's scale.")
        state_name = args.get("state", "Backlog")
        if not isinstance(state_name, str) or not state_name.strip():
            raise ValueError("state must be a nonempty Linear workflow state name.")
        state_name = state_name.strip()
        project_id = args.get("project_id")
        if project_id is not None:
            if not isinstance(project_id, str) or not project_id.strip():
                raise ValueError("project_id must be a nonempty Linear project ID.")
            project_id = project_id.strip()
        parent_id = args.get("parent_id")
        if parent_id is not None:
            if not isinstance(parent_id, str) or not ISSUE_ID.fullmatch(parent_id.strip()):
                raise ValueError("Use an uppercase Linear issue identifier.")
            parent_id = parent_id.strip()
        blocked_by = args.get("blocked_by", [])
        if not isinstance(blocked_by, list) or any(not isinstance(item, str) for item in blocked_by):
            raise ValueError("blocked_by must be a list of uppercase Linear issue identifiers.")
        blocked_by = [item.strip() for item in blocked_by]
        if any(not ISSUE_ID.fullmatch(item) for item in blocked_by):
            raise ValueError("Use uppercase Linear issue identifiers.")
        blocked_by = list(dict.fromkeys(blocked_by))
        labels = args.get("labels", [])
        if not isinstance(labels, list) or any(not isinstance(item, str) for item in labels):
            raise ValueError("labels must be a list of existing label names.")
        labels = [item.strip() for item in labels]
        if any(not item or len(item) > LABEL_NAME_LIMIT for item in labels):
            raise ValueError(f"Label names must contain between 1 and {LABEL_NAME_LIMIT} characters.")
        labels = list(dict.fromkeys(labels))

        projects = (await self.refresh_projects()).get(repo)
        if not projects:
            raise ValueError(f"{repo} has no mapped Linear project.")
        if project_id is not None:
            project = next((item for item in projects if item["id"] == project_id), None)
            if not project:
                raise ValueError(f"Linear project {project_id} is not mapped to {repo}.")
        elif len(projects) == 1:
            project = projects[0]
        else:
            raise ValueError(f"{repo} maps to several Linear projects. Pass project_id.")

        context = await self.linear.project_context(project["id"])
        if context.get("id") != project["id"]:
            raise RuntimeError("Linear returned the wrong project.")
        if context.get("archivedAt"):
            raise ValueError(f"Linear project {context.get('name') or project['name']} is archived.")
        teams = [team for team in context.get("teams") or [] if not team.get("archivedAt")]
        if len(teams) != 1:
            raise ValueError(f"{project['name']} must have exactly one active owning Linear team.")
        team = await self.linear.team_context(teams[0]["id"])
        if team.get("id") != teams[0]["id"]:
            raise RuntimeError("Linear returned the wrong team.")
        if team.get("archivedAt"):
            raise ValueError(f"Linear team {team.get('name') or teams[0]['name']} is archived.")

        scale = estimate_scale(team)
        if estimate is None and default_estimate:
            estimate = next((value for value in scale if value > 0), scale[0])
        if estimate not in scale:
            options = ", ".join(str(value) for value in scale)
            raise ValueError(f"The estimate must be one of {options} for the "
                             f"{team.get('name') or 'target'} team.")
        state = resolve_team_state(team, state_name)

        label_ids = []
        if labels:
            available = await self.linear.team_labels(team["id"])
            for name in labels:
                matches = [label for label in available if label.get("name") == name]
                if not matches:
                    raise ValueError(f"Unknown Linear label: {name}.")
                if len(matches) != 1:
                    raise ValueError(f"Linear label {name} is ambiguous.")
                if matches[0].get("id") not in label_ids:
                    label_ids.append(matches[0]["id"])

        parent_issue = None
        if parent_id:
            parent_issue, _ = await self.live_issue(parent_id)
        blockers = []
        for identifier in blocked_by:
            issue, _ = await self.live_issue(identifier)
            blockers.append((identifier, issue))

        try:
            issue = await self.linear.create_issue(
                project["id"], team["id"], state["id"], title, description, priority, estimate,
                parent_id=parent_issue["id"] if parent_issue else None, label_ids=label_ids,
            )
        except CreatedIssueError:
            self.request_issue_refresh()
            raise
        links = {"succeeded": [], "failed": []}
        for identifier, blocker in blockers:
            try:
                await self.linear.create_blocks_relation(blocker["id"], issue["id"])
            except (OSError, RuntimeError, TimeoutError, ValueError) as error:
                links["failed"].append({"identifier": identifier,
                                        "error": str(error) or "Blocking link failed."})
            else:
                links["succeeded"].append(identifier)
        if not links["failed"] and state["name"] == "Todo" and state.get("type") == "unstarted":
            self.runner.enqueue_linear(
                issue["identifier"], project["id"], repo, title, description,
                priority=priority, estimate=estimate, preview="Preview" in labels,
            )
        self.request_issue_refresh()
        actual_state = (issue.get("state") or {}).get("name") or state["name"]
        message = f"Created {issue['identifier']} in {actual_state} for {repo}."
        if links["failed"]:
            names = ", ".join(item["identifier"] for item in links["failed"])
            message += (f" Blocking links failed for {names}; {issue['identifier']} was not recreated."
                        " Reconcile those links in Linear.")
        return {"id": issue["id"], "identifier": issue["identifier"], "url": issue["url"],
                "project": context.get("name") or project["name"], "team": team.get("name") or "",
                "state": actual_state, "priority": priority, "estimate": estimate,
                "blockedBy": links, "message": message}

    async def _set_plan(self, issue_id, args):
        batch = args.get("batch_issues", [])
        target = args.get("dispatch_target")
        preview = args.get("preview", False)
        if not isinstance(preview, bool):
            raise ValueError("preview must be a boolean.")
        if target not in {None, "tier1", "tier2", "coordinator"}:
            raise ValueError("Choose tier1, tier2, or coordinator.")
        if (not isinstance(batch, list) or any(not isinstance(identifier, str)
                or not ISSUE_ID.fullmatch(identifier) or identifier == issue_id for identifier in batch)
                or len(set(batch)) != len(batch)):
            raise ValueError("Batch candidates must be distinct Linear issue identifiers other than the primary issue.")
        issue, repo = await self.live_issue(issue_id)
        plan = args["plan"].strip()
        if not plan or len(plan) > 24000:
            raise ValueError("The plan must contain between 1 and 24,000 characters.")
        description = with_plan(issue["description"], plan)
        if proposed_plan(description) != plan:
            raise ValueError("Use level-three headings within the Proposed Plan.")
        primary_state = issue.get("state") or {}
        if batch and (primary_state.get("name"), primary_state.get("type")) != ("Backlog", "backlog"):
            raise ValueError("The primary issue must be in Backlog to propose a batch.")
        for identifier in batch:
            candidate, candidate_repo = await self.live_issue(identifier)
            state = candidate.get("state") or {}
            if (candidate_repo != repo or state.get("type") != "backlog"
                    or state.get("name") not in {"Backlog", "Unsure"}
                    or has_preview_label(candidate) != has_preview_label(issue)):
                raise ValueError(f"{identifier} must be in Backlog or Unsure in the same repository with the same Preview setting.")
        updated = await self.linear.update(issue["id"], description=description)
        self.request_issue_refresh()
        title = issue.get("title") or ""
        saved_plan = proposed_plan((updated or {}).get("description") or "") or plan
        plan_hash = hashlib.sha256(saved_plan.encode()).hexdigest()
        label = f": {title}" if title else ""
        options = {"planHash": plan_hash}
        if target:
            options["dispatchTarget"] = target
        if preview:
            options["preview"] = True
        if batch:
            options["batchIssues"] = batch
        self.runner.save_setting("plan_options:" + issue_id, json.dumps(options))
        self.runner.chat(
            "system",
            f"Proposed plan for {issue_id}{label}",
            repo=repo,
            meta={"kind": "plan_proposal", "issue": issue_id, "title": title, **options},
        )
        return f"Saved the Proposed Plan section for {issue_id}."

    async def tool(self, name, args, *, turn_id=""):
        if name not in TOOL_SPECS:
            raise ValueError("Unknown tool.")
        if name == "kubectl":
            return await self.coordinator.request_kubectl(args, turn_id)
        if name == "create_issue":
            return await self.create_issue(args)
        keys = set(TOOL_SPECS[name][1])
        required = keys - {"batch_issues", "dispatch_target", "preview", "tier", "direction"}
        if (not isinstance(args, dict) or not required <= set(args) <= keys
                or any(not isinstance(value, str) for key, value in args.items() if key not in {"batch_issues", "preview"})):
            raise ValueError("Invalid tool arguments.")
        issue_id = args.get("issue_id")
        if issue_id is not None and not ISSUE_ID.fullmatch(issue_id):
            raise ValueError("Use an uppercase Linear issue identifier.")
        if name == "list_repos":
            return project_list(await self.refresh_projects())
        if name == "set_issue_state":
            return await self.set_issue_state(issue_id, args["state"])
        if name == "set_plan":
            return await self._set_plan(issue_id, args)
        if name == "worker_status":
            return {"tasks": self.runner.status(), "stats": self.runner.stats()}
        if name == "retry_task":
            return self.runner.retry(args["task_id"], args.get("tier", "tier1"), args.get("direction", ""))
        if name == "request_preview_changes":
            task_id = args["task_id"].strip().upper()
            if not TASK_ID_RE.fullmatch(task_id):
                raise ValueError("Enter a valid task ID.")
            preview = self.preview_details(task_id)
            if preview is None:
                raise BusyError("This task has no preview ready for feedback.")
            return self.runner.preview_action(task_id, preview["revision"], "feedback", args["feedback"])
        if name in {"list_repo_buttons", "set_repo_button", "delete_repo_button", "render_diagram"}:
            target_repo = args["repo"].strip().lower()
            if target_repo not in await self.refresh_projects():
                raise ValueError(f"Unknown repository {target_repo}.")
            if name == "list_repo_buttons":
                return self.runner.repo_buttons(target_repo)
            if name == "set_repo_button":
                return self.runner.set_repo_button(target_repo, args["label"], args["prompt"], args["mode"])
            if name == "render_diagram":
                saved = self.runner.save_diagram(target_repo, args["title"], args["mermaid"])
                return f"Rendered diagram {saved['title']} for {target_repo}."
            return self.runner.delete_repo_button(target_repo, args["label"])
        raise ValueError("Unknown tool.")

    async def check_updates(self):
        while True:
            try:
                await asyncio.to_thread(self.updates.check)
            except (OSError, RuntimeError, TimeoutError, ValueError):
                pass
            else:
                if not self.updates.pending:
                    self.update_override = None
                    if self.runner.draining:
                        self.runner.draining = False
                        self.runner.wake.set()
            await asyncio.sleep(UPDATE_CHECK_SECONDS)

    async def set_draining(self, draining):
        target = bool(draining and self.updates.pending)
        if target and not self.update_allowed():
            raise BusyError("Allow the pending update before holding work.")
        if target and self._manual_pause() and self.any_queued():
            raise BusyError("Resume Symphony or cancel the queued chat messages before holding work for an update.")
        self.runner.draining = target
        self.runner.wake.set()
        return {"draining": self.runner.draining}

    def update_allowed(self):
        if self.update_override is not None:
            return self.update_override
        return self.runner.auto_update_enabled()

    async def set_update_allowed(self, allowed):
        if not self.updates.pending:
            self.update_override = None
            raise BusyError("There is no pending update.")
        self.update_override = allowed if allowed != self.runner.auto_update_enabled() else None
        if not allowed and self.runner.draining:
            await self.set_draining(False)
        return {"updateAllowed": allowed, "draining": self.runner.draining}

    async def update_gate(self):
        allowed = self.update_allowed()
        return {"idle": allowed and await self.idle(), "updateAllowed": allowed}

    def plan_options(self, issue, plan_hash):
        options = json.loads(self.runner.setting("plan_options:" + issue, "{}"))
        return options if options.get("planHash") == plan_hash else {}

    async def approve_plan(self, body):
        if (not isinstance(body, dict) or not isinstance(body.get("issue"), str)
                or not ISSUE_ID.fullmatch(body["issue"])):
            raise ValueError("Expected an issue identifier.")
        issue_id = body["issue"]
        if issue_id in self.approving_plans:
            raise BusyError(f"Another plan action for {issue_id} is in progress.")
        self.approving_plans.add(issue_id)
        try:
            return await self.apply_plan_action(issue_id, body)
        finally:
            self.approving_plans.discard(issue_id)

    async def apply_plan_action(self, issue_id, body):
        resume = set(body) == {"issue", "action"} and body["action"] == "resume"
        pause = body.get("pause", False)
        if not resume and (not set(body) <= {"issue", "planHash", "pause", "preview"}
                           or not isinstance(pause, bool) or not isinstance(body.get("preview", False), bool)):
            raise ValueError("Expected an issue identifier and a plan action.")
        plan_hash = body.get("planHash")
        if not resume and (not isinstance(plan_hash, str) or not plan_hash):
            raise ValueError("Expected the proposed plan hash.")
        issue, repo = await self.live_issue(issue_id)
        state = issue["state"]
        if resume:
            if (state.get("name"), state.get("type")) != ("Todo", "unstarted") or issue_id not in self.runner.held_plans():
                raise BusyError(f"{issue_id} is no longer paused in Todo.")
            self.runner.set_plan_hold(issue_id, False)
            self.request_issue_refresh()
            self.runner.chat("system", f"Resumed {issue_id} for automatic Flash dispatch.", repo=repo)
            return {"resumed": issue_id}
        if state["type"] != "backlog":
            raise BusyError(f"{issue_id} is already {state['name']}.")
        plan = proposed_plan(issue.get("description") or "")
        if not plan:
            raise BusyError(f"{issue_id} no longer has a proposed plan.")
        live_hash = hashlib.sha256(plan.encode()).hexdigest()
        if not hmac.compare_digest(live_hash, plan_hash):
            raise BusyError(f"The proposed plan for {issue_id} changed since it was proposed.")
        options = self.plan_options(issue_id, live_hash)
        target = "tier1" if pause else options.get("dispatchTarget", "tier1")
        preview = body.get("preview", options.get("preview"))
        state_fields = {"preview": preview} if preview is not None else {}
        dispatch_key = DISPATCH_TIER_PREFIX + issue_id
        if target == "coordinator":
            if self.runner.draining:
                raise BusyError("Symphony is holding new work for an update.")
            await self.linear.set_state(issue_id, "In Progress", "started", **state_fields)
            self.runner.clear_setting(dispatch_key)
            self.request_issue_refresh()
            self.runner.chat("system", f"Accepted {issue_id} for coordinator implementation.", repo=repo)
            prompt = (f"The user approved you to implement {issue_id} directly. Read the issue and its approved "
                      "Proposed Plan, then implement it in this repo. Keep the work with the coordinator and "
                      "follow its review requirements.")
            if preview or (preview is None and has_preview_label(issue)):
                prompt += " Record a visual walkthrough and wait for the user's approval before publishing the changes."
            self.queue_for(repo).append({"repo": repo, "issue": issue_id, "images": [], "deferred": False,
                                         "text": prompt + "\n\n" + plan})
            self.runner.wake.set()
            return {"approved": issue_id, "repo": repo, "dispatchTarget": target}
        # Set the dispatch choice and hold before moving to Todo.
        if pause:
            self.runner.set_plan_hold(issue_id, True)
        if target == "tier2":
            self.runner.save_setting(dispatch_key, target)
        else:
            self.runner.clear_setting(dispatch_key)
        try:
            await self.linear.set_state(issue_id, "Todo", "unstarted", **state_fields)
        except (Exception, asyncio.CancelledError):
            if pause:
                self.runner.set_plan_hold(issue_id, False)
            if target == "tier2":
                self.runner.clear_setting(dispatch_key)
            raise
        self.request_issue_refresh()
        if pause:
            self.runner.chat("system", f"Moved {issue_id} to Todo and paused its dispatch.", repo=repo)
            return {"approved": issue_id, "repo": repo, "paused": True}
        self.runner.set_plan_hold(issue_id, False)
        if target == "tier2":
            self.runner.chat("system", f"Moved {issue_id} to Todo for Tier-2 dispatch.", repo=repo)
            return {"approved": issue_id, "repo": repo, "dispatchTarget": target}
        self.runner.chat("system", f"Moved {issue_id} to Todo for automatic Flash dispatch.", repo=repo)
        return {"approved": issue_id, "repo": repo}

    async def _apply_issue_state(self, issue_id, *, state_id=None, state_name=None):
        for row in self.runner.rows("SELECT phase FROM tasks WHERE issue=?", (issue_id,)):
            if row["phase"] in ACTIVE_PHASES:
                raise BusyError(f"Cannot change status of {issue_id} while a worker is {row['phase']}.")
        issue, repo = await self.live_issue(issue_id)
        if state_id is None:
            team = await self.linear.team_context(issue["team"]["id"])
            state_id = resolve_team_state(team, state_name)["id"]
        updated = await self.linear.set_issue_state(issue_id, state_id)
        self.request_issue_refresh()
        return {
            "issue": issue_id,
            "state": updated["state"],
            "updatedAt": updated.get("updatedAt") or "",
            "repo": repo,
        }

    async def update_issue_status(self, body):
        if (not isinstance(body, dict)
                or not isinstance(body.get("issue"), str) or not ISSUE_ID.fullmatch(body["issue"])):
            raise ValueError("Expected an issue identifier and target state.")
        keys = set(body)
        if keys == {"issue", "state"} and isinstance(body["state"], str) and body["state"].strip():
            return await self.set_issue_state(body["issue"], body["state"])
        if keys != {"issue", "stateId"} or not isinstance(body["stateId"], str) or not body["stateId"].strip():
            raise ValueError("Expected an issue identifier and target stateId.")
        return await self._apply_issue_state(body["issue"], state_id=body["stateId"].strip())

    async def set_issue_state(self, issue_id, state_name):
        state_name = state_name.strip()
        if not state_name:
            raise ValueError("state must be a nonempty Linear workflow state name.")
        return await self._apply_issue_state(issue_id, state_name=state_name)

    def resolve_repo(self, project=None, repo=""):
        if repo and repo in self.repos:
            return repo
        if project == "":
            return ""
        target = project if project is not None else self.runner.setting("view")
        found = self.mapped_project(target) if target else None
        if found:
            return found[0]
        return ""

    def active_login(self):
        if (not self.login
                or not self.coordinator.login_pending
                or (self.coordinator.login_process and self.coordinator.login_process.returncode is not None)
                or time.monotonic() >= self.login["expires"]):
            self.login = None
            return None
        return self.login

    def queue_for(self, repo):
        return self.repo_queues.setdefault(repo, deque())

    def any_queued(self):
        return any(bool(queue) for queue in self.repo_queues.values())

    def any_busy(self):
        return bool(self.busy_repos or self.repo_workers or self.coordinator.any_turn())

    def repo_busy(self, repo):
        return bool(
            repo in self.busy_repos
            or repo in self.repo_workers
            or self.coordinator.turn_for(repo)
            or self.repo_queues.get(repo)
        )

    def coordinator_busy(self):
        return bool(self.any_busy() or self.coordinator.accounts_busy() or self.any_queued())

    async def start_antigravity_login(self):
        current = self.active_login()
        if current:
            return current
        result = await self.coordinator.login()
        self.login = {
            "url": result["url"],
            "expires": time.monotonic() + 58,
        }
        return self.login

    def _manual_pause(self):
        mode = self.runner.setting("manual_pause")
        return mode if mode in {"paused", "hard_stopped"} else ""

    def _repo_label(self, repo):
        if not repo:
            return "All repositories"
        projects = self.repos.get(repo) or []
        names = ", ".join(project["name"] for project in projects if project.get("name"))
        return f"{names} ({repo})" if names else repo

    def active_work_summary(self, tasks=None):
        active_repos = sorted(set(self.coordinator.turns) | set(self.busy_repos) | set(self.repo_workers))
        coordinators = [
            {
                "repo": repo,
                "label": self._repo_label(repo),
                "compacting": repo in self.compacting_repos,
            }
            for repo in active_repos
        ]
        all_tasks = self.runner.status() if tasks is None else tasks
        workers = [
            {
                "issue": row.get("issue") or "",
                "repo": row.get("repo") or "",
                "title": row.get("title") or "",
                "phase": row.get("phase") or "",
                "tier": row.get("tier") or "",
            }
            for row in all_tasks
            if row.get("phase") in ACTIVE_PHASES
        ]
        queued_messages = sum(len(queue) for queue in self.repo_queues.values())
        queued_tasks = sum(1 for row in all_tasks if row.get("phase") == "queued")
        return {
            "coordinators": coordinators,
            "workers": workers,
            "queuedMessages": queued_messages,
            "queuedTasks": queued_tasks,
            "activeCount": len(coordinators) + len(workers),
        }

    def last_stop_outcome(self):
        raw = self.runner.setting(LAST_STOP_OUTCOME_KEY)
        if not isinstance(raw, str) or not raw:
            return None
        try:
            parsed = json.loads(raw)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def control_state(self, tasks=None):
        manual = self._manual_pause()
        draining = bool(self.runner.draining)
        holding = bool(manual or draining)
        active_work = self.active_work_summary(tasks=tasks)
        if not holding:
            state = "running"
        elif active_work["activeCount"] > 0 or (draining and self.any_queued()):
            state = "draining"
        elif manual == "hard_stopped":
            state = "hard_stopped"
        else:
            state = "paused"
        return {
            "state": state,
            "manualPause": manual,
            "draining": draining,
            "holding": holding,
            "activeWork": active_work,
            "lastStopOutcome": self.last_stop_outcome(),
        }

    async def pause_symphony(self):
        self.runner.draining = False
        self.runner.set_manual_pause("paused")
        self.runner.save_setting(LAST_STOP_OUTCOME_KEY, "")
        return self.control_state()

    async def resume_symphony(self):
        self.runner.draining = False
        self.runner.set_manual_pause("")
        self.runner.save_setting(LAST_STOP_OUTCOME_KEY, "")
        self.runner.wake.set()
        return self.control_state()

    async def hard_stop_symphony(self):
        self.runner.set_manual_pause("hard_stopped")
        self.runner.draining = False
        failed = []

        agy_result = await self.coordinator.hard_stop_all()
        failed.extend(agy_result["failed"])
        stopped_repos = set(agy_result["coordinators"])

        for repo, task in list(self.repo_workers.items()):
            stopped_repos.add(repo)
            if not task.done():
                task.cancel()
                try:
                    async with asyncio.timeout(5):
                        await task
                except asyncio.CancelledError:
                    pass
                except TimeoutError:
                    failed.append({
                        "kind": "coordinator",
                        "id": self._repo_label(repo),
                        "error": "Coordinator task did not cancel within 5s.",
                    })
                except Exception as error:
                    failed.append({
                        "kind": "coordinator",
                        "id": self._repo_label(repo),
                        "error": str(error) or "Coordinator task stopped with error.",
                    })
            self.repo_workers.pop(repo, None)
            self.busy_repos.discard(repo)
            self.compacting_repos.discard(repo)

        interrupted_coordinators = [
            {"repo": repo, "label": self._repo_label(repo)}
            for repo in sorted(stopped_repos)
        ]

        runner_result = await self.runner.stop_all_active("Hard stopped from Config.")
        failed.extend(runner_result["failed"])

        outcome = {
            "at": int(time.time()),
            "interruptedCoordinators": interrupted_coordinators,
            "interruptedWorkers": runner_result["stopped"],
            "failed": failed,
        }
        self.runner.save_setting(LAST_STOP_OUTCOME_KEY, json.dumps(outcome, ensure_ascii=False))

        parts = ["Symphony hard stopped and paused."]
        if interrupted_coordinators:
            parts.append(f"Interrupted {len(interrupted_coordinators)} coordinator turn(s).")
        if runner_result["stopped"]:
            parts.append(f"Parked {len(runner_result['stopped'])} active task(s) with worktrees and logs preserved.")
        if failed:
            parts.append(f"{len(failed)} item(s) could not be stopped cleanly—see Config for details.")
        if not interrupted_coordinators and not runner_result["stopped"] and not failed:
            parts.append("No active work was running.")
        self.runner.chat("system", " ".join(parts), repo="")
        return self.control_state()

    def appearance_state(self):
        theme = self.runner.setting("appearance_theme", "system")
        syntax_theme = self.runner.setting("appearance_syntax_theme", "neutral")
        return {
            "showTimestamps": self.runner.setting("appearance_timestamps") == "1",
            "theme": theme if theme in APPEARANCE_THEMES else "system",
            "syntaxTheme": syntax_theme if syntax_theme in SYNTAX_THEMES else "neutral",
        }

    async def config_state(self):
        login = self.active_login()
        active_id = self.coordinator.active_account
        return {
            "control": self.control_state(),
            "appearance": self.appearance_state(),
            "autoUpdate": self.runner.auto_update_enabled(),
            "coordinatorSecrets": sorted(self.coordinator.coordinator_secrets),
            "customMcpServers": self.coordinator.custom_mcp_servers,
            "skills": self.coordinator.available_skills(),
            "opencodeGo": {**self.runner.opencode_go_status(), "busy": self.runner.opencode_go_busy()},
            "antigravity": {
                "signedIn": bool(self.coordinator.account),
                "account": dict(self.coordinator.account_info),
                "accounts": self.coordinator.saved_accounts(),
                "login": {"url": login["url"]} if login else None,
                "busy": bool(active_id and self.coordinator.account_busy(active_id)),
            },
        }

    async def update_config(self, body):
        if not isinstance(body, dict) or not isinstance(body.get("action"), str):
            raise ValueError("Unsupported config action.")
        action = body["action"]
        expected_fields = CONFIG_ACTION_FIELDS.get(action)
        if expected_fields is not None and set(body) != expected_fields:
            raise ValueError("Unsupported config fields.")
        if action in {"set_coordinator_secret", "delete_coordinator_secret"}:
            fields = {"action", "name", "value"} if action == "set_coordinator_secret" else {"action", "name"}
            if set(body) != fields or ("value" in body and not isinstance(body["value"], str)):
                raise ValueError("Enter a variable name and a string value to save.")
            self.coordinator.save_coordinator_secret(body["name"], body.get("value"))
        elif action == "set_custom_mcp_servers":
            if set(body) != {"action", "servers"}:
                raise ValueError("Expected a custom MCP server object.")
            self.coordinator.save_custom_servers(body["servers"])
        elif action == "set_opencode_key":
            await self.runner.set_opencode_go_key(body["apiKey"])
            self.runner.wake.set()
        elif action == "clear_opencode_key":
            await self.runner.clear_opencode_go_key()
        elif action == "antigravity_login":
            async with asyncio.timeout(50), self.auth_config_lock:
                await self.start_antigravity_login()
        elif action == "antigravity_complete_login":
            async with asyncio.timeout(50), self.auth_config_lock:
                await self.coordinator.complete_login(body["code"])
                self.login = None
        elif action == "antigravity_cancel_login":
            async with asyncio.timeout(50), self.auth_config_lock:
                await self.coordinator.cancel_login()
                self.login = None
        elif action == "antigravity_logout":
            async with asyncio.timeout(50), self.auth_config_lock:
                await self.coordinator.logout()
                self.login = None
        elif action == "antigravity_select_account":
            async with asyncio.timeout(5), self.auth_config_lock:
                self.coordinator.select_account(body["accountId"])
        elif action == "antigravity_rename_account":
            async with asyncio.timeout(5), self.auth_config_lock:
                self.coordinator.rename_account(body["accountId"], body["name"])
        elif action == "pause_symphony":
            await self.pause_symphony()
        elif action == "resume_symphony":
            await self.resume_symphony()
        elif action == "hard_stop_symphony":
            async with asyncio.timeout(30):
                await self.hard_stop_symphony()
        elif action == "set_appearance":
            allowed = {"action", "showTimestamps", "theme", "syntaxTheme"}
            if not set(body) <= allowed or len(body) < 2:
                raise ValueError("Unsupported config fields.")
            settings = {}
            if "showTimestamps" in body:
                if not isinstance(body["showTimestamps"], bool):
                    raise ValueError("showTimestamps must be a boolean.")
                settings["appearance_timestamps"] = "1" if body["showTimestamps"] else "0"
            if "theme" in body:
                theme = body["theme"]
                if not isinstance(theme, str) or theme not in APPEARANCE_THEMES:
                    raise ValueError("theme must be system, light, or dark.")
                settings["appearance_theme"] = theme
            if "syntaxTheme" in body:
                syntax_theme = body["syntaxTheme"]
                if not isinstance(syntax_theme, str) or syntax_theme not in SYNTAX_THEMES:
                    raise ValueError("syntaxTheme must be neutral, github, or nord.")
                settings["appearance_syntax_theme"] = syntax_theme
            self.runner.save_settings(settings)
        elif action == "set_auto_update":
            if set(body) != {"action", "autoUpdate"} or not isinstance(body["autoUpdate"], bool):
                raise ValueError("Expected an autoUpdate boolean.")
            self.runner.save_setting("auto_update", "1" if body["autoUpdate"] else "0")
            self.update_override = None
            if not body["autoUpdate"] and self.runner.draining:
                await self.set_draining(False)
        else:
            raise ValueError("Unsupported config action.")
        return await self.config_state()

    async def repo_env(self, repo, entries=None):
        if not isinstance(repo, str) or not repo:
            raise ValueError("Select an enrolled repository to edit its .env.")
        async with asyncio.timeout(50):
            if repo not in await self.refresh_projects():
                raise ValueError("Select an enrolled repository to edit its .env.")
            values = await self.runner.repo_env(repo, entries)
        return {"repo": repo, "entries": [{"name": name, "value": value} for name, value in values.items()]}

    async def approve_kubectl(self, body):
        if (not isinstance(body, dict) or body.keys() != {"id", "decision"}
                or not isinstance(body["id"], str) or not re.fullmatch(r"[a-f0-9]{32}", body["id"])
                or body["decision"] not in ("approve", "reject")):
            raise ValueError("Expected a kubectl request ID and an approve or reject decision.")
        return self.coordinator.decide_kubectl(body["id"], body["decision"])

    def show_thinking(self):
        return self.runner.setting("show_thinking") == "1"

    def show_tools(self):
        return self.runner.setting("show_tools", "1") != "0"

    def stream_activity_for(self, repo):
        raw = self.coordinator.activity_for(repo)
        if not raw:
            self.activity_caches.pop(repo, None)
            return []
        key = json.dumps(raw, sort_keys=True, ensure_ascii=False)
        cached_key, cached_items = self.activity_caches.get(repo, ("", []))
        if cached_key != key:
            cached_items = _render_activity_items(raw)
            self.activity_caches[repo] = (key, cached_items)
        return cached_items

    @staticmethod
    def _parse_toggle(argument, current, command_name):
        cleaned = (argument or "").strip().lower()
        if not cleaned:
            return not current
        if cleaned in {"on", "show", "true", "1"}:
            return True
        if cleaned in {"off", "hide", "false", "0"}:
            return False
        raise ValueError(f"Usage: {command_name} [on|off]")

    def _repo_work_state(self, tasks, paused):
        stopped_repos = {
            task["repo"] for task in tasks
            if task["repo"] and (task["phase"] in STOPPED_PHASES or (paused and task["phase"] == "queued"))
        }
        worker_repos = {task["repo"] for task in tasks if task["repo"] and task["phase"] in ACTIVE_PHASES}
        coord_repos = {
            r for r in (set(self.coordinator.turns) | self.compacting_repos | self.busy_repos) if r
        }
        task_issues = {task.get("issue") for task in tasks if task.get("issue")}
        backlog_by_repo = {}
        for proj in self.issue_snapshot or ():
            proj_repo = proj.get("repo") or ""
            if not proj_repo:
                continue
            ids = backlog_by_repo.setdefault(proj_repo, set())
            for issue in proj.get("issues") or ():
                if (issue.get("state") or {}).get("type") == "backlog":
                    ids.add(issue.get("identifier") or "")
        raw_waiting = self.runner.waiting_plan_repos(backlog_by_repo, task_issues) if backlog_by_repo else set()
        waiting_repos = raw_waiting if isinstance(raw_waiting, set) else set()
        waiting_repos.update(task["repo"] for task in tasks if task["repo"] and task["phase"] == "preview")
        pending_kubectl = [
            (repo, card["id"])
            for repo, (card, *_) in self.coordinator.kubectl_active.items()
            if repo and card["status"] == "pending"
        ]
        waiting_repos.update(repo for repo, _ in pending_kubectl)
        repo_attention = {}
        for row in self.runner.rows("""SELECT repo, MAX(id) AS id FROM coordinator_turns
                                      WHERE repo<>'' AND status<>'cancelled' GROUP BY repo"""):
            repo_attention[row["repo"]] = [f"turn:{row['id']}"]
        for task in tasks:
            if task["repo"] and task["phase"] in (*STOPPED_PHASES, "preview"):
                repo_attention.setdefault(task["repo"], []).append(
                    f"{task['phase']}:{task['issue']}:{task.get('attempts', 0)}:{task.get('preview_revision', '')}")
        for repo, card_id in pending_kubectl:
            repo_attention.setdefault(repo, []).append(f"approval:{card_id}")
        work_by_repo = {}
        repo_work_detail = {}
        for r in sorted(stopped_repos | worker_repos | coord_repos | waiting_repos):
            w_worker = r in worker_repos
            w_coord = r in coord_repos
            w_stopped = r in stopped_repos
            w_waiting = r in waiting_repos
            repo_work_detail[r] = {
                "worker": w_worker,
                "coordinator": w_coord,
                "stopped": w_stopped,
                "waiting": w_waiting,
            }
            if w_worker or w_coord:
                work_by_repo[r] = "working"
            elif w_stopped:
                work_by_repo[r] = "stopped"
            elif w_waiting:
                work_by_repo[r] = "waiting"
        return work_by_repo, repo_work_detail, repo_attention

    async def state(self, after, issue_revision="", project=None, repo=""):
        active_login = self.active_login()
        login = {"url": active_login["url"]} if active_login else None
        active_repo = self.resolve_repo(project, repo)
        rows = self.runner.rows(
            "SELECT * FROM chat WHERE id > ? AND repo = ? ORDER BY id LIMIT 200",
            (after, active_repo),
        )
        repo_roots = {name: self.runner.repo_dir(name) for name in self.repos}
        messages = [chat_message(row, repo_roots) for row in rows]
        text = self.coordinator.stream_for(active_repo)
        cached_text, cached_html = self.stream_caches.get(active_repo, ("", ""))
        if cached_text != text:
            cached_html = coordinator_markdown(text, repo_roots) if text else ""
            self.stream_caches[active_repo] = (text, cached_html)
        stream_activity = self.stream_activity_for(active_repo)
        raw_buttons = self.runner.repo_buttons(active_repo) if active_repo else []
        raw_diagram = self.runner.diagram(active_repo) if active_repo else None
        tasks = self.runner.status()
        paused = self.runner.setting("paused")
        work_by_repo, repo_work_detail, repo_attention = self._repo_work_state(tasks, paused)
        repo_queue = self.repo_queues.get(active_repo, ())
        if active_repo in self.compacting_repos:
            compacting = "running"
        elif any(entry["text"] == "/compact" for entry in repo_queue):
            compacting = "queued"
        else:
            compacting = ""
        state = {
            "messages": messages,
            "kubectlApprovals": [dict(card) for card in self.coordinator.kubectl_cards.get(active_repo, ())],
            "queuedMessages": [_queued_message_payload(entry) for entry in repo_queue if entry["deferred"]],
            "busy": bool(active_repo in self.busy_repos or self.coordinator.turn_for(active_repo)),
            "canInterrupt": bool(self.coordinator.turn_for(active_repo)),
            "stream": text,
            "streamHtml": cached_html,
            "streamActivity": stream_activity,
            "showThinking": self.show_thinking(),
            "showTools": self.show_tools(),
            "tasks": tasks,
            "heldIssues": self.runner.held_plans(),
            "workByRepo": work_by_repo,
            "repoWorkDetail": repo_work_detail,
            "repoAttention": repo_attention,
            "appearance": self.appearance_state(),
            "signedIn": bool(self.coordinator.account),
            "login": login,
            "paused": paused,
            "view": self.runner.setting("view"),
            "repo": active_repo,
            "repoActivity": self.runner.repo_chat_latest(),
            "buttons": raw_buttons if isinstance(raw_buttons, list) else [],
            "diagram": raw_diagram if isinstance(raw_diagram, dict) else None,
            "coordinator": self.coordinator.status(active_repo),
            "issueError": self.issue_error,
            "compacting": compacting,
            "updateAvailable": self.updates.available,
            "updateBuilding": self.updates.building,
            "updateState": self.updates.state,
            "update": self.updates.details(),
            "autoUpdate": self.runner.auto_update_enabled(),
            "updateAllowed": self.update_allowed(),
            "draining": self.runner.draining,
            "control": self.control_state(tasks=tasks),
            "version": self.version,
            "usageAlert": self.coordinator.usage_alert(),
        }
        if self.issue_snapshot is not None and issue_revision != self.issue_revision:
            state.update(projects=self.issue_snapshot, issueRevision=self.issue_revision)
        return state

    async def idle(self):
        if self.any_busy() or self.any_queued() or self.active_intakes > 0:
            return False
        tasks = self.runner.status()
        if any(task["phase"] in ACTIVE_PHASES for task in tasks):
            return False
        if self.runner.draining and any(task["phase"] in DRAINING_PHASES for task in tasks):
            return False
        return True

    async def submit_intake(self, body):
        if not isinstance(body, dict) or not set(body) <= {"text", "project", "sessionId", "question"}:
            raise ValueError("Expected JSON with text and optional project, sessionId, or question.")
        raw_text = body.get("text")
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValueError("Enter dictated text to file in Linear.")
        text = raw_text.strip()
        if len(text) > INTAKE_TEXT_LIMIT:
            raise ValueError(f"Dictated text exceeds {INTAKE_TEXT_LIMIT:,} characters.")
        project = body.get("project")
        if project is not None:
            if not isinstance(project, str) or len(project.strip()) > 200:
                raise ValueError("Project hint must be a short string.")
            project = project.strip() or None
        session_id = body.get("sessionId")
        if session_id is not None:
            if not isinstance(session_id, str) or not INTAKE_SESSION_ID_RE.fullmatch(session_id.strip()):
                raise ValueError("sessionId must be a valid OpenCode session identifier.")
            session_id = session_id.strip()
        question = body.get("question")
        if question is not None:
            if not isinstance(question, str) or len(question.strip()) > 2000:
                raise ValueError("question must be a short string.")
            question = question.strip() or None
        self.active_intakes += 1
        try:
            result = await self.intake.submit(
                text, project=project, session_id=session_id, question=question,
            )
        finally:
            self.active_intakes -= 1
        if result.get("issues"):
            self.request_issue_refresh()
        return result

    async def repo_file(self, repo, path):
        if repo not in self.repos:
            raise ValueError("Select an enrolled repository.")
        return await asyncio.to_thread(read_repo_file, self.runner.repo_dir(repo), path,
                                       data_root=self.runner.directory)

    async def metrics(self):
        return render_metrics(self)

    def saved_message(self, message_id):
        row = self.runner.rows("SELECT * FROM chat WHERE id=?", (message_id,))[0]
        return chat_message(row)

    async def submit(self, body):
        text = body.get("text", "")
        project = body.get("project") or ""
        if not isinstance(text, str) or not isinstance(project, str):
            raise ValueError("Enter a message.")
        text = text.strip()
        if len(text) > TEXT_LIMIT:
            raise ValueError(f"Messages must be at most {TEXT_LIMIT:,} characters.")
        images = decode_chat_images(body.get("images"))
        if not text and not images:
            raise ValueError("Enter a message.")
        if images and text.startswith("/"):
            raise ValueError("Images cannot be sent with slash commands.")
        found = self.mapped_project(project) if project else None
        if text == "/interrupt":
            repo = found[0] if found else self.coordinator.active_repo()
            await self.coordinator.interrupt(repo)
            message_id = self.runner.chat("user", text, repo=repo)
            return {"message": self.saved_message(message_id)}
        if project and not found:
            raise ValueError("The selected project is unavailable. Refresh the project list.")
        repo = found[0] if found else ""
        command, _, argument = text.partition(" ")
        if command in {"/thinking", "/show-thinking", "/show-tools"}:
            if command in {"/thinking", "/show-thinking"}:
                enabled = self._parse_toggle(argument, self.show_thinking(), command)
                self.runner.save_setting("show_thinking", "1" if enabled else "")
                notice = f"Thinking output is now {'on' if enabled else 'off'}."
            else:
                enabled = self._parse_toggle(argument, self.show_tools(), command)
                self.runner.save_setting("show_tools", "1" if enabled else "0")
                notice = f"Tool activity is now {'on' if enabled else 'off'}."
            message_id = self.runner.chat("user", text, repo=repo)
            notice_id = self.runner.chat("system", notice, repo=repo)
            return {
                "message": self.saved_message(message_id),
                "reply": self.saved_message(notice_id),
                "showThinking": self.show_thinking(),
                "showTools": self.show_tools(),
            }
        if self.runner.draining:
            raise BusyError("Symphony is holding new work for an update. Try again after the update or cancel the hold.")
        if project != self.runner.setting("view"):
            self.runner.save_setting("view", project)
        attachments = self.save_chat_images(images)
        queue = self.queue_for(repo)
        deferred = bool(self.repo_busy(repo) or self._manual_pause())
        entry = {
            "id": None,
            "repo": repo,
            "project": project,
            "text": text,
            "message": text,
            "images": attachments,
            "deferred": deferred,
        }
        if deferred:
            self.queued_seq += 1
            entry["id"] = self.queued_seq
            queue.append(entry)
            self.runner.wake.set()
            return {"queued": _queued_message_payload(entry)}
        try:
            message_id = self.runner.chat("user", text, attachments, repo=repo)
        except Exception:
            self.remove_chat_images(attachments)
            raise
        queue.append(entry)
        self.runner.wake.set()
        return {"message": self.saved_message(message_id)}

    async def edit_queued_message(self, body):
        if not isinstance(body, dict):
            raise ValueError("Expected a queued message update.")
        queued_id = body.get("id")
        text = body.get("text")
        action = body.get("action", "edit")
        if isinstance(queued_id, bool) or not isinstance(queued_id, int) or queued_id <= 0:
            raise ValueError("Expected a valid queued message ID.")
        if action == "edit":
            if not isinstance(text, str):
                raise ValueError("Enter a message.")
            text = text.strip()
            if not text:
                raise ValueError("Queued message cannot be empty.")
            if len(text) > TEXT_LIMIT:
                raise ValueError(f"Messages must be at most {TEXT_LIMIT:,} characters.")
        elif action != "cancel":
            raise ValueError("Unknown queued message action.")
        for queue in self.repo_queues.values():
            for entry in queue:
                if not entry.get("deferred") or entry.get("id") != queued_id:
                    continue
                if action == "cancel":
                    queue.remove(entry)
                    self.remove_chat_images(entry["images"])
                    return {"canceled": queued_id}
                if entry.get("images") and text.startswith("/"):
                    raise ValueError("Images cannot be sent with slash commands.")
                entry["text"] = text
                entry["message"] = text
                return {"queued": _queued_message_payload(entry)}
        raise BusyError("That queued message has already started or is no longer queued.")

    async def summarize_chat_context(self, body):
        if not isinstance(body, dict):
            raise ValueError("Expected a summarize request.")
        project = body.get("project")
        if project is not None and not isinstance(project, str):
            raise ValueError("Expected a project string.")
        if project and not self.mapped_project(project):
            raise ValueError("The selected project is unavailable. Refresh the project list.")
        repo = self.resolve_repo(project)
        explicit_range = "startId" in body or "endId" in body
        if explicit_range:
            start_id, end_id = body.get("startId"), body.get("endId")
            if (type(start_id) is not int or type(end_id) is not int
                    or not 0 < start_id <= end_id < 2**63):
                raise ValueError("Expected a valid previous session range.")
            key = repo, start_id, end_id
        else:
            key = self.runner.chat_summary_range(repo)
            if not key:
                raise ValueError("No chat messages to summarize.")
        summary = self.runner.cached_chat_summary(key)
        if summary is None:
            if explicit_range and not self.runner.valid_chat_summary_range(key):
                raise ValueError("The range must contain messages from one session in this repository.")
            summary = await asyncio.shield(self.runner.start_chat_summary(key))
        return {**summary, "repo": repo, "endId": key[2]}

    async def checkout_cwd(self, repo):
        if not repo:
            return self.runner.directory
        return await self.runner.checkout(repo, refresh=not self.coordinator.turn_for(repo))

    async def context(self, repo):
        cwd = await self.checkout_cwd(repo)
        defaults, repo_rules, rules_hash = rules_state(cwd)
        context = []
        compacted = repo in self.coordinator.compacted_repos
        if self.coordinator.injected_rules.get(repo) != rules_hash:
            if defaults.strip():
                context.append("Global AGENTS.md defaults:\n" + defaults)
            if repo_rules:
                context.append("Active repository AGENTS.md:\n" + repo_rules)
        if compacted:
            context.append("Context was compacted. Call worker_status for live task state.")
        self.pending_rules[repo] = rules_hash
        return cwd, "\n\n".join(context)

    async def respond(self, repo, message, issues=(), attachments=()):
        self.pending_rules.pop(repo, None)
        cwd, context = await self.context(repo)
        rules_hash = self.pending_rules.pop(repo, None)
        text = f"{message}\n\n--- Current Symphony context ---\n{context}" if context else message
        attributed = list(dict.fromkeys(issues))
        started = time.time()
        open_turns = [(issue, self.runner.record_execution(
            issue, "coordinator", started=started, detail="Coordinator turn started.",
            data={"issues": attributed},
        )) for issue in attributed]
        detail = "Coordinator turn finished."
        status = "failed"
        try:
            outcome = await self.coordinator.respond(repo, text, cwd, attachments)
            status = outcome if isinstance(outcome, str) and outcome else "completed"
        except (OSError, RuntimeError, TimeoutError, ValueError) as error:
            detail = f"Coordinator turn failed: {error}"
            raise
        except asyncio.CancelledError:
            status = "cancelled"
            detail = "Coordinator turn cancelled."
            raise
        else:
            if rules_hash is not None:
                self.coordinator.injected_rules[repo] = rules_hash
            self.coordinator.compacted_repos.discard(repo)
            return outcome
        finally:
            ended = time.time()
            model = self.coordinator.current_model() or "unknown"
            self.runner.record_coordinator_turn(repo, model, started=started, ended=ended, status=status)
            tokens = self.coordinator.consume_turn_tokens(repo)
            if tokens:
                self.runner.record_token_usage(
                    "coordinator", repo, model,
                    input_tokens=tokens.get("input_tokens"),
                    output_tokens=tokens.get("output_tokens"),
                    total_tokens=tokens.get("total_tokens"),
                    cost_usd=None,
                    recorded=ended,
                )
            for _, execution_id in open_turns:
                self.runner.close_execution(execution_id, ended=ended, detail=detail)

    async def handle(self, repo, text, message, attachments=(), project=""):
        command, _, argument = text.partition(" ")
        if attachments and command.startswith("/"):
            raise ValueError("Images cannot be sent with slash commands.")
        if command == "/login":
            await self.start_antigravity_login()
        elif command in {"/run", "/preview"}:
            if not repo:
                raise ValueError("Select a project before running a task.")
            task_prompt = argument.strip()
            if not task_prompt:
                raise ValueError(f"Enter a task after {command}.")
            await self.create_and_queue_task(
                repo, task_prompt, preview=(command == "/preview"), project_id=project,
            )
        elif command == "/stats":
            self.runner.chat("system", self.runner.stats(), repo=repo)
        elif command == "/new":
            await self.coordinator.new_session(repo)
            self.runner.record_session_reset(repo, reason="manual")
        elif command == "/compact":
            self.compacting_repos.add(repo)
            try:
                cwd = await self.checkout_cwd(repo)
                await self.coordinator.compact(repo, cwd)
            finally:
                self.compacting_repos.discard(repo)
        elif command == "/status":
            status = self.coordinator.status(repo)
            usage = [status["model"] or "Antigravity (signed out)"]
            usage.extend(f"{label} {status['rateLimits'][label]['left']}% left"
                         for label in ("5h", "weekly") if label in status["rateLimits"])
            summary = [
                f"{task['issue']} · {task['phase']}" + (f" ({task['tier']})" if task.get("tier") else "")
                for task in self.runner.status()
            ]
            self.runner.chat("system", "\n".join(filter(None, [
                " · ".join(filter(None, usage)), "\n".join(summary) or "No active or queued work.",
            ])), repo=repo)
        elif command == "/mcp":
            sections = ["Symphony tools (via MCP):"]
            for tool_name, (description, params) in TOOL_SPECS.items():
                sections.append(f"- {tool_name}({', '.join(params)}) — {description}")
            servers = await self.coordinator.mcp_servers()
            if servers:
                sections.append("\nConfigured MCP servers:")
                for server in servers:
                    sections.append(f"- {server['name']} [{server['authStatus']}]")
            self.runner.chat("system", "\n".join(sections), repo=repo)
        elif command == "/model":
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", argument):
                raise ValueError("Enter a model ID after /model.")
            self.runner.save_setting("model", argument)
            self.runner.chat("system", f"Model set to {argument}.", repo=repo)
        elif command == "/continue":
            self.runner.save_setting("paused", "")
            self.runner.chat("system", "Automatic dispatch resumed.", repo=repo)
            self.runner.wake.set()
        elif command == "/retry":
            self.runner.retry(argument)
        elif command.startswith("/"):
            raise ValueError(
                "Available commands: /run, /preview, /stats, /login, /new, /compact, /status, /mcp, /model, "
                "/thinking, /show-thinking, /show-tools, /interrupt, /continue, /retry."
            )
        else:
            await self.respond(repo, message, (), attachments)

    async def _drain_repo(self, repo):
        self.busy_repos.add(repo)
        try:
            while True:
                if self._manual_pause():
                    break
                queue = self.repo_queues.get(repo)
                if not queue:
                    self.repo_queues.pop(repo, None)
                    break
                entry = queue.popleft()
                try:
                    if entry["deferred"]:
                        self.runner.chat("user", entry["message"], entry["images"], repo=entry["repo"])
                    if entry.get("issue"):
                        await self.respond(repo, entry["text"], (entry["issue"],))
                    else:
                        await self.handle(entry["repo"], entry["text"], entry["message"],
                                          entry["images"], project=entry.get("project") or "")
                except (ValueError, RuntimeError, OSError, TimeoutError) as error:
                    if is_usage_error(error):
                        posted = self.coordinator.record_usage_error(str(error), repo=entry["repo"])
                        if not posted:
                            self.runner.chat("system", str(error) or "Antigravity usage limit reached.", repo=entry["repo"])
                    else:
                        self.runner.chat("system", str(error) or "The request timed out.", repo=entry["repo"])
        finally:
            self.busy_repos.discard(repo)
            self.repo_workers.pop(repo, None)
            if self.repo_queues.get(repo) and not self._manual_pause():
                self.runner.wake.set()

    async def pump(self):
        while True:
            await self.runner.wake.wait()
            self.runner.wake.clear()
            self.runner.start_preview_cleanup()
            if not self._manual_pause():
                if not self.runner.draining:
                    for row in self.runner.rows("""SELECT e.issue,e.detail,t.repo FROM events e JOIN tasks t ON t.issue=e.issue
                            WHERE e.delivered=0 AND e.phase='parked' AND t.phase='parked' AND t.trigger='timeout'"""):
                        self.queue_for(row["repo"]).append({"repo": row["repo"], "issue": row["issue"],
                            "images": [], "deferred": False, "text": f"Worker timeout for {row['issue']}.\n\n{row['detail']}"})
                        self.runner.acknowledge_events(row["issue"])
                for repo, queue in list(self.repo_queues.items()):
                    if queue and repo not in self.repo_workers:
                        task = asyncio.create_task(self._drain_repo(repo))
                        self.repo_workers[repo] = task
                        self.runner.jobs.add(task)
                        task.add_done_callback(self.runner.jobs.discard)
            if not self.runner.is_holding_dispatch():
                await self.runner.dispatch_queued()

    async def start(self):
        self.runner.recover()
        self.coordinator.reconcile_stale_threads()
        self.runner.job(self.poll_issues())
        self.runner.job(self.check_updates())
        try:
            await self.coordinator.connect()
        except (OSError, RuntimeError, TimeoutError) as error:
            self.runner.chat("system", str(error) or "Antigravity initialization failed.")
        self.runner.job(self.coordinator.poll_status())
        self.runner.wake.set()


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *_):
        pass

    def json_response(self, value, status=200, *, cache_control="no-store"):
        self.respond(json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8", status,
                     cache_control=cache_control)

    def respond(self, data, content_type, status=200, *, cache_control="no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        with suppress(BrokenPipeError, ConnectionResetError):
            self.end_headers()
            self.wfile.write(data)

    def run_async(self, task, timeout=55):
        future = asyncio.run_coroutine_threadsafe(task, self.server.loop)
        try:
            return future.result(timeout=timeout)
        except RequestTimeout:
            future.cancel()
            raise ValueError("The request timed out.") from None

    def linear_asset(self, url):
        with open_asset(self.server.app.linear.token, url, self.headers.get("Range")) as response:
            self.send_response(response.status)
            for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition"):
                if value := response.headers.get(name):
                    self.send_header(name, value)
            self.send_header("Cache-Control", "private, max-age=300")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'")
            try:
                self.end_headers()
                shutil.copyfileobj(response, self.wfile)
            except OSError:
                self.close_connection = True

    def serve_preview_video(self, issue, revision):
        try:
            stream, size = self.run_async(self.server.app.preview_video(issue, revision), timeout=5)
        except (OSError, ValueError):
            self.json_response({"error": "Walkthrough not found."}, 404)
            return
        with stream:
            header = self.headers.get("Range")
            try:
                start, end = byte_range(header, size) if header is not None else (0, size - 1)
            except ValueError:
                self.send_response(416)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206 if header is not None else 200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", "video/webm")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
            if header is not None:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            try:
                self.connection.settimeout(15)
                self.end_headers()
                stream.seek(start)
                remaining = end - start + 1
                while remaining:
                    chunk = stream.read(min(remaining, 64 * 1024))
                    if not chunk:
                        self.close_connection = True
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except OSError:
                self.close_connection = True

    def do_GET(self):
        url = urlsplit(self.path)
        params = parse_qs(url.query, keep_blank_values=True)
        app = self.server.app
        try:
            if url.path in STATIC:
                name, content_type = STATIC[url.path]
                self.respond((WEB / name).read_bytes(), content_type)
                return
            if url.path == "/mermaid.min.js":
                mermaid = WEB / "mermaid.min.js"
                if mermaid.is_file():
                    self.respond(mermaid.read_bytes(), "application/javascript; charset=utf-8")
                else:
                    self.json_response({"error": "Mermaid library is unavailable."}, 404)
                return
            if url.path == "/healthz":
                self.json_response({"status": "ok"})
            elif url.path == "/api/state":
                after = int(params.get("after", ["0"])[0])
                self.json_response(self.run_async(app.state(
                    after,
                    params.get("issues", [""])[0],
                    project=params["project"][0] if "project" in params else None,
                    repo=params.get("repo", [""])[0],
                )))
            elif url.path == "/api/issue":
                issue = self.run_async(issue_details(app.linear, params.get("id", [""])[0]))
                cache_control = "private, max-age=60"
                if params.get("updated") == [issue["updatedAt"]]:
                    cache_control = "private, max-age=31536000, immutable"
                self.json_response(issue, cache_control=cache_control)
            elif url.path == "/api/execution":
                self.json_response(self.run_async(app.execution(params.get("id", [""])[0])))
            elif url.path == "/api/preview-video":
                self.serve_preview_video(params.get("id", [""])[0], params.get("revision", [""])[0])
            elif url.path == "/api/agents":
                content = shared_agents()
                self.json_response({"content": content, "html": markdown(content)})
            elif url.path == "/api/config":
                self.json_response(self.run_async(app.config_state()))
            elif url.path == "/api/repo-env":
                try:
                    repo = params.get("repo", [])
                    if len(repo) != 1:
                        raise ValueError("Select an enrolled repository to edit its .env.")
                    self.json_response(self.run_async(app.repo_env(repo[0])))
                except (OSError, RuntimeError, ValueError) as error:
                    self.json_response({"error": str(error) or "Could not read .env."}, 400)
            elif url.path == "/api/repo-file":
                if not self.valid_origin() or self.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
                    self.json_response({"error": "Use the same Symphony origin."}, 403)
                    return
                try:
                    repo, = params.get("repo", [])
                    path, = params.get("path", [])
                    self.json_response(self.run_async(app.repo_file(repo, path), timeout=10))
                except (ValueError, RuntimeError, OSError) as error:
                    self.json_response({"error": str(error) or "Could not preview this file."}, 400)
            elif url.path == "/api/linear-asset":
                self.linear_asset(params.get("url", [""])[0])
            elif url.path == "/api/chat-image":
                try:
                    data, content_type = app.chat_image(params.get("name", [""])[0])
                except (ValueError, OSError):
                    self.json_response({"error": "Image not found."}, 404)
                    return
                self.respond(data, content_type, cache_control="private, max-age=31536000, immutable")
            else:
                self.json_response({"error": "Page not found."}, 404)
        except (ValueError, RuntimeError, OSError) as error:
            self.json_response({"error": str(error)}, 503)

    def valid_origin(self):
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        parsed = urlsplit(origin)
        host = self.headers.get("Host") or ""
        return parsed.scheme in {"http", "https"} and bool(host) and parsed.netloc == host and parsed.path in {"", "/"}

    def _handle_internal_tool(self):
        auth = self.headers.get("Authorization") or ""
        expected = f"Bearer {self.server.app.internal_token}"
        if not self.server.app.internal_token or not hmac.compare_digest(auth, expected):
            self.json_response({"error": "Unauthorized."}, 401)
            return
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= TOOL_BODY_LIMIT:
                raise ValueError("Tool request is too large.")
            raw = self.rfile.read(length)
            body = json.loads(raw)
            if len(raw) != length or not isinstance(body, dict):
                raise ValueError("Expected a complete tool request.")
            name = body.get("name")
            arguments = body.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(arguments, dict):
                raise ValueError("Expected tool name and arguments object.")
            if name == "kubectl":
                result = self.run_async(self.server.app.tool(
                    name, arguments, turn_id=self.headers.get("X-Symphony-Turn", "")
                ), timeout=KUBECTL_BRIDGE_SECONDS)
            else:
                result = self.run_async(self.server.app.tool(name, arguments))
            text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            self.json_response({"ok": True, "text": text})
        except (KeyError, TypeError, ValueError, RuntimeError, OSError) as error:
            self.json_response({"ok": False, "text": str(error) or "Tool call failed."})

    def do_POST(self):
        if self.path == "/internal/tool":
            self._handle_internal_tool()
            return
        limits = {
            "/api/chat": BODY_LIMIT,
            "/api/chat/queued": BODY_LIMIT,
            "/api/chat/summarize": APPROVE_BODY_LIMIT,
            "/api/drain": DRAIN_BODY_LIMIT,
            "/api/config": CONFIG_BODY_LIMIT,
            "/api/approve": APPROVE_BODY_LIMIT,
            "/api/issue-status": APPROVE_BODY_LIMIT,
            "/api/preview": PREVIEW_BODY_LIMIT,
            "/api/repo-env": REPO_ENV_BODY_LIMIT,
            "/api/kubectl-approval": APPROVE_BODY_LIMIT,
            "/api/intake": INTAKE_BODY_LIMIT,
        }
        limit = limits.get(self.path)
        if limit is None:
            self.json_response({"error": "Page not found."}, 404)
            return
        if self.path == "/api/intake":
            intake_token = (os.environ.get("SYMPHONY_INTAKE_TOKEN") or "").strip()
            auth_header = (self.headers.get("Authorization") or "").strip()
            token_ok = bool(intake_token) and hmac.compare_digest(auth_header, f"Bearer {intake_token}")
            if intake_token and not token_ok:
                self.json_response({"error": "Unauthorized."}, 401)
                return
            sec_fetch = self.headers.get("Sec-Fetch-Site")
            if (self.headers.get_content_type() != "application/json"
                    or (not token_ok and self.headers.get("X-Symphony") != "1")
                    or (sec_fetch not in (None, "", "none", "same-origin"))
                    or not self.valid_origin()):
                self.json_response({"error": "Same-origin or authenticated intake requests only."}, 403)
                return
        elif (self.headers.get("X-Symphony") != "1" or self.headers.get_content_type() != "application/json"
                or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
                or not self.valid_origin()):
            self.json_response({"error": "Same-origin requests only."}, 403)
            return
        app = self.server.app
        try:
            if self.headers.get("Transfer-Encoding") is not None:
                raise ValueError("Transfer-Encoding is not supported.")
            length = int(self.headers["Content-Length"])
            if not 0 < length <= limit:
                error = "Message is too large." if self.path in {"/api/chat", "/api/chat/queued"} else "Request is too large."
                raise ValueError(error)
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("Request body is incomplete.")
            try:
                body = json.loads(raw)
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ValueError("Invalid JSON request.") from None
            if self.path == "/api/drain":
                if (not isinstance(body, dict) or len(body) != 1
                        or not set(body) <= {"draining", "updateAllowed"}
                        or not isinstance(next(iter(body.values())), bool)):
                    raise ValueError("Expected a draining or updateAllowed boolean.")
                if "draining" in body:
                    self.json_response(self.run_async(app.set_draining(body["draining"])))
                else:
                    self.json_response(self.run_async(app.set_update_allowed(body["updateAllowed"])))
                return
            if self.path == "/api/config":
                self.json_response(self.run_async(app.update_config(body)))
                return
            if self.path == "/api/repo-env":
                if (not isinstance(body, dict) or body.keys() != {"repo", "entries"}
                        or not isinstance(body["entries"], list)):
                    raise ValueError("Expected a repository and a list of .env entries.")
                self.json_response(self.run_async(app.repo_env(body["repo"], body["entries"])))
                return
            if self.path == "/api/kubectl-approval":
                self.json_response(self.run_async(app.approve_kubectl(body)))
                return
            if self.path == "/api/approve":
                self.json_response(self.run_async(app.approve_plan(body)))
                return
            if self.path == "/api/preview":
                self.json_response(self.run_async(app.preview_action(body)), 202)
                return
            if self.path == "/api/issue-status":
                self.json_response(self.run_async(app.update_issue_status(body)))
                return
            if self.path == "/api/chat/queued":
                self.json_response(self.run_async(app.edit_queued_message(body)))
                return
            if self.path == "/api/chat/summarize":
                self.json_response(self.run_async(app.summarize_chat_context(body), timeout=120))
                return
            if self.path == "/api/intake":
                self.json_response(self.run_async(app.submit_intake(body), timeout=240))
                return
            if not isinstance(body, dict):
                raise ValueError("Expected a chat message.")
            self.json_response(self.run_async(app.submit(body)), 202)
        except BusyError as error:
            self.json_response({"error": str(error)}, 409)
        except (TypeError, ValueError, RuntimeError, OSError) as error:
            self.json_response({"error": str(error)}, 400)


class IdleHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _run(self, task):
        try:
            future = asyncio.run_coroutine_threadsafe(task, self.server.loop)
        except RuntimeError:
            task.close()
            raise
        try:
            return future.result(timeout=5)
        except RequestTimeout:
            future.cancel()
            raise

    def do_GET(self):
        path = urlsplit(self.path).path
        content_type = "application/json; charset=utf-8"
        if path == "/idle":
            try:
                body, status = json.dumps(self._run(self.server.app.update_gate())).encode(), 200
            except (RequestTimeout, RuntimeError, OSError):
                body, status = b'{"error":"Unavailable."}', 503
        elif path == "/metrics":
            try:
                text = self._run(self.server.app.metrics())
                body, content_type, status = text.encode("utf-8"), "text/plain; version=0.0.4; charset=utf-8", 200
            except (RequestTimeout, RuntimeError, OSError, sqlite3.Error, ValueError, TypeError):
                body, status = b'{"error":"Unavailable."}', 503
        else:
            body, status = b'{"error":"Not found."}', 404
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        with suppress(BrokenPipeError, ConnectionResetError):
            self.end_headers()
            self.wfile.write(body)


class WebhookHandler(BaseHTTPRequestHandler):
    timeout = WEBHOOK_READ_SECONDS

    def log_message(self, *_):
        pass

    def reply(self, status, message):
        body = json.dumps({("status" if status < 400 else "error"): message}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        with suppress(BrokenPipeError, ConnectionResetError):
            self.end_headers()
            self.wfile.write(body)

    def is_valid_webhook_path(self):
        app = self.server.app
        if not app.webhook_secret or not app.webhook_path_token:
            return False
        expected = f"/webhooks/linear/{app.webhook_path_token}"
        return hmac.compare_digest(urlsplit(self.path).path, expected)

    def webhook_rate_limited(self):
        app = self.server.app
        now = time.monotonic()
        cutoff = now - WEBHOOK_RATE_WINDOW_SECONDS
        with app.webhook_lock:
            while app.webhook_hits and app.webhook_hits[0] <= cutoff:
                app.webhook_hits.popleft()
            if len(app.webhook_hits) >= WEBHOOK_RATE_LIMIT:
                return True
            app.webhook_hits.append(now)
            return False

    def record_webhook_delivery(self, key):
        app = self.server.app
        now = time.monotonic()
        cutoff = now - 2 * (WEBHOOK_CLOCK_SKEW_MS / 1000)
        with app.webhook_lock:
            stale = [item for item, seen in app.webhook_seen.items() if seen <= cutoff]
            for item in stale:
                del app.webhook_seen[item]
            if key in app.webhook_seen:
                return False
            while len(app.webhook_seen) >= WEBHOOK_REPLAY_MAX:
                oldest = next(iter(app.webhook_seen))
                del app.webhook_seen[oldest]
            app.webhook_seen[key] = now
            return True

    def unsupported(self):
        if not self.is_valid_webhook_path():
            self.reply(404, "Not found.")
            return
        self.reply(405, "Method not allowed.")

    do_GET = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = unsupported
    do_TRACE = do_CONNECT = unsupported

    def do_POST(self):
        if not self.is_valid_webhook_path():
            self.reply(404, "Not found.")
            return
        if self.webhook_rate_limited():
            self.reply(429, "Too many requests.")
            return
        if self.headers.get("Transfer-Encoding"):
            self.reply(400, "Transfer-Encoding is not supported.")
            return
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self.reply(415, "Content-Type must be application/json.")
            return
        app = self.server.app
        try:
            length = int(self.headers["Content-Length"])
        except (KeyError, TypeError, ValueError):
            self.reply(411, "Content-Length is required.")
            return
        if length <= 0:
            self.reply(400, "A webhook body is required.")
            return
        if length > WEBHOOK_BODY_LIMIT:
            self.reply(413, "Webhook body is too large.")
            return
        try:
            body = self.rfile.read(length)
        except (TimeoutError, OSError):
            self.reply(408, "Webhook body timed out.")
            return
        if len(body) != length:
            self.reply(400, "Webhook body is incomplete.")
            return
        signature = (self.headers.get("Linear-Signature") or "").strip()
        expected = hmac.new(app.webhook_secret.encode(), body, hashlib.sha256).digest()
        try:
            provided = bytes.fromhex(signature) if len(signature) == 64 else b""
        except ValueError:
            provided = b""
        if not provided or not hmac.compare_digest(provided, expected):
            self.reply(401, "Invalid webhook signature.")
            return
        try:
            payload = json.loads(body.decode("utf-8"), parse_constant=_reject_json_constant)
        except (UnicodeDecodeError, ValueError):
            self.reply(400, "Invalid webhook payload.")
            return
        if not valid_webhook(payload):
            self.reply(400, "Unsupported webhook payload.")
            return
        delivery = (self.headers.get("Linear-Delivery") or "").strip() or hashlib.sha256(body).hexdigest()
        if not self.record_webhook_delivery(delivery):
            self.reply(200, "duplicate")
            return
        self.server.loop.call_soon_threadsafe(
            app.request_issue_refresh, payload["type"] == "Project")
        self.reply(200, "ok")


async def serve():
    os.umask(0o077)
    root = Path(os.environ.get("SYMPHONY_DATA", "/data")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    Path.home().mkdir(parents=True, exist_ok=True)
    exit_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, exit_event.set)
    with ((root / ".symphony.lock").open("w") as lock,
          ThreadingHTTPServer(("127.0.0.1", 8080), Handler) as http,
          ThreadingHTTPServer(("0.0.0.0", 8081), IdleHandler) as idle_http,
          ThreadingHTTPServer(("0.0.0.0", 8082), WebhookHandler) as webhook_http):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        servers = (http, idle_http, webhook_http)
        app = Symphony(root)
        for server in servers:
            server.loop = loop
            server.app = app
            Thread(target=server.serve_forever, daemon=True).start()
        pump = asyncio.create_task(app.pump())
        app.runner.job(app.start())
        try:
            await exit_event.wait()
        finally:
            for server in servers:
                await asyncio.to_thread(server.shutdown)
            pump.cancel()
            with suppress(asyncio.CancelledError):
                await pump
            tasks = list(app.runner.jobs)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await app.coordinator.close()
            app.runner.db.close()


if __name__ == "__main__":
    asyncio.run(serve())
