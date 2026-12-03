"""The stable individual behind the randomness.

Independent random sampling per action means every action looks like it
was done by a *different* person — statistically unlike any real user,
who is a consistent individual: a fast typist also moves the mouse
briskly, a clumsy one errs everywhere. All action modules read the
active persona's scales, keeping every atom mutually consistent.

    tempo       duration multiplier: 0.8 brisk, 1.0 average, 1.4 slow
    precision   steadiness: higher = less tremor, fewer overshoots,
                tighter aim (0.7 clumsy ... 1.5 surgeon)
    typo_prone  typing error multiplier: 1.0 average, 2.0 error-prone
"""

from ._random import clamp

_DEFAULT = None
_current = None


class Persona:
    def __init__(self, *, tempo=1.0, precision=1.0, typo_prone=1.0, name=None):
        self.tempo = clamp(tempo, 0.4, 2.5)
        self.precision = clamp(precision, 0.4, 2.5)
        self.typo_prone = clamp(typo_prone, 0.0, 4.0)
        self.name = name

    def __repr__(self):
        label = f", name={self.name!r}" if self.name else ""
        return (f"Persona(tempo={self.tempo:.2f}, precision={self.precision:.2f}, "
                f"typo_prone={self.typo_prone:.2f}{label})")


_DEFAULT = Persona()


def set_persona(persona=None):
    """Install *persona* for all atoms; None restores the average one."""
    global _current
    _current = persona if persona is not None else _DEFAULT


def reset_persona():
    set_persona(None)


def current():
    return _current if _current is not None else _DEFAULT


def tempo():
    return current().tempo


def unsteadiness():
    """1/precision — how much extra tremor/aim-error to inject."""
    return 1.0 / current().precision


def error_rate():
    return current().typo_prone
