---
name: linear
description: Reference for Kian's Linear workspace, issue conventions, MCP access, Hex dictation capture, and Symphony integration. Use when creating, triaging, updating, or querying Linear issues or projects, or when invoked with /linear.
---

# Linear Reference

Linear is Kian's issue tracker across personal and software projects. All
projects live under the `Kian` team (issue prefix `KIAN-`). Use this reference
instead of rediscovering workflow states, scales, or Symphony automation from
code.

## Team, workflow states, and issue metadata

- **Team:** `Kian` (key `KIAN`).
- **Workflow states:**
  - `Unsure` (`backlog`) — rough or unscoped ideas.
  - `Backlog` (`backlog`) — **default state for all new issues** unless Kian explicitly asks for another state.
  - `Todo` (`unstarted`) — **triggers automatic Symphony worker dispatch** for enrolled repositories. Never create or move an issue into `Todo` unless explicitly requested.
  - `In Progress` (`started`) — actively being worked on; Symphony moves `Todo` issues here automatically when a worker starts.
  - `Done` (`completed`) — finished and verified; Symphony marks issues `Done` after push and CI pass.
  - `Canceled` (`canceled`) — dropped work.
  - `Duplicate` (`duplicate`) — set by passing `duplicateOf` alone on `save_issue` (do **not** pass `state: "Duplicate"` in the same call; Linear transitions the state automatically once the duplicate relation exists).
- **Priority (always set explicitly on new issues and follow-ups):** `1` Urgent, `2` High, `3` Medium, `4` Low. Preserve any priority Kian specifies.
- **Estimate (always set explicitly on new issues and follow-ups):** Fibonacci scale (`1`, `2`, `3`, `5`, `8`). Preserve any estimate Kian specifies; if another team is ever added, check its configured scale first.
- **Labels:** Standard software labels are `Bug`, `Feature`, and `Improvement`; some projects also use single-select component groups (for example `LSS Component` and `K.L.E.V.E.R.`) or coursework labels (`Attendance`, `Homework`, `Assessment`). Check `list_issue_labels` when needed. Legacy `clusterfork: *` labels are unused by current Symphony and should not be applied.
- **Dependencies:** Link prerequisites with real `blockedBy` / `blocks` relations (not just prose mentions) and verify with `includeRelations: true` after editing.

## MCP access

- **Local coding agents** (Claude Code, Codex, Cursor, Command Code, Antigravity CLI, OpenCode): Clusterfork's MCP roster (`agents/mcp-servers.json`) enables the `linear` server (`https://mcp.linear.app/mcp`, bearer `$LINEAR_API_KEY` when set). Use `list_projects`, `get_project`, `list_issues`, `get_issue`, `save_issue`, `save_comment`, `list_issue_statuses`, `list_issue_labels`, and `extract_images`.
- **Symphony coordinator** (in-cluster): uses the official `linear` MCP server (`https://mcp.linear.app/mcp`, bearer `$LINEAR_API_KEY`) for reading/searching issues, projects, milestones, labels, comments, relations, and editing issue fields. It uses the Symphony-coupled `symphony` MCP tools for queue and workflow mutations (`list_repos`, `create_issue`, `set_issue_state`, `set_plan`, `enqueue_task`, `worker_status`, `retry_task`, repo buttons, and `render_diagram`). For mutations the MCP server does not expose (such as updating or deleting a project external link via `entityExternalLinkUpdate`), fall back to `https://api.linear.app/graphql` with `$LINEAR_API_KEY`; never print or log the token.

## Symphony integration

- **Project enrollment:** A Linear project is enrolled in Symphony when it links a GitHub repository URL (`https://github.com/<owner>/<repo>`) in its external links or description. Paused Linear projects collapse into Symphony's Paused chip section.
- **Sync path:** Linear webhooks (`symphony-webhook`) trigger near-instant refreshes alongside Symphony's background poller.
- **Zero-ceremony `Todo` dispatch:** Moving any enrolled issue to `Todo` automatically queues a Tier-1 DeepSeek-V4.1-Flash worker (auto-escalating to Tier-2 Gemini 4 Hydrogen High on failure/timeout), auto-rebases onto `origin/main`, waits for matching push CI, and marks the issue `Done`. Failures push WIP to `symphony/parked-<id>` and park the task for `/retry`.
- **Optional `## Proposed Plan`:** If an issue description includes a `## Proposed Plan` section, Symphony passes that section as the worker plan; otherwise it passes the issue title and full description directly.

## Hex dictation capture

- On Kian's Linux desktop, double-tapping numpad `/` opens the Hex Linear capture flow (`hex-linear-issue.service`, instructions in `hex/linear-agent.md`).
- Hex transcribes dictation (or accepts typed follow-ups and pasted screenshots), resolves the target project from descriptions, deduplicates against open issues, sets priority/estimate/labels/due dates/blocking relations, uploads pasted screenshots via `prepare_file_upload`, and posts a GNOME notification with a direct Linear link.
- Local capture logs and state live under `~/.local/state/hex/linear/`.
