"""A synthetic Source: screens are lists of (text, x, y) drawn with PIL, so OCR-free tests
know the ground truth and the real OCR can be checked against the same picture."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from cella.core.glyphs import Store
from cella.core.input_policy import InputPolicy, load_policy
from cella.core.models import Box, Frame, Line, WindowInfo, Word, iou

SIZE = (640, 400)


@pytest.fixture
def input_policy(tmp_path: Path) -> InputPolicy:
    path = tmp_path / "policy.toml"
    path.write_text(
        'blacklist = ["rm", "git reset --hard", "git clean -f !-n", '
        '"git push --delete", "git push +*", "git push --force !--dry-run", '
        '"git push --force-with-lease !-n"]\n',
        encoding="utf-8",
    )
    return load_policy(path)


def render(
    items: list[tuple[str, int, int]],
    size: tuple[int, int] = SIZE,
    bg: str | tuple[int, int, int] = "white",
    ink: str | tuple[int, int, int] = "black",
) -> Frame:
    """Draw text for frame comparisons and real OCR tests."""
    img = Image.new("RGBA", size, bg)
    d = ImageDraw.Draw(img)
    for text, x, y in items:
        d.text((x, y), text, fill=ink)
    return Frame(size[0], size[1], img.tobytes("raw", "BGRA"), frame_id=1, ts=time.time())


def lines_for(items: list[tuple[str, int, int]]) -> list[Line]:
    """Ground-truth lines: words 7 px wide each, 12 px tall, one space between."""
    out = []
    for text, x, y in items:
        words, cx = [], x
        for w in text.split():
            words.append(Word(w, (cx, y, 7 * len(w), 12)))
            cx += 7 * len(w) + 7
        out.append(Line(text, (x, y, max(7, cx - x - 7), 12), tuple(words)))
    return out


@dataclass
class FakeSource:
    items: list[tuple[str, int, int]] = field(default_factory=list)
    title: str = "Konsole - test"
    minimized: bool = False
    present: bool = True
    frame_id: int = 0
    misreads: dict[str, str] = field(default_factory=dict)
    reread_calls: list[tuple[list[Box], float]] = field(default_factory=list)
    inputs: list[tuple[str, str | int]] = field(default_factory=list)
    glyph_profile: Store | None = None
    profile_metadata: dict = field(default_factory=dict)

    def window(self, window_title: str | None) -> WindowInfo | None:
        if not self.present or (window_title and window_title.lower() not in self.title.lower()):
            return None
        return WindowInfo(1, self.title, "etxc.exe", self.minimized, True, SIZE, 1.0)

    def candidates(self) -> list[str]:
        return [self.title] if self.present else []

    def keep_restored(self, _window: WindowInfo, /) -> nullcontext[None]:
        return nullcontext()

    def frame(self, w: WindowInfo) -> Frame:
        self.frame_id += 1
        f = render(self.items)
        return Frame(f.width, f.height, f.bgra, self.frame_id, f.ts)

    def reread(self, frame: Frame, boxes: list[Box], margin: float = 0.5) -> list[str]:
        self.reread_calls.append((list(boxes), margin))
        items = self.items
        if margin == 0:
            items = [(self.misreads.get(text, text), x, y) for text, x, y in items]
        lines = lines_for(items)
        return [" ".join(line.text for line in lines if iou(line.box, box)) for box in boxes]

    def begin_input(self) -> Callable[[], None]:
        return lambda: None

    def scroll(
        self, _window: WindowInfo, _x: int, _y: int, ticks: int, /, *, check: Callable[[], None]
    ) -> None:
        check()
        self.inputs.append(("scroll", ticks))

    def type_text(
        self, _window: WindowInfo, /, text: str, *, check: Callable[[], None] | None = None
    ) -> None:
        if check is not None:
            check()
        self.inputs.append(("type", text))

    def paste_text(self, _window: WindowInfo, /, text: str, *, check: Callable[[], None]) -> None:
        check()
        self.inputs.append(("paste", text))

    def press(self, _window: WindowInfo, combo: str, /, *, check: Callable[[], None]) -> None:
        check()
        self.inputs.append(("press", combo))


@pytest.fixture
def source() -> FakeSource:
    return FakeSource(
        [
            ("Build succeeded in 12s", 10, 10),
            ("Error: file not found", 10, 40),
            ("Report_AB12.txt", 10, 70),
        ]
    )
