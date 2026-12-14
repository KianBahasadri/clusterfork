"""Stream clipboard text aloud via Google AI Studio Gemini TTS and PipeWire."""

import base64
import http.client
import json
import os
from pathlib import Path
import random
import re
import shlex
import subprocess
import threading


GEMINI_HOST = "generativelanguage.googleapis.com"
TTS_MODEL = "gemini-3.8-flash-lite-tts"
TTS_STREAM_PATH = f"/v1beta/models/{TTS_MODEL}:streamGenerateContent?alt=sse"
VOICES = ("Puck", "Charon", "Kore", "Fenrir", "Aoede", "Zephyr")
PCM_RATE = 24000
PCM_CHANNELS = 1
PCM_FORMAT = "s16"
PLAYBACK_LATENCY = "50ms"
DOTENV_PATH = Path.home() / ".config/clusterfork/.env"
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
    """Toggleable streaming TTS reader for clipboard text."""

    def __init__(self, notify=_notify):
        self._lock = threading.Lock()
        self._notify = notify
        self._active = False
        self._cancel = None
        self._connection = None
        self._player = None
        self._last_voice = None
        self._thread = None

    def stop(self):
        with self._lock:
            if not self._active:
                return False
            cancel = self._cancel
            connection = self._connection
            player = self._player
            self._active = False
        if cancel is not None:
            cancel.set()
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
        cancel = threading.Event()
        with self._lock:
            if self._active:
                return False
            voice = choose_voice(self._last_voice)
            self._last_voice = voice
            self._active = True
            self._cancel = cancel
            self._connection = None
            self._player = None
            thread = threading.Thread(target=self._run, args=(voice, cancel), daemon=True)
            self._thread = thread
        thread.start()
        return True

    def _run(self, voice, cancel):
        connection = None
        player = None
        try:
            text = read_clipboard()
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
            print(f"Clipboard speech started ({voice}, {len(text)} chars).", flush=True)
            connection = http.client.HTTPSConnection(GEMINI_HOST, 443, timeout=STREAM_TIMEOUT_SECONDS)
            with self._lock:
                if cancel.is_set():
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
            wrote_audio = False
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
                for pcm in extract_pcm_chunks(payload_text):
                    if cancel.is_set():
                        return
                    if player is None:
                        player = _open_player()
                        with self._lock:
                            if cancel.is_set():
                                _terminate_player(player)
                                player = None
                                return
                            self._player = player
                    player.stdin.write(pcm)
                    player.stdin.flush()
                    wrote_audio = True
            if player is not None and not cancel.is_set():
                player.stdin.close()
                player.wait()
            elif not wrote_audio and not cancel.is_set():
                self._notify("Clipboard speech", "Gemini TTS returned no audio.")
        except Exception as error:
            if not cancel.is_set():
                print(f"Clipboard speech failed ({type(error).__name__}): {error}", flush=True)
                self._notify("Clipboard speech failed", str(error))
        finally:
            if connection is not None:
                try:
                    connection.close()
                except OSError:
                    pass
            if cancel.is_set():
                _terminate_player(player)
            with self._lock:
                if self._cancel is cancel:
                    self._active = False
                    self._cancel = None
                    self._connection = None
                    self._player = None
