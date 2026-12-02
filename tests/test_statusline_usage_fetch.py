"""Regression tests for Claude and Cursor statusline usage fetchers."""

from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ClaudeUsageFetchTests(unittest.TestCase):
    def test_harvest_creates_parent_uses_lock_and_writes_cache(self):
        mod = _load_module("claude_usage_fetch", REPO_ROOT / "statusline/claude/usage-fetch.py")
        with tempfile.TemporaryDirectory() as tmp:
            claude_dir = Path(tmp) / ".claude"
            cache = claude_dir / ".usage-cache.json"
            lock = claude_dir / ".usage-cache.lock"
            payload = json.dumps({
                "rate_limits": {
                    "five_hour": {"used_percentage": 42, "resets_at": 1700000000},
                    "seven_day": {"used_percentage": 15, "resets_at": 1700500000},
                }
            })

            with (
                patch.object(mod, "CACHE", str(cache)),
                patch.object(mod, "LOCK", str(lock)),
                patch.object(mod, "read_stdin_json", return_value=json.loads(payload)),
            ):
                mod.main()

            self.assertTrue(cache.is_file())
            data = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(data["source"], "statusline")
            self.assertEqual(data["five_hour"]["used_percentage"], 42.0)
            self.assertFalse(any(p.name.startswith(".usage-cache.json.tmp") for p in claude_dir.iterdir()))

            # While LOCK is held exclusively by another process, harvest exits cleanly without clobbering.
            cache.write_text(json.dumps({"source": "existing", "five_hour": {"used_percentage": 10.0}}), encoding="utf-8")
            with open(lock, "w", encoding="utf-8") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    with (
                        patch.object(mod, "CACHE", str(cache)),
                        patch.object(mod, "LOCK", str(lock)),
                        patch.object(mod, "read_stdin_json", return_value=json.loads(payload)),
                    ):
                        mod.main()
                finally:
                    fcntl.flock(held, fcntl.LOCK_UN)
            after = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(after["source"], "existing")


class CursorUsageFetchTests(unittest.TestCase):
    def test_harvests_conky_cache_from_env_and_creates_missing_cursor_dir(self):
        mod = _load_module("cursor_usage_fetch", REPO_ROOT / "statusline/cursor/usage-fetch.py")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conky_dir = root / "custom-conky-cache"
            conky_dir.mkdir()
            now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            (conky_dir / "cursor-usage.json").write_text(
                json.dumps({
                    "updatedAt": now_iso,
                    "accounts": [{
                        "isSelected": True,
                        "ok": True,
                        "windows": [
                            {"label": "auto", "usedPercent": 33.5},
                            {"label": "api", "usedPercent": 12.0},
                        ],
                    }],
                }),
                encoding="utf-8",
            )
            cursor_dir = root / "missing-cursor-dir"
            cache = cursor_dir / ".usage-cache.json"
            lock = cursor_dir / ".usage-cache.lock"

            with (
                patch.object(mod, "HOME", root),
                patch.object(mod, "CACHE", cache),
                patch.object(mod, "LOCK", lock),
                patch.dict(os.environ, {"CONKY_CACHE_DIR": str(conky_dir)}, clear=False),
            ):
                mod.main()

            self.assertTrue(cache.is_file())
            data = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(data["source"], "conky-cache")
            self.assertEqual(data["auto"]["used_percentage"], 33.5)
            self.assertEqual(data["api"]["used_percentage"], 12.0)

    def test_conky_cache_paths_honor_env_then_standard_locations(self):
        mod = _load_module("cursor_usage_fetch_paths", REPO_ROOT / "statusline/cursor/usage-fetch.py")
        fake_home = Path("/tmp/fake-home")
        with (
            patch.object(mod, "HOME", fake_home),
            patch.dict(
                os.environ,
                {"CONKY_CACHE_DIR": "", "CLUSTERFORK_USAGE_CACHE_DIR": "/tmp/cf-cache"},
                clear=False,
            ),
        ):
            self.assertEqual(
                mod.conky_cache_paths(),
                [
                    Path("/tmp/cf-cache/cursor-usage.json"),
                    fake_home / "conky-linear-HUP/cache/cursor-usage.json",
                    fake_home / "live-wallpaper/conky-linear-HUP/cache/cursor-usage.json",
                ],
            )


if __name__ == "__main__":
    unittest.main()
