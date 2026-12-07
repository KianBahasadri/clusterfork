"""BioCadence v0.1.0 typing features, model and planner adapted for Hex.

Copyright (c) 2026 Luc Duguay. See BIOCADENCE-LICENSE.
Source: https://github.com/lucduguaysita/biocadence/tree/8661059179324315f34765969c3d30f54cc0aa55
"""

from collections import defaultdict
from dataclasses import dataclass
from math import exp, log
from random import Random
from statistics import fmean, median, pstdev


BACKSPACE = "Key.backspace"
LEFT = "Key.left"
RIGHT = "Key.right"
SEPARATOR = "\x1f"
MIN_SAMPLES = 4
CONTEXTS = ("mid", "word", "clause", "sentence")
MAX_FLIGHT = 12.0
SENTENCE_ENDERS = ".!?\n"
CLAUSE_ENDERS = ",;:"
SPECIAL = {
    " ": "space",
    "\n": "enter",
    "\t": "tab",
    BACKSPACE: "backspace",
    LEFT: "left",
    RIGHT: "right",
}
NAV_KEYS = frozenset((LEFT, RIGHT))
SHIFTED_PUNCT = frozenset('~!@#$%^&*()_+{}|:"<>?')
LEGACY_CLASS_MAP = {"upper": "letter", "shift_punct": "punct"}
COMMON_WORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "in", "on", "at", "to", "for",
    "of", "with", "by", "as", "is", "are", "was", "were", "be", "been", "it",
    "its", "this", "that", "these", "those", "i", "you", "he", "she", "we",
    "they", "me", "him", "her", "us", "them", "my", "your", "our", "not", "no",
    "so", "do", "did", "has", "have", "had", "can", "will", "just", "from",
    "up", "out",
})
REWORDINGS = {
    "important": ("critical", "key"),
    "because": ("since",),
    "however": ("although",),
    "different": ("separate", "distinct"),
    "example": ("instance",),
    "change": ("update", "adjust"),
    "problem": ("issue",),
    "create": ("build", "make"),
    "improve": ("refine",),
    "often": ("usually",),
    "quickly": ("fast",),
    "several": ("a few", "many"),
    "before": ("prior to",),
    "walked": ("headed", "went"),
    "watched": ("looked",),
    "stopped": ("paused",),
    "early": ("first",),
    "small": ("little",),
    "large": ("big",),
    "need": ("want",),
    "use": ("try", "apply"),
    "show": ("display",),
    "check": ("verify",),
    "start": ("begin",),
    "keep": ("leave",),
    "clear": ("obvious", "plain"),
    "simple": ("basic", "easy"),
    "also": ("plus",),
    "still": ("yet",),
    "around": ("near",),
    "across": ("through",),
    "morning": ("dawn",),
    "window": ("glass",),
    "garden": ("yard",),
    "table": ("desk",),
    "bring": ("take",),
    "count": ("check",),
}
NEIGHBORS = {
    "q": "wa", "w": "qeas", "e": "wrsd", "r": "etdf", "t": "rygf",
    "y": "tuhg", "u": "yijh", "i": "uokj", "o": "iplk", "p": "ol",
    "a": "qwsz", "s": "awedxz", "d": "serfcx", "f": "drtgvc", "g": "ftyhbv",
    "h": "gyujnb", "j": "huikmn", "k": "jiolm", "l": "kop", "z": "asx",
    "x": "zsdc", "c": "xdfv", "v": "cfgb", "b": "vghn", "n": "bhjm", "m": "njk",
}


def boundary(history):
    if not history:
        return "start"
    last = history[-1]
    previous = history[-2] if last == " " and len(history) > 1 else last
    if previous in SENTENCE_ENDERS:
        return "sentence"
    if previous in CLAUSE_ENDERS:
        return "clause"
    return "word" if last == " " else "mid"


def is_shifted(key):
    return isinstance(key, str) and len(key) == 1 and (key.isupper() or key in SHIFTED_PUNCT)


def key_class(key):
    if key is None:
        return "^"
    if key in SPECIAL:
        return SPECIAL[key]
    if key.isalpha():
        return "upper" if key.isupper() else "letter"
    if key.isdigit():
        return "digit"
    if key in SHIFTED_PUNCT:
        return "shift_punct"
    return "punct"


def distribution(values, default=None):
    logs = [log(value) for value in values]
    if not logs:
        return default
    sigma = pstdev(logs) if len(logs) > 1 else 0.20
    return [fmean(logs), max(sigma, 0.001), len(logs)]


def timing_buckets(observations, default):
    exact, classes, all_values = defaultdict(list), defaultdict(list), []
    for keys, value in observations:
        exact[SEPARATOR.join(key or "^" for key in keys)].append(value)
        classes[SEPARATOR.join(map(key_class, keys))].append(value)
        all_values.append(value)
    # Keep fitted statistics only. Rare keys and pairs back off to their class.
    return {
        "exact": {key: distribution(values) for key, values in exact.items() if len(values) >= MIN_SAMPLES},
        "classes": {key: distribution(values) for key, values in classes.items() if len(values) >= MIN_SAMPLES},
        "global": distribution(all_values, default),
    }


def fit(strokes):
    """Fit dwell, press-to-press flight, context pauses and correction runs."""
    dwell, flights, runs, history = [], [], [], []
    last_press, backspaces, characters = None, 0, 0
    for key, press, release in strokes:
        if release > press:
            dwell.append(((key,), release - press))
        if last_press is not None and 0 < press - last_press <= MAX_FLIGHT:
            flights.append(((history[-1] if history else None, key), boundary(history), press - last_press))
        last_press = press
        if key == BACKSPACE:
            backspaces += 1
            if history:
                history.pop()
            continue
        if backspaces:
            runs.append(backspaces)
            backspaces = 0
        history.append(key)
        characters += 1
    if backspaces:
        runs.append(backspaces)

    mid = sorted(value for _, context, value in flights if context == "mid")
    fence = 0.40
    if len(mid) >= 5:
        index = (len(mid) - 1) * 0.95
        lower = int(index)
        fence = mid[lower] + (mid[min(lower + 1, len(mid) - 1)] - mid[lower]) * (index - lower)
    fluent = [(keys, value) for keys, _, value in flights if value <= fence]
    base = median(value for _, value in fluent) if fluent else 0.13
    paused = [max(value - base, 0.001) for _, _, value in flights if value > fence]
    pause = {}
    for context in CONTEXTS:
        observed = [value for _, where, value in flights if where == context]
        extras = [max(value - base, 0.001) for value in observed if value > fence]
        probability = (len(extras) + 0.5) / (len(observed) + 1) if observed else 0
        pause[context] = [probability, distribution(extras) if len(extras) >= MIN_SAMPLES else None]
    return {
        "dwell": timing_buckets(dwell, [log(0.09), 0.3, 0]),
        "flight": timing_buckets(fluent, [log(0.13), 0.3, 0]),
        "pause": pause,
        "pause_global": distribution(paused, [log(0.4), 0.5, 0]),
        "correction": [min(len(runs) / max(characters, 1), 0.25), fmean(runs) if runs else 1.0],
    }


DEFAULT = fit(())
DEFAULT["pause"] = {"mid": [0.025, None], "word": [0.22, None], "clause": [0.55, None], "sentence": [0.82, None]}
DEFAULT["correction"] = [0.012, 1.0]


def lognormal(random, parameters, limits):
    mean, sigma, _ = parameters
    return exp(max(log(limits[0]), min(log(limits[1]), random.gauss(mean, sigma))))


def _has_specific_bucket(bucket_map, keys):
    pair = SEPARATOR.join(key or "^" for key in keys)
    classes = SEPARATOR.join(map(key_class, keys))
    return pair in bucket_map["exact"] or classes in bucket_map["classes"]


def sample(model, random, keys, limits):
    pair = SEPARATOR.join(key or "^" for key in keys)
    raw_classes = [key_class(key) for key in keys]
    classes = SEPARATOR.join(raw_classes)
    legacy = SEPARATOR.join(LEGACY_CLASS_MAP.get(cls, cls) for cls in raw_classes)
    parameters = (
        model["exact"].get(pair)
        or model["classes"].get(classes)
        or model["classes"].get(legacy)
        or model["global"]
    )
    return lognormal(random, parameters, limits)


def special_motor_delay(previous, key, flight_model, random):
    """Extra motor/chord latency for shifted keys, symbols, and off-home punctuation."""
    if _has_specific_bucket(flight_model, (previous, key)):
        return 0.0
    cls = key_class(key)
    delay = 0.0
    if cls == "shift_punct":
        delay += lognormal(random, [log(0.115), 0.28, 0], (0.050, 0.30))
        if not is_shifted(previous):
            delay += 0.030
    elif cls == "punct":
        delay += lognormal(random, [log(0.058), 0.28, 0], (0.022, 0.20))
    elif cls == "upper" and not is_shifted(previous):
        delay += lognormal(random, [log(0.052), 0.25, 0], (0.022, 0.16))
    elif cls == "digit":
        delay += lognormal(random, [log(0.045), 0.25, 0], (0.018, 0.15))
    if is_shifted(previous) and not is_shifted(key):
        delay += lognormal(random, [log(0.028), 0.25, 0], (0.010, 0.09))
    return delay


def _trailing_word(history):
    chars = []
    for ch in reversed(history):
        if ch.isalpha() or ch in "'-":
            chars.append(ch)
        else:
            break
    chars.reverse()
    return "".join(chars)


def _leading_word(text):
    chars = []
    for ch in text:
        if ch.isalpha() or ch in "'-":
            chars.append(ch)
        else:
            break
    return "".join(chars)


def semantic_pause_scale(context, history, upcoming_text):
    """Weight pause probability and duration by natural semantic boundaries."""
    if context == "sentence":
        if history and history[-1] in " \n":
            return 1.25, 1.20
        return 0.85, 0.85
    if context == "clause":
        if history and history[-1] == " ":
            return 1.15, 1.05
        return 0.45, 0.75
    if context == "word":
        next_token = _leading_word(upcoming_text)
        first = upcoming_text[:1]
        if first in '(["\'' or len(next_token) >= 8 or "-" in next_token:
            return 1.45, 1.15
        if next_token.lower() in COMMON_WORDS and len(next_token) <= 4:
            return 0.35, 0.72
        return 0.95, 1.0
    if context == "mid":
        prefix_word = _trailing_word(history)
        rest_word = _leading_word(upcoming_text)
        full_word = prefix_word + rest_word
        if (
            len(full_word) <= 5
            or full_word.lower() in COMMON_WORDS
            or len(prefix_word) < 2
            or len(rest_word) < 2
        ):
            return 0.0, 1.0
        if (
            (history and history[-1] == "-")
            or (len(full_word) >= 8 and 2 <= len(prefix_word) <= 5)
            or (upcoming_text[:1].isupper() and history and history[-1].islower())
        ):
            return 0.85, 1.0
        return 0.20, 0.85
    return 1.0, 1.0


def unicode_entry(key):
    """Characters entered through the keyboard's Unicode input sequence."""
    return key not in (BACKSPACE, LEFT, RIGHT, "\n", "\t") and (not key.isascii() or not key.isprintable())


def _match_case(word, replacement):
    if word.isupper() and len(word) > 1:
        return replacement.upper()
    if word[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def _word_end(text, start):
    end = start
    while end < len(text) and text[end].isascii() and text[end].isalpha():
        end += 1
    return end


def _is_word_start(text, index):
    if index >= len(text) or not (text[index].isascii() and text[index].isalpha()):
        return False
    return index == 0 or not text[index - 1].isalpha()


def _find_backtrack_trigger(text, start):
    """Find a clause/sentence/paragraph trigger 25-130 pure-ASCII chars ahead."""
    if start >= len(text):
        return None
    limit = min(len(text), start + 130)
    span = text[start:limit]
    if not all(ch.isascii() and ch != "\t" for ch in span):
        # Clamp right before any non-ASCII or tab character.
        safe_end = start
        while safe_end < limit and text[safe_end].isascii() and text[safe_end] != "\t":
            safe_end += 1
        limit = safe_end
    if limit - start < 25:
        return None
    has_sentence_break = False
    for pos in range(start, limit):
        if text[pos] in SENTENCE_ENDERS:
            has_sentence_break = True
        if has_sentence_break and pos - start >= 25 and text[pos] in " .,;!?\n":
            trigger = pos + 1
            if trigger <= limit and all(ch.isascii() and ch != "\t" for ch in text[start:trigger]):
                return trigger
    return None


@dataclass(frozen=True)
class KeyEvent:
    time: float
    key: str
    pressed: bool


@dataclass
class _PendingBacktrack:
    anchor_buf_index: int
    draft_len: int
    final_text: str
    trigger_index: int


def plan(text, model, random=None, *, profile="thoughts", focus_breaks=False):
    """Build timed key transitions, including overlapped keys, rewording, and backtracking."""
    random = random or Random()
    events, held_until = [], {}
    buffer, cursor = [], 0
    down = last_up = 0.0
    chance, mean_run = model["correction"]
    last_emitted = None
    next_break_at = random.uniform(180, 320) if focus_breaks else None

    if chance == 0:
        reword_rate = 0.0
        backtrack_rate = 0.0
    else:
        reword_rate = model.get("reword_rate", 0.065 if profile == "thoughts" else 0.012)
        backtrack_rate = model.get("backtrack_rate", 0.35 if profile == "thoughts" else 0.06)

    def emit(key, upcoming="", *, allow_pauses=True):
        nonlocal down, last_up, cursor, last_emitted, next_break_at
        history = buffer[:cursor]
        if events:
            if key in NAV_KEYS:
                if last_emitted == key:
                    gap = lognormal(random, [log(0.036), 0.22, 0], (0.022, 0.075))
                else:
                    gap = lognormal(random, [log(0.18), 0.25, 0], (0.10, 0.35))
            else:
                previous = history[-1] if history else None
                gap = sample(model["flight"], random, (previous, key), (0.010, 2.0))
                if key != BACKSPACE:
                    gap += special_motor_delay(previous, key, model["flight"], random)
                if allow_pauses and key != BACKSPACE:
                    context = boundary(history)
                    probability, parameters = model["pause"].get(context, (0, None))
                    prob_scale, dur_scale = semantic_pause_scale(context, history, upcoming)
                    effective_prob = min(0.98, probability * prob_scale)
                    if effective_prob > 0 and random.random() < effective_prob:
                        pause_gap = lognormal(random, parameters or model["pause_global"], (0.05, 12.0))
                        gap += pause_gap * dur_scale
                    # Macro paragraph pause after newline.
                    if history and history[-1] == "\n":
                        mean_para = 2.4 if profile == "thoughts" else 1.2
                        gap += lognormal(random, [log(mean_para), 0.30, 0], (0.8, 6.0))
                    # Periodic focus-break pause at sentence/paragraph boundaries.
                    if (
                        focus_breaks
                        and next_break_at is not None
                        and len(buffer) >= next_break_at
                        and context == "sentence"
                        and history
                        and history[-1] in " \n"
                    ):
                        gap += lognormal(random, [log(6.0), 0.30, 0], (3.8, 11.5))
                        next_break_at = len(buffer) + random.uniform(200, 360)
            down += gap

        # Rollover is safe for distinct unshifted letters. A shifted key,
        # correction, navigation key, Unicode sequence or repeat waits for earlier releases.
        if events and not (key in NEIGHBORS and events[-1].key in NEIGHBORS):
            down = max(down, last_up + 0.002)
        down = max(down, held_until.get(key, -1) + 0.002)

        if key in NAV_KEYS:
            if last_emitted == key:
                duration = lognormal(random, [log(0.021), 0.20, 0], (0.014, 0.030))
            else:
                duration = lognormal(random, [log(0.030), 0.20, 0], (0.020, 0.045))
        else:
            duration = sample(model["dwell"], random, (key,), (0.012, 0.22))
            if not _has_specific_bucket(model["dwell"], (key,)):
                cls = key_class(key)
                if cls == "shift_punct":
                    duration = min(0.24, duration * 1.18)
                elif cls in ("punct", "upper"):
                    duration = min(0.24, duration * 1.10)

        up = down + (max(duration, 0.18) if unicode_entry(key) else duration)
        events.extend((KeyEvent(down, key, True), KeyEvent(up, key, False)))
        held_until[key] = up
        last_up = max(last_up, up)
        last_emitted = key
        if key == BACKSPACE:
            del buffer[cursor - 1]
            cursor -= 1
        elif key == LEFT:
            cursor -= 1
        elif key == RIGHT:
            cursor += 1
        else:
            buffer.insert(cursor, key)
            cursor += 1

    def resolve_backtrack(pending):
        nonlocal down
        down += random.uniform(0.45, 0.95)
        target_cursor = pending.anchor_buf_index + pending.draft_len
        steps_left = cursor - target_cursor
        for _ in range(steps_left):
            emit(LEFT, allow_pauses=False)
        down += random.uniform(0.12, 0.28)
        for _ in range(pending.draft_len):
            emit(BACKSPACE, allow_pauses=False)
        for offset, ch in enumerate(pending.final_text):
            emit(ch, pending.final_text[offset:], allow_pauses=False)
        down += random.uniform(0.15, 0.32)
        steps_right = len(buffer) - cursor
        for _ in range(steps_right):
            emit(RIGHT, allow_pauses=False)

    reword_cooldown_until = 0
    backtrack_cooldown_until = 0
    pending_backtrack = None
    index = 0

    while index < len(text):
        if pending_backtrack is not None and index >= pending_backtrack.trigger_index:
            resolve_backtrack(pending_backtrack)
            pending_backtrack = None
            backtrack_cooldown_until = index + (140 if profile == "thoughts" else 280)

        # Check word-level non-linear behaviors at word boundaries when at end of buffer.
        if cursor == len(buffer) and _is_word_start(text, index):
            word_end = _word_end(text, index)
            word = text[index:word_end]
            lower = word.lower()

            # 1) Schedule an earlier-sentence / paragraph backtrack revision.
            if (
                pending_backtrack is None
                and backtrack_rate > 0
                and index >= backtrack_cooldown_until
                and len(word) >= 4
                and (lower in REWORDINGS or (4 <= len(word) <= 9 and text[word_end:word_end + 1] == " "))
            ):
                trigger = _find_backtrack_trigger(text, word_end)
                if trigger is not None and random.random() < backtrack_rate:
                    if lower in REWORDINGS:
                        draft = _match_case(word, random.choice(REWORDINGS[lower]))
                        anchor = len(buffer)
                        for off, ch in enumerate(draft):
                            emit(ch, draft[off:])
                        pending_backtrack = _PendingBacktrack(
                            anchor_buf_index=anchor,
                            draft_len=len(draft),
                            final_text=word,
                            trigger_index=trigger,
                        )
                        index = word_end
                        continue
                    elif text[word_end:word_end + 1] == " ":
                        pending_backtrack = _PendingBacktrack(
                            anchor_buf_index=len(buffer),
                            draft_len=0,
                            final_text=word + " ",
                            trigger_index=trigger,
                        )
                        index = word_end + 1
                        continue

            # 2) Inline phrase/word rewording (beyond 1-6 char neighbor typos).
            if (
                reword_rate > 0
                and index >= reword_cooldown_until
                and (lower in REWORDINGS or len(word) >= 7)
                and random.random() < reword_rate
            ):
                if lower in REWORDINGS:
                    draft = _match_case(word, random.choice(REWORDINGS[lower]))
                else:
                    # Plausible false-start prefix + alternative ending (5-8 chars).
                    prefix_len = min(len(word) - 2, random.randint(4, 6))
                    alt_suffix = random.choice(("ing", "ed", "er", "ly"))
                    draft = word[:prefix_len] + alt_suffix
                    if draft == word:
                        draft = word[:prefix_len] + "ed"
                if random.random() < 0.5 and text[word_end:word_end + 1] == " ":
                    draft += " "
                for off, ch in enumerate(draft):
                    emit(ch, draft[off:])
                down += random.uniform(0.28, 0.65)
                for _ in draft:
                    emit(BACKSPACE, allow_pauses=False)
                down += random.uniform(0.10, 0.25)
                for off, ch in enumerate(word):
                    emit(ch, text[index + off:], allow_pauses=(off == 0))
                reword_cooldown_until = index + len(word) + (45 if profile == "thoughts" else 120)
                index = word_end
                continue

        key = text[index]
        if not key.isascii() or key.lower() not in NEIGHBORS or random.random() >= chance:
            emit(key, text[index:])
            index += 1
            continue

        # BioCadence's Poisson run of letters, ending in a neighboring key.
        remaining = exp(-(mean_run - 1))
        draw, run = random.random(), 1
        while run < 6 and draw > remaining:
            draw *= random.random()
            run += 1
        chunk = text[index:index + run]
        while chunk[-1].lower() not in NEIGHBORS or not chunk.isalpha() or not chunk.isascii():
            chunk = chunk[:-1]
        last = chunk[-1]
        wrong = random.choice(NEIGHBORS[last.lower()])
        typo_chunk = chunk[:-1] + (wrong.upper() if last.isupper() else wrong)
        for off, ch in enumerate(typo_chunk):
            emit(ch, typo_chunk[off:])
        down += 0.15
        for _ in chunk:
            emit(BACKSPACE, allow_pauses=False)
        for off, ch in enumerate(chunk):
            emit(ch, text[index + off:], allow_pauses=False)
        index += len(chunk)

    if pending_backtrack is not None:
        resolve_backtrack(pending_backtrack)

    assert "".join(buffer) == text and cursor == len(buffer), "BioCadence plan diverged from target text"
    return sorted(events, key=lambda event: event.time)
