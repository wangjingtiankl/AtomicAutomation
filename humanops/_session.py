"""Session-level rhythm: natural start times, fatigue, task gaps, distraction.

A ``Session`` models one sitting of work. Action modules read its
``fatigue()`` slowdown, so typing and mouse movement decay naturally
over a long sitting instead of staying machine-constant.
"""

import datetime as _dt
import time

from ._backend import key_down as _key_down, key_up as _key_up, press as _press
from ._random import chance, spread

_current = None


class Session:
    def __init__(self, *, start_hour=9, end_hour=18, lunch=(12, 13, 14)):
        self.start_hour = start_hour
        self.end_hour = end_hour
        self.lunch = lunch  # (lunch_start_hour, mid, lunch_end_hour)
        self.began_at = time.time()

    def fatigue(self):
        """Slowdown multiplier: 1.0 fresh, up to ~1.45 after ~3 hours."""
        minutes = (time.time() - self.began_at) / 60
        return 1.0 + min(0.45, minutes / 200 * 0.45)

    def next_start(self, *, now=None):
        """Sample a natural-looking next start time within working hours.

        Skips past the lunch window; rolls to the next day when the
        current time is already past working hours.
        """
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
        """Seconds of breather between tasks: usually short, sometimes long."""
        return spread(20, 90) if chance(0.8) else spread(120, 420)

    def maybe_distraction(self, *, probability=0.06):
        """Occasionally alt-tab away for a few seconds, then back."""
        if not chance(probability):
            return False
        _alt_tab_once()
        time.sleep(spread(2, 9))
        _alt_tab_once()
        return True


def _alt_tab_once():
    _key_down("alt")
    time.sleep(0.03)
    _press("tab")
    _key_up("alt")


# ---- global session binding -------------------------------------------

def set_session(session):
    global _current
    _current = session


def end_session():
    global _current
    _current = None


def current():
    return _current


def slowdown():
    """Fatigue multiplier applied by typing/mouse; neutral outside a session."""
    return _current.fatigue() if _current else 1.0
