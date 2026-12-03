"""Persona consistency gate: the knobs must actually move the atoms,
in the right direction, and the correctness contract must survive
extreme personas.

Run: python tests/test_persona.py
"""

import random
import string
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import humanops
from humanops import _persona, _random


class _Shim:
    def __init__(self):
        self.total = 0.0
        self.backspaces = 0

    def sleep(self, s):
        assert s >= 0
        self.total += s


def _run_typing(text, seed, typo_rate):
    """Run human_type with stubbed output; return (total_sleep, backspaces).
    The caller is responsible for installing the persona first."""
    _random.rng.seed(seed)
    typing = humanops.typing
    buf = []

    def fake_write(s):
        buf.extend(s)

    def fake_press(key):
        if key == "backspace":
            shim.backspaces += 1
            if buf:
                buf.pop()

    shim = _Shim()
    orig = (typing._write, typing._press, typing.time)
    typing._write, typing._press, typing.time = fake_write, fake_press, shim
    try:
        typing.human_type(text, typo_rate=typo_rate)
        delivered = "".join(buf)
    finally:
        typing._write, typing._press, typing.time = orig
    assert delivered == text, f"seed={seed}: {delivered!r} != {text!r}"
    return shim


def test_tempo_changes_pace():
    rng = random.Random(7)
    text = "the quick brown fox jumps over the lazy dog " * 2
    slow = sum(_run_typing(text, s, 0.0).total
               for s in range(20)
               for _ in [_persona.set_persona(_persona.Persona(tempo=1.8))])
    fast = sum(_run_typing(text, s, 0.0).total
               for s in range(20)
               for _ in [_persona.set_persona(_persona.Persona(tempo=0.6))])
    ratio = slow / fast
    assert ratio > 1.3, f"tempo barely changes pace (ratio={ratio:.2f})"
    print(f"OK tempo: slow/fast sleep ratio = {ratio:.2f}")


def test_typo_prone_changes_error_rate():
    rng = random.Random(11)
    alphabet = string.ascii_letters
    texts = ["".join(rng.choice(alphabet) for _ in range(60)) for _ in range(30)]
    low = sum(_run_typing(t, s, 0.05).backspaces
              for s, t in enumerate(texts)
              for _ in [_persona.set_persona(_persona.Persona(typo_prone=0.2))])
    high = sum(_run_typing(t, s, 0.05).backspaces
               for s, t in enumerate(texts)
               for _ in [_persona.set_persona(_persona.Persona(typo_prone=4.0))])
    assert high > low * 3, f"error rates too close (low={low}, high={high})"
    print(f"OK typo_prone: backspaces low={low}, high={high}")


def test_personas_are_clamped():
    p = humanops.Persona(tempo=99, precision=-1, typo_prone=1000)
    assert p.tempo == 2.5 and p.precision == 0.4 and p.typo_prone == 4.0
    humanops.set_persona(p)
    assert humanops._persona.tempo() == 2.5
    humanops.reset_persona()
    assert humanops._persona.tempo() == 1.0
    print("OK clamping and reset")


def main():
    test_tempo_changes_pace()
    test_typo_prone_changes_error_rate()
    test_personas_are_clamped()
    print("all persona tests passed")


if __name__ == "__main__":
    main()
