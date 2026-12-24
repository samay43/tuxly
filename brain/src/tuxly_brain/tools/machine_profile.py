"""Facts about the machine that rarely change, checked once and then remembered."""

import platform
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import memory_store
from .base import Tool, ToolInputError
from .runner import CommandResult, run_command, section

MAX_AGE = timedelta(days=30)
DMI = Path("/sys/class/dmi/id")
# PCI classes 02xx and 03xx, as printed by `lspci -nn`.
NETWORK, GRAPHICS = "02", "03"


def _distribution() -> str:
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return "Unknown"
    return release.get("PRETTY_NAME", release["NAME"])


def _computer() -> str:
    parts = []
    for name in ("sys_vendor", "product_name"):
        try:
            parts.append((DMI / name).read_text(encoding="utf-8", errors="replace").strip())
        except OSError:
            continue
    return " ".join(parts) or "Unknown"


def _field(output: str, name: str) -> str:
    found = re.search(rf"^{re.escape(name)}:\s*(.+)$", output, re.M)
    return found[1] if found else "Unknown"


def _pci_devices(lspci: str, pci_class: str) -> str:
    lines = [line for line in lspci.splitlines() if re.search(rf" \[{pci_class}\w\w\]: ", line)]
    return "\n".join(lines) or "None found."


def _check_machine(distribution: str) -> tuple[str, bool]:
    """Return the profile, and whether every check worked."""
    cpu = run_command(["lscpu"])
    memory = run_command(["free", "-h"])
    pci = run_command(["lspci", "-nn"])
    # No free space or drivers in use: those change, so they must be checked each time.
    disks = run_command(["lsblk", "-e", "7", "-o", "NAME,TYPE,SIZE,FSTYPE,MOUNTPOINT,MODEL"])

    def part(title: str, body: str, result: CommandResult) -> str:
        return section(title, body if result.stdout else "", result.note)

    text = "\n\n".join(
        [
            section("Distribution", distribution),
            section("Computer", _computer()),
            part("Processor", _field(cpu.stdout, "Model name"), cpu),
            part("Memory that Linux can use", _field(memory.stdout, "Mem").split()[0], memory),
            part("Graphics", _pci_devices(pci.stdout, GRAPHICS), pci),
            part("Network and Wi-Fi chips (PCI)", _pci_devices(pci.stdout, NETWORK), pci),
            part("Drives and partitions", disks.stdout, disks),
        ]
    )
    return text, all(result.stdout for result in (cpu, memory, pci, disks))


def machine_profile(refresh: bool = False) -> str:
    if not isinstance(refresh, bool):
        raise ToolInputError("refresh must be true or false")
    distribution = _distribution()
    stored = memory_store.load_profile()
    if (
        not refresh
        and stored is not None
        and stored.distribution == distribution
        and datetime.now(UTC) - stored.checked_at < MAX_AGE
    ):
        return f"Remembered from {stored.checked_at:%Y-%m-%d}.\n\n{stored.text}"

    text, complete = _check_machine(distribution)
    # Remembering a failed check would keep the gap for weeks.
    if complete:
        memory_store.save_profile(distribution, text)
    return f"Checked just now.\n\n{text}"


TOOL = Tool(
    name="machine_profile",
    description=(
        "What this computer is: distribution, model, processor, installed memory, graphics, "
        "network and Wi-Fi chips, drives and partitions. It is checked once and then remembered, "
        "so this is the fastest way to learn it. It is checked again after a distribution "
        "upgrade or 30 days. Set refresh to true if hardware or partitions may have changed "
        "since. It has no current state: not the running kernel, drivers in use, free memory, "
        "free space or USB devices."
    ),
    progress="looking up this computer",
    finished="looked up this computer",
    input_schema={
        "type": "object",
        "properties": {
            "refresh": {
                "type": "boolean",
                "description": "Check again instead of using what is remembered.",
                "default": False,
            }
        },
        "additionalProperties": False,
    },
    func=machine_profile,
)
