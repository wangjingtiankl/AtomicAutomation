"""Text selection: double-click a word, triple-click a paragraph,
shift-click or drag across a range."""

import time

from ._backend import key_down as _key_down, key_up as _key_up
from ._random import jitter
from .mouse import human_click, human_drag


def human_select_word(xy):
    """Double-click to select the word under *xy*."""
    human_click(*xy, clicks=2)


def human_select_paragraph(xy):
    """Triple-click to select the paragraph under *xy*."""
    human_click(*xy, clicks=3)


def human_select_range(start, end, *, mode="drag"):
    """Select from *start* to *end*.

    mode="drag": press and drag across (for nearby or visual targets).
    mode="shift": click the start, then shift-click the end (how people
    actually select long spans).
    """
    if mode == "shift":
        human_click(*start)
        time.sleep(jitter(0.3, 0.15, minimum=0.1))
        _key_down("shift")
        time.sleep(jitter(0.06, 0.02, minimum=0.03))
        human_click(*end)
        _key_up("shift")
    else:
        human_drag(start, end)
    time.sleep(jitter(0.25, 0.12, minimum=0.08))
