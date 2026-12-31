"""Is this computer running on its battery?"""

from pathlib import Path

SUPPLIES = Path("/sys/class/power_supply")


def _read(file: Path) -> str:
    try:
        return file.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


def battery_warning() -> str:
    """A warning for something long, or nothing if there is a charger or no battery."""
    levels = []
    try:
        supplies = sorted(SUPPLIES.iterdir())
    except OSError:
        return ""
    for supply in supplies:
        # The battery of a mouse or a headset has the scope "Device".
        if _read(supply / "type") != "Battery" or _read(supply / "scope") == "Device":
            if _read(supply / "online") == "1":
                return ""
        elif _read(supply / "status") == "Discharging":
            levels.append(_read(supply / "capacity"))
    if not levels:
        return ""
    level = f" ({levels[0]}%)" if levels[0].isdigit() else ""
    return (
        f"THE CHARGER IS NOT CONNECTED{level}. Connect it first, because running out of battery in "
        "the middle of this can break the system."
    )
