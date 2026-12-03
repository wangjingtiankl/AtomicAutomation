"""Human-like typing: digraph rhythm, word bursts, realistic mistakes.

Timing is lognormal (like real inter-key intervals), modulated by
digraph difficulty and word position — fast rolling bursts mid-word,
slower word starts. Mistakes match how fingers actually fail: adjacent
substitution, letter transposition, doubling, and — crucially — they
are often noticed *late*, after 1-2 more characters, and fixed with a
multi-backspace rewind.
"""

import time

from . import _persona, _random, _session
from ._backend import key_down as _key_down, key_up as _key_up, press as _press, write as _write
from ._random import chance, jitter, lognormal, rng, spread

# QWERTY neighbours — where fingers slip when mistyping.
_NEIGHBORS = {
    "q": "wa", "w": "qeas", "e": "wrsd", "r": "etdf", "t": "ryfg", "y": "tugh",
    "u": "yihj", "i": "uojk", "o": "ipkl", "p": "ol",
    "a": "qszx", "s": "awdzx", "d": "sefcx", "f": "drgvc", "g": "fthvb",
    "h": "gyjbn", "j": "hukmn", "k": "jilm", "l": "kop",
    "z": "asx", "x": "zsdc", "c": "xdfv", "v": "cfgb", "b": "vghn",
    "n": "bhjm", "m": "njk",
}

# frequent English bigrams roll off fast; same-finger/awkward pairs lag
_FAST_DIGRAPHS = {"th", "he", "in", "er", "an", "re", "on", "ti", "en", "es"}
_SLOW_DIGRAPHS = {"we", "lo", "po", "ju", "yp", "bq", "uq"}


def human_type(text, *, typo_rate=0.03, base_delay=0.10):
    """Type *text* one character at a time. Delivered text is always
    exactly *text*.

    typo_rate is per-eligible-character and scales up with session
    fatigue; base_delay is the median inter-key interval.
    """
    typo_rate *= _session.slowdown()
    base_delay *= _session.slowdown()
    typo_rate *= _persona.error_rate()
    base_delay *= _persona.tempo()
    next_break = rng.randint(8, 20)  # read-ahead pause lands every so often
    momentum = 0.0                   # "getting into a groove" autocorrelation
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in ("\n", "\t"):
            _press("enter" if ch == "\n" else "tab")
            time.sleep(jitter(0.3, 0.15, minimum=0.1))
            i += 1
            continue

        if ch.isalpha() and chance(typo_rate):
            i = _typo_and_fix(text, i, base_delay)
            momentum *= 0.5
            continue

        _write(ch)
        time.sleep(_char_pause(text, i, base_delay, momentum))
        momentum = max(-0.3, min(0.3, momentum * 0.92 + rng.gauss(0, 0.06)))
        next_break -= 1
        if next_break <= 0:
            time.sleep(spread(0.3, 1.2))  # glance at the source, read ahead
            momentum *= 0.5
            next_break = rng.randint(8, 20)
        i += 1


def human_press_hold(key, seconds=None, *, taps_after=None):
    """Hold a key down (e.g. backspace to clear a chunk of text), then
    finish with a few deliberate single taps — the way people actually
    delete a sentence instead of tapping backspace 40 times."""
    if seconds is None:
        seconds = spread(0.4, 1.6)
    _key_down(key)
    time.sleep(seconds)
    _key_up(key)
    time.sleep(jitter(0.15, 0.06, minimum=0.06))
    if taps_after is None:
        taps_after = rng.randint(1, 4)
    for _ in range(taps_after):
        if chance(0.7):
            _press(key)
            time.sleep(jitter(0.12, 0.05, minimum=0.05))


def _typo_and_fix(text, i, base_delay):
    """Emit a realistic mistake at position *i*, notice it (sometimes
    late), rewind with backspaces, and retype correctly. Returns the
    index typing should continue from."""
    ch = text[i]
    transpose_ok = i + 1 < len(text) and text[i + 1].isalpha()
    modes = ["neighbor", "neighbor", "transposition", "doubling"]
    if ch.lower() not in _NEIGHBORS:
        modes = ["transposition", "doubling", "doubling"]
    if not transpose_ok:
        modes = [m for m in modes if m != "transposition"] or ["doubling"]
    mode = rng.choice(modes)

    if mode == "neighbor":
        wrong = rng.choice(_NEIGHBORS[ch.lower()])
        wrong = wrong.upper() if ch.isupper() else wrong
        wrong_seq, consumed, nxt = [wrong], [ch], i + 1
    elif mode == "transposition":
        wrong_seq, consumed, nxt = [text[i + 1], ch], [ch, text[i + 1]], i + 2
    else:  # doubling — the same key fires twice
        wrong_seq, consumed, nxt = [ch, ch], [ch], i + 1

    for c in wrong_seq:
        _write(c)
        time.sleep(lognormal(base_delay, 0.35, minimum=0.02))

    # late notice: the mistake isn't seen until 1-2 more chars are in
    extra = ""
    if chance(0.35):
        k = min(rng.randint(1, 2), len(text) - nxt)
        extra = text[nxt:nxt + k]
        for c in extra:
            _write(c)
            time.sleep(lognormal(base_delay, 0.35, minimum=0.02))

    time.sleep(lognormal(0.3, 0.4, minimum=0.1))  # "wait, that's not right"

    for _ in range(len(wrong_seq) + len(extra)):
        _press("backspace")
        time.sleep(spread(0.07, 0.15))
    time.sleep(jitter(0.1, 0.04, minimum=0.04))

    for c in "".join(consumed) + extra:
        _write(c)
        time.sleep(lognormal(base_delay, 0.35, minimum=0.02))
    # the retype above already re-emitted the "extra" chars, so resuming
    # position must skip past them too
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
        d *= 1.2          # the first letter of a word is the slowest
    elif prev.isalpha():
        d *= 0.9          # mid-word: rolling burst
    if ch in ".,!?;:":
        d += spread(0.15, 0.5)   # thinking after punctuation
    elif ch == " ":
        d += spread(0.0, 0.12)
    if ch.isupper() or ch.isdigit():
        d *= spread(1.1, 1.4)    # less-rehearsed keys are slower
    return d * (1.0 - momentum)  # grooves: fast streaks roll, slumps drag
