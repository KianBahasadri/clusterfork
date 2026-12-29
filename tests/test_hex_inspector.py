"""Unit tests for Hex dictation history and vocabulary inspector helpers."""

import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import wave


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hex"))

import hex_inspector as inspector  # noqa: E402


def _write_wav(path, *, rate=16000, channels=1, sampwidth=2, duration_s=0.2):
    frames = int(rate * duration_s)
    silence = b"\x00" * (frames * channels * sampwidth)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(sampwidth)
        handle.setframerate(rate)
        handle.writeframes(silence)


class FakeProcess:
    def __init__(self, *, hold_event=None):
        self.stdin = io.BytesIO()
        self._closed = False
        self._hold_event = hold_event
        self.terminated = False

    def poll(self):
        return 0 if self._closed else None

    def terminate(self):
        self.terminated = True
        self._closed = True
        if self._hold_event is not None:
            self._hold_event.set()

    def kill(self):
        self.terminate()

    def wait(self, timeout=None):
        if self._hold_event is not None:
            self._hold_event.wait(timeout=timeout)
        self._closed = True
        return 0


class HexInspectorDataTests(unittest.TestCase):
    def test_load_and_filter_dictation_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history_path = root / "history.json"
            audio_dir = root / "history-audio"
            metrics_path = root / "metrics.jsonl"
            audio_dir.mkdir()
            _write_wav(audio_dir / "12.wav", duration_s=0.25)
            metrics_path.write_text(json.dumps({
                "kind": "rewrite",
                "ts": "2023-11-14T22:13:19.700000+00:00",
                "model": "gemini/example-rewrite",
                "variant": "medium",
                "raw_words": 5,
                "final_words": 4,
                "refusal_fallback": False,
                "ok": True,
            }) + "\n", encoding="utf-8")

            history_path.write_text(json.dumps({
                "version": 1,
                "entries": [
                    {
                        "id": 10,
                        "timestamp_ms": 1_700_000_000_000,
                        "kind": "dictation",
                        "model": "Model Alpha",
                        "raw_text": "um check the sensor log",
                        "final_text": "Check the sensor log.",
                        "processing": {"profile": "Rewrite", "latency_ms": 420},
                        "audio_ms": 4200,
                        "inference_ms": 210,
                        "total_ms": 630,
                        "recording_bytes": 134400,
                    },
                    {
                        "id": 12,
                        "timestamp_ms": 1_700_000_100_000,
                        "kind": "dictation",
                        "model": "Model Beta",
                        "raw_text": "Open the status panel.",
                        "final_text": "Open the status panel.",
                        "processing": {"profile": "None", "latency_ms": 0},
                        "inference_ms": 180,
                        "total_ms": 300,
                        "recording_bytes": 8000,
                    },
                ],
            }), encoding="utf-8")

            entries, summary = inspector.load_dictation_history(history_path, audio_dir, metrics_path)
            self.assertEqual([e["id"] for e in entries], [12, 10])
            self.assertEqual(summary["total"], 2)
            self.assertEqual(summary["modified"], 1)
            self.assertEqual(summary["with_audio"], 1)
            self.assertEqual(summary["total_disk_bytes"], history_path.stat().st_size + (audio_dir / "12.wav").stat().st_size)
            self.assertEqual(summary["models"], ["Model Alpha", "Model Beta"])
            self.assertEqual(entries[0]["audio_ms"], 250)
            self.assertTrue(entries[0]["audio_path"].endswith("12.wav"))
            self.assertFalse(entries[0]["changed"])
            self.assertEqual(entries[0]["rewrite_model"], "")
            self.assertTrue(entries[1]["changed"])
            self.assertEqual((entries[1]["raw_words"], entries[1]["final_words"]), (5, 4))
            self.assertEqual(entries[1]["rewrite_model"], "gemini/example-rewrite")
            self.assertEqual(entries[1]["rewrite_variant"], "medium")

            self.assertEqual([e["id"] for e in inspector.filter_dictation_history(entries, modified_only=True)], [10])
            self.assertEqual([e["id"] for e in inspector.filter_dictation_history(entries, model="Model Beta")], [12])
            self.assertEqual([e["id"] for e in inspector.filter_dictation_history(entries, query="#10")], [10])
            self.assertEqual([e["id"] for e in inspector.filter_dictation_history(entries, query="SENSOR")], [10])
            self.assertEqual([e["id"] for e in inspector.filter_dictation_history(entries, query="example-rewrite")], [10])
            self.assertEqual(inspector.filter_dictation_history(entries, query="nonexistent"), [])

    def test_missing_or_corrupt_files_fail_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entries, summary = inspector.load_dictation_history(root / "missing.json", root / "audio")
            self.assertEqual(entries, [])
            self.assertEqual(summary["total"], 0)
            bad = root / "bad.json"
            bad.write_text("{not valid json", encoding="utf-8")
            vocab, vsummary = inspector.load_vocabulary_stats(bad, root / "missing-lc.json")
            self.assertEqual(vocab, [])
            self.assertEqual(vsummary["active"], 0)

    def test_load_filter_and_sort_vocabulary_stats(self):
        now_ms = 1_700_000_000_000
        day = inspector.DAY_MS
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = root / "settings.json"
            lifecycle = root / "vocabulary-lifecycle.json"
            settings.write_text(json.dumps({
                "vocabulary": [
                    {"term": "WidgetOps", "sounds_like": ["widget ops"]},
                    {"term": "FreshTool"},
                ]
            }), encoding="utf-8")
            lifecycle.write_text(json.dumps({
                "version": 1,
                "last_prune_ms": now_ms - day,
                "terms": {
                    "widgetops": {
                        "term": "WidgetOps",
                        "sounds_like": ["widget ops"],
                        "status": "active",
                        "added_at_ms": now_ms - 40 * day,
                        "last_seen_ms": now_ms - 2 * day,
                        "hits_total": 12,
                        "recent_hits_ms": [now_ms - 5 * day, now_ms - 2 * day, now_ms - 35 * day],
                        "prune_count": 0,
                    },
                    "oldterm": {
                        "term": "OldTerm",
                        "sounds_like": ["old turn"],
                        "status": "pruned",
                        "added_at_ms": now_ms - 90 * day,
                        "last_seen_ms": now_ms - 60 * day,
                        "hits_total": 20,
                        "recent_hits_ms": [],
                        "prune_count": 1,
                        "cooldown_until_ms": now_ms + 15 * day,
                        "readd_min_hits": 3,
                    },
                    "blockedterm": {
                        "term": "BlockedTerm",
                        "status": "user_removed",
                        "added_at_ms": now_ms - 50 * day,
                        "last_seen_ms": 0,
                        "hits_total": 0,
                        "recent_hits_ms": [],
                    },
                },
            }), encoding="utf-8")

            rows, summary = inspector.load_vocabulary_stats(settings, lifecycle, now_ms=now_ms)
            self.assertEqual(summary["total"], 4)
            self.assertEqual(summary["active"], 2)
            self.assertEqual(summary["used"], 2)
            self.assertEqual(summary["pruned"], 1)
            self.assertEqual(summary["removed"], 1)
            self.assertEqual(summary["max_hits"], 20)

            by_key = {row["key"]: row for row in rows}
            self.assertEqual(by_key["widgetops"]["hits_30d"], 2)
            self.assertEqual(by_key["widgetops"]["hits_total"], 12)
            self.assertFalse(by_key["widgetops"]["in_grace"])
            self.assertEqual(by_key["freshtool"]["status"], "active")
            self.assertEqual(by_key["oldterm"]["readd_min_hits"], 3)

            self.assertEqual([r["term"] for r in rows], ["WidgetOps", "OldTerm", "BlockedTerm", "FreshTool"])
            self.assertEqual(
                [r["term"] for r in inspector.sort_vocabulary_rows(rows, sort_by="total")],
                ["OldTerm", "WidgetOps", "BlockedTerm", "FreshTool"],
            )
            self.assertEqual(
                [r["term"] for r in inspector.sort_vocabulary_rows(rows, sort_by="name")],
                ["BlockedTerm", "FreshTool", "OldTerm", "WidgetOps"],
            )
            self.assertEqual(
                [r["term"] for r in inspector.filter_vocabulary_rows(rows, query="old turn")],
                ["OldTerm"],
            )
            self.assertEqual(
                [r["term"] for r in inspector.filter_vocabulary_rows(rows, status="pruned")],
                ["OldTerm"],
            )

    def test_load_and_filter_playback_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history_path = root / "playback-history.json"
            audio_dir = root / "playback-audio"
            audio_dir.mkdir()
            _write_wav(audio_dir / "1.wav", duration_s=0.3)
            history_path.write_text(json.dumps({
                "version": 1,
                "entries": [
                    {
                        "id": 1,
                        "timestamp_ms": 1_700_000_000_000,
                        "provider": "gemini",
                        "model": "gemini-3.8-flash-lite-tts",
                        "voice": "Kore",
                        "text": "Read the morning summary.",
                        "chars": 25,
                        "audio_s": 1.8,
                        "ttfa_ms": 510,
                        "total_ms": 900,
                        "ok": True,
                    },
                    {
                        "id": 2,
                        "timestamp_ms": 1_700_000_100_000,
                        "provider": "openai",
                        "model": "gpt-realtime-2.1-mini",
                        "voice": "cedar",
                        "text": "Second test note.",
                        "chars": 17,
                        "audio_s": 1.4,
                        "ttfa_ms": 720,
                        "total_ms": 1100,
                        "ok": True,
                    },
                ],
            }), encoding="utf-8")

            entries, summary = inspector.load_playback_history(history_path, audio_dir)
            self.assertEqual([e["id"] for e in entries], [2, 1])
            self.assertEqual(summary["total"], 2)
            self.assertEqual(summary["with_audio"], 1)
            self.assertEqual(summary["total_disk_bytes"], history_path.stat().st_size + (audio_dir / "1.wav").stat().st_size)
            self.assertGreater(entries[0]["cost_usd"], 0)
            self.assertGreater(entries[1]["cost_usd"], 0)
            self.assertAlmostEqual(summary["total_cost_usd"], entries[0]["cost_usd"] + entries[1]["cost_usd"], places=6)
            self.assertEqual(inspector.format_cost_usd(0.0042), "$0.0042")
            self.assertEqual(inspector.format_cost_usd(0.123), "$0.123")
            self.assertEqual(inspector.format_cost_usd(2.5), "$2.50")
            self.assertEqual(summary["providers"], ["gemini", "openai"])
            self.assertTrue(entries[1]["audio_path"].endswith("1.wav"))
            self.assertEqual([e["id"] for e in inspector.filter_playback_history(entries, provider="openai")], [2])
            self.assertEqual([e["id"] for e in inspector.filter_playback_history(entries, query="kore")], [1])
            self.assertEqual([e["id"] for e in inspector.filter_playback_history(entries, query="#2")], [2])

    def test_vocabulary_cli_helpers(self):
        from subprocess import CompletedProcess

        self.assertEqual(inspector.parse_aliases(" foo, bar ,FOO,, baz "), ["foo", "bar", "baz"])

        calls = []

        def ok_runner(args, **_kwargs):
            calls.append(args)
            return CompletedProcess(args, 0, stdout='{"status": "done"}', stderr="")

        inspector.add_vocabulary_term("WidgetOps", ["widget ops", "Widget Ops"], runner=ok_runner)
        self.assertEqual(calls[-1], ["hex", "vocabulary", "add", "WidgetOps", "--sounds-like", "widget ops", "--json"])

        inspector.remove_vocabulary_term("WidgetOps", runner=ok_runner)
        self.assertEqual(calls[-1], ["hex", "vocabulary", "remove", "WidgetOps", "--json"])

        # Same term + adding alias: add only (no remove)
        calls.clear()
        inspector.update_vocabulary_term("WidgetOps", "WidgetOps", ["widget ops", "widgit"], old_sounds_like=["widget ops"], runner=ok_runner)
        self.assertEqual(calls, [["hex", "vocabulary", "add", "WidgetOps", "--sounds-like", "widget ops,widgit", "--json"]])

        # Removing an alias or renaming: remove old, then add new
        calls.clear()
        inspector.update_vocabulary_term("WidgetOps", "WidgetOps", ["widgit"], old_sounds_like=["widget ops"], runner=ok_runner)
        self.assertEqual(calls, [
            ["hex", "vocabulary", "remove", "WidgetOps", "--json"],
            ["hex", "vocabulary", "add", "WidgetOps", "--sounds-like", "widgit", "--json"],
        ])

        calls.clear()
        inspector.update_vocabulary_term("WidgetOps", "WidgetHub", ["widget hub"], old_sounds_like=["widget ops"], runner=ok_runner)
        self.assertEqual(calls, [
            ["hex", "vocabulary", "remove", "WidgetOps", "--json"],
            ["hex", "vocabulary", "add", "WidgetHub", "--sounds-like", "widget hub", "--json"],
        ])

        with self.assertRaises(ValueError):
            inspector.add_vocabulary_term("   ", runner=ok_runner)

        def fail_runner(args, **_kwargs):
            return CompletedProcess(args, 1, stdout='{"status": "error", "message": "Hex is stopped"}', stderr="")

        with self.assertRaisesRegex(ValueError, "Hex is stopped"):
            inspector.remove_vocabulary_term("WidgetOps", runner=fail_runner)

    def test_format_helpers(self):
        self.assertEqual(inspector.format_duration_ms(3461), "3.5s")
        self.assertEqual(inspector.format_duration_ms(620881), "10:21")
        self.assertEqual(inspector.format_duration_ms(3725000), "1:02:05")
        self.assertEqual(inspector.format_latency_ms(308), "308ms")
        self.assertEqual(inspector.format_latency_ms(2378), "2.38s")
        self.assertEqual(inspector.format_bytes(512), "512 B")
        self.assertEqual(inspector.format_bytes(2048), "2 KB")
        self.assertEqual(inspector.format_bytes(2 * 1024 * 1024), "2.0 MB")


class WavPlayerTests(unittest.TestCase):
    def test_load_pause_seek_and_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "clip.wav"
            _write_wav(wav_path, duration_s=1.0)
            opened = []

            def opener(rate, channels, sampwidth):
                proc = FakeProcess(hold_event=threading.Event())
                opened.append((rate, channels, sampwidth, proc))
                return proc

            player = inspector.WavPlayer(opener=opener)
            player.load_and_play(wav_path, label="#99 · 1.0s", entry_id=99)
            deadline = time.monotonic() + 1.0
            while not opened and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(opened), 1)
            self.assertEqual(opened[0][:3], (16000, 1, 2))
            status = player.status()
            self.assertTrue(status["has_audio"])
            self.assertEqual(status["label"], "#99 · 1.0s")
            self.assertEqual(status["entry_id"], 99)

            player.pause()
            self.assertFalse(player.status()["playing"])
            player.seek(0.6)
            self.assertAlmostEqual(player.status()["position"], 0.6, delta=0.05)
            player.skip(-0.2)
            self.assertAlmostEqual(player.status()["position"], 0.4, delta=0.05)
            player.stop()
            self.assertEqual(player.status()["position"], 0.0)
            self.assertFalse(player.status()["playing"])
            self.assertTrue(opened[0][3].terminated)


if __name__ == "__main__":
    unittest.main()
