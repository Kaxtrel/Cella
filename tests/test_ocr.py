import sys

import pytest

from cella.core.screen import Screen
from cella.core.session import Session


@pytest.mark.windows
@pytest.mark.skipif(sys.platform != "win32", reason="The project ships PP-OCRv6 for Windows")
def test_ppocr_reads_changed_terminal_text_without_a_profile(source, monkeypatch):
    from cella.win.recognize import Recognizer

    monkeypatch.setattr(source, "reread", Recognizer().read)
    source.items = [("Order AB12 shipped", 20, 30)]
    screen = Screen(source)
    session = Session(screen)

    _, frame = screen.frame(None)
    assert [line.text for line in session.read(frame)] == ["Order AB12 shipped"]
    assert session.glyphs == 0

    source.items[0] = ("Order AB13 shipped", 20, 30)
    _, frame = screen.frame(None)
    assert [line.text for line in session.read(frame)] == ["Order AB13 shipped"]
