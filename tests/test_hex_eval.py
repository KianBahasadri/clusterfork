import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hex"))

import clipboard_speech as speech
import contextual_rewrite as rewrite
import eval as hex_eval


class HexEvalTests(unittest.TestCase):
    def test_summarize_asr_and_rewrite_history(self):
        entries = [
            {
                "id": 1,
                "kind": "dictation",
                "model": "Parakeet v3",
                "audio_ms": 10000,
                "inference_ms": 400,
                "raw_text": "What is the status of the deploy?",
                "final_text": "What is the status of the deploy?",
                "processing": {"latency_ms": 20},
            },
            {
                "id": 2,
                "kind": "dictation",
                "model": "Parakeet Unified English",
                "audio_ms": 10000,
                "inference_ms": 250,
                "raw_text": "What is the status of the deploy",
                "final_text": "What is the status of the deploy",
                "processing": {"latency_ms": 15},
            },
            {
                "id": 3,
                "kind": "dictation",
                "model": "Parakeet v3",
                "audio_ms": 20000,
                "inference_ms": 600,
                "raw_text": " ".join(["word"] * 60) + " re- done.",
                "final_text": " ".join(["word"] * 45) + "\u2014done.",
                "processing": {"latency_ms": 1200},
            },
        ]
        asr = {r["model"]: r for r in hex_eval.summarize_asr_history(entries)}
        self.assertEqual(asr["Parakeet v3"]["count"], 2)
        self.assertEqual(asr["Parakeet v3"]["end_punct_pct"], 100.0)
        self.assertEqual(asr["Parakeet v3"]["q_mark_pct"], 100.0)
        self.assertEqual(asr["Parakeet v3"]["cutoff_pct"], 50.0)
        self.assertEqual(asr["Parakeet Unified English"]["end_punct_pct"], 0.0)
        self.assertEqual(asr["Parakeet Unified English"]["q_mark_pct"], 0.0)

        rh = hex_eval.summarize_rewrite_history(entries)
        self.assertEqual(rh["count"], 1)
        self.assertEqual(rh["p50_ms"], 1200)
        self.assertEqual(rh["emdash_added_pct"], 100.0)
        self.assertEqual(rh["cutoff_kept"], 0)

    def test_summarize_rewrite_and_tts_metrics(self):
        rows = [
            {
                "kind": "rewrite",
                "model": "deepseek/deepseek-v4.1-flash",
                "variant": "none",
                "prompt_sha": "abcd1234",
                "raw_words": 100,
                "final_words": 70,
                "latency_ms": 900,
                "emdash_added": 0,
                "refusal_fallback": False,
                "ok": True,
            },
            {
                "kind": "rewrite",
                "model": "deepseek/deepseek-v4.1-flash",
                "variant": "none",
                "prompt_sha": "abcd1234",
                "raw_words": 80,
                "final_words": 80,
                "latency_ms": 2000,
                "emdash_added": 0,
                "refusal_fallback": False,
                "ok": False,
            },
            {
                "kind": "tts",
                "model": "gemini-3.8-flash-lite-tts",
                "voice": "Puck",
                "chars": 120,
                "ttfa_ms": 420,
                "total_ms": 1200,
                "audio_s": 6.0,
                "ok": True,
            },
        ]
        rew = hex_eval.summarize_rewrite_metrics(rows)
        self.assertEqual(len(rew), 1)
        self.assertEqual(rew[0]["prompt_sha"], "abcd1234")
        self.assertEqual(rew[0]["error_pct"], 50.0)
        self.assertEqual(rew[0]["p50_ms"], 900)
        self.assertEqual(rew[0]["emdash_pct"], 0.0)

        tts = hex_eval.summarize_tts_metrics(rows)
        self.assertEqual(len(tts), 1)
        self.assertEqual(tts[0]["voice"], "Puck")
        self.assertEqual(tts[0]["p50_ttfa_ms"], 420)
        self.assertEqual(tts[0]["median_rtf"], 0.2)

    def test_eval_suite_has_at_least_25_valid_cases(self):
        cases, history = hex_eval.load_eval_suite()
        self.assertGreaterEqual(len(cases), 25)
        self.assertGreaterEqual(len(history), 3)
        names = [c["name"] for c in cases]
        self.assertEqual(len(names), len(set(names)))
        for case in cases:
            self.assertTrue(case["transcript"].strip(), case["name"])
            self.assertTrue(case["focus"].strip(), case["name"])
            self.assertIsInstance(case["must_match"], list)
            self.assertIsInstance(case["must_not_match"], list)

    def test_evaluate_rewrite_rubric_catches_real_regressions(self):
        by_name = {c["name"]: c for c in hex_eval.REWRITE_CASES}
        bad_01 = (
            "The worker should not hold session logs in RAM\u2014it should be persistent data. "
            "Put it in .local/share. Maybe cache them under /tmp? No, not even there."
        )
        verdict = hex_eval.evaluate_rewrite_output(by_name["01_self_correction_multi_cancel"], bad_01)
        self.assertFalse(verdict["passed"])
        self.assertTrue(any("/tmp" in f for f in verdict["failures"]))

        good_01 = "That's terrible. The worker shouldn't hold session logs in RAM. It should be persistent data, wherever app data normally goes like .local/share. I'm not sure, I forget."
        self.assertTrue(hex_eval.evaluate_rewrite_output(by_name["01_self_correction_multi_cancel"], good_01)["passed"])

        bad_02 = (
            "I don't write textbook\u2014what the fuck does that mean\u2014whatever. "
            "Why is that it? Keep the animated carousel and I'm sure you understand how I would re\u2014so go ahead."
        )
        verdict = hex_eval.evaluate_rewrite_output(by_name["02_cutoff_false_start_and_voice"], bad_02)
        self.assertFalse(verdict["passed"])
        self.assertGreaterEqual(len(verdict["failures"]), 4)

        good_02 = (
            "These release notes aren't in my voice. I don't write like a textbook. "
            "What the fuck could that possibly mean? Just do a rewrite, matter-of-fact, one idea at a time. "
            "This whole draft is dog shit right now, but I'm sure you understand how I would rewrite it, so go ahead."
        )
        self.assertTrue(hex_eval.evaluate_rewrite_output(by_name["02_cutoff_false_start_and_voice"], good_02)["passed"])

    def test_parse_judge_json_and_rewrite_with_mocked_agy_judge(self):
        parsed = hex_eval.parse_judge_json(
            '```json\n{"verdicts": [{"case": "01_self_correction_multi_cancel", "score": 5, "pass": true, "issues": []}]}\n```'
        )
        self.assertEqual(parsed["01_self_correction_multi_cancel"]["score"], 5)
        self.assertTrue(parsed["01_self_correction_multi_cancel"]["pass"])

        with tempfile.TemporaryDirectory() as tmp:
            settings = Path(tmp) / "settings.json"
            settings.write_text(json.dumps({
                "dictation_processing": {"default_mode": {"post_processing": {
                    "prompt": "Keep my voice.", "model": "gemini/gemini-3.8-flash",
                    "variant": "none", "deadline_seconds": 30,
                }}},
                "vocabulary": [],
            }), encoding="utf-8")
            good_out = "The worker should not hold session logs in RAM. It should be persistent data in .local/share. I forget."
            fake_verdicts = {
                "01_self_correction_multi_cancel": {"score": 3, "pass": False, "issues": ["Dropped tone"]},
            }
            buf = io.StringIO()
            with (
                patch.object(rewrite, "generate_from_gemini", return_value=good_out),
                patch.object(hex_eval, "judge_with_agy", return_value=fake_verdicts) as mock_judge,
                patch("sys.stdout", buf),
            ):
                rc = hex_eval.main([
                    "rewrite", "--cases", "01_", "--runs", "2", "--judge",
                    "--settings", str(settings), "--json",
                ])
            self.assertEqual(rc, 1)
            self.assertEqual(mock_judge.call_count, 2)
            out = json.loads(buf.getvalue())
            self.assertEqual(out["total"], 2)
            self.assertEqual(out["regex_passed"], 2)
            self.assertEqual(out["passed"], 0)
            self.assertEqual(out["judge_avg_score"], 3.0)

    def test_report_and_asr_subcommands_run_offline_with_mocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history = root / "history.json"
            audio_dir = root / "audio"
            audio_dir.mkdir()
            (audio_dir / "10.wav").write_bytes(b"RIFF")
            settings = root / "settings.json"
            metrics = root / "metrics.jsonl"
            history.write_text(json.dumps({
                "entries": [{
                    "id": 10,
                    "kind": "dictation",
                    "model": "Parakeet v3",
                    "audio_ms": 4000,
                    "inference_ms": 300,
                    "raw_text": "Can you check Guaranine status?",
                    "final_text": "Can you check Guaranine status?",
                    "processing": {"latency_ms": 10},
                }]
            }), encoding="utf-8")
            settings.write_text(json.dumps({"vocabulary": [{"term": "Guaranine"}]}), encoding="utf-8")
            metrics.write_text(json.dumps({
                "kind": "tts", "model": "gemini-3.8-flash-lite-tts", "voice": "Kore",
                "chars": 50, "ttfa_ms": 310, "total_ms": 900, "audio_s": 3.0, "ok": True,
            }) + "\n", encoding="utf-8")

            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = hex_eval.main(["report", "--history", str(history), "--metrics", str(metrics), "--json"])
            self.assertEqual(rc, 0)
            rep = json.loads(buf.getvalue())
            self.assertEqual(rep["asr_history"][0]["model"], "Parakeet v3")
            self.assertEqual(rep["tts_metrics"][0]["voice"], "Kore")

            buf = io.StringIO()
            fake_out = {"ms": 220, "text": "Can you check Guaranine status?"}
            with patch.object(hex_eval, "transcribe_clip", return_value=fake_out), patch("sys.stdout", buf):
                rc = hex_eval.main([
                    "asr", "--models", "parakeet_v3", "--ids", "10",
                    "--history", str(history), "--audio-dir", str(audio_dir),
                    "--settings", str(settings), "--json",
                ])
            self.assertEqual(rc, 0)
            asr_out = json.loads(buf.getvalue())
            self.assertEqual(asr_out["results"][0]["vocab_hits"], 1)
            self.assertEqual(asr_out["results"][0]["q_mark_pct"], 100.0)

    def test_contextual_rewrite_records_metrics_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = root / "settings.json"
            metrics = root / "metrics.jsonl"
            settings.write_text(json.dumps({
                "dictation_processing": {"default_mode": {"post_processing": {
                    "prompt": "Keep my voice.", "model": "deepseek/deepseek-v4.1-flash",
                    "variant": "none", "deadline_seconds": 30,
                }}},
                "vocabulary": [],
            }), encoding="utf-8")
            text = " ".join(["hello"] * 55)
            with (
                patch.object(rewrite, "SETTINGS_PATH", settings),
                patch.object(rewrite, "METRICS_LOG", metrics),
                patch.object(rewrite, "read_history", return_value=[]),
                patch.object(rewrite, "generate", return_value="Hello there\u2014cleaned up."),
            ):
                out = rewrite.rewrite(text, {})
            self.assertEqual(out, "Hello there\u2014cleaned up.")
            rows = hex_eval.load_metrics(metrics)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["kind"], "rewrite")
            self.assertEqual(rows[0]["model"], "deepseek/deepseek-v4.1-flash")
            self.assertEqual(rows[0]["emdash_added"], 1)
            self.assertEqual(len(rows[0]["prompt_sha"]), 8)
            self.assertTrue(rows[0]["ok"])

    def test_prompt_and_vocabulary_include_regression_fixes(self):
        hex_dir = Path(__file__).resolve().parents[1] / "hex"
        prompt = (hex_dir / "prompt.md").read_text(encoding="utf-8")
        self.assertIn("avoid adding em-dashes", prompt)
        self.assertIn("never keep or relocate a cancelled option", prompt)
        self.assertIn("mid-word cutoffs", prompt)

        vocab = json.loads((hex_dir / "vocabulary.json").read_text(encoding="utf-8"))
        by_term = {entry["term"]: entry for entry in vocab}
        self.assertIn("key on", by_term["Kian"]["sounds_like"])
        self.assertIn("on queue", by_term["onQ"]["sounds_like"])

    def test_clipboard_speech_record_metric_helper_writes_private_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            metrics = Path(tmp) / "metrics.jsonl"
            with patch.object(speech, "METRICS_LOG", metrics):
                speech._record_metric({"kind": "tts", "voice": "Puck", "ttfa_ms": 250, "ok": True})
            rows = hex_eval.load_metrics(metrics)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["voice"], "Puck")
            self.assertEqual(metrics.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
