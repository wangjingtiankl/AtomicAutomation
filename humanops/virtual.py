"""Virtual input — act on controls WITHOUT touching the physical mouse/keyboard.

Windows has exactly one cursor per session; any SendInput-level
injection (the human_* atoms) always grabs it. This module is the
second funnel beside ``_backend``: it drives controls through channels
that never move the real pointer or swallow real keystrokes, so the
machine stays usable while automation runs:

1. UIA patterns    Invoke / Value / Toggle / SelectionItem /
                   ExpandCollapse / Legacy DoDefaultAction — the same
                   passive accessibility channel the locator layer reads.
                   Works on most native apps and on browsers exposing
                   accessibility (Chromium: --force-renderer-accessibility).
2. window messages PostMessage WM_LBUTTON* / WM_CHAR / WM_MOUSEWHEEL to
                   the control's HWND. Classic Win32 apps process these;
                   modern renderers may ignore them.

Every call returns the backend that actually fired (e.g. "uia:invoke",
"msg:wheel"), so callers can tell semantic action from message
synthesis. dry_run logs instead of acting, like the real funnel.

This is NOT a stealth channel — UIA and posted messages are labelled
synthetic input at the OS level. It exists so automation and a human
can share one desktop, which is what accessibility APIs are for.
"""

import ctypes
import ctypes.wintypes as wt
import time

from . import _backend
from ._target import Target

__all__ = ["vclick", "vtype", "vscroll", "set_value", "backend_of"]

# ---------------------------------------------------------------- resolve

_TOL = 3  # px of slack when matching a control's rect to a Target


def _rect_of(ctrl):
    try:
        r = ctrl.BoundingRectangle
        return (r.left, r.top, r.right, r.bottom)
    except Exception:
        return None


def _match(ctrl, target):
    """Rect-match a control to a Target (each edge within _TOL)."""
    r = _rect_of(ctrl)
    if r is None:
        return False
    l, t, rr, b = r
    return (abs(l - target.x) <= _TOL and abs(t - target.y) <= _TOL
            and abs(rr - (target.x + target.w)) <= _TOL
            and abs(b - (target.y + target.h)) <= _TOL)


def _windows_at(cx, cy):
    """Top-level visible hwnds whose rect contains the point.

    EnumWindows + GetWindowRect never block, unlike walking the desktop
    UIA tree — GetRootControl().GetChildren() stalls indefinitely when
    any top-level window belongs to a hung process.
    """
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_int, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if _user32.IsWindowVisible(hwnd) and not _user32.IsHungAppWindow(hwnd):
            r = wt.RECT()
            if _user32.GetWindowRect(hwnd, ctypes.byref(r)) \
                    and r.left <= cx < r.right and r.top <= cy < r.bottom:
                out.append(hwnd)
        return 1

    _user32.EnumWindows(cb, 0)
    return out


def _resolve(target, timeout=2.0):
    """Find the UIA control sitting at target's screen rect.

    ControlFromPoint answers instantly when the point is visible. When
    the target window is occluded (the whole point of virtual mode —
    the human is using the machine), enumerate candidate windows with
    EnumWindows and walk only their small subtrees by rect match.
    """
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
    for hwnd in _windows_at(cx, cy):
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
                if best is None or area < best_area:  # deepest = smallest
                    best, best_area = c, area
            elif r[0] <= cx < r[2] and r[1] <= cy < r[3]:
                try:
                    stack.extend(c.GetChildren())
                except Exception:
                    pass
    return best


def _walk_to(ctrl, target, timeout):
    import uiautomation as auto

    deadline = time.monotonic() + timeout
    stack = [ctrl]
    best, best_area = None, None
    while stack and time.monotonic() < deadline:
        c = stack.pop()
        if _match(c, target):
            r = _rect_of(c)
            area = (r[2] - r[0]) * (r[3] - r[1])
            if best is None or area < best_area:
                best, best_area = c, area
        try:
            stack.extend(c.GetChildren())
        except Exception:
            pass
    return best


def _hwnd(ctrl):
    """Nearest ancestor with a real window handle (posted messages need it)."""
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


# ------------------------------------------------------- uia pattern paths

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
    """Try every semantic click on the control, then its ancestors —
    OCR-found text sits on a label element; the button lives above it."""
    import uiautomation as auto

    ctrl = _resolve(target)
    if ctrl is None:
        return None
    c = ctrl
    for _ in range(4):  # label -> item -> pane -> window
        for name, probe in _CLICK_PROBES:
            try:
                if probe(c):
                    return name
            except Exception:
                continue
        try:
            c = c.GetParentControl()
            if c is not None and c.ClassName == "#32769":  # desktop root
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


# ------------------------------------------------------ window messages

_user32 = ctypes.windll.user32
WM_CHAR = 0x0102
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
MK_LBUTTON = 0x0001
VK_ESCAPE = 0x1B

_PMAP = {  # pyautogui-style key names -> (wparam, lparam) for message keys
    "esc": (VK_ESCAPE, 0),
}


def _post(hwnd, msg, wp, lp):
    _user32.PostMessageW(hwnd, msg, wp, lp)


def _client_pt(hwnd, x, y):
    pt = wt.POINT(x, y)
    _user32.ScreenToClient(hwnd, ctypes.byref(pt))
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
    dbl = WM_LBUTTONDBLCLK if button == "left" else 0x0206
    _post(hwnd, WM_MOUSEMOVE, 0, lp)
    if clicks >= 2:
        _post(hwnd, dbl, MK_LBUTTON, lp)
        clicks -= 1
    for _ in range(max(1, clicks)):
        _post(hwnd, down, MK_LBUTTON if button == "left" else 0, lp)
        _post(hwnd, up, 0, lp)
    return f"msg:{'dblclick' if clicks >= 1 and button == 'left' else button}click"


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


# ---------------------------------------------------------------- public

def _guard(target):
    if not isinstance(target, Target):
        raise TypeError(f"virtual actions take a Target, got {type(target)!r}")
    if _backend.dry_run:
        return "dry"
    return None


def vclick(target, *, clicks=1, button="left"):
    """Click a control without moving the real cursor.

    Tries UIA patterns first (semantic, works on occluded windows),
    falls back to posted mouse messages. Returns the backend used.
    """
    dry = _guard(target)
    _backend._record("vclick", (target.label or target.kind, clicks))
    if dry:
        _backend._log(f"vclick({target.label!r}, clicks={clicks})")
        return dry
    how = _click_via_patterns(target)
    if how:
        return how
    how = _click_via_messages(target, clicks, button)
    if how:
        return how
    raise RuntimeError(f"no virtual click path for target {target.label!r}")


def vtype(target, text):
    """Set a field's text without keystrokes (ValuePattern replaces the
    whole value — IME-free and exact, like human_paste's final state)."""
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
    """Wheel the control under target's rect; positive notches scroll up."""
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
    """Which backend a target would take — for dry diagnostics."""
    ctrl = _resolve(target, timeout)
    return "none" if ctrl is None else (ctrl.ControlTypeName, ctrl.Name)
