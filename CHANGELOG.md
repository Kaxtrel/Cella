# Changelog

## Unreleased

- Removes the global Escape key listener and input pause state.

## v0.1.1

- Adds configurable command approval with blacklist and whitelist modes. Edit `cella-policy.toml`
  to change the rules and use `status` to see which file is loaded.
- Adds physical Escape to pause input and cancels pending input when paused. Input and screenshots
  can temporarily restore a minimized terminal window.
- Adds `show="added"` to return newly visible lines when scrolling and uses the scroll direction
  to preserve repeated rows that enter the screen.
- Publishes a Python wheel alongside the source archives.

## v0.1.0

Initial Cella release for reading and operating ETX terminal windows on Windows.

- Provides a local MCP server and CLI for terminal status, reading, searching, screenshots,
  waiting for output, scrolling, typing, pasting, and key presses.
- Uses saved glyph calibration with PP-OCRv6 fallback and Windows OCR calibration.
- Includes CPU and OpenVINO NPU recognition options.
