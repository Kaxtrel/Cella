"""Run the ETX MCP server or call one of its tools from the command line."""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from cella import version

if TYPE_CHECKING:
    from mcp.server import MCPServer

    from cella.core.screen import Source


def _source(args: argparse.Namespace) -> Source:
    if sys.platform != "win32":
        sys.exit("not_windows: ETX window capture requires Windows.")
    from cella.core.input_policy import POLICY_PATH, load_policy
    from cella.win.source import ETXSource

    path = args.input_policy or POLICY_PATH
    try:
        policy = load_policy(path)
    except (OSError, ValueError) as error:
        sys.exit(f"invalid_input_policy: {path}: {error}")
    source = ETXSource(args.ocr_device, args.etx_profile, input_policy=policy)
    if args.cmd is None:
        from cella.win import pause

        pause.status()
    return source


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="cella", description=__doc__, allow_abbrev=False)
    parser.add_argument("--version", action="version", version=f"cella {version()}")
    parser.add_argument("--window-title", default="Konsole")
    parser.add_argument("--etx-profile", type=Path, help="saved ETX glyph profile")
    parser.add_argument("--input-policy", type=Path, help="override the default cella-policy.toml")
    parser.add_argument(
        "--ocr-device",
        choices=("NPU", "CPU"),
        default="AUTO",
        help="PP-OCRv6 device (default: prefer NPU)",
    )
    commands = parser.add_subparsers(dest="cmd")
    commands.add_parser("status", help="show the ETX window and its calibration")
    read = commands.add_parser("read", help="read terminal text")
    read.add_argument("--region")
    read.add_argument("--format", choices=("auto", "lines", "detailed"))
    read.add_argument("--verify", choices=("none", "flagged", "all"))
    read.add_argument("--offset", type=int)
    read.add_argument("--limit", type=int)
    find = commands.add_parser("find", help="find terminal text")
    find.add_argument("query")
    find.add_argument("--regex", action="store_true")
    find.add_argument("--all", action="store_true")
    find.add_argument("--region")
    wait = commands.add_parser("wait", help="wait for terminal text or a stable picture")
    condition = wait.add_mutually_exclusive_group()
    condition.add_argument("--text")
    condition.add_argument("--regex")
    condition.add_argument("--gone")
    wait.add_argument("--region")
    wait.add_argument("--timeout", dest="timeout_s", type=float)
    screenshot = commands.add_parser("screenshot", help="save the ETX window as WebP")
    screenshot.add_argument("file", type=Path)
    screenshot.add_argument("--region")
    screenshot.add_argument("--max-long-edge", type=int)
    act = commands.add_parser("act", help="scroll, type, paste, or press a terminal chord")
    act.add_argument("op", choices=("scroll", "type", "paste", "press"))
    contents = act.add_mutually_exclusive_group()
    contents.add_argument("--text")
    contents.add_argument("--stdin", action="store_true", help="read UTF-8 text from stdin")
    act.add_argument("--enter", action="store_true", help="append a newline to the input")
    act.add_argument("--keys")
    act.add_argument("--ticks", type=int)
    act.add_argument("--expect", choices=("etx", "etx.shell"))
    act.add_argument("--until", metavar="REGEX", help="wait for a new terminal line to match")
    act.add_argument("--timeout", dest="timeout_s", type=float, help="seconds to wait for --until")
    output = act.add_mutually_exclusive_group()
    output.add_argument("--show", choices=("changed", "added", "full", "none"))
    output.add_argument(
        "--quiet", dest="show", action="store_const", const="none", help="same as --show none"
    )

    args = parser.parse_args()
    from cella.server import build_server

    server = build_server(_source(args), args.window_title)
    if args.cmd is None:
        server.run("stdio")
        return
    fields = vars(args).copy()
    for name in ("cmd", "window_title", "etx_profile", "input_policy", "ocr_device", "file"):
        fields.pop(name, None)
    if args.cmd == "act":
        if fields.pop("stdin"):
            if isinstance(sys.stdin, io.TextIOWrapper):
                sys.stdin.reconfigure(encoding="utf-8-sig", errors="strict", newline=None)
            try:
                fields["text"] = sys.stdin.read().removesuffix("\n")
            except UnicodeDecodeError:
                parser.error("--stdin requires UTF-8 text")
        if fields.pop("enter"):
            fields["text"] = (fields["text"] or "") + "\n"
    region = fields.get("region")
    if region and "," in region:
        try:
            fields["region"] = [int(value.strip()) for value in region.split(",")]
        except ValueError:
            parser.error("--region expects etx.body, screen, or x,y,width,height")
    asyncio.run(
        _call(
            server,
            args.cmd,
            {key: value for key, value in fields.items() if value is not None},
            getattr(args, "file", None),
        )
    )


async def _call(server: MCPServer, cmd: str, fields: dict[str, object], path: Path | None) -> None:
    from mcp import Client
    from mcp.types import ImageContent, TextContent

    async with Client(server) as client:
        result = await client.call_tool(f"cella_{cmd}", fields)
    output = "\n".join(item.text for item in result.content if isinstance(item, TextContent))
    if result.is_error:
        sys.exit(output)
    if path is not None:
        for item in result.content:
            if isinstance(item, ImageContent):
                path.write_bytes(base64.b64decode(item.data))
                break
    if output:
        print(output)


if __name__ == "__main__":
    main()
