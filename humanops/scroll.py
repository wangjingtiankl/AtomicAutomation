"""Human-like scrolling: single-detent (±120) hardware-faithful pulses with
exponentially decelerating flick inertia, occasional re-read back-scroll,
and pure ``plan_scroll`` generator."""

import time

from . import _persona
from ._backend import scroll as _scroll
from ._random import chance, lognormal, spread
from .plan import ActionStep, run_plan


def plan_scroll(pixels, *, direction="down", px_per_notch=100,
                content_density=1.0):
    """Pure generator returning ``ActionStep`` items for a human scroll."""
    sign = 1 if direction == "down" else -1
    remaining = float(pixels) * spread(0.88, 1.02)
    orienting = True
    steps = []
    while remaining > 0:
        band = (60, 160) if orienting else (120, 350)
        flick_px = min(remaining, spread(*band))
        orienting = False
        notches = max(1, round(flick_px / px_per_notch))
        remaining -= flick_px

        base_dt = spread(0.016, 0.024)
        for k in range(notches):
            dt = 0.0
            if k < notches - 1:
                decel = 1.0 + (k / max(1, notches - 1)) * spread(1.4, 2.4)
                dt = base_dt * decel * spread(0.85, 1.15)
            steps.append(ActionStep("scroll", (-sign,), delay_after=dt))

        settle = lognormal(
            0.28 * _persona.tempo() * max(0.5, content_density),
            0.5,
            minimum=0.08,
        )
        steps.append(ActionStep("noop", delay_after=settle))

    if direction == "down" and chance(0.15):
        for _ in range(2):
            steps.append(ActionStep(
                "scroll", (1,),
                delay_after=lognormal(0.055, 0.4, minimum=0.022),
            ))
    return steps


def human_scroll(pixels, *, direction="down", px_per_notch=100,
                 content_density=1.0):
    """Scroll roughly *pixels* worth of content."""
    steps = plan_scroll(
        pixels, direction=direction, px_per_notch=px_per_notch,
        content_density=content_density,
    )
    run_plan(steps, sleep_fn=time.sleep)
