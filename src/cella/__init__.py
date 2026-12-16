from __future__ import annotations

import tomllib
from importlib.metadata import version as _installed
from pathlib import Path


def version() -> str:
    """Read the checkout's version or fall back to the installed package metadata."""
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    if pyproject.is_file():
        project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
        if project.get("name") == "cella":
            return project["version"]
    return _installed("cella")
