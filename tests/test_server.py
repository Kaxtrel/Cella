"""The ETX tools use synthetic frames and input."""

import asyncio
import json
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp.types import ImageContent, TextContent

from cella import server
from cella.core import screen
from cella.core.models import Line
from cella.core.screen import ScreenError
from cella.core.watch import format_diff
from cella.server import build_server


def text(result: Any) -> str:
    assert isinstance(result.content[0], TextContent)
    return result.content[0].text


async def test_queued_input_cannot_resume_after_escape(source, monkeypatch):
    generation = 0

    def begin():
        started = generation

        def check():
            if generation != started:
                raise ScreenError("input_paused", "Interrupted")

        return check

    class Queue:
        def __enter__(self):
            nonlocal generation
            generation += 2  # Pause, then resume before this action acquires the lock.

        def __exit__(self, *_args):
            pass

    monkeypatch.setattr(source, "begin_input", begin)
    monkeypatch.setattr(server, "Lock", Queue)
    async with Client(build_server(source)) as client:
        result = await client.call_tool("cella_act", {"op": "type", "text": "pwd\n"})

    assert result.is_error and text(result) == "input_paused: Interrupted sent=none"
    assert not source.inputs


async def test_timed_out_request_cannot_send_after_approval(source, monkeypatch):
    pending, release, finished = Event(), Event(), Event()
    sent = source.type_text

    def approve_then_send(window, payload, *, check):
        pending.set()
        try:
            assert release.wait(5)
            sent(window, payload, check=check)
        finally:
            finished.set()

    monkeypatch.setattr(source, "type_text", approve_then_send)
    async with Client(build_server(source)) as client:
        try:
            task = asyncio.create_task(
                client.call_tool(
                    "cella_act",
                    {"op": "type", "text": "pwd\n", "show": "none"},
                    read_timeout_seconds=0.5,
                )
            )
            assert await asyncio.to_thread(pending.wait, 2)
            with pytest.raises(MCPError, match="(?i)timed out"):
                await task
        finally:
            release.set()
        assert await asyncio.to_thread(finished.wait, 2)
    assert not source.inputs


async def test_screenshot_and_act_can_use_a_minimized_window(source):
    source.minimized = True
    async with Client(build_server(source)) as client:
        screenshot = await client.call_tool("cella_screenshot", {})
        action = await client.call_tool("cella_act", {"op": "type", "text": "pwd", "show": "none"})
        status = await client.call_tool("cella_status", {})

    assert not screenshot.is_error
    assert isinstance(screenshot.content[1], ImageContent)
    assert json.loads(text(action))["sent"] == "complete"
    assert source.inputs == [("type", "pwd")]
    assert json.loads(text(status))["state"] == "minimized"
    assert source.frame_id == 1


@pytest.mark.parametrize(
    ("ticks", "expected"),
    [(-2, ["L1 new", "L2 idle"]), (2, ["L0 idle", "L1 new"])],
)
async def test_act_show_added_returns_only_newly_visible_lines(
    source, monkeypatch, ticks, expected
):
    before = [("idle", 10, 10), ("old", 10, 40), ("idle", 10, 70)]
    after = [("idle", 10, 10), ("new", 10, 40), ("idle", 10, 70)]
    capture = source.frame
    reread = source.reread

    def next_frame(window):
        source.items = after if source.inputs else before
        return capture(window)

    def read_frame(frame, boxes, margin):
        with monkeypatch.context() as patch:
            patch.setattr(source, "items", before if frame.frame_id == 1 else after)
            return reread(frame, boxes, margin)

    monkeypatch.setattr(source, "frame", next_frame)
    monkeypatch.setattr(source, "reread", read_frame)
    async with Client(build_server(source)) as client:
        result = await client.call_tool(
            "cella_act", {"op": "scroll", "ticks": ticks, "show": "added"}
        )

    assert not result.is_error
    assert text(result).splitlines()[2:-1] == expected


def test_diff_returns_one_changed_row_in_repeated_output():
    box = (0, 0, 20, 12)
    old = [Line("idle", box, ())] * 220
    new = old.copy()
    new[37] = Line("event", box, ())

    assert format_diff(old, new, include_removed=False).splitlines()[1:-1] == ["L37 event"]


async def test_act_ignores_ocr_drift_outside_a_match_until_a_second_line_appears(
    source, monkeypatch
):
    source.items = [("/home/test", 10, 10)]
    source.misreads["/home/test"] = "/home/test  \ufffd\ufffd"
    capture = source.frame
    after_send = 0

    def next_frame(window):
        nonlocal after_send
        if source.inputs:
            after_send += 1
            if after_send == 1:
                source.items.append(("$ pwd", 10, 40))
                source.misreads["/home/test"] = "/home/test  \u04bb"
            elif after_send == 2:
                source.items.append(("/home/test", 10, 70))
        return capture(window)

    monkeypatch.setattr(source, "frame", next_frame)
    async with Client(build_server(source)) as client:
        result = await client.call_tool(
            "cella_act", {"op": "type", "text": "pwd\n", "until": r"^/\S+", "timeout_s": 1}
        )
        assert not result.is_error
        assert "matched=true changed=true" in text(result)
        changes = text(result).splitlines()
        assert "- L0 /home/test  \ufffd\ufffd" in changes
        assert "+ L1 $ pwd" in changes
        assert any(row.startswith("+ L2 /home/test") for row in changes)
        assert after_send == 2

        concise = await client.call_tool("cella_read", {})
        assert "L1 $ pwd" in text(concise).splitlines()

        detailed = await client.call_tool("cella_read", {"format": "detailed"})
        assert len(json.loads(text(detailed).splitlines()[2])[1]["box"]) == 4

        found = await client.call_tool("cella_find", {"query": "pwd"})
        assert len(json.loads(text(found))["matches"][0]["box"]) == 4

        source.items.append(("Result  OK", 10, 100))
        for pattern, expected in (("^Result  OK$", True), ("^Result OK$", False)):
            found = await client.call_tool("cella_find", {"query": pattern, "regex": True})
            assert bool(json.loads(text(found))["matches"]) is expected


@pytest.mark.parametrize(
    ("method", "code", "until"),
    [
        ("reread", "verify_unavailable", "^output$"),
        ("frame", "no_frames", None),
    ],
)
async def test_act_reports_input_already_sent_if_readback_fails(
    source, monkeypatch, method, code, until
):
    def fail(*_args):
        raise ScreenError(code, "Unavailable in this test.")

    monkeypatch.setattr(source, method, fail)
    async with Client(build_server(source)) as client:
        result = await client.call_tool(
            "cella_act", {"op": "type", "text": "pwd\n", "until": until}
        )
    assert result.is_error
    assert code in text(result) and text(result).endswith("sent=complete")
    assert source.inputs == [("type", "pwd\n")]


async def test_act_does_not_capture_again_after_baseline_exhausts_deadline(source, monkeypatch):
    now = 0.0
    reread = source.reread

    def slow_read(*args):
        nonlocal now
        now += 0.08
        return reread(*args)

    clock = SimpleNamespace(monotonic=lambda: now)
    monkeypatch.setattr(screen, "time", clock)
    monkeypatch.setattr(server, "time", clock)
    monkeypatch.setattr(source, "reread", slow_read)
    async with Client(build_server(source)) as client:
        result = await client.call_tool(
            "cella_act",
            {"op": "type", "text": "pwd\n", "until": "^done$", "timeout_s": 0.01, "show": "none"},
        )
    assert json.loads(text(result)) == {
        "op": "type",
        "sent": "complete",
        "matched": False,
        "changed": False,
    }
    assert source.frame_id == 1
