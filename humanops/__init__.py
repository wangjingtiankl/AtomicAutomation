"""Atomic human-like interaction primitives for RPA / GUI automation.

Action atoms:
    mouse       — human_move_to, human_click, human_hover, human_drag
    typing      — human_type, human_press_hold
    typing_ime  — human_type_ime (Chinese IME), hanzi_to_pinyin
    hotkeys     — human_hotkey, human_paste
    select      — human_select_word, human_select_paragraph, human_select_range
    scroll      — human_scroll
    wait        — human_wait_for, human_find

Session layer:
    Session     — natural start times, fatigue slowdown, task gaps,
                  occasional distraction
    Persona     — one consistent individual (tempo/precision/typo_prone)
                  shared by every atom

Calibration & QA (separate modules, lazy heavy deps):
    calibrate   — record real input (pynput) and fit a suggested Persona
    visualize   — plot a recorded trace for eyeball QA (matplotlib)

Usage:
    import humanops
    humanops.set_dry_run(True)          # log instead of touching the screen
    humanops.start_session()            # optional: enable fatigue rhythm
    humanops.human_click(680, 412)
    humanops.human_type("hello")
"""

from . import _backend, _persona, _session
from . import layout, virtual
from .hotkeys import human_hotkey, human_paste
from .layout import parse as parse_layout
from .locate import Locator, debug_png, locate, locate_until
from .mouse import human_click, human_drag, human_hover, human_move_to
from .omni_bridge import OmniParser
from .scroll import human_scroll
from .virtual import vclick, vscroll, vtype
from .select import (
    human_select_paragraph,
    human_select_range,
    human_select_word,
)
from .typing import human_press_hold, human_type
from .typing_ime import hanzi_to_pinyin, human_type_ime
from .wait import human_find, human_wait_for

Persona = _persona.Persona


def set_dry_run(on):
    """Log every action to stderr instead of driving the real screen."""
    _backend.dry_run = bool(on)


def set_persona(persona=None):
    """Install a Persona so every atom shares one consistent individual;
    None restores the average."""
    _persona.set_persona(persona)


def reset_persona():
    _persona.reset_persona()


def start_session(**kwargs):
    """Begin a work sitting; its fatigue curve now shapes all actions."""
    session = _session.Session(**kwargs)
    _session.set_session(session)
    return session


def end_session():
    _session.end_session()


def maybe_distraction(**kwargs):
    """Delegates to the active session (no-op, False, without one)."""
    session = _session.current()
    return session.maybe_distraction(**kwargs) if session else False


__all__ = [
    "Session",
    "Persona",
    "OmniParser",
    "set_dry_run",
    "set_persona",
    "reset_persona",
    "start_session",
    "end_session",
    "maybe_distraction",
    "human_move_to",
    "human_click",
    "human_hover",
    "human_drag",
    "human_type",
    "human_press_hold",
    "human_type_ime",
    "hanzi_to_pinyin",
    "human_hotkey",
    "human_paste",
    "human_select_word",
    "human_select_paragraph",
    "human_select_range",
    "human_scroll",
    "human_wait_for",
    "human_find",
]
