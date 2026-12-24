"""Free space and inodes on each filesystem."""

import json

from .base import Tool
from .runner import command_section, run_command, section

MAX_BTRFS_REPORTS = 4

# Virtual filesystems are noise, and Ubuntu mounts every snap as a squashfs that always looks
# 100% full. "-l" in the commands below skips network shares, which can hang.
EXCLUDE = ["-x", "tmpfs", "-x", "devtmpfs", "-x", "efivarfs", "-x", "squashfs"]


def _btrfs_mounts(findmnt_json: str) -> list[str]:
    """One mount point per Btrfs filesystem. Fedora mounts the same one at / and /home."""
    by_device: dict[str, str] = {}
    for mount in json.loads(findmnt_json)["filesystems"]:
        by_device.setdefault(mount["source"], mount["target"])
    return list(by_device.values())


def _btrfs_sections() -> list[str]:
    found = run_command(
        ["findmnt", "--json", "--list", "--nofsroot", "-t", "btrfs", "-o", "SOURCE,TARGET"]
    )
    if not found.stdout:
        # findmnt exits with 1 and prints nothing when there is no Btrfs, which is fine.
        if found.returncode == 1 and not found.stderr:
            return []
        return [section("Btrfs detection", "", found.note)]
    return [
        command_section(f"Btrfs's own report for {mount}", ["btrfs", "filesystem", "usage", mount])
        for mount in _btrfs_mounts(found.stdout)[:MAX_BTRFS_REPORTS]
    ]


def disk_usage() -> str:
    return "\n\n".join(
        [
            command_section("Space by filesystem", ["df", "-hlT", *EXCLUDE]),
            command_section("Inodes by filesystem", ["df", "-ilT", *EXCLUDE]),
            *_btrfs_sections(),
        ]
    )


TOOL = Tool(
    name="disk_usage",
    description=(
        "Report how full each local filesystem is, in space and in inodes (the number of files "
        "it can hold). A disk with free space but no free inodes still cannot store new files. "
        "Filesystems that create inodes on demand, such as Btrfs and vfat, show 0 or -. "
        "On Btrfs, Fedora's default, / and /home are usually the same filesystem and show the "
        "same numbers, so do not add them together. For Btrfs, trust its own report over df: "
        "'Free (estimated)' is the usable space, and writes can fail when 'Device unallocated' "
        "is near zero. A warning there about running as root is expected and harmless."
    ),
    progress="checking disk usage",
    finished="checked disk usage",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    func=disk_usage,
)
