"""De-globalized runtime context for the humanops kernel.

Holds all mutable execution state (backend, persona, session, RNG, trace)
in a contextvars-backed ``HumanOpsContext``. Module-level functions in
``humanops`` delegate to the active context (defaulting to a shared
default context for 100% backward compatibility), while concurrent tasks
or tests can isolate state cleanly with::

    with HumanOpsContext(dry_run=True, seed=42, persona=my_persona) as ctx:
        humanops.human_click(400, 300)
"""

from contextvars import ContextVar
import random

_ACTIVE: ContextVar = ContextVar("humanops_active_context", default=None)
_default_ctx = None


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
        self._token = None

    def start_trace(self):
        self.trace = []
        return self.trace

    def stop_trace(self):
        t = self.trace
        self.trace = None
        return t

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
