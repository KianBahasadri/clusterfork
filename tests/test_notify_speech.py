"""Cache Kokoro-82M notifications by exact text, voice, and pronunciation settings."""

from contextlib import closing
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "bin" / "clusterfork-notify-speech"
loader = SourceFileLoader("notify_speech", str(SCRIPT))
spec = spec_from_loader(loader.name, loader)
speech = module_from_spec(spec)
loader.exec_module(speech)


class SpeechCacheTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.model = self.directory / speech.MODEL_FILE
        self.model.write_bytes(b"test model")
        self.voices = self.directory / speech.VOICES_FILE
        self.voices.write_bytes(b"test voices")
        self.enterContext(patch.object(speech, "version", return_value="test-version"))
        self.enterContext(patch.object(speech, "phoneticize_with_openrouter", return_value=None))
        self.synthesize = self.enterContext(patch.object(speech, "synthesize"))

    def rows(self):
        with closing(sqlite3.connect(self.directory / "speech.sqlite3")) as cache:
            return cache.execute(
                "SELECT text, voice, settings, wav FROM clips ORDER BY text, voice"
            ).fetchall()

    def test_normalization_and_pronunciation_overrides(self):
        self.assertEqual(speech.normalize_text("Kian"), "key on")
        self.assertEqual(speech.normalize_text("Kian 1"), "key on 1")
        self.assertEqual(speech.normalize_text("kian-academy"), "key on academy")
        self.assertEqual(speech.normalize_text("guaranine"), "gwar-uh-neen")
        self.assertEqual(speech.normalize_text("linear-mcp-proxy"), "linear M C P proxy")
        self.assertEqual(speech.normalize_text("StartHere"), "Start Here")

    def test_exact_text_and_voice_have_separate_recordings(self):
        labels = ("clusterfork", "clusterfork-1", "clusterfork 1")
        voice = ("af_heart", "en-us")
        self.synthesize.side_effect = [name.encode() for name in labels] + [b"bella clip"]
        for name in labels + labels:
            self.assertEqual(speech.cached_audio(self.directory, name, voice=voice), name.encode())
        self.assertEqual(
            speech.cached_audio(self.directory, "clusterfork", voice=("af_bella", "en-us")),
            b"bella clip",
        )
        self.assertEqual(self.synthesize.call_count, len(labels) + 1)
        self.assertEqual(
            {(text, v) for text, v, _, _ in self.rows()},
            {(name, "af_heart") for name in labels} | {("clusterfork", "af_bella")},
        )

    def test_settings_model_or_pronunciation_change_replaces_recording(self):
        voice = ("af_heart", "en-us")
        self.synthesize.side_effect = [b"first clip", b"new settings", b"new model", b"new pron"]
        self.assertEqual(speech.cached_audio(self.directory, "kian", voice=voice), b"first clip")
        self.assertEqual(self.synthesize.call_args.args[0], "key on")
        with patch.dict(speech.SYNTHESIS_OPTIONS, volume=0.5):
            self.assertEqual(speech.cached_audio(self.directory, "kian", voice=voice), b"new settings")
            self.assertEqual(speech.cached_audio(self.directory, "kian", voice=voice), b"new settings")
            self.model.write_bytes(b"updated model")
            self.assertEqual(speech.cached_audio(self.directory, "kian", voice=voice), b"new model")
            self.assertEqual(speech.cached_audio(self.directory, "kian", voice=voice), b"new model")
            with patch.dict(speech.PRONUNCIATIONS, kian="kee on"):
                self.assertEqual(speech.cached_audio(self.directory, "kian", voice=voice), b"new pron")
                self.assertEqual(self.synthesize.call_args.args[0], "kee on")
        [(text, v, settings, wav)] = self.rows()
        self.assertEqual((text, v, wav), ("kian", "af_heart", b"new pron"))
        parsed = json.loads(settings)
        self.assertEqual(parsed["synthesis"]["volume"], 0.5)
        self.assertEqual(parsed["spoken"], "kee on")
        self.assertEqual(self.synthesize.call_count, 4)

    def test_openrouter_phonetic_respelling_is_cached_across_voices_and_preserves_overrides(self):
        with patch.object(speech, "phoneticize_with_openrouter", return_value="strudel music") as llm:
            self.synthesize.side_effect = [b"heart", b"bella"]
            self.assertEqual(
                speech.cached_audio(self.directory, "strudel-music", voice=("af_heart", "en-us")),
                b"heart",
            )
            self.assertEqual(
                speech.cached_audio(self.directory, "strudel-music", voice=("af_bella", "en-us")),
                b"bella",
            )
            self.assertEqual(llm.call_count, 1)
            self.assertEqual(self.synthesize.call_args.args[0], "strudel music")
        # Reply dropping an explicit override falls back to deterministic normalization.
        self.assertEqual(
            speech._clean_phonetic_reply("kyan academy", "kian-academy", "key on academy"),
            "key on academy",
        )

    def test_failed_regeneration_never_returns_the_old_recording(self):
        voice = ("af_heart", "en-us")
        self.synthesize.side_effect = [b"old clip", ValueError("synthesis failed"), b"new clip"]
        self.assertEqual(speech.cached_audio(self.directory, "clusterfork", voice=voice), b"old clip")
        self.voices.write_bytes(b"updated voices")
        with self.assertRaisesRegex(ValueError, "synthesis failed"):
            speech.cached_audio(self.directory, "clusterfork", voice=voice)
        self.assertEqual(speech.cached_audio(self.directory, "clusterfork", voice=voice), b"new clip")
        [(text, v, _settings, wav)] = self.rows()
        self.assertEqual((text, v, wav), ("clusterfork", "af_heart", b"new clip"))

    def test_legacy_single_column_clips_table_migrates_cleanly(self):
        with closing(sqlite3.connect(self.directory / "speech.sqlite3")) as cache, cache:
            cache.execute("CREATE TABLE clips (text TEXT PRIMARY KEY, settings TEXT NOT NULL, wav BLOB NOT NULL)")
            cache.execute("INSERT INTO clips VALUES ('clusterfork', '{}', X'00')")
        self.synthesize.return_value = b"fresh kokoro"
        self.assertEqual(
            speech.cached_audio(self.directory, "clusterfork", voice=("af_heart", "en-us")),
            b"fresh kokoro",
        )
        [(text, voice, _settings, wav)] = self.rows()
        self.assertEqual((text, voice, wav), ("clusterfork", "af_heart", b"fresh kokoro"))

    def test_maximize_loudness_boosts_spiky_speech_without_clipping(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy is not installed in this test environment")
        # Quiet sine wave with one tall transient spike (simulating a plosive consonant).
        t = np.linspace(0, 0.5, 12000, dtype=np.float32)
        raw = 0.08 * np.sin(2 * np.pi * 220 * t)
        raw[500] = 0.95
        leveled = speech._maximize_loudness(raw, target_rms=0.45, peak_ceiling=0.99, volume=1.0)
        self.assertLessEqual(float(np.max(np.abs(leveled))), 0.99 + 1e-5)
        self.assertGreater(float(np.sqrt(np.mean(leveled * leveled))), 0.35)


class OpenRouterPhoneticTests(unittest.TestCase):
    def test_phoneticize_with_openrouter_posts_chat_completion_and_fails_open(self):
        import http.client
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import os
        from threading import Thread

        seen = []
        reply = {"status": 200, "body": {"choices": [{"message": {"content": "stroo-del music"}}]}}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                seen.append((self.path, self.headers.get("Authorization"), json.loads(self.rfile.read(length))))
                payload = json.dumps(reply["body"]).encode("utf-8")
                self.send_response(reply["status"])
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        with (
            patch.object(speech, "_openrouter_connection",
                         side_effect=lambda timeout: http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=timeout)),
            patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-fixture"}),
        ):
            self.assertEqual(
                speech.phoneticize_with_openrouter("strudel-music", "strudel music", timeout=2.0),
                "stroo-del music",
            )
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][0], "/api/v1/chat/completions")
            self.assertEqual(seen[0][1], "Bearer sk-or-fixture")
            self.assertEqual(seen[0][2]["model"], "deepseek/deepseek-v4.1-flash")
            self.assertEqual(seen[0][2]["reasoning"], {"enabled": False})
            self.assertEqual(seen[0][2]["provider"], speech.PHONETIC_PROVIDERS)
            reply["status"] = 500
            self.assertIsNone(speech.phoneticize_with_openrouter("strudel-music", "strudel music", timeout=2.0))

        with (
            patch.object(speech, "_openrouter_api_key", return_value=""),
            patch.object(speech, "_openrouter_connection") as connect,
        ):
            self.assertIsNone(speech.phoneticize_with_openrouter("strudel-music", "strudel music", timeout=2.0))
            connect.assert_not_called()
