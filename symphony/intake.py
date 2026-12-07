"""Tailscale phone voice-intake service with desktop hold-/ Linear parity."""

import asyncio
import base64
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
from tempfile import NamedTemporaryFile
import time
import urllib.error
from urllib.parse import urlsplit
import urllib.request
from uuid import uuid4

from .runner import WORKER_MODEL, _opencode_step_usage
from .services import stop_process


ASSETS = Path(__file__).resolve().parent
AGENT = "linear-issue"
MCP_SERVER = "linear"
MCP_STARTUP_SECONDS = 45
MCP_POLL_SECONDS = 0.25
INTAKE_TIMEOUT_SECONDS = 180
HISTORY_LIMIT = 50
RECENT_CONTEXT_COUNT = 5
RECENT_CONTEXT_AGE_SECONDS = 3600
RECENT_CONTEXT_MAX_CHARS = 1500
NTFY_TIMEOUT_SECONDS = 5
SESSION_ID_RE = re.compile(r"ses_[A-Za-z0-9]+\Z")
FALLBACK_VOCABULARY = ("Clusterfork", "Symphony", "Guaranine", "KLEVER", "Codeview", "BioCadence", "Hex")
ISSUE_METADATA_POLICY = """Every Symphony Linear issue, including agent-created and follow-up issues,
must have an explicit priority (1 Urgent, 2 High, 3 Normal, or 4 Low) and an
estimate from its team's configured estimate scale. No priority (0) and a
missing estimate are incomplete. Choose values from the issue's urgency, scope,
complexity and verification work; preserve priorities and estimates already
supplied by the user. An explicit zero estimate is valid only when the team
allows it and the scope justifies it. Fill missing fields autonomously before
implementation; missing metadata alone never requires human review.
"""
MCP_TERMINAL_STATES = {
    "connected": None,
    "needs_auth": "Linear MCP needs authentication. Check LINEAR_API_KEY in Symphony.",
    "failed": "Linear MCP failed to start on Symphony.",
    "disabled": "Linear MCP is disabled in Symphony's intake workspace.",
    "needs_client_registration": "Linear MCP requires client registration. Check LINEAR_API_KEY.",
}
LINEAR_WORKSPACE_CONFIG = {
    "$schema": "https://opencode.ai/config.json",
    "mcp": {
        "servers": {
            "linear": {
                "type": "remote",
                "url": "https://mcp.linear.app/mcp",
                "headers": {
                    "Authorization": "Bearer {env:LINEAR_API_KEY}",
                },
                "disabled": False,
            },
        },
    },
}


@dataclass(frozen=True)
class IntakeAgentResult:
    text: str
    session_id: str | None
    notifications: tuple[dict, ...]
    reply_question: str | None = None
    error: str | None = None
    usage: tuple[tuple[int | None, int | None, int | None, float | None], ...] = ()


def linear_url(value):
    if not isinstance(value, str) or any(ord(char) <= 32 for char in value):
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return parsed.scheme == "https" and parsed.netloc == "linear.app" and bool(
        re.fullmatch(r"/[^/]+/(?:issue|project)/[^/]+(?:/[^?#]*)?", parsed.path)
    )


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _write_private_json(path, payload):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", prefix=f".{path.name}-",
                            dir=path.parent, delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            os.chmod(temp_path, 0o600)
            json.dump(payload, temp, ensure_ascii=False, indent=2)
            temp.write("\n")
            temp.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def _write_if_changed(path, content):
    if path.is_file() and path.read_bytes() == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("wb", prefix=f".{path.name}-", dir=path.parent, delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            os.chmod(temp_path, 0o600)
            temp.write(content)
            temp.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def _mcp_servers_sync(url, password, timeout):
    authorization = base64.b64encode(f"opencode:{password}".encode()).decode("ascii")
    request = urllib.request.Request(
        f"{url}/api/mcp",
        headers={"Authorization": f"Basic {authorization}"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.load(response)
    servers = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(servers, list):
        raise ValueError("Malformed MCP status response.")
    return servers


def _linear_mcp_state(servers):
    for item in servers:
        if isinstance(item, dict) and item.get("name") == MCP_SERVER:
            status = item.get("status")
            return status.get("status") if isinstance(status, dict) else None
    return None


def parse_intake_response(output, *, error=None):
    text_parts = {}
    final = session_id = reply_question = None
    notifications, calls, usage = [], set(), []
    for line in (output or b"").splitlines():
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(event, dict):
            continue
        session = event.get("sessionID")
        if isinstance(session, str) and SESSION_ID_RE.fullmatch(session):
            session_id = session
        part = event.get("part") or {}
        event_type = event.get("type")
        if event_type == "error":
            error = error or "OpenCode reported an error while filing the Linear request."
            continue
        if event_type == "text":
            msg_id = part.get("messageID")
            if msg_id is not None and isinstance(part.get("text"), str):
                text_parts.setdefault(msg_id, []).append(part["text"])
            continue
        if event_type == "step_finish":
            final = part
            step_usage = _opencode_step_usage(part)
            if any(value is not None for value in step_usage):
                usage.append(step_usage)
            continue
        if event_type != "tool_use" or part.get("tool") not in {"hex_notify", "hex_reply"}:
            continue
        state = part.get("state") or {}
        call_id = part.get("id")
        if state.get("status") != "completed" or call_id in calls:
            continue
        calls.add(call_id)
        arguments = state.get("input") or {}
        if part["tool"] == "hex_reply":
            question = arguments.get("question")
            if isinstance(question, str) and question.strip():
                reply_question = question.strip()
        elif linear_url(arguments.get("url")):
            notifications.append(arguments)
        else:
            error = error or "OpenCode supplied an invalid Linear notification URL."
    if final is None or final.get("reason") != "stop":
        error = error or "OpenCode stopped before finishing the Linear request."
    text = "".join(text_parts.get((final or {}).get("messageID"), []))
    return IntakeAgentResult(text, session_id, tuple(notifications), reply_question, error, tuple(usage))


def _push_ntfy_sync(url, token, title, body, click_url=""):
    headers = {
        "Content-Type": "text/plain; charset=utf-8",
        "Title": title[:200],
    }
    if click_url:
        headers["Click"] = click_url
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=body.encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=NTFY_TIMEOUT_SECONDS) as response:
        response.read(256)


class IntakeService:
    """Handle phone voice-to-Linear requests with desktop hold-/ parity."""

    def __init__(self, root, runner, linear_token_getter):
        self.runner = runner
        self._linear_token = linear_token_getter
        self.root = Path(root) / "intake"
        self.workspace = self.root / "workspace"

    def _prepare_workspace(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for sub in ("workspace", "home", "config", "state"):
            (self.root / sub).mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_if_changed(
            self.workspace / "opencode.json",
            (json.dumps(LINEAR_WORKSPACE_CONFIG, indent=2) + "\n").encode("utf-8"),
        )
        _write_if_changed(
            self.workspace / ".opencode/agents/linear-issue.md",
            (ASSETS / "linear-agent.md").read_bytes(),
        )
        _write_if_changed(
            self.workspace / ".opencode/plugins/linear-search.js",
            (ASSETS / "linear-search.js").read_bytes(),
        )

    def _opencode_env(self, linear_token):
        # Share worker-data so OpenCode reads the configured opencode-go key,
        # but isolate HOME/XDG_CONFIG_HOME/XDG_STATE_HOME so worker-config/opencode/AGENTS.md
        # (which forbids coding workers from modifying Linear) is never loaded.
        env = self.runner.opencode_auth_env()
        env["HOME"] = str(self.root / "home")
        env["XDG_CONFIG_HOME"] = str(self.root / "config")
        env["XDG_STATE_HOME"] = str(self.root / "state")
        env["XDG_DATA_HOME"] = str(self.runner.directory / "worker-data")
        env["PWD"] = str(self.workspace)
        env["LINEAR_API_KEY"] = linear_token
        if os.environ.get("OPENCODE_GO_API_KEY"):
            env["OPENCODE_GO_API_KEY"] = os.environ["OPENCODE_GO_API_KEY"]
        env.pop("HEX_LINEAR_ATTACHMENT_DIR", None)
        return env

    def load_history(self, limit=HISTORY_LIMIT):
        path = self.root / "history.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(data, list):
            return []
        return [entry for entry in data[:limit] if isinstance(entry, dict)]

    def record_history(self, request_id, transcript, suggested_project, notifications):
        entry = {
            "id": request_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "transcript": transcript,
            "suggested_project": suggested_project,
            "issues": list(notifications),
        }
        existing = [item for item in self.load_history(HISTORY_LIMIT) if item.get("id") != request_id]
        with suppress(OSError):
            _write_private_json(self.root / "history.json", [entry, *existing][:HISTORY_LIMIT])

    def recent_context(self, exclude_id="", now=None):
        current = now or datetime.now(timezone.utc)
        selected = []
        for entry in self.load_history(HISTORY_LIMIT):
            if exclude_id and entry.get("id") == exclude_id:
                continue
            raw_time = entry.get("created_at")
            if not isinstance(raw_time, str):
                continue
            try:
                moment = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
            except ValueError:
                continue
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            age = (current - moment).total_seconds()
            if age < -60 or age > RECENT_CONTEXT_AGE_SECONDS:
                continue
            excerpt = " ".join(str(entry.get("transcript") or "").split())
            if not excerpt:
                continue
            if len(excerpt) > 220:
                excerpt = excerpt[:217] + "..."
            issues = [
                f"{item.get('title') or ''} ({item.get('url') or ''})".strip()
                for item in (entry.get("issues") or ())
                if isinstance(item, dict) and (item.get("title") or item.get("url"))
            ]
            line = f"- {excerpt}" + (f" [-> {', '.join(issues)}]" if issues else "")
            selected.append(line)
            if len(selected) >= RECENT_CONTEXT_COUNT:
                break
        lines, total = [], 0
        for line in reversed(selected):
            if total + len(line) + 1 > RECENT_CONTEXT_MAX_CHARS:
                continue
            lines.append(line)
            total += len(line) + 1
        return "\n".join(lines)

    def vocabulary_hints(self):
        vocab_path = self.runner.repo_dir("kianbahasadri/clusterfork") / "hex/vocabulary.json"
        entries = None
        if vocab_path.is_file():
            with suppress(OSError, ValueError):
                parsed = json.loads(vocab_path.read_text(encoding="utf-8"))
                if isinstance(parsed, list):
                    entries = parsed
        aliases, terms = [], []
        if entries:
            for entry in entries:
                if isinstance(entry, str) and entry.strip():
                    terms.append(entry.strip())
                elif isinstance(entry, dict) and isinstance(entry.get("term"), str) and entry["term"].strip():
                    term = entry["term"].strip()
                    sounds = [item.strip() for item in (entry.get("sounds_like") or ())
                              if isinstance(item, str) and item.strip()]
                    if sounds:
                        aliases.append(f"- {term} (may be transcribed as: {', '.join(sounds)})")
                    else:
                        terms.append(term)
        else:
            terms.extend(FALLBACK_VOCABULARY)
        lines = list(aliases)
        if terms:
            lines.append(f"- Terms: {', '.join(terms)}")
        return "\n".join(lines)

    def build_prompt(self, request_id, transcript, *, project=None, question=None, session_id=None):
        lines = [
            ISSUE_METADATA_POLICY,
            f"Local date: {date.today().isoformat()}",
            f"Hex request: {request_id}",
            "Preview only: false",
            "Foreground window: Android HTTP Shortcuts",
            "Image use: none",
        ]
        if project:
            lines.append(f"Suggested project (non-binding hint): {project}")
        recent = self.recent_context(exclude_id=request_id)
        if recent:
            lines += [
                "\nRecent prior Hex requests (background reference context only; "
                "do not re-create or re-edit them unless explicitly asked):",
                recent,
            ]
        vocab = self.vocabulary_hints()
        if vocab:
            lines += [
                "\nHex vocabulary (spelling and speech-to-text reference only; "
                "use only when context clearly shows the speaker meant that term):",
                vocab,
            ]
        lines += [
            "\nLoad the current projects, their summaries and descriptions through Linear MCP before choosing a project.",
            "Use the project catalog already in this session when continuing a reply, refreshing it if needed.",
        ]
        if session_id and question:
            lines += ["\nFollow-up question", question, "Follow-up answer", transcript]
        else:
            lines += ["\nVerbatim transcript", transcript]
        lines += [
            "\nFor an essential missing detail, call hex_reply and wait for the answer in this session.",
            "When finished, call hex_notify for each affected issue or project with its verified Linear URL.",
        ]
        return "\n".join(lines)

    async def _wait_for_linear_mcp(self, server_proc, url, password):
        deadline = time.monotonic() + MCP_STARTUP_SECONDS
        responded = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if responded:
                    return "Linear MCP is not connected in Symphony's intake workspace."
                return f"Linear MCP did not connect within {MCP_STARTUP_SECONDS} seconds."
            if server_proc.returncode is not None:
                return "OpenCode server exited before Linear MCP was ready."
            try:
                servers = await asyncio.to_thread(_mcp_servers_sync, url, password, max(1.0, min(remaining, 5.0)))
            except (OSError, ValueError, urllib.error.URLError):
                pass
            else:
                responded = True
                state = _linear_mcp_state(servers)
                if isinstance(state, str) and state in MCP_TERMINAL_STATES:
                    return MCP_TERMINAL_STATES[state]
            await asyncio.sleep(max(0.0, min(MCP_POLL_SECONDS, deadline - time.monotonic())))

    async def _run_opencode_intake(self, prompt, env, *, model, session_id=None):
        binary = shutil.which("opencode") or str(Path.home() / ".opencode/bin/opencode")
        port = _free_port()
        password = secrets.token_urlsafe(32)
        server_url = f"http://127.0.0.1:{port}"
        server_env = {**env, "OPENCODE_PASSWORD": password}
        server_proc = await asyncio.create_subprocess_exec(
            binary, "serve", "--hostname", "127.0.0.1", "--port", str(port),
            cwd=str(self.workspace),
            env=server_env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        run_proc = None
        output = b""
        failure = None
        try:
            startup_error = await self._wait_for_linear_mcp(server_proc, server_url, password)
            if startup_error:
                return IntakeAgentResult("", None, (), error=startup_error)
            command = [
                binary, "run",
                "--server", server_url,
                "--agent", AGENT,
                "--model", model,
                "--format", "json",
                "--title", "Symphony voice intake",
                "--archived",
            ]
            if session_id:
                command += ["--session", session_id]
            run_proc = await asyncio.create_subprocess_exec(
                *command,
                cwd=str(self.workspace),
                env=server_env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            try:
                async with asyncio.timeout(INTAKE_TIMEOUT_SECONDS):
                    output, _stderr = await run_proc.communicate(prompt.encode("utf-8"))
            except TimeoutError:
                failure = f"OpenCode voice intake timed out after {INTAKE_TIMEOUT_SECONDS} seconds."
                await stop_process(run_proc)
            else:
                if run_proc.returncode:
                    failure = f"OpenCode exited with status {run_proc.returncode}."
        finally:
            if run_proc is not None:
                await stop_process(run_proc)
            await stop_process(server_proc)
        return parse_intake_response(output, error=failure)

    async def _maybe_notify_ntfy(self, title, body, click_url=""):
        ntfy_url = (os.environ.get("SYMPHONY_NTFY_URL") or "").strip()
        if not ntfy_url:
            return
        token = (os.environ.get("SYMPHONY_NTFY_TOKEN") or "").strip()
        with suppress(OSError, ValueError, urllib.error.URLError):
            await asyncio.to_thread(_push_ntfy_sync, ntfy_url, token, title, body, click_url)

    async def submit(self, text, *, project=None, session_id=None, question=None):
        linear_token = (self._linear_token() or "").strip()
        if not linear_token:
            raise ValueError("LINEAR_API_KEY is not configured on Symphony.")
        if not (self.runner.has_opencode_go_key() or os.environ.get("OPENCODE_GO_API_KEY")):
            raise ValueError("Configure OpenCode Go in Symphony Config before using voice intake.")
        self._prepare_workspace()
        request_id = str(uuid4())
        model = os.environ.get("SYMPHONY_INTAKE_MODEL") or os.environ.get("SYMPHONY_WORKER_MODEL") or WORKER_MODEL
        prompt = self.build_prompt(
            request_id,
            text,
            project=project,
            question=question,
            session_id=session_id,
        )
        env = self._opencode_env(linear_token)
        result = await self._run_opencode_intake(prompt, env, model=model, session_id=session_id)
        for inp, out, total, cost in result.usage:
            self.runner.record_token_usage(
                "intake", "", model,
                input_tokens=inp, output_tokens=out, total_tokens=total, cost_usd=cost,
            )
        if result.error:
            raise RuntimeError(result.error)
        if not result.notifications and not result.reply_question:
            raise RuntimeError("OpenCode finished without confirming a Linear result.")
        if result.notifications:
            self.record_history(request_id, text, project, result.notifications)

        first_url = result.notifications[0]["url"] if result.notifications else ""
        if result.reply_question:
            summary = f"Needs reply: {result.reply_question}"
            await self._maybe_notify_ntfy("Linear dictation needs a reply", result.reply_question, first_url)
            return {
                "ok": True,
                "status": "needs_reply",
                "requestId": request_id,
                "sessionId": result.session_id,
                "summary": summary,
                "question": result.reply_question,
                "url": first_url,
                "issues": list(result.notifications),
            }

        parts = []
        for item in result.notifications:
            label = item.get("title") or "Updated Linear"
            issue_title = item.get("issueTitle")
            parts.append(f"{label}: {issue_title}" if issue_title else label)
        summary = " · ".join(parts)
        ntfy_body = "\n".join(
            f"{item.get('title', 'Linear')}: {item.get('issueTitle') or item.get('message', '')} — {item.get('url', '')}"
            for item in result.notifications
        )
        await self._maybe_notify_ntfy(result.notifications[0].get("title", "Linear dictation"), ntfy_body, first_url)
        return {
            "ok": True,
            "status": "completed",
            "requestId": request_id,
            "sessionId": result.session_id,
            "summary": summary,
            "message": result.text,
            "url": first_url,
            "issues": list(result.notifications),
        }
