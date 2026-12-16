"""Watch the physical Escape key on the local Windows desktop."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from threading import Event, Lock, Thread
from typing import Literal

WH_KEYBOARD_LL, VK_ESCAPE, LLKHF_INJECTED = 13, 0x1B, 0x10
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105

_LRESULT = ctypes.c_ssize_t
_HOOK_PROC = ctypes.WINFUNCTYPE(_LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOK_PROC, wintypes.HMODULE, wintypes.DWORD]
_user32.SetWindowsHookExW.restype = wintypes.HANDLE
_user32.CallNextHookEx.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
_user32.CallNextHookEx.restype = _LRESULT
_user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
_user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
]
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE


class _KeyboardEvent(ctypes.Structure):
    _fields_ = [
        ("key", wintypes.DWORD),
        ("scan", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class InputPaused(RuntimeError):
    pass


class InputPauseUnavailable(RuntimeError):
    pass


class _EscapeLatch:
    def __init__(self) -> None:
        self.generation = 0
        self._held = False

    def key(self, message: int, vk: int, flags: int) -> None:
        if vk != VK_ESCAPE or flags & LLKHF_INJECTED:
            return
        if message in (WM_KEYUP, WM_SYSKEYUP):
            self._held = False
        elif message in (WM_KEYDOWN, WM_SYSKEYDOWN) and not self._held:
            self._held = True
            self.generation += 1


_latch = _EscapeLatch()
_start_lock = Lock()
_started = Event()
_watcher: Thread | None = None
_available = False


def _watch() -> None:
    global _available

    @_HOOK_PROC
    def on_key(code: int, message: int, payload: int) -> int:
        if code == 0:  # HC_ACTION supplies a keyboard event.
            event = _KeyboardEvent.from_address(payload)
            _latch.key(message, event.key, event.flags)
        return _user32.CallNextHookEx(None, code, message, payload)

    hook = _user32.SetWindowsHookExW(WH_KEYBOARD_LL, on_key, _kernel32.GetModuleHandleW(None), 0)
    _available = bool(hook)
    _started.set()
    if hook:
        try:
            msg = wintypes.MSG()
            while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            _available = False
            _user32.UnhookWindowsHookEx(hook)


def status() -> Literal["ready", "paused", "unavailable"]:
    """Start the hook if necessary and report whether input can proceed."""
    global _watcher
    with _start_lock:
        if _watcher is None:
            _watcher = Thread(target=_watch, daemon=True, name="cella-escape")
            _watcher.start()
    if not _started.wait(2) or not _available:
        return "unavailable"
    return "paused" if _latch.generation % 2 else "ready"


def check(generation: int) -> None:
    if not _available:
        raise InputPauseUnavailable("The Windows Escape key listener is unavailable.")
    current = _latch.generation
    if current % 2:
        raise InputPaused("Cella input is paused. Press physical Esc to resume.")
    if current != generation:
        raise InputPaused("Physical Esc interrupted this action. Start a new action to continue.")


def generation() -> int:
    """Return the current Escape counter."""
    return _latch.generation
