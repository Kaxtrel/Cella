"""The ETX CLI calls the same tools as the MCP server."""

import io
import json
import sys

import pytest

from cella import __main__ as cli


def run(monkeypatch, source, *argv: str, stdin: str = "") -> None:
    monkeypatch.setattr(cli, "_source", lambda _args: source)
    monkeypatch.setattr(sys, "argv", ["cella", *argv])
    stream = io.TextIOWrapper(io.BytesIO(stdin.encode("utf-8")), encoding="gbk")
    monkeypatch.setattr(sys, "stdin", stream)
    cli.main()


@pytest.mark.parametrize("op", ("type", "paste"))
def test_cli_sends_stdin_once_and_reports_timeout(monkeypatch, source, capsys, op):
    run(
        monkeypatch,
        source,
        "act",
        op,
        "--stdin",
        "--enter",
        "--until",
        "^done$",
        "--timeout",
        "0.01",
        "--quiet",
        stdin="printf 中文\r\n",
    )
    assert source.inputs == [(op, "printf 中文\n")]
    assert json.loads(capsys.readouterr().out) == {
        "op": op,
        "sent": "complete",
        "matched": False,
        "changed": False,
    }
