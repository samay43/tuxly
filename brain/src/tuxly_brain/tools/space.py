"""How much space something takes, and how much was really freed."""

import os
import shutil
import time
from collections.abc import Sequence
from pathlib import Path

from .base import ToolFailed
from .runner import run_command
from .scan import SCAN_TIMEOUT_SECONDS, human_size, scan_note

# Btrfs gives space back only a moment later.
WAITS = 5
# Other programs write all the time, so less than this says nothing.
NOISE = 1024 * 1024


def folder_size(paths: Sequence[str]) -> tuple[int, str]:
    """The space that these take on the disk, and a note if a part could not be read."""
    there = [path for path in paths if os.path.lexists(path)]
    if not there:
        return 0, ""
    # -l is not used, so a file with several names counts once.
    result = run_command(["du", "-x", "-s", "-k", "-c", "-0", *there], SCAN_TIMEOUT_SECONDS)
    total = next(
        (line.split("\t")[0] for line in result.stdout.split("\0") if line.endswith("\ttotal")), ""
    )
    if not total.isdigit():
        raise ToolFailed(f"The size can't be measured. {result.note}".strip())
    return int(total) * 1024, scan_note(result)


def free_space(places: Sequence[Path]) -> dict[Path, int]:
    """The free space where these are. Each filesystem once, by the first of its places."""
    found: dict[int, tuple[Path, int]] = {}
    for place in places:
        try:
            found.setdefault(place.stat().st_dev, (place, shutil.disk_usage(place).free))
        except OSError:
            continue
    return dict(found.values())


def freed(before: dict[Path, int], expected: int) -> str:
    """Say how much more space is free now. Measured, and never the expected number."""
    if not before:
        return "How much space this freed is not known, because it can't be measured."
    os.sync()
    for _ in range(WAITS):
        after = free_space([*before])
        gained = sum(after.get(place, free) - free for place, free in before.items())
        if gained >= expected * 0.9:
            break
        time.sleep(1)
    lines = []
    for place, free in before.items():
        if place not in after:
            lines.append(f"The free space on {place} can't be measured any more.")
            continue
        grown = after[place] - free
        numbers = f"{human_size(free)} before, {human_size(after[place])} after"
        if grown >= NOISE:
            lines.append(f"Freed {human_size(grown)} on the drive with {place} ({numbers}).")
        else:
            lines.append(f"The free space on the drive with {place} did not grow ({numbers}).")
    if gained < expected * 0.5:
        lines.append(
            f"That is less than the {human_size(expected)} that were removed. Another program may "
            "have written something meanwhile, or a snapshot still holds the old files."
        )
    return " ".join(lines)
