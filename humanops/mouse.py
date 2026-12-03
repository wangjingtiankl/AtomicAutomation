"""Human-like mouse movement, clicking, hovering, dragging.

Grounded in motor-control findings:
- Fitts' law timing (distance & target width)
- Minimum-jerk velocity profile with single-stroke fast-in/slow-out skew
- 2/3 power law curvature deceleration
- Hardware-faithful ~125Hz polling cadence (8ms ± 5%)
- 8-12 Hz physiological tremor
- Ballistic main stroke + corrective submovement + occasional overshoot
- 2D truncated Gaussian click distribution inside Target bounding boxes
  and smooth multi-step micro-slip during button hold
- Pure plan_stroke() / plan_move_to() generators decoupled from execution
"""

from bisect import bisect
import math
import time

from . import _persona, _random, _session
from ._backend import (
    hold_mouse as _hold_mouse,
    move_to as _move_to,
    position as _position,
)
from ._random import chance, clamp, jitter, randint, spread
from ._target import Target
from ._win32 import high_res_timer, precise_sleep
from .plan import ActionStep, run_plan


def plan_stroke(start, end, dist, *, quick=False, pace=1.0, tremor=1.0,
                pauses=0, width=60.0):
    """Pure generator producing ``ActionStep`` items for one smooth stroke
    without sleeping or touching the OS."""
    duration = (_fitts(dist, width) * jitter(1.0, 0.18, minimum=0.55) * pace
                * _session.slowdown() * _persona.tempo())
    if quick:
        duration *= 0.5
    dt_target = 0.008  # 125Hz hardware polling baseline
    steps = max(4, int(duration / dt_target))
    skew = spread(0.75, 0.95)
    c1, c2 = _control_points(start, end, dist)
    warp = _curvature_warp(start, c1, c2, end)
    pause_at = {randint(1, steps - 1) for _ in range(pauses)}
    phase = spread(0, 2 * math.pi)
    omega = spread(8, 12) * 2 * math.pi
    dx, dy = end[0] - start[0], end[1] - start[1]
    norm = math.hypot(dx, dy) or 1.0
    perp = (-dy / norm, dx / norm)

    out = []
    for i in range(1, steps + 1):
        frac = i / steps
        s = frac ** skew
        u = warp(_min_jerk(min(s, 1.0)))
        px, py = _bezier(start, c1, c2, end, u)
        step_dt = dt_target * spread(0.95, 1.05)  # hardware-faithful narrow jitter
        amp = (0.35 + dist * 0.002) * tremor * (1.0 - frac) ** 1.5
        phase += omega * step_dt
        wobble = math.sin(phase) * amp + jitter(0.0, amp * 0.25)
        out.append(ActionStep(
            "move_to",
            (px + perp[0] * wobble, py + perp[1] * wobble),
            delay_after=step_dt,
            precise=True,
        ))
        if i in pause_at:
            out.append(ActionStep(
                "noop",
                delay_after=_random.lognormal(0.1, 0.5, minimum=0.04),
                precise=False,
            ))
    return out


def plan_move_to(x, y=None, *, start=None, width=60.0):
    """Pure generator for a complete human_move_to trajectory."""
    cur = start if start is not None else _position()
    if isinstance(x, Target):
        target = _sample_target_point(x, cur)
        width = max(8.0, float(min(x.w, x.h)))
    else:
        target = (float(x), float(y))

    dist = math.dist(cur, target)
    if dist < 2:
        return [ActionStep("move_to", target)]

    plan = []
    if chance(0.7):
        plan.append(ActionStep(
            "noop",
            delay_after=_random.lognormal(0.22 * _persona.tempo(), 0.4, minimum=0.06),
        ))

    unsteady = _persona.unsteadiness()
    over = _overshoot_amount(dist, unsteady)
    aim = _extend(cur, target, over) if over else _aim_point(target, dist, unsteady)
    plan.extend(plan_stroke(cur, aim, math.dist(cur, aim), width=width, tremor=unsteady))
    if over:
        plan.extend(plan_stroke(aim, target, math.dist(aim, target), quick=True))
    else:
        err = math.dist(aim, target)
        if err >= 1.5:
            plan.extend(plan_stroke(aim, target, err, quick=True))

    if chance(0.25):
        plan.append(ActionStep("noop", delay_after=spread(0.04, 0.15)))
    return plan


def human_move_to(x, y=None, *, width=60.0):
    """Move from the current position to (x, y) — or a Target — along a
    smooth human-like trajectory."""
    steps = plan_move_to(x, y, width=width)
    run_plan(
        steps,
        sleep_fn=time.sleep,
        precise_sleep_fn=precise_sleep,
        use_high_res_timer=True,
    )


def nudge(dx, dy):
    """A tiny quick stroke instead of an instantaneous teleport."""
    px, py = _position()
    dist = math.hypot(dx, dy)
    if dist < 0.5:
        return
    steps = plan_stroke((px, py), (px + dx, py + dy), dist, quick=True, tremor=0.5)
    run_plan(
        steps,
        sleep_fn=time.sleep,
        precise_sleep_fn=precise_sleep,
        use_high_res_timer=True,
    )


def human_click(x, y=None, *, button="left", clicks=1, target_size=None):
    """Move like a human, settle, then press."""
    if isinstance(x, Target):
        t = x
        px, py = _sample_target_point(t, _position())
        tsize = target_size or max(8.0, float(min(t.w, t.h)))
    else:
        px, py = float(x), float(y)
        tsize = target_size or 60.0

    human_move_to(px, py, width=tsize)
    if chance(0.45):
        nudge(spread(-1.5, 1.5), spread(-1.5, 1.5))
        time.sleep(spread(0.01, 0.03))
    time.sleep(jitter(0.085, 0.035, minimum=0.02))
    for n in range(clicks):
        _press_button(button)
        if n < clicks - 1:
            time.sleep(spread(0.08, 0.16))


def human_hover(x, y=None, *, dwell=None):
    """Move somewhere and linger — tooltips, menu reveals, reading."""
    human_move_to(x, y)
    if dwell is None:
        dwell = _random.lognormal(0.8 * _persona.tempo(), 0.5, minimum=0.2)
    time.sleep(dwell)


def human_drag(start, end, *, button="left"):
    """Press at *start*, drag to *end*, release — guarded against stuck buttons."""
    if isinstance(start, Target):
        start = _sample_target_point(start, _position())
    if isinstance(end, Target):
        end = _sample_target_point(end, start)

    if chance(0.5):
        dx, dy = end[0] - start[0], end[1] - start[1]
        norm = math.hypot(dx, dy) or 1.0
        back = spread(3, 9)
        nudge(-dx / norm * back, -dy / norm * back)
    human_move_to(*start)
    time.sleep(jitter(0.12, 0.05, minimum=0.05))
    with _hold_mouse(button):
        time.sleep(jitter(0.06, 0.02, minimum=0.03))
        nudge(spread(-1.5, 1.5), spread(-1.5, 1.5))
        steps = plan_stroke(
            start, end, math.dist(start, end),
            pace=1.6, tremor=0.3 * _persona.unsteadiness(),
            pauses=randint(0, 2),
        )
        run_plan(
            steps,
            sleep_fn=time.sleep,
            precise_sleep_fn=precise_sleep,
            use_high_res_timer=True,
        )
        time.sleep(jitter(0.1, 0.04, minimum=0.04))
    if chance(0.4):
        nudge(spread(-2, 2), spread(-2, 2))
        time.sleep(spread(0.05, 0.2))


def _press_button(button):
    with _hold_mouse(button):
        hold = _random.lognormal(0.09 * _persona.tempo(), 0.3, minimum=0.035)
        if chance(0.30) and hold > 0.05:
            first = hold * spread(0.35, 0.55)
            time.sleep(first)
            px, py = _position()
            sx, sy = spread(-1.2, 1.2), spread(-1.2, 1.2)
            # Smooth 3-step micro-interpolation instead of a single-frame jump
            sub_steps = 3
            step_dt = min(0.008, max(0.004, (hold - first) / (sub_steps + 1)))
            for k in range(1, sub_steps + 1):
                frac = k / sub_steps
                _move_to(px + sx * frac, py + sy * frac)
                precise_sleep(step_dt)
            rem = hold - first - step_dt * sub_steps
            if rem > 0.005:
                time.sleep(rem)
        else:
            time.sleep(hold)


def _sample_target_point(t: Target, start):
    cx, cy = t.x + t.w / 2.0, t.y + t.h / 2.0
    dx, dy = start[0] - cx, start[1] - cy
    norm = math.hypot(dx, dy) or 1.0
    bias_x = (dx / norm) * min(6.0, t.w * 0.06)
    bias_y = (dy / norm) * min(6.0, t.h * 0.06)
    sx, sy = max(0.5, t.w * 0.16), max(0.5, t.h * 0.16)
    margin_x, margin_y = t.w * 0.2, t.h * 0.2
    px = clamp(jitter(cx + bias_x, sx), t.x + margin_x, t.x + t.w - margin_x)
    py = clamp(jitter(cy + bias_y, sy), t.y + margin_y, t.y + t.h - margin_y)
    return (px, py)


def _aim_point(target, dist, unsteady):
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
    """Backward-compatible helper executing ``plan_stroke`` synchronously."""
    steps = plan_stroke(
        start, end, dist, quick=quick, pace=pace,
        tremor=tremor, pauses=pauses, width=width,
    )
    run_plan(
        steps,
        sleep_fn=time.sleep,
        precise_sleep_fn=precise_sleep,
        use_high_res_timer=True,
    )


def _fitts(dist, width=60.0):
    return min(1.8, 0.13 + 0.09 * math.log2(dist / max(1.0, width) + 1))


def _min_jerk(u):
    return 10 * u**3 - 15 * u**4 + 6 * u**5


def _curvature_warp(start, c1, c2, end, *, grid=48, strength=None):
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
        k = abs(2 * cross / (n1 * n2 * (n1 + n2)))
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
