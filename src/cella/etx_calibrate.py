"""Build or verify a local ETX glyph profile and write an offline HTML report."""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import sys
import time
from datetime import datetime
from html import escape
from io import BytesIO, TextIOWrapper
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from cella.core import glyphs, rows
from cella.core.etx_profile import (
    PROFILE_DIR,
    PROFILE_PATH,
    ProfileError,
    atomic_write,
    load_profile,
    save_profile,
)
from cella.core.models import Frame, Line
from cella.core.models import rows as group_lines
from cella.core.panes import terminal_body
from cella.core.screen import Screen, ScreenError
from cella.core.watch import changed_bbox

START, END = "ETXCUTSTART", "ETXCUTEND"
LETTERS = "".join(glyphs.ALPHABET)
SHUFFLED = LETTERS[::3] + LETTERS[1::3] + LETTERS[2::3]
CHECKS = (
    SHUFFLED[:47],
    SHUFFLED[47:],
    "/etc/hosts  Report_Q1-v2.0.LOG",
    "0O1Il  qpsuzw QPSUZW  a file.txt",
    "./libExample.so.1.0  a_b-c+42",
)
SAMPLE = (START, *glyphs.ALPHABET, *CHECKS, END)


class CalibrationError(RuntimeError):
    pass


class ProfileMismatch(CalibrationError):
    pass


def sample_command(start: str = START, end: str = END) -> str:
    # Let the remote printf generate every letter and shell-sensitive byte.
    payload = "\n".join(SAMPLE[1:-1])
    encoded = "".join(
        f"\\{ord(char):03o}" if char.isalpha() or char in "\\'!%\x60\n" else char
        for char in payload
    )
    # Encode the first marker characters to distinguish output from the command echo.
    first = f"\\{ord(start[0]):03o}{start[1:]}"
    last = f"\\{ord(end[0]):03o}{end[1:]}"
    return f"printf '{first}\\012{encoded}\\012{last}\\012'"


def sample_markers(lines: list[Line], start: str, end: str) -> tuple[Line, Line] | None:
    end_line = None
    for line_group in reversed(group_lines(lines)):
        label = "".join("".join(ln.text.split()) for ln in line_group).upper()
        if label == end:
            end_line = max(line_group, key=lambda ln: ln.box[3])
        elif label == start and end_line is not None:
            return max(line_group, key=lambda ln: ln.box[3]), end_line
    return None


def capture_sample(title: str) -> tuple[Frame, list[Line], tuple[Line, Line], dict]:
    from cella.win.ocr import Ocr
    from cella.win.source import ETXSource

    source = ETXSource()
    window, before = Screen(source).frame(title)

    try:
        engine = Ocr()
    except Exception as error:
        raise CalibrationError(f"无法启动 Windows OCR：{error}") from error

    def recognize(frame: Frame) -> list[Line]:
        try:
            return engine.recognize(frame)
        except Exception as error:
            raise CalibrationError(f"Windows OCR 读取失败：{error}") from error

    try:
        before_lines = recognize(before)
    except CalibrationError:
        before_lines = []
    before_text = "".join(part for line in before_lines for part in line.text.split())
    if before_text.rstrip("!！") == "禁止截屏":
        raise CalibrationError("当前 ETX 画面显示禁止截屏。")

    # Give this run its own signatures so a previous sample cannot be reused.
    suffix = "".join(secrets.choice("ACDEFGHKMNPRSTVWXYZ") for _ in range(6))
    start, end = START + suffix, END + suffix
    body = terminal_body(before)
    source.type_text(window, sample_command(start, end) + "\n")
    deadline = time.monotonic() + 8.0
    previous = before
    changed = False
    while time.monotonic() < deadline:
        frame = source.frame(window)
        if not frame.same_pixels(previous):
            changed = changed or changed_bbox(before, frame, body, min_area=0) is not None
            lines = recognize(frame)
            markers = sample_markers(lines, start, end)
            if markers is not None:
                return (
                    frame,
                    lines,
                    markers,
                    {
                        "source": "ETX",
                        "process": window.process,
                        "dpi_scale": window.dpi_scale,
                        "width": frame.width,
                        "height": frame.height,
                    },
                )
            previous = frame
        time.sleep(0.15)
    if not changed:
        raise CalibrationError("Windows 已接收按键，8 秒内未观察到终端正文有可见响应。")
    raise CalibrationError("终端画面有变化，但 OCR 未找到本次完整的校准样本。")


def middle(line: Line) -> float:
    return line.box[1] + line.box[3] / 2


def measure(
    frame: Frame, lines: list[Line], markers: tuple[Line, Line]
) -> tuple[rows.Grid, tuple[int, int, int, int], tuple[int, int]]:
    start, end = map(middle, markers)
    pitch = (end - start) / (len(SAMPLE) - 1)
    # Sample-only region, excluding scrollback and mostly empty pixels.
    left = max(0, min(line.box[0] for line in markers) - round(pitch / 2))
    top = max(0, round(start - pitch / 2))
    bottom = min(frame.height, round(end + pitch / 2))
    box = (left, top, frame.width - left, bottom - top)
    if pitch < 6 or box[3] < 4:
        raise CalibrationError("样本行坐标异常。")
    grid = rows.calibrate(frame, lines, box)
    if grid is None or abs(grid.pitch - pitch) > 1.0:
        raise CalibrationError("无法测量字符网格。请确认全部样本行可见，且终端未折行。")
    return grid, box, (round(start + pitch / 2), round(start + 2.5 * pitch))


def validation_rows(grid: rows.Grid, markers: tuple[Line, Line]) -> list[int]:
    start, end = map(middle, markers)
    pitch = (end - start) / (len(SAMPLE) - 1)
    return [
        round((start + offset * pitch - grid.origin_y) / grid.pitch - 0.5)
        for offset in range(3, len(SAMPLE) - 1)
    ]


def verify(
    frame: Frame,
    grid: rows.Grid,
    box: tuple[int, int, int, int],
    markers: tuple[Line, Line],
    store: glyphs.Store,
) -> list[str]:
    result = glyphs.read(frame, grid, box, store)
    return [
        (result.texts[index] or "") if 0 <= index < len(result.texts) else ""
        for index in validation_rows(grid, markers)
    ]


def demo_frame() -> tuple[Frame, list[Line], tuple[Line, Line], dict]:
    font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts" / "consola.ttf"), 22)
    pitch, left, top = 29, 14, 9
    width = round(font.getlength("M") * 58) + 2 * left
    height = top + pitch * len(SAMPLE) + 8
    image = Image.new("RGB", (width, height), "#14181c")
    canvas = ImageDraw.Draw(image)
    lines = []
    for row, text in enumerate(SAMPLE):
        y = top + row * pitch
        canvas.text((left, y), text, fill="#ecedf0", font=font)
        x0, y0, x1, y1 = (round(coord) for coord in canvas.textbbox((left, y), text, font=font))
        lines.append(Line(text, (x0, y0, x1 - x0, y1 - y0)))
    frame = Frame(width, height, image.tobytes("raw", "BGRX"), 1, time.time())
    return (
        frame,
        lines,
        (lines[0], lines[-1]),
        {
            "source": "合成样例 · Consolas",
            "width": width,
            "height": height,
            "dpi_scale": 1.0,
        },
    )


def highlighted(expected: str, actual: str) -> tuple[str, str, int]:
    size = max(len(expected), len(actual))
    columns = zip(expected.ljust(size, "\0"), actual.ljust(size, "\0"), strict=True)
    wanted, observed = [], []
    errors = 0
    for left, right in columns:
        differs = left != right
        errors += differs
        for output, char in ((wanted, left), (observed, right)):
            text = escape({" ": "·", "\0": "∅"}.get(char, char))
            output.append(f"<mark>{text}</mark>" if differs else text)
    return "".join(wanted), "".join(observed), errors


def validation_image(
    frame: Frame, grid: rows.Grid, markers: tuple[Line, Line], checks: list[str]
) -> str:
    indices = validation_rows(grid, markers)
    if not all(0 <= index < grid.rows for index in indices):
        return ""
    width = min(grid.cols, max(map(len, CHECKS + tuple(checks))))
    x, y, w, _ = grid.row_box(indices[0], width)
    _, bottom_y, _, bottom_h = grid.row_box(indices[-1], width)
    image = frame.image().crop((x, y, x + w, bottom_y + bottom_h)).convert("RGB")
    canvas = ImageDraw.Draw(image)
    for index, expected, actual in zip(indices, CHECKS, checks, strict=True):
        _, y0, _, h = grid.row_box(index)
        for col in range(min(width, max(len(expected), len(actual)))):
            if expected[col : col + 1] != actual[col : col + 1]:
                canvas.rectangle(
                    (grid.col_x(col) - x, y0 - y, grid.col_x(col + 1) - x - 1, y0 + h - y - 1),
                    outline="#fb7467",
                    width=2,
                )
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def report(
    path: Path,
    metadata: dict,
    grid: rows.Grid | None,
    template_count: int,
    checks: list[str] | None,
    error: str | None,
    status: str,
    image_data: str = "",
) -> None:
    details = []
    mismatches = 0
    if checks is not None:
        for expected, actual in zip(CHECKS, checks, strict=True):
            wanted, observed, errors = highlighted(expected, actual)
            mismatches += errors
            outcome = f"{errors} 格不符" if errors else "通过"
            details.append(
                f'<tr><th scope="row">{outcome}</th><td><code>{wanted}</code></td>'
                f"<td><code>{observed}</code></td></tr>"
            )
    summary = ""
    if checks is not None:
        exact = sum(want == got for want, got in zip(CHECKS, checks, strict=True))
        summary = f"整行匹配 {exact}/{len(CHECKS)} · 不符字符格 {mismatches}"
    grid_text = f"{grid.char_w:g} × {grid.pitch:g} px" if grid else "未测得"
    layout = ""
    if "body" in metadata:
        x, y, w, h = metadata["body"]
        layout = (
            f"<span>窗口 {metadata['width']} × {metadata['height']} px"
            f" · DPI {metadata['dpi_scale']:g}×</span>"
            f"<span>正文 ({x}, {y}) · {w} × {h} px</span>"
        )
    table = (
        "<h2>独立验证文本</h2>"
        '<p class="muted">红色标出差异，· 表示空格，∅ 表示缺少字符。</p>'
        '<div class="table"><table><thead><tr>'
        "<th>结果</th><th>预期</th><th>字形读取</th>"
        "</tr></thead><tbody>" + "".join(details) + "</tbody></table></div>"
        if details
        else ""
    )
    failure = f'<p class="problem">{escape(error)}</p>' if error else ""
    preview = (
        '<h2>验证画面</h2><img class="terminal" alt="五行验证样本，错读字符格用红框标出" '
        f'src="data:image/png;base64,{image_data}">'
        if image_data
        else ""
    )
    html = f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ETX 字形校准</title>
<style>
:root {{color-scheme:light dark; font:16px Inter,system-ui,sans-serif;
color:light-dark(#172526,#e4eded);
background:light-dark(#f1f5f4,#121a1b); --line:light-dark(#c9d8d6,#334649);
--muted:light-dark(#526968,#a7bfbb);}}
body {{max-width:76rem; margin:3rem auto; padding:0 1.5rem;}}
header {{border-top:4px solid light-dark(#30766a,#83cdbd); padding-top:1.3rem;}}
h1 {{font-size:clamp(1.85rem,4vw,3rem); margin:.2rem 0 .65rem;}}
h2 {{font-size:1.2rem; margin-top:2.4rem;}}
p {{margin:.5rem 0; line-height:1.55;}}
.muted {{color:var(--muted);}} .summary {{font-size:1.2rem; font-weight:650;}}
.problem {{color:light-dark(#a03731,#ffafaa);}}
.metadata {{display:flex; flex-wrap:wrap; gap:.5rem 1.6rem; padding:1rem 0;
border-bottom:1px solid var(--line);}}
.table {{overflow-x:auto;}}
table {{border-collapse:collapse; width:100%; text-align:left;}}
th,td {{padding:.8rem .6rem; border-bottom:1px solid var(--line);}}
td code {{font: .94rem 'IBM Plex Mono',Consolas,monospace; white-space:pre;}}
mark {{background:light-dark(#f8cec8,#603330); color:light-dark(#841f1b,#ffd7d1);
text-decoration:underline; text-underline-offset:.2em;}}
.terminal {{display:block; max-width:100%; height:auto;}}
@media(max-width:600px) {{body {{margin:1.4rem auto; padding:0 .9rem;}}}}
</style>
<main><header><p class="muted">{escape(metadata["source"])} · {escape(metadata["at"])}</p>
<h1>ETX 字形校准</h1><p class="summary">{escape(status)}</p><p>{summary}</p>{failure}</header>
<div class="metadata"><span>字符格 {grid_text}</span>
<span>已加载模板 {template_count}/{len(LETTERS)}</span>{layout}</div>
{table}{preview}</main></html>
"""
    atomic_write(path, html.encode("utf-8"))


def main() -> int:
    if isinstance(sys.stdout, TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--demo", action="store_true", help="用合成画面生成样例")
    modes.add_argument("--verify", action="store_true", help="用新画面验证已保存模板")
    modes.add_argument("--print-command", action="store_true", help="查看校准打印命令")
    parser.add_argument("--window-title", default="Konsole", help="目标 ETX 窗口标题")
    parser.add_argument("--output", type=Path, default=PROFILE_DIR, help="报告和模板的输出目录")
    args = parser.parse_args()
    if args.print_command:
        print(sample_command())
        return 0
    if sys.platform != "win32":
        parser.error("ETX 校准需要 Windows。")

    output = args.output / "demo" if args.demo else args.output
    output.mkdir(parents=True, exist_ok=True)
    profile, report_path = output / "profile.npz", output / "report.html"
    if args.verify and output == PROFILE_DIR:
        profile = PROFILE_PATH
    grid, store, checks, error = None, glyphs.Store(), None, None
    image_data = ""
    metadata: dict[str, Any] = {
        "source": "合成样例" if args.demo else "ETX",
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    try:
        if args.verify and not profile.is_file():
            raise ProfileMismatch("尚无校准模板。请先运行校准。")
        saved = load_profile(profile) if args.verify else None
        frame, lines, markers, capture_info = (
            demo_frame() if args.demo else capture_sample(args.window_title)
        )
        metadata.update(capture_info)
        if saved is None:
            grid, box, band = measure(frame, lines, markers)
            store = glyphs.learn_fitted(frame, grid, box, band)
            if store.grid is None:
                raise CalibrationError("未能从两行样本提取完整的 94 个字形。")
            box = terminal_body(frame)
            grid = rows.body_grid(frame, store.grid, box)
        else:
            saved_meta, store = saved
            if store.grid is None or any(
                saved_meta[key] != metadata[key] for key in ("width", "height", "dpi_scale")
            ):
                raise ProfileMismatch("当前窗口尺寸或 DPI 已变化。")
            box = tuple(saved_meta["body"])
            grid = store.grid
        metadata["body"] = box
        checks = verify(frame, grid, box, markers, store)
        image_data = validation_image(frame, grid, markers, checks)
        if tuple(checks) != CHECKS:
            raise ProfileMismatch("独立验证文本存在错读，请检查标出的字符。")
        if not args.verify:
            store.grid = grid
            save_profile(profile, metadata, store)
        status = "校准可用 · 验证通过" if args.verify else "校准通过 · 已保存模板"
    except (CalibrationError, ScreenError, OSError, ValueError) as failure:
        error = str(failure)
        outcome = "校准未通过"
        if args.verify:
            if not profile.is_file():
                outcome = "尚未校准"
            elif isinstance(failure, (ProfileMismatch, ProfileError)):
                outcome = "需重新校准"
            else:
                outcome = "复验未完成"
        status = outcome + (" · 保留已保存模板" if profile.is_file() else " · 暂无模板")

    report(report_path, metadata, grid, len(store), checks, error, status, image_data)
    print(status)
    if error:
        print(error)
    print(report_path.resolve())
    return int(error is not None)


if __name__ == "__main__":
    raise SystemExit(main())
