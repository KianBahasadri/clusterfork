"""Exercise canonical desktop agent configuration on disposable homes."""

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
INPUTS = {
    "CODEX_HOME": "profiles/codex",
    "CLAUDE_CONFIG_DIR": "profiles/claude",
    "CURSOR_CONFIG_DIR": "profiles/cursor",
    "OPENCODE_CONFIG_DIR": "profiles/opencode",
    "OPENCODE_CONFIG": "profiles/explicit.jsonc",
    "GROK_HOME": "profiles/grok",
    "QWEN_HOME": "profiles/qwen",
    "OCC_CLAUDE_CONFIG_DIR": "profiles/occ",
    "XDG_CONFIG_HOME": "xdg",
}


class InstallerConvergenceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.repo = self.root / "repo"
        shutil.copytree(ROOT, self.repo, ignore=shutil.ignore_patterns(
            ".git", ".env", ".previews", "__pycache__", ".pytest_cache", ".codeview", ".notify-relay.sock"))
        (self.repo / ".env").write_text("CONTEXT7_API_KEY=fixture-context7\nPIXELLAB_API_KEY=fixture-pixellab\n")
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("ROTATE_", "OCC_")) and key not in INPUTS}
        self.env.update({key: str(self.home / path) for key, path in INPUTS.items()})
        self.env.update(HOME=str(self.home), OCC_MODEL="deepseek-v4-flash")

    def put(self, path, content="fixture drift\n", mode=0o644):
        destination = self.home / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content)
        destination.chmod(mode)

    def put_json(self, path, content):
        self.put(path, json.dumps(content))

    def install(self, *, expect_success=True):
        result = subprocess.run([str(self.repo / "install-clusterfork.sh"), "--skip-hex"],
                                cwd=self.repo, env=self.env, text=True, capture_output=True, timeout=25)
        for secret in ("fixture-private-credential", "fixture-context7", "fixture-pixellab"):
            self.assertNotIn(secret, result.stdout + result.stderr)
        if expect_success:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result

    def snapshot(self, *, timestamps=False):
        files = {}
        for path in sorted(self.home.rglob("*")):
            state = path.lstat()
            if path.is_symlink():
                value = os.readlink(path)
            elif path.is_file():
                value = path.read_bytes()
            else:
                continue
            files[str(path.relative_to(self.home))] = (stat.S_IMODE(state.st_mode), value,
                                                        state.st_mtime_ns if timestamps else None)
        return files

    def test_installer_reports_erased_absent_and_installed_paths_without_secrets(self):
        self.put(".codex/AGENTS.md", "fixture-private-credential")
        first = self.install().stdout
        for status, path in (("erased", "~/.codex/AGENTS.md"), ("absent", "~/.claude/CLAUDE.md"),
                             ("created", "~/.codex/config.toml"), ("created", "~/.codex/skills"),
                             ("created", "~/.codex/clusterfork-statusline.toml"),
                             ("created", "~/.config/clusterfork/.env")):
            self.assertIn(f"  {status:<10} {path}\n", first)
        self.put(".codex/config.toml", 'model = "fixture-private-credential"')
        second = self.install().stdout
        for status, path in (("absent", "~/.codex/AGENTS.md"), ("updated", "~/.codex/config.toml"),
                             ("unchanged", "~/.codex/skills"),
                             ("unchanged", "~/.codex/clusterfork-statusline.toml")):
            self.assertIn(f"  {status:<10} {path}\n", second)

    def test_reinstall_converges_all_agents_and_alternate_roots_and_is_idempotent(self):
        runtime_files = (
            ".codex/auth.json", ".codex/sessions/chat.jsonl", ".codex/archived_sessions/chat.jsonl",
            "profiles/codex/auth.json", ".claude/.credentials.json", ".claude/projects/foo/session.jsonl",
            "profiles/claude/.credentials.json", "profiles/occ/projects/foo/transcript.jsonl",
            ".cursor/chats/history.jsonl", ".cursor/projects/foo/agent-transcripts/chat.jsonl",
            "xdg/cursor/auth.json", ".local/share/opencode/auth.json", ".local/share/opencode/opencode.db",
            ".qwen/oauth_creds.json", "profiles/qwen/projects/threads.jsonl", ".grok/auth.json",
            ".grok/sessions/chat.jsonl", ".grok/mcp_credentials.json", "profiles/grok/auth.json",
            ".commandcode/auth.json", ".commandcode/projects/foo/session.jsonl",
            ".gemini/antigravity-cli/mcp_oauth_tokens.json", ".gemini/antigravity-cli/conversations/chat.pb",
            ".gemini/antigravity-cli/rotate-auth/current", "unrelated.txt", "project/AGENTS.md",
        )
        for path in runtime_files:
            self.put(path, "fixture-private-credential\n", mode=0o600)
        self.put(".bashrc", "# keep these shell settings\nexport SAMPLE=1\n")
        claude_runtime = {"oauthAccount": {"emailAddress": "fixture@example.test"},
                          "projects": {"/fixture/repo": {"lastSessionId": "transcript"}}}
        self.put_json(".claude.json", claude_runtime)
        self.put_json("profiles/occ/.claude.json", claude_runtime)
        self.put_json(".cursor/cli-config.json", {"authInfo": {"token": "fixture-private-credential"}})
        self.put_json(".commandcode/config.json", {"provider": "anthropic"})
        self.put_json(".gemini/antigravity-cli/settings.json", {"gcp": {"projectId": "test-auth"}})

        self.install()
        clean = self.snapshot()
        self.assertEqual(clean[".codex/config.toml"][0], 0o600)
        self.assertEqual(clean[".cursor/mcp.json"][0], 0o600)
        self.assertEqual(clean[".gemini/config/projects/default-cli-project.json"][0], 0o600)
        self.assertEqual(
            json.loads(clean[".gemini/config/projects/default-cli-project.json"][1]),
            {"id": "default-cli-project", "name": "CLI Project", "projectResources": {}},
        )
        self.assertEqual(clean["profiles/occ/skills"][1], "../../.claude/skills")
        self.assertIn("clusterfork-auth/codex/statusline.config.toml", clean["profiles/codex/clusterfork-statusline.toml"][1])

        stale = (
            "AGENTS.md", ".mcp.json", ".agents/skills/evil/SKILL.md", ".config/agents/commands/task.md",
            ".claude/CLAUDE.md", ".claude/settings.local.json", ".claude/plugins/custom/plugin.json",
            ".claude/skills/foreign/SKILL.md", ".claude/projects/foo/memory/MEMORY.md",
            "profiles/claude/agents/stale.md", "profiles/occ/CLAUDE.md", "profiles/occ/rules/extra.md",
            ".codex/AGENTS.md", ".codex/AGENTS.override.md", ".codex/memories_1.sqlite",
            ".codex/skills/.system/stale/SKILL.md", "profiles/codex/rules/default.rules",
            "profiles/codex/old.config.toml", ".codex/plugins/old/manifest.json", ".codex/hooks.json",
            ".cursor/rules/user.mdc", ".cursor/skills/extra/SKILL.md", "profiles/cursor/plugins/stale.json",
            ".cursor/trusted-workspaces.json", ".cursor/projects/foo/memories/old.md",
            ".config/opencode/opencode.jsonc", ".config/opencode/AGENTS.md", ".config/opencode/plugin/add.js",
            "xdg/opencode/config.json", "xdg/opencode/tui.json", "profiles/opencode/agents/user.md",
            "profiles/opencode/skills/stale/SKILL.md", ".qwen/QWEN.md", ".qwen/trustedFolders.json",
            ".qwen/skills/old/SKILL.md", ".qwen/extensions/plugin/qwen-extension.json",
            "profiles/qwen/memory/old.md", ".grok/CLAUDE.local.md", ".grok/hooks/stop.json",
            ".grok/hooks-paths", ".grok/trusted_folders.toml", ".grok/memory-v2/user.md",
            ".grok/plugins/old/plugin.json", "profiles/grok/skills/stale/SKILL.md",
            ".gemini/GEMINI.md", ".gemini/config/rules/extra.md", ".gemini/config/projects/trusted.json",
            ".gemini/skills/extra/SKILL.md", ".gemini/config/skills.json", ".gemini/config/plugins.json",
            ".gemini/config/plugins/old/plugin.json", ".gemini/antigravity-cli/knowledge/user.md",
            ".gemini/antigravity-cli/skills/custom/SKILL.md", ".commandcode/CLAUDE.md",
            ".commandcode/trusted-hooks.json", ".commandcode/plugins/custom/plugin.json",
            ".commandcode/skills/custom/SKILL.md", ".commandcode/projects/foo/taste/taste.md",
            ".config/clusterfork/shell/old-launcher.sh",
        )
        for path in stale:
            self.put(path)
        for path in (".codex/config.toml", "profiles/codex/config.toml", ".grok/config.toml", "profiles/grok/config.toml"):
            self.put(path, 'model = "drift"\n[projects."/untrusted"]\ntrust_level = "untrusted"\n')
        for path in (".claude/settings.json", "profiles/claude/settings.json", "profiles/occ/settings.json",
                     ".cursor/hooks.json", "profiles/cursor/mcp.json", ".gemini/config/hooks.json",
                     ".gemini/config/mcp_config.json", ".commandcode/settings.json", ".commandcode/mcp.json",
                     ".config/opencode/opencode.json", "profiles/explicit.jsonc", "profiles/qwen/settings.json"):
            self.put_json(path, {"model": "drift", "hooks": {"Stop": ["drift"]}, "mcpServers": {"drift": {}},
                                 "enabledPlugins": {"drift": True}})
        self.put_json(".claude.json", {**claude_runtime, "mcpServers": {"old": {}}, "autoUpdates": False,
                                       "projects": {"/fixture/repo": {"lastSessionId": "transcript",
                                                                      "hasTrustDialogAccepted": True,
                                                                      "mcpServers": {"old": {}}},
                                                    "/other": {"hasTrustDialogAccepted": False}}})
        self.put_json(".cursor/cli-config.json", {"authInfo": {"token": "fixture-private-credential"},
                                                  "model": "drift", "permissions": {"allow": ["anything"]}})
        self.put_json(".commandcode/config.json", {"provider": "anthropic", "model": "drift", "tasteLearning": True})
        self.put_json(".gemini/antigravity-cli/settings.json", {"gcp": {"projectId": "test-auth"},
                                                                "trustedWorkspaces": ["/old"], "model": "drift"})
        self.put_json(".gemini/config/projects/default-cli-project.json", {
            "id": "default-cli-project",
            "name": "CLI Project",
            "permissionGrants": {"allow": ["anything"]},
            "projectResources": {},
        })
        self.install()
        self.assertEqual(self.snapshot(), clean)
        for path in runtime_files:
            self.assertEqual(clean[path][1], b"fixture-private-credential\n")
        cli = json.loads(clean["profiles/occ/settings.json"][1])
        self.assertEqual(cli["model"], "deepseek-v4-flash")
        self.assertFalse(json.loads(clean["profiles/qwen/settings.json"][1])["security"]["folderTrust"]["enabled"])
        self.assertNotIn("projects", tomllib.loads(clean["profiles/codex/config.toml"][1].decode()))
        before = self.snapshot(timestamps=True)
        self.install()
        self.assertEqual(self.snapshot(timestamps=True), before)

    def test_removing_sources_removes_a_skill_server_and_hook_from_clients(self):
        self.install()
        roster = self.repo / "agents/mcp-servers.json"
        rows = json.loads(roster.read_text())
        rows["servers"] = [server for server in rows["servers"] if server["name"] != "pixellab"]
        roster.write_text(json.dumps(rows))
        shutil.rmtree(self.repo / "skills/generate_docs")
        codex = self.repo / "agents/codex.toml"
        codex.write_text(codex.read_text().split("[[hooks.PreToolUse]]", 1)[0])
        self.install()
        files = self.snapshot()
        self.assertFalse(any("/skills/generate_docs/" in path or "/skills/generate-docs/" in path for path in files))
        self.assertFalse(any("/skills/pixellab/" in path for path in files))
        for key, (mode, value, _) in files.items():
            if mode == 0o600 and isinstance(value, bytes) and key.endswith((".json", ".jsonc", ".toml")):
                self.assertNotIn(b"pixellab", value, key)
                self.assertNotIn(b"pre_tool_use", value, key)

    def test_symlink_and_unwritable_paths_fail_before_changing_managed_files(self):
        outside = self.root / "outside"
        outside.mkdir()
        sentinel = outside / "opencode.json"
        sentinel.write_text("foreign config")
        config = self.home / ".config/opencode"
        config.parent.mkdir()
        config.symlink_to(outside, target_is_directory=True)
        result = self.install(expect_success=False)
        self.assertIn("symlink", result.stderr)
        self.assertEqual(sentinel.read_text(), "foreign config")
        self.assertFalse((self.home / ".codex/config.toml").exists())
        config.unlink()

        self.put(".codex/config.toml", "existing", mode=0o400)
        result = self.install(expect_success=False)
        self.assertIn("unwritable", result.stderr)
        self.assertEqual((self.home / ".codex/config.toml").read_text(), "existing")
        self.assertFalse((self.home / ".claude/settings.json").exists())

        (self.home / ".codex/config.toml").chmod(0o600)
        instructions = self.home / ".codex/AGENTS.md"
        instructions.symlink_to(sentinel)
        self.install()
        self.assertFalse(instructions.is_symlink())
        self.assertEqual(sentinel.read_text(), "foreign config")

    def test_alternate_config_root_cannot_overlap_another_clients_managed_tree(self):
        self.env["OCC_CLAUDE_CONFIG_DIR"] = str(self.home / ".codex/skills/occ")
        result = self.install(expect_success=False)
        self.assertIn("configuration roots must be separate", result.stderr)
        self.assertFalse((self.home / ".codex/config.toml").exists())

    def test_installer_preserves_allowlisted_antigravity_plugins_and_drops_third_party(self):
        self.put(".gemini/config/plugins/gmail/plugin.json", '{"name": "gmail"}\n')
        self.put(".gemini/config/plugins/third-party/plugin.json", '{"name": "third-party"}\n')
        self.put_json(".gemini/config/config.json", {
            "plugins": {
                "gmail": {"installedFrom": {"marketplace": "antigravity-plugins-official"}},
                "third-party": {"installedFrom": {"marketplace": "untrusted"}},
            },
            "drift": True,
        })
        self.install()
        self.assertTrue((self.home / ".gemini/config/plugins/gmail/plugin.json").is_file())
        self.assertFalse((self.home / ".gemini/config/plugins/third-party").exists())
        cfg_path = self.home / ".gemini/config/config.json"
        self.assertEqual(stat.S_IMODE(cfg_path.stat().st_mode), 0o600)
        self.assertEqual(
            json.loads(cfg_path.read_text()),
            {"plugins": {"gmail": {"installedFrom": {"marketplace": "antigravity-plugins-official"}}}},
        )
        before = self.snapshot(timestamps=True)
        self.install()
        self.assertEqual(self.snapshot(timestamps=True), before)
