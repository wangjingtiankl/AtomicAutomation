"""De-globalized runtime context for the humanops kernel.

Holds all mutable execution state (backend, persona, session, RNG, trace,
cursor position, focus guard, cancel event, redaction flag) in a
contextvars-backed ``HumanOpsContext``.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import random
import threading
import time

from ._win32 import foreground_hwnd, set_foreground_hwnd

_ACTIVE: ContextVar = ContextVar("humanops_active_context", default=None)
_default_ctx = None


class FocusLostError(RuntimeError):
    """Raised when the foreground window no longer matches ``target_hwnd``."""


class ActionCancelled(RuntimeError):
    """Raised when the active ``cancel_event`` is triggered."""


class HumanOpsContext:
    def __init__(
        self,
        *,
        backend=None,
        dry_run=False,
        persona=None,
        session=None,
        seed=None,
        rng=None,
        trace=None,
        last_pos=(0.0, 0.0),
        target_hwnd=None,
        on_focus_lost="raise",
        cancel_event=None,
        redact=False,
    ):
        from ._persona import Persona

        self.dry_run = bool(dry_run)
        self.backend = backend
        self.persona = persona if persona is not None else Persona()
        self.session = session
        if rng is not None:
            self.rng = rng
        elif seed is not None:
            self.rng = random.Random(seed)
        else:
            self.rng = random.Random()
        self.trace = trace
        self.last_pos = (float(last_pos[0]), float(last_pos[1]))
        self.target_hwnd = target_hwnd
        self.on_focus_lost = on_focus_lost  # "raise" | "refocus" | "pause"
        self.cancel_event = cancel_event
        self.redact = bool(redact)
        self._token = None

    def start_trace(self):
        self.trace = []
        return self.trace

    def stop_trace(self):
        t = self.trace
        self.trace = None
        return t

    def check_cancelled(self):
        if self.cancel_event is not None and self.cancel_event.is_set():
            if self.backend is not None and hasattr(self.backend, "release_all"):
                self.backend.release_all()
            raise ActionCancelled("HumanOpsContext action cancelled")

    def check_focus(self, *, fg_fn=None, set_fg_fn=None):
        """Enforce ``target_hwnd`` focus guard on live runs."""
        if self.dry_run or not self.target_hwnd:
            return
        get_fg = fg_fn or foreground_hwnd
        cur = get_fg()
        if cur == self.target_hwnd:
            return
        if self.on_focus_lost == "refocus":
            restore = set_fg_fn or set_foreground_hwnd
            if restore(self.target_hwnd):
                return
        elif self.on_focus_lost == "pause":
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                self.check_cancelled()
                if get_fg() == self.target_hwnd:
                    return
                time.sleep(0.1)
        raise FocusLostError(
            f"Foreground window changed (expected hwnd={self.target_hwnd}, got {cur})"
        )

    @contextmanager
    def redacted(self, enabled=True):
        """Temporarily redact recorded input values from trace and logs."""
        prev = self.redact
        if enabled:
            self.redact = True
        try:
            yield
        finally:
            self.redact = prev

    def __enter__(self):
        self._token = _ACTIVE.set(self)
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.backend is not None and hasattr(self.backend, "release_all"):
                self.backend.release_all()
        finally:
            if self._token is not None:
                _ACTIVE.reset(self._token)
                self._token = None


def default_context():
    global _default_ctx
    if _default_ctx is None:
        from . import _random

        _default_ctx = HumanOpsContext(rng=_random.rng)
    return _default_ctx


def current_context():
    ctx = _ACTIVE.get()
    return ctx if ctx is not None else default_context()
