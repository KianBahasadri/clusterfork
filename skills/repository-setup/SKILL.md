---
name: repository-setup
description: >
  Audit and bring a repository up to Kian's setup standards with a repeatable
  health check covering AGENTS.md, the CLAUDE.md symlink, topic-split docs/,
  and Linear project enrollment for Symphony. Reads all non-ignored files,
  reconciles baseline rules without clobbering repo-specific policies, checks
  doc staleness against git history, and ensures the GitHub repo is linked in
  Linear. Use when asked for "repository setup", "repo setup", "setup repo",
  "check repo health", "generate docs", "update docs", "regenerate docs", or
  "/repository-setup".
---

# Repository Setup

## Purpose

Audit any repository — fresh or existing — and bring it up to Kian's current
setup standards: slim `AGENTS.md` with baseline rules, the `CLAUDE.md` symlink,
after-the-fact topic-split `docs/`, and Linear project enrollment for Symphony.
Re-running this skill is an idempotent health check: it refreshes drifted parts
without clobbering repository-specific rules or accurate docs.

Test backfilling and GitHub Actions CI scaffolding are out of scope here; use
`skills/create-github-action-tests/SKILL.md` (`/create-github-action-tests`)
for those.

## Instructions

1. **Audit current state & safety gate.** Inspect the repo root for
   `AGENTS.md`, `CLAUDE.md`, and `docs/`, and inspect the git remote
   (`git remote get-url origin`).
   - Proceed automatically when nothing blocks a safe update:
     - none of `AGENTS.md`, `CLAUDE.md`, or `docs/` exist (fresh repo), or
     - existing `docs/README.md` carries this skill's generated-docs markers
       (the AI-generated `Notes` section and/or the `_Generated from commit ..._`
       stamp from step 6) and `CLAUDE.md` is absent or already a symlink.
   - Otherwise, potentially hand-written files exist (for example, a
     regular-file `CLAUDE.md`, or `AGENTS.md`/`docs/` without generated
     markers in `docs/README.md`). Stop, present a brief summary listing each
     existing file with a one-line note on what it contains, and ask the user
     how to proceed (reconcile/overwrite, back up first, replace `CLAUDE.md`
     with a symlink, cancel, etc.). Wait for their response before modifying
     any of those files.

2. **Read all non-ignored files.** Read every file listed by
   `git ls-files -co --exclude-standard` — code, shell scripts, config files,
   existing docs, `AGENTS.md`, and `README.md`. Do not skip files and do not
   assume content from filenames. Never read gitignored files (`.env`, saved
   credentials, local state), and never emit secrets, credentials, or token
   values into `AGENTS.md`, `docs/`, or Linear.

3. **Check & enroll Linear project (idempotent).** Follow
   `skills/linear/SKILL.md` conventions: team `Kian` (`KIAN`) and the official
   `linear` MCP (`list_projects`, `get_project(includeResources=True)`,
   `save_project`).
   - Normalize `origin` (`git remote get-url origin`) to
     `https://github.com/<owner>/<repo>` (handling `git@github.com:...`,
     `ssh://git@github.com/...`, and HTTPS URLs with or without `.git`). If
     there is no `origin` or it is not a GitHub remote, note that in the final
     summary rather than inventing a URL.
   - Check whether a Linear project under team `Kian` already exists for this
     repository by matching the normalized GitHub repo URL in project external
     links or description, or by repository name (call
     `get_project(id=..., includeResources=True)` when checking links on
     candidate projects).
   - If missing, create the project with `save_project` (`addTeams: ["Kian"]`,
     a clear project name, a concise plain-English summary/description, and
     `links: [{url: "https://github.com/<owner>/<repo>", title: "GitHub Repository"}]`)
     so Symphony auto-enrolls it.
   - If it already exists, verify its GitHub repository link is attached. If
     missing from external links, read existing links via
     `get_project(id=..., includeResources=True)` and pass the existing links
     plus `{url: "https://github.com/<owner>/<repo>", title: "GitHub Repository"}`
     to `save_project(id=..., links=[...])` without removing existing links or
     clobbering custom project metadata.
   - If the `linear` MCP server is unavailable in the active session, report
     that clearly in the end-of-run summary rather than failing silently.

4. **Reconcile `AGENTS.md` against the latest baseline.** Keep `AGENTS.md` slim:
   a one-sentence project summary, `## Rules`, and
   `## Documentation (read/write)`. Keep domain and implementation detail out
   of `AGENTS.md` — it lives under `docs/`.

   Always place the latest verbatim baseline rules (**KISS**, **Fail fast**,
   **Trusted supply chain**, and all their subrules below) first under
   `## Rules` and give them priority over other repo rules. On re-runs, update
   any drifted baseline wording and add any newly introduced baseline rules
   from this skill while preserving all existing repository-specific rules
   under `## Rules`. Keep `## Documentation (read/write)` aligned with the
   wording below (referencing `repository-setup`) while preserving existing
   repository-specific pointers in that section (such as local validation doc
   links).

   ```markdown
   # AGENTS.md

   <one sentence: what this project is>

   ## Rules

   - **Keep this repo KISS as fuck: stupid easy to use and boring to maintain. Complexity alone is enough to veto an idea.**
     - **Push back before coding:** If a requested feature introduces disproportionate architectural complexity or state, flag it and propose the simplest viable alternative before writing code.
     - **No legacy support:** Replace old behavior cleanly—never keep fallback paths, shims, or backwards-compatibility layers. If compatibility is actually needed, ask me first.
     - **Prefer stdlib and existing dependencies:** Do not introduce a new package for something solvable in under 50 lines of straightforward code.
     - **Flat and explicit over clever:** Use plain functions, direct control flow, and concrete types. Do not create wrappers, factories, or interfaces that only have one implementation.
     - **No speculative extensibility:** Do not add config flags, plugin hooks, or abstraction layers for hypothetical future use cases.
   - **Fail fast—never ship time-wasting hangs, silent stalls, or unbounded waits.**
     - **Bound every external call and test:** Always set explicit timeouts on subprocesses, HTTP/network calls, locks, and test runners so broken code fails in seconds instead of hanging silently.
     - **Clean up background timers and loops:** In tests, stubs, and app code, stop or mock polling loops, intervals, child processes, and servers so nothing keeps a process alive past completion.
     - **Surface stalls early:** Never wait indefinitely on a background command or job without a timeout or progress check; if something takes far longer than expected, inspect and kill it rather than letting it burn time.
   - **Trusted supply chain only—never download or execute unvetted third-party code on this machine or in our trusted environments.**
     - **Allowed sources:** Only pull Docker images, GitHub repositories, binaries, scripts, plugins, and packages (npm, Python/PyPI, etc.) published by a reputable, accountable company (e.g., Google, Cloudflare, Microsoft, Anthropic) or an established governance foundation/cooperative (e.g., CNCF, Linux Foundation, Apache, Python Software Foundation, Mozilla).
     - **No indie or unbacked third-party code:** Do not install, clone to execute, or pull containers, repos, or packages from individual or indie developers—even open-source projects—unless backed by an accountable company or major foundation, or explicitly approved by the user.
     - **Ask before making exceptions:** If a task requires code, a package, a binary, or a container outside these trusted sources, stop and ask the user rather than downloading or executing it.
   - <repository-specific working policy>

   ## Documentation (read/write)

   - **Read first:** For how this repo works, start at `docs/README.md`, then
     open only the topic files you need. Do not re-derive behavior from
     filenames alone when a doc covers it.
   - **Before non-trivial changes:** Check the relevant doc so you match
     existing patterns.
   - **After behavior changes:** Update the **one** topic file under `docs/`
     that owns that fact. Do not copy the same detail into AGENTS.md,
     README.md, or multiple docs.
   - **Regenerate vs patch:** `docs/README.md` records the commit it was
     generated from; `git diff <sha>..HEAD --stat` shows what changed since.
     Prefer the `repository-setup` skill when docs are broadly stale or many
     topics shifted; for small, targeted edits, patch the single topic file
     (and `docs/README.md` if you add/remove a topic).
   - `CLAUDE.md` is a symlink to this file.

   Do not put implementation detail in this file — it lives under `docs/`.
   ```

   Replace `<one sentence: what this project is>` with a single accurate
   sentence from what you read (or preserve an accurate existing one-liner).
   When initializing a repo without existing rules, populate `## Rules` with
   concise policies from existing repo instructions or explicit user
   requirements; do not invent policies or copy another project's rules.

5. **Verify `CLAUDE.md` symlink.** Ensure `CLAUDE.md → AGENTS.md` exists as a
   relative symlink at the repo root (`ln -sfn AGENTS.md CLAUDE.md`) so Claude
   Code picks up the same instructions. If `CLAUDE.md` is already a symlink
   pointing elsewhere, repoint it to `AGENTS.md`. Never replace a regular-file
   `CLAUDE.md` unless the user approved that in step 1.

6. **Audit & refresh `docs/`.**
   - If `docs/README.md` exists with a generation stamp
     (`_Generated from commit \`<short-sha>\` on <YYYY-MM-DD>.\_`), inspect
     `git diff <sha>..HEAD --stat` alongside the actual source files to detect
     drift.
   - Maintain one topic per file under `docs/`. Docs must be after-the-fact and
     implementation-accurate (not design-accurate). Information must not be
     repeated across files: if a detail belongs to two topics, pick the better
     fit and link from the other file. Give experiments, dead-ends, and
     reverted features their own doc files.
   - Keep each doc file under ~400 lines. Agents open only the topic files they
     need, so oversized files eat context or get skipped. Past ~400 lines,
     split by sub-topic and list each part in `docs/README.md`.
   - Avoid unnecessary churn: leave accurate topic docs untouched on re-runs
     and update only what drifted or is missing.
   - Keep `docs/README.md` healthy:
     - **Index:** list every doc file with a short em-dash description.
     - **Generation stamp:** on its own line below the index:

       ```markdown
       _Generated from commit `<short-sha>` on <YYYY-MM-DD>._
       ```

       Use `git rev-parse --short HEAD` and today's date (`YYYY-MM-DD`). Update
       this stamp when docs are generated or refreshed so
       `git diff <sha>..HEAD --stat` remains an accurate staleness signal.
     - **Notes section:** if `docs/README.md` already has a `Notes` section,
       preserve it verbatim unless any baseline invariant below is missing;
       otherwise write one explaining:
       - Docs are AI-generated, after-the-fact, implementation-accurate not
         design-accurate.
       - Information should not be repeated anywhere else; each topic lives in
         exactly one file.
       - Experiments and dead-ends should get their own doc files.
       - Keep each doc file under ~400 lines; past that, split by sub-topic and
         list each part in this README.

7. **Report end-of-run health summary.** Conclude with three concise buckets:
   - **Already healthy** — checks and files that already met standards with no
     changes needed.
   - **Updated** — files, symlinks, docs, or Linear project records/links
     created or updated.
   - **Needs attention / decision** — missing GitHub remote, unavailable Linear
     MCP server, unapproved hand-written files, or remaining manual follow-ups.

## Notes

- Re-running this skill is an idempotent health check and reconciliation, not an
  append — the same repo state should produce equivalent output without
  unnecessary churn.
- `AGENTS.md` holds repository-specific working rules and process rules for
  reading/writing docs; topic facts live only under `docs/`. Do not grow
  `AGENTS.md` into a second docs tree.
