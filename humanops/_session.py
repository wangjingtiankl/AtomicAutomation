"""Session-level rhythm: natural start times, non-monotonic fatigue with
break recovery, day-to-day persona drift, task gaps, and focus-guarded
distractions."""

import datetime as _dt
import math
import time

from ._backend import hold_key as _hold_key, press as _press
from ._context import current_context
from ._random import chance, spread
from ._win32 import foreground_hwnd, set_foreground_hwnd


class Session:
    def __init__(self, *, start_hour=9, end_hour=18, lunch=(12, 13, 14),
                 persona_drift=0.05):
        self.start_hour = start_hour
        self.end_hour = end_hour
        self.lunch = lunch
        self.began_at = time.monotonic()
        self._recovered_minutes = 0.0
        self._persona_drift = persona_drift
        self._base_persona = None

    def record_break(self, seconds):
        """Partial fatigue recovery after an inter-task breather."""
        self._recovered_minutes += max(0.0, seconds / 60.0) * 0.6

    def fatigue(self):
        """Non-monotonic slowdown multiplier: 1.0 fresh, rising with active
        time (modulated by a subtle ~90-min ultradian wave), partially
        recovering after breaks, capped around ~1.45."""
        elapsed_min = max(0.0, (time.monotonic() - self.began_at) / 60.0)
        effective_min = max(0.0, elapsed_min - self._recovered_minutes)
        trend = min(0.42, effective_min / 200.0 * 0.42)
        ultradian = 0.03 * math.sin(2 * math.pi * elapsed_min / 90.0)
        return max(0.95, 1.0 + trend + ultradian)

    def next_start(self, *, now=None):
        """Sample a natural-looking next start time within working hours."""
        now = now or _dt.datetime.now()
        day = now + _dt.timedelta(days=1) if now.hour >= self.end_hour else now
        lo = max(day.replace(hour=self.start_hour, minute=0), now)
        hi = day.replace(hour=self.end_hour, minute=0)
        lunch_start, _, lunch_end = self.lunch
        for _ in range(20):
            t = lo + _dt.timedelta(seconds=spread(0, max(1.0, (hi - lo).total_seconds())))
            if not (lunch_start <= t.hour < lunch_end):
                return t
        return lo

    def inter_task_gap(self):
        """Seconds of breather between tasks; also credits fatigue recovery."""
        gap = spread(20, 90) if chance(0.8) else spread(120, 420)
        self.record_break(gap)
        return gap

    def maybe_distraction(self, *, probability=0.06):
        """Occasionally alt-tab away for a few seconds, then verify/restore
        the original foreground window so subsequent input never leaks."""
        if not chance(probability):
            return False
        orig_hwnd = foreground_hwnd()
        _alt_tab_once()
        dwell = spread(2, 9)
        time.sleep(dwell)
        self.record_break(dwell)
        _alt_tab_once()
        if orig_hwnd and foreground_hwnd() != orig_hwnd:
            set_foreground_hwnd(orig_hwnd)
        return True


def _alt_tab_once():
    with _hold_key("alt"):
        time.sleep(0.03)
        _press("tab")


# ---- active-context session binding -------------------------------------

def set_session(session):
    ctx = current_context()
    ctx.session = session
    if session is not None and session._persona_drift > 0:
        session._base_persona = ctx.persona
        ctx.persona = ctx.persona.drifted(scale=session._persona_drift, rng=ctx.rng)


def end_session():
    ctx = current_context()
    if ctx.session is not None and ctx.session._base_persona is not None:
        ctx.persona = ctx.session._base_persona
    ctx.session = None


def current():
    return current_context().session


def slowdown():
    """Fatigue multiplier applied by typing/mouse; neutral outside a session."""
    s = current()
    return s.fatigue() if s else 1.0
