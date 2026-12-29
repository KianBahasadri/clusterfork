"""Read-only Hex dictation history and vocabulary analytics helpers, plus WAV playback."""

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import threading
import time
import wave


HEX_DATA_DIR = Path.home() / ".local/share/hex"
HISTORY_PATH = HEX_DATA_DIR / "history.json"
AUDIO_DIR = HEX_DATA_DIR / "history-audio"
SETTINGS_PATH = HEX_DATA_DIR / "settings.json"
VOCABULARY_LIFECYCLE_PATH = HEX_DATA_DIR / "vocabulary-lifecycle.json"
METRICS_PATH = HEX_DATA_DIR / "metrics.jsonl"
PLAYBACK_HISTORY_PATH = HEX_DATA_DIR / "playback-history.json"
PLAYBACK_AUDIO_DIR = HEX_DATA_DIR / "playback-audio"

DAY_MS = 86_400_000
MAX_VOCABULARY_TERMS = 50
GRACE_DAYS = 7
RECENT_WINDOW_DAYS = 30
PLAYBACK_LATENCY = "50ms"
PLAYBACK_CHUNK_FRAMES = 2400


def term_key(term):
    return "".join(ch for ch in str(term).casefold() if ch.isalnum())


def parse_aliases(raw):
    """Split comma-separated aliases, stripping whitespace and deduplicating case-insensitively."""
    aliases = []
    seen = set()
    for part in str(raw or "").split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        folded = cleaned.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        aliases.append(cleaned)
    return aliases


def _run_hex_vocabulary(*arguments, runner=subprocess.run):
    try:
        result = runner(
            ["hex", "vocabulary", *arguments, "--json"],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"Could not run hex vocabulary: {error}") from error
    payload = {}
    if result.stdout:
        try:
            payload = json.loads(result.stdout)
        except ValueError:
            payload = {}
    if result.returncode != 0 or payload.get("status") == "error":
        detail = payload.get("message") or (result.stderr or "").strip() or f"exit {result.returncode}"
        raise ValueError(str(detail))
    return payload


def add_vocabulary_term(term, sounds_like=(), *, runner=subprocess.run):
    cleaned = str(term or "").strip()
    if not cleaned:
        raise ValueError("Term cannot be empty.")
    aliases = parse_aliases(",".join(sounds_like)) if not isinstance(sounds_like, str) else parse_aliases(sounds_like)
    args = ["add", cleaned]
    if aliases:
        args.extend(["--sounds-like", ",".join(aliases)])
    return _run_hex_vocabulary(*args, runner=runner)


def remove_vocabulary_term(term, *, runner=subprocess.run):
    cleaned = str(term or "").strip()
    if not cleaned:
        raise ValueError("Term cannot be empty.")
    return _run_hex_vocabulary("remove", cleaned, runner=runner)


def update_vocabulary_term(old_term, new_term, sounds_like=(), *, old_sounds_like=(), runner=subprocess.run):
    old_clean = str(old_term or "").strip()
    new_clean = str(new_term or "").strip()
    if not old_clean or not new_clean:
        raise ValueError("Term cannot be empty.")
    new_aliases = parse_aliases(",".join(sounds_like)) if not isinstance(sounds_like, str) else parse_aliases(sounds_like)
    old_folded = {a.casefold() for a in parse_aliases(",".join(old_sounds_like))}
    new_folded = {a.casefold() for a in new_aliases}
    needs_remove = new_clean != old_clean or bool(old_folded - new_folded)
    if needs_remove:
        remove_vocabulary_term(old_clean, runner=runner)
    args = ["add", new_clean]
    if new_aliases:
        args.extend(["--sounds-like", ",".join(new_aliases)])
    return _run_hex_vocabulary(*args, runner=runner)


def format_timestamp_ms(timestamp_ms):
    if not isinstance(timestamp_ms, (int, float)) or timestamp_ms <= 0:
        return ""
    try:
        return datetime.fromtimestamp(timestamp_ms / 1000.0).astimezone().strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


def format_date_ms(timestamp_ms):
    if not isinstance(timestamp_ms, (int, float)) or timestamp_ms <= 0:
        return "—"
    try:
        return datetime.fromtimestamp(timestamp_ms / 1000.0).astimezone().strftime("%Y-%m-%d")
    except (OSError, OverflowError, ValueError):
        return "—"


def format_duration_ms(duration_ms):
    if not isinstance(duration_ms, (int, float)) or duration_ms < 0:
        return "—"
    seconds = duration_ms / 1000.0
    if seconds < 60:
        return f"{seconds:.1f}s"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_latency_ms(latency_ms):
    if not isinstance(latency_ms, (int, float)) or latency_ms < 0:
        return "—"
    if latency_ms < 1000:
        return f"{int(round(latency_ms))}ms"
    return f"{latency_ms / 1000.0:.2f}s"


def format_bytes(num_bytes):
    if not isinstance(num_bytes, (int, float)) or num_bytes <= 0:
        return "—"
    if num_bytes < 1024:
        return f"{int(num_bytes)} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024.0:.0f} KB"
    return f"{num_bytes / (1024.0 * 1024.0):.1f} MB"


def format_cost_usd(cost_usd):
    if not isinstance(cost_usd, (int, float)) or cost_usd < 0:
        return "—"
    if cost_usd == 0:
        return "$0.00"
    if cost_usd < 0.01:
        return f"${cost_usd:.4f}"
    if cost_usd < 1.0:
        return f"${cost_usd:.3f}"
    return f"${cost_usd:.2f}"


_GEMINI_INTRO_END_MS = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)


def _estimate_playback_cost_usd(model, *, chars=0, audio_s=0.0, usage=None, timestamp_ms=0):
    if model == "gpt-realtime-2.1":
        in_rate, out_text_rate, out_audio_rate, audio_tps = 4.00, 24.00, 64.00, 20.0
    elif model == "gpt-realtime-2.1-mini":
        in_rate, out_text_rate, out_audio_rate, audio_tps = 0.60, 2.40, 20.00, 20.0
    else:
        if timestamp_ms and timestamp_ms < _GEMINI_INTRO_END_MS:
            in_rate, out_text_rate, out_audio_rate, audio_tps = 0.50, 0.0, 6.00, 25.0
        else:
            in_rate, out_text_rate, out_audio_rate, audio_tps = 1.00, 0.0, 12.00, 25.0
    if isinstance(usage, dict):
        if "input_token_details" in usage or "output_token_details" in usage:
            in_det = usage.get("input_token_details") or {}
            out_det = usage.get("output_token_details") or {}
            return round(
                (float(in_det.get("text_tokens") or 0) * in_rate
                 + float(out_det.get("text_tokens") or 0) * out_text_rate
                 + float(out_det.get("audio_tokens") or 0) * out_audio_rate) / 1e6,
                6,
            )
        if "promptTokenCount" in usage or "candidatesTokenCount" in usage:
            return round(
                (float(usage.get("promptTokenCount") or 0) * in_rate
                 + float(usage.get("candidatesTokenCount") or 0) * out_audio_rate) / 1e6,
                6,
            )
    text_in = max(0.0, float(chars)) / 4.0
    text_out = text_in if out_text_rate > 0 else 0.0
    return round((text_in * in_rate + text_out * out_text_rate + max(0.0, float(audio_s)) * audio_tps * out_audio_rate) / 1e6, 6)


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def _wav_duration_ms(path):
    try:
        with wave.open(str(path), "rb") as handle:
            rate = handle.getframerate()
            if rate > 0:
                return int(round((handle.getnframes() / float(rate)) * 1000))
    except (OSError, EOFError, wave.Error):
        pass
    return 0


def _word_count(text):
    return len(str(text or "").split())


def _load_rewrite_metrics(metrics_path):
    records = []
    try:
        lines = Path(metrics_path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return records
    for line in lines:
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("kind") != "rewrite" or item.get("ok") is False:
            continue
        raw_ts = item.get("ts")
        if not isinstance(raw_ts, str) or not raw_ts:
            continue
        try:
            ts_ms = int(datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).timestamp() * 1000)
        except (OSError, OverflowError, ValueError):
            continue
        model = str(item.get("model") or "").strip()
        if not model:
            continue
        records.append({
            "ts_ms": ts_ms,
            "model": model,
            "variant": str(item.get("variant") or "").strip(),
            "raw_words": item.get("raw_words") if isinstance(item.get("raw_words"), int) else None,
            "final_words": item.get("final_words") if isinstance(item.get("final_words"), int) else None,
            "refusal_fallback": bool(item.get("refusal_fallback")),
        })
    return records


def _match_rewrite_metric(timestamp_ms, raw_words, final_words, rewrites):
    if not rewrites or timestamp_ms <= 0:
        return None
    best = None
    best_score = None
    for item in rewrites:
        dt = timestamp_ms - item["ts_ms"]
        if not (-5000 <= dt <= 15000):
            continue
        final_match = item["final_words"] == final_words
        raw_match = item["raw_words"] == raw_words
        if not final_match and not (raw_match and abs(dt) <= 2000):
            continue
        score = (0 if final_match else 1, 0 if raw_match else 1, abs(dt))
        if best_score is None or score < best_score:
            best = item
            best_score = score
    return best


def _file_size(path):
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def load_dictation_history(history_path=None, audio_dir=None, metrics_path=None):
    """Return normalized dictation history entries sorted newest-first plus summary stats."""
    source = Path(history_path) if history_path is not None else HISTORY_PATH
    audio_root = Path(audio_dir) if audio_dir is not None else AUDIO_DIR
    metrics_file = Path(metrics_path) if metrics_path is not None else METRICS_PATH
    payload = _read_json(source)
    raw_entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(raw_entries, list):
        return [], {
            "total": 0, "modified": 0, "total_audio_ms": 0, "total_disk_bytes": 0, "with_audio": 0, "models": [],
        }
    rewrites = _load_rewrite_metrics(metrics_file)

    entries = []
    models = set()
    modified_count = 0
    total_audio_ms = 0
    total_disk_bytes = _file_size(source)
    with_audio = 0

    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        entry_id = item.get("id")
        timestamp_ms = item.get("timestamp_ms")
        raw_text = str(item.get("raw_text") or "")
        final_text = str(item.get("final_text") if item.get("final_text") is not None else raw_text)
        changed = raw_text != final_text
        if changed:
            modified_count += 1
        processing = item.get("processing") if isinstance(item.get("processing"), dict) else {}
        model = str(item.get("model") or "Unknown")
        models.add(model)

        audio_path = ""
        if entry_id is not None:
            candidate = audio_root / f"{entry_id}.wav"
            if candidate.is_file():
                audio_path = str(candidate)
                with_audio += 1
                total_disk_bytes += _file_size(candidate)

        audio_ms = item.get("audio_ms")
        if not isinstance(audio_ms, (int, float)) or audio_ms < 0:
            audio_ms = _wav_duration_ms(audio_path) if audio_path else 0
        total_audio_ms += int(audio_ms)

        raw_words = _word_count(raw_text)
        final_words = _word_count(final_text)
        entry_ts_ms = int(timestamp_ms) if isinstance(timestamp_ms, (int, float)) else 0
        matched_rewrite = _match_rewrite_metric(entry_ts_ms, raw_words, final_words, rewrites) if changed else None

        entries.append({
            "id": entry_id,
            "timestamp_ms": entry_ts_ms,
            "kind": str(item.get("kind") or "dictation"),
            "model": model,
            "raw_text": raw_text,
            "final_text": final_text,
            "changed": changed,
            "raw_words": raw_words,
            "final_words": final_words,
            "processing_profile": str(processing.get("profile") or ""),
            "processing_latency_ms": processing.get("latency_ms") if isinstance(processing.get("latency_ms"), (int, float)) else None,
            "rewrite_model": matched_rewrite["model"] if matched_rewrite else "",
            "rewrite_variant": matched_rewrite["variant"] if matched_rewrite else "",
            "rewrite_fallback": matched_rewrite["refusal_fallback"] if matched_rewrite else False,
            "audio_ms": int(audio_ms),
            "inference_ms": item.get("inference_ms") if isinstance(item.get("inference_ms"), (int, float)) else None,
            "total_ms": item.get("total_ms") if isinstance(item.get("total_ms"), (int, float)) else None,
            "recording_bytes": int(item.get("recording_bytes")) if isinstance(item.get("recording_bytes"), (int, float)) else 0,
            "audio_path": audio_path,
        })

    entries.sort(key=lambda entry: (entry["timestamp_ms"], int(entry["id"] or 0) if str(entry["id"]).isdigit() else 0), reverse=True)
    summary = {
        "total": len(entries),
        "modified": modified_count,
        "total_audio_ms": total_audio_ms,
        "total_disk_bytes": total_disk_bytes,
        "with_audio": with_audio,
        "models": sorted(models),
    }
    return entries, summary


def filter_dictation_history(entries, *, query="", model="", modified_only=False):
    needle = (query or "").strip().casefold()
    selected_model = (model or "").strip()
    result = []
    for entry in entries:
        if modified_only and not entry.get("changed"):
            continue
        if selected_model and entry.get("model") != selected_model:
            continue
        if needle:
            haystack = " ".join((
                f"#{entry.get('id', '')}",
                entry.get("model", ""),
                entry.get("rewrite_model", ""),
                entry.get("raw_text", ""),
                entry.get("final_text", ""),
                entry.get("processing_profile", ""),
            )).casefold()
            if needle not in haystack:
                continue
        result.append(entry)
    return result


def load_playback_history(history_path=None, audio_dir=None):
    """Return normalized TTS playback history entries sorted newest-first plus summary stats."""
    source = Path(history_path) if history_path is not None else PLAYBACK_HISTORY_PATH
    audio_root = Path(audio_dir) if audio_dir is not None else PLAYBACK_AUDIO_DIR
    payload = _read_json(source)
    raw_entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(raw_entries, list):
        return [], {"total": 0, "with_audio": 0, "total_audio_ms": 0, "total_disk_bytes": 0, "total_cost_usd": 0.0, "providers": []}

    entries = []
    providers = set()
    with_audio = 0
    total_audio_ms = 0
    total_cost_usd = 0.0
    total_disk_bytes = _file_size(source)
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        entry_id = item.get("id")
        provider = str(item.get("provider") or "gemini").strip().lower()
        providers.add(provider)
        audio_path = ""
        saved_path = item.get("audio_path")
        if isinstance(saved_path, str) and saved_path and Path(saved_path).is_file():
            audio_path = saved_path
        elif entry_id is not None:
            candidate = audio_root / f"{entry_id}.wav"
            if candidate.is_file():
                audio_path = str(candidate)
        if audio_path:
            with_audio += 1
            total_disk_bytes += _file_size(audio_path)
        audio_s = item.get("audio_s") if isinstance(item.get("audio_s"), (int, float)) else 0.0
        audio_ms = int(round(audio_s * 1000)) if audio_s > 0 else (_wav_duration_ms(audio_path) if audio_path else 0)
        total_audio_ms += audio_ms
        model = str(item.get("model") or "")
        chars = int(item.get("chars") or len(str(item.get("text") or "")))
        timestamp_ms = int(item.get("timestamp_ms") or 0) if isinstance(item.get("timestamp_ms"), (int, float)) else 0
        raw_cost = item.get("cost_usd")
        if isinstance(raw_cost, (int, float)) and raw_cost >= 0:
            cost_usd = float(raw_cost)
            cost_exact = bool(item.get("cost_exact"))
        else:
            cost_usd = _estimate_playback_cost_usd(
                model, chars=chars, audio_s=audio_ms / 1000.0,
                usage=item.get("usage"), timestamp_ms=timestamp_ms,
            )
            cost_exact = bool(item.get("usage"))
        total_cost_usd += cost_usd
        entries.append({
            "id": entry_id,
            "timestamp_ms": timestamp_ms,
            "provider": provider,
            "model": model,
            "voice": str(item.get("voice") or ""),
            "text": str(item.get("text") or ""),
            "chars": chars,
            "audio_ms": audio_ms,
            "ttfa_ms": item.get("ttfa_ms") if isinstance(item.get("ttfa_ms"), (int, float)) else None,
            "total_ms": item.get("total_ms") if isinstance(item.get("total_ms"), (int, float)) else None,
            "cost_usd": cost_usd,
            "cost_exact": cost_exact,
            "ok": bool(item.get("ok", True)),
            "error": str(item.get("error") or ""),
            "audio_path": audio_path,
        })

    entries.sort(
        key=lambda e: (e["timestamp_ms"], int(e["id"] or 0) if str(e["id"]).isdigit() else 0),
        reverse=True,
    )
    return entries, {
        "total": len(entries),
        "with_audio": with_audio,
        "total_audio_ms": total_audio_ms,
        "total_disk_bytes": total_disk_bytes,
        "total_cost_usd": round(total_cost_usd, 6),
        "providers": sorted(providers),
    }


def filter_playback_history(entries, *, query="", provider=""):
    needle = (query or "").strip().casefold()
    selected_provider = (provider or "").strip().lower()
    result = []
    for entry in entries:
        if selected_provider and entry.get("provider") != selected_provider:
            continue
        if needle:
            haystack = " ".join((
                f"#{entry.get('id', '')}",
                entry.get("provider", ""),
                entry.get("model", ""),
                entry.get("voice", ""),
                entry.get("text", ""),
            )).casefold()
            if needle not in haystack:
                continue
        result.append(entry)
    return result


def load_vocabulary_stats(settings_path=None, lifecycle_path=None, *, now_ms=None):
    """Merge live Hex vocabulary with lifecycle frequency and pruning metadata."""
    settings_file = Path(settings_path) if settings_path is not None else SETTINGS_PATH
    lifecycle_file = Path(lifecycle_path) if lifecycle_path is not None else VOCABULARY_LIFECYCLE_PATH
    current_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    cutoff_30d = current_ms - RECENT_WINDOW_DAYS * DAY_MS

    settings = _read_json(settings_file)
    live_vocab = settings.get("vocabulary") if isinstance(settings, dict) else None
    lifecycle = _read_json(lifecycle_file)
    lifecycle_terms = lifecycle.get("terms") if isinstance(lifecycle, dict) and isinstance(lifecycle.get("terms"), dict) else {}

    merged = {}
    for item in live_vocab or ():
        if isinstance(item, str):
            term, aliases = item.strip(), []
        elif isinstance(item, dict):
            term = str(item.get("term") or "").strip()
            aliases = [str(a).strip() for a in (item.get("sounds_like") or ()) if str(a).strip()]
        else:
            continue
        if not term:
            continue
        key = term_key(term)
        if not key:
            continue
        merged[key] = {"term": term, "sounds_like": aliases, "live": True}

    for key, record in lifecycle_terms.items():
        if not isinstance(record, dict):
            continue
        entry = merged.setdefault(key, {
            "term": str(record.get("term") or key).strip(),
            "sounds_like": [str(a).strip() for a in (record.get("sounds_like") or ()) if str(a).strip()],
            "live": False,
        })
        if not entry["sounds_like"] and isinstance(record.get("sounds_like"), list):
            entry["sounds_like"] = [str(a).strip() for a in record["sounds_like"] if str(a).strip()]
        entry["record"] = record

    rows = []
    active_count = used_count = pruned_count = removed_count = 0
    max_hits = 0
    for key, entry in merged.items():
        record = entry.get("record") or {}
        status = str(record.get("status") or ("active" if entry["live"] else "unknown"))
        if status == "active":
            active_count += 1
        elif status == "pruned":
            pruned_count += 1
        elif status == "user_removed":
            removed_count += 1
        recent_list = record.get("recent_hits_ms") if isinstance(record.get("recent_hits_ms"), list) else []
        hits_30d = sum(1 for ts in recent_list if isinstance(ts, (int, float)) and ts >= cutoff_30d)
        hits_total = int(record.get("hits_total") or 0) if isinstance(record.get("hits_total"), (int, float)) else 0
        if hits_total > 0 or hits_30d > 0:
            used_count += 1
        max_hits = max(max_hits, hits_30d, hits_total)
        added_at_ms = int(record.get("added_at_ms") or 0) if isinstance(record.get("added_at_ms"), (int, float)) else 0
        last_seen_ms = int(record.get("last_seen_ms") or 0) if isinstance(record.get("last_seen_ms"), (int, float)) else 0
        cooldown_until_ms = int(record.get("cooldown_until_ms") or 0) if isinstance(record.get("cooldown_until_ms"), (int, float)) else 0
        in_grace = status == "active" and added_at_ms > 0 and (current_ms - added_at_ms) < GRACE_DAYS * DAY_MS

        rows.append({
            "key": key,
            "term": entry["term"],
            "sounds_like": entry["sounds_like"],
            "live": entry["live"],
            "status": status,
            "in_grace": in_grace,
            "hits_30d": hits_30d,
            "hits_total": hits_total,
            "added_at_ms": added_at_ms,
            "last_seen_ms": last_seen_ms,
            "prune_count": int(record.get("prune_count") or 0) if isinstance(record.get("prune_count"), (int, float)) else 0,
            "cooldown_until_ms": cooldown_until_ms,
            "readd_min_hits": int(record.get("readd_min_hits") or 2) if isinstance(record.get("readd_min_hits"), (int, float)) else 2,
        })

    rows = sort_vocabulary_rows(rows, sort_by="recent")
    summary = {
        "total": len(rows),
        "active": active_count,
        "used": used_count,
        "pruned": pruned_count,
        "removed": removed_count,
        "cap": MAX_VOCABULARY_TERMS,
        "max_hits": max_hits,
        "last_prune_ms": int(lifecycle.get("last_prune_ms") or 0) if isinstance(lifecycle, dict) and isinstance(lifecycle.get("last_prune_ms"), (int, float)) else 0,
    }
    return rows, summary


def filter_vocabulary_rows(rows, *, query="", status=""):
    needle = (query or "").strip().casefold()
    selected_status = (status or "").strip()
    result = []
    for row in rows:
        if selected_status and row.get("status") != selected_status:
            continue
        if needle:
            haystack = " ".join((row.get("term", ""), *row.get("sounds_like", ()))).casefold()
            if needle not in haystack:
                continue
        result.append(row)
    return result


def sort_vocabulary_rows(rows, *, sort_by="recent"):
    if sort_by == "total":
        return sorted(rows, key=lambda r: (-r["hits_total"], -r["hits_30d"], r["term"].casefold()))
    if sort_by == "last_seen":
        return sorted(rows, key=lambda r: (-r["last_seen_ms"], -r["hits_total"], r["term"].casefold()))
    if sort_by == "name":
        return sorted(rows, key=lambda r: r["term"].casefold())
    return sorted(rows, key=lambda r: (-r["hits_30d"], -r["hits_total"], -r["last_seen_ms"], r["term"].casefold()))


def _pcm_format_for_width(sampwidth):
    return {1: "u8", 2: "s16", 3: "s24", 4: "s32"}.get(sampwidth)


def _open_pw_cat(rate, channels, sampwidth):
    fmt = _pcm_format_for_width(sampwidth)
    if fmt is None:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth}")
    return subprocess.Popen(
        [
            "pw-cat", "--playback", "--raw",
            "--rate", str(rate),
            "--channels", str(channels),
            "--format", fmt,
            "--latency", PLAYBACK_LATENCY,
            "-",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _terminate_process(process):
    if process is None:
        return
    try:
        if process.stdin is not None and not process.stdin.closed:
            process.stdin.close()
    except OSError:
        pass
    if process.poll() is None:
        try:
            process.terminate()
            process.wait(timeout=0.5)
        except (OSError, subprocess.SubprocessError):
            try:
                process.kill()
                process.wait(timeout=0.5)
            except (OSError, subprocess.SubprocessError):
                pass


class WavPlayer:
    """Simple streaming WAV player backed by pw-cat with pause, seek, and safe cleanup."""

    def __init__(self, opener=_open_pw_cat):
        self._lock = threading.Lock()
        self._opener = opener
        self._path = ""
        self._label = ""
        self._entry_id = None
        self._rate = 0
        self._channels = 0
        self._sampwidth = 0
        self._nframes = 0
        self._duration = 0.0
        self._offset = 0.0
        self._started_at = None
        self._playing = False
        self._gen = 0
        self._cancel = None
        self._process = None
        self._thread = None

    def _position_locked(self):
        pos = self._offset
        if self._playing and self._started_at is not None:
            pos += max(0.0, time.monotonic() - self._started_at)
        return min(pos, self._duration) if self._duration > 0 else 0.0

    def status(self):
        with self._lock:
            return {
                "path": self._path,
                "label": self._label,
                "entry_id": self._entry_id,
                "has_audio": bool(self._path and self._duration > 0),
                "playing": self._playing,
                "position": self._position_locked(),
                "duration": self._duration,
            }

    def _stop_playback_locked(self):
        self._gen += 1
        if self._playing:
            self._offset = self._position_locked()
        self._playing = False
        self._started_at = None
        cancel = self._cancel
        self._cancel = None
        process = self._process
        self._process = None
        return cancel, process

    def load_and_play(self, path, *, label="", entry_id=None):
        """Open a WAV file and begin playback from the start."""
        target = Path(path)
        with wave.open(str(target), "rb") as handle:
            rate = handle.getframerate()
            channels = handle.getnchannels()
            sampwidth = handle.getsampwidth()
            nframes = handle.getnframes()
        if rate <= 0 or channels <= 0 or _pcm_format_for_width(sampwidth) is None:
            raise ValueError("Unsupported WAV format.")
        duration = nframes / float(rate)

        with self._lock:
            cancel, process = self._stop_playback_locked()
            self._path = str(target)
            self._label = label or target.name
            self._entry_id = entry_id
            self._rate = rate
            self._channels = channels
            self._sampwidth = sampwidth
            self._nframes = nframes
            self._duration = duration
            self._offset = 0.0
        if cancel is not None:
            cancel.set()
        _terminate_process(process)
        self._start_from(0.0)

    def _start_from(self, offset_s):
        with self._lock:
            if not self._path or self._duration <= 0:
                return
            cancel, process = self._stop_playback_locked()
            clamped = max(0.0, min(offset_s, self._duration))
            if clamped >= self._duration:
                clamped = 0.0
            self._offset = clamped
            self._playing = True
            self._started_at = time.monotonic()
            gen = self._gen
            event = threading.Event()
            self._cancel = event
            path = self._path
            rate = self._rate
            channels = self._channels
            sampwidth = self._sampwidth
        if cancel is not None:
            cancel.set()
        _terminate_process(process)

        thread = threading.Thread(
            target=self._run_stream,
            args=(gen, event, path, rate, channels, sampwidth, clamped),
            daemon=True,
        )
        with self._lock:
            if self._gen == gen:
                self._thread = thread
        thread.start()

    def _run_stream(self, gen, cancel, path, rate, channels, sampwidth, offset_s):
        process = None
        completed = False
        try:
            process = self._opener(rate, channels, sampwidth)
            with self._lock:
                if self._gen != gen or cancel.is_set():
                    should_abort = True
                else:
                    self._process = process
                    should_abort = False
            if should_abort:
                return
            with wave.open(path, "rb") as handle:
                start_frame = min(handle.getnframes(), max(0, int(offset_s * rate)))
                handle.setpos(start_frame)
                while not cancel.is_set():
                    chunk = handle.readframes(PLAYBACK_CHUNK_FRAMES)
                    if not chunk:
                        completed = True
                        break
                    if process.stdin is None:
                        break
                    process.stdin.write(chunk)
                if completed and process.stdin is not None and not process.stdin.closed:
                    process.stdin.close()
                    drain_deadline = time.monotonic() + 5.0
                    while process.poll() is None and not cancel.is_set() and time.monotonic() < drain_deadline:
                        time.sleep(0.05)
        except (OSError, EOFError, ValueError, wave.Error, subprocess.SubprocessError):
            pass
        finally:
            _terminate_process(process)
            with self._lock:
                if self._gen == gen:
                    self._playing = False
                    self._started_at = None
                    self._process = None
                    self._cancel = None
                    if completed:
                        self._offset = self._duration

    def pause(self):
        with self._lock:
            if not self._playing:
                return False
            cancel, process = self._stop_playback_locked()
        if cancel is not None:
            cancel.set()
        _terminate_process(process)
        return True

    def toggle_play_pause(self):
        with self._lock:
            is_playing = self._playing
            has_audio = bool(self._path and self._duration > 0)
            offset = self._position_locked()
        if not has_audio:
            return False
        if is_playing:
            return self.pause()
        self._start_from(offset)
        return True

    def seek(self, position_s):
        with self._lock:
            if not self._path or self._duration <= 0:
                return
            clamped = max(0.0, min(float(position_s), self._duration))
            was_playing = self._playing
            self._offset = clamped
            if not was_playing:
                return
        self._start_from(clamped)

    def skip(self, delta_s):
        with self._lock:
            target = self._position_locked() + float(delta_s)
        self.seek(target)

    def stop(self):
        with self._lock:
            cancel, process = self._stop_playback_locked()
            self._offset = 0.0
        if cancel is not None:
            cancel.set()
        _terminate_process(process)
