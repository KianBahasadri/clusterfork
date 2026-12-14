# Agent notifications

Claude, Grok, Command Code, Codex, Antigravity and Cursor Stop hooks call
`~/.config/clusterfork/bin/clusterfork-notify <agent>`. The `bell` channel uses Kokoro-82M (randomly rotating among `af_heart`,
`af_bella`, `am_michael`, and `bm_george`) and `mpv` to say the Git checkout's
name. If Git cannot find the
checkout, it says the workspace directory name. With multiple open tmux
sessions for that checkout or directory on the same server, it adds the
session's position in creation order, starting at 1. All windows and panes in
that session share the same number. The tmux status bar uses the same label
and updates it when sessions open or close, and shows the current `notify`
volume on the right (`vol <N>%`), updating live when `notify volume` changes. The home directory always announces
"home".

Audio and optional ntfy delivery run concurrently. Phone delivery times out
after three seconds. Hook errors are silent and exit zero. Phone messages
contain the agent and project basename. See [ntfy](notifications-ntfy.md) and
[relay](notifications-relay.md).

## Speech cache

The playback host uses `uv` to run Kokoro-82M (`kokoro-onnx`) on the CPU. On its
first use, it downloads and SHA-256-verifies `kokoro-v1.0.int8.onnx` and
`voices-v1.0.bin` into
`${XDG_DATA_HOME:-~/.local/share}/clusterfork/notifications/`. Before synthesis,
workspace names are split on separators and camelCase, mapped through an explicit
pronunciation table (e.g., `kian` and `guaranine`), and on cache miss optionally
phonetically respelled via OpenRouter `deepseek/deepseek-v4.1-flash`
(`reasoning.enabled: false`, preferring `Wafer`, `Fireworks`, `BaseTen`, 2.5s
timeout, failing open, reading `OPENROUTER_API_KEY` from the environment or
`~/.config/clusterfork/.env`). The same directory holds `speech.sqlite3`, caching
each `(text, voice)` WAV and resolved pronunciation alongside its generation
settings. When the engine version, model/voices checksum, voice, or
pronunciation settings change, the next request regenerates the affected entry.

## Event gates

- Non-interactive/headless CLI invocations (`agy -p/--print/--prompt/acp`,
  `claude -p/--print`, `cursor-agent -p/--print`, `codex exec/e/review`,
  `grok -p/--single/--prompt-file/--prompt-json`, `cmd -p/--print`) are
  silenced by inspecting the immediate invoking process command line before
  agent-specific gates run, so background/scripted sessions do not speak or
  push alerts.
- Antigravity requires `fullyIdle: true`, excludes `USER_CANCELED` stops, and
  suppresses orchestrated subagent and workflow child conversations (via hook
  payload metadata or a bounded local read of `transcriptPath` checking for a
  non-user initial step or a trailing workflow `finish` tool call); project
  comes from `workspacePaths[0]` because hooks run in the config directory.
  Because Antigravity runs `Stop` synchronously before dequeuing queued turns,
  passing stops detach into a background session (`--antigravity-settled`) that
  exits the hook immediately, waits `CLUSTERFORK_NOTIFY_ANTIGRAVITY_SETTLE`
  (default `0.75` s), and suppresses delivery if a new `USER_INPUT` /
  `SYSTEM_MESSAGE` step was appended to `transcriptPath` or
  `ConversationService/GetConversation` reports a non-idle `runState`.
- Grok rejects explicit reasons other than `end_turn`, including shutdown.
  Empty/malformed payloads or a missing reason remain accepted.
- Codex uses asynchronous root `Stop` for completions and `PostModelRequest`
  for failed root requests with Codex's `You've hit your usage limit` message
  (straight or typographic apostrophe).
  `PermissionRequest` also notifies for approvals, and `PreToolUse` matches
  `request_user_input` and `request_user_input_async` for questions. Approvals
  and questions from subagents also need a person; their completions and request
  failures stay quiet. All use the same notifier and channel switches; Codex
  phone alerts say "Codex needs attention" for both completions and waits. The
  audio for approvals, questions, and usage limits is a bell. These
  [supported hooks](https://learn.chatgpt.com/docs/hooks), verified with Codex
  0.167.0, do not expose a universal pause/terminal-error event. Other request
  failures and cancellations stay quiet, avoiding alerts on automatic retries.
  No transcript watcher is installed. The earlier
  [coverage investigation](archive/codex-usage-limit-bell.md) predates this hook.
- Cursor ignores canceled and failed Stops. Stops with the same conversation,
  generation and loop count are claimed once across user and workspace hooks.
  The project comes from `CURSOR_PROJECT_DIR` or `workspace_roots[0]`.

## `notify` command

Agents/channels default on; phone also requires `CLUSTERFORK_NTFY_URL`.

```bash
notify                  # status and five recent triggers
notify all off          # requires on/off; does not change volume
notify all on
notify volume 40        # mpv 0–100, default 100; no tty volume control
notify bell             # toggle channel
notify turn-bell on     # play bell.mp3 before speaking the repo name (default off)
notify phone on         # set channel
notify grok off         # agent's bell and phone
notify test             # both channels
notify test bell         # preview the name for the current workspace
notify test phone
notify log              # newest 50
notify log 100          # 1–200
```

Agents include `claude`, `codex`, `command-code`, `grok`, `antigravity`, and
`cursor`. Tests bypass local
switches without changing them; relay host switches still apply. Audio tests
return on playback start. Phone tests wait for server acceptance, exiting nonzero on
missing config/failure. Acceptance does not confirm phone receipt. Interactive
color can be forced by `CLICOLOR_FORCE`/`FORCE_COLOR`; `NO_COLOR` wins, otherwise
`CLICOLOR=0`, `TERM=dumb` or redirection disables automatic color.

## Preferences, history, and configuration

Reinstall preserves `~/.config/clusterfork/{notify-prefs,notify-history}` and
Cursor's short-lived generation claims. History
keeps 200 dispatches with local date/time/zone, agent and requested channels,
not receipts; disabled agents/rejected Stops add none. Logging fails silently;
`flock` serializes when available. Helper loads installed `notify/settings.env`,
`notify/relay-settings.sh`, then `.env` (override `CLUSTERFORK_ENV_FILE`), last wins.
`CLUSTERFORK_NTFY_TOKEN` adds bearer auth. `CLUSTERFORK_NOTIFY_SOUND` overrides the
bell clip for Codex attention events.
