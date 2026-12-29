"""Build the shared Linear and Typing dialog and the Linear reply window."""

import base64
from datetime import datetime
from functools import cache
import json
from math import pi
from pathlib import Path
import re
import sys
from threading import Thread

import cairo
import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from clipboard_speech import PROVIDER_OPTIONS, PROVIDER_VOICES, VOICES, ClipboardSpeech, read_clipboard
from hex_inspector import (
    WavPlayer, add_vocabulary_term, filter_dictation_history,
    filter_playback_history, filter_vocabulary_rows, format_bytes,
    format_cost_usd, format_date_ms, format_duration_ms, format_latency_ms,
    format_timestamp_ms, load_dictation_history, load_playback_history,
    load_vocabulary_stats, parse_aliases, remove_vocabulary_term,
    sort_vocabulary_rows, update_vocabulary_term,
)
from linear_images import MAX_IMAGES, MAX_IMAGE_BYTES, MAX_PIXELS, MAX_SIDE, MAX_TOTAL_BYTES, ImageContextError, validate_image
from linear_issue import (
    fetch_linear_projects, load_cached_projects, load_history,
    load_toast_monitors, save_toast_monitors,
)
from typing_profiles import PROFILES, load_profiles, save_profiles
from typing_replay import progress_monitors
from typing_training import open_training


TABBED_SHORTCUTS = (
    ("Ctrl+Enter", "Send request / Type text"),
    ("Enter", "New line"),
    ("Ctrl+V / Ctrl+Shift+V", "Paste text or image (Linear tab)"),
    ("Hold numpad /", "Dictate and send a Linear request"),
    ("Double-tap numpad /", "Open or switch to Linear tab"),
    ("Tab / Enter in Project Name", "Use the suggested project or skip to the draft"),
    ("Hold numpad 9", "Dictate and type"),
    ("Double-tap numpad 9", "Open or switch to Typing tab"),
    ("Tap numpad 8", "Read clipboard aloud / stop"),
    ("Double-tap numpad 8", "Open or switch to Playback tab"),
    ("Dictation History tab", "Browse transcriptions, audio playback, and vocabulary frequencies"),
    ("Playback History tab", "Browse and replay saved TTS playback history"),
    ("Escape", "Back / Close"),
)

REPLY_SHORTCUTS = (
    ("Ctrl+Enter", "Send reply"),
    ("Enter", "New line"),
    ("Ctrl+V / Ctrl+Shift+V", "Paste text or image"),
    ("Escape", "Close"),
)
LINEAR_WINDOW_SIZE = (640, 480)
STATUS_KINDS = {
    "duplicate": "duplicate",
    "backlog": "backlog",
    "unsure": "backlog",
    "triage": "triage",
    "in progress": "started",
    "in review": "started",
    "done": "completed",
    "canceled": "canceled",
    "cancelled": "canceled",
}
PRIORITY_KINDS = ("none", "urgent", "high", "medium", "low")


def _clear_children(container):
    while (child := container.get_first_child()) is not None:
        container.remove(child)


def _preview_picture(texture):
    return Gtk.Picture(paintable=texture, height_request=96, hexpand=True,
                       can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN)


@cache
def style_tabs(display):
    provider = Gtk.CssProvider()
    provider.load_from_string("""
        .hex-tabs > header.top {
            background: alpha(@theme_fg_color, 0.045);
            border: 0;
            border-bottom: 1px solid alpha(@theme_fg_color, 0.20);
            border-radius: 8px 8px 0 0;
            padding: 4px 4px 0;
            box-shadow: none;
        }
        .hex-tabs > header.top > tabs > tab {
            background: transparent;
            border: 1px solid transparent;
            border-radius: 7px 7px 0 0;
            margin: 0 2px -1px;
            min-height: 0;
            min-width: 0;
            padding: 5px 10px;
            box-shadow: none;
            color: alpha(@theme_fg_color, 0.72);
        }
        .hex-tabs > header.top > tabs > tab:hover {
            background: alpha(@theme_fg_color, 0.07);
        }
        .hex-tabs > header.top > tabs > tab:checked {
            background: @theme_bg_color;
            border-color: alpha(@theme_fg_color, 0.20);
            border-bottom-color: @theme_bg_color;
            color: @theme_fg_color;
        }
        .hex-help-button {
            min-width: 26px;
            min-height: 26px;
            padding: 0;
            border-radius: 999px;
            font-weight: 600;
            color: alpha(@theme_fg_color, 0.72);
            border: 1px solid alpha(@theme_fg_color, 0.22);
        }
        .hex-project-entry {
            min-height: 32px;
            border-radius: 6px;
        }
        .hex-project-icon {
            padding: 0 6px;
            background: @theme_base_color;
        }
        .hex-project-tray {
            padding: 6px;
            border-radius: 8px;
            border: 1px solid alpha(@theme_fg_color, 0.14);
            background: alpha(@theme_fg_color, 0.03);
        }
        .hex-project-chip {
            min-width: 0;
            min-height: 0;
            padding: 3px 10px;
            border-radius: 999px;
            font-size: 0.86em;
        }
        .hex-project-chip:checked {
            background: @theme_selected_bg_color;
            color: @theme_selected_fg_color;
        }
        .hex-history-card {
            padding: 10px;
            border-radius: 8px;
            border: 1px solid alpha(@theme_fg_color, 0.16);
            background: alpha(@theme_fg_color, 0.03);
        }
        .hex-history-id { font-family: monospace; font-size: 0.85em; }
        .hex-history-link { padding: 0; min-height: 0; font-weight: 600; }
        .hex-history-pill {
            padding: 3px 7px;
            border-radius: 999px;
            border: 1px solid alpha(@theme_fg_color, 0.16);
            font-size: 0.86em;
        }
        .hex-inspector-card {
            padding: 9px 10px;
            border-radius: 8px;
            border: 1px solid alpha(@theme_fg_color, 0.15);
            background: alpha(@theme_fg_color, 0.025);
        }
        .hex-inspector-modified {
            border-color: alpha(#d97706, 0.55);
            color: #f59e0b;
        }
        .hex-inspector-player {
            padding: 8px 10px;
            border-radius: 8px;
            border: 1px solid alpha(@theme_fg_color, 0.16);
            background: alpha(@theme_fg_color, 0.04);
        }
        .hex-inspector-raw {
            padding-top: 4px;
            border-top: 1px dashed alpha(@theme_fg_color, 0.14);
        }
        .hex-vocab-row {
            padding: 7px 10px;
            border-radius: 8px;
            border: 1px solid alpha(@theme_fg_color, 0.13);
            background: alpha(@theme_fg_color, 0.02);
        }
        .hex-vocab-bar {
            min-height: 4px;
        }
        .hex-vocab-status-pruned {
            border-color: alpha(#d97706, 0.55);
            color: #f59e0b;
        }
        .hex-vocab-status-removed {
            border-color: alpha(#dc2626, 0.55);
            color: #ef4444;
        }
    """)
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def clipboard_has_image(clipboard):
    formats = clipboard.get_formats()
    return any(kind.is_a(Gdk.Texture) for kind in formats.get_gtypes()) or any(
        mime.startswith("image/") for mime in formats.get_mime_types())


def format_timestamp(raw_time):
    if not isinstance(raw_time, str) or not raw_time:
        return ""
    try:
        moment = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
        return moment.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return raw_time


def best_project(names, value):
    prefix = value.strip().casefold()
    if not prefix:
        return None
    return min((name for name in names if name.casefold().startswith(prefix)),
               key=lambda name: (len(name), name.casefold()), default=None)


def _format_monitor_label(connector, display_name="", *, primary=False):
    name = display_name.strip() if isinstance(display_name, str) else ""
    base = f"{name} ({connector})" if name and connector not in name else (name or connector)
    return f"{base} · Primary" if primary else base


def available_monitors(display=None):
    """Return active monitors ordered left-to-right from Mutter DisplayConfig, falling back to GDK."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        _serial, physical, logical, _props = bus.call_sync(
            "org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig",
            "org.gnome.Mutter.DisplayConfig", "GetCurrentState", None, None,
            Gio.DBusCallFlags.NO_AUTO_START, 200, None,
        ).unpack()
        names = {
            spec[0]: (props.get("display-name") or "").strip()
            for spec, _modes, props in physical
            if spec and isinstance(spec[0], str)
        }
        items = []
        for x, y, _scale, _transform, primary, specs, _props in logical:
            for spec in specs:
                connector = spec[0] if spec and isinstance(spec[0], str) else ""
                if connector:
                    items.append((x, y, connector, bool(primary), names.get(connector, "")))
        items.sort(key=lambda item: (item[0], item[1], item[2]))
        if items:
            return [
                {"connector": conn, "label": _format_monitor_label(conn, name, primary=primary), "primary": primary}
                for _x, _y, conn, primary, name in items
            ]
    except GLib.Error:
        pass

    target = display or Gdk.Display.get_default()
    if target is None:
        return []
    monitors = target.get_monitors()
    found = []
    for index in range(monitors.get_n_items()):
        monitor = monitors.get_item(index)
        connector = (monitor.get_connector() or "").strip() or f"monitor-{index + 1}"
        desc = (monitor.get_description() or monitor.get_model() or "").strip()
        geom = monitor.get_geometry()
        found.append((geom.x, geom.y, connector, index == 0, desc))
    found.sort(key=lambda item: (item[0], item[1], item[2]))
    return [
        {"connector": conn, "label": _format_monitor_label(conn, desc, primary=primary), "primary": primary}
        for _x, _y, conn, primary, desc in found
    ]


def _default_toast_connectors(monitors):
    for item in monitors:
        if item.get("primary"):
            return [item["connector"]]
    return [monitors[0]["connector"]] if monitors else []


def _toast_monitors_button_label(selected, monitors):
    if selected is None:
        connectors = _default_toast_connectors(monitors)
        return f"Toast: {connectors[0]}" if connectors else "Toast: Primary"
    if not selected:
        return "Toast: Off"
    if len(selected) == 1:
        return f"Toast: {selected[0]}"
    return f"Toast: {len(selected)} monitors"


def history_icon(kind, tooltip, tint=""):
    icon = Gtk.DrawingArea(content_width=14, content_height=14, valign=Gtk.Align.CENTER,
                           tooltip_text=tooltip)
    icon.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])

    def draw(widget, cr, width, height):
        color = Gdk.RGBA()
        if not tint or not color.parse(tint):
            color = widget.get_color()
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        cr.scale(width / 24, height / 24)
        cr.set_line_width(2.4)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        if kind == "none":
            for x in (5, 12, 19):
                cr.arc(x, 12, 1.25, 0, 2 * pi)
                cr.fill()
        elif kind == "urgent":
            cr.move_to(13, 2)
            for x, y in ((4, 14), (11, 14), (10, 22), (20, 10), (13, 10), (13, 2)):
                cr.line_to(x, y)
        elif kind in {"high", "medium", "low"}:
            for index in range({"high": 5, "medium": 3, "low": 2}[kind]):
                x = 2 + index * 5
                cr.move_to(x, 20)
                cr.line_to(x, 19.9 - index * 4)
        elif kind == "estimate":
            cr.move_to(12, 4)
            cr.line_to(21, 20)
            cr.line_to(3, 20)
            cr.close_path()
        elif kind == "label":
            cr.arc(12, 12, 6, 0, 2 * pi)
            cr.fill()
        else:
            if kind in {"backlog", "triage"}:
                cr.set_dash([0.1, 4.8])
            cr.arc(12, 12, 9.5, 0, 2 * pi)
            cr.stroke()
            if kind == "started":
                cr.arc(12, 12, 6, -pi / 2, pi / 2)
                cr.fill()
            elif kind == "completed":
                cr.move_to(7, 12)
                cr.line_to(10, 15)
                cr.line_to(17, 8)
            elif kind in {"canceled", "duplicate"}:
                cr.move_to(8, 8)
                cr.line_to(16, 16)
                if kind == "canceled":
                    cr.move_to(16, 8)
                    cr.line_to(8, 16)
        cr.stroke()

    icon.set_draw_func(draw)
    return icon


def history_issue_card(item):
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    card.add_css_class("hex-history-card")
    url = str(item.get("url") or "")
    if match := re.search(r"/issue/([a-z][a-z0-9]*-\d+)(?=[/?#]|$)", url, re.I):
        identifier = Gtk.Label(label=match[1].upper(), xalign=0)
        identifier.add_css_class("hex-history-id")
        identifier.add_css_class("dim-label")
        card.append(identifier)
    heading = Gtk.Box(spacing=6)
    status = str(item.get("status") or "")
    state = STATUS_KINDS.get(status.casefold())
    heading.append(history_icon(state or item.get("statusType") or "unstarted", status or "Status unavailable"))
    title = str(item.get("issueTitle") or item.get("message") or item.get("title") or url)
    title_label = Gtk.Label(label=title, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
    if url.startswith("https://"):
        link = Gtk.LinkButton(uri=url, child=title_label, hexpand=True, tooltip_text=title)
        link.add_css_class("flat")
        link.add_css_class("hex-history-link")
        heading.append(link)
    else:
        heading.append(title_label)
    card.append(heading)

    metadata = Adw.WrapBox(child_spacing=6, line_spacing=4)

    def pill(label="", icon=None):
        box = Gtk.Box(spacing=4)
        box.add_css_class("hex-history-pill")
        if icon:
            box.append(icon)
        if label:
            box.append(Gtk.Label(label=label, ellipsize=Pango.EllipsizeMode.END, max_width_chars=28,
                                 tooltip_text=label))
        metadata.append(box)

    priority = item.get("priority")
    kind = PRIORITY_KINDS[priority] if type(priority) is int and 0 <= priority < len(PRIORITY_KINDS) else "none"
    pill(icon=history_icon(kind, kind.title() if kind != "none" else "No priority",
                          "#d36d68" if kind == "urgent" else ""))
    if type(estimate := item.get("estimate")) in (int, float) and 0 <= estimate < float("inf"):
        pill(f"{estimate:g}", history_icon("estimate", f"Estimate {estimate:g}"))
    if isinstance(labels := item.get("labels"), list):
        colors = item.get("labelColors")
        for label in labels:
            if isinstance(label, str) and label:
                tint = colors.get(label, "") if isinstance(colors, dict) else ""
                pill(label, history_icon("label", label, tint if isinstance(tint, str) and tint else "#78999c"))
    if isinstance(project := item.get("project"), str) and project:
        pill(f"{item.get('projectIcon') or '📁'} {project}")
    card.append(metadata)
    return card


def _populate_history(history_list):
    _clear_children(history_list)
    entries = load_history()
    if not entries:
        empty = Gtk.Label(label="No Linear issues created yet.", xalign=0)
        empty.add_css_class("dim-label")
        history_list.append(empty)
        return
    for entry in entries:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        stamp = format_timestamp(entry.get("created_at"))
        if stamp:
            time_label = Gtk.Label(label=stamp, xalign=0)
            time_label.add_css_class("dim-label")
            card.append(time_label)
        transcript = str(entry.get("transcript") or "")
        if transcript:
            card.append(Gtk.Label(label=transcript, selectable=True, xalign=0, wrap=True,
                                  wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=48))
        for item in entry.get("issues") or ():
            if isinstance(item, dict):
                card.append(history_issue_card(item))
        for shot_path in entry.get("screenshots") or ():
            if not isinstance(shot_path, str) or not Path(shot_path).is_file():
                continue
            try:
                texture = Gdk.Texture.new_from_filename(shot_path)
            except GLib.Error:
                continue
            card.append(_preview_picture(texture))
        history_list.append(card)


def _build_shortcuts_window(parent, rows, on_close):
    dialog = Gtk.Window(title="Keyboard shortcuts", transient_for=parent,
                        destroy_with_parent=True, resizable=False)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16,
                   margin_bottom=16, margin_start=16, margin_end=16)
    grid = Gtk.Grid(column_spacing=16, row_spacing=8)
    for index, (keys_text, description) in enumerate(rows):
        key_label = Gtk.Label(xalign=0)
        key_label.set_markup(f"<b>{GLib.markup_escape_text(keys_text)}</b>")
        grid.attach(key_label, 0, index, 1, 1)
        grid.attach(Gtk.Label(label=description, xalign=0, wrap=True), 1, index, 1, 1)
    body.append(grid)
    close_btn = Gtk.Button(label="Close", halign=Gtk.Align.END)
    close_btn.connect("clicked", lambda _: dialog.close())
    body.append(close_btn)
    dialog.set_child(body)

    def help_key(_controller, keyval, _keycode, _state):
        if keyval == Gdk.KEY_Escape:
            dialog.close()
            return True
        return False

    help_keys = Gtk.EventControllerKey()
    help_keys.connect("key-pressed", help_key)
    dialog.add_controller(help_keys)
    dialog.connect("close-request", on_close)
    return dialog


def build_dialog(window, question, submit_text, *, tab=None, closed=lambda: None, typing_error=None, speech=None, wav_player=None, playback_wav_player=None):
    style_tabs(window.get_display())
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14,
                      margin_bottom=14, margin_start=14, margin_end=14)
    linear = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    tabs = stack = history_list = project = None
    active_speech = None
    active_wav_player = None
    active_playback_wav_player = None
    refresh_playback = None
    refresh_inspector = None
    refresh_wav_player = None
    set_inspector_visible = None
    refresh_playback_history = None
    refresh_playback_history_player = None
    set_playback_history_visible = None
    playback_timer = None
    inspector_loaded = False
    playback_history_loaded = False
    project_icons = {}
    window_closed = False
    help_window = None

    help_btn = Gtk.Button(label="?", tooltip_text="Keyboard shortcuts", valign=Gtk.Align.CENTER)
    help_btn.add_css_class("flat")
    help_btn.add_css_class("hex-help-button")
    if tab is None:
        header = Gtk.Box(spacing=8)
        question_label = Gtk.Label(label=question, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                   max_width_chars=48, hexpand=True)
        help_btn.set_valign(Gtk.Align.START)
        help_btn.set_halign(Gtk.Align.END)
        header.append(question_label)
        header.append(help_btn)
        linear.append(header)
        content.append(linear)
        window.set_child(content)
    else:
        tabs = Gtk.Notebook(show_border=False)
        tabs.add_css_class("hex-tabs")
        tabs.set_action_widget(help_btn, Gtk.PackType.END)
        linear.set_margin_top(10)
        project_bar = Adw.WrapBox(child_spacing=6, line_spacing=6)
        project_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                            propagate_natural_height=True, max_content_height=132)
        project_scroll.add_css_class("hex-project-tray")
        project_scroll.set_child(project_bar)
        linear.append(project_scroll)
        tabs.append_page(linear, Gtk.Label(label="Linear"))
        tabs.append_page(typing_options(window, typing_error), Gtk.Label(label="Typing"))
        active_speech = speech if speech is not None else ClipboardSpeech()
        playback_pane, refresh_playback = playback_options(window, active_speech, lambda msg: show_error(msg))
        tabs.append_page(playback_pane, Gtk.Label(label="Playback"))
        active_wav_player = wav_player if wav_player is not None else WavPlayer()
        inspector_pane, refresh_inspector, refresh_wav_player, set_inspector_visible = history_inspector_pane(active_wav_player)
        tabs.append_page(inspector_pane, Gtk.Label(label="Dictation History"))
        active_playback_wav_player = playback_wav_player if playback_wav_player is not None else WavPlayer()
        pb_hist_pane, refresh_playback_history, refresh_playback_history_player, set_playback_history_visible = playback_history_pane(active_playback_wav_player)
        tabs.append_page(pb_hist_pane, Gtk.Label(label="Playback History"))
        content.append(tabs)

        stack = Gtk.Stack()
        stack.add_named(content, "compose")

        history_pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14,
                               margin_bottom=14, margin_start=14, margin_end=14)
        history_header = Gtk.Box(spacing=8)
        back_btn = Gtk.Button(label="Back")
        history_title = Gtk.Label(xalign=0, hexpand=True)
        history_title.set_markup("<b>Recent Linear issues</b>")
        history_header.append(back_btn)
        history_header.append(history_title)
        history_pane.append(history_header)
        history_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        history_scroll = Gtk.ScrolledWindow(vexpand=True, min_content_height=340, max_content_height=520,
                                            propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        history_scroll.set_child(history_list)
        history_pane.append(history_scroll)
        stack.add_named(history_pane, "history")
        window.set_child(stack)

    answer = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False,
                          top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
    scroll = Gtk.ScrolledWindow(min_content_height=160 if tabs else 144, max_content_height=420,
                                propagate_natural_height=True, has_frame=True, vexpand=True,
                                hscrollbar_policy=Gtk.PolicyType.NEVER)
    scroll.set_child(answer)
    if tabs is not None:
        editor = Gtk.Overlay(child=scroll, vexpand=True)
        project_picker = Gtk.Box(halign=Gtk.Align.START, valign=Gtk.Align.START, margin_start=8)
        project = Gtk.Entry(name="hex-project-name", placeholder_text="Project Name", width_chars=20,
                            max_width_chars=24)
        project.add_css_class("hex-project-entry")
        project.update_property([Gtk.AccessibleProperty.LABEL], ["Project Name"])
        project_icon = Gtk.Label(visible=False)
        project_icon.add_css_class("hex-project-icon")
        project_picker.append(project)
        project_picker.append(project_icon)
        editor.add_overlay(project_picker)
        content.append(editor)
    else:
        content.append(scroll)

    placeholders = typing_placeholders() if tabs else None
    if placeholders is not None:
        content.append(placeholders)

    attachments = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    previews = Gtk.ScrolledWindow(max_content_height=220, propagate_natural_height=True,
                                  hscrollbar_policy=Gtk.PolicyType.NEVER, visible=False)
    previews.set_child(attachments)
    content.append(previews)
    error = Gtk.Label(xalign=0, wrap=True, max_width_chars=34, visible=False)
    error.add_css_class("error")
    content.append(error)

    footer = Gtk.Box(spacing=8)
    paste = Gtk.Button(label="Paste image", halign=Gtk.Align.START)
    footer.append(paste)
    history_btn = toast_btn = None
    if tabs is not None:
        history_btn = Gtk.Button(label="History", halign=Gtk.Align.START)
        footer.append(history_btn)
        toast_popover = Gtk.Popover()
        toast_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                            margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
        toast_heading = Gtk.Label(xalign=0)
        toast_heading.set_markup("<b>Progress toast monitors</b>")
        toast_box.append(toast_heading)
        toast_checks = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        toast_box.append(toast_checks)
        toast_popover.set_child(toast_box)
        toast_btn = Gtk.MenuButton(name="hex-toast-monitors", popover=toast_popover,
                                   halign=Gtk.Align.START,
                                   tooltip_text="Choose which monitors show the Linear progress toast")
        footer.append(toast_btn)
    draft_hint = Gtk.Label(label="Enter a draft to enable Type text.", visible=False,
                           xalign=0, wrap=True)
    draft_hint.add_css_class("dim-label")
    footer.append(draft_hint)
    buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END, hexpand=True)
    cancel = Gtk.Button(label="Cancel")
    send = Gtk.Button(label="Send request" if tabs else "Send reply", sensitive=False)
    send.add_css_class("suggested-action")
    buttons.append(cancel)
    buttons.append(send)
    footer.append(buttons)
    content.append(footer)

    buffer = answer.get_buffer()
    images = []
    reading = submitted = False
    cancellable = Gio.Cancellable()

    def typing():
        return tabs is not None and tabs.get_current_page() == 1

    def on_playback():
        return tabs is not None and tabs.get_current_page() == 2

    def on_history():
        return tabs is not None and tabs.get_current_page() == 3

    def on_playback_history():
        return tabs is not None and tabs.get_current_page() == 4

    def text():
        start, end = buffer.get_bounds()
        value = buffer.get_text(start, end, True)
        return value if typing() else value.strip()

    if project is not None:
        chips = {}
        model = Gtk.ListStore(str)
        completion = Gtk.EntryCompletion(model=model, text_column=0, minimum_key_length=1,
                                         popup_completion=False, inline_completion=True)
        project.set_completion(completion)

        def update_completion(*_args):
            typed = project.get_text()
            match = best_project(project_icons, typed)
            project_icon.set_visible(match is not None)
            project_icon.set_text(project_icons.get(match, ""))
            for name, button in chips.items():
                button.set_active(name == match)
            # Keep the case already typed so GTK can select just the suggested suffix.
            suggestion = typed + match[len(typed):] if match and match[:len(typed)].casefold() == typed.casefold() else ""
            if len(model) and model[0][0] == suggestion:
                return
            model.clear()
            if suggestion:
                model.append((suggestion,))

        def apply_projects(items):
            if window_closed:
                return GLib.SOURCE_REMOVE
            project_icons.clear()
            project_icons.update((item["name"], item.get("icon") or "📁") for item in items)
            _clear_children(project_bar)
            chips.clear()
            for name in (None, *project_icons):
                label = f"{project_icons[name]} {name}" if name else "Auto"
                button = Gtk.ToggleButton(label=label)
                button.add_css_class("hex-project-chip")
                if name is not None:
                    button.set_group(chips[None])
                button.connect("clicked", select_project, name)
                chips[name] = button
                project_bar.append(button)
            project_scroll.set_visible(bool(project_icons))
            update_completion()
            return GLib.SOURCE_REMOVE

        def select_project(_button, name):
            project.set_text(name or "")
            update_completion()
            window.set_focus(answer)

        def load_projects():
            GLib.idle_add(apply_projects, fetch_linear_projects())

        project.connect("changed", update_completion)
        apply_projects(load_cached_projects())
        Thread(target=load_projects, daemon=True).start()

    if toast_btn is not None:
        toast_monitor_state = {"monitors": [], "selected": load_toast_monitors(), "syncing": False}

        def refresh_toast_monitors(*_args):
            monitors = available_monitors(window.get_display())
            saved = load_toast_monitors()
            toast_monitor_state["monitors"] = monitors
            toast_monitor_state["selected"] = saved
            active_set = set(_default_toast_connectors(monitors) if saved is None else saved)
            known = {item["connector"] for item in monitors}
            entries = [*monitors, *(
                {"connector": conn, "label": f"{conn} (disconnected)", "primary": False}
                for conn in (saved or ()) if conn not in known
            )]
            toast_monitor_state["syncing"] = True
            try:
                _clear_children(toast_checks)
                if not entries:
                    empty = Gtk.Label(label="No monitors detected.", xalign=0)
                    empty.add_css_class("dim-label")
                    toast_checks.append(empty)
                else:
                    for item in entries:
                        check = Gtk.CheckButton(label=item["label"], active=item["connector"] in active_set)
                        check.set_name(f"hex-toast-monitor-{item['connector']}")
                        check.connect("toggled", on_toast_monitor_toggled)
                        toast_checks.append(check)
                toast_btn.set_label(_toast_monitors_button_label(saved, monitors))
            finally:
                toast_monitor_state["syncing"] = False

        def on_toast_monitor_toggled(_button):
            if toast_monitor_state["syncing"]:
                return
            checked = []
            child = toast_checks.get_first_child()
            while child is not None:
                if isinstance(child, Gtk.CheckButton) and child.get_active():
                    name = child.get_name() or ""
                    if name.startswith("hex-toast-monitor-"):
                        checked.append(name.removeprefix("hex-toast-monitor-"))
                child = child.get_next_sibling()
            try:
                saved = save_toast_monitors(checked)
            except OSError:
                show_error("Could not save progress toast monitor selection.")
                return
            toast_monitor_state["selected"] = saved
            toast_btn.set_label(_toast_monitors_button_label(saved, toast_monitor_state["monitors"]))
            progress_monitors(saved)

        toast_popover.connect("show", refresh_toast_monitors)
        refresh_toast_monitors()

    def open_shortcuts(_button):
        nonlocal help_window
        if help_window is not None:
            help_window.present()
            return

        def help_close(_win):
            nonlocal help_window
            help_window = None
            return False

        rows = TABBED_SHORTCUTS if tabs is not None else REPLY_SHORTCUTS
        help_window = _build_shortcuts_window(window, rows, help_close)
        help_window.present()

    def submit(_button):
        nonlocal submitted
        if not send.get_sensitive():
            return
        if on_playback():
            active_speech.speak(text())
            if refresh_playback is not None:
                refresh_playback()
            return
        if submitted:
            return
        submitted = True
        on_typing = typing()
        active = "typing" if on_typing else "linear"
        draft = text()
        attached = () if on_typing else tuple(("image/png", image) for image in images)
        suggested = best_project(project_icons, project.get_text()) if project is not None and not on_typing else None
        window.close()
        submit_text(active, draft, attached, suggested)

    def update_send(*_args):
        if on_playback():
            send.set_sensitive(bool(text()))
            draft_hint.set_visible(False)
            return
        on_typing = typing()
        ready = typing_error is None if on_typing else not reading
        has_text = bool(text())
        can_send = ready and (has_text or (tabs is None and bool(images)))
        send.set_sensitive(can_send)
        draft_hint.set_visible(on_typing and ready and not has_text)

    def tab_changed(*_args):
        nonlocal inspector_loaded, playback_history_loaded
        on_typing = typing()
        in_playback = on_playback()
        in_dict_history = on_history()
        in_pb_history = on_playback_history()
        in_any_history = in_dict_history or in_pb_history
        on_linear = not on_typing and not in_playback and not in_any_history
        tabs.set_vexpand(in_any_history)
        if set_inspector_visible is not None:
            set_inspector_visible(in_dict_history)
        if set_playback_history_visible is not None:
            set_playback_history_visible(in_pb_history)
        if tabs is not None:
            scroll.set_visible(not in_any_history)
            editor.set_visible(not in_any_history)
        footer.set_visible(not in_any_history)
        send.set_label("Speak" if in_playback else ("Type text" if on_typing else "Send request"))
        paste.set_visible(on_linear)
        if history_btn is not None:
            history_btn.set_visible(on_linear)
        if toast_btn is not None:
            toast_btn.set_visible(on_linear)
        project_picker.set_visible(on_linear)
        scroll.set_margin_top(16 if on_linear else 0)
        answer.set_top_margin(26 if on_linear else 8)
        previews.set_visible(bool(images) and on_linear)
        placeholders.set_visible(on_typing)
        error.set_visible(False)
        if in_playback and active_speech is not None:
            if not text():
                initial = active_speech.status()["text"] or read_clipboard()
                if initial:
                    buffer.set_text(initial)
            if refresh_playback is not None:
                refresh_playback()
        if in_dict_history and refresh_inspector is not None:
            if not inspector_loaded:
                inspector_loaded = True
                refresh_inspector()
            if refresh_wav_player is not None:
                refresh_wav_player()
        if in_pb_history and refresh_playback_history is not None:
            if not playback_history_loaded:
                playback_history_loaded = True
                refresh_playback_history()
            if refresh_playback_history_player is not None:
                refresh_playback_history_player()
        update_send()
        if not in_any_history:
            window.set_focus(project if on_linear else answer)

    def present(name, token=None):
        if stack is not None:
            stack.set_visible_child_name("compose")
        if tabs is not None:
            page = {
                "linear": 0, "typing": 1, "playback": 2,
                "history": 3, "dictation-history": 3,
                "playback-history": 4,
            }.get(name, 0)
            tabs.set_current_page(page)
        if token:
            window.set_startup_id(token)
        if name not in ("history", "dictation-history", "playback-history"):
            window.set_focus(project if name == "linear" and project is not None else answer)
        window.present()

    def show_error(message):
        error.set_label(message)
        error.set_visible(True)

    def image_ready(clipboard, result):
        nonlocal reading
        try:
            texture = clipboard.read_texture_finish(result)
            if texture is None:
                raise ImageContextError("Copy an image or screenshot, then paste it here.")
            width, height = texture.get_width(), texture.get_height()
            if width * height > MAX_PIXELS or max(width, height) > MAX_SIDE:
                raise ImageContextError("The image is too large. Use at most 20 megapixels and 8192 pixels per side.")
            image = texture.save_to_png_bytes().get_data()
            if len(image) > MAX_IMAGE_BYTES or sum(map(len, images)) + len(image) > MAX_TOTAL_BYTES:
                raise ImageContextError("Use at most 5 MiB per image and 12 MiB of images per message.")
            validate_image(image, "image/png")
            if image in images:
                raise ImageContextError("That image is already attached.")
            if len(images) >= MAX_IMAGES:
                raise ImageContextError("You can attach up to six images per message.")
            row = Gtk.Box(spacing=8)
            picture = _preview_picture(texture)
            remove = Gtk.Button(icon_name="edit-delete-symbolic", tooltip_text="Remove image", valign=Gtk.Align.CENTER)

            def remove_image(_button):
                images.remove(image)
                attachments.remove(row)
                previews.set_visible(bool(images))
                update_send()

            remove.connect("clicked", remove_image)
            row.append(picture)
            row.append(remove)
            attachments.append(row)
            images.append(image)
            previews.set_visible(not typing())
        except GLib.Error:
            if not cancellable.is_cancelled() and not typing():
                show_error("Could not read the clipboard image. Copy a PNG, JPEG, or WebP image and try again.")
        except ImageContextError as failure:
            if not typing():
                show_error(str(failure))
        finally:
            reading = False
            paste.set_sensitive(True)
            update_send()

    def paste_image(*_args):
        nonlocal reading
        if reading:
            return
        reading = True
        error.set_visible(False)
        paste.set_sensitive(False)
        update_send()
        answer.get_clipboard().read_texture_async(cancellable, image_ready)

    def paste_clipboard(view):
        if typing() or on_playback() or on_history() or on_playback_history():
            return
        if clipboard_has_image(view.get_clipboard()):
            view.stop_emission_by_name("paste-clipboard")
            paste_image()

    def show_history(_button):
        _populate_history(history_list)
        stack.set_visible_child_name("history")

    def show_compose(*_args):
        stack.set_visible_child_name("compose")
        window.set_focus(answer)

    def key_pressed(_controller, keyval, _keycode, state):
        if stack is not None and stack.get_visible_child_name() == "history":
            if keyval == Gdk.KEY_Escape:
                show_compose()
                return True
            if keyval in {Gdk.KEY_Return, Gdk.KEY_KP_Enter} and state & Gdk.ModifierType.CONTROL_MASK:
                return True
            return False
        mods = state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.ALT_MASK)
        if on_history() or on_playback_history():
            if keyval == Gdk.KEY_Escape:
                window.close()
                return True
            if keyval in {Gdk.KEY_Return, Gdk.KEY_KP_Enter} and state & Gdk.ModifierType.CONTROL_MASK:
                return True
            return False
        focus = window.get_focus()
        if (project is not None and not typing() and not on_playback() and not mods and focus is not None
                and (focus == project or focus.is_ancestor(project))
                and keyval in {Gdk.KEY_Tab, Gdk.KEY_Return, Gdk.KEY_KP_Enter}):
            project.set_text(best_project(project_icons, project.get_text()) or "")
            window.set_focus(answer)
            return True
        if keyval in {Gdk.KEY_v, Gdk.KEY_V} and mods == (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK):
            if not typing() and not on_playback() and clipboard_has_image(answer.get_clipboard()):
                paste_image()
            else:
                answer.emit("paste-clipboard")
            return True
        if keyval in {Gdk.KEY_Return, Gdk.KEY_KP_Enter} and state & Gdk.ModifierType.CONTROL_MASK:
            submit(send)
            return True
        if keyval != Gdk.KEY_Escape:
            return False
        window.close()
        return True

    help_btn.connect("clicked", open_shortcuts)
    buffer.connect("changed", update_send)
    answer.connect("paste-clipboard", paste_clipboard)
    paste.connect("clicked", paste_image)
    if history_btn is not None:
        history_btn.connect("clicked", show_history)
        back_btn.connect("clicked", show_compose)
    send.connect("clicked", submit)
    cancel.connect("clicked", lambda _: window.close())
    keys = Gtk.EventControllerKey()
    keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    keys.connect("key-pressed", key_pressed)
    window.add_controller(keys)

    def close(_window):
        nonlocal window_closed, playback_timer
        window_closed = True
        if playback_timer is not None:
            GLib.source_remove(playback_timer)
            playback_timer = None
        if active_wav_player is not None:
            active_wav_player.stop()
        if active_playback_wav_player is not None:
            active_playback_wav_player.stop()
        if help_window is not None:
            help_window.close()
        cancellable.cancel()
        closed()
        return False

    window.connect("close-request", close)
    if tabs is not None:
        def tick_playback():
            if window_closed:
                return GLib.SOURCE_REMOVE
            if on_playback() and refresh_playback is not None:
                refresh_playback()
            if on_history() and refresh_wav_player is not None:
                refresh_wav_player()
            if on_playback_history() and refresh_playback_history_player is not None:
                refresh_playback_history_player()
            return GLib.SOURCE_CONTINUE

        playback_timer = GLib.timeout_add(150, tick_playback)
        tabs.connect_after("switch-page", tab_changed)
        tab_changed()
    return present


def typing_options(window, typing_error):
    pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=10)
    row = Gtk.Box(spacing=8)
    pane.append(row)
    toggle = Gtk.Box(valign=Gtk.Align.CENTER)
    toggle.add_css_class("linked")
    thinking = Gtk.ToggleButton(label=PROFILES["thoughts"])
    copying = Gtk.ToggleButton(label=PROFILES["copy"], group=thinking)
    toggle.append(thinking)
    toggle.append(copying)
    choices = {"thoughts": thinking, "copy": copying}
    train = Gtk.Button(label="Train BioCadence", valign=Gtk.Align.CENTER, halign=Gtk.Align.END, hexpand=True)
    row.append(toggle)
    row.append(train)
    warning = Gtk.Label(xalign=0, wrap=True)
    warning.add_css_class("warning")
    pane.append(warning)
    if typing_error:
        notice = Gtk.Label(label=typing_error, xalign=0, wrap=True, max_width_chars=48)
        notice.add_css_class("warning")
        pane.append(notice)

    try:
        state = load_profiles()
    except (OSError, KeyError, TypeError, ValueError):
        toggle.set_sensitive(False)
        train.set_sensitive(False)
        warning.set_label("Hex could not read the saved profiles.")
        return pane

    def update_warning():
        selected = state["selected"]
        trained = selected in state["profiles"]
        warning.set_label(f"{PROFILES[selected]} is untrained. Using default timing.")
        warning.set_visible(not trained)

    def select(button, selected):
        if not button.get_active() or selected == state["selected"]:
            return
        try:
            latest = load_profiles()
            save_profiles({**latest, "selected": selected})
        except (OSError, KeyError, TypeError, ValueError):
            choices[state["selected"]].set_active(True)
            warning.set_label("Hex could not save the selected profile.")
            warning.set_visible(True)
            return
        state["selected"] = selected
        update_warning()

    def start_training(_button):
        selected = state["selected"]

        def save(model):
            latest = load_profiles()
            trained = {**latest["profiles"], selected: model}
            save_profiles({**latest, "profiles": trained})
            state["profiles"] = trained
            update_warning()

        open_training(window, selected, save)

    choices[state["selected"]].set_active(True)
    for profile, button in choices.items():
        button.connect("toggled", select, profile)
    train.connect("clicked", start_training)
    update_warning()
    return pane


def typing_placeholders():
    pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    options = Gtk.Box(spacing=12)
    estimate = Gtk.Button(label="AI-writing estimate", sensitive=False)
    estimate.add_css_class("flat")
    options.append(estimate)
    focus_breaks = Gtk.CheckButton(label="Periodic focus breaks")
    focus_breaks.set_name("hex-focus-breaks")
    syncing = False
    try:
        focus_breaks.set_active(bool(load_profiles().get("focus_breaks", False)))
    except (OSError, KeyError, TypeError, ValueError):
        focus_breaks.set_sensitive(False)

    def toggle_focus_breaks(button):
        nonlocal syncing
        if syncing:
            return
        active = bool(button.get_active())
        try:
            current = load_profiles()
            save_profiles({**current, "focus_breaks": active})
        except (OSError, KeyError, TypeError, ValueError):
            syncing = True
            try:
                button.set_active(not active)
            finally:
                syncing = False

    focus_breaks.connect("toggled", toggle_focus_breaks)
    options.append(focus_breaks)
    pane.append(options)
    speed_row = Gtk.Box(spacing=8, sensitive=False)
    speed_row.append(Gtk.Label(label="Speed"))
    speed = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -2, 2, 1)
    speed.set_hexpand(True)
    speed.set_value(0)
    speed_row.append(speed)
    speed_row.append(Gtk.Label(label="1×"))
    speed_row.append(Gtk.Label(label="Duration —"))
    pane.append(speed_row)
    return pane


def _format_clock(seconds):
    total = max(0, int(round(seconds)))
    return f"{total // 60}:{total % 60:02d}"


def playback_options(window, speech, show_error):
    pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10)

    top_row = Gtk.Box(spacing=8)
    top_row.append(Gtk.Label(label="Model", valign=Gtk.Align.CENTER))
    provider_keys = tuple(item[0] for item in PROVIDER_OPTIONS)
    provider_labels = [item[1] for item in PROVIDER_OPTIONS]
    provider_dropdown = Gtk.DropDown.new_from_strings(provider_labels)
    provider_dropdown.set_name("hex-playback-provider")
    initial_status = speech.status()
    initial_provider = initial_status.get("provider") if initial_status.get("provider") in provider_keys else "gemini"
    provider_dropdown.set_selected(provider_keys.index(initial_provider))
    top_row.append(provider_dropdown)

    top_row.append(Gtk.Label(label="Voice", valign=Gtk.Align.CENTER))
    voice_state = {"voices": list(PROVIDER_VOICES.get(initial_provider, VOICES)), "syncing": False}

    def voice_items_for(voices):
        return [f"Random ({len(voices)})", *voices]

    voice_dropdown = Gtk.DropDown.new_from_strings(voice_items_for(voice_state["voices"]))
    voice_dropdown.set_name("hex-playback-voice")
    current_choice = initial_status.get("voice_choice")
    voice_dropdown.set_selected(
        voice_state["voices"].index(current_choice) + 1 if current_choice in voice_state["voices"] else 0
    )

    def on_voice_changed(dropdown, _param):
        if voice_state["syncing"]:
            return
        idx = dropdown.get_selected()
        voices = voice_state["voices"]
        speech.set_voice(voices[idx - 1] if 1 <= idx <= len(voices) else None)

    def on_provider_changed(dropdown, _param):
        idx = dropdown.get_selected()
        selected_provider = provider_keys[idx] if 0 <= idx < len(provider_keys) else "gemini"
        speech.set_provider(selected_provider)
        voices = list(PROVIDER_VOICES.get(selected_provider, VOICES))
        keep_choice = speech.status().get("voice_choice")
        voice_state["voices"] = voices
        voice_state["syncing"] = True
        try:
            voice_dropdown.set_model(Gtk.StringList.new(voice_items_for(voices)))
            voice_dropdown.set_selected(voices.index(keep_choice) + 1 if keep_choice in voices else 0)
        finally:
            voice_state["syncing"] = False

    provider_dropdown.connect("notify::selected", on_provider_changed)
    voice_dropdown.connect("notify::selected", on_voice_changed)
    top_row.append(voice_dropdown)

    active_voice = Gtk.Label(xalign=0, valign=Gtk.Align.CENTER, hexpand=True)
    active_voice.add_css_class("dim-label")
    top_row.append(active_voice)

    export_btn = Gtk.Button(label="Export WAV", valign=Gtk.Align.CENTER, sensitive=False)
    export_btn.set_name("hex-playback-export")

    def on_export_done(dialog, result):
        try:
            target = dialog.save_finish(result)
        except GLib.Error:
            return
        if target is None or not target.get_path():
            return
        try:
            speech.export_wav(target.get_path())
        except (OSError, ValueError) as failure:
            show_error(f"Could not export audio: {failure}")

    def on_export(_button):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dialog = Gtk.FileDialog(title="Export audio", initial_name=f"hex-speech-{stamp}.wav")
        dialog.save(window, None, on_export_done)

    export_btn.connect("clicked", on_export)
    top_row.append(export_btn)
    pane.append(top_row)

    controls = Gtk.Box(spacing=6)
    back_btn = Gtk.Button(label="-5s", sensitive=False, tooltip_text="Skip back 5 seconds")
    play_pause_btn = Gtk.Button(label="Play", sensitive=False)
    fwd_btn = Gtk.Button(label="+5s", sensitive=False, tooltip_text="Skip forward 5 seconds")
    back_btn.connect("clicked", lambda _: (speech.skip(-5), refresh()))
    play_pause_btn.connect("clicked", lambda _: (speech.toggle_play_pause(), refresh()))
    fwd_btn.connect("clicked", lambda _: (speech.skip(5), refresh()))
    controls.append(back_btn)
    controls.append(play_pause_btn)
    controls.append(fwd_btn)

    scrubber = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.0, 0.1)
    scrubber.set_hexpand(True)
    scrubber.set_draw_value(False)
    scrubber.set_sensitive(False)

    def on_seek(_scale, _scroll, value):
        speech.seek(value)
        refresh()
        return False

    scrubber.connect("change-value", on_seek)
    controls.append(scrubber)

    time_label = Gtk.Label(label="0:00 / 0:00", valign=Gtk.Align.CENTER)
    time_label.add_css_class("dim-label")
    controls.append(time_label)
    pane.append(controls)

    def refresh():
        st = speech.status()
        has_audio = st["has_audio"]
        duration = st["duration"]
        pos = st["position"]
        scrubber.set_range(0.0, max(duration, 0.1))
        scrubber.set_value(pos)
        scrubber.set_sensitive(has_audio)
        back_btn.set_sensitive(has_audio)
        fwd_btn.set_sensitive(has_audio)
        play_pause_btn.set_sensitive(has_audio or st["streaming"])
        play_pause_btn.set_label("Pause" if st["playing"] else "Play")
        export_btn.set_sensitive(has_audio and not st["streaming"])
        time_label.set_label(f"{_format_clock(pos)} / {_format_clock(duration)}")
        active_voice.set_label(f"Active: {st['active_voice']}" if st["active_voice"] else "")

    refresh()
    return pane, refresh


def _history_pill(text, css_class="", tooltip=""):
    label = Gtk.Label(label=text, tooltip_text=tooltip or text)
    label.add_css_class("hex-history-pill")
    if css_class:
        label.add_css_class(css_class)
    return label


def history_inspector_pane(player):
    """Build the History tab with Transcriptions (audio + raw/processed) and Vocabulary stats."""
    pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, margin_top=0, vexpand=True)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10, vexpand=True, visible=False)
    pane.append(body)
    state = {
        "entries": [],
        "history_summary": {},
        "models": [],
        "vocab": [],
        "vocab_summary": {},
        "visible_limit": 50,
        "syncing_models": False,
    }

    top_bar = Gtk.Box(spacing=8)
    toggle = Gtk.Box(valign=Gtk.Align.CENTER)
    toggle.add_css_class("linked")
    trans_btn = Gtk.ToggleButton(label="Transcriptions", active=True)
    trans_btn.set_name("hex-inspector-transcriptions-btn")
    vocab_btn = Gtk.ToggleButton(label="Vocabulary", group=trans_btn)
    vocab_btn.set_name("hex-inspector-vocab-btn")
    toggle.append(trans_btn)
    toggle.append(vocab_btn)
    top_bar.append(toggle)
    top_spacer = Gtk.Box(hexpand=True)
    top_bar.append(top_spacer)
    refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh history and vocabulary")
    refresh_btn.set_name("hex-inspector-refresh-btn")
    top_bar.append(refresh_btn)
    body.append(top_bar)

    sub_stack = Gtk.Stack(vexpand=True)
    body.append(sub_stack)

    # --- Transcriptions sub-view ---
    trans_view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
    trans_filters = Gtk.Box(spacing=6)
    trans_search = Gtk.SearchEntry(placeholder_text="Search text, model, or #id…", hexpand=True)
    trans_search.set_name("hex-inspector-search")
    model_dropdown = Gtk.DropDown.new_from_strings(["All models"])
    model_dropdown.set_name("hex-inspector-model-filter")
    modified_btn = Gtk.ToggleButton(label="Modified", tooltip_text="Show only entries changed by post-processing")
    modified_btn.set_name("hex-inspector-modified-only")
    trans_filters.append(trans_search)
    trans_filters.append(model_dropdown)
    trans_filters.append(modified_btn)
    trans_view.append(trans_filters)

    trans_summary = Gtk.Label(xalign=0, wrap=True)
    trans_summary.set_name("hex-inspector-summary")
    trans_summary.add_css_class("dim-label")
    trans_view.append(trans_summary)

    trans_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    trans_scroll = Gtk.ScrolledWindow(
        vexpand=True, min_content_height=220, propagate_natural_height=False,
        hscrollbar_policy=Gtk.PolicyType.NEVER,
    )
    trans_scroll.set_child(trans_list)
    trans_view.append(trans_scroll)

    player_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    player_bar.add_css_class("hex-inspector-player")
    player_label = Gtk.Label(label="No clip selected", xalign=0, ellipsize=Pango.EllipsizeMode.END)
    player_label.set_name("hex-inspector-player-label")
    player_label.add_css_class("dim-label")
    player_bar.append(player_label)
    player_controls = Gtk.Box(spacing=6)
    back_btn = Gtk.Button(label="-5s", sensitive=False, tooltip_text="Skip back 5 seconds")
    play_pause_btn = Gtk.Button(label="Play", sensitive=False)
    play_pause_btn.set_name("hex-inspector-play-pause")
    fwd_btn = Gtk.Button(label="+5s", sensitive=False, tooltip_text="Skip forward 5 seconds")
    stop_btn = Gtk.Button(label="Stop", sensitive=False)
    scrubber = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.0, 0.1)
    scrubber.set_hexpand(True)
    scrubber.set_draw_value(False)
    scrubber.set_sensitive(False)
    time_label = Gtk.Label(label="0:00 / 0:00", valign=Gtk.Align.CENTER)
    time_label.add_css_class("dim-label")
    player_controls.append(back_btn)
    player_controls.append(play_pause_btn)
    player_controls.append(fwd_btn)
    player_controls.append(stop_btn)
    player_controls.append(scrubber)
    player_controls.append(time_label)
    player_bar.append(player_controls)
    player_error = Gtk.Label(xalign=0, wrap=True, visible=False)
    player_error.add_css_class("error")
    player_bar.append(player_error)
    trans_view.append(player_bar)
    sub_stack.add_named(trans_view, "transcriptions")

    # --- Vocabulary sub-view ---
    vocab_view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
    vocab_filters = Gtk.Box(spacing=6)
    vocab_search = Gtk.SearchEntry(placeholder_text="Search term or alias…", hexpand=True)
    vocab_search.set_name("hex-vocab-search")
    status_items = ("All statuses", "Active", "Pruned", "Removed")
    status_values = ("", "active", "pruned", "user_removed")
    status_dropdown = Gtk.DropDown.new_from_strings(list(status_items))
    status_dropdown.set_name("hex-vocab-status-filter")
    sort_items = ("Recent hits", "Total hits", "Last seen", "Name")
    sort_values = ("recent", "total", "last_seen", "name")
    sort_dropdown = Gtk.DropDown.new_from_strings(list(sort_items))
    sort_dropdown.set_name("hex-vocab-sort")
    vocab_filters.append(vocab_search)
    vocab_filters.append(status_dropdown)
    vocab_filters.append(sort_dropdown)
    vocab_view.append(vocab_filters)

    add_row = Gtk.Box(spacing=6)
    add_term_entry = Gtk.Entry(placeholder_text="New term…", width_chars=16)
    add_term_entry.set_name("hex-vocab-add-term")
    add_aliases_entry = Gtk.Entry(placeholder_text="Aliases (comma-separated)…", hexpand=True)
    add_aliases_entry.set_name("hex-vocab-add-aliases")
    add_btn = Gtk.Button(label="Add", sensitive=False)
    add_btn.set_name("hex-vocab-add-btn")
    add_btn.add_css_class("suggested-action")
    add_row.append(add_term_entry)
    add_row.append(add_aliases_entry)
    add_row.append(add_btn)
    vocab_view.append(add_row)

    vocab_error = Gtk.Label(xalign=0, wrap=True, visible=False)
    vocab_error.set_name("hex-vocab-error")
    vocab_error.add_css_class("error")
    vocab_view.append(vocab_error)

    vocab_summary = Gtk.Label(xalign=0, wrap=True)
    vocab_summary.set_name("hex-vocab-summary")
    vocab_summary.add_css_class("dim-label")
    vocab_view.append(vocab_summary)

    vocab_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    vocab_scroll = Gtk.ScrolledWindow(
        vexpand=True, min_content_height=240, propagate_natural_height=False,
        hscrollbar_policy=Gtk.PolicyType.NEVER,
    )
    vocab_scroll.set_child(vocab_list)
    vocab_view.append(vocab_scroll)
    sub_stack.add_named(vocab_view, "vocabulary")

    def refresh_player():
        st = player.status()
        has_audio = st["has_audio"]
        duration = st["duration"]
        pos = st["position"]
        scrubber.set_range(0.0, max(duration, 0.1))
        scrubber.set_value(pos)
        scrubber.set_sensitive(has_audio)
        back_btn.set_sensitive(has_audio)
        fwd_btn.set_sensitive(has_audio)
        play_pause_btn.set_sensitive(has_audio)
        stop_btn.set_sensitive(has_audio)
        play_pause_btn.set_label("Pause" if st["playing"] else "Play")
        time_label.set_label(f"{_format_clock(pos)} / {_format_clock(duration)}")
        player_label.set_label(st["label"] if has_audio else "No clip selected")

    def play_entry(entry):
        player_error.set_visible(False)
        path = entry.get("audio_path") or ""
        if not path:
            player_error.set_label("Audio file is not available for this entry.")
            player_error.set_visible(True)
            return
        label = f"#{entry.get('id')} · {format_duration_ms(entry.get('audio_ms'))} · {entry.get('model')}"
        try:
            player.load_and_play(path, label=label, entry_id=entry.get("id"))
        except (OSError, ValueError) as failure:
            player_error.set_label(f"Could not play audio: {failure}")
            player_error.set_visible(True)
        refresh_player()

    def render_transcriptions():
        _clear_children(trans_list)
        selected_idx = model_dropdown.get_selected()
        selected_model = state["models"][selected_idx - 1] if 1 <= selected_idx <= len(state["models"]) else ""
        filtered = filter_dictation_history(
            state["entries"],
            query=trans_search.get_text(),
            model=selected_model,
            modified_only=modified_btn.get_active(),
        )
        summary = state["history_summary"]
        total_audio = format_duration_ms(summary.get("total_audio_ms", 0))
        disk_text = format_bytes(summary.get("total_disk_bytes", 0))
        if len(filtered) != summary.get("total", 0):
            trans_summary.set_label(
                f"Showing {len(filtered)} of {summary.get('total', 0)} dictations · "
                f"{summary.get('modified', 0)} modified · {total_audio} audio · {disk_text} on disk"
            )
        else:
            trans_summary.set_label(
                f"{summary.get('total', 0)} dictations · {summary.get('modified', 0)} modified · "
                f"{summary.get('with_audio', 0)} with audio · {total_audio} total · {disk_text} on disk"
            )
        if not filtered:
            empty = Gtk.Label(label="No matching transcriptions.", xalign=0)
            empty.add_css_class("dim-label")
            trans_list.append(empty)
            return

        shown = filtered[:state["visible_limit"]]
        for entry in shown:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            card.add_css_class("hex-inspector-card")

            header = Gtk.Box(spacing=6)
            entry_id_label = Gtk.Label(label=f"#{entry['id']}", xalign=0)
            entry_id_label.add_css_class("hex-history-id")
            entry_id_label.add_css_class("dim-label")
            header.append(entry_id_label)
            stamp = format_timestamp_ms(entry.get("timestamp_ms"))
            if stamp:
                stamp_label = Gtk.Label(label=stamp, xalign=0, hexpand=True)
                stamp_label.add_css_class("dim-label")
                header.append(stamp_label)
            else:
                header.append(Gtk.Box(hexpand=True))
            has_audio = bool(entry.get("audio_path"))
            play_btn = Gtk.Button(
                label="Play" if has_audio else "No audio",
                sensitive=has_audio,
                tooltip_text="Play recorded audio" if has_audio else "No WAV file retained",
            )
            play_btn.add_css_class("hex-project-chip")
            if has_audio:
                play_btn.connect("clicked", lambda _btn, e=entry: play_entry(e))
            header.append(play_btn)
            card.append(header)

            meta = Adw.WrapBox(child_spacing=5, line_spacing=4)
            meta.append(_history_pill(entry["model"]))
            size_tip = format_bytes(entry.get("recording_bytes"))
            meta.append(_history_pill(format_duration_ms(entry.get("audio_ms")), tooltip=f"Audio length ({size_tip})"))
            if entry["changed"]:
                words_text = f"{entry['raw_words']}→{entry['final_words']}w"
            else:
                words_text = f"{entry['final_words']}w"
            meta.append(_history_pill(words_text, tooltip="Word count"))
            inf_ms = entry.get("inference_ms")
            tot_ms = entry.get("total_ms")
            if inf_ms is not None or tot_ms is not None:
                meta.append(_history_pill(
                    f"{format_latency_ms(inf_ms)} / {format_latency_ms(tot_ms)}",
                    tooltip="ASR inference / total latency",
                ))
            if entry["changed"]:
                meta.append(_history_pill("Modified", "hex-inspector-modified", tooltip="Processed text differs from raw"))
            card.append(meta)

            if entry["changed"]:
                proc_parts = ["Processed"]
                rewrite_model = entry.get("rewrite_model") or ""
                if rewrite_model:
                    variant = entry.get("rewrite_variant") or ""
                    label = f"{rewrite_model} ({variant})" if variant else rewrite_model
                    if entry.get("rewrite_fallback"):
                        label += " · fallback"
                    proc_parts.append(label)
                elif entry.get("processing_profile"):
                    proc_parts.append(entry["processing_profile"])
                if entry.get("processing_latency_ms") is not None and entry["processing_latency_ms"] > 0:
                    proc_parts.append(format_latency_ms(entry["processing_latency_ms"]))
                proc_head = Gtk.Label(xalign=0)
                proc_head.set_markup(f"<b>{GLib.markup_escape_text(' · '.join(proc_parts))}</b>")
                card.append(proc_head)
                card.append(Gtk.Label(
                    label=entry["final_text"], selectable=True, xalign=0, wrap=True,
                    wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=60,
                ))
                raw_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                raw_box.add_css_class("hex-inspector-raw")
                raw_head = Gtk.Label(label="Raw", xalign=0)
                raw_head.add_css_class("dim-label")
                raw_box.append(raw_head)
                raw_label = Gtk.Label(
                    label=entry["raw_text"], selectable=True, xalign=0, wrap=True,
                    wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=60,
                )
                raw_label.add_css_class("dim-label")
                raw_box.append(raw_label)
                card.append(raw_box)
            else:
                card.append(Gtk.Label(
                    label=entry["final_text"] or "(empty)", selectable=True, xalign=0, wrap=True,
                    wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=60,
                ))
            trans_list.append(card)

        if len(filtered) > len(shown):
            more_btn = Gtk.Button(label=f"Show more ({len(shown)} / {len(filtered)})")
            def load_more(_btn):
                state["visible_limit"] += 50
                render_transcriptions()
            more_btn.connect("clicked", load_more)
            trans_list.append(more_btn)

    def render_vocabulary():
        _clear_children(vocab_list)
        status_idx = status_dropdown.get_selected()
        selected_status = status_values[status_idx] if 0 <= status_idx < len(status_values) else ""
        sort_idx = sort_dropdown.get_selected()
        sort_by = sort_values[sort_idx] if 0 <= sort_idx < len(sort_values) else "recent"
        filtered = sort_vocabulary_rows(
            filter_vocabulary_rows(state["vocab"], query=vocab_search.get_text(), status=selected_status),
            sort_by=sort_by,
        )
        summary = state["vocab_summary"]
        parts = [
            f"{summary.get('active', 0)} active / {summary.get('cap', 50)} cap",
            f"{summary.get('used', 0)} used",
            f"{summary.get('pruned', 0)} pruned",
            f"{summary.get('removed', 0)} removed",
        ]
        if summary.get("last_prune_ms"):
            parts.append(f"last pruned {format_date_ms(summary['last_prune_ms'])}")
        vocab_summary.set_label(" · ".join(parts))

        if not filtered:
            empty = Gtk.Label(label="No matching vocabulary terms.", xalign=0)
            empty.add_css_class("dim-label")
            vocab_list.append(empty)
            return

        max_hits = max(1, summary.get("max_hits", 1))
        for row in filtered:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.add_css_class("hex-vocab-row")
            top = Gtk.Box(spacing=6)
            term_label = Gtk.Label(xalign=0, selectable=True)
            term_label.set_markup(f"<b>{GLib.markup_escape_text(row['term'])}</b>")
            top.append(term_label)
            status_text = "Grace" if row["in_grace"] else {
                "active": "Active",
                "pruned": "Pruned",
                "user_removed": "Removed",
            }.get(row["status"], row["status"].title())
            status_css = {
                "pruned": "hex-vocab-status-pruned",
                "user_removed": "hex-vocab-status-removed",
            }.get(row["status"], "")
            top.append(_history_pill(status_text, status_css))
            top.append(Gtk.Box(hexpand=True))
            counts = Gtk.Label(label=f"30d: {row['hits_30d']} · Total: {row['hits_total']}", xalign=1)
            counts.add_css_class("hex-history-id")
            top.append(counts)

            if row["live"]:
                edit_popover = Gtk.Popover()
                edit_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                                   margin_top=8, margin_bottom=8, margin_start=10, margin_end=10)
                edit_term = Gtk.Entry(text=row["term"], placeholder_text="Term", width_chars=22)
                edit_term.set_name("hex-vocab-edit-term")
                edit_aliases = Gtk.Entry(
                    text=", ".join(row["sounds_like"]),
                    placeholder_text="Aliases (comma-separated)",
                    width_chars=26,
                )
                edit_aliases.set_name("hex-vocab-edit-aliases")
                edit_actions = Gtk.Box(spacing=6, halign=Gtk.Align.END)
                edit_cancel = Gtk.Button(label="Cancel")
                edit_save = Gtk.Button(label="Save")
                edit_save.add_css_class("suggested-action")
                edit_save.set_name("hex-vocab-edit-save")
                edit_actions.append(edit_cancel)
                edit_actions.append(edit_save)
                edit_box.append(Gtk.Label(label="Term", xalign=0))
                edit_box.append(edit_term)
                edit_box.append(Gtk.Label(label="Aliases (comma-separated)", xalign=0))
                edit_box.append(edit_aliases)
                edit_box.append(edit_actions)
                edit_popover.set_child(edit_box)

                def save_edit(_btn, r=row, te=edit_term, ae=edit_aliases, pop=edit_popover):
                    vocab_error.set_visible(False)
                    try:
                        update_vocabulary_term(
                            r["term"], te.get_text(), parse_aliases(ae.get_text()),
                            old_sounds_like=r["sounds_like"],
                        )
                    except ValueError as failure:
                        vocab_error.set_label(str(failure))
                        vocab_error.set_visible(True)
                        return
                    pop.popdown()
                    refresh_all()

                edit_cancel.connect("clicked", lambda _btn, pop=edit_popover: pop.popdown())
                edit_save.connect("clicked", save_edit)
                edit_term.connect("activate", save_edit)
                edit_aliases.connect("activate", save_edit)

                edit_btn = Gtk.MenuButton(label="Edit", popover=edit_popover, tooltip_text="Edit term or aliases")
                edit_btn.add_css_class("hex-project-chip")
                top.append(edit_btn)

                remove_btn = Gtk.Button(
                    icon_name="edit-delete-symbolic",
                    tooltip_text="Remove term from Hex vocabulary",
                )
                remove_btn.add_css_class("hex-project-chip")
                remove_btn.connect("clicked", lambda _btn, r=row: on_remove_vocab(r))
                top.append(remove_btn)
            else:
                readd_btn = Gtk.Button(label="Re-add", tooltip_text="Add term back to Hex vocabulary")
                readd_btn.add_css_class("hex-project-chip")
                readd_btn.connect("clicked", lambda _btn, r=row: on_readd_vocab(r))
                top.append(readd_btn)

            card.append(top)

            bar = Gtk.LevelBar.new_for_interval(0.0, float(max_hits))
            bar.set_value(float(min(max_hits, max(row["hits_30d"], row["hits_total"]))))
            bar.add_css_class("hex-vocab-bar")
            card.append(bar)

            details = []
            if row["sounds_like"]:
                details.append(f"Aliases: {', '.join(row['sounds_like'])}")
            details.append(f"Last: {format_date_ms(row['last_seen_ms'])}")
            details.append(f"Added: {format_date_ms(row['added_at_ms'])}")
            if row["status"] == "pruned":
                details.append(f"Cooldown: {format_date_ms(row['cooldown_until_ms'])}")
                details.append(f"Re-add hits: {row['readd_min_hits']}")
            if row["prune_count"] > 0:
                details.append(f"Pruned ×{row['prune_count']}")
            detail_label = Gtk.Label(label=" · ".join(details), xalign=0, wrap=True,
                                     wrap_mode=Pango.WrapMode.WORD_CHAR)
            detail_label.add_css_class("dim-label")
            card.append(detail_label)
            vocab_list.append(card)

    def refresh_all(*_args):
        entries, hist_summary = load_dictation_history()
        vocab, vocab_sum = load_vocabulary_stats()
        state["entries"] = entries
        state["history_summary"] = hist_summary
        state["models"] = hist_summary.get("models", [])
        state["vocab"] = vocab
        state["vocab_summary"] = vocab_sum
        state["visible_limit"] = 50
        state["syncing_models"] = True
        try:
            prev_idx = model_dropdown.get_selected()
            prev_model = ""
            existing_model = model_dropdown.get_model()
            if prev_idx > 0 and existing_model is not None and prev_idx < existing_model.get_n_items():
                prev_model = existing_model.get_string(prev_idx)
            items = ["All models", *state["models"]]
            model_dropdown.set_model(Gtk.StringList.new(items))
            model_dropdown.set_selected(items.index(prev_model) if prev_model in items else 0)
        finally:
            state["syncing_models"] = False
        render_transcriptions()
        render_vocabulary()
        refresh_player()

    def on_subview_toggled(_button):
        sub_stack.set_visible_child_name("transcriptions" if trans_btn.get_active() else "vocabulary")

    def on_filter_changed(*_args):
        if state["syncing_models"]:
            return
        state["visible_limit"] = 50
        render_transcriptions()

    def on_vocab_filter_changed(*_args):
        render_vocabulary()

    def on_add_term_changed(*_args):
        add_btn.set_sensitive(bool(add_term_entry.get_text().strip()))

    def on_add_vocab(*_args):
        term = add_term_entry.get_text().strip()
        if not term:
            return
        vocab_error.set_visible(False)
        try:
            add_vocabulary_term(term, parse_aliases(add_aliases_entry.get_text()))
        except ValueError as failure:
            vocab_error.set_label(str(failure))
            vocab_error.set_visible(True)
            return
        add_term_entry.set_text("")
        add_aliases_entry.set_text("")
        refresh_all()

    def on_remove_vocab(row):
        vocab_error.set_visible(False)
        try:
            remove_vocabulary_term(row["term"])
        except ValueError as failure:
            vocab_error.set_label(str(failure))
            vocab_error.set_visible(True)
            return
        refresh_all()

    def on_readd_vocab(row):
        vocab_error.set_visible(False)
        try:
            add_vocabulary_term(row["term"], row["sounds_like"])
        except ValueError as failure:
            vocab_error.set_label(str(failure))
            vocab_error.set_visible(True)
            return
        refresh_all()

    def on_seek(_scale, _scroll, value):
        player.seek(value)
        refresh_player()
        return False

    trans_btn.connect("toggled", on_subview_toggled)
    refresh_btn.connect("clicked", refresh_all)
    trans_search.connect("search-changed", on_filter_changed)
    model_dropdown.connect("notify::selected", on_filter_changed)
    modified_btn.connect("toggled", on_filter_changed)
    vocab_search.connect("search-changed", on_vocab_filter_changed)
    status_dropdown.connect("notify::selected", on_vocab_filter_changed)
    sort_dropdown.connect("notify::selected", on_vocab_filter_changed)
    add_term_entry.connect("changed", on_add_term_changed)
    add_term_entry.connect("activate", on_add_vocab)
    add_aliases_entry.connect("activate", on_add_vocab)
    add_btn.connect("clicked", on_add_vocab)
    back_btn.connect("clicked", lambda _: (player.skip(-5), refresh_player()))
    play_pause_btn.connect("clicked", lambda _: (player.toggle_play_pause(), refresh_player()))
    fwd_btn.connect("clicked", lambda _: (player.skip(5), refresh_player()))
    stop_btn.connect("clicked", lambda _: (player.stop(), refresh_player()))
    scrubber.connect("change-value", on_seek)

    refresh_player()
    return pane, refresh_all, refresh_player, body.set_visible


def playback_history_pane(player):
    """Build the Playback History tab for browsing and replaying saved TTS runs."""
    pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, margin_top=0, vexpand=True)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10, vexpand=True, visible=False)
    pane.append(body)
    state = {"entries": [], "summary": {}}

    filters = Gtk.Box(spacing=6)
    search_entry = Gtk.SearchEntry(placeholder_text="Search text, voice, model, or #id…", hexpand=True)
    search_entry.set_name("hex-pb-history-search")
    provider_items = ("All providers", "Gemini", "OpenAI")
    provider_values = ("", "gemini", "openai")
    provider_dropdown = Gtk.DropDown.new_from_strings(list(provider_items))
    provider_dropdown.set_name("hex-pb-history-provider-filter")
    refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh playback history")
    refresh_btn.set_name("hex-pb-history-refresh-btn")
    filters.append(search_entry)
    filters.append(provider_dropdown)
    filters.append(refresh_btn)
    body.append(filters)

    summary_label = Gtk.Label(xalign=0, wrap=True)
    summary_label.set_name("hex-pb-history-summary")
    summary_label.add_css_class("dim-label")
    body.append(summary_label)

    entries_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    entries_scroll = Gtk.ScrolledWindow(
        vexpand=True, min_content_height=220, propagate_natural_height=False,
        hscrollbar_policy=Gtk.PolicyType.NEVER,
    )
    entries_scroll.set_child(entries_list)
    body.append(entries_scroll)

    player_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    player_bar.add_css_class("hex-inspector-player")
    player_label = Gtk.Label(label="No clip selected", xalign=0, ellipsize=Pango.EllipsizeMode.END)
    player_label.set_name("hex-pb-history-player-label")
    player_label.add_css_class("dim-label")
    player_bar.append(player_label)
    player_controls = Gtk.Box(spacing=6)
    back_btn = Gtk.Button(label="-5s", sensitive=False, tooltip_text="Skip back 5 seconds")
    play_pause_btn = Gtk.Button(label="Play", sensitive=False)
    play_pause_btn.set_name("hex-pb-history-play-pause")
    fwd_btn = Gtk.Button(label="+5s", sensitive=False, tooltip_text="Skip forward 5 seconds")
    stop_btn = Gtk.Button(label="Stop", sensitive=False)
    scrubber = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.0, 0.1)
    scrubber.set_hexpand(True)
    scrubber.set_draw_value(False)
    scrubber.set_sensitive(False)
    time_label = Gtk.Label(label="0:00 / 0:00", valign=Gtk.Align.CENTER)
    time_label.add_css_class("dim-label")
    player_controls.append(back_btn)
    player_controls.append(play_pause_btn)
    player_controls.append(fwd_btn)
    player_controls.append(stop_btn)
    player_controls.append(scrubber)
    player_controls.append(time_label)
    player_bar.append(player_controls)
    player_error = Gtk.Label(xalign=0, wrap=True, visible=False)
    player_error.add_css_class("error")
    player_bar.append(player_error)
    body.append(player_bar)

    def refresh_player():
        st = player.status()
        has_audio = st["has_audio"]
        duration = st["duration"]
        pos = st["position"]
        scrubber.set_range(0.0, max(duration, 0.1))
        scrubber.set_value(pos)
        scrubber.set_sensitive(has_audio)
        back_btn.set_sensitive(has_audio)
        fwd_btn.set_sensitive(has_audio)
        play_pause_btn.set_sensitive(has_audio)
        stop_btn.set_sensitive(has_audio)
        play_pause_btn.set_label("Pause" if st["playing"] else "Play")
        time_label.set_label(f"{_format_clock(pos)} / {_format_clock(duration)}")
        player_label.set_label(st["label"] if has_audio else "No clip selected")

    def play_entry(entry):
        player_error.set_visible(False)
        path = entry.get("audio_path") or ""
        if not path:
            player_error.set_label("Audio file is not available for this entry.")
            player_error.set_visible(True)
            return
        label = f"#{entry.get('id')} · {entry.get('provider', '').title()} / {entry.get('voice')} · {format_duration_ms(entry.get('audio_ms'))}"
        try:
            player.load_and_play(path, label=label, entry_id=entry.get("id"))
        except (OSError, ValueError) as failure:
            player_error.set_label(f"Could not play audio: {failure}")
            player_error.set_visible(True)
        refresh_player()

    def render_entries():
        _clear_children(entries_list)
        pidx = provider_dropdown.get_selected()
        selected_provider = provider_values[pidx] if 0 <= pidx < len(provider_values) else ""
        filtered = filter_playback_history(
            state["entries"],
            query=search_entry.get_text(),
            provider=selected_provider,
        )
        summary = state["summary"]
        total_audio = format_duration_ms(summary.get("total_audio_ms", 0))
        disk_text = format_bytes(summary.get("total_disk_bytes", 0))
        cost_text = format_cost_usd(summary.get("total_cost_usd", 0.0))
        if len(filtered) != summary.get("total", 0):
            summary_label.set_label(
                f"Showing {len(filtered)} of {summary.get('total', 0)} clips · {total_audio} audio · {disk_text} on disk · {cost_text} credits"
            )
        else:
            summary_label.set_label(
                f"{summary.get('total', 0)} clips · {summary.get('with_audio', 0)} with audio · {total_audio} total · {disk_text} on disk · {cost_text} credits"
            )
        if not filtered:
            empty = Gtk.Label(label="No saved playback history yet.", xalign=0)
            empty.add_css_class("dim-label")
            entries_list.append(empty)
            return

        for entry in filtered:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            card.add_css_class("hex-inspector-card")
            header = Gtk.Box(spacing=6)
            id_lbl = Gtk.Label(label=f"#{entry['id']}", xalign=0)
            id_lbl.add_css_class("hex-history-id")
            id_lbl.add_css_class("dim-label")
            header.append(id_lbl)
            stamp = format_timestamp_ms(entry.get("timestamp_ms"))
            if stamp:
                stamp_lbl = Gtk.Label(label=stamp, xalign=0, hexpand=True)
                stamp_lbl.add_css_class("dim-label")
                header.append(stamp_lbl)
            else:
                header.append(Gtk.Box(hexpand=True))
            has_audio = bool(entry.get("audio_path"))
            play_btn = Gtk.Button(
                label="Play" if has_audio else "No audio",
                sensitive=has_audio,
                tooltip_text="Play saved TTS audio" if has_audio else "Audio file not available",
            )
            play_btn.add_css_class("hex-project-chip")
            if has_audio:
                play_btn.connect("clicked", lambda _btn, e=entry: play_entry(e))
            header.append(play_btn)
            card.append(header)

            meta = Adw.WrapBox(child_spacing=5, line_spacing=4)
            meta.append(_history_pill(entry["provider"].title()))
            if entry.get("voice"):
                meta.append(_history_pill(entry["voice"], tooltip="Voice"))
            if entry.get("model"):
                meta.append(_history_pill(entry["model"], tooltip="TTS model"))
            meta.append(_history_pill(format_duration_ms(entry.get("audio_ms")), tooltip="Audio length"))
            meta.append(_history_pill(f"{entry['chars']} chars", tooltip="Character count"))
            cost_tip = "Exact API credit cost (USD)" if entry.get("cost_exact") else "Estimated credit cost (USD)"
            meta.append(_history_pill(format_cost_usd(entry.get("cost_usd")), tooltip=cost_tip))
            if entry.get("ttfa_ms") is not None:
                meta.append(_history_pill(f"TTFA {format_latency_ms(entry['ttfa_ms'])}", tooltip="Time to first audio"))
            card.append(meta)

            card.append(Gtk.Label(
                label=entry["text"] or "(empty)", selectable=True, xalign=0, wrap=True,
                wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=60,
            ))
            entries_list.append(card)

    def refresh_all(*_args):
        entries, summary = load_playback_history()
        state["entries"] = entries
        state["summary"] = summary
        render_entries()
        refresh_player()

    def on_seek(_scale, _scroll, value):
        player.seek(value)
        refresh_player()
        return False

    refresh_btn.connect("clicked", refresh_all)
    search_entry.connect("search-changed", lambda *_: render_entries())
    provider_dropdown.connect("notify::selected", lambda *_: render_entries())
    back_btn.connect("clicked", lambda _: (player.skip(-5), refresh_player()))
    play_pause_btn.connect("clicked", lambda _: (player.toggle_play_pause(), refresh_player()))
    fwd_btn.connect("clicked", lambda _: (player.skip(5), refresh_player()))
    stop_btn.connect("clicked", lambda _: (player.stop(), refresh_player()))
    scrubber.connect("change-value", on_seek)

    refresh_player()
    return pane, refresh_all, refresh_player, body.set_visible


def open_request(tab, token, submit, closed, *, typing_error=None, speech=None, wav_player=None, playback_wav_player=None):
    Gtk.init()
    width, height = LINEAR_WINDOW_SIZE if tab == "linear" else ((760, 560) if tab in ("history", "dictation-history", "playback-history") else (520, -1))
    window = Gtk.Window(title="Hex Dictation", default_width=width, default_height=height)
    present = build_dialog(window, None, submit,
                           tab=tab, closed=closed, typing_error=typing_error,
                           speech=speech, wav_player=wav_player,
                           playback_wav_player=playback_wav_player)
    present(tab, token)
    return present


def activate(app, question):
    window = Gtk.ApplicationWindow(application=app, title="Reply to Linear dictation", default_width=328)

    def reply(_tab, text, images, _project=None):
        print(json.dumps({"text": text, "images": [
            {"mime_type": mime, "data": base64.b64encode(image).decode("ascii")} for mime, image in images
        ]}, ensure_ascii=False))

    build_dialog(window, question, reply)(None)

if __name__ == "__main__":
    app = Gtk.Application(flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", activate, sys.stdin.read())
    sys.exit(app.run([sys.argv[0]]))
