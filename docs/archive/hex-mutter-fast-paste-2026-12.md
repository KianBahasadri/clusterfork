# Hex Mutter fast-paste experiment (Dec 2026)

Measured 2026-12-11 on GNOME Wayland (Mutter, Hex `3.8.0`, `parakeet_unified_en`
on RTX 4060 Vulkan, `labs.faster_live_text = false`). This experiment is
deferred rather than shipped; current shortcut behavior lives in
[Hex dictation](../hex.md#typing).

## Hypothesis

On GNOME Wayland, Hex's `LinuxPaster` (`src/linux/paste.rs`) spawns `wl-copy`
(~25 ms), sleeps a hardcoded `PORTAL_CLIPBOARD_SETTLE = 150 ms`, and sends
`Ctrl+[Shift+]V` over the XDG `RemoteDesktop` portal (~179 ms total). Bypassing
`LinuxPaster` with `hex dictation stop --print`, `wl-copy`, a 15 ms settle, and
direct `Clutter.VirtualInputDevice` key injection through the already-loaded
`hex-focus@clusterfork` GNOME Shell extension should cut ~110 ms off paste
latency without adding a logout/login reload.

## Live A/B results (`KP_7` fast paste vs. `KP_*` Hex paste)

Thirteen back-to-back terminal dictations (`Ctrl+Shift+V`) alternating a
temporary `KP_7` (`KP_Home`) binding against production `KP_*` (`2545`–`2557`,
all `source="stream"`). Zero stale-clipboard pastes occurred on `KP_7`.

| Run | Key | Release tail | Parakeet decode | Paste | Total |
|---:|---|---:|---:|---:|---:|
| 1 | `KP_7` (fast) | 256 ms | 171 ms | 49 ms | 484 ms |
| 2 | `KP_7` (fast) | 229 ms | 188 ms | 53 ms | 482 ms |
| 3 | `KP_*` (Hex) | 238 ms | 361 ms | 187 ms | 795 ms |
| 4 | `KP_7` (fast) | 275 ms | 271 ms | 79 ms | 638 ms |
| 5 | `KP_7` (fast) | 277 ms | 237 ms | 87 ms | 614 ms |
| 6 | `KP_*` (Hex) | 278 ms | 231 ms | 177 ms | 701 ms |
| 7 | `KP_7` (fast) | 378 ms | 422 ms | 69 ms | 887 ms |
| 8 | `KP_*` (Hex) | 278 ms | 205 ms | 182 ms | 680 ms |
| 9 | `KP_7` (fast) | 305 ms | 216 ms | 78 ms | 616 ms |
| 10 | `KP_*` (Hex) | 235 ms | 360 ms | 180 ms | 789 ms |
| 11 | `KP_7` (fast) | 237 ms | 331 ms | 79 ms | 664 ms |
| 12 | `KP_*` (Hex) | 271 ms | 243 ms | 170 ms | 697 ms |
| 13 | `KP_7` (fast) | 288 ms | 252 ms | 67 ms | 628 ms |

- **`KP_*` (Hex, n=5):** mean paste **179 ms** (170–187 ms), mean total **732 ms** (680–795 ms).
- **`KP_7` (Mutter fast paste, n=8):** mean paste **70 ms** (49–87 ms), mean total **627 ms** (482–887 ms), **~109 ms faster paste**.

## Why it was deferred (and when to stack it)

- On its own, the ~110 ms paste win is largely masked by ±200 ms of natural
  `tail + decode` variance (e.g., Run 7 had a 69 ms paste yet took 887 ms total
  because `tail` was 378 ms and `decode` was 422 ms).
- `hex dictation stop --print` records History entries as `kind: "printed"`,
  which skips Hex's `Ctrl+Alt+V` (*Paste last*) and is ignored by
  `hex/vocabulary_review.py` unless its filter is updated.
- **Stacking trigger:** Worth revisiting if future Hex releases or model
  changes cut `POST_RELEASE_TAIL` (200 ms) and decode latency below ~250 ms, so
  stacking a ~110–140 ms paste win brings total release-to-paste under ~300 ms.
  Adding an in-Mutter `St.Clipboard.get_default().set_text(...)` method to
  `hex/gnome/hex-focus@clusterfork/extension.js` would shave the remaining
  ~25–30 ms of `wl-copy` (and eliminate the `paste_with_shift` polling thread
  in `hex/linear_shortcut.py`), at the cost of one GNOME logout/login to reload
  the extension.

## Verified prototype snippet

Runs inside `hex/linear_shortcut.py` after `hex dictation stop --print` returns
`text`, using the existing `bridge("Get" | "Key" | "End")` calls in
`hex/typing_replay.py`:

```python
from typing_replay import CONTROL, SHIFT, TypingError, bridge

def _fast_paste_mutter(text, *, shift=True, settle_seconds=0.015):
    subprocess.run(
        ["wl-copy", "--type", "text/plain;charset=utf-8"],
        input=text.encode("utf-8"),
        check=True,
        timeout=3,
    )
    if settle_seconds > 0:
        time.sleep(settle_seconds)
    seq, rev, _pid, _title = bridge("Get")
    if not seq:
        raise TypingError("No focused window for fast paste.")
    try:
        keys = [(CONTROL, True)]
        if shift:
            keys.append((SHIFT, True))
        keys.extend([(0x0076, True), (0x0076, False)])
        if shift:
            keys.append((SHIFT, False))
        keys.append((CONTROL, False))
        for sym, down in keys:
            if not bridge("Key", "(uuub)", seq, rev, sym, down)[0]:
                raise TypingError("Mutter rejected fast-paste key event.")
    finally:
        try:
            bridge("End")
        except Exception:
            pass
```
