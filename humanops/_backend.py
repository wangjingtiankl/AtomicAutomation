"""Pluggable input backend funnel with stuck-key safety guardrails.

All primitive physical OS actions go through here. Backends implement the
``InputBackend`` protocol:

    SendInputBackend  — native Win32 SendInput (relative mouse deltas with
                        sub-pixel accumulator, hardware scan codes with
                        KEYEVENTF_EXTENDEDKEY, UTF-16 surrogate-pair
                        KEYEVENTF_UNICODE, true WHEEL_DELTA=120)
    HIDBridgeBackend  — abstract transport hook for USB HID hardware
                        emulators with optional closed-loop gain calibration
    DryRunBackend     — logs via standard logging without touching the screen
"""

import atexit
from contextlib import contextmanager
import logging
import time
from typing import Protocol, runtime_checkable

from ._context import current_context
from ._win32 import IS_WIN, ensure_dpi_aware, virtual_screen_rect

_logger = logging.getLogger("humanops.backend")
_WHEEL_DELTA = 120

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008


class FailSafeAbort(RuntimeError):
    """Raised when the cursor hits the top-left virtual-screen failsafe corner."""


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


# ---- Win32 virtual key / extended key / UTF-16 helpers ------------------

_VK_MAP = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1,
    "ctrl": 0x11, "control": 0x11, "lctrl": 0xA2, "rctrl": 0xA3,
    "alt": 0x12, "lalt": 0xA4, "ralt": 0xA5,
    "pause": 0x13, "caps_lock": 0x14, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, " ": 0x20,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "insert": 0x2D, "delete": 0x2E, "win": 0x5B, "winleft": 0x5B, "winright": 0x5C,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF,
    "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}

_EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24,  # PageUp, PageDown, End, Home
    0x25, 0x26, 0x27, 0x28,  # Left, Up, Right, Down
    0x2D, 0x2E,              # Insert, Delete
    0x5B, 0x5C,              # Left/Right Win
    0xA3, 0xA5,              # Right Ctrl, Right Alt
}


def _vk_for_key(key):
    if key == " ":
        return 0x20
    k = key.lower()
    if k in _VK_MAP:
        return _VK_MAP[k]
    if len(key) == 1:
        if "a" <= k <= "z":
            return ord(k.upper())
        if "0" <= k <= "9":
            return ord(k)
    return None


def _is_extended_vk(vk):
    return vk in _EXTENDED_VKS


def _utf16_code_units(text):
    """Yield 16-bit unsigned UTF-16LE code units (handles emoji/non-BMP surrogate pairs)."""
    raw = text.encode("utf-16-le")
    for i in range(0, len(raw), 2):
        yield int.from_bytes(raw[i:i + 2], "little")


class SendInputBackend:
    """Native Win32 SendInput backend with multi-monitor failsafe,
    sub-pixel accumulation, extended scan codes, and UTF-16 surrogate pairs.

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

    def _check_failsafe(self, pos=None):
        """Check failsafe relative to virtual desktop top-left (supports negative
        coordinates on secondary monitors positioned left/above the primary)."""
        if not self.failsafe:
            return pos if pos is not None else self.position()
        px, py = pos if pos is not None else self.position()
        vx, vy, _, _ = virtual_screen_rect()
        if px <= vx + 1 and py <= vy + 1:
            self.release_all()
            raise FailSafeAbort(f"Failsafe triggered at virtual-screen corner ({vx}, {vy})")
        return (px, py)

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

    def _emit_rel(self, dx, dy):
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

    def move_rel(self, dx, dy):
        px, py = self._check_failsafe()
        if not IS_WIN:
            self._get_pg().moveTo(px + dx, py + dy)
            return
        self._emit_rel(dx, dy)

    def move_to(self, x, y):
        px, py = self._check_failsafe()
        if not IS_WIN:
            self._get_pg().moveTo(x, y)
            return
        self._emit_rel(x - px, y - py)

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

    def _key_inputs(self, key, *, key_up=False):
        up_flag = KEYEVENTF_KEYUP if key_up else 0
        vk = _vk_for_key(key)
        if vk is not None:
            scan = self._u32.MapVirtualKeyW(vk, 0)
            flags = KEYEVENTF_SCANCODE | up_flag
            if _is_extended_vk(vk):
                flags |= KEYEVENTF_EXTENDEDKEY
            inp = self._INPUT(type=1)
            inp.union.ki = self._KEYBDINPUT(wVk=0, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
            return [inp]
        if len(key) == 1:
            out = []
            for unit in _utf16_code_units(key):
                inp = self._INPUT(type=1)
                inp.union.ki = self._KEYBDINPUT(
                    wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE | up_flag, time=0, dwExtraInfo=0
                )
                out.append(inp)
            return out
        return []

    def key_down(self, key):
        self._check_failsafe()
        self._held_keys.add(key)
        if not IS_WIN:
            self._get_pg().keyDown(key)
            return
        inps = self._key_inputs(key, key_up=False)
        if inps:
            self._send(*inps)

    def key_up(self, key):
        self._held_keys.discard(key)
        if not IS_WIN:
            self._get_pg().keyUp(key)
            return
        inps = self._key_inputs(key, key_up=True)
        if inps:
            self._send(*inps)

    def press(self, key):
        self.key_down(key)
        self.key_up(key)

    def write(self, text):
        self._check_failsafe()
        if not IS_WIN:
            self._get_pg().write(text, interval=0)
            return
        for unit in _utf16_code_units(text):
            down = self._INPUT(type=1)
            down.union.ki = self._KEYBDINPUT(
                wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0
            )
            up = self._INPUT(type=1)
            up.union.ki = self._KEYBDINPUT(
                wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0
            )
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

    Supports closed-loop gain calibration when ``position_fn`` is supplied:
    tracks actual OS cursor displacement vs sent HID deltas and adapts
    ``gain_x``/``gain_y`` to compensate for OS pointer sensitivity/EPP.
    """

    def __init__(self, send_event, *, position_fn=None, closed_loop=True, alpha=0.25):
        self._send_event = send_event
        self._pos_fn = position_fn
        self._closed_loop = bool(closed_loop and position_fn is not None)
        self._alpha = float(alpha)
        self._gain_x = 1.0
        self._gain_y = 1.0
        self._rem_x = 0.0
        self._rem_y = 0.0
        self._last_pos = (0.0, 0.0)
        self._held_keys: set[str] = set()
        self._held_buttons: set[str] = set()

    @property
    def gain(self):
        return (self._gain_x, self._gain_y)

    def position(self):
        if self._pos_fn is not None:
            self._last_pos = tuple(float(v) for v in self._pos_fn())
        return self._last_pos

    def move_rel(self, dx, dy):
        before = self.position() if self._closed_loop else self._last_pos
        self._rem_x += dx / self._gain_x
        self._rem_y += dy / self._gain_y
        ix, iy = int(round(self._rem_x)), int(round(self._rem_y))
        if ix == 0 and iy == 0:
            return
        self._rem_x -= ix
        self._rem_y -= iy
        self._send_event({"op": "move_rel", "dx": ix, "dy": iy})
        if self._closed_loop:
            after = self.position()
            obs_dx, obs_dy = after[0] - before[0], after[1] - before[1]
            if abs(ix) >= 4 and obs_dx * ix > 0:
                ratio = max(0.2, min(5.0, obs_dx / ix))
                self._gain_x = self._gain_x * (1.0 - self._alpha) + ratio * self._alpha
            if abs(iy) >= 4 and obs_dy * iy > 0:
                ratio = max(0.2, min(5.0, obs_dy / iy))
                self._gain_y = self._gain_y * (1.0 - self._alpha) + ratio * self._alpha
        else:
            self._last_pos = (self._last_pos[0] + dx, self._last_pos[1] + dy)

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


def _log_dry(action):
    _logger.debug("[dry] %s", action)


_log_action = _log_dry
_log = _log_dry


def _guard_action():
    ctx = current_context()
    ctx.check_cancelled()
    ctx.check_focus()
    return ctx


def _record(kind, value):
    ctx = current_context()
    t = ctx.trace
    if t is not None:
        t.append((time.monotonic(), kind, value))


def __getattr__(name):
    if name == "dry_run":
        return current_context().dry_run
    if name == "trace":
        return current_context().trace
    if name == "_last_pos":
        return current_context().last_pos
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def position():
    ctx = current_context()
    if ctx.dry_run:
        return ctx.last_pos
    ctx.last_pos = _get_live_backend().position()
    return ctx.last_pos


def move_to(x, y):
    ctx = _guard_action()
    _record("move", (x, y))
    if ctx.dry_run:
        ctx.last_pos = (float(x), float(y))
        _log_dry(f"move_to({x:.0f}, {y:.0f})")
        return
    _get_live_backend().move_to(x, y)
    ctx.last_pos = (float(x), float(y))


def move_rel(dx, dy):
    ctx = _guard_action()
    nx, ny = ctx.last_pos[0] + dx, ctx.last_pos[1] + dy
    _record("move", (nx, ny))
    if ctx.dry_run:
        ctx.last_pos = (nx, ny)
        _log_dry(f"move_rel({dx:.1f}, {dy:.1f})")
        return
    _get_live_backend().move_rel(dx, dy)
    ctx.last_pos = (nx, ny)


def mouse_down(button="left"):
    ctx = _guard_action()
    _record("mouse_down", button)
    if ctx.dry_run:
        _log_dry(f"mouse_down({button!r})")
        return
    _get_live_backend().mouse_down(button)


def mouse_up(button="left"):
    ctx = current_context()
    _record("mouse_up", button)
    if ctx.dry_run:
        _log_dry(f"mouse_up({button!r})")
        return
    _get_live_backend().mouse_up(button)


def click(button="left", clicks=1, interval=0.0):
    ctx = _guard_action()
    _record("click", (*ctx.last_pos, button))
    if ctx.dry_run:
        _log_dry(f"click({button!r}, clicks={clicks})")
        return
    _get_live_backend().click(button, clicks=clicks, interval=interval)


def key_down(key):
    ctx = _guard_action()
    shown = "***" if ctx.redact else key
    _record("key_down", shown)
    if ctx.dry_run:
        _log_dry(f"key_down({shown!r})")
        return
    _get_live_backend().key_down(key)


def key_up(key):
    ctx = current_context()
    shown = "***" if ctx.redact else key
    _record("key_up", shown)
    if ctx.dry_run:
        _log_dry(f"key_up({shown!r})")
        return
    _get_live_backend().key_up(key)


def press(key):
    ctx = _guard_action()
    shown = "***" if ctx.redact else key
    _record("press", shown)
    if ctx.dry_run:
        _log_dry(f"press({shown!r})")
        return
    _get_live_backend().press(key)


def write(text):
    ctx = _guard_action()
    shown = "***" if ctx.redact else text
    _record("write", shown)
    if ctx.dry_run:
        _log_dry(f"write({shown!r})")
        return
    _get_live_backend().write(text)


def scroll(notches):
    ctx = _guard_action()
    _record("scroll", notches)
    if ctx.dry_run:
        _log_dry(f"scroll({notches})")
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
