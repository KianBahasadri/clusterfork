import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const PATH = '/io/github/KianBahasadri/Clusterfork/HexFocus';
const WORKER_UNIT = '/org/freedesktop/systemd1/unit/hex_2dlinear_2dissue_2eservice';
const MAX_ID_LEN = 64;
const MAX_LABEL_LEN = 120;
const MAX_STEPS = 6;
const TOAST_WIDTH = 320;
const TOAST_MARGIN = 24;
const STALE_TTL_SECONDS = 1260;
const DEFAULT_STAGE_DURATION_MS = 4000;
const STAGE_DURATIONS_MS = {
    1: 4000,
    2: 3500,
    // Measured median stage-3 duration (~66s across recent Linear runs) + ~10% buffer.
    3: 72000,
};
const RESULT_TTL_SECONDS = 6;
const ERROR_TTL_SECONDS = 20;
const TOAST_TTL_SECONDS = {
    active: STALE_TTL_SECONDS,
    done: RESULT_TTL_SECONDS,
    error: ERROR_TTL_SECONDS,
};
const LINEAR_URL_PATTERN = /^https:\/\/linear\.app\/[^/\s]+\/(?:issue|project)\/[^\s]+$/;
const LINEAR_ISSUE_PATTERN = /\/issue\/([a-z][a-z0-9]*-\d+)(?=[/?#]|$)/i;
const INTERFACE = `<node>
  <interface name="io.github.KianBahasadri.Clusterfork.HexFocus">
    <method name="Get">
      <arg type="u" direction="out"/><arg type="u" direction="out"/>
      <arg type="i" direction="out"/><arg type="s" direction="out"/>
    </method>
    <method name="Activate"><arg type="u" direction="in"/><arg type="b" direction="out"/></method>
    <method name="Ready"><arg type="b" direction="out"/></method>
    <method name="Key">
      <arg type="u" direction="in"/><arg type="u" direction="in"/>
      <arg type="u" direction="in"/><arg type="b" direction="in"/><arg type="b" direction="out"/>
    </method>
    <method name="End"/>
    <method name="ProgressMonitors">
      <arg type="b" direction="in"/><arg type="as" direction="in"/>
    </method>
    <method name="Progress">
      <arg type="s" direction="in"/><arg type="u" direction="in"/>
      <arg type="u" direction="in"/><arg type="s" direction="in"/><arg type="s" direction="in"/>
      <arg type="a(sss)" direction="in"/>
    </method>
    <method name="ProgressTitle">
      <arg type="s" direction="in"/><arg type="s" direction="in"/>
    </method>
    <method name="ProgressClear"><arg type="s" direction="in"/></method>
  </interface>
</node>`;

function pillPath(cr, width, height) {
    const radius = Math.min(width, height) / 2;
    const center = height / 2;
    cr.newSubPath();
    cr.arc(radius, center, radius, Math.PI / 2, Math.PI * 1.5);
    cr.arc(width - radius, center, radius, -Math.PI / 2, Math.PI / 2);
    cr.closePath();
}

function readReply(connection, name, path, iface, method, parameters, replyType) {
    return new Promise((resolve, reject) => {
        connection.call(name, path, iface, method, parameters, new GLib.VariantType(replyType),
            Gio.DBusCallFlags.NO_AUTO_START, 200, null, (bus, result) => {
                try {
                    resolve(bus.call_finish(result).deepUnpack()[0]);
                } catch (error) {
                    reject(error);
                }
            });
    });
}

async function isHexWorker(connection, sender) {
    const [caller, worker] = await Promise.all([
        readReply(connection, 'org.freedesktop.DBus', '/org/freedesktop/DBus',
            'org.freedesktop.DBus', 'GetConnectionUnixProcessID', new GLib.Variant('(s)', [sender]), '(u)'),
        readReply(connection, 'org.freedesktop.systemd1', WORKER_UNIT,
            'org.freedesktop.DBus.Properties', 'Get',
            new GLib.Variant('(ss)', ['org.freedesktop.systemd1.Service', 'MainPID']), '(v)'),
    ]);
    return caller > 0 && caller === worker.deepUnpack();
}

export default class HexFocus extends Extension {
    enable() {
        this._revision = 0;
        this._seat = global.stage.context.get_backend().get_default_seat();
        this._keyboard = this._seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
        this._pressed = new Map();
        this._watch = 0;
        this._owner = null;
        this._toasts = new Map();
        this._toastMonitorsDefault = true;
        this._toastMonitors = [];
        this._toastPanels = new Map();
        this._toastWatch = 0;
        this._toastOwner = null;
        this._linkLaunches = new Map();
        this._focus = global.display.connect('notify::focus-window', () => {
            this._revision = (this._revision + 1) >>> 0;
            this._release();
        });
        this._sessionSignal = Main.sessionMode.connect('updated', () => this._syncToastVisibility());
        this._monitorsSignal = Main.layoutManager.connect('monitors-changed', () => this._syncToastPanels());
        this._workareasSignal = global.display.connect('workareas-changed', () => this._syncToastPanels());
        const info = Gio.DBusNodeInfo.new_for_xml(INTERFACE);
        this._registration = Gio.DBus.session.register_object(PATH, info.interfaces[0],
            (connection, sender, _path, _iface, method, parameters, invocation) => {
                void this._handleCall(connection, sender, method, parameters, invocation);
            }, null, null);
    }

    disable() {
        if (this._registration)
            Gio.DBus.session.unregister_object(this._registration);
        this._registration = 0;
        if (this._focus)
            global.display.disconnect(this._focus);
        if (this._sessionSignal)
            Main.sessionMode.disconnect(this._sessionSignal);
        if (this._monitorsSignal)
            Main.layoutManager.disconnect(this._monitorsSignal);
        if (this._workareasSignal)
            global.display.disconnect(this._workareasSignal);
        this._clearAllToasts(true);
        for (const [cancellable, timer] of this._linkLaunches) {
            GLib.Source.remove(timer);
            cancellable.cancel();
        }
        this._linkLaunches.clear();
        this._release();
        this._keyboard = this._seat = null;
        this._focus = this._sessionSignal = this._monitorsSignal = this._workareasSignal = 0;
    }

    async _handleCall(connection, sender, method, parameters, invocation) {
        const registration = this._registration;
        const allowed = await isHexWorker(connection, sender).catch(() => false);
        if (!allowed || !registration || registration !== this._registration) {
            invocation.return_dbus_error('org.freedesktop.DBus.Error.AccessDenied',
                'Hex Typing Focus is available to the Hex shortcut service.');
            return;
        }

        try {
            switch (method) {
            case 'Get':
                invocation.return_value(new GLib.Variant('(uuis)', this._windowInfo()));
                break;
            case 'Activate':
                invocation.return_value(new GLib.Variant('(b)', [this._activate(...parameters.deepUnpack())]));
                break;
            case 'Ready':
                invocation.return_value(new GLib.Variant('(b)', [this._ready()]));
                break;
            case 'Key':
                invocation.return_value(new GLib.Variant('(b)', [this._send(sender, ...parameters.deepUnpack())]));
                break;
            case 'End':
                if (this._owner === sender)
                    this._release();
                invocation.return_value(null);
                break;
            case 'ProgressMonitors':
                this._setProgressMonitors(...parameters.deepUnpack());
                invocation.return_value(null);
                break;
            case 'Progress':
                this._setProgress(sender, ...parameters.deepUnpack());
                invocation.return_value(null);
                break;
            case 'ProgressTitle':
                this._setProgressTitle(...parameters.deepUnpack());
                invocation.return_value(null);
                break;
            case 'ProgressClear':
                this._clearProgress(...parameters.deepUnpack());
                invocation.return_value(null);
                break;
            }
        } catch (error) {
            logError(error, 'Hex Typing Focus');
            invocation.return_dbus_error('org.freedesktop.DBus.Error.Failed', 'Hex Typing Focus could not handle the request.');
        }
    }

    _windowInfo() {
        const window = this._acceptsKeys() ? global.display.focus_window : null;
        return [window?.get_stable_sequence() ?? 0, this._revision,
            window?.get_pid() ?? 0, window?.get_title() ?? ''];
    }

    _activate(sequence) {
        const window = global.display.list_all_windows().find(item => item.get_stable_sequence() === sequence);
        if (!window || Main.sessionMode.isLocked)
            return false;
        if (window !== global.display.focus_window)
            Main.activateWindow(window);
        return true;
    }

    _ready() {
        const modifiers = Clutter.ModifierType;
        let blocked = modifiers.SHIFT_MASK | modifiers.CONTROL_MASK | modifiers.MOD1_MASK |
            modifiers.MOD3_MASK | modifiers.MOD4_MASK | modifiers.MOD5_MASK |
            modifiers.SUPER_MASK | modifiers.HYPER_MASK | modifiers.META_MASK;
        if (this._pressed.has(Clutter.KEY_Shift_L))
            blocked &= ~modifiers.SHIFT_MASK;
        if (this._pressed.has(Clutter.KEY_Control_L))
            blocked &= ~modifiers.CONTROL_MASK;
        return !(global.get_pointer()[2] & blocked);
    }

    _acceptsKeys() {
        return !Main.sessionMode.isLocked && !global.stage.get_grab_actor() &&
            !global.stage.get_key_focus() && !Main.overview.visible;
    }

    _key(sym, down) {
        this._keyboard.notify_keyval(Clutter.CURRENT_TIME, sym,
            down ? Clutter.KeyState.PRESSED : Clutter.KeyState.RELEASED);
    }

    _send(sender, sequence, revision, sym, down) {
        if (!this._acceptsKeys() || revision !== this._revision ||
            global.display.focus_window?.get_stable_sequence() !== sequence)
            return false;
        if (this._owner !== sender) {
            this._release();
            this._owner = sender;
            this._watch = Gio.bus_watch_name_on_connection(Gio.DBus.session, sender,
                Gio.BusNameWatcherFlags.NONE, null, () => this._release());
        }
        if (down) {
            if (!this._ready()) {
                this._release();
                return false;
            }
            let actual = sym;
            const letter = (sym >= Clutter.KEY_a && sym <= Clutter.KEY_z) ||
                (sym >= Clutter.KEY_A && sym <= Clutter.KEY_Z);
            if (letter && this._seat.get_keymap().get_caps_lock_state())
                actual = sym ^ 32;
            this._pressed.set(sym, actual);
            this._key(actual, true);
        } else if (this._pressed.has(sym)) {
            this._key(this._pressed.get(sym), false);
            this._pressed.delete(sym);
        }
        return true;
    }

    _release() {
        for (const sym of this._pressed?.values() ?? [])
            this._key(sym, false);
        this._pressed?.clear();
        if (this._watch)
            Gio.bus_unwatch_name(this._watch);
        this._watch = 0;
        this._owner = null;
    }

    _sanitizeText(value, limit) {
        return String(value ?? '').replace(/[\x00-\x1f\x7f]+/g, ' ').trim().slice(0, limit);
    }

    _targetMonitorIndices() {
        if (this._toastMonitorsDefault) {
            const primary = Main.layoutManager.primaryIndex;
            return Number.isInteger(primary) && primary >= 0 ? [primary] : [];
        }
        const manager = global.backend?.get_monitor_manager?.();
        if (!manager?.get_monitor_for_connector)
            return [];
        const indices = [];
        const seen = new Set();
        for (const connector of this._toastMonitors ?? []) {
            const index = manager.get_monitor_for_connector(connector);
            if (Number.isInteger(index) && index >= 0 && !seen.has(index)) {
                seen.add(index);
                indices.push(index);
            }
        }
        return indices;
    }

    _destroyToastPanel(monitorIndex) {
        const panel = this._toastPanels?.get(monitorIndex);
        if (!panel)
            return;
        Main.layoutManager.removeChrome(panel.box);
        panel.box.destroy();
        this._toastPanels.delete(monitorIndex);
    }

    _createToastPanel(monitorIndex) {
        const box = new St.ScrollView({
            reactive: true,
            style: 'background-color: rgba(21, 29, 33, 0.72); border-radius: 6px; color: #f3f6f5;',
        });
        box.set_policy(St.PolicyType.NEVER, St.PolicyType.AUTOMATIC);
        const list = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style: 'padding: 12px; spacing: 12px;',
        });
        box.set_child(list);
        const panel = {box, list, cards: new Map()};
        box.connect('notify::height', () => this._positionPanel(monitorIndex, panel));
        box.connect('notify::width', () => this._positionPanel(monitorIndex, panel));
        Main.layoutManager.addChrome(box);
        this._toastPanels.set(monitorIndex, panel);
        for (const [id, entry] of this._toasts ?? [])
            this._syncCardView(panel, id, entry);
        return panel;
    }

    _syncToastPanels() {
        this._toastPanels ??= new Map();
        const targets = new Set(this._targetMonitorIndices());
        for (const index of [...this._toastPanels.keys()]) {
            if (!targets.has(index))
                this._destroyToastPanel(index);
        }
        if ((this._toasts?.size ?? 0) > 0) {
            for (const index of targets) {
                if (!this._toastPanels.has(index))
                    this._createToastPanel(index);
            }
        }
        this._syncToastVisibility();
        this._positionToasts();
    }

    _setProgressMonitors(useDefault, rawConnectors) {
        this._toastMonitorsDefault = Boolean(useDefault);
        if (this._toastMonitorsDefault) {
            this._toastMonitors = [];
        } else {
            const seen = new Set();
            this._toastMonitors = [];
            for (const item of rawConnectors ?? []) {
                const connector = this._sanitizeText(item, MAX_ID_LEN);
                if (connector && !seen.has(connector)) {
                    seen.add(connector);
                    this._toastMonitors.push(connector);
                }
            }
        }
        this._syncToastPanels();
    }

    _syncToastVisibility() {
        const visible = !Main.sessionMode.isLocked && (this._toasts?.size ?? 0) > 0;
        for (const panel of this._toastPanels?.values() ?? [])
            panel.box.visible = visible;
    }

    _positionPanel(monitorIndex, panel) {
        if (!panel || !(this._toasts?.size ?? 0))
            return;
        const area = Main.layoutManager.getWorkAreaForMonitor(monitorIndex);
        if (!area)
            return;
        const width = Math.min(TOAST_WIDTH, area.width - 2 * TOAST_MARGIN);
        panel.box.set_width(width);
        const [, listHeight] = panel.list.get_preferred_height(width);
        const height = Math.ceil(Math.min(listHeight, area.height / 2));
        panel.box.set_height(height);
        const x = Math.max(area.x, Math.round(area.x + area.width - width - TOAST_MARGIN));
        const y = Math.max(area.y, Math.round(area.y + area.height - height - TOAST_MARGIN));
        panel.box.set_position(x, y);
    }

    _positionToasts() {
        if (!(this._toasts?.size ?? 0))
            return;
        for (const [monitorIndex, panel] of this._toastPanels ?? [])
            this._positionPanel(monitorIndex, panel);
    }

    _watchToastOwner(sender) {
        if (this._toastOwner === sender)
            return;
        if (this._toastWatch)
            Gio.bus_unwatch_name(this._toastWatch);
        this._toastOwner = sender;
        this._toastWatch = Gio.bus_watch_name_on_connection(Gio.DBus.session, sender,
            Gio.BusNameWatcherFlags.NONE, null, () => this._clearAllToasts(false));
    }

    _clearToastTimers(id, entry) {
        if (entry.ttlId) {
            GLib.Source.remove(entry.ttlId);
            entry.ttlId = 0;
        }
        if (entry.progressId) {
            GLib.Source.remove(entry.progressId);
            entry.progressId = 0;
        }
        for (const panel of this._toastPanels?.values() ?? [])
            panel.cards.get(id)?.card.remove_transition('opacity');
    }

    _removeToast(id) {
        const entry = this._toasts?.get(id);
        if (!entry)
            return;
        this._clearToastTimers(id, entry);
        for (const panel of this._toastPanels?.values() ?? []) {
            const view = panel.cards.get(id);
            if (view) {
                view.card.destroy();
                panel.cards.delete(id);
            }
        }
        this._toasts.delete(id);
        this._syncToastVisibility();
        this._positionToasts();
    }

    _openLinearResult(url) {
        const cancellable = new Gio.Cancellable();
        const timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 5000, () => {
            this._linkLaunches.delete(cancellable);
            cancellable.cancel();
            return GLib.SOURCE_REMOVE;
        });
        this._linkLaunches.set(cancellable, timer);
        Gio.AppInfo.launch_default_for_uri_async(url, global.create_app_launch_context(0, -1), cancellable,
            (_source, result) => {
                if (this._linkLaunches.delete(cancellable))
                    GLib.Source.remove(timer);
                try {
                    Gio.AppInfo.launch_default_for_uri_finish(result);
                } catch (error) {
                    if (!cancellable.is_cancelled())
                        logError(error, 'Hex Linear link');
                }
            });
    }

    _createCardView(panel, entry) {
        const card = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style: 'spacing: 4px;',
        });
        const textLabel = new St.Label({
            text: entry.title || 'Linear request',
            style: 'font-size: 13px; font-weight: 600;',
        });
        textLabel.clutter_text.single_line_mode = true;
        textLabel.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        const statusLabel = new St.Label({style: 'font-size: 12px; color: #dbe3e6;'});
        statusLabel.clutter_text.line_wrap = true;
        const bar = new St.DrawingArea({style: 'height: 8px;'});
        const links = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, style: 'spacing: 4px;'});
        card.add_child(textLabel);
        card.add_child(statusLabel);
        card.add_child(bar);
        card.add_child(links);
        panel.list.insert_child_at_index(card, 0);
        bar.connect('repaint', () => {
            const [width, height] = bar.get_surface_size();
            const cr = bar.get_context();
            cr.setSourceRGBA(1, 1, 1, 0.16);
            pillPath(cr, width, height);
            cr.fill();
            if (entry.fraction > 0 && height > 0) {
                const fill = new Cairo.LinearGradient(0, 0, 0, height);
                fill.addColorStopRGB(0, 0.66, 0.77, 0.78);
                fill.addColorStopRGB(1, 0.46, 0.60, 0.62);
                cr.setSource(fill);
                pillPath(cr, width * entry.fraction, height);
                cr.fill();
            }
            cr.setSourceRGBA(0.04, 0.08, 0.09, 0.42);
            for (let index = 1; index < entry.total; index++)
                cr.rectangle(Math.round(width * index / entry.total), 2, 1, Math.max(0, height - 4));
            cr.fill();
            cr.$dispose();
        });
        return {card, textLabel, statusLabel, bar, links, urls: new Set()};
    }

    _syncCardView(panel, id, entry) {
        let view = panel.cards.get(id);
        if (!view) {
            view = this._createCardView(panel, entry);
            panel.cards.set(id, view);
        }
        view.card.opacity = 255;
        view.textLabel.text = entry.title || 'Linear request';
        view.statusLabel.text = entry.status;
        view.statusLabel.visible = Boolean(entry.status);
        view.bar.visible = entry.state === 'active';
        if (entry.state === 'active')
            view.bar.queue_repaint();
        for (const [url, item] of entry.results) {
            if (view.urls.has(url))
                continue;
            view.urls.add(url);
            if (item.errorText) {
                const text = new St.Label({text: item.errorText, style: 'font-size: 13px;'});
                text.clutter_text.line_wrap = true;
                view.links.add_child(text);
            }
            const issue = url.match(LINEAR_ISSUE_PATTERN)?.[1];
            const link = new St.Button({label: issue ? `Open ${issue.toUpperCase()}` : 'Open in Linear',
                x_align: Clutter.ActorAlign.START, can_focus: true, style_class: 'button',
                style: 'padding: 3px 8px; font-size: 12px; min-height: 0; min-width: 0;'});
            link.connect('clicked', () => this._openLinearResult(url));
            view.links.add_child(link);
        }
        view.links.visible = view.urls.size > 0;
    }

    _setProgress(sender, rawId, rawStep, rawTotal, rawLabel, rawState, results) {
        this._toasts ??= new Map();
        const id = this._sanitizeText(rawId, MAX_ID_LEN);
        if (!id)
            return;
        const total = Math.max(1, Math.min(MAX_STEPS, Number(rawTotal) || 1));
        const step = Math.max(0, Math.min(total, Number(rawStep) || 0));
        const state = Object.hasOwn(TOAST_TTL_SECONDS, rawState) ? rawState : 'active';
        const label = this._sanitizeText(rawLabel, MAX_LABEL_LEN);

        this._watchToastOwner(sender);

        let entry = this._toasts.get(id);
        if (!entry) {
            entry = {
                title: label || 'Linear request',
                status: '',
                state,
                total,
                fraction: 0,
                results: new Map(),
                ttlId: 0,
                progressId: 0,
            };
            this._toasts.set(id, entry);
        }

        this._clearToastTimers(id, entry);
        entry.state = state;
        entry.total = total;
        entry.status = label === entry.title ? '' : label;

        for (const [, message, url] of results) {
            if (entry.results.has(url) || !LINEAR_URL_PATTERN.test(url))
                continue;
            const errorText = state === 'error' && message ? this._sanitizeText(message, 480) : '';
            entry.results.set(url, {url, errorText});
        }

        this._syncToastPanels();
        for (const panel of this._toastPanels.values())
            this._syncCardView(panel, id, entry);

        if (state === 'active') {
            const start = GLib.get_monotonic_time();
            const from = entry.fraction;
            const target = Math.max(from, (step - 0.12) / total);
            const duration = STAGE_DURATIONS_MS[step] ?? DEFAULT_STAGE_DURATION_MS;
            const curve = step >= 3 ? 1.5 : 3;
            entry.progressId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 33, () => {
                const elapsed = (GLib.get_monotonic_time() - start) / 1000;
                const time = Math.min(1, elapsed / duration);
                entry.fraction = from + (target - from) * (1 - (1 - time) ** curve);
                for (const panel of this._toastPanels.values())
                    panel.cards.get(id)?.bar.queue_repaint();
                if (time < 1)
                    return GLib.SOURCE_CONTINUE;
                entry.progressId = 0;
                return GLib.SOURCE_REMOVE;
            });
        }

        const lifetime = TOAST_TTL_SECONDS[state];
        entry.ttlId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, lifetime, () => {
            entry.ttlId = 0;
            const views = [...(this._toastPanels?.values() ?? [])]
                .map(panel => panel.cards.get(id))
                .filter(Boolean);
            if (state === 'active' || views.length === 0) {
                this._removeToast(id);
            } else {
                let removed = false;
                const finish = () => {
                    if (!removed) {
                        removed = true;
                        this._removeToast(id);
                    }
                };
                for (const view of views) {
                    view.card.ease({opacity: 0, duration: 280, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                        onComplete: finish});
                }
            }
            return GLib.SOURCE_REMOVE;
        });

        this._syncToastVisibility();
        this._positionToasts();
    }

    _setProgressTitle(rawId, rawTitle) {
        const id = this._sanitizeText(rawId, MAX_ID_LEN);
        const title = this._sanitizeText(rawTitle, MAX_LABEL_LEN);
        const entry = id ? this._toasts?.get(id) : null;
        if (!entry || !title)
            return;
        const previous = entry.title;
        entry.title = title;
        if (entry.status === previous || entry.status === title)
            entry.status = '';
        for (const panel of this._toastPanels?.values() ?? []) {
            const view = panel.cards.get(id);
            if (view) {
                view.textLabel.text = title;
                view.statusLabel.text = entry.status;
                view.statusLabel.visible = Boolean(entry.status);
            }
        }
        this._positionToasts();
    }

    _clearProgress(rawId) {
        if (!rawId) {
            this._clearAllToasts(false);
            return;
        }
        const id = this._sanitizeText(rawId, MAX_ID_LEN);
        if (id)
            this._removeToast(id);
    }

    _clearAllToasts(destroyBoxes) {
        for (const [id, entry] of this._toasts ?? []) {
            this._clearToastTimers(id, entry);
            for (const panel of this._toastPanels?.values() ?? []) {
                const view = panel.cards.get(id);
                if (view) {
                    view.card.destroy();
                    panel.cards.delete(id);
                }
            }
        }
        this._toasts?.clear();
        if (this._toastWatch)
            Gio.bus_unwatch_name(this._toastWatch);
        this._toastWatch = 0;
        this._toastOwner = null;
        if (destroyBoxes) {
            for (const index of [...(this._toastPanels?.keys() ?? [])])
                this._destroyToastPanel(index);
        } else {
            this._syncToastVisibility();
        }
    }
}
