"""Reuse PP-OCRv6 results when the captured pixels are unchanged."""

from __future__ import annotations

from cella.core.models import Box, Frame, Line


class FrameCache:
    def __init__(self) -> None:
        self._frame: Frame | None = None
        self._lines: dict[Box | None, list[Line]] = {}

    def get(self, frame: Frame, region: Box | None) -> list[Line] | None:
        if frame.same_pixels(self._frame):
            return self._lines.get(region)
        self._frame = frame
        self._lines = {}
        return None

    def put(self, frame: Frame, region: Box | None, lines: list[Line]) -> None:
        if not frame.same_pixels(self._frame):
            self._frame = frame
            self._lines = {}
        self._lines[region] = lines
