"""Keyboard combos and clipboard-driven input with stuck-key protection
and automatic clipboard restoration."""

from contextlib import ExitStack
import time

from . import _persona, _random
from ._backend import hold_key as _hold_key, press as _press
from ._random import chance, jitter, spread
from .mouse import human_click


def human_hotkey(*keys):
    """Press a shortcut like ``human_hotkey("ctrl", "shift", "t")``.

    All modifiers are managed via ``hold_key`` so an abort never leaves
    Ctrl/Alt/Shift stuck down.
    """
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
                restore_clipboard=True):
    """Deliver *text* via clipboard with automatic backup/restore and
    optional Windows Clipboard History exclusion (``sensitive=True``)."""
    from ._clipboard import temporary_clipboard

    if target is not None:
        if isinstance(target, tuple):
            human_click(*target, button=button)
        else:
            human_click(target, button=button)
    with temporary_clipboard(text, exclude_history=sensitive,
                             restore=restore_clipboard):
        time.sleep(_random.lognormal(0.4 * _persona.tempo(), 0.5, minimum=0.1))
        human_hotkey("ctrl", "v")
        time.sleep(jitter(0.2, 0.1, minimum=0.05))
