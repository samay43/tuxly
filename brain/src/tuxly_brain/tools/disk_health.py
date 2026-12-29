"""Reads what a disk reports about its own health (SMART), after a yes.

Only root may read this. So although nothing is changed, the person is asked first like for a
change: otherwise the system's password prompt would appear without a reason.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any

from .base import Change, ChangeTool, NothingDone, ToolFailed, ToolInputError
from .changing import check_reason
from .root_helper import ask_helper
from .runner import is_there, run_command

# The helper has the same command, and only accepts the name of a disk.
COMMAND = (
    "smartctl --json=c --quietmode=noserial --nocheck=standby,3 --info --health --attributes "
    "--log=error --log=selftest"
)
LSBLK = ["lsblk", "--json", "--nodeps", "-o", "NAME,TYPE,SIZE,MODEL"]
READABLE = re.compile(r"sd[a-z]{1,3}|nvme[0-9]{1,3}n[0-9]{1,3}")

# The exit code of smartctl is a set of these.
NOT_STARTED, NOT_OPENED, PARTLY_READ, FAILING, AT_LIMIT, WAS_AT_LIMIT, ERRORS, TESTS_FAILED = (
    1 << bit for bit in range(8)
)
# Not a set, but what `--nocheck=standby,3` asks for.
ASLEEP = 3

BACKUP_NOW = (
    "Back up the important files on it now, before trying anything else. It can stop working at "
    "any time. It can also go on for a while, and nobody can tell which. Plan to replace it."
)
BACKUP_SOON = (
    "Back up the important files on it soon. This doesn't mean that it will fail, but the risk is "
    "higher. Check it again in a week or two: if the numbers rise, replace it."
)
NO_PROMISE = (
    "That is a good sign, but no promise: some disks fail without any warning. So keep a backup in "
    "any case."
)
NOT_KNOWN = (
    "So nothing is known about its health, neither good nor bad. If it makes strange noises, is "
    "very slow or loses files, back it up now."
)

# NVMe disks report these themselves, as a set of bits.
NVME_WARNINGS = {
    1: "its reserve of spare memory is nearly used up",
    2: "it is too hot or too cold right now",
    4: "it has become unreliable because of errors",
    8: "it can only be read now, and no longer written",
    16: "the backup of its fast memory has failed",
    32: "a part of its memory has become unreliable or can only be read",
}
TEMPERATURE = 2
# Vendors use some of these numbers for other things, so the name has to fit too.
ATA_COUNTS = {
    5: ("realloc", "damaged places that the disk has replaced with spare ones"),
    187: ("uncorrect", "errors that the disk could not correct"),
    197: ("pending", "places that the disk can't read reliably at the moment"),
    198: ("uncorrect", "places that could not be read in the disk's own checks"),
}
# More than this is not a count but several numbers packed into one, as some vendors do.
MAX_COUNT = 10**7


@dataclass
class Findings:
    failing: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _disks() -> dict[str, dict[str, Any]]:
    """The disks that are in the computer now, by name."""
    result = run_command(LSBLK)
    try:
        found = json.loads(result.stdout)["blockdevices"]
        return {disk["name"]: disk for disk in found if disk["type"] == "disk"}
    except (ValueError, KeyError, TypeError):
        raise ToolFailed(f"The disks can't be listed. {result.note}".strip()) from None


def _one_line(value: Any) -> str:
    text = "".join(char if char.isprintable() else " " for char in str(value or ""))
    return " ".join(text.split())


def _why_not(name: str) -> str:
    if re.match(r"(?:vd|xvd)[a-z]", name):
        return "It belongs to a virtual machine. Check the disk of the real computer instead."
    if name.startswith("mmcblk"):
        return "Memory cards and built-in eMMC storage don't have this kind of report."
    return "It is not a physical disk."


def disk_health(disk: str, reason: str) -> Change:
    reason = check_reason(reason)
    # All of this comes before asking, so that nobody types a password for nothing.
    if not is_there("smartctl"):
        raise ToolFailed(
            "The health of a disk can only be read with smartctl, which is not installed. It is in "
            "the package smartmontools, on Fedora as well as on Ubuntu and Debian."
        )
    found = _disks()
    name = disk.removeprefix("/dev/") if isinstance(disk, str) else ""
    if name not in found:
        usable = ", ".join(filter(READABLE.fullmatch, found)) or "none that can be checked"
        raise ToolInputError(f"disk must be the name of a whole disk. There is: {usable}")
    if not READABLE.fullmatch(name):
        raise ToolFailed(f"The health of {name} can't be read. {_why_not(name)}")
    details = [_one_line(found[name].get(part)) for part in ("model", "size")]
    shown = f"{name} ({', '.join(filter(None, details)) or 'no name'})"

    def make() -> str:
        try:
            answer = ask_helper("read_disk_health", disk=name).message
        except NothingDone:
            raise
        except ToolFailed as error:
            # The helper's words are about changes, and nothing is changed here.
            why = str(error).removeprefix("The change failed. ")
            why = why.removesuffix(" Check whether the change was made.")
            raise ToolFailed(
                f"The health of {shown} could not be read. {why}\n{NOT_KNOWN}"
            ) from None
        try:
            reply = json.loads(answer)
            code, report = int(reply["exit_status"]), dict(reply["report"])
        except (ValueError, KeyError, TypeError):
            raise ToolFailed(
                f"The health of {shown} could not be read, because the answer is not clear.\n"
                f"{NOT_KNOWN}"
            ) from None
        return explain(shown, code, report)

    return Change(
        command=f"{COMMAND} /dev/{name}",
        explanation=(
            f"Reads what the disk {shown} reports about its own health. It changes nothing on the "
            "disk, starts no test, and doesn't wake a disk that reports it is asleep. Only root "
            "may read this, so after your yes the system can ask for your password."
        ),
        risk="low",
        needs_root=True,
        make=make,
        reason=reason,
        only_reads=True,
    )


def _part(report: Any, *names: str) -> Any:
    for name in names:
        report = report.get(name) if isinstance(report, dict) else None
    return report


def _count(report: dict[str, Any], *names: str) -> int:
    value = _part(report, *names)
    return value if isinstance(value, int) else 0


def _look_at_attributes(report: dict[str, Any], findings: Findings) -> None:
    for entry in _part(report, "ata_smart_attributes", "table") or []:
        number, name = _count(entry, "id"), _one_line(_part(entry, "name"))
        raw = re.match(r"\d+", _part(entry, "raw", "string") or "")
        count = int(raw[0]) if raw else 0
        word, meaning = ATA_COUNTS.get(number, ("", ""))
        if word and word in name.lower() and 0 < count < MAX_COUNT:
            findings.warnings.append(f"{count} {meaning} ({name})")
        if number == 199 and "crc" in name.lower() and 0 < count < MAX_COUNT:
            findings.notes.append(
                f"{count} errors on the way between disk and computer since it was new ({name}). "
                "That is usually a bad cable or plug, not the disk"
            )
        if when := _part(entry, "when_failed"):
            text = "is at its limit now" if when == "now" else "was at its limit at some time"
            # Too warm for a while says little about the disk itself.
            is_note = "temperature" in name.lower()
            (findings.notes if is_note else findings.warnings).append(f"{name} {text}")


def _look_at_nvme(report: dict[str, Any], findings: Findings) -> None:
    log = "nvme_smart_health_information_log"
    for bit, meaning in NVME_WARNINGS.items():
        if _count(report, log, "critical_warning") & bit:
            (findings.warnings if bit == TEMPERATURE else findings.failing).append(meaning)
    if errors := _count(report, log, "media_errors"):
        findings.warnings.append(f"{errors} times, data could not be read or written correctly")
    used = _part(report, log, "percentage_used")
    if isinstance(used, int):
        text = f"{used}% of the life that its maker expects is used up"
        (findings.warnings if used >= 100 else findings.notes).append(text)


def _why_unreadable(code: int, report: dict[str, Any], messages: str) -> str | None:
    """Why there is no result at all, or None if there is one."""
    if code == ASLEEP:
        return (
            "It is asleep to save power, and Tuxly didn't wake it. Open a folder on it, and then "
            "check again."
        )
    if code < 0:
        return "smartctl was stopped before it was finished."
    if re.search(r"USB bridge|with the -d option", messages, re.I):
        return (
            "It is connected over USB, and its case or adapter doesn't let smartctl through. "
            "Connected directly to a computer, or in another case, it may be possible."
        )
    if code & (NOT_STARTED | NOT_OPENED):
        return "smartctl could not open it, or doesn't know this kind of disk."
    if _part(report, "smart_support", "available") is False:
        return (
            "It doesn't have such a report (SMART). That is normal for USB sticks, memory cards, "
            "many USB cases, and the disks of virtual machines."
        )
    if _part(report, "smart_support", "enabled") is False:
        return "Its health report (SMART) is turned off. Tuxly doesn't change that setting."
    if not code & FAILING and not isinstance(_part(report, "smart_status", "passed"), bool):
        return "It gave no overall result."
    return None


def _look(code: int, report: dict[str, Any]) -> Findings:
    findings = Findings()
    _look_at_attributes(report, findings)
    _look_at_nvme(report, findings)
    failed = code & FAILING or _part(report, "smart_status", "passed") is False
    only_warm = _count(report, "nvme_smart_health_information_log", "critical_warning")
    if failed and only_warm != TEMPERATURE:
        findings.failing.insert(0, "the disk's own check says that it is failing")
    limits = [text for text in findings.warnings + findings.notes if "at its limit" in text]
    if code & (AT_LIMIT | WAS_AT_LIMIT) and not limits:
        findings.warnings.append("one of its values is or was at the limit set by its maker")
    if code & TESTS_FAILED:
        findings.warnings.append("a self-test that was run on it earlier found errors")
    if defects := _count(report, "scsi_grown_defect_list"):
        findings.warnings.append(f"{defects} damaged places that the disk has replaced")
    errors = _count(report, "ata_smart_error_log", "summary", "count")
    if errors or code & ERRORS:
        findings.notes.append(
            f"its log has {errors or 'some'} errors since it was new. Alone, that is no sign of a "
            "failing disk, because a cable or a command that it doesn't know can also cause them"
        )
    if hours := _count(report, "power_on_time", "hours"):
        findings.notes.append(f"it has been switched on for {hours} hours in total")
    if degrees := _count(report, "temperature", "current"):
        findings.notes.append(f"it has {degrees} °C now")
    return findings


def explain(shown: str, code: int, report: dict[str, Any]) -> str:
    """The result in plain language. A disk only counts as fine if it was really read."""
    messages = "; ".join(
        _one_line(_part(message, "string"))
        for message in (_part(report, "smartctl", "messages") or [])[:3]
    )
    said = [f"smartctl also says: {messages}"] if messages else []
    if why := _why_unreadable(code, report, messages):
        return "\n".join([f"The health of {shown} is unknown. {why}", NOT_KNOWN, *said])

    findings = _look(code, report)
    has_details = (
        _part(report, "ata_smart_attributes", "table")
        or _part(report, "nvme_smart_health_information_log")
        or _part(report, "scsi_grown_defect_list") is not None
    )
    incomplete = bool(code & PARTLY_READ) or not has_details
    if findings.failing:
        result, advice = f"{shown} reports that it is failing.", BACKUP_NOW
    elif findings.warnings:
        result, advice = f"{shown} says that it works, but it has warning signs.", BACKUP_SOON
    elif incomplete:
        result, advice = f"No warning signs on {shown} in what could be read.", NO_PROMISE
    else:
        result, advice = f"No warning signs on {shown}.", NO_PROMISE
    lines = [result, *(f"- {text}" for text in findings.failing + findings.warnings)]
    if incomplete:
        lines.append("Some of its data could not be read, so this is incomplete.")
    lines.append(advice)
    if findings.notes:
        lines += ["Also:", *(f"- {text}" for text in findings.notes)]
    return "\n".join([*lines, *said])


TOOL = ChangeTool(
    name="disk_health",
    description="Check if a disk, such as sda, is failing (SMART). The person is asked first.",
    progress="preparing to check the health of a disk",
    finished="checked the health of a disk",
    input_schema={
        "type": "object",
        "properties": {"disk": {"type": "string"}, "reason": {"type": "string"}},
        "required": ["disk", "reason"],
        "additionalProperties": False,
    },
    plan=disk_health,
)
