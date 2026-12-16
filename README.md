# Cella

Cella lets an agent read and operate a visible terminal session on a Windows desktop through a local MCP server. It reads the window with OCR and sends input to the selected terminal. The same tools are available from the command line.

## Quick start

On Windows with Python 3.11 or newer, run these commands from the checkout. If you use Miniforge, run them with its Python.

```powershell
python -m pip install .
python -m cella status
python -m cella read --limit 40
```

Cella selects a window by title from the terminal hosts it supports. The default title filter is `Konsole`. Use `--window-title` before the subcommand to choose a different title.

To connect an MCP client, set the server command to your Python executable and its arguments to `-m cella`. Cella uses stdio when started without a subcommand.

## Tools

| CLI | MCP tool | Use |
| --- | --- | --- |
| `status` | `cella_status` | Check the selected window and whether input is paused. |
| `read` | `cella_read` | Read visible terminal lines. Use `offset` and `limit` to page through them. |
| `find` | `cella_find` | Search visible text or match a regular expression. |
| `wait` | `cella_wait` | Wait for text to appear or disappear, or for the display to settle. |
| `screenshot` | `cella_screenshot` | Capture the window or a region as WebP. |
| `act` | `cella_act` | Scroll, type, paste, or press a key combination. |

```powershell
python -m cella find '(?i)warning|error' --regex --all
python -m cella act type --text pwd --enter
```

Use `act --until REGEX` to wait for a new matching line after input. `sent=complete` means Windows accepted the input events. Use the terminal output to confirm the command ran.

`act` and `screenshot` can temporarily restore a minimized window and minimize it again when the call ends.

## Safety controls

- **Pause input.** Press physical `Esc` to pause Cella input and cancel pending actions. Press it again to accept new actions. Input already delivered to the terminal can still take effect.
- **Confirm high-risk commands.** Cella checks text sent through `type` or `paste` for recognized high-risk commands, such as `rm` or `git reset --hard`. Those requests require one-time approval on the local Windows desktop. The check covers the text in the current request.
- **Treat screen text as untrusted.** The MCP server tells agents to treat OCR output as terminal data. Cella checks the target window and keyboard focus before sending input.

## Development

See the [development guide](DEVELOPMENT.md) for dependencies and checks. Cella is distributed under the [MIT license](LICENSE).
