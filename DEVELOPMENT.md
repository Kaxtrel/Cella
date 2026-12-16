# Development

## Checks

From the checkout on Windows, run the CI checks with Miniforge Python.
Installing the `dev` group requires pip 25.1 or later.

```powershell
$cellaPython = 'D:\Software\miniforge3\python.exe'
& $cellaPython -m pip install -e '.[calibrate,npu]' --group dev
& $cellaPython -m ruff check
& $cellaPython -m ruff format --check
& $cellaPython -m pyright
& $cellaPython -m pytest
```

The tests use synthetic terminal frames for text recognition, calibration, and input
validation. To generate an HTML calibration report from a synthetic terminal, run
`python -m cella.etx_calibrate --demo --output DIR`.

## Layout

- `src/cella/__main__.py` provides the ETX CLI and stdio MCP entry point.
- `src/cella/server.py` registers the MCP tools.
- `src/cella/etx_calibrate.py` prints and verifies the calibration sample and saves the profile.
- `src/cella/core/` contains glyph matching, profile handling, frame geometry, and input policy.
- `src/cella/win/` selects the ETX window, captures frames, runs OCR, and sends guarded input.

## Release

Update the version in `pyproject.toml` and add the matching `## vX.Y.Z` section to
`CHANGELOG.md`. After CI passes on `main`, the release workflow creates the version tag
and publishes the notes and Python wheel.
