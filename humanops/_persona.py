"""The stable individual behind the randomness.

All action modules read the active context's Persona scales, keeping
every atom mutually consistent:

    tempo       duration multiplier: 0.8 brisk, 1.0 average, 1.4 slow
    precision   steadiness: higher = less tremor, fewer overshoots,
                tighter aim (0.7 clumsy ... 1.5 surgeon)
    typo_prone  typing error multiplier: 1.0 average, 2.0 error-prone
"""

from ._random import clamp


class Persona:
    def __init__(self, *, tempo=1.0, precision=1.0, typo_prone=1.0, name=None):
        self.tempo = clamp(tempo, 0.4, 2.5)
        self.precision = clamp(precision, 0.4, 2.5)
        self.typo_prone = clamp(typo_prone, 0.0, 4.0)
        self.name = name

    def drifted(self, *, scale=0.06, rng=None):
        """Return a slightly perturbed Persona representing natural
        day-to-day / session-to-session human state variation."""
        from ._random import _active_rng

        r = rng if rng is not None else _active_rng()
        return Persona(
            tempo=self.tempo * (1.0 + r.gauss(0.0, scale)),
            precision=self.precision * (1.0 + r.gauss(0.0, scale)),
            typo_prone=self.typo_prone * (1.0 + r.gauss(0.0, scale)),
            name=self.name,
        )

    def __repr__(self):
        label = f", name={self.name!r}" if self.name else ""
        return (
            f"Persona(tempo={self.tempo:.2f}, precision={self.precision:.2f}, "
            f"typo_prone={self.typo_prone:.2f}{label})"
        )


_DEFAULT = Persona()


def set_persona(persona=None):
    """Install *persona* on the active context; None restores the average."""
    from ._context import current_context

    current_context().persona = persona if persona is not None else _DEFAULT


def reset_persona():
    set_persona(None)


def current():
    from ._context import current_context

    p = current_context().persona
    return p if p is not None else _DEFAULT


def tempo():
    return current().tempo


def unsteadiness():
    """1/precision — how much extra tremor/aim-error to inject."""
    return 1.0 / current().precision


def error_rate():
    return current().typo_prone
