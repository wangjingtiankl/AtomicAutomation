"""Shared randomness helpers.

All randomness flows through one module-level ``Random`` instance so a seed
can be set for reproducible dry runs.
"""

import random

rng = random.Random()


def jitter(base, spread_sigma, *, minimum=None):
    """Gaussian jitter around *base* with the given sigma."""
    value = rng.gauss(base, spread_sigma)
    if minimum is not None:
        value = max(minimum, value)
    return value


def chance(p):
    return rng.random() < p


def spread(lo, hi):
    return rng.uniform(lo, hi)


def lognormal(median, sigma, *, minimum=None):
    """Lognormal sample centred on *median*.

    Human reaction times, key intervals and dwell times are lognormal:
    most samples near the median with an occasional long tail — not the
    symmetric spread of a gaussian.
    """
    value = rng.lognormvariate(0, sigma) * median
    if minimum is not None:
        value = max(minimum, value)
    return value


def clamp(value, lo, hi):
    return max(lo, min(hi, value))
