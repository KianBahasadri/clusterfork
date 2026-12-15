"""Stream clipboard text aloud via Google AI Studio Gemini TTS and PipeWire."""

import base64
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import random
import re
import shlex
import subprocess
import threading
import time
import wave


GEMINI_HOST = "generativelanguage.googleapis.com"
TTS_MODEL = "gemini-3.8-flash-lite-tts"
TTS_STREAM_PATH = f"/v1beta/models/{TTS_MODEL}:streamGenerateContent?alt=sse"
VOICES = ("Puck", "Charon", "Kore", "Fenrir", "Aoede", "Zephyr")
PCM_RATE = 24000
PCM_CHANNELS = 1
PCM_SAMPLE_WIDTH = 2
PCM_FORMAT = "s16"
PCM_BYTES_PER_SECOND = PCM_RATE * PCM_CHANNELS * PCM_SAMPLE_WIDTH
PLAYBACK_LATENCY = "50ms"
PLAYBACK_CHUNK_BYTES = 4800
DOTENV_PATH = Path.home() / ".config/clusterfork/.env"
METRICS_LOG = Path.home() / ".local/share/hex/metrics.jsonl"
CLIPBOARD_TIMEOUT_SECONDS = 3.0
STREAM_TIMEOUT_SECONDS = 20.0
MAX_CHARS = 12000


def gemini_api_key():
    if "GEMINI_API_KEY" in os.environ:
        return os.environ["GEMINI_API_KEY"].strip()
    token = ""
    if DOTENV_PATH.is_file():
        pattern = re.compile(r"^\s*(?:export\s+)?GEMINI_API_KEY\s*=(.*)$")
        for line in DOTENV_PATH.read_text(encoding="utf-8").splitlines():
            match = pattern.match(line)
            if match:
                parts = shlex.split(match[1], comments=True)
                if len(parts) > 1:
                    raise ValueError(f"quote the value of GEMINI_API_KEY in {DOTENV_PATH}")
                token = parts[0] if parts else ""
    return token.strip()


def read_clipboard():
    try:
        result = subprocess.run(
            ["wl-paste", "--no-newline"],
            capture_output=True, text=True, timeout=CLIPBOARD_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def choose_voice(previous=None):
    pool = [voice for voice in VOICES if voice != previous] or list(VOICES)
    return random.choice(pool)


def build_payload(text, voice):
    return {
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {
                        "voiceName": voice,
                    }
                }
            },
        },
    }


def extract_pcm_chunks(event_json):
    data = json.loads(event_json)
    chunks = []
    for candidate in data.get("candidates") or ():
        if not isinstance(candidate, dict):
            continue
        content = candidate.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        for part in parts or ():
            if not isinstance(part, dict):
                continue
            inline = part.get("inlineData") or part.get("inline_data")
            encoded = inline.get("data") if isinstance(inline, dict) else None
            if isinstance(encoded, str) and encoded:
                chunks.append(base64.b64decode(encoded))
    return chunks


def _record_metric(record):
    try:
        METRICS_LOG.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(METRICS_LOG, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "a", encoding="utf-8") as log:
            log.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _notify(title, body):
    try:
        subprocess.Popen(
            ["notify-send", "--app-name", "Hex", title, body],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


def _open_player():
    return subprocess.Popen(
        [
            "pw-cat", "--playback", "--raw",
            "--rate", str(PCM_RATE),
            "--channels", str(PCM_CHANNELS),
            "--format", PCM_FORMAT,
            "--latency", PLAYBACK_LATENCY,
            "-",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _terminate_player(player):
    if player is None:
        return
    try:
        if player.stdin is not None and not player.stdin.closed:
            player.stdin.close()
    except OSError:
        pass
    if player.poll() is None:
        try:
            player.terminate()
            player.wait(timeout=0.5)
        except (OSError, subprocess.SubprocessError):
            try:
                player.kill()
                player.wait(timeout=0.5)
            except (OSError, subprocess.SubprocessError):
                pass


class ClipboardSpeech:
    """Streaming TTS reader with in-memory PCM buffering for seek, pause, and WAV export."""

    def __init__(self, notify=_notify):
        self._lock = threading.Lock()
        self._data_ready = threading.Condition(self._lock)
        self._notify = notify
        self._voice_choice = None
        self._last_voice = None
        self._active_voice = None
        self._text = ""
        self._pcm = bytearray()
        self._streaming = False
        self._playing = False
        self._play_offset = 0.0
        self._play_started_at = None
        self._stream_gen = 0
        self._play_gen = 0
        self._stream_cancel = None
        self._play_cancel = None
        self._connection = None
        self._player = None
        self._thread = None
        self._play_thread = None

    def set_voice(self, choice):
        with self._lock:
            self._voice_choice = choice if choice in VOICES else None

    def _duration_locked(self):
        return len(self._pcm) / PCM_BYTES_PER_SECOND

    def _position_locked(self):
        duration = self._duration_locked()
        pos = self._play_offset
        if self._playing and self._play_started_at is not None:
            pos += max(0.0, time.monotonic() - self._play_started_at)
        return min(pos, duration) if duration > 0 else 0.0

    def status(self):
        with self._lock:
            return {
                "text": self._text,
                "voice_choice": self._voice_choice,
                "active_voice": self._active_voice,
                "playing": self._playing,
                "streaming": self._streaming,
                "position": self._position_locked(),
                "duration": self._duration_locked(),
                "has_audio": bool(self._pcm),
            }

    def _stop_player_locked(self):
        self._play_gen += 1
        if self._playing:
            self._play_offset = self._position_locked()
        self._playing = False
        self._play_started_at = None
        play_cancel = self._play_cancel
        self._play_cancel = None
        player = self._player
        self._player = None
        self._data_ready.notify_all()
        return play_cancel, player

    def pause(self):
        with self._lock:
            if not self._playing:
                return False
            play_cancel, player = self._stop_player_locked()
        if play_cancel is not None:
            play_cancel.set()
        _terminate_player(player)
        return True

    def stop(self):
        with self._lock:
            was_active = self._streaming or self._playing
            if not was_active:
                return False
            self._stream_gen += 1
            self._streaming = False
            stream_cancel = self._stream_cancel
            self._stream_cancel = None
            connection = self._connection
            self._connection = None
            play_cancel, player = self._stop_player_locked()
            self._data_ready.notify_all()
        if stream_cancel is not None:
            stream_cancel.set()
        if play_cancel is not None:
            play_cancel.set()
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass
        _terminate_player(player)
        print("Clipboard speech stopped.", flush=True)
        return True

    def toggle(self):
        if self.stop():
            return False
        return self.speak()

    def speak(self, text=None, voice=None):
        self.stop()
        stream_cancel = threading.Event()
        with self._lock:
            chosen = voice if voice in VOICES else (
                self._voice_choice if self._voice_choice in VOICES else choose_voice(self._last_voice)
            )
            self._last_voice = chosen
            self._active_voice = chosen
            self._stream_gen += 1
            gen = self._stream_gen
            self._streaming = True
            self._stream_cancel = stream_cancel
            self._pcm = bytearray()
            self._play_offset = 0.0
            self._play_started_at = None
            if text is not None:
                self._text = text.strip()
            thread = threading.Thread(
                target=self._stream_worker, args=(gen, text, chosen, stream_cancel), daemon=True,
            )
            self._thread = thread
        thread.start()
        return True

    def play_from(self, seconds):
        with self._lock:
            if not self._pcm and not self._streaming:
                return False
            duration = self._duration_locked()
            clamped = max(0.0, min(float(seconds), duration)) if duration > 0 else 0.0
            play_cancel, player = self._stop_player_locked()
            new_cancel = threading.Event()
            self._play_gen += 1
            pgen = self._play_gen
            self._play_cancel = new_cancel
            self._playing = True
            self._play_offset = clamped
            self._play_started_at = None
            byte_offset = (int(clamped * PCM_BYTES_PER_SECOND) // PCM_SAMPLE_WIDTH) * PCM_SAMPLE_WIDTH
            thread = threading.Thread(
                target=self._play_worker, args=(pgen, byte_offset, new_cancel), daemon=True,
            )
            self._play_thread = thread
        if play_cancel is not None:
            play_cancel.set()
        _terminate_player(player)
        thread.start()
        return True

    def toggle_play_pause(self):
        with self._lock:
            if self._playing:
                should_pause = True
                pos = 0.0
            else:
                should_pause = False
                duration = self._duration_locked()
                if not self._pcm and not self._streaming:
                    return False
                pos = 0.0 if (duration > 0 and self._play_offset >= duration - 0.05) else self._play_offset
        if should_pause:
            self.pause()
            return False
        return self.play_from(pos)

    def seek(self, seconds):
        with self._lock:
            duration = self._duration_locked()
            clamped = max(0.0, min(float(seconds), duration)) if duration > 0 else 0.0
            was_playing = self._playing
            if not was_playing:
                self._play_offset = clamped
                return clamped
        self.play_from(clamped)
        return clamped

    def skip(self, delta_seconds):
        with self._lock:
            target = self._position_locked() + float(delta_seconds)
        return self.seek(target)

    def export_wav(self, path):
        with self._lock:
            pcm = bytes(self._pcm)
        if not pcm:
            raise ValueError("No audio available to export.")
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(destination), "wb") as wav_file:
            wav_file.setnchannels(PCM_CHANNELS)
            wav_file.setsampwidth(PCM_SAMPLE_WIDTH)
            wav_file.setframerate(PCM_RATE)
            wav_file.writeframes(pcm)
        return destination

    def _play_worker(self, pgen, start_byte, cancel):
        player = None
        cursor = start_byte
        try:
            while not cancel.is_set():
                with self._data_ready:
                    while not cancel.is_set() and cursor >= len(self._pcm) and self._streaming:
                        self._data_ready.wait(timeout=0.1)
                    if cancel.is_set() or self._play_gen != pgen:
                        return
                    if cursor >= len(self._pcm):
                        break
                    chunk = bytes(self._pcm[cursor:cursor + PLAYBACK_CHUNK_BYTES])
                    cursor += len(chunk)
                if player is None:
                    player = _open_player()
                    with self._lock:
                        if cancel.is_set() or self._play_gen != pgen:
                            _terminate_player(player)
                            player = None
                            return
                        self._player = player
                        self._play_started_at = time.monotonic()
                player.stdin.write(chunk)
                player.stdin.flush()
            if player is not None and not cancel.is_set():
                player.stdin.close()
                player.wait()
        except OSError:
            pass
        finally:
            if cancel.is_set():
                _terminate_player(player)
            with self._lock:
                if self._play_gen == pgen:
                    if not cancel.is_set():
                        self._play_offset = self._duration_locked()
                    self._playing = False
                    self._play_started_at = None
                    if self._player is player:
                        self._player = None

    def _stream_worker(self, gen, explicit_text, voice, cancel):
        connection = None
        try:
            text = read_clipboard() if explicit_text is None else explicit_text.strip()
            if not text:
                self._notify("Clipboard speech", "Clipboard has no text to read.")
                return
            if len(text) > MAX_CHARS:
                text = text[:MAX_CHARS]
            api_key = gemini_api_key()
            if not api_key:
                self._notify("Clipboard speech", "GEMINI_API_KEY is missing.")
                return
            if cancel.is_set():
                return
            with self._lock:
                if self._stream_gen != gen:
                    return
                self._text = text
            started_at = time.monotonic()
            ttfa_ms = None
            print(f"Clipboard speech started ({voice}, {len(text)} chars).", flush=True)
            connection = http.client.HTTPSConnection(GEMINI_HOST, 443, timeout=STREAM_TIMEOUT_SECONDS)
            with self._lock:
                if cancel.is_set() or self._stream_gen != gen:
                    return
                self._connection = connection
            body = json.dumps(build_payload(text, voice), ensure_ascii=False).encode("utf-8")
            headers = {
                "Accept": "text/event-stream",
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            }
            connection.request("POST", TTS_STREAM_PATH, body=body, headers=headers)
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Gemini TTS returned HTTP {response.status}")
            started_playback = False
            chunk_count = 0
            while not cancel.is_set():
                raw_line = response.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                payload_text = line[5:].strip()
                if not payload_text or payload_text == "[DONE]":
                    continue
                chunks = extract_pcm_chunks(payload_text)
                if not chunks:
                    continue
                with self._data_ready:
                    if cancel.is_set() or self._stream_gen != gen:
                        return
                    for pcm in chunks:
                        self._pcm.extend(pcm)
                    chunk_count += len(chunks)
                    self._data_ready.notify_all()
                if not started_playback:
                    started_playback = True
                    ttfa_ms = round((time.monotonic() - started_at) * 1000)
                    print(f"Clipboard speech first audio chunk in {ttfa_ms}ms.", flush=True)
                    self.play_from(0.0)
            if started_playback and not cancel.is_set():
                total_ms = round((time.monotonic() - started_at) * 1000)
                with self._lock:
                    audio_s = self._duration_locked()
                _record_metric({
                    "kind": "tts",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "model": TTS_MODEL,
                    "voice": voice,
                    "chars": len(text),
                    "ttfa_ms": ttfa_ms,
                    "total_ms": total_ms,
                    "audio_s": round(audio_s, 2),
                    "ok": True,
                })
                print(
                    f"Clipboard speech stream finished ({chunk_count} chunks, {audio_s:.1f}s audio in {total_ms}ms).",
                    flush=True,
                )
            elif not started_playback and not cancel.is_set():
                _record_metric({
                    "kind": "tts",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "model": TTS_MODEL,
                    "voice": voice,
                    "chars": len(text),
                    "ttfa_ms": None,
                    "total_ms": round((time.monotonic() - started_at) * 1000),
                    "audio_s": 0.0,
                    "ok": False,
                    "error": "NoAudio",
                })
                self._notify("Clipboard speech", "Gemini TTS returned no audio.")
        except Exception as error:
            if not cancel.is_set():
                _record_metric({
                    "kind": "tts",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "model": TTS_MODEL,
                    "voice": voice,
                    "chars": len(text) if "text" in locals() and isinstance(text, str) else 0,
                    "ttfa_ms": ttfa_ms if "ttfa_ms" in locals() else None,
                    "total_ms": round((time.monotonic() - started_at) * 1000) if "started_at" in locals() else 0,
                    "audio_s": 0.0,
                    "ok": False,
                    "error": type(error).__name__,
                })
                print(f"Clipboard speech failed ({type(error).__name__}): {error}", flush=True)
                self._notify("Clipboard speech failed", str(error))
        finally:
            if connection is not None:
                try:
                    connection.close()
                except OSError:
                    pass
            with self._data_ready:
                if self._stream_gen == gen:
                    self._streaming = False
                    self._stream_cancel = None
                    self._connection = None
                    self._data_ready.notify_all()
