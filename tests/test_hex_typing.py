"""Check the shared typing engine without a graphical session."""

import os
from pathlib import Path
from random import Random
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hex"))
import biocadence
import typing_profiles
import typing_replay


BENCHMARK_TEXT = (
    "Rain fell on the garden in the early morning. The cat watched from the window. "
    "A green chair stood by the door, and a note on the table said to bring a coat. "
    "Before lunch we walked down the path and stopped at the pond to count the ducks."
)


def fixture_model(profile):
    """Fit both profiles to synthetic key transitions with different pause distributions."""
    random = Random(994)
    press = 0
    strokes = []
    pause = {"mid": 0.08, "word": 0.22, "clause": 0.31, "sentence": 0.48, "start": 0}
    if profile == "thoughts":
        pause.update(word=0.32, clause=0.62, sentence=0.92)
    history = ""
    for index, key in enumerate(
        "Flowers grew beside the old house. Below the roof, small birds waited for sunrise. " * 8
    ):
        if index % 31 == 4:
            press += 0.10
            strokes.append(("x", press, press + 0.08))
            press += 0.23
            strokes.append((biocadence.BACKSPACE, press, press + 0.09))
        press += pause[biocadence.boundary(history)] * random.uniform(0.66, 1.34)
        strokes.append((key, press, press + random.uniform(0.045, 0.13)))
        history = (history + key)[-2:]
    return biocadence.fit(strokes)


def rhythm(events):
    bursts = {2: 0, 3: 0}
    boundaries = {context: [] for context in biocadence.CONTEXTS}
    previous, history, run = None, [], 0
    for event in events:
        if not event.pressed:
            continue
        if previous is not None:
            gap = event.time - previous.time
            context = biocadence.boundary(history)
            if context in boundaries:
                boundaries[context].append(gap)
            if previous.key.isalpha() and event.key.isalpha() and gap <= 0.1:
                run += 1
            else:
                if run in bursts:
                    bursts[run] += 1
                run = 1
        else:
            run = 1
        if event.key == biocadence.BACKSPACE:
            history.pop()
        else:
            history.append(event.key)
        previous = event
    if run in bursts:
        bursts[run] += 1
    return bursts, {key: median(gaps) for key, gaps in boundaries.items() if gaps}


class TypingPlanTests(unittest.TestCase):
    def test_corrections_and_rollover_leave_exact_text_with_both_profiles(self):
        text = "  Élan, Already?!\n\tWait... 👋\n" + BENCHMARK_TEXT + "  "
        for profile in typing_profiles.PROFILES:
            with self.subTest(profile=profile):
                model = fixture_model(profile)
                events = biocadence.plan(text, model, Random(5))
                result, pressed, corrections, rollover = [], set(), 0, 0
                for event in events:
                    if not event.pressed:
                        pressed.remove(event.key)
                        continue
                    self.assertNotIn(event.key, pressed)
                    rollover += bool(pressed)
                    pressed.add(event.key)
                    if event.key == biocadence.BACKSPACE:
                        result.pop()
                        corrections += 1
                    else:
                        result.append(event.key)
                self.assertFalse(pressed)
                self.assertEqual("".join(result), text)
                self.assertGreater(corrections, 0)
                self.assertGreater(rollover, 0)

    def test_pairwise_model_replays_two_and_three_letter_bursts_and_boundary_pauses(self):
        sentences = {}
        for profile in typing_profiles.PROFILES:
            with self.subTest(profile=profile):
                events = biocadence.plan(BENCHMARK_TEXT, fixture_model(profile), Random(511))
                bursts, gaps = rhythm(events)
                self.assertGreater(bursts[2], 0)
                self.assertGreater(bursts[3], 0)
                self.assertLess(gaps["mid"], gaps["word"])
                self.assertLess(gaps["word"], gaps["sentence"])
                sentences[profile] = gaps["sentence"]
        self.assertGreater(sentences["thoughts"], sentences["copy"])

    def test_selection_persists_without_overwriting_the_other_profile(self):
        with TemporaryDirectory() as state, patch.dict(os.environ, {"XDG_STATE_HOME": state}):
            self.assertEqual(typing_profiles.load_profiles(), {"selected": "thoughts", "profiles": {}})
            copy = fixture_model("copy")
            typing_profiles.save_profiles({"selected": "copy", "profiles": {"copy": copy}})
            self.assertEqual(typing_profiles.selected_model(), copy)
            loaded = typing_profiles.load_profiles()
            self.assertNotIn("thoughts", loaded["profiles"])
            loaded["profiles"]["thoughts"] = fixture_model("thoughts")
            typing_profiles.save_profiles(loaded)
            self.assertEqual(typing_profiles.load_profiles()["selected"], "copy")
            self.assertEqual(typing_profiles.selected_model(), copy)
            self.assertEqual(typing_profiles.profile_path().stat().st_mode & 0o777, 0o600)


class ReplayTests(unittest.TestCase):
    def test_progress_and_typing_share_a_persistent_bus_sender(self):
        connection = Mock()
        gio = SimpleNamespace(bus_get_sync=Mock(return_value=connection),
                              BusType=SimpleNamespace(SESSION=0), DBusCallFlags=SimpleNamespace(NO_AUTO_START=1))
        glib = SimpleNamespace(Variant=Mock(), Error=RuntimeError)
        repository = SimpleNamespace(Gio=gio, GLib=glib)
        self.addCleanup(typing_replay._shell_bus.cache_clear)
        with patch.dict(sys.modules, {"gi": SimpleNamespace(repository=repository), "gi.repository": repository}):
            typing_replay.progress_update("request", 1, 4, "A request")
            typing_replay.progress_title("request", "Short summary")
            typing_replay.bridge("Get")
            typing_replay.progress_update("request", 2, 4, "Connecting")
            typing_replay.progress_clear("request")

        gio.bus_get_sync.assert_called_once_with(gio.BusType.SESSION, None)
        self.assertEqual([call.args[3] for call in connection.call_sync.call_args_list],
                         ["Progress", "ProgressTitle", "Get", "Progress", "ProgressClear"])

    def test_waits_for_submit_modifiers_before_sending_keys(self):
        keys = [biocadence.KeyEvent(0, "a", pressed) for pressed in (True, False)]
        responses = [(False,), (13, 21, 0, ""), (True,), (True,), (True,), ()]
        with (patch.object(typing_replay, "plan", return_value=keys),
              patch.object(typing_replay, "bridge", side_effect=responses) as bridge):
            typing_replay.play("a", {}, typing_replay.Destination(13, 21, ""), Event())
        self.assertEqual([call.args[0] for call in bridge.call_args_list],
                         ["Ready", "Get", "Ready", "Key", "Key", "End"])

    def test_expands_unicode_and_newlines_to_key_transitions_only(self):
        keys = [biocadence.KeyEvent(0, char, pressed) for char in "Aé\n\t" for pressed in (True, False)]
        calls = []

        def call(method, _signature=None, *args):
            calls.append((method, args))
            return (True,)

        with (patch.object(typing_replay, "plan", return_value=keys),
              patch.object(typing_replay, "bridge", side_effect=call)):
            typing_replay.play("Aé\n\t", {}, typing_replay.Destination(13, 21, ""), Event())
        self.assertEqual({method for method, _ in calls}, {"Ready", "Key", "End"})
        self.assertTrue(all(args[:2] == (13, 21) for method, args in calls if method == "Key"))
        down = [args[2] for method, args in calls if method == "Key" and args[3]]
        self.assertEqual(down, [ord("A"), typing_replay.CONTROL, typing_replay.SHIFT, ord("u"),
                                ord("e"), ord("9"), ord(" "), typing_replay.SHIFT,
                                typing_replay.RETURN, typing_replay.TAB])

    def test_releases_keys_on_cancellation_and_ignores_future_events(self):
        cancelled = Event()
        keys = [biocadence.KeyEvent(0, "A", True), biocadence.KeyEvent(10, "A", False)]

        def call(method, *_args):
            if method == "Key":
                cancelled.set()
            return (True,)

        with (patch.object(typing_replay, "plan", return_value=keys),
              patch.object(typing_replay, "bridge", side_effect=call) as bridge):
            typing_replay.play("A", {}, typing_replay.Destination(13, 21, ""), cancelled)
        self.assertEqual([call.args[0] for call in bridge.call_args_list], ["Ready", "Key", "End"])

    def test_focus_guard_refuses_all_remaining_keys(self):
        keys = [biocadence.KeyEvent(0, "a", True), biocadence.KeyEvent(0, "a", False)]
        with (patch.object(typing_replay, "plan", return_value=keys),
              patch.object(typing_replay, "bridge", side_effect=[(True,), (False,), ()]) as bridge,
              self.assertRaisesRegex(typing_replay.TypingError, "lost focus")):
            typing_replay.play("a", {}, typing_replay.Destination(13, 21, ""), Event())
        self.assertEqual([call.args[0] for call in bridge.call_args_list], ["Ready", "Key", "End"])


class FocusAuthorizationTests(unittest.TestCase):
    def test_session_bus_methods_require_the_current_worker_pid(self):
        script = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

class Variant {
    constructor(_type, value) { this.value = value; }
    deepUnpack() { return this.value; }
}
const timers = new Map();
let nextTimer = 1;
const monitorMap = {'eDP-1': 0, 'DP-1': 1};
const workAreas = {
    0: {x: 0, y: 0, width: 1920, height: 1080},
    1: {x: 1920, y: 0, width: 2560, height: 1440},
};
const globalObj = {
    backend: {get_monitor_manager: () => ({get_monitor_for_connector: (conn) => monitorMap[conn] ?? -1})},
    stage: {context: {get_backend: () => ({get_default_seat: () => ({create_virtual_device: () => ({notify_keyval() {}})})})}},
    display: {connect: () => 1, disconnect() {}, focus_window: null, list_all_windows: () => []},
    get_pointer: () => [0, 0, 0],
    create_app_launch_context: () => ({}),
};
const Clutter = {Orientation: {VERTICAL: 1, HORIZONTAL: 0}, ActorAlign: {START: 1, END: 2}, InputDeviceType: {KEYBOARD_DEVICE: 0}, ModifierType: {}, KeyState: {PRESSED: 1, RELEASED: 0}, AnimationMode: {EASE_OUT_QUAD: 0}, CURRENT_TIME: 0};
const Pango = {EllipsizeMode: {END: 1}};
const launchedUrls = [];
const Gio = {
    DBus: {session: {register_object: () => 1, unregister_object() {}}},
    DBusNodeInfo: {new_for_xml: () => ({interfaces: [{}]})},
    DBusCallFlags: {NO_AUTO_START: 1},
    BusNameWatcherFlags: {NONE: 0},
    bus_watch_name_on_connection: () => 7,
    bus_unwatch_name() {},
    Cancellable: class {},
    AppInfo: {
        launch_default_for_uri_async(url, _context, _cancel, callback) {
            launchedUrls.push(url);
            queueMicrotask(() => callback(null, {}));
        },
        launch_default_for_uri_finish() {},
    },
};
let nowUs = 0;
const GLib = {
    Variant,
    VariantType: class {},
    PRIORITY_DEFAULT: 0,
    SOURCE_CONTINUE: true,
    SOURCE_REMOVE: false,
    get_monotonic_time: () => nowUs,
    timeout_add: (_prio, _ms, cb) => { const id = nextTimer++; timers.set(id, cb); return id; },
    timeout_add_seconds: (_prio, _sec, cb) => { const id = nextTimer++; timers.set(id, cb); return id; },
    Source: {remove: (id) => timers.delete(id)},
};
class FakeActor {
    constructor(props = {}) {
        Object.assign(this, props);
        this.children = [];
        this.signals = {};
        this.clutter_text = {};
        this.destroyed = false;
    }
    connect(name, cb) { (this.signals[name] ||= []).push(cb); return 1; }
    add_child(child) { this.insert_child_at_index(child, this.children.length); }
    insert_child_at_index(child, index) { child.parent = this; this.children.splice(index, 0, child); }
    set_child(child) { this.add_child(child); }
    set_policy() {}
    queue_repaint() {}
    remove_transition() {}
    ease({opacity, onComplete}) { this.opacity = opacity; onComplete(); }
    get_preferred_height() { return [48, 48 * this.children.length]; }
    set_width(width) { this.width = width; }
    set_height(height) { this.height = height; }
    set_position(x, y) { this.pos = [x, y]; }
    destroy() {
        this.destroyed = true;
        if (this.parent)
            this.parent.children = this.parent.children.filter(item => item !== this);
    }
}
const St = {BoxLayout: FakeActor, Label: FakeActor, DrawingArea: FakeActor, ScrollView: FakeActor,
    Button: FakeActor, PolicyType: {NEVER: 0, AUTOMATIC: 1}};
const chromeCalls = [];
const Main = {
    sessionMode: {isLocked: false, connect: () => 2, disconnect() {}},
    layoutManager: {
        primaryIndex: 0,
        getWorkAreaForMonitor: (index) => workAreas[index] ?? null,
        addChrome: (actor, opts) => chromeCalls.push({actor, opts}),
        removeChrome() {},
        connect: () => 3,
        disconnect() {},
    },
};
const source = readFileSync(process.argv[2], 'utf8')
    .replace(/^import .*;\n/gm, '')
    .replace('export default class', 'return class');
const Extension = new Function('Clutter', 'Gio', 'GLib', 'Pango', 'St', 'Extension', 'Main', 'global', source)(
    Clutter, Gio, GLib, Pango, St, class {}, Main, globalObj);
const focus = new Extension();
focus._registration = 1;
focus._windowInfo = () => [5, 6, 7, 'Editor'];
let worker = 32;
const connection = {
    call(name, _path, _iface, method, args, _type, _flags, _timeout, _cancel, done) {
        const value = name === 'org.freedesktop.DBus'
            ? (args.value[0] === ':1.32' ? 32 : 41)
            : new Variant('u', worker);
        assert.ok(['GetConnectionUnixProcessID', 'Get'].includes(method));
        queueMicrotask(() => done(this, name === 'org.freedesktop.systemd1' && worker === null ? null : [value]));
    },
    call_finish(result) {
        if (result === null)
            throw new Error('The user manager did not answer');
        return new Variant('tuple', result);
    },
};
async function denied(sender, method, params = null) {
    let error;
    await focus._handleCall(connection, sender, method, params, {
        return_value() { assert.fail('Unexpected authorized response'); },
        return_dbus_error(name) { error = name; },
    });
    assert.equal(error, 'org.freedesktop.DBus.Error.AccessDenied');
}
for (const method of ['Get', 'Activate', 'Ready', 'Key', 'End', 'ProgressMonitors', 'Progress', 'ProgressTitle', 'ProgressClear'])
    await denied(':1.41', method);
let windowInfo;
await focus._handleCall(connection, ':1.32', 'Get', null, {
    return_value(value) { windowInfo = value.value; },
    return_dbus_error() { assert.fail('The worker was denied'); },
});
assert.deepEqual(windowInfo, [5, 6, 7, 'Editor']);
worker = 41;
await denied(':1.32', 'Get');
await denied(':1.32', 'Progress', new Variant('(suussa(sss))', ['id-1', 1, 4, 'Queued', 'active', []]));
worker = null;
await denied(':1.32', 'Get');

// Authorized requests share one translucent, scrollable panel and stack newest first.
worker = 32;
focus.enable();
const progressMonitors = (...args) => focus._handleCall(connection, ':1.32', 'ProgressMonitors',
    new Variant('(bas)', args), {return_value() {}, return_dbus_error(e) { assert.fail(e); }});
const progress = (...args) => focus._handleCall(connection, ':1.32', 'Progress',
    new Variant('(suussa(sss))', args), {return_value() {}, return_dbus_error(e) { assert.fail(e); }});
const progressTitle = (...args) => focus._handleCall(connection, ':1.32', 'ProgressTitle',
    new Variant('(ss)', args), {return_value() {}, return_dbus_error(e) { assert.fail(e); }});
await progress('req-1', 1, 4, '<script>\x07first', 'active', []);
const primaryPanel = focus._toastPanels.get(0);
const mainBox = primaryPanel.box;
const rows = primaryPanel.list;
const first = focus._toasts.get('req-1');
const firstView = primaryPanel.cards.get('req-1');
assert.equal(chromeCalls[0].actor, mainBox);
assert.match(mainBox.style, /background-color: rgba\(21, 29, 33, 0\.72\)/);
assert.equal(mainBox.children[0], rows);
assert.equal(firstView.textLabel.text, '<script> first');
assert.equal(firstView.textLabel.clutter_text.ellipsize, Pango.EllipsizeMode.END);
assert.equal(first.total, 4);
assert.ok(timers.has(first.progressId));

// Stage 3 ("Agents processing request") runs over 72s instead of finishing at 6s,
// and ProgressTitle updates the card title without disturbing status or timers.
await progress('req-1', 2, 4, 'Connecting to Linear', 'active', []);
nowUs = 3_500_000;
const stage2TimerId = first.progressId;
assert.equal(timers.get(stage2TimerId)(), GLib.SOURCE_REMOVE);
timers.delete(stage2TimerId);
const afterStage2 = first.fraction;
await progress('req-1', 3, 4, 'Agents processing request', 'active', []);
const stage3TimerId = first.progressId;
await progressTitle('req-1', 'Fix Symphony hard refresh tab');
assert.equal(firstView.textLabel.text, 'Fix Symphony hard refresh tab');
assert.equal(firstView.statusLabel.text, 'Agents processing request');
assert.equal(first.progressId, stage3TimerId);
const stage3Tick = timers.get(stage3TimerId);
const stage3Target = (3 - 0.12) / 4;
nowUs += 6_000_000;
assert.equal(stage3Tick(), GLib.SOURCE_CONTINUE);
assert.ok(first.fraction > afterStage2 && first.fraction < afterStage2 + (stage3Target - afterStage2) * 0.25);
nowUs += 30_000_000;
assert.equal(stage3Tick(), GLib.SOURCE_CONTINUE);
assert.ok(first.fraction > afterStage2 + (stage3Target - afterStage2) * 0.55);
nowUs += 36_000_000;
assert.equal(stage3Tick(), GLib.SOURCE_REMOVE);
timers.delete(stage3TimerId);
assert.ok(Math.abs(first.fraction - stage3Target) < 1e-6);
assert.equal(first.progressId, 0);

await progress('req-2', 2, 4, 'Connecting', 'active', []);
assert.equal(chromeCalls.length, 1);
assert.equal(rows.children.length, 2);
assert.equal(rows.children[0], primaryPanel.cards.get('req-2').card);
assert.equal(rows.children[1], firstView.card);
assert.doesNotMatch(firstView.card.style, /background-color/);
assert.deepEqual(mainBox.pos, [1920 - 320 - 24, 1080 - 96 - 24]);

// ProgressMonitors supports multiple monitors, switching monitors live, and disabling all monitors.
await progressMonitors(false, ['eDP-1', 'DP-1']);
assert.equal(focus._toastPanels.size, 2);
const secondPanel = focus._toastPanels.get(1);
assert.equal(secondPanel.list.children.length, 2);
assert.equal(secondPanel.cards.get('req-1').textLabel.text, 'Fix Symphony hard refresh tab');
assert.deepEqual(secondPanel.box.pos, [1920 + 2560 - 320 - 24, 1440 - 96 - 24]);
await progressMonitors(false, []);
assert.equal(focus._toastPanels.size, 0);
assert.equal(secondPanel.box.destroyed, true);
assert.equal(mainBox.destroyed, true);
await progressMonitors(true, []);
assert.equal(focus._toastPanels.size, 1);
const restoredPanel = focus._toastPanels.get(0);
const restoredBox = restoredPanel.box;
const restoredRows = restoredPanel.list;
const restoredFirstView = restoredPanel.cards.get('req-1');

// Lock screen hides toast container; unlock restores it.
Main.sessionMode.isLocked = true;
focus._syncToastVisibility();
assert.equal(restoredBox.visible, false);
Main.sessionMode.isLocked = false;
focus._syncToastVisibility();
assert.equal(restoredBox.visible, true);

const url = 'https://linear.app/fixture/issue/KIAN-1';
await progress('req-1', 4, 4, '', 'done', [
    ['KIAN-1', 'Created the first issue', url], ['Invalid', 'Skip this', 'file:///tmp/secret'],
]);
assert.equal(first.progressId, 0);
assert.ok(timers.has(first.ttlId));
assert.equal(restoredFirstView.bar.visible, false);
assert.equal(restoredFirstView.statusLabel.visible, false);
assert.equal(restoredFirstView.links.children.length, 1);
assert.equal(restoredFirstView.links.children[0].label, 'Open KIAN-1');
restoredFirstView.links.children[0].signals.clicked[0]();
await Promise.resolve();
assert.deepEqual(launchedUrls, [url]);
const fade = timers.get(first.ttlId);
timers.delete(first.ttlId);
assert.equal(fade(), GLib.SOURCE_REMOVE);
assert.equal(focus._toasts.has('req-1'), false);
assert.equal(restoredRows.children.length, 1);

await progress('req-2', 4, 4, 'Linear request failed', 'error', [
    ['Partial result', 'One issue still needs attention', 'https://linear.app/fixture/project/example'],
]);
const errorView = restoredPanel.cards.get('req-2');
assert.equal(errorView.statusLabel.text, 'Linear request failed');
assert.equal(errorView.links.children[0].text, 'One issue still needs attention');
assert.equal(errorView.links.children[1].label, 'Open in Linear');

// Extra entries remain available in the scroll view. Disabling clears timers.
for (let i = 0; i < 10; i++) {
    await progress(`more-${i}`, 1, 4, `Req ${i}`, 'active', []);
}
assert.equal(focus._toasts.size, 11);
focus.disable();
assert.equal(focus._toasts.size, 0);
assert.equal(focus._toastPanels.size, 0);
assert.equal(timers.size, 0);
"""
        extension = Path(__file__).resolve().parents[1] / "hex/gnome/hex-focus@clusterfork/extension.js"
        result = subprocess.run(["node", "--input-type=module", "-", str(extension)], input=script,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
