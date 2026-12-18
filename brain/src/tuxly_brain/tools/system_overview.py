"""Distribution, kernel, CPU, memory and disk usage."""

import platform

from .base import Tool
from .runner import command_section, run_command, section

CPU_FIELDS = ("Architecture", "CPU(s)", "Model name", "Core(s) per socket", "Socket(s)")


def _distro() -> str:
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return "Unknown: /etc/os-release could not be read."
    return release.get("PRETTY_NAME", release["NAME"])


def _cpu_summary(lscpu_output: str) -> str:
    """Drop the long lists of CPU flags and vulnerabilities."""
    return "\n".join(
        line.strip()
        for line in lscpu_output.splitlines()
        if line.split(":")[0].strip() in CPU_FIELDS
    )


def system_overview() -> str:
    cpu = run_command(["lscpu"])
    return "\n\n".join(
        [
            section("Distribution", _distro()),
            section("Kernel", platform.release()),
            section("CPU", _cpu_summary(cpu.stdout), cpu.note),
            command_section("Memory", ["free", "-h"]),
            # Local disks only, because an unreachable network share would hang. Ubuntu mounts
            # every snap as a squashfs that always looks 100% full, so those are left out.
            command_section(
                "Disk usage by filesystem",
                ["df", "-hlT", "-x", "tmpfs", "-x", "devtmpfs", "-x", "efivarfs", "-x", "squashfs"],
            ),
        ]
    )


TOOL = Tool(
    name="system_overview",
    description=(
        "Report the Linux distribution, kernel, CPU, memory, and how full each local filesystem "
        "is. It cannot tell which folders or files use the space. On Fedora, / and /home are "
        "often the same Btrfs filesystem, so identical numbers should not be added together."
    ),
    progress="looking at system overview",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    func=system_overview,
)
