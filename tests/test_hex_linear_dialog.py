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
