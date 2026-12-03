"""Record anonymized real user input and fit a Persona from it.

Privacy-safe by design: never stores plaintext typed characters on disk
(only records ``cls: "char" | "backspace" | "other"`` plus press/release
timestamps for Dwell/Flight calibration). Fixes the missing ``import time``.
"""

import json
import math
from pathlib import Path
import statistics
import time

from ._persona import Persona

_REF_KEY_INTERVAL = 0.10
_REF_CRUISE_SPEED = 780.0
_REF_TYPO_RATE = 0.03
_REF_WIGGLE = 0.8
_NON_CHAR = {"backspace", "enter", "space", "shift", "tab", "esc", "caps_lock"}


def _classify_key(key):
    name = getattr(key, "char", None)
    if name is not None and len(name) == 1 and name.isprintable():
        return "char"
    s = str(key).replace("Key.", "").lower()
    if s == "backspace":
        return "backspace"
    return "other"


def record(seconds, out_path):
    """Record anonymized mouse moves, clicks, and key press/release timing
    for *seconds*, then dump to *out_path* as JSON."""
    from pynput import keyboard, mouse

    events = []
    t0 = time.monotonic()

    def on_move(x, y):
        events.append({"t": time.monotonic() - t0, "type": "move", "x": x, "y": y})

    def on_click(x, y, button, pressed):
        if pressed:
            events.append({"t": time.monotonic() - t0, "type": "click", "x": x, "y": y})

    def on_press(key):
        events.append({"t": time.monotonic() - t0, "type": "key",
                       "cls": _classify_key(key), "state": "down"})

    def on_release(key):
        events.append({"t": time.monotonic() - t0, "type": "key",
                       "cls": _classify_key(key), "state": "up"})

    m_listener = mouse.Listener(on_move=on_move, on_click=on_click)
    k_listener = keyboard.Listener(on_press=on_press, on_release=on_release)
    m_listener.start()
    k_listener.start()
    print(f"recording anonymized timing for {seconds}s — type and move around normally...")
    time.sleep(seconds)
    m_listener.stop()
    k_listener.stop()
    Path(out_path).write_text(json.dumps(events), encoding="utf-8")
    print(f"{len(events)} events -> {out_path}")
    return out_path


def suggest_persona(source):
    """Fit a Persona from an anonymized (or legacy) recorded event file/list."""
    events = source if isinstance(source, list) else json.loads(
        Path(source).read_text(encoding="utf-8"))

    tempos = []
    keys = [e for e in events if e["type"] == "key" and e.get("state", "down") == "down"]
    moves = [e for e in events if e["type"] == "move"]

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
    chars = []
    backspaces = 0
    for e in keys:
        if "cls" in e:
            if e["cls"] == "char":
                chars.append(e)
            elif e["cls"] == "backspace":
                backspaces += 1
        else:
            k = str(e.get("key", ""))
            if k.lower() == "backspace":
                backspaces += 1
            elif k.lower() not in _NON_CHAR and len(k) == 1:
                chars.append(e)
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
    out = []
    for i in range(2, len(moves) - 2):
        a, b, c = moves[i - 2], moves[i], moves[i + 2]
        dt = c["t"] - a["t"]
        if not (0.01 < dt < 0.2):
            continue
        ax, ay, bx, by, cx, cy = a["x"], a["y"], b["x"], b["y"], c["x"], c["y"]
        dx, dy = cx - ax, cy - ay
        norm = math.hypot(dx, dy)
        if norm < 4:
            continue
        out.append(abs(dy * (bx - ax) - dx * (by - ay)) / norm)
    return out


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))
