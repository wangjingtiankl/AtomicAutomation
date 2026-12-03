"""Windows UI Automation bridge — the semantic finder.

Uses shared safe ``enum_visible_windows`` (EnumWindows + IsHungAppWindow)
so hung processes or GPU overlays never stall desktop sweeps.
"""

import time as _time

from ._target import Target
from ._win32 import enum_visible_windows


def available():
    try:
        import uiautomation  # noqa: F401

        return True
    except ImportError:
        return False


def find_window(title):
    """Match a top-level window by title without walking the desktop UIA tree."""
    import uiautomation as auto

    for hwnd in enum_visible_windows(title_substring=title):
        ctrl = auto.ControlFromHandle(hwnd)
        if ctrl is not None:
            return ctrl
    raise LookupError(f"window matching {title!r} not found")


def _top_windows():
    import uiautomation as auto

    out = []
    for hwnd in enum_visible_windows():
        try:
            c = auto.ControlFromHandle(hwnd)
        except Exception:
            c = None
        if c is not None:
            out.append(c)
    return out


def dump(window_title=None, *, max_depth=6, max_controls=400, time_budget=10.0):
    """Walk the UIA tree into Targets with a strict wall-clock budget."""
    deadline = _time.monotonic() + time_budget
    out = []
    if window_title:
        stack = [(find_window(window_title), 0)]
    else:
        stack = [(c, 1) for c in _top_windows()]
    while stack and len(out) < max_controls:
        if _time.monotonic() > deadline:
            break
        ctrl, depth = stack.pop()
        try:
            rect = ctrl.BoundingRectangle
            name = ctrl.Name or ""
            ctype = ctrl.ControlTypeName.replace("Control", "").lower()
        except Exception:
            continue
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if depth > 0 and w > 0 and h > 0:
            out.append(Target(int(rect.left), int(rect.top), int(w), int(h),
                              score=1.0, kind=ctype, label=name, source="uia"))
        if depth < max_depth:
            try:
                stack.extend((c, depth + 1) for c in ctrl.GetChildren())
            except Exception:
                pass
    return out


def find(query, window_title=None, *, time_budget=3.0):
    """First control whose label contains *query* (case-insensitive)."""
    deadline = _time.monotonic() + time_budget
    query = query.lower()
    if window_title:
        try:
            stack = list(find_window(window_title).GetChildren())
        except Exception:
            stack = []
    else:
        stack = _top_windows()
    while stack:
        if _time.monotonic() > deadline:
            return None
        ctrl = stack.pop()
        try:
            name = (ctrl.Name or "").lower()
            if query in name:
                rect = ctrl.BoundingRectangle
                w, h = rect.right - rect.left, rect.bottom - rect.top
                if w > 0 and h > 0:
                    return Target(
                        int(rect.left), int(rect.top), int(w), int(h),
                        score=1.0,
                        kind=ctrl.ControlTypeName.replace("Control", "").lower(),
                        label=ctrl.Name or "", source="uia",
                    )
            stack.extend(reversed(ctrl.GetChildren()))
        except Exception:
            continue
    return None
