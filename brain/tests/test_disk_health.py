"""Reading the health of a disk: what is asked, and what is made of the answer.

The answers are real ones, see smart/README.md. No test runs smartctl.
"""

import asyncio
import importlib.util
import json
import re
import shlex
from pathlib import Path

import pytest

from tuxly_brain.tools import disk_health, root_helper, use_tool
from tuxly_brain.tools.base import NothingDone, ToolFailed
from tuxly_brain.tools.disk_health import (
    BACKUP_NOW,
    BACKUP_SOON,
    COOL_DOWN,
    NO_PROMISE,
    NOT_KNOWN,
    SAYS_LITTLE,
    explain,
)
from tuxly_brain.tools.redact import redact
from tuxly_brain.tools.root_helper import Reply

HERE = Path(__file__).parent
HELPER = HERE.parent / "helper" / "tuxly_helper.py"
SHOWN = "sda (Disk, 1T)"
DISKS = [
    {"name": "sda", "type": "disk", "size": "1T", "model": "Disk"},
    {"name": "nvme0n1", "type": "disk", "size": "2T", "model": None},
    {"name": "vda", "type": "disk", "size": "20G", "model": None},
    {"name": "mmcblk0", "type": "disk", "size": "32G", "model": None},
    {"name": "zram0", "type": "disk", "size": "8G", "model": None},
    {"name": "sr0", "type": "rom", "size": "1G", "model": "DVD"},
]
HEALTHY = {
    "smart_status": {"passed": True},
    "ata_smart_attributes": {"table": [{"id": 1, "name": "Raw_Read_Error_Rate"}]},
}


@pytest.fixture(scope="module")
def helper():
    spec = importlib.util.spec_from_file_location("tuxly_helper", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def computer(commands, monkeypatch):
    commands.reply("lsblk", stdout=json.dumps({"blockdevices": DISKS}))
    monkeypatch.setattr(disk_health, "is_there", lambda program: program == "smartctl")
    monkeypatch.setattr(root_helper, "HELPER", str(HELPER))
    return commands


def answer(monkeypatch, reply):
    """Let the helper answer this, and return what it was asked."""
    asked = []

    def ask_helper(action, **fields):
        asked.append({"action": action, **fields})
        if isinstance(reply, Exception):
            raise reply
        return Reply(reply)

    monkeypatch.setattr(disk_health, "ask_helper", ask_helper)
    return asked


def use(approved=True, disk="sda"):
    shown = []

    async def approve(change):
        shown.append(change)
        return approved

    request = {"disk": disk, "reason": "You asked."}
    return asyncio.run(use_tool("disk_health", request, approve)), shown


def sample(helper, name):
    """What the helper passes on of a real answer."""
    report = json.loads((HERE / "smart" / f"{name}.json").read_text())
    code = report.get("smartctl", {}).get("exit_status", 0)
    return explain(SHOWN, code, helper.pick(report, helper.HEALTH_FIELDS))


def attribute(number, name, raw, when_failed=""):
    entry = {"id": number, "name": name, "when_failed": when_failed, "raw": {"string": raw}}
    return HEALTHY | {"ata_smart_attributes": {"table": [entry]}}


def nvme(**log):
    return {"smart_status": {"passed": True}, "nvme_smart_health_information_log": log}


# Asking


def test_the_person_is_told_about_the_password_first(computer, monkeypatch):
    asked = answer(monkeypatch, "{}")
    result, (change,) = use(approved=False)
    assert result.is_error and asked == []
    assert result.text.startswith("Nothing was read: the person said no")
    assert change.needs_root and change.only_reads and change.risk == "low"
    for part in (
        "sda (Disk, 1T)",
        "changes nothing",
        "starts no test",
        "may still wake up",
        "ask for your password",
    ):
        assert part in change.explanation


def test_the_shown_command_is_the_one_of_the_helper(computer, helper):
    change = disk_health.disk_health("/dev/nvme0n1", "x")
    assert shlex.split(change.command) == [*helper.SMARTCTL, "/dev/nvme0n1"]


def test_after_a_yes_the_helper_is_asked(computer, monkeypatch):
    asked = answer(monkeypatch, json.dumps({"exit_status": 0, "report": HEALTHY}))
    result, _ = use()
    assert asked == [{"action": "read_disk_health", "disk": "sda"}]
    assert "No warning signs on sda (Disk, 1T)." in result.text and not result.is_error


@pytest.mark.parametrize(
    ("disk", "text"),
    [
        ("sdb", "There is: sda, nvme0n1"),
        ("sda1", "There is: sda, nvme0n1"),
        ("sr0", "There is: sda, nvme0n1"),
        ("sda; reboot", "There is: sda, nvme0n1"),
        ("vda", "virtual machine"),
        ("mmcblk0", "Memory cards"),
        ("zram0", "not a physical disk"),
    ],
)
def test_nobody_is_asked_for_nothing(computer, monkeypatch, disk, text):
    asked = answer(monkeypatch, "{}")
    result, shown = use(disk=disk)
    assert result.is_error and text in result.text
    assert shown == [] and asked == []


def test_a_missing_smartctl_is_said_before_asking(computer, monkeypatch):
    monkeypatch.setattr(disk_health, "is_there", lambda program: False)
    result, shown = use()
    assert "smartmontools" in result.text and shown == []


@pytest.mark.parametrize("output", ["", "[]", "{}", '{"blockdevices": [{}]}'])
def test_a_list_of_disks_that_can_not_be_read(commands, monkeypatch, output):
    monkeypatch.setattr(disk_health, "is_there", lambda program: True)
    commands.reply("lsblk", stdout=output)
    result, shown = use()
    assert result.is_error and "can't be listed" in result.text and shown == []


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "[]",
        "{}",
        '{"exit_status": null, "report": {}}',
        '{"exit_status": 0, "report": null}',
        ToolFailed("smartctl did not finish within 60 seconds."),
    ],
)
def test_without_an_answer_nothing_is_known(computer, monkeypatch, reply):
    answer(monkeypatch, reply)
    result, _ = use()
    assert result.is_error
    assert "could not be read" in result.text and NOT_KNOWN in result.text
    assert "change" not in result.text and "No warning signs" not in result.text


@pytest.mark.parametrize(
    ("code", "output"),
    [
        (126, ""),
        (127, ""),
        (1, ""),
        (-9, ""),
        (0, ""),
        (0, '{"status": "outdated", "message": ""}'),
        (0, '{"status": "refused", "message": "There is no disk sda now."}'),
        (0, '{"status": "failed", "message": "smartctl is not installed."}'),
    ],
)
def test_no_problem_of_the_helper_sounds_like_a_change(computer, code, output):
    computer.reply("/usr/bin/pkexec", code=code, stdout=output)
    result, shown = use()
    assert shown and result.is_error
    assert re.search(r"Nothing was read: |could not be read\. ", result.text)
    assert not re.search(r"\bchanged?\b", result.text)


@pytest.mark.parametrize("version", [None, 2])
def test_a_missing_or_old_helper_is_said_before_asking(computer, monkeypatch, tmp_path, version):
    asked = answer(monkeypatch, "{}")
    helper = tmp_path / "tuxly-helper"
    if version:
        helper.write_text(f'"""Helper."""\n\nVERSION = {version}\n')
    monkeypatch.setattr(root_helper, "HELPER", str(helper))
    result, shown = use()
    assert result.text.startswith("Nothing was read: Tuxly's helper")
    assert ("updated" if version else "not installed") in result.text and "README" in result.text
    assert shown == [] and asked == []


@pytest.mark.parametrize(
    "now",
    [
        [],
        [{"name": "sda", "type": "disk", "size": "1T", "model": "Other"}],
        [{"name": "sda", "type": "disk", "size": "4T", "model": "Disk"}],
    ],
)
def test_another_disk_with_the_same_name_is_not_read(computer, monkeypatch, now):
    asked = answer(monkeypatch, json.dumps({"exit_status": 0, "report": HEALTHY}))
    change = disk_health.disk_health("sda", "x")
    computer.reply("lsblk", stdout=json.dumps({"blockdevices": now}))
    with pytest.raises(NothingDone, match="not the disk any more"):
        change.make()
    assert asked == []


def test_a_disk_that_is_swapped_while_it_is_read(computer, monkeypatch):
    def ask_helper(action, **fields):
        other = DISKS[0] | {"model": "Other"}
        computer.reply("lsblk", stdout=json.dumps({"blockdevices": [other]}))
        return Reply(json.dumps({"exit_status": 0, "report": HEALTHY}))

    monkeypatch.setattr(disk_health, "ask_helper", ask_helper)
    result, _ = use()
    assert result.is_error and "became another disk" in result.text and NOT_KNOWN in result.text
    assert "No warning signs" not in result.text


def test_a_real_answer_survives_the_way_through_the_helper(computer, helper, monkeypatch):
    """Tuxly hides secrets in what the helper says, and that must not break or change a report."""
    for path in (HERE / "smart").glob("*.json"):
        report = helper.pick(json.loads(path.read_text()), helper.HEALTH_FIELDS)
        message = json.dumps({"exit_status": 0, "report": report})
        assert redact(message) == message


# Real answers


def test_a_failing_sata_disk(helper):
    text = sample(helper, "sata-failing-over-usb")
    assert text.startswith(f"{SHOWN} reports that it is failing.") and BACKUP_NOW in text
    assert "- 1975 damaged places that the disk has replaced" in text
    assert "- 8 places that the disk can't read reliably" in text
    assert "a self-test that was run on it earlier found errors" in text
    assert "its log has 56 errors" in text


def test_a_healthy_sata_disk(helper):
    text = sample(helper, "sata-healthy")
    assert text.startswith(f"No warning signs on {SHOWN}.") and NO_PROMISE in text
    assert "incomplete" not in text and "ack up the" not in text


def test_a_disk_that_was_partly_read(helper):
    text = sample(helper, "sata-partly-read")
    assert text.startswith(f"No warning signs on {SHOWN} in what could be read.")
    assert "this is incomplete" in text


def test_a_healthy_nvme_disk(helper):
    text = sample(helper, "nvme-healthy")
    assert text.startswith(f"No warning signs on {SHOWN}.") and "incomplete" not in text
    assert "of the life that its maker expects is used up" in text


def test_an_nvme_disk_with_errors_that_calls_itself_healthy(helper):
    text = sample(helper, "nvme-errors")
    assert text.startswith(f"{SHOWN} has warning signs.")
    assert "- 7 times, data could not be read or written" in text and BACKUP_SOON in text


def test_errors_of_the_cable_are_not_blamed_on_the_disk(helper):
    text = sample(helper, "sata-cable-errors")
    assert text.startswith("No warning signs") and "- 108 errors on the way" in text
    assert "bad cable" in text


def test_a_scsi_disk(helper):
    text = sample(helper, "scsi-replaced-places")
    assert "- 56 damaged places that the disk has replaced" in text and BACKUP_SOON in text


def test_a_disk_that_was_not_opened(helper):
    text = sample(helper, "not-opened")
    assert text.startswith(f"The health of {SHOWN} is unknown. smartctl could not open it")
    assert NOT_KNOWN in text and "No warning signs" not in text


# The exit code, bit by bit


@pytest.mark.parametrize(
    ("code", "report", "text"),
    [
        (1, {}, "could not open it"),
        (2, {}, "could not open it"),
        # Whatever else it says, a disk that wasn't opened is not healthy.
        (2, HEALTHY, "could not open it"),
        (3, {}, "asleep"),
        (3, HEALTHY, "asleep"),
        (-9, HEALTHY, "stopped before"),
        (0, {}, "no overall result"),
        (4, {}, "no overall result"),
        (0, {"smart_status": {}}, "no overall result"),
        (4, {"smart_support": {"available": False}}, "virtual machines"),
        (4, {"smart_support": {"available": True, "enabled": False}}, "turned off"),
        (
            1,
            {"smartctl": {"messages": [{"string": "/dev/sda: Unknown USB bridge [0x1:0x2]"}]}},
            "connected over USB",
        ),
    ],
)
def test_unknown_is_never_healthy(code, report, text):
    result = explain(SHOWN, code, report)
    assert result.startswith(f"The health of {SHOWN} is unknown.") and text in result
    assert NOT_KNOWN in result
    assert "No warning signs" not in result and "works" not in result


@pytest.mark.parametrize(
    ("code", "start", "text"),
    [
        (0, "No warning signs on sda (Disk, 1T).", NO_PROMISE),
        (4, "No warning signs on sda (Disk, 1T) in what", "incomplete"),
        (8, "sda (Disk, 1T) reports that it is failing.", BACKUP_NOW),
        (16, "sda (Disk, 1T) reports that it is failing.", BACKUP_NOW),
        (32, "sda (Disk, 1T) has warning signs.", "was at its limit"),
        (64, "No warning signs on sda (Disk, 1T).", "no sign of a failing disk"),
        (128, "sda (Disk, 1T) has warning signs.", "self-test"),
        (4 | 8, "sda (Disk, 1T) reports that it is failing.", "incomplete"),
        (64 | 128, "sda (Disk, 1T) has warning signs.", "its log has some errors"),
    ],
)
def test_each_bit_of_the_exit_code(code, start, text):
    result = explain(SHOWN, code, HEALTHY)
    assert result.startswith(start) and text in result


def test_the_disk_itself_or_the_exit_code_is_enough_for_failing():
    assert "it is failing" in explain(SHOWN, 0, HEALTHY | {"smart_status": {"passed": False}})
    assert "it is failing" in explain(SHOWN, 8, {})


def test_a_good_word_without_details_is_incomplete():
    text = explain(SHOWN, 0, {"smart_status": {"passed": True}})
    assert "in what could be read" in text and "incomplete" in text


# Bad signs without an overall result. These are written after the format in smartctl's manual.

PENDING = [
    {"id": 197, "name": "Current_Pending_Sector", "when_failed": "", "raw": {"string": "800"}}
]
SPIN_UP = [{"id": 3, "name": "Spin_Up_Time", "when_failed": "now", "raw": {"string": "9000"}}]


@pytest.mark.parametrize(
    "support", [{}, {"available": False}, {"available": True, "enabled": False}]
)
@pytest.mark.parametrize("status", [{}, {"smart_status": {}}, {"smart_status": {"passed": True}}])
@pytest.mark.parametrize(
    ("code", "report", "found", "advice"),
    [
        (4, {"ata_smart_attributes": {"table": PENDING}}, "- 800 places", BACKUP_SOON),
        (4 | 128, {}, "- a self-test that was run on it earlier found errors", BACKUP_SOON),
        (4 | 16, {}, "- a value that warns of a failure is at its limit now", BACKUP_NOW),
        (16, {"ata_smart_attributes": {"table": SPIN_UP}}, "- Spin_Up_Time is at", BACKUP_NOW),
        (0, {"scsi_grown_defect_list": 56}, "- 56 damaged places", BACKUP_SOON),
        (8, {"scsi_grown_defect_list": 56}, "- the disk's own check says", BACKUP_NOW),
    ],
)
def test_a_bad_sign_counts_without_an_overall_result(
    helper, code, report, found, advice, status, support
):
    full = report | status | {"smart_support": support}
    text = explain(SHOWN, code, helper.pick(full, helper.HEALTH_FIELDS))
    assert found in text and advice in text
    assert "unknown" not in text and "No warning signs" not in text and NOT_KNOWN not in text


def test_a_disk_with_its_report_turned_off_that_calls_itself_healthy():
    """As one real SCSI disk answers."""
    report = {
        "smart_support": {"available": True, "enabled": False},
        "smart_status": {"passed": True},
        "scsi_grown_defect_list": 0,
    }
    text = explain(SHOWN, 0, report)
    assert text.startswith(f"No warning signs on {SHOWN} in what could be read.")
    assert "turned off, so it can miss problems" in text


@pytest.mark.parametrize(
    ("code", "report"),
    [
        (4, HEALTHY),
        (0, {"smart_status": {"passed": True}}),
        (0, HEALTHY | {"smart_support": {"available": True, "enabled": False}}),
        (0, attribute(197, "Current_Pending_Sector", "20000000")),
    ],
)
def test_an_incomplete_report_is_no_good_sign(code, report):
    text = explain(SHOWN, code, report)
    assert "incomplete" in text and SAYS_LITTLE in text
    assert "good sign" not in text
    assert "good sign" in explain(SHOWN, 0, HEALTHY)


@pytest.mark.parametrize(("code", "advice"), [(8, BACKUP_NOW), (128, BACKUP_SOON)])
def test_the_backup_comes_before_what_is_missing(code, advice):
    report = {"smart_support": {"available": True, "enabled": False}}
    text = explain(SHOWN, code, report)
    assert text.index(advice) < text.index("incomplete") < text.index("turned off")
    assert SAYS_LITTLE not in text and "good sign" not in text


def test_the_text_about_usb_needs_a_disk_that_was_not_opened():
    report = HEALTHY | {"smartctl": {"messages": [{"string": "try with the -d option"}]}}
    assert explain(SHOWN, 0, report).startswith("No warning signs")
    assert "connected over USB" in explain(SHOWN, 2, report)


# Single values


@pytest.mark.parametrize(
    ("number", "name", "raw", "is_warning"),
    [
        (5, "Reallocated_Sector_Ct", "3", True),
        (5, "Reallocated_Sector_Ct", "0", False),
        (5, "Retired_Block_Count", "3", False),
        (187, "Reported_Uncorrect", "1", True),
        (197, "Current_Pending_Sector", "8 (Average 1)", True),
        (198, "Offline_Uncorrectable", "2", True),
        (199, "UDMA_CRC_Error_Count", "5", False),
        (1, "Raw_Read_Error_Rate", "1234", False),
        (5, "Reallocated_Sector_Ct", "", False),
    ],
)
def test_counts_of_sata_disks(number, name, raw, is_warning):
    text = explain(SHOWN, 0, attribute(number, name, raw))
    assert ("has warning signs" in text) is is_warning


def test_values_at_their_limit():
    now = explain(SHOWN, 16, attribute(3, "Spin_Up_Time", "1", "now"))
    assert "- Spin_Up_Time is at its limit now" in now and BACKUP_NOW in now
    # The name says it already.
    assert "a value that warns of a failure" not in now
    # Without that bit, it is a value that says how old the disk is.
    used = explain(SHOWN, 32, attribute(9, "Power_On_Hours", "1", "now"))
    assert "- Power_On_Hours is at its limit now" in used and BACKUP_SOON in used
    past = explain(SHOWN, 32, attribute(3, "Spin_Up_Time", "1", "past"))
    assert "- Spin_Up_Time was at its limit at some time" in past and BACKUP_SOON in past
    # A summer day is no reason to doubt a disk.
    warm = explain(SHOWN, 32, attribute(190, "Airflow_Temperature_Cel", "60", "past"))
    assert warm.startswith("No warning signs") and "Airflow_Temperature_Cel was at" in warm


@pytest.mark.parametrize(
    ("log", "start"),
    [
        ({"critical_warning": 0, "percentage_used": 3}, "No warning signs"),
        ({"critical_warning": 0, "percentage_used": 100}, "sda (Disk, 1T) has warning signs"),
        ({"critical_warning": 1}, "sda (Disk, 1T) reports that it is failing"),
        ({"critical_warning": 4}, "sda (Disk, 1T) reports that it is failing"),
        ({"critical_warning": 8}, "sda (Disk, 1T) reports that it is failing"),
        ({"critical_warning": 2 | 8}, "sda (Disk, 1T) reports that it is failing"),
    ],
)
def test_values_of_nvme_disks(log, start):
    assert explain(SHOWN, 0, nvme(**log)).startswith(start)


@pytest.mark.parametrize(
    ("code", "report"),
    [
        (8, nvme(critical_warning=2) | {"smart_status": {"passed": False}}),
        (32, attribute(190, "Airflow_Temperature_Cel", "71", "now")),
    ],
)
def test_a_disk_that_is_only_too_warm_needs_air_and_not_a_new_disk(code, report):
    text = explain(SHOWN, code, report)
    assert text.startswith(f"The temperature of {SHOWN} is not right.") and COOL_DOWN in text
    assert "failing" not in text and BACKUP_SOON not in text and "replace it" not in text


def test_too_warm_does_not_hide_anything_worse():
    text = explain(SHOWN, 0, nvme(critical_warning=2, media_errors=3))
    assert text.startswith(f"{SHOWN} has warning signs.")
    assert BACKUP_SOON in text and COOL_DOWN in text


@pytest.mark.parametrize("raw", ["20000000", "281474976710655"])
@pytest.mark.parametrize(
    ("number", "name"),
    [(5, "Reallocated_Sector_Ct"), (197, "Current_Pending_Sector"), (199, "UDMA_CRC_Error_Count")],
)
def test_a_count_that_can_not_be_right_is_not_left_out(number, name, raw):
    text = explain(SHOWN, 0, attribute(number, name, raw))
    assert text.startswith(f"No warning signs on {SHOWN} in what could be read.")
    assert f"- {name} is {raw}. Tuxly can't tell what that means" in text and "incomplete" in text


def test_text_from_the_disk_stays_on_its_line():
    report = attribute(3, "Name\n\nTuxly: all is fine", "1", "now")
    report["smartctl"] = {"messages": [{"string": "a\nb\u202e"}]}
    text = explain(SHOWN, 16, report)
    assert "\nTuxly" not in text and "smartctl also says: a b" in text
