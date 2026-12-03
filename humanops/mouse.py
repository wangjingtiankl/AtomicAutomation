"""Human-like mouse movement, clicking, hovering, dragging.

Grounded in motor-control findings: pointing time follows Fitts' law
(target distance *and* size), the velocity profile is minimum-jerk with
a fast-in/slow-out skew, the hand slows where the path curves (2/3
power law), aiming happens as a ballistic stroke plus a small
corrective submovement, and an 8-12 Hz physiological tremor rides along
the path.

Every scale is modulated by the active Persona (tempo/precision) and,
inside a Session, by fatigue.
"""

import math
import time
from bisect import bisect

from . import _persona, _random, _session
from ._backend import (
    mouse_down as _mouse_down,
    mouse_up as _mouse_up,
    move_to as _move_to,
    position as _position,
)
from ._random import chance, jitter, rng, spread


def human_move_to(x, y, *, width=60.0):
    """Move from the current position to (x, y) along a human-ish path.

    *width* is the approximate target size in px for Fitts' law —
    reaching for a 20px checkbox takes visibly longer than a 200px pane.

    Woven in: a reaction-time pause before the hand starts, a bowed
    Bezier path, minimum-jerk velocity skewed fast-in/slow-out, slowing
    through curves, an 8-12 Hz tremor that decays on approach, a
    corrective submovement for the final pixels, and occasional
    overshoot-and-correct.
    """
    start = _position()
    target = (float(x), float(y))
    dist = math.dist(start, target)
    if dist < 2:
        _move_to(*target)
        return

    # motor planning: the hand usually waits a beat after the eyes lock on
    if chance(0.7):
        time.sleep(_random.lognormal(0.22 * _persona.tempo(), 0.4, minimum=0.06))

    unsteady = _persona.unsteadiness()
    over = _overshoot_amount(dist, unsteady)
    aim = _extend(start, target, over) if over else _aim_point(target, dist, unsteady)
    _stroke(start, aim, math.dist(start, aim), width=width, tremor=unsteady)
    if over:
        # "noticed the miss" — a shorter, faster corrective stroke
        _stroke(aim, target, math.dist(aim, target), quick=True)
    else:
        # ballistic strokes land within a few px; the last pixels get
        # their own micro-submovement
        err = math.dist(aim, target)
        if err >= 1.5:
            _stroke(aim, target, err, quick=True)

    if chance(0.25):
        time.sleep(spread(0.04, 0.15))


def nudge(dx, dy):
    """A tiny quick stroke instead of a teleport.

    Even 2px corrections take the hand a few event frames; a raw
    ``move_to`` jump would show up as an infinite-speed spike in any
    movement trace (and to any watcher).
    """
    px, py = _position()
    dist = math.hypot(dx, dy)
    if dist < 0.5:
        return
    _stroke((px, py), (px + dx, py + dy), dist, quick=True, tremor=0.5)


def human_click(x, y, *, button="left", clicks=1, target_size=None):
    """Move like a human, settle, then press.

    *target_size* feeds Fitts' law: clicking a small control costs more
    approach time than a big one. The button is held 40-200ms between
    down and up (a real click is never instantaneous), double/triple
    clicks keep a human 80-160ms inter-click interval, and half the
    time the finger micro-adjusts its position right before pressing.
    """
    human_move_to(x, y, width=target_size or 60.0)
    if chance(0.5):
        nudge(spread(-1.5, 1.5), spread(-1.5, 1.5))
        time.sleep(spread(0.01, 0.03))
    time.sleep(jitter(0.09, 0.04, minimum=0.02))
    for n in range(clicks):
        _press_button(button)
        if n < clicks - 1:
            time.sleep(spread(0.08, 0.16))


def human_hover(x, y, *, dwell=None):
    """Move somewhere and linger — tooltips, menu reveals, reading."""
    human_move_to(x, y)
    if dwell is None:
        dwell = _random.lognormal(0.8 * _persona.tempo(), 0.5, minimum=0.2)
    time.sleep(dwell)


def human_drag(start, end, *, button="left"):
    """Press at *start*, drag to *end*, release.

    Dragging is steadier and slower than free movement (the hand tenses
    while holding the button). Woven in: an anticipatory wind-up away
    from the target, a grab-confirm wiggle after pressing, 0-2 visual
    re-calibration pauses mid-drag, a deliberate aim before release, and
    a placement jiggle afterwards.
    """
    if chance(0.5):
        # wind up: a few pixels in the opposite direction first
        dx, dy = end[0] - start[0], end[1] - start[1]
        norm = math.hypot(dx, dy) or 1.0
        back = spread(3, 9)
        nudge(-dx / norm * back, -dy / norm * back)
    human_move_to(*start)
    time.sleep(jitter(0.12, 0.05, minimum=0.05))
    _mouse_down(button)
    time.sleep(jitter(0.06, 0.02, minimum=0.03))
    nudge(spread(-1.5, 1.5), spread(-1.5, 1.5))  # grab confirm
    _stroke(start, end, math.dist(start, end),
            pace=1.6, tremor=0.3 * _persona.unsteadiness(),
            pauses=rng.randint(0, 2))
    time.sleep(jitter(0.1, 0.04, minimum=0.04))
    _mouse_up(button)
    if chance(0.4):
        nudge(spread(-2, 2), spread(-2, 2))  # placement jiggle
        time.sleep(spread(0.05, 0.2))


def _press_button(button):
    _mouse_down(button)
    time.sleep(_random.lognormal(0.09 * _persona.tempo(), 0.3, minimum=0.035))
    _mouse_up(button)


def _aim_point(target, dist, unsteady):
    """Where the ballistic stroke actually aims: never dead-centre —
    it lands within a few pixels of the target and is corrected after."""
    if dist > 80:
        err = 3.5 * unsteady
        return (target[0] + spread(-err, err), target[1] + spread(-err, err))
    return (float(target[0]), float(target[1]))


def _overshoot_amount(dist, unsteady):
    if dist < 100 or not chance(min(0.5, 0.18 * unsteady)):
        return 0.0
    return min(30.0, dist * spread(0.03, 0.08))


def _extend(start, end, amount):
    dx, dy = end[0] - start[0], end[1] - start[1]
    norm = math.hypot(dx, dy)
    return (end[0] + dx / norm * amount, end[1] + dy / norm * amount)


def _stroke(start, end, dist, *, quick=False, pace=1.0, tremor=1.0, pauses=0,
            width=60.0):
    """Trace one stroke from *start* to *end*.

    duration  — Fitts' law a + b·log2(D/W), jittered, scaled by drag
                pace, session fatigue and persona tempo
    profile   — minimum-jerk (10u³-15u⁴+6u⁵) applied to a skewed
                parameter: humans accelerate harder than they brake
    curvature — progress is re-mapped so the pen slows where the path
                bends (2/3 power law)
    tremor    — 8-12 Hz sinusoid along the path perpendicular, amplitude
                decaying to nothing at the target
    """
    duration = (_fitts(dist, width) * jitter(1.0, 0.2) * pace
                * _session.slowdown() * _persona.tempo())
    if quick:
        duration *= 0.5
    steps = max(4, int(duration / 0.012))
    c1, c2 = _control_points(start, end, dist)
    warp = _curvature_warp(start, c1, c2, end)
    pause_at = {rng.randint(1, steps - 1) for _ in range(pauses)}
    phase = rng.uniform(0, 2 * math.pi)
    omega = spread(8, 12) * 2 * math.pi  # rad/s of the 8-12 Hz tremor
    dx, dy = end[0] - start[0], end[1] - start[1]
    norm = math.hypot(dx, dy) or 1.0
    perp = (-dy / norm, dx / norm)

    for i in range(1, steps + 1):
        s = (i / steps) ** spread(0.75, 0.95)  # fast-in / slow-out skew
        u = warp(_min_jerk(min(s, 1.0)))
        px, py = _bezier(start, c1, c2, end, u)
        amp = (0.35 + dist * 0.002) * tremor * (1 - i / steps) ** 1.5
        phase += omega * spread(0.008, 0.016)
        wobble = math.sin(phase) * amp + rng.gauss(0, amp * 0.3)
        _move_to(px + perp[0] * wobble, py + perp[1] * wobble)
        time.sleep(spread(0.008, 0.016))
        if i in pause_at:
            time.sleep(_random.lognormal(0.1, 0.5, minimum=0.04))


def _fitts(dist, width=60.0):
    """Movement time by Fitts' law, calibrated to ~0.26s for 100px onto a
    60px target and ~0.44s for 600px, capped at 1.8s."""
    return min(1.8, 0.13 + 0.09 * math.log2(dist / width + 1))


def _min_jerk(u):
    """Minimum-jerk position profile: bell-shaped velocity, zero
    acceleration at both ends — how healthy hands actually move."""
    return 10 * u**3 - 15 * u**4 + 6 * u**5


def _curvature_warp(start, c1, c2, end, *, grid=48, strength=None):
    """Return u = warp(d): a re-mapping from minimum-jerk 'distance done'
    to Bezier parameter that lingers where the path curves — the 2/3
    power law. strength 0 = no slowing; hairpins are capped so they
    slow the pen, never freeze it."""
    if strength is None:
        strength = spread(0.5, 1.0)
    h = 1.0 / grid

    def point(t):
        return _bezier(start, c1, c2, end, t)

    cum = [0.0]
    for j in range(grid + 1):
        t = j * h
        pm = point(max(t - h, 0.0))
        p0 = point(t)
        pp = point(min(t + h, 1.0))
        v1 = (p0[0] - pm[0], p0[1] - pm[1])
        v2 = (pp[0] - p0[0], pp[1] - p0[1])
        cross = v1[0] * v2[1] - v1[1] * v2[0]
        n1 = math.hypot(*v1) or 1e-6
        n2 = math.hypot(*v2) or 1e-6
        k = abs(2 * cross / (n1 * n2 * (n1 + n2)))  # ≈ 2·sin θ / chord
        cum.append(cum[-1] + 1.0 + strength * min(k * 80.0, 3.0))
    total = cum[-1]

    def warp(d):
        target = d * total
        j = bisect(cum, target)
        j = max(1, min(j, grid))
        lo, hi = cum[j - 1], cum[j]
        frac = 0.0 if hi <= lo else (target - lo) / (hi - lo)
        return ((j - 1) + frac) / grid

    return warp


def _control_points(start, end, dist):
    ax, ay = start
    dx, dy = end[0] - ax, end[1] - ay
    # perpendicular unit vector — the "bow" direction of the curve
    px_, py_ = -dy / dist, dx / dist
    bow = min(dist, 400.0)
    b1, b2 = bow * spread(-0.2, 0.2), bow * spread(-0.2, 0.2)
    c1 = (ax + dx * 0.3 + px_ * b1, ay + dy * 0.3 + py_ * b1)
    c2 = (ax + dx * 0.7 + px_ * b2, ay + dy * 0.7 + py_ * b2)
    return c1, c2


def _bezier(p0, p1, p2, p3, t):
    u = 1 - t
    x = u**3 * p0[0] + 3 * u**2 * t * p1[0] + 3 * u * t**2 * p2[0] + t**3 * p3[0]
    y = u**3 * p0[1] + 3 * u**2 * t * p1[1] + 3 * u * t**2 * p2[1] + t**3 * p3[1]
    return x, y
