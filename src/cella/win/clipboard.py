"""Temporarily publish Unicode text for an ETX clipboard paste."""

from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

_BITMAP, _METAFILEPICT, _PALETTE, _UNICODETEXT, _ENHMETAFILE = 2, 3, 9, 13, 14
_HWND_MESSAGE, _GMEM_MOVEABLE = -3, 2
_WAIT_OBJECT_0, _WAIT_ABANDONED, _WAIT_TIMEOUT = 0, 0x80, 0x102

user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    wintypes.HMENU,
    wintypes.HINSTANCE,
    wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardOwner.restype = wintypes.HWND
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
ole32.OleDuplicateData.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.UINT]
ole32.OleDuplicateData.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL
gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
gdi32.DeleteEnhMetaFile.argtypes = [wintypes.HANDLE]
gdi32.DeleteMetaFile.argtypes = [wintypes.HANDLE]


class ClipboardFailed(OSError):
    pass


class ClipboardBusy(ClipboardFailed):
    pass


@contextmanager
def _paste_owner() -> Iterator[int]:
    # The CLI and MCP server can share the same desktop clipboard.
    mutex = kernel32.CreateMutexW(None, False, r"Local\CellaClipboardPaste")
    if not mutex:
        raise ClipboardFailed("could not create the paste mutex")
    try:
        wait = kernel32.WaitForSingleObject(mutex, 5000)
        if wait == _WAIT_TIMEOUT:
            raise ClipboardBusy("another Cella paste is in progress")
        if wait not in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
            raise ClipboardFailed("could not acquire the paste mutex")
        try:
            owner = user32.CreateWindowExW(
                0, "STATIC", "", 0, 0, 0, 0, 0, _HWND_MESSAGE, None, None, None
            )
            if not owner:
                raise ClipboardFailed("could not create a clipboard owner")
            try:
                yield owner
            finally:
                user32.DestroyWindow(owner)
        finally:
            kernel32.ReleaseMutex(mutex)
    finally:
        kernel32.CloseHandle(mutex)


@contextmanager
def _opened(owner: int) -> Iterator[None]:
    for _ in range(20):
        if user32.OpenClipboard(owner):
            break
        time.sleep(0.05)
    else:
        raise ClipboardBusy("another program holds the clipboard")
    try:
        yield
    finally:
        user32.CloseClipboard()


def _free(fmt: int, handle: int) -> None:
    if fmt in (_BITMAP, _PALETTE):
        gdi32.DeleteObject(handle)
    elif fmt == _ENHMETAFILE:
        gdi32.DeleteEnhMetaFile(handle)
    else:
        if fmt == _METAFILEPICT and (ptr := kernel32.GlobalLock(handle)):
            # METAFILEPICT contains three LONGs followed by an HMETAFILE.
            class _Metafile(ctypes.Structure):
                _fields_ = [("mapping", wintypes.LONG * 3), ("handle", wintypes.HANDLE)]

            gdi32.DeleteMetaFile(_Metafile.from_address(ptr).handle)
            kernel32.GlobalUnlock(handle)
        kernel32.GlobalFree(handle)


def _snapshot(saved: dict[int, int]) -> None:
    # OLE's private source records refer to its original IDataObject and owner.
    ole_formats = {
        user32.RegisterClipboardFormatW(name)
        for name in ("OleSetClipboardSrcProc", "Ole Private Data", "DataObject")
    }
    fmt = 0
    while True:
        ctypes.set_last_error(0)
        next_format = user32.EnumClipboardFormats(fmt)
        if not next_format:
            if ctypes.get_last_error():
                raise ClipboardFailed("could not enumerate clipboard formats")
            return
        fmt = next_format
        if fmt in ole_formats:
            continue
        handle = user32.GetClipboardData(fmt)
        copy = ole32.OleDuplicateData(handle, fmt, _GMEM_MOVEABLE) if handle else None
        if not copy:
            raise ClipboardFailed(f"could not preserve clipboard format {fmt}")
        saved[fmt] = copy


def _unicode(text: str) -> int:
    data = ctypes.create_unicode_buffer(text)
    handle = kernel32.GlobalAlloc(_GMEM_MOVEABLE, ctypes.sizeof(data))
    if not handle:
        raise ClipboardFailed("could not allocate clipboard text")
    pointer = kernel32.GlobalLock(handle)
    if not pointer:
        kernel32.GlobalFree(handle)
        raise ClipboardFailed("could not lock clipboard text")
    try:
        ctypes.memmove(pointer, data, ctypes.sizeof(data))
    finally:
        kernel32.GlobalUnlock(handle)
    return handle


def _restore(saved: dict[int, int]) -> None:
    if not user32.EmptyClipboard():
        raise ClipboardFailed("could not clear the temporary clipboard")
    for fmt, handle in list(saved.items()):
        if user32.SetClipboardData(fmt, handle):
            del saved[fmt]  # Windows now owns the duplicate.
    if saved:
        raise ClipboardFailed(f"could not restore clipboard formats {list(saved)}")


@contextmanager
def temporary_text(text: str) -> Iterator[None]:
    """Preserve clipboard formats and respect a newer clipboard owner."""
    if "\0" in text:
        raise ClipboardFailed("Windows clipboard text cannot contain NUL")
    with _paste_owner() as owner:
        yield from _temporary_text(owner, text)


def _temporary_text(owner: int, text: str) -> Iterator[None]:
    saved: dict[int, int] = {}
    try:
        with _opened(owner):
            _snapshot(saved)
            handle = _unicode(text)
            try:
                if not user32.EmptyClipboard():
                    raise ClipboardFailed("could not clear the clipboard")
                if not user32.SetClipboardData(_UNICODETEXT, handle):
                    _restore(saved)
                    raise ClipboardFailed("could not publish clipboard text")
                handle = 0  # Windows now owns the text.
            finally:
                if handle:
                    kernel32.GlobalFree(handle)
        try:
            yield
        finally:
            original = sys.exception()
            if user32.GetClipboardOwner() == owner:
                try:
                    with _opened(owner):
                        if user32.GetClipboardOwner() == owner:
                            _restore(saved)
                except ClipboardFailed as error:
                    if original is None:
                        raise
                    original.add_note(str(error))
    finally:
        for fmt, handle in saved.items():
            _free(fmt, handle)
