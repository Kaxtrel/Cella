import sys
from dataclasses import replace

import numpy as np
import pytest

from cella import etx_calibrate
from cella.core import glyphs, rows
from cella.core.etx_profile import ProfileError, load_profile, save_profile
from cella.core.screen import Screen
from cella.core.session import Session
from tests.conftest import render


def test_fallback_cannot_overwrite_matched_cells(monkeypatch):
    grid = rows.Grid(origin_x=0, origin_y=0, pitch=6, char_w=4, rows=1, cols=3)
    template = np.ones(24, np.float32)
    features = np.array([[np.zeros_like(template), template, np.zeros_like(template)]])
    cells = glyphs.Cells(grid, features, np.ones((1, 3), dtype=bool))
    store = glyphs.Store()
    store.add("A", template)
    monkeypatch.setattr(glyphs, "cells", lambda *_: cells)
    monkeypatch.setattr(glyphs, "_cursor", lambda _: np.zeros((1, 3), dtype=bool))
    monkeypatch.setattr(glyphs, "_no_spill", lambda *_: None)
    frame = render([], size=(12, 6))
    box = (0, 0, 12, 6)

    for ambiguous in ("", "xyz"):
        result = glyphs.read(
            frame, grid, box, store, lambda regions, value=ambiguous: [value] * len(regions)
        )
        assert result.texts == ("�A�",)
    result = glyphs.read(frame, grid, box, store, lambda _: ["xA", "Ay"])
    assert result.texts == ("xAy",)


def test_profile_without_glyph_templates_is_rejected(tmp_path):
    store = glyphs.Store(grid=rows.Grid(origin_x=0, origin_y=0, pitch=6, char_w=4, rows=1, cols=1))
    path = tmp_path / "profile.npz"

    with pytest.raises(ProfileError, match="glyph templates"):
        save_profile(path, {}, store)

    assert not path.exists()


@pytest.mark.windows
@pytest.mark.skipif(sys.platform != "win32", reason="The calibration demo uses Consolas on Windows")
def test_calibration_saves_a_grid_that_reads_all_validation_lines(tmp_path, monkeypatch, source):
    monkeypatch.setattr(sys, "argv", ["etx_calibrate", "--demo", "--output", str(tmp_path)])
    assert etx_calibrate.main() == 0

    metadata, store = load_profile(tmp_path / "demo" / "profile.npz")
    frame, _, _, _ = etx_calibrate.demo_frame()
    frame = replace(frame, dpi_scale=1.0)
    source.profile_metadata, source.glyph_profile = metadata, store
    session = Session(Screen(source))

    assert session.body(frame) == tuple(metadata["body"])
    assert session.calibration_state(frame) == "ready"
    assert [line.text for line in session.read(frame)] == list(etx_calibrate.SAMPLE)
    assert session.glyphs == 94
    assert source.reread_calls == []
