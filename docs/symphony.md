# Symphony

Symphony runs a per-repository **Antigravity CLI (`agy`)** coordinator alongside a
zero-ceremony, sequential 2-tier coding pipeline (**DeepSeek-V4.1-Flash** via
OpenCode Go with automatic escalation to **Gemini 4 Hydrogen High** via `agy`),
while retaining cross-repository read and planning access across mapped projects.
Each Linear project needs a GitHub repository URL in its description or external
links. Repositories are cloned on first use. Projects that link to the same
repository share its worktree queue, coordinator conversation, and chat history.
Project chips select a Linear project ID, so projects that share a repository
remain distinct in the issue panes while showing an unread dot on unselected
repository chips when new activity arrives elsewhere. Use `/new` to start a fresh
Antigravity conversation for the active repository without clearing the stored
chat transcript; messages before `/new` or any automatic context reset (such as
a `TOOLS_HASH` update detected on startup or a dropped conversation ID) collapse
into compact disclosures with the reset reason shown. Unsent composer drafts and
the selected project persist per repository in `localStorage` across project
switches and reloads.

## Queue, plan, and execute

Open Symphony on the tailnet and sign in to Antigravity in **Config** (or via
`/login`) if prompted. Choose **All repositories** or a project chip in the
page header. Project chips distinguish worker working (spinning ring), coordinator working
(pulsing core dot), simultaneous coordinator + worker activity (combined ring
and dot), waiting-for-attention (blinking amber indicator when a proposed plan
or walkthrough awaits review), **Zzz** when idle, or a red alert for paused projects or
stopped work (errored chips blink both icon and chip until clicked to
acknowledge). Status transitions (error, working, waiting, unread, or going to
sleep) trigger one-shot auto-ordering of that chip into active or idle order,
after which manual drag-to-reorder sticks across polls and reloads without
snapping back. The tooltip also shows the project's Linear status. Dragging a
chip uses pointer capture locked to the horizontal chip bar, slides neighbors
aside with a spring as the chip's leading edge crosses their midpoints, clamps
to the group's ends, and saves the order in browser storage on release
(**Escape** cancels). **Shift+Left/Right** also reorders the focused chip,
and **Alt+ArrowLeft/ArrowRight** (rebindable) switches to the previous/next
visible project in the current chip bar order. Idle projects are grouped under
**Sleeping**. The selected project stays visible when Sleeping is collapsed,
and new work, unread activity, and errors bring projects out of the group.
A traveling light outlines each chip with an active worker. Inactive tabs
flash for unseen errors, queued approvals, ready previews and finished
coordinator turns. Selecting a tab acknowledges those events and leaves
its status indicator visible. Reduced motion uses steady highlights.
**Paused** stays in its own dimmed group at the end. Both disclosures show a
label with a count when closed and a chevron when open. **All
repositories** uses the global cross-repository session (`repo=""`), combines
issues across enrolled projects with per-card project pills, and hides per-repo
prompt buttons and diagrams while active. The desktop
layout puts Unsure and Backlog groups on the left, coordinator
chat in the middle, and Todo, In Progress, Done, Canceled, and Duplicate in the
right-hand Queue panel. Each side panel has an independent header control that
collapses it to a compact rail on desktop or a header row on narrow screens,
giving the reclaimed space to chat; either panel, both, or neither can be
collapsed. The choice lasts for the page lifetime, including project switches,
refreshes, and viewport changes, and resets on reload. Issue groups and
per-issue plan disclosures remember their open state across reloads in the
same browser. Narrow screens stack the same panes.

Tasks enter the worker queue with unlimited concurrent coordinators (across
repositories) and unlimited concurrent workers across repositories—strictly
sequential (one active worker at a time) per repository, each in its own Git
worktree with publication auto-rebase—through one unified Linear issue pipeline:

1. **Linear `Todo` (zero-ceremony auto-queue):** Any unblocked Linear issue in
   `Todo` is automatically queued (`sync_todo_issues`) and dispatched to a Flash
   worker with `0` Antigravity tokens—no mandatory `## Proposed Plan`, no
   two-step approval ceremony, and no coordinator audit turn on passing runs.
   Issues with any non-completed Linear `blockedBy` relation stay queued in
   `Todo` until all blockers (same-repo or cross-repo) reach `completed`. Moving
   an unstarted issue out of `Todo` removes it from the queue; reopening a
   `Done` issue into `Todo` re-queues it. Completed, Canceled, and Duplicate
   remain terminal states across issue lists and state transitions.
2. **Immediate tasks via Antigravity chat (`create_issue` with `state="Todo"`):**
   Ask the coordinator to discuss tradeoffs, verify files, or kick off immediate
   work; it calls `create_issue(..., state="Todo")` over MCP (passing
   `labels=["Preview"]` when a walkthrough is requested), which creates the
   Linear issue and queues it onto the repository's Flash worker immediately.
3. **Direct `/run <prompt>` and `/preview <prompt>` slash commands:** Instantly
   create a Linear `Todo` issue in the active project (Normal priority, lowest
   positive estimate on the team's scale; `/preview` also applies the `Preview`
   label) and queue it on the Flash worker with `0` Antigravity tokens so every
   task appears as a normal Queue card.

For work that genuinely spans repositories or belongs in the Backlog, use
`create_issue` to create one issue per repository and link them with
child or blocking relationships. `create_issue` requires `repo`, `title`,
`description`, an explicit `priority` from 1 to 4, and an `estimate` from the
target team's configured scale. Optional `state` selects the workflow state by
name (default `Backlog`, matching exact names first and then case-insensitively).
Optional `project_id` selects among several projects mapped to the repository,
while `parent_id`, `blocked_by`, and `labels` reuse existing issues and labels.
It rejects unmapped or archived projects, ambiguous teams, labels, or states,
invalid metadata, and related issues outside enrolled projects. Creation
defaults to `Backlog` and never dispatches a worker, while creating explicitly in
`Todo` queues the issue immediately (when blocking links succeed) and refreshes
the board. If
blocking links partly fail, the created issue's ID, identifier, and URL are
still returned with the failed links; reconcile them in Linear instead of
recreating the issue.

Planning in Backlog remains optional. A round arrow on an unstarted Backlog card
asks the coordinator for a proposed plan in chat while preserving the composer
draft. When `set_plan` saves a `## Proposed Plan` section, Symphony posts a
proposal in chat with one **Accept plan for …** button. The coordinator's
`dispatch_target` selects Tier 1 Flash, Tier 2 Hydrogen, or the coordinator.
Tier 1 is the default. Symphony repeats the controls for unapproved Backlog
proposals from the current turn (clearing it once accepted, moved out of
Backlog, or followed by a newer user turn), and shows the same controls inside
unstarted Backlog cards' `Proposed plan` dropdown, backed by same-origin
`POST /api/approve` with live `planHash` verification. Worker assignments
move to `Todo`. A Tier 2 selection applies to that queue entry and clears
when the issue leaves Todo before dispatch. Coordinator assignments move to
`In Progress` and queue an implementation turn in that repository's chat.
Hover or focus the Tier 1 accept button in chat to open the same card shown in
Backlog. The popup closes when chat scrolls or the issue details open.
**Accept plan and pause** moves the issue to `Todo` and holds Flash dispatch
across restarts. Use **Resume** on its queue card to release it, or move the
issue out of `Todo` to clear the hold.

**Preview** starts checked for an existing `Preview` label or a coordinator
proposal with `preview: true`. Check or clear it before accepting or pausing.
Approval saves the label choice with the state change. Worker assignments
use the preview workflow when checked. The coordinator receives a walkthrough
and review requirement for work it implements directly.

When the coordinator finds closely
related Backlog or Unsure issues in the same repository with the same Preview
setting, hovering or focusing **Batch with …** shows the candidate cards.
Clicking asks the coordinator to fold them into the primary plan and link
the absorbed issues as Linear duplicates. The revised plan awaits approval.

Open cards show their unresolved blockers, with the full list on hover.
Symphony keeps a shared cache of every mapped project's issues using a batched,
paginated Linear query. It reconciles every 300 seconds, promptly after a
successful local Linear write, and after a verified Issue or Project webhook.
Local writes plus overlapping webhook deliveries coalesce for about 250 ms into
one serialized refresh. Project webhooks also invalidate the 60-second project
mapping cache, so renamed projects and changed repository links appear promptly.
The cache includes open issues, Done issues completed within the last rolling 24
hours (`completedAt`), and Canceled/Duplicate issues canceled within the last
rolling 24 hours (`canceledAt`). Visible idle tabs poll `/api/state` every
second, hidden idle tabs every two seconds, and active coordinator turns every
200 ms. Switching projects uses the cache, focuses the message composer on user-initiated
switches, preserves **All repositories** (`""`) across hard refreshes, and restores
each pane's scroll position and expanded plans. Only active local workers light up
a project chip's worker spinner and traveling outline; projects with only manual
Linear `In Progress` issues and no running Symphony worker stay idle/Sleeping.

Unsure sits above Backlog in collapsible left-pane groups. Todo, In Progress,
Done, Canceled, and Duplicate are collapsible groups in the right-hand Queue
panel. Unsure, Backlog, Todo, and In Progress sort from Urgent to Low priority
with unprioritized issues last; recent Done sorts newest completed first, and
recent Canceled/Duplicate sort newest canceled first. Issue groups,
disclosures, modals, menus, project switches, and chip reorders animate with a
shared Web Animations API spring (disabled under reduced motion). Refresh failures
keep the last successful lists and retry with bounded backoff. Project chips use
their Linear names and emoji. Issue cards show the identifier, workflow icon,
title, priority, due date, estimate, colored labels, live stage duration (from
paginated Linear status history), optional proposed plan, and active worker
phase/tier badge.

Click an issue card to open its details in a modal (Issue tab and on-demand
Execution tab). Drag a card to another status group in either pane to change
its Linear state. The destination highlights and opens temporarily during the
drag. The card moves on drop and returns to its original group with an inline
message if the write fails. Dropping into Todo follows automatic dispatch.
The Issue tab's workflow status control offers the same change through
`POST /api/issue-status` (accepting `stateId` or `state` name). Status changes
are blocked while a worker is actively running that issue. Press `Ctrl+K`
(`Cmd+K` on macOS) or click the top-right search button to open
the Spotlight bar for switching projects, starting Backlog/Unsure issues
(`Todo`), running core actions, and opening the **Keyboard shortcuts** dialog
(view, rebind with conflict checks in `localStorage`, or reset defaults;
coordinator slash commands are typed directly rather than bound as shortcuts). Details preload in the background (at most two at once) and
share a versioned private cache keyed by `updatedAt`. Linear uploads stream
through Symphony using server-side credentials. The Execution tab refreshes live
while open and shows tracked stage totals, worker attempts, bounded redacted
`notes.md` and `worker.log` diagnostics, verification excerpts, retained GitHub
workflow/job/attempt details, and a collapsible Timeline while preserving
expanded sections, focus, selection, and scroll position.

## Coordinator, commands, and Config

The coordinator runs `agy --print --output-format stream-json --dangerously-skip-permissions`
per turn (resuming the repository's saved conversation ID via `--conversation`),
defaulting to `gemini-4-neon-high` and switchable via `/model <id>`. Symphony
registers a stdlib stdio `symphony` MCP bridge (`symphony/mcp_bridge.py`) and the
official `linear` MCP server (`https://mcp.linear.app/mcp`) in
`$HOME/.gemini/config/mcp_config.json` (mode `0600`); the `linear` entry carries a
literal bearer header from `$LINEAR_API_KEY` and is removed when the key is
unset. The bridge forwards Antigravity tool calls to loopback
`POST http://127.0.0.1:8080/internal/tool` authenticated by a per-process bearer
token (`SYMPHONY_INTERNAL_TOKEN`). Exposed `symphony` MCP tools are
`list_repos`, `set_plan`, `worker_status`, `retry_task`,
`request_preview_changes`, `create_issue`, `set_issue_state`, `list_repo_buttons`,
`set_repo_button`, `delete_repo_button`, `render_diagram`, and `kubectl`.
The coordinator uses `linear` for reading and searching issues, projects,
milestones, labels, comments, and relations, and for
editing issue fields; it falls back to `https://api.linear.app/graphql` with
`$LINEAR_API_KEY` (never printed or logged) for mutations Linear MCP does not
expose, such as updating or deleting a project external link via
`entityExternalLinkUpdate`. When a project genuinely requires a Debian-only
system package unavailable via `uv`/`pnpm`/`pixi`, the coordinator may
autonomously create a `Clusterfork` `Todo` issue to add it to
`symphony/Dockerfile` with a build-time smoke test. `set_issue_state`
moves an enrolled issue to a named workflow state (exact or case-insensitive
match) and is refused while a worker is actively running that issue.

Type `/` to see commands like `/run `, `/preview `, `/stats`, `/model `, `/new`, `/compact`,
`/status`, `/mcp`, `/thinking`, `/show-thinking`, `/show-tools`, `/interrupt`,
`/login`, `/continue`, and `/retry `. Enter
sends a message, Shift+Enter inserts a newline, and Up recalls previous inputs.
Paste up to four PNG, JPEG, or WebP images (5 MiB each, 10 MiB total); accepted
images are saved on the Symphony data volume and passed as file paths for the
coordinator to inspect with `read_file`. Clicking an attached image in chat
opens a viewport-fitted popup preview modal within the page rather than a new
tab. Slash commands do not accept images.
Submitting shows an accessible Sending status immediately and displays the
canonical server-saved message without waiting for the next poll; messages sent
while a turn is already running appear as queued below the active stream, can be
edited in place with **Edit** or removed with **Cancel** before starting. Queued
messages enter the transcript when the prior turn finishes. **Copy summary**
in the composer bar requests a Tier-1 worker summary for the active chat and
copies it to the clipboard. SQLite caches each result by repository and exact
message range. New messages give the active chat a new range. A new session,
context reset, or successful `/compact` moves the prior messages into a
disclosure and queues a background summary. The 95-second execution deadline
starts when a summary worker slot opens. **Copy summary** there copies the
saved result, waits for an existing job or generates the summary on demand
from that session's messages. If the browser requires
a second click for clipboard access, **Copy generated summary** copies the
result already on hand. Expand the compaction notice to see Antigravity's
captured checkpoint text.
Assistant Markdown renders incrementally with raw HTML escaped and unsafe URL
schemes blocked. User and worker messages remain plain text.
Coordinator file links into enrolled checkouts show a short snippet on hover
or focus. Click to open committed UTF-8 files with line highlights, an outline,
and copy controls. Markdown files use formatted headings and a table of contents.
Code and supported Markdown code blocks have syntax highlighting. Choose
Neutral, GitHub, or Nord under **Config → Appearance → Code syntax theme**.
Each palette follows the application's light or dark appearance.
File previews exclude credentials, Git internals, symlinks and files over
128 KiB or 4,000 lines. The data volume can be mounted through a symlink.
Live Antigravity CLI activity (tool starts/inputs/outputs, retries, warnings, errors,
thinking, and reply text) streams in chronological order and is retained on
completed coordinator turns; tools are visible by default and thinking is hidden
by default. `/thinking` and `/show-thinking` toggle thinking visibility
immediately (even mid-turn), `/show-tools` toggles tool activity visibility
immediately, and **Interrupt** (or `/interrupt`) terminates an active
coordinator subprocess cleanly.

On a repository tab, **.env** opens an editor for the primary checkout. Values
are masked by default and can be revealed per row. Symphony clones the checkout
on first use and saves `repos/<owner>/<repo>/.env` atomically with mode `0600`.
Save adds `/.env` to `.git/info/exclude` and verifies Git ignores it. Symphony
rejects symlinks and files tracked in Git. Normal refreshes preserve the local
file. If `origin/main` starts tracking `.env`, Symphony refuses to reset over
the local file. Saving rewrites assignments as quoted values and supports
multiline values.

### Kubernetes commands

The coordinator's `kubectl` MCP tool takes `args` and optional `stdin` and
`reason`. Pass inline manifests with `-f -`. Each request, including a read,
opens an **Approve** / **Reject** card in the originating chat. The tool uses
the in-cluster Symphony identity. Commands without stdin or a namespace flag
receive `--namespace=default` before approval. With stdin, set
`metadata.namespace` on each object or pass `-n`. Namespace
objects are cluster-scoped. Validation checks the manifest's resource type
and target fields. The tool rejects protected namespace targets, RBAC resources,
service account token Secrets, all-namespace flags, credential overrides, and
file inputs including `--from-file` and `--from-env-file`.
Approvals expire after five minutes. Rejection or interruption releases the
waiter. Approved commands have a 60-second limit, and the card records the exit
code and redacted output, with each stream capped at 32 KiB and marked when
truncated. Cards are retained in memory for the last
eight commands per chat until Symphony restarts.

The composer status line shows the active Antigravity model, the session's
account name immediately to the right of the model name, context usage percentage,
its model group's 5-hour and weekly quota (polled from Code Assist `loadCodeAssist` /
`retrieveUserQuotaSummary`), and turn timing (highlighting active turns as larger,
bolder animated text while keeping completed timings compact and muted). The quota display suppresses
expired windows and snapshots that are two minutes old. Claude and GPT share their own
quota group. Animations stop under reduced motion. When the active group's
quota reaches `0%` or a turn fails with
a quota/rate-limit error, Symphony displays an alert banner with the reset
time, posts a one-shot chat notice, highlights `document.title`, optionally
fires one background browser `Notification`, and clears the alert automatically
once quota recovers or the account changes.
Each saved account runs in its own isolated Antigravity home directory sharing
the conversation `brain/` store, MCP config, and bundled coordinator skills, so
concurrent coordinators and escalations can run simultaneously across accounts
without blocking each other. Tier-2 Hydrogen escalation workers instead use
separate `.symphony-worker-accounts/<account_id|default>` homes containing only
the account's private OAuth token (`0600`), a worker-only shared `brain/` store,
and the worker reference skills. OpenCode also uses a separate home.
New coordinator sessions (including `/new`) alternate round-robin across saved
accounts and pin their assigned account to the session. Symphony rotates to the
next available saved account when a model group's five-hour or weekly allowance
is exhausted, tracking Gemini and partner-model allowances separately. Escalation
selection retains the 20% quota reserve. Each job can try each saved account at
most once. A quota failure with a saved conversation resumes that conversation on
the next account without replaying the original request; if no conversation was
saved, the failed request is surfaced normally. If every account is exhausted,
work stops with the existing quota alert. Quota errors without a known reset time
hold that account's model group for five minutes, unless a fresh quota check
confirms recovery.

The coordinator can manage per-repository quick prompt buttons above the
composer (`attach` or `send` mode) and display Mermaid diagrams in a dedicated
panel above chat (`render_diagram`, surfacing syntax/render errors inline).
Symphony injects the shared `agents/AGENTS.md` defaults before the active
repository's `AGENTS.md` on the first turn of a session or when either file
changes, keeping subsequent turns lean (and adding a one-shot reminder after
`/compact`).

The **Config** button opens a dialog for controlling Symphony execution, managing
**OpenCode Go** credentials and **Antigravity** authentication, and viewing a
read-only formatted Markdown copy of `agents/AGENTS.md` without starting a
coordinator turn:

- **Symphony Control:** **Pause Symphony** (styled yellow) holds new coordinator turns and new
  worker dispatches across all repositories while active work finishes, showing
  `draining` until active work completes and `paused` afterward. **Hard Stop
  Symphony** opens a confirmation modal listing every active coordinator turn,
  worker/escalation, publication, and CI wait across repositories (with Cancel
  focused before Hard Stop); confirming sets a persistent pause, cancels active
  coordinator and worker tasks and process groups, marks interrupted runs
  `parked` while preserving queued work, worktrees, and logs for recovery, and
  reports the stop outcome (including any failures) in Config. **Resume
  Symphony** explicitly releases the pause. Manual pauses and hard stops persist
  in SQLite `settings` across restarts.
- **Appearance:** Persists **Chat timestamps** (showing message timestamps in
  the chat pane) and **Theme** (`system`, `light`, or `dark`) in SQLite
  `settings` via `POST /api/config` (`action: "set_appearance"`).
- **Coordinator secrets:** Add, overwrite, or remove environment variables.
  Config returns their names. Values are injected into coordinator processes
  and stored in `home/.gemini/antigravity-cli/coordinator-env.json` (mode `0600`).
  Names use shell variable syntax. Symphony's internal names are reserved.
- **Custom MCP servers:** Save an object keyed by MCP server name. Reference
  coordinator variables with `${API_TOKEN}` syntax. The template is stored in
  `home/.gemini/antigravity-cli/custom-mcp-servers.json` (mode `0600`), and
  references expand only in the generated coordinator MCP config. Servers with
  missing references are disabled. The `symphony` and `linear` names are
  reserved. Changes apply to new coordinator turns.
- **OpenCode Go:** Stored in OpenCode's native PVC credential store under
  `worker-data/opencode/opencode.db` (mode `0600`, with read-only recognition of
  pre-migration `auth.json`), managed via `opencode auth --standalone` over
  stdin so unrelated provider integrations survive restarts. Startup never reads
  `OPENCODE_GO_API_KEY` from the environment. Mutations return `409` while a
  worker is active; when unconfigured, queued work waits without consuming
  attempts.
- **Antigravity:** **Add account** runs `agy` headless with
  `DBUS_SESSION_BUS_ADDRESS=unix:path=<home>/.no-dbus` so `agy` writes
  `$HOME/.gemini/antigravity-cli/antigravity-oauth-token` (mode `0600`) on the
  PVC with no D-Bus or keyring daemon. Adding an account surfaces the Google
  OAuth URL and an authorization-code paste form (both in Config and in the
  inline login banner); pasting the code completes sign-in and persists the
  refresh token across restarts. The existing login is saved automatically.
  Saved credentials, quota snapshots, and the active selection live in private
  `home/.gemini/antigravity-cli/symphony-accounts.json` (mode `0600`) on the PVC;
  custom display names live in SQLite `settings` (never in credential files),
  validate as trimmed non-empty unique names up to 40 characters, and fall back
  to the account email or ID when unset. Config lists saved accounts with their
  display names and quotas, supports selecting, renaming, **Add account** (in an
  isolated login directory), and **Remove active account** (refused only while
  that specific account has an active job). Adding, failing, timing out, or
  canceling a login preserves the other saved accounts. Login sessions expire
  after 60 seconds. Conversation IDs and chat history survive account changes.

- **Skills:** Lists every currently available coordinator skill (from the bundled
  skills, Clusterfork checkout, and installed home directory) with its name,
  description, and whether it is also exposed to workers.

Symphony links `agents/AGENTS.md` into `worker-config/opencode/AGENTS.md` so
OpenCode workers discover the shared defaults natively. The coordinator
discovers all bundled directories with a `SKILL.md`, preferring matching skills
from the Clusterfork checkout on the PVC and preserving directories added
directly to its home. Both worker tiers receive only the bundled `guaranine`
and `design-guide` reference skills. Missing, unreadable, or oversized shared
defaults prevent startup or appear as a viewer error.

Symphony omits coordinator secrets, coordinator MCP config and tools, Kubernetes
connection variables, and the primary checkout's `.env` from the worker launch
environment and worktrees. Both tiers share the application container and UID.
Symphony masks known values from the coordinator and repository stores in
execution logs, coordinator activity, and Kubernetes tool output. Values
shorter than four characters are excluded from masking.

## 2-tier workers, auto-escalation, and shipping

1. **Tier 1 (Flash):** Queued Linear `Todo` tasks default to
   OpenCode Go (`opencode-go/deepseek-v4.1-flash#max`) in a fresh Git worktree
   reset to `origin/main`. Both worker tiers have 30 minutes by default,
   45 minutes for 3-point issues, and 60 minutes for issues estimated at
   5 points or more. Workers receive
   Context7 (`https://mcp.context7.com/mcp`) and Exa (`https://mcp.exa.ai/mcp`)
   remote MCP servers via `OPENCODE_CONFIG_CONTENT`, while built-in `websearch`,
   `git push`, `gh pr create`, and subagents are denied. Worker environments
   strip GitHub, Linear, OpenAI, OpenCode Go API key, webhook secret, and
   internal Symphony bridge token variables. Targeted verification in
   `runs/<id>/checks.sh` is optional (run when present; omitted cleanly when no
   local checks apply).
2. **Tier 2 (Hydrogen):** An explicit Tier-2 assignment starts Hydrogen
   directly. If Flash reports `check_failed`, `worker_error`, or `blocked`,
   Symphony resets the worktree to `origin/main` or the reviewed preview revision
   for feedback, builds a compact failure receipt (`git diff --stat`
   + redacted `worker.log` tail + trigger), and runs one fresh headless
   `agy --model gemini-4-hydrogen-high` worker with secrets stripped. A Flash
   timeout parks the task and sends the coordinator its failure receipt and
   saved WIP details. An explicit retry on either tier can resume saved WIP
   with updated instructions. A Flash retry that escalates uses the same
   clean reset. Two quota checks apply to automatic escalation.
   - If Antigravity is signed out, has an active usage error, or a current 5-hour
     or weekly quota window has at most 20% remaining, auto-escalation is skipped
     and the task parks with the quota reason. The reserve check ignores quota
     snapshots two minutes old and windows past their reset time.
   - If OpenCode Go fails with a provider auth/quota/rate-limit error (401/429),
     Symphony sets `paused` and parks the task without wasting Antigravity
     escalation quota. Use `/continue` after resolving the provider issue.
3. **Auto-rebase push and CI:** When Tier 1 or Tier 2 passes, Symphony creates
   one squash commit. If `origin/main` advanced during the run, Symphony
   auto-rebases onto `origin/main` and re-runs optional `checks.sh` before
   pushing directly to `main`. It then waits for the exact revision's matching
   push-triggered GitHub Actions workflows (or finishes immediately if none
   match), marks Linear `Done`, and cleans up the
   worktree.
4. **Non-blocking `parked` branches:** If both tiers fail, auto-rebase hits a
   merge conflict, git push fails, or CI fails, Symphony pushes any unpushed WIP
   diff to `symphony/parked-<id>`, removes the pushed worktree, marks the task
   `phase='parked'`, posts the concrete error and branch in chat, and
   immediately releases the repository lock so the next queued task starts.
   Use `/retry <id>` to re-queue a parked task. Retried Linear issues can run
   while still `In Progress` in the same project, using the live title, plan,
   labels, and blockers. Use `/stats` to review recent
   Flash pass rates, Hydrogen escalation triggers, and parked counts. Closing
   the Linear issue (`Done`, `Canceled`, or `Duplicate`) automatically clears
   its stopped task and repository alert badge without `/retry`.

The container image installs `agy` (SHA512-verified from the official release
manifest), pinned `@opencode/cli`, `pnpm`, `mermaid`, a pinned SHA256-verified
`kubectl` on the tool's private PATH, and pinned SHA256-verified
`pixi` (caching into `worker-cache/` via `PIXI_CACHE_DIR` / `RATTLER_CACHE_DIR`
for ephemeral user-space worker dependencies), `conky-all` + `fontconfig` +
`fonts-noto-color-emoji` + `lua5.3` (with a build-time Conky Lua Cairo check),
standard CLI utilities (`jq`, `rg`, `sqlite3`, `tmux`, `gawk`, `patch`, `file`,
`zip`, `gh`), and pinned Python Playwright with managed Chromium under
`/opt/playwright-browsers` (launch with `--no-sandbox --disable-dev-shm-usage
--disable-gpu`). Worker prompts instruct headless container adaptation (skipping
host-only GUI/systemd steps and encouraging ephemeral `uv`/`pnpm`/`pixi` tools
while keeping `blocked.txt` fail-closed for missing root/Debian-only tooling or
credentials).

Symphony records attempts, startup, worker, verification, explicitly attributed
coordinator turns, publication, CI waiting, failures, completion, and restart
gaps in SQLite alongside `coordinator_turns` latency/status rows and
`token_usage` rows (never fabricating USD costs for subscription plans). On
startup, legacy database rows (`approving`/`approved` -> `queued`,
`review`/`blocked` -> `parked`) migrate cleanly, interrupted `working` tasks
park cleanly for `/retry`, and interrupted `publishing`/`ci`/`finishing` tasks
recover automatically.

### Visual previews

Use `/preview <prompt>` in chat or apply the exact `Preview` label to a Linear
issue. If the label arrives during a run, Symphony records a walkthrough of
the verified worktree before publishing a preview. It checks Linear again
just before a direct push. To use a pasted screenshot, ask the coordinator
to make the change and show you a walkthrough before merging. The coordinator
creates a `Todo` issue with `labels=["Preview"]` via `create_issue`. Symphony runs targeted `checks.sh`
with a 60-second timeout when present and asks the worker to record a 5–15 second
headless Playwright WebM against local files, fixtures, or a loopback-only
server. Projects without a locally runnable or mockable UI park with an
actionable blocker. The image ships Chromium and Playwright's FFmpeg. Symphony
serves each `runs/<id>/walkthrough.webm` with byte ranges, caps it at 12 MiB,
and retains the latest 30 recordings.

Each successful round pushes one commit with GitHub Actions' `[skip ci]` marker
to `symphony/preview-<id>`, removes its worktree, and waits in `preview`. The
repository lock is free, and the preview survives restarts without holding
up auto-updates. Watch in chat or use **Open preview** on the issue card to jump
to the walkthrough in the issue modal's Execution tab.
**Request changes** queues a fresh worker turn and checks that the remote
preview branch still matches the reviewed revision before starting. The new
walkthrough replaces the previous recording. You can also give the coordinator
preview feedback in chat.
**Approve & merge** queues the reviewed commit for rebase, optional checks, a
squash push to `main`, and GitHub Actions. Symphony deletes the preview branch
after verification, then marks the Linear issue `Done`. After a conflict or CI
failure during approval, `/retry <id>` starts on current `origin/main` and
replaces the preview. A retry after failed feedback resumes from the reviewed
preview branch. Use **Discard** in the walkthrough or **Discard preview** above
the composer for a parked ad hoc preview. Confirming the action or closing the
Linear issue deletes the preview branch and recording. Discarding an ad hoc
preview also removes its parked branch.

## Deploy on Guaranine

The `image` workflow (`workflow_run` after `test` succeeds on `main`) builds,
verifies, and publishes the image to GHCR asynchronously without holding
Symphony's push-CI repository lock. The main deployment uses a single restricted
pod (`runAsNonRoot`, UID `10001`, `readOnlyRootFilesystem: true`) and an OpenEBS
local PVC at `/data/symphony` (`HOME=/data/symphony/home`). A private Tailscale
Serve sidecar proxies the app's loopback listener (`127.0.0.1:8080`) over
tailnet HTTPS. A separate restricted userspace Tailscale gateway exposes only
an opaque Funnel route (`/webhooks/linear/<LINEAR_WEBHOOK_PATH_TOKEN>`,
stored in Kubernetes Secrets rather than manifests) to the Symphony Service on port 8082.

Create the namespace and provide these Kubernetes secrets:

| Secret | Required values |
| --- | --- |
| `symphony-api` | `LINEAR_API_KEY`, `GITHUB_TOKEN` with repository content and workflow write and Actions read access, `LINEAR_WEBHOOK_SECRET` matching the Linear webhook signing secret, and `LINEAR_WEBHOOK_PATH_TOKEN` (32+ URL-safe chars) |
| `symphony-tailnet` | Single-use, preauthorized auth key in `authkey` for `tag:guaranine-app-gateway` |
| `symphony-webhook-tailnet` | Single-use, preauthorized auth key in `authkey` for `tag:guaranine-webhook-gateway` |
| `symphony-webhook-serve` | Tailscale `serve.json` proxying only `/webhooks/linear/<LINEAR_WEBHOOK_PATH_TOKEN>` with Funnel enabled |

Store input files outside this checkout with mode 0600. The Antigravity OAuth
token (`home/.gemini/antigravity-cli/antigravity-oauth-token`), OpenCode Go
credentials (`worker-data/opencode/opencode.db`), and Tailscale node identities
live on their PVCs and persist across pod replacements; configure or rotate both
through the Config dialog rather than Kubernetes secrets.

```bash
kubectl apply -f symphony/kubernetes/namespace.yaml
kubectl apply -f symphony/kubernetes/rbac.yaml
kubectl apply -f symphony/kubernetes/storage-and-network.yaml
kubectl set image --local -f symphony/kubernetes/deployment.yaml \
  symphony=ghcr.io/kianbahasadri/symphony:FULL_COMMIT_SHA -o yaml | kubectl apply -f -
kubectl apply -f symphony/kubernetes/webhook-gateway.yaml
kubectl apply -f symphony/kubernetes/updater.yaml
kubectl -n symphony rollout status deployment/symphony
kubectl -n symphony rollout status deployment/symphony-webhook
```

`symphony/kubernetes/updater.yaml` installs an idle-aware `CronJob`
(`symphony-updater`, every two minutes) in a separate restricted pod with RBAC
limited to `get` and `patch` on `deployment/symphony`. When the published
`ghcr.io/kianbahasadri/symphony:main` digest changes, the updater checks
Symphony's internal read-only `/idle` endpoint on port 8081 and patches the
deployment to the pinned `@sha256:...` digest when an update is allowed and no
coordinator turn, queued
message, or active task (`working`, `publishing`, `ci`, `finishing`, plus
`finish_failed` while draining) is running. If `deployment/symphony` has zero
ready replicas while scaled up, the updater rolls forward even when `/idle` is
unreachable.

Enabling Kubernetes commands on an existing install requires a one-time
operator `kubectl apply` of `rbac.yaml`, `storage-and-network.yaml`, and the
updated `deployment.yaml`. Flux's `symphony-reconciler` is namespace-scoped and
excludes `Deployment/symphony`, so it cannot apply the cluster role, cluster
binding, or admission policy and does not update the Deployment. Apply the
admission policy and binding before starting the token-enabled pod. The
`symphony` service account has workload permissions. Its admission policy blocks
writes (including patches) to resources in `kube-system`, `kube-public`,
`kube-node-lease`, `symphony`, `kairos-operator`, `flux-system`, `monitoring`, and
`openebs` and to those Namespace objects. It also blocks weakening namespace
Pod Security enforcement and writing long-lived service account token Secrets.
Guaranine's Pod Security policy and workload service account permissions still
govern admitted workloads.

Each image bakes its source commit as `SYMPHONY_COMMIT`. Symphony checks GHCR
and GitHub Actions `main` builds (`test` / `image`) every 60 seconds, showing
the update banner with compare link and commit summary both while a newer image
is building (`building`) and once its GHCR `:main` digest publishes (`ready`).
When the pending update is allowed, **Hold work** / **Update** holds worker
dispatch and rejects new chat submissions while active work and already-queued
chat messages finish. Draining is available while the update is building or
ready and clears automatically if the build fails or no update remains pending.
**Cancel** restores dispatch immediately. Draining resets on restart. Browser
tabs automatically reload after detecting a newer server `version` once the
composer and modals are idle.

**Config → Updates** controls automatic updates and is on by default. With
automatic updates on, **Don't update** holds the pending release. With them
off, **Send update** allows the pending release when Symphony is idle. Click
the pressed button again to reverse the choice. Holding the release disables
**Hold work** / **Update** and resumes dispatch if work was held. The choice
resets when the pending release clears or Symphony restarts.

Kubernetes NetworkPolicy enforces default-deny in the namespace, allowing the
Symphony pod DNS, public TCP 443 egress, Kubernetes API egress on
`10.43.0.1:443` and tailnet TCP `6443`, port 8081 ingress from
`symphony-updater` and Guaranine Prometheus (`monitoring` namespace, scraping
`GET /metrics` in Prometheus 0.0.4 format including
`symphony_worker_escalations_total{repo,trigger}`,
`symphony_coordinator_rate_limit_remaining_percent{window}`, and explicit
`symphony_metric_available` indicators), and port 8082 ingress from
`symphony-webhook`. Linear webhooks require the opaque path token (returning
uniform `404` for unconfigured or unknown routes), `Content-Type: application/json`
without `Transfer-Encoding`, strict JSON constant parsing, `Linear-Signature`
(64-hex HMAC-SHA256 verified before JSON parsing), a 60-second timestamp window,
delivery replay deduplication, and sliding-window rate limiting (`60`/minute) before
waking the refresh loop.
[Deferred work](symphony-follow-ups.md) tracks ntfy alerts and hostname-level
egress.

## Phone voice intake (Android HTTP Shortcuts)

Symphony exposes a private Tailscale-only voice-capture endpoint at
`POST /api/intake` (loopback port `8080`, proxied only by the private Tailscale
Serve sidecar—never on the public Funnel gateway). It runs the same Linear
issue-creation agent (`symphony/linear-agent.md`, `symphony/linear-search.js`,
OpenCode Go `deepseek-v4.1-flash#max`, and Linear MCP) as desktop hold-`/` so
phone dictations match project discovery, deduplication, multi-issue splitting,
explicit priority/estimate assignment, `Backlog` default, recent-request
context, vocabulary hints, and clarifying follow-up questions even when the
laptop is asleep.

While an intake request is running, `Symphony.idle()` returns `false` so
`symphony-updater` waits before rolling the pod. On completion, Symphony
refreshes its Linear issue cache immediately and optionally sends a push
notification when `SYMPHONY_NTFY_URL` (and optional `SYMPHONY_NTFY_TOKEN`) is
configured.

### Android HTTP Shortcuts configuration

1. **Method & URL:** `POST https://symphony.<tailnet>.ts.net/api/intake`
2. **Headers:**
   - `Content-Type: application/json`
   - `X-Symphony: 1`
   - Optional: `Authorization: Bearer <SYMPHONY_INTAKE_TOKEN>` if `SYMPHONY_INTAKE_TOKEN` is set in Symphony's environment.
3. **Request body (Custom Text):**
   ```json
   {"text": "{voice_input}"}
   ```
   Create a **Text Input** variable named `voice_input` in HTTP Shortcuts (using
   the Android keyboard microphone or voice-input prompt) and bind the shortcut
   to a home-screen icon, Quick Settings tile, or side-button trigger. Optional
   fields: `project` (non-binding project hint), `sessionId`, and `question`
   (for replying when a previous call returned `status: "needs_reply"`).
4. **Response handling:** The endpoint returns JSON with `status`
   (`"completed"` or `"needs_reply"`), `summary`, `url` (first verified Linear
   issue/project link), `issues`, `sessionId`, and `question` (when clarification
   is needed). Display `$.summary` in a dialog/notification and open `$.url` on
   tap.
