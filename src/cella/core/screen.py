"""What the server needs from a platform: a window, a frame of it, text in the frame.
`win/` implements it for Windows; tests implement it with synthetic screens."""

from __future__ import annotations

import io
import re
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from PIL import Image

from cella.core.cache import FrameCache
from cella.core.models import Box, Frame, Line, WindowInfo, Word
from cella.core.rows import line_boxes
from cella.core.text import clean
from cella.core.watch import changed_bbox

Delivery = Literal["none", "partial", "complete", "unknown"]


class ScreenError(Exception):
    """An ETX capture, OCR, or input error with a machine-readable code."""

    def __init__(self, code: str, message: str, *, delivery: Delivery | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.delivery = delivery


class Source(Protocol):
    def window(self, window_title: str | None) -> WindowInfo | None: ...
    def candidates(self) -> list[str]: ...
    def keep_restored(self, w: WindowInfo, /) -> AbstractContextManager[None]: ...
    def frame(self, w: WindowInfo) -> Frame: ...
    def reread(self, frame: Frame, boxes: list[Box], margin: float = 0.5) -> list[str]:
        """PP-OCRv6 text in each box, with padding of margin times its height."""
        ...

    def begin_input(self) -> Callable[[], None]: ...
    def scroll(
        self, w: WindowInfo, x: int, y: int, ticks: int, /, *, check: Callable[[], None]
    ) -> None: ...
    def type_text(
        self, w: WindowInfo, /, text: str, *, check: Callable[[], None] | None = None
    ) -> None: ...
    def paste_text(self, w: WindowInfo, /, text: str, *, check: Callable[[], None]) -> None: ...
    def press(self, w: WindowInfo, combo: str, /, *, check: Callable[[], None]) -> None: ...


@dataclass(frozen=True)
class Settled:
    """How a wait for the screen to hold still ended."""

    ms: int
    ended: str  # still (quiet long enough), max (still changing when the time ran out)
    looks: int  # frames compared
    changes: int  # comparisons with a difference larger than a caret
    quiet_ms: int  # since the last change, when it ended
    # After an input (Screen.answer): whether the screen differed from the frame before
    # it. None for a plain wait to hold still.
    changed: bool | None = None

    def head(self) -> str:
        """Format the observed pixel change, elapsed time, and timeout."""
        said = "" if self.changed is None else f"changed={str(self.changed).lower()} "
        if self.ended == "max":
            return f"{said}settled_ms={self.ms} settle=max (still changing: {self.changes} changes)"
        return f"{said}settled_ms={self.ms}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "settled_ms": self.ms,
            "ended": self.ended,
            "looks": self.looks,
            "changes": self.changes,
            "quiet_ms": self.quiet_ms,
        } | ({} if self.changed is None else {"changed": self.changed})


class Screen:
    """One reading of the window: frame plus OCR lines, cached across calls."""

    def __init__(self, source: Source) -> None:
        self.source = source
        self.cache = FrameCache()

    def window(self, window_title: str | None, *, allow_minimized: bool = False) -> WindowInfo:
        w = self.source.window(window_title)
        return self.checked_window(w, allow_minimized=allow_minimized)

    def checked_window(self, w: WindowInfo | None, *, allow_minimized: bool = False) -> WindowInfo:
        if w is None:
            names = ", ".join(repr(c) for c in self.source.candidates()) or "none"
            raise ScreenError(
                "window_not_found",
                f"No ETX window found. Candidates: {names}. "
                "Open Konsole or set --window-title to part of its title.",
            )
        if w.minimized and not allow_minimized:
            raise ScreenError(
                "minimized",
                f"'{w.title}' is minimized. "
                "Restore it (it may stay behind other windows) and retry.",
            )
        return w

    def frame(self, window_title: str | None) -> tuple[WindowInfo, Frame]:
        w = self.window(window_title)
        return w, self.capture(w)

    def capture(self, w: WindowInfo) -> Frame:
        frame = self.source.frame(w)
        if not any(frame.bgra):
            raise ScreenError(
                "no_frames", f"'{w.title}' rendered black; the session may be disconnected."
            )
        return frame

    def settle(self, window: WindowInfo, before: Frame, max_s: float, box: Box | None) -> Settled:
        """Wait for the ETX picture or selected region to hold still."""
        start = time.monotonic()
        prev = before
        quiet_since = start
        looks = changes = 0
        while True:
            elapsed = time.monotonic() - start
            time.sleep(min(POLL_S, max(0.0, max_s - elapsed)))
            cur = self.capture(window)
            looks += 1
            now = time.monotonic()
            if changed_bbox(prev, cur, box) is not None:
                quiet_since = now
                changes += 1
            prev = cur
            settled = now - start >= MIN_SETTLE_S and now - quiet_since >= QUIET_S
            if settled or now - start >= max_s:
                return Settled(
                    int((now - start) * 1000),
                    "still" if settled else "max",
                    looks,
                    changes,
                    int((now - quiet_since) * 1000),
                )

    def answer(
        self,
        window: WindowInfo,
        before: Frame,
        box: Box | None = None,
        max_s: float = 3.0,
        *,
        check: Callable[[], None] | None = None,
    ) -> tuple[Settled, Frame]:
        """Wait for a visible response to input and report any pixel change in box.

        The quiet timer ignores changes up to a caret's area. Without a larger change
        within ANSWER_S, return the current frame.
        """
        start = time.monotonic()
        prev, changed = before, False
        quiet_since = start
        looks = changes = 0
        while True:
            time.sleep(ANSWER_POLL_S)
            if check is not None:
                check()
            cur = self.capture(window)
            looks += 1
            now = time.monotonic()
            # until the first change, against the frame before the input; then frame to frame
            moved = changed_bbox(prev if changes else before, cur, box) is not None
            if moved:
                changed, quiet_since = True, now
                changes += 1
            elif not changed:
                changed = changed_bbox(before, cur, box, min_area=0) is not None
            prev = cur
            if not changes and now - start >= ANSWER_S:
                return Settled(int((now - start) * 1000), "still", looks, 0, 0, changed), cur
            settled = changes > 0 and now - quiet_since >= ANSWER_QUIET_S
            if settled or now - start >= max_s:
                return Settled(
                    int((now - start) * 1000),
                    "still" if settled else "max",
                    looks,
                    changes,
                    int((now - quiet_since) * 1000),
                    changed,
                ), cur

    def wait_for(
        self,
        window: WindowInfo,
        deadline: float,
        matches: Callable[[Frame], bool],
        before: Frame | None = None,
        *,
        check: Callable[[], None] | None = None,
    ) -> tuple[bool, Frame]:
        """Test changed frames of one window until the condition or deadline."""
        frame = before
        while frame is None or time.monotonic() < deadline:
            if check is not None:
                check()
            previous, frame = frame, self.capture(window)
            if time.monotonic() >= deadline:
                break
            if not frame.same_pixels(previous) and matches(frame):
                return time.monotonic() < deadline, frame
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.2, remaining))
        return False, frame

    def lines(self, frame: Frame, region: Box | None) -> list[Line]:
        """Recognize pixel-detected lines with PP-OCRv6, cached across identical frames."""
        if region:
            check_region(region, frame)
        lines = self.cache.get(frame, region)
        if lines is None:
            boxes = line_boxes(frame, region or (0, 0, frame.width, frame.height))
            texts = self.source.reread(frame, boxes, 0) if boxes else []
            lines = [
                _recognized_line(text, box)
                for raw, box in zip(texts, boxes, strict=True)
                if (text := raw.strip())
            ]
            self.cache.put(frame, region, lines)
        return lines

    def verify(self, frame: Frame, lines: list[Line], which: list[int]) -> dict[int, str]:
        """Second readings of lines[i] for i in which (at most MAX_VERIFY), by index."""
        which = which[:MAX_VERIFY]
        texts = self.source.reread(frame, [lines[i].box for i in which]) if which else []
        return {i: clean(t) for i, t in zip(which, texts, strict=True)}


MIN_SETTLE_S, QUIET_S, POLL_S = 0.4, 0.3, 0.1
# After an input: how long the screen gets to start answering (a little past the 0.4 s
# floor the plain settle above never looked beyond), how long it must then hold still (a
# few of the remote client's frame intervals; under half a caret blink's period, so a
# blink never keeps it open), and how often it is looked at.
ANSWER_S, ANSWER_QUIET_S, ANSWER_POLL_S = 0.8, 0.15, 0.05
MAX_VERIFY = 40  # about 30 ms each: a second or two at most


def _recognized_line(text: str, box: Box) -> Line:
    # PP-OCRv6 returns line text only. Estimate word positions for find().
    x, y, w, h = box
    words = []
    for match in re.finditer(r"\S+", text):
        left = x + match.start() * w // len(text)
        right = x + match.end() * w // len(text)
        words.append(Word(match.group(), (left, y, max(1, right - left), h)))
    return Line(text, box, tuple(words))


def check_region(region: Box, frame: Frame) -> None:
    x, y, w, h = region
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > frame.width or y + h > frame.height:
        raise ScreenError(
            "region_out_of_bounds",
            f"region {list(region)} is outside the {frame.width}x{frame.height} client area; "
            "region is [x, y, width, height] in client pixels.",
        )


def image(frame: Frame, region: Box | None, max_long_edge: int) -> tuple[bytes, Box, float]:
    """WebP of the region (or whole frame), downscaled so the long edge fits. Returns the
    bytes, the region used, and the scale from client pixels to image pixels."""
    img = frame.image()
    box = region or (0, 0, frame.width, frame.height)
    if region:
        check_region(region, frame)
        img = img.crop((box[0], box[1], box[0] + box[2], box[1] + box[3]))
    scale = min(1.0, max_long_edge / max(img.size))
    if scale < 1.0:
        size = max(1, round(img.width * scale)), max(1, round(img.height * scale))
        img = img.resize(size, Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    # The model is billed by pixels, but clients size a result by its base64: a lossless
    # Lossy WebP keeps terminal text legible with a much smaller tool response.
    img.convert("RGB").save(buf, "WEBP", quality=80, method=6)
    return buf.getvalue(), box, scale
