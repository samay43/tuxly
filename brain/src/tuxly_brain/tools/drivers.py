"""Hardware that has no driver, and what the distribution offers for it."""

import platform
import re
from pathlib import Path

from .fixing import plain
from .runner import is_there, run_command, section

NO_DRIVER = "\tNo driver is in use for this device."
# PCI classes, as printed by `lspci -nn`.
NETWORK, DISPLAY, SOUND, WIRELESS = "02", "03", "04", "0d"
USB = Path("/sys/bus/usb/devices")
# Sound, network and modems, radios such as Bluetooth, and whatever has a class of its own.
USB_CLASSES = {"01", "02", "e0", "ff"}
SECURE_BOOT = Path("/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c")
FIRMWARE_PROBLEM = re.compile(
    r"^(?!.*\[Firmware (?:Bug|Info|Warn))(?=.*firmware)"
    r".*(?:fail|not found|no suitable|missing|unable to|could not|error -2\b)",
    re.I,
)
MAX_LINES = 10
# The person waits that long too. It is slow, because it goes through all packages.
OFFERS_TIMEOUT = 30
# What a line of the kernel about firmware has in it, and the packages with that firmware on Fedora
# and on Debian. Ubuntu has all of it in linux-firmware.
FIRMWARE = (
    (
        r"iwlwifi",
        "iwlwifi-dvm-firmware iwlwifi-mvm-firmware iwlwifi-mld-firmware",
        "firmware-iwlwifi",
    ),
    (r"intel/ibt", "iwlbluetooth-firmware", "firmware-iwlwifi"),
    (r"rtw|rtl|r8169|r8152", "realtek-firmware linux-firmware", "firmware-realtek"),
    (r"ath\d|ath9k|qca|ar3k", "atheros-firmware", "firmware-atheros"),
    (r"brcm|cypress", "brcmfmac-firmware", "firmware-brcm80211"),
    (r"mediatek|mt7", "mt7xxx-firmware", "firmware-mediatek"),
    (r"amdgpu|radeon", "amd-gpu-firmware", "firmware-amd-graphics"),
    (r"i915|\bxe\b", "intel-gpu-firmware", "firmware-intel-graphics"),
    (r"nvidia|nouveau", "nvidia-gpu-firmware", "firmware-nvidia-graphics"),
    (r"\bsof\b|sof-", "alsa-sof-firmware", "firmware-sof-signed"),
    (r"cirrus|cs35l", "cirrus-audio-firmware", "firmware-cirrus"),
)


def pci_devices(lspci: str, *classes: str) -> str:
    """The devices of these classes in the output of `lspci -nnk`, which leaves out what is missing.

    So a line is added to each one without a driver. Models overlook what isn't there.
    """
    blocks: list[list[str]] = []
    for line in lspci.splitlines():
        if line[:1].isspace() and blocks:
            blocks[-1].append(line)
        elif line.strip():
            blocks.append([line])
    kept = []
    for block in blocks:
        if not any(f" [{name}" in block[0].split("]:")[0] for name in classes):
            continue
        if not any(line.strip().startswith("Kernel driver in use:") for line in block):
            block.append(NO_DRIVER)
        kept.append("\n".join(block))
    return "\n".join(kept)


def pci_section(title: str, *classes: str) -> str:
    pci = run_command(["lspci", "-nnk"])
    devices = pci_devices(pci.stdout, *classes)
    if pci.stdout and not devices:
        devices = "No such PCI hardware found."
    return section(title, devices, pci.note)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _usb_without_driver() -> str:
    if not USB.exists():
        return "Unknown: the USB devices can't be read."
    found = set()
    for interface in USB.glob("*:*"):
        if (
            _read(interface / "bInterfaceClass") in USB_CLASSES
            and not (interface / "driver").exists()
        ):
            device = USB / interface.name.partition(":")[0]
            name = plain(_read(device / "product"))
            numbers = f"{_read(device / 'idVendor')}:{_read(device / 'idProduct')}"
            found.add(f"- {name} [{numbers}]: no driver is in use for it, or for a part of it.")
    return "\n".join(sorted(found)) or "None."


def _distribution() -> set[str]:
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return set()
    return {release["ID"], *release.get("ID_LIKE", "").split()}


def _packages(problems: list[str]) -> set[str]:
    """The packages that could have the firmware that these lines are about."""
    names = _distribution()
    if "ubuntu" in names:
        return {"linux-firmware"} if problems else set()
    column = 1 if "fedora" in names else 2 if "debian" in names else None
    if column is None:
        return set()
    return {
        package
        for entry in FIRMWARE
        if any(re.search(entry[0], line, re.I) for line in problems)
        for package in entry[column].split()
    }


def _firmware() -> str:
    log = run_command(["journalctl", "--no-pager", "-k", "-b", "0", "-o", "cat"])
    problems = list(dict.fromkeys(filter(FIRMWARE_PROBLEM.match, log.stdout.splitlines())))
    if not problems:
        # The kernel always writes something, so an empty log is one that can't be read.
        readable = log.returncode == 0 and log.stdout.strip() not in ("", "-- No entries --")
        body = "None in the log." if readable else "Unknown: the kernel's log can't be read."
        return section("Firmware the kernel could not load", body, log.note)
    text = "\n".join(f"- {plain(line)}" for line in problems[:MAX_LINES])
    text += (
        "\nThis is only a problem for a device that doesn't work: some drivers try several files."
    )
    if packages := _packages(problems):
        text += (
            f"\nPackages of this distribution with such firmware: {', '.join(sorted(packages))}."
        )
    return section("Firmware the kernel could not load", text, log.note)


def _offers() -> str:
    """What the distribution has for this hardware."""
    if is_there("ubuntu-drivers"):
        offered = run_command(["ubuntu-drivers", "devices"], OFFERS_TIMEOUT)
        # Drivers from added repositories are marked as third-party.
        body = offered.stdout or (
            "It has no extra drivers for this computer."
            if offered.returncode == 0
            else "Unknown: this could not be checked."
        )
        return section("Drivers in Ubuntu's repositories", body, offered.note)
    if "fedora" in _distribution():
        body = (
            "Less common drivers are in the package kernel-modules-extra. Fedora has no package "
            "with NVIDIA's own driver or Broadcom's wl driver. Those are in RPM Fusion, which "
            "Tuxly doesn't add."
        )
    else:
        body = "Tuxly has no list of extra drivers for this distribution."
    return section("Drivers in the repositories", body)


def _secure_boot() -> str:
    try:
        # Four bytes of attributes, and then the value.
        on = SECURE_BOOT.read_bytes()[4:5] == b"\x01"
    except OSError:
        return section("Secure Boot", "Unknown, or not supported by this computer.")
    if not on:
        return section("Secure Boot", "Off.")
    return section(
        "Secure Boot",
        "On. A driver that is built on this computer (DKMS) only loads after its key was enrolled "
        "at a restart.",
    )


def status() -> list[str]:
    return [
        pci_section(
            "Network, graphics and sound hardware (PCI)", NETWORK, DISPLAY, SOUND, WIRELESS
        ),
        section(
            "USB devices without a driver (normal for some, such as fingerprint readers)",
            _usb_without_driver(),
        ),
        _firmware(),
        _offers(),
        _secure_boot(),
    ]
