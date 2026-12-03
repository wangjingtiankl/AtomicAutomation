"""Human-paced waiting and searching.

Real people don't poll at fixed intervals: they check often at first,
back off as they wait, and fidget when it drags. And they don't teleport
to a control that isn't where they expected — they sweep the area.
"""

import time

from ._backend import move_to as _move_to, position as _position
from ._random import chance, spread
from .mouse import human_move_to, nudge


def human_wait_for(predicate, *, max_seconds=30, fidget_after=5.0):
    """Block until *predicate()* is truthy.

    Patience curve: first checks come 150-300ms apart, the interval then
    stretches up to ~2s. Past *fidget_after* seconds there's an occasional
    tiny cursor twitch. Raises TimeoutError if *max_seconds* elapses.
    """
    interval = spread(0.15, 0.3)
    waited = 0.0
    while waited < max_seconds:
        if predicate():
            return True
        time.sleep(interval)
        waited += interval
        interval = min(interval * spread(1.3, 1.8), 2.0)
        if waited > fidget_after and chance(0.15):
            nudge(spread(-15, 15), spread(-10, 10))
    raise TimeoutError(f"condition not met within {max_seconds}s")


def human_find(locate, *, approx=None, sweeps=3):
    """Find a target via *locate() -> (x, y) | None*, with human sweep.

    Checks first; if the target isn't there, drifts toward *approx* (the
    general area where it was expected) and sweeps around it a few times
    before re-checking. Returns the coordinates or None after *sweeps*.
    """
    pos = locate()
    if pos:
        return pos
    if approx:
        human_move_to(*approx)
        time.sleep(spread(0.15, 0.35))
    for _ in range(sweeps):
        if approx:
            human_move_to(approx[0] + spread(-70, 70), approx[1] + spread(-50, 50))
        time.sleep(spread(0.2, 0.5))
        pos = locate()
        if pos:
            return pos
    return None
