# Hex dictation

Clusterfork owns the reusable dictation setup in `hex/`. Edit that source and
reinstall it, rather than editing the installed helpers. The installer copies
files instead of linking the workspace: a Git checkout or pull does not change
the active dictation code. Hex also creates its own typings and instructions
in that workspace, so the directory itself is not replaced.

## Installation

With Hex installed, `./install-clusterfork.sh` includes this integration.
`--skip-hex` leaves it untouched. The installer does not download or launch Hex.
It validates the copied transformation locally. Start Hex before installing to
apply the rewrite profile and vocabulary; if Hex is stopped, the workspace is
copied and the installer asks you to rerun it when Hex is running.

To update only Hex from the repository root:

```bash
uv run --no-project python hex/install.py
```

The source files and destinations are listed in [Installation](installation.md).
When PipeWire is installed, the installer also writes `~/.config/alsa/asoundrc`
so Hex's ALSA sound-effect output uses PipeWire and follows the active default
output sink (speakers, HDMI, or headphones).
The installer also writes `~/.config/hex/linear/opencode.json`, the workspace
configuration for Linear requests. That workspace enables `linear` and disables
the shared-roster servers plus `opencode_console`, so unrelated MCP servers do
not start or race Linear for the first model turn. Global OpenCode settings and
other workspaces are left alone.
The installer updates only the Global mode's rewrite fields, places
`conversation-context` first in its transformations (preserving the other
transformations' order), and disables Hex's built-in `clean_up_what_i_say`
rule-based filler/rewrite pass so short dictations pass through verbatim and
50+ word dictations are edited solely by `conversation-context`. It preserves
replacements, mode vocabulary, app/site rules, unrelated settings, the selected
speech model, and microphone choice.
Settings are changed through `hex settings`, never by editing the running
app's `settings.json`. Seed vocabulary is merged through `hex vocabulary add`,
preserving existing terms, spellings, and additional aliases. Terms marked
`pruned` or `user_removed` in `~/.local/share/hex/vocabulary-lifecycle.json`
are skipped on reinstall so auto-pruned and manually removed terms stay
removed; remove a term from `hex/vocabulary.json` if you also want clean fresh
installs without it.

The workers are enabled in the matching systemd user session after
live settings are applied. Changed worker code restarts an active worker;
unchanged reinstalls do not restart it. A disposable HOME cannot activate the
host user's services. Without a matching user manager, enable the installed
units in the desktop session.

```bash
systemctl --user daemon-reload
systemctl --user enable --now hex-vocabulary-review.service hex-linear-issue.service
```

New or changed transformation configurations require **Allow** in Hex's Output
pane. The installer does not write Hex's approval state. Unchanged config
bytes are not rewritten, preserving an existing approval. The transformation
template keeps its old Luna wording because changing its bytes would invalidate
this machine's approved configuration; Luna is no longer the rewrite model.
The actual model comes from `hex/rewrite.json`, which selects Gemini 3.8 Flash on Google AI Studio (`gemini/gemini-3.8-flash`, `variant: "none"`).
The helper still bounds its history excerpt to 2000 words, matching the
template's total-word-limit description. Hex-owned `AGENTS.md`, `hex.d.ts`,
and `tsconfig.json` are left alone. Run
`hex commands init` if you want Hex to generate or refresh its editor typings.

## Typing

Hold **numpad `9`** to dictate into the field you were using when recording
began. On release, Hex transcribes and runs its Output steps, including the
contextual rewrite. The finished text is saved in Hex History as a **Printed**
entry. **Double-tap numpad `9`** to open the shared dialog on Typing, or
**double-tap numpad `/`** to open it on Linear. Both numpad 9 gestures work
with Num Lock on or off. **Hold numpad `−`** (`paste-dictation`, `Ctrl+V`) and
**hold numpad `*`** (`terminal-paste-dictation`, toggling `paste_with_shift`
so Hex pastes with `Ctrl+Shift+V`) are both handled by `hex-linear-issue.service`
so holding through `Alt+Tab` and other keys never triggers Hex's 1-second repeat
timeout; each runs `hex dictation start` / `stop`, and **double-tapping** either
key locks recording until pressed again. `hex-linear-issue.service` imposes no
recording duration cap, mutes `@DEFAULT_AUDIO_SINK@` via `wpctl` in parallel
with recording startup (when not already muted and not a Bluetooth or
headphone/headset sink) and unmutes after Hex's post-release tail (or
immediately on cancel, error, or shutdown), and saves in-progress dictations via
`hex dictation stop` on service shutdown or unexpected error rather than
cancelling them. While a paste dictation is active, `hex-linear-issue.service`
polls `hex status` every 3 seconds and, if Hex leaves `recording` state on its
own (for example after a Bluetooth mic drop), restores audio mute, clears the
dead lock on the next press, and sends a critical desktop notification
immediately. **Tap numpad `8`** (`speak-clipboard`, `KP_Up` / `KP_8`,
working with Num Lock on or off) to stream the current Wayland clipboard text
aloud via Google AI Studio `gemini-3.8-flash-lite-tts` (`hex/clipboard_speech.py`,
rotating randomly among the 6 core voices `Puck`, `Charon`, `Kore`, `Fenrir`,
`Aoede`, `Zephyr` into `pw-cat` at 24 kHz s16le mono) or OpenAI Realtime
`gpt-realtime-2.1-mini` / `gpt-realtime-2.1` (rotating randomly among the 10
Realtime voices `marin`, `cedar`, `alloy`, `ash`, `ballad`, `coral`, `echo`,
`sage`, `shimmer`, `verse` over a stdlib TLS WebSocket using `OPENAI_API_KEY`
from the environment or `~/.config/clusterfork/.env`); tap numpad `8` again
to stop playback immediately. **Double-tap numpad `8`** to open or switch to
the **Playback** tab in the shared GTK dialog (with provider and voice
selection persisted in `~/.local/state/hex/playback.json`, `-5s` /
Play-Pause / `+5s`, time scrubber, editable text box, and WAV export). The
dialog also includes a **Dictation History** tab (`hex/hex_inspector.py`) with two
read-only views: **Transcriptions** (newest-first Hex dictation history from
`~/.local/share/hex/history.json` with search, model filter, Modified-only
filter, model/length/word/latency pills, raw vs. processed text (matching the
rewrite model and variant from `~/.local/share/hex/metrics.jsonl` when
available), and shared `pw-cat` audio playback with `-5s` / Play-Pause / `+5s` /
Stop and seek from `history-audio/<id>.wav`) and **Vocabulary** (active, pruned, and removed terms
merged from `settings.json` and `vocabulary-lifecycle.json` with `sounds_like`
aliases, 30-day and total hit frequencies, last-seen/added dates, cooldown
metadata, search, status filter, sort, and inline add/edit/remove/re-add via
`hex vocabulary`), plus a **Playback History** tab
listing up to 50 saved TTS runs (`~/.local/share/hex/playback-history.json` and
`playback-audio/<id>.wav`, mode `0600`) with provider/voice/model metadata,
per-clip and total USD credit cost (exact from API usage when returned,
otherwise estimated), search, provider filter, and `pw-cat` replay.

The tabs share one draft. Press numpad `9` or double-tap numpad `/` while the
dialog is open to select the corresponding tab in the same window. In the
draft editor, Enter adds a line. **Ctrl+Enter**
closes the dialog and submits to the active tab. Typing restores the original
window and field. Use the two-option toggle to select a profile, then choose
**Train BioCadence** to open its training window. **Thinking typing** rotates
through 15 free-writing prompts, one per session. **Copy typing** shows the
passage with inline feedback as you type.
Each can be saved after at least 40 typed characters. Hex captures presses and
releases inside the training field and saves the fitted statistics, profile
selection, and focus-break toggle in `~/.local/state/hex/typing/profiles.json`
or under `XDG_STATE_HOME`. An untrained selection shows a warning before the
draft field and uses default timing. Enable **Periodic focus breaks** to add
longer multi-second breaks on long drafts and allow pausing/resuming replay
when switching windows or tabs. The AI-writing estimate and speed slider remain
disabled.

Both Typing routes use the selected profile's dwell, letter-pair timing,
shifted/special-character motor delays (separating uppercase, shifted symbols,
and unshifted punctuation), semantic pause weighting (concentrating pauses at
sentence, clause, paragraph, and content-word boundaries rather than inside
short common words), local typo corrections, inline phrase rewording, and
earlier-sentence/paragraph cursor backtracking (`Left`/`Right` arrow navigation,
stronger in **Thinking typing** than **Copy typing**). Replay sends only
keyboard events. It uses Shift+Enter for line breaks, Tab for tabs, Left/Right
for backtracking, and Ctrl+Shift+U with hexadecimal digits for Unicode entry.
The target field controls which of these sequences it accepts. Press
**numpad 9** again to stop replay. When **Periodic focus breaks** is off,
playback stops immediately if the destination loses focus or an unexpected
modifier key is held, leaving any partial text in place; when it is on,
switching to another tab or window cleanly pauses replay (up to 5 minutes) and
resumes without a catch-up burst once the original destination regains focus
and modifier keys are released.

The installer enables the bundled **Hex Typing Focus** extension for GNOME
Shell 51. The shell loads new or changed extension code at the next sign-in.
The shared dialog and training work as soon as the worker starts. The Typing
tab explains when the destination is unavailable and keeps the draft editable.
The extension identifies and restores the destination window and guards key
delivery inside Mutter. Once Hex transcribes a Linear request, the extension
shows its progress in the bottom-right corner of the selected display(s)
(defaulting to the primary display, configurable to any subset—including
multiple displays or none—from the **Toast** monitor chooser in the Linear tab
and saved under `~/.local/state/hex/linear/toast_monitors.json`). Each
title starts as a one-line excerpt of the request and, for requests longer than
six words, updates asynchronously to a 5–6 word summary from OpenRouter
`deepseek/deepseek-v4.1-flash` (`reasoning.enabled: false`, preferring
`Wafer`, `Fireworks`, `BaseTen`, bounded 4-second timeout, failing open to the
excerpt), with an ellipsis when needed. The
rounded progress bar has dividers for the four stages and per-stage pacing
(brisk for queuing and MCP connect; ~72 seconds for `Agents processing request`,
calibrated from recent runs plus ~10% buffer). New requests appear
above older ones, and the panel scrolls when it fills. Each completed issue
has an **Open KIAN-…** button. Results fade after about six seconds and errors
stay visible for about twenty seconds.
The panel hides on the
lock screen and clears when the worker exits. All extension D-Bus methods
(`Get`, `Activate`, `Ready`, `Key`, `End`,
`ProgressMonitors`, `Progress`, `ProgressTitle`, `ProgressClear`) accept calls only from the main process of
`hex-linear-issue.service`. The panel renders messages as plain text. Key events travel over the local session
bus and are visible to processes with bus monitoring access. Field-level
focus tracking uses AT-SPI when the target exposes its editor. The worker
shares its Global Shortcuts registration with Linear dictation and requests
keypad Page Up (`KP_Prior`) for numpad 9.

When changing saved GNOME portal bindings programmatically, apply them to the
active session through `org.gnome.GlobalShortcutsRebind.RebindShortcuts` on
`/org/gnome/globalshortcuts` at `org.freedesktop.impl.portal.desktop.gnome`.
A dconf write alone leaves the active shortcuts unchanged.

### Background browser extension

Clusterfork ships a Firefox Manifest V3 extension (`hex/browser-extension/`,
add-on ID `hex-background-typing@kianbahasadri.github.io`, minimum Firefox
`142.0`) copied by the installer to `~/.config/hex/browser-extension/` alongside
the Firefox Native Messaging host manifest
`~/.mozilla/native-messaging-hosts/io.github.kianbahasadri.hex_typing.json`
(`native_host.py`, mode `0755`).

The extension is distributed as an unlisted AMO-signed `.xpi` with GitHub
Releases auto-updates (`hex-typing-updates.json`), matching the Tab Volume
Booster setup:

- **Local signing and install:** Run `~/.config/hex/browser-extension/sign.sh`
  (or `hex/browser-extension/sign.sh`), which lints with `web-ext lint --self-hosted`,
  signs via `web-ext sign --channel=unlisted` using AMO credentials from its
  gitignored `.env`, and opens the signed `.xpi` in Firefox — click **Add**.
- **Automatic updates:** Bumping `"version"` in `hex/browser-extension/manifest.json`
  on `main` triggers `.github/workflows/hex-extension-release.yml`, which lints,
  signs, and publishes `hex-background-typing-<version>.xpi` plus
  `hex-typing-updates.json` on GitHub Releases. The popup/sidebar footer checks
  `update_url` (cached in `browser.storage.session`) and shows the installed
  version, update status icon, and repository link.

To type into a web editor in the background, click into the target `<textarea>`,
text `<input>`, or `contenteditable` editor on the page, open the **Hex
Background Typing** popup (`Alt+Shift+H`) or click **Pin** to keep it in the
Firefox sidebar, paste or edit your text, choose **Thinking** / **Copy** and
**Breaks**, and click **Type** (`Ctrl+Enter`). The extension calls
`native_host.py` over Native Messaging to plan keystrokes through the exact same
Python `biocadence.plan()` engine and `~/.local/state/hex/typing/profiles.json`
settings used by desktop numpad `9`, then streams key transitions from the
unthrottled background script over a persistent port to `content.js` in the
target frame while you switch to other tabs or applications. Use the popup or
sidebar to monitor progress, **Pause** / **Resume** without catch-up bursts, or
**Stop** immediately.

### Keystroke benchmark

The offline benchmark uses the same draft with two synthetic training
profiles and a fixed replay seed. Each trace had four backspaces, 21 two-letter
bursts and 14 three-letter bursts within words at gaps of at most 100 ms.
The median within-word gap was 88 ms for both. Word and sentence gaps were
312 and 877 ms for thoughts, and 219 and 456 ms for copy typing.

| Training profile | is-human-cadence v1.6.0 | HIDSentry 0.1.0 |
|---|---|---|
| Thinking typing | Unknown (0.663) | Human (0.006) |
| Copy typing | Human (0.738) | Human (0.008) |

is-human-cadence flagged all 246 keydowns in each trace as synthetic events.
These scores describe the keystroke traces. A text-only estimator sees the
same finished draft from either profile. The [benchmark script](../tests/hex_typing_benchmark.py)
pins both detector revisions. The [BioCadence MIT notice](../hex/BIOCADENCE-LICENSE)
is included with the adapted code.

## Dictating Linear issues

The Slash agent is a Linear MCP bot for capturing work as issues and managing
Linear projects and issue fields. Actual task execution happens outside this
bot. The underlying draft or implementation details are unnecessary when the
request already supplies enough context to record the task.

**Hold numpad `/`** to record a Linear request. Release it to transcribe and
queue the request. **Double-tap numpad `/`** to open the larger Linear tab or
bring the existing dialog forward. Both taps must be shorter than 250 ms,
with at most 350 ms between them. A single tap leaves the current window alone.

The Linear tab opens with focus on **Project Name**, at the top-left edge of
the draft editor. Click a project chip or type a project prefix to see the best
matching completion. Project chips wrap across multiple visible rows in a
vertically scrollable tray. The chips and completion display the project
emoji and reflect the same selection. **Auto** clears it.
Press **Tab** or **Enter** to accept it and focus the draft. Press either key
with the field empty to skip project selection. A selected project is passed
as a non-binding `Suggested project` hint. Cached projects load immediately from
`~/.local/state/hex/linear/projects_cache.json` and refresh in the background
from Linear's GraphQL API. Type or dictate the draft, then choose **Send
request** or press **Ctrl+Enter**. Cancel, Escape, or closing the dialog
discards an unsent draft. The **`?`** button shows keyboard shortcuts.

Paste screenshots or images with **Ctrl+V**, **Ctrl+Shift+V**, or **Paste
image**. Each image has a preview and a remove button. You can paste up to six
images at a time, at most 5 MiB each and 12 MiB combined. Images are captured
when pasted and stay with the request even if the clipboard changes. Pasted
images are attached to the resulting issues unless you ask to use them only as
reference.

Select **History** on the Linear tab to browse recent Linear requests, their
timestamps, original transcripts, direct Linear links and attached screenshots.
Issue cards show the identifier and linked title with a workflow icon, priority
and estimate icons, colored labels, and a project pill when those fields are
available. History is
saved under `~/.local/state/hex/linear/history.json` and `history-images/` (up
to 50 entries, pruning orphaned screenshots on eviction). The helper also passes
up to five non-expired prior requests (under 1 hour old, bounded to 1500
characters) as reference-only background context when drafting new requests.

One request can contain multiple issues—independent or dependent—including
actions with separate due dates, projects, or priorities; dependent deliverables
are filed as separate linked issues rather than merged. Each result in
the progress panel includes its issue link.
If you request an issue under a new project, the assistant can create the
project first when its name, team and purpose are clear.

When an existing issue already covers a request to create one, Hex shows a
**Duplicate of …** result that links to that issue. If the request adds
material new information about the same work, the assistant updates the existing
issue with those details. You can also ask for an edit explicitly.

Identify the issue by ID or by a clear name or description. You can edit its
title, description, project, status, priority, estimate, due date, and labels,
or add a blocker or attached image. Adding context appends to the description.
The service asks for a reply when it cannot identify the issue confidently.

If you get a clarification question, click that notification or its **Reply**
button to open the GTK 4 reply box. Use your regular Hex shortcut to dictate
into the box, type, or paste one or more images (including image-only replies
with no text), then select **Send reply**. The answer goes to that specific
request. Ctrl+Enter also sends replies. Another Linear request starts a fresh
OpenCode session; replies resume the pending session in memory, preserving
lookups and any completed changes.

Notifications pass `--hint=string:desktop-entry:io.github.KianBahasadri.Clusterfork.LinearDictation`
so GNOME Shell groups them under **Linear Dictation**, and escape only `&`,
`<`, and `>` (`html.escape(..., quote=False)`) so apostrophes and quotes render
literally instead of entity codes.

The integration uses the Global Shortcuts portal and its host app registry. On
GNOME, approve **Linear Dictation** and its numpad slash binding if the desktop
prompts. The installed `hex-linear-issue.service` runs in the graphical user
session and uses system Python with Gio, `notify-send`, GTK 4, libadwaita, Cairo, Pillow, and
OpenRouter and Linear credentials. For each request the helper reads the shared
`LINEAR_API_KEY` and `OPENROUTER_API_KEY` credentials from
`~/.config/clusterfork/.env`, honoring environment
overrides, and starts a short-lived private OpenCode server with them. Before
submitting the prompt, the helper waits up to 45 seconds for that server's
`/api/mcp` status to report Linear connected with its tools loaded. A missing,
failed, unauthenticated or disabled Linear server produces a specific
notification and attempt diagnostic instead of sending the request. The private
server is stopped after success, failure or timeout. Text and image replies use
GTK 4 (`hex/linear_reply.py`). Both hold gestures use the running Hex instance
and its selected transcription model: holding numpad `/` runs
`hex dictation start --raw` followed after release by
`hex dictation stop --print` so the Linear assistant receives the raw
speech-to-text transcript directly without an intermediate rewrite pass, while
holding numpad `9` uses `hex dictation start` so Typing keeps Hex's Output
rewrite.

The helper sends the request text, foreground-window hint, local date,
optional project hint, image metadata, bounded recent requests, Hex vocabulary
spelling/phonetic hints from `~/.local/share/hex/settings.json`, and follow-up
answers. OpenCode runs
`openrouter/deepseek/deepseek-v4.1-flash#max` in an archived session with `hex/linear-agent.md` as
its instructions. The workspace plugin removes the skill loader; this bot uses
its supplied role and Linear MCP tools directly. The assistant loads the
current projects, their summaries and descriptions through Linear MCP before choosing
a project. A workspace plugin presents project rows with their
names, statuses, teams, summaries, descriptions and URLs. Longer descriptions
can be read through `linear_get_project`. The assistant queries issues, labels,
workflow states and other details as needed. Issue search results contain
identifiers, titles, projects, statuses, labels, priorities, estimates and
dates. The assistant reads descriptions and relations for relevant issues,
including older and cross-project prerequisites. An open analysis or plan is a
blocker when the new work depends on its outcome.

The assistant performs project and issue creation, edits, assignments and
dependency changes directly through MCP. Its instructions require sticking
strictly to what the speaker specified (without inventing requirements,
checklists, or copying unmentioned project constraints), supplying priority and
estimate, using Backlog for new issues unless requested otherwise, checking
duplicates, verifying saved changes and correcting recoverable errors. After an
uncertain save, it checks the
result before retrying. These checks run in the agent. The Python helper runs
the CLI and handles the desktop interaction. Each private OpenCode invocation
has a twenty-minute limit.

The assistant calls `hex_notify` with a verified issue or project URL to queue a
GNOME notification. The Python service displays it with **Open in Linear** when
the run finishes, including any completed results from an interrupted run.
Clicking the notification itself also opens the link. The click handler stays
active until the notification is opened or dismissed, and forwards GNOME's
activation token when launching the browser. Browser-launch failures go to the
service journal. The assistant uses
`hex_reply` to ask for missing details or clarification. The final response
is plain text. For an attachment, `hex_upload_clipboard` sends the current
request's image using the signed URL and headers that Linear MCP returned for
its filename in the same session. It returns the image link for the description.
Hex grants access to the upload directory only for attachment requests that can
write to Linear.

The service journal records the same request ID from submission through the
Linear save, alongside the OpenCode session ID and any created or updated
issue IDs. The `attempt=` entry points to a private directory under
`~/.local/state/hex/linear/runs/`, or the equivalent under `XDG_STATE_HOME`.
Each reply keeps the request ID and gets a new attempt directory.

`transcript.txt` holds the verbatim Hex transcript or typed request and is saved
before the Linear catalog is loaded. `prompt.txt` holds the exact bytes supplied on
OpenCode's stdin. `stdout.jsonl` records OpenCode's events, including Linear
lookups, project descriptions, write arguments and results, notification/reply
requests, and the final response. `stderr.txt` records CLI errors.
Both streams are written as OpenCode runs, preserving partial output on failure
or timeout. `mcp.json` records the Linear MCP startup outcome, the configured
server statuses and the private server's exit status; credentials are redacted.
When a session ID is available, its archive also contains tool results and any
supplied images.

For a saved issue, search the journal by issue ID, then by dictation ID. For a
failed attempt, start with the recent journal entries and open its `attempt=` path.

```bash
journalctl --user -u hex-linear-issue.service -n 50
journalctl --user -u hex-linear-issue.service --grep 'KIAN-123'
journalctl --user -u hex-linear-issue.service --grep '<dictation-id>'
opencode api GET '/api/session/<session-id>/message'
```

To check the workflow with text, the dry run uses a separate OpenCode agent
whose permissions allow Linear reads and clarification requests. It uses the
same Linear MCP readiness gate and private server lifecycle. It prints the
proposed actions:

```bash
printf '%s\n' 'Make a Clusterfork issue to add a relay health check' |
  /usr/bin/python3 ~/.config/hex/linear/linear_issue.py --dry-run
journalctl --user -u hex-linear-issue.service
```

## Editing behavior

`hex/prompt.md` asks for concise, direct messages in the speaker's voice:
remove filler, repetition, unnecessary lead-ins, and abandoned false starts;
combine overlapping statements; keep a final explicit correction instead of
its superseded wording. Preserve distinct requests, explicit work-item splitting/counting/dependency
wording (such as "another issue" or "blocked by"), constraints, meaningful
uncertainty, quotations, identifiers, and intended numbers. Preserve unresolved
contradictions instead of guessing. Number formatting can follow the context
of the draft. `@HOME@` is expanded during installation
in the personal Guaranine repository reference.

`hex/rewrite.json` selects `gemini/gemini-3.8-flash` (`variant: "none"`),
with a 30-second deadline. The helper reads these values from the saved Global
profile. Dictations shorter than **50 words** (and empty or non-letter inputs)
short-circuit in-process inside `hex.config.ts` and return the transcript
immediately without spawning Python; dictations of **50–499 words** (and short
explicit `typed-text` transforms) route directly to Google AI Studio HTTPS when
`model` starts with `gemini/` (`thinkingBudget: 0` when `variant` is `"none"`,
`temperature: 0`, reading `GEMINI_API_KEY` from the environment or
`~/.config/clusterfork/.env`), or fall back to OpenRouter HTTPS
(`https://openrouter.ai/api/v1/chat/completions`, reading `OPENROUTER_API_KEY`)
for non-Gemini models, with a 27-second helper deadline; dictations
of **500 words or more** route directly to Google AI Studio HTTPS
(`https://generativelanguage.googleapis.com/v1beta/models/gemini-4-hydrogen:generateContent`,
reading `GEMINI_API_KEY` from the environment or `~/.config/clusterfork/.env`,
sending instructions via `systemInstruction` with `thinkingLevel: "medium"`, and
ignoring any `thought: true` response parts) with a 57-second helper deadline
inside Hex's 60-second transformation timeout.
Only the current text counts toward the thresholds, not history, vocabulary, or
instructions. `LONG_DICTATION_WORDS` (mirrored in `hex.config.ts.in` and the
helper) and `ULTRA_LONG_DICTATION_WORDS` in the helper own the thresholds. The
helper logs the current word count, selected model, and variant (and skipped
short dictations on direct invocation). Built-in post-processing stays disabled
because the `conversation-context` transformation performs the rewrite once.

The helper includes up to 2000 whitespace-separated words from earlier
nonempty dictations retained in Hex History. There is no age or message-count
cutoff. Newest entries take priority; the oldest included entry can be trimmed
to its final words. It uses `final_text`, after the previous rewrite, and sends
entries oldest first as untrusted spelling/reference context. A known
foreground app restricts history to that app; an unknown app permits context
from multiple apps. Only the current dictation is rewritten.

The provider receives the current dictation, selected history excerpt, shared
vocabulary, prompt, and available foreground context. If the primary model
returns a refusal or helpline lecture not present in the raw transcript, the
helper automatically retries once with `anthropic/claude-haiku-5.5` (`none`,
i.e. `reasoning.enabled: false`, without pinning DeepSeek providers) within the
remaining deadline. If the rewrite still fails, refuses, or reaches its
deadline, Hex keeps the original transcript and shows a desktop notification.
The template uses an argument array and stdin for dictated text, with no shell
interpolation.

## Vocabulary

`hex/vocabulary.json` is the curated starting list, including the original
terms and phonetic aliases. To add a permanent term, edit that list and
reinstall. For an immediate local addition:

```bash
hex vocabulary add 'Kobo Clara' --sounds-like 'kobo clone'
hex vocabulary list --json
```

Names belong in vocabulary. Fixed substitutions and deletions belong in
replacements; this integration does not add any.

The separate vocabulary worker polls saved History once per second, after Hex
has delivered the text. It calls Google AI Studio HTTPS
(`gemini-3.5-flash-lite`, `thinkingLevel: "low"`, 25-second deadline, reading
`GEMINI_API_KEY` from the environment or `~/.config/clusterfork/.env`) cleanly
in the background. A new name must appear in both the current original and
rewritten text and in an earlier, separate original dictation. Repeating a
word within one message does not qualify. Only high-confidence uncommon, custom,
or easily-misheard proper names and technical terms qualify (everyday English
words, mainstream tech/brand terms, and determiner or generic phrases are
excluded); at most three are added per dictation, without phonetic aliases, and
automatic additions stop once live vocabulary reaches 50 entries unless a cold
slot (`>= 14` days old, idle `>= 14` days with `<= 1` recent hit) is available
to swap out.
All 50 vocabulary slots rotate through a unified lifecycle tracked in
`~/.local/share/hex/vocabulary-lifecycle.json` (mode `0600`, metadata only).
Every active term (seed, manual, or auto-added) gets a 7-day grace period,
increments usage stats locally on each dictation (matching its term or
`sounds_like` aliases with zero LLM calls), and is statistically pruned if idle
for 30 days or evicted coldest-first when above the 50-term cap. Auto-pruned
terms enter exponential cooldown (`30d -> 60d -> 120d -> 180d`) with a rising
re-add threshold (`2, 3, 4...` distinct dictations in 14 days) and restore
their saved `sounds_like` aliases if re-added; manually removed terms are marked
`user_removed` and stay blocked unless manually re-added. The worker skips the
Gemini call whenever the list is over cap, full with no cold slot, or has no
eligible unblocked candidate.
Typed, printed, and raw dictations do not learn vocabulary.

The worker starts after existing history on its first launch. Its private
watermark survives restarts; failures do not block later reviews. Removed
auto-added terms are not added again by the worker. Automatic additions stay
local until deliberately added to the curated source list.

## Optional PCM2902 microphone profile

This laptop uses a PCM2902 / C-Media USB PnP microphone instead of the built-in
microphone. Its hardware-specific rules are opt-in:

```bash
./install-clusterfork.sh --hex-microphone pcm2902
# Or update only Hex and this audio profile:
uv run --no-project python hex/install.py --microphone pcm2902
```

The profile prefers the USB capture nodes, hides capture on the laptop's
`pci-0000_00_1f.3` controller, and sets Hex's microphone to
`PipeWire Sound Server`. A WirePlumber service drop-in reapplies an output-only
profile and hardware capture mute, retaining built-in playback. These IDs are
specific to this hardware; review them before using the profile elsewhere.
Installation does not restart audio. The rules apply at the next login or
WirePlumber restart. Once installed, they persist until explicitly removed.

To remove the audio profile, delete its WirePlumber fragment and service
drop-in, then reload the user manager and restart WirePlumber. Restore the
controller's duplex profile and hardware capture level if built-in capture is
wanted again. The original machine's pre-change backup remains local under
`~/.local/state/audio-input-backups/`.

## Private state and diagnostics

History, recordings, downloaded models, credentials, local API registrations,
Hex approval state, vocabulary review watermarks, automatic-addition logs, and
structured metrics (`~/.local/share/hex/metrics.jsonl`, mode `0600`) are
runtime data and are not installed from or exported to this repository.
`contextual_rewrite.py` records one JSON line per rewrite (`model`, `variant`,
`prompt_sha`, word counts, `latency_ms`, `emdash_added`, fallback/error status)
and `clipboard_speech.py` records one JSON line per Numpad 8 TTS run (`model`,
`voice`, `chars`, `ttfa_ms`, `total_ms`, `audio_s`, error status). Use
`python3 hex/eval.py` to inspect metrics and compare models without guessing:

```bash
python3 hex/eval.py report                   # offline summary from history.json + metrics.jsonl (free)
python3 hex/eval.py asr --clips 12           # paired local replay across installed ASR models (free)
python3 hex/eval.py rewrite --runs 1 --judge # 25-case suite (hex/eval_cases.json) + batched agy --print judge
```

The installer never reads or copies dictation history. Seed vocabulary and the
personal spelling reference are intentionally tracked; review additions before
committing them.

```bash
hex commands check
systemctl --user status hex-vocabulary-review.service
journalctl --user -u hex-vocabulary-review.service
systemctl --user stop hex-vocabulary-review.service
```

Run the focused tests using the Python environment in [Conventions](conventions.md):
`python -m unittest discover -s tests -p 'test_hex_*.py' -v`.
