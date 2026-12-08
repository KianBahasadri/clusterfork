"""Shared MCP roster rendering."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import mcp_config


CONTEXT7_URL = "https://mcp.context7.com/mcp"
ROSTER_PATH = REPO_ROOT / "agents" / "mcp-servers.json"
DISABLED_GOOGLE_SERVERS = (
    "google-notebook",
    "google-chat",
    "google-workspace",
    "google-dev-docs",
    "google-maps",
    "google-stitch",
)
REPLACED_GOOGLE_SERVERS = (
    "google-gmail",
    "google-drive",
    "google-docs",
    "google-sheets",
    "google-slides",
)


class MCPRosterTests(unittest.TestCase):
    def setUp(self):
        self.roster = mcp_config.load_roster(ROSTER_PATH)
        self.values = {
            "CONTEXT7_API_KEY": "fixture-context7",
            "PIXELLAB_API_KEY": "fixture-pixellab",
        }

    def enabled(self, name):
        return next(server["enabled"] for server in self.roster if server["name"] == name)

    def test_one_flag_reaches_every_agent(self):
        self.assertTrue(self.enabled("context7"))
        self.assertTrue(self.enabled("ElevenLabs"))
        self.assertTrue(self.enabled("linear"))
        roster_names = {server["name"] for server in self.roster}
        for name in REPLACED_GOOGLE_SERVERS:
            self.assertNotIn(name, roster_names, name)
        for name in DISABLED_GOOGLE_SERVERS:
            self.assertFalse(self.enabled(name), name)
        self.assertFalse(self.enabled("chrome-devtools"))
        self.assertFalse(self.enabled("pixellab"))
        for agent in ("command-code", "opencode", "grok", "codex"):
            rendered = self.render(agent)
            for server in self.roster:
                entry = self.server(agent, rendered, server["name"])
                self.assertEqual(entry["enabled"], server["enabled"], agent)
        qwen = self.render("qwen")
        self.assertEqual(
            qwen["mcp"]["excluded"],
            [server["name"] for server in self.roster if not server["enabled"]],
        )
        antigravity = self.render("antigravity")["mcpServers"]
        for server in self.roster:
            if server["enabled"]:
                self.assertNotIn("disabled", antigravity[server["name"]])
            else:
                self.assertTrue(antigravity[server["name"]]["disabled"])
        cursor = self.render("cursor")["mcpServers"]
        self.assertEqual(set(cursor), {"context7", "ElevenLabs", "linear"})
        self.assertEqual(cursor["context7"]["url"], CONTEXT7_URL)
        self.assertEqual(cursor["context7"]["headers"]["CONTEXT7_API_KEY"], "fixture-context7")

    def test_codex_linear_omits_a_missing_bearer(self):
        codex = self.server("codex", self.render("codex"), "linear")
        self.assertTrue(codex["enabled"])
        self.assertNotIn("bearer_token_env_var", codex)
        with_key = dict(self.values, LINEAR_API_KEY="fixture-linear")
        codex = self.server("codex", self.render("codex", with_key), "linear")
        self.assertEqual(codex["bearer_token_env_var"], "LINEAR_API_KEY")
        self.assertNotIn("fixture-linear", self.text("codex", with_key))

    def test_claude_uses_user_mcp_for_enabled_servers_and_disabled_local_plugins(self):
        settings = self.render("claude-settings")
        plugins = settings["enabledPlugins"]
        self.assertNotIn("context7@claude-plugins-official", plugins)
        self.assertNotIn("linear@skills-dir", plugins)
        self.assertNotIn("ElevenLabs@skills-dir", plugins)
        user = json.loads(mcp_config.render_claude_user(None, self.roster, self.values))
        self.assertEqual(set(user["mcpServers"]), {"context7", "ElevenLabs", "linear"})
        self.assertEqual(user["mcpServers"]["context7"]["headers"]["CONTEXT7_API_KEY"], "${CONTEXT7_API_KEY}")
        linear = user["mcpServers"]["linear"]
        self.assertEqual(linear["url"], "https://mcp.linear.app/mcp")
        self.assertNotIn("headers", linear)
        files = mcp_config.claude_plugin_files(self.roster, self.values)
        self.assertEqual(
            {path.split("/")[0] for path in files},
            {*DISABLED_GOOGLE_SERVERS, "chrome-devtools", "pixellab"},
        )

    def test_agent_templates_do_not_repeat_the_roster(self):
        for path in (REPO_ROOT / "agents").rglob("*"):
            if path.suffix not in {".json", ".toml"} or path.name == "mcp-servers.json":
                continue
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("mcp.linear.app", text, path.name)
            self.assertNotIn("mcp.context7.com", text, path.name)

    def test_missing_required_secret_fails_only_for_expanded_clients(self):
        values = {"PIXELLAB_API_KEY": "fixture-pixellab"}
        with self.assertRaises(SystemExit) as caught:
            self.render("cursor", values)
        self.assertIn("CONTEXT7_API_KEY", str(caught.exception))
        self.assertNotIn("fixture-pixellab", str(caught.exception))
        opencode = self.server("opencode", self.render("opencode", values), "context7")
        self.assertEqual(opencode["headers"]["CONTEXT7_API_KEY"], "{env:CONTEXT7_API_KEY}")

    def render(self, agent, values=None):
        values = self.values if values is None else values
        if agent in ("grok", "codex"):
            template = (REPO_ROOT / "agents" / f"{agent}.toml").read_text(encoding="utf-8")
            text = mcp_config.inject_toml(template, mcp_config.render_toml(agent, self.roster, values))
            parsed = tomllib.loads(text)
            self.assertIn("hooks", parsed)
            return parsed
        if agent == "claude-settings":
            template = (REPO_ROOT / "agents" / "claude.json").read_text(encoding="utf-8")
        elif agent in ("opencode", "qwen"):
            template = (REPO_ROOT / "agents" / f"{agent}.json").read_text(encoding="utf-8")
        else:
            template = None
        return json.loads(mcp_config.render_json(agent, self.roster, values, template))

    def text(self, agent, values):
        template = (REPO_ROOT / "agents" / f"{agent}.toml").read_text(encoding="utf-8")
        return mcp_config.inject_toml(template, mcp_config.render_toml(agent, self.roster, values))

    def server(self, agent, rendered, name):
        if agent == "opencode":
            return rendered["mcp"][name]
        if agent == "qwen":
            return rendered["mcpServers"][name]
        if agent in ("grok", "codex"):
            return rendered["mcp_servers"][name]
        return rendered["mcpServers"][name]

    def test_summary_lists_enabled_servers_before_disabled(self):
        text = mcp_config.format_summary(self.roster, columns=200)
        self.assertTrue(text.startswith("\n  MCP\n"))
        rows = [line for line in text.splitlines() if line.startswith("    [")]
        self.assertEqual(
            [line.split()[0] for line in rows],
            ["[enabled]"] * 3 + ["[disabled]"] * (len(DISABLED_GOOGLE_SERVERS) + 2),
        )
        enabled, _, disabled = text.split("\n  MCP\n", 1)[1].partition("\n\n")
        self.assertIn("context7", enabled)
        self.assertIn(CONTEXT7_URL, enabled)
        self.assertIn("bin/elevenlabs-mcp", enabled)
        self.assertIn("https://mcp.linear.app/mcp", enabled)
        self.assertNotIn("google-gmail", text)
        self.assertNotIn("[disabled]", enabled)
        self.assertIn("google-notebook", disabled)
        self.assertIn("https://notebook.googleapis.com/mcp", disabled)
        self.assertIn("chrome-devtools", disabled)
        self.assertIn("pnpm dlx chrome-devtools-mcp@latest", disabled)
        self.assertIn("pixellab", disabled)
        self.assertIn("https://api.pixellab.ai/mcp", disabled)
        self.assertNotIn("[enabled]", disabled)
        self.assertNotIn("CONTEXT7_API_KEY", text)
        self.assertNotIn("PIXELLAB_API_KEY", text)

    def test_summary_aligns_like_the_skill_list(self):
        roster = [
            {
                "name": "short",
                "enabled": True,
                "url": "https://example.test/mcp",
                "command": None,
                "args": [],
            },
            {
                "name": "a" * 33,
                "enabled": False,
                "url": None,
                "command": "tool",
                "args": ["word"] * 30,
            },
        ]
        lines = mcp_config.format_summary(roster, columns=80).splitlines()
        self.assertEqual(lines[0], "")
        self.assertEqual(lines[1], "  MCP")
        self.assertIn("[enabled]", lines[2])
        self.assertIn("short", lines[2])
        self.assertIn("https://example.test/mcp", lines[2])
        self.assertEqual(lines[3], "")
        self.assertEqual(lines[4], f"    {'[disabled]':<10} {'a' * 33}")
        self.assertTrue(lines[5].startswith("    "))
        self.assertIn("tool", lines[5])
        self.assertIn("…", lines[5])
        self.assertLessEqual(len(lines[5]), 80)

    def test_apply_writes_private_expanded_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            dest = Path(temporary) / "mcp.json"
            mcp_config.apply("cursor", self.roster, self.values, dest, None)
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
            self.assertIn("fixture-context7", dest.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
