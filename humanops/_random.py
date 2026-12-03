"""Shared randomness helpers.

All randomness flows through the active HumanOpsContext's ``Random``
instance (which defaults to the module-level ``rng``), so both legacy
``_random.rng.seed(...)`` calls and isolated multi-context runs stay
fully reproducible.
"""

import random

rng = random.Random()


def _active_rng():
    from ._context import current_context

    ctx = current_context()
    return ctx.rng if ctx is not None else rng


def jitter(base, spread_sigma, *, minimum=None):
    """Gaussian jitter around *base* with the given sigma."""
    value = _active_rng().gauss(base, spread_sigma)
    if minimum is not None:
        value = max(minimum, value)
    return value


def chance(p):
    return _active_rng().random() < p


def spread(lo, hi):
    return _active_rng().uniform(lo, hi)


def randint(a, b):
    return _active_rng().randint(a, b)


def choice(seq):
    return _active_rng().choice(seq)


def lognormal(median, sigma, *, minimum=None):
    """Lognormal sample centred on *median*.

    *sigma* is the dimensionless log-space standard deviation (typically
    0.25–0.50 for human motor/reaction times — never scaled by median).
    """
    value = _active_rng().lognormvariate(0, sigma) * median
    if minimum is not None:
        value = max(minimum, value)
    return value


def clamp(value, lo, hi):
    return max(lo, min(hi, value))
