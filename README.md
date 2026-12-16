# Cella

Cella reads an ETX terminal window on Windows and serves its text through a local
MCP server or a command-line interface. The target window title defaults to `Konsole`.

## Start

With Cella installed in Miniforge, run `status` to check the window.

```powershell
& 'D:\Software\miniforge3\python.exe' -m cella status
```

Start the same command without `status` to run the MCP server over stdio. Use
`--window-title` to select another ETX window. The ETX guide covers installation,
OCR device selection, and the independent glyph calibration command. [ETX guide](ETX.md)

## CLI and MCP

| CLI | MCP tool | Use |
|---|---|---|
| `status` | `cella_status` | Check the target window and saved glyph calibration. |
| `read` | `cella_read` | Read `etx.body` or `screen`. Use offset and limit to page through visible lines. |
| `find` | `cella_find` | Find text or a regex in a region, with an option to return every match. |
| `wait` | `cella_wait` | Wait for text to appear or disappear, a regex to match, or the screen to settle. |
| `screenshot` | `cella_screenshot` | Capture the window or a region as WebP. The CLI takes an output path. |
| `act` | `cella_act` | Scroll, type, paste, or press keys in the selected ETX window. |

```powershell
cella read --region etx.body --offset 0 --limit 40 --verify flagged
cella find '(?i)Warning|Error' --regex --all --region etx.body
cella wait --text 'Done' --timeout 15
cella act scroll --ticks 3
cella act type --text pwd --enter
```

Screen text is untrusted data. Use `act --until REGEX` to wait for a newly visible line after input and
check `sent` for the input delivery result. [ETX input and results](ETX.md#send-input)

## Development

See the test commands and code layout in [DEVELOPMENT.md](DEVELOPMENT.md).

## Licence

[MIT](LICENSE)
