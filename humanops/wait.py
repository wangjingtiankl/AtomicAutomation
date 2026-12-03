"""Human-paced waiting and searching, with optional content-aware reading dwell."""

import time

from ._persona import tempo as _tempo
from ._random import chance, lognormal, spread
from .mouse import human_move_to, nudge


def human_wait_for(predicate, *, max_seconds=30, fidget_after=5.0):
    """Block until *predicate()* is truthy using a human patience curve."""
    interval = spread(0.15, 0.3)
    waited = 0.0
    while waited < max_seconds:
        if predicate():
            return True
        time.sleep(interval)
        waited += interval
        interval = min(interval * spread(1.3, 1.8), 2.0)
        if waited > fidget_after and chance(0.15):
            nudge(spread(-15, 15), spread(-10, 10))
    raise TimeoutError(f"condition not met within {max_seconds}s")


def human_find(locate, *, approx=None, sweeps=3):
    """Find a target via *locate() -> (x, y) | Target | None* with eye-first sweep."""
    pos = locate()
    if pos:
        return pos
    if approx:
        human_move_to(*approx)
        time.sleep(spread(0.15, 0.35))
    for _ in range(sweeps):
        if approx:
            human_move_to(approx[0] + spread(-70, 70), approx[1] + spread(-50, 50))
        time.sleep(spread(0.2, 0.5))
        pos = locate()
        if pos:
            return pos
    return None


def human_read_pause(doc_or_chars, *, chars_per_sec=14.0, max_seconds=12.0):
    """Pause proportionally to visible content density (either a ``layout.parse``
    result or a character count), linking visual load to session pacing."""
    if isinstance(doc_or_chars, dict):
        chars = _count_doc_chars(doc_or_chars)
    elif hasattr(doc_or_chars, "to_dict"):
        chars = _count_doc_chars(doc_or_chars.to_dict())
    else:
        chars = int(doc_or_chars or 0)
    median = min(max_seconds, max(0.35, (chars / max(1.0, chars_per_sec)) * _tempo()))
    dwell = lognormal(median, 0.35, minimum=0.25)
    time.sleep(min(max_seconds * 1.3, dwell))
    return dwell


def _count_doc_chars(doc):
    total = 0

    def walk(nodes):
        nonlocal total
        for n in nodes:
            for l in n.get("lines") or []:
                total += len(l.get("text", ""))
            for r in n.get("rows") or []:
                for c in r.get("cells") or []:
                    total += len(c.get("text", ""))
            for k in ("children", "attached", "items"):
                walk(n.get(k) or [])

    walk(doc.get("blocks") or [])
    return total
