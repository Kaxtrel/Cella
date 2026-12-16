"""Compare terminal frames and report changed text."""

from __future__ import annotations

import difflib

from PIL import ImageChops

from cella.core.models import Box, Frame, Line
from cella.core.text import clean, wrap_untrusted

_CARET_AREA = 100


def format_diff(old: list[Line], new: list[Line], *, include_removed: bool = True) -> str:
    """Report visible line changes by their line numbers in the corresponding read."""
    old_text = [line.text for line in old]
    new_text = [line.text for line in new]
    start, old_end, new_end = 0, len(old_text), len(new_text)
    while start < min(old_end, new_end) and old_text[start] == new_text[start]:
        start += 1
    while start < min(old_end, new_end) and old_text[old_end - 1] == new_text[new_end - 1]:
        old_end -= 1
        new_end -= 1
    sm = difflib.SequenceMatcher(
        None, old_text[start:old_end], new_text[start:new_end], autojunk=False
    )
    prefix = "+ " if include_removed else ""
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if include_removed and tag in ("replace", "delete"):
            out.extend(f"- L{i} {clean(old_text[i])}" for i in range(i1 + start, i2 + start))
        if tag in ("replace", "insert"):
            out.extend(f"{prefix}L{j} {clean(new_text[j])}" for j in range(j1 + start, j2 + start))
    empty = "(no text changed)" if include_removed else "(no new lines)"
    return wrap_untrusted("\n".join(out) or empty)


def format_scroll_added(old: list[Line], new: list[Line], *, up: bool) -> str:
    """Return rows outside the overlap expected in the direction of the scroll."""
    old_text = [line.text for line in old]
    new_text = [line.text for line in new]
    leading, trailing = (new_text, old_text) if up else (old_text, new_text)
    overlap = next(
        (n for n in range(min(len(leading), len(trailing)), 0, -1) if leading[-n:] == trailing[:n]),
        0,
    )
    rows = range(len(new_text) - overlap) if up else range(overlap, len(new_text))
    return wrap_untrusted("\n".join(f"L{i} {clean(new_text[i])}" for i in rows) or "(no new lines)")


def changed_bbox(
    old: Frame | None, new: Frame, box: Box | None = None, *, min_area: int = _CARET_AREA
) -> Box | None:
    """Return the bounds of differences inside box whose area exceeds min_area."""
    if old is None or (old.width, old.height) != (new.width, new.height):
        return (0, 0, new.width, new.height)
    if old.bgra == new.bgra:
        return None
    a, b, x, y = old.image(), new.image(), 0, 0
    if box is not None:
        x, y = max(0, box[0]), max(0, box[1])
        crop = (x, y, min(new.width, box[0] + box[2]), min(new.height, box[1] + box[3]))
        if crop[2] <= x or crop[3] <= y:
            return None
        a, b = a.crop(crop), b.crop(crop)
    bb = ImageChops.difference(a, b).getbbox(alpha_only=False)
    if bb is None or (bb[2] - bb[0]) * (bb[3] - bb[1]) <= min_area:
        return None
    return (bb[0] + x, bb[1] + y, bb[2] - bb[0], bb[3] - bb[1])
