"""Persist the selected Hex typing profile, focus-break preference, and fitted statistics."""

import json
import os
from pathlib import Path
import tempfile

from biocadence import DEFAULT


PROFILES = {"thoughts": "Thinking typing", "copy": "Copy typing"}


def profile_path():
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return state / "hex/typing/profiles.json"


def load_profiles():
    try:
        state = json.loads(profile_path().read_text())
    except FileNotFoundError:
        return {"selected": "thoughts", "profiles": {}, "focus_breaks": False}
    if not isinstance(state, dict) or state.get("selected") not in PROFILES or not isinstance(state.get("profiles"), dict):
        raise ValueError("Invalid Hex typing profiles")
    focus_breaks = state.get("focus_breaks", False)
    if not isinstance(focus_breaks, bool):
        raise ValueError("Invalid Hex typing profiles")
    state["focus_breaks"] = focus_breaks
    return state


def save_profiles(state):
    path = profile_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".profiles-", delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(state, file, ensure_ascii=False, allow_nan=False)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def selected_model():
    state = load_profiles()
    return state["profiles"].get(state["selected"], DEFAULT)


def selected_options():
    state = load_profiles()
    selected = state["selected"]
    return selected, state["profiles"].get(selected, DEFAULT), state["focus_breaks"]
