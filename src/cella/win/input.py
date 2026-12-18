"""Keyboard and wheel input to the ETX client window.

Every operation checks the foreground before sending input and restores the previous
window afterwards. Printable ASCII and named keys use scan codes when possible."""

from __future__ import annotations

import ctypes
import re
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from typing import Literal

from cella.win.clipboard import temporary_text

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE, MOUSEEVENTF_WHEEL = 0x0001, 0x0800
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, KEYEVENTF_SCANCODE = 0x1, 0x2, 0x4, 0x8
WHEEL_DELTA = 120
WHEEL_BATCH = 10  # ticks in one wheel event
KEY_S = 0.002  # between typed characters; a remote session takes them exact at none
GA_ROOT = 2
SW_SHOWMINNOACTIVE, SW_RESTORE = 7, 9
KEYS = {
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "plus": 0xBB,  # the =/+ key: Ctrl+plus zooms in
    "equals": 0xBB,
    "minus": 0xBD,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27}
MODIFIERS = {KEYS[name] for name in ("ctrl", "alt", "shift")}
LOCAL_SHORTCUTS = (
    ({KEYS["alt"]}, {KEYS[name] for name in ("tab", "esc", "f4", "space", "enter")}),
    ({KEYS["ctrl"]}, {KEYS["esc"]}),
    ({KEYS["ctrl"], KEYS["alt"]}, {KEYS["delete"]}),
)


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(_POINT)]
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [_POINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.SendInput.restype = wintypes.UINT
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.GetKeyState.argtypes = [ctypes.c_int]
user32.GetKeyState.restype = ctypes.c_short
user32.VkKeyScanW.restype = ctypes.c_short


class Covered(RuntimeError):
    pass


class NotForeground(RuntimeError):
    pass


class SendFailed(RuntimeError):
    def __init__(self, sent: int, total: int, error: int) -> None:
        self.sent = sent
        detail = f" (Windows error {error})" if error else ""
        super().__init__(
            f"Windows accepted {sent} of {total} input events{detail}. "
            "Earlier events may have been sent."
        )


class Delivery:
    """Track the Win32 delivery of the requested input."""

    def __init__(self, *, check: Callable[[], None] | None = None) -> None:
        self.state: Literal["none", "partial", "complete", "unknown"] = "none"
        self.check = check if check is not None else lambda: None

    def send(self, *events: _INPUT, final: bool = False, release: bool = False) -> None:
        if not release:
            self.check()
        try:
            _send(*events)
        except SendFailed as error:
            if error.sent:
                self.state = "partial"
            raise
        except Exception:
            self.state = "unknown"
            raise
        self.state = "complete" if final else "partial"


def _bring_to_front(hwnd: int) -> None:
    """A process without a window may not take the foreground; attaching to the current
    foreground thread lifts that restriction most of the time. When it does not (the user
    typed into another window moments ago, which locks the foreground to it), an input of
    our own makes this process the one that sent the last input, which Windows lets take
    the foreground. That input is a pointer move of no distance, never a key: a key goes
    to the window in front, which is the user's until this succeeds. Whether it took is
    the caller's to check (_ensure_foreground); nothing else is tried."""
    if user32.SetForegroundWindow(hwnd) and user32.GetForegroundWindow() == hwnd:
        return
    fg_thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    me = kernel32.GetCurrentThreadId()
    user32.AttachThreadInput(me, fg_thread, True)
    user32.SetForegroundWindow(hwnd)
    user32.AttachThreadInput(me, fg_thread, False)
    if user32.GetForegroundWindow() == hwnd:
        return
    _send(_mouse(MOUSEEVENTF_MOVE))
    time.sleep(0.05)
    user32.SetForegroundWindow(hwnd)


@contextmanager
def _active(hwnd: int) -> Iterator[None]:
    prev = user32.GetForegroundWindow()
    minimized = user32.IsIconic(hwnd)
    try:
        if minimized:
            user32.ShowWindow(hwnd, SW_RESTORE)
        _bring_to_front(hwnd)
        time.sleep(0.1 if prev == hwnd else 0.3)
        _ensure_foreground(hwnd)
        yield
    finally:
        try:
            if prev and prev != hwnd and user32.GetForegroundWindow() == hwnd:
                original = sys.exception()
                try:
                    _bring_to_front(prev)
                except SendFailed as cleanup:
                    if original is None:
                        raise
                    original.add_note(f"Restoring the foreground also failed. {cleanup}")
        finally:
            if minimized:
                user32.ShowWindow(hwnd, SW_SHOWMINNOACTIVE)


def _send(*inputs: _INPUT) -> None:
    arr = (_INPUT * len(inputs))(*inputs)
    ctypes.set_last_error(0)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))
    error = ctypes.get_last_error()
    if sent != len(inputs):
        raise SendFailed(sent, len(inputs), error)


def _recover_release(error: SendFailed, *releases: _INPUT) -> None:
    if releases:
        try:
            _send(*releases)
        except SendFailed as cleanup:
            error.add_note(f"Key release also failed. {cleanup}")


def _mouse(flags: int, data: int = 0) -> _INPUT:
    i = _INPUT(type=INPUT_MOUSE)
    i.u.mi.dwFlags = flags
    i.u.mi.mouseData = data & 0xFFFFFFFF
    return i


def _key(vk: int, up: bool) -> _INPUT:
    i = _INPUT(type=INPUT_KEYBOARD)
    i.u.ki.wScan = user32.MapVirtualKeyW(vk, 0)
    i.u.ki.dwFlags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0)
    if vk in EXTENDED:
        i.u.ki.dwFlags |= KEYEVENTF_EXTENDEDKEY
    return i


def _unicode(ch: str, up: bool) -> _INPUT:
    i = _INPUT(type=INPUT_KEYBOARD)
    i.u.ki.wScan = ord(ch)
    i.u.ki.dwFlags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
    return i


def scroll(hwnd: int, x: int, y: int, ticks: int, *, delivery: Delivery) -> None:
    """Wheel ticks at client point (x, y); negative scrolls down."""
    delivery.check()
    sign = 1 if ticks > 0 else -1
    with _active(hwnd):
        delivery.check()
        target = _POINT(x, y)
        if not user32.ClientToScreen(hwnd, ctypes.byref(target)):
            raise Covered("cannot locate the scroll point")
        if user32.GetAncestor(user32.WindowFromPoint(target), GA_ROOT) != hwnd:
            raise Covered("another window covers the scroll point")
        previous = _POINT()
        if not user32.GetCursorPos(ctypes.byref(previous)):
            raise Covered("cannot locate the cursor")
        if not user32.SetCursorPos(target.x, target.y):
            raise Covered("cannot move the cursor to the ETX window")
        try:
            # ETX must see the mouse move before receiving the first wheel event.
            time.sleep(0.05)
            for left in range(abs(ticks), 0, -WHEEL_BATCH):
                _ensure_foreground(hwnd)
                current = _POINT()
                if (
                    not user32.GetCursorPos(ctypes.byref(current))
                    or (current.x, current.y) != (target.x, target.y)
                    or user32.GetAncestor(user32.WindowFromPoint(current), GA_ROOT) != hwnd
                ):
                    raise Covered("the cursor left the ETX scroll point")
                delivery.send(
                    _mouse(MOUSEEVENTF_WHEEL, sign * WHEEL_DELTA * min(left, WHEEL_BATCH)),
                    final=left <= WHEEL_BATCH,
                )
                time.sleep(0.03)
        finally:
            cursor = _POINT()
            if user32.GetCursorPos(ctypes.byref(cursor)) and (
                (cursor.x, cursor.y) == (target.x, target.y)
            ):
                user32.SetCursorPos(previous.x, previous.y)


def _ensure_foreground(hwnd: int) -> None:
    if user32.GetForegroundWindow() != hwnd:
        raise NotForeground("the ETX window does not have the foreground")


def type_text(
    hwnd: int,
    text: str,
    *,
    delivery: Delivery,
) -> None:
    """Type text into the foreground ETX window."""
    delivery.check()
    with _active(hwnd):
        _type(hwnd, text, delivery)


def _ascii_keys(ch: str) -> tuple[int, ...]:
    if not " " <= ch <= "~":
        return ()
    mapped = user32.VkKeyScanW(ch)
    vk, modifiers = mapped & 0xFF, mapped >> 8
    if modifiers not in (0, 1) or not user32.MapVirtualKeyW(vk, 0):
        return ()
    shift = bool(modifiers)
    if ch.isalpha() and user32.GetKeyState(0x14) & 1:  # Caps Lock
        shift = not shift
    return (KEYS["shift"], vk) if shift else (vk,)


def _type(hwnd: int, text: str, delivery: Delivery) -> None:
    for i, ch in enumerate(text):
        if user32.GetForegroundWindow() != hwnd:
            raise NotForeground(
                f"focus left the session after {i} of {len(text)} characters, "
                f"{text[:i][-20:]!r} being the last sent; the rest was not sent"
            )
        keys = (KEYS["enter"],) if ch == "\n" else _ascii_keys(ch)
        code = ord(ch)
        if keys:
            releases = tuple(_key(vk, True) for vk in reversed(keys))
            events = (*(_key(vk, False) for vk in keys), *releases)
        elif code <= 0xFFFF:
            events = (_unicode(ch, False), _unicode(ch, True))
        else:
            code -= 0x10000
            high, low = chr(0xD800 + (code >> 10)), chr(0xDC00 + (code & 0x3FF))
            events = (
                _unicode(high, False),
                _unicode(high, True),
                _unicode(low, False),
                _unicode(low, True),
            )
        try:
            delivery.send(*events, final=i == len(text) - 1)
        except SendFailed as error:
            if keys:
                count = min(error.sent, len(events) - error.sent)
                _recover_release(error, *events[len(events) - count :])
            elif error.sent % 2:
                _recover_release(error, events[error.sent])
            raise
        if ch != "\n":
            time.sleep(KEY_S)


def paste_text(hwnd: int, text: str, *, delivery: Delivery) -> None:
    """Paste with Konsole's shortcut and send a final newline as Enter."""
    delivery.check()
    enter = text.endswith("\n")
    body = text.removesuffix("\n")
    if not body and enter:
        press(hwnd, "enter", delivery=delivery)
        return
    with temporary_text(body.replace("\n", "\r\n")):
        time.sleep(0.2)  # ETX announces the clipboard to the remote session.
        delivery.check()
        with _active(hwnd):
            _chord(hwnd, _vks("ctrl+shift+v"), delivery, final=not enter)
            if enter:
                time.sleep(0.2)
                _chord(hwnd, [KEYS["enter"]], delivery)
            time.sleep(0.5)  # Keep the window available while ETX fetches the clipboard.


def press(hwnd: int, combo: str, *, delivery: Delivery) -> None:
    """Send a terminal key or a chord such as Ctrl+C."""
    delivery.check()
    vks = _vks(combo)
    with _active(hwnd):
        _chord(hwnd, vks, delivery)


def _vks(combo: str) -> list[int]:
    vks = []
    shifted = False
    # Split on the + between keys, so a + key itself survives: 'ctrl++' is ctrl and +.
    for part in (part.strip() for part in re.split(r"\+(?=.)", combo.lower())):
        if part in KEYS:
            vks.append(KEYS[part])
        elif len(part) == 1 and (mapped := user32.VkKeyScanW(part)) >> 8 in (0, 1):
            vks.append(mapped & 0xFF)
            shifted = bool(mapped >> 8)
        else:
            raise ValueError(f"unknown key '{part}'; use names like enter, esc, ctrl, f5")
    mods, key = set(vks[:-1]), vks[-1]
    if not mods <= MODIFIERS or len(mods) != len(vks) - 1 or key in MODIFIERS:
        raise ValueError("use distinct modifiers followed by one terminal key")
    if shifted and KEYS["shift"] not in mods:
        vks.insert(0, KEYS["shift"])
        mods.add(KEYS["shift"])
    if any(required <= mods and key in keys for required, keys in LOCAL_SHORTCUTS):
        raise ValueError("local Windows shortcuts cannot be sent to ETX")
    return vks


def _chord(hwnd: int, vks: list[int], delivery: Delivery, *, final: bool = True) -> None:
    """The keys down and up, only while the session is in front. Once a key went down its
    release goes whatever is in front by then: a modifier left down on this computer would
    change every key the user types next."""
    _ensure_foreground(hwnd)
    try:
        delivery.send(*[_key(vk, False) for vk in vks])
    except SendFailed as error:
        _recover_release(error, *[_key(vk, True) for vk in reversed(vks[: error.sent])])
        raise

    releases = [_key(vk, True) for vk in reversed(vks)]
    try:
        time.sleep(0.03)
    finally:
        try:
            delivery.send(*releases, final=final, release=True)
        except SendFailed as error:
            _recover_release(error, *releases[error.sent :])
            raise
