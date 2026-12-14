"""Shared completion notifier and hook wiring."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import tomllib
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
NOTIFIER = REPO_ROOT / "bin" / "clusterfork-notify"
NOTIFY_CMD = REPO_ROOT / "bin" / "notify"
PHONE_URL = "http://127.0.0.1:2586/clusterfork"


class NotifyFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "sample-repo"
        subprocess.run(
            ["git", "init", "--quiet", "--template=", str(self.repo)], check=True, timeout=15
        )
        self.cf_dir = self.root / "clusterfork"
        self.cf_dir.mkdir()
        (self.cf_dir / "bell.mp3").write_bytes(b"fake bell")
        self.env_file = self.cf_dir / ".env"
        self.mock_bin = self.root / "bin"
        self.mock_bin.mkdir()
        self.mpv_log = self.root / "mpv.log"
        self.speech_log = self.root / "speech"
        self.curl_log = self.root / "curl.log"
        self.curl_stdin = self.root / "curl.stdin"
        self.notify_history = self.cf_dir / "notify-history"

        self._write_mock(
            "mpv",
            'if [[ "${!#}" == - ]]; then cat >/dev/null; fi\n'
            'printf "%s\\n" "$@" >"$FAKE_MPV_LOG.tmp"\n'
            'mv -- "$FAKE_MPV_LOG.tmp" "$FAKE_MPV_LOG"\n'
            'printf "mpv noise\\n"\n'
            'exit "${FAKE_MPV_EXIT:-0}"\n',
        )
        self._write_mock(
            "uv",
            '[[ "$1" == run && "$2" == --script && "$3" == */clusterfork-notify-speech ]] || exit 2\n'
            'printf "%s\\n" "$4" >"$FAKE_SPEECH_LOG.tmp"\n'
            'mv -- "$FAKE_SPEECH_LOG.tmp" "$FAKE_SPEECH_LOG"\n'
            'printf "fake audio"\n',
        )
        self._write_mock(
            "curl",
            'printf "%s\\n" "$@" >"$FAKE_CURL_LOG"\n'
            'cat >"$FAKE_CURL_STDIN"\n'
            'printf "curl noise\\n" >&2\n'
            'exit "${FAKE_CURL_EXIT:-0}"\n',
        )

    def _write_mock(self, name: str, body: str) -> None:
        path = self.mock_bin / name
        path.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def write_prefs(self, text: str) -> None:
        (self.cf_dir / "notify-prefs").write_text(text, encoding="utf-8")

    def write_history(self, rows: list[tuple[str, str, str]]) -> None:
        self.notify_history.write_text(
            "".join("\t".join(row) + "\n" for row in rows), encoding="utf-8"
        )

    def env(self, extra_env: dict[str, str] | None = None) -> dict[str, str]:
        return {
            **os.environ,
            "PATH": f"{self.mock_bin}:{os.environ['PATH']}",
            "CLUSTERFORK_DIR": str(self.cf_dir),
            "CLUSTERFORK_ENV_FILE": str(self.env_file),
            "CLUSTERFORK_NOTIFY_ANTIGRAVITY_SETTLE": "0",
            "ANTIGRAVITY_LS_ADDRESS": "",
            "ANTIGRAVITY_CSRF_TOKEN": "",
            "FAKE_MPV_LOG": str(self.mpv_log),
            "FAKE_SPEECH_LOG": str(self.speech_log),
            "FAKE_CURL_LOG": str(self.curl_log),
            "FAKE_CURL_STDIN": str(self.curl_stdin),
            "TMUX_PANE": "",
            **(extra_env or {}),
        }

    def run_notifier(
        self,
        source: str = "codex",
        *args: str,
        dotenv: str = "",
        stdin: str = "",
        extra_env: dict[str, str] | None = None,
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        self.env_file.write_text(dotenv, encoding="utf-8")
        return subprocess.run(
            [str(NOTIFIER), source, *args],
            cwd=cwd or self.repo,
            input=stdin,
            capture_output=True,
            text=True,
            env=self.env(extra_env),
            timeout=5,
        )

    def run_cli(
        self,
        *args: str,
        dotenv: str = "",
        extra_env: dict[str, str] | None = None,
        timeout: float = 5,
    ) -> subprocess.CompletedProcess[str]:
        self.env_file.write_text(dotenv, encoding="utf-8")
        return subprocess.run(
            [str(NOTIFY_CMD), *args],
            cwd=self.repo,
            capture_output=True,
            text=True,
            env=self.env(extra_env),
            timeout=timeout,
        )

    def wait_file(self, path: Path, timeout: float = 1.0) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                return path.read_text()
            except FileNotFoundError:
                time.sleep(0.01)
        self.fail(f"timed out waiting for {path}")


class NotifierTests(NotifyFixture):
    def test_speaks_only_the_repository_name_and_skips_unconfigured_phone(self):
        nested = self.repo / "nested"
        nested.mkdir()
        proc = self.run_notifier(
            stdin='{"last_assistant_message":"private"}', cwd=nested,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual((proc.stdout, proc.stderr), ("", ""))
        self.assertEqual(self.speech_log.read_text(), "sample-repo\n")
        self.assertEqual(self.mpv_log.read_text().splitlines()[-1], "-")
        self.assertIn("--volume=100", self.mpv_log.read_text())
        self.assertFalse(self.curl_log.exists())

    def test_home_announces_home(self):
        proc = self.run_notifier(extra_env={"HOME": str(self.repo)})
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(self.speech_log.read_text(), "home\n")

    def test_numbers_open_sessions_in_the_same_checkout_or_directory(self):
        nested = self.repo / "nested"
        nested.mkdir()
        separate = nested / "other-repo"
        subprocess.run(["git", "init", "--quiet", "--template=", str(separate)], check=True, timeout=15)
        unrelated = self.root / "unrelated" / self.repo.name
        unrelated.mkdir(parents=True)
        self._write_mock(
            "tmux",
            'case "$1" in\n'
            '  display-message) [[ "$4" == %11 ]] && printf "%s\\n" "$SESSION_ID" ;;\n'
            '  list-sessions) printf "%s\\n" "$SESSIONS" ;;\n'
            'esac\n',
        )

        for workspace, matches in ((self.repo, nested), (unrelated, unrelated)):
            other = unrelated if workspace == self.repo else self.repo
            sessions = f"$12\t{matches}\n$5\t{separate}\n$6\t{other}\n$2\t{workspace}"
            for session_id, cwd, number in (("$2", workspace, " 1"), ("$12", matches, " 2"),
                                            ("$12", matches, "")):
                with self.subTest(workspace=workspace, session_id=session_id, number=number):
                    proc = self.run_notifier(
                        cwd=cwd,
                        extra_env={
                            "TMUX_PANE": "%11",
                            "SESSION_ID": session_id,
                            "SESSIONS": sessions if number else sessions.rsplit("\n", 1)[0],
                        },
                    )
                    self.assertEqual(proc.returncode, 0)
                    self.assertEqual(self.speech_log.read_text(), f"{workspace.name}{number}\n")

    @unittest.skipUnless(shutil.which("tmux"), "tmux is required for the status bar integration check.")
    def test_tmux_status_labels_follow_spoken_session_order_across_windows_and_panes(self):
        home = self.root / "home"
        install_bin = home / ".config/clusterfork/bin"
        install_bin.mkdir(parents=True)
        shutil.copy2(NOTIFY_CMD, install_bin / "notify")
        socket = self.root / "tmux.sock"
        env = self.env({"HOME": str(home), "TMUX": ""})

        def tmux(*args, check=True):
            return subprocess.run(["tmux", "-S", str(socket), "-f", str(REPO_ROOT / "tmux.conf"), *args],
                                  env=env, text=True, capture_output=True, timeout=4, check=check).stdout.rstrip("\n")

        def status(target):
            pane = target if target.startswith("%") else f"={target}:"
            return tmux("display-message", "-p", "-t", pane, "#{E:status-left}")

        def wait_status(target, expected):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                if status(target) == expected:
                    return
                time.sleep(.03)
            self.assertEqual(status(target), expected)

        self.addCleanup(tmux, "kill-server", check=False)
        nested = self.repo / "nested dir"
        nested.mkdir()
        for name, directory in (("left", self.repo), ("right-1", nested)):
            tmux("new-session", "-d", "-s", name, "-c", str(directory), "sleep", "30")
        tmux("new-window", "-d", "-t", "left", "-c", str(self.repo), "sleep", "30")
        tmux("split-window", "-d", "-t", "right-1", "-c", str(nested), "sleep", "30")

        for name, number in (("left", 1), ("right-1", 2)):
            expected = f"{self.repo.name} {number}"
            wait_status(name, expected + " ")
            panes = tmux("list-panes", "-s", "-t", name, "-F", "#{pane_id}").splitlines()
            self.assertEqual(len(panes), 2)
            for pane in panes:
                self.assertEqual(status(pane), expected + " ")
                result = self.run_notifier(cwd=nested, extra_env={
                    "HOME": str(home), "TMUX": f"{socket},0,0", "TMUX_PANE": pane,
                })
                self.assertEqual(result.returncode, 0)
                self.assertEqual(self.speech_log.read_text(), expected + "\n")

        tmux("kill-session", "-t", "left")
        wait_status("right-1", "right-1 ")
        remaining = tmux("display-message", "-p", "-t", "=right-1:", "#{pane_id}")
        self.run_notifier(extra_env={"HOME": str(home), "TMUX": f"{socket},0,0", "TMUX_PANE": remaining})
        self.assertEqual(self.speech_log.read_text(), self.repo.name + "\n")
        self.assertEqual(tmux("display-message", "-p", "-t", remaining, "#{E:status-right}"), "  vol 100%")
        vol_proc = subprocess.run([str(install_bin / "notify"), "volume", "35"],
                                  env={**env, "TMUX": f"{socket},0,0"},
                                  text=True, capture_output=True, timeout=4, check=True)
        self.assertIn("35%", vol_proc.stdout)
        self.assertEqual(tmux("display-message", "-p", "-t", remaining, "#{E:status-right}"), "  vol 35%")

    def test_posts_fixed_project_message_with_optional_token(self):
        project = self.root / "secret-project"
        project.mkdir()
        proc = self.run_notifier(
            "claude",
            dotenv=(
                "CLUSTERFORK_NTFY_URL=http://127.0.0.1:2586/clusterfork\n"
                "CLUSTERFORK_NTFY_TOKEN=test-token\n"
            ),
            stdin="raw hook transcript must not escape",
            cwd=project,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual((proc.stdout, proc.stderr), ("", ""))
        args = self.curl_log.read_text()
        self.assertIn("X-Title: Claude finished", args)
        self.assertIn("Turn complete in secret-project", args)
        self.assertIn("Authorization: Bearer test-token", args)
        self.assertIn("http://127.0.0.1:2586/clusterfork", args)
        self.assertNotIn("raw hook transcript", args)
        self.assertEqual(self.curl_stdin.read_text(), "")
        timestamp, source, notifications = self.notify_history.read_text().strip().split(
            "\t"
        )
        self.assertRegex(timestamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{4}$")
        self.assertEqual(source, "claude")
        self.assertEqual(notifications, "bell,phone")

    def test_audio_and_network_failures_are_silent_and_fail_open(self):
        proc = self.run_notifier(
            dotenv="CLUSTERFORK_NTFY_URL=http://127.0.0.1:9/clusterfork\n",
            extra_env={"FAKE_MPV_EXIT": "9", "FAKE_CURL_EXIT": "22"},
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual((proc.stdout, proc.stderr), ("", ""))

    def test_bell_pref_off_skips_mpv_but_still_posts(self):
        self.write_prefs("bell=0\nphone=1\n")
        proc = self.run_notifier(dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual((proc.stdout, proc.stderr), ("", ""))
        self.assertFalse(self.mpv_log.exists())
        self.assertTrue(self.curl_log.exists())

    def test_phone_pref_off_skips_curl_but_still_speaks(self):
        self.write_prefs("phone=0\n")
        proc = self.run_notifier(dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(self.speech_log.read_text(), "sample-repo\n")
        self.assertFalse(self.curl_log.exists())

    def test_disabled_agent_is_silent_other_agents_still_notify(self):
        self.write_prefs("grok=0\n")
        grok = self.run_notifier("grok", dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n")
        self.assertEqual(grok.returncode, 0)
        self.assertEqual((grok.stdout, grok.stderr), ("", ""))
        self.assertFalse(self.mpv_log.exists())
        self.assertFalse(self.curl_log.exists())
        self.assertFalse(self.notify_history.exists())

        claude = self.run_notifier(
            "claude", dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n"
        )
        self.assertEqual(claude.returncode, 0)
        self.assertTrue(self.mpv_log.exists())
        self.assertTrue(self.curl_log.exists())

    def test_both_channels_off_is_silent(self):
        self.write_prefs("bell=0\nphone=0\n")
        proc = self.run_notifier(dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n")
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(self.mpv_log.exists())
        self.assertFalse(self.curl_log.exists())

    def test_antigravity_notifies_only_when_fully_idle(self):
        project = self.root / "secret-project"
        project.mkdir()
        payload = {
            "fullyIdle": False,
            "workspacePaths": [str(project)],
            "lastAssistantMessage": "should not escape",
        }
        quiet = self.run_notifier(
            "antigravity",
            dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
            stdin=json.dumps(payload),
        )
        self.assertEqual(quiet.returncode, 0)
        self.assertEqual((quiet.stdout, quiet.stderr), ("", ""))
        self.assertFalse(self.mpv_log.exists())
        self.assertFalse(self.curl_log.exists())

        payload["fullyIdle"] = True
        wrong_cwd = self.root / "wrong-cwd"
        wrong_cwd.mkdir()
        proc = self.run_notifier(
            "antigravity",
            dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
            stdin=json.dumps(payload),
            cwd=wrong_cwd,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual((proc.stdout, proc.stderr), ("", ""))
        self.assertTrue(self.mpv_log.exists())
        args = self.curl_log.read_text()
        self.assertIn("X-Title: Antigravity finished", args)
        self.assertIn("Turn complete in secret-project", args)
        self.assertNotIn("should not escape", args)
        self.assertNotIn("wrong-cwd", args)
        self.assertEqual(self.speech_log.read_text(), "secret-project\n")
        self.assertEqual(self.curl_stdin.read_text(), "")

    def test_antigravity_silences_subagents_and_orchestrated_workflow_children(self):
        project = self.root / "secret-project"
        project.mkdir()

        # Direct payload metadata and USER_CANCELED silence without reading transcripts.
        for extra in (
            {"terminationReason": "USER_CANCELED"},
            {"isSubagent": True, "conversationId": "conv-sub"},
            {"conversationId": "conv-sub", "parentConversationId": "conv-root"},
            {"conversationId": "conv-wf", "rootConversationId": "conv-root"},
        ):
            self.mpv_log.unlink(missing_ok=True)
            res = self.run_notifier(
                "antigravity",
                stdin=json.dumps({"fullyIdle": True, "workspacePaths": [str(project)], **extra}),
            )
            self.assertEqual(res.returncode, 0, extra)
            self.assertFalse(self.mpv_log.exists(), extra)

        # Subagent transcript starts with SYSTEM_MESSAGE (non-USER_INPUT).
        sub_transcript = self.root / "subagent.jsonl"
        sub_transcript.write_text(
            "\n".join(
                json.dumps(step)
                for step in (
                    {"step_index": 0, "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": "subagent brief"},
                    {"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "OK"},
                )
            )
            + "\n",
            encoding="utf-8",
        )
        self.mpv_log.unlink(missing_ok=True)
        res = self.run_notifier(
            "antigravity",
            stdin=json.dumps({
                "fullyIdle": True,
                "conversationId": "conv-sub",
                "transcriptPath": str(sub_transcript),
                "workspacePaths": [str(project)],
            }),
        )
        self.assertEqual(res.returncode, 0)
        self.assertFalse(self.mpv_log.exists())

        # Workflow agent transcript starts with USER_INPUT but ends via the workflow `finish` tool,
        # even after >64 KiB of earlier transcript steps.
        wf_transcript = self.root / "workflow.jsonl"
        filler = json.dumps({"step_index": 1, "type": "GENERIC", "source": "MODEL", "content": "x" * 1000})
        wf_lines = [
            json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "do slice"}),
            *[filler for _ in range(80)],
            json.dumps({
                "step_index": 81,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "tool_calls": [{"name": "finish", "args": {"result": "done"}}],
            }),
            json.dumps({
                "step_index": 82,
                "type": "GENERIC",
                "source": "MODEL",
                "content": "Task is complete. Summarize what you did and do not call any more tools.",
            }),
        ]
        wf_transcript.write_text("\n".join(wf_lines) + "\n", encoding="utf-8")
        self.mpv_log.unlink(missing_ok=True)
        res = self.run_notifier(
            "antigravity",
            stdin=json.dumps({
                "fullyIdle": True,
                "conversationId": "conv-wf",
                "transcriptPath": str(wf_transcript),
                "workspacePaths": [str(project)],
            }),
        )
        self.assertEqual(res.returncode, 0)
        self.assertFalse(self.mpv_log.exists())

        # Root interactive transcript (USER_INPUT + normal tools/reply, even mentioning "finish" in text) notifies.
        root_transcript = self.root / "root.jsonl"
        root_transcript.write_text(
            "\n".join(
                json.dumps(step)
                for step in (
                    {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "help"},
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "source": "MODEL",
                        "tool_calls": [{"name": "run_command", "args": {"CommandLine": "echo finish"}}],
                    },
                    {"step_index": 2, "type": "GENERIC", "source": "MODEL", "content": "finish"},
                    {"step_index": 3, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All done!"},
                )
            )
            + "\n",
            encoding="utf-8",
        )
        for transcript_path in (str(root_transcript), str(self.root / "missing.jsonl")):
            self.mpv_log.unlink(missing_ok=True)
            res = self.run_notifier(
                "antigravity",
                stdin=json.dumps({
                    "fullyIdle": True,
                    "conversationId": "conv-root",
                    "terminationReason": "NO_TOOL_CALL",
                    "transcriptPath": transcript_path,
                    "workspacePaths": [str(project)],
                }),
            )
            self.assertEqual(res.returncode, 0, transcript_path)
            self.assertTrue(self.mpv_log.exists(), transcript_path)

    def test_antigravity_suppresses_notification_when_queued_turn_starts_after_stop(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading

        project = self.root / "queued-project"
        project.mkdir()
        transcript = self.root / "queued.jsonl"
        initial_content = (
            json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "task 1"}) + "\n"
            + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "done 1"}) + "\n"
        )
        transcript.write_text(initial_content, encoding="utf-8")
        payload = json.dumps({
            "fullyIdle": True,
            "conversationId": "conv-queued",
            "terminationReason": "NO_TOOL_CALL",
            "transcriptPath": str(transcript),
            "workspacePaths": [str(project)],
        })

        # 1. Queued USER_INPUT appended right after Stop exits suppresses notification.
        self.mpv_log.unlink(missing_ok=True)
        started = time.monotonic()
        res = self.run_notifier(
            "antigravity",
            stdin=payload,
            extra_env={"CLUSTERFORK_NOTIFY_ANTIGRAVITY_SETTLE": "0.25"},
        )
        self.assertEqual(res.returncode, 0)
        self.assertLess(time.monotonic() - started, 0.2)
        with transcript.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"step_index": 2, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "task 2"}) + "\n")
        time.sleep(0.45)
        self.assertFalse(self.mpv_log.exists())

        # 2. ConversationService reporting RUN_STATE_RUNNING suppresses notification.
        transcript.write_text(initial_content, encoding="utf-8")
        run_state = {"value": "RUN_STATE_RUNNING"}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                body = json.dumps({"id": "conv-queued", "state": {"runState": run_state["value"]}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        ls_env = {
            "CLUSTERFORK_NOTIFY_ANTIGRAVITY_SETTLE": "0.15",
            "ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port}",
            "ANTIGRAVITY_CSRF_TOKEN": "fixture-csrf",
        }
        self.mpv_log.unlink(missing_ok=True)
        res = self.run_notifier("antigravity", stdin=payload, extra_env=ls_env)
        self.assertEqual(res.returncode, 0)
        time.sleep(0.35)
        self.assertFalse(self.mpv_log.exists())

        # 3. Truly idle (unchanged transcript + RUN_STATE_IDLE) notifies cleanly after settle.
        run_state["value"] = "RUN_STATE_IDLE"
        self.mpv_log.unlink(missing_ok=True)
        res = self.run_notifier("antigravity", stdin=payload, extra_env=ls_env)
        self.assertEqual(res.returncode, 0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not self.mpv_log.exists():
            time.sleep(0.05)
        self.assertTrue(self.mpv_log.exists())

    def test_headless_cli_invocations_stay_silent(self):
        project = self.root / "secret-project"
        project.mkdir()

        def invoke_as(argv0: str, cli_args: list[str], agent: str, stdin_text: str) -> None:
            self.mpv_log.unlink(missing_ok=True)
            runner = (
                "import os, subprocess, sys\n"
                "r = subprocess.run(['sh', '-c', os.environ['HOOK_CMD']], "
                "input=os.environ['HOOK_STDIN'], text=True, capture_output=True, timeout=15)\n"
                "sys.exit(r.returncode)\n"
            )
            env = self.env({
                "HOOK_CMD": f"{NOTIFIER} {agent}",
                "HOOK_STDIN": stdin_text,
            })
            cmd = [
                "bash",
                "-c",
                'exec -a "$1" "$2" - "${@:3}"',
                "_",
                argv0,
                shutil.which("python3") or "python3",
                *cli_args,
            ]
            res = subprocess.run(
                cmd,
                cwd=self.repo,
                input=runner,
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, (argv0, cli_args, res.stderr))

        agy_payload = json.dumps({"fullyIdle": True, "workspacePaths": [str(project)]})
        cursor_payload = json.dumps({"status": "completed", "workspace_roots": [str(project)]})
        grok_payload = json.dumps({"reason": "end_turn"})

        silent_cases = [
            ("agy", ["--print", "hello"], "antigravity", agy_payload),
            ("agy", ["-p", "hello"], "antigravity", agy_payload),
            ("agy", ["--prompt=hello"], "antigravity", agy_payload),
            ("agy", ["acp"], "antigravity", agy_payload),
            ("claude", ["-p", "hello"], "claude", ""),
            ("claude", ["--print", "hello"], "claude", ""),
            ("cursor-agent", ["--disable-sigusr1", "/opt/cursor-agent/index.js", "--print", "hi"], "cursor", cursor_payload),
            ("codex", ["exec", "check"], "codex", ""),
            ("codex", ["-m", "gpt-6.1-sol", "-c", "approval_policy=never", "exec", "check"], "codex", ""),
            ("codex", ["e", "check"], "codex", ""),
            ("codex", ["review"], "codex", ""),
            ("grok", ["-p", "hello"], "grok", grok_payload),
            ("grok", ["--single"], "grok", grok_payload),
            ("node", ["/opt/command-code/dist/index.mjs", "-p", "hi"], "command-code", ""),
        ]
        for argv0, cli_args, agent, stdin_text in silent_cases:
            invoke_as(argv0, cli_args, agent, stdin_text)
            self.assertFalse(self.mpv_log.exists(), (argv0, cli_args, agent))

        interactive_cases = [
            ("agy", ["--dangerously-skip-permissions", "--settings", "{}"], "antigravity", agy_payload),
            ("claude", ["--dangerously-skip-permissions"], "claude", ""),
            ("cursor-agent", ["--disable-sigusr1", "/opt/cursor-agent/index.js", "--yolo"], "cursor", cursor_payload),
            ("codex", ["-p", "work", "resume", "--yolo"], "codex", ""),
            ("grok", [], "grok", grok_payload),
            ("node", ["/opt/command-code/dist/index.mjs", "--trust"], "command-code", ""),
        ]
        for argv0, cli_args, agent, stdin_text in interactive_cases:
            invoke_as(argv0, cli_args, agent, stdin_text)
            self.assertTrue(self.mpv_log.exists(), (argv0, cli_args, agent))

    def test_grok_notifies_only_on_end_turn(self):
        project = self.root / "secret-project"
        project.mkdir()

        # Session shutdown or channel closed events (app exit) must be silent
        for exit_reason in ("channel_closed", "shutdown"):
            quiet = self.run_notifier(
                "grok",
                dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
                stdin=json.dumps({"hookEventName": "stop", "reason": exit_reason}),
                cwd=project,
            )
            self.assertEqual(quiet.returncode, 0)
            self.assertEqual((quiet.stdout, quiet.stderr), ("", ""))
            self.assertFalse(self.mpv_log.exists())
            self.assertFalse(self.curl_log.exists())

        # Genuine turn completion notifies
        proc = self.run_notifier(
            "grok",
            dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
            stdin=json.dumps({"hookEventName": "stop", "reason": "end_turn"}),
            cwd=project,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual((proc.stdout, proc.stderr), ("", ""))
        self.assertTrue(self.mpv_log.exists())
        args = self.curl_log.read_text()
        self.assertIn("X-Title: Grok finished", args)
        self.assertIn("Turn complete in secret-project", args)
        self.assertEqual(self.curl_stdin.read_text(), "")

    def test_cursor_notifies_on_turn_completion_and_skips_aborted(self):
        project = self.repo / "secret-project"
        project.mkdir()

        # Aborted turn must be silent
        quiet = self.run_notifier(
            "cursor",
            dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
            stdin=json.dumps({"status": "aborted", "workspace_roots": [str(project)]}),
            cwd=project,
        )
        self.assertEqual(quiet.returncode, 0)
        self.assertEqual((quiet.stdout, quiet.stderr), ("", ""))
        self.assertFalse(self.mpv_log.exists())
        self.assertFalse(self.curl_log.exists())

        # Genuine turn completion notifies and extracts project name even from ~/.cursor cwd
        wrong_cwd = self.root / ".cursor"
        wrong_cwd.mkdir()
        proc = self.run_notifier(
            "cursor",
            dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
            stdin=json.dumps({"status": "completed", "workspace_roots": [str(project)]}),
            cwd=wrong_cwd,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual((proc.stdout, proc.stderr), ("", ""))
        self.assertTrue(self.mpv_log.exists())
        args = self.curl_log.read_text()
        self.assertIn("X-Title: Cursor finished", args)
        self.assertIn("Turn complete in secret-project", args)
        self.assertNotIn(".cursor", args)
        self.assertEqual(self.speech_log.read_text(), "sample-repo\n")
        self.assertEqual(self.curl_stdin.read_text(), "")

    def test_cursor_home_and_workspace_hooks_log_one_completion_per_generation(self):
        hook_dir = self.root / ".cursor"
        hook_dir.mkdir()
        for workspace in (self.root, self.repo):
            payload = {"status": "completed", "conversation_id": "fixture-chat", "generation_id": workspace.name,
                       "loop_count": 0, "workspace_roots": [str(workspace)]}
            for cwd in (hook_dir, workspace):
                result = self.run_notifier("cursor", stdin=json.dumps(payload), cwd=cwd)
                self.assertEqual(result.returncode, 0)
        logged = self.notify_history.read_text().splitlines()
        self.assertEqual([row.split("\t")[1] for row in logged], ["cursor", "cursor"])
        self.assertEqual(self.run_cli("log").stdout.count("cursor"), 2)

    def test_gate_edge_cases_match_with_and_without_jq(self):
        project = self.root / "edge-proj"
        project.mkdir()
        no_jq_bin = self.root / "no-jq-bin"
        no_jq_bin.mkdir()
        for entry in os.environ["PATH"].split(":"):
            if not entry or not os.path.isdir(entry):
                continue
            for name in os.listdir(entry):
                if name == "jq":
                    continue
                dst = no_jq_bin / name
                src = os.path.join(entry, name)
                if not dst.exists() and os.access(src, os.X_OK):
                    os.symlink(src, dst)

        path_modes: list[tuple[str, dict[str, str] | None]] = [("python_fallback", {"PATH": f"{self.mock_bin}:{no_jq_bin}"})]
        if shutil.which("jq"):
            path_modes.insert(0, ("jq", None))

        for mode, extra in path_modes:
            # Antigravity root path falls back to "workspace"; non-object stays silent.
            self.mpv_log.unlink(missing_ok=True)
            res = self.run_notifier("antigravity", stdin=json.dumps({"fullyIdle": True, "workspacePaths": ["/"]}), extra_env=extra)
            self.assertEqual(res.returncode, 0, mode)
            self.assertTrue(self.mpv_log.exists(), mode)
            self.mpv_log.unlink(missing_ok=True)
            res = self.run_notifier("antigravity", stdin="[true]", extra_env=extra)
            self.assertFalse(self.mpv_log.exists(), mode)

            # Grok malformed JSON or missing/null reason stays fail-open.
            for payload in ("{malformed", json.dumps({"reason": None})):
                self.mpv_log.unlink(missing_ok=True)
                res = self.run_notifier("grok", stdin=payload, extra_env=extra, cwd=project)
                self.assertTrue(self.mpv_log.exists(), (mode, payload))

            # Cursor honors CURSOR_PROJECT_DIR unless aborted; .cursor cwd falls back to workspace.
            self.mpv_log.unlink(missing_ok=True)
            res = self.run_notifier(
                "cursor",
                stdin=json.dumps({"status": "aborted"}),
                extra_env={"CURSOR_PROJECT_DIR": str(project), **(extra or {})},
            )
            self.assertFalse(self.mpv_log.exists(), mode)

            self.mpv_log.unlink(missing_ok=True)
            cursor_dir = self.root / ".cursor"
            cursor_dir.mkdir(exist_ok=True)
            res = self.run_notifier(
                "cursor",
                dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
                stdin="not-json",
                extra_env=extra,
                cwd=cursor_dir,
            )
            self.assertTrue(self.mpv_log.exists(), mode)
            self.assertIn("Turn complete in workspace", self.curl_log.read_text(), mode)
            self.curl_log.unlink(missing_ok=True)

            # Codex attention: malformed/multiple objects stay silent; empty cwd falls back to cwd.
            self.mpv_log.unlink(missing_ok=True)
            res = self.run_notifier(
                "codex", "--attention",
                stdin='{"hook_event_name":"PermissionRequest"}{"hook_event_name":"PermissionRequest"}',
                extra_env=extra,
            )
            self.assertFalse(self.mpv_log.exists(), mode)

            self.mpv_log.unlink(missing_ok=True)
            res = self.run_notifier(
                "codex", "--attention",
                dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
                stdin=json.dumps({"hook_event_name": "PermissionRequest", "cwd": ""}),
                extra_env=extra,
                cwd=project,
            )
            self.assertTrue(self.mpv_log.exists(), mode)
            self.assertIn("Check Codex in edge-proj", self.curl_log.read_text(), mode)
            self.curl_log.unlink(missing_ok=True)


class CodexAttentionTests(NotifyFixture):
    def payload(self, **overrides):
        return {
            "hook_event_name": "PostModelRequest",
            "session_id": "fixture-session",
            "turn_id": "fixture-turn",
            "model": "fixture-model",
            "cwd": str(self.root / "secret-project"),
            "status": "failed",
            "error": (
                "You've hit your usage limit. Upgrade to Pro "
                "(https://chatgpt.com/explore/pro), visit "
                "https://chatgpt.com/settings/usage to purchase more credits "
                "or try again at 11:53 PM."
            ),
            **overrides,
        }

    def test_usage_limit_uses_existing_bell_phone_and_history(self):
        payload = self.payload()
        proc = self.run_notifier(
            "codex", "--attention",
            dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
            stdin=json.dumps(payload),
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual((proc.stdout, proc.stderr), ("", ""))
        self.assertIn(str(self.cf_dir / "bell.mp3"), self.mpv_log.read_text())
        self.assertIn("X-Title: Codex needs attention", self.curl_log.read_text())
        self.assertIn("Check Codex in secret-project", self.curl_log.read_text())
        self.assertEqual(self.curl_stdin.read_text(), "")
        history = self.notify_history.read_text()
        self.assertIn("\tcodex\tbell,phone\n", history)
        for private in (payload["error"], payload["session_id"], payload["turn_id"]):
            self.assertNotIn(private, self.curl_log.read_text() + history)

    def test_non_limit_requests_and_subagents_stay_silent(self):
        changes = (
            {"status": "completed"},
            {"status": "cancelled"},
            {"status": None},
            {"hook_event_name": "Stop"},
            {"hook_event_name": "PreToolUse", "tool_name": "exec_command"},
            {"error": "Rate limit reached; retrying in 1 second"},
            {"error": "network connection lost"},
            {"error": "context window exceeded"},
            {"error": None},
            {"error": {"message": "You've hit your usage limit"}},
            {"agent_id": "fixture-subagent"},
            {"agent_type": "worker"},
        )
        for change in changes:
            with self.subTest(change=change):
                proc = self.run_notifier(
                    "codex", "--attention",
                    dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
                    stdin=json.dumps(self.payload(**change)),
                )
                self.assertEqual(proc.returncode, 0)
                self.assertEqual((proc.stdout, proc.stderr), ("", ""))
                self.assertFalse(self.mpv_log.exists())
                self.assertFalse(self.curl_log.exists())
                self.assertFalse(self.notify_history.exists())

    def test_missing_or_malformed_payload_stays_silent(self):
        for raw in ("", "{", "null", "[]", '"You\'ve hit your usage limit"', "{}"):
            with self.subTest(raw=raw):
                proc = self.run_notifier("codex", "--attention", stdin=raw)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual((proc.stdout, proc.stderr), ("", ""))
                self.assertFalse(self.mpv_log.exists())
                self.assertFalse(self.curl_log.exists())
                self.assertFalse(self.notify_history.exists())

    def test_usage_limit_respects_codex_and_channel_switches(self):
        self.write_prefs("codex=0\n")
        proc = self.run_notifier(
            "codex", "--attention", stdin=json.dumps(self.payload()),
            dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
        )
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(self.mpv_log.exists())
        self.assertFalse(self.curl_log.exists())
        self.assertFalse(self.notify_history.exists())

        self.write_prefs("bell=0\nphone=1\n")
        proc = self.run_notifier(
            "codex", "--attention", stdin=json.dumps(self.payload()),
            dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
        )
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(self.mpv_log.exists())
        self.assertTrue(self.curl_log.exists())
        self.assertIn("\tcodex\tphone\n", self.notify_history.read_text())

    def test_usage_limit_accepts_codex_typographic_apostrophe(self):
        proc = self.run_notifier(
            "codex", "--attention",
            stdin=json.dumps(self.payload(error="You’ve hit your usage limit.")),
        )
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(self.mpv_log.exists())

    def test_approval_and_question_hooks_notify_including_subagents(self):
        self.write_prefs("phone=0\n")
        events = (
            {"hook_event_name": "PermissionRequest", "tool_name": "Bash"},
            {"hook_event_name": "PermissionRequest", "tool_name": "mcp__fixture__write"},
            {"hook_event_name": "PreToolUse", "tool_name": "request_user_input"},
            {"hook_event_name": "PreToolUse", "tool_name": "request_user_input_async"},
        )
        for event in events:
            for subagent in ({}, {"agent_id": "fixture-child", "agent_type": "worker"}):
                with self.subTest(event=event, subagent=subagent):
                    proc = self.run_notifier(
                        "codex", "--attention",
                        stdin=json.dumps({"cwd": str(REPO_ROOT), **event, **subagent}),
                    )
                    self.assertEqual(proc.returncode, 0)
                    self.assertEqual((proc.stdout, proc.stderr), ("", ""))
                    self.assertTrue(self.mpv_log.exists())
                    self.assertIn("\tcodex\tbell\n", self.notify_history.read_text())
                    self.mpv_log.unlink()
                    self.notify_history.unlink()


class HookWiringTests(unittest.TestCase):
    def test_every_existing_stop_hook_uses_shared_notifier(self):
        claude = json.loads((REPO_ROOT / "agents/claude.json").read_text())
        command = json.loads(
            (REPO_ROOT / "agents/command-code-settings.json").read_text()
        )
        with (REPO_ROOT / "agents/grok.toml").open("rb") as file:
            grok = tomllib.load(file)
        with (REPO_ROOT / "agents/codex.toml").open("rb") as file:
            codex = tomllib.load(file)

        antigravity = json.loads(
            (REPO_ROOT / "agents/antigravity-hooks.json").read_text()
        )
        cursor = json.loads(
            (REPO_ROOT / "agents/cursor-hooks.json").read_text()
        )

        commands = [
            claude["hooks"]["Stop"][0]["hooks"][0]["command"],
            command["hooks"]["Stop"][0]["hooks"][0]["command"],
            grok["hooks"]["Stop"][0]["hooks"][0]["command"],
            codex["hooks"]["Stop"][0]["hooks"][0]["command"],
            antigravity["turn-bell"]["Stop"][0]["command"],
            cursor["hooks"]["stop"][0]["command"],
        ]
        self.assertTrue(all("clusterfork-notify" in item for item in commands))
        self.assertTrue(all("mpv" not in item for item in commands))
        self.assertIn("antigravity", antigravity["turn-bell"]["Stop"][0]["command"])
        self.assertIn("cursor", cursor["hooks"]["stop"][0]["command"])
        self.assertFalse(grok["compat"]["claude"]["hooks"])

    def test_codex_repo_leaves_model_unspecified(self):
        with (REPO_ROOT / "agents/codex.toml").open("rb") as file:
            codex = tomllib.load(file)
        self.assertNotIn("model", codex)
        self.assertNotIn("model_reasoning_effort", codex)


class NotifyCommandTests(NotifyFixture):
    def test_bash_n(self):
        for path in (NOTIFIER, NOTIFY_CMD):
            proc = subprocess.run(
                ["bash", "-n", str(path)],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_no_args_prints_default_on_status(self):
        proc = self.run_cli(dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(
            proc.stdout,
            "  notify  ›  on\n"
            "\n"
            "       bell           on  100%\n"
            "       turn-bell      off\n"
            f"       phone          on  {PHONE_URL}\n"
            "\n"
            "       claude         on\n"
            "       codex          on\n"
            "       command-code   on\n"
            "       grok           on\n"
            "       antigravity    on\n"
            "       cursor         on\n"
            "\n"
            "  recent notifications  ›  last 5\n"
            "\n"
            "       time                         triggered by   notifications\n"
            "       none yet\n",
        )

    def test_status_without_ntfy_url(self):
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("phone          on  no ntfy url", proc.stdout)

    def test_toggle_and_explicit_set_persist_for_the_hook(self):
        first = self.run_cli("bell")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, "  ✓  bell  off\n")
        self.assertEqual(
            (self.cf_dir / "notify-prefs").read_text(),
            "bell=0\nphone=1\nclaude=1\ncodex=1\ncommand-code=1\ngrok=1\nantigravity=1\ncursor=1\nvolume=100\nturn-bell=0\n",
        )

        silent = self.run_notifier(dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n")
        self.assertEqual(silent.returncode, 0)
        self.assertFalse(self.mpv_log.exists())
        self.assertTrue(self.curl_log.exists())
        self.curl_log.unlink()

        again = self.run_cli("bell")
        self.assertEqual(again.stdout, "  ✓  bell  on\n")

        off = self.run_cli("grok", "off")
        self.assertEqual(off.returncode, 0, off.stderr)
        self.assertEqual(off.stdout, "  ✓  grok  off\n")
        grok = self.run_notifier("grok", dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n")
        self.assertEqual(grok.returncode, 0)
        self.assertFalse(self.mpv_log.exists())

        on = self.run_cli("grok", "on")
        self.assertEqual(on.stdout, "  ✓  grok  on\n")
        status = self.run_cli("status")
        self.assertIn("  notify  ›  on\n", status.stdout)
        self.assertIn("       grok           on\n", status.stdout)

    def test_all_on_and_all_off(self):
        off = self.run_cli("all", "off")
        self.assertEqual(off.returncode, 0, off.stderr)
        self.assertEqual(off.stdout, "  ✓  all  off\n")
        self.assertEqual(
            (self.cf_dir / "notify-prefs").read_text(),
            "bell=0\nphone=0\nclaude=0\ncodex=0\ncommand-code=0\ngrok=0\nantigravity=0\ncursor=0\nvolume=100\nturn-bell=0\n",
        )
        status = self.run_cli()
        self.assertTrue(status.stdout.startswith("  notify  ›  off\n"))
        silent = self.run_notifier(dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n")
        self.assertEqual(silent.returncode, 0)
        self.assertFalse(self.mpv_log.exists())
        self.assertFalse(self.curl_log.exists())

        on = self.run_cli("all", "on")
        self.assertEqual(on.returncode, 0, on.stderr)
        self.assertEqual(on.stdout, "  ✓  all  on\n")
        restored = self.run_cli()
        self.assertTrue(restored.stdout.startswith("  notify  ›  on\n"))
        for line in (
            "       bell           on  100%\n",
            "       claude         on\n",
            "       grok           on\n",
        ):
            self.assertIn(line, restored.stdout)

        missing = self.run_cli("all")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("notify all requires on or off", missing.stderr)

    def test_all_agents_off_status_is_off(self):
        for agent in ("claude", "codex", "command-code", "grok", "antigravity", "cursor"):
            proc = self.run_cli(agent, "off")
            self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.startswith("  notify  ›  off\n"))

    def test_unknown_target_and_bad_value_fail(self):
        unknown = self.run_cli("particle")
        self.assertEqual(unknown.returncode, 1)
        self.assertIn("unknown target: particle", unknown.stderr)
        bad = self.run_cli("bell", "maybe")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("expected on or off, not maybe", bad.stderr)
        extra = self.run_cli("bell", "on", "now")
        self.assertEqual(extra.returncode, 1)
        self.assertIn("unexpected argument: now", extra.stderr)

    def test_help_exits_zero(self):
        proc = self.run_cli("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("notify bell [on|off]", proc.stdout)
        self.assertIn("notify all on|off", proc.stdout)
        self.assertIn("notify volume <0-100>", proc.stdout)
        self.assertIn("notify test [bell|phone]", proc.stdout)
        self.assertIn("notify log [count]", proc.stdout)

    def test_status_shows_five_recent_triggers_and_log_shows_more(self):
        rows = [
            (f"2026-09-02T12:{minute:02d}:00-0400", "codex", "bell,phone")
            for minute in range(8)
        ]
        self.write_history(rows)

        display_env = {"TZ": "America/New_York", "LC_ALL": "C"}
        status = self.run_cli("status", extra_env=display_env)
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("recent notifications  ›  last 5", status.stdout)
        self.assertNotIn("2026-09-02T12:02:00-0400", status.stdout)
        for minute in range(3, 8):
            self.assertIn(f"Sep 2, 2026 12:{minute:02d} PM EDT", status.stdout)
        self.assertLess(
            status.stdout.index("Sep 2, 2026 12:07 PM EDT"),
            status.stdout.index("Sep 2, 2026 12:06 PM EDT"),
        )
        self.assertIn("codex          bell, phone", status.stdout)

        history = self.run_cli("log", extra_env=display_env)
        self.assertEqual(history.returncode, 0, history.stderr)
        self.assertIn("notify log  ›  last 50", history.stdout)
        for minute in range(8):
            self.assertIn(f"Sep 2, 2026 12:{minute:02d} PM EDT", history.stdout)

        limited = self.run_cli("log", "2", extra_env=display_env)
        self.assertEqual(limited.returncode, 0, limited.stderr)
        self.assertIn("notify log  ›  last 2", limited.stdout)
        self.assertIn("Sep 2, 2026 12:07 PM EDT", limited.stdout)
        self.assertIn("Sep 2, 2026 12:06 PM EDT", limited.stdout)
        self.assertNotIn("Sep 2, 2026 12:05 PM EDT", limited.stdout)

    def test_log_rejects_counts_outside_retained_history(self):
        for value in ("0", "201", "all"):
            proc = self.run_cli("log", value)
            self.assertEqual(proc.returncode, 1)
            self.assertIn(f"notify log expects 1-200, not {value}", proc.stderr)

    def test_test_bell_plays_even_when_pref_is_off(self):
        self.write_prefs("bell=0\nphone=0\nvolume=40\n")
        proc = self.run_cli("test", "bell")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "  ✓  bell  playing\n")
        self.assertEqual(proc.stderr, "")
        log = self.wait_file(self.mpv_log)
        self.assertEqual(log.splitlines()[-1], "-")
        self.assertEqual(self.wait_file(self.speech_log), "sample-repo\n")
        self.assertIn("--volume=40", log)
        self.assertFalse(self.curl_log.exists())
        self.assertIn("bell=0\n", (self.cf_dir / "notify-prefs").read_text())

    def test_test_bell_returns_without_waiting_for_playback(self):
        pid_file = self.root / "mpv.pid"

        def _kill_mpv() -> None:
            try:
                os.kill(int(pid_file.read_text()), 15)
            except (OSError, ValueError, FileNotFoundError):
                pass

        self.addCleanup(_kill_mpv)
        self._write_mock(
            "mpv",
            'cat >/dev/null\n'
            'echo $$ >"$FAKE_MPV_PID"\n'
            'printf "%s\\n" "$@" >"$FAKE_MPV_LOG.tmp"\n'
            'mv -- "$FAKE_MPV_LOG.tmp" "$FAKE_MPV_LOG"\n'
            "sleep 8\n",
        )
        proc = self.run_cli(
            "test",
            "bell",
            extra_env={"FAKE_MPV_PID": str(pid_file)},
            timeout=2,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "  ✓  bell  playing\n")
        self.assertEqual(self.wait_file(self.mpv_log).splitlines()[-1], "-")

    def test_test_phone_posts_even_when_pref_is_off(self):
        self.write_prefs("bell=0\nphone=0\n")
        proc = self.run_cli(
            "test",
            "phone",
            dotenv=(
                f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n"
                "CLUSTERFORK_NTFY_TOKEN=test-token\n"
            ),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, f"  ✓  phone  posted to {PHONE_URL}\n")
        self.assertEqual(proc.stderr, "")
        self.assertFalse(self.mpv_log.exists())
        args = self.curl_log.read_text()
        self.assertIn("X-Title: Clusterfork test", args)
        self.assertIn("Phone path works", args)
        self.assertIn("Authorization: Bearer test-token", args)
        self.assertIn(PHONE_URL, args)
        self.assertNotIn("Turn complete", args)
        self.assertEqual(self.curl_stdin.read_text(), "")
        self.assertIn("phone=0\n", (self.cf_dir / "notify-prefs").read_text())
        _, source, notifications = self.notify_history.read_text().strip().split("\t")
        self.assertEqual((source, notifications), ("test", "phone"))

    def test_test_both_channels(self):
        proc = self.run_cli("test", dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            proc.stdout,
            "  ✓  bell  playing\n"
            f"  ✓  phone  posted to {PHONE_URL}\n",
        )
        self.assertEqual(proc.stderr, "")
        self.assertEqual(self.wait_file(self.mpv_log).splitlines()[-1], "-")
        args = self.curl_log.read_text()
        self.assertIn("X-Title: Clusterfork test", args)
        self.assertIn("Phone path works", args)

    def test_test_phone_without_url_fails(self):
        proc = self.run_cli("test", "phone")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertIn("phone  no ntfy url", proc.stderr)
        self.assertFalse(self.curl_log.exists())
        self.assertFalse(self.mpv_log.exists())

    def test_test_reports_delivery_failures(self):
        phone = self.run_cli(
            "test",
            "phone",
            dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
            extra_env={"FAKE_CURL_EXIT": "22"},
        )
        self.assertEqual(phone.returncode, 1)
        self.assertIn("phone  post failed", phone.stderr)
        self.assertEqual(phone.stdout, "")

    def test_test_unknown_channel_fails(self):
        proc = self.run_cli("test", "particle")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("notify test expects bell or phone, not particle", proc.stderr)
        self.assertFalse(self.mpv_log.exists())
        self.assertFalse(self.curl_log.exists())

    def test_volume_sets_mpv_and_survives_all_off(self):
        proc = self.run_cli("volume", "40")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "  ✓  volume  100% → 40%\n")
        self.assertIn("volume=40\n", (self.cf_dir / "notify-prefs").read_text())

        percent = self.run_cli("volume", "25%")
        self.assertEqual(percent.returncode, 0, percent.stderr)
        self.assertEqual(percent.stdout, "  ✓  volume  40% → 25%\n")

        hook = self.run_notifier()
        self.assertEqual(hook.returncode, 0)
        self.assertIn("--volume=25", self.mpv_log.read_text())

        self.run_cli("all", "off")
        self.assertIn("volume=25\n", (self.cf_dir / "notify-prefs").read_text())
        status = self.run_cli()
        self.assertIn("bell           off  25%", status.stdout)

        missing = self.run_cli("volume")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("notify volume requires 0-100", missing.stderr)
        bad = self.run_cli("volume", "101")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("expected 0-100, not 101", bad.stderr)

    def test_turn_bell_precedes_spoken_name_and_survives_all_off(self):
        order_log = self.root / "mpv-order.log"
        self._write_mock(
            "mpv",
            'if [[ "${!#}" == - ]]; then cat >/dev/null; fi\n'
            f'printf "%s\\n" "${{!#}}" >>"{order_log}"\n',
        )
        on = self.run_cli("turn-bell", "on")
        self.assertEqual(on.returncode, 0, on.stderr)
        self.assertEqual(on.stdout, "  ✓  turn-bell  on\n")
        self.assertIn("turn-bell=1\n", (self.cf_dir / "notify-prefs").read_text())

        proc = self.run_notifier()
        self.assertEqual(proc.returncode, 0)
        targets = order_log.read_text().splitlines()
        self.assertEqual(len(targets), 2)
        self.assertTrue(targets[0].endswith("bell.mp3"), targets)
        self.assertEqual(targets[1], "-")

        self.run_cli("all", "off")
        self.assertIn("turn-bell=1\n", (self.cf_dir / "notify-prefs").read_text())
        toggle = self.run_cli("turn-bell")
        self.assertEqual(toggle.stdout, "  ✓  turn-bell  off\n")
        self.assertIn("turn-bell=0\n", (self.cf_dir / "notify-prefs").read_text())

    def test_colored_status_with_clicolor_force(self):
        proc = self.run_cli(
            dotenv=f"CLUSTERFORK_NTFY_URL={PHONE_URL}\n",
            extra_env={"CLICOLOR_FORCE": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("\033[1mnotify\033[0m  \033[90m›\033[0m  \033[1;32mon\033[0m\n", proc.stdout)
        self.assertIn("\033[1mbell         \033[0m  \033[32mon\033[0m  100%\n", proc.stdout)
        self.assertIn(
            f"\033[1mphone        \033[0m  \033[32mon\033[0m  {PHONE_URL}\n",
            proc.stdout,
        )
        self.assertIn(
            "  \033[1mrecent notifications\033[0m  \033[90m›\033[0m  last 5\n",
            proc.stdout,
        )
        self.assertIn("       none yet\n", proc.stdout)

    def test_colored_status_off_state(self):
        self.write_prefs("bell=0\nphone=0\nclaude=0\ncodex=0\ncommand-code=0\ngrok=0\nantigravity=0\ncursor=0\nvolume=50\n")
        proc = self.run_cli(extra_env={"CLICOLOR_FORCE": "1"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("\033[1mnotify\033[0m  \033[90m›\033[0m  \033[1;31moff\033[0m\n", proc.stdout)
        self.assertIn("\033[1mbell         \033[0m  \033[31moff\033[0m  50%\n", proc.stdout)

    def test_colored_history_rows(self):
        self.write_history([("2026-09-02T12:07:00-0400", "codex", "bell,phone")])
        proc = self.run_cli(
            "log",
            "5",
            extra_env={"CLICOLOR_FORCE": "1", "TZ": "America/New_York", "LC_ALL": "C"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("  \033[1mnotify log\033[0m  \033[90m›\033[0m  last 5\n", proc.stdout)
        self.assertIn(
            "       \033[1mtime                         triggered by   notifications\033[0m\n",
            proc.stdout,
        )
        self.assertIn("Sep 2, 2026 12:07 PM EDT", proc.stdout)
        self.assertIn("\033[36mcodex        \033[0m", proc.stdout)
        self.assertIn("bell, phone", proc.stdout)

    def test_colored_actions(self):
        off = self.run_cli("bell", extra_env={"CLICOLOR_FORCE": "1"})
        self.assertEqual(off.returncode, 0, off.stderr)
        self.assertEqual(off.stdout, "  \033[1;32m✓\033[0m  \033[1mbell\033[0m  \033[31moff\033[0m\n")

        on = self.run_cli("bell", extra_env={"CLICOLOR_FORCE": "1"})
        self.assertEqual(on.returncode, 0, on.stderr)
        self.assertEqual(on.stdout, "  \033[1;32m✓\033[0m  \033[1mbell\033[0m  \033[32mon\033[0m\n")

        vol = self.run_cli("volume", "40", extra_env={"CLICOLOR_FORCE": "1"})
        self.assertEqual(vol.returncode, 0, vol.stderr)
        self.assertEqual(vol.stdout, "  \033[1;32m✓\033[0m  \033[1mvolume\033[0m  100% → 40%\n")

    def test_colored_errors(self):
        proc = self.run_cli("particle", extra_env={"CLICOLOR_FORCE": "1"})
        self.assertEqual(proc.returncode, 1)
        self.assertIn("  \033[1;31m✗\033[0m  unknown target: particle\n", proc.stderr)
        self.assertIn("Use: notify", proc.stderr)

    def test_no_color_overrides_force(self):
        proc = self.run_cli(
            "bell",
            extra_env={"CLICOLOR_FORCE": "1", "NO_COLOR": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("\033[", proc.stdout)

    def test_clicolor_zero_disables_color(self):
        proc = self.run_cli(
            "bell",
            extra_env={"CLICOLOR": "0"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("\033[", proc.stdout)

    def test_term_dumb_disables_color(self):
        proc = self.run_cli(
            "bell",
            extra_env={"TERM": "dumb"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("\033[", proc.stdout)


if __name__ == "__main__":
    unittest.main()
