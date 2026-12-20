"""Hold or double-tap keypad slash for Linear requests and keypad 9 for typing."""

import argparse
import base64
from dataclasses import replace
from html import escape
import http.client
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import signal
import subprocess
import sys
from tempfile import TemporaryFile
import threading
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from clipboard_speech import ClipboardSpeech
from linear_images import MAX_IMAGES, MAX_TOTAL_BYTES, ImageContextError, validate_image

from linear_issue import (
    Dictation, FilingError, ReplyNeeded, file_dictation, load_toast_monitors,
    openrouter_api_key, record_history,
)
from typing_replay import (
    Playback, TypingError, capture_destination, on_main_thread,
    progress_clear, progress_monitors, progress_title, progress_update,
)


APP = "io.github.KianBahasadri.Clusterfork.LinearDictation"
SHORTCUT = "file-issue"
TYPING_SHORTCUT = "type-dictation"
PASTE_SHORTCUT = "paste-dictation"
TERMINAL_PASTE_SHORTCUT = "terminal-paste-dictation"
PASTE_SHORTCUTS = (PASTE_SHORTCUT, TERMINAL_PASTE_SHORTCUT)
SPEAK_CLIPBOARD_SHORTCUT = "speak-clipboard"
PORTAL = "org.freedesktop.portal.Desktop"
DESKTOP = "/org/freedesktop/portal/desktop"
SHORTCUTS = "org.freedesktop.portal.GlobalShortcuts"
NOTIFY = ["notify-send", "--app-name", "Linear Dictation", "--icon", "accessories-text-editor",
          f"--hint=string:desktop-entry:{APP}"]
HOLD_MS = 250
DOUBLE_TAP_MS = 350
SPEAK_DOUBLE_TAP_MS = 250
REPLY_TIMEOUT_SECONDS = 300
STOP_PRINT_TIMEOUT_SECONDS = 600
PASTE_SHIFT_SETTLE_SECONDS = 0.25
PASTE_SHIFT_POLL_SECONDS = 0.25
PASTE_SHIFT_RESTORE_TIMEOUT_SECONDS = 90
WPCTL_TIMEOUT_SECONDS = 2
AUDIO_UNMUTE_DELAY_SECONDS = 0.26
CAPTURE_GUARD_POLL_SECONDS = 3.0
CAPTURE_GUARD_GRACE_SECONDS = 5.0
_PASTE_SHIFT_LOCK = Lock()
_paste_shift_gen = 0
_paste_shift_active = False
_AUDIO_MUTE_LOCK = Lock()
_audio_mute_gen = 0
_audio_muted_by_us = False
OPENROUTER_HOST = "openrouter.ai"
OPENROUTER_PATH = "/api/v1/chat/completions"
TITLE_SUMMARY_MODEL = "deepseek/deepseek-v4.1-flash"
TITLE_SUMMARY_PROVIDERS = {"order": ["Wafer", "Fireworks", "BaseTen"], "allow_fallbacks": True}
TITLE_SUMMARY_MIN_WORDS = 7
TITLE_SUMMARY_TIMEOUT_SECONDS = 4.0
TITLE_SUMMARY_MAX_INPUT_CHARS = 1500
TITLE_SUMMARY_MAX_RESPONSE_BYTES = 16384
TITLE_SUMMARY_PROMPT = (
    "Summarize the following Linear issue request in 5 to 6 words as a plain title. "
    "Return only the title on one line, with no quotes, markdown, prefix, or trailing period."
)


def _is_control_version_mismatch(message):
    return isinstance(message, str) and "speaks control version" in message.lower()


def _restart_hex_service():
    try:
        restarted = subprocess.run(["systemctl", "--user", "restart", "hex.service"],
                                   capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return False
    return restarted.returncode == 0


def hex_command(*arguments, timeout=15, _restarted=False):
    result = subprocess.run(["hex", *arguments, "--json"], capture_output=True, text=True, timeout=timeout)
    response = json.loads(result.stdout)
    if result.returncode == 4 and response.get("code") == "no-speech":
        return {"status": "transcript", "text": ""}
    if result.returncode or response.get("status") == "error":
        message = response.get("message") or "Hex could not record or transcribe this dictation."
        if not _restarted and arguments == ("status",) and _is_control_version_mismatch(message) and _restart_hex_service():
            print("Hex CLI and running hex.service control versions diverged; restarted hex.service.")
            return hex_command(*arguments, timeout=timeout, _restarted=True)
        raise FilingError(message)
    return response


def focused_title():
    # On GNOME some applications do not publish an accessible window.
    import gi
    from gi.repository import GLib

    try:
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
    except (ImportError, ValueError):
        return None
    Atspi.set_timeout(100, 100)
    deadline = time.monotonic() + 0.2
    try:
        root = Atspi.get_desktop(0)
        count = root.get_child_count() if root else 0
    except GLib.Error:
        return None
    for index in range(count):
        if time.monotonic() >= deadline:
            break
        try:
            app = root.get_child_at_index(index)
            for child in range(app.get_child_count() if app else 0):
                if time.monotonic() >= deadline:
                    return None
                window = app.get_child_at_index(child)
                if window and window.get_state_set().contains(Atspi.StateType.ACTIVE):
                    return window.get_name()
        except GLib.Error:
            continue
    return None


def notify(title, message, *, urgent=False):
    command = [*NOTIFY, *(["--urgency=critical"] if urgent else []), "--", title, escape(message, quote=False)]
    try:
        subprocess.run(command, text=True, capture_output=True, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"Linear notification failed ({type(error).__name__}).")


def text_entry(question, environment):
    command = [sys.executable, str(Path(__file__).with_name("linear_reply.py"))]
    entry = subprocess.run(command, input=question, env=environment, capture_output=True, text=True,
                           timeout=REPLY_TIMEOUT_SECONDS, check=True)
    if not entry.stdout.strip():
        return None
    result = json.loads(entry.stdout)
    images = tuple((image["mime_type"], base64.b64decode(image["data"], validate=True)) for image in result["images"])
    if len(images) > MAX_IMAGES or sum(len(data) for _mime, data in images) > MAX_TOTAL_BYTES:
        raise FilingError("Use at most six images and 12 MiB of images per message.")
    try:
        for mime, data in images:
            validate_image(data, mime)
    except ImageContextError as error:
        raise FilingError(str(error)) from None
    return (result["text"], images) if (result["text"].strip() or images) else None


def offer_reply(jobs, dictation, error):
    question = str(error)
    excerpt = " ".join(dictation.transcript.split())
    if len(excerpt) > 140:
        excerpt = excerpt[:137] + "..."
    try:
        with TemporaryFile() as token_file:
            token_fd = token_file.fileno()
            click = subprocess.run([*NOTIFY, "--expire-time=0", "--action=default=Reply", "--action=reply=Reply",
                                    f"--activation-token-fd={token_fd}", "--", "Linear dictation needs a reply",
                                    escape(f"{question}\n\n{excerpt}", quote=False)], capture_output=True, text=True,
                                    pass_fds=(token_fd,), timeout=REPLY_TIMEOUT_SECONDS, check=True)
            if click.stdout.strip() not in {"default", "reply"}:
                return
            token_file.seek(0)
            token = token_file.read(4096).decode().strip()
        environment = {**os.environ, "XDG_ACTIVATION_TOKEN": token} if token else os.environ
        if entry := text_entry(question, environment):
            answer, images = entry
            answers = (*dictation.answers, (question, answer)) if answer.strip() else dictation.answers
            all_images = (*dictation.images, *images)
            updated = replace(
                dictation,
                answers=answers,
                images=all_images,
                image_use="attach" if all_images else dictation.image_use,
            )
            _queue_linear(jobs, updated)
    except FilingError as failure:
        notify("Linear dictation", str(failure))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as failure:
        print(f"Could not open a Linear dictation reply ({type(failure).__name__}).")
        notify("Linear dictation", "Could not open the reply. Check that notify-send and GTK 4 are installed.")


def progress_excerpt(text):
    summary = " ".join(text.split())
    return summary[:119].rstrip() + "…" if len(summary) > 120 else summary


def _clean_summary_title(raw):
    if not isinstance(raw, str):
        return None
    for line in raw.splitlines():
        candidate = " ".join(line.split()).strip("\"'`*#-•.:; ")
        if not candidate or candidate[0] in "{[":
            continue
        return progress_excerpt(candidate)
    return None


def _openrouter_connection(timeout):
    return http.client.HTTPSConnection(OPENROUTER_HOST, 443, timeout=timeout)


def summarize_progress_title(text, timeout=TITLE_SUMMARY_TIMEOUT_SECONDS):
    """Ask OpenRouter DeepSeek Flash (non-reasoning) for a 5-6 word toast title; fail open."""
    words = text.split()
    if len(words) < TITLE_SUMMARY_MIN_WORDS:
        return None
    compact = " ".join(words)
    deadline = time.monotonic() + timeout
    try:
        api_key = openrouter_api_key()
        if not api_key:
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        headers = {
            "Accept": "application/json",
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
        }
        payload = json.dumps({
            "model": TITLE_SUMMARY_MODEL,
            "messages": [
                {"role": "system", "content": TITLE_SUMMARY_PROMPT},
                {"role": "user", "content": "Request:\n" + compact[:TITLE_SUMMARY_MAX_INPUT_CHARS]},
            ],
            "reasoning": {"enabled": False},
            "provider": TITLE_SUMMARY_PROVIDERS,
        }, ensure_ascii=False).encode("utf-8")
        connection = _openrouter_connection(remaining)
        try:
            connection.request("POST", OPENROUTER_PATH, body=payload, headers=headers)
            response = connection.getresponse()
            body = response.read(TITLE_SUMMARY_MAX_RESPONSE_BYTES + 1)
        finally:
            connection.close()
        if response.status != 200 or len(body) > TITLE_SUMMARY_MAX_RESPONSE_BYTES:
            return None
        parsed_body = json.loads(body)
        choices = parsed_body.get("choices") if isinstance(parsed_body, dict) else None
        message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        return _clean_summary_title(content)
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return None


def start_title_summary(request_id, text, stopping=None):
    if len(text.split()) < TITLE_SUMMARY_MIN_WORDS or (stopping is not None and stopping.is_set()):
        return None

    def worker():
        summary = summarize_progress_title(text)
        if summary and (stopping is None or not stopping.is_set()):
            progress_title(request_id, summary)

    thread = Thread(target=worker, daemon=True)
    thread.start()
    return thread


def request_from_text(transcript, title, request_id, images=(), suggested_project=None):
    image_use = "attach" if images else None
    return Dictation(transcript, title, request_id, image_use=image_use, images=images,
                     suggested_project=suggested_project)


def _queue_linear(jobs, request, stopping=None):
    progress_monitors(load_toast_monitors())
    progress_update(request.issue_id, 1, 4, progress_excerpt(request.transcript), "active")
    jobs.put(request)
    start_title_summary(request.issue_id, request.transcript, stopping)


def submit_linear(jobs, stopping, text, title, images, suggested_project=None):
    request_id = str(uuid4())
    try:
        if not stopping.is_set() and text.strip():
            request = request_from_text(text, title, request_id, images, suggested_project=suggested_project)
            _queue_linear(jobs, request, stopping)
            print(f"Hex Linear request {request_id} typed and queued.")
    except FilingError as error:
        notify("Linear request", str(error))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Could not queue a Linear request ({type(error).__name__}).")
        notify("Linear request", "Could not queue the request.")


def submit_typing(playback, stopping, text, destination, *, restore):
    if stopping.is_set():
        return
    try:
        if isinstance(destination, TypingError):
            raise destination
        playback.type(text, destination, restore=restore)
    except (FilingError, TypingError) as error:
        notify("Hex typing", str(error))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Hex typing failed ({type(error).__name__}).")
        notify("Hex typing", "Could not replay the text. Check the Hex service journal.")


def _is_headphone_sink(inspect_output):
    for line in inspect_output.splitlines():
        key, sep, raw_value = line.lstrip(" *").partition("=")
        if not sep:
            continue
        key = key.strip().casefold()
        value = raw_value.strip().strip('"').casefold()
        if key == "device.api" and value.startswith("bluez"):
            return True
        if key == "node.name" and value.startswith("bluez_output."):
            return True
        if key in {"device.form-factor", "device.icon-name", "device.profile.name"} and (
            "headphone" in value or "headset" in value
        ):
            return True
    return False


class _AudioMute:
    """Mute the default PipeWire speaker sink in parallel with capture startup and restore cleanly."""

    def __init__(self):
        global _audio_mute_gen
        with _AUDIO_MUTE_LOCK:
            _audio_mute_gen += 1
            self._gen = _audio_mute_gen
            already_owned = _audio_muted_by_us
        self._done = False
        self._thread = None
        if not already_owned:
            self._thread = threading.Thread(target=self._mute, daemon=True)
            self._thread.start()

    def _mute(self):
        global _audio_muted_by_us
        try:
            inspected = subprocess.run(
                ["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
                capture_output=True, text=True, timeout=WPCTL_TIMEOUT_SECONDS,
            )
            if inspected.returncode == 0 and _is_headphone_sink(inspected.stdout):
                return
            result = subprocess.run(
                ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
                capture_output=True, text=True, timeout=WPCTL_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError):
            return
        if result.returncode != 0 or "[MUTED]" in result.stdout:
            return
        with _AUDIO_MUTE_LOCK:
            if self._gen != _audio_mute_gen or self._done or _audio_muted_by_us:
                return
            try:
                muted = subprocess.run(
                    ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"],
                    capture_output=True, text=True, timeout=WPCTL_TIMEOUT_SECONDS,
                )
            except (OSError, subprocess.SubprocessError):
                return
            if muted.returncode == 0:
                _audio_muted_by_us = True

    def _unmute_if_current(self):
        global _audio_muted_by_us
        with _AUDIO_MUTE_LOCK:
            self._done = True
            if self._gen != _audio_mute_gen or not _audio_muted_by_us:
                return
            _audio_muted_by_us = False
        try:
            subprocess.run(
                ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"],
                capture_output=True, text=True, timeout=WPCTL_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    def restore(self, *, delay=0.0, stopping=None):
        if delay > 0 and (stopping is None or not stopping.is_set()):
            def delayed():
                if stopping is not None:
                    stopping.wait(delay)
                else:
                    time.sleep(delay)
                self._unmute_if_current()

            threading.Thread(target=delayed, daemon=True).start()
            return
        self._unmute_if_current()


def start_audio_mute():
    return _AudioMute()


def capture(released, stopping, playback, *, linear_jobs=None):
    dictation_id = str(uuid4())
    label = "Typed dictation" if linear_jobs is None else "Linear dictation"
    if stopping.is_set():
        return
    audio_mute = start_audio_mute()
    unmute_scheduled = False
    try:
        status = hex_command("status")
        if status["capture"]["state"] not in {"idle", "transcribing"}:
            raise FilingError("Hex is already recording or is not ready. Release that shortcut and try again.")
        if linear_jobs is None:
            destination = capture_destination()
        else:
            try:
                title = on_main_thread(focused_title)
            except TypingError:
                title = None
        hex_command("dictation", "start", *(() if linear_jobs is None else ("--raw",)))
        submitted = False
        try:
            print(f"Hex {label} {dictation_id} started recording.")
            while not released.wait(0.25):
                if stopping.is_set():
                    break
            if stopping.is_set():
                audio_mute.restore()
                print(f"Hex {label} {dictation_id} saving recording during shutdown.")
                submitted = True
                hex_command("dictation", "stop", timeout=15)
                return
            audio_mute.restore(delay=AUDIO_UNMUTE_DELAY_SECONDS, stopping=stopping)
            unmute_scheduled = True
            print(f"Hex {label} {dictation_id} requested transcription after release.")
            submitted = True
            result = hex_command("dictation", "stop", "--print", timeout=STOP_PRINT_TIMEOUT_SECONDS)
        finally:
            if not unmute_scheduled:
                audio_mute.restore()
            if not submitted:
                try:
                    hex_command("dictation", "stop", timeout=15)
                except (OSError, ValueError, subprocess.SubprocessError, FilingError):
                    pass
        transcript = result["text"]
        if transcript:
            if linear_jobs is None:
                submit_typing(playback, stopping, transcript, destination, restore=False)
            else:
                submit_linear(linear_jobs, stopping, transcript, title, ())
        print(f"Hex {label} {dictation_id} finished.")
    except (FilingError, TypingError) as error:
        print(f"Hex {label} {dictation_id} failed. {error}")
        notify(label, str(error))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Hex {label} {dictation_id} capture failed ({type(error).__name__}).")
        notify(label, "Could not capture or transcribe audio. Check that Hex is running.")
    finally:
        if not unmute_scheduled:
            audio_mute.restore()


def _set_paste_with_shift(enabled):
    global _paste_shift_gen, _paste_shift_active
    with _PASTE_SHIFT_LOCK:
        _paste_shift_gen += 1
        _paste_shift_active = bool(enabled)
        gen = _paste_shift_gen
    hex_command("settings", "set", "paste_with_shift", "true" if enabled else "false")
    return gen


def _clear_paste_with_shift_if_active(*, expected_gen=None):
    global _paste_shift_gen, _paste_shift_active
    with _PASTE_SHIFT_LOCK:
        if not _paste_shift_active or (expected_gen is not None and _paste_shift_gen != expected_gen):
            return False
        _paste_shift_active = False
        if expected_gen is None:
            _paste_shift_gen += 1
    hex_command("settings", "set", "paste_with_shift", "false")
    return True


def _restore_paste_with_shift(gen, stopping):
    if stopping.wait(PASTE_SHIFT_SETTLE_SECONDS):
        return
    deadline = time.monotonic() + PASTE_SHIFT_RESTORE_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if stopping.is_set():
            return
        with _PASTE_SHIFT_LOCK:
            if _paste_shift_gen != gen:
                return
        try:
            status = hex_command("status")
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, FilingError):
            break
        capture_state = status.get("capture", {})
        if capture_state.get("state") == "idle" and capture_state.get("pending_jobs", 0) == 0:
            break
        if stopping.wait(PASTE_SHIFT_POLL_SECONDS):
            return
    try:
        _clear_paste_with_shift_if_active(expected_gen=gen)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, FilingError):
        pass


def capture_paste(released, cancelled, stopping, *, terminal=False):
    dictation_id = str(uuid4())
    label = "Terminal paste dictation" if terminal else "Paste dictation"
    shift_gen = None
    if stopping.is_set():
        return
    audio_mute = start_audio_mute()
    unmute_scheduled = False
    try:
        status = hex_command("status")
        if status["capture"]["state"] not in {"idle", "transcribing"}:
            raise FilingError("Hex is already recording or is not ready. Release that shortcut and try again.")
        if stopping.is_set() or cancelled.is_set():
            return
        if terminal:
            shift_gen = _set_paste_with_shift(True)
        else:
            _clear_paste_with_shift_if_active()
        hex_command("dictation", "start")
        submitted = False
        discarded = False
        try:
            print(f"Hex {label} {dictation_id} started recording.")
            guard_deadline = time.monotonic() + CAPTURE_GUARD_GRACE_SECONDS
            next_guard = time.monotonic() + CAPTURE_GUARD_POLL_SECONDS
            seen_recording = False
            while not released.wait(0.25):
                if stopping.is_set():
                    break
                now = time.monotonic()
                if now < next_guard:
                    continue
                next_guard = now + CAPTURE_GUARD_POLL_SECONDS
                try:
                    live = hex_command("status", timeout=5)
                except (OSError, ValueError, subprocess.SubprocessError, FilingError):
                    continue
                state = (live.get("capture") or {}).get("state")
                if state == "recording":
                    seen_recording = True
                    continue
                if state in {"idle", "transcribing"} and (seen_recording or now >= guard_deadline):
                    audio_mute.restore()
                    submitted = True
                    print(f"Hex {label} {dictation_id} stopped unexpectedly (state={state}); aborting wait.")
                    if terminal and shift_gen is not None and not stopping.is_set():
                        Thread(target=_restore_paste_with_shift, args=(shift_gen, stopping), daemon=True).start()
                    notify(
                        "Hex dictation stopped unexpectedly",
                        f"Hex left recording state ({state}). Your partial audio may be saved in Hex History.",
                        urgent=True,
                    )
                    return
            if cancelled.is_set() and not stopping.is_set():
                audio_mute.restore()
                discarded = True
                return
            if stopping.is_set():
                audio_mute.restore()
            else:
                audio_mute.restore(delay=AUDIO_UNMUTE_DELAY_SECONDS, stopping=stopping)
                unmute_scheduled = True
            reason = "during shutdown" if stopping.is_set() else "after release"
            print(f"Hex {label} {dictation_id} requested transcription {reason}.")
            submitted = True
            hex_command("dictation", "stop", timeout=15 if stopping.is_set() else 75)
            if terminal and shift_gen is not None and not stopping.is_set():
                Thread(target=_restore_paste_with_shift, args=(shift_gen, stopping), daemon=True).start()
        finally:
            if not unmute_scheduled:
                audio_mute.restore()
            if discarded:
                try:
                    hex_command("dictation", "cancel")
                except (OSError, ValueError, subprocess.SubprocessError, FilingError):
                    pass
                if terminal and shift_gen is not None:
                    try:
                        _clear_paste_with_shift_if_active(expected_gen=shift_gen)
                    except (OSError, ValueError, subprocess.SubprocessError, FilingError):
                        pass
            elif not submitted:
                try:
                    hex_command("dictation", "stop", timeout=15)
                except (OSError, ValueError, subprocess.SubprocessError, FilingError):
                    pass
        print(f"Hex {label} {dictation_id} finished.")
    except FilingError as error:
        print(f"Hex {label} {dictation_id} failed. {error}")
        notify("Hex dictation", str(error))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Hex {label} {dictation_id} capture failed ({type(error).__name__}).")
        notify("Hex dictation", "Could not capture or transcribe audio. Check that Hex is running.")
    finally:
        if not unmute_scheduled:
            audio_mute.restore()


def process_jobs(jobs, dry_run, stopping):
    while not stopping.is_set():
        try:
            dictation = jobs.get(timeout=0.25)
        except Empty:
            continue
        try:
            saved = file_dictation(
                dictation,
                dry_run=dry_run,
                progress=lambda step, total, label: progress_update(
                    dictation.issue_id, step, total, label, "active"
                ),
            )
        except FilingError as error:
            progress_update(dictation.issue_id, 4, 4, "Linear request failed", "error")
            print(f"Hex Linear dictation {dictation.issue_id} did not proceed. {error}")
            notify("Linear dictation", str(error))
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            progress_update(dictation.issue_id, 4, 4, "Linear request failed", "error")
            print(f"Hex Linear dictation {dictation.issue_id} could not be confirmed ({type(error).__name__}).")
            notify("Linear dictation", "Could not confirm the requested issue changes. Check Linear and the service journal.")
        else:
            if not dry_run and saved.notifications:
                record_history(dictation, saved.notifications)
                for item in saved.notifications:
                    print(f"Hex Linear dictation {dictation.issue_id} {item['title']}. {item['url']}")
            if saved.error:
                progress_update(dictation.issue_id, 4, 4, "Linear request failed", "error", results=saved.notifications)
                print(f"Hex Linear dictation {dictation.issue_id} could not complete. {saved.error}")
                notify("Linear dictation could not complete", saved.error)
            elif saved.reply:
                if saved.notifications:
                    progress_update(dictation.issue_id, 4, 4, "Waiting for reply", "done", results=saved.notifications)
                else:
                    progress_clear(dictation.issue_id)
                pending = replace(dictation, session_id=saved.session_id)
                print(f"Hex Linear dictation {dictation.issue_id} needs a reply in {saved.session_id}.")
                Thread(target=offer_reply, args=(jobs, pending, saved.reply), daemon=True).start()
            elif dry_run:
                progress_update(dictation.issue_id, 4, 4, "Preview ready", "done")
                print(saved.text)
                notify("Linear dictation preview", saved.text[:1000])
            else:
                done_label = "" if saved.notifications else "Done"
                progress_update(dictation.issue_id, 4, 4, done_label, "done", results=saved.notifications)


def listen(dry_run):
    from gi.repository import Gio, GLib

    # Keep the host app registration on its own connection. GTK may use the
    # process-wide session connection for unrelated portal calls.
    address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
    flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
    bus = Gio.DBusConnection.new_for_address_sync(address, flags, None, None)
    loop = GLib.MainLoop()
    jobs = SimpleQueue()
    stopping = Event()
    playback = Playback()
    clipboard_speech = ClipboardSpeech()
    released = None
    active_shortcut = None
    recording = None
    composing = None
    hold_timer = None
    paste_cancel = None
    paste_tap_timer = None
    paste_locked = False
    paste_unlocking = None
    speak_tap_timer = None
    pressed_at = last_tap = activation_token = None
    closed = False

    def show_dialog(tab, token):
        nonlocal composing
        try:
            from linear_reply import open_request

            typing_error = None
            try:
                destination = capture_destination()
                title = destination.title
            except TypingError as error:
                destination = error
                title = focused_title()
                typing_error = str(error)

            def finished():
                nonlocal composing
                composing = None

            def submit(active, text, images, suggested_project=None):
                if active == "typing":
                    Thread(target=submit_typing, args=(playback, stopping, text, destination),
                           kwargs={"restore": True}, daemon=True).start()
                else:
                    Thread(target=submit_linear, args=(jobs, stopping, text, title, images, suggested_project),
                           daemon=True).start()

            composing = open_request(tab, token, submit, finished, typing_error=typing_error,
                                     speech=clipboard_speech)
        except (ImportError, GLib.Error, RuntimeError, ValueError) as error:
            print(f"Could not open the Hex dictation dialog ({type(error).__name__}).")
            Thread(target=notify, args=("Hex dictation", "Could not open the dialog. Check that GTK 4 is installed."),
                   daemon=True).start()

    def call(interface, method, parameters, path=DESKTOP):
        return bus.call_sync(PORTAL, path, interface, method, parameters, None, Gio.DBusCallFlags.NONE, 5000, None)

    def request(method, signature, args, options, timeout):
        token = uuid4().hex
        sender = bus.get_unique_name().lstrip(":").replace(".", "_")
        path = f"{DESKTOP}/request/{sender}/{token}"
        response = []
        waiting = GLib.MainLoop()

        def answer(_bus, _sender, _path, _interface, _signal, parameters):
            response.extend(parameters.unpack())
            waiting.quit()

        subscription = bus.signal_subscribe(PORTAL, "org.freedesktop.portal.Request", "Response", path,
                                            None, Gio.DBusSignalFlags.NONE, answer)
        timer = GLib.timeout_add_seconds(timeout, lambda: waiting.quit() or True)
        try:
            payload = GLib.Variant(signature, (*args, {**options, "handle_token": GLib.Variant("s", token)}))
            call(SHORTCUTS, method, payload)
            waiting.run()
            if not response:
                raise FilingError("The desktop portal did not answer the shortcut request.")
            code, result = response
            if code == 1:
                return None
            if code != 0:
                raise FilingError(f"The desktop portal rejected {method} (response {code}).")
            return result
        finally:
            GLib.source_remove(timer)
            bus.signal_unsubscribe(subscription)

    def begin_capture():
        nonlocal hold_timer, recording, last_tap
        hold_timer = last_tap = None
        if released is None or stopping.is_set():
            return GLib.SOURCE_REMOVE
        if recording is not None and recording.is_alive():
            Thread(target=notify, args=("Hex dictation", "Hex is still processing the previous recording."),
                   daemon=True).start()
        else:
            options = {"linear_jobs": jobs} if active_shortcut == SHORTCUT else {}
            recording = Thread(target=capture, args=(released, stopping, playback), kwargs=options, daemon=True)
            recording.start()
        return GLib.SOURCE_REMOVE

    def cancel_paste_tap():
        nonlocal released, active_shortcut, paste_cancel, paste_tap_timer
        paste_tap_timer = None
        if paste_cancel is not None:
            paste_cancel.set()
        if released is not None:
            released.set()
        released = active_shortcut = paste_cancel = None
        return GLib.SOURCE_REMOVE

    def fire_speak_tap():
        nonlocal speak_tap_timer
        speak_tap_timer = None
        clipboard_speech.toggle()
        return GLib.SOURCE_REMOVE

    def shortcut(_bus, _sender, _path, _interface, member, parameters):
        nonlocal released, active_shortcut, recording, hold_timer, pressed_at, last_tap, activation_token
        nonlocal paste_cancel, paste_tap_timer, paste_locked, paste_unlocking, speak_tap_timer
        handle, name, timestamp, options = parameters.unpack()
        if handle != session or name not in (SHORTCUT, TYPING_SHORTCUT, *PASTE_SHORTCUTS, SPEAK_CLIPBOARD_SHORTCUT):
            return
        if name == SPEAK_CLIPBOARD_SHORTCUT:
            if member == "Activated":
                if speak_tap_timer is not None:
                    GLib.source_remove(speak_tap_timer)
                    speak_tap_timer = None
                    token = options.get("activation_token")
                    if composing is None:
                        show_dialog("playback", token)
                    else:
                        composing("playback", token)
                else:
                    speak_tap_timer = GLib.timeout_add(SPEAK_DOUBLE_TAP_MS, fire_speak_tap)
            return
        if name in PASTE_SHORTCUTS:
            if member == "Activated":
                if paste_unlocking == name:
                    return
                if paste_locked:
                    if active_shortcut != name:
                        return
                    if recording is None or not recording.is_alive():
                        paste_locked = False
                        released = active_shortcut = paste_cancel = None
                    else:
                        paste_locked = False
                        paste_unlocking = name
                        if released is not None:
                            released.set()
                        released = active_shortcut = paste_cancel = None
                        return
                if paste_tap_timer is not None:
                    if active_shortcut != name:
                        return
                    GLib.source_remove(paste_tap_timer)
                    paste_tap_timer = None
                    paste_locked = True
                    return
                if released is not None:
                    return
                if recording is not None and recording.is_alive():
                    Thread(target=notify, args=("Hex dictation", "Hex is still processing the previous recording."),
                           daemon=True).start()
                    return
                released, paste_cancel, pressed_at = Event(), Event(), timestamp
                active_shortcut = name
                last_tap = None
                recording = Thread(
                    target=capture_paste,
                    args=(released, paste_cancel, stopping),
                    kwargs={"terminal": name == TERMINAL_PASTE_SHORTCUT},
                    daemon=True,
                )
                recording.start()
            elif member == "Deactivated":
                if paste_unlocking == name:
                    paste_unlocking = None
                    return
                if paste_locked or released is None or active_shortcut != name or paste_tap_timer is not None:
                    return
                if timestamp - pressed_at < HOLD_MS:
                    paste_tap_timer = GLib.timeout_add(DOUBLE_TAP_MS, cancel_paste_tap)
                else:
                    released.set()
                    released = active_shortcut = paste_cancel = None
            return
        if member == "Activated" and released is None:
            released, pressed_at = Event(), timestamp
            active_shortcut = name
            activation_token = options.get("activation_token")
            if name == TYPING_SHORTCUT and playback.cancel():
                last_tap = None
                return
            if composing is not None and name == TYPING_SHORTCUT:
                composing("typing", activation_token)
                last_tap = None
                return
            hold_timer = GLib.timeout_add(HOLD_MS, begin_capture)
        elif member == "Deactivated" and released is not None and name == active_shortcut:
            released.set()
            released = None
            active_shortcut = None
            if hold_timer is None:
                return
            GLib.source_remove(hold_timer)
            hold_timer = None
            if timestamp - pressed_at >= HOLD_MS:
                last_tap = None
            elif last_tap is not None and last_tap[0] == name and pressed_at - last_tap[1] <= DOUBLE_TAP_MS:
                last_tap = None
                token = options.get("activation_token") or activation_token
                tab = "typing" if name == TYPING_SHORTCUT else "linear"
                if composing is None:
                    show_dialog(tab, token)
                else:
                    composing(tab, token)
            else:
                last_tap = name, timestamp

    def stop(*_args):
        nonlocal hold_timer, paste_tap_timer, paste_locked, paste_unlocking, speak_tap_timer
        stopping.set()
        playback.cancel()
        clipboard_speech.stop()
        progress_clear("")
        if hold_timer is not None:
            GLib.source_remove(hold_timer)
            hold_timer = None
        if paste_tap_timer is not None:
            GLib.source_remove(paste_tap_timer)
            paste_tap_timer = None
        if speak_tap_timer is not None:
            GLib.source_remove(speak_tap_timer)
            speak_tap_timer = None
        paste_locked = False
        paste_unlocking = None
        if released is not None:
            released.set()
        if recording is None or not recording.is_alive():
            try:
                _clear_paste_with_shift_if_active()
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, FilingError):
                pass
        loop.quit()
        return GLib.SOURCE_REMOVE

    def portal_closed(*_args):
        nonlocal closed
        closed = True
        stop()

    try:
        call("org.freedesktop.host.portal.Registry", "Register", GLib.Variant("(sa{sv})", (APP, {})))
        created = request("CreateSession", "(a{sv})", (), {"session_handle_token": GLib.Variant("s", uuid4().hex)}, 10)
        if created is None:
            return 0
        session = created["session_handle"]
        binding = [(SHORTCUT, {"description": GLib.Variant("s", "Hold to dictate a Linear request; double-tap for the window"),
                               "preferred_trigger": GLib.Variant("s", "KP_Divide")}),
                   (TYPING_SHORTCUT, {"description": GLib.Variant("s", "Hold to dictate and type; double-tap for Typing"),
                                      "preferred_trigger": GLib.Variant("s", "KP_Prior")}),
                   (PASTE_SHORTCUT, {"description": GLib.Variant("s", "Hold to dictate and paste; double-tap to lock"),
                                     "preferred_trigger": GLib.Variant("s", "KP_Subtract")}),
                   (TERMINAL_PASTE_SHORTCUT, {"description": GLib.Variant("s", "Hold to dictate and paste into a terminal (Ctrl+Shift+V); double-tap to lock"),
                                              "preferred_trigger": GLib.Variant("s", "KP_Multiply")}),
                   (SPEAK_CLIPBOARD_SHORTCUT, {"description": GLib.Variant("s", "Tap to read clipboard aloud / stop; double-tap for Playback"),
                                               "preferred_trigger": GLib.Variant("s", "KP_Up")})]
        bound = request("BindShortcuts", "(oa(sa{sv})sa{sv})", (session, binding, ""), {}, 300)
        triggers = {name: details.get("trigger_description") for name, details in (bound or {}).get("shortcuts", [])}
        if not any(triggers.values()):
            print("Hex dictation has no shortcuts. Set them in the desktop's global shortcut settings and restart the service.")
            return 0
        for member in ("Activated", "Deactivated"):
            bus.signal_subscribe(PORTAL, SHORTCUTS, member, DESKTOP, None, Gio.DBusSignalFlags.NONE, shortcut)
        bus.signal_subscribe(PORTAL, "org.freedesktop.portal.Session", "Closed", session, None,
                             Gio.DBusSignalFlags.NONE, portal_closed)
        bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", "/org/freedesktop/DBus",
                             PORTAL, Gio.DBusSignalFlags.NONE, portal_closed)
        for signum in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, stop)
        Thread(target=process_jobs, args=(jobs, dry_run, stopping), daemon=True).start()
        progress_monitors(load_toast_monitors())
        for name, label in ((SHORTCUT, "Linear dictation"), (TYPING_SHORTCUT, "Typed dictation"),
                            (PASTE_SHORTCUT, "Paste dictation"),
                            (TERMINAL_PASTE_SHORTCUT, "Terminal paste dictation"),
                            (SPEAK_CLIPBOARD_SHORTCUT, "Clipboard speech")):
            print(f"{label} shortcut ready: {triggers.get(name) or 'unbound'}.")
        loop.run()
        if recording is not None and stopping.is_set():
            recording.join(timeout=10)
        return int(closed)
    except (GLib.Error, KeyError, FilingError) as error:
        print(f"Linear shortcut setup failed: {error}", file=sys.stderr)
        return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Validate captures without writing to Linear")
    return listen(parser.parse_args().dry_run)


if __name__ == "__main__":
    sys.exit(main())
