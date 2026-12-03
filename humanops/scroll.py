"""Human-like scrolling: single-detent (±120) hardware-faithful pulses with
exponentially decelerating flick inertia and occasional re-read back-scroll."""

import time

from . import _persona
from ._backend import scroll as _scroll
from ._random import chance, lognormal, spread


def human_scroll(pixels, *, direction="down", px_per_notch=100,
                 content_density=1.0):
    """Scroll roughly *pixels* worth of content.

    Emits single-notch (±1) hardware-faithful wheel events whose inter-detent
    intervals decelerate smoothly within each flick (matching real mechanical
    scroll wheels rather than multi-notch jumps). *content_density* (1.0 =
    normal, >1.0 = text-heavy page) scales the reading settle pause.
    """
    sign = 1 if direction == "down" else -1
    remaining = float(pixels) * spread(0.88, 1.02)
    orienting = True
    while remaining > 0:
        band = (60, 160) if orienting else (120, 350)
        flick_px = min(remaining, spread(*band))
        orienting = False
        notches = max(1, round(flick_px / px_per_notch))
        remaining -= flick_px

        base_dt = spread(0.016, 0.024)
        for k in range(notches):
            _scroll(-sign)
            if k < notches - 1:
                decel = 1.0 + (k / max(1, notches - 1)) * spread(1.4, 2.4)
                time.sleep(base_dt * decel * spread(0.85, 1.15))

        settle = lognormal(
            0.28 * _persona.tempo() * max(0.5, content_density),
            0.5,
            minimum=0.08,
        )
        time.sleep(settle)

    if direction == "down" and chance(0.15):
        for _ in range(2):
            _scroll(1)
            time.sleep(lognormal(0.055, 0.4, minimum=0.022))
