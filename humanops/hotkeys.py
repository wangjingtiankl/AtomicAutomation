"""Keyboard combos and clipboard-driven input."""

import time

from . import _persona, _random
from ._backend import key_down as _key_down, key_up as _key_up, press as _press
from ._random import chance, jitter, spread
from .mouse import human_click


def human_hotkey(*keys):
    """Press a shortcut like ``human_hotkey("ctrl", "shift", "t")``.

    Modifiers go down one by one and release in reverse order. Two
    human wrinkles: ~25% of chords are *rolled* — the gaps collapse to
    a few ms because the fingers move almost together — and sometimes a
    modifier lingers a beat before releasing.
    """
    mods, main = keys[:-1], keys[-1]
    rolled = chance(0.25)
    for k in mods:
        _key_down(k)
        time.sleep(spread(0.004, 0.012) if rolled
                   else jitter(0.025, 0.01, minimum=0.008))
    time.sleep(spread(0.008, 0.02) if rolled
               else jitter(0.05, 0.02, minimum=0.015))
    _press(main)
    for k in reversed(mods):
        if chance(0.15):
            time.sleep(spread(0.04, 0.12))  # that modifier hangs on a beat
        else:
            time.sleep(jitter(0.02, 0.01, minimum=0.006))
        _key_up(k)


def human_paste(text, *, target=None, button="left"):
    """Deliver *text* via clipboard — how people actually move long text.

    Optionally clicks *target* first. Sequence: click into the field,
    put the text on the clipboard, a context-switch gap, Ctrl+V,
    settle. For anything longer than a sentence this is both faster and
    more human than typing it out character by character.
    """
    from ._clipboard import copy_text

    if target is not None:
        human_click(*target, button=button)
    copy_text(text)
    time.sleep(_random.lognormal(0.4 * _persona.tempo(), 0.5, minimum=0.1))
    human_hotkey("ctrl", "v")
    time.sleep(jitter(0.2, 0.1, minimum=0.05))
