"""Record real user input and fit a Persona from it.

Recording needs pynput (``pip install pynput``). The fitting is
deliberately coarse — treat the suggested Persona as a starting point
and adjust by feel; the point is that your parameters come from a
real person's behaviour instead of hand-picked constants.

Usage:
    from humanops import calibrate
    calibrate.record(30, "me.jsonl")       # type & move around for 30s
    me = calibrate.suggest_persona("me.jsonl")
    print(me)
    humanops.set_persona(me)
"""

import json
import math
import statistics
from pathlib import Path

from ._persona import Persona

# our model's reference constants — the "average person" the library
# ships with. Fitting divides observed behaviour by these.
_REF_KEY_INTERVAL = 0.10       # s per key, prose rhythm
_REF_CRUISE_SPEED = 780.0      # px/s, median across typical moves
_REF_TYPO_RATE = 0.03          # corrections per character
_REF_WIGGLE = 0.8              # px, median lateral jitter
_NON_CHAR = {"backspace", "enter", "space", "shift", "tab", "esc", "caps_lock"}


def record(seconds, out_path):
    """Record mouse moves, clicks and key presses for *seconds*, then
    dump them to *out_path* as JSON. The screen is not touched."""
    from pynput import keyboard, mouse

    events = []
    t0 = time.monotonic()

    def on_move(x, y):
        events.append({"t": time.monotonic() - t0, "type": "move", "x": x, "y": y})

    def on_click(x, y, button, pressed):
        if pressed:
            events.append({"t": time.monotonic() - t0, "type": "click",
                           "x": x, "y": y})

    def on_key(key):
        name = getattr(key, "char", None) or str(key).replace("Key.", "")
        events.append({"t": time.monotonic() - t0, "type": "key", "key": name})

    m_listener = mouse.Listener(on_move=on_move, on_click=on_click)
    k_listener = keyboard.Listener(on_press=on_key)
    m_listener.start()
    k_listener.start()
    print(f"recording for {seconds}s — type and move around like usual...")
    time.sleep(seconds)
    m_listener.stop()
    k_listener.stop()
    Path(out_path).write_text(json.dumps(events), encoding="utf-8")
    print(f"{len(events)} events -> {out_path}")
    return out_path


def suggest_persona(source):
    """Fit a Persona from a recorded file (or an event list).

    tempo from median key interval and mouse cruise speed, typo_prone
    from the backspace ratio, precision from lateral path jitter.
    """
    events = source if isinstance(source, list) else json.loads(
        Path(source).read_text(encoding="utf-8"))

    tempos = []
    keys = [e for e in events if e["type"] == "key"]
    moves = [e for e in events if e["type"] == "move"]
    clicks = [e for e in events if e["type"] == "click"]

    intervals = [b["t"] - a["t"] for a, b in zip(keys, keys[1:])
                 if 0.012 < b["t"] - a["t"] < 2.0]
    if len(intervals) >= 20:
        tempos.append(statistics.median(intervals) / _REF_KEY_INTERVAL)

    speeds = []
    for a, b in zip(moves, moves[1:]):
        dt = b["t"] - a["t"]
        if 0.004 < dt < 0.1:
            d = math.hypot(b["x"] - a["x"], b["y"] - a["y"])
            if d > 2:
                speeds.append(d / dt)
    if len(speeds) >= 50:
        tempos.append(_REF_CRUISE_SPEED / statistics.median(speeds))

    tempo = _clamp(statistics.median(tempos), 0.5, 2.0) if tempos else 1.0

    typo_prone = 1.0
    chars = [e for e in keys if e["key"].lower() not in _NON_CHAR and len(e["key"]) == 1]
    backspaces = sum(1 for e in keys if e["key"] == "backspace")
    if len(chars) >= 100:
        typo_prone = _clamp((backspaces / len(chars)) / _REF_TYPO_RATE, 0.3, 3.0)

    precision = 1.0
    wiggles = _lateral_jitter(moves)
    if len(wiggles) >= 50:
        precision = _clamp(_REF_WIGGLE / max(statistics.median(wiggles), 0.05),
                           0.5, 2.0)

    return Persona(tempo=tempo, precision=precision, typo_prone=typo_prone,
                   name="calibrated")


def _lateral_jitter(moves):
    """Median distance of each point from the chord two samples either
    side — a cheap high-frequency wiggle estimate."""
    out = []
    for i in range(2, len(moves) - 2):
        a, b, c = moves[i - 2], moves[i], moves[i + 2]
        dt = c["t"] - a["t"]
        if not (0.01 < dt < 0.2):
            continue
        ax, ay, bx, by, cx, cy = a["x"], a["y"], b["x"], b["y"], c["x"], c["y"]
        dx, dy = cx - ax, cy - ay
        norm = math.hypot(dx, dy)
        if norm < 4:      # stationary hand: skip, jitter there is noise
            continue
        out.append(abs(dy * (bx - ax) - dx * (by - ay)) / norm)
    return out


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))
