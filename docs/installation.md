# Installation

## Requirements and quick start

Run on Linux with Bash, Python 3.11 or newer (`tomllib` is used during install),
and the usual GNU file utilities, including `realpath`. The installer checks for
`python3` but does not check its version or install agent CLIs.

Create a root `.env` with your local environment values. It must exist, and
`CONTEXT7_API_KEY` and `PIXELLAB_API_KEY` must be present for MCP placeholder
expansion, including entries that ship disabled. Other keys are needed only by
the integrations you use. `.env` is gitignored and is also sourced as Bash by
`bash_profile.sh`. Use plain `NAME=value` assignments with optional quotes;
the installer's placeholder parser does not evaluate shell expansions or
strip `export` prefixes.

```bash
./install-clusterfork.sh
source ~/.bashrc
```

A new shell loads the installed profile automatically. `bash_profile.sh` exports
the installed `.env`, puts the clusterfork `bin/` on `PATH` once, and sources
`shell/*.sh`. Agent commands and their runtime requirements are documented in
[Shell Modules](shell-modules.md) and [Agent Configs](agent-configs.md).

## Installed files

Paths below are relative to the repository unless prefixed with `~`.

| Source | Destination |
| --- | --- |
| `.env`, `bell.mp3`, `bash_profile.sh` | Matching files in `~/.config/clusterfork/` |
| `shell/`, `bin/`, `notify/` | Matching trees in `~/.config/clusterfork/` |
| `systemd/clusterfork-codex-kickoff.{service,timer}` | `~/.config/clusterfork/systemd/`; activation is covered in [Auth Rotation](auth-rotation.md#scheduled-codex-kickoff) |
| `scripts/{rotate_auth,rotate_usage,account_selection,account_sessions,account_usage}.py`, `scripts/codeview/` | Matching paths in `~/.config/clusterfork/scripts/` |
| `tmux.conf` | `~/.tmux.conf` |
| `agents/opencode.json` | `~/.config/opencode/opencode.json` |
| `agents/qwen.json` | `~/.qwen/settings.json` |
| `agents/grok.toml` | `~/.grok/config.toml` |
| `agents/claude.json` | `~/.claude/settings.json` |
| `agents/mcp-servers.json` | `~/.cursor/mcp.json`, `~/.commandcode/mcp.json`, `~/.gemini/config/mcp_config.json`, the MCP sections of OpenCode, Qwen, Grok, and Codex settings, and the enabled MCP list and disabled plugins for Claude and `occ` |
| `agents/antigravity.json` | `~/.gemini/antigravity-cli/settings.json` |
| `agents/antigravity-hooks.json` | `~/.gemini/config/hooks.json` |
| `agents/cursor-hooks.json` | `~/.cursor/hooks.json` |
| `agents/cursor-cli.json` | `~/.cursor/cli-config.json` |
| `agents/command-code.json` | `~/.commandcode/config.json` |
| `agents/command-code-settings.json` | `~/.commandcode/settings.json` |
| `agents/codex.toml` | `~/.codex/config.toml` |
| `statusline/claude/statusline.sh`, `statusline/claude/usage-fetch.py` | `~/.claude/statusline-command.sh`, `~/.claude/claude-usage-fetch.py` |
| `statusline/cursor/statusline.sh`, `statusline/cursor/usage-fetch.py` | `~/.cursor/statusline.sh`, `~/.cursor/cursor-usage-fetch.py` |
| `statusline/codex/statusline.config.toml` | `~/.local/share/clusterfork-auth/codex/statusline.config.toml`, linked from `~/.codex/clusterfork-statusline.toml` |
| `hex/{contextual_rewrite,vocabulary_review}.py`, rendered `hex/{hex.config.ts,CONVERSATION_CONTEXT.md}.in` | `~/.config/hex/`; optional when Hex is installed, see [Hex dictation](hex.md) |
| `hex/hex-vocabulary-review.service` | `~/.config/systemd/user/hex-vocabulary-review.service` |
| `hex/linear_*`, `hex/linear-agent.md`, `hex/linear-workspace.json`, and the OpenCode plugin | `~/.config/hex/linear/`, including the execution and read-only preview agents and workspace MCP config |
| `hex/hex-linear-issue.service` and Linear Dictation desktop entry | `~/.config/systemd/user/` and `~/.local/share/applications/` |
| `hex/browser-extension/` and Firefox Native Messaging host manifest | `~/.config/hex/browser-extension/` (`native_host.py` and `sign.sh` executable `0755`) and `~/.mozilla/native-messaging-hosts/io.github.kianbahasadri.hex_typing.json` |
| `hex/rewrite.json`, `hex/prompt.md`, `hex/vocabulary.json` | Global rewrite fields and merged vocabulary, applied through the running Hex CLI |
| `hex/microphones/pcm2902/` (opt-in) | WirePlumber fragment, user service drop-in, and `~/.local/bin/disable-laptop-capture.py`; [profile usage](hex.md#optional-pcm2902-microphone-profile) |

The installer also installs the shared skills and compatibility aliases;
[Skills](skills.md#installation-and-discovery) owns their destinations and names.
It does not install all of `scripts/`: the auth converter and gateway probes run
from the checkout. Copied `bin/` and codeview trees have Python bytecode caches
removed.

## Replacement and preservation

Reinstalling renders user settings, hooks, MCP, and skills from `agents/`,
`skills/`, and the declared inputs. Local model, permission, and theme edits
in these files disappear on reinstall. Removed roster entries and skills also
disappear. The installer deletes stray global instructions and automatically
loaded memory in the paths below. The desktop baseline supplies no global
instruction text. Keep intentional project instructions in the repository.

| Agent | Additional user-level paths reset |
| --- | --- |
| Claude and `occ` | Global `CLAUDE.md` and overrides, `settings.local.json`, alternate MCP files, rules, agents, commands, hooks, output styles, plugins, and memory including `projects/*/memory/`. The installer gives `occ` separate settings and MCP, links its skills to `~/.claude/skills`, and resets its generated gateway model cache. |
| Codex | Global `AGENTS.md` and `AGENTS.override.md`, rules, hooks, alternate `*.config.toml` and `config.*.toml` profiles, plugin and marketplace installs, memory files and the memory database. Hook trust is generated from the shipped hooks. |
| Cursor CLI | User rules, commands, agents, skills, plugins, alternate CLI/MCP configuration, saved trust state, and project memory under `projects/`. |
| OpenCode | Alternative `opencode.jsonc`, `config.json`, and legacy TUI settings. User agents, commands, modes, tools, plugins, and their installation manifests are reset. The per-user `cli.json` returns to defaults. |
| Qwen | Global instructions, `trustedFolders.json`, local settings, workflows, extensions, agents, commands, hooks, and memory. |
| Grok | Global instructions and memory, `trusted_folders.toml`, hook directories and `hooks-paths`, user agents, commands, rules, and installed plugin and marketplace state. |
| Antigravity CLI | Settings and customizations in `~/.gemini/`, including `trustedWorkspaces`, extra projects and permission overrides in `config/projects/` (`default-cli-project.json` resets to a clean baseline so `--continue` can resume), discovery manifests, shared skills, rules, non-allowlisted plugins (only the six official Google Workspace plugins in `config/plugins/` and their entries in `config/config.json` are preserved), and global knowledge. |
| Command Code | User instructions, agents, commands, hooks, plugins, rules, saved trust, and learned Taste and memory, including their user-level project copies. |
| Shared discovery | Home-level `AGENTS.md`, `CLAUDE.md`, related global instruction names and `.mcp.json`. Global rules, skills, commands, and plugins in `~/.agents/` and XDG `agents/` are reset so compatibility discovery uses the installed baseline. |

The installer also normalizes paths selected by `CODEX_HOME`,
`CLAUDE_CONFIG_DIR`, `CURSOR_CONFIG_DIR`, `XDG_CONFIG_HOME` (Cursor and
OpenCode), `OPENCODE_CONFIG_DIR`, `OPENCODE_CONFIG`, `QWEN_HOME`, `GROK_HOME`,
and `OCC_CLAUDE_CONFIG_DIR`. Set these at installation when you use alternate
roots. Paths must resolve under `HOME` through real directories. The installer
rejects overlapping or unwritable managed paths and symlinked file destinations.
It removes symlinks at retired paths without following their targets. A
read-only shared Codex statusline store must already contain the shipped file.
Install that file on its writable host first. System and organization policies
still apply.

Qwen turns off folder trust prompts in its user settings. `cmd` uses
`--trust`, `ca` uses Cursor's `--yolo` trust behavior, and `ag` supplies its
current directory as a session-only trust setting. Saved per-project trust is
cleared on reinstall. Clients without a supported global trust setting may
still prompt when launched directly. [Qwen trusted folders](https://qwenlm.github.io/qwen-code-docs/en/users/configuration/trusted-folders/)
· [Cursor CLI trust behavior](https://cursor.com/changelog/cli-feb-18-2026)

Credentials, named account profiles, chat histories and transcripts, OAuth
caches, and unrelated files stay in place. The mixed JSON files retain only
their auth and account fields and, for Claude, its last-session metadata and
onboarding state. Cursor retains `authInfo`. Antigravity retains its Google
Cloud sign-in (`gcp`). Command Code retains its selected auth provider and
initialization flags. Auth repair and notification runtime state follow the
[auth rotation](auth-rotation.md#installer-repair) and [notification](notifications.md) rules.

The installer adds its source line to `~/.bashrc` when needed. Its cleanup
output shows every reset path it checked and whether it was erased or absent.
The install output reports each managed directory, file and link as created,
updated or unchanged. Output shows paths and roster names without secret
values. Individual rendered files are replaced atomically.
If a later step fails after earlier work succeeded, fix the reported path and
rerun the installer.
