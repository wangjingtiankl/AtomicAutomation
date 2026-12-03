"""Safe Windows clipboard reader/writer with retry backoff, backup/restore,
and optional Clipboard History exclusion for sensitive pastes."""

from contextlib import contextmanager
import time

from ._win32 import IS_WIN


def _open_clipboard_with_retry(u32, retries=5, base_delay=0.02):
    for attempt in range(retries):
        if u32.OpenClipboard(None):
            return
        time.sleep(base_delay * (1.6 ** attempt))
    raise OSError("OpenClipboard failed after retries (clipboard locked)")


def get_text(*, retries=5):
    """Read current Unicode clipboard text, or None if unavailable/non-text."""
    if not IS_WIN:
        try:
            import pyperclip

            return pyperclip.paste()
        except Exception:
            return None
    import ctypes

    CF_UNICODETEXT = 13
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    if not u32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    _open_clipboard_with_retry(u32, retries=retries)
    try:
        handle = u32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = k32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            k32.GlobalUnlock(handle)
    finally:
        u32.CloseClipboard()


def copy_text(text, *, retries=5, exclude_history=False):
    """Write *text* to the system clipboard with lock-contention retries.

    When *exclude_history* is True on Windows, registers the standard
    ``ExcludeClipboardContentFromMonitorProcessing`` and
    ``CanIncludeInClipboardHistory`` (=0) formats so sensitive strings are
    not persisted in Windows Clipboard History or cloud sync.
    """
    if not IS_WIN:
        try:
            import pyperclip

            pyperclip.copy(text)
        except Exception:
            pass
        return

    import ctypes

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)

    _open_clipboard_with_retry(u32, retries=retries)
    try:
        u32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            raise OSError("GlobalAlloc failed")
        ptr = k32.GlobalLock(handle)
        ctypes.memmove(ptr, data, len(data))
        k32.GlobalUnlock(handle)
        if not u32.SetClipboardData(CF_UNICODETEXT, handle):
            k32.GlobalFree(handle)
            raise OSError("SetClipboardData failed")

        if exclude_history:
            for fmt_name in (
                "ExcludeClipboardContentFromMonitorProcessing",
                "CanIncludeInClipboardHistory",
            ):
                fmt = u32.RegisterClipboardFormatW(fmt_name)
                if fmt:
                    h = k32.GlobalAlloc(GMEM_MOVEABLE, 4)
                    if h:
                        p = k32.GlobalLock(h)
                        ctypes.memset(p, 0, 4)
                        k32.GlobalUnlock(h)
                        if not u32.SetClipboardData(fmt, h):
                            k32.GlobalFree(h)
    finally:
        u32.CloseClipboard()


@contextmanager
def temporary_clipboard(text, *, exclude_history=False, restore=True):
    """Put *text* on the clipboard for the duration of a paste, then
    best-effort restore the previous clipboard text."""
    prev = None
    if restore:
        try:
            prev = get_text()
        except Exception:
            prev = None
    copy_text(text, exclude_history=exclude_history)
    try:
        yield
    finally:
        if restore and prev is not None:
            try:
                copy_text(prev, exclude_history=False)
            except Exception:
                pass
        elif exclude_history:
            try:
                copy_text("", exclude_history=True)
            except Exception:
                pass
