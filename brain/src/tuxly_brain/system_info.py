"""System details as data, for the window's system panel. Models get text from the tools."""

import os
import platform
from typing import Any

from .tools.disk_usage import EXCLUDE
from .tools.runner import run_command


def _distribution() -> dict[str, str | None]:
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return {"name": None, "version": None}
    # Debian's testing version has no VERSION_ID.
    return {"name": release["NAME"], "version": release.get("VERSION_ID")}


def _cpu() -> dict[str, Any]:
    fields = {}
    for line in run_command(["lscpu"]).stdout.splitlines():
        key, _, value = line.partition(":")
        fields.setdefault(key.strip(), value.strip())
    return {"model": fields.get("Model name"), "threads": os.cpu_count()}


def _memory() -> dict[str, int | None]:
    for line in run_command(["free", "-b"]).stdout.splitlines():
        if line.startswith("Mem:"):
            total, used = line.split()[1:3]
            return {"total_bytes": int(total), "used_bytes": int(used)}
    return {"total_bytes": None, "used_bytes": None}


def _filesystems() -> list[dict[str, Any]]:
    columns = "--output=source,fstype,size,used,avail,pcent,target"
    lines = run_command(["df", "-l", "-B1", columns, *EXCLUDE]).stdout.splitlines()
    filesystems = []
    for line in lines[1:]:
        # The mount point comes last because it can contain spaces.
        device, fstype, total, used, available, percent, mount_point = line.split(None, 6)
        if not total.isdigit() or int(total) == 0:
            continue
        filesystems.append(
            {
                "mount_point": mount_point,
                "device": device,
                "type": fstype,
                "total_bytes": int(total),
                "used_bytes": int(used),
                "available_bytes": int(available),
                # From df, so it matches what the terminal shows. It leaves out the space
                # reserved for root, so it can be higher than used / total.
                "used_percent": int(percent.rstrip("%")),
            }
        )
    return filesystems


def system_info() -> dict[str, Any]:
    """Anything that can't be read is None, or left out of the list of filesystems."""
    return {
        "distribution": _distribution(),
        "kernel": platform.release(),
        "cpu": _cpu(),
        "memory": _memory(),
        "filesystems": _filesystems(),
    }
