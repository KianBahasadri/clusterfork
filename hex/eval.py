#!/usr/bin/env python3
"""Metrics report and paired benchmarks for Hex ASR, rewrites, and TTS."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import time


SUPPORT_DIR = Path.home() / ".local/share/hex"
HISTORY_PATH = SUPPORT_DIR / "history.json"
AUDIO_DIR = SUPPORT_DIR / "history-audio"
SETTINGS_PATH = SUPPORT_DIR / "settings.json"
METRICS_PATH = SUPPORT_DIR / "metrics.jsonl"
EVAL_CASES_PATH = Path(__file__).resolve().with_name("eval_cases.json")
HEX_PATH = shutil.which("hex") or str(Path.home() / ".local/bin/hex")
AGY_PATH = shutil.which("agy") or str(Path.home() / ".local/bin/agy")
DEFAULT_ASR_MODELS = (
    "parakeet_v3",
    "parakeet_unified_en",
    "cohere_transcribe",
    "whisper_large_v3_turbo",
)

QUESTION_START_RE = re.compile(
    r"^(?:what|why|how|where|when|who|is|are|can|could|would|should|do|does|did|will|"
    r"haven't|don't|doesn't|isn't|aren't|won't|wouldn't|couldn't|shouldn't)\b",
    re.IGNORECASE,
)
CUTOFF_RE = re.compile(r"\b[A-Za-z]{1,6}(?:-|—)(?:\s|$)")

JUDGE_INSTRUCTIONS = """Hex Rewrite Eval Judge — pure text-only task (do NOT call any tools, read files, or run commands).
You are an objective QA grader evaluating speech-to-text copy-edits of dictated messages.
For each item in the JSON array, compare `output` against `transcript` and `focus`.
Grade strictly on:
1. Meaning preservation (no dropped requests, numbers, negations, uncertainty, ordinals, or meaning flips).
2. Self-correction & false-start cleanup (cancelled options and garbled restarts removed cleanly, not relocated).
3. Voice & faithfulness (speaker's tone/profanity preserved, no invented words/commentary, no excessive em-dashes, no unrelated history bleed).
4. Accuracy on vocabulary/paths/quotes/cutoffs without guessing genuinely ambiguous content.

Return ONLY valid JSON with no prose or markdown fences:
{"verdicts": [{"case": "<exact case name>", "score": <integer 1-5>, "pass": <true if score >= 4 and no material error else false>, "issues": ["<short specific issue, empty list if clean>"]}]}
"""


def load_eval_suite(path=EVAL_CASES_PATH):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("cases", []), data.get("history", [])


REWRITE_CASES, REWRITE_HISTORY = load_eval_suite()


def percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * fraction))))
    return ordered[index]


def text_signals(text):
    cleaned = (text or "").strip()
    if not cleaned:
        return {"empty": True, "words": 0, "has_end_punct": False, "is_question_start": False, "has_qmark": False, "has_cutoff": False}
    return {
        "empty": False,
        "words": len(cleaned.split()),
        "has_end_punct": cleaned[-1] in ".?!\"')",
        "is_question_start": bool(QUESTION_START_RE.match(cleaned)),
        "has_qmark": "?" in cleaned,
        "has_cutoff": bool(CUTOFF_RE.search(cleaned)),
    }


def load_history(path=HISTORY_PATH, recent=None):
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("entries", data) if isinstance(data, dict) else data
    dictations = [e for e in entries if isinstance(e, dict) and e.get("kind", "dictation") == "dictation"]
    if recent and recent > 0:
        return dictations[-recent:]
    return dictations


def load_metrics(path=METRICS_PATH):
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def summarize_asr_history(entries):
    by_model = defaultdict(list)
    for entry in entries:
        by_model[entry.get("model") or "unknown"].append(entry)
    summary = []
    for model, items in sorted(by_model.items(), key=lambda kv: -len(kv[1])):
        inf = [x["inference_ms"] for x in items if isinstance(x.get("inference_ms"), (int, float))]
        aud = [x["audio_ms"] for x in items if isinstance(x.get("audio_ms"), (int, float)) and x["audio_ms"] > 0]
        rtfs = [
            x["inference_ms"] / x["audio_ms"]
            for x in items
            if isinstance(x.get("inference_ms"), (int, float))
            and isinstance(x.get("audio_ms"), (int, float))
            and x["audio_ms"] > 0
        ]
        sigs = [text_signals(x.get("raw_text")) for x in items]
        non_empty = [s for s in sigs if not s["empty"]]
        q_starts = [s for s in non_empty if s["is_question_start"]]
        summary.append({
            "model": model,
            "count": len(items),
            "median_audio_s": round(statistics.median(aud) / 1000.0, 1) if aud else None,
            "p50_inf_ms": round(statistics.median(inf)) if inf else None,
            "p95_inf_ms": round(percentile(inf, 0.95)) if inf else None,
            "median_rtf": round(statistics.median(rtfs), 3) if rtfs else None,
            "end_punct_pct": round(100.0 * sum(s["has_end_punct"] for s in non_empty) / max(1, len(non_empty)), 1),
            "q_mark_pct": round(100.0 * sum(s["has_qmark"] for s in q_starts) / max(1, len(q_starts)), 1) if q_starts else None,
            "q_count": len(q_starts),
            "cutoff_pct": round(100.0 * sum(s["has_cutoff"] for s in non_empty) / max(1, len(non_empty)), 1),
        })
    return summary


def summarize_rewrite_history(entries, min_words=50):
    items = [e for e in entries if len((e.get("raw_text") or "").split()) >= min_words]
    if not items:
        return None
    lats = [
        (e.get("processing") or {}).get("latency_ms")
        for e in items
        if isinstance((e.get("processing") or {}).get("latency_ms"), (int, float))
    ]
    ratios = []
    emdash_added = 0
    cutoff_kept = 0
    for e in items:
        raw = (e.get("raw_text") or "").strip()
        fin = (e.get("final_text") or "").strip()
        if not raw or not fin:
            continue
        ratios.append(len(fin.split()) / max(1, len(raw.split())))
        if fin.count("\u2014") > raw.count("\u2014"):
            emdash_added += 1
        if CUTOFF_RE.search(fin):
            cutoff_kept += 1
    return {
        "count": len(items),
        "p50_ms": round(statistics.median(lats)) if lats else None,
        "p95_ms": round(percentile(lats, 0.95)) if lats else None,
        "median_word_ratio": round(statistics.median(ratios), 2) if ratios else None,
        "emdash_added_pct": round(100.0 * emdash_added / max(1, len(items)), 1),
        "cutoff_kept": cutoff_kept,
    }


def summarize_rewrite_metrics(rows):
    groups = defaultdict(list)
    for row in rows:
        if row.get("kind") != "rewrite":
            continue
        key = (row.get("model") or "unknown", row.get("variant") or "default", row.get("prompt_sha") or "-")
        groups[key].append(row)
    out = []
    for (model, variant, prompt_sha), items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        ok_items = [x for x in items if x.get("ok")]
        lats = [x["latency_ms"] for x in ok_items if isinstance(x.get("latency_ms"), (int, float))]
        ratios = [
            x["final_words"] / max(1, x["raw_words"])
            for x in ok_items
            if isinstance(x.get("raw_words"), int) and isinstance(x.get("final_words"), int) and x["raw_words"] > 0
        ]
        out.append({
            "model": model,
            "variant": variant,
            "prompt_sha": prompt_sha,
            "count": len(items),
            "error_pct": round(100.0 * (len(items) - len(ok_items)) / max(1, len(items)), 1),
            "p50_ms": round(statistics.median(lats)) if lats else None,
            "p95_ms": round(percentile(lats, 0.95)) if lats else None,
            "median_word_ratio": round(statistics.median(ratios), 2) if ratios else None,
            "emdash_pct": round(100.0 * sum((x.get("emdash_added") or 0) > 0 for x in ok_items) / max(1, len(ok_items)), 1) if ok_items else 0.0,
            "fallback_count": sum(bool(x.get("refusal_fallback")) for x in items),
        })
    return out


def summarize_tts_metrics(rows):
    groups = defaultdict(list)
    for row in rows:
        if row.get("kind") != "tts":
            continue
        key = (row.get("model") or "unknown", row.get("voice") or "unknown")
        groups[key].append(row)
    out = []
    for (model, voice), items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        ok_items = [x for x in items if x.get("ok")]
        ttfas = [x["ttfa_ms"] for x in ok_items if isinstance(x.get("ttfa_ms"), (int, float))]
        totals = [x["total_ms"] for x in ok_items if isinstance(x.get("total_ms"), (int, float))]
        rtfs = [
            (x["total_ms"] / 1000.0) / x["audio_s"]
            for x in ok_items
            if isinstance(x.get("total_ms"), (int, float)) and isinstance(x.get("audio_s"), (int, float)) and x["audio_s"] > 0
        ]
        out.append({
            "model": model,
            "voice": voice,
            "count": len(items),
            "error_pct": round(100.0 * (len(items) - len(ok_items)) / max(1, len(items)), 1),
            "p50_ttfa_ms": round(statistics.median(ttfas)) if ttfas else None,
            "p95_ttfa_ms": round(percentile(ttfas, 0.95)) if ttfas else None,
            "p50_total_ms": round(statistics.median(totals)) if totals else None,
            "median_rtf": round(statistics.median(rtfs), 2) if rtfs else None,
        })
    return out


def format_table(headers, rows):
    widths = [len(h) for h in headers]
    str_rows = [[("" if cell is None else str(cell)) for cell in row] for row in rows]
    for row in str_rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    sep = "  ".join("-" * widths[i] for i in range(len(headers)))
    body = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)) for row in str_rows]
    return "\n".join([line, sep, *body])


def cmd_report(args):
    entries = load_history(Path(args.history), recent=args.recent)
    metrics = load_metrics(Path(args.metrics))
    report = {
        "asr_history": summarize_asr_history(entries),
        "rewrite_history": summarize_rewrite_history(entries),
        "rewrite_metrics": summarize_rewrite_metrics(metrics),
        "tts_metrics": summarize_tts_metrics(metrics),
    }
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    print(f"=== ASR (history.json, n={len(entries)}) ===")
    if report["asr_history"]:
        print(format_table(
            ["Model", "N", "MedAud", "p50Inf", "p95Inf", "RTF", "EndPunct", "QMark", "Cutoffs"],
            [
                [
                    r["model"], r["count"],
                    f"{r['median_audio_s']}s" if r["median_audio_s"] is not None else "-",
                    f"{r['p50_inf_ms']}ms" if r["p50_inf_ms"] is not None else "-",
                    f"{r['p95_inf_ms']}ms" if r["p95_inf_ms"] is not None else "-",
                    r["median_rtf"],
                    f"{r['end_punct_pct']}%",
                    f"{r['q_mark_pct']}% ({r['q_count']})" if r["q_mark_pct"] is not None else "-",
                    f"{r['cutoff_pct']}%",
                ]
                for r in report["asr_history"]
            ],
        ))
    else:
        print("(no dictation history found)")

    print("\n=== Rewrite (metrics.jsonl by model/variant/prompt_sha) ===")
    if report["rewrite_metrics"]:
        print(format_table(
            ["Model", "Variant", "Prompt", "N", "p50", "p95", "Ratio", "EmDash%", "Err%", "Fallbk"],
            [
                [
                    r["model"], r["variant"], r["prompt_sha"], r["count"],
                    f"{r['p50_ms']}ms" if r["p50_ms"] is not None else "-",
                    f"{r['p95_ms']}ms" if r["p95_ms"] is not None else "-",
                    r["median_word_ratio"], f"{r['emdash_pct']}%", f"{r['error_pct']}%", r["fallback_count"],
                ]
                for r in report["rewrite_metrics"]
            ],
        ))
    else:
        print("(no structured rewrite metrics yet; will populate automatically on >=50w dictations)")
    if report["rewrite_history"]:
        rh = report["rewrite_history"]
        print(
            f"History >=50w baseline: n={rh['count']} p50={rh['p50_ms']}ms p95={rh['p95_ms']}ms "
            f"ratio={rh['median_word_ratio']} emdash_added={rh['emdash_added_pct']}% cutoffs_kept={rh['cutoff_kept']}"
        )

    print("\n=== TTS (metrics.jsonl by model/voice) ===")
    if report["tts_metrics"]:
        print(format_table(
            ["Model", "Voice", "N", "p50TTFA", "p95TTFA", "p50Total", "RTF", "Err%"],
            [
                [
                    r["model"], r["voice"], r["count"],
                    f"{r['p50_ttfa_ms']}ms" if r["p50_ttfa_ms"] is not None else "-",
                    f"{r['p95_ttfa_ms']}ms" if r["p95_ttfa_ms"] is not None else "-",
                    f"{r['p50_total_ms']}ms" if r["p50_total_ms"] is not None else "-",
                    r["median_rtf"], f"{r['error_pct']}%",
                ]
                for r in report["tts_metrics"]
            ],
        ))
    else:
        print("(no structured TTS metrics yet; will populate automatically on Numpad 8 playback)")
    return 0


def select_asr_clips(entries, audio_dir, clips, ids=None):
    by_id = {e["id"]: e for e in entries if "id" in e}
    if ids:
        chosen = []
        for entry_id in ids:
            wav = audio_dir / f"{entry_id}.wav"
            if entry_id in by_id and wav.is_file():
                chosen.append((by_id[entry_id], wav))
        return chosen
    candidates = []
    for entry in reversed(entries):
        entry_id = entry.get("id")
        if entry_id is None:
            continue
        wav = audio_dir / f"{entry_id}.wav"
        if wav.is_file() and (entry.get("audio_ms") or 0) >= 1500:
            candidates.append((entry, wav))
        if len(candidates) >= clips:
            break
    candidates.reverse()
    return candidates


def load_vocab_terms(settings_path=SETTINGS_PATH):
    if not settings_path.is_file():
        return []
    try:
        vocab = json.loads(settings_path.read_text(encoding="utf-8")).get("vocabulary", [])
    except (OSError, ValueError):
        return []
    terms = []
    for item in vocab:
        term = item if isinstance(item, str) else item.get("term", "")
        if isinstance(term, str) and len(term.strip()) >= 3:
            terms.append(term.strip().casefold())
    return terms


def transcribe_clip(wav_path, model, hex_bin=HEX_PATH, timeout=60):
    started = time.monotonic()
    res = subprocess.run(
        [str(hex_bin), "transcribe", str(wav_path), "--model", model, "--language", "en", "--json"],
        capture_output=True, text=True, timeout=timeout,
    )
    elapsed_ms = round((time.monotonic() - started) * 1000)
    reply = json.loads(res.stdout)
    if res.returncode != 0 or reply.get("status") != "transcript":
        raise RuntimeError(reply.get("message") or res.stderr.strip() or f"exit {res.returncode}")
    return {"ms": elapsed_ms, "text": reply.get("text", "")}


def cmd_asr(args):
    entries = load_history(Path(args.history))
    ids = [int(tok) for tok in args.ids.split(",") if tok.strip()] if args.ids else None
    clips = select_asr_clips(entries, Path(args.audio_dir), args.clips, ids=ids)
    if not clips:
        print("No matching WAV clips found.", file=sys.stderr)
        return 1
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    vocab_terms = load_vocab_terms(Path(args.settings))
    results = []
    for model in models:
        # Warm once on first clip so model-load overhead doesn't skew timings.
        try:
            transcribe_clip(clips[0][1], model, hex_bin=args.hex_bin)
        except Exception as error:
            results.append({"model": model, "ok": 0, "failed": len(clips), "error": str(error)})
            continue
        times = []
        rtfs = []
        sigs = []
        vocab_hits = 0
        failed = 0
        for entry, wav in clips:
            try:
                out = transcribe_clip(wav, model, hex_bin=args.hex_bin)
                times.append(out["ms"])
                aud_ms = entry.get("audio_ms") or 0
                if aud_ms > 0:
                    rtfs.append(out["ms"] / aud_ms)
                sigs.append(text_signals(out["text"]))
                lower = out["text"].casefold()
                vocab_hits += sum(1 for term in vocab_terms if term in lower)
            except Exception:
                failed += 1
        non_empty = [s for s in sigs if not s["empty"]]
        q_starts = [s for s in non_empty if s["is_question_start"]]
        results.append({
            "model": model,
            "ok": len(times),
            "failed": failed,
            "p50_ms": round(statistics.median(times)) if times else None,
            "p95_ms": round(percentile(times, 0.95)) if times else None,
            "median_rtf": round(statistics.median(rtfs), 3) if rtfs else None,
            "end_punct_pct": round(100.0 * sum(s["has_end_punct"] for s in non_empty) / max(1, len(non_empty)), 1) if non_empty else 0.0,
            "q_mark_pct": round(100.0 * sum(s["has_qmark"] for s in q_starts) / max(1, len(q_starts)), 1) if q_starts else None,
            "cutoffs": sum(s["has_cutoff"] for s in non_empty),
            "vocab_hits": vocab_hits,
        })
    if args.json:
        print(json.dumps({"clips": [e["id"] for e, _ in clips], "results": results}, indent=2, ensure_ascii=False))
        return 0
    print(f"Paired local ASR replay on {len(clips)} clips (ids: {', '.join(str(e['id']) for e, _ in clips)}):")
    print(format_table(
        ["Model", "OK", "p50ms", "p95ms", "RTF", "EndPunct", "QMark", "Cutoffs", "VocabHits"],
        [
            [
                r["model"], f"{r['ok']}/{r['ok'] + r['failed']}",
                r.get("p50_ms"), r.get("p95_ms"), r.get("median_rtf"),
                f"{r['end_punct_pct']}%" if "end_punct_pct" in r else "-",
                f"{r['q_mark_pct']}%" if r.get("q_mark_pct") is not None else "-",
                r.get("cutoffs", "-"), r.get("vocab_hits", "-"),
            ]
            for r in results
        ],
    ))
    return 0


def evaluate_rewrite_output(case, output):
    failures = []
    for pattern in case["must_match"]:
        if not re.search(pattern, output, re.IGNORECASE):
            failures.append(f"missing /{pattern}/")
    for pattern in case["must_not_match"]:
        if re.search(pattern, output, re.IGNORECASE):
            failures.append(f"forbidden /{pattern}/")
    emdashes = output.count("\u2014")
    if emdashes > case["max_emdash"]:
        failures.append(f"emdash={emdashes}>{case['max_emdash']}")
    return {"passed": not failures, "failures": failures, "emdashes": emdashes}


def parse_judge_json(raw_text):
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Judge did not return a JSON object")
    data = json.loads(text[start:end + 1])
    verdicts = data.get("verdicts")
    if not isinstance(verdicts, list):
        raise ValueError("Judge JSON missing verdicts list")
    by_case = {}
    for item in verdicts:
        if isinstance(item, dict) and isinstance(item.get("case"), str):
            by_case[item["case"]] = {
                "score": item.get("score"),
                "pass": bool(item.get("pass")),
                "issues": [str(x) for x in (item.get("issues") or [])],
            }
    return by_case


def judge_with_agy(items, model="", agy_bin=AGY_PATH, timeout=150):
    payload = [
        {
            "case": item["case"],
            "focus": item["focus"],
            "transcript": item["transcript"],
            "output": item["output"],
        }
        for item in items
    ]
    prompt = JUDGE_INSTRUCTIONS + "\nItems to grade:\n" + json.dumps(payload, ensure_ascii=False)
    cmd = [
        str(agy_bin), "--disable-slash-commands",
        "--print-timeout", f"{max(30, int(timeout) - 10)}s",
    ]
    if model:
        cmd.extend(["--model", model])
    cmd.extend(["--print", prompt])
    res = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if res.returncode != 0:
        raise RuntimeError(f"agy --print exited {res.returncode}: {(res.stderr or res.stdout).strip()[:200]}")
    return parse_judge_json(res.stdout)


def cmd_rewrite(args):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import contextual_rewrite as cr

    cases, suite_history = load_eval_suite(Path(args.cases_file))
    if args.cases:
        prefixes = [p.strip().casefold() for p in args.cases.split(",") if p.strip()]
        cases = [c for c in cases if any(c["name"].casefold().startswith(p) or p in c["name"].casefold() for p in prefixes)]
    if not cases:
        print("No matching eval cases.", file=sys.stderr)
        return 1

    settings = json.loads(Path(args.settings).read_text(encoding="utf-8"))
    if args.prompt:
        prompt_text = Path(args.prompt).read_text(encoding="utf-8").strip().replace("@HOME@", str(Path.home()))
        settings["dictation_processing"]["default_mode"]["post_processing"]["prompt"] = prompt_text
    profile = dict(settings["dictation_processing"]["default_mode"]["post_processing"])
    if args.model:
        profile["model"] = args.model
    if args.variant:
        profile["variant"] = args.variant
    history = [] if args.no_history else suite_history
    runs = max(1, int(args.runs))
    workers = max(1, min(int(args.workers), 8))

    def run_case(run_idx, case):
        prompt = cr.build_prompt(case["transcript"], {"application": "kitty", "windowTitle": "clusterfork"}, history, settings)
        started = time.monotonic()
        deadline = started + args.timeout
        try:
            if args.gemini_model:
                raw_out = cr.generate_from_gemini(prompt, deadline, model=args.gemini_model, effort=args.effort or "none", temperature=0)
            elif (profile.get("model") or "").startswith("gemini/"):
                raw_out = cr.generate_from_gemini(
                    prompt,
                    deadline,
                    model=profile["model"].removeprefix("gemini/"),
                    effort=profile.get("variant") or "none",
                    temperature=0,
                )
            else:
                raw_out = cr.generate(prompt, profile, deadline)
            output, _ = cr.parse_rewrite(raw_out)
            elapsed_ms = round((time.monotonic() - started) * 1000)
            verdict = evaluate_rewrite_output(case, output)
            return {
                "run": run_idx,
                "case": case["name"],
                "focus": case.get("focus", ""),
                "transcript": case["transcript"],
                "ms": elapsed_ms,
                "regex_passed": verdict["passed"],
                "passed": verdict["passed"],
                "emdashes": verdict["emdashes"],
                "failures": verdict["failures"],
                "output": output,
            }
        except Exception as error:
            return {
                "run": run_idx,
                "case": case["name"],
                "focus": case.get("focus", ""),
                "transcript": case["transcript"],
                "ms": round((time.monotonic() - started) * 1000),
                "regex_passed": False,
                "passed": False,
                "emdashes": 0,
                "failures": [f"ERR:{type(error).__name__}:{error}"],
                "output": "",
            }

    order = {(r, c["name"]): (r, i) for r in range(1, runs + 1) for i, c in enumerate(cases)}
    results = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(run_case, r, c) for r in range(1, runs + 1) for c in cases]
        for fut in as_completed(futs):
            results.append(fut.result())
    results.sort(key=lambda row: order[(row["run"], row["case"])])

    judge_error = None
    if args.judge:
        try:
            for r_idx in range(1, runs + 1):
                batch = [row for row in results if row["run"] == r_idx and row["output"]]
                verdicts = judge_with_agy(batch, model=args.judge_model, agy_bin=args.agy_bin, timeout=args.judge_timeout)
                for row in batch:
                    v = verdicts.get(row["case"])
                    if v is not None:
                        row["judge_score"] = v["score"]
                        row["judge_pass"] = v["pass"]
                        row["judge_issues"] = v["issues"]
                        if not v["pass"]:
                            row["passed"] = False
        except Exception as error:
            judge_error = f"{type(error).__name__}: {error}"

    passed = sum(r["passed"] for r in results)
    regex_passed = sum(r["regex_passed"] for r in results)
    judge_scores = [r["judge_score"] for r in results if isinstance(r.get("judge_score"), (int, float))]
    times = [r["ms"] for r in results]
    summary = {
        "target": f"gemini/{args.gemini_model} ({args.effort or 'none'})" if args.gemini_model else f"{profile['model']} ({profile.get('variant', 'default')})",
        "runs": runs,
        "cases": len(cases),
        "passed": passed,
        "regex_passed": regex_passed,
        "total": len(results),
        "p50_ms": round(statistics.median(times)) if times else None,
        "p95_ms": round(percentile(times, 0.95)) if times else None,
        "total_emdashes": sum(r["emdashes"] for r in results),
        "judge_avg_score": round(statistics.mean(judge_scores), 2) if judge_scores else None,
        "judge_error": judge_error,
        "results": [
            {k: v for k, v in r.items() if k not in ("focus", "transcript")}
            for r in results
        ],
    }
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0 if passed == len(results) and not judge_error else 1
    judge_note = f", judge_avg={summary['judge_avg_score']}/5" if summary["judge_avg_score"] is not None else ""
    if judge_error:
        judge_note += f", judge_err={judge_error}"
    print(
        f"Rewrite eval: {summary['target']} — {passed}/{len(results)} passed "
        f"(regex={regex_passed}/{len(results)}, p50={summary['p50_ms']}ms, p95={summary['p95_ms']}ms, "
        f"emdashes={summary['total_emdashes']}{judge_note})"
    )
    headers = ["Run", "Case", "Pass", "ms", "EmDash"]
    if args.judge:
        headers.extend(["Judge", "Issues"])
    headers.append("RegexFails")
    table_rows = []
    for r in results:
        row = [r["run"], r["case"], "PASS" if r["passed"] else "FAIL", r["ms"], r["emdashes"]]
        if args.judge:
            sc = f"{r['judge_score']}/5" if "judge_score" in r else "-"
            row.extend([sc, "; ".join(r.get("judge_issues") or [])])
        row.append("; ".join(r["failures"]))
        table_rows.append(row)
    print(format_table(headers, table_rows))
    return 0 if passed == len(results) and not judge_error else 1


def build_parser():
    parser = argparse.ArgumentParser(description="Hex ASR, rewrite, and TTS metrics & benchmarks.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rep = sub.add_parser("report", help="Offline report from history.json and metrics.jsonl (free).")
    p_rep.add_argument("--recent", type=int, default=0, help="Limit history.json to last N dictations.")
    p_rep.add_argument("--history", default=str(HISTORY_PATH))
    p_rep.add_argument("--metrics", default=str(METRICS_PATH))
    p_rep.add_argument("--json", action="store_true")
    p_rep.set_defaults(func=cmd_report)

    p_asr = sub.add_parser("asr", help="Paired local replay across installed Hex ASR models (free).")
    p_asr.add_argument("--models", default=",".join(DEFAULT_ASR_MODELS))
    p_asr.add_argument("--clips", type=int, default=12, help="Number of recent WAV clips to replay.")
    p_asr.add_argument("--ids", default="", help="Comma-separated history IDs to replay.")
    p_asr.add_argument("--history", default=str(HISTORY_PATH))
    p_asr.add_argument("--audio-dir", default=str(AUDIO_DIR))
    p_asr.add_argument("--settings", default=str(SETTINGS_PATH))
    p_asr.add_argument("--hex-bin", default=HEX_PATH)
    p_asr.add_argument("--json", action="store_true")
    p_asr.set_defaults(func=cmd_asr)

    p_rew = sub.add_parser("rewrite", help="Run rewrite rubric against hardcoded 25-case suite (optional agy judge).")
    p_rew.add_argument("--model", default="", help="OpenRouter model override.")
    p_rew.add_argument("--variant", default="", help="OpenRouter reasoning variant override.")
    p_rew.add_argument("--gemini-model", default="", help="Google AI Studio model override.")
    p_rew.add_argument("--effort", default="", help="Gemini thinkingLevel ('none' disables thinking).")
    p_rew.add_argument("--prompt", default="", help="Optional prompt.md path to test before installing.")
    p_rew.add_argument("--cases-file", default=str(EVAL_CASES_PATH))
    p_rew.add_argument("--cases", default="", help="Comma-separated case name prefixes/substrings to run.")
    p_rew.add_argument("--runs", type=int, default=1, help="Number of repeated passes for repeatability.")
    p_rew.add_argument("--workers", type=int, default=4, help="Concurrent case workers (1-8).")
    p_rew.add_argument("--no-history", action="store_true", help="Omit fixed recent_dictations history fixture.")
    p_rew.add_argument("--judge", action="store_true", help="Grade semantic quality in one batched agy --print call.")
    p_rew.add_argument("--judge-model", default="", help="Optional Antigravity model for --judge (default: agy default).")
    p_rew.add_argument("--judge-timeout", type=float, default=150.0)
    p_rew.add_argument("--agy-bin", default=AGY_PATH)
    p_rew.add_argument("--settings", default=str(SETTINGS_PATH))
    p_rew.add_argument("--timeout", type=float, default=25.0)
    p_rew.add_argument("--json", action="store_true")
    p_rew.set_defaults(func=cmd_rewrite)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
