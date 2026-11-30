"""One SQLite ledger, sequential per-repo workers (unlimited across repos), and 2-tier Flash -> Antigravity auto-escalation."""

import asyncio
from contextlib import contextmanager, suppress
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from stat import S_ISREG
import time
from uuid import uuid4

from .execution import DOTENV_SHELL_ESCAPES, ENV_NAME, redact, register_secrets, write_private_text
from .preview import PENDING_VIDEO, TASK_ID_RE, VIDEO_NAME, open_video, prune_videos
from .services import (
    CLOSED_STATES, ISSUE_ID, ci_jobs, ci_runs, ci_workflows, git, has_preview_label, proposed_plan, stop_process,
)


FLASH_TIMEOUT_SECONDS = 30 * 60
ESCALATION_TIMEOUT_SECONDS = 30 * 60
CLOSED_IN_LINEAR_DETAIL = "Closed in Linear."
NOTES_LINES = 120
NOTES_BYTES = 24000
REPO_ENV_BYTES = 64 * 1024
REPO_NAME = re.compile(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+")
DOTENV_ASSIGNMENT = re.compile(rf"[ \t]*(?:export[ \t]+)?({ENV_NAME.pattern})[ \t]*=")
DOTENV_QUOTED = re.compile(r"""(?:'((?:\\.|[^'\\])*)'|"((?:\\.|[^"\\])*)")""", re.DOTALL)
DOTENV_DOUBLE_ESCAPE = re.compile(r'\\(?:["\\/bfnrt$\x60]|u[0-9A-Fa-f]{4})')
WORKER_MODEL = "opencode-go/deepseek-v4.1-flash#max"
ESCALATION_MODEL = "gemini-4-hydrogen-high"
WORKER_CONFIG = {
    "permissions": [
        {"action": "shell", "resource": "git push *", "effect": "deny"},
        {"action": "shell", "resource": "gh pr create *", "effect": "deny"},
        {"action": "subagent", "resource": "*", "effect": "deny"},
        {"action": "websearch", "resource": "*", "effect": "deny"},
    ],
    "mcp": {
        "servers": {
            "context7": {
                "type": "remote",
                "url": "https://mcp.context7.com/mcp",
                "disabled": False,
            },
            "exa": {
                "type": "remote",
                "url": "https://mcp.exa.ai/mcp",
                "disabled": False,
            },
        },
    },
}
CI_DISCOVERY_SECONDS = 480
AGENTS_BYTES = 32000
SHARED_AGENTS = Path(__file__).resolve().parents[1] / "agents" / "AGENTS.md"
ACTIVE_LOCK_PHASES = ("working", "publishing", "ci", "finishing")
STOPPED_PHASES = ("parked", "blocked", "finish_failed")
PREVIEW_CLOSE_PHASES = (*STOPPED_PHASES, "preview", "preview_queued")
PREVIEW_FEEDBACK_LIMIT = 2000
CHECK_TIMEOUT_SECONDS = 60
MANUAL_PAUSE_KEY = "manual_pause"
MANUAL_PAUSE_MODES = {"", "paused", "hard_stopped"}
LAST_STOP_OUTCOME_KEY = "last_stop_outcome"
PLAN_HOLD_PREFIX = "plan_hold:"
DISPATCH_TIER_PREFIX = "dispatch_tier:"
RETRY_DIRECTION_PREFIX = "retry_direction:"


class BusyError(RuntimeError):
    pass


SESSION_ID = re.compile(r"ses_[A-Za-z0-9]+\Z")
CHAT_IMAGE_NAME = re.compile(r"[0-9a-f]{32}\.(?:png|jpg|webp)\Z")

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS tasks (
    issue TEXT PRIMARY KEY, project TEXT NOT NULL, repo TEXT NOT NULL,
    title TEXT NOT NULL, plan TEXT NOT NULL, phase TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, session TEXT, pid INTEGER,
    base TEXT, tree TEXT, audit TEXT, check_exit INTEGER, detail TEXT,
    revision TEXT, workflows TEXT, updated REAL NOT NULL,
    tier TEXT NOT NULL DEFAULT '', escalated INTEGER NOT NULL DEFAULT 0,
    trigger TEXT NOT NULL DEFAULT '', branch TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 2, preview INTEGER NOT NULL DEFAULT 0,
    preview_revision TEXT NOT NULL DEFAULT '', preview_feedback TEXT, estimate REAL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, issue TEXT NOT NULL, detail TEXT NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0, phase TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS chat (
    id INTEGER PRIMARY KEY, role TEXT NOT NULL, text TEXT NOT NULL,
    attachments TEXT NOT NULL DEFAULT '[]',
    repo TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS chat_summaries (
    repo TEXT NOT NULL, start_id INTEGER NOT NULL, end_id INTEGER NOT NULL,
    summary TEXT NOT NULL, message_count INTEGER NOT NULL,
    PRIMARY KEY (repo, start_id, end_id)
);
CREATE TABLE IF NOT EXISTS threads (
    repo TEXT PRIMARY KEY, thread_id TEXT NOT NULL,
    tools_hash TEXT NOT NULL, context_used INTEGER,
    account_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS repo_buttons (
    repo TEXT NOT NULL,
    label TEXT NOT NULL,
    prompt TEXT NOT NULL,
    mode TEXT NOT NULL,
    updated REAL NOT NULL,
    PRIMARY KEY (repo, label)
);
CREATE TABLE IF NOT EXISTS diagrams (
    repo TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source TEXT NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS execution (
    id INTEGER PRIMARY KEY, issue TEXT NOT NULL, kind TEXT NOT NULL,
    started REAL NOT NULL, ended REAL, detail TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS execution_issue ON execution(issue, started);
CREATE TABLE IF NOT EXISTS ci_runs (
    run_id INTEGER NOT NULL, attempt INTEGER NOT NULL, issue TEXT NOT NULL,
    repo TEXT NOT NULL, revision TEXT NOT NULL, workflow TEXT NOT NULL,
    path TEXT NOT NULL, status TEXT NOT NULL, conclusion TEXT,
    url TEXT, created_at TEXT, run_started_at TEXT, updated_at TEXT,
    completed_at TEXT, diagnostic TEXT NOT NULL DEFAULT '',
    jobs_fetched INTEGER NOT NULL DEFAULT 0, observed REAL NOT NULL,
    PRIMARY KEY (run_id, attempt)
);
CREATE INDEX IF NOT EXISTS ci_runs_issue ON ci_runs(issue, run_started_at);
CREATE TABLE IF NOT EXISTS ci_jobs (
    run_id INTEGER NOT NULL, attempt INTEGER NOT NULL, job_id INTEGER NOT NULL,
    issue TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL,
    conclusion TEXT, started_at TEXT, completed_at TEXT, url TEXT,
    diagnostic TEXT NOT NULL DEFAULT '', observed REAL NOT NULL,
    PRIMARY KEY (run_id, attempt, job_id)
);
CREATE TABLE IF NOT EXISTS coordinator_turns (
    id INTEGER PRIMARY KEY,
    repo TEXT NOT NULL,
    model TEXT NOT NULL,
    started REAL NOT NULL,
    ended REAL NOT NULL,
    duration REAL NOT NULL,
    status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS coordinator_turns_repo_model ON coordinator_turns(repo, model, status);
CREATE TABLE IF NOT EXISTS token_usage (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    repo TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    total_tokens INTEGER,
    cost_usd REAL,
    recorded REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS token_usage_breakdown ON token_usage(source, repo, model);
"""


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _optional_int(value):
    return int(value) if _finite_number(value) and value >= 0 else None


def _optional_float(value):
    return float(value) if _finite_number(value) and value >= 0 else None


def _opencode_step_usage(part):
    if not isinstance(part, dict):
        return None, None, None, None
    tokens = part.get("tokens")
    tokens = tokens if isinstance(tokens, dict) else {}
    input_tokens = _optional_int(tokens.get("input", tokens.get("inputTokens")))
    output_tokens = _optional_int(tokens.get("output", tokens.get("outputTokens")))
    total_tokens = _optional_int(tokens.get("total", tokens.get("totalTokens")))
    cost_usd = _optional_float(part.get("cost"))
    return input_tokens, output_tokens, total_tokens, cost_usd


def _cli_model(args, default=""):
    for index, item in enumerate(args):
        if item == "--model" and index + 1 < len(args):
            return str(args[index + 1])
    return default


def preview_direction(row, artifacts):
    if not row.get("preview"):
        return ""
    feedback = row.get("preview_feedback")
    direction = f"\nApply this feedback to the existing preview worktree:\n{feedback}\n" if feedback else ""
    if not feedback and row.get("preview_revision"):
        direction = ("\nRetry against current origin/main. Reconcile the task with the current code, "
                     "which may already include changes from an earlier approval.\n")
    return f"""
{direction}
Record a 5–15 second walkthrough of the changed UI using `/opt/symphony/bin/python` and
Playwright's headless Chromium. Use `slow_mo` and brief pauses to show each relevant state.
Create a browser context with `record_video_dir` in a temporary directory, close the context,
then save `page.video` to {artifacts / PENDING_VIDEO} (WebM, at most 12 MiB).
Use local files, mocked routes or an ephemeral server bound to 127.0.0.1 only. Bound startup,
recording and browser interactions, and stop the server and remove temporary files when done.
If the UI cannot run or be mocked locally, explain the missing setup and what would unblock
it in {artifacts / 'blocked.txt'} and stop. Keep the video and temporary harness out of Git.
"""


def worker_prompt(row, artifacts, instruction=""):
    extra = f"\n\nAdditional direction:\n{redact(instruction)}" if instruction else ""
    return f"""Implement {row['issue']} ({redact(row['title'])}) in this Git worktree. Read and follow the repository's AGENTS.md.
You are running inside a headless Linux container (non-root, no X11/Wayland display, no host desktop systemd): adapt desktop-only AGENTS.md steps to headless equivalents when available (e.g. `--generate-only` or explicit virtual monitor flags), skip host-only side effects (live GUI window reloads, desktop notifications, host service restarts), and note any remaining local-desktop verification in {artifacts / 'notes.md'}.
Keep changes scoped, clean, and leave all code changes in the worktree.
Symphony owns publication. Do not push, change Linear, or open a pull request.
If the repository has tests or linters covering what you changed, run narrowly targeted checks for the changed area (targeting under 30 seconds—never repo-wide suites, which CI owns) and write that exact shell command to {artifacts / 'checks.sh'} (joined with && where needed). If no local checks apply, you may omit checks.sh.
Write {artifacts / 'notes.md'} (at most 120 lines) only if there are non-obvious assumptions, workarounds, remaining local-desktop verification, or risks; omit it otherwise.
You may use ephemeral user-space tools (`uv`/`uvx`, `pnpm`/`npx`, `pixi exec --spec <pkg> -- ...`) for temporary test or experiment dependencies without root privileges.
Only stop and write a concrete blocker to {artifacts / 'blocked.txt'} when a genuinely required verification dependency, root/Debian-only system package, or credential is physically absent and cannot be run in user space—never attempt `apt`/`sudo` or ship unverifiable changes silently.
Use the configured Context7 and Exa MCP tools for library docs and web search.
For browser checks, use the preinstalled Playwright package from `/opt/symphony/bin/python` with `--no-sandbox`, `--disable-dev-shm-usage`, and `--disable-gpu`.

Task:
{redact(row['plan'])}{extra}{preview_direction(row, artifacts)}
"""


def worker_timeout_seconds(estimate):
    if estimate is not None and estimate >= 5:
        return 60 * 60
    if estimate == 3:
        return 45 * 60
    return FLASH_TIMEOUT_SECONDS


def escalation_prompt(row, artifacts, receipt):
    if not receipt:
        return worker_prompt(row, artifacts)
    base = "the existing preview branch" if row.get("preview_feedback") else "origin/main"
    return f"""Implement {row['issue']} ({redact(row['title'])}) in this clean Git worktree reset to {base}.
Read and follow the repository's AGENTS.md. Do not push, change Linear, or open a pull request.
You are running inside a headless Linux container (non-root, no X11/Wayland display, no host desktop systemd): adapt desktop-only AGENTS.md steps to headless equivalents when available, skip host-only side effects (live GUI reloads, desktop notifications, host service restarts), and record any remaining local-desktop verification in {artifacts / 'notes.md'}.
You may use ephemeral user-space tools (`uv`/`uvx`, `pnpm`/`npx`, `pixi exec --spec <pkg> -- ...`) for temporary test/experiment dependencies.
If the repository has targeted checks/tests for the changed area (under 30 seconds), run them and save the command to {artifacts / 'checks.sh'}.
If genuinely blocked by missing root/Debian-only system tooling or credentials outside user space, write the blocker to {artifacts / 'blocked.txt'} and stop.

Task:
{redact(row['plan'])}

Prior Tier-1 (DeepSeek-V4.1-Flash) failure receipt (worktree has been reset cleanly to {base}):
{redact(receipt)}
{preview_direction(row, artifacts)}"""


def read_small(path, limit):
    if path.is_symlink():
        raise RuntimeError(f"{path.name} must be a regular file.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError(f"{path.name} is too large.")
    return data.decode()


def shared_agents():
    path = SHARED_AGENTS
    try:
        if path.is_symlink():
            raise RuntimeError(f"{path.name} must be a regular file.")
        if not S_ISREG(path.stat().st_mode):
            raise RuntimeError(f"{path.name} must be a regular file.")
        return read_small(path, AGENTS_BYTES)
    except FileNotFoundError:
        raise RuntimeError(f"Global AGENTS.md is missing at {path}.") from None
    except RuntimeError as error:
        raise RuntimeError(f"Global AGENTS.md is unavailable: {error}") from None
    except (OSError, UnicodeError) as error:
        raise RuntimeError(f"Global AGENTS.md could not be read: {error}") from None


def rules_state(cwd):
    defaults = shared_agents()
    repo_rules = ""
    if cwd:
        rules = (cwd / "AGENTS.md").resolve()
        if rules.is_relative_to(cwd) and rules.is_file():
            repo_rules = read_small(rules, 32000)
    hashes = (sha256(defaults.encode()).hexdigest(), sha256(repo_rules.encode()).hexdigest())
    return defaults, repo_rules, hashes


SKILL_ROOT = Path(__file__).resolve().parents[1] / "skills"
WORKER_SKILLS = ("guaranine", "design-guide")


def install_agent_instructions(directory):
    source = SHARED_AGENTS.resolve()
    shared_agents()
    relative = Path("worker-config") / "opencode" / "AGENTS.md"
    path = directory / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        if path.resolve() != source:
            path.unlink()
            try:
                path.symlink_to(source)
            except OSError as error:
                raise RuntimeError(f"Cannot link global AGENTS.md at {relative}: {error}") from None
    elif path.exists():
        if not path.is_file():
            raise RuntimeError(f"{relative} must be a regular file or symlink.")
        path.unlink()
        try:
            path.symlink_to(source)
        except OSError as error:
            raise RuntimeError(f"Cannot link global AGENTS.md at {relative}: {error}") from None
    else:
        try:
            path.symlink_to(source)
        except OSError as error:
            raise RuntimeError(f"Cannot link global AGENTS.md at {relative}: {error}") from None
    skills_dir = directory / "worker-config" / "opencode" / "skills"
    allowed = {name: (SKILL_ROOT / name).resolve() for name in WORKER_SKILLS if (SKILL_ROOT / name).is_dir()}
    if skills_dir.is_dir():
        for entry in list(skills_dir.iterdir()):
            if entry.name not in allowed:
                with suppress(OSError):
                    if entry.is_dir() and not entry.is_symlink():
                        import shutil
                        shutil.rmtree(entry)
                    else:
                        entry.unlink()
    if allowed:
        skills_dir.mkdir(parents=True, exist_ok=True)
        for name, target in allowed.items():
            link = skills_dir / name
            if link.is_symlink():
                if link.resolve() == target:
                    continue
                link.unlink()
            elif link.exists():
                if link.is_dir():
                    import shutil
                    shutil.rmtree(link)
                else:
                    link.unlink()
            with suppress(OSError):
                link.symlink_to(target)


def bounded_snapshot(text, limit):
    text = redact(text)
    encoded = text.encode()
    truncated = len(encoded) > limit
    if truncated:
        text = encoded[:limit].decode(errors="ignore").rstrip()
    return text, truncated


@contextmanager
def open_directory(root, *parts):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read_local_text(directory_fd, filename):
    try:
        fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
    except FileNotFoundError:
        return ""
    with os.fdopen(fd, "rb") as stream:
        if not S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(f"{filename} must be a regular file.")
        data = stream.read(REPO_ENV_BYTES + 1)
    if len(data) > REPO_ENV_BYTES:
        raise ValueError(f"{filename} is larger than {REPO_ENV_BYTES // 1024} KiB.")
    return data.decode("utf-8-sig")


def parse_repo_env(text):
    entries = {}
    start = 0
    while start < len(text):
        end = text.find("\n", start)
        end = len(text) if end < 0 else end
        line = text[start:end].strip()
        if not line or line.startswith("#"):
            start = end + 1
            continue
        assignment = DOTENV_ASSIGNMENT.match(text, start, end)
        if not assignment:
            raise ValueError("Expected a NAME=value assignment in .env.")
        name = assignment[1]
        raw = text[assignment.end():end]
        pos = assignment.end() + len(raw) - len(raw.lstrip(" \t"))
        if text[pos:pos + 1] in ("'", '"'):
            quoted = DOTENV_QUOTED.match(text, pos)
            if not quoted:
                raise ValueError(f"Close the quoted value for {name} in .env.")
            end = text.find("\n", quoted.end())
            end = len(text) if end < 0 else end
            tail = text[quoted.end():end].strip()
            if tail and not tail.startswith("#"):
                raise ValueError(f"Unexpected text after the quoted value for {name} in .env.")
            if quoted[1] is not None:
                value = re.sub(r"\\(['\\])", r"\1", quoted[1])
            else:
                value = DOTENV_DOUBLE_ESCAPE.sub(
                    lambda m: m[0][1:] if m[0][1] in "$\x60" else json.loads(f'"{m[0]}"'), quoted[2],
                )
        else:
            value = re.split(r"[ \t]+#", raw, maxsplit=1)[0].strip()
        if name in entries or "\0" in value:
            raise ValueError(f".env contains a duplicate or invalid value for {name}.")
        value.encode("utf-8")
        entries[name] = value
        start = end + 1
    register_secrets(entries.values())
    return entries


def serialize_repo_env(entries):
    if not isinstance(entries, list):
        raise ValueError("Expected a list of .env entries.")
    values = {}
    lines = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() != {"name", "value"}:
            raise ValueError("Each .env entry needs a name and value.")
        name, value = entry["name"], entry["value"]
        if not isinstance(name, str) or not ENV_NAME.fullmatch(name):
            raise ValueError("Enter a valid environment variable name.")
        if name in values:
            raise ValueError(f"Use {name} only once.")
        if not isinstance(value, str) or "\0" in value:
            raise ValueError(f"Enter a valid value for {name}.")
        values[name] = value
        quoted = json.dumps(value, ensure_ascii=False).translate(DOTENV_SHELL_ESCAPES)
        lines.append(f"{name}={quoted}\n")
    text = "".join(lines)
    if len(text.encode("utf-8")) > REPO_ENV_BYTES:
        raise ValueError(".env is larger than 64 KiB.")
    return values, text


def is_linear_task(row):
    return bool(row.get("project")) and bool(ISSUE_ID.fullmatch(row.get("issue") or ""))


def open_blockers(live):
    """Return sorted identifiers of open Linear blockers."""
    inverse = (live or {}).get("inverseRelations")
    nodes = inverse.get("nodes") if isinstance(inverse, dict) else (inverse if isinstance(inverse, list) else [])
    blockers = []
    for node in nodes or ():
        if not isinstance(node, dict) or node.get("type") != "blocks":
            continue
        blocker = node.get("issue")
        if not isinstance(blocker, dict):
            continue
        state = blocker.get("state") or {}
        if state.get("type") in CLOSED_STATES:
            continue
        identifier = str(blocker.get("identifier") or blocker.get("id") or "").strip()
        if identifier and identifier not in blockers:
            blockers.append(identifier)
    return sorted(blockers)


SESSION_RESET_MESSAGES = {
    "manual": "Started a new coordinator session.",
    "tools_updated": "Coordinator session reset (Symphony tools updated). Previous messages are no longer in context.",
    "session_lost": "Coordinator session reset (previous session could not be resumed). Previous messages are no longer in context.",
    "compaction": "Coordinator context compacted.",
}


def is_session_boundary_row(row):
    if not row:
        return False
    raw_meta = row.get("meta")
    meta = {}
    if isinstance(raw_meta, dict):
        meta = raw_meta
    elif isinstance(raw_meta, str) and raw_meta:
        with suppress(ValueError):
            parsed = json.loads(raw_meta)
            if isinstance(parsed, dict):
                meta = parsed
    if meta.get("kind") == "new_session":
        return True
    return row.get("role") == "system" and (row.get("text") or "").strip() == SESSION_RESET_MESSAGES["manual"]


class Runner:
    def __init__(self, directory, linear, *, escalator=None):
        self.directory = directory
        self.linear = linear
        self.escalator = escalator
        self.coordinator_secret_names = set()
        install_agent_instructions(directory)
        self.db = sqlite3.connect(directory / "symphony.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self._migrate_schema()
        self.jobs = set()
        self.summary_jobs = {}
        self.summary_slots = asyncio.Semaphore(2)
        self.task_jobs = {}
        self.active_procs = {}
        self.cloning = {}
        self.publish_locks = {}
        self.config_lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.issue_refresh = asyncio.Event()
        self.projects_changed = False
        self.draining = False
        for path in (directory / "repos").glob("*/*/.env"):
            with suppress(OSError, ValueError):
                with open_directory(directory, *path.parent.relative_to(directory).parts) as fd:
                    parse_repo_env(read_local_text(fd, ".env"))

    def manual_pause(self):
        mode = self.setting(MANUAL_PAUSE_KEY)
        return mode if mode in MANUAL_PAUSE_MODES else ""

    def set_manual_pause(self, mode):
        if mode not in MANUAL_PAUSE_MODES:
            raise ValueError(f"Invalid manual pause mode: {mode}")
        self.save_setting(MANUAL_PAUSE_KEY, mode)
        if not mode:
            self.wake.set()
        return mode

    def is_holding_dispatch(self):
        return bool(self.setting("paused") or self.draining or self.manual_pause())

    def _migrate_schema(self):
        with self.db:
            self.db.execute("DROP INDEX IF EXISTS repository_owner")
            self.db.execute("DROP INDEX IF EXISTS repo_active_lock")
            task_cols = {row["name"] for row in self.db.execute("PRAGMA table_info(tasks)")}
            for col, ddl in (
                ("tier", "TEXT NOT NULL DEFAULT ''"),
                ("escalated", "INTEGER NOT NULL DEFAULT 0"),
                ("trigger", "TEXT NOT NULL DEFAULT ''"),
                ("branch", "TEXT NOT NULL DEFAULT ''"),
                ("priority", "INTEGER NOT NULL DEFAULT 2"),
                ("preview", "INTEGER NOT NULL DEFAULT 0"),
                ("preview_revision", "TEXT NOT NULL DEFAULT ''"),
                ("preview_feedback", "TEXT"),
                ("estimate", "REAL"),
            ):
                if col not in task_cols:
                    self.db.execute(f"ALTER TABLE tasks ADD COLUMN {col} {ddl}")
            if "account_id" not in {row["name"] for row in self.db.execute("PRAGMA table_info(threads)")}:
                self.db.execute("ALTER TABLE threads ADD COLUMN account_id TEXT NOT NULL DEFAULT ''")
            if "phase" not in {row["name"] for row in self.db.execute("PRAGMA table_info(events)")}:
                self.db.execute("ALTER TABLE events ADD COLUMN phase TEXT NOT NULL DEFAULT ''")
            chat_cols = {row["name"] for row in self.db.execute("PRAGMA table_info(chat)")}
            if "attachments" not in chat_cols:
                self.db.execute("ALTER TABLE chat ADD COLUMN attachments TEXT NOT NULL DEFAULT '[]'")
            if "repo" not in chat_cols:
                self.db.execute("ALTER TABLE chat ADD COLUMN repo TEXT NOT NULL DEFAULT ''")
            if "meta" not in chat_cols:
                self.db.execute("ALTER TABLE chat ADD COLUMN meta TEXT NOT NULL DEFAULT '{}'")
            if "created_at" not in chat_cols:
                self.db.execute("ALTER TABLE chat ADD COLUMN created_at REAL")
            self.db.execute("CREATE INDEX IF NOT EXISTS chat_by_repo ON chat(repo, id)")
            # Cleanly migrate legacy phases and stale Codex settings from previous PVC databases.
            self.db.execute("UPDATE tasks SET phase='queued' WHERE phase IN ('approving', 'approved')")
            self.db.execute("UPDATE tasks SET phase='parked' WHERE phase IN ('review', 'blocked')")
            self.db.execute("DELETE FROM settings WHERE key IN ('effort', 'thread', 'tools_hash')")
            self.db.execute(
                "DELETE FROM settings WHERE key='model' AND value NOT LIKE 'gemini-%' AND value NOT LIKE 'claude-%'"
            )
            # Re-queue any duplicate active rows per repo left by an earlier concurrent-same-repo build.
            placeholders = ", ".join("?" for _ in ACTIVE_LOCK_PHASES)
            seen_repos = set()
            for active_row in self.db.execute(
                f"SELECT issue, repo FROM tasks WHERE phase IN ({placeholders}) ORDER BY updated ASC, issue ASC",
                ACTIVE_LOCK_PHASES,
            ).fetchall():
                if active_row["repo"] in seen_repos:
                    self.db.execute(
                        "UPDATE tasks SET phase='queued', pid=NULL WHERE issue=?",
                        (active_row["issue"],),
                    )
                else:
                    seen_repos.add(active_row["repo"])
            self.db.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS repo_active_lock ON tasks(repo)
                   WHERE phase IN ('working', 'publishing', 'ci', 'finishing')"""
            )

    def request_issue_refresh(self, projects=False):
        if projects:
            self.projects_changed = True
        self.issue_refresh.set()

    def setting(self, key, default=""):
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def save_setting(self, key, value):
        self.save_settings({key: value})

    def save_settings(self, values):
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO settings VALUES (?, ?)", values.items())

    def clear_setting(self, key):
        with self.db:
            self.db.execute("DELETE FROM settings WHERE key=?", (key,))

    def auto_update_enabled(self):
        return self.setting("auto_update") != "0"

    def held_plans(self):
        return [row["key"].removeprefix(PLAN_HOLD_PREFIX) for row in self.rows(
            "SELECT key FROM settings WHERE key GLOB ? ORDER BY key", (PLAN_HOLD_PREFIX + "*",),
        )]

    def set_plan_hold(self, issue, held):
        key = PLAN_HOLD_PREFIX + issue
        if held:
            self.save_setting(key, "1")
        else:
            self.clear_setting(key)
            self.wake.set()

    def repo_buttons(self, repo):
        return self.rows(
            "SELECT repo, label, prompt, mode FROM repo_buttons WHERE repo=? ORDER BY rowid",
            (repo,),
        )

    def set_repo_button(self, repo, label, prompt, mode="attach"):
        clean_repo = (repo or "").strip().lower()
        clean_label = (label or "").strip()
        clean_prompt = (prompt or "").strip()
        clean_mode = (mode or "attach").strip().lower()
        if not clean_repo:
            raise ValueError("Repository is required.")
        if not clean_label or len(clean_label) > 40:
            raise ValueError("Button label must contain between 1 and 40 characters.")
        if not clean_prompt or len(clean_prompt) > 4000:
            raise ValueError("Button prompt must contain between 1 and 4,000 characters.")
        if clean_mode not in {"attach", "send"}:
            raise ValueError("Button mode must be 'attach' or 'send'.")
        with self.db:
            self.db.execute(
                """INSERT INTO repo_buttons(repo, label, prompt, mode, updated)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(repo, label) DO UPDATE SET
                       prompt=excluded.prompt, mode=excluded.mode, updated=excluded.updated""",
                (clean_repo, clean_label, clean_prompt, clean_mode, time.time()),
            )
        return {"repo": clean_repo, "label": clean_label, "prompt": clean_prompt, "mode": clean_mode}

    def delete_repo_button(self, repo, label):
        clean_repo = (repo or "").strip().lower()
        clean_label = (label or "").strip()
        with self.db:
            cursor = self.db.execute(
                "DELETE FROM repo_buttons WHERE repo=? AND label=?",
                (clean_repo, clean_label),
            )
        if not cursor.rowcount:
            raise ValueError(f"No button named {clean_label} for {clean_repo}.")
        return {"deleted": True, "repo": clean_repo, "label": clean_label}

    def diagram(self, repo):
        rows = self.rows(
            "SELECT repo, title, source, updated FROM diagrams WHERE repo=?",
            (repo,),
        )
        return rows[0] if rows else None

    def save_diagram(self, repo, title, source):
        clean_repo = (repo or "").strip().lower()
        clean_title = (title or "").strip()
        clean_source = (source or "").strip()
        if not clean_repo:
            raise ValueError("Repository is required.")
        if not clean_title or len(clean_title) > 120:
            raise ValueError("Diagram title must contain between 1 and 120 characters.")
        if not clean_source or len(clean_source) > 32000:
            raise ValueError("Mermaid diagram source must contain between 1 and 32,000 characters.")
        updated = time.time()
        with self.db:
            self.db.execute(
                """INSERT INTO diagrams(repo, title, source, updated)
                   VALUES (?,?,?,?)
                   ON CONFLICT(repo) DO UPDATE SET
                       title=excluded.title, source=excluded.source, updated=excluded.updated""",
                (clean_repo, clean_title, clean_source, updated),
            )
        return {"repo": clean_repo, "title": clean_title, "source": clean_source, "updated": updated}

    def opencode_db_path(self):
        return self.directory / "worker-data" / "opencode" / "opencode.db"

    def opencode_auth_path(self):
        return self.directory / "worker-data" / "opencode" / "auth.json"

    def opencode_auth_env(self):
        env = {key: value for key, value in os.environ.items()
               if key not in self.coordinator_secret_names
               and key not in {"GITHUB_TOKEN", "GH_TOKEN", "LINEAR_API_KEY", "OPENAI_API_KEY",
                              "CODEX_HOME", "OPENCODE_GO_API_KEY", "LINEAR_WEBHOOK_SECRET",
                              "LINEAR_WEBHOOK_PATH_TOKEN", "SYMPHONY_INTERNAL_TOKEN",
                              "SYMPHONY_INTERNAL_URL", "SYMPHONY_TURN_ID", "KUBECONFIG", "POD_NAMESPACE"}
               and not key.startswith("KUBERNETES_")}
        home = self.directory / "worker-home"
        home.mkdir(exist_ok=True)
        env["HOME"] = str(home)
        env["XDG_DATA_HOME"] = str(self.directory / "worker-data")
        env["XDG_CONFIG_HOME"] = str(self.directory / "worker-config")
        env["XDG_STATE_HOME"] = str(self.directory / "worker-state")
        env["XDG_CACHE_HOME"] = str(self.directory / "worker-cache")
        env["PIXI_CACHE_DIR"] = str(self.directory / "worker-cache" / "pixi")
        env["RATTLER_CACHE_DIR"] = str(self.directory / "worker-cache" / "rattler")
        return env

    def _read_opencode_auth_dict(self):
        path = self.opencode_auth_path()
        if path.is_symlink():
            return True, None, True
        if not path.exists():
            return False, None, False
        try:
            if not S_ISREG(path.stat().st_mode):
                return True, None, True
            with path.open("rb") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                return True, None, True
            data = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return True, None, True
        if not isinstance(data, dict):
            return True, None, True
        return True, data, False

    def opencode_go_status(self):
        db_path = self.opencode_db_path()
        if db_path.is_symlink():
            return {"configured": False, "malformed": True}
        if db_path.exists():
            try:
                if not S_ISREG(db_path.stat().st_mode):
                    return {"configured": False, "malformed": True}
                con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                try:
                    rows = con.execute(
                        "SELECT value FROM credential WHERE integration_id = 'opencode-go'"
                    ).fetchall()
                finally:
                    con.close()
                configured = False
                for (raw_value,) in rows:
                    entry = json.loads(raw_value)
                    if (isinstance(entry, dict) and isinstance(entry.get("key"), str)
                            and entry["key"].strip()):
                        configured = True
                        break
                return {"configured": configured, "malformed": False}
            except (OSError, sqlite3.Error, UnicodeDecodeError, ValueError):
                return {"configured": False, "malformed": True}
        _, data, malformed = self._read_opencode_auth_dict()
        if malformed:
            return {"configured": False, "malformed": True}
        entry = data.get("opencode-go") if data else None
        configured = (
            isinstance(entry, dict)
            and isinstance(entry.get("key"), str)
            and bool(entry["key"].strip())
        )
        return {"configured": configured, "malformed": False}

    def has_opencode_go_key(self):
        return self.opencode_go_status()["configured"]

    def opencode_go_busy(self):
        return bool(self.rows("SELECT 1 FROM tasks WHERE phase='working' LIMIT 1"))

    def _ensure_opencode_dirs(self):
        db_dir = self.opencode_db_path().parent
        if db_dir.exists():
            return
        worker_data = self.directory / "worker-data"
        worker_data.mkdir(mode=0o700, exist_ok=True)
        db_dir.mkdir(mode=0o700, exist_ok=True)

    async def _run_opencode_auth(self, args, *, stdin_text=None):
        try:
            process = await asyncio.create_subprocess_exec(
                "opencode", "auth", *args,
                cwd=self.directory, env=self.opencode_auth_env(),
                stdin=(asyncio.subprocess.PIPE if stdin_text is not None
                       else asyncio.subprocess.DEVNULL),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError:
            raise RuntimeError("Could not update OpenCode Go credentials.") from None
        try:
            async with asyncio.timeout(30):
                stdout, _ = await process.communicate(
                    stdin_text.encode("utf-8") if stdin_text is not None else None
                )
        except (OSError, TimeoutError):
            raise RuntimeError("Could not update OpenCode Go credentials.") from None
        finally:
            await stop_process(process)
        if process.returncode:
            raise RuntimeError("Could not update OpenCode Go credentials.")
        return stdout.decode("utf-8", errors="replace")

    async def _opencode_go_ids(self):
        raw = await self._run_opencode_auth(["export", "--standalone", "opencode-go"])
        try:
            items = json.loads(raw or "[]")
        except ValueError:
            raise RuntimeError("Could not update OpenCode Go credentials.") from None
        if not isinstance(items, list):
            raise RuntimeError("Could not update OpenCode Go credentials.")
        return [item["id"] for item in items if isinstance(item, dict) and isinstance(item.get("id"), str)]

    def _chmod_opencode_db(self):
        db_path = self.opencode_db_path()
        try:
            if db_path.exists() and not db_path.is_symlink() and S_ISREG(db_path.stat().st_mode):
                os.chmod(db_path, 0o600)
        except OSError:
            raise RuntimeError("Could not update OpenCode Go credentials.") from None

    async def set_opencode_go_key(self, key):
        if not isinstance(key, str):
            raise ValueError("Enter a valid OpenCode Go API key.")
        cleaned = key.strip()
        if not cleaned or len(cleaned) > 4096 or any(ch in cleaned for ch in "\r\n\x00"):
            raise ValueError("Enter a valid OpenCode Go API key.")
        async with self.config_lock:
            if self.opencode_go_busy():
                raise BusyError("Cannot change OpenCode Go credentials while a worker is running.")
            try:
                self._ensure_opencode_dirs()
            except OSError:
                raise RuntimeError("Could not update OpenCode Go credentials.") from None
            if self.opencode_go_status()["malformed"]:
                raise RuntimeError("Existing OpenCode auth store is invalid and cannot be updated safely.")
            old_ids = await self._opencode_go_ids()
            payload = json.dumps([{
                "id": f"cred_{uuid4().hex}",
                "integrationID": "opencode-go",
                "label": "API key",
                "active": True,
                "value": {"type": "key", "key": cleaned},
            }])
            await self._run_opencode_auth(["import", "--standalone"], stdin_text=payload)
            for old_id in old_ids:
                await self._run_opencode_auth(["logout", "--standalone", "opencode-go", old_id])
            self._chmod_opencode_db()

    async def clear_opencode_go_key(self):
        async with self.config_lock:
            if self.opencode_go_busy():
                raise BusyError("Cannot change OpenCode Go credentials while a worker is running.")
            db_path = self.opencode_db_path()
            auth_path = self.opencode_auth_path()
            if (not db_path.exists() and not db_path.is_symlink()
                    and not auth_path.exists() and not auth_path.is_symlink()):
                return
            if self.opencode_go_status()["malformed"]:
                raise RuntimeError("Existing OpenCode auth store is invalid and cannot be updated safely.")
            old_ids = await self._opencode_go_ids()
            for old_id in old_ids:
                await self._run_opencode_auth(["logout", "--standalone", "opencode-go", old_id])
            self._chmod_opencode_db()

    def chat(self, role, text, attachments=(), *, repo="", meta=None):
        now = time.time()
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO chat(role,text,attachments,repo,meta,created_at) VALUES (?,?,?,?,?,?)",
                (role, text, json.dumps(list(attachments), ensure_ascii=False), repo,
                 json.dumps(meta or {}, ensure_ascii=False), now),
            )
        return cursor.lastrowid

    def waiting_plan_repos(self, backlog_by_repo, task_issues):
        """Return repos with an unapproved Backlog plan proposal in their active chat turn."""
        if not backlog_by_repo:
            return set()
        waiting = set()
        for repo, backlog_ids in backlog_by_repo.items():
            if not repo or not backlog_ids:
                continue
            rows = self.rows(
                "SELECT id, role, text, meta FROM chat WHERE repo=? ORDER BY id DESC LIMIT 40",
                (repo,),
            )
            for row in rows:
                if row.get("role") == "user" or is_session_boundary_row(row):
                    break
                raw_meta = row.get("meta")
                if not raw_meta or "plan_proposal" not in raw_meta:
                    continue
                try:
                    meta = json.loads(raw_meta)
                except ValueError:
                    continue
                if not isinstance(meta, dict) or meta.get("kind") != "plan_proposal":
                    continue
                issue_id = meta.get("issue") or ""
                if issue_id and issue_id in backlog_ids and issue_id not in task_issues:
                    waiting.add(repo)
                    break
        return waiting

    def thread(self, repo):
        row = self.db.execute(
            "SELECT repo, thread_id, tools_hash, context_used, account_id FROM threads WHERE repo=?",
            (repo,),
        ).fetchone()
        return dict(row) if row else None

    def all_threads(self):
        return self.rows(
            "SELECT repo, thread_id, tools_hash, context_used, account_id FROM threads ORDER BY repo"
        )

    def latest_chat(self, repo):
        row = self.db.execute(
            "SELECT * FROM chat WHERE repo=? ORDER BY id DESC LIMIT 1",
            (repo or "",),
        ).fetchone()
        return dict(row) if row else None

    def chat_summary_range(self, repo):
        start_id = end_id = None
        for row in self.db.execute(
            """SELECT id, role, CASE WHEN role='system' THEN text END AS text,
               CASE WHEN role='system' THEN meta END AS meta FROM chat WHERE repo=? ORDER BY id DESC""",
            (repo,),
        ):
            if row["role"] == "system" and is_session_boundary_row(dict(row)):
                break
            start_id = row["id"]
            if end_id is None:
                end_id = start_id
        return (repo, start_id, end_id) if start_id is not None else None

    def record_session_reset(self, repo, reason="manual", *, compaction_text=""):
        previous = self.chat_summary_range(repo)
        if previous is None and reason not in {"manual", "compaction"}:
            return None
        meta = {"kind": "new_session", "reason": reason}
        if compaction_text:
            meta["compactionText"] = compaction_text
        message_id = self.chat("system", SESSION_RESET_MESSAGES[reason], repo=repo, meta=meta)
        if previous and not self.cached_chat_summary(previous):
            self.start_chat_summary(previous)
        return message_id

    def chat_transcript_for_summary(self, key, *, max_chars=48000):
        kept = []
        total = 0
        for row in self.db.execute(
            "SELECT role, text FROM chat WHERE repo=? AND id BETWEEN ? AND ? ORDER BY id DESC", key,
        ):
            text = redact(row["text"].strip())
            if not text:
                continue
            entry = f"[{row['role'].upper()}]\n{text}"[:max_chars]
            if kept and total + len(entry) + 2 > max_chars:
                break
            kept.append(entry)
            total += len(entry) + 2
        kept.reverse()
        return "\n\n".join(kept), len(kept)

    def valid_chat_summary_range(self, key):
        _, start_id, end_id = key
        first = last = None
        has_text = False
        for row in self.db.execute(
            "SELECT id, role, text, meta FROM chat WHERE repo=? AND id BETWEEN ? AND ? ORDER BY id", key,
        ):
            if is_session_boundary_row(dict(row)):
                return False
            if first is None:
                first = row["id"]
            last = row["id"]
            has_text |= bool(row["text"].strip())
        return first == start_id and last == end_id and has_text

    def cached_chat_summary(self, key):
        row = self.db.execute(
            "SELECT summary, message_count FROM chat_summaries WHERE repo=? AND start_id=? AND end_id=?", key,
        ).fetchone()
        if row:
            return {"status": "ready", "summary": redact(row["summary"]), "messageCount": row["message_count"]}
        return None

    def start_chat_summary(self, key):
        task = self.summary_jobs.get(key)
        if task is None:
            task = self.job(self.generate_chat_summary(key))
            self.summary_jobs[key] = task
            task.add_done_callback(lambda _: self.summary_jobs.pop(key, None))
        return task

    async def generate_chat_summary(self, key):
        try:
            async with self.summary_slots, asyncio.timeout(95):
                transcript, count = self.chat_transcript_for_summary(key)
                summary = await self.summarize_chat(transcript)
                with self.db:
                    self.db.execute("INSERT INTO chat_summaries VALUES (?, ?, ?, ?, ?)", (*key, summary, count))
                return {"status": "ready", "summary": summary, "messageCount": count}
        except TimeoutError:
            return {"status": "unavailable", "error": "Context summary timed out."}
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            return {"status": "unavailable", "error": redact(str(error)) or "Could not summarize context."}

    async def summarize_chat(self, transcript, *, timeout=90):
        if not transcript or not transcript.strip():
            raise ValueError("No chat messages to summarize.")
        if not self.has_opencode_go_key():
            raise RuntimeError("OpenCode Go is not configured in Config.")
        model = os.environ.get("SYMPHONY_WORKER_MODEL", WORKER_MODEL)
        prompt = (
            "Summarize this Symphony chat session so the user can paste it elsewhere or carry context into a new session.\n"
            "Do not run any tools, shell commands, or edit any files—reply with Markdown text only.\n"
            "Include: Goal, Key Decisions & Findings, Referenced Issues/Files, Current Status, and Next Steps (omit empty sections).\n\n"
            "Transcript:\n" + transcript
        )
        args = ["opencode", "run", "--standalone", "--auto", "--format", "json", "--model", model, prompt]
        env = self.opencode_auth_env()
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps({"permission": {"*": "deny"}})
        process = await asyncio.create_subprocess_exec(
            *args, cwd=self.directory, env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
            limit=4 * 1024 * 1024,
        )
        chunks = []
        plain = []
        error = ""
        try:
            async with asyncio.timeout(timeout):
                async for raw in process.stdout:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    if not line.startswith("{"):
                        plain.append(line)
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        plain.append(line)
                        continue
                    if not isinstance(event, dict):
                        continue
                    if event.get("type") == "error":
                        payload = event.get("error")
                        if isinstance(payload, dict):
                            error = str(payload.get("message") or payload.get("type") or "OpenCode error")
                        else:
                            error = str(payload or "OpenCode error")
                    elif event.get("type") == "text":
                        part = event.get("part")
                        if isinstance(part, dict) and isinstance(part.get("text"), str):
                            chunks.append(part["text"])
                        elif isinstance(event.get("text"), str):
                            chunks.append(event["text"])
                status = await process.wait()
        except TimeoutError:
            raise RuntimeError("Context summary timed out.") from None
        finally:
            await stop_process(process)
        if status or error:
            raise RuntimeError(error or f"Summary worker exited with status {status}.")
        summary = "".join(chunks).strip() or "\n".join(plain).strip()
        if not summary:
            raise RuntimeError("Summary worker returned an empty summary.")
        return redact(summary)

    def thread_repo(self, thread_id):
        row = self.db.execute(
            "SELECT repo FROM threads WHERE thread_id=?",
            (thread_id,),
        ).fetchone()
        return row["repo"] if row else None

    def save_thread(self, repo, thread_id, tools_hash, context_used=None, account_id=None):
        if account_id is None:
            existing = self.thread(repo)
            account_id = (existing or {}).get("account_id", "")
        with self.db:
            self.db.execute(
                """INSERT OR REPLACE INTO threads(repo, thread_id, tools_hash, context_used, account_id)
                   VALUES (?,?,?,?,?)""",
                (repo, thread_id, tools_hash, context_used, account_id or ""),
            )

    def save_thread_context(self, repo, context_used):
        with self.db:
            self.db.execute(
                "UPDATE threads SET context_used=? WHERE repo=?",
                (context_used, repo),
            )

    def save_thread_account(self, repo, account_id):
        with self.db:
            self.db.execute(
                "UPDATE threads SET account_id=? WHERE repo=?",
                (account_id or "", repo),
            )

    def delete_thread(self, repo):
        with self.db:
            self.db.execute("DELETE FROM threads WHERE repo=?", (repo,))

    def repo_chat_latest(self):
        return {
            row["repo"]: row["latest"]
            for row in self.rows(
                "SELECT repo, MAX(id) AS latest FROM chat WHERE repo != '' GROUP BY repo"
            )
        }

    def chat_image_dir(self):
        return self.directory / "chat-images"

    def chat_image_path(self, name):
        if not isinstance(name, str) or not CHAT_IMAGE_NAME.fullmatch(name):
            raise ValueError("Image not found.")
        directory = self.chat_image_dir()
        path = (directory / name).resolve()
        if path.parent != directory.resolve():
            raise ValueError("Image not found.")
        return path

    def save_chat_image(self, extension, data):
        directory = self.chat_image_dir()
        directory.mkdir(parents=True, exist_ok=True)
        name = f"{uuid4().hex}.{extension}"
        path = directory / name
        try:
            with path.open("xb") as stream:
                stream.write(data)
            path.chmod(0o600)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return name

    def rows(self, query, parameters=()):
        return [dict(row) for row in self.db.execute(query, parameters)]

    def task(self, issue):
        rows = self.rows("SELECT * FROM tasks WHERE issue=?", (issue,))
        if not rows:
            raise ValueError(f"Unknown task {issue}.")
        return rows[0]

    def record_execution(self, issue, kind, *, started=None, ended=None, detail="", data=None):
        started = time.time() if started is None else started
        with self.db:
            cursor = self.db.execute(
                """INSERT INTO execution(issue,kind,started,ended,detail,data)
                   VALUES (?,?,?,?,?,?)""",
                (issue, kind, started, ended, detail, json.dumps(data or {}, ensure_ascii=False)),
            )
        return cursor.lastrowid

    def open_execution(self, issue, kind, *, detail="", data=None, started=None):
        started = time.time() if started is None else started
        for row in self.rows("""SELECT id FROM execution WHERE issue=? AND kind=? AND ended IS NULL""",
                             (issue, kind)):
            self.close_execution(row["id"], ended=started,
                                 detail=f"Superseded by a new {kind} interval.")
        return self.record_execution(issue, kind, started=started, detail=detail, data=data)

    def close_execution(self, execution_id, *, ended=None, detail=None):
        fields = {"ended": time.time() if ended is None else ended}
        if detail is not None:
            fields["detail"] = detail
        assignments = ", ".join(f"{field}=?" for field in fields)
        with self.db:
            self.db.execute(f"UPDATE execution SET {assignments} WHERE id=? AND ended IS NULL",
                            (*fields.values(), execution_id))

    def close_execution_kind(self, issue, kind, *, ended=None, detail=None):
        for row in self.rows("""SELECT id FROM execution WHERE issue=? AND kind=? AND ended IS NULL""",
                             (issue, kind)):
            self.close_execution(row["id"], ended=ended, detail=detail)

    def close_open_execution(self, issue, *, ended=None, detail=None):
        for row in self.rows("SELECT id FROM execution WHERE issue=? AND ended IS NULL", (issue,)):
            self.close_execution(row["id"], ended=ended, detail=detail)

    def update_execution_data(self, execution_id, data, *, detail=None):
        fields = ["data=?"]
        values = [json.dumps(data, ensure_ascii=False)]
        if detail is not None:
            fields.append("detail=?")
            values.append(detail)
        values.append(execution_id)
        with self.db:
            self.db.execute(f"UPDATE execution SET {', '.join(fields)} WHERE id=?", values)

    def _issue_repo(self, issue):
        rows = self.rows("SELECT repo FROM tasks WHERE issue=?", (issue,))
        return rows[0]["repo"] if rows else ""

    def record_coordinator_turn(self, repo, model, *, started, ended, status):
        duration = max(0.0, float(ended) - float(started))
        with self.db:
            self.db.execute(
                """INSERT INTO coordinator_turns(repo, model, started, ended, duration, status)
                   VALUES (?,?,?,?,?,?)""",
                (repo or "", model or "unknown", float(started), float(ended), duration, status or "unknown"),
            )

    def record_token_usage(self, source, repo, model, *, input_tokens=None, output_tokens=None,
                           total_tokens=None, cost_usd=None, recorded=None):
        inp = _optional_int(input_tokens)
        out = _optional_int(output_tokens)
        total = _optional_int(total_tokens)
        cost = _optional_float(cost_usd)
        if inp is None and out is None and total is None and cost is None:
            return False
        with self.db:
            self.db.execute(
                """INSERT INTO token_usage(source, repo, model, input_tokens, output_tokens,
                                           total_tokens, cost_usd, recorded)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (source, repo or "", model or "unknown", inp, out, total, cost,
                 time.time() if recorded is None else float(recorded)),
            )
        return True

    def notes_snapshot(self, issue):
        path = self.artifacts(issue) / "notes.md"
        try:
            if path.is_symlink() or not path.is_file():
                return {"available": False, "text": "", "truncated": False,
                        "detail": "No notes.md was produced for this attempt."}
            with path.open("rb") as stream:
                raw = stream.read(NOTES_BYTES + 1)
        except OSError:
            return {"available": False, "text": "", "truncated": False,
                    "detail": "notes.md could not be read for this attempt."}
        if len(raw) > NOTES_BYTES:
            return {"available": False, "text": "", "truncated": False,
                    "detail": "notes.md exceeded the retained size limit and was not snapshotted."}
        if not raw.strip():
            return {"available": False, "text": "", "truncated": False,
                    "detail": "notes.md was empty when this attempt completed."}
        text = redact(raw.decode(errors="replace"))
        lines = text.splitlines()
        truncated = len(lines) > NOTES_LINES
        text = "\n".join(lines[:NOTES_LINES])
        text, bounded = bounded_snapshot(text, NOTES_BYTES)
        return {"available": bool(text.strip()), "text": text,
                "truncated": truncated or bounded,
                "detail": "" if text.strip() else "No notes.md content was retained for this attempt."}

    def mark_attempt_notes_ready(self, issue, attempt_id):
        if attempt_id is None:
            return
        rows = self.rows(
            "SELECT data FROM execution WHERE id=? AND issue=? AND kind='attempt'",
            (attempt_id, issue),
        )
        if not rows:
            return
        try:
            data = json.loads(rows[0]["data"] or "{}")
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        data["notesReady"] = True
        self.update_execution_data(attempt_id, data)

    def finish_attempt(self, issue, attempt_id, *, detail=None, ended=None):
        if attempt_id is None:
            return
        rows = self.rows(
            "SELECT * FROM execution WHERE id=? AND issue=? AND kind='attempt'",
            (attempt_id, issue),
        )
        if not rows:
            return
        row = rows[0]
        try:
            data = json.loads(row["data"] or "{}")
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if "notes" not in data:
            if data.get("notesReady") is True:
                data["notes"] = self.notes_snapshot(issue)
            else:
                data["notes"] = {
                    "available": False, "text": "", "truncated": False,
                    "detail": "This attempt did not initialize notes.md, so no notes snapshot was retained.",
                }
        self.update_execution_data(attempt_id, data)
        self.close_execution(attempt_id, ended=ended, detail=detail)

    def finish_open_attempt(self, issue, *, ended=None):
        rows = self.rows("""SELECT id FROM execution
                            WHERE issue=? AND kind='attempt' AND ended IS NULL
                            ORDER BY id DESC LIMIT 1""", (issue,))
        if rows:
            self.finish_attempt(issue, rows[0]["id"], ended=ended)

    def status(self):
        return self.rows(
            """SELECT issue, repo, title, phase, tier, escalated, trigger, branch,
                      attempts, session, check_exit, detail, revision, preview, preview_revision
               FROM tasks WHERE phase != 'done' ORDER BY updated DESC"""
        )

    def stats(self, limit=30):
        rows = self.rows(
            """SELECT issue, phase, tier, escalated, trigger
               FROM tasks WHERE phase IN ('done', 'parked')
                 AND COALESCE(detail, '') != ?
               ORDER BY updated DESC LIMIT ?""",
            (CLOSED_IN_LINEAR_DETAIL, limit),
        )
        if not rows:
            return "No completed or parked tasks recorded yet."
        flash_pass = sum(1 for r in rows if r["phase"] == "done" and not r["escalated"])
        agy_pass = sum(1 for r in rows if r["phase"] == "done" and r["escalated"])
        parked = sum(1 for r in rows if r["phase"] == "parked")
        triggers = {}
        for r in rows:
            if r["trigger"]:
                triggers[r["trigger"]] = triggers.get(r["trigger"], 0) + 1
        trigger_text = ", ".join(f"{k}: {v}" for k, v in sorted(triggers.items()))
        total = len(rows)
        lines = [
            f"Last {total} finished tasks: {flash_pass} passed on Flash ({int(100 * flash_pass / total)}%), "
            f"{agy_pass} auto-escalated & passed on Hydrogen ({int(100 * agy_pass / total)}%), "
            f"{parked} parked ({int(100 * parked / total)}%)."
        ]
        if trigger_text:
            lines.append(f"Escalation triggers: {trigger_text}.")
        return "\n".join(lines)

    def change(self, issue, event=None, *, supersede=False, notify=False, meta=None, **fields):
        fields["updated"] = time.time()
        assignments = ", ".join(f"{field}=?" for field in fields)
        with self.db:
            self.db.execute(f"UPDATE tasks SET {assignments} WHERE issue=?", (*fields.values(), issue))
            if supersede:
                self.db.execute("UPDATE events SET delivered=1 WHERE issue=? AND delivered=0", (issue,))
            if event:
                row = self.db.execute(
                    "SELECT phase, repo FROM tasks WHERE issue=?", (issue,)
                ).fetchone()
                if notify:
                    phase = fields.get("phase")
                    if phase is None:
                        phase = row["phase"]
                    self.db.execute("INSERT INTO events(issue,detail,phase) VALUES (?,?,?)", (issue, event, phase))
                self.db.execute(
                    "INSERT INTO chat(role,text,repo,meta) VALUES ('worker',?,?,?)",
                    (f"{issue} · {event}", row["repo"], json.dumps(meta or {})),
                )
        self.wake.set()

    def acknowledge_events(self, issue):
        with self.db:
            self.db.execute("UPDATE events SET delivered=1 WHERE issue=? AND delivered=0", (issue,))

    def discard_stale_events(self, issue=None):
        query = """UPDATE events SET delivered=1
                   WHERE delivered=0
                     AND phase != (SELECT phase FROM tasks WHERE tasks.issue=events.issue)"""
        parameters = ()
        if issue is not None:
            query += " AND issue=?"
            parameters = (issue,)
        with self.db:
            self.db.execute(query, parameters)

    def job(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.jobs.add(task)
        task.add_done_callback(self.jobs.discard)
        return task

    def issue_job(self, issue, coroutine):
        task = self.job(coroutine)
        if isinstance(task, asyncio.Task):
            self.task_jobs[issue] = task

            def _done(finished):
                if self.task_jobs.get(issue) is finished:
                    self.task_jobs.pop(issue, None)

            task.add_done_callback(_done)
        return task

    def active_tasks(self):
        placeholders = ", ".join("?" for _ in ACTIVE_LOCK_PHASES)
        return self.rows(
            f"""SELECT issue, repo, title, phase, tier, escalated, updated
                FROM tasks WHERE phase IN ({placeholders}) ORDER BY updated ASC""",
            ACTIVE_LOCK_PHASES,
        )

    async def stop_all_active(self, reason="Hard stopped from Config."):
        """Cancel all active worker/publish/CI/finish tasks, kill subprocesses, and park while preserving worktrees/logs."""
        active_rows = {row["issue"]: row for row in self.active_tasks()}
        issues = list(dict.fromkeys([*active_rows.keys(), *self.task_jobs.keys(), *self.active_procs.keys()]))
        stopped = []
        failed = []
        for issue in issues:
            row = active_rows.get(issue)
            phase = row["phase"] if row else "working"
            repo = row["repo"] if row else self._issue_repo(issue)
            title = row["title"] if row else issue
            tier = row.get("tier", "") if row else ""
            proc = self.active_procs.pop(issue, None)
            if proc is not None:
                try:
                    await stop_process(proc)
                except (OSError, RuntimeError, TimeoutError) as error:
                    failed.append({"kind": "worker", "id": issue, "repo": repo, "phase": phase, "error": str(error) or "Could not stop subprocess."})
            task = self.task_jobs.get(issue)
            if task is not None and not task.done():
                task.cancel()
                try:
                    async with asyncio.timeout(5):
                        await task
                except asyncio.CancelledError:
                    pass
                except TimeoutError:
                    failed.append({"kind": "worker", "id": issue, "repo": repo, "phase": phase, "error": "Task did not cancel within 5s."})
                except Exception as error:
                    failed.append({"kind": "worker", "id": issue, "repo": repo, "phase": phase, "error": str(error) or "Task stopped with error."})
            self.task_jobs.pop(issue, None)
            if row is not None:
                current = self.rows("SELECT phase FROM tasks WHERE issue=?", (issue,))
                if current and current[0]["phase"] in ACTIVE_LOCK_PHASES:
                    now = time.time()
                    self.finish_open_attempt(issue, ended=now)
                    self.close_open_execution(issue, ended=now, detail=reason)
                    self.record_execution(issue, "interruption", started=now, ended=now, detail=reason)
                    self.change(
                        issue,
                        event=f"Hard stopped ({phase}). Worktree and logs preserved; use /retry to re-queue.",
                        phase="parked",
                        pid=None,
                        detail=reason,
                        supersede=True,
                    )
            stopped.append({"issue": issue, "repo": repo, "title": title, "phase": phase, "tier": tier})
        return {"stopped": stopped, "failed": failed}

    def repo_dir(self, repo):
        return self.directory / "repos" / repo

    def worktree(self, issue):
        return self.directory / "worktrees" / issue

    def artifacts(self, issue):
        return self.directory / "runs" / issue

    async def checkout(self, repo, *, refresh=False):
        async with asyncio.timeout(130), self.cloning.setdefault(repo, asyncio.Lock()):
            return await self._checkout(repo, refresh=refresh)

    async def _checkout(self, repo, *, refresh=False):
        path = self.repo_dir(repo)
        if any(part.is_symlink() for part in (path.parent.parent, path.parent, path, path / ".git")):
            raise ValueError(f"Symlinks are not allowed in the checkout path for {repo}.")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            await git(path.parent, "clone", "--branch", "main", "--", f"https://github.com/{repo}.git", str(path))
        elif not (path / ".git").is_dir():
            raise RuntimeError(f"Invalid checkout for {repo}: {path}")
        elif refresh:
            await git(path, "fetch", "origin", "refs/heads/main:refs/remotes/origin/main")
            env_path = path / ".env"
            if env_path.is_symlink():
                raise ValueError("The repository .env must be a regular file.")
            if env_path.exists() and not await git(path, "ls-files", "--", ".env"):
                if await git(path, "ls-tree", "origin/main", "--", ".env"):
                    raise ValueError("origin/main now tracks .env. Move the local file before refreshing.")
            await git(path, "reset", "--hard", "origin/main")
        return path

    async def repo_env(self, repo, entries=None):
        if not isinstance(repo, str) or not REPO_NAME.fullmatch(repo) or repo.split("/")[1] in {".", ".."}:
            raise ValueError("Select an enrolled repository to edit its .env.")
        values, text = serialize_repo_env(entries) if entries is not None else (None, "")
        async with asyncio.timeout(45), self.cloning.setdefault(repo, asyncio.Lock()):
            path = await self._checkout(repo)
            if await git(path, "ls-files", "--", ".env"):
                raise ValueError("Remove .env from the Git index before editing it in Symphony.")
            with open_directory(self.directory, "repos", *repo.split("/")) as repo_fd:
                existing = read_local_text(repo_fd, ".env")
                if values is None:
                    return parse_repo_env(existing)
                with open_directory(self.directory, "repos", *repo.split("/"), ".git") as git_fd:
                    with suppress(FileExistsError):
                        os.mkdir("info", dir_fd=git_fd)
                    with open_directory(self.directory, "repos", *repo.split("/"), ".git", "info") as info_fd:
                        exclude = read_local_text(info_fd, "exclude")
                        lines = exclude.splitlines()
                        if not lines or lines[-1] != "/.env":
                            lines = [line for line in lines if line != "/.env"]
                            write_private_text(Path("exclude"), "\n".join([*lines, "/.env", ""]),
                                               directory_fd=info_fd)
                try:
                    await git(path, "check-ignore", "--quiet", "--no-index", "--", ".env")
                except RuntimeError:
                    raise ValueError("Git does not ignore .env. Check the repository’s ignore rules.") from None
                write_private_text(Path(".env"), text, directory_fd=repo_fd)
                register_secrets(values.values())
                return values

    def enqueue_adhoc(self, repo, prompt, title="", *, preview=False):
        clean_repo = (repo or "").strip().lower()
        clean_prompt = (prompt or "").strip()
        if not clean_repo:
            raise ValueError("Repository is required.")
        if not clean_prompt or len(clean_prompt) > 24000:
            raise ValueError("Task prompt must contain between 1 and 24,000 characters.")
        clean_title = (title or clean_prompt.splitlines()[0]).strip()[:120]
        with self.db:
            existing = [
                int(row["issue"].split("-", 1)[1])
                for row in self.db.execute("SELECT issue FROM tasks WHERE issue LIKE 'ADHOC-%'")
                if row["issue"].split("-", 1)[1].isdigit()
            ]
            task_id = f"ADHOC-{(max(existing) + 1) if existing else 1}"
            self.db.execute(
                """INSERT INTO tasks(issue, project, repo, title, plan, phase, priority, updated, preview)
                   VALUES (?,?,?,?,?,'queued',2,?,?)""",
                (task_id, "", clean_repo, clean_title, clean_prompt, time.time(), preview),
            )
            self.db.execute(
                "INSERT INTO chat(role,text,repo) VALUES ('worker',?,?)",
                (f"{task_id} · Queued for Flash worker: {clean_title}", clean_repo),
            )
        self.wake.set()
        return {"issue": task_id, "repo": clean_repo, "title": clean_title, "phase": "queued"}

    def clear_closed_tasks(self, closed_issues):
        """Retire stopped tasks whose Linear issues are closed without posting chat."""
        closed_issues = set(closed_issues)
        if not closed_issues:
            return
        placeholders = ", ".join("?" for _ in PREVIEW_CLOSE_PHASES)
        now = time.time()
        with self.db:
            rows = self.rows(
                f"""SELECT issue, project, preview FROM tasks WHERE phase IN ({placeholders})
                    OR (phase='queued' AND preview=1 AND attempts>0)""",
                PREVIEW_CLOSE_PHASES,
            )
            for row in rows:
                if row["issue"] not in closed_issues or not is_linear_task(row):
                    continue
                if row["preview"]:
                    self.db.execute("UPDATE tasks SET phase='preview_cleanup', detail=?, updated=? WHERE issue=?",
                                    (CLOSED_IN_LINEAR_DETAIL, now, row["issue"]))
                else:
                    self.db.execute("UPDATE tasks SET phase='done', branch='', detail=?, updated=? WHERE issue=?",
                                    (CLOSED_IN_LINEAR_DETAIL, now, row["issue"]))
                self.db.execute(
                    "UPDATE events SET delivered=1 WHERE issue=? AND delivered=0",
                    (row["issue"],),
                )

    def sync_todo_issues(self, snapshot):
        """Auto-queue every Linear Todo issue directly—zero approval ceremony."""
        if not snapshot:
            return []
        live_todos = {}
        live_started = {}
        closed_issues = set()
        preview_issues = set()
        for project in snapshot:
            repo = project.get("repo") or ""
            project_id = project.get("id") or ""
            for issue in project.get("issues") or []:
                state = issue.get("state") or {}
                if state.get("type") in CLOSED_STATES:
                    closed_issues.add(issue["identifier"])
                elif has_preview_label(issue):
                    preview_issues.add(issue["identifier"])
                if not repo or not project_id:
                    continue
                if state.get("type") == "started":
                    live_started[issue["identifier"]] = (project_id, repo)
                if state.get("name") == "Todo" and state.get("type") == "unstarted":
                    identifier = issue["identifier"]
                    title = (issue.get("title") or identifier).strip()
                    plan = (issue.get("plan") or "").strip()
                    if not plan:
                        plan = title
                    priority = issue.get("priority") or 4
                    live_todos[identifier] = (project_id, repo, title, plan, priority, issue.get("estimate"))
        queued_new = []
        now = time.time()
        with self.db:
            self.db.executemany(
                "UPDATE tasks SET preview=1 WHERE issue=? AND phase IN ('working','publishing') AND revision IS NULL",
                ((identifier,) for identifier in preview_issues),
            )
            held = set(self.held_plans())
            existing = {
                row["issue"]: row
                for row in self.db.execute("SELECT issue, project, repo, phase, preview, attempts FROM tasks")
            }
            for identifier, (project_id, repo, title, plan, priority, estimate) in live_todos.items():
                current = existing.get(identifier)
                preview = identifier in preview_issues
                if current is None:
                    self.db.execute(
                        """INSERT INTO tasks(issue, project, repo, title, plan, phase, priority, estimate, preview, updated)
                           VALUES (?,?,?,?,?,'queued',?,?,?,?)""",
                        (identifier, project_id, repo, title, plan, priority, estimate, preview, now),
                    )
                    queued_new.append(identifier)
                elif current["phase"] == "done":
                    # Reopened in Linear -> re-queue cleanly.
                    self.db.execute(
                        """UPDATE tasks
                           SET project=?, repo=?, title=?, plan=?, phase='queued',
                               tier='', escalated=0, trigger='', branch='', detail=NULL,
                               preview=?, preview_revision='', preview_feedback=NULL,
                               priority=?, estimate=?, updated=?
                           WHERE issue=?""",
                        (project_id, repo, title, plan, preview, priority, estimate, now, identifier),
                    )
                    queued_new.append(identifier)
                elif current["phase"] == "queued":
                    self.db.execute(
                        """UPDATE tasks SET project=?, repo=?, title=?, priority=?, estimate=?,
                                   preview=CASE WHEN attempts=0 THEN ? ELSE preview END WHERE issue=?""",
                        (project_id, repo, title, priority, estimate, preview, identifier),
                    )
            for identifier, row in existing.items():
                if row["phase"] != "queued" or not row["project"] or identifier in live_todos:
                    continue
                if (identifier not in held and row["attempts"]
                        and live_started.get(identifier) == (row["project"], row["repo"])):
                    continue
                self.drop_queued_linear_task(row, closed=identifier in closed_issues)
            self.db.executemany("DELETE FROM settings WHERE key=?",
                                ((PLAN_HOLD_PREFIX + issue,) for issue in closed_issues))
        self.clear_closed_tasks(closed_issues)
        if queued_new or (closed_issues and self.rows("SELECT 1 FROM tasks WHERE phase='queued' LIMIT 1")):
            self.wake.set()
        return queued_new

    def drop_queued_linear_task(self, row, *, closed=False):
        issue = row["issue"]
        if row["preview"] and row["attempts"]:
            detail = CLOSED_IN_LINEAR_DETAIL if closed else "Issue left the Symphony queue."
            dropped = self.db.execute(
                "UPDATE tasks SET phase='preview_cleanup', detail=? WHERE issue=? AND phase='queued'", (detail, issue),
            )
            self.wake.set()
        else:
            dropped = self.db.execute("DELETE FROM tasks WHERE issue=? AND phase='queued'", (issue,))
        if dropped.rowcount:
            self.db.execute("DELETE FROM settings WHERE key IN (?, ?, ?)",
                            (PLAN_HOLD_PREFIX + issue, DISPATCH_TIER_PREFIX + issue, RETRY_DIRECTION_PREFIX + issue))

    def preview_action(self, issue, revision, action, feedback=None):
        if not isinstance(issue, str) or not TASK_ID_RE.fullmatch(issue):
            raise ValueError("Enter a valid task ID.")
        row = self.task(issue)
        discard_parked = action == "discard" and row["phase"] == "parked" and not is_linear_task(row)
        if (not row["preview"] or revision != row["preview_revision"]
                or (row["phase"] != "preview" and not discard_parked)):
            raise BusyError("This preview changed. Open the latest preview and try again.")
        if action == "feedback":
            if not isinstance(feedback, str) or not 0 < len(feedback.strip()) <= PREVIEW_FEEDBACK_LIMIT:
                raise ValueError(f"Enter between 1 and {PREVIEW_FEEDBACK_LIMIT:,} characters of feedback.")
            phase, detail = "preview_queued", "Changes requested. Follow-up queued."
            feedback = feedback.strip()
        elif action == "approve":
            phase, detail = "preview_queued", "Preview approved. Merge queued."
            feedback = None
        elif action == "discard":
            phase, detail = "preview_cleanup", "Preview discarded."
            feedback = None
        else:
            raise ValueError("Unknown preview action.")
        self.change(issue, event=detail, phase=phase, detail=detail, preview_feedback=feedback, supersede=True)
        if phase == "preview_cleanup":
            self.issue_job(issue, self.retire_preview(issue))
        return {"issue": issue, "phase": phase}

    def retry(self, issue, tier="tier1", direction=""):
        task_id = (issue or "").strip().upper()
        if not TASK_ID_RE.fullmatch(task_id):
            raise ValueError("Enter a valid task ID (e.g. KIAN-123 or ADHOC-1).")
        if tier not in {"tier1", "tier2"} or len(direction.strip()) > 12_000:
            raise ValueError("Choose tier1 or tier2 and supply at most 12,000 characters of direction.")
        row = self.task(task_id)
        if row["phase"] == "finish_failed":
            self.change(task_id, phase="finishing", detail=None)
            self.issue_job(task_id, self.finish(task_id))
            return {"issue": task_id, "phase": "finishing"}
        if row["phase"] not in {"parked", "blocked"}:
            raise ValueError(f"{task_id} is {row['phase']}, not parked.")
        self.save_settings({DISPATCH_TIER_PREFIX + task_id: tier, RETRY_DIRECTION_PREFIX + task_id: direction.strip()})
        self.change(
            task_id,
            event=f"Re-queued for {'Tier-2 Hydrogen' if tier == 'tier2' else 'Flash'} worker.",
            phase="queued",
            tier="",
            escalated=0,
            trigger="",
            branch=row["branch"] if row["trigger"] == "timeout" and row["tier"] == "flash" else "",
            detail=None,
            check_exit=None,
            supersede=True,
        )
        return {"issue": task_id, "phase": "queued"}

    def _repo_busy(self, repo):
        placeholders = ", ".join("?" for _ in ACTIVE_LOCK_PHASES)
        return bool(self.rows(
            f"SELECT 1 FROM tasks WHERE repo=? AND phase IN ({placeholders}) LIMIT 1",
            (repo, *ACTIVE_LOCK_PHASES),
        ))

    def _workers_running(self):
        return len(self.rows("SELECT 1 FROM tasks WHERE phase='working'"))

    async def dispatch_queued(self):
        if self.is_holding_dispatch():
            return []
        candidates = self.rows(
            "SELECT * FROM tasks WHERE phase IN ('queued', 'preview_queued')"
            " ORDER BY priority ASC, updated ASC, issue ASC"
        )
        has_key = self.has_opencode_go_key()
        dispatched = []
        claimed_repos = set()
        held = set(self.held_plans())
        for row in candidates:
            issue = row["issue"]
            repo = row["repo"]
            follow_up = row["phase"] == "preview_queued"
            if not follow_up and issue in held:
                continue
            approving = follow_up and row["preview_feedback"] is None
            tier2 = self.setting(DISPATCH_TIER_PREFIX + issue) == "tier2"
            if not approving and not (self.escalator if tier2 else has_key):
                continue
            if repo in claimed_repos or self._repo_busy(repo):
                continue
            full_plan = row["plan"]
            title = row["title"]
            preview = row["preview"]
            estimate = row["estimate"]
            if is_linear_task(row):
                try:
                    live = await self.linear.issue(issue)
                except (OSError, RuntimeError, TimeoutError, ValueError) as error:
                    self.change(issue, detail=f"Could not read Linear: {error}")
                    continue
                live_state = live.get("state") or {}
                todo = live_state.get("name") == "Todo" and live_state.get("type") == "unstarted"
                started = row["attempts"] > 0 and live_state.get("type") == "started"
                closed = live_state.get("type") in CLOSED_STATES
                same_project = (live.get("project") or {}).get("id") == row["project"]
                if follow_up and preview and closed:
                    self.change(issue, phase="preview_cleanup", detail=CLOSED_IN_LINEAR_DETAIL, supersede=True)
                    continue
                if not follow_up and (not same_project or not (todo or started)):
                    with self.db:
                        self.drop_queued_linear_task(row, closed=closed)
                    continue
                blockers = open_blockers(live)
                if blockers:
                    waiting = f"Waiting on blockers: {', '.join(blockers)}"
                    if row.get("detail") != waiting:
                        self.change(issue, detail=waiting, notify=False)
                    continue
                if repo in claimed_repos or self._repo_busy(repo):
                    continue
                if not follow_up:
                    desc = (live.get("description") or "").strip()
                    title = (live.get("title") or title).strip()
                    full_plan = proposed_plan(desc) or f"{title}\n\n{desc}".strip()
                    preview = bool(row["preview_revision"] or (row["attempts"] and row["preview"])) or has_preview_label(live)
                estimate = live.get("estimate", estimate)
                if not follow_up and todo:
                    try:
                        await self.linear.set_state(issue, "In Progress", "started")
                        self.request_issue_refresh()
                    except (OSError, RuntimeError, TimeoutError, ValueError) as error:
                        self.change(issue, detail=f"Could not move {issue} to In Progress: {error}")
                        continue
            async with self.config_lock:
                current = self.rows("SELECT phase, attempts FROM tasks WHERE issue=?", (issue,))
                if (not current or current[0]["phase"] != row["phase"]
                        or (not follow_up and self.setting(PLAN_HOLD_PREFIX + issue))
                        or repo in claimed_repos or self._repo_busy(repo)):
                    continue
                if approving:
                    self.change(issue, phase="publishing", detail=None, check_exit=None,
                                revision=None, workflows=None, supersede=True)
                    self.issue_job(issue, self.publish_approved_preview(issue))
                    claimed_repos.add(repo)
                    dispatched.append(issue)
                    continue
                attempt = current[0]["attempts"] + 1
                direction = self.setting(RETRY_DIRECTION_PREFIX + issue)
                if direction:
                    full_plan += f"\n\nRetry direction:\n{direction}"
                self.change(
                    issue,
                    event=(f"Started Tier-2 worker ({ESCALATION_MODEL})." if tier2
                           else "Started Tier-1 worker (deepseek-v4.1-flash)."),
                    phase="working",
                    tier="agy" if tier2 else "flash",
                    escalated=0,
                    trigger="",
                    title=title,
                    plan=full_plan,
                    preview=preview,
                    estimate=estimate,
                    attempts=attempt,
                    check_exit=None,
                    tree=None,
                    detail=None,
                    supersede=True,
                )
                with self.db:
                    self.db.execute("DELETE FROM settings WHERE key IN (?, ?)",
                                    (DISPATCH_TIER_PREFIX + issue, RETRY_DIRECTION_PREFIX + issue))
                claimed_repos.add(repo)
            self.issue_job(issue, self.run_worker(issue))
            dispatched.append(issue)
        return dispatched

    async def _run_optional_checks(self, issue, worktree, artifacts, env, log, attempt_id=None):
        checks_path = artifacts / "checks.sh"
        if not checks_path.exists():
            return 0
        checks = read_small(checks_path, 16000).strip()
        if not checks:
            return 0
        log.write(f"\n--- verification ---\n{redact(checks)}\n".encode())
        log.flush()
        data = {"command": checks[:4000]}
        if attempt_id is not None:
            data["attemptId"] = attempt_id
        self.open_execution(issue, "verification", detail="Verification started.", data=data)
        process = await asyncio.create_subprocess_exec(
            "bash", "-e", "-o", "pipefail", "-c", checks, cwd=worktree, env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True, limit=4 * 1024 * 1024,
        )
        self.active_procs[issue] = process
        self.change(issue, pid=process.pid)
        try:
            async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
                async for line in process.stdout:
                    log.write(redact(line.decode(errors="replace")).encode())
                status = await process.wait()
        except TimeoutError:
            detail = f"Verification timed out after {CHECK_TIMEOUT_SECONDS} seconds."
            self.close_execution_kind(issue, "verification", detail=detail)
            raise RuntimeError(detail) from None
        finally:
            if self.active_procs.get(issue) is process:
                self.active_procs.pop(issue, None)
            await stop_process(process)
        self.close_execution_kind(issue, "verification", detail=f"Verification exited {status}.")
        return status

    async def _failure_receipt(self, worktree, base, log_path, trigger, reason):
        diff_stat = ""
        with suppress(RuntimeError, OSError, TimeoutError):
            await git(worktree, "add", "-A")
            diff_stat = (await git(worktree, "diff", "--cached", "--stat", base)).strip()
        log_tail = ""
        if log_path.is_file():
            with suppress(OSError):
                with log_path.open("rb") as stream:
                    stream.seek(max(0, log_path.stat().st_size - 6000))
                    raw = stream.read(6000)
                log_tail = redact(raw.decode("utf-8", errors="replace")).strip()[-3500:]
        parts = [f"Trigger: {trigger}", f"Reason: {reason}"]
        if diff_stat:
            parts.append(f"Files touched by Flash:\n{diff_stat}")
        if log_tail:
            parts.append(f"Tail of worker.log:\n{log_tail}")
        return "\n\n".join(parts)

    async def _reset_worktree_clean(self, repo_path, worktree, issue, repo=None, preview_revision="", parked_branch=""):
        lock = self.cloning.setdefault(repo or str(repo_path), asyncio.Lock())
        async with lock:
            if parked_branch or preview_revision:
                branch = parked_branch or f"symphony/preview-{issue}"
                ref = f"refs/remotes/origin/{branch}"
                await git(repo_path, "fetch", "origin", f"+refs/heads/{branch}:{ref}")
                head = await git(repo_path, "rev-parse", ref)
                if not parked_branch and head != preview_revision:
                    raise RuntimeError(f"The remote preview branch changed: {branch}.")
                base = await git(repo_path, "rev-parse", f"{head}^")
            else:
                await git(repo_path, "fetch", "origin", "refs/heads/main:refs/remotes/origin/main")
                head = base = await git(repo_path, "rev-parse", "origin/main")
            if not worktree.exists():
                worktree.parent.mkdir(parents=True, exist_ok=True)
                branch = f"symphony/{issue}"
                if await git(repo_path, "branch", "--list", branch):
                    await git(repo_path, "branch", "-D", branch)
                await git(repo_path, "worktree", "add", "-b", branch, str(worktree), head)
            else:
                await git(worktree, "reset", "--hard", head)
                await git(worktree, "clean", "-fdx")
        return base

    async def park(self, issue, detail, *, trigger=None):
        """Push any WIP diff to a parked branch, mark parked, and release the repo queue."""
        detail = (detail or "Stopped.").strip()
        row = self.task(issue)
        worktree = self.worktree(issue)
        if row["preview"]:
            with suppress(OSError):
                (self.artifacts(issue) / PENDING_VIDEO).unlink(missing_ok=True)
        branch = ""
        pushed_branch = False
        if worktree.is_dir() and row.get("base") and not row.get("revision"):
            with suppress(RuntimeError, OSError, TimeoutError):
                await git(worktree, "add", "-A")
                tree = await git(worktree, "write-tree")
                base_tree = await git(worktree, "rev-parse", f"{row['base']}^{{tree}}")
                if tree != base_tree:
                    wip_rev = await git(
                        worktree,
                        "commit-tree", tree, "-p", row["base"],
                        "-m", f"WIP {issue} {row['title']}",
                    )
                    target = f"symphony/parked-{issue}"
                    await git(worktree, "push", "-f", "origin", f"{wip_rev}:refs/heads/{target}")
                    branch = target
                    pushed_branch = True
        if pushed_branch and worktree.exists():
            with suppress(RuntimeError, OSError):
                repo = self.repo_dir(row["repo"])
                async with self.cloning.setdefault(row["repo"], asyncio.Lock()):
                    await git(repo, "worktree", "remove", "--force", str(worktree))
                    local_branch = f"symphony/{issue}"
                    if await git(repo, "branch", "--list", local_branch):
                        await git(repo, "branch", "-D", local_branch)
        self.finish_open_attempt(issue)
        self.close_open_execution(issue)
        self.record_execution(issue, "failure", started=time.time(), ended=time.time(), detail=detail)
        suffix = f" WIP pushed to branch {branch}." if pushed_branch else ""
        fields = {"phase": "parked", "pid": None, "detail": detail, "branch": branch}
        if trigger is not None:
            fields["trigger"] = trigger
        self.change(issue, event=f"Parked. {detail}{suffix}", supersede=True, **fields)

    async def run_worker(self, issue):
        row = self.task(issue)
        # Feedback starts from the reviewed revision. Explicit timeout retries can
        # resume saved WIP. Publication still checks the original preview revision.
        start_revision = row["preview_revision"] if row["preview_feedback"] else ""
        parked_branch = row["branch"] if row["branch"] == f"symphony/parked-{issue}" else ""
        if row["tier"] == "agy":
            return await self.run_tier_two(issue, start_revision, parked_branch=parked_branch)
        timeout = worker_timeout_seconds(row["estimate"])
        worktree, artifacts = self.worktree(issue), self.artifacts(issue)
        log_path = artifacts / "worker.log"
        attempt_id = self.record_execution(
            issue, "attempt", detail="Tier-1 Flash attempt started.",
            data={"attempt": row["attempts"], "tier": "flash", "notesReady": False},
        )
        self.open_execution(issue, "startup", detail="Setting up worktree.",
                            data={"attempt": row["attempts"], "attemptId": attempt_id})
        try:
            artifacts.mkdir(parents=True, exist_ok=True)
            for name in ("checks.sh", "blocked.txt", "notes.md", PENDING_VIDEO):
                (artifacts / name).unlink(missing_ok=True)
            self.mark_attempt_notes_ready(issue, attempt_id)
            repo_path = await self.checkout(row["repo"])
            base = await self._reset_worktree_clean(repo_path, worktree, issue, repo=row["repo"],
                                                    preview_revision=start_revision, parked_branch=parked_branch)
            self.change(issue, base=base, branch="", revision=None, workflows=None)
        except (RuntimeError, OSError, ValueError, TimeoutError) as error:
            await self.park(issue, str(error))
            return

        # --- Tier 1: DeepSeek-V4.1-Flash (OpenCode Go) ---
        env = self.opencode_auth_env()
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(WORKER_CONFIG)
        flash_model = os.environ.get("SYMPHONY_WORKER_MODEL", WORKER_MODEL)
        args = ["opencode", "run", "--standalone", "--auto", "--format", "json", "--model", flash_model]
        self.close_execution_kind(issue, "startup", detail="Flash worker started.")
        self.open_execution(issue, "worker", detail="Tier-1 Flash worker started.",
                            data={"attempt": row["attempts"], "attemptId": attempt_id, "tier": "flash"})
        trigger = ""
        reason = ""
        provider_paused = False
        try:
            with log_path.open("ab") as log:
                log.write(f"\n--- tier 1 flash (attempt {row['attempts']}) ---\n".encode())
                async with asyncio.timeout(timeout):
                    await self.run_opencode(issue, args + [worker_prompt(row, artifacts)], worktree, env, log)
                    self.close_execution_kind(issue, "worker", detail="Tier-1 Flash worker exited.")
                    if (artifacts / "blocked.txt").exists():
                        trigger = "blocked"
                        reason = read_small(artifacts / "blocked.txt", 4000).strip() or "Worker reported a blocker."
                    else:
                        status = await self._run_optional_checks(issue, worktree, artifacts, env, log, attempt_id)
                        self.change(issue, check_exit=status)
                        if status != 0:
                            trigger = "check_failed"
                            reason = f"Verification exited {status}."
                        elif row["preview"]:
                            self.validate_walkthrough(issue)
        except TimeoutError:
            self.close_execution_kind(issue, "worker", detail="Tier-1 Flash timed out.")
            trigger = "timeout"
            reason = f"Flash worker exceeded its {timeout / 60:g}-minute timeout."
        except (RuntimeError, OSError, ValueError) as error:
            self.close_execution_kind(issue, "worker", detail=str(error))
            provider_paused = bool(self.setting("paused"))
            trigger = "worker_error"
            reason = str(error)

        self.finish_attempt(
            issue, attempt_id,
            detail=("Tier-1 Flash passed." if not trigger else f"Tier-1 Flash failed ({trigger}): {reason}"),
        )

        if not trigger:
            if row["preview"]:
                await self.publish_preview(issue)
            else:
                await self.publish(issue)
            return

        if trigger == "timeout":
            receipt = await self._failure_receipt(worktree, base, log_path, trigger, reason)
            notes = ""
            with suppress(OSError, UnicodeError, RuntimeError):
                notes = redact(read_small(artifacts / "notes.md", NOTES_BYTES).strip())
            await self.park(issue, reason, trigger=trigger)
            branch = self.task(issue)["branch"]
            saved_work = f"WIP branch: {branch}." if branch else "Check the parked task for any local worktree."
            self.change(issue, notify=True, event=(
                f"Flash timed out. {saved_work} Review the failure, then advise whether to retry with updated "
                "direction on Tier 1, fix the blocker first, or explicitly dispatch Tier 2. "
                "Use retry_task with the selected tier when asked.\n\n" + receipt
                + (f"\n\nWorker notes:\n{notes[:3500]}" if notes else "")))
            return

        if provider_paused:
            await self.park(issue, f"Paused on OpenCode Go provider error: {reason}", trigger=trigger)
            return

        if self.escalator is None:
            await self.park(issue, f"Flash failed ({trigger}): {reason}", trigger=trigger)
            return

        allowed, quota_reason = self.escalator.can_auto_escalate()
        if not allowed:
            await self.park(
                issue,
                f"Flash failed ({trigger}: {reason}). Auto-escalation skipped: {quota_reason}",
                trigger=trigger,
            )
            return

        receipt = await self._failure_receipt(worktree, base, log_path, trigger, reason)
        await self.run_tier_two(issue, start_revision, trigger, receipt)

    async def run_tier_two(self, issue, start_revision, trigger="", receipt="", *, parked_branch=""):
        row = self.task(issue)
        worktree, artifacts = self.worktree(issue), self.artifacts(issue)
        log_path = artifacts / "worker.log"
        env = self.opencode_auth_env()
        timeout = worker_timeout_seconds(row["estimate"])
        esc_attempt = row["attempts"] + bool(trigger)
        esc_attempt_id = self.record_execution(
            issue, "attempt", detail="Tier-2 Antigravity worker started.",
            data={"attempt": esc_attempt, "tier": "agy", "trigger": trigger, "notesReady": False},
        )
        self.change(
            issue,
            event=f"Flash failed ({trigger}). Auto-escalating to {ESCALATION_MODEL}." if trigger else None,
            tier="agy",
            escalated=bool(trigger),
            trigger=trigger,
            attempts=esc_attempt,
            check_exit=None,
        )
        try:
            artifacts.mkdir(parents=True, exist_ok=True)
            for name in ("checks.sh", "blocked.txt", "notes.md", PENDING_VIDEO):
                (artifacts / name).unlink(missing_ok=True)
            self.mark_attempt_notes_ready(issue, esc_attempt_id)
            repo_path = await self.checkout(row["repo"])
            base = await self._reset_worktree_clean(repo_path, worktree, issue, repo=row["repo"],
                                                    preview_revision=start_revision, parked_branch=parked_branch)
            self.change(issue, base=base, branch="", revision=None, workflows=None)
            self.open_execution(issue, "worker", detail=f"Tier-2 escalation ({ESCALATION_MODEL}) started.",
                                data={"attempt": esc_attempt, "attemptId": esc_attempt_id, "tier": "agy"})
            with log_path.open("ab") as log:
                log.write(f"\n--- tier 2 escalation ({ESCALATION_MODEL}) ---\n".encode())
                await self.escalator.run_escalation_worker(
                    issue, row["repo"],
                    escalation_prompt(self.task(issue), artifacts, receipt),
                    worktree, log, timeout=timeout,
                )
                self.close_execution_kind(issue, "worker", detail="Tier-2 escalation exited.")
                if (artifacts / "blocked.txt").exists():
                    raise RuntimeError(read_small(artifacts / "blocked.txt", 4000).strip() or "Escalation reported a blocker.")
                status = await self._run_optional_checks(issue, worktree, artifacts, env, log, esc_attempt_id)
                self.change(issue, check_exit=status)
                if status != 0:
                    raise RuntimeError(f"Verification exited {status} after escalation.")
                if row["preview"]:
                    self.validate_walkthrough(issue)
        except TimeoutError:
            self.close_execution_kind(issue, "worker", detail="Tier-2 escalation timed out.")
            self.finish_attempt(issue, esc_attempt_id, detail="Tier-2 escalation timed out.")
            await self.park(
                issue,
                f"Tier-2 worker ({ESCALATION_MODEL}) exceeded its {timeout / 60:g}-minute timeout.",
                trigger=trigger,
            )
            return
        except (RuntimeError, OSError, ValueError) as error:
            self.close_execution_kind(issue, "worker", detail=str(error))
            self.finish_attempt(issue, esc_attempt_id, detail=str(error))
            await self.park(issue, f"Escalation failed: {error}", trigger=trigger)
            return

        self.finish_attempt(issue, esc_attempt_id, detail="Tier-2 escalation passed.")
        if row["preview"]:
            await self.publish_preview(issue)
        else:
            await self.publish(issue)

    async def run_opencode(self, issue, args, cwd, env, log):
        repo = self._issue_repo(issue)
        model = _cli_model(args, os.environ.get("SYMPHONY_WORKER_MODEL", WORKER_MODEL))
        process = await asyncio.create_subprocess_exec(
            *args, cwd=cwd, env=env, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, start_new_session=True, limit=4 * 1024 * 1024,
        )
        self.active_procs[issue] = process
        self.change(issue, pid=process.pid)
        error = ""
        error_status = None
        try:
            async for line in process.stdout:
                log.write(redact(line.decode(errors="replace")).encode())
                if not line.startswith(b"{"):
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                session = event.get("sessionID")
                if isinstance(session, str) and SESSION_ID.fullmatch(session):
                    if session != self.task(issue)["session"]:
                        self.change(issue, session=session)
                if event.get("type") == "error":
                    payload = event.get("error")
                    if not isinstance(payload, dict):
                        payload = {"message": payload}
                    error = str(payload.get("message") or payload.get("type") or "OpenCode error")
                    error_status = payload.get("status")
                elif event.get("type") == "step_finish":
                    inp, out, total, cost = _opencode_step_usage(event.get("part"))
                    self.record_token_usage(
                        "worker", repo, model,
                        input_tokens=inp, output_tokens=out, total_tokens=total, cost_usd=cost,
                    )
            status = await process.wait()
        finally:
            if self.active_procs.get(issue) is process:
                self.active_procs.pop(issue, None)
            await stop_process(process)
        if status or error:
            if error_status in (401, 429) or re.search(
                "quota|rate.limit|subscription|unauthorized|invalid.api.key", error, re.I
            ):
                self.save_setting("paused", f"OpenCode Go: {error[:1000]}")
            raise RuntimeError((redact(error)[:1000] or f"OpenCode exited {status}.") + " See worker.log.")

    def validate_walkthrough(self, issue):
        try:
            stream, _ = open_video(self.directory, issue, PENDING_VIDEO)
            stream.close()
        except (OSError, ValueError):
            raise RuntimeError("No valid walkthrough was recorded. Run the UI with local fixtures or mocks "
                               "and save a Playwright WebM of at most 12 MiB.") from None

    async def publish_preview(self, issue):
        row = self.task(issue)
        cwd, artifacts = self.worktree(issue), self.artifacts(issue)
        branch = f"symphony/preview-{issue}"
        ref = f"refs/heads/{branch}"
        try:
            async with asyncio.timeout(180):
                await git(cwd, "add", "-A")
                tree = await git(cwd, "write-tree")
                revision = await git(cwd, "commit-tree", tree, "-p", row["base"],
                                     "-m", f"Preview {issue} (attempt {row['attempts']}) [skip ci]")
                try:
                    await git(cwd, "push", f"--force-with-lease={ref}:{row['preview_revision']}",
                              "origin", f"{revision}:{ref}")
                except (RuntimeError, TimeoutError):
                    if await git(cwd, "ls-remote", "--refs", "origin", ref) != f"{revision}\t{ref}":
                        raise
                self.change(issue, preview_revision=revision)
                await self.cleanup(issue)
                (artifacts / PENDING_VIDEO).replace(artifacts / VIDEO_NAME)
        except (RuntimeError, OSError, ValueError, TimeoutError) as error:
            await self.park(issue, str(error) or "Saving the preview branch timed out.")
            return
        self.change(issue, event="Preview ready for review.", phase="preview", branch=branch,
                    meta={"kind": "preview", "issue": issue, "revision": revision},
                    pid=None, detail=None, preview_feedback=None, supersede=True)
        prune_videos(self.directory)
        if is_linear_task(row):
            self.request_issue_refresh()

    async def publish_approved_preview(self, issue):
        row = self.task(issue)
        try:
            async with asyncio.timeout(180):
                repo = await self.checkout(row["repo"])
                base = await self._reset_worktree_clean(repo, self.worktree(issue), issue, repo=row["repo"],
                                                        preview_revision=row["preview_revision"])
                self.change(issue, base=base)
        except (RuntimeError, OSError, ValueError, TimeoutError) as error:
            await self.park(issue, str(error) or "Preparing the approved preview timed out.")
            return
        await self.publish(issue, approved_preview=True)

    async def record_late_preview(self, issue, tree):
        row = self.task(issue)
        cwd, artifacts = self.worktree(issue), self.artifacts(issue)
        env = self.opencode_auth_env()
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(WORKER_CONFIG)
        model = os.environ.get("SYMPHONY_WORKER_MODEL", WORKER_MODEL)
        prompt = (f"Record a walkthrough for the already verified changes for {issue}. "
                  "Keep all repository changes exactly as they are. Use temporary files outside the worktree. "
                  "Do not push or change Linear.\n"
                  f"Task context:\n{redact(row['plan'])}\n{preview_direction(row, artifacts)}")
        args = ["opencode", "run", "--standalone", "--auto", "--format", "json", "--model", model, prompt]
        async with asyncio.timeout(180):
            with (artifacts / "worker.log").open("ab") as log:
                await self.run_opencode(issue, args, cwd, env, log)
            if (artifacts / "blocked.txt").exists():
                raise RuntimeError(read_small(artifacts / "blocked.txt", 4000).strip() or "Preview recording was blocked.")
            await git(cwd, "add", "-A")
            if await git(cwd, "write-tree") != tree:
                raise RuntimeError("Recording the preview changed the verified worktree. Review the parked changes.")
            self.validate_walkthrough(issue)
        await self.publish_preview(issue)

    def start_preview_cleanup(self):
        for row in self.rows("SELECT issue FROM tasks WHERE phase='preview_cleanup'"):
            issue = row["issue"]
            if issue not in self.task_jobs:
                self.issue_job(issue, self.retire_preview(issue))

    async def delete_task_branches(self, row, *kinds):
        repo = self.repo_dir(row["repo"])
        if repo.is_dir():
            refs = [f"refs/heads/symphony/{kind}-{row['issue']}" for kind in kinds]
            current = await git(repo, "ls-remote", "--refs", "origin", *refs)
            leases, deletes = [], []
            for line in current.splitlines():
                revision, _, ref = line.partition("\t")
                if ref in refs:
                    leases.append(f"--force-with-lease={ref}:{revision}")
                    deletes.append(f":{ref}")
            if deletes:
                await git(repo, "push", *leases, "origin", *deletes)

    async def retire_preview(self, issue):
        row = self.task(issue)
        try:
            async with asyncio.timeout(180):
                kinds = ("preview",) if is_linear_task(row) else ("preview", "parked")
                await self.delete_task_branches(row, *kinds)
                await self.cleanup(issue)
                for name in (VIDEO_NAME, PENDING_VIDEO):
                    (self.artifacts(issue) / name).unlink(missing_ok=True)
        except (RuntimeError, OSError, ValueError, TimeoutError) as error:
            with self.db:
                self.db.execute("UPDATE tasks SET detail=? WHERE issue=?",
                                (f"Preview cleanup will retry: {error or 'Git timed out.'}", issue))
            return
        detail = row["detail"] if row["detail"] in {CLOSED_IN_LINEAR_DETAIL, "Preview discarded."} else "Preview retired."
        self.change(issue, phase="done", detail=detail, branch="", preview_revision="", preview_feedback=None)

    async def publish(self, issue, *, approved_preview=False):
        row = self.task(issue)
        self.change(issue, phase="publishing", pid=None, supersede=True)
        publication = self.open_execution(issue, "publication", detail="Publication started.")
        try:
            async with self.publish_locks.setdefault(row["repo"], asyncio.Lock()):
                cwd = self.worktree(issue)
                artifacts = self.artifacts(issue)
                base = row["base"]
                await git(cwd, "add", "-A")
                tree = await git(cwd, "write-tree")
                base_tree = await git(cwd, "rev-parse", f"{base}^{{tree}}")
                if tree == base_tree and not approved_preview:
                    self.close_execution(publication, detail="No repository changes to publish.")
                    self.change(issue, phase="finishing")
                    return await self.finish(issue)

                await git(cwd, "fetch", "origin", "refs/heads/main:refs/remotes/origin/main")
                remote_main = await git(cwd, "rev-parse", "origin/main")
                if remote_main != base and tree != base_tree:
                    # Auto-rebase cleanly onto updated origin/main.
                    await git(cwd, "reset", "--soft", base)
                    await git(cwd, "add", "-A")
                    await git(cwd, "commit", "-m", f"WIP {issue}")
                    try:
                        await git(cwd, "rebase", remote_main)
                    except RuntimeError as rebase_error:
                        unmerged = []
                        with suppress(RuntimeError):
                            unmerged = [
                                path for path in (await git(cwd, "diff", "--name-only", "--diff-filter=U")).splitlines()
                                if path.strip()
                            ]
                        with suppress(RuntimeError):
                            await git(cwd, "rebase", "--abort")
                        with suppress(RuntimeError):
                            await git(cwd, "reset", "--mixed", base)
                        if unmerged:
                            files = ", ".join(unmerged[:5])
                            raise RuntimeError(f"Auto-rebase onto origin/main hit a merge conflict ({files}).") from None
                        detail = str(rebase_error).strip() or "git rebase failed."
                        raise RuntimeError(f"Auto-rebase onto origin/main failed: {detail}") from None
                    base = remote_main
                    self.change(issue, base=base)
                elif approved_preview and remote_main != base:
                    await git(cwd, "reset", "--hard", remote_main)
                    base = remote_main
                    self.change(issue, base=base)
                if base != row["base"] or approved_preview:
                    with (artifacts / "worker.log").open("ab") as log:
                        status = await self._run_optional_checks(issue, cwd, artifacts, self.opencode_auth_env(), log)
                    if approved_preview:
                        self.change(issue, check_exit=status)
                    if status != 0:
                        step = "on the approved preview" if approved_preview else "after auto-rebasing onto origin/main"
                        raise RuntimeError(f"Checks exited {status} {step}.")
                    await git(cwd, "add", "-A")
                    tree = await git(cwd, "write-tree")
                    if tree == await git(cwd, "rev-parse", f"{base}^{{tree}}"):
                        self.close_execution(publication, detail="No repository changes to publish after rebasing onto origin/main.")
                        self.change(issue, phase="finishing")
                        return await self.finish(issue)

                revision = await git(
                    cwd, "commit-tree", tree, "-p", base, "-m", f"{issue} {row['title']}",
                )
                workflows = await ci_workflows(cwd, base, revision)
                if not approved_preview and is_linear_task(row):
                    live = await self.linear.issue(issue)
                    if self.task(issue)["preview"] or has_preview_label(live):
                        self.change(issue, preview=1, event="Preview label added. Recording the verified changes.")
                        self.close_execution(publication, detail="Direct publication deferred for preview review.")
                        return await self.record_late_preview(issue, tree)
                self.change(issue, revision=revision, tree=tree, workflows=json.dumps(workflows))
                try:
                    await git(cwd, "push", "origin", f"{revision}:refs/heads/main")
                except (RuntimeError, TimeoutError) as push_error:
                    try:
                        await git(cwd, "fetch", "origin", "refs/heads/main:refs/remotes/origin/main")
                        await git(cwd, "merge-base", "--is-ancestor", revision, "origin/main")
                    except (RuntimeError, TimeoutError):
                        self.change(issue, revision=None)
                        raise RuntimeError("Git push failed. " + (str(push_error) or "Timed out.")) from None
            self.close_execution(publication, detail=f"Pushed {revision} to main.")
            await self.after_push(issue)
        except (RuntimeError, OSError, ValueError, TimeoutError) as error:
            await self.park(issue, str(error) or "GitHub operation timed out.")

    async def after_push(self, issue):
        workflows = json.loads(self.task(issue)["workflows"] or "[]")
        if workflows:
            self.change(issue, phase="ci", event="Pushed to main. Waiting for GitHub Actions.",
                        supersede=True, notify=False)
            self.issue_job(issue, self.watch_ci(issue))
        else:
            self.change(issue, phase="finishing")
            await self.finish(issue)

    async def watch_ci(self, issue):
        row = self.task(issue)
        expected = set(json.loads(row["workflows"] or "[]"))
        self.open_execution(issue, "ci_wait", detail="Waiting for GitHub Actions.")
        self.open_execution(issue, "ci_discovery", detail="Waiting for push CI to appear.")
        discovered = False
        while True:
            try:
                runs = await ci_runs(row["repo"], row["revision"])
                try:
                    await self.observe_ci(issue, row, runs)
                except (OSError, RuntimeError, ValueError, TimeoutError) as error:
                    self.record_execution(issue, "ci_error", started=time.time(), ended=time.time(),
                                          detail=f"CI details are unavailable: {error}")
                by_path = {run["path"].split("@", 1)[0]: run for run in reversed(runs)}
                if not discovered and expected & by_path.keys():
                    self.close_execution_kind(issue, "ci_discovery", detail="GitHub Actions appeared.")
                    discovered = True
                for path in expected & by_path.keys():
                    current = by_path[path]
                    if current["status"] == "completed" and current["conclusion"] != "success":
                        raise ValueError(f"{path} ended with {current['conclusion']}. {current['html_url']}")
                if all(by_path.get(path, {}).get("conclusion") == "success" for path in expected):
                    self.close_execution_kind(issue, "ci_wait", detail="GitHub Actions succeeded.")
                    self.close_execution_kind(issue, "ci_discovery", detail="GitHub Actions succeeded.")
                    self.change(issue, phase="finishing")
                    return await self.finish(issue)
                if expected - by_path.keys() and time.time() - row["updated"] > CI_DISCOVERY_SECONDS:
                    missing = ", ".join(sorted(expected - by_path.keys()))
                    raise ValueError(f"No push CI started for {row['revision']}: {missing}")
            except (RuntimeError, ValueError) as error:
                await self.park(issue, str(error))
                return
            await asyncio.sleep(20)

    async def observe_ci(self, issue, row, runs):
        expected = set(json.loads(row["workflows"] or "[]"))
        for run in runs:
            path = (run.get("path") or "").split("@", 1)[0]
            run_id = run.get("id")
            if path not in expected or not run_id:
                continue
            attempt = int(run.get("run_attempt") or 1)
            conclusion = run.get("conclusion")
            diagnostic = ("" if conclusion in (None, "success")
                          else f"{run.get('name') or path} ended with {conclusion}.")
            with self.db:
                self.db.execute(
                    """INSERT INTO ci_runs(run_id,attempt,issue,repo,revision,workflow,path,
                                           status,conclusion,url,created_at,run_started_at,
                                           updated_at,completed_at,diagnostic,observed)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(run_id,attempt) DO UPDATE SET
                           status=excluded.status, conclusion=excluded.conclusion,
                           url=excluded.url, created_at=excluded.created_at,
                           run_started_at=excluded.run_started_at,
                           updated_at=excluded.updated_at, completed_at=excluded.completed_at,
                           diagnostic=CASE WHEN excluded.diagnostic='' THEN ci_runs.diagnostic
                                           ELSE excluded.diagnostic END,
                           observed=excluded.observed""",
                    (run_id, attempt, issue, row["repo"], row["revision"],
                     run.get("name") or path, path, run.get("status") or "", conclusion,
                     run.get("html_url") or "", run.get("created_at"),
                     run.get("run_started_at"), run.get("updated_at"),
                     run.get("completed_at"), diagnostic, time.time()),
                )
            if run.get("status") != "completed":
                continue
            current = self.rows("SELECT jobs_fetched FROM ci_runs WHERE run_id=? AND attempt=?",
                                (run_id, attempt))[0]
            if current["jobs_fetched"]:
                continue
            try:
                jobs = await ci_jobs(row["repo"], run_id, attempt)
            except (OSError, RuntimeError, ValueError, TimeoutError) as error:
                with self.db:
                    self.db.execute("UPDATE ci_runs SET diagnostic=? WHERE run_id=? AND attempt=?",
                                    (f"GitHub job details are unavailable: {error}", run_id, attempt))
                continue
            details = []
            with self.db:
                self.db.execute("DELETE FROM ci_jobs WHERE run_id=? AND attempt=?", (run_id, attempt))
                for job in jobs:
                    job_conclusion = job.get("conclusion")
                    failed_steps = [
                        step.get("name") for step in job.get("steps") or []
                        if step.get("conclusion") in {"failure", "timed_out", "cancelled", "action_required"}
                    ]
                    job_diagnostic = ""
                    if job_conclusion not in (None, "success"):
                        job_diagnostic = f"{job.get('name') or 'Job'} ended with {job_conclusion}."
                        if failed_steps:
                            job_diagnostic += " Failed steps: " + ", ".join(failed_steps[:5]) + "."
                        details.append(job_diagnostic)
                    self.db.execute(
                        """INSERT OR REPLACE INTO ci_jobs(run_id,attempt,job_id,issue,name,status,
                                                          conclusion,started_at,completed_at,url,
                                                          diagnostic,observed)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (run_id, attempt, job.get("id") or 0, issue,
                         job.get("name") or "Job", job.get("status") or "",
                         job_conclusion, job.get("started_at"), job.get("completed_at"),
                         job.get("html_url") or "", job_diagnostic, time.time()),
                    )
                joined = " ".join(details[:8])
                combined = " ".join(part for part in (diagnostic, joined) if part)
                self.db.execute(
                    """UPDATE ci_runs SET jobs_fetched=1, diagnostic=? WHERE run_id=? AND attempt=?""",
                    (combined, run_id, attempt),
                )

    async def cleanup(self, issue):
        row = self.task(issue)
        self.discard_stale_events(issue)
        repo = self.repo_dir(row["repo"])
        path = self.worktree(issue)
        async with self.cloning.setdefault(row["repo"], asyncio.Lock()):
            if path.exists():
                await git(repo, "worktree", "remove", "--force", str(path))
            branch = f"symphony/{issue}"
            if await git(repo, "branch", "--list", branch):
                await git(repo, "branch", "-D", branch)

    async def finish(self, issue):
        row = self.task(issue)
        if row["preview"]:
            try:
                await self.delete_task_branches(row, "preview")
            except (RuntimeError, OSError, TimeoutError) as error:
                detail = f"Publication verified. Cannot delete the preview branch: {error or 'Git timed out.'}"
                self.close_open_execution(issue)
                self.change(issue, phase="finish_failed", detail=detail, event=detail, supersede=True)
                return
        if is_linear_task(row):
            try:
                await self.linear.set_state(issue, "Done", "completed")
                self.request_issue_refresh()
            except (RuntimeError, ValueError) as error:
                detail = f"Publication verified. Cannot mark Linear Done: {error}"
                self.close_open_execution(issue)
                self.record_execution(issue, "failure", started=time.time(), ended=time.time(), detail=detail)
                self.change(issue, phase="finish_failed", detail=detail, event=detail, supersede=True)
                return
        tier_label = "Hydrogen" if row.get("escalated") else "Flash"
        detail = f"Done ({tier_label})."
        try:
            await self.cleanup(issue)
        except (RuntimeError, OSError, TimeoutError) as error:
            detail = f"Done ({tier_label}). Worktree cleanup needs attention: {error}"
        self.close_open_execution(issue)
        if not self.rows("SELECT 1 FROM execution WHERE issue=? AND kind='completion'", (issue,)):
            self.record_execution(issue, "completion", started=time.time(), ended=time.time(), detail=detail)
        self.change(issue, phase="done", detail=detail, event=detail, supersede=True, notify=False,
                    **({"branch": "", "preview_revision": ""} if row["preview"] else {}))
        self.wake.set()

    async def recover_publish(self, issue):
        row = self.task(issue)
        try:
            if not row["revision"]:
                raise RuntimeError("Publication stopped before a commit was recorded.")
            cwd = self.worktree(issue)
            await git(cwd, "fetch", "origin", "refs/heads/main:refs/remotes/origin/main")
            await git(cwd, "merge-base", "--is-ancestor", row["revision"], "origin/main")
            await self.after_push(issue)
        except (RuntimeError, OSError, ValueError, TimeoutError) as error:
            await self.park(issue, f"Publication interrupted. Verify origin/main: {error}")

    def recover(self):
        prune_videos(self.directory, startup=True)
        self.start_preview_cleanup()
        now = time.time()
        for row in self.status():
            issue = row["issue"]
            opened = self.rows("SELECT started FROM execution WHERE issue=? AND ended IS NULL", (issue,))
            if opened:
                observed = [self.task(issue)["updated"], *(item["started"] for item in opened)]
                for query in (
                    "SELECT MAX(observed) AS value FROM ci_runs WHERE issue=?",
                    "SELECT MAX(observed) AS value FROM ci_jobs WHERE issue=?",
                    "SELECT MAX(COALESCE(ended, started)) AS value FROM execution WHERE issue=?",
                ):
                    value = self.rows(query, (issue,))[0]["value"]
                    if value is not None:
                        observed.append(value)
                last_observed = min(now, max(observed))
                self.finish_open_attempt(issue, ended=last_observed)
                self.close_open_execution(issue, ended=last_observed)
                if now > last_observed:
                    self.record_execution(
                        issue, "gap", started=last_observed, ended=now,
                        detail="Unobserved outage after the last recorded activity; duration is unknown.",
                        data={"unknown": True},
                    )
                self.record_execution(
                    issue, "interruption", started=now, ended=now,
                    detail="Recovered after a restart. Open intervals ended at the last recorded activity.",
                )
            if row["phase"] == "working":
                self.change(
                    issue,
                    event="Pod restarted mid-run. Parked; use /retry to re-queue.",
                    phase="parked",
                    pid=None,
                    detail="Pod restarted while worker was running.",
                    supersede=True,
                )
            elif self.manual_pause() == "hard_stopped" and row["phase"] in ACTIVE_LOCK_PHASES:
                self.change(
                    issue,
                    event="Stopped while Symphony was hard stopped. Parked; use /retry to re-queue.",
                    phase="parked",
                    pid=None,
                    detail="Interrupted by hard stop.",
                    supersede=True,
                )
            elif row["phase"] == "publishing":
                self.issue_job(issue, self.recover_publish(issue))
            elif row["phase"] == "ci":
                self.issue_job(issue, self.watch_ci(issue))
            elif row["phase"] == "finishing":
                self.issue_job(issue, self.finish(issue))
