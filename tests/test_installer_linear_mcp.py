"""Shared Linear authentication through real installs in isolated fake homes."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import tomllib
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
LINEAR_URL = "https://mcp.linear.app/mcp"


class InstallerLinearMCPTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.repo = self.root / "repo"
        shutil.copytree(REPO_ROOT, self.repo, ignore=shutil.ignore_patterns(
            ".git", ".pytest_cache", ".codeview", ".env", "__pycache__", ".notify-relay.sock"))
        self.env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("LINEAR_", "ROTATE_", "OCC_"))
            and key not in {
                "XDG_CONFIG_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "CURSOR_CONFIG_DIR",
                "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG", "QWEN_HOME", "GROK_HOME",
            }
        }
        self.env.update(HOME=str(self.home), CODEX_HOME=str(self.home / ".codex"))
        self.paths = {
            "codex": ".codex/config.toml",
            "antigravity": ".gemini/config/mcp_config.json",
            "command-code": ".commandcode/mcp.json",
            "opencode": ".config/opencode/opencode.json",
            "qwen": ".qwen/settings.json",
            "grok": ".grok/config.toml",
            "claude": ".claude.json",
        }
        self.known_secrets = ["fixture-context7", "fixture-pixellab"]

    def write_dotenv(self, key=None, *, include_context7=True):
        lines = ["PIXELLAB_API_KEY=fixture-pixellab"]
        if include_context7:
            lines.append("CONTEXT7_API_KEY=fixture-context7")
        if key is not None:
            self.known_secrets.append(key)
            lines.append(f"LINEAR_API_KEY='{key}'")
        # Controller app credentials must not select interactive MCP key auth.
        lines.extend(("LINEAR_OAUTH_CLIENT_ID=fixture-app-id",
                      "LINEAR_OAUTH_CLIENT_SECRET=fixture-app-secret"))
        (self.repo / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def install(self, *, success=True):
        proc = subprocess.run(
            [str(self.repo / "install-clusterfork.sh")], cwd=self.repo,
            env=self.env, capture_output=True, text=True, timeout=20,
        )
        for secret in self.known_secrets + ["fixture-app-secret"]:
            if secret.strip():
                self.assertNotIn(secret, proc.stdout + proc.stderr)
        if success:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        else:
            self.assertNotEqual(proc.returncode, 0)
        return proc

    def configs(self):
        data = {}
        for name, relative in self.paths.items():
            path = self.home / relative
            text = path.read_text(encoding="utf-8")
            data[name] = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)
        return data

    def assert_auth(self, key):
        data = self.configs()
        for name, config in data.items():
            with self.subTest(client=name):
                root = "mcp_servers" if name in ("codex", "grok") else "mcpServers"
                if name == "opencode":
                    root = "mcp"
                server = config[root]["linear"]
                url_field = {"antigravity": "serverUrl", "qwen": "httpUrl"}.get(name, "url")
                self.assertEqual(server[url_field], LINEAR_URL)
                if name == "codex":
                    self.assertEqual(server.get("bearer_token_env_var"), "LINEAR_API_KEY" if key else None)
                    self.assertFalse(server.get("http_headers"))
                else:
                    expected = None
                    if key:
                        reference = "{env:LINEAR_API_KEY}" if name == "opencode" else "${LINEAR_API_KEY}"
                        expected = "Bearer " + (key if name in ("antigravity", "command-code") else reference)
                    self.assertEqual(server.get("headers", {}).get("Authorization"), expected)
                if name in ("opencode", "command-code", "grok", "codex"):
                    self.assertTrue(server["enabled"])
                elif name == "antigravity":
                    self.assertNotIn("disabled", server)
                elif name == "qwen":
                    self.assertNotIn("linear", config["mcp"]["excluded"])
                if name == "opencode":
                    self.assertTrue(config["mcp"]["ElevenLabs"]["enabled"])
        settings = json.loads((self.home / ".claude/settings.json").read_text())
        self.assertNotIn("linear@skills-dir", settings["enabledPlugins"])
        self.assertNotIn("context7@claude-plugins-official", settings["enabledPlugins"])
        self.assertEqual(data["claude"]["mcpServers"]["context7"]["headers"]["CONTEXT7_API_KEY"],
                         "${CONTEXT7_API_KEY}")
        cursor = json.loads((self.home / ".cursor/mcp.json").read_text())
        linear = cursor["mcpServers"]["linear"]
        self.assertEqual(linear["url"], LINEAR_URL)
        self.assertEqual(linear.get("headers", {}).get("Authorization"), "Bearer " + key if key else None)
        self.assertNotIn("chrome-devtools", cursor["mcpServers"])
        self.assertNotIn("pixellab", cursor["mcpServers"])
        self.assertEqual(cursor["mcpServers"]["context7"]["url"], "https://mcp.context7.com/mcp")
        self.assertEqual(cursor["mcpServers"]["context7"]["headers"]["CONTEXT7_API_KEY"], "fixture-context7")
        self.assertIn("ElevenLabs", cursor["mcpServers"])
        return data

    def exported_key(self):
        proc = subprocess.run(
            ["bash", "--noprofile", "--norc", "-c",
             'source "$1"; python3 -c \'import os; print(os.environ.get("LINEAR_API_KEY", ""))\'',
             "test", str(self.home / ".config/clusterfork/bash_profile.sh")],
            cwd=self.root, env=self.env, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.rstrip("\n")

    def test_codex_attention_hooks_install_trusted_and_notify(self):
        self.write_dotenv()
        config_path = self.home / self.paths["codex"]
        config_path.parent.mkdir(parents=True)
        disabled_key = f"{config_path}:permission_request:0:0"
        config_path.write_text(
            f'[hooks.state.{json.dumps(disabled_key)}]\n'
            'enabled = false\ntrusted_hash = "stale"\n'
            '[hooks.state."fixture-other-hook"]\ntrusted_hash = "keep-me"\n'
        )
        self.install()
        first = config_path.read_bytes()
        self.install()
        self.assertEqual(config_path.read_bytes(), first)
        hooks = tomllib.loads(first.decode())["hooks"]
        state = hooks["state"]
        self.assertNotIn("enabled", state[disabled_key])
        self.assertNotEqual(state[disabled_key]["trusted_hash"], "stale")
        self.assertNotIn("fixture-other-hook", state)

        mock_bin = self.root / "bin"
        mock_bin.mkdir()
        audio_log = self.root / "audio.log"
        mpv = mock_bin / "mpv"
        mpv.write_text(
            '#!/usr/bin/env bash\n'
            'if [[ "${!#}" == - ]]; then cat; else printf "bell\\n"; fi >> "$FIXTURE_AUDIO_LOG"\n'
        )
        mpv.chmod(0o755)
        uv = mock_bin / "uv"
        uv.write_text(
            '#!/usr/bin/env bash\n'
            '[[ "$1" == run && "$2" == --script && "$3" == "$CLUSTERFORK_DIR/bin/clusterfork-notify-speech"'
            ' && -x "$3" ]] || exit 2\n'
            'printf "speech %s\\n" "$4"\n'
        )
        uv.chmod(0o755)
        cf_dir = self.home / ".config/clusterfork"
        (cf_dir / "notify-prefs").write_text("phone=0\n")
        hook_env = {
            **self.env,
            "PATH": f"{mock_bin}:{self.env['PATH']}",
            "FIXTURE_AUDIO_LOG": str(audio_log),
            "CLUSTERFORK_DIR": str(cf_dir),
            "CLUSTERFORK_ENV_FILE": str(cf_dir / ".env"),
            "CLUSTERFORK_NOTIFY_RELAY_SOCKET": "",
            "TMUX_PANE": "",
        }
        cases = (
            ("Stop", "stop", {}),
            ("PostModelRequest", "post_model_request", {
                "status": "failed", "error": "You've hit your usage limit."
            }),
            ("PermissionRequest", "permission_request", {"tool_name": "Bash"}),
            ("PreToolUse", "pre_tool_use", {"tool_name": "request_user_input"}),
        )
        for event, event_name, extra in cases:
            with self.subTest(event=event):
                self.assertRegex(
                    state[f"{config_path}:{event_name}:0:0"]["trusted_hash"],
                    r"^sha256:[0-9a-f]{64}$",
                )
                handler = hooks[event][0]["hooks"][0]
                proc = subprocess.run(
                    ["bash", "-c", handler["command"]], cwd=self.root, env=hook_env,
                    input=json.dumps({"hook_event_name": event, "cwd": str(self.root), **extra}),
                    capture_output=True, text=True, timeout=5,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual((proc.stdout, proc.stderr), ("", ""))
                expected_audio = f"speech {self.root.name}\n" if event == "Stop" else "bell\n"
                self.assertEqual(audio_log.read_text(), expected_audio)
                audio_log.unlink()

    def test_shared_key_uses_client_secret_resolution_without_shell_or_recursive_expansion(self):
        key = 'fixture-linear-$(touch EXECUTED)-`touch EXECUTED`-${MISSING}-"quoted"-\\slash'
        self.write_dotenv(key)
        sources = {path: path.read_bytes() for path in (self.repo / "agents").rglob("*") if path.is_file()}
        self.install()
        self.assert_auth(key)
        self.assertEqual(self.exported_key(), key)
        self.assertFalse((self.root / "EXECUTED").exists())
        self.assertFalse((self.repo / "EXECUTED").exists())
        for name in ("codex", "grok", "opencode", "qwen", "claude"):
            self.assertNotIn(key, (self.home / self.paths[name]).read_text())
        for relative in (".config/clusterfork/.env", ".gemini/config/mcp_config.json", ".commandcode/mcp.json", ".cursor/mcp.json"):
            self.assertEqual(stat.S_IMODE((self.home / relative).stat().st_mode), 0o600)
        self.assertEqual((self.home / ".config/clusterfork/.env").read_bytes(), (self.repo / ".env").read_bytes())
        for path, contents in sources.items():
            self.assertEqual(path.read_bytes(), contents)

    def test_missing_empty_and_whitespace_key_leave_oauth_usable_despite_ambient_key(self):
        self.env["LINEAR_API_KEY"] = "fixture-ambient-key-must-not-select-auth"
        self.known_secrets.append(self.env["LINEAR_API_KEY"])
        for key in (None, "", "   "):
            with self.subTest(key=key):
                self.write_dotenv(key)
                self.install()
                self.assert_auth(None)
                for relative in self.paths.values():
                    self.assertNotIn("fixture-ambient-key", (self.home / relative).read_text())

    def test_rotation_removal_and_reinstall_reset_config_and_preserve_oauth_caches(self):
        codex_path = self.home / self.paths["codex"]
        codex_path.parent.mkdir()
        codex_path.write_text('model = "fixture-model"\napproval_policy = "on-request"\n'
                              'notify = ["retired-bell"]\n\n'
                              '[projects."/fixture-project"]\ntrust_level = "trusted"\n\n'
                              '[hooks.state."fixture-other-hook"]\ntrusted_hash = "fixture-hash"\n')
        agy_path = self.home / ".gemini/antigravity-cli/settings.json"
        agy_path.parent.mkdir(parents=True)
        agy_path.write_text(json.dumps({"trustedWorkspaces": ["/fixture-workspace"], "model": "fixture-model"}))
        grok_path = self.home / self.paths["grok"]
        grok_path.parent.mkdir()
        grok_path.write_text('[ui]\ntheme = "fixture-theme"\n')
        caches = [self.home / ".codex/.credentials.json",
                  self.home / ".gemini/antigravity/mcp_oauth_tokens.json"]
        for cache in caches:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text('{"fixture": "existing-client-oauth"}\n')
        for key in ("fixture-linear-first", "fixture-linear-rotated", None):
            with self.subTest(key=key):
                self.write_dotenv(key)
                self.install()
                first = {relative: (self.home / relative).read_bytes() for relative in self.paths.values()}
                self.install()
                self.assertEqual(first, {relative: (self.home / relative).read_bytes() for relative in first})
                data = self.assert_auth(key)
                self.assertEqual(self.exported_key(), key or "")
                codex = data["codex"]
                self.assertNotIn("model", codex)
                self.assertNotIn("approval_policy", codex)
                self.assertNotIn("projects", codex)
                self.assertNotIn("fixture-other-hook", codex["hooks"]["state"])
                self.assertNotIn("notify", codex)
                self.assertEqual(data["grok"]["ui"]["theme"], "tokyonight")
                agy = json.loads(agy_path.read_text())
                self.assertNotIn("trustedWorkspaces", agy)
                self.assertNotIn("model", agy)
                for cache in caches:
                    self.assertEqual(cache.read_text(), '{"fixture": "existing-client-oauth"}\n')
                if key != "fixture-linear-first":
                    for relative in self.paths.values():
                        self.assertNotIn("fixture-linear-first", (self.home / relative).read_text())
                if key is None:
                    for relative in self.paths.values():
                        self.assertNotIn("fixture-linear-rotated", (self.home / relative).read_text())

    def test_completion_summary_lists_mcp_servers_like_skills(self):
        self.write_dotenv()
        output = self.install().stdout
        self.assertEqual(len(output.split("\n  Skills\n", 1)), 2)
        body = output.split("\n  MCP\n", 1)
        self.assertEqual(len(body), 2)
        enabled, _, disabled = body[1].split("\n  ✓", 1)[0].partition("\n\n")
        self.assertIn("[enabled]", enabled)
        self.assertNotIn("[disabled]", enabled)
        self.assertIn("linear", enabled)
        self.assertIn(LINEAR_URL, enabled)
        self.assertIn("bin/elevenlabs-mcp", enabled)
        self.assertIn("[disabled]", disabled)
        self.assertNotIn("[enabled]", disabled)
        self.assertIn("chrome-devtools", disabled)
        self.assertIn("pixellab", disabled)
        self.assertIn("https://api.pixellab.ai/mcp", disabled)

    def test_other_required_placeholders_still_fail_without_printing_secrets(self):
        self.write_dotenv("fixture-linear-do-not-log", include_context7=False)
        proc = self.install(success=False)
        self.assertIn("CONTEXT7_API_KEY", proc.stderr)


if __name__ == "__main__":
    unittest.main()
