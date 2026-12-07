#!/usr/bin/env python3
"""Firefox Native Messaging host bridging Hex's BioCadence planner and profiles."""

import json
from pathlib import Path
import struct
import sys


MAX_MESSAGE_BYTES = 1024 * 1024
MAX_TEXT_CHARS = 100_000


def _locate_hex_dir():
    here = Path(__file__).resolve().parent
    for candidate in (here.parent / "linear", here.parent):
        if (candidate / "biocadence.py").is_file() and (candidate / "typing_profiles.py").is_file():
            return candidate
    raise RuntimeError("Could not locate Hex biocadence.py and typing_profiles.py.")


sys.path.insert(0, str(_locate_hex_dir()))
import biocadence  # noqa: E402
from typing_profiles import PROFILES, load_profiles, save_profiles  # noqa: E402


def read_message(stream):
    header = stream.read(4)
    if not header:
        return None
    if len(header) < 4:
        raise ValueError("Incomplete native message length header.")
    (length,) = struct.unpack("<I", header)
    if length == 0 or length > MAX_MESSAGE_BYTES:
        raise ValueError(f"Unsupported native message length: {length}.")
    payload = stream.read(length)
    if len(payload) != length:
        raise ValueError("Incomplete native message payload.")
    message = json.loads(payload.decode("utf-8"))
    if not isinstance(message, dict):
        raise ValueError("Expected a JSON object request.")
    return message


def write_message(stream, payload):
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    stream.write(struct.pack("<I", len(encoded)))
    stream.write(encoded)
    stream.flush()


def _state_payload(state):
    return {
        "ok": True,
        "selected": state["selected"],
        "focus_breaks": bool(state.get("focus_breaks", False)),
        "trained": {name: (name in state["profiles"]) for name in PROFILES},
        "profiles": dict(PROFILES),
    }


def handle_request(request):
    action = request.get("action")
    if action == "get_state":
        return _state_payload(load_profiles())

    if action == "set_options":
        state = load_profiles()
        selected = request.get("selected", state["selected"])
        focus_breaks = request.get("focus_breaks", state["focus_breaks"])
        if selected not in PROFILES:
            raise ValueError(f"Unknown typing profile: {selected!r}")
        if not isinstance(focus_breaks, bool):
            raise ValueError("focus_breaks must be a boolean.")
        updated = {**state, "selected": selected, "focus_breaks": focus_breaks}
        save_profiles(updated)
        return _state_payload(updated)

    if action == "plan":
        text = request.get("text")
        if not isinstance(text, str) or not text:
            raise ValueError("Enter text to type.")
        if "\x00" in text:
            raise ValueError("Hex cannot type text containing a NUL character.")
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError(f"Text exceeds {MAX_TEXT_CHARS:,} characters.")
        state = load_profiles()
        profile = request.get("profile") or state["selected"]
        if profile not in PROFILES:
            raise ValueError(f"Unknown typing profile: {profile!r}")
        focus_breaks = request.get("focus_breaks")
        if focus_breaks is None:
            focus_breaks = bool(state.get("focus_breaks", False))
        elif not isinstance(focus_breaks, bool):
            raise ValueError("focus_breaks must be a boolean.")
        model = state["profiles"].get(profile, biocadence.DEFAULT)
        events = biocadence.plan(text, model, profile=profile, focus_breaks=focus_breaks)
        return {
            "ok": True,
            "profile": profile,
            "trained": profile in state["profiles"],
            "focus_breaks": focus_breaks,
            "duration": round(events[-1].time, 4) if events else 0.0,
            "events": [[round(e.time, 4), e.key, e.pressed] for e in events],
        }

    raise ValueError(f"Unsupported action: {action!r}")


def main(stdin=None, stdout=None):
    in_stream = stdin or sys.stdin.buffer
    out_stream = stdout or sys.stdout.buffer
    while True:
        try:
            request = read_message(in_stream)
            if request is None:
                return 0
            response = handle_request(request)
        except Exception as error:
            response = {"ok": False, "error": str(error) or type(error).__name__}
        write_message(out_stream, response)


if __name__ == "__main__":
    sys.exit(main())
