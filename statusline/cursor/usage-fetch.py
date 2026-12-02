#!/usr/bin/env python3
"""Maintain ~/.cursor/.usage-cache.json with Cursor auto/api usage %.

Run in the background from statusline.sh on each render. Throttled by TTL.
"""
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import time
import urllib.request

HOME = Path.home()
CURSOR_HOME = Path(
    os.environ.get("CURSOR_HOME") or os.environ.get("ROTATE_CURSOR_DIR")
    or Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "cursor"
).expanduser()
API_BASE_URL = "https://api2.cursor.sh/aiserver.v1.DashboardService"
USER_AGENT = "cursor/3.7.21"
CACHE = HOME / ".cursor" / ".usage-cache.json"
LOCK = HOME / ".cursor" / ".usage-cache.lock"
TTL = int(os.environ.get("CURSOR_USAGE_TTL", "120"))


def conky_cache_paths():
    dirs = []
    env = os.environ.get("CONKY_CACHE_DIR") or os.environ.get("CLUSTERFORK_USAGE_CACHE_DIR")
    if env:
        dirs.append(Path(env).expanduser())
    dirs.extend([
        HOME / "conky-linear-HUP" / "cache",
        HOME / "live-wallpaper" / "conky-linear-HUP" / "cache",
    ])
    return [d / "cursor-usage.json" for d in dirs]


def read_cache():
    try:
        with open(CACHE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_cache(data):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE.with_name(f"{CACHE.name}.tmp.{os.getpid()}")
    try:
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, CACHE)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def fresh(cache):
    auto = (cache.get("auto") or {}).get("used_percentage")
    api = (cache.get("api") or {}).get("used_percentage")
    return (auto is not None or api is not None) and time.time() - cache.get("fetched_at", 0) < TTL


def selected_auth_path():
    configured = os.environ.get("CURSOR_AUTH_PATH", "").strip()
    if configured:
        return Path(configured).expanduser()
    return CURSOR_HOME / "auth.json"


def read_token(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    token = raw.get("accessToken", "")
    if not token:
        raise RuntimeError(f"no accessToken in {path}")
    return token


def fetch_usage(token):
    req = urllib.request.Request(
        f"{API_BASE_URL}/GetCurrentPeriodUsage",
        data=b"{}",
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    plan_usage = payload.get("planUsage") or {}
    out = {}
    if plan_usage.get("autoPercentUsed") is not None:
        out["auto"] = {"used_percentage": float(plan_usage["autoPercentUsed"])}
    if plan_usage.get("apiPercentUsed") is not None:
        out["api"] = {"used_percentage": float(plan_usage["apiPercentUsed"])}
    return out


def harvest_from_conky_cache():
    cache_path = next((p for p in conky_cache_paths() if p.is_file()), None)
    if cache_path is None:
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    updated = raw.get("updatedAt")
    if not isinstance(updated, str) or not updated:
        return {}
    try:
        ts = datetime.fromisoformat(updated.replace("Z", "+00:00")).timestamp()
        if time.time() - ts > TTL:
            return {}
    except ValueError:
        return {}

    accounts = raw.get("accounts") or []
    selected = next((a for a in accounts if a.get("isSelected")), accounts[0] if accounts else None)
    if not selected or not selected.get("ok"):
        return {}

    out = {}
    for window in selected.get("windows") or []:
        label = window.get("label")
        pct = window.get("usedPercent")
        if label in ("auto", "api") and pct is not None:
            out[label] = {"used_percentage": float(pct)}
    return out


def main():
    if fresh(read_cache()):
        return

    try:
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        lock = open(LOCK, "w")
    except OSError:
        return

    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return

        try:
            if fresh(read_cache()):
                return

            harvested = harvest_from_conky_cache()
            if harvested:
                harvested["fetched_at"] = int(time.time())
                harvested["source"] = "conky-cache"
                write_cache(harvested)
                return

            token = read_token(selected_auth_path())
            data = fetch_usage(token)
            if data:
                data["fetched_at"] = int(time.time())
                data["source"] = "api"
                write_cache(data)
        except Exception:
            pass


if __name__ == "__main__":
    main()
