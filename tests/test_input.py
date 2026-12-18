"""Exercise the Windows event sequences that ETX input relies on."""

import sys
from contextlib import contextmanager, nullcontext

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows input")

SESSION, OTHER = 100, 200


class FakeUser32:
    def __init__(self, foreground=(SESSION,)) -> None:
        self.foreground = iter(foreground)
        self.current = SESSION

    def GetForegroundWindow(self) -> int:
        self.current = next(self.foreground, self.current)
        return self.current

    def VkKeyScanW(self, ch: str) -> int:
        if ch == "_":
            return 0x100 | 0xBD
        if ch == "!":
            return 0x100 | ord("1")
        return ord(ch.upper()) | (0x100 if ch.isupper() else 0)

    def MapVirtualKeyW(self, vk: int, kind: int) -> int:
        return vk

    def GetKeyState(self, vk: int) -> int:
        return 0


@pytest.fixture
def keyboard(monkeypatch):
    from cella.win import input

    sent = []
    monkeypatch.setattr(input, "user32", FakeUser32())
    monkeypatch.setattr(input, "_active", lambda _hwnd: nullcontext())
    monkeypatch.setattr(input, "_send", lambda *events: sent.extend(events))
    monkeypatch.setattr(input.time, "sleep", lambda _seconds: None)
    return input, sent


def test_typing_preserves_case_symbols_and_unicode(keyboard):
    input, sent = keyboard
    input.type_text(SESSION, "Fe_🙂\n", delivery=input.Delivery())
    shift, enter = input.KEYS["shift"], input.KEYS["enter"]
    scan, up, unicode = input.KEYEVENTF_SCANCODE, input.KEYEVENTF_KEYUP, input.KEYEVENTF_UNICODE
    assert [(event.u.ki.wScan, event.u.ki.dwFlags) for event in sent] == [
        (shift, scan),
        (ord("F"), scan),
        (ord("F"), scan | up),
        (shift, scan | up),
        (ord("E"), scan),
        (ord("E"), scan | up),
        (shift, scan),
        (0xBD, scan),
        (0xBD, scan | up),
        (shift, scan | up),
        (0xD83D, unicode),
        (0xD83D, unicode | up),
        (0xDE42, unicode),
        (0xDE42, unicode | up),
        (enter, scan),
        (enter, scan | up),
    ]


def test_partial_typing_releases_the_keys_windows_accepted(keyboard, monkeypatch):
    input, sent = keyboard

    def send(*events):
        if not sent:
            sent.extend(events[:2])
            raise input.SendFailed(2, len(events), 0)
        sent.extend(events)

    monkeypatch.setattr(input, "_send", send)
    delivery = input.Delivery()
    with pytest.raises(input.SendFailed, match="accepted 2 of 4"):
        input.type_text(SESSION, "F", delivery=delivery)

    shift, letter = input.KEYS["shift"], ord("F")
    assert [event.u.ki.wScan for event in sent] == [shift, letter, letter, shift]
    assert all(event.u.ki.dwFlags & input.KEYEVENTF_KEYUP for event in sent[2:])
    assert delivery.state == "partial"


def test_press_symbol_sends_its_shift_modifier(keyboard):
    input, sent = keyboard
    input.press(SESSION, "!", delivery=input.Delivery())
    shift, key = input.KEYS["shift"], ord("1")
    assert [event.u.ki.wScan for event in sent] == [shift, key, key, shift]


def test_failed_input_reminimizes_the_window_and_restores_focus(monkeypatch):
    from cella.win import input

    class MinimizedWindow(FakeUser32):
        minimized = True

        def IsIconic(self, hwnd):
            return hwnd == SESSION and self.minimized

        def ShowWindow(self, hwnd, command):
            assert hwnd == SESSION
            self.minimized = command == input.SW_SHOWMINNOACTIVE

    windows = MinimizedWindow((OTHER,))

    def foreground(hwnd):
        assert not windows.IsIconic(hwnd)
        windows.current = hwnd

    def send(*_events):
        assert windows.current == SESSION and not windows.minimized
        raise input.SendFailed(0, 2, 0)

    monkeypatch.setattr(input, "user32", windows)
    monkeypatch.setattr(input, "_bring_to_front", foreground)
    monkeypatch.setattr(input, "_send", send)
    monkeypatch.setattr(input.time, "sleep", lambda _seconds: None)
    delivery = input.Delivery()

    with pytest.raises(input.SendFailed):
        input.type_text(SESSION, "a", delivery=delivery)

    assert windows.minimized and windows.current == OTHER


@pytest.mark.parametrize("focus_lost", [False, True])
def test_paste_uses_konsole_shortcut_and_can_stop_before_enter(keyboard, monkeypatch, focus_lost):
    input, sent = keyboard
    payloads = []
    if focus_lost:
        monkeypatch.setattr(input, "user32", FakeUser32((SESSION, OTHER)))

    @contextmanager
    def clipboard(text):
        payloads.append(text)
        yield

    monkeypatch.setattr(input, "temporary_text", clipboard)
    delivery = input.Delivery()
    expected = [input.KEYS["ctrl"], input.KEYS["shift"], ord("V")]
    expected += list(reversed(expected))
    if focus_lost:
        with pytest.raises(input.NotForeground):
            input.paste_text(SESSION, "one\ntwo\n", delivery=delivery)
        assert delivery.state == "partial"
    else:
        input.paste_text(SESSION, "one\ntwo\n", delivery=delivery)
        expected += [input.KEYS["enter"]] * 2
        assert delivery.state == "complete"
    assert payloads == ["one\r\ntwo"]
    assert [event.u.ki.wScan for event in sent] == expected
