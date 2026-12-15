# AGENTS.md

Clusterfork is a dotfile-style config installer for multiple AI coding agents.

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
- **Commit and push every repository change** after running the relevant checks. Apply configuration updates with this repository's installer after pushing.
- **Issue metadata:** Set an explicit priority and an estimate from the team's configured scale when creating Linear issues, including follow-ups. Preserve any values supplied by the user.
- **Skill scope:** When asked to modify a skill, always mean the skills in this repo (`skills/`) — never the installed/global skills under `~/.claude/skills/`, `~/.codex/skills/`, or similar.
- **Official plugins and MCPs only:** Never install or configure third-party plugins or MCP servers—only official first-party plugins/MCPs, with `context7` as the sole third-party exception.
- **Never commit personal data or real transcripts:** This is a public repository—never commit real dictation transcripts, audio recordings, history excerpts, personal messages, coursework, or lightly adapted/anonymized versions of them into code, prompts, docs, tests, or eval fixtures. Always author 100% synthetic examples from scratch.
- **Model provider preference:** For non-latency-critical work, prefer Antigravity (`agy`, covered by subscription) first, then Google AI Studio (`GEMINI_API_KEY`) when `agy --print` isn't suitable (e.g., high-frequency background daemons that would spam saved conversations or need no CLI startup overhead); reserve OpenRouter for latency-sensitive paths or when a non-Gemini model is specifically needed.

## Documentation (read/write)

- **Read first:** For how this repo works, start at `docs/README.md`, then open only the topic files you need. Do not re-derive behavior from filenames alone when a doc covers it.
- **Local Python and validation:** Read [docs/conventions.md](docs/conventions.md) before running Python commands or checks.
- **Before non-trivial changes:** Check the relevant doc so you match existing patterns.
- **After material repository behavior changes:** Update the **one** topic file under `docs/` that owns that fact. Do not copy the same detail into AGENTS.md, README.md, or multiple docs.
- **Skill documentation boundary:** A skill's own `skills/<name>/SKILL.md` is canonical for its detailed rules and examples. Keep `docs/skills.md` to stable summaries of each skill's purpose, scope, discovery, installation, and invocation. Do not update it for routine instruction wording, component rules, example copy, or reference-asset presentation changes.
- **Regenerate vs patch:** Prefer the `repository-setup` skill when docs are broadly stale or many topics shifted; for small, targeted edits, patch the single topic file (and `docs/README.md` if you add/remove a topic).
- `CLAUDE.md` is a symlink to this file.

Do not put implementation detail in this file — it lives in the owning topic under `docs/` or in the relevant skill file.
