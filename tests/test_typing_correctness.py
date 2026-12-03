"""Correctness gate for the typo machinery: no matter how the typing
module stumbles — substitutions, transpositions, doublings, late
notices, multi-backspace rewinds — the delivered text must be byte-for
-byte equal to the input.

Run: python tests/test_typing_correctness.py
"""

import random
import string
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import humanops
from humanops import _random


class _Shim:
    """Stands in for the time module; records sleeps instead of taking them."""

    def __init__(self):
        self.total = 0.0

    def sleep(self, s):
        assert s >= 0, f"negative sleep {s}"
        self.total += s


def _run_one(text, seed, typo_rate):
    _random.rng.seed(seed)
    typing = humanops.typing

    buf = []

    def fake_write(s):
        buf.extend(s)          # _write gets one char at a time

    def fake_press(key):
        assert key == "backspace"
        assert buf, "backspace on empty buffer"
        buf.pop()

    shim = _Shim()
    orig = (typing._write, typing._press, typing.time)
    typing._write, typing._press, typing.time = fake_write, fake_press, shim
    try:
        typing.human_type(text, typo_rate=typo_rate)
    finally:
        typing._write, typing._press, typing.time = orig

    assert "".join(buf) == text, (
        f"seed={seed} text={text!r} delivered={''.join(buf)!r}"
    )
    return shim.total


def main():
    rng = random.Random(42)
    alphabet = string.ascii_letters + string.digits + " .,!?;:"
    trials = 0
    for seed in range(60):
        for typo_rate in (0.0, 0.5, 1.0):
            n = rng.randint(5, 60)
            text = "".join(rng.choice(alphabet) for _ in range(n))
            _run_one(text, seed, typo_rate)
            trials += 1
    print(f"OK — {trials} trials, delivered text exact in all cases")


if __name__ == "__main__":
    main()
