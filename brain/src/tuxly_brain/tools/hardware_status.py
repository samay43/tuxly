"""Checks sound, displays, Bluetooth or drivers. network_status does the same for the network."""

from . import bluetooth, displays, drivers, sound
from .base import Label, Tool, ToolInputError
from .drivers import SOUND, pci_section

AREAS = {
    "sound": lambda: [*sound.status(), pci_section("Sound hardware and drivers", SOUND)],
    "display": displays.status,
    "bluetooth": bluetooth.status,
    "drivers": drivers.status,
}


def hardware_status(area: str) -> str:
    if not isinstance(area, str) or area not in AREAS:
        raise ToolInputError(f"area must be one of: {', '.join(AREAS)}")
    return "\n\n".join(AREAS[area]())


def _detail(arguments: dict) -> Label | None:
    area = arguments.get("area")
    return Label(f"checking {area}", f"checked {area}") if area in list(AREAS) else None


TOOL = Tool(
    name="hardware_status",
    description="Check sound, displays, Bluetooth or missing drivers.",
    progress="checking hardware",
    finished="checked hardware",
    detail=_detail,
    input_schema={
        "type": "object",
        "properties": {"area": {"type": "string", "enum": list(AREAS)}},
        "required": ["area"],
        "additionalProperties": False,
    },
    func=hardware_status,
)
