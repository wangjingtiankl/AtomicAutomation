"""Pluggable input backend funnel with stuck-key safety guardrails.

All primitive physical OS actions go through here. Backends implement the
``InputBackend`` protocol:

    SendInputBackend  — native Win32 SendInput (relative mouse deltas with
                        sub-pixel accumulator, hardware scan codes,
                        KEYEVENTF_UNICODE fallback, true WHEEL_DELTA=120)
    HIDBridgeBackend  — abstract transport hook for USB HID hardware
                        emulators (zero changes to upper motion/typing)
    DryRunBackend     — logs to stderr without touching the screen

Every key_down / mouse_down is tracked in an active held-input set and
automatically released via ``hold_key`` / ``hold_mouse`` context managers
and an ``atexit`` hook so crashes or FailSafe aborts never leave keys stuck.
"""

import atexit
from contextlib import contextmanager
import sys
import time
from typing import Protocol, runtime_checkable

from ._context import current_context
from ._win32 import IS_WIN, ensure_dpi_aware

_WHEEL_DELTA = 120


class FailSafeAbort(RuntimeError):
    """Raised when the cursor hits the top-left failsafe corner."""


@runtime_checkable
class InputBackend(Protocol):
    def position(self) -> tuple[float, float]: ...
    def move_to(self, x: float, y: float) -> None: ...
    def move_rel(self, dx: float, dy: float) -> None: ...
    def mouse_down(self, button: str = "left") -> None: ...
    def mouse_up(self, button: str = "left") -> None: ...
    def click(self, button: str = "left", clicks: int = 1, interval: float = 0.0) -> None: ...
    def key_down(self, key: str) -> None: ...
    def key_up(self, key: str) -> None: ...
    def press(self, key: str) -> None: ...
    def write(self, text: str) -> None: ...
    def scroll(self, notches: float) -> None: ...
    def release_all(self) -> None: ...


# ---- Win32 SendInput structures (imported lazily on Windows) ------------

_VK_MAP = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12,
    "pause": 0x13, "caps_lock": 0x14, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "pageup": 0x21, "pagedown": 0x22, "end": 0x23,
    "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "insert": 0x2D, "delete": 0x2E, "win": 0x5B, "winleft": 0x5B,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


def _vk_for_key(key):
    k = key.lower()
    if k in _VK_MAP:
        return _VK_MAP[k]
    if len(key) == 1:
        if "a" <= k <= "z":
            return ord(k.upper())
        if "0" <= k <= "9":
            return ord(k)
    return None


class SendInputBackend:
    """Native Win32 SendInput backend with failsafe & sub-pixel accumulation.

    Falls back to pyautogui on non-Windows platforms if installed.
    """

    def __init__(self, *, failsafe=True):
        self.failsafe = failsafe
        self._rem_x = 0.0
        self._rem_y = 0.0
        self._held_keys: set[str] = set()
        self._held_buttons: set[str] = set()
        self._pg = None
        if IS_WIN:
            ensure_dpi_aware()
            self._init_win32()

    def _init_win32(self):
        import ctypes
        import ctypes.wintypes as wt

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", wt.LONG),
                ("dy", wt.LONG),
                ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wt.WORD),
                ("wScan", wt.WORD),
                ("dwFlags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [
                ("uMsg", wt.DWORD),
                ("wParamL", wt.WORD),
                ("wParamH", wt.WORD),
            ]

        class _INPUT_UNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wt.DWORD), ("union", _INPUT_UNION)]

        self._ctypes = ctypes
        self._wt = wt
        self._u32 = ctypes.windll.user32
        self._INPUT = INPUT
        self._MOUSEINPUT = MOUSEINPUT
        self._KEYBDINPUT = KEYBDINPUT
        self._u32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self._u32.SendInput.restype = wt.UINT

    def _send(self, *inputs):
        arr = (self._INPUT * len(inputs))(*inputs)
        self._u32.SendInput(len(inputs), arr, self._ctypes.sizeof(self._INPUT))

    def _check_failsafe(self):
        if not self.failsafe:
            return
        px, py = self.position()
        if px <= 1 and py <= 1:
            self.release_all()
            raise FailSafeAbort("Failsafe triggered at top-left corner (0, 0)")

    def _get_pg(self):
        if self._pg is None:
            import pyautogui

            pyautogui.FAILSAFE = self.failsafe
            pyautogui.PAUSE = 0
            self._pg = pyautogui
        return self._pg

    def position(self):
        if not IS_WIN:
            p = self._get_pg().position()
            return (float(p.x), float(p.y))
        pt = self._wt.POINT()
        self._u32.GetCursorPos(self._ctypes.byref(pt))
        return (float(pt.x), float(pt.y))

    def move_rel(self, dx, dy):
        self._check_failsafe()
        if not IS_WIN:
            px, py = self.position()
            self._get_pg().moveTo(px + dx, py + dy)
            return
        self._rem_x += dx
        self._rem_y += dy
        ix, iy = int(round(self._rem_x)), int(round(self._rem_y))
        if ix == 0 and iy == 0:
            return
        self._rem_x -= ix
        self._rem_y -= iy
        inp = self._INPUT(type=0)
        inp.union.mi = self._MOUSEINPUT(dx=ix, dy=iy, mouseData=0, dwFlags=0x0001, time=0, dwExtraInfo=0)
        self._send(inp)

    def move_to(self, x, y):
        self._check_failsafe()
        if not IS_WIN:
            self._get_pg().moveTo(x, y)
            return
        px, py = self.position()
        dx, dy = x - px, y - py
        if abs(dx) <= 1.0 and abs(dy) <= 1.0:
            self.move_rel(dx, dy)
            return
        ix, iy = int(round(dx)), int(round(dy))
        inp = self._INPUT(type=0)
        inp.union.mi = self._MOUSEINPUT(dx=ix, dy=iy, mouseData=0, dwFlags=0x0001, time=0, dwExtraInfo=0)
        self._send(inp)

    def mouse_down(self, button="left"):
        self._check_failsafe()
        self._held_buttons.add(button)
        if not IS_WIN:
            self._get_pg().mouseDown(button=button)
            return
        flag = {"left": 0x0002, "right": 0x0008, "middle": 0x0020}.get(button, 0x0002)
        inp = self._INPUT(type=0)
        inp.union.mi = self._MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flag, time=0, dwExtraInfo=0)
        self._send(inp)

    def mouse_up(self, button="left"):
        self._held_buttons.discard(button)
        if not IS_WIN:
            self._get_pg().mouseUp(button=button)
            return
        flag = {"left": 0x0004, "right": 0x0010, "middle": 0x0040}.get(button, 0x0004)
        inp = self._INPUT(type=0)
        inp.union.mi = self._MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flag, time=0, dwExtraInfo=0)
        self._send(inp)

    def click(self, button="left", clicks=1, interval=0.0):
        for i in range(clicks):
            self.mouse_down(button)
            self.mouse_up(button)
            if i < clicks - 1 and interval > 0:
                time.sleep(interval)

    def key_down(self, key):
        self._check_failsafe()
        self._held_keys.add(key)
        if not IS_WIN:
            self._get_pg().keyDown(key)
            return
        vk = _vk_for_key(key)
        if vk is not None:
            scan = self._u32.MapVirtualKeyW(vk, 0)
            inp = self._INPUT(type=1)
            inp.union.ki = self._KEYBDINPUT(wVk=0, wScan=scan, dwFlags=0x0008, time=0, dwExtraInfo=0)
            self._send(inp)
        elif len(key) == 1:
            inp = self._INPUT(type=1)
            inp.union.ki = self._KEYBDINPUT(wVk=0, wScan=ord(key), dwFlags=0x0004, time=0, dwExtraInfo=0)
            self._send(inp)

    def key_up(self, key):
        self._held_keys.discard(key)
        if not IS_WIN:
            self._get_pg().keyUp(key)
            return
        vk = _vk_for_key(key)
        if vk is not None:
            scan = self._u32.MapVirtualKeyW(vk, 0)
            inp = self._INPUT(type=1)
            inp.union.ki = self._KEYBDINPUT(wVk=0, wScan=scan, dwFlags=0x0008 | 0x0002, time=0, dwExtraInfo=0)
            self._send(inp)
        elif len(key) == 1:
            inp = self._INPUT(type=1)
            inp.union.ki = self._KEYBDINPUT(wVk=0, wScan=ord(key), dwFlags=0x0004 | 0x0002, time=0, dwExtraInfo=0)
            self._send(inp)

    def press(self, key):
        self.key_down(key)
        self.key_up(key)

    def write(self, text):
        if not IS_WIN:
            self._get_pg().write(text, interval=0)
            return
        for ch in text:
            down = self._INPUT(type=1)
            down.union.ki = self._KEYBDINPUT(wVk=0, wScan=ord(ch), dwFlags=0x0004, time=0, dwExtraInfo=0)
            up = self._INPUT(type=1)
            up.union.ki = self._KEYBDINPUT(wVk=0, wScan=ord(ch), dwFlags=0x0004 | 0x0002, time=0, dwExtraInfo=0)
            self._send(down, up)

    def scroll(self, notches):
        self._check_failsafe()
        if not IS_WIN:
            self._get_pg().scroll(int(round(notches)))
            return
        delta = int(round(notches * _WHEEL_DELTA))
        inp = self._INPUT(type=0)
        inp.union.mi = self._MOUSEINPUT(dx=0, dy=0, mouseData=delta & 0xFFFFFFFF, dwFlags=0x0800, time=0, dwExtraInfo=0)
        self._send(inp)

    def release_all(self):
        for k in list(self._held_keys):
            try:
                self.key_up(k)
            except Exception:
                pass
        for b in list(self._held_buttons):
            try:
                self.mouse_up(b)
            except Exception:
                pass


class HIDBridgeBackend:
    """Pluggable transport adapter for external USB HID hardware bridges
    (e.g. RP2040 / Arduino / KVM-over-IP serial-to-HID gadgets).

    Pass any ``send_event(dict)`` callable; upper-layer mouse/typing/scroll
    algorithms work unchanged while OS sees real USB HID interrupts.
    """

    def __init__(self, send_event, *, position_fn=None):
        self._send_event = send_event
        self._pos_fn = position_fn
        self._last_pos = (0.0, 0.0)
        self._held_keys: set[str] = set()
        self._held_buttons: set[str] = set()

    def position(self):
        if self._pos_fn is not None:
            self._last_pos = tuple(self._pos_fn())
        return self._last_pos

    def move_rel(self, dx, dy):
        self._last_pos = (self._last_pos[0] + dx, self._last_pos[1] + dy)
        self._send_event({"op": "move_rel", "dx": int(round(dx)), "dy": int(round(dy))})

    def move_to(self, x, y):
        px, py = self.position()
        self.move_rel(x - px, y - py)

    def mouse_down(self, button="left"):
        self._held_buttons.add(button)
        self._send_event({"op": "mouse_down", "button": button})

    def mouse_up(self, button="left"):
        self._held_buttons.discard(button)
        self._send_event({"op": "mouse_up", "button": button})

    def click(self, button="left", clicks=1, interval=0.0):
        for i in range(clicks):
            self.mouse_down(button)
            self.mouse_up(button)
            if i < clicks - 1 and interval > 0:
                time.sleep(interval)

    def key_down(self, key):
        self._held_keys.add(key)
        self._send_event({"op": "key_down", "key": key})

    def key_up(self, key):
        self._held_keys.discard(key)
        self._send_event({"op": "key_up", "key": key})

    def press(self, key):
        self.key_down(key)
        self.key_up(key)

    def write(self, text):
        for ch in text:
            self.press(ch)

    def scroll(self, notches):
        self._send_event({"op": "scroll", "notches": int(round(notches))})

    def release_all(self):
        for k in list(self._held_keys):
            self.key_up(k)
        for b in list(self._held_buttons):
            self.mouse_up(b)


# ---- Module-level facade (context-aware & backward compatible) ----------

_default_live_backend = None
_last_pos = (0.0, 0.0)


def _get_live_backend():
    global _default_live_backend
    ctx = current_context()
    if ctx.backend is not None:
        return ctx.backend
    if _default_live_backend is None:
        _default_live_backend = SendInputBackend()
    return _default_live_backend


def is_dry_run():
    return current_context().dry_run


def set_dry_run(on):
    current_context().dry_run = bool(on)


def set_backend(backend):
    current_context().backend = backend


def _log(action):
    print(f"[dry] {action}", file=sys.stderr, flush=True)


def _record(kind, value):
    t = current_context().trace
    if t is not None:
        t.append((time.monotonic(), kind, value))


def __getattr__(name):
    if name == "dry_run":
        return current_context().dry_run
    if name == "trace":
        return current_context().trace
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def position():
    global _last_pos
    if is_dry_run():
        return _last_pos
    _last_pos = _get_live_backend().position()
    return _last_pos


def move_to(x, y):
    global _last_pos
    _record("move", (x, y))
    if is_dry_run():
        _last_pos = (float(x), float(y))
        _log(f"move_to({x:.0f}, {y:.0f})")
        return
    _get_live_backend().move_to(x, y)
    _last_pos = (float(x), float(y))


def move_rel(dx, dy):
    global _last_pos
    nx, ny = _last_pos[0] + dx, _last_pos[1] + dy
    _record("move", (nx, ny))
    if is_dry_run():
        _last_pos = (nx, ny)
        _log(f"move_rel({dx:.1f}, {dy:.1f})")
        return
    _get_live_backend().move_rel(dx, dy)
    _last_pos = (nx, ny)


def mouse_down(button="left"):
    _record("mouse_down", button)
    if is_dry_run():
        _log(f"mouse_down({button!r})")
        return
    _get_live_backend().mouse_down(button)


def mouse_up(button="left"):
    _record("mouse_up", button)
    if is_dry_run():
        _log(f"mouse_up({button!r})")
        return
    _get_live_backend().mouse_up(button)


def click(button="left", clicks=1, interval=0.0):
    _record("click", (*_last_pos, button))
    if is_dry_run():
        _log(f"click({button!r}, clicks={clicks})")
        return
    _get_live_backend().click(button, clicks=clicks, interval=interval)


def key_down(key):
    _record("key_down", key)
    if is_dry_run():
        _log(f"key_down({key!r})")
        return
    _get_live_backend().key_down(key)


def key_up(key):
    _record("key_up", key)
    if is_dry_run():
        _log(f"key_up({key!r})")
        return
    _get_live_backend().key_up(key)


def press(key):
    _record("press", key)
    if is_dry_run():
        _log(f"press({key!r})")
        return
    _get_live_backend().press(key)


def write(text):
    _record("write", text)
    if is_dry_run():
        _log(f"write({text!r})")
        return
    _get_live_backend().write(text)


def scroll(notches):
    _record("scroll", notches)
    if is_dry_run():
        _log(f"scroll({notches})")
        return
    _get_live_backend().scroll(notches)


def release_all():
    if not is_dry_run() and _default_live_backend is not None:
        _default_live_backend.release_all()
    ctx = current_context()
    if ctx.backend is not None and hasattr(ctx.backend, "release_all"):
        ctx.backend.release_all()


@contextmanager
def hold_key(key):
    """Context manager guaranteeing key_up even on FailSafe or KeyboardInterrupt."""
    key_down(key)
    try:
        yield
    finally:
        key_up(key)


@contextmanager
def hold_mouse(button="left"):
    """Context manager guaranteeing mouse_up even on FailSafe or KeyboardInterrupt."""
    mouse_down(button)
    try:
        yield
    finally:
        mouse_up(button)


atexit.register(release_all)
