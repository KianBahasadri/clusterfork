"""Repository scanners for codeview: git history, file snapshot, dep manifests.

All functions take the resolved repo root and return plain JSON-ready dicts.
Stdlib + git plumbing only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

from codeview import cachestore, metrics

CODEVIEW_DIR_NAME = ".codeview"
SCAN_SCHEMA_VERSION = 3
_FILE_METRICS_CACHE_VERSION = f"{SCAN_SCHEMA_VERSION}.1"
MAX_CHURN_FILES = 200

# Excluded from the LOC snapshot by suffix or directory component.
EXCLUDE_SUFFIXES = (
    ".min.js", ".min.css", ".map", ".lock", "-lock.json", ".sum", ".svg",
)
EXCLUDE_DIR_NAMES = {"node_modules", "vendor", "dist", "build", "__pycache__"}

LANG_BY_EXT = {
    ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript",
    ".tsx": "TypeScript", ".jsx": "JavaScript", ".sh": "Shell",
    ".bash": "Shell", ".rs": "Rust", ".go": "Go", ".c": "C", ".h": "C",
    ".cpp": "C++", ".hpp": "C++", ".cc": "C++", ".md": "Markdown",
    ".json": "JSON", ".toml": "TOML", ".yaml": "YAML", ".yml": "YAML",
    ".html": "HTML", ".css": "CSS", ".sql": "SQL", ".rb": "Ruby",
    ".java": "Java", ".kt": "Kotlin", ".swift": "Swift", ".php": "PHP",
    ".vim": "Vim script", ".lua": "Lua",
}

# Files above this size are byte-counted only; line counts stay None.
MAX_LINE_COUNT_BYTES = 8 * 1024 * 1024

MAX_LOCK_ENTRIES = 500


GIT_TIMEOUT = 30.0


def git(args: list[str], repo: Path, timeout: float = GIT_TIMEOUT) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=True, timeout=timeout,
    ).stdout


def try_git(args: list[str], repo: Path, timeout: float = GIT_TIMEOUT) -> str | None:
    try:
        return git(args, repo, timeout=timeout)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
        return None


def repo_root(start_dir: Path) -> Path | None:
    """Resolve via rev-parse so running from subdirs/worktrees works."""
    out = try_git(["rev-parse", "--show-toplevel"], start_dir)
    return None if out is None else Path(out.strip()).resolve()


class RepoShape:
    """Per-repo scan options captured at boot from CLI flags."""

    def __init__(self, max_commits: int = 1000) -> None:
        self.max_commits = max_commits

    def as_dict(self) -> dict:
        return {
            "max_commits": self.max_commits,
            "schema_version": SCAN_SCHEMA_VERSION,
        }


# ------------------------------------------------------------------- meta --

def scan_meta(repo: Path, shape: RepoShape) -> dict:
    head = try_git(["rev-parse", "HEAD"], repo)
    branch = try_git(["rev-parse", "--abbrev-ref", "HEAD"], repo)
    dirty = try_git(["status", "--porcelain=v1"], repo) or ""
    dirty_hash = hashlib.sha256(dirty.encode("utf-8")).hexdigest()[:16]
    return {
        "repo_name": repo.name or str(repo),
        "head": head.strip() if head else None,
        "short_head": head[:8].strip() if head else None,
        # rev-parse prints "HEAD" when detached; empty means no commits yet.
        "branch": (branch or "").strip() or None,
        "detached": (branch or "").strip() == "HEAD",
        "empty_repo": not bool(head),
        "dirty": bool(dirty),
        "dirty_hash": dirty_hash,
        "shape": shape.as_dict(),
        "scanned_at_iso": _now_iso(),
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------- history --

_NUMSTAT_RENAME_BRACE_RE = re.compile(r"\{[^{}]* => ([^{}]*)\}")


def _numstat_destination(path: str) -> str:
    """Normalize git's compact rename notation to the destination path."""
    if " => " not in path:
        return path
    normalized, substitutions = _NUMSTAT_RENAME_BRACE_RE.subn(
        lambda match: match.group(1), path)
    if substitutions:
        return normalized.replace("//", "/").lstrip("/")
    return path.split(" => ", 1)[1]


def _record_churn(
    table: dict[str, dict],
    key_field: str,
    key: str,
    additions: int,
    deletions: int,
    changed: int,
    date: str,
) -> None:
    row = table.setdefault(key, {
        key_field: key, "additions": 0, "deletions": 0,
        "churn": 0, "commits": 0, "last_date": None,
    })
    row["additions"] += additions
    row["deletions"] += deletions
    row["churn"] += changed
    row["last_date"] = date


def scan_history(repo: Path, shape: RepoShape) -> dict:
    """Cumulative LOC-over-time from `git log --numstat`.

    Per commit: net added-removed delta overall and per top-level dir.
    Churn aggregates additions + deletions by file and top-level directory
    over the same bounded commit window.
    Cumulative totals are prefix sums the UI derives; binary entries
    (`-\t-\t`) are skipped.
    """
    raw = try_git(
        ["log", "--reverse", "--numstat", "--no-color",
         "--format=%x01%H%x09%cI%x09%s", f"-{shape.max_commits}"],
        repo,
    )
    commits: list[dict] = []
    all_dirs: set[str] = set()
    churn_files: dict[str, dict] = {}
    churn_dirs: dict[str, dict] = {}
    total = 0
    for chunk in (raw or "").split("\x01"):
        if not chunk.strip():
            continue
        lines = chunk.splitlines()
        head_parts = lines[0].split("\t", 2)
        if len(head_parts) < 3:
            continue
        sha, date, subject = head_parts
        delta = 0
        chunk_dirs: dict[str, int] = {}
        touched_files: set[str] = set()
        touched_dirs: set[str] = set()
        for line in lines[1:]:
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            add_s, del_s, path = parts
            path = _numstat_destination(path)
            if add_s == "-" or del_s == "-" or not path:
                continue
            try:
                additions, deletions = int(add_s), int(del_s)
            except ValueError:
                continue
            d = additions - deletions
            delta += d
            # Root-level files have no dir; bucket them under "(root)".
            top = path.split("/", 1)[0] if "/" in path else "(root)"
            chunk_dirs[top] = chunk_dirs.get(top, 0) + d

            if _excluded(path):
                continue
            changed = additions + deletions
            if changed == 0:
                continue
            _record_churn(churn_files, "path", path, additions, deletions, changed, date)
            touched_files.add(path)
            _record_churn(churn_dirs, "name", top, additions, deletions, changed, date)
            touched_dirs.add(top)
        for path in touched_files:
            churn_files[path]["commits"] += 1
        for name in touched_dirs:
            churn_dirs[name]["commits"] += 1
        total += delta
        all_dirs.update(chunk_dirs)
        commits.append({
            "sha": sha, "date": date, "subject": subject,
            "delta": delta, "total": total, "dirs": chunk_dirs,
        })
    file_rows = sorted(
        churn_files.values(),
        key=lambda row: (-row["churn"], -row["commits"], row["path"]),
    )
    dir_rows = sorted(
        churn_dirs.values(),
        key=lambda row: (-row["churn"], -row["commits"], row["name"]),
    )
    return {
        "commits": commits,
        "dirs": sorted(all_dirs),
        "max_commits": shape.max_commits,
        "truncated": len(commits) >= shape.max_commits,
        "churn": {
            "total": sum(row["churn"] for row in file_rows),
            "file_count": len(file_rows),
            "files": file_rows[:MAX_CHURN_FILES],
            "dirs": dir_rows,
        },
    }


# ----------------------------------------------------------------- files --

def _excluded(path: str) -> bool:
    parts = path.split("/")
    if any(p in EXCLUDE_DIR_NAMES or p == CODEVIEW_DIR_NAME for p in parts[:-1]):
        return True
    return parts[-1].endswith(EXCLUDE_SUFFIXES)


def _read_source(path: Path, size: int | None = None) -> tuple[str | None, bool, int | None]:
    """Read an analyzable UTF-8-ish file once, returning text/binary/bytes."""
    if size is None:
        try:
            size = path.stat().st_size
        except OSError:
            return None, False, None
    if size > MAX_LINE_COUNT_BYTES:
        return None, False, size
    try:
        data = path.read_bytes()
    except OSError:
        return None, False, size
    if b"\0" in data[:8000]:
        return None, True, size
    return data.decode("utf-8", errors="replace"), False, size


def _analyze_pending_file(task: tuple[Path, str, str, str, str, int]) -> dict:
    abs_path, relpath, top, ext_name, lang, size = task
    source, binary, actual_size = _read_source(abs_path, size=size)
    if source is None:
        lines = None
        source_metrics = metrics.empty_metrics(
            "binary" if binary else "too large or unreadable")
    else:
        source_metrics = metrics.analyze_source(source, lang)
        lines = source_metrics["total_lines"]
    return {
        "path": relpath, "top": top, "ext": ext_name,
        "lang": lang, "lines": lines, "bytes": actual_size,
        "binary": binary, "metrics": source_metrics,
    }


def _run_pending_analyses(tasks: list[tuple[Path, str, str, str, str, int]]) -> list[dict]:
    if os.name == "posix" and len(tasks) >= 32 and threading.active_count() == 1:
        try:
            import concurrent.futures
            import multiprocessing

            workers = min(8, os.cpu_count() or 4)
            if workers > 1:
                ctx = multiprocessing.get_context("fork")
                chunk = max(1, len(tasks) // (workers * 2))
                with concurrent.futures.ProcessPoolExecutor(
                    max_workers=workers, mp_context=ctx,
                ) as executor:
                    return list(executor.map(_analyze_pending_file, tasks, chunksize=chunk))
        except (OSError, PermissionError):
            # Fall back to single-process analysis if fork/semaphores are blocked.
            pass
    return [_analyze_pending_file(task) for task in tasks]


def _load_file_metrics_cache(cache_path: Path) -> dict:
    payload = cachestore.read_json(cache_path)
    if (isinstance(payload, dict)
            and payload.get("schema_version") == _FILE_METRICS_CACHE_VERSION
            and isinstance(payload.get("entries"), dict)):
        return payload["entries"]
    return {}


def _cache_entry_matches(cached: object, st: os.stat_result, lang: str) -> bool:
    return (
        isinstance(cached, list)
        and len(cached) == 6
        and cached[0] == st.st_mtime_ns
        and cached[1] == st.st_ctime_ns
        and cached[2] == st.st_size
        and cached[3] == st.st_ino
        and cached[4] == lang
        and isinstance(cached[5], dict)
    )


def scan_files(repo: Path, shape: RepoShape) -> dict:  # noqa: ARG001 (uniform signature)
    listing = try_git(["ls-files", "-z"], repo)
    files: list[dict] = []
    langs: dict[str, dict] = {}
    tops: dict[str, dict] = {}
    analyzed_metrics: list[dict] = []
    if listing:
        codeview_dir = repo / CODEVIEW_DIR_NAME
        use_cache = codeview_dir.is_dir()
        cache_path = codeview_dir / "cache" / "file_metrics.json"
        cached_entries = _load_file_metrics_cache(cache_path) if use_cache else {}

        pending_indices: list[int] = []
        pending_tasks: list[tuple[Path, str, str, str, str, int]] = []
        pending_metas: list[tuple[str, int, int, int, int, str]] = []
        new_cache_entries: dict[str, list] = {}
        cache_dirty = False

        for relpath in listing.split("\0"):
            if not relpath or _excluded(relpath):
                continue
            abs_path = repo / relpath
            try:
                st = abs_path.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue

            ext = abs_path.suffix.lower()
            lang = LANG_BY_EXT.get(ext, "Other")
            top = relpath.split("/", 1)[0]
            size = st.st_size

            cached = cached_entries.get(relpath) if use_cache else None
            if _cache_entry_matches(cached, st, lang):
                files.append(cached[5])
                new_cache_entries[relpath] = cached
                continue

            pending_indices.append(len(files))
            files.append({})
            pending_tasks.append((abs_path, relpath, top, ext.lstrip("."), lang, size))
            pending_metas.append((relpath, st.st_mtime_ns, st.st_ctime_ns, size, st.st_ino, lang))

        if pending_tasks:
            cache_dirty = True
            computed = _run_pending_analyses(pending_tasks)
            for idx, meta, entry in zip(pending_indices, pending_metas, computed):
                files[idx] = entry
                if use_cache:
                    relpath, mtime_ns, ctime_ns, size, ino, lang = meta
                    new_cache_entries[relpath] = [mtime_ns, ctime_ns, size, ino, lang, entry]

        if use_cache and (cache_dirty or len(new_cache_entries) != len(cached_entries)):
            try:
                cachestore.write_json_atomic(cache_path, {
                    "schema_version": _FILE_METRICS_CACHE_VERSION,
                    "entries": new_cache_entries,
                })
            except OSError:
                pass

        for entry in files:
            lines = entry["lines"]
            if entry["metrics"].get("analyzed"):
                analyzed_metrics.append(entry["metrics"])
            if lines is not None:
                for bucket_dict, bucket_key in ((langs, entry["lang"]), (tops, entry["top"])):
                    b = bucket_dict.setdefault(
                        bucket_key, {"files": 0, "lines": 0})
                    b["files"] += 1
                    b["lines"] += lines
    total_lines = sum(b["lines"] for b in langs.values())
    metric_totals = metrics.aggregate(analyzed_metrics)
    return {
        "files": files,
        "langs": langs,
        "tops": tops,
        "total_files": len(files),
        "total_lines": total_lines,
        "metric_totals": metric_totals,
        "total_code_lines": metric_totals["code_lines"],
        "total_blank_lines": metric_totals["blank_lines"],
        "total_comment_lines": metric_totals["comment_lines"],
    }


# ------------------------------------------------------------------ deps --

_TOML_SECTION_RE = re.compile(r"^\[(.+)\]\s*$")
_TOML_KV_RE = re.compile(r"^([A-Za-z0-9_.-]+)\s*=\s*(.+?)\s*$")
_TOML_STR_RE = re.compile(r"^\"([^\"]*)\"$")


def _toml_subset(text: str) -> dict:
    """Flat TOML subset: sections + string scalar values. Enough for manifests."""
    parsed: dict[str, dict] = {}
    current: dict | None = parsed
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        m = _TOML_SECTION_RE.match(line)
        if m:
            current = parsed.setdefault(m.group(1), {})
            continue
        m = _TOML_KV_RE.match(line)
        if m and isinstance(current, dict):
            sm = _TOML_STR_RE.match(m.group(2))
            current[m.group(1)] = sm.group(1) if sm else m.group(2)
    return parsed


def _deps_from_pyproject(path: Path) -> list[dict]:
    out: list[dict] = []
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return out
    seen_section = False
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if stripped.startswith("[project]"):
            seen_section = True
            continue
        if stripped.startswith("[") and stripped.endswith("]") and seen_section:
            break
        if not seen_section or "=" not in stripped:
            continue
        val = stripped.split("=", 1)[1].strip()
        for item in re.findall(r'"([^"]+)"', val):
            name = re.split(r"[<>=~!\[;\s]", item, 1)[0]
            if name:
                out.append({"name": name, "req": item})
    return out


def _deps_from_go_mod(path: Path) -> list[dict]:
    out: list[dict] = []
    in_require = False
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return out
    for raw_line in text.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if line.startswith("require ("):
            in_require = True
            continue
        if in_require and line == ")":
            in_require = False
            continue
        if in_require or line.startswith("require "):
            body = line[len("require "):].strip() if line.startswith("require ") else line
            parts = body.split()
            if len(parts) >= 2:
                out.append({"name": parts[0], "req": parts[1]})
    return out


def _locked_from_lock_json(lock_path: Path) -> list[dict]:
    try:
        data = json.loads(lock_path.read_text())
    except (OSError, ValueError):
        return []
    packages = data.get("packages")
    out: list[dict] = []
    if isinstance(packages, dict):
        for key, info in packages.items():
            if not key:  # root entry ""
                continue
            name = info.get("name") or key.rsplit("node_modules/", 1)[-1]
            version = info.get("version")
            if name and version:
                out.append({"name": name, "version": version})
    elif isinstance(data.get("dependencies"), dict):
        for name, info in data["dependencies"].items():
            if isinstance(info, dict) and info.get("version"):
                out.append({"name": name, "version": info["version"]})
    return out


def _locked_from_cargo_lock(path: Path) -> list[dict]:
    out: list[dict] = []
    name = version = None
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return out
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line == "[[package]]":
            if name and version:
                out.append({"name": name, "version": version})
            name = version = None
            continue
        if line.startswith(("name =", "name=")):
            m = _TOML_STR_RE.match(line.split("=", 1)[1].strip())
            if m:
                name = m.group(1)
        elif line.startswith(("version =", "version=")):
            m = _TOML_STR_RE.match(line.split("=", 1)[1].strip())
            if m:
                version = m.group(1)
    if name and version:
        out.append({"name": name, "version": version})
    return out


def _locked_from_go_sum(path: Path) -> list[dict]:
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return out
    for raw_line in text.splitlines():
        parts = raw_line.split()
        if len(parts) < 2 or not parts[0]:
            continue
        key = (parts[0], parts[1])
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": parts[0], "version": parts[1]})
        if len(out) >= MAX_LOCK_ENTRIES:
            break
    return out


def scan_deps(repo: Path, shape: RepoShape) -> dict:  # noqa: ARG001
    ecosystems: list[dict] = []

    cargo = repo / "Cargo.toml"
    if cargo.exists():
        declared: list[dict] = []
        try:
            toml = _toml_subset(cargo.read_text(errors="replace"))
        except OSError:
            toml = {}
        for section in ("dependencies", "dev-dependencies"):
            block = toml.get(section) or {}
            for dep_name, req in block.items():
                declared.append({
                    "name": dep_name, "req": str(req).strip(),
                    "kind": "normal" if section == "dependencies" else "dev",
                })
        cargo_lock = repo / "Cargo.lock"
        has_lock = cargo_lock.exists()
        lock_entries = (_locked_from_cargo_lock(cargo_lock)[:MAX_LOCK_ENTRIES]
                        if has_lock else [])
        ecosystems.append({
            "name": "cargo", "manifest": "Cargo.toml",
            "lockfile": "Cargo.lock" if has_lock else None,
            "declared": declared, "locked": lock_entries,
        })

    pkg = repo / "package.json"
    if pkg.exists():
        declared = []
        try:
            data = json.loads(pkg.read_text())
        except (OSError, ValueError):
            data = {}
        for kind, section in (("normal", "dependencies"),
                              ("dev", "devDependencies")):
            for dep_name, req in (data.get(section) or {}).items():
                declared.append({"name": dep_name, "req": str(req),
                                 "kind": kind})
        lockfile = next((n for n in ("package-lock.json", "pnpm-lock.yaml", "yarn.lock")
                         if (repo / n).exists()), None)
        lock_entries = (_locked_from_lock_json(repo / "package-lock.json")[:MAX_LOCK_ENTRIES]
                        if lockfile == "package-lock.json" else [])
        ecosystems.append({
            "name": "npm", "manifest": "package.json", "lockfile": lockfile,
            "declared": declared, "locked": lock_entries,
        })

    pyproject = repo / "pyproject.toml"
    if pyproject.exists():
        lockfile = next((n for n in ("uv.lock", "poetry.lock", "requirements.txt")
                         if (repo / n).exists()), None)
        ecosystems.append({
            "name": "python", "manifest": "pyproject.toml",
            "lockfile": lockfile,
            "declared": _deps_from_pyproject(pyproject), "locked": [],
        })

    go_mod = repo / "go.mod"
    if go_mod.exists():
        go_sum = repo / "go.sum"
        has_sum = go_sum.exists()
        ecosystems.append({
            "name": "go", "manifest": "go.mod",
            "lockfile": "go.sum" if has_sum else None,
            "declared": _deps_from_go_mod(go_mod),
            "locked": _locked_from_go_sum(go_sum) if has_sum else [],
        })

    return {"ecosystems": ecosystems}
