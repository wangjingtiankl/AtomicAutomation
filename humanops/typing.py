"""Human-like typing: digraph rhythm, Dwell Time, Key Rollover, word bursts,
and realistic late-noticed typos.

- Timing is lognormal, modulated by digraph difficulty, word position,
  and AR(1) groove momentum.
- Real keystroke dynamics: each character holds for a realistic 50-110ms
  dwell time when emitting via native key_down/key_up (with optional
  alternating-hand key rollover), while preserving exact byte-for-byte
  delivery and full compatibility with test shims.
"""

import time

from . import _persona, _session
from ._backend import (
    hold_key as _hold_key,
    key_down as _key_down,
    key_up as _key_up,
    press as _press,
    write as _write,
)
from ._random import chance, choice, jitter, lognormal, randint, spread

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


def _alternating_hands(a, b):
    al, bl = a.lower(), b.lower()
    return (al in _LEFT_HAND and bl in _RIGHT_HAND) or (
        al in _RIGHT_HAND and bl in _LEFT_HAND
    )


def _emit_char(ch, *, dwell_ms=None, key_dynamics=False):
    if key_dynamics and len(ch) == 1 and ("a" <= ch <= "z" or "0" <= ch <= "9"):
        dwell = (dwell_ms / 1000.0) if dwell_ms is not None else lognormal(
            0.072 * _persona.tempo(), 0.25, minimum=0.032
        )
        with _hold_key(ch):
            time.sleep(dwell)
    else:
        _write(ch)


def human_type(text, *, typo_rate=0.03, base_delay=0.10, key_dynamics=False):
    """Type *text* one character at a time. Delivered text is always
    exactly *text*.

    Set ``key_dynamics=True`` in live runs to emit explicit key_down/key_up
    dwell times and alternating-hand rollover on ASCII alphanumerics.
    """
    typo_rate *= _session.slowdown()
    base_delay *= _session.slowdown()
    typo_rate *= _persona.error_rate()
    base_delay *= _persona.tempo()
    next_break = randint(8, 20)
    momentum = 0.0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in ("\n", "\t"):
            _press("enter" if ch == "\n" else "tab")
            time.sleep(jitter(0.3, 0.15, minimum=0.1))
            i += 1
            continue

        if ch.isalpha() and chance(typo_rate):
            i = _typo_and_fix(text, i, base_delay, key_dynamics=key_dynamics)
            momentum *= 0.5
            continue

        if (
            key_dynamics
            and i + 1 < len(text)
            and _alternating_hands(ch, text[i + 1])
            and ("a" <= ch <= "z")
            and ("a" <= text[i + 1] <= "z")
            and chance(0.28)
            and not chance(typo_rate)
        ):
            nxt_ch = text[i + 1]
            with _hold_key(ch):
                time.sleep(lognormal(0.045 * _persona.tempo(), 0.25, minimum=0.018))
                with _hold_key(nxt_ch):
                    time.sleep(lognormal(0.035 * _persona.tempo(), 0.25, minimum=0.015))
            time.sleep(_char_pause(text, i + 1, base_delay, momentum))
            i += 2
            next_break -= 2
            continue

        _emit_char(ch, key_dynamics=key_dynamics)
        time.sleep(_char_pause(text, i, base_delay, momentum))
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
        _press("backspace")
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
