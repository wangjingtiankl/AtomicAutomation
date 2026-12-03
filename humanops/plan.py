"""Decoupled action-plan representation and sync/async runners.

Pure trajectory/typing/scrolling generators yield ``ActionStep`` sequences
without sleeping or touching the OS, enabling:
- Millisecond deterministic unit testing without monkey-patching ``time.sleep``
- Clean ``asyncio`` execution via ``run_plan_async()`` for MCP/Agent loops
- Responsive mid-action cancellation via ``HumanOpsContext.cancel_event``
"""

import asyncio
from dataclasses import dataclass, field
import time

from . import _backend
from ._context import current_context
from ._win32 import high_res_timer, precise_sleep


@dataclass(frozen=True)
class ActionStep:
    """One scheduled primitive operation in an action plan."""

    op: str
    args: tuple = ()
    kwargs: dict = field(default_factory=dict)
    delay_after: float = 0.0
    precise: bool = False


_OP_DISPATCH = {
    "move_to": _backend.move_to,
    "move_rel": _backend.move_rel,
    "mouse_down": _backend.mouse_down,
    "mouse_up": _backend.mouse_up,
    "click": _backend.click,
    "key_down": _backend.key_down,
    "key_up": _backend.key_up,
    "press": _backend.press,
    "write": _backend.write,
    "scroll": _backend.scroll,
    "noop": lambda: None,
}


def _dispatch(step: ActionStep):
    fn = _OP_DISPATCH.get(step.op)
    if fn is None:
        raise ValueError(f"unknown ActionStep op: {step.op!r}")
    fn(*step.args, **step.kwargs)


def run_plan(steps, *, sleep_fn=None, precise_sleep_fn=None, use_high_res_timer=False):
    """Execute an iterable of ``ActionStep`` synchronously."""
    ctx = current_context()
    s_fn = sleep_fn or time.sleep
    ps_fn = precise_sleep_fn or precise_sleep

    def _exec():
        try:
            for step in steps:
                ctx.check_cancelled()
                _dispatch(step)
                if step.delay_after > 0:
                    ctx.check_cancelled()
                    (ps_fn if step.precise else s_fn)(step.delay_after)
        finally:
            if ctx.cancel_event is not None and ctx.cancel_event.is_set():
                _backend.release_all()

    if use_high_res_timer:
        with high_res_timer(1):
            _exec()
    else:
        _exec()


async def run_plan_async(steps):
    """Execute an iterable of ``ActionStep`` asynchronously without blocking
    the event loop."""
    ctx = current_context()
    try:
        for step in steps:
            ctx.check_cancelled()
            _dispatch(step)
            if step.delay_after > 0:
                ctx.check_cancelled()
                await asyncio.sleep(step.delay_after)
    finally:
        if ctx.cancel_event is not None and ctx.cancel_event.is_set():
            _backend.release_all()
