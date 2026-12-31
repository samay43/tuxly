"""What a plan looks up: how things are before a step, whether it worked, and how to undo it.

Every lookup runs for real, but nothing is ever changed. So each check has to notice that its change
is missing, and there must be nothing to undo.
"""

import re
from dataclasses import dataclass

import pytest
from expectations import NO_SUCH_PACKAGE
from test_commands import _breakable, _unnoticed

from tuxly_brain.tools import (
    STEP_TOOLS,
    ToolFailed,
    ToolInputError,
    fix_hardware,
    git_clone,
    system_packages,
)
from tuxly_brain.tools.base import Effect
from tuxly_brain.tools.runner import run_command

APP = "org.example.App"
REPOSITORY = "https://github.com/samay43/tuxly"


@dataclass(frozen=True)
class Planned:
    """A step, the programs that it asks, and what its check says as long as nothing was changed."""

    tool: str
    arguments: dict[str, str | list[str]]
    asks: tuple[str, ...]
    missing: str

    def effect(self) -> Effect:
        return STEP_TOOLS[self.tool].effect(**self.arguments)


PACKAGES = {"fedora": "rpm", "ubuntu": "dpkg-query"}
PLANNED = (
    Planned(
        "system_packages",
        {"operation": "install", "packages": [NO_SUCH_PACKAGE]},
        ("packages",),
        f"This is not installed: {NO_SUCH_PACKAGE}",
    ),
    Planned(
        "system_packages",
        {"operation": "remove", "packages": ["bash"]},
        ("packages",),
        "This is still installed: bash",
    ),
    Planned("flatpak_app", {"operation": "install", "app_id": APP}, ("flatpak",), "not installed"),
    Planned(
        "developer_packages",
        {"manager": "pip", "packages": ["black"]},
        ("python3",),
        "not installed: black",
    ),
    Planned(
        "developer_packages",
        {"manager": "cargo", "packages": ["black"]},
        ("cargo",),
        "not installed: black",
    ),
    Planned(
        "developer_packages",
        {"manager": "npm", "packages": ["black"]},
        (),
        "not installed: black",
    ),
    Planned("add_vendor_repository", {"name": "vscode"}, (), "can't be read"),
    Planned(
        "edit_config_file",
        {"path": "~/.config/app/settings.conf", "new_text": "size=5"},
        (),
        "doesn't have the new content",
    ),
    Planned("create_folder", {"path": "~/folder"}, (), "is not there"),
    Planned("download_file", {"url": f"{REPOSITORY}/archive/main.zip"}, (), "can't be read"),
)
# Their lookups need something that a container doesn't have. Each has its own test below.
OTHERS = {
    "change_service": "test_the_state_of_a_service_is_asked_for",
    "clone_repository": "test_a_clone_is_recognized",
    "fix_hardware": "test_hardware_is_looked_for",
    "maintenance": "test_what_maintenance_looks_at",
}
ASKING = [planned for planned in PLANNED if planned.asks]


def _name(planned: Planned) -> str:
    kind = planned.arguments.get("manager") or planned.arguments.get("operation")
    return f"{planned.tool}-{kind}" if kind else planned.tool


def _look_up(planned: Planned) -> None:
    effect = planned.effect()
    assert effect.problem == ""
    with pytest.raises(ToolFailed, match=planned.missing):
        effect.check("")
    assert effect.undo_now(None) == ""


def _programs(ran) -> set[str]:
    return {command.argv[0].rpartition("/")[2] for command in ran}


def test_every_step_is_covered():
    assert STEP_TOOLS.keys() == {planned.tool for planned in PLANNED} | OTHERS.keys()
    assert all(callable(globals()[test]) for test in OTHERS.values())


@pytest.mark.parametrize("planned", ASKING, ids=_name)
def test_what_a_step_looks_up(planned, ran, distribution):
    _look_up(planned)
    asked = {PACKAGES[distribution] if name == "packages" else name for name in planned.asks}
    assert _programs(ran) == asked


@pytest.mark.parametrize("planned", [p for p in PLANNED if not p.asks], ids=_name)
def test_a_step_that_only_looks_at_files(planned, recorder):
    _look_up(planned)
    # A tool that starts to use a command has to say so above.
    assert recorder.ran == []


@pytest.mark.parametrize("planned", ASKING, ids=_name)
def test_a_missing_option_of_a_lookup_is_noticed(planned, recorder, distribution):
    _look_up(planned)
    breakable = _breakable(recorder.ran, set())
    assert breakable
    assert _unnoticed(breakable, recorder, distribution) == []


def test_a_new_environment_can_be_made(ran):
    """On Ubuntu, that needs a package of its own, which scripts/distro-tests.sh installs."""
    arguments = {"manager": "pip", "packages": ["black"], "environment": "~/venvs/black"}
    effect = STEP_TOOLS["developer_packages"].effect(**arguments)
    assert effect.problem == ""
    assert "delete the folder ~/venvs/black" in effect.undo


def test_installed_packages_are_recognized(ran, distribution):
    """The other direction: a check that never finds anything would pass the tests above."""
    effect = STEP_TOOLS["system_packages"].effect(operation="install", packages=["bash"])
    effect.check("")
    installed = system_packages.installed_packages()
    assert len(installed) > 100
    assert all(re.search(r"\d\.\d", version) for version in installed["bash"])
    if distribution == "fedora":
        # What a package provides, and not its name.
        assert system_packages._names_of("config(bash)") == {"bash"}
    else:
        assert system_packages._names_of("awk") & {"mawk", "gawk", "original-awk"}
        assert system_packages._names_of(NO_SUCH_PACKAGE) == set()


def test_what_maintenance_looks_at(ran, distribution):
    """The actions that a container has something for. test_maintenance_lookups.py has the rest."""
    effect = STEP_TOOLS["maintenance"].effect(action="update_system")
    with pytest.raises(ToolFailed, match="same as before"):
        effect.check("")
    assert effect.undo_now(None) == ""
    effect = STEP_TOOLS["maintenance"].effect(action="update_flatpaks")
    with pytest.raises(ToolFailed, match="same as before"):
        effect.check("")
    assert _programs(ran) == {PACKAGES[distribution], "flatpak"}


def test_a_clone_is_recognized(ran, own_folders):
    """The copy is made here, because cloning would need the internet."""
    effect = STEP_TOOLS["clone_repository"].effect(url=REPOSITORY)
    assert effect.problem == "" and effect.undo_now(None) == ""
    folder = own_folders / "Projects" / "tuxly"
    folder.mkdir(parents=True)
    address = git_clone._repository(REPOSITORY)[0]
    git = ["git", "-C", str(folder)]
    author = ["-c", "user.name=tuxly", "-c", "user.email=tuxly@example.org"]
    for command in (
        ["git", "init", "--quiet", str(folder)],
        [*git, "remote", "add", "origin", address],
        [*git, *author, "commit", "--quiet", "--allow-empty", "--message", "A test"],
    ):
        assert run_command(command).returncode == 0
    effect.check("")
    assert "delete the folder ~/Projects/tuxly" in effect.undo_now(None)


def test_the_state_of_a_service_is_asked_for(ran, distribution):
    """systemd doesn't run here. A wrong option is still noticed, but not a wrong property."""
    with pytest.raises(ToolFailed, match="state of bluetooth.service can't be read"):
        STEP_TOOLS["change_service"].effect(operation="restart", service="bluetooth")
    assert [command.argv[:3] for command in ran] == [("systemctl", "--no-pager", "show")]


def test_a_missing_option_of_systemctl_is_noticed(recorder, distribution):
    with pytest.raises(ToolFailed):
        STEP_TOOLS["change_service"].effect(operation="restart", service="bluetooth")
    assert _unnoticed(_breakable(recorder.ran, set()), recorder, distribution) == []


# What each fix says here, where there is no such hardware.
NO_HARDWARE = {
    "wifi_on": "no Wi-Fi hardware",
    "reconnect": "none can now",
    "restart_sound": "sound services can't be checked",
    "sound_device": "gives no answer",
    "unmute": "gives no answer",
    "bluetooth_on": "gives no answer",
    "bluetooth_connect": "gives no answer",
    "display_mode": "can't be read",
    "restart_network": "can't be read",
    "restart_bluetooth": "can't be read",
}


def _look_for_hardware(monkeypatch) -> None:
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    assert set(fix_hardware.ACTIONS) == NO_HARDWARE.keys()
    for action, problem in NO_HARDWARE.items():
        target = "x" if action in ("sound_device", "bluetooth_connect", "display_mode") else ""
        with pytest.raises((ToolFailed, ToolInputError), match=problem):
            STEP_TOOLS["fix_hardware"].effect(action=action, target=target)


def test_hardware_is_looked_for(ran, monkeypatch):
    _look_for_hardware(monkeypatch)
    assert _programs(ran) == {"nmcli", "systemctl", "pw-dump", "bluetoothctl", "gdctl"}
    # What is only asked about an interface that can connect.
    for field in ("GENERAL.CON-PATH", "CONNECTIONS.AVAILABLE-CONNECTIONS"):
        assert run_command(["nmcli", "-g", field, "device", "show", "lo"]).returncode == 0


def test_a_missing_option_for_hardware_is_noticed(recorder, distribution, monkeypatch):
    _look_for_hardware(monkeypatch)
    run_command(["nmcli", "-g", "GENERAL.CON-PATH", "device", "show", "lo"])
    assert _unnoticed(_breakable(recorder.ran, set()), recorder, distribution) == []
    broken = run_command(["nmcli", "-g", "GENERAL.TUXLY-GONE", "device", "show", "lo"])
    assert broken.returncode != 0
