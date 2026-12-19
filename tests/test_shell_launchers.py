"""Lean deterministic tests for tmux-wrapped launchers.

Covers: bash -n, sourcing + type checks, mock tmux on PATH for
session-name sanitization and arg/env forwarding. No real tmux
server or flaky pty timing required.
"""

import base64
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent


def run_bash(script: str, env=None, cwd=None, timeout=5):
    return subprocess.run(
        ["bash", "-c", script],
        cwd=str(cwd or REPO_ROOT),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
    )


def has_shellcheck():
    return shutil.which("shellcheck") is not None


class ShellSyntaxTests(unittest.TestCase):
    def test_bash_n(self):
        for p in [REPO_ROOT / "bash_profile.sh"] + sorted(
            (REPO_ROOT / "shell").glob("*.sh")
        ):
            proc = run_bash(f"bash -n {p}")
            self.assertEqual(
                proc.returncode, 0, f"bash -n failed for {p}: {proc.stderr}"
            )

    def test_shellcheck_if_available(self):
        if not has_shellcheck():
            self.skipTest("shellcheck not installed")
        procs = []
        for p in sorted((REPO_ROOT / "shell").glob("*.sh")):
            proc = run_bash(f"shellcheck -s bash -e SC2148 -e SC2163 {p} 2>&1")
            procs.append((p, proc))
        fails = [(p, r.stdout + r.stderr) for p, r in procs if r.returncode != 0]
        self.assertEqual(fails, [], f"shellcheck failed: {fails}")


class SourcingTests(unittest.TestCase):
    def test_launchers_sourceable(self):
        script = (
            "source bash_profile.sh; "
            "type _cf_tmux >/dev/null; "
            'for fn in cl cc ca cmd ag gk grok; do type "$fn" >/dev/null; done; '
            'echo ok'
        )
        proc = run_bash(script)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ok", proc.stdout)

    def test_chrome_not_wrapped(self):
        proc = run_bash("source bash_profile.sh; type chrome")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("_cf_tmux", proc.stdout)
        self.assertIn("prime-run google-chrome --ozone-platform=x11", proc.stdout)

    def test_rotate_helpers_exist(self):
        proc = run_bash(
            "source bash_profile.sh; "
            "for fn in rotate-claude rotate-codex rotate-cursor-cli rotate-grok rotate-antigravity; "
            "do type \"$fn\" >/dev/null; done; echo ok"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ok", proc.stdout)

    def test_no_launcher_uses_command_builtin(self):
        for p in sorted((REPO_ROOT / "shell").glob("*.sh")):
            text = p.read_text()
            self.assertNotIn(
                "command cmd",
                text,
                f"{p.name} must not use shell builtin 'command cmd' — tmux execvp cannot run builtins (regression for cmd)",
            )
            self.assertNotIn(
                "_cf_tmux command",
                text,
                f"{p.name} must not pass shell builtin 'command' to _cf_tmux/tmux",
            )

    def test_cmd_uses_resolved_binary(self):
        text = (REPO_ROOT / "shell" / "cmd.sh").read_text()
        self.assertIn("type -P cmd", text)
        self.assertNotIn("_cf_tmux command", text)


class CcRotationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.codex_home = Path(temporary.name)
        environment = patch.dict(os.environ, {"CODEX_HOME": str(self.codex_home)})
        environment.start()
        self.addCleanup(environment.stop)

    def test_history_is_shared_after_rotation_before_opening_the_picker(self):
        proc = run_bash('''
source shell/codex.sh
rotate-codex() {
  python3 - <<'PY'
import json, os
from pathlib import Path
path = Path(os.environ["CODEX_HOME"]) / "sessions" / "rollout.jsonl"
path.parent.mkdir()
path.write_text(json.dumps({"type": "session_meta", "payload": {
    "account_scoped": True, "id": "thread-id", "creator_account_id": "old-account"}}) + "\\n")
PY
}
_cf_launch_codex() {
  python3 - <<'PY'
import json, os
from pathlib import Path
path = Path(os.environ["CODEX_HOME"]) / "sessions" / "rollout.jsonl"
payload = json.loads(path.read_text())["payload"]
assert "account_scoped" not in payload
assert payload["creator_account_id"] == "old-account"
print("picker opened with shared history")
PY
}
cc --last
''')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "picker opened with shared history")
        self.assertIn("shared 1 saved Codex sessions", proc.stderr)

    def test_rotation_runs_first_without_receiving_codex_arguments(self):
        proc = run_bash('''
source shell/codex.sh
rotate-codex() { printf 'rotate:%s\\n' "$#"; }
_cf_launch_codex() { printf 'launch\\n'; printf '%s\\n' "$@"; }
cc --last 'a prompt with spaces'
''')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.splitlines(), [
            "rotate:0", "launch", "tmux", "resume", "--yolo", "--last", "a prompt with spaces",
        ])

    def test_profile_selects_saved_account_and_is_not_forwarded(self):
        cases = (
            ("--profile work", "work"),
            ("--profile=work", "work"),
            ("-p work", "work"),
            ("-pwork", "work"),
        )
        for flags, name in cases:
            with self.subTest(flags=flags):
                proc = run_bash(f'''
source shell/codex.sh
rotate-codex() {{ printf 'rotate:%s\\n' "$*"; }}
_cf_launch_codex() {{ printf 'launch\\n'; printf '%s\\n' "$@"; }}
cc --last {flags} 'a prompt'
''')
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout.splitlines(), [
                    f"rotate:{name}", "launch", "tmux", "resume", "--yolo", "--last", "a prompt",
                ])

    def test_profile_after_double_dash_stays_with_codex(self):
        proc = run_bash('''
source shell/codex.sh
rotate-codex() { printf 'rotate:%s\\n' "$#"; }
_cf_launch_codex() { printf 'launch\\n'; printf '%s\\n' "$@"; }
cc -- --profile work
''')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.splitlines(), [
            "rotate:0", "launch", "tmux", "resume", "--yolo", "--", "--profile", "work",
        ])

    def test_missing_or_repeated_profile_fails_before_rotation_or_launch(self):
        for invocation in ("cc --profile", "cc --profile --last", "cc --profile=",
                           "cc --profile work --profile other"):
            with self.subTest(invocation=invocation):
                proc = run_bash(f'''
source shell/codex.sh
rotate-codex() {{ printf 'unexpected rotate\\n'; }}
_cf_launch_codex() {{ printf 'unexpected launch\\n'; }}
{invocation}
''')
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, "")
                self.assertIn("cc: --profile", proc.stderr)

    def test_rotation_failure_stops_launch_and_preserves_exit_status(self):
        proc = run_bash('''
source shell/codex.sh
rotate-codex() { printf 'rotation failed\\n' >&2; return 42; }
_cf_launch_codex() { printf 'unexpected launch\\n'; }
cc --last
''')
        self.assertEqual(proc.returncode, 42)
        self.assertEqual(proc.stdout, "")
        self.assertIn("rotation failed", proc.stderr)


class MockTmuxTests(unittest.TestCase):
    """Mock tmux on PATH to verify forwarding without a real tmux server."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.mock_bin = self.tmp_path / "mock-bin"
        self.fake_bin = self.tmp_path / "fake-bin"
        self.mock_bin.mkdir()
        self.fake_bin.mkdir()
        self.log = self.tmp_path / "mock-tmux.log"

        (self.mock_bin / "tmux").write_text(
            '#!/bin/bash\n'
            f'LOG="${{MOCK_TMUX_LOG:-{self.log}}}"\n'
            'printf "TMUX_CALL: %s\\n" "$*" >> "$LOG"\n'
            'if [[ "$1" == "has-session" ]]; then\n'
            '  target=""\n'
            '  args=("$@")\n'
            '  for i in "${!args[@]}"; do\n'
            '    if [[ "${args[i]}" == "-t" ]]; then target="${args[i+1]:-}"; break; fi\n'
            '  done\n'
            '  if [[ "$target" == =* ]]; then\n'
            '    target="${target#=}"\n'
            '  elif [[ "$target" == "~" ]]; then\n'
            '    # An unescaped tilde selects the marked pane, not a session name.\n'
            '    exit 1\n'
            '  fi\n'
            '  if [[ -n "${MOCK_TMUX_EXISTING_SESSIONS:-}" ]]; then\n'
            '    if [[ "${MOCK_TMUX_EXISTING_SESSIONS}" == *\\|* ]]; then\n'
            '      IFS="|" read -ra _mock_sess <<< "$MOCK_TMUX_EXISTING_SESSIONS"\n'
            '      for s in "${_mock_sess[@]}"; do\n'
            '        if [[ "$s" == "$target" ]]; then exit 0; fi\n'
            '      done\n'
            '    else\n'
            '      for s in $MOCK_TMUX_EXISTING_SESSIONS; do\n'
            '        if [[ "$s" == "$target" ]]; then exit 0; fi\n'
            '      done\n'
            '    fi\n'
            '  fi\n'
            '  exit 1\n'
            'fi\n'
            'if [[ -n "${MOCK_TMUX_FAIL:-}" ]]; then\n'
            '  printf "MOCK_TMUX_ERROR: forced failure\\n" >> "$LOG"\n'
            '  exit "${MOCK_TMUX_EXIT_CODE:-1}"\n'
            'fi\n'
            '# Validate the binary tmux would exec is real (catches shell builtins like `command`).\n'
            'args=("$@")\n'
            'bin=""\n'
            'for i in "${!args[@]}"; do\n'
            '  if [[ "${args[i]}" == "--" ]]; then bin="${args[i+1]:-}"; break; fi\n'
            'done\n'
            'if [[ -z "$bin" ]]; then\n'
            '  for i in "${!args[@]}"; do\n'
            '    if [[ "${args[i]}" == "-c" ]]; then bin="${args[i+2]:-}"; break; fi\n'
            '  done\n'
            'fi\n'
            'if [[ "$bin" == "command" ]]; then\n'
            '  printf "MOCK_TMUX_ERROR: shell builtin \\`command\\` cannot be execed via tmux\\n" >> "$LOG"\n'
            '  exit 127\n'
            'fi\n'
            'if [[ -n "$bin" ]]; then\n'
            '  if [[ "$bin" == */* ]]; then\n'
            '    if [[ ! -x "$bin" ]]; then printf "MOCK_TMUX_ERROR: binary \\`%s\\` not executable\\n" "$bin" >> "$LOG"; exit 127; fi\n'
            '  else\n'
            '    if ! type -P "$bin" >/dev/null 2>&1; then printf "MOCK_TMUX_ERROR: binary \\`%s\\` not found on PATH\\n" "$bin" >> "$LOG"; exit 127; fi\n'
            '  fi\n'
            'fi\n'
            'exit 0\n'
        )
        (self.mock_bin / "tmux").chmod(0o755)

        for name in ("claude", "codex", "cursor-agent", "agy", "cmd", "grok"):
            (self.fake_bin / name).write_text(
                f'#!/bin/bash\necho "FAKE:{name} $*"\n'
            )
            (self.fake_bin / name).chmod(0o755)

        env_no_tmux = {
            k: v
            for k, v in os.environ.items()
            if k not in ("TMUX", "CI", "GROK_HEADLESS", "NONINTERACTIVE",
                         "AGENT_CLI_CREDENTIAL_STORE", "ROTATE_CURSOR_DIR",
                         "ROTATE_CURSOR_AUTH_STORE_DIR", "XDG_CONFIG_HOME")
        }
        self.base_env = {
            **env_no_tmux,
            "HOME": str(self.tmp_path),
            "CODEX_HOME": str(self.tmp_path / ".codex"),
            "PATH": f"{self.mock_bin}:{self.fake_bin}:{os.environ.get('PATH','')}",
            "MOCK_TMUX_LOG": str(self.log),
        }

    def _script_run(self, inner: str, env=None, input=None):
        """Run inner bash via script -q for a pty so [[ -t 0 ]] is true."""
        if shutil.which("script") is None:
            self.skipTest("script(1) not available")
        # Keep launcher checks offline; explicit profile changes still use the
        # real rotator against this test's temporary credential store.
        inner = inner.replace(
            "source bash_profile.sh;",
            'source bash_profile.sh; rotate-codex() { if (( $# )); then python3 scripts/rotate_auth.py codex "$@"; fi; };',
            1,
        )
        use_env = env or self.base_env
        use_env = {**use_env, "TERM": "xterm"}
        cmd = ["script", "-q", "-e", "-c", f"bash -c {inner!r}", "/dev/null"]
        if inner.startswith("'") and inner.endswith("'"):
            cmd = ["script", "-q", "-e", "-c", f"bash -c {inner}", "/dev/null"]
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            input=input,
            capture_output=True,
            text=True,
            env=use_env,
            timeout=5,
        )
        return proc

    def _log(self):
        if self.log.exists():
            return self.log.read_text()
        return ""

    def _save_account_fixtures(self):
        for agent, directory in (
            ("codex", ".codex"), ("cursor", ".config/cursor"),
            ("grok", ".grok"),
        ):
            store = self.tmp_path / ".local/share/clusterfork-auth" / agent
            store.mkdir(parents=True)
            for name in ("kian", "ida"):
                if agent == "cursor":
                    payload = base64.urlsafe_b64encode(json.dumps({"sub": name}).encode()).decode()
                    credentials = {"accessToken": f"test.{payload}.test", "refreshToken": "fixture"}
                else:
                    credentials = {"key": f"test-key-{name}"}
                (store / f"auth.json.{name}").write_text(json.dumps(credentials))
            (store / "current").symlink_to("auth.json.kian")
            active = self.tmp_path / directory / "auth.json"
            active.parent.mkdir(parents=True, exist_ok=True)
            if agent == "cursor":
                active.write_bytes((store / "current").read_bytes())
            else:
                active.symlink_to(store / "current")
        claude = self.tmp_path / ".claude"
        claude.mkdir()
        for suffix, token in (("", "active"), (".ida", "other"), (".kian", "active")):
            (claude / f".credentials.json{suffix}").write_text(
                json.dumps({"claudeAiOauth": {"accessToken": token}})
            )
        state = self.tmp_path / ".gemini/antigravity-cli/rotate-auth"
        state.mkdir(parents=True)
        (state / "current").write_text("kian\n")
        commandcode = self.tmp_path / ".commandcode"
        commandcode.mkdir()
        (commandcode / "auth.json").write_text('{"userName": "kian"}')

    def test_all_launchers_capture_account_in_window_name(self):
        self._save_account_fixtures()
        cases = (
            ("cc", "codex"), ("cl", "claude"), ("ca", "cursor"),
            ("ag", "antigravity"), ("gk", "grok"), ("cmd", "cmd"),
        )
        for launcher, label in cases:
            with self.subTest(launcher=launcher):
                self.log.unlink(missing_ok=True)
                proc = self._script_run(
                    f"'source bash_profile.sh; PWD=/tmp/proj {launcher} --help'"
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                log = self._log()
                self.assertIn(f"-n {label} - kian -c /tmp/proj", log)
                self.assertIn("automatic-rename off", log)
                self.assertIn("allow-rename off", log)
                self.assertNotIn("#(", log)
                self.assertNotIn("MOCK_TMUX_ERROR", log)

    def test_account_rotation_is_captured_only_by_the_next_launch(self):
        self._save_account_fixtures()
        proc = self._script_run(
            "'source bash_profile.sh; PWD=/tmp/proj cc --help; "
            "rotate-codex ida; PWD=/tmp/proj cc --help'"
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        launches = [line for line in self._log().splitlines() if "new-session" in line]
        self.assertEqual(len(launches), 2)
        self.assertIn("-n codex - kian", launches[0])
        self.assertIn("-n codex - ida", launches[1])

    def test_managed_cursor_uses_file_store_in_shell_and_tmux(self):
        self._save_account_fixtures()
        proc = self._script_run(
            "'source bash_profile.sh; printenv AGENT_CLI_CREDENTIAL_STORE; ca --help'"
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("file", proc.stdout.splitlines())
        self.assertIn("-e AGENT_CLI_CREDENTIAL_STORE=file -- cursor-agent --yolo --help", self._log())

    def test_unmanaged_cursor_keeps_default_store(self):
        proc = self._script_run(
            "'source bash_profile.sh; test -z \"$AGENT_CLI_CREDENTIAL_STORE\" && ca --help'"
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("AGENT_CLI_CREDENTIAL_STORE", self._log())

    def test_detached_login_does_not_use_previous_store_label(self):
        self._save_account_fixtures()
        active = self.tmp_path / ".codex/auth.json"
        active.unlink()
        active.write_text('{"tokens": {}}')
        proc = self._script_run("'source bash_profile.sh; cc --help'")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("-n codex - unknown", self._log())

    def test_single_account_logins_use_stored_identity(self):
        self._save_account_fixtures()
        (self.tmp_path / ".claude/.credentials.json").write_text("{}")
        (self.tmp_path / ".claude.json").write_text(
            '{"oauthAccount": {"emailAddress": "claude@example.com"}}'
        )
        active = self.tmp_path / ".grok/auth.json"
        active.unlink()
        active.write_text(json.dumps({
            "issuer::client": {"email": "grok@example.com", "key": "secret-not-a-label"}
        }))
        for launcher, label in (("cl", "claude - claude@example.com"),
                                ("gk", "grok - grok@example.com")):
            with self.subTest(launcher=launcher):
                self.log.unlink(missing_ok=True)
                proc = self._script_run(f"'source bash_profile.sh; {launcher} --help'")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn(f"-n {label}", self._log())
                self.assertNotIn("secret-not-a-label", self._log())

    def test_missing_or_malformed_credentials_do_not_prevent_launch(self):
        self._save_account_fixtures()
        (self.tmp_path / ".claude/.credentials.json").write_text("not json")
        (self.tmp_path / ".commandcode/auth.json").unlink()
        for launcher, label in (("cl", "claude"), ("cmd", "cmd")):
            with self.subTest(launcher=launcher):
                self.log.unlink(missing_ok=True)
                proc = self._script_run(f"'source bash_profile.sh; {launcher} --help'")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn(f"-n {label} - unknown", self._log())

    def test_session_name_sanitization(self):
        cases = {
            "my.project": "my-project",
            "foo:bar": "foo-bar",
            "a.b:c": "a-b-c",
            "-weird": "_-weird",
        }
        for raw, want in cases.items():
            with self.subTest(raw=raw):
                script = (
                    f'base="{raw}"; '
                    '[[ "$base" == "/" || -z "$base" ]] && base="root"; '
                    'name="${base//./-}"; name="${name//:/-}"; '
                    '[[ "$name" == -* ]] && name="_$name"; '
                    '[[ -z "$name" ]] && name="default"; '
                    'echo "$name"'
                )
                proc = run_bash(script)
                self.assertEqual(proc.stdout.strip(), want)

    def test_git_repo_session_name_includes_branch(self):
        repo_dir = self.tmp_path / "my-repo"
        repo_dir.mkdir()
        subprocess.run(["git", "init", "-b", "feature-x", str(repo_dir)], check=True, capture_output=True, timeout=15)
        self.log.unlink(missing_ok=True)
        self._script_run(f"'source bash_profile.sh; PWD={repo_dir} ca --help'")
        log = self._log()
        self.assertIn("-s my-repo - feature-x", log)
        self.assertIn(f"-c {repo_dir}", log)

    def test_git_repo_session_name_sanitizes_branch_dots(self):
        repo_dir = self.tmp_path / "dotted-repo"
        repo_dir.mkdir()
        subprocess.run(["git", "init", "-b", "release.1.0", str(repo_dir)], check=True, capture_output=True, timeout=15)
        self.log.unlink(missing_ok=True)
        self._script_run(f"'source bash_profile.sh; PWD={repo_dir} ca --help'")
        log = self._log()
        self.assertIn("-s dotted-repo - release-1-0", log)

    def test_git_repo_collision_increments_suffix(self):
        repo_dir = self.tmp_path / "colliding-repo"
        repo_dir.mkdir()
        subprocess.run(["git", "init", "-b", "main", str(repo_dir)], check=True, capture_output=True, timeout=15)
        self.log.unlink(missing_ok=True)
        env = {**self.base_env, "MOCK_TMUX_EXISTING_SESSIONS": "colliding-repo - main|other"}
        self._script_run(f"'source bash_profile.sh; PWD={repo_dir} ca --help'", env=env)
        log = self._log()
        self.assertIn("-s colliding-repo - main-1", log)

    def test_cc_forwarding(self):
        self.log.unlink(missing_ok=True)
        self._script_run("'source bash_profile.sh; PWD=/tmp/proj cc'")
        log = self._log()
        self.assertIn("codex resume --yolo", log)
        self.assertNotIn("model=", log)
        self.assertNotIn("model_reasoning_effort=", log)
        self.assertNotIn("MOCK_TMUX_ERROR", log)

    def test_cc_forwards_user_args(self):
        self.log.unlink(missing_ok=True)
        self._script_run(
            "'source bash_profile.sh; PWD=/tmp/proj "
            "cc --model gpt-5.6-terra --config model_reasoning_effort=max'"
        )
        log = self._log()
        self.assertIn(
            "codex resume --yolo --model gpt-5.6-terra --config model_reasoning_effort=max",
            log,
        )
        self.assertNotIn("MOCK_TMUX_ERROR", log)

    def test_cc_shared_statusline_reaches_tmux_as_a_real_binary(self):
        codex_home = self.tmp_path / ".codex"
        codex_home.mkdir()
        (codex_home / "clusterfork-statusline.toml").write_text(
            '[tui]\nstatus_line = ["weekly-limit"]\n'
        )
        self._script_run("'source bash_profile.sh; PWD=/tmp/proj cc --last'")
        log = self._log()
        self.assertIn(
            'codex --config tui.status_line=["weekly-limit"] resume --yolo --last', log,
        )
        self.assertNotIn("MOCK_TMUX_ERROR", log)

    def test_cl_env_forwarding(self):
        self.log.unlink(missing_ok=True)
        self._script_run("'source bash_profile.sh; PWD=/tmp/proj cl hello'")
        log = self._log()
        self.assertIn("-e ANTHROPIC_CUSTOM_MODEL_OPTION=claude-opus-4-8", log)
        self.assertIn("-- claude --dangerously-skip-permissions --effort max --continue hello", log)
        self.assertNotIn("MOCK_TMUX_ERROR", log)

    def test_cl_bare_resumes_via_mock(self):
        self.log.unlink(missing_ok=True)
        self._script_run("'source bash_profile.sh; PWD=/tmp/proj cl'")
        log = self._log()
        self.assertIn("TMUX_CALL:", log)
        self.assertIn("-- claude --dangerously-skip-permissions --effort max --continue", log)
        self.assertNotIn("MOCK_TMUX_ERROR", log)

    def test_cl_flags_forward_unchanged(self):
        self.log.unlink(missing_ok=True)
        self._script_run("'source bash_profile.sh; PWD=/tmp/proj cl --model claude-opus-4-8'")
        log = self._log()
        self.assertIn("-- claude --dangerously-skip-permissions --effort max --model claude-opus-4-8", log)
        self.assertNotIn("--continue", log)
        self.assertNotIn("MOCK_TMUX_ERROR", log)

    def test_gk_forwards_via_mock(self):
        self.log.unlink(missing_ok=True)
        self._script_run("'source bash_profile.sh; PWD=/tmp/my.project gk --help'")
        log = self._log()
        self.assertIn("TMUX_CALL:", log)
        self.assertIn("-s my-project", log)
        self.assertIn("grok --help", log)
        self.assertNotIn("MOCK_TMUX_ERROR", log)

    def test_gk_does_not_prompt(self):
        self.log.unlink(missing_ok=True)
        proc = self._script_run("'source bash_profile.sh; PWD=/tmp/my.project gk'")
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("did you mean to launch grok?", proc.stdout)
        log = self._log()
        self.assertIn("TMUX_CALL:", log)
        self.assertIn("-s my-project", log)
        self.assertIn("grok", log)

    def test_grok_interactive_confirm_yes(self):
        proc = self._script_run(
            "'source bash_profile.sh; grok hello'",
            input="y\n",
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("did you mean to launch grok? y/n", proc.stdout)
        self.assertIn("FAKE:grok hello", proc.stdout)

    def test_grok_interactive_confirm_no(self):
        proc = self._script_run(
            "'source bash_profile.sh; grok hello'",
            input="n\n",
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("did you mean to launch grok? y/n", proc.stdout)
        self.assertNotIn("FAKE:grok", proc.stdout)

    def test_grok_headless_flags_bypass(self):
        for flag in ("-p hi", "--output-format json", "--prompt-file prompt.txt", "agent prompt"):
            with self.subTest(flag=flag):
                proc = self._script_run(f"'source bash_profile.sh; grok {flag}'")
                self.assertEqual(proc.returncode, 0)
                self.assertNotIn("did you mean to launch grok?", proc.stdout)
                self.assertIn(f"FAKE:grok {flag}", proc.stdout)

    def test_grok_headless_env_bypass(self):
        for var in ("GROK_HEADLESS=1", "CI=true", "NONINTERACTIVE=1"):
            with self.subTest(var=var):
                proc = self._script_run(f"'source bash_profile.sh; export {var}; grok hello'")
                self.assertEqual(proc.returncode, 0)
                self.assertNotIn("did you mean to launch grok?", proc.stdout)
                self.assertIn("FAKE:grok hello", proc.stdout)

    def test_grok_utility_commands_bypass(self):
        for flag in ("--version", "--help", "models", "doctor"):
            with self.subTest(flag=flag):
                proc = self._script_run(f"'source bash_profile.sh; grok {flag}'")
                self.assertEqual(proc.returncode, 0)
                self.assertNotIn("did you mean to launch grok?", proc.stdout)
                self.assertIn(f"FAKE:grok {flag}", proc.stdout)

    def test_grok_piped_stdin_bypass(self):
        proc = run_bash(
            "source bash_profile.sh; echo input | grok hello",
            env=self.base_env,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("did you mean to launch grok?", proc.stdout)
        self.assertIn("FAKE:grok hello", proc.stdout)

    def test_cmd_default_resume_via_mock(self):
        self.log.unlink(missing_ok=True)
        self._script_run("'source bash_profile.sh; PWD=/tmp/proj cmd'")
        log = self._log()
        self.assertIn("TMUX_CALL:", log)
        self.assertNotIn("MOCK_TMUX_ERROR", log)
        self.assertNotIn("command cmd", log)
        self.assertIn("--trust --resume --yolo", log)
        self.assertIn("cmd", log)

    def test_cmd_yolo_passthrough_via_mock(self):
        self.log.unlink(missing_ok=True)
        self._script_run("'source bash_profile.sh; PWD=/tmp/proj cmd --yolo hello'")
        log = self._log()
        self.assertIn("TMUX_CALL:", log)
        self.assertNotIn("MOCK_TMUX_ERROR", log)
        self.assertNotIn("--resume", log)
        self.assertIn("--trust --yolo hello", log)

    def test_cmd_dangerously_skip_passthrough(self):
        self.log.unlink(missing_ok=True)
        self._script_run(
            "'source bash_profile.sh; PWD=/tmp/proj cmd --dangerously-skip-permissions hello'"
        )
        log = self._log()
        self.assertNotIn("MOCK_TMUX_ERROR", log)
        self.assertNotIn("--resume", log)
        self.assertIn("--trust --dangerously-skip-permissions hello", log)

    def test_ag_trusts_the_current_directory_for_one_session(self):
        self.log.unlink(missing_ok=True)
        self._script_run("'source bash_profile.sh; ag --help'")
        log = self._log()
        self.assertIn("agy --dangerously-skip-permissions --settings", log)
        self.assertIn(f'{{"trustedWorkspaces": ["{REPO_ROOT}"]}}', log)
        self.assertNotIn("--continue", log)

    def test_ag_bare_resumes_only_exact_directory_session(self):
        target = self.tmp_path / "proj"
        other = self.tmp_path / "other"
        target.mkdir()
        other.mkdir()
        ag_root = self.tmp_path / ".gemini/antigravity-cli"
        (ag_root / "cache").mkdir(parents=True, exist_ok=True)
        (ag_root / "brain" / "conv-other").mkdir(parents=True, exist_ok=True)
        (ag_root / "cache/last_conversations.json").write_text(
            json.dumps({str(other): "conv-other"})
        )
        # Directory without a saved conversation starts fresh (never falls back to another dir's chat).
        self.log.unlink(missing_ok=True)
        self._script_run(f"'source bash_profile.sh; cd {target} && ag'")
        log = self._log()
        self.assertIn(
            f'agy --dangerously-skip-permissions --settings {{"trustedWorkspaces": ["{target}"]}}',
            log,
        )
        self.assertNotIn("--continue", log)
        self.assertNotIn("--resume", log)

        # Directory with an existing saved conversation resumes that exact ID.
        (ag_root / "brain" / "conv-proj").mkdir(parents=True, exist_ok=True)
        (ag_root / "cache/last_conversations.json").write_text(
            json.dumps({str(other): "conv-other", str(target): "conv-proj"})
        )
        self.log.unlink(missing_ok=True)
        self._script_run(f"'source bash_profile.sh; cd {target} && ag'")
        log = self._log()
        self.assertIn(
            f'agy --dangerously-skip-permissions --settings {{"trustedWorkspaces": ["{target}"]}} --resume conv-proj',
            log,
        )

        # Explicit arguments never resume.
        self.log.unlink(missing_ok=True)
        self._script_run(f"'source bash_profile.sh; cd {target} && ag models'")
        log = self._log()
        self.assertIn("agy --dangerously-skip-permissions --settings", log)
        self.assertIn("models", log)
        self.assertNotIn("--continue", log)
        self.assertNotIn("--resume", log)

    def test_ag_bare_rejects_cross_workspace_poisoned_cache_via_summaries_db(self):
        import sqlite3
        import urllib.parse

        target = self.tmp_path / "proj (2026)"
        other = self.tmp_path / "other"
        empty_dir = self.tmp_path / "fresh"
        for directory in (target, other, empty_dir):
            directory.mkdir()
        ag_root = self.tmp_path / ".gemini/antigravity-cli"
        (ag_root / "cache").mkdir(parents=True, exist_ok=True)
        for cid in ("conv-other", "conv-target", "conv-subagent", "conv-headless"):
            (ag_root / "brain" / cid).mkdir(parents=True, exist_ok=True)

        # Mimic agy percent-encoding parentheses in file:// workspace_uris.
        target_uri = "file://" + urllib.parse.quote(str(target), safe="/")
        other_uri = "file://" + urllib.parse.quote(str(other), safe="/")
        con = sqlite3.connect(str(ag_root / "conversation_summaries.db"))
        con.execute(
            "CREATE TABLE conversation_summaries ("
            "conversation_id TEXT PRIMARY KEY, title TEXT, workspace_uris TEXT, "
            "last_modified_time TEXT, step_count INTEGER, parent_conversation_id TEXT, nesting_depth INTEGER)"
        )
        con.executemany(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("conv-other", "Other Repo", json.dumps([other_uri]), "2026-12-19 22:00:00+00:00", 50, "", 0),
                ("conv-target", "Target Repo", json.dumps([target_uri]), "2026-12-19 21:00:00+00:00", 40, "", 0),
                ("conv-subagent", "", json.dumps([target_uri]), "2026-12-19 22:30:00+00:00", 12, "conv-target", 1),
                ("conv-headless", "", json.dumps([target_uri]), "2026-12-19 22:45:00+00:00", 2, "", 0),
            ],
        )
        con.commit()
        con.close()

        # Poison last_conversations.json for both target and empty_dir with conv-other.
        (ag_root / "cache/last_conversations.json").write_text(
            json.dumps({str(target): "conv-other", str(empty_dir): "conv-other"})
        )

        # Target rejects poisoned conv-other, skips subagent and 2-step headless run, and resumes conv-target.
        self.log.unlink(missing_ok=True)
        self._script_run(f"'source bash_profile.sh; cd \"{target}\" && ag'")
        log = self._log()
        self.assertIn("--resume conv-target", log)
        self.assertNotIn("conv-other", log)

        # Directory with no matching conversation in summaries DB rejects poisoned conv-other and starts fresh.
        self.log.unlink(missing_ok=True)
        self._script_run(f"'source bash_profile.sh; cd {empty_dir} && ag'")
        log = self._log()
        self.assertNotIn("--resume", log)
        self.assertNotIn("--continue", log)

    def test_tmux_failure_propagates(self):
        self.log.unlink(missing_ok=True)
        env = {**self.base_env, "MOCK_TMUX_FAIL": "1", "MOCK_TMUX_EXIT_CODE": "42"}
        proc = self._script_run("'source bash_profile.sh; PWD=/tmp/proj cmd --help; echo EXIT:$?'", env=env)
        log = self._log()
        self.assertIn("MOCK_TMUX_ERROR: forced failure", log)
        self.assertIn("EXIT:42", proc.stdout + proc.stderr)

    def test_all_launchers_binary_resolvable(self):
        cases = [
            ("cc --help", "codex"),
            ("ca --help", "cursor-agent"),
            ("ag --help", "agy"),
            ("cl --help", "claude"),
            ("cmd --help", "cmd"),
            ("gk --help", "grok"),
        ]
        for invocation, _ in cases:
            with self.subTest(invocation=invocation):
                self.log.unlink(missing_ok=True)
                self._script_run(f"'source bash_profile.sh; PWD=/tmp/proj {invocation}'", env=self.base_env)
                log = self._log()
                self.assertIn("TMUX_CALL:", log, invocation)
                self.assertNotIn("MOCK_TMUX_ERROR", log, f"{invocation}: {log}")

    def test_bypass_cf_no_tmux(self):
        self.log.unlink(missing_ok=True)
        env = {**self.base_env, "CF_NO_TMUX": "1"}
        proc = run_bash("source bash_profile.sh; ca --help", env=env)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("FAKE:cursor-agent", proc.stdout)
        self.assertEqual(self._log(), "")

    def test_bypass_tmux_env(self):
        self.log.unlink(missing_ok=True)
        env = {**self.base_env, "TMUX": "1"}
        proc = run_bash("source bash_profile.sh; ca --help", env=env)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("FAKE:cursor-agent", proc.stdout)
        self.assertEqual(self._log(), "")

    def test_bypass_non_tty(self):
        self.log.unlink(missing_ok=True)
        proc = run_bash("source bash_profile.sh; echo piped | ca --help", env=self.base_env)
        self.assertEqual(self._log(), "")

    def test_bypass_cl_without_pty(self):
        self.log.unlink(missing_ok=True)
        proc = run_bash(
            "source bash_profile.sh; cl --help 2>&1 | head -n 1", env=self.base_env
        )
        self.assertEqual(self._log(), "")

    def test_cmd_bypass_runs_without_crash(self):
        proc = run_bash("source bash_profile.sh; CF_NO_TMUX=1 cmd --help 2>&1 | head -n 1", env=self.base_env)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("FAKE:cmd", proc.stdout)

    def test_always_new_session_not_attach(self):
        for p in sorted((REPO_ROOT / "shell").glob("*.sh")):
            if p.name == "chrome.sh":
                continue
            text = p.read_text()
            if "new-session" in text:
                self.assertNotIn("new-session -A", text, f"{p.name} must not use -A (attach) — always create a new session")

    def test_second_launch_gets_suffixed_name(self):
        self.log.unlink(missing_ok=True)
        env = {**self.base_env, "MOCK_TMUX_EXISTING_SESSIONS": "my-project"}
        self._script_run("'source bash_profile.sh; PWD=/tmp/my.project ca --help'", env=env)
        log = self._log()
        self.assertIn("-s my-project-1", log)
        self.assertNotIn("-A", log)

    def test_third_launch_suffix_increments(self):
        self.log.unlink(missing_ok=True)
        env = {**self.base_env, "MOCK_TMUX_EXISTING_SESSIONS": "my-project my-project-1"}
        self._script_run("'source bash_profile.sh; PWD=/tmp/my.project ca --help'", env=env)
        log = self._log()
        self.assertIn("-s my-project-2", log)
        self.assertNotIn("-A", log)

    def test_cc_home_session_collisions_increment_suffix(self):
        for existing, want in (("other", "~"), ("~", "~-1"), ("~|~-1", "~-2")):
            with self.subTest(existing=existing):
                self.log.unlink(missing_ok=True)
                env = {**self.base_env, "MOCK_TMUX_EXISTING_SESSIONS": existing}
                proc = self._script_run(
                    '\'source bash_profile.sh; PWD="$HOME" cc --help\'', env=env,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn(f"new-session -s {want} -n codex - unknown", self._log())

    def test_cl_second_launch_suffixed(self):
        self.log.unlink(missing_ok=True)
        env = {**self.base_env, "MOCK_TMUX_EXISTING_SESSIONS": "proj"}
        self._script_run("'source bash_profile.sh; PWD=/tmp/proj cl hello'", env=env)
        log = self._log()
        self.assertIn("-s proj-1", log)
        self.assertNotIn("-A", log)

    def test_tmux_explicit_label_and_standalone_label_helper(self):
        self.log.unlink(missing_ok=True)
        self._script_run("'source bash_profile.sh; _cf_tmux --label \"custom - tab\" echo hi'", env=self.base_env)
        self.assertIn("-n custom - tab", self._log())

        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        tmp_home = Path(td.name)
        codex_home = tmp_home / "label_codex_home"
        store_dir = tmp_home / "label_store" / "codex"
        store_dir.mkdir(parents=True)
        codex_home.mkdir()
        (store_dir / "auth.json.ida").write_text("{}")
        (store_dir / "current").symlink_to("auth.json.ida")
        (codex_home / "auth.json").symlink_to(store_dir / "current")
        proc = subprocess.run(
            ["python3", "-S", str(REPO_ROOT / "bin/clusterfork-tmux-label"), "codex"],
            capture_output=True, text=True,
            env={**self.base_env, "CODEX_HOME": str(codex_home)},
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "codex - ida")


if __name__ == "__main__":
    unittest.main()
