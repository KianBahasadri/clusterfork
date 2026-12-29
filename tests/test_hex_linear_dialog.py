"""Exercise the real GTK project entry against a disposable Broadway display."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
SYSTEM_PYTHON = "/usr/bin/python3"


class LinearDialogTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("gtk4-broadwayd") and Path(SYSTEM_PYTHON).is_file(),
                         "GTK 4 Broadway and system Python are required.")
    def test_project_suggestion_accept_skip_and_linear_window_dimensions(self):
        probe = subprocess.run([SYSTEM_PYTHON, "-c", "import cairo, gi, PIL; gi.require_version('Adw', '1'); "
                                                     "from gi.repository import Adw; assert Adw.WrapBox"],
                               capture_output=True, text=True, timeout=3)
        if probe.returncode:
            self.skipTest("GTK, Adwaita, Cairo and Pillow are required in system Python.")

        script = r'''
import time
from unittest.mock import patch
import linear_reply as reply
from gi.repository import Adw, Gdk, GLib, Gtk

projects = [{"name": name, "icon": icon} for name, icon in
            (("Clusterfork Tools", "🧰"), ("Hex", "🎙️"), ("Clusterfork", "🪐"))]
projects.extend({"name": f"Project for workstream {i:02d}", "icon": "📁"} for i in range(23))
assert reply.best_project([item["name"] for item in projects], "clu") == "Clusterfork"
assert reply.best_project([item["name"] for item in projects], "CLUSTERFORK T") == "Clusterfork Tools"
assert reply.best_project([item["name"] for item in projects], "missing") is None

def walk(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from walk(child)
        child = child.get_next_sibling()

def wait_until(condition):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + 1.5
    while not condition():
        assert time.monotonic() < end, "GTK state did not update in time"
        if ctx.pending():
            ctx.iteration(False)
        else:
            time.sleep(.01)

with patch.object(reply, "load_cached_projects", return_value=projects), \
     patch.object(reply, "fetch_linear_projects", return_value=projects):
    submitted = []
    present = reply.open_request("linear", None, lambda *args: submitted.append(args), lambda: None)
    window = Gtk.Window.list_toplevels()[0]
    assert tuple(window.get_default_size()) == (640, 480), window.get_default_size()
    tray = next(widget for widget in walk(window) if widget.has_css_class("hex-project-tray"))
    assert tray.get_max_content_height() == 132
    assert tray.get_policy() == (Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    wrap = tray.get_child().get_child()
    assert isinstance(wrap, Adw.WrapBox)
    assert sum(isinstance(widget, Gtk.ToggleButton) for widget in walk(wrap)) == 27
    entry = next(widget for widget in walk(window) if widget.get_name() == "hex-project-name")
    editor = next(widget for widget in walk(window) if isinstance(widget, Gtk.TextView))
    assert isinstance(entry.get_parent().get_parent(), Gtk.Overlay)
    assert entry.get_parent().get_parent() == editor.get_parent().get_parent()
    keys = next(ctl for ctl in window.observe_controllers() if isinstance(ctl, Gtk.EventControllerKey))
    for key, prefix in ((Gdk.KEY_Tab, "Clu"), (Gdk.KEY_Return, "clu")):
        present("linear")
        assert window.get_focus().is_ancestor(entry)
        entry.set_text("")
        assert keys.emit("key-pressed", key, 0, Gdk.ModifierType(0))
        assert not entry.get_text() and window.get_focus() == editor

        present("linear")
        entry.set_text(prefix)
        wait_until(lambda: entry.get_text().casefold() == "clusterfork" and entry.get_selection_bounds() == (3, 11))
        chip = next(widget for widget in walk(window) if isinstance(widget, Gtk.ToggleButton)
                    and widget.get_label() == "🪐 Clusterfork")
        assert chip.get_active()
        assert entry.get_next_sibling().get_text() == "🪐"
        assert keys.emit("key-pressed", key, 0, Gdk.ModifierType(0))
        assert entry.get_text() == "Clusterfork" and window.get_focus() == editor

    hex_chip = next(widget for widget in walk(window) if isinstance(widget, Gtk.ToggleButton)
                    and widget.get_label() == "🎙️ Hex")
    hex_chip.emit("clicked")
    assert entry.get_text() == "Hex" and hex_chip.get_active() and not chip.get_active()
    assert window.get_focus() == editor
    chip.emit("clicked")
    assert entry.get_text() == "Clusterfork" and chip.get_active() and not hex_chip.get_active()
    assert not keys.emit("key-pressed", Gdk.KEY_Return, 0, Gdk.ModifierType(0))
    editor.get_buffer().set_text("File this issue")
    assert keys.emit("key-pressed", Gdk.KEY_Return, 0, Gdk.ModifierType.CONTROL_MASK)
    assert submitted == [("linear", "File this issue", (), "Clusterfork")], submitted
    card = reply.history_issue_card({"issueTitle": "Fix queue <state>", "title": "Created KIAN-1",
        "url": "https://linear.app/fixture/issue/KIAN-1/fix-queue", "project": "Hex", "projectIcon": "🎙️",
        "priority": 3, "estimate": 3, "status": "Backlog", "labels": ["Bug"], "labelColors": {"Bug": "#dd4444"}})
    widgets = list(walk(card))
    assert [widget.get_text() for widget in widgets if isinstance(widget, Gtk.Label)] == [
        "KIAN-1", "Fix queue <state>", "3", "Bug", "🎙️ Hex"]
    assert [widget.get_tooltip_text() for widget in widgets if isinstance(widget, Gtk.DrawingArea)] == [
        "Backlog", "Medium", "Estimate 3", "Bug"]
    assert sum(widget.has_css_class("hex-history-pill") for widget in widgets) == 4

monitors = [
    {"connector": "eDP-1", "label": "Built-in display (eDP-1) · Primary", "primary": True},
    {"connector": "DP-1", "label": "External 43\" (DP-1)", "primary": False},
]
pushed_monitors = []
with patch.object(reply, "load_cached_projects", return_value=projects), \
     patch.object(reply, "fetch_linear_projects", return_value=projects), \
     patch.object(reply, "available_monitors", return_value=monitors), \
     patch.object(reply, "progress_monitors", side_effect=pushed_monitors.append):
    reply.open_request("linear", None, lambda *args: None, lambda: None)
    win2 = Gtk.Window.list_toplevels()[-1]
    toast_btn = next(widget for widget in walk(win2) if widget.get_name() == "hex-toast-monitors")
    assert toast_btn.get_label() == "Toast: eDP-1", toast_btn.get_label()
    popover = toast_btn.get_popover()
    checks = {w.get_name(): w for w in walk(popover.get_child()) if isinstance(w, Gtk.CheckButton)}
    assert checks["hex-toast-monitor-eDP-1"].get_active()
    assert not checks["hex-toast-monitor-DP-1"].get_active()
    # Select a second monitor -> multi-monitor selection.
    checks["hex-toast-monitor-DP-1"].set_active(True)
    assert toast_btn.get_label() == "Toast: 2 monitors", toast_btn.get_label()
    assert pushed_monitors[-1] == ["eDP-1", "DP-1"]
    assert reply.load_toast_monitors() == ["eDP-1", "DP-1"]
    # Uncheck all -> no monitor at all.
    checks["hex-toast-monitor-eDP-1"].set_active(False)
    checks["hex-toast-monitor-DP-1"].set_active(False)
    assert toast_btn.get_label() == "Toast: Off", toast_btn.get_label()
    assert pushed_monitors[-1] == []
    assert reply.load_toast_monitors() == []

    # Typing tab: Periodic focus breaks checkbox is enabled and persists without clobbering profile selection.
    present2 = reply.open_request("typing", None, lambda *args: None, lambda: None)
    win3 = Gtk.Window.list_toplevels()[-1]
    focus_check = next(widget for widget in walk(win3) if widget.get_name() == "hex-focus-breaks")
    assert focus_check.get_sensitive()
    assert not focus_check.get_active()
    focus_check.set_active(True)
    assert reply.load_profiles()["focus_breaks"] is True
    copy_btn = next(widget for widget in walk(win3) if isinstance(widget, Gtk.ToggleButton)
                    and widget.get_label() == "Copy typing")
    copy_btn.set_active(True)
    state_after = reply.load_profiles()
    assert state_after["selected"] == "copy"
    assert state_after["focus_breaks"] is True
    focus_check.set_active(False)
    assert reply.load_profiles()["focus_breaks"] is False
    assert reply.load_profiles()["selected"] == "copy"
    win3.close()
    win2.close()

# History tab: Transcriptions (raw vs processed, pills, search, filter, playback) and Vocabulary stats.
fake_entries = [
    {
        "id": 101,
        "timestamp_ms": 1_700_000_200_000,
        "kind": "dictation",
        "model": "Model Alpha",
        "raw_text": "um deploy the widget service",
        "final_text": "Deploy the widget service.",
        "changed": True,
        "raw_words": 5,
        "final_words": 4,
        "processing_profile": "Custom rewrite",
        "processing_latency_ms": 850,
        "rewrite_model": "gemini/example-rewrite",
        "rewrite_variant": "medium",
        "rewrite_fallback": False,
        "audio_ms": 4200,
        "inference_ms": 220,
        "total_ms": 1070,
        "recording_bytes": 134400,
        "audio_path": "/tmp/fake-101.wav",
    },
    {
        "id": 102,
        "timestamp_ms": 1_700_000_100_000,
        "kind": "dictation",
        "model": "Model Beta",
        "raw_text": "Check the panel.",
        "final_text": "Check the panel.",
        "changed": False,
        "raw_words": 3,
        "final_words": 3,
        "processing_profile": "",
        "processing_latency_ms": 0,
        "audio_ms": 2100,
        "inference_ms": 150,
        "total_ms": 280,
        "recording_bytes": 67200,
        "audio_path": "",
    },
]
fake_hist_summary = {"total": 2, "modified": 1, "total_audio_ms": 6300, "total_disk_bytes": 2 * 1024 * 1024, "with_audio": 1, "models": ["Model Alpha", "Model Beta"]}
fake_vocab = [
    {
        "key": "widgetops", "term": "WidgetOps", "sounds_like": ["widget ops"], "live": True,
        "status": "active", "in_grace": False, "hits_30d": 4, "hits_total": 9,
        "added_at_ms": 1_695_000_000_000, "last_seen_ms": 1_700_000_000_000,
        "prune_count": 0, "cooldown_until_ms": 0, "readd_min_hits": 2,
    },
    {
        "key": "oldterm", "term": "OldTerm", "sounds_like": [], "live": False,
        "status": "pruned", "in_grace": False, "hits_30d": 0, "hits_total": 3,
        "added_at_ms": 1_690_000_000_000, "last_seen_ms": 1_695_000_000_000,
        "prune_count": 1, "cooldown_until_ms": 1_702_000_000_000, "readd_min_hits": 3,
    },
]
fake_vocab_summary = {
    "total": 2, "active": 1, "used": 2, "pruned": 1, "removed": 0, "cap": 50,
    "max_hits": 9, "last_prune_ms": 1_700_000_000_000,
}

class FakeWavPlayer:
    def __init__(self):
        self.loaded = []
        self.stopped = 0
        self.state = {"path": "", "label": "", "entry_id": None, "has_audio": False,
                      "playing": False, "position": 0.0, "duration": 0.0}
    def status(self):
        return dict(self.state)
    def load_and_play(self, path, *, label="", entry_id=None):
        self.loaded.append((path, label, entry_id))
        self.state.update(path=path, label=label, entry_id=entry_id, has_audio=True,
                          playing=True, position=0.5, duration=4.2)
    def pause(self):
        self.state["playing"] = False
    def toggle_play_pause(self):
        self.state["playing"] = not self.state["playing"]
    def seek(self, pos):
        self.state["position"] = pos
    def skip(self, delta):
        self.state["position"] = max(0.0, min(self.state["duration"], self.state["position"] + delta))
    def stop(self):
        self.stopped += 1
        self.state.update(playing=False, position=0.0)

fake_player = FakeWavPlayer()
fake_pb_player = FakeWavPlayer()
fake_pb_entries = [
    {
        "id": 7, "timestamp_ms": 1_700_000_300_000, "provider": "openai",
        "model": "gpt-realtime-2.1-mini", "voice": "cedar",
        "text": "Saved playback sample.", "chars": 22, "audio_ms": 1900,
        "ttfa_ms": 680, "total_ms": 1200, "cost_usd": 0.0045, "cost_exact": True,
        "ok": True, "error": "",
        "audio_path": "/tmp/fake-pb-7.wav",
    },
]
fake_pb_summary = {"total": 1, "with_audio": 1, "total_audio_ms": 1900, "total_disk_bytes": 512 * 1024, "total_cost_usd": 0.0045, "providers": ["openai"]}
hist_submitted = []
with patch.object(reply, "load_cached_projects", return_value=projects), \
     patch.object(reply, "fetch_linear_projects", return_value=projects), \
     patch.object(reply, "load_dictation_history", return_value=(fake_entries, fake_hist_summary)), \
     patch.object(reply, "load_vocabulary_stats", return_value=(fake_vocab, fake_vocab_summary)), \
     patch.object(reply, "load_playback_history", return_value=(fake_pb_entries, fake_pb_summary)):
    before_h = set(Gtk.Window.list_toplevels())
    present_h = reply.open_request("dictation-history", None, lambda *a: hist_submitted.append(a), lambda: None,
                                   wav_player=fake_player, playback_wav_player=fake_pb_player)
    win_h = next(w for w in Gtk.Window.list_toplevels() if w not in before_h)
    assert tuple(win_h.get_default_size()) == (760, 560), win_h.get_default_size()
    notebook = next(w for w in walk(win_h) if isinstance(w, Gtk.Notebook))
    assert notebook.get_n_pages() == 5
    assert notebook.get_tab_label_text(notebook.get_nth_page(3)) == "Dictation History"
    assert notebook.get_tab_label_text(notebook.get_nth_page(4)) == "Playback History"
    assert notebook.get_current_page() == 3
    hist_page = notebook.get_nth_page(3)
    summary_lbl = next(w for w in walk(hist_page) if w.get_name() == "hex-inspector-summary")
    assert "2 dictations" in summary_lbl.get_text() and "1 modified" in summary_lbl.get_text() and "2.0 MB on disk" in summary_lbl.get_text(), summary_lbl.get_text()
    labels_text = [w.get_text() for w in walk(hist_page) if isinstance(w, Gtk.Label)]
    assert "Deploy the widget service." in labels_text
    assert "um deploy the widget service" in labels_text
    assert "Processed · gemini/example-rewrite (medium) · 850ms" in labels_text, labels_text
    assert "Model Alpha" in labels_text and "Modified" in labels_text
    play_btn = next(w for w in walk(hist_page) if isinstance(w, Gtk.Button) and w.get_label() == "Play" and w.get_name() != "hex-inspector-play-pause")
    play_btn.emit("clicked")
    assert len(fake_player.loaded) == 1 and fake_player.loaded[0][2] == 101
    assert next(w for w in walk(hist_page) if w.get_name() == "hex-inspector-player-label").get_text().startswith("#101")
    # Ctrl+Enter on History tab must not submit.
    keys_h = next(ctl for ctl in win_h.observe_controllers() if isinstance(ctl, Gtk.EventControllerKey))
    assert keys_h.emit("key-pressed", Gdk.KEY_Return, 0, Gdk.ModifierType.CONTROL_MASK)
    assert hist_submitted == []
    # Modified filter hides entry #102.
    mod_btn = next(w for w in walk(hist_page) if w.get_name() == "hex-inspector-modified-only")
    mod_btn.set_active(True)
    assert "Showing 1 of 2 dictations" in summary_lbl.get_text()
    # Switch to Vocabulary sub-view.
    vocab_btn = next(w for w in walk(hist_page) if w.get_name() == "hex-inspector-vocab-btn")
    vocab_btn.set_active(True)
    vocab_sum = next(w for w in walk(hist_page) if w.get_name() == "hex-vocab-summary")
    assert "1 active / 50 cap" in vocab_sum.get_text() and "1 pruned" in vocab_sum.get_text(), vocab_sum.get_text()
    vocab_labels = [w.get_text() for w in walk(hist_page) if isinstance(w, Gtk.Label)]
    assert "WidgetOps" in vocab_labels and "30d: 4 · Total: 9" in vocab_labels
    assert any("Aliases: widget ops" in t for t in vocab_labels)
    # Vocabulary add/edit/remove/re-add controls call hex vocabulary wrappers.
    vocab_calls = []
    with patch.object(reply, "add_vocabulary_term", side_effect=lambda t, a=(): vocab_calls.append(("add", t, list(a)))), \
         patch.object(reply, "update_vocabulary_term", side_effect=lambda o, n, a=(), **kw: vocab_calls.append(("update", o, n, list(a)))), \
         patch.object(reply, "remove_vocabulary_term", side_effect=lambda t: vocab_calls.append(("remove", t))):
        add_term = next(w for w in walk(hist_page) if w.get_name() == "hex-vocab-add-term")
        add_aliases = next(w for w in walk(hist_page) if w.get_name() == "hex-vocab-add-aliases")
        add_btn = next(w for w in walk(hist_page) if w.get_name() == "hex-vocab-add-btn")
        assert not add_btn.get_sensitive()
        add_term.set_text("DemoTool")
        add_aliases.set_text("demo tool, d-tool")
        assert add_btn.get_sensitive()
        add_btn.emit("clicked")
        assert vocab_calls[-1] == ("add", "DemoTool", ["demo tool", "d-tool"]), vocab_calls
        assert add_term.get_text() == "" and add_aliases.get_text() == ""
        edit_btn = next(w for w in walk(hist_page) if isinstance(w, Gtk.MenuButton) and w.get_label() == "Edit")
        pop = edit_btn.get_popover()
        pop_term = next(w for w in walk(pop.get_child()) if w.get_name() == "hex-vocab-edit-term")
        pop_aliases = next(w for w in walk(pop.get_child()) if w.get_name() == "hex-vocab-edit-aliases")
        pop_save = next(w for w in walk(pop.get_child()) if w.get_name() == "hex-vocab-edit-save")
        pop_term.set_text("WidgetHub")
        pop_aliases.set_text("widget hub")
        pop_save.emit("clicked")
        assert vocab_calls[-1] == ("update", "WidgetOps", "WidgetHub", ["widget hub"]), vocab_calls
        remove_btn = next(w for w in walk(hist_page) if isinstance(w, Gtk.Button) and w.get_icon_name() == "edit-delete-symbolic")
        remove_btn.emit("clicked")
        assert vocab_calls[-1] == ("remove", "WidgetOps"), vocab_calls
        readd_btn = next(w for w in walk(hist_page) if isinstance(w, Gtk.Button) and w.get_label() == "Re-add")
        readd_btn.emit("clicked")
        assert vocab_calls[-1] == ("add", "OldTerm", []), vocab_calls
    # Switch to Playback History tab (page 4).
    notebook.set_current_page(4)
    pb_page = notebook.get_nth_page(4)
    pb_sum = next(w for w in walk(pb_page) if w.get_name() == "hex-pb-history-summary")
    assert "1 clips" in pb_sum.get_text() and "1 with audio" in pb_sum.get_text() and "512 KB on disk" in pb_sum.get_text() and "$0.0045 credits" in pb_sum.get_text(), pb_sum.get_text()
    pb_labels = [w.get_text() for w in walk(pb_page) if isinstance(w, Gtk.Label)]
    assert "Saved playback sample." in pb_labels and "cedar" in pb_labels and "$0.0045" in pb_labels
    pb_play_btn = next(w for w in walk(pb_page) if isinstance(w, Gtk.Button) and w.get_label() == "Play" and w.get_name() != "hex-pb-history-play-pause")
    pb_play_btn.emit("clicked")
    assert len(fake_pb_player.loaded) == 1 and fake_pb_player.loaded[0][2] == 7
    win_h.close()
    assert fake_player.stopped >= 1 and fake_pb_player.stopped >= 1

# Playback tab: Provider dropdown switches Voice dropdown between Gemini and OpenAI pools.
class FakeSpeech:
    def __init__(self):
        self.provider = "gemini"
        self.voice_choice = None
    def status(self):
        return {
            "text": "", "provider": self.provider, "voice_choice": self.voice_choice,
            "active_voice": None, "playing": False, "streaming": False,
            "position": 0.0, "duration": 0.0, "has_audio": False,
        }
    def set_provider(self, provider):
        if provider != self.provider:
            self.provider = provider
            if provider == "gemini":
                self.voice_choice = None
    def set_voice(self, choice):
        self.voice_choice = choice
    def speak(self, _text):
        pass

fake_speech = FakeSpeech()
with patch.object(reply, "load_cached_projects", return_value=projects), \
     patch.object(reply, "fetch_linear_projects", return_value=projects):
    before_p = set(Gtk.Window.list_toplevels())
    reply.open_request("playback", None, lambda *a: None, lambda: None, speech=fake_speech)
    win_p = next(w for w in Gtk.Window.list_toplevels() if w not in before_p)
    provider_dd = next(w for w in walk(win_p) if w.get_name() == "hex-playback-provider")
    voice_dd = next(w for w in walk(win_p) if w.get_name() == "hex-playback-voice")
    assert provider_dd.get_model().get_n_items() == 3
    assert [provider_dd.get_model().get_string(i) for i in range(3)] == ["Gemini", "OpenAI Mini", "OpenAI Full"]
    assert voice_dd.get_model().get_n_items() == 7  # Random (6) + 6 Gemini voices
    assert voice_dd.get_model().get_string(0) == "Random (6)"
    provider_dd.set_selected(1)  # OpenAI Mini
    assert fake_speech.provider == "openai-mini"
    assert voice_dd.get_model().get_n_items() == 11  # Random (10) + 10 OpenAI voices
    assert voice_dd.get_model().get_string(0) == "Random (10)"
    assert voice_dd.get_model().get_string(1) == "marin"
    voice_dd.set_selected(2)  # cedar
    assert fake_speech.voice_choice == "cedar"
    provider_dd.set_selected(2)  # OpenAI Full preserves cedar
    assert fake_speech.provider == "openai-full"
    assert fake_speech.voice_choice == "cedar"
    assert voice_dd.get_selected() == 2
    provider_dd.set_selected(0)  # back to Gemini resets voice to Random
    assert fake_speech.provider == "gemini"
    assert fake_speech.voice_choice is None
    assert voice_dd.get_selected() == 0
    win_p.close()
'''
        with TemporaryDirectory() as directory:
            env = {**os.environ, "XDG_RUNTIME_DIR": directory, "XDG_STATE_HOME": directory, "GDK_BACKEND": "broadway",
                   "BROADWAY_DISPLAY": ":31", "GTK_A11Y": "none", "PYTHONPATH": str(ROOT / "hex")}
            with subprocess.Popen(["gtk4-broadwayd", ":31"], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as display:
                try:
                    deadline = time.monotonic() + 3
                    while not list(Path(directory).glob("broadway*.socket")):
                        self.assertTrue(display.poll() is None and time.monotonic() < deadline,
                                        "Could not start disposable Broadway display")
                        time.sleep(.02)
                    result = subprocess.run([SYSTEM_PYTHON, "-c", script], env=env,
                                            capture_output=True, text=True, timeout=9)
                    self.assertEqual(result.returncode, 0, result.stderr)
                finally:
                    display.terminate()
                    try:
                        display.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        display.kill()
                        display.wait(timeout=2)
