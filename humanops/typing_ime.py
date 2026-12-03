"""Human-like typing through a Chinese IME.

The IME must already be active in the target field. We type pinyin
syllables with a fast buffer rhythm, scan the candidate list before
committing, occasionally pick a non-first candidate, and rarely
Esc-clear a syllable that "doesn't look right" and retype it.

Note: what actually lands in the field is whatever the IME's candidate
list holds for the chosen rank — the committed hanzi is the IME's
business, ours is the rhythm.
"""

import time

from . import _persona, _random
from ._backend import press as _press, write as _write
from ._random import chance, jitter, lognormal, rng, spread


def human_type_ime(pinyin, *, typo_rate=0.04, base_delay=0.085,
                   alt_candidate_rate=0.12):
    """Type a pinyin string such as ``"ni hao"`` or ``"jintian tianqi hen hao"``.

    Per syllable: fast letter entry (IME buffer typing is quicker and
    more even than prose), the occasional pinyin slip caught right away,
    a rare Esc-clear-and-retype when the buffer feels wrong, then
    phrase-level commits — after a candidate-scan pause, mostly space
    for the first candidate but ``alt_candidate_rate`` of commits pick
    the 2nd/3rd candidate via digit keys (real users don't always take
    the first suggestion).
    """
    typo_rate *= _persona.error_rate()
    base_delay *= _persona.tempo()
    esc_rate = min(0.1, 0.02 * _persona.error_rate())

    syllables = pinyin.split()
    if not syllables:
        return
    for si, syllable in enumerate(syllables):
        _type_pinyin(syllable, typo_rate=typo_rate, base_delay=base_delay)
        time.sleep(jitter(0.06, 0.03, minimum=0.02))

        if chance(esc_rate):
            # "that doesn't look right" — clear the buffer, retype
            _press("esc")
            time.sleep(lognormal(0.4, 0.5, minimum=0.15))
            _type_pinyin(syllable, typo_rate=typo_rate, base_delay=base_delay)
            time.sleep(jitter(0.06, 0.03, minimum=0.02))

        last = si == len(syllables) - 1
        if last or chance(0.25):          # usually commit the whole phrase
            rank = 1 if chance(1 - alt_candidate_rate) else (
                2 if chance(0.8) else 3)
            if chance(0.5):
                # eye-scan the list; lower ranks get scanned longer
                time.sleep(spread(0.12, 0.45) * (1.0 if rank == 1 else 1.5))
            _press("space" if rank == 1 else str(rank))
            if rank > 1:
                time.sleep(spread(0.05, 0.15))
            time.sleep(jitter(0.18, 0.08, minimum=0.08))


def hanzi_to_pinyin(text):
    """Convert Chinese text to space-separated pinyin. Requires
    ``pip install pypinyin``."""
    from pypinyin import lazy_pinyin

    return " ".join(lazy_pinyin(text))


def _type_pinyin(syllable, *, typo_rate, base_delay):
    for ch in syllable:
        if chance(typo_rate):
            wrong = rng.choice("asdfghjkl")
            if wrong != ch:
                _write(wrong)
                time.sleep(lognormal(0.15, 0.4, minimum=0.05))
                _press("backspace")
                time.sleep(lognormal(0.1, 0.4, minimum=0.04))
        _write(ch)
        time.sleep(lognormal(base_delay, base_delay * 0.4, minimum=0.02))
