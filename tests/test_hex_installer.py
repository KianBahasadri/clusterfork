"""Hex installation preserves live preferences and private dictation state."""

from copy import deepcopy
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("hex_install", ROOT / "hex/install.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class HexProgressExtensionTests(unittest.TestCase):
    def test_single_line_progress_and_timed_results(self):
        source = (ROOT / "hex/gnome/hex-focus@clusterfork/extension.js").read_text()
        subprocess.run(["node", "--input-type=module", "--check"], input=source,
                       text=True, check=True, timeout=10)
        self.assertIn("Pango.EllipsizeMode.END", source)
        self.assertIn("new St.DrawingArea", source)
        self.assertIn("GLib.Source.remove(entry.progressId)", source)
        self.assertIn("this._removeToast(id)", source)
        self.assertIn("ProgressMonitors", source)
        self.assertNotIn("'Dismiss'", source)


class HexInstallerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / 'home with spaces "and quotes"'
        self.config = self.home / ".config/hex"
        self.config.mkdir(parents=True)
        self.data = self.home / ".local/share/hex"
        self.data.mkdir(parents=True)
        (self.data / "local-api.json").write_text("{}")
        self.private = {
            self.data / name: content for name, content in (
                ("history.json", b"not JSON; installation must never read history"),
                ("settings.json", b"owned and saved exclusively by the fake Hex process"),
                ("transform-trust.json", b"original approval state"),
                ("vocabulary-review-state.json", b"original watermark"),
                ("vocabulary-auto-added.jsonl", b"original learning log"),
            )
        }
        self.private.update({self.config / "hex.d.ts": b"Hex-owned types", self.config / "AGENTS.md": b"Hex-owned instructions"})
        profile = self.home / ".local/state/hex/typing/profiles.json"
        profile.parent.mkdir(parents=True)
        self.private[profile] = b"locally trained profile"
        for path, content in self.private.items():
            path.write_bytes(content)
        self.mode = {
            "name": "My global mode", "applications": ["Editor"], "browser_hosts": [],
            "vocabulary": ["ProjectName"], "replacements": [{"matched_phrase": "um", "output": ""}],
            "post_processing": {"enabled": True, "model": "old/model", "future_option": "keep"},
            "transformations": ["lowercase", "conversation-context", "no-trailing-punctuation"],
        }
        self.original = deepcopy(self.mode)
        self.vocabulary = [
            {"term": "kObO", "sounds_like": ["my existing alias"]},
            {"term": "gUaRaNiNe", "sounds_like": ["my custom alias", "GURNEY"]},
            {"term": "PrivateLocalName"},
        ]
        self.microphone = "My own USB microphone"
        self.clean_up_what_i_say = True
        self.commands = []
        self.processes = []
        self.manager_home = self.home
        self.manager_desktop = ""
        for context in (
            patch.object(installer, "hex_command", side_effect=self.hex_command),
            patch.object(installer.subprocess, "run", side_effect=self.run_process),
            patch.object(installer.shutil, "which", side_effect=lambda name: f"/fake/{name}"),
            patch("sys.stdout", new=io.StringIO()),
        ):
            context.start()
            self.addCleanup(context.stop)

    def hex_command(self, binary, *arguments):
        self.commands.append(arguments)
        if arguments == ("status",):
            return {"status": "status"}
        if arguments[:2] == ("settings", "get"):
            if arguments[2] == "microphone":
                value = self.microphone
            elif arguments[2] == "clean_up_what_i_say":
                value = self.clean_up_what_i_say
            else:
                value = self.mode
            return {"settings": [{"value": deepcopy(value)}]}
        if arguments[:2] == ("settings", "set"):
            if arguments[2] == "microphone":
                self.microphone = arguments[3]
            elif arguments[2] == "clean_up_what_i_say":
                self.clean_up_what_i_say = json.loads(arguments[3])
            else:
                self.assertEqual(arguments[2], "dictation_processing.default_mode")
                self.mode = json.loads(arguments[3])
            return {"status": "done"}
        if arguments == ("vocabulary", "list"):
            return {"entries": deepcopy(self.vocabulary)}
        if arguments[:2] == ("vocabulary", "add"):
            term = arguments[2]
            existing = next((entry for entry in self.vocabulary if entry["term"].casefold() == term.casefold()), None)
            if existing is None:
                existing = {"term": term}
                self.vocabulary.append(existing)
            if len(arguments) > 3:
                self.assertEqual(arguments[3], "--sounds-like")
                existing.setdefault("sounds_like", []).extend(arguments[4].split(","))
            return {"status": "done"}
        raise AssertionError(f"Unexpected Hex command: {arguments}")

    def run_process(self, arguments, **kwargs):
        self.processes.append(arguments)
        output = ""
        if arguments[1:] == ["--user", "show-environment"]:
            output = f"HOME={self.manager_home}\n{self.manager_desktop}"
        if arguments == ["gsettings", "get", "org.gnome.shell", "enabled-extensions"]:
            output = "['existing@example.org']\n"
        return subprocess.CompletedProcess(arguments, 0, stdout=output, stderr="")

    def test_install_merges_owned_keys_and_reinstall_has_no_writes_or_restart(self):
        global_config = self.home / ".config/opencode/opencode.json"
        global_config.parent.mkdir(parents=True)
        global_config.write_bytes(b'{"mcp": {"servers": {"global": {}}}}\n')
        installer.install(self.home)
        self.assertEqual(global_config.read_bytes(), b'{"mcp": {"servers": {"global": {}}}}\n')
        for key in ("name", "applications", "browser_hosts", "vocabulary", "replacements"):
            self.assertEqual(self.mode[key], self.original[key])
        self.assertEqual(self.mode["transformations"], ["conversation-context", "lowercase", "no-trailing-punctuation"])
        profile = self.mode["post_processing"]
        self.assertEqual(profile["model"], "gemini/gemini-3.8-flash")
        self.assertEqual(profile["variant"], "none")
        self.assertFalse(profile["enabled"])
        self.assertEqual(profile["future_option"], "keep")
        self.assertIn(str(self.home / "guaranine"), profile["prompt"])
        self.assertEqual(self.microphone, "My own USB microphone")
        self.assertFalse(self.clean_up_what_i_say)
        self.assertIn({"term": "PrivateLocalName"}, self.vocabulary)
        self.assertIn({"term": "kObO", "sounds_like": ["my existing alias"]}, self.vocabulary)
        self.assertIn({"term": "gUaRaNiNe", "sounds_like": ["my custom alias", "GURNEY", "burning", "grinning", "groening", "guernin", "guernium", "guaranean"]}, self.vocabulary)
        for path, content in self.private.items():
            self.assertEqual(path.read_bytes(), content)
        # Quoted/space-containing homes are encoded as a literal argv string.
        config = (self.config / "hex.config.ts").read_text()
        argument = config.split('execFile("/usr/bin/python3", [', 1)[1].split("], {", 1)[0]
        self.assertEqual(json.loads(argument), str(self.config / "contextual_rewrite.py"))
        self.assertIn("timeout: 60000,", config)
        self.assertIn("timeout: 58000,", config)
        self.assertFalse((self.config / "hex.config.ts").is_symlink())
        probe = (
            "const calls = [];\n"
            "const defineHexConfig = (cfg) => cfg;\n"
            "const execFile = (file, args, opts, cb) => { calls.push({ file, args, opts }); cb(null, 'rewritten', ''); };\n"
            + config.replace('import { defineHexConfig } from "@hex/commands"', "")
                    .replace('import { execFile } from "node:child_process"', "")
                    .replace("export default ", "const cfg = ")
                    .replace("new Promise<string>", "new Promise")
            + "\n(async () => {\n"
            "  const fn = cfg.transformations['conversation-context'].transform;\n"
            "  const shortOut = fn('hello world from hex', { source: 'dictation' });\n"
            "  if (shortOut !== 'hello world from hex' || calls.length !== 0) process.exit(11);\n"
            "  const punctOut = fn('   ... 123 !   ', { source: 'typed-text' });\n"
            "  if (punctOut !== '   ... 123 !   ' || calls.length !== 0) process.exit(12);\n"
            "  const typedOut = await fn('fix this short line', { source: 'typed-text' });\n"
            "  if (typedOut !== 'rewritten' || calls.length !== 1) process.exit(13);\n"
            "  const longText = Array.from({ length: 50 }, (_, i) => `word${i}`).join(' ');\n"
            "  const longOut = await fn(longText, { source: 'dictation' });\n"
            "  if (longOut !== 'rewritten' || calls.length !== 2) process.exit(14);\n"
            "})().catch((err) => { console.error(err); process.exit(15); });\n"
        )
        subprocess.run(["node", "-e", probe], check=True, timeout=10)
        workspace = self.config / "linear"
        self.assertTrue((workspace / ".opencode/agents/linear-issue.md").is_file())
        plugin = workspace / ".opencode/plugins/linear-search.js"
        self.assertEqual(plugin.read_bytes(), (ROOT / "hex/linear-search.js").read_bytes())
        self.assertEqual((workspace / "linear_issue.py").read_bytes(), (ROOT / "hex/linear_issue.py").read_bytes())
        self.assertEqual((workspace / "linear-emoji.json").read_bytes(), (ROOT / "hex/linear-emoji.json").read_bytes())
        for name in ("biocadence.py", "BIOCADENCE-LICENSE", "typing_profiles.py", "typing_replay.py", "typing_training.py"):
            self.assertEqual((workspace / name).read_bytes(), (ROOT / "hex" / name).read_bytes())
        extension = self.home / ".local/share/gnome-shell/extensions" / installer.FOCUS_EXTENSION
        self.assertTrue((extension / "metadata.json").is_file())
        self.assertTrue((extension / "extension.js").is_file())
        workspace_config = json.loads((workspace / "opencode.json").read_text())
        servers = workspace_config["mcp"]["servers"]
        self.assertEqual(servers["linear"]["url"], "https://mcp.linear.app/mcp")
        self.assertFalse(servers["linear"]["disabled"])
        self.assertEqual(servers["linear"]["headers"], {"Authorization": "Bearer {env:LINEAR_API_KEY}"})
        for name in (
            "context7",
            "ElevenLabs",
            "chrome-devtools",
            "pixellab",
            "google-notebook",
            "google-chat",
            "google-workspace",
            "google-dev-docs",
            "google-maps",
            "google-stitch",
            "opencode_console",
        ):
            self.assertTrue(servers[name]["disabled"], name)
        preview = (workspace / ".opencode/agents/linear-issue-preview.md").read_text()
        self.assertIn('action: linear_list_*', preview)
        self.assertIn('action: linear_get_*', preview)
        self.assertNotIn('action: linear_*,', preview)
        self.assertIn('action: hex_upload_clipboard, resource: "*", effect: deny', preview)
        self.assertIn('action: hex_notify, resource: "*", effect: deny', preview)
        self.assertTrue((self.home / ".local/share/applications" / installer.LINEAR_DESKTOP).is_file())
        self.assertEqual((self.home / ".config/alsa/asoundrc").read_bytes(), (ROOT / "hex/asoundrc").read_bytes())
        self.assertIn(["/fake/systemctl", "--user", "enable", "--now", installer.LINEAR_UNIT], self.processes)
        files = [*self.config.rglob("*.py"), self.config / "hex.config.ts", plugin,
                 workspace / "opencode.json", self.home / ".config/alsa/asoundrc",
                 *(self.home / ".config/systemd/user").glob("*.service")]
        timestamps = {path: path.stat().st_mtime_ns for path in files}
        self.commands.clear()
        self.processes.clear()
        installer.install(self.home)
        self.assertEqual(timestamps, {path: path.stat().st_mtime_ns for path in files})
        self.assertFalse(any(command[:2] in [("settings", "set"), ("vocabulary", "add")] for command in self.commands))
        self.assertFalse(any("restart" in command for command in self.processes))

    def test_missing_hex_skips_without_writing_workspace_or_contacting_services(self):
        with patch.object(installer.shutil, "which", return_value=None):
            installer.install(self.home)
        self.assertFalse((self.config / "hex.config.ts").exists())
        self.assertEqual(self.commands, [])
        self.assertEqual(self.processes, [])

    def test_stopped_hex_installs_files_without_settings_or_service_calls(self):
        (self.data / "local-api.json").unlink()
        installer.install(self.home)
        self.assertTrue((self.config / "hex.config.ts").is_file())
        self.assertEqual(self.commands, [])
        self.assertEqual(len(self.processes), 1)
        self.assertEqual(self.processes[0][1:], ["commands", "check"])

    def test_stale_registration_defers_live_changes_without_launching_hex(self):
        with patch.object(installer, "hex_command", side_effect=subprocess.CalledProcessError(1, ["hex", "status"])):
            installer.install(self.home)
        self.assertEqual(self.mode, self.original)
        self.assertEqual(len(self.processes), 1)

    def test_install_skips_pruned_and_user_removed_seed_vocabulary(self):
        lifecycle = self.data / "vocabulary-lifecycle.json"
        lifecycle.write_text(json.dumps({
            "version": 1,
            "terms": {
                "roku": {"term": "roku", "status": "pruned"},
                "netlify": {"term": "netlify", "status": "user_removed"},
            },
        }))
        installer.install(self.home)
        added = {cmd[2].casefold() for cmd in self.commands if cmd[:2] == ("vocabulary", "add")}
        self.assertNotIn("roku", added)
        self.assertNotIn("netlify", added)
        self.assertIn("qwen", added)

    def test_other_home_cannot_activate_host_user_worker(self):
        self.manager_home = Path("/another/home")
        self.manager_desktop = "XDG_SESSION_TYPE=wayland\nXDG_CURRENT_DESKTOP=GNOME\n"
        installer.install(self.home)
        self.assertFalse(any("enable" in command or "restart" in command or "daemon-reload" in command for command in self.processes))
        self.assertFalse(any(command[0] == "gsettings" for command in self.processes))

    def test_new_focus_extension_keeps_existing_extensions_and_restarts_shortcuts(self):
        self.manager_desktop = "XDG_SESSION_TYPE=wayland\nXDG_CURRENT_DESKTOP=GNOME\n"
        installer.install(self.home)
        self.assertIn(["gsettings", "set", "org.gnome.shell", "enabled-extensions",
                       "['existing@example.org', 'hex-focus@clusterfork']"], self.processes)
        self.assertIn(["/fake/systemctl", "--user", "restart", installer.LINEAR_UNIT], self.processes)

    def test_microphone_rules_are_explicit_and_do_not_restart_audio(self):
        installer.install(self.home)
        self.assertFalse((self.home / ".config/wireplumber").exists())
        installer.install(self.home, "pcm2902")
        self.assertEqual(self.microphone, "PipeWire Sound Server")
        self.assertTrue((self.home / ".config/wireplumber/wireplumber.conf.d/60-pcm2902-microphone.conf").is_file())
        self.assertTrue((self.home / ".local/bin/disable-laptop-capture.py").is_file())
        dropin = (self.home / ".config/systemd/user/wireplumber.service.d/60-disable-laptop-capture.conf").read_text()
        self.assertIn('"%h/.local/bin/disable-laptop-capture.py"', dropin)
        self.assertFalse(any("wireplumber" in " ".join(command) for command in self.processes))

    def test_failed_live_update_does_not_activate_worker(self):
        def fail_on_write(binary, *arguments):
            if arguments[:2] == ("settings", "set"):
                raise subprocess.CalledProcessError(1, ["hex", "settings", "set"])
            return self.hex_command(binary, *arguments)
        with patch.object(installer, "hex_command", side_effect=fail_on_write):
            with self.assertRaises(subprocess.CalledProcessError):
                installer.install(self.home)
        self.assertEqual(self.mode, self.original)
        self.assertFalse(any("enable" in command for command in self.processes))

    def test_graphical_session_units_order_after_graphical_session_target(self):
        for unit in (ROOT / "hex/hex-linear-issue.service", ROOT / "hex/hex-vocabulary-review.service"):
            text = unit.read_text()
            self.assertIn("WantedBy=graphical-session.target", text, unit.name)
            after_lines = [line.split("=", 1)[1] for line in text.splitlines() if line.startswith("After=")]
            self.assertTrue(
                any("graphical-session.target" in line.split() for line in after_lines),
                f"{unit.name} must order After=graphical-session.target to avoid GNOME logout cycles",
            )


class HexFullInstallerTests(unittest.TestCase):
    def test_main_installer_includes_hex_and_forwards_flags_in_disposable_home(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            home, repo, binary = directory / "home", directory / "repo", directory / "bin"
            home.mkdir()
            binary.mkdir()
            shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", ".env", ".codeview", "__pycache__", ".notify-relay.sock"))
            (repo / ".env").write_text("CONTEXT7_API_KEY=test\nPIXELLAB_API_KEY=test\n")
            (binary / "hex").write_text('#!/bin/sh\n[ "$*" = "commands check" ] || exit 9\n')
            (binary / "hex").chmod(0o755)
            # Do not touch the real user's systemd manager from this fixture.
            (binary / "systemctl").write_text('#!/bin/sh\nexit 1\n')
            (binary / "systemctl").chmod(0o755)
            environment = {
                key: value for key, value in os.environ.items()
                if not key.startswith(("ROTATE_", "OCC_"))
                and key not in {
                    "XDG_CONFIG_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "CURSOR_CONFIG_DIR",
                    "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG", "QWEN_HOME", "GROK_HOME",
                }
            }
            environment.update(HOME=str(home), PATH=str(binary) + os.pathsep + os.environ["PATH"])
            command = [str(repo / "install-clusterfork.sh")]
            result = subprocess.run(command + ["--hex-microphone", "pcm2902"], cwd=repo, env=environment, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            config = home / ".config/hex"
            self.assertTrue((config / "hex.config.ts").is_file())
            self.assertTrue((config / "linear/linear_shortcut.py").is_file())
            self.assertTrue((home / ".config/wireplumber/wireplumber.conf.d/60-pcm2902-microphone.conf").is_file())
            shutil.rmtree(config)
            result = subprocess.run(command + ["--skip-hex"], cwd=repo, env=environment, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(config.exists())


if __name__ == "__main__":
    unittest.main()
