"""Human-like typing: digraph rhythm, full-ASCII Dwell Time & Shift chords,
alternating-hand Key Rollover, word bursts, realistic late-noticed typos,
sensitive input redaction, and pure ``plan_type`` generator."""

import time

from . import _persona, _session
from ._backend import (
    hold_key as _hold_key,
    key_down as _key_down,
    key_up as _key_up,
    press as _press,
    write as _write,
)
from ._context import current_context
from ._random import chance, choice, jitter, lognormal, randint, spread
from .plan import ActionStep

_NEIGHBORS = {
    "q": "wa", "w": "qeas", "e": "wrsd", "r": "etdf", "t": "ryfg", "y": "tugh",
    "u": "yihj", "i": "uojk", "o": "ipkl", "p": "ol",
    "a": "qszx", "s": "awdzx", "d": "sefcx", "f": "drgvc", "g": "fthvb",
    "h": "gyjbn", "j": "hukmn", "k": "jilm", "l": "kop",
    "z": "asx", "x": "zsdc", "c": "xdfv", "v": "cfgb", "b": "vghn",
    "n": "bhjm", "m": "njk",
}

_LEFT_HAND = set("qwertasdfgzxcvb12345")
_RIGHT_HAND = set("yuiophjklnm67890")

_FAST_DIGRAPHS = {"th", "he", "in", "er", "an", "re", "on", "ti", "en", "es"}
_SLOW_DIGRAPHS = {"we", "lo", "po", "ju", "yp", "bq", "uq"}

# US-QWERTY shifted symbols -> base physical key
_SHIFT_MAP = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5",
    "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
    "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\",
    ":": ";", '"': "'", "<": ",", ">": ".", "?": "/", "~": "`",
}
_DIRECT_PUNCT = set(" ;=,-./`[\\]'")


def _alternating_hands(a, b):
    al, bl = a.lower(), b.lower()
    return (al in _LEFT_HAND and bl in _RIGHT_HAND) or (
        al in _RIGHT_HAND and bl in _LEFT_HAND
    )


def _physical_key(ch):
    """Map an ASCII character to ``(key_name, needs_shift)`` or ``(None, False)``."""
    if len(ch) != 1:
        return (None, False)
    if ch == " ":
        return ("space", False)
    if "a" <= ch <= "z" or "0" <= ch <= "9":
        return (ch, False)
    if "A" <= ch <= "Z":
        return (ch.lower(), True)
    if ch in _DIRECT_PUNCT:
        return (ch, False)
    if ch in _SHIFT_MAP:
        return (_SHIFT_MAP[ch], True)
    return (None, False)


def _sample_dwell(ch=None):
    base = 0.068 if ch == " " else 0.074
    return lognormal(base * _persona.tempo(), 0.25, minimum=0.032)


def _press_with_dwell(key, *, key_dynamics=False):
    if key_dynamics:
        with _hold_key(key):
            time.sleep(_sample_dwell(key))
    else:
        _press(key)


def _emit_char(ch, *, dwell_ms=None, key_dynamics=False):
    if not key_dynamics:
        _write(ch)
        return
    phys, needs_shift = _physical_key(ch)
    if phys is None:
        _write(ch)
        return
    dwell = (dwell_ms / 1000.0) if dwell_ms is not None else _sample_dwell(ch)
    if needs_shift:
        with _hold_key("shift"):
            time.sleep(lognormal(0.032 * _persona.tempo(), 0.25, minimum=0.015))
            with _hold_key(phys):
                time.sleep(dwell)
            time.sleep(lognormal(0.025 * _persona.tempo(), 0.25, minimum=0.010))
    else:
        with _hold_key(phys):
            time.sleep(dwell)


def plan_type(text, *, typo_rate=0.03, base_delay=0.10, key_dynamics=True):
    """Pure generator producing ``ActionStep`` sequence for typing *text*."""
    typo_rate *= _session.slowdown() * _persona.error_rate()
    base_delay *= _session.slowdown() * _persona.tempo()
    steps = []
    next_break = randint(8, 20)
    momentum = 0.0
    for i, ch in enumerate(text):
        if ch in ("\n", "\t"):
            k = "enter" if ch == "\n" else "tab"
            if key_dynamics:
                steps.append(ActionStep("key_down", (k,), delay_after=_sample_dwell(k)))
                steps.append(ActionStep("key_up", (k,), delay_after=jitter(0.3, 0.15, minimum=0.1)))
            else:
                steps.append(ActionStep("press", (k,), delay_after=jitter(0.3, 0.15, minimum=0.1)))
            continue
        phys, needs_shift = _physical_key(ch) if key_dynamics else (None, False)
        pause = _char_pause(text, i, base_delay, momentum)
        if phys is not None:
            dwell = _sample_dwell(ch)
            if needs_shift:
                steps.append(ActionStep("key_down", ("shift",), delay_after=lognormal(0.032 * _persona.tempo(), 0.25, minimum=0.015)))
                steps.append(ActionStep("key_down", (phys,), delay_after=dwell))
                steps.append(ActionStep("key_up", (phys,), delay_after=lognormal(0.025 * _persona.tempo(), 0.25, minimum=0.010)))
                steps.append(ActionStep("key_up", ("shift",), delay_after=pause))
            else:
                steps.append(ActionStep("key_down", (phys,), delay_after=dwell))
                steps.append(ActionStep("key_up", (phys,), delay_after=pause))
        else:
            steps.append(ActionStep("write", (ch,), delay_after=pause))
        momentum = max(-0.3, min(0.3, momentum * 0.92 + jitter(0.0, 0.06)))
        next_break -= 1
        if next_break <= 0:
            steps.append(ActionStep("noop", delay_after=spread(0.3, 1.2)))
            momentum *= 0.5
            next_break = randint(8, 20)
    return steps


def human_type(text, *, typo_rate=0.03, base_delay=0.10, key_dynamics=False,
               redact=False):
    """Type *text* one character at a time. Delivered text is always exact.

    Set ``key_dynamics=True`` to emit realistic dwell times across all ASCII
    keys (letters, digits, space, punctuation, Shift chords, Enter/Tab) plus
    alternating-hand rollover. Set ``redact=True`` for passwords/secrets so
    plaintext is never written into traces or logs.
    """
    with current_context().redacted(redact):
        eff_typo = typo_rate * _session.slowdown() * _persona.error_rate()
        eff_delay = base_delay * _session.slowdown() * _persona.tempo()
        next_break = randint(8, 20)
        momentum = 0.0
        i = 0
        while i < len(text):
            ch = text[i]
            if ch in ("\n", "\t"):
                _press_with_dwell("enter" if ch == "\n" else "tab", key_dynamics=key_dynamics)
                time.sleep(jitter(0.3, 0.15, minimum=0.1))
                i += 1
                continue

            if ch.isalpha() and chance(eff_typo):
                i = _typo_and_fix(text, i, eff_delay, key_dynamics=key_dynamics)
                momentum *= 0.5
                continue

            if (
                key_dynamics
                and i + 1 < len(text)
                and _alternating_hands(ch, text[i + 1])
                and ("a" <= ch <= "z")
                and ("a" <= text[i + 1] <= "z")
                and chance(0.28)
                and not chance(eff_typo)
            ):
                nxt_ch = text[i + 1]
                with _hold_key(ch):
                    time.sleep(lognormal(0.045 * _persona.tempo(), 0.25, minimum=0.018))
                    with _hold_key(nxt_ch):
                        time.sleep(lognormal(0.035 * _persona.tempo(), 0.25, minimum=0.015))
                time.sleep(_char_pause(text, i + 1, eff_delay, momentum))
                i += 2
                next_break -= 2
                continue

            _emit_char(ch, key_dynamics=key_dynamics)
            time.sleep(_char_pause(text, i, eff_delay, momentum))
            momentum = max(-0.3, min(0.3, momentum * 0.92 + jitter(0.0, 0.06)))
            next_break -= 1
            if next_break <= 0:
                time.sleep(spread(0.3, 1.2))
                momentum *= 0.5
                next_break = randint(8, 20)
            i += 1


def human_press_hold(key, seconds=None, *, taps_after=None):
    """Hold a key down safely, then finish with a few deliberate single taps."""
    if seconds is None:
        seconds = spread(0.4, 1.6)
    with _hold_key(key):
        time.sleep(seconds)
    time.sleep(jitter(0.15, 0.06, minimum=0.06))
    if taps_after is None:
        taps_after = randint(1, 4)
    for _ in range(taps_after):
        if chance(0.7):
            _press(key)
            time.sleep(jitter(0.12, 0.05, minimum=0.05))


def _typo_and_fix(text, i, base_delay, *, key_dynamics=False):
    ch = text[i]
    transpose_ok = i + 1 < len(text) and text[i + 1].isalpha()
    modes = ["neighbor", "neighbor", "transposition", "doubling"]
    if ch.lower() not in _NEIGHBORS:
        modes = ["transposition", "doubling", "doubling"]
    if not transpose_ok:
        modes = [m for m in modes if m != "transposition"] or ["doubling"]
    mode = choice(modes)

    if mode == "neighbor":
        wrong = choice(_NEIGHBORS[ch.lower()])
        wrong = wrong.upper() if ch.isupper() else wrong
        wrong_seq, consumed, nxt = [wrong], [ch], i + 1
    elif mode == "transposition":
        wrong_seq, consumed, nxt = [text[i + 1], ch], [ch, text[i + 1]], i + 2
    else:
        wrong_seq, consumed, nxt = [ch, ch], [ch], i + 1

    for c in wrong_seq:
        _emit_char(c, key_dynamics=key_dynamics)
        time.sleep(lognormal(base_delay, 0.35, minimum=0.02))

    extra = ""
    if chance(0.35):
        k = min(randint(1, 2), len(text) - nxt)
        extra = text[nxt:nxt + k]
        for c in extra:
            _emit_char(c, key_dynamics=key_dynamics)
            time.sleep(lognormal(base_delay, 0.35, minimum=0.02))

    time.sleep(lognormal(0.3, 0.4, minimum=0.1))

    for _ in range(len(wrong_seq) + len(extra)):
        _press_with_dwell("backspace", key_dynamics=key_dynamics)
        time.sleep(spread(0.07, 0.15))
    time.sleep(jitter(0.1, 0.04, minimum=0.04))

    for c in "".join(consumed) + extra:
        _emit_char(c, key_dynamics=key_dynamics)
        time.sleep(lognormal(base_delay, 0.35, minimum=0.02))
    return nxt + len(extra)


def _char_pause(text, i, base_delay, momentum=0.0):
    ch = text[i]
    prev = text[i - 1] if i > 0 else " "
    d = lognormal(base_delay, 0.35, minimum=0.02)
    pair = (prev + ch).lower()
    if pair in _FAST_DIGRAPHS:
        d *= 0.75
    elif pair in _SLOW_DIGRAPHS:
        d *= 1.5
    if prev == " ":
        d *= 1.2
    elif prev.isalpha():
        d *= 0.9
    if ch in ".,!?;:":
        d += spread(0.15, 0.5)
    elif ch == " ":
        d += spread(0.0, 0.12)
    if ch.isupper() or ch.isdigit():
        d *= spread(1.1, 1.4)
    return d * (1.0 - momentum)
