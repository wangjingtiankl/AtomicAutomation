"""Human-like scrolling: flicks with inertia, pauses, occasional back-scroll."""

import time

from . import _persona, _random
from ._backend import scroll as _scroll
from ._random import chance, lognormal, spread


def human_scroll(pixels, *, direction="down", px_per_notch=100):
    """Scroll roughly *pixels* worth of content — never exactly.

    Emulates a wheel/trackpad reader: a small orienting flick first,
    then fuller flicks whose notches fire near-instantaneously inside
    the burst and taper off like inertia, lognormal settle pauses while
    the eye catches up, a stop position within ~±10% of the request,
    and — reading downward — an occasional small back-scroll ("wait,
    what did that say?").

    px_per_notch is calibrated against real Chrome (~100px measured;
    the notch itself is only ~90px of requested pixels after the
    ±12% spread). Quantization to whole notches costs up to ±1 notch.
    """
    sign = 1 if direction == "down" else -1  # positive = down for callers
    remaining = float(pixels) * spread(0.88, 1.02)
    orienting = True
    while remaining > 0:
        band = (60, 160) if orienting else (120, 350)
        flick_px = min(remaining, spread(*band))
        orienting = False
        notches = max(1, round(flick_px / px_per_notch))
        remaining -= flick_px

        for n in _notch_sequence(notches):
            _scroll(-sign * n)
            time.sleep(spread(0.012, 0.035))  # inside a flick: near-instant
        time.sleep(lognormal(0.28 * _persona.tempo(), 0.5, minimum=0.08))

    if direction == "down" and chance(0.15):
        for _ in range(2):
            _scroll(1)  # small re-read back-scroll
            time.sleep(lognormal(0.05, 0.4, minimum=0.02))


def _notch_sequence(n):
    """Split *n* notches into a tapering burst: big first, then smaller."""
    seq = []
    while n > 0:
        take = max(1, min(n, round(n * spread(0.4, 0.8))))
        seq.append(take)
        n -= take
    return seq
