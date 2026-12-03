"""Shared Win32 helpers: Per-Monitor DPI V2, safe EnumWindows, focus guard,
portable high-resolution timer pacing, and optional emergency-stop hotkey.

Compatibility-first: avoids OS-version-locked APIs (such as Windows 10 1803+
waitable timer flags). All Windows calls degrade to safe no-ops on non-Windows
platforms so dry-run, layout parsing, and unit tests run anywhere.
"""

from contextlib import contextmanager
import sys
import threading
import time

IS_WIN = sys.platform == "win32"

_dpi_done = False
_sleep_overshoot_est = 0.0005  # adaptive estimate of time.sleep overshoot (s)


def ensure_dpi_aware():
    """Enable best-available DPI awareness (PMv2 -> PMv1 -> System)."""
    global _dpi_done
    if _dpi_done or not IS_WIN:
        return
    import ctypes

    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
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
    """Return visible, non-hung top-level HWNDs matching optional filters."""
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
    """Temporarily raise Windows multimedia timer resolution to 1ms using
    standard winmm.timeBeginPeriod (available on all Windows versions)."""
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


def precise_sleep(seconds, *, max_spin=0.0005):
    """Sleep with a narrow adaptive tail-spin (default <=0.5ms) so 125Hz pacing
    stays accurate while keeping CPU spin overhead minimal across all OS versions."""
    global _sleep_overshoot_est
    if seconds <= 0:
        return
    end = time.perf_counter() + seconds
    tail = min(max_spin, max(0.0002, _sleep_overshoot_est))
    coarse = seconds - tail
    if coarse > 0.001:
        t0 = time.perf_counter()
        time.sleep(coarse)
        actual = time.perf_counter() - t0
        overshoot = max(0.0, actual - coarse)
        _sleep_overshoot_est = min(max_spin, _sleep_overshoot_est * 0.8 + overshoot * 0.2)
    while time.perf_counter() < end:
        pass


class EmergencyStopWatcher:
    """Lightweight background hotkey poller using universal GetAsyncKeyState.

    Default combo: Ctrl + Alt + Pause (VK 0x11, 0x12, 0x13).
    Sets *cancel_event* (and invokes optional *on_trigger*) when pressed.
    Safe no-op on non-Windows platforms.
    """

    DEFAULT_VKS = (0x11, 0x12, 0x13)  # Ctrl + Alt + Pause

    def __init__(self, cancel_event=None, *, vks=None, poll_interval=0.05, on_trigger=None):
        self.cancel_event = cancel_event if cancel_event is not None else threading.Event()
        self.vks = tuple(vks) if vks is not None else self.DEFAULT_VKS
        self.poll_interval = max(0.01, float(poll_interval))
        self._on_trigger = on_trigger
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if not IS_WIN or self._thread is not None:
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="humanops-estop", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
            self._thread = None

    def _run(self):
        import ctypes

        u32 = ctypes.windll.user32
        while not self._stop.is_set():
            try:
                if all(u32.GetAsyncKeyState(vk) & 0x8000 for vk in self.vks):
                    self.cancel_event.set()
                    if self._on_trigger is not None:
                        self._on_trigger()
                    return
            except Exception:
                return
            self._stop.wait(self.poll_interval)

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, tb):
        self.stop()
