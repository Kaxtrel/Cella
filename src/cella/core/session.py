"""Read an ETX terminal using its saved glyphs and PP-OCRv6."""

from __future__ import annotations

from statistics import median

from cella.core import glyphs, rows
from cella.core.models import Box, Frame, Line, inside, iou
from cella.core.panes import terminal_body
from cella.core.screen import Screen, ScreenError, check_region

Region = str | list[int] | None


class Session:
    def __init__(self, screen: Screen) -> None:
        self.screen = screen
        self._metadata = getattr(screen.source, "profile_metadata", None) or {}
        self._store: glyphs.Store | None = getattr(screen.source, "glyph_profile", None)
        self.glyphs = self.unknown = 0
        self._frame: Frame | None = None
        self._body: Box = (0, 0, 0, 0)
        self._previous: glyphs.Read | None = None

    def _layout_matches(self, frame: Frame) -> bool:
        return (frame.width, frame.height, frame.dpi_scale) == (
            self._metadata.get("width"),
            self._metadata.get("height"),
            self._metadata.get("dpi_scale"),
        )

    def body(self, frame: Frame) -> Box:
        if frame is self._frame:
            return self._body
        self._body = (
            tuple(self._metadata["body"]) if self._layout_matches(frame) else terminal_body(frame)
        )
        self._frame = frame
        return self._body

    def region_box(self, frame: Frame, region: Region) -> Box | None:
        if region is None or region in ("etx.body", "body"):
            return self.body(frame)
        if region == "screen":
            return None
        if isinstance(region, list) and len(region) == 4:
            box = (region[0], region[1], region[2], region[3])
            check_region(box, frame)
            return box
        raise ScreenError("region_unknown", "Use etx.body, screen, or [x, y, width, height].")

    def calibration_state(self, frame: Frame) -> str:
        state, _ = self._calibrated(frame, self.body(frame))
        return state

    def _calibrated(
        self, frame: Frame, box: Box
    ) -> tuple[str, tuple[rows.Grid, glyphs.Store] | None]:
        store = self._store
        if store is None or store.grid is None:
            return "unverified", None
        if not self._layout_matches(frame):
            return "grid_mismatch", None
        grid = store.grid
        x, _, width, _ = box
        if not x - 1 <= grid.origin_x < x + width or min(grid.rows, grid.cols) < 1:
            return "grid_mismatch", None
        sample_rows = rows.occupied_rows(frame, grid, box)
        if not sample_rows:
            return "unverified", None
        sample = glyphs.cells(frame, grid, box, sample_rows)
        _, distance = store.match(sample.f[sample.inked])
        if not len(distance):
            return "unverified", None
        if median(distance.tolist()) > glyphs.KNOWN:
            return "grid_mismatch", None
        return "ready", (grid, store)

    def read(self, frame: Frame, region: Region = "etx.body") -> list[Line]:
        self.glyphs = self.unknown = 0
        selection = self.region_box(frame, region)
        box = self.body(frame)
        if selection is not None and not iou(selection, box):
            return self.screen.lines(frame, selection)

        terminal = self._read_body(frame, box)
        if selection == box:
            return terminal
        region_box = selection or (0, 0, frame.width, frame.height)
        lines = inside(terminal, region_box)
        for piece in _outside(region_box, box):
            lines.extend(self.screen.lines(frame, piece))
        return sorted(lines, key=lambda line: (line.box[1], line.box[0]))

    def _read_body(self, frame: Frame, box: Box) -> list[Line]:
        _, calibrated = self._calibrated(frame, box)
        if calibrated is None:
            return self.screen.lines(frame, box)
        grid, store = calibrated

        def reread(boxes: list[Box]) -> list[str]:
            return self.screen.source.reread(frame, boxes, 0)

        result = glyphs.read(frame, grid, box, store, reread, self._previous)
        self._previous = result
        self.glyphs, self.unknown = len(store), result.unknown
        return [line for line in result.lines if line.text]


def _outside(region: Box, body: Box) -> list[Box]:
    """Parts of the requested region outside an overlapping terminal body."""
    x, y, w, h = region
    bx, by, bw, bh = body
    top, bottom = max(y, by), min(y + h, by + bh)
    pieces = [
        (x, y, w, top - y),
        (x, bottom, w, y + h - bottom),
        (x, top, bx - x, bottom - top),
        (bx + bw, top, x + w - bx - bw, bottom - top),
    ]
    return [piece for piece in pieces if min(piece[2:]) > 0]
