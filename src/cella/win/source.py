"""Capture and operate an allowlisted ETX terminal window."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cella.core.etx_profile import PROFILE_PATH, ProfileError, load_profile
from cella.core.glyphs import Store
from cella.core.input_policy import InputPolicy, approval_reason, load_policy
from cella.core.models import Box, Frame, WindowInfo
from cella.core.screen import ScreenError
from cella.win import capture, recognize, window

if TYPE_CHECKING:
    from cella.win.input import Delivery


class ETXSource:
    def __init__(
        self,
        ocr_device: str = "AUTO",
        profile_path: Path | None = None,
        *,
        input_policy: InputPolicy | None = None,
    ) -> None:
        window.ensure_dpi_aware()
        self._ocr_device = ocr_device
        self._input_policy = input_policy if input_policy is not None else load_policy()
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

    def describe(self) -> dict[str, Any]:
        from cella.win import pause

        return {
            "etx_calibration": self.calibration,
            "input_state": pause.status(),
            "input_policy": self._input_policy.mode,
            "input_policy_path": str(self._input_policy.path),
        }

    def begin_input(self) -> Callable[[], None]:
        from cella.win import pause

        if pause.status() == "unavailable":
            raise ScreenError(
                "input_pause_unavailable", "The Windows Escape listener is unavailable."
            )
        generation = pause.generation()

        def check() -> None:
            try:
                pause.check(generation)
            except pause.InputPaused as error:
                raise ScreenError("input_paused", str(error)) from error
            except pause.InputPauseUnavailable as error:
                raise ScreenError("input_pause_unavailable", str(error)) from error

        check()
        return check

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

    @contextmanager
    def keep_restored(self, w: WindowInfo, /) -> Iterator[None]:
        from cella.win import input

        if not window.is_minimized(w.hwnd):
            yield
            return
        if not window.is_etx(w.hwnd):
            raise ScreenError("window_not_found", f"ETX window '{w.title}' has closed.")
        try:
            with input._active(w.hwnd):
                yield
        except (input.NotForeground, input.SendFailed) as error:
            raise ScreenError(
                "not_foreground", f"could not activate '{w.title}': {error}"
            ) from error

    def frame(self, w: WindowInfo) -> Frame:
        if not window.is_etx(w.hwnd):
            raise ScreenError("window_not_found", f"ETX window '{w.title}' has closed.")
        try:
            with self.keep_restored(w):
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

    def _input(
        self,
        w: WindowInfo,
        send: Callable[[int, Delivery], None],
        check: Callable[[], None] | None,
        *,
        text_input: tuple[str, str] | None = None,
    ) -> None:
        from cella.win import clipboard, input

        check = check if check is not None else self.begin_input()
        delivery = input.Delivery(check=check)
        try:
            check()
            if not window.is_etx(w.hwnd):
                raise ScreenError(
                    "window_not_found", f"ETX window '{w.title}' has closed.", delivery="none"
                )
            if text_input is not None and (
                reason := approval_reason(text_input[1], self._input_policy)
            ):
                op, text = text_input
                self._approve(w, op, text, reason, check)
                if not window.is_etx(w.hwnd):
                    raise ScreenError("window_not_found", f"ETX window '{w.title}' has closed.")
                if window.title(w.hwnd) != w.title:
                    raise ScreenError("window_changed", "ETX window title changed during approval.")
            send(w.hwnd, delivery)
        except ScreenError as error:
            error.delivery = error.delivery or delivery.state
            raise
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

    def _approve(
        self, w: WindowInfo, op: str, payload: str, reason: str, check: Callable[[], None]
    ) -> None:
        try:
            from cella.win.approval import confirm

            approved = confirm(w.title, reason, op, payload, check)
        except ScreenError:
            raise
        except Exception as error:
            raise ScreenError(
                "approval_unavailable", f"Cannot display local confirmation: {error}"
            ) from error
        check()
        if not approved:
            raise ScreenError("approval_denied", "The local confirmation was declined or expired.")

    def scroll(
        self, w: WindowInfo, x: int, y: int, ticks: int, /, *, check: Callable[[], None]
    ) -> None:
        from cella.win import input

        self._input(
            w, lambda hwnd, delivery: input.scroll(hwnd, x, y, ticks, delivery=delivery), check
        )

    def type_text(
        self, w: WindowInfo, text: str, *, check: Callable[[], None] | None = None
    ) -> None:
        from cella.win import input

        self._input(
            w,
            lambda hwnd, delivery: input.type_text(hwnd, text, delivery=delivery),
            check,
            text_input=("type", text),
        )

    def paste_text(self, w: WindowInfo, text: str, *, check: Callable[[], None]) -> None:
        from cella.win import input

        self._input(
            w,
            lambda hwnd, delivery: input.paste_text(hwnd, text, delivery=delivery),
            check,
            text_input=("paste", text),
        )

    def press(self, w: WindowInfo, combo: str, /, *, check: Callable[[], None]) -> None:
        from cella.win import input

        self._input(w, lambda hwnd, delivery: input.press(hwnd, combo, delivery=delivery), check)
