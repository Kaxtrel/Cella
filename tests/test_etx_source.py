import pytest

from cella.core.screen import ScreenError
from cella.win import window
from cella.win.source import ETXSource


def test_ambiguous_window_title_refuses_to_pick_by_enumeration_order(tmp_path, monkeypatch):
    first = (1, "first - Konsole", "etxc.exe")
    second = (2, "second - Konsole", "etxc.exe")
    monkeypatch.setattr(window, "list_windows", lambda title: [first, second])
    source = ETXSource(profile_path=tmp_path / "profile.npz")

    with pytest.raises(ScreenError, match="window_ambiguous.*first - Konsole.*second - Konsole"):
        source.window("Konsole")
