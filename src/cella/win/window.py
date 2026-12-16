"""Find ETX terminal windows and describe their Win32 state."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from cella.core.models import WindowInfo

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

_ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_ETX_PROCESSES = ("etxc.exe", "konsole.exe")
_dpi_aware = False


def ensure_dpi_aware() -> None:
    """Per-monitor-v2 so client rects are in physical pixels; once per process."""
    global _dpi_aware
    if not _dpi_aware:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        _dpi_aware = True


def _process_name(hwnd: int) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if not kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value.rsplit("\\", 1)[-1].lower()
    finally:
        kernel32.CloseHandle(h)


def title(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def is_etx(hwnd: int) -> bool:
    return bool(user32.IsWindowVisible(hwnd) and _process_name(hwnd) in _ETX_PROCESSES)


def is_minimized(hwnd: int) -> bool:
    return bool(user32.IsIconic(hwnd))


def list_windows(title_contains: str | None = None) -> list[tuple[int, str, str]]:
    """Visible ETX windows, optionally filtered by a case-insensitive title substring."""
    wanted = (title_contains or "").casefold()
    out: list[tuple[int, str, str]] = []

    @_ENUM_PROC
    def cb(hwnd: int, _: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        caption = title(hwnd)
        if caption and wanted in caption.casefold():
            proc = _process_name(hwnd)
            if proc in _ETX_PROCESSES:
                out.append((hwnd, caption, proc))
        return True

    user32.EnumWindows(cb, 0)
    return out


def window_info(hwnd: int, title: str, process: str) -> WindowInfo:
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    dpi = user32.GetDpiForWindow(hwnd) or 96
    return WindowInfo(
        hwnd=hwnd,
        title=title,
        process=process,
        minimized=is_minimized(hwnd),
        foreground=user32.GetForegroundWindow() == hwnd,
        client_size=(rect.right, rect.bottom),
        dpi_scale=dpi / 96,
    )
