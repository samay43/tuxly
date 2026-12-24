"""The biggest individual files."""

from .base import Tool
from .runner import run_command, section
from .scan import (
    COUNT_SCHEMA,
    DEFAULT_COUNT,
    MAX_COUNT,
    PATH_SCHEMA,
    SCAN_TIMEOUT_SECONDS,
    check_whole_number,
    display_path,
    human_size,
    resolve_path,
    scan_note,
)

DEFAULT_MIN_SIZE_MB = 100
LOWEST_MIN_SIZE_MB = 10
HIGHEST_MIN_SIZE_MB = 100_000
MIB = 1024 * 1024


def _parse(output: str) -> list[tuple[int, str]]:
    """Read (size on disk, name) pairs, counting a file with several hard links once."""
    files: dict[str, tuple[int, str]] = {}
    for entry in output.split("\0"):
        fields = entry.split("\t", 2)
        if len(fields) == 3 and fields[0].isdigit():
            blocks, inode, name = fields
            files.setdefault(inode, (int(blocks) * 512, name))
    return sorted(files.values(), reverse=True)


def largest_files(
    path: str, count: int = DEFAULT_COUNT, min_size_mb: int = DEFAULT_MIN_SIZE_MB
) -> str:
    root = resolve_path(path)
    check_whole_number("count", count, 1, MAX_COUNT)
    check_whole_number("min_size_mb", min_size_mb, LOWEST_MIN_SIZE_MB, HIGHEST_MIN_SIZE_MB)

    # -H follows a link only for the starting folder. %b is the space used on disk, which for
    # a virtual machine image can be far less than its apparent size.
    result = run_command(
        ["find", "-H", root, "-xdev", "-type", "f", "-size", f"+{min_size_mb * MIB - 1}c"]
        + ["-printf", r"%b\t%D:%i\t%p\0"],
        timeout=SCAN_TIMEOUT_SECONDS,
    )
    files = [(size, name) for size, name in _parse(result.stdout) if size >= min_size_mb * MIB]
    body = "\n".join(
        f"{human_size(size):>10}  {display_path(name)}" for size, name in files[:count]
    )
    if not body and result.returncode is not None:
        body = "No files this large were found."
    title = f"Largest files in {display_path(root)} of at least {min_size_mb} MiB"
    return section(title, body, scan_note(result))


TOOL = Tool(
    name="largest_files",
    description=(
        "List the biggest individual files under one starting folder, above a minimum size. "
        "Sizes are the space used on disk. It reads names and sizes only, never contents. "
        "Other filesystems mounted inside are not searched. It can take up to a minute."
    ),
    progress="looking for large files (this can take a minute)",
    finished="looked for large files",
    input_schema={
        "type": "object",
        "properties": {
            "path": PATH_SCHEMA,
            "count": COUNT_SCHEMA,
            "min_size_mb": {
                "type": "integer",
                "description": "Ignore files smaller than this many MiB.",
                "minimum": LOWEST_MIN_SIZE_MB,
                "maximum": HIGHEST_MIN_SIZE_MB,
                "default": DEFAULT_MIN_SIZE_MB,
            },
        },
        "required": ["path"],
        "additionalProperties": False,
    },
    func=largest_files,
)
