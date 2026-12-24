"""Network state, and the hardware and drivers behind it."""

from .base import Tool
from .runner import command_section, run_command, section


def _network_devices(lspci_output: str) -> str:
    """Keep only network hardware, which has a PCI class of 02xx."""
    blocks: list[list[str]] = []
    for line in lspci_output.splitlines():
        if line[:1].isspace() and blocks:
            blocks[-1].append(line)
        elif line.strip():
            blocks.append([line])
    return "\n".join("\n".join(block) for block in blocks if " [02" in block[0].split("]:")[0])


def network_status() -> str:
    pci = run_command(["lspci", "-nnk"])
    devices = _network_devices(pci.stdout)
    if pci.stdout and not devices:
        devices = "No PCI network hardware found."

    return "\n\n".join(
        [
            command_section(
                "Wi-Fi switch and overall connection (NetworkManager)",
                ["nmcli", "-f", "WIFI-HW,WIFI,STATE,CONNECTIVITY", "general", "status"],
            ),
            # The connection name is left out because it is usually the Wi-Fi network's name.
            command_section(
                "Network devices (NetworkManager)",
                ["nmcli", "-f", "DEVICE,TYPE,STATE", "device", "status"],
            ),
            command_section("Interfaces and IP addresses", ["ip", "-brief", "address"]),
            command_section("Radio blocks", ["rfkill", "list"]),
            section("PCI network hardware and drivers", devices, pci.note),
            command_section("USB devices (a USB Wi-Fi adapter would be here)", ["lsusb"]),
        ]
    )


TOOL = Tool(
    name="network_status",
    description=(
        "Report the network state: whether Wi-Fi is switched on or blocked, connection state, "
        "interfaces, IP addresses, and the network hardware with the driver in use. Network "
        "hardware with no 'Kernel driver in use' line has no working driver. Servers may not "
        "use NetworkManager, in which case the nmcli checks are unavailable."
    ),
    progress="checking network status",
    finished="checked network status",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    func=network_status,
)
