"""Text selection with stuck-key safety."""

import time

from ._backend import hold_key as _hold_key
from ._random import jitter
from .mouse import human_click, human_drag


def human_select_word(xy):
    """Double-click to select the word under *xy*."""
    human_click(*xy, clicks=2) if isinstance(xy, tuple) else human_click(xy, clicks=2)


def human_select_paragraph(xy):
    """Triple-click to select the paragraph under *xy*."""
    human_click(*xy, clicks=3) if isinstance(xy, tuple) else human_click(xy, clicks=3)


def human_select_range(start, end, *, mode="drag"):
    """Select from *start* to *end* via drag or shift-click."""
    if mode == "shift":
        human_click(*start) if isinstance(start, tuple) else human_click(start)
        time.sleep(jitter(0.3, 0.15, minimum=0.1))
        with _hold_key("shift"):
            time.sleep(jitter(0.06, 0.02, minimum=0.03))
            human_click(*end) if isinstance(end, tuple) else human_click(end)
    else:
        human_drag(start, end)
    time.sleep(jitter(0.25, 0.12, minimum=0.08))
