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
import socket
import ssl
import struct
import subprocess
import threading
import time
import wave


GEMINI_HOST = "generativelanguage.googleapis.com"
TTS_MODEL = "gemini-3.8-flash-lite-tts"
TTS_STREAM_PATH = f"/v1beta/models/{TTS_MODEL}:streamGenerateContent?alt=sse"
VOICES = ("Puck", "Charon", "Kore", "Fenrir", "Aoede", "Zephyr")
OPENAI_HOST = "api.openai.com"
OPENAI_TTS_MINI_MODEL = "gpt-realtime-2.1-mini"
OPENAI_TTS_FULL_MODEL = "gpt-realtime-2.1"
OPENAI_VOICES = ("marin", "cedar", "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse")
OPENAI_TTS_INSTRUCTIONS = (
    "You are a verbatim text-to-speech reader. Read the exact user text aloud word-for-word, "
    "naturally and clearly. Do not add commentary, greetings, or changes, and do not skip or "
    "paraphrase any words."
)
PROVIDER_OPTIONS = (
    ("gemini", "Gemini", "gemini", TTS_MODEL, VOICES),
    ("openai-mini", "OpenAI Mini", "openai", OPENAI_TTS_MINI_MODEL, OPENAI_VOICES),
    ("openai-full", "OpenAI Full", "openai", OPENAI_TTS_FULL_MODEL, OPENAI_VOICES),
)
PROVIDERS = tuple(item[0] for item in PROVIDER_OPTIONS)
PROVIDER_LABELS = {item[0]: item[1] for item in PROVIDER_OPTIONS}
PROVIDER_API = {item[0]: item[2] for item in PROVIDER_OPTIONS}
PROVIDER_MODELS = {item[0]: item[3] for item in PROVIDER_OPTIONS}
PROVIDER_VOICES = {item[0]: item[4] for item in PROVIDER_OPTIONS}
# Pricing per 1M tokens (USD): (text_in, text_out, audio_out, audio_tokens_per_sec)
GEMINI_INTRO_END_MS = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
PCM_RATE = 24000
PCM_CHANNELS = 1
PCM_SAMPLE_WIDTH = 2
PCM_FORMAT = "s16"
PCM_BYTES_PER_SECOND = PCM_RATE * PCM_CHANNELS * PCM_SAMPLE_WIDTH
PLAYBACK_LATENCY = "50ms"
PLAYBACK_CHUNK_BYTES = 4800
DOTENV_PATH = Path.home() / ".config/clusterfork/.env"
METRICS_LOG = Path.home() / ".local/share/hex/metrics.jsonl"
PLAYBACK_HISTORY_PATH = Path.home() / ".local/share/hex/playback-history.json"
PLAYBACK_AUDIO_DIR = Path.home() / ".local/share/hex/playback-audio"
PLAYBACK_STATE_PATH = Path.home() / ".local/state/hex/playback.json"
MAX_PLAYBACK_HISTORY = 50
CLIPBOARD_TIMEOUT_SECONDS = 3.0
STREAM_TIMEOUT_SECONDS = 20.0
MAX_CHARS = 12000


def _read_dotenv_key(name):
    if name in os.environ:
        return os.environ[name].strip()
    token = ""
    if DOTENV_PATH.is_file():
        pattern = re.compile(rf"^\s*(?:export\s+)?{re.escape(name)}\s*=(.*)$")
        for line in DOTENV_PATH.read_text(encoding="utf-8").splitlines():
            match = pattern.match(line)
            if match:
                parts = shlex.split(match[1], comments=True)
                if len(parts) > 1:
                    raise ValueError(f"quote the value of {name} in {DOTENV_PATH}")
                token = parts[0] if parts else ""
    return token.strip()


def gemini_api_key():
    return _read_dotenv_key("GEMINI_API_KEY")


def openai_api_key():
    return _read_dotenv_key("OPENAI_API_KEY")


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


def choose_voice(previous=None, provider="gemini"):
    voices = PROVIDER_VOICES.get(provider, VOICES)
    pool = [voice for voice in voices if voice != previous] or list(voices)
    return random.choice(pool)


class _SimpleWebSocket:
    """Minimal stdlib RFC 6455 TLS WebSocket client for OpenAI Realtime audio."""

    def __init__(self, host, path, *, headers=None, timeout=STREAM_TIMEOUT_SECONDS, _sock=None):
        self._buf = bytearray()
        self._closed = False
        if _sock is not None:
            self._sock = _sock
            return
        raw = socket.create_connection((host, 443), timeout=timeout)
        sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        sock.settimeout(timeout)
        self._sock = sock
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req_lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
        ]
        for name, value in (headers or {}).items():
            req_lines.append(f"{name}: {value}")
        self._sock.sendall(("\r\n".join(req_lines) + "\r\n\r\n").encode("ascii"))
        while b"\r\n\r\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                self.close()
                raise RuntimeError("WebSocket upgrade failed: connection closed.")
            self._buf.extend(chunk)
        head, _, rest = bytes(self._buf).partition(b"\r\n\r\n")
        self._buf = bytearray(rest)
        status_line = head.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
        if " 101 " not in status_line:
            self.close()
            raise RuntimeError(f"OpenAI Realtime WebSocket rejected upgrade: {status_line}")

    def _read_exact(self, count):
        while len(self._buf) < count:
            chunk = self._sock.recv(max(4096, count - len(self._buf)))
            if not chunk:
                return None
            self._buf.extend(chunk)
        out = bytes(self._buf[:count])
        del self._buf[:count]
        return out

    def _send_frame(self, opcode, payload=b""):
        mask_key = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def send_json(self, obj):
        self._send_frame(0x1, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def recv_json(self):
        message_opcode = None
        fragments = bytearray()
        while True:
            hdr = self._read_exact(2)
            if hdr is None:
                return None
            fin = bool(hdr[0] & 0x80)
            opcode = hdr[0] & 0x0F
            masked = bool(hdr[1] & 0x80)
            length = hdr[1] & 0x7F
            if length == 126:
                ext = self._read_exact(2)
                if ext is None:
                    return None
                length = struct.unpack("!H", ext)[0]
            elif length == 127:
                ext = self._read_exact(8)
                if ext is None:
                    return None
                length = struct.unpack("!Q", ext)[0]
            mask_key = self._read_exact(4) if masked else None
            if masked and mask_key is None:
                return None
            payload = self._read_exact(length) if length else b""
            if payload is None:
                return None
            if masked:
                payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
            if opcode == 0x8:  # close
                return None
            if opcode == 0x9:  # ping
                try:
                    self._send_frame(0xA, payload)
                except OSError:
                    return None
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode in (0x1, 0x2):
                message_opcode = opcode
                fragments = bytearray(payload)
            elif opcode == 0x0 and message_opcode is not None:
                fragments.extend(payload)
            else:
                continue
            if fin and message_opcode == 0x1:
                return json.loads(fragments.decode("utf-8", errors="replace"))
            if fin:
                message_opcode = None
                fragments = bytearray()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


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


def estimate_tts_cost_usd(model, *, chars=0, audio_s=0.0, usage=None, timestamp_ms=None):
    """Calculate USD cost for a TTS run from API token usage or text/audio duration."""
    if model == OPENAI_TTS_FULL_MODEL:
        in_rate, out_text_rate, out_audio_rate, audio_tps = 4.00, 24.00, 64.00, 20.0
    elif model == OPENAI_TTS_MINI_MODEL:
        in_rate, out_text_rate, out_audio_rate, audio_tps = 0.60, 2.40, 20.00, 20.0
    else:
        ts = int(timestamp_ms if timestamp_ms is not None else time.time() * 1000)
        if ts < GEMINI_INTRO_END_MS:
            in_rate, out_text_rate, out_audio_rate, audio_tps = 0.50, 0.0, 6.00, 25.0
        else:
            in_rate, out_text_rate, out_audio_rate, audio_tps = 1.00, 0.0, 12.00, 25.0

    if isinstance(usage, dict):
        if "input_token_details" in usage or "output_token_details" in usage:
            in_det = usage.get("input_token_details") or {}
            out_det = usage.get("output_token_details") or {}
            text_in = float(in_det.get("text_tokens") or 0)
            text_out = float(out_det.get("text_tokens") or 0)
            audio_out = float(out_det.get("audio_tokens") or 0)
            return round((text_in * in_rate + text_out * out_text_rate + audio_out * out_audio_rate) / 1e6, 6)
        if "promptTokenCount" in usage or "candidatesTokenCount" in usage:
            text_in = float(usage.get("promptTokenCount") or 0)
            audio_out = float(usage.get("candidatesTokenCount") or 0)
            return round((text_in * in_rate + audio_out * out_audio_rate) / 1e6, 6)

    text_in = max(0.0, float(chars)) / 4.0
    text_out = text_in if out_text_rate > 0 else 0.0
    audio_out = max(0.0, float(audio_s)) * audio_tps
    return round((text_in * in_rate + text_out * out_text_rate + audio_out * out_audio_rate) / 1e6, 6)


def _save_playback_history(*, provider, model, voice, text, pcm=b"", audio_s=0.0, ttfa_ms=None, total_ms=0, ok=True, error="", cost_usd=0.0, usage=None):
    """Persist a completed TTS run (metadata + WAV) under ~/.local/share/hex/, capped at 50."""
    try:
        PLAYBACK_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        try:
            payload = json.loads(PLAYBACK_HISTORY_PATH.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                payload = {}
        except (OSError, ValueError):
            payload = {}
        entries = payload.get("entries") if isinstance(payload.get("entries"), list) else []
        next_id = payload.get("next_id") if isinstance(payload.get("next_id"), int) else (
            max((int(e.get("id") or 0) for e in entries if isinstance(e, dict)), default=0) + 1
        )
        entry_id = next_id
        audio_file = ""
        if ok and pcm:
            PLAYBACK_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
            wav_path = PLAYBACK_AUDIO_DIR / f"{entry_id}.wav"
            with wave.open(str(wav_path), "wb") as wav_file:
                wav_file.setnchannels(PCM_CHANNELS)
                wav_file.setsampwidth(PCM_SAMPLE_WIDTH)
                wav_file.setframerate(PCM_RATE)
                wav_file.writeframes(pcm)
            audio_file = str(wav_path)
            try:
                wav_path.chmod(0o600)
            except OSError:
                pass
        entry = {
            "id": entry_id,
            "timestamp_ms": int(time.time() * 1000),
            "provider": provider,
            "model": model,
            "voice": voice,
            "text": text,
            "chars": len(text),
            "audio_s": round(float(audio_s), 2),
            "ttfa_ms": ttfa_ms,
            "total_ms": total_ms,
            "cost_usd": round(float(cost_usd), 6),
            "cost_exact": bool(usage),
            "ok": bool(ok),
            "error": error,
            "audio_path": audio_file,
        }
        if isinstance(usage, dict) and usage:
            entry["usage"] = usage
        entries.append(entry)
        if len(entries) > MAX_PLAYBACK_HISTORY:
            evicted = entries[:-MAX_PLAYBACK_HISTORY]
            entries = entries[-MAX_PLAYBACK_HISTORY:]
            for old in evicted:
                old_path = old.get("audio_path") if isinstance(old, dict) else None
                if isinstance(old_path, str) and old_path:
                    try:
                        Path(old_path).unlink(missing_ok=True)
                    except OSError:
                        pass
        tmp_path = PLAYBACK_HISTORY_PATH.with_suffix(".tmp")
        fd = os.open(tmp_path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "next_id": entry_id + 1, "entries": entries}, handle, ensure_ascii=False, indent=2)
        tmp_path.replace(PLAYBACK_HISTORY_PATH)
    except (OSError, wave.Error, ValueError, TypeError):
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


def _playback_state_path():
    xdg = os.environ.get("XDG_STATE_HOME")
    if xdg and PLAYBACK_STATE_PATH == Path.home() / ".local/state/hex/playback.json":
        return Path(xdg) / "hex/playback.json"
    return PLAYBACK_STATE_PATH


def _load_playback_state():
    path = _playback_state_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return "gemini", None
    except (OSError, ValueError):
        return "gemini", None
    provider = data.get("provider") if data.get("provider") in PROVIDERS else "gemini"
    voice_choice = data.get("voice_choice")
    if voice_choice not in PROVIDER_VOICES[provider]:
        voice_choice = None
    return provider, voice_choice


def _save_playback_state(provider, voice_choice):
    path = _playback_state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"provider": provider, "voice_choice": voice_choice}, handle, indent=2)
        tmp.replace(path)
    except OSError:
        pass


class ClipboardSpeech:
    """Streaming TTS reader with in-memory PCM buffering for seek, pause, and WAV export."""

    def __init__(self, notify=_notify):
        self._lock = threading.Lock()
        self._data_ready = threading.Condition(self._lock)
        self._notify = notify
        saved_provider, saved_voice = _load_playback_state()
        self._provider = saved_provider
        self._voice_choice = saved_voice
        self._last_voices = {}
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

    def set_provider(self, provider):
        if provider not in PROVIDERS:
            return
        with self._lock:
            if provider == self._provider:
                return
            self._provider = provider
            if self._voice_choice not in PROVIDER_VOICES[provider]:
                self._voice_choice = None
            saved = (self._provider, self._voice_choice)
        _save_playback_state(*saved)

    def set_voice(self, choice):
        with self._lock:
            voices = PROVIDER_VOICES.get(self._provider, VOICES)
            self._voice_choice = choice if choice in voices else None
            saved = (self._provider, self._voice_choice)
        _save_playback_state(*saved)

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
                "provider": self._provider,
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

    def speak(self, text=None, voice=None, provider=None):
        self.stop()
        stream_cancel = threading.Event()
        with self._lock:
            active_provider = provider if provider in PROVIDERS else self._provider
            voices = PROVIDER_VOICES[active_provider]
            last_voice = self._last_voices.get(active_provider)
            chosen = voice if voice in voices else (
                self._voice_choice if self._voice_choice in voices else choose_voice(last_voice, provider=active_provider)
            )
            self._last_voices[active_provider] = chosen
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
                target=self._stream_worker, args=(gen, text, chosen, stream_cancel, active_provider), daemon=True,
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

    def _stream_worker(self, gen, explicit_text, voice, cancel, provider="gemini"):
        connection = None
        api_provider = PROVIDER_API.get(provider, "gemini")
        model = PROVIDER_MODELS.get(provider, TTS_MODEL)
        started_at = time.monotonic()
        ttfa_ms = None
        text = ""
        try:
            text = read_clipboard() if explicit_text is None else explicit_text.strip()
            if not text:
                self._notify("Clipboard speech", "Clipboard has no text to read.")
                return
            if len(text) > MAX_CHARS:
                text = text[:MAX_CHARS]
            if api_provider == "openai":
                api_key = openai_api_key()
                if not api_key:
                    self._notify("Clipboard speech", "OPENAI_API_KEY is missing.")
                    return
            else:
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
            print(f"Clipboard speech started ({provider}/{voice}, {len(text)} chars).", flush=True)
            started_playback = False
            chunk_count = 0
            api_usage = None

            def push_pcm(pcm):
                nonlocal started_playback, ttfa_ms, chunk_count
                with self._data_ready:
                    if cancel.is_set() or self._stream_gen != gen:
                        return False
                    self._pcm.extend(pcm)
                    chunk_count += 1
                    self._data_ready.notify_all()
                if not started_playback:
                    started_playback = True
                    ttfa_ms = round((time.monotonic() - started_at) * 1000)
                    print(f"Clipboard speech first audio chunk in {ttfa_ms}ms.", flush=True)
                    self.play_from(0.0)
                return True

            if api_provider == "openai":
                ws = _SimpleWebSocket(
                    OPENAI_HOST,
                    f"/v1/realtime?model={model}",
                    headers={"Authorization": f"Bearer {api_key}"},
                    timeout=STREAM_TIMEOUT_SECONDS,
                )
                connection = ws
                with self._lock:
                    if cancel.is_set() or self._stream_gen != gen:
                        return
                    self._connection = ws
                ws.send_json({
                    "type": "session.update",
                    "session": {
                        "type": "realtime",
                        "instructions": OPENAI_TTS_INSTRUCTIONS,
                        "audio": {
                            "output": {
                                "format": {"type": "audio/pcm", "rate": PCM_RATE},
                                "voice": voice,
                            },
                        },
                    },
                })
                triggered = False
                while not cancel.is_set():
                    msg = ws.recv_json()
                    if msg is None:
                        break
                    mtype = msg.get("type")
                    if mtype == "error":
                        err = msg.get("error") or {}
                        raise RuntimeError(err.get("message") or "OpenAI Realtime TTS error")
                    if mtype == "session.updated" and not triggered:
                        triggered = True
                        ws.send_json({
                            "type": "conversation.item.create",
                            "item": {
                                "type": "message",
                                "role": "user",
                                "content": [{
                                    "type": "input_text",
                                    "text": f"Read the following text aloud verbatim, word for word:\n\n{text}",
                                }],
                            },
                        })
                        ws.send_json({
                            "type": "response.create",
                            "response": {"output_modalities": ["audio"]},
                        })
                    elif mtype in ("response.output_audio.delta", "response.audio.delta"):
                        delta = msg.get("delta")
                        if isinstance(delta, str) and delta:
                            if not push_pcm(base64.b64decode(delta)):
                                return
                    elif mtype == "response.done":
                        resp_obj = msg.get("response")
                        if isinstance(resp_obj, dict) and isinstance(resp_obj.get("usage"), dict):
                            api_usage = resp_obj["usage"]
                        break
            else:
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
                    try:
                        parsed_event = json.loads(payload_text)
                        if isinstance(parsed_event, dict) and isinstance(parsed_event.get("usageMetadata"), dict):
                            api_usage = parsed_event["usageMetadata"]
                    except ValueError:
                        pass
                    chunks = extract_pcm_chunks(payload_text)
                    for pcm in chunks:
                        if not push_pcm(pcm):
                            return
            if started_playback and not cancel.is_set():
                total_ms = round((time.monotonic() - started_at) * 1000)
                with self._lock:
                    audio_s = self._duration_locked()
                    pcm_bytes = bytes(self._pcm)
                cost_usd = estimate_tts_cost_usd(
                    model, chars=len(text), audio_s=audio_s, usage=api_usage,
                )
                _record_metric({
                    "kind": "tts",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "provider": api_provider,
                    "model": model,
                    "voice": voice,
                    "chars": len(text),
                    "ttfa_ms": ttfa_ms,
                    "total_ms": total_ms,
                    "audio_s": round(audio_s, 2),
                    "cost_usd": cost_usd,
                    "ok": True,
                })
                _save_playback_history(
                    provider=api_provider,
                    model=model,
                    voice=voice,
                    text=text,
                    pcm=pcm_bytes,
                    audio_s=audio_s,
                    ttfa_ms=ttfa_ms,
                    total_ms=total_ms,
                    cost_usd=cost_usd,
                    usage=api_usage,
                    ok=True,
                )
                print(
                    f"Clipboard speech stream finished ({chunk_count} chunks, {audio_s:.1f}s audio in {total_ms}ms).",
                    flush=True,
                )
            elif not started_playback and not cancel.is_set():
                _record_metric({
                    "kind": "tts",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "provider": api_provider,
                    "model": model,
                    "voice": voice,
                    "chars": len(text),
                    "ttfa_ms": None,
                    "total_ms": round((time.monotonic() - started_at) * 1000),
                    "audio_s": 0.0,
                    "ok": False,
                    "error": "NoAudio",
                })
                self._notify("Clipboard speech", f"{PROVIDER_LABELS.get(provider, api_provider.title())} TTS returned no audio.")
        except Exception as error:
            if not cancel.is_set():
                _record_metric({
                    "kind": "tts",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "provider": api_provider,
                    "model": model,
                    "voice": voice,
                    "chars": len(text) if isinstance(text, str) else 0,
                    "ttfa_ms": ttfa_ms,
                    "total_ms": round((time.monotonic() - started_at) * 1000),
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
