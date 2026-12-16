"""Find the ETX terminal pane from window dividers."""

from __future__ import annotations

import numpy as np

from cella.core.models import Box, Frame, centre_in, iou

# Green between pixels two apart; two apart so a boundary the codec smeared over two pixels
# still counts. Green alone carries most of the brightness and costs a third of mixing all
# three channels. Light themes put panes 3 apart (a taskbar at 238 under a rail at 235);
# the codec leaves a flat background flat, and a divider needs 90% of a run anyway.
_STEP = 3
# A divider runs along every pixel, so every 4th row (for one running down) or column (for
# one running across) shows it as well as all of them, at a quarter of the work.
_SAMPLE = 4
_SPAN = 0.9  # of the pane's height (or width) a divider must run, so text never makes one
_TIE = 0.02  # coverage the codec can take off a divider; closer than this is a tie
_MIN_RUN = 40  # px; shorter regions are not split, as glyph strokes could fill them
_MIN = 8  # px; a cut leaves both sides at least this wide
_CLUSTER = 3  # px; hits this close are one divider (both edges of a line, a smeared edge)


def terminal_body(frame: Frame) -> Box:
    """The central ETX pane, inset from the client chrome."""
    y = round(0.018 * frame.height)
    box = (0, y, frame.width, max(1, round(0.95 * frame.height)))
    for pane in panes(frame):
        if centre_in(box, pane) and iou(box, pane) >= 0.6:
            x, top, width, height = pane
            y = max(y, top)
            return (x, y, width, top + height - y)
    return box


def panes(frame: Frame) -> list[Box]:
    """Panes in reading order, split at the dividers in the frame."""
    a = np.frombuffer(frame.bgra, np.uint8).reshape(frame.height, frame.width, 4)
    g = a[:, :, 1]
    # down[i, x]: a change across column x on sampled row i; across[y, j]: a change down
    # through row y on sampled column j.
    rows = g[::_SAMPLE].astype(np.int16)
    down = np.zeros(rows.shape, np.uint8)
    down[:, 1:-1] = np.abs(rows[:, 2:] - rows[:, :-2]) >= _STEP
    cols = g[:, ::_SAMPLE].astype(np.int16)
    across = np.zeros(cols.shape, np.uint8)
    across[1:-1] = np.abs(cols[2:] - cols[:-2]) >= _STEP
    return _split((0, 0, frame.width, frame.height), down, across)


def _split(box: Box, down: np.ndarray, across: np.ndarray) -> list[Box]:
    """Cut at the dividers that run the full height or width of box, then split each piece
    again. Columns go first when a full-height divider runs at least as completely as the
    best full-width one: a sidebar's divider beats a header line that stops at it, and a
    chat list stays together with its own header rather than the thread's."""
    x, y, w, h = box
    s0, s1 = -(-y // _SAMPLE), -(-(y + h) // _SAMPLE)  # sampled rows inside box
    c0, c1 = -(-x // _SAMPLE), -(-(x + w) // _SAMPLE)
    by_col = by_row = None
    if h >= _MIN_RUN and s1 > s0:
        by_col = down[s0:s1, x : x + w].sum(axis=0, dtype=np.uint16) / (s1 - s0)
    if w >= _MIN_RUN and c1 > c0:
        by_row = across[y : y + h, c0:c1].sum(axis=1, dtype=np.uint16) / (c1 - c0)
    for cover in (by_col, by_row):
        # A piece starts and ends on the divider it was cut at; its edges are not new ones.
        if cover is not None:
            cover[:_MIN] = 0
            cover[-_MIN:] = 0
    col_best = float(by_col.max()) if by_col is not None and by_col.size else 0.0
    row_best = float(by_row.max()) if by_row is not None and by_row.size else 0.0
    if col_best >= _SPAN and col_best >= row_best - _TIE:
        assert by_col is not None
        edges = [x, *_cuts(by_col >= col_best - _TIE, x, w), x + w]
        pieces = [(a, y, b - a, h) for a, b in zip(edges, edges[1:], strict=False)]
    elif row_best >= _SPAN:
        assert by_row is not None
        edges = [y, *_cuts(by_row >= row_best - _TIE, y, h), y + h]
        pieces = [(x, a, w, b - a) for a, b in zip(edges, edges[1:], strict=False)]
    else:
        return [box]
    if len(pieces) == 1:
        return pieces
    return [p for piece in pieces for p in _split(piece, down, across)]


def _cuts(hit: np.ndarray, start: int, length: int) -> list[int]:
    """Where to cut: the middle of each cluster of hits, at least _MIN from the ends and
    from the cut before."""
    out: list[int] = []
    idx = np.flatnonzero(hit)
    if not len(idx):
        return out
    breaks = np.flatnonzero(np.diff(idx) > _CLUSTER)
    for first, last in zip(
        np.r_[idx[0], idx[breaks + 1]], np.r_[idx[breaks], idx[-1]], strict=True
    ):
        at = int(first + last + 1) // 2
        if _MIN <= at <= length - _MIN and (not out or start + at - out[-1] >= _MIN):
            out.append(start + at)
    return out
