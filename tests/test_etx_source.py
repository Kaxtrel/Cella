import pytest

from cella.core.models import WindowInfo
from cella.core.screen import ScreenError
from cella.win import approval, input, pause, window
from cella.win.source import ETXSource


def test_ambiguous_window_title_refuses_to_pick_by_enumeration_order(
    tmp_path, monkeypatch, input_policy
):
    first = (1, "first - Konsole", "etxc.exe")
    second = (2, "second - Konsole", "etxc.exe")
    monkeypatch.setattr(window, "list_windows", lambda title: [first, second])
    source = ETXSource(profile_path=tmp_path / "profile.npz", input_policy=input_policy)

    with pytest.raises(ScreenError, match="window_ambiguous.*first - Konsole.*second - Konsole"):
        source.window("Konsole")


@pytest.mark.parametrize(
    ("decision", "error_code"),
    [
        ("allow", None),
        ("deny", "approval_denied"),
        ("switch", "window_changed"),
    ],
)
def test_risky_text_requires_local_approval(
    tmp_path, monkeypatch, input_policy, decision, error_code
):
    source = ETXSource(profile_path=tmp_path / "profile.npz", input_policy=input_policy)
    target = WindowInfo(1, "Konsole", "etxc.exe", False, True, (640, 400), 1.0)
    events = []
    monkeypatch.setattr(pause, "_available", True)
    monkeypatch.setattr(pause, "status", lambda: "ready")
    monkeypatch.setattr(window, "is_etx", lambda hwnd: hwnd == target.hwnd)
    monkeypatch.setattr(window, "title", lambda _hwnd: target.title)

    def send(hwnd, payload, *, delivery):
        delivery.check()
        events.append(("send", hwnd, payload))

    def confirm(title, reason, op, payload, _check):
        assert "rm" in reason and op == "type"
        events.append(("confirm", title, payload))
        if decision == "switch":
            monkeypatch.setattr(window, "title", lambda _hwnd: "Other session")
        return decision != "deny"

    monkeypatch.setattr(input, "type_text", send)
    monkeypatch.setattr(approval, "confirm", confirm)
    command = "rm ./example.txt\n"
    expected: list[tuple[str, str | int, str]] = [("confirm", target.title, command)]
    if error_code is None:
        source.type_text(target, command)
        expected.append(("send", target.hwnd, command))
    else:
        with pytest.raises(ScreenError) as raised:
            source.type_text(target, command)
        assert raised.value.code == error_code
        assert raised.value.delivery == "none"
    assert events == expected


def test_ordinary_text_and_enter_send_without_approval(tmp_path, monkeypatch, input_policy):
    source = ETXSource(profile_path=tmp_path / "profile.npz", input_policy=input_policy)
    target = WindowInfo(1, "Konsole", "etxc.exe", False, True, (640, 400), 1.0)
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(window, "is_etx", lambda hwnd: hwnd == target.hwnd)

    def confirm(*_args):
        pytest.fail("Ordinary input opened a confirmation")

    def record(op):
        def send(hwnd, payload, *, delivery):
            assert hwnd == target.hwnd
            delivery.check()
            events.append((op, payload))

        return send

    def check():
        pass

    monkeypatch.setattr(approval, "confirm", confirm)
    monkeypatch.setattr(input, "type_text", record("type"))
    monkeypatch.setattr(input, "paste_text", record("paste"))
    monkeypatch.setattr(input, "press", record("press"))
    source.type_text(target, "pwd\n", check=check)
    source.paste_text(target, "ls -l", check=check)
    source.press(target, "enter", check=check)
    assert events == [("type", "pwd\n"), ("paste", "ls -l"), ("press", "enter")]
