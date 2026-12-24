"""Distribution, kernel, CPU and memory."""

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
        ]
    )


TOOL = Tool(
    name="system_overview",
    description=(
        "Report the Linux distribution, kernel, CPU and memory. For disks, use disk_usage."
    ),
    progress="looking at system overview",
    finished="looked at system overview",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    func=system_overview,
)
