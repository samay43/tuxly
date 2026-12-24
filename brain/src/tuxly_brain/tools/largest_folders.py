"""The folders that take up the most space."""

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

DEFAULT_DEPTH = 2
MAX_DEPTH = 4


def largest_folders(path: str, depth: int = DEFAULT_DEPTH, count: int = DEFAULT_COUNT) -> str:
    root = resolve_path(path)
    check_whole_number("depth", depth, 1, MAX_DEPTH)
    check_whole_number("count", count, 1, MAX_COUNT)

    # -x stays on one filesystem. du does not follow links; -D makes an exception for the
    # starting folder itself, because some systems link /opt or /home elsewhere. Names end in
    # a null character, so a line break inside a name cannot fake an extra result.
    result = run_command(
        ["du", "-x", "-D", "-k", "-0", f"--max-depth={depth}", root],
        timeout=SCAN_TIMEOUT_SECONDS,
    )
    folders = []
    for entry in result.stdout.split("\0"):
        size, tab, name = entry.partition("\t")
        if tab and size.isdigit():
            folders.append((int(size) * 1024, name))
    folders.sort(reverse=True)

    body = "\n".join(
        f"{human_size(size):>10}  {display_path(name)}" for size, name in folders[:count]
    )
    return section(f"Largest folders in {display_path(root)}", body, scan_note(result))


TOOL = Tool(
    name="largest_folders",
    description=(
        "List the folders that use the most space under one starting folder. Each size includes "
        "everything inside that folder, so do not add a folder to its subfolders. Other "
        "filesystems mounted inside are not counted, and neither are nested Btrfs subvolumes. "
        "It can take up to a minute."
    ),
    progress="measuring folder sizes (this can take a minute)",
    finished="measured folder sizes",
    input_schema={
        "type": "object",
        "properties": {
            "path": PATH_SCHEMA,
            "depth": {
                "type": "integer",
                "description": "How many levels of subfolders to list.",
                "minimum": 1,
                "maximum": MAX_DEPTH,
                "default": DEFAULT_DEPTH,
            },
            "count": COUNT_SCHEMA,
        },
        "required": ["path"],
        "additionalProperties": False,
    },
    func=largest_folders,
)
