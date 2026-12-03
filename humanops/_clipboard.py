"""Windows clipboard writer (UTF-16 text).

Tries pyperclip first; falls back to raw ctypes against user32/kernel32
so only *setting* text is needed and no extra dependency is required.
"""

import ctypes


def copy_text(text):
    try:
        import pyperclip

        pyperclip.copy(text)
        return
    except ImportError:
        pass

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)

    if not u32.OpenClipboard(None):
        raise OSError("OpenClipboard failed (clipboard may be locked)")
    try:
        u32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            raise OSError("GlobalAlloc failed")
        ptr = k32.GlobalLock(handle)
        ctypes.memmove(ptr, data, len(data))
        k32.GlobalUnlock(handle)
        # ownership of `handle` transfers to the clipboard on success
        if not u32.SetClipboardData(CF_UNICODETEXT, handle):
            raise OSError("SetClipboardData failed")
    finally:
        u32.CloseClipboard()
