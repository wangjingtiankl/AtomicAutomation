"""Human-like typing through a Chinese IME.

Supports ``key_dynamics=True`` (realistic dwell times), QWERTY neighbor typos,
sensitive input redaction, dimensionless lognormal sigma, and session fatigue.
"""

import time

from . import _persona, _session
from ._backend import press as _press, write as _write
from ._context import current_context
from ._random import chance, choice, jitter, lognormal, spread
from .typing import _NEIGHBORS, _emit_char, _press_with_dwell


def human_type_ime(pinyin, *, typo_rate=0.04, base_delay=0.085,
                   alt_candidate_rate=0.12, key_dynamics=False, redact=False):
    """Type a pinyin string such as ``"ni hao"`` or ``"jintian tianqi hen hao"``."""
    with current_context().redacted(redact):
        typo_rate *= _persona.error_rate() * _session.slowdown()
        base_delay *= _persona.tempo() * _session.slowdown()
        esc_rate = min(0.1, 0.02 * _persona.error_rate())

        syllables = pinyin.split()
        if not syllables:
            return
        for si, syllable in enumerate(syllables):
            _type_pinyin(
                syllable, typo_rate=typo_rate, base_delay=base_delay,
                key_dynamics=key_dynamics,
            )
            time.sleep(jitter(0.06, 0.03, minimum=0.02))

            if chance(esc_rate):
                _press_with_dwell("esc", key_dynamics=key_dynamics)
                time.sleep(lognormal(0.4, 0.5, minimum=0.15))
                _type_pinyin(
                    syllable, typo_rate=typo_rate, base_delay=base_delay,
                    key_dynamics=key_dynamics,
                )
                time.sleep(jitter(0.06, 0.03, minimum=0.02))

            last = si == len(syllables) - 1
            if last or chance(0.25):
                rank = 1 if chance(1 - alt_candidate_rate) else (
                    2 if chance(0.8) else 3)
                if chance(0.5):
                    time.sleep(spread(0.12, 0.45) * (1.0 if rank == 1 else 1.5))
                _press_with_dwell("space" if rank == 1 else str(rank), key_dynamics=key_dynamics)
                if rank > 1:
                    time.sleep(spread(0.05, 0.15))
                time.sleep(jitter(0.18, 0.08, minimum=0.08))


def hanzi_to_pinyin(text):
    """Convert Chinese text to space-separated pinyin (requires pypinyin)."""
    from pypinyin import lazy_pinyin

    return " ".join(lazy_pinyin(text))


def _type_pinyin(syllable, *, typo_rate, base_delay, key_dynamics=False):
    for ch in syllable:
        if chance(typo_rate):
            neighbors = _NEIGHBORS.get(ch.lower(), "asdfghjkl")
            wrong = choice(neighbors)
            if wrong != ch:
                _emit_char(wrong, key_dynamics=key_dynamics)
                time.sleep(lognormal(0.15, 0.4, minimum=0.05))
                _press_with_dwell("backspace", key_dynamics=key_dynamics)
                time.sleep(lognormal(0.1, 0.4, minimum=0.04))
        _emit_char(ch, key_dynamics=key_dynamics)
        time.sleep(lognormal(base_delay, 0.35, minimum=0.02))
