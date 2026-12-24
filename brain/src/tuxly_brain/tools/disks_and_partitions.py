"""Drives, partitions, filesystems and where they are mounted."""

from .base import Tool
from .runner import command_section


def disks_and_partitions() -> str:
    return "\n\n".join(
        [
            # Like `lsblk -f`, plus sizes and models, minus the UUIDs, which identify the disk
            # and don't help. "-e 7" hides loop devices, which Ubuntu uses for every snap.
            # Older releases only know MOUNTPOINT; the next section lists every mount.
            command_section(
                "Drives and partitions",
                ["lsblk", "-e", "7", "-o", "NAME,TYPE,SIZE,FSTYPE,LABEL,FSUSE%,MOUNTPOINT,MODELNAME"],
            ),
            # VFS-OPTIONS shows read-only mounts, but not the user names that network shares
            # keep in their full options.
            command_section(
                "Mounted filesystems",
                ["findmnt", "--real", "-t", "nosquashfs"]
                + ["-o", "TARGET,SOURCE,FSTYPE,VFS-OPTIONS"],
            ),
        ]
    )


TOOL = Tool(
    name="disks_and_partitions",
    description=(
        "List drives, partitions, filesystem types, labels and mount points, including "
        "partitions that are not mounted, such as a Windows one. 'ro' in the options means "
        "mounted read-only. On Btrfs, a name in brackets after the device is the subvolume. "
        "It does not report disk health."
    ),
    progress="listing disks and partitions",
    finished="listed disks and partitions",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    func=disks_and_partitions,
)
