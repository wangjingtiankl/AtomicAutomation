"""Keyboard combos and clipboard-driven input with stuck-key protection,
sensitive-input redaction, and automatic clipboard restoration."""

from contextlib import ExitStack
import time

from . import _persona, _random
from ._backend import hold_key as _hold_key, press as _press
from ._context import current_context
from ._random import chance, jitter, spread
from .mouse import human_click


def human_hotkey(*keys):
    """Press a shortcut like ``human_hotkey("ctrl", "shift", "t")``."""
    if not keys:
        return
    mods, main = keys[:-1], keys[-1]
    rolled = chance(0.25)
    with ExitStack() as stack:
        for k in mods:
            stack.enter_context(_hold_key(k))
            time.sleep(spread(0.004, 0.012) if rolled
                       else jitter(0.025, 0.01, minimum=0.008))
        time.sleep(spread(0.008, 0.02) if rolled
                   else jitter(0.05, 0.02, minimum=0.015))
        _press(main)
        if mods:
            time.sleep(spread(0.04, 0.12) if chance(0.15)
                       else jitter(0.02, 0.01, minimum=0.006))


def human_paste(text, *, target=None, button="left", sensitive=False,
                restore_clipboard=True, settle=0.25):
    """Deliver *text* via clipboard with automatic backup/restore, optional
    Windows Clipboard History exclusion, and trace/log redaction when
    ``sensitive=True``."""
    from ._clipboard import temporary_clipboard

    if target is not None:
        if isinstance(target, tuple):
            human_click(*target, button=button)
        else:
            human_click(target, button=button)
    with current_context().redacted(sensitive):
        with temporary_clipboard(text, exclude_history=sensitive,
                                 restore=restore_clipboard):
            time.sleep(_random.lognormal(0.4 * _persona.tempo(), 0.5, minimum=0.1))
            human_hotkey("ctrl", "v")
            time.sleep(jitter(settle, 0.1, minimum=0.08))
