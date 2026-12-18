"""Shared rules for the tools that scan folders: where they may look, and for how long."""

from pathlib import Path
from typing import Any

from .base import ToolInputError
from .runner import CommandResult

# Reading every file's size can be slow on a full or spinning disk.
SCAN_TIMEOUT_SECONDS = 60

DEFAULT_COUNT = 20
MAX_COUNT = 50

HOME = "home"
ALLOWED_PATHS = (HOME, "/var", "/var/log", "/var/cache", "/tmp", "/opt", "/usr")

PATH_SCHEMA: dict[str, Any] = {
    "type": "string",
    "description": "Where to look. 'home' is the user's home folder.",
    "enum": list(ALLOWED_PATHS),
}
COUNT_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "description": "How many results to return.",
    "minimum": 1,
    "maximum": MAX_COUNT,
    "default": DEFAULT_COUNT,
}


def resolve_path(path: object) -> str:
    """Turn an allowed choice into a real path. Nothing else gets through."""
    if not isinstance(path, str) or path not in ALLOWED_PATHS:
        raise ToolInputError(f"path must be one of: {', '.join(ALLOWED_PATHS)}")
    return str(Path.home()) if path == HOME else path


def check_whole_number(name: str, value: object, low: int, high: int) -> None:
    # bool is a subclass of int, so it needs its own check.
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ToolInputError(f"{name} must be a whole number from {low} to {high}")


def display_path(path: str) -> str:
    """Shorten the home folder to ~, and neutralise control characters in odd file names."""
    home = str(Path.home())
    if path == home or path.startswith(home + "/"):
        path = "~" + path[len(home) :]
    return "".join(char if char.isprintable() else "?" for char in path)


def human_size(size: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TiB"


def scan_note(result: CommandResult) -> str:
    """Sum up a scan's errors in one line, as there can be one for every protected folder."""
    if result.returncode is None:
        return result.note
    notes = []
    other = []
    skipped = 0
    for line in result.stderr.splitlines():
        if "Permission denied" in line:
            skipped += 1
        # Files often disappear during a scan, and not every system has every folder.
        elif "No such file or directory" not in line:
            other.append(display_path(line))
    if skipped:
        notes.append(f"{skipped} protected folders could not be read, so totals may be too low.")
    if other:
        notes.append("; ".join(other[:3]))
    return " ".join(notes)
