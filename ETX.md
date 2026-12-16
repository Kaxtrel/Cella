# ETX terminal integration

ETX selects a terminal window owned by `etxc.exe` or `konsole.exe` whose title contains
`--window-title` (default `Konsole`). If more than one window matches, use a more
specific title for both calibration and regular commands.

## Install

Run this from the Cella checkout to install into the Miniforge environment with
Windows OCR for calibration and OpenVINO for NPU recognition.

```powershell
& 'D:\Software\miniforge3\python.exe' -m pip install -e '.[calibrate,npu]'
```

Use `-e .` for the CLI and server with CPU recognition. The `calibrate` extra and a
Windows OCR language pack are required to run calibration. Use `-e '.[calibrate]'`
for CPU recognition with calibration.

## Calibrate

Leave an empty Linux shell input line in the selected terminal. Run this from the Cella
checkout.

```powershell
& 'D:\Software\miniforge3\python.exe' -m cella.etx_calibrate --window-title Konsole
```

The command prints a fixed ASCII sample and uses Windows OCR to locate it. It detects the
terminal body rectangle from pixel separators, measures the character grid, and verifies
94 learned glyph templates against five additional lines. On success it saves the client
dimensions, DPI scale, body rectangle, character grid, and templates in
`%LOCALAPPDATA%\Cella\etx-calibration\profile.npz`. Every completed run writes `report.html`
in the same directory. A failed calibration preserves the previous profile.

Calibrate once for the current font and zoom. Run the same command with `--verify` to print a
fresh sample and check the saved templates. `status` reports `ready`, `missing`, `invalid`,
`grid_mismatch`, or `unverified` when too little text is visible to check glyphs. For a custom
calibration directory, pass `--output DIR` and then use
`--etx-profile DIR\profile.npz` when starting Cella.

## Read

Start the MCP server over stdio with Miniforge.

```powershell
& 'D:\Software\miniforge3\python.exe' -m cella
```

ETX loads the profile at startup. When the client dimensions and DPI scale match, it reuses
the saved body rectangle and character grid. Profiles made before calibration saved the body
rectangle require recalibration. ETX uses PP-OCRv6 while a suitable profile is unavailable
and for verification on request. The `read` header reports the glyph count.

Concise `read` and `act` output follows the rows visible on screen. Pixel coordinates
are available through `find` and `read(format="detailed")`. Regex searches in `find`,
`wait`, and `act --until` preserve row spacing and are case-sensitive. Use `(?i)`
for case-insensitive matching.

Restart the server after replacing its profile.

ETX prefers OpenVINO NPU for PP-OCRv6 and uses ONNX Runtime on CPU when OpenVINO NPU is
unavailable. Use `--ocr-device CPU` to select ONNX Runtime explicitly. Use
`--ocr-device NPU` when OpenVINO and a supported NPU are available.

## Send input

`act` supports scrolling, typing, pasting, and key presses, including Enter. The
selected ETX window receives input after Cella brings it to the foreground and
checks the target. A minimized window stays restored throughout `act`, including
any wait for output, and is minimized again when the call ends. Scrolling requires
a visible point in the terminal that Windows can route the mouse wheel to.

Use `cella act type --text pwd --enter` or
`cella_act(op="type", text="pwd\n")`. Cella treats the final newline as Enter.
For piped input, use `cella act type --stdin` with UTF-8 text.

Use `cella act paste --text pwd --enter` or `cella_act(op="paste", text="pwd\n")`
to send text through the Windows clipboard using Konsole's `Ctrl+Shift+V` shortcut.

### Pause and approve input

Press physical `Esc` on Windows to pause Cella input. Press it again to allow new
actions. An interrupted or queued action stays cancelled after resuming. `status`
reports `input_state` as `ready`, `paused`, or `unavailable` for that process. The MCP
server keeps this state for its lifetime. A fresh CLI invocation starts separately.
`ready` reflects the listener's startup result and current pause state. Input already
delivered to ETX can still take effect.

Ordinary typing, pasting, and key presses are sent directly. Cella checks the text
supplied to `type` and `paste` for recognized high-risk commands such as `rm`.
It uses the current request's text as the input to this check. Select **Allow once**
in the Windows confirmation window to send that operation. Denying, closing the
dialog, or leaving it unanswered for 30 seconds returns an error. Cancelling the
MCP request cancels the pending approval. The window title must still match at
approval. Screen reads remain available while input is paused.

## Wait for output after input

Use `act --until REGEX` to wait for a new match on a terminal line. For completion
markers, generate a unique token and match it at the start of the line with
`^done_6147(?=\s|$)`. The lookahead accepts whitespace or end of line without adding
it to the match, so cursor noise after whitespace does not change the matched token.
Print the token in pieces to keep it out of the command echo, followed by a blank line
to move the cursor away. Use `^count=42$` when the entire result line matters.

```powershell
cella act type --text "printf '%s%s\n\n' done_ 6147" --enter --until '^done_6147(?=\s|$)' --timeout 10
```

For MCP, pass `until="^done_6147(?=\\s|$)"` and `timeout_s=10` to `cella_act`.
Matching is case-sensitive. The timeout starts after input and defaults to 10 seconds.
At the deadline,
`matched=false changed=false` means no pixel change was observed in the terminal body.
`matched=false changed=true` means the terminal body changed without a new match.
Small changes, including the cursor, can set `changed=true`.
`sent=complete` means Windows accepted the input. An error reports `sent=none`,
`sent=partial`, `sent=complete`, or `sent=unknown`. Quiet output gives the same `sent`
and, when waiting, `matched` and `changed` fields as JSON.
Use `wait` on its own to watch for text that may already be visible or for output from
input sent earlier.

For long existing scrollback, read the current screen, scroll up to older output, and repeat
until the screen stops changing. Keep a few repeated rows between reads to align overlapping
output. For command output, limit the width or print a small range of numbered lines at a time.
