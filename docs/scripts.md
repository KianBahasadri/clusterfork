# Scripts

`scripts/` utilities use stdlib. [Installation](installation.md) copies rotation
and codeview.

## Account rotation

`scripts/rotate_auth.py` is the CLI entry point; [Auth Rotation](auth-rotation.md)
owns flags/storage/container sharing.

```bash
python3 scripts/rotate_auth.py claude --list
python3 scripts/rotate_auth.py codex --help
```

## Installer hook trust

Installer-only `scripts/codex_hook_trust.py` hashes normalized command/type/async/
timeout (upstream default 600 seconds) and formats `hooks.state`. [Installation](installation.md#replacement-and-preservation)
owns writes; this helper is not installed as a user command.
