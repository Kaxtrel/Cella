"""Read and write the glyph profile shared by ETX calibration and reading."""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from zipfile import BadZipFile

import numpy as np

from cella.core import glyphs, rows
from cella.core.models import within

_DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home())
PROFILE_DIR = _DATA_DIR / "Cella" / "etx-calibration"
PROFILE_PATH = PROFILE_DIR / "profile.npz"
_VERSION = 1
_LABELS = list("".join(glyphs.ALPHABET))


class ProfileError(ValueError):
    """The saved calibration could not be used."""


def atomic_write(path: Path, data: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        pending = Path(temporary.name)
    try:
        pending.write_bytes(data)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def load_profile(path: Path | BytesIO) -> tuple[dict[str, Any], glyphs.Store]:
    try:
        with np.load(path, allow_pickle=False) as data:
            metadata = json.loads(data["metadata"].item())
            grid = rows.Grid(**metadata["grid"])
            templates = data["templates"]
            width, height, body = metadata["width"], metadata["height"], metadata["body"]
            if (
                any(type(size) is not int or size < 1 for size in (width, height))
                or not isinstance(body, list)
                or len(body) != 4
                or any(type(value) is not int for value in body)
                or min(body[2:]) <= 0
                or not within(tuple(body), (0, 0, width, height))
            ):
                raise ValueError("invalid ETX terminal layout")
            if (
                type(metadata["version"]) is not int
                or metadata["version"] != _VERSION
                or type(metadata["dpi_scale"]) not in (int, float)
                or not 0 < metadata["dpi_scale"] < math.inf
                or type(grid.rows) is not int
                or grid.rows < len(glyphs.ALPHABET)
                or type(grid.cols) is not int
                or grid.cols < len(glyphs.ALPHABET[0])
                or not all(
                    type(value) in (int, float) and math.isfinite(value)
                    for value in (grid.origin_x, grid.origin_y, grid.pitch, grid.char_w)
                )
                or min(grid.pitch, grid.char_w) < 1
                or data["labels"].tolist() != _LABELS
                or templates.shape != (len(_LABELS), round(grid.pitch) * round(grid.char_w))
                or templates.dtype != np.float32
                or not np.isfinite(templates).all()
                or templates.min() < 0
                or templates.max() > 1
            ):
                raise ValueError("invalid ETX glyph data")
    except (BadZipFile, EOFError, KeyError, OverflowError, TypeError, ValueError) as error:
        raise ProfileError("Invalid ETX calibration profile") from error
    return metadata, glyphs.Store(labels=_LABELS.copy(), _t=templates, grid=grid)


def save_profile(path: Path, metadata: dict[str, Any], store: glyphs.Store) -> None:
    if store.grid is None or store._t is None:
        raise ProfileError("ETX calibration produced no grid or glyph templates")
    buffer = BytesIO()
    metadata = metadata | {"version": _VERSION, "grid": asdict(store.grid)}
    np.savez_compressed(
        buffer, metadata=json.dumps(metadata), labels=store.labels, templates=store._t
    )
    buffer.seek(0)
    load_profile(buffer)
    atomic_write(path, buffer.getvalue())
