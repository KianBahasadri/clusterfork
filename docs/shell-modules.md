# Shell modules

`bash_profile.sh` sources `shell/*.sh`; agent CLIs must already be on `PATH`.

## Launch commands

| Command | Behavior |
| --- | --- |
| `cl` | `claude --dangerously-skip-permissions --effort max`; adds `--continue` for no arguments or first positional argument |
| `cmd` | Resolved binary with `--trust --resume --yolo`. Supplying `--yolo` or `--dangerously-skip-permissions` drops the default resume and permission flags |
| `cc` | Run `rotate-codex`, share saved local history, then `codex resume --yolo` with shared statusline; a failed preparation stops launch |
| `ca` | `cursor-agent --yolo` |
| `ag` | `agy --dangerously-skip-permissions` with the current directory trusted for this session; when called with no arguments, verifies the `$PWD` entry in `~/.gemini/antigravity-cli/cache/last_conversations.json` against `conversation_summaries.db` (`workspace_uris`, top-level conversation) so poisoned cross-directory entries are rejected, falling back to the latest matching top-level conversation for `$PWD` (ignoring subagents and tiny untitled headless runs) or starting fresh |
| `gk` | Resolved Grok CLI; [config](agent-configs.md#grok) controls approvals |

All use `_cf_tmux` and forward arguments. `cc --profile NAME` (also
`--profile=NAME`, `-p NAME`, and `-pNAME`) selects that saved account with
`rotate-codex NAME` and does not pass the flag to Codex. A missing or repeated
name fails before launch. Arguments after `--` stay with Codex, including a
literal `--profile`. Without a profile flag, `cc` still selects automatically.

Before opening the picker, `cc` removes the `account_scoped` marker from existing
JSONL session headers in `sessions/` and `archived_sessions/` under `CODEX_HOME`
(default `~/.codex`). Creator IDs stay recorded, while the stock CLI can discover
the same local history across account switches. The helper updates marker bytes
in place with whitespace, preserving message bytes, file offsets and open append
handles. Removed markers and their offsets are saved privately in
`clusterfork-history-scopes.jsonl` under that same Codex home. Idle files retain
their modification timestamps. Repeated launches
leave already-shared files alone; newly created scoped sessions are shared on the
next `cc` launch. This is a local workaround verified against Codex 0.169.0; see
the [investigation and abandoned custom build](archive/codex-account-scoped-history.md).
Existing shells load the updated function with
`source ~/.config/clusterfork/shell/codex.sh`; new shells load it normally.

The `codex` command applies [statusline](statusline.md#codex)
overrides but runs directly; `command codex` bypasses it. `cl` adds Opus 4.8 via
launch-scoped `ANTHROPIC_CUSTOM_MODEL_OPTION*`; sourcing `shell/claude.sh` exports
`CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY=1`. For `cmd` without existing sessions, use
`command cmd`; see [retained resume bug](archive/cmd-resume-bug.md).
The five rotation wrappers (`rotate-claude`, `rotate-codex`, `rotate-cursor-cli`,
`rotate-grok`, `rotate-antigravity`) call the shared [rotator](auth-rotation.md).

## tmux sessions and account labels

Each launch creates a session in `$PWD`, named from its basename (with ` - [branch]`
appended if inside a git repository with an active branch); `$HOME` uses `~`
instead of its basename. Dots/colons become `-`, leading `-` is guarded, `/`
becomes `root`, collisions add `-1`, `-2`, etc.
Collision checks match exact names, so `~` is treated literally rather than as
tmux's marked-pane target.
It never attaches another agent to an existing session. Nonempty `CF_NO_TMUX`,
existing `$TMUX`, non-TTY stdin or missing tmux runs directly; internal
`-e NAME=value` variables reach either path.

`bin/clusterfork-tmux-label` names windows `<agent> - <account>` using Claude token
matches, shared auth links, the [verified Cursor profile](auth-rotation.md#rotate-cursor-cli),
the Antigravity marker or Command Code `userName`.
Claude/Grok may fall back to single-account email. Missing/detached means `unknown`. Overrides
include `CODEX_HOME`, `CLAUDE_CONFIG_DIR` and rotation
directories. Labels are launch snapshots; rotation does not rename windows.
Automatic/terminal renaming is disabled; direct launches have no label.

`tmux.conf` uses the terminal's default background and foreground for the status
bar, with cyan active-window and active-pane-border accents from its palette.
These colors follow the terminal's light or dark theme without a separate tmux
theme switch. Terminal passthrough is enabled for all panes.

## Grok confirmation

Interactive `grok` asks `did you mean to launch grok? y/n`; only `y` proceeds.
`gk`, non-TTY, nonempty `GROK_HEADLESS`/`CI`/`NONINTERACTIVE`, `agent`, utility/help
commands and headless flags (`-p`, `--single`, `--prompt-file`, `--prompt-json`,
`--output-format`) bypass it. Exact allowlist: `shell/grok.sh`.

## Browser helper

`chrome` uses `nohup prime-run google-chrome --ozone-platform=x11`, debug port 9222
and `$HOME/.config/chromium` data, without tmux; Chrome DevTools MCP targets it.
