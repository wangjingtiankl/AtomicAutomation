"""humanops — reusable human-like GUI automation kernel.

Architecture:
    Context     — HumanOpsContext (persona/session/rng/backend/trace/focus/cancel/redact)
    Backends    — InputBackend, SendInputBackend, HIDBridgeBackend (closed-loop), DryRun
    Planning    — ActionStep, plan_move_to, plan_type, plan_scroll, run_plan, run_plan_async
    Perception  — Locator, Finder, Frame, ScreenMap, layout.parse, OmniParser, act_and_verify
    Actions     — mouse, typing (full-ASCII dwell+Shift+rollover), typing_ime, hotkeys, select, scroll, wait
    Virtual     — vclick, vtype, vscroll (UIA / PostMessage channel)
    QA & Audit  — calibrate (anonymized), visualize, audit (statistical gate)
"""

from . import _backend, _context, _persona, _session, audit, layout, plan, virtual
from ._backend import (
    FailSafeAbort,
    HIDBridgeBackend,
    InputBackend,
    SendInputBackend,
    set_backend,
)
from ._context import (
    ActionCancelled,
    FocusLostError,
    HumanOpsContext,
    current_context,
)
from ._target import Target
from ._win32 import EmergencyStopWatcher
from .hotkeys import human_hotkey, human_paste
from .layout import LayoutDocument, parse as parse_layout
from .locate import (
    ActionResult,
    Finder,
    Frame,
    Locator,
    ScreenMap,
    act_and_verify,
    debug_png,
    locate,
    locate_until,
)
from .mouse import human_click, human_drag, human_hover, human_move_to, plan_move_to
from .omni_bridge import OmniParser
from .plan import ActionStep, run_plan, run_plan_async
from .scroll import human_scroll, plan_scroll
from .select import human_select_paragraph, human_select_range, human_select_word
from .typing import human_press_hold, human_type, plan_type
from .typing_ime import hanzi_to_pinyin, human_type_ime
from .virtual import vclick, vscroll, vtype
from .wait import human_find, human_read_pause, human_wait_for

Persona = _persona.Persona
Session = _session.Session


def set_dry_run(on):
    """Log every action instead of driving the real screen."""
    _backend.set_dry_run(bool(on))


def set_persona(persona=None):
    _persona.set_persona(persona)


def reset_persona():
    _persona.reset_persona()


def start_session(**kwargs):
    session = _session.Session(**kwargs)
    _session.set_session(session)
    return session


def end_session():
    _session.end_session()


def maybe_distraction(**kwargs):
    session = _session.current()
    return session.maybe_distraction(**kwargs) if session else False


__all__ = [
    "HumanOpsContext",
    "current_context",
    "FocusLostError",
    "ActionCancelled",
    "FailSafeAbort",
    "EmergencyStopWatcher",
    "InputBackend",
    "SendInputBackend",
    "HIDBridgeBackend",
    "set_backend",
    "ActionStep",
    "run_plan",
    "run_plan_async",
    "plan_move_to",
    "plan_type",
    "plan_scroll",
    "Session",
    "Persona",
    "Target",
    "Frame",
    "Finder",
    "ActionResult",
    "ScreenMap",
    "LayoutDocument",
    "Locator",
    "OmniParser",
    "locate",
    "locate_until",
    "act_and_verify",
    "debug_png",
    "parse_layout",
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
    "human_read_pause",
    "vclick",
    "vtype",
    "vscroll",
    "audit",
    "layout",
    "plan",
    "virtual",
]
