"""Single funnel for every real OS action.

All primitive actions go through here. Set ``dry_run = True`` to log
actions instead of touching pyautogui — useful for rehearsing a flow
before letting it near a real screen. pyautogui is imported lazily so
dry runs need no display/dependency.
"""

import sys
import time

dry_run = False

# Set to a list to record ("t", kind, value) for every action —
# see humanops.visualize for turning a trace into plots.
trace = None

_pyautogui = None
_last_pos = (0.0, 0.0)


def _pg():
    global _pyautogui
    if _pyautogui is None:
        import pyautogui

        # Keep the corner failsafe: slamming the mouse into the top-left
        # corner aborts the script instead of fighting the user.
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0  # all timing is handled by the humanops modules
        _pyautogui = pyautogui
    return _pyautogui


def _log(action):
    print(f"[dry] {action}", file=sys.stderr, flush=True)


def _record(kind, value):
    if trace is not None:
        trace.append((time.monotonic(), kind, value))


def position():
    global _last_pos
    if dry_run:
        return _last_pos
    p = _pg().position()
    _last_pos = (float(p.x), float(p.y))
    return _last_pos


def move_to(x, y):
    global _last_pos
    _record("move", (x, y))
    if dry_run:
        _last_pos = (x, y)
        _log(f"move_to({x:.0f}, {y:.0f})")
        return
    _pg().moveTo(x, y)


def mouse_down(button="left"):
    _record("mouse_down", button)
    if dry_run:
        _log(f"mouse_down({button!r})")
        return
    _pg().mouseDown(button=button)


def mouse_up(button="left"):
    _record("mouse_up", button)
    if dry_run:
        _log(f"mouse_up({button!r})")
        return
    _pg().mouseUp(button=button)


def click(button="left", clicks=1, interval=0.0):
    _record("click", button)
    if dry_run:
        _log(f"click({button!r}, clicks={clicks})")
        return
    _pg().click(button=button, clicks=clicks, interval=interval)


def key_down(key):
    _record("key_down", key)
    if dry_run:
        _log(f"key_down({key!r})")
        return
    _pg().keyDown(key)


def key_up(key):
    _record("key_up", key)
    if dry_run:
        _log(f"key_up({key!r})")
        return
    _pg().keyUp(key)


def press(key):
    _record("press", key)
    if dry_run:
        _log(f"press({key!r})")
        return
    _pg().press(key)


def write(text):
    _record("write", text)
    if dry_run:
        _log(f"write({text!r})")
        return
    _pg().write(text, interval=0)


_WHEEL_DELTA = 120  # one notch of wheel delta per the Win32 RAWINPUT contract


def scroll(notches):
    """Positive notches scroll up, negative scroll down (pyautogui convention).

    pyautogui's Windows backend passes `clicks` straight through as the
    mouse_event dwData wheel delta WITHOUT multiplying by WHEEL_DELTA,
    so scroll(-3) nudges the page 3/120 of a notch (~0.8px). Multiply
    here — the single funnel — so every caller gets true notches.
    """
    _record("scroll", notches)
    if dry_run:
        _log(f"scroll({notches})")
        return
    scale = _WHEEL_DELTA if sys.platform == "win32" else 1
    _pg().scroll(int(round(notches * scale)))
