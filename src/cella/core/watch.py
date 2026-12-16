"""Compare terminal frames and report changed text."""

from __future__ import annotations

import difflib

from PIL import ImageChops

from cella.core.models import Box, Frame, Line
from cella.core.text import clean, wrap_untrusted

_CARET_AREA = 100


def format_diff(old: list[Line], new: list[Line]) -> str:
    """Report added and removed text by its line number in the corresponding read."""
    sm = difflib.SequenceMatcher(None, [ln.text for ln in old], [ln.text for ln in new])
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "delete"):
            out.extend(f"- L{i} {clean(old[i].text)}" for i in range(i1, i2))
        if tag in ("replace", "insert"):
            out.extend(f"+ L{j} {clean(new[j].text)}" for j in range(j1, j2))
    return wrap_untrusted("\n".join(out) or "(no text changed)")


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
