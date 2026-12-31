"""Network state, and the hardware and drivers behind it."""

from .base import Tool
from .drivers import NETWORK, pci_section
from .runner import command_section


def network_status() -> str:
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
            pci_section("PCI network hardware and drivers", NETWORK),
            command_section("USB devices (a USB Wi-Fi adapter would be here)", ["lsusb"]),
        ]
    )


TOOL = Tool(
    name="network_status",
    description=(
        "Report the network state: whether Wi-Fi is switched on or blocked, connection state, "
        "interfaces, IP addresses, and the network hardware with the driver in use."
    ),
    progress="checking network status",
    finished="checked network status",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    func=network_status,
)
