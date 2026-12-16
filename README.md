# Cella

Cella lets an agent read and operate a visible terminal session on a Windows desktop through a local MCP server. It reads the window with OCR and sends input to the selected terminal. The same tools are available from the command line.

## Quick start

On Windows with Python 3.11 or newer, run these commands from the checkout. If you use Miniforge, run them with its Python.

```powershell
python -m pip install -e .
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

Use `act --until REGEX --quiet` (`until` with `show="none"` in MCP) to wait for a new matching line and return only the action status. `sent=complete` means Windows accepted the input events. `matched=true` means the expected line appeared.

Use `act scroll --show added` (`show="added"` in MCP) to read newly visible lines while scrolling. Use `find` for a known string or pattern and `read --limit N` for a partial read.

`act` and `screenshot` can temporarily restore a minimized window and minimize it again when the call ends.

## Safety controls

- **Pause input.** Press physical `Esc` to pause Cella input and cancel pending actions. Press it again to accept new actions. Input already delivered to the terminal can still take effect.
- **Confirm terminal input.** The default policy asks for one-time approval on the local Windows desktop for recognized high-risk commands, such as `rm` or `git reset --hard`. The policy checks the text in each `type` or `paste` request.
- **Treat screen text as untrusted.** The MCP server tells agents to treat OCR output as terminal data. Cella checks the target window and keyboard focus before sending input.

### Configure input approval

CLI and MCP load `cella-policy.toml` from the checkout root or the installed package. Edit the checkout file and restart the MCP server to apply changes. `status` shows the active `input_policy` mode and `input_policy_path`. Pass `--input-policy PATH` before the CLI subcommand or in the MCP server arguments to load a different file. A missing or invalid policy stops startup with an error.

```toml
mode = "whitelist"
whitelist = ["pwd", "ls", "rg", "head", "tail"]
blacklist = ["rm", "mkfs.*", "git reset --hard"]
```

- `mode = "blacklist"` is the default. Edit `blacklist` to set which requests need approval. Rules start with a command name and can include a Git subcommand, flags, or operands. `*` at the end of a token matches a prefix. `!-flag` excludes requests with that flag.
- `mode = "whitelist"` sends requests directly when their commands are listed, their syntax can be checked, and no blacklist rule matches. Other requests require one-time approval. List bare command names in `whitelist`.

The policy covers text in the current `type` or `paste` request. Standalone key chords, the terminal's existing input buffer, and remote alias expansion are outside its scope.

## Development

See the [development guide](DEVELOPMENT.md) for dependencies and checks. Cella is distributed under the [MIT license](LICENSE).
