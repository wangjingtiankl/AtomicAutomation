"""Windows UI Automation bridge — the semantic finder.

Reads the OS accessibility tree: every control's type, name and
bounding box, no vision needed. Passive (apps can't see it being
read) and precise. Requires ``pip install uiautomation``.
"""

from ._target import Target


def available():
    try:
        import uiautomation  # noqa: F401

        return True
    except ImportError:
        return False


def find_window(title):
    """Match a top-level window by title WITHOUT walking the desktop UIA
    tree. ``GetRootControl().GetChildren()`` blocks indefinitely when any
    top-level window belongs to a process that never answers UIA (hung
    apps, GPU hook overlays — both live on real machines). EnumWindows,
    IsHungAppWindow and ControlFromHandle never stall that way.

    This is a *window* lookup by caption — not ``find(title)``, which
    hunts the whole desktop for any control whose name contains the
    text (slow, and can match the wrong thing)."""
    import ctypes
    import ctypes.wintypes as wt

    import uiautomation as auto

    user32 = ctypes.windll.user32
    hits = []

    @ctypes.WINFUNCTYPE(ctypes.c_int, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.IsHungAppWindow(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if title.lower() in buf.value.lower():
                    hits.append(hwnd)
        return 1

    user32.EnumWindows(cb, 0)
    for hwnd in hits:
        ctrl = auto.ControlFromHandle(hwnd)
        if ctrl is not None:
            return ctrl
    raise LookupError(f"window matching {title!r} not found")


def _top_windows():
    """Every visible top-level control, via EnumWindows — the safe
    stand-in for ``GetRootControl().GetChildren()``, which blocks
    indefinitely when any window's process never answers UIA (hung
    apps, GPU hook overlays). Depth numbering matches the old
    root-based walks so max_depth semantics are unchanged."""
    import ctypes
    import ctypes.wintypes as wt

    import uiautomation as auto

    user32 = ctypes.windll.user32
    hwnds = []

    @ctypes.WINFUNCTYPE(ctypes.c_int, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.IsHungAppWindow(hwnd):
            hwnds.append(hwnd)
        return 1

    user32.EnumWindows(cb, 0)
    out = []
    for hwnd in hwnds:
        try:
            c = auto.ControlFromHandle(hwnd)
        except Exception:
            c = None
        if c is not None:
            out.append(c)
    return out


def dump(window_title=None, *, max_depth=6, max_controls=400, time_budget=10.0):
    """Walk the UIA tree into Targets. Whole desktop (shallow) when no
    *window_title*; deeper walk inside the matched window otherwise.

    Controls that error or have zero size (offscreen, collapsed) are
    skipped silently — accessibility trees are full of such ghosts.
    Returns whatever was gathered before *time_budget* runs out: some
    providers stall on GetChildren (browsers lazily initialize their
    accessibility tree on the first deep query), and a lookup must
    never wedge the whole locator.
    """
    import time as _time

    deadline = _time.monotonic() + time_budget
    out = []
    if window_title:
        stack = [(find_window(window_title), 0)]
    else:  # desktop sweep — EnumWindows roots, never the blocking UIA root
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
    """First control whose label contains *query* (case-insensitive).

    Walks depth-first with an early exit and a wall-clock budget — a
    single lookup must not pay for dumping the whole tree. The deepest
    match on the first matching branch wins; a fully minimal-area match
    would require dumping everything (use dump() when you need that).
    """
    import time as _time

    deadline = _time.monotonic() + time_budget
    query = query.lower()
    if window_title:
        # content query inside a matched window: the window node itself
        # is chrome, not content — its Name is the caption and would
        # ghost-match anything the title happens to contain (seen live:
        # an @handle search matched the window root and clicked the
        # window center). Start below it.
        try:
            stack = list(find_window(window_title).GetChildren())
        except Exception:
            stack = []
    else:  # desktop sweep — EnumWindows roots, never the blocking UIA root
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
                    return Target(int(rect.left), int(rect.top), int(w), int(h),
                                  score=1.0,
                                  kind=ctrl.ControlTypeName.replace("Control", "").lower(),
                                  label=ctrl.Name or "", source="uia")
            stack.extend(reversed(ctrl.GetChildren()))
        except Exception:
            continue
    return None
