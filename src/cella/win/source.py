"""Capture and operate an allowlisted ETX terminal window."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cella.core.etx_profile import PROFILE_PATH, ProfileError, load_profile
from cella.core.glyphs import Store
from cella.core.models import Box, Frame, WindowInfo
from cella.core.screen import ScreenError
from cella.win import capture, recognize, window

if TYPE_CHECKING:
    from cella.win.input import Delivery


class ETXSource:
    def __init__(self, ocr_device: str = "AUTO", profile_path: Path | None = None) -> None:
        window.ensure_dpi_aware()
        self._ocr_device = ocr_device
        self._recognizer: recognize.Recognizer | None = None
        self._ocr_lock = threading.Lock()
        self.glyph_profile: Store | None = None
        self.profile_metadata: dict[str, Any] = {}
        profile_path = profile_path or PROFILE_PATH
        self.calibration = {"path": str(profile_path), "state": "loaded"}
        try:
            self.profile_metadata, self.glyph_profile = load_profile(profile_path)
        except FileNotFoundError:
            self.calibration["state"] = "missing"
        except (OSError, ProfileError):
            self.calibration["state"] = "invalid"

    def describe(self) -> dict[str, dict[str, str]]:
        return {"etx_calibration": self.calibration}

    def window(self, window_title: str | None) -> WindowInfo | None:
        matches = window.list_windows(window_title)
        if len(matches) > 1:
            titles = ", ".join(repr(title) for _, title, _ in matches)
            raise ScreenError(
                "window_ambiguous",
                f"Multiple ETX windows match {window_title!r}: {titles}. "
                "Use a unique --window-title or close duplicate windows.",
            )
        return window.window_info(*matches[0]) if matches else None

    def candidates(self) -> list[str]:
        return [title for _, title, _ in window.list_windows()]

    def frame(self, w: WindowInfo) -> Frame:
        if not window.is_etx(w.hwnd):
            raise ScreenError("window_not_found", f"ETX window '{w.title}' has closed.")
        try:
            return replace(capture.capture(w.hwnd), dpi_scale=w.dpi_scale)
        except capture.CaptureError as error:
            raise ScreenError("no_frames", f"could not capture '{w.title}': {error}") from error

    def reread(self, frame: Frame, boxes: list[Box], margin: float = 0.5) -> list[str]:
        if not boxes:
            return []
        try:
            with self._ocr_lock:
                if self._recognizer is None:
                    self._recognizer = recognize.Recognizer(self._ocr_device)
                return self._recognizer.read(frame, boxes, margin)
        except recognize.RecognizerUnavailable as error:
            raise ScreenError("verify_unavailable", str(error)) from error

    def _input(self, w: WindowInfo, send: Callable[[int, Delivery], None]) -> None:
        from cella.win import clipboard, input

        delivery = input.Delivery()
        try:
            if not window.is_etx(w.hwnd):
                raise ScreenError(
                    "window_not_found", f"ETX window '{w.title}' has closed.", delivery="none"
                )
            send(w.hwnd, delivery)
        except input.Covered as error:
            raise ScreenError(
                "covered", f"{error} on '{w.title}'.", delivery=delivery.state
            ) from error
        except input.NotForeground as error:
            raise ScreenError(
                "not_foreground", f"{error} ('{w.title}').", delivery=delivery.state
            ) from error
        except clipboard.ClipboardBusy as error:
            raise ScreenError("clipboard_busy", str(error), delivery=delivery.state) from error
        except clipboard.ClipboardFailed as error:
            raise ScreenError("clipboard_failed", str(error), delivery=delivery.state) from error
        except input.SendFailed as error:
            raise ScreenError("input_failed", str(error), delivery=delivery.state) from error
        except ValueError as error:
            raise ScreenError("bad_key", str(error), delivery=delivery.state) from error
        except OSError as error:
            raise ScreenError("input_failed", str(error), delivery=delivery.state) from error

    def scroll(self, w: WindowInfo, x: int, y: int, ticks: int) -> None:
        from cella.win import input

        self._input(w, lambda hwnd, delivery: input.scroll(hwnd, x, y, ticks, delivery=delivery))

    def type_text(self, w: WindowInfo, text: str) -> None:
        from cella.win import input

        self._input(w, lambda hwnd, delivery: input.type_text(hwnd, text, delivery=delivery))

    def paste_text(self, w: WindowInfo, text: str) -> None:
        from cella.win import input

        self._input(w, lambda hwnd, delivery: input.paste_text(hwnd, text, delivery=delivery))

    def press(self, w: WindowInfo, combo: str) -> None:
        from cella.win import input

        self._input(w, lambda hwnd, delivery: input.press(hwnd, combo, delivery=delivery))
