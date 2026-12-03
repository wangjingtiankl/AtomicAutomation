"""Shared Win32 helpers: Per-Monitor DPI V2, safe EnumWindows, focus guard,
and high-resolution timer pacing.

Safe to import on non-Windows platforms — all OS calls degrade to no-ops
so dry-run, layout parsing, and unit tests run anywhere.
"""

from contextlib import contextmanager
import sys
import time

IS_WIN = sys.platform == "win32"

_dpi_done = False


def ensure_dpi_aware():
    """Enable Per-Monitor DPI Awareness V2 so screenshots, UIA rects, and
    SendInput coordinates share one physical-pixel coordinate space even on
    mixed-DPI multi-monitor setups."""
    global _dpi_done
    if _dpi_done or not IS_WIN:
        return
    import ctypes

    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            # PROCESS_PER_MONITOR_DPI_AWARE = 2
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    _dpi_done = True


def virtual_screen_rect():
    """Return (vx, vy, vw, vh) of the full virtual desktop."""
    if not IS_WIN:
        return (0, 0, 1920, 1080)
    import ctypes

    ensure_dpi_aware()
    u32 = ctypes.windll.user32
    return (
        int(u32.GetSystemMetrics(76)),  # SM_XVIRTUALSCREEN
        int(u32.GetSystemMetrics(77)),  # SM_YVIRTUALSCREEN
        int(u32.GetSystemMetrics(78)),  # SM_CXVIRTUALSCREEN
        int(u32.GetSystemMetrics(79)),  # SM_CYVIRTUALSCREEN
    )


def enum_visible_windows(*, title_substring=None, point=None):
    """Return visible, non-hung top-level HWNDs matching optional filters.

    Single shared implementation replacing duplicated EnumWindows callbacks
    across uia_bridge and virtual. Never blocks on hung processes.
    """
    if not IS_WIN:
        return []
    import ctypes
    import ctypes.wintypes as wt

    u32 = ctypes.windll.user32
    title_low = title_substring.lower() if title_substring else None
    hits = []

    @ctypes.WINFUNCTYPE(ctypes.c_int, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if not (u32.IsWindowVisible(hwnd) and not u32.IsHungAppWindow(hwnd)):
            return 1
        if title_low is not None:
            n = u32.GetWindowTextLengthW(hwnd)
            if not n:
                return 1
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            if title_low not in buf.value.lower():
                return 1
        if point is not None:
            r = wt.RECT()
            cx, cy = point
            if not (u32.GetWindowRect(hwnd, ctypes.byref(r))
                    and r.left <= cx < r.right and r.top <= cy < r.bottom):
                return 1
        hits.append(hwnd)
        return 1

    u32.EnumWindows(cb, 0)
    return hits


def foreground_hwnd():
    """Return the current foreground window HWND (0 on non-Windows)."""
    if not IS_WIN:
        return 0
    import ctypes

    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


def set_foreground_hwnd(hwnd):
    """Best-effort restore foreground focus to *hwnd*. Returns True if active."""
    if not IS_WIN or not hwnd:
        return False
    import ctypes

    u32 = ctypes.windll.user32
    if int(u32.GetForegroundWindow() or 0) == hwnd:
        return True
    try:
        u32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    return int(u32.GetForegroundWindow() or 0) == hwnd


@contextmanager
def high_res_timer(period_ms=1):
    """Temporarily raise Windows timer resolution to 1ms so short sleeps
    (e.g. 8ms / 125Hz mouse ticks) are not quantized to 15.625ms."""
    if not IS_WIN:
        yield
        return
    import ctypes

    winmm = None
    acquired = False
    try:
        winmm = ctypes.WinDLL("winmm")
        acquired = winmm.timeBeginPeriod(period_ms) == 0
    except Exception:
        acquired = False
    try:
        yield
    finally:
        if acquired and winmm is not None:
            try:
                winmm.timeEndPeriod(period_ms)
            except Exception:
                pass


def precise_sleep(seconds):
    """Sleep with sub-millisecond tail spin so 125Hz pacing stays accurate."""
    if seconds <= 0:
        return
    if seconds <= 0.002:
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            pass
        return
    end = time.perf_counter() + seconds
    coarse = seconds - 0.0015
    if coarse > 0:
        time.sleep(coarse)
    while time.perf_counter() < end:
        pass
