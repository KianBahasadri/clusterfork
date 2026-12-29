import base64
import io
import json
from pathlib import Path
from subprocess import CompletedProcess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hex"))

import clipboard_speech as speech


class ClipboardSpeechTests(unittest.TestCase):
    def setUp(self):
        self._metrics_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._metrics_dir.cleanup)
        patcher = patch.object(speech, "METRICS_LOG", Path(self._metrics_dir.name) / "metrics.jsonl")
        patcher.start()
        self.addCleanup(patcher.stop)
        pb_hist = patch.object(speech, "PLAYBACK_HISTORY_PATH", Path(self._metrics_dir.name) / "playback-history.json")
        pb_hist.start()
        self.addCleanup(pb_hist.stop)
        pb_audio = patch.object(speech, "PLAYBACK_AUDIO_DIR", Path(self._metrics_dir.name) / "playback-audio")
        pb_audio.start()
        self.addCleanup(pb_audio.stop)
        pb_state = patch.object(speech, "PLAYBACK_STATE_PATH", Path(self._metrics_dir.name) / "playback.json")
        pb_state.start()
        self.addCleanup(pb_state.stop)

    def test_choose_voice_rotates_within_core_six_without_repeating_previous(self):
        for prev in speech.VOICES:
            for _ in range(15):
                picked = speech.choose_voice(prev)
                self.assertIn(picked, speech.VOICES)
                self.assertNotEqual(picked, prev)

    def test_build_payload_requests_audio_and_prebuilt_voice(self):
        payload = speech.build_payload("Hello world.", "Charon")
        self.assertEqual(payload["contents"], [{"role": "user", "parts": [{"text": "Hello world."}]}])
        self.assertEqual(payload["generationConfig"]["responseModalities"], ["AUDIO"])
        self.assertEqual(
            payload["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"],
            "Charon",
        )

    def test_extract_pcm_chunks_decodes_inline_audio_parts(self):
        pcm1 = b"\x01\x02\x03\x04"
        pcm2 = b"\x05\x06"
        event = json.dumps({
            "candidates": [{
                "content": {
                    "parts": [
                        {"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": base64.b64encode(pcm1).decode()}},
                        {"inline_data": {"mime_type": "audio/pcm;rate=24000", "data": base64.b64encode(pcm2).decode()}},
                    ]
                }
            }]
        })
        self.assertEqual(speech.extract_pcm_chunks(event), [pcm1, pcm2])

    def test_gemini_api_key_reads_env_and_dotenv(self):
        with tempfile.TemporaryDirectory() as tmp:
            dotenv = Path(tmp) / ".env"
            dotenv.write_text('export GEMINI_API_KEY="AIza-tts-file" # comment\n', encoding="utf-8")
            with (
                patch.object(speech, "DOTENV_PATH", dotenv),
                patch.dict(speech.os.environ, {}, clear=True),
            ):
                self.assertEqual(speech.gemini_api_key(), "AIza-tts-file")
            with (
                patch.object(speech, "DOTENV_PATH", dotenv),
                patch.dict(speech.os.environ, {"GEMINI_API_KEY": " AIza-tts-env "}, clear=True),
            ):
                self.assertEqual(speech.gemini_api_key(), "AIza-tts-env")

    def test_toggle_streams_sse_pcm_to_player_and_second_toggle_stops(self):
        pcm = b"\x00\x01" * 16
        sse_lines = [
            ("data: " + json.dumps({
                "candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(pcm).decode()}}]}}]
            }) + "\n").encode("utf-8"),
            b"\n",
            b"data: [DONE]\n",
            b"",
        ]

        class FakeResponse:
            status = 200

            def __init__(self):
                self._iter = iter(sse_lines)

            def readline(self):
                return next(self._iter, b"")

        class FakeConnection:
            def __init__(self):
                self.requests = []
                self.closed = False

            def request(self, method, path, body=None, headers=None):
                self.requests.append((method, path, body, headers))

            def getresponse(self):
                return FakeResponse()

            def close(self):
                self.closed = True

        class FakePlayer:
            def __init__(self):
                self.captured = bytearray()
                class _Buf(io.BytesIO):
                    def close(buf_self):
                        self.captured.extend(buf_self.getvalue())
                        super().close()
                self.stdin = _Buf()
                self.waited = False

            def poll(self):
                return 0 if self.waited else None

            def wait(self, timeout=None):
                self.waited = True
                return 0

            def terminate(self):
                self.waited = True

            def kill(self):
                self.waited = True

        conn = FakeConnection()
        player = FakePlayer()
        notifications = []
        reader = speech.ClipboardSpeech(notify=lambda t, b: notifications.append((t, b)))

        with (
            patch.object(speech, "read_clipboard", return_value="Read this clipboard text."),
            patch.object(speech, "gemini_api_key", return_value="AIza-fixture"),
            patch.object(speech, "choose_voice", return_value="Zephyr"),
            patch.object(speech.http.client, "HTTPSConnection", return_value=conn),
            patch.object(speech, "_open_player", return_value=player),
        ):
            self.assertTrue(reader.toggle())
            reader._thread.join(timeout=3)

        self.assertEqual(notifications, [])
        self.assertTrue(conn.closed)
        if reader._play_thread is not None:
            reader._play_thread.join(timeout=3)
        self.assertTrue(player.waited)
        self.assertEqual(len(conn.requests), 1)
        method, path, body, headers = conn.requests[0]
        self.assertEqual(method, "POST")
        self.assertEqual(path, speech.TTS_STREAM_PATH)
        self.assertEqual(headers["x-goog-api-key"], "AIza-fixture")
        self.assertEqual(
            json.loads(body)["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"],
            "Zephyr",
        )

    def test_seek_skip_voice_selection_and_wav_export(self):
        import wave

        reader = speech.ClipboardSpeech(notify=lambda _t, _b: None)
        # 10 seconds of 24 kHz 16-bit mono PCM
        pcm = b"\x01\x00" * (speech.PCM_RATE * 10)
        reader._pcm = bytearray(pcm)
        reader._text = "Sample text."
        reader._active_voice = "Kore"
        reader.set_voice("Charon")

        st = reader.status()
        self.assertEqual(st["voice_choice"], "Charon")
        self.assertEqual(st["duration"], 10.0)
        self.assertEqual(st["position"], 0.0)

        self.assertEqual(reader.seek(4.0), 4.0)
        self.assertEqual(reader.skip(5.0), 9.0)
        self.assertEqual(reader.skip(5.0), 10.0)
        self.assertEqual(reader.skip(-15.0), 0.0)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "clip.wav"
            reader.export_wav(out)
            with wave.open(str(out), "rb") as w:
                self.assertEqual(w.getnchannels(), 1)
                self.assertEqual(w.getsampwidth(), 2)
                self.assertEqual(w.getframerate(), 24000)
                self.assertEqual(w.readframes(w.getnframes()), pcm)

    def test_second_toggle_cancels_active_stream_and_terminates_player(self):
        started = threading.Event()
        unblock = threading.Event()

        class BlockingResponse:
            status = 200

            def readline(self):
                started.set()
                unblock.wait(timeout=3)
                return b""

        class FakeConnection:
            def request(self, *_args, **_kwargs):
                pass

            def getresponse(self):
                return BlockingResponse()

            def close(self):
                unblock.set()

        notifications = []
        reader = speech.ClipboardSpeech(notify=lambda t, b: notifications.append((t, b)))
        with (
            patch.object(speech, "read_clipboard", return_value="Long text."),
            patch.object(speech, "gemini_api_key", return_value="AIza-fixture"),
            patch.object(speech.http.client, "HTTPSConnection", return_value=FakeConnection()),
        ):
            self.assertTrue(reader.toggle())
            self.assertTrue(started.wait(timeout=2))
            self.assertFalse(reader.toggle())
            reader._thread.join(timeout=2)
        self.assertEqual(notifications, [])

    def test_empty_clipboard_notifies_without_calling_api(self):
        notifications = []
        reader = speech.ClipboardSpeech(notify=lambda t, b: notifications.append((t, b)))
        with (
            patch.object(speech, "read_clipboard", return_value=""),
            patch.object(speech.http.client, "HTTPSConnection") as conn,
        ):
            reader.toggle()
            reader._thread.join(timeout=2)
        conn.assert_not_called()
        self.assertEqual(len(notifications), 1)
        self.assertIn("no text", notifications[0][1].lower())

    def test_read_clipboard_handles_wl_paste_success_and_failure(self):
        with patch.object(speech.subprocess, "run", return_value=CompletedProcess([], 0, stdout="  hi \n", stderr="")):
            self.assertEqual(speech.read_clipboard(), "hi")
        with patch.object(speech.subprocess, "run", return_value=CompletedProcess([], 1, stdout="", stderr="no selection")):
            self.assertEqual(speech.read_clipboard(), "")

    def test_openai_api_key_and_provider_voice_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            dotenv = Path(tmp) / ".env"
            dotenv.write_text('export OPENAI_API_KEY="sk-proj-file" # comment\n', encoding="utf-8")
            with (
                patch.object(speech, "DOTENV_PATH", dotenv),
                patch.dict(speech.os.environ, {}, clear=True),
            ):
                self.assertEqual(speech.openai_api_key(), "sk-proj-file")
            with (
                patch.object(speech, "DOTENV_PATH", dotenv),
                patch.dict(speech.os.environ, {"OPENAI_API_KEY": " sk-proj-env "}, clear=True),
            ):
                self.assertEqual(speech.openai_api_key(), "sk-proj-env")

        for prev in speech.OPENAI_VOICES:
            for _ in range(10):
                picked = speech.choose_voice(prev, provider="openai-mini")
                self.assertIn(picked, speech.OPENAI_VOICES)
                self.assertNotEqual(picked, prev)

        reader = speech.ClipboardSpeech(notify=lambda _t, _b: None)
        self.assertEqual(reader.status()["provider"], "gemini")
        reader.set_voice("Kore")
        self.assertEqual(reader.status()["voice_choice"], "Kore")
        reader.set_provider("openai-mini")
        self.assertEqual(reader.status()["provider"], "openai-mini")
        self.assertIsNone(reader.status()["voice_choice"])
        reader.set_voice("cedar")
        self.assertEqual(reader.status()["voice_choice"], "cedar")
        # Switching between OpenAI Mini and OpenAI Full preserves a valid OpenAI voice.
        reader.set_provider("openai-full")
        self.assertEqual(reader.status()["provider"], "openai-full")
        self.assertEqual(reader.status()["voice_choice"], "cedar")
        # Invalid voice for OpenAI resets to None (random)
        reader.set_voice("Kore")
        self.assertIsNone(reader.status()["voice_choice"])

        # Provider and voice choice persist across restarts.
        reader.set_voice("cedar")
        restarted = speech.ClipboardSpeech(notify=lambda _t, _b: None)
        self.assertEqual(restarted.status()["provider"], "openai-full")
        self.assertEqual(restarted.status()["voice_choice"], "cedar")
        restarted.set_provider("gemini")
        restarted_again = speech.ClipboardSpeech(notify=lambda _t, _b: None)
        self.assertEqual(restarted_again.status()["provider"], "gemini")
        self.assertIsNone(restarted_again.status()["voice_choice"])

    def test_openai_realtime_streams_pcm_to_player(self):
        pcm = b"\x02\x00" * 16

        class FakeWS:
            def __init__(self, host, path, headers=None, timeout=None):
                self.host = host
                self.path = path
                self.headers = headers
                self.sent = []
                self.closed = False
                self._events = iter([
                    {"type": "session.created"},
                    {"type": "session.updated"},
                    {"type": "response.output_audio.delta", "delta": base64.b64encode(pcm).decode()},
                    {"type": "response.done"},
                ])

            def send_json(self, obj):
                self.sent.append(obj)

            def recv_json(self):
                return next(self._events, None)

            def close(self):
                self.closed = True

        class FakePlayer:
            def __init__(self):
                self.captured = bytearray()
                class _Buf(io.BytesIO):
                    def close(buf_self):
                        self.captured.extend(buf_self.getvalue())
                        super().close()
                self.stdin = _Buf()
                self.waited = False

            def poll(self):
                return 0 if self.waited else None

            def wait(self, timeout=None):
                self.waited = True
                return 0

            def terminate(self):
                self.waited = True

            def kill(self):
                self.waited = True

        holder = {}

        def make_ws(host, path, headers=None, timeout=None):
            ws = FakeWS(host, path, headers=headers, timeout=timeout)
            holder["ws"] = ws
            return ws

        player = FakePlayer()
        notifications = []
        reader = speech.ClipboardSpeech(notify=lambda t, b: notifications.append((t, b)))
        reader.set_provider("openai-full")

        with (
            patch.object(speech, "read_clipboard", return_value="Read this aloud."),
            patch.object(speech, "openai_api_key", return_value="sk-fixture"),
            patch.object(speech, "choose_voice", return_value="marin"),
            patch.object(speech, "_SimpleWebSocket", side_effect=make_ws),
            patch.object(speech, "_open_player", return_value=player),
        ):
            self.assertTrue(reader.toggle())
            reader._thread.join(timeout=3)
        if reader._play_thread is not None:
            reader._play_thread.join(timeout=3)

        self.assertEqual(notifications, [])
        ws = holder["ws"]
        self.assertTrue(ws.closed)
        self.assertEqual(ws.host, speech.OPENAI_HOST)
        self.assertEqual(ws.path, f"/v1/realtime?model={speech.OPENAI_TTS_FULL_MODEL}")
        self.assertEqual(ws.headers["Authorization"], "Bearer sk-fixture")
        self.assertEqual([m["type"] for m in ws.sent], ["session.update", "conversation.item.create", "response.create"])
        self.assertEqual(ws.sent[0]["session"]["audio"]["output"]["voice"], "marin")
        self.assertEqual(bytes(player.captured), pcm)

        # Cost helper: exact OpenAI usage and Gemini intro/standard estimates.
        self.assertAlmostEqual(
            speech.estimate_tts_cost_usd(
                speech.OPENAI_TTS_MINI_MODEL,
                usage={
                    "input_token_details": {"text_tokens": 100},
                    "output_token_details": {"text_tokens": 100, "audio_tokens": 250},
                },
            ),
            (100 * 0.60 + 100 * 2.40 + 250 * 20.0) / 1e6,
            places=6,
        )
        self.assertAlmostEqual(
            speech.estimate_tts_cost_usd(
                speech.OPENAI_TTS_FULL_MODEL,
                usage={
                    "input_token_details": {"text_tokens": 100},
                    "output_token_details": {"text_tokens": 100, "audio_tokens": 250},
                },
            ),
            (100 * 4.00 + 100 * 24.00 + 250 * 64.0) / 1e6,
            places=6,
        )
        self.assertAlmostEqual(
            speech.estimate_tts_cost_usd(
                speech.TTS_MODEL,
                chars=400,
                audio_s=60.0,
                timestamp_ms=1_798_000_000_000,  # Dec 2026 intro pricing
            ),
            (100 * 0.50 + 1500 * 6.00) / 1e6,
            places=6,
        )
        self.assertEqual(reader.status()["active_voice"], "marin")


if __name__ == "__main__":
    unittest.main()
