"""Exercise portal key sequences and typed requests without a live microphone or Linear writes."""

import base64
from io import BytesIO
import json
from pathlib import Path
from queue import SimpleQueue
from subprocess import CompletedProcess
import sys
from threading import Event
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "hex")]
import linear_shortcut as shortcut


def dialog_output(text, images=()):
    return json.dumps({"text": text, "images": [
        {"mime_type": mime, "data": base64.b64encode(data).decode("ascii")} for mime, data in images
    ]})


class ShortcutTests(unittest.TestCase):
    def run_shortcuts(self, scenario):
        self.handlers, self.timers, self.threads = {}, {}, []
        self.present = Mock()
        self.open_request = Mock(return_value=self.present)
        self.destination = SimpleNamespace(title="Original editor")
        bus, loop = Mock(), Mock()

        def subscribe(_sender, interface, member, path, _arg, _flags, callback):
            self.handlers[path if interface == "org.freedesktop.portal.Request" else member] = callback
            return len(self.handlers)

        def call(_sender, _path, _interface, method, parameters, *_args):
            if method == "Register":
                return
            options = parameters.unpack()[-1]
            path = f"{shortcut.DESKTOP}/request/fixture/{options['handle_token'].unpack()}"
            if method == "BindShortcuts":
                bindings = dict(parameters.unpack()[1])
                self.assertEqual(bindings[shortcut.SHORTCUT]["preferred_trigger"].unpack(), "KP_Divide")
                self.assertEqual(bindings[shortcut.PASTE_SHORTCUT]["preferred_trigger"].unpack(), "KP_Subtract")
                self.assertEqual(bindings[shortcut.TERMINAL_PASTE_SHORTCUT]["preferred_trigger"].unpack(), "KP_Multiply")
                self.assertEqual(bindings[shortcut.SPEAK_CLIPBOARD_SHORTCUT]["preferred_trigger"].unpack(), "KP_Up")
                self.assertIn("Hold to dictate", bindings[shortcut.SHORTCUT]["description"].unpack())
            result = {"session_handle": "/fixture/session"} if method == "CreateSession" else {
                "shortcuts": [(shortcut.SHORTCUT, {"trigger_description": "KP_Divide"}),
                              (shortcut.TYPING_SHORTCUT, {"trigger_description": "KP_Page_Up or KP_9"}),
                              (shortcut.PASTE_SHORTCUT, {"trigger_description": "KP_Subtract"}),
                              (shortcut.TERMINAL_PASTE_SHORTCUT, {"trigger_description": "KP_Multiply"}),
                              (shortcut.SPEAK_CLIPBOARD_SHORTCUT, {"trigger_description": "KP_Up or KP_8"})]}
            self.handlers[path](None, None, None, None, None, variant(None, (0, result)))

        def schedule(_delay, callback):
            source = len(self.timers) + 1
            self.timers[source] = callback
            return source

        def thread(**kwargs):
            item = Mock()
            item.is_alive.return_value = True
            item.options = kwargs.get("kwargs", {})
            self.threads.append((kwargs["target"], kwargs["args"], item))
            return item

        variant = lambda _signature, value: SimpleNamespace(unpack=lambda: value)
        bus.get_unique_name.return_value = ":fixture"
        bus.signal_subscribe.side_effect = subscribe
        bus.call_sync.side_effect = call
        glib = SimpleNamespace(MainLoop=Mock(side_effect=[loop, Mock(), Mock()]), Variant=variant,
                               timeout_add_seconds=Mock(return_value=999), timeout_add=Mock(side_effect=schedule),
                               source_remove=Mock(side_effect=lambda source: self.timers.pop(source, None)),
                               SOURCE_REMOVE=False, PRIORITY_DEFAULT=0, Error=RuntimeError,
                               unix_signal_add=Mock(side_effect=lambda _priority, _signal, callback: setattr(self, "stop", callback)))
        gio = SimpleNamespace(dbus_address_get_for_bus_sync=Mock(return_value="unix:path=/fixture"),
                              DBusConnection=SimpleNamespace(new_for_address_sync=Mock(return_value=bus)),
                              DBusConnectionFlags=SimpleNamespace(AUTHENTICATION_CLIENT=1, MESSAGE_BUS_CONNECTION=2),
                              BusType=SimpleNamespace(SESSION=0),
                              DBusCallFlags=SimpleNamespace(NONE=0), DBusSignalFlags=SimpleNamespace(NONE=0))
        gi, repository = ModuleType("gi"), ModuleType("gi.repository")
        repository.Gio, repository.GLib = gio, glib
        gi.repository = repository
        self.emit = lambda member, timestamp, name=shortcut.SHORTCUT, **options: self.handlers[member](
            None, None, None, None, member, variant(None, ("/fixture/session", name, timestamp, options)))
        loop.run.side_effect = scenario
        with (patch.dict(sys.modules, {"gi": gi, "gi.repository": repository,
                                       "linear_reply": SimpleNamespace(open_request=self.open_request)}),
              patch.object(shortcut, "Thread", side_effect=thread),
              patch.object(shortcut, "capture_destination", return_value=self.destination)):
            self.assertEqual(shortcut.listen(False), 0)

    def tap(self, timestamp, name=shortcut.SHORTCUT, **options):
        self.emit("Activated", timestamp, name=name, **options)
        self.emit("Deactivated", timestamp + 50, name=name)

    def hold(self):
        source = next(iter(self.timers))
        self.assertFalse(self.timers.pop(source)())

    def calls(self, target):
        return [(args, thread) for called, args, thread in self.threads if called is target]

    def test_single_taps_and_repeated_keydown_do_not_record_or_submit(self):
        def scenario():
            self.emit("Deactivated", 900, name=shortcut.TYPING_SHORTCUT)
            self.emit("Activated", 1000, name=shortcut.TYPING_SHORTCUT)
            self.emit("Activated", 1020, name=shortcut.TYPING_SHORTCUT)
            self.assertEqual(len(self.timers), 1)
            self.emit("Deactivated", 1050, name=shortcut.TYPING_SHORTCUT)
            self.tap(2000)
            self.assertFalse(self.timers)
            self.assertFalse(self.calls(shortcut.capture))
            self.open_request.assert_not_called()
        self.run_shortcuts(scenario)

    def test_double_tap_opens_only_one_window_and_passes_the_activation_token(self):
        def scenario():
            self.tap(1000)
            self.tap(1150, activation_token="fixture-token")
            tab, token, _submit, close = self.open_request.call_args.args
            self.assertEqual((tab, token), ("linear", "fixture-token"))
            self.tap(1300, shortcut.TYPING_SHORTCUT)
            self.present.assert_called_once_with("typing", None)
            self.open_request.assert_called_once()
            close()
            self.tap(1600)
            self.tap(1750)
            self.assertEqual(self.open_request.call_count, 2)
            self.assertFalse(self.calls(shortcut.capture))
            self.assertFalse(self.timers)
        self.run_shortcuts(scenario)

    def test_release_activation_token_takes_precedence(self):
        def scenario():
            self.tap(1000)
            self.emit("Activated", 1150, activation_token="press-token")
            self.emit("Deactivated", 1200, activation_token="release-token")
            self.assertEqual(self.open_request.call_args.args[1], "release-token")
        self.run_shortcuts(scenario)

    def test_typing_tab_opens_before_the_focus_extension_loads(self):
        def scenario():
            message = "Sign out and back in to load Hex Typing Focus."
            with (patch.object(shortcut, "capture_destination", side_effect=shortcut.TypingError(message)),
                  patch.object(shortcut, "focused_title", return_value="Editor")):
                self.tap(1000, shortcut.TYPING_SHORTCUT)
                self.tap(1150, shortcut.TYPING_SHORTCUT)
                tab, _token, submit, close = self.open_request.call_args.args
                self.assertEqual(tab, "typing")
                self.assertEqual(self.open_request.call_args.kwargs["typing_error"], message)
                self.tap(1300)
                self.present.assert_not_called()
                self.tap(1440)
                self.present.assert_called_once_with("linear", None)
                close()
                submit("linear", "Keep this draft.", ())
                args, _thread = self.calls(shortcut.submit_linear)[0]
                self.assertEqual(args[2:], ("Keep this draft.", "Editor", (), None))
        self.run_shortcuts(scenario)

    def test_taps_must_be_close_together_and_shorter_than_a_hold(self):
        for gap in (350, 351):
            with self.subTest(gap=gap):
                def scenario():
                    self.tap(1000)
                    self.tap(1050 + gap)
                    self.assertEqual(self.open_request.call_count, int(gap <= 350))
                    self.assertFalse(self.calls(shortcut.capture))
                self.run_shortcuts(scenario)

        def delayed_timer():
            self.tap(1000)
            self.emit("Activated", 1150)
            self.emit("Deactivated", 1400)
            self.tap(1500)
            self.open_request.assert_not_called()
            self.assertFalse(self.calls(shortcut.capture))
        self.run_shortcuts(delayed_timer)

    def test_holding_linear_shortcut_records_once_and_does_not_open_a_window(self):
        def scenario():
            self.tap(850)
            self.emit("Activated", 1000)
            self.hold()
            (released, stopping, _playback), recording = self.calls(shortcut.capture)[0]
            self.assertIsInstance(recording.options["linear_jobs"], SimpleQueue)
            self.assertFalse(released.is_set())
            self.emit("Activated", 1250)
            self.emit("Deactivated", 1275, name=shortcut.TYPING_SHORTCUT)
            self.assertFalse(released.is_set())
            self.emit("Deactivated", 1300)
            self.assertTrue(released.is_set())
            self.assertFalse(stopping.is_set())
            self.tap(1400)
            self.assertEqual(len(self.calls(shortcut.capture)), 1)
            self.open_request.assert_not_called()
        self.run_shortcuts(scenario)

    def test_hold_after_a_tap_records_once_and_release_ends_that_recording(self):
        def scenario():
            self.tap(1000, shortcut.TYPING_SHORTCUT)
            self.emit("Activated", 1150, name=shortcut.TYPING_SHORTCUT)
            self.hold()
            (released, stopping, playback), recording = self.calls(shortcut.capture)[0]
            self.assertIsInstance(playback, shortcut.Playback)
            self.assertFalse(released.is_set())
            self.emit("Activated", 1600, name=shortcut.TYPING_SHORTCUT)
            self.assertEqual(len(self.calls(shortcut.capture)), 1)
            self.emit("Deactivated", 1800, name=shortcut.TYPING_SHORTCUT)
            self.assertTrue(released.is_set())
            self.assertFalse(stopping.is_set())
            self.tap(1900, shortcut.TYPING_SHORTCUT)
            self.open_request.assert_not_called()
            recording.start.assert_called_once()
        self.run_shortcuts(scenario)

    def test_paste_shortcut_holds_through_repeat_gaps_and_double_tap_locks(self):
        def scenario():
            # Hold numpad minus across a 5-second gap without repeats (e.g., Alt+Tab).
            self.emit("Activated", 1000, name=shortcut.PASTE_SHORTCUT)
            (released, cancelled, stopping), rec = self.calls(shortcut.capture_paste)[0]
            self.assertFalse(released.is_set())
            self.assertFalse(cancelled.is_set())
            self.emit("Activated", 1500, name=shortcut.PASTE_SHORTCUT)
            # No repeats for 5 seconds, then physical Deactivated ends recording cleanly.
            self.emit("Deactivated", 6500, name=shortcut.PASTE_SHORTCUT)
            self.assertTrue(released.is_set())
            self.assertFalse(cancelled.is_set())
            self.assertFalse(stopping.is_set())
            rec.is_alive.return_value = False

            # Single short tap cancels after DOUBLE_TAP_MS.
            self.emit("Activated", 7000, name=shortcut.PASTE_SHORTCUT)
            (tap_rel, tap_cancel, _), rec2 = self.calls(shortcut.capture_paste)[1]
            self.emit("Deactivated", 7080, name=shortcut.PASTE_SHORTCUT)
            self.assertFalse(tap_rel.is_set())
            self.assertEqual(len(self.timers), 1)
            self.hold()
            self.assertTrue(tap_rel.is_set())
            self.assertTrue(tap_cancel.is_set())
            rec2.is_alive.return_value = False

            # Double-tap locks the recording; next press stops and ignores key repeats.
            self.emit("Activated", 8000, name=shortcut.PASTE_SHORTCUT)
            (lock_rel, lock_cancel, _), rec3 = self.calls(shortcut.capture_paste)[2]
            self.emit("Deactivated", 8060, name=shortcut.PASTE_SHORTCUT)
            self.emit("Activated", 8150, name=shortcut.PASTE_SHORTCUT)
            self.assertFalse(self.timers)
            self.emit("Deactivated", 8210, name=shortcut.PASTE_SHORTCUT)
            self.assertFalse(lock_rel.is_set())
            self.assertFalse(lock_cancel.is_set())
            # Press again to unlock and finish; repeats of the unlock key must not start a new recording.
            self.emit("Activated", 12000, name=shortcut.PASTE_SHORTCUT)
            self.assertTrue(lock_rel.is_set())
            self.assertFalse(lock_cancel.is_set())
            rec3.is_alive.return_value = False
            self.emit("Activated", 12500, name=shortcut.PASTE_SHORTCUT)
            self.emit("Deactivated", 12600, name=shortcut.PASTE_SHORTCUT)
            self.assertEqual(len(self.calls(shortcut.capture_paste)), 3)
        self.run_shortcuts(scenario)

    def test_terminal_paste_shortcut_holds_through_repeat_gaps_and_double_tap_locks(self):
        def scenario():
            # Hold KP_Multiply across a 5-second gap without repeats (Alt+Tab) and ignore PASTE_SHORTCUT noise.
            self.emit("Activated", 1000, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            (released, cancelled, stopping), rec = self.calls(shortcut.capture_paste)[0]
            self.assertEqual(rec.options, {"terminal": True})
            self.emit("Deactivated", 1200, name=shortcut.PASTE_SHORTCUT)
            self.assertFalse(released.is_set())
            self.emit("Deactivated", 6500, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            self.assertTrue(released.is_set())
            self.assertFalse(cancelled.is_set())
            self.assertFalse(stopping.is_set())
            rec.is_alive.return_value = False

            # Double-tap KP_Multiply locks; pressing PASTE_SHORTCUT while locked is ignored until KP_Multiply unlocks.
            self.emit("Activated", 7000, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            (lock_rel, lock_cancel, _), rec2 = self.calls(shortcut.capture_paste)[1]
            self.assertEqual(rec2.options, {"terminal": True})
            self.emit("Deactivated", 7060, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            self.emit("Activated", 7150, name=shortcut.PASTE_SHORTCUT)
            self.assertEqual(len(self.timers), 1)
            self.emit("Activated", 7180, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            self.assertFalse(self.timers)
            self.emit("Deactivated", 7240, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            self.assertFalse(lock_rel.is_set())
            self.emit("Activated", 9000, name=shortcut.PASTE_SHORTCUT)
            self.emit("Deactivated", 9050, name=shortcut.PASTE_SHORTCUT)
            self.assertFalse(lock_rel.is_set())
            self.emit("Activated", 10000, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            self.assertTrue(lock_rel.is_set())
            self.assertFalse(lock_cancel.is_set())
            rec2.is_alive.return_value = False
            self.emit("Deactivated", 10100, name=shortcut.TERMINAL_PASTE_SHORTCUT)

            # Plain PASTE_SHORTCUT still sets terminal=False.
            self.emit("Activated", 11000, name=shortcut.PASTE_SHORTCUT)
            _, rec3 = self.calls(shortcut.capture_paste)[2]
            self.assertEqual(rec3.options, {"terminal": False})
        self.run_shortcuts(scenario)

    def test_paste_shortcut_resets_dead_lock_and_starts_new_recording(self):
        def scenario():
            self.tap(1000, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            self.emit("Activated", 1150, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            self.emit("Deactivated", 1200, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            (_args, rec1) = self.calls(shortcut.capture_paste)[0]
            rec1.is_alive.return_value = False
            self.emit("Activated", 5000, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            self.assertEqual(len(self.calls(shortcut.capture_paste)), 2)

        self.run_shortcuts(scenario)

    def test_transcription_blocks_another_recording_but_allows_a_text_request(self):
        def scenario():
            self.emit("Activated", 1000, name=shortcut.TYPING_SHORTCUT)
            self.hold()
            self.emit("Deactivated", 1500, name=shortcut.TYPING_SHORTCUT)
            self.emit("Activated", 1700, name=shortcut.TYPING_SHORTCUT)
            self.hold()
            self.emit("Deactivated", 2200, name=shortcut.TYPING_SHORTCUT)
            self.assertEqual(len(self.calls(shortcut.capture)), 1)
            self.assertEqual(len(self.calls(shortcut.notify)), 1)
            self.tap(2400)
            self.tap(2550)
            self.open_request.assert_called_once()
        self.run_shortcuts(scenario)

    def test_shutdown_removes_a_pending_hold_and_releases_an_active_capture(self):
        for pending in (True, False):
            with self.subTest(pending=pending):
                def scenario():
                    self.emit("Activated", 1000, name=shortcut.TYPING_SHORTCUT)
                    if not pending:
                        self.hold()
                    self.stop()
                    self.assertFalse(self.timers)
                    if pending:
                        self.assertFalse(self.calls(shortcut.capture))
                    else:
                        (released, stopping, _playback), _thread = self.calls(shortcut.capture)[0]
                        self.assertTrue(released.is_set())
                        self.assertTrue(stopping.is_set())
                self.run_shortcuts(scenario)

        def paste_shutdown():
            self.emit("Activated", 1000, name=shortcut.TERMINAL_PASTE_SHORTCUT)
            (released, cancelled, stopping), _thread = self.calls(shortcut.capture_paste)[0]
            self.stop()
            self.assertTrue(released.is_set())
            self.assertTrue(stopping.is_set())
            self.assertFalse(cancelled.is_set())
        self.run_shortcuts(paste_shutdown)

    def test_keypad9_uses_processed_capture_and_ignores_another_shortcuts_release(self):
        def scenario():
            self.emit("Activated", 1000, name=shortcut.TYPING_SHORTCUT)
            self.hold()
            (released, _stopping, typed), _recording = self.calls(shortcut.capture)[0]
            self.assertIsInstance(typed, shortcut.Playback)
            self.emit("Deactivated", 1200)
            self.assertFalse(released.is_set())
            self.emit("Deactivated", 1500, name=shortcut.TYPING_SHORTCUT)
            self.assertTrue(released.is_set())
        self.run_shortcuts(scenario)

    def test_each_double_tap_opens_its_tab_and_submission_uses_the_other_tab(self):
        for binding, initial, final in (
            (shortcut.SHORTCUT, "linear", "typing"), (shortcut.TYPING_SHORTCUT, "typing", "linear")
        ):
            with self.subTest(initial=initial):
                def scenario():
                    other = shortcut.TYPING_SHORTCUT if binding == shortcut.SHORTCUT else shortcut.SHORTCUT
                    self.tap(1000, other)
                    self.tap(1150, binding)
                    self.open_request.assert_not_called()
                    self.tap(1300, binding)
                    start_tab, _token, submit, close = self.open_request.call_args.args
                    self.assertEqual(start_tab, initial)
                    self.tap(1450, other)
                    if other == shortcut.SHORTCUT:
                        self.present.assert_not_called()
                        self.tap(1600, other)
                    self.present.assert_called_once_with(final, None)
                    self.open_request.assert_called_once()
                    close()
                    submit(final, "Draft\n", (), "Relay" if final == "linear" else None)
                    if final == "typing":
                        args, _thread = self.calls(shortcut.submit_typing)[0]
                        self.assertEqual(args[2:], ("Draft\n", self.destination))
                    else:
                        args, _thread = self.calls(shortcut.submit_linear)[0]
                        self.assertEqual(args[2:], ("Draft\n", "Original editor", (), "Relay"))
                    self.assertFalse(self.calls(shortcut.capture))
                self.run_shortcuts(scenario)

    def test_num9_stops_replay_and_holding_that_press_does_not_record(self):
        def scenario():
            with patch.object(shortcut.Playback, "cancel", side_effect=[True, False]) as cancel:
                self.emit("Activated", 1000, name=shortcut.TYPING_SHORTCUT)
                self.emit("Activated", 1500, name=shortcut.TYPING_SHORTCUT)
                self.emit("Deactivated", 1600, name=shortcut.TYPING_SHORTCUT)
            cancel.assert_called_once()
            self.assertFalse(self.timers)
            self.assertFalse(self.calls(shortcut.capture))
        self.run_shortcuts(scenario)

    def test_num8_single_tap_toggles_and_double_tap_opens_playback_tab(self):
        def scenario():
            with patch.object(shortcut.ClipboardSpeech, "toggle") as toggle:
                # Single tap fires toggle once the double-tap timer expires.
                self.emit("Activated", 1000, name=shortcut.SPEAK_CLIPBOARD_SHORTCUT)
                self.emit("Deactivated", 1080, name=shortcut.SPEAK_CLIPBOARD_SHORTCUT)
                toggle.assert_not_called()
                self.assertEqual(len(self.timers), 1)
                self.hold()
                toggle.assert_called_once()
                self.open_request.assert_not_called()

                # Double-tap cancels the pending toggle and opens the Playback tab.
                self.emit("Activated", 2000, name=shortcut.SPEAK_CLIPBOARD_SHORTCUT)
                self.emit("Deactivated", 2060, name=shortcut.SPEAK_CLIPBOARD_SHORTCUT)
                self.emit("Activated", 2150, name=shortcut.SPEAK_CLIPBOARD_SHORTCUT, activation_token="play-tok")
                self.emit("Deactivated", 2210, name=shortcut.SPEAK_CLIPBOARD_SHORTCUT)
                self.assertFalse(self.timers)
                toggle.assert_called_once()
                self.open_request.assert_called_once()
                self.assertEqual(self.open_request.call_args.args[:2], ("playback", "play-tok"))
            self.assertFalse(self.calls(shortcut.capture))
        self.run_shortcuts(scenario)


class TypedDictationTests(unittest.TestCase):
    def setUp(self):
        shortcut._paste_shift_active = False
        self.addCleanup(setattr, shortcut, "_paste_shift_active", False)
        mute_patch = patch.object(shortcut, "start_audio_mute", side_effect=lambda: Mock())
        self.audio_mute_factory = mute_patch.start()
        self.addCleanup(mute_patch.stop)

    def test_linear_capture_submits_the_transcript_to_the_normal_request_queue(self):
        jobs, released, stopping = SimpleQueue(), Event(), Event()
        released.set()
        playback = Mock()
        with (patch.object(shortcut, "hex_command", side_effect=[
                {"capture": {"state": "idle"}}, {}, {"text": "Create the issue."}]) as command,
              patch.object(shortcut, "focused_title", return_value="Original window"),
              patch.object(shortcut, "progress_update") as progress):
            shortcut.capture(released, stopping, playback, linear_jobs=jobs)
        request = jobs.get_nowait()
        self.assertEqual((request.transcript, request.title), ("Create the issue.", "Original window"))
        progress.assert_called_once_with(request.issue_id, 1, 4, "Create the issue.", "active")
        self.assertEqual([call.args for call in command.call_args_list],
                         [("status",), ("dictation", "start", "--raw"), ("dictation", "stop", "--print")])
        playback.type.assert_not_called()

    def test_terminal_paste_sets_and_restores_paste_with_shift_after_idle_and_cancel(self):
        released, cancelled, stopping = Event(), Event(), Event()
        released.set()
        restorers = []

        def fake_thread(**kwargs):
            item = Mock()
            item.start.side_effect = lambda: restorers.append((kwargs["target"], kwargs["args"]))
            return item

        with (patch.object(shortcut, "PASTE_SHIFT_SETTLE_SECONDS", 0),
              patch.object(shortcut, "PASTE_SHIFT_POLL_SECONDS", 0),
              patch.object(shortcut, "Thread", side_effect=fake_thread),
              patch.object(shortcut, "hex_command", side_effect=[
                  {"capture": {"state": "idle"}},
                  {},
                  {},
                  {},
                  {"capture": {"state": "transcribing", "pending_jobs": 1}},
                  {"capture": {"state": "idle", "pending_jobs": 0}},
                  {},
              ]) as command):
            shortcut.capture_paste(released, cancelled, stopping, terminal=True)
            self.assertEqual(len(restorers), 1)
            target, args = restorers[0]
            target(*args)

        self.assertEqual([call.args for call in command.call_args_list], [
            ("status",),
            ("settings", "set", "paste_with_shift", "true"),
            ("dictation", "start"),
            ("dictation", "stop"),
            ("status",),
            ("status",),
            ("settings", "set", "paste_with_shift", "false"),
        ])
        self.assertFalse(shortcut._paste_shift_active)

        # Short-tap cancel clears paste_with_shift immediately after cancelling recording.
        released2, cancelled2 = Event(), Event()
        released2.set()
        with (patch.object(shortcut.Event, "wait", return_value=True),
              patch.object(shortcut, "hex_command", side_effect=[
                  {"capture": {"state": "idle"}},
                  {},
                  {},
                  {},
                  {},
              ]) as command):
            cancelled2.set()
            # Ensure initial check sees cancelled2 unset so dictation starts, then wait() sees cancelled2 set.
            cancelled2.clear()
            calls_seen = []

            def fake_cmd(*args, **_kwargs):
                calls_seen.append(args)
                if args == ("dictation", "start"):
                    cancelled2.set()
                if args == ("status",):
                    return {"capture": {"state": "idle"}}
                return {}

            command.side_effect = fake_cmd
            shortcut.capture_paste(released2, cancelled2, stopping, terminal=True)

        self.assertEqual(calls_seen, [
            ("status",),
            ("settings", "set", "paste_with_shift", "true"),
            ("dictation", "start"),
            ("dictation", "cancel"),
            ("settings", "set", "paste_with_shift", "false"),
        ])
        self.assertFalse(shortcut._paste_shift_active)

        # Plain paste resets leftover paste_with_shift and invalidates an older restorer generation.
        shortcut._paste_shift_active = True
        old_gen = shortcut._paste_shift_gen
        released3, cancelled3 = Event(), Event()
        released3.set()
        with patch.object(shortcut, "hex_command", side_effect=[
            {"capture": {"state": "idle"}},
            {},
            {},
            {},
        ]) as command:
            shortcut.capture_paste(released3, cancelled3, stopping, terminal=False)
            self.assertFalse(shortcut._paste_shift_active)
            self.assertNotEqual(shortcut._paste_shift_gen, old_gen)
            shortcut._restore_paste_with_shift(old_gen, stopping)
        self.assertEqual([call.args for call in command.call_args_list], [
            ("status",),
            ("settings", "set", "paste_with_shift", "false"),
            ("dictation", "start"),
            ("dictation", "stop"),
        ])

    def test_recordings_have_no_duration_cap_and_save_instead_of_cancelling_on_shutdown_or_error(self):
        self.assertFalse(hasattr(shortcut, "RECORDING_LIMIT_SECONDS"))

        # Long recording survives many wait iterations without a cap and transcribes on release.
        jobs, stopping = SimpleQueue(), Event()
        waits = iter([False] * 25 + [True])
        with (patch.object(shortcut, "hex_command", side_effect=[
                {"capture": {"state": "idle"}}, {}, {"text": "Long dictation."}]) as command,
              patch.object(shortcut, "focused_title", return_value="Window"),
              patch.object(shortcut, "progress_update")):
            shortcut.capture(Mock(wait=Mock(side_effect=lambda _t: next(waits))), stopping, Mock(), linear_jobs=jobs)
        self.assertEqual([call.args for call in command.call_args_list],
                         [("status",), ("dictation", "start", "--raw"), ("dictation", "stop", "--print")])
        self.assertEqual(command.call_args_list[2].kwargs["timeout"], shortcut.STOP_PRINT_TIMEOUT_SECONDS)
        self.assertEqual(jobs.get_nowait().transcript, "Long dictation.")

        # Service shutdown while recording saves via dictation stop (never cancel) in capture().
        stopping_cap = Event()
        def wait_then_stop(_t):
            stopping_cap.set()
            return False
        with (patch.object(shortcut, "hex_command", side_effect=[{"capture": {"state": "idle"}}, {}, {}]) as command,
              patch.object(shortcut, "focused_title", return_value="Window")):
            shortcut.capture(Mock(wait=Mock(side_effect=wait_then_stop)), stopping_cap, Mock(), linear_jobs=SimpleQueue())
        self.assertEqual([call.args for call in command.call_args_list],
                         [("status",), ("dictation", "start", "--raw"), ("dictation", "stop")])

        # Unexpected error while waiting in capture() saves via dictation stop (never cancel).
        with (patch.object(shortcut, "hex_command", side_effect=[{"capture": {"state": "idle"}}, {}, {}]) as command,
              patch.object(shortcut, "focused_title", return_value="Window"),
              patch.object(shortcut, "notify")):
            with self.assertRaises(RuntimeError):
                shortcut.capture(Mock(wait=Mock(side_effect=RuntimeError("boom"))), Event(), Mock(), linear_jobs=SimpleQueue())
        self.assertEqual([call.args for call in command.call_args_list],
                         [("status",), ("dictation", "start", "--raw"), ("dictation", "stop")])

        # Service shutdown during terminal paste saves via dictation stop (never cancel).
        stopping_paste, cancelled_paste = Event(), Event()
        def wait_then_stop_paste(_t):
            stopping_paste.set()
            return False
        with patch.object(shortcut, "hex_command", side_effect=[
            {"capture": {"state": "idle"}}, {}, {}, {},
        ]) as command:
            shortcut.capture_paste(
                Mock(wait=Mock(side_effect=wait_then_stop_paste)),
                cancelled_paste,
                stopping_paste,
                terminal=True,
            )
        self.assertEqual([call.args for call in command.call_args_list], [
            ("status",),
            ("settings", "set", "paste_with_shift", "true"),
            ("dictation", "start"),
            ("dictation", "stop"),
        ])

        # Unexpected error while waiting in capture_paste() saves via dictation stop (never cancel).
        shortcut._paste_shift_active = False
        with (patch.object(shortcut, "hex_command", side_effect=[{"capture": {"state": "idle"}}, {}, {}]) as command,
              patch.object(shortcut, "notify")):
            with self.assertRaises(RuntimeError):
                shortcut.capture_paste(
                    Mock(wait=Mock(side_effect=RuntimeError("boom"))),
                    Event(),
                    Event(),
                    terminal=False,
                )
        self.assertEqual([call.args for call in command.call_args_list],
                         [("status",), ("dictation", "start"), ("dictation", "stop")])

    def test_capture_types_the_processed_text_without_copying_or_filing_it(self):
        released, stopping = Event(), Event()
        released.set()
        text = "Processed café text.\nAnother line."
        playback, destination = Mock(), object()
        with (patch.object(shortcut, "hex_command", side_effect=[
                {"capture": {"state": "idle"}}, {}, {"text": text}]) as command,
              patch.object(shortcut, "capture_destination", return_value=destination)):
            shortcut.capture(released, stopping, playback)
        self.assertEqual([call.args for call in command.call_args_list],
                         [("status",), ("dictation", "start"), ("dictation", "stop", "--print")])
        playback.type.assert_called_once_with(text, destination, restore=False)

    def test_empty_dictation_does_not_open_a_typing_session(self):
        released = Event()
        released.set()
        playback = Mock()
        with (patch.object(shortcut, "hex_command", side_effect=[
                {"capture": {"state": "idle"}}, {}, {"text": ""}]),
              patch.object(shortcut, "capture_destination")):
            shortcut.capture(released, Event(), playback)
        playback.type.assert_not_called()

    def test_capture_paste_stops_to_paste_on_release_and_cancels_on_short_tap(self):
        released, cancelled, stopping = Event(), Event(), Event()
        released.set()
        with patch.object(shortcut, "hex_command", side_effect=[{"capture": {"state": "idle"}}, {}, {}]) as command:
            shortcut.capture_paste(released, cancelled, stopping)
        self.assertEqual([call.args for call in command.call_args_list],
                         [("status",), ("dictation", "start"), ("dictation", "stop")])

        released2, cancelled2 = Event(), Event()
        released2.set()
        cancelled2.set()
        with patch.object(shortcut, "hex_command", side_effect=[{"capture": {"state": "idle"}}]) as command:
            shortcut.capture_paste(released2, cancelled2, stopping)
        self.assertEqual([call.args for call in command.call_args_list], [("status",)])

    def test_hex_command_restarts_hex_service_once_on_control_version_mismatch(self):
        mismatch = Mock(returncode=1, stdout=json.dumps({
            "status": "error",
            "message": "this hex speaks control version 6, but the running Hex speaks 4; restart Hex",
        }))
        ready = Mock(returncode=0, stdout=json.dumps({"capture": {"state": "idle"}}))
        restarted = Mock(returncode=0, stdout="", stderr="")
        with patch.object(shortcut.subprocess, "run", side_effect=[mismatch, restarted, ready]) as run:
            status = shortcut.hex_command("status")
        self.assertEqual(status, {"capture": {"state": "idle"}})
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ["hex", "status", "--json"],
            ["systemctl", "--user", "restart", "hex.service"],
            ["hex", "status", "--json"],
        ])

    def test_hex_command_surfaces_mismatch_when_restart_fails_or_persists(self):
        mismatch = Mock(returncode=1, stdout=json.dumps({
            "status": "error",
            "message": "this hex speaks control version 6, but the running Hex speaks 4; restart Hex",
        }))
        failed_restart = Mock(returncode=1, stdout="", stderr="failed")
        with patch.object(shortcut.subprocess, "run", side_effect=[mismatch, failed_restart]):
            with self.assertRaisesRegex(shortcut.FilingError, "speaks control version 6"):
                shortcut.hex_command("status")
        ok_restart = Mock(returncode=0, stdout="", stderr="")
        with patch.object(shortcut.subprocess, "run", side_effect=[mismatch, ok_restart, mismatch]) as run:
            with self.assertRaisesRegex(shortcut.FilingError, "speaks control version 6"):
                shortcut.hex_command("status")
        self.assertEqual(run.call_count, 3)


class TypedRequestTests(unittest.TestCase):
    def test_progress_excerpt_compacts_whitespace_and_uses_one_ellipsis(self):
        self.assertEqual(shortcut.progress_excerpt(" \n Write a test. "), "Write a test.")
        self.assertEqual(shortcut.progress_excerpt("x" * 120), "x" * 120)
        self.assertEqual(shortcut.progress_excerpt("x" * 118 + "  café"), "x" * 118 + "…")

    def test_completion_keeps_all_results_in_progress_and_skips_desktop_notification(self):
        jobs, stopping = SimpleQueue(), Event()
        request = shortcut.Dictation("Create two issues", "Editor", "fixture-request")
        jobs.put(request)
        results = tuple({"title": f"KIAN-{i}", "message": f"Created issue {i}",
                         "url": f"https://linear.app/fixture/issue/KIAN-{i}"} for i in (1, 2))

        def file_one(*_args, **_kwargs):
            stopping.set()
            return SimpleNamespace(notifications=results, error=None, reply=None)

        with (patch.object(shortcut, "file_dictation", side_effect=file_one),
              patch.object(shortcut, "record_history") as history,
              patch.object(shortcut, "progress_update") as progress,
              patch.object(shortcut, "notify") as notify):
            shortcut.process_jobs(jobs, False, stopping)
        progress.assert_called_once_with(request.issue_id, 4, 4, "", "done", results=results)
        history.assert_called_once_with(request, results)
        notify.assert_not_called()

    def test_typed_text_uses_the_same_queue_without_touching_the_microphone(self):
        jobs = SimpleQueue()
        text = "Create two independent issues.\nKeep the café details.\n"
        with (patch.object(shortcut, "hex_command") as hex_command,
              patch.object(shortcut, "progress_update") as progress,
              patch.object(shortcut, "start_title_summary") as summarize):
            shortcut.submit_linear(jobs, Event(), text, "Project context", (), suggested_project="Clusterfork")
        request = jobs.get_nowait()
        self.assertEqual(request.transcript, text)
        self.assertEqual(request.title, "Project context")
        self.assertEqual(request.suggested_project, "Clusterfork")
        self.assertEqual(UUID(request.issue_id).version, 4)
        self.assertIsNone(request.session_id)
        progress.assert_called_once_with(request.issue_id, 1, 4,
                                         "Create two independent issues. Keep the café details.", "active")
        summarize.assert_called_once()
        self.assertEqual(summarize.call_args.args[:2], (request.issue_id, text))
        hex_command.assert_not_called()
        self.assertTrue(jobs.empty())

    def test_cancelling_empty_text_or_shutdown_never_queues_a_request(self):
        for text, stopped in (("", False), ("  \n", False), ("Do not send after shutdown", True)):
            with self.subTest(text=text, stopped=stopped):
                jobs, stopping = SimpleQueue(), Event()
                if stopped:
                    stopping.set()
                with patch.object(shortcut, "request_from_text") as prepare:
                    shortcut.submit_linear(jobs, stopping, text, None, ())
                self.assertTrue(jobs.empty())
                prepare.assert_not_called()

    def test_pasted_images_reach_the_queue_as_attach_requests(self):
        jobs = SimpleQueue()
        images = []
        for color in ("red", "blue"):
            data = BytesIO()
            Image.new("RGB", (2, 2), color).save(data, format="PNG")
            images.append(("image/png", data.getvalue()))
        text = "Create an issue with these two screenshots."
        with patch.object(shortcut, "start_title_summary"):
            shortcut.submit_linear(jobs, Event(), text, None, tuple(images))
        request = jobs.get_nowait()
        self.assertEqual(request.transcript, text)
        self.assertEqual(request.image_use, "attach")
        self.assertEqual(request.images, tuple(images))

    def test_corrupt_or_excessive_dialog_images_are_not_submitted(self):
        for images in ([('image/png', b'corrupt')], [('image/png', b'x')] * 7):
            with (self.subTest(images=len(images)), patch.object(shortcut.subprocess, "run",
                    return_value=CompletedProcess("dialog", 0, stdout=dialog_output("Use these images", images)))):
                with self.assertRaises(shortcut.FilingError):
                    shortcut.text_entry("Question", {})

    def test_pasting_an_image_into_a_reply_preserves_the_request_and_prior_context(self):
        jobs = SimpleQueue()
        data = BytesIO()
        Image.new("RGB", (2, 2), "red").save(data, format="PNG")
        image = ("image/png", data.getvalue())
        request = shortcut.Dictation("Original request", "Project", "fixture-request",
                                     answers=(("Which project?", "Clusterfork"),),
                                     images=(("image/png", b"original"),), session_id="ses_fixture")
        with patch.object(shortcut.subprocess, "run", side_effect=[
                CompletedProcess("notify-send", 0, stdout="reply\n"),
                CompletedProcess("dialog", 0, stdout=dialog_output("Use this screenshot too.", (image,))),
        ]):
            shortcut.offer_reply(jobs, request, shortcut.ReplyNeeded("What should it look like?"))
        result = jobs.get_nowait()
        self.assertEqual(result.issue_id, request.issue_id)
        self.assertEqual(result.session_id, request.session_id)
        self.assertEqual(result.transcript, request.transcript)
        self.assertEqual(result.answers, (*request.answers, ("What should it look like?", "Use this screenshot too.")))
        self.assertEqual(result.images, (*request.images, image))
        self.assertEqual(result.image_use, "attach")

    def test_image_only_reply_submits_images_without_empty_answer(self):
        jobs = SimpleQueue()
        data = BytesIO()
        Image.new("RGB", (2, 2), "green").save(data, format="PNG")
        image = ("image/png", data.getvalue())
        request = shortcut.Dictation("Original request", "Project", "fixture-request",
                                     answers=(("Which project?", "Clusterfork"),),
                                     session_id="ses_fixture")
        with patch.object(shortcut.subprocess, "run", side_effect=[
                CompletedProcess("notify-send", 0, stdout="reply\n"),
                CompletedProcess("dialog", 0, stdout=dialog_output("  \n", (image,))),
        ]):
            shortcut.offer_reply(jobs, request, shortcut.ReplyNeeded("Attach screenshot"))
        result = jobs.get_nowait()
        self.assertEqual(result.answers, request.answers)
        self.assertEqual(result.images, (image,))
        self.assertEqual(result.image_use, "attach")

    def test_notifications_group_by_desktop_entry_and_keep_quotes_literal(self):
        with patch.object(shortcut.subprocess, "run",
                          return_value=CompletedProcess("notify-send", 0, stdout="")) as run:
            shortcut.notify("Linear dictation", "Hex's \"quote\" & <b>bold</b>")
        command = run.call_args.args[0]
        self.assertIn(f"--hint=string:desktop-entry:{shortcut.APP}", command)
        self.assertEqual(command[-1], "Hex's \"quote\" &amp; &lt;b&gt;bold&lt;/b&gt;")

        jobs = SimpleQueue()
        request = shortcut.Dictation("It's broken", "Window", "fixture-request")
        with patch.object(shortcut.subprocess, "run",
                          return_value=CompletedProcess("notify-send", 0, stdout="")) as run:
            shortcut.offer_reply(jobs, request, shortcut.ReplyNeeded("What's next <tag>?"))
        reply_cmd = run.call_args.args[0]
        self.assertIn(f"--hint=string:desktop-entry:{shortcut.APP}", reply_cmd)
        self.assertEqual(reply_cmd[-1], "What's next &lt;tag&gt;?\n\nIt's broken")

    def test_cannot_queue_after_request_preparation_fails(self):
        jobs = SimpleQueue()
        with (patch.object(shortcut, "request_from_text", side_effect=ValueError),
              patch.object(shortcut, "notify") as notify):
            shortcut.submit_linear(jobs, Event(), "Valid draft", None, ())
        self.assertTrue(jobs.empty())
        notify.assert_called_once()

    def test_summarize_progress_title_uses_openrouter_and_fails_open(self):
        import http.client
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread

        # Short requests (<= 6 words) skip the model call completely.
        self.assertIsNone(shortcut.summarize_progress_title("Fix the dark mode scrollbar"))

        seen = []
        reply = {"status": 200, "body": {"choices": [{"message": {"content": '"Fix Symphony hard refresh tab."'}}]}}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                seen.append((self.path, self.headers.get("Authorization"), json.loads(self.rfile.read(length))))
                payload = json.dumps(reply["body"]).encode("utf-8")
                self.send_response(reply["status"])
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        server_thread = Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        long_text = "In Symphony when I hard refresh All repositories it jumps back to Tab Volume Booster."
        with (
            patch.object(shortcut, "_openrouter_connection",
                         side_effect=lambda timeout: http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=timeout)),
            patch.object(shortcut, "openrouter_api_key", return_value="sk-or-fixture"),
        ):
            title = shortcut.summarize_progress_title(long_text, timeout=3.0)
            self.assertEqual(title, "Fix Symphony hard refresh tab")
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][0], "/api/v1/chat/completions")
            self.assertEqual(seen[0][1], "Bearer sk-or-fixture")
            self.assertEqual(seen[0][2]["model"], "deepseek/deepseek-v4.1-flash")
            self.assertEqual(seen[0][2]["reasoning"], {"enabled": False})
            self.assertEqual(seen[0][2]["provider"], shortcut.TITLE_SUMMARY_PROVIDERS)
            # Non-200 fails open cleanly.
            reply["status"] = 500
            self.assertIsNone(shortcut.summarize_progress_title(long_text, timeout=3.0))
        # Missing API key skips connecting and fails open.
        with (
            patch.object(shortcut, "openrouter_api_key", return_value=""),
            patch.object(shortcut, "_openrouter_connection") as connect,
        ):
            self.assertIsNone(shortcut.summarize_progress_title(long_text, timeout=3.0))
            connect.assert_not_called()

    def test_start_title_summary_pushes_progress_title_async_when_active(self):
        long_text = "In Symphony when I hard refresh All repositories it jumps back to Tab Volume Booster."
        with (patch.object(shortcut, "summarize_progress_title", return_value="Fix Symphony hard refresh tab"),
              patch.object(shortcut, "progress_title") as push):
            thread = shortcut.start_title_summary("req-42", long_text, Event())
            self.assertIsNotNone(thread)
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
        push.assert_called_once_with("req-42", "Fix Symphony hard refresh tab")

        stopped = Event()
        stopped.set()
        with patch.object(shortcut, "progress_title") as push:
            self.assertIsNone(shortcut.start_title_summary("req-43", long_text, stopped))
        push.assert_not_called()


class AudioMuteTests(unittest.TestCase):
    def setUp(self):
        shortcut._audio_mute_gen = 0
        shortcut._audio_muted_by_us = False
        self.addCleanup(setattr, shortcut, "_audio_muted_by_us", False)

    SPEAKER_INSPECT = (
        '    device.api = "alsa"\n'
        '    device.form-factor = "internal"\n'
        '  * node.name = "alsa_output.pci-0000_00_1f.3.analog-stereo"\n'
    )

    def test_mutes_unmuted_sink_and_restores_once(self):
        calls = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            if cmd[:2] == ["wpctl", "inspect"]:
                return CompletedProcess(cmd, 0, stdout=self.SPEAKER_INSPECT, stderr="")
            if cmd[:2] == ["wpctl", "get-volume"]:
                return CompletedProcess(cmd, 0, stdout="Volume: 0.58\n", stderr="")
            return CompletedProcess(cmd, 0, stdout="", stderr="")

        with patch.object(shortcut.subprocess, "run", side_effect=fake_run):
            mute = shortcut.start_audio_mute()
            mute._thread.join(timeout=2)
            self.assertFalse(mute._thread.is_alive())
            mute.restore()
            mute.restore()

        self.assertEqual(calls, [
            ["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
            ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"],
            ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"],
        ])

    def test_bluetooth_and_headphone_sinks_are_left_unmuted(self):
        samples = (
            '    device.api = "bluez5"\n  * node.name = "bluez_output.41_42_63_B3_38_E9.1"\n',
            '    device.api = "alsa"\n    device.form-factor = "headset"\n',
            '    device.api = "alsa"\n    device.icon-name = "audio-headphones-usb"\n',
        )
        for inspect_out in samples:
            with self.subTest(inspect_out=inspect_out):
                calls = []

                def fake_run(cmd, **_kwargs):
                    calls.append(cmd)
                    return CompletedProcess(cmd, 0, stdout=inspect_out, stderr="")

                with patch.object(shortcut.subprocess, "run", side_effect=fake_run):
                    mute = shortcut.start_audio_mute()
                    mute._thread.join(timeout=2)
                    mute.restore()

                self.assertEqual(calls, [["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"]])
                self.assertFalse(shortcut._audio_muted_by_us)

    def test_already_muted_sink_is_left_alone(self):
        calls = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            if cmd[:2] == ["wpctl", "inspect"]:
                return CompletedProcess(cmd, 0, stdout=self.SPEAKER_INSPECT, stderr="")
            return CompletedProcess(cmd, 0, stdout="Volume: 0.58 [MUTED]\n", stderr="")

        with patch.object(shortcut.subprocess, "run", side_effect=fake_run):
            mute = shortcut.start_audio_mute()
            mute._thread.join(timeout=2)
            mute.restore()

        self.assertEqual(calls, [
            ["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
        ])

    def test_restore_before_mute_completes_prevents_stray_mute(self):
        entered = Event()
        release_probe = Event()
        calls = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            if cmd[:2] == ["wpctl", "inspect"]:
                return CompletedProcess(cmd, 0, stdout=self.SPEAKER_INSPECT, stderr="")
            if cmd[:2] == ["wpctl", "get-volume"]:
                entered.set()
                release_probe.wait(timeout=2)
                return CompletedProcess(cmd, 0, stdout="Volume: 0.58\n", stderr="")
            return CompletedProcess(cmd, 0, stdout="", stderr="")

        with patch.object(shortcut.subprocess, "run", side_effect=fake_run):
            mute = shortcut.start_audio_mute()
            self.assertTrue(entered.wait(timeout=2))
            mute.restore()
            release_probe.set()
            mute._thread.join(timeout=2)

        self.assertEqual(calls, [
            ["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
        ])

    def test_back_to_back_capture_supersedes_delayed_unmute(self):
        calls = []
        stopping = Event()

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            if cmd[:2] == ["wpctl", "inspect"]:
                return CompletedProcess(cmd, 0, stdout=self.SPEAKER_INSPECT, stderr="")
            if cmd[:2] == ["wpctl", "get-volume"]:
                return CompletedProcess(cmd, 0, stdout="Volume: 0.58\n", stderr="")
            return CompletedProcess(cmd, 0, stdout="", stderr="")

        with patch.object(shortcut.subprocess, "run", side_effect=fake_run):
            first = shortcut.start_audio_mute()
            first._thread.join(timeout=2)
            first.restore(delay=0.05, stopping=stopping)
            second = shortcut.start_audio_mute()
            self.assertIsNone(second._thread)
            stopping.set()
            # Give the first delayed timer thread time to observe superseding generation.
            import time
            time.sleep(0.05)
            self.assertTrue(shortcut._audio_muted_by_us)
            second.restore()

        self.assertEqual(calls, [
            ["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
            ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"],
            ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"],
        ])

    def test_missing_wpctl_fails_open(self):
        with patch.object(shortcut.subprocess, "run", side_effect=FileNotFoundError):
            mute = shortcut.start_audio_mute()
            mute._thread.join(timeout=2)
            mute.restore()

    def test_capture_paste_delays_unmute_on_release_and_restores_immediately_on_error(self):
        events = []

        def make_mute():
            events.append("mute-start")
            return SimpleNamespace(restore=lambda **kw: events.append(("mute-restore", kw.get("delay", 0.0))))

        def fake_hex(*args, **_kwargs):
            events.append(args)
            if args == ("status",):
                return {"capture": {"state": "idle"}}
            if args[:2] == ("dictation", "stop"):
                return {"text": ""}
            return {}

        released = Event()
        released.set()
        with (patch.object(shortcut, "start_audio_mute", side_effect=make_mute),
              patch.object(shortcut, "hex_command", side_effect=fake_hex)):
            shortcut.capture_paste(released, Event(), Event(), terminal=False)

        self.assertEqual(events[0], "mute-start")
        self.assertIn(("mute-restore", shortcut.AUDIO_UNMUTE_DELAY_SECONDS), events)
        self.assertNotIn(("mute-restore", 0.0), events)

        events.clear()
        with (patch.object(shortcut, "start_audio_mute", side_effect=make_mute),
              patch.object(shortcut, "hex_command", side_effect=shortcut.FilingError("busy")),
              patch.object(shortcut, "notify")):
            shortcut.capture_paste(Event(), Event(), Event(), terminal=False)
        self.assertEqual(events, ["mute-start", ("mute-restore", 0.0)])

    def test_capture_paste_guard_notifies_and_aborts_when_hex_stops_recording(self):
        statuses = iter([
            {"capture": {"state": "idle"}},
            {"capture": {"state": "recording"}},
            {"capture": {"state": "transcribing"}},
        ])
        calls = []
        restores = []

        def fake_hex(*args, **_kwargs):
            calls.append(args)
            if args == ("status",):
                return next(statuses)
            return {}

        fake_mute = SimpleNamespace(restore=lambda **kw: restores.append(kw.get("delay", 0.0)))
        with (patch.object(shortcut, "CAPTURE_GUARD_POLL_SECONDS", 0.0),
              patch.object(shortcut, "start_audio_mute", return_value=fake_mute),
              patch.object(shortcut, "hex_command", side_effect=fake_hex),
              patch.object(shortcut, "notify") as fake_notify,
              patch.object(shortcut.Event, "wait", return_value=False)):
            shortcut.capture_paste(Event(), Event(), Event(), terminal=False)

        self.assertEqual(calls, [("status",), ("dictation", "start"), ("status",), ("status",)])
        self.assertIn(0.0, restores)
        fake_notify.assert_called_once()
        self.assertEqual(fake_notify.call_args.kwargs.get("urgent"), True)
        self.assertIn("transcribing", fake_notify.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
