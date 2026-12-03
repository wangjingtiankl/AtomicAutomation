"""Virtual input — act on controls WITHOUT touching the physical mouse/keyboard.

Uses UIA semantic patterns first, falling back to Win32 PostMessage.
Fixes the double-click triple-firing bug and shares safe EnumWindows via _win32.
"""

import time

from . import _backend
from ._target import Target
from ._win32 import IS_WIN, enum_visible_windows

__all__ = ["vclick", "vtype", "vscroll", "backend_of"]

_TOL = 3

WM_CHAR = 0x0102
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_RBUTTONDBLCLK = 0x0206
WM_MOUSEWHEEL = 0x020A
MK_LBUTTON = 0x0001


def _rect_of(ctrl):
    try:
        r = ctrl.BoundingRectangle
        return (r.left, r.top, r.right, r.bottom)
    except Exception:
        return None


def _match(ctrl, target):
    r = _rect_of(ctrl)
    if r is None:
        return False
    l, t, rr, b = r
    return (abs(l - target.x) <= _TOL and abs(t - target.y) <= _TOL
            and abs(rr - (target.x + target.w)) <= _TOL
            and abs(b - (target.y + target.h)) <= _TOL)


def _resolve(target, timeout=2.0):
    import uiautomation as auto

    cx, cy = target.center
    try:
        c = auto.ControlFromPoint(cx, cy)
    except Exception:
        c = None
    if _match(c, target):
        return c

    deadline = time.monotonic() + timeout
    best, best_area = None, None
    for hwnd in enum_visible_windows(point=(cx, cy)):
        if time.monotonic() > deadline:
            break
        ctrl = auto.ControlFromHandle(hwnd)
        if ctrl is None:
            continue
        stack = [ctrl]
        while stack and time.monotonic() < deadline:
            c = stack.pop()
            r = _rect_of(c)
            if r is None:
                continue
            if _match(c, target):
                area = (r[2] - r[0]) * (r[3] - r[1])
                if best is None or area < best_area:
                    best, best_area = c, area
            elif r[0] <= cx < r[2] and r[1] <= cy < r[3]:
                try:
                    stack.extend(c.GetChildren())
                except Exception:
                    pass
    return best


def _hwnd(ctrl):
    c = ctrl
    for _ in range(10):
        if c is None:
            return 0
        try:
            h = c.NativeWindowHandle
            if h:
                return h
        except Exception:
            pass
        try:
            c = c.GetParentControl()
        except Exception:
            return 0
    return 0


def _invoke(ctrl):
    import uiautomation as auto
    p = ctrl.GetPattern(auto.PatternId.InvokePattern)
    if p is None:
        return False
    p.Invoke()
    return True


def _toggle(ctrl):
    import uiautomation as auto
    p = ctrl.GetPattern(auto.PatternId.TogglePattern)
    if p is None:
        return False
    p.Toggle()
    return True


def _select(ctrl):
    import uiautomation as auto
    p = ctrl.GetPattern(auto.PatternId.SelectionItemPattern)
    if p is None:
        return False
    p.Select()
    return True


def _expand(ctrl):
    import uiautomation as auto
    p = ctrl.GetPattern(auto.PatternId.ExpandCollapsePattern)
    if p is None:
        return False
    p.Expand()
    return True


def _default_action(ctrl):
    p = ctrl.GetLegacyIAccessiblePattern()
    if p is None:
        return False
    p.DoDefaultAction()
    return True


_CLICK_PROBES = (
    ("uia:invoke", _invoke),
    ("uia:toggle", _toggle),
    ("uia:select", _select),
    ("uia:expand", _expand),
    ("uia:legacy", _default_action),
)


def _click_via_patterns(target):
    ctrl = _resolve(target)
    if ctrl is None:
        return None
    c = ctrl
    for _ in range(4):
        for name, probe in _CLICK_PROBES:
            try:
                if probe(c):
                    return name
            except Exception:
                continue
        try:
            c = c.GetParentControl()
            if c is not None and c.ClassName == "#32769":
                break
        except Exception:
            break
    return None


def _set_via_value(target, text):
    import uiautomation as auto

    ctrl = _resolve(target)
    if ctrl is None:
        return None
    c = ctrl
    for _ in range(3):
        try:
            p = c.GetPattern(auto.PatternId.ValuePattern)
            if p is not None:
                p.SetValue(text)
                return "uia:value"
        except Exception:
            pass
        try:
            c = c.GetParentControl()
        except Exception:
            break
        if c is None:
            break
    return None


def _post(hwnd, msg, wp, lp):
    if not IS_WIN:
        return
    import ctypes
    ctypes.windll.user32.PostMessageW(hwnd, msg, wp, lp)


def _client_pt(hwnd, x, y):
    import ctypes
    import ctypes.wintypes as wt
    pt = wt.POINT(x, y)
    ctypes.windll.user32.ScreenToClient(hwnd, ctypes.byref(pt))
    return pt.x & 0xFFFF, pt.y & 0xFFFF


def _pack(x, y):
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def _click_via_messages(target, clicks=1, button="left"):
    hwnd = _hwnd(_resolve(target))
    if not hwnd:
        return None
    cx, cy = target.center
    px, py = _client_pt(hwnd, cx, cy)
    lp = _pack(px, py)
    down = WM_LBUTTONDOWN if button == "left" else WM_RBUTTONDOWN
    up = WM_LBUTTONUP if button == "left" else WM_RBUTTONUP
    dbl = WM_LBUTTONDBLCLK if button == "left" else WM_RBUTTONDBLCLK
    mk = MK_LBUTTON if button == "left" else 0
    _post(hwnd, WM_MOUSEMOVE, 0, lp)
    if clicks == 2:
        _post(hwnd, down, mk, lp)
        _post(hwnd, up, 0, lp)
        _post(hwnd, dbl, mk, lp)
        _post(hwnd, up, 0, lp)
        return f"msg:{button}_dblclick"
    for _ in range(max(1, clicks)):
        _post(hwnd, down, mk, lp)
        _post(hwnd, up, 0, lp)
    return f"msg:{button}_click"


def _type_via_messages(target, text):
    hwnd = _hwnd(_resolve(target))
    if not hwnd:
        return None
    for ch in text:
        if ch == "\n":
            _post(hwnd, WM_KEYDOWN, 0x0D, 0)
            _post(hwnd, WM_KEYUP, 0x0D, 0)
        else:
            _post(hwnd, WM_CHAR, ord(ch), 0)
    return "msg:char"


def _wheel_via_messages(target, notches):
    hwnd = _hwnd(_resolve(target))
    if not hwnd:
        return None
    cx, cy = target.center
    delta = int(round(notches * 120)) & 0xFFFF
    _post(hwnd, WM_MOUSEWHEEL, delta << 16, _pack(cx, cy))
    return "msg:wheel"


def _guard(target):
    if not isinstance(target, Target):
        raise TypeError(f"virtual actions take a Target, got {type(target)!r}")
    if _backend.is_dry_run():
        return "dry"
    return None


def vclick(target, *, clicks=1, button="left"):
    dry = _guard(target)
    _backend._record("vclick", (target.label or target.kind, clicks))
    if dry:
        _backend._log(f"vclick({target.label!r}, clicks={clicks})")
        return dry
    how = _click_via_patterns(target) if clicks == 1 and button == "left" else None
    if how:
        return how
    how = _click_via_messages(target, clicks, button)
    if how:
        return how
    raise RuntimeError(f"no virtual click path for target {target.label!r}")


def vtype(target, text):
    dry = _guard(target)
    _backend._record("vtype", (target.label or target.kind, text))
    if dry:
        _backend._log(f"vtype({target.label!r}, {text!r})")
        return dry
    how = _set_via_value(target, text)
    if how:
        return how
    how = _type_via_messages(target, text)
    if how:
        return how
    raise RuntimeError(f"no virtual type path for target {target.label!r}")


def vscroll(target, notches):
    dry = _guard(target)
    _backend._record("vscroll", notches)
    if dry:
        _backend._log(f"vscroll({notches})")
        return dry
    how = _wheel_via_messages(target, notches)
    if how:
        return how
    raise RuntimeError(f"no virtual scroll path for target {target.label!r}")


def backend_of(target, timeout=2.0):
    ctrl = _resolve(target, timeout)
    return "none" if ctrl is None else (ctrl.ControlTypeName, ctrl.Name)
