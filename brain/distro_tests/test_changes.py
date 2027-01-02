"""What Tuxly runs after a yes. Nothing is changed here: each word is looked up in the help."""

import json
import platform
import re
import shlex
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
import test_commands
import test_package_previews as previews
from expectations import CHANGE_HELP, NOT_IN_HELP, problem

from tuxly_brain.tools import (
    STEP_TOOLS,
    TOOLS,
    ChangeTool,
    change_service,
    disk_health,
    flathub,
    web,
)
from tuxly_brain.tools.runner import CommandResult, run_command

APP = "org.example.App"
# What the commands below are given, apart from addresses and paths. All other words are checked.
GIVEN = {"bash", "fakeroot", "pciutils", "black", "flathub", "bluetooth.service", APP}


@dataclass(frozen=True)
class Covered:
    """How a tool that changes something is checked.

    `plans` are arguments for it. The commands of the resulting changes are looked up, unless
    `by_other_means` says who makes the change instead. `lookups` are the tests that run, for real,
    what the tool looks up before it asks the user.
    """

    plans: tuple[dict[str, str | list[str]], ...]
    lookups: tuple[Callable[..., None], ...] = ()
    by_other_means: str = ""


def test_the_disks_are_listed(recorder, distribution):
    disks = disk_health._disks()
    assert not [ran for ran in recorder.ran if problem(ran, distribution)]
    # The computer that runs this container has one, and its folder is the same as for the helper.
    assert disks and disks.keys() <= {path.name for path in Path("/sys/block").iterdir()}


HELPER = "the root helper, whose commands test_the_commands_of_the_root_helper looks up"
PYTHON = "Python itself, without any command"
# A new tool that changes something must be added here. If it uses a new command, add that command
# to CHANGE_HELP in expectations.py.
CHANGE_TOOLS = {
    "change_service": Covered(({"operation": "restart", "service": "bluetooth"},), (), HELPER),
    "system_packages": Covered(
        ({"operation": "install", "packages": [previews.NEW]},),
        (previews.test_what_an_install_would_do, previews.test_what_a_removal_would_do),
        HELPER,
    ),
    "add_vendor_repository": Covered(({"name": "vscode"},), (), HELPER),
    "edit_config_file": Covered(
        ({"path": "~/.config/app/settings.conf", "new_text": "size=5"},),
        (),
        f"{PYTHON}, or {HELPER}",
    ),
    "disk_health": Covered(({"disk": "sda"},), (test_the_disks_are_listed,), HELPER),
    "flatpak_app": Covered(
        ({"operation": "install", "app_id": APP}, {"operation": "remove", "app_id": APP}),
        (previews.test_what_other_installers_look_up,),
    ),
    "developer_packages": Covered(
        (
            {"manager": "pip", "packages": ["black"], "environment": "~/venvs/black"},
            {"manager": "npm", "packages": ["black"]},
            {"manager": "cargo", "packages": ["black"]},
        ),
        (previews.test_what_other_installers_look_up,),
    ),
    "clone_repository": Covered(({"url": "https://github.com/samay43/tuxly"},)),
    "create_folder": Covered(({"path": "~/folder"},), (), PYTHON),
    "download_file": Covered(
        ({"url": "https://github.com/samay43/tuxly/archive/main.zip"},), (), PYTHON
    ),
}
# Tools that make no change themselves, and why nothing has to be looked up for them here.
NO_OWN_CHANGE = {
    "run_plan": "each of its steps is a call of a tool above. test_effects.py has its lookups",
}
# Tools whose commands depend on what the computer has, and a container doesn't have all of it.
OWN_TESTS = {
    "fix_hardware": "test_hardware_fixes.py",
    "maintenance": "test_maintenance_lookups.py",
}
# The same for each action of the root helper: what it is asked.
HELPER_ACTIONS = {
    "install_packages": [{"packages": ["fakeroot"]}],
    "remove_packages": [{"packages": ["pciutils"]}],
    "add_repository": [{"name": "vscode"}],
    "change_service": [
        {"operation": operation, "service": "bluetooth.service"}
        for operation in change_service.OPERATIONS
    ],
    "read_disk_health": [{"disk": "sda"}],
    "rebuild_boot_menu": [{}],
    "reload_services": [{}],
}
# What only the other distribution has.
OTHER = {"fedora": ("apt-get", "update-grub"), "ubuntu": ("dnf", "grub2-mkconfig")}[
    platform.freedesktop_os_release()["ID"]
]
REALLY_RUN = "real_changes.py really makes it, as root, once everything else is done"
NO_HELPER_COMMANDS = {
    "write_file": "only uses Python",
    "restore_file": "only uses Python",
    "refresh_packages": REALLY_RUN,
    "upgrade_packages": REALLY_RUN,
    "remove_kernels": REALLY_RUN,
    "clean_package_cache": REALLY_RUN,
    "shrink_logs": REALLY_RUN,
}


def test_no_tool_is_forgotten(helper):
    changing = {name for name, tool in TOOLS.items() if isinstance(tool, ChangeTool)}
    assert changing == CHANGE_TOOLS.keys() | NO_OWN_CHANGE.keys() | OWN_TESTS.keys()
    assert all((Path(__file__).parent / test).exists() for test in OWN_TESTS.values())
    # Only a tool that can't be a step of a plan may be left out.
    assert not NO_OWN_CHANGE.keys() & (CHANGE_TOOLS.keys() | STEP_TOOLS.keys())
    assert TOOLS.keys() - changing == test_commands.CASES.keys() | test_commands.NO_COMMANDS.keys()
    assert helper.ACTIONS.keys() == HELPER_ACTIONS.keys() | NO_HELPER_COMMANDS.keys()


def _help(argv: list[str]) -> tuple[tuple[str, ...], str] | None:
    """The longest start of this command that has an entry in CHANGE_HELP, and its help."""
    # An environment that is yet to be created gets the same Python.
    name = Path(argv[0]).name.replace("python3", "python").replace("python", "python3")
    words = (name, *argv[1:])
    for length in range(len(words), 0, -1):
        if (start := words[:length]) in CHANGE_HELP:
            texts = [run_command(help_argv, 30, user_path=True) for help_argv in CHANGE_HELP[start]]
            assert all(text.returncode is not None for text in texts), texts
            return start, "\n".join(f"{text.stdout}\n{text.stderr}" for text in texts)
    return None


def _unknown_words(argv: list[str]) -> list[str]:
    """The words of a command that this distribution's version of it doesn't mention."""
    if (found := _help(argv)) is None:
        return [f"{argv[0]} has no entry in CHANGE_HELP"]
    start, text = found
    return [
        word
        for word in argv[1:]
        if word not in GIVEN
        and "/" not in word
        and (start[0], word) not in NOT_IN_HELP
        and not re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text)
    ]


def _planned(name: str, monkeypatch) -> list[str]:
    """What this tool would show to the user as the command, for each of its examples."""
    monkeypatch.setattr(web, "get_json", lambda *args: {"verified": True})
    # Which disks there are is not known here. test_the_disks_are_listed looks for real.
    monkeypatch.setattr(disk_health, "_disks", lambda: {"sda": {}})
    # The helper is not installed here.
    monkeypatch.setattr(disk_health, "check_helper", lambda action: None)
    commands = []
    for arguments in CHANGE_TOOLS[name].plans:
        if arguments.get("operation") == "remove":
            # As if the app were installed.
            monkeypatch.setattr(flathub, "run_command", lambda *args: CommandResult(returncode=0))
        commands.append(TOOLS[name].plan(**arguments, reason="A test.").command)
    return commands


@pytest.mark.parametrize("name", CHANGE_TOOLS)
def test_the_commands_of_a_change(name, recorder, distribution, monkeypatch):
    covered = CHANGE_TOOLS[name]
    commands = _planned(name, monkeypatch)
    assert commands
    assert not [ran for ran in recorder.ran if problem(ran, distribution)]
    # A tool that starts to look something up needs a test that does so for real.
    assert covered.lookups or not recorder.ran, recorder.ran
    if covered.by_other_means:
        return
    for command in commands:
        for argv in map(shlex.split, command.split(" && ")):
            assert _unknown_words(argv) == [], command


def _helper_commands(helper, monkeypatch, action: str, request: dict) -> list[list[str]]:
    """What the root helper would run. Only its lookups are really run."""
    lookups = {"rpm", "dpkg-query", "apt-cache"}
    changes = []
    real = helper.run

    def run(argv, *args):
        if argv[0] in lookups:
            return real(argv, *args)
        changes.append(argv)
        return ""

    def execute(argv, *args):
        if argv[0] != "smartctl" and argv[-1] != "update":
            return real_execute(argv, *args)
        changes.append(argv)
        return subprocess.CompletedProcess(argv, 0, "{}", "")

    real_execute = helper.execute
    monkeypatch.setattr(helper, "execute", execute)
    monkeypatch.setattr(helper, "current_disks", lambda: ["sda"])
    monkeypatch.setattr(helper, "run", run)
    monkeypatch.setattr(helper, "change_packages", run)
    # What add_repository does without a command. test_the_signing_key_is_checked has the rest.
    monkeypatch.setattr(helper, "checked_key", lambda *args: b"")
    monkeypatch.setattr(helper, "read_current", lambda path: None)
    monkeypatch.setattr(helper, "put_file", lambda *args: (None, None))
    if action in ("install_packages", "remove_packages"):
        # It only does what the user has seen, so this asks the package manager like Tuxly does.
        operation = action.partition("_")[0]
        planned = helper.preview(helper.package_manager(), [operation, *request["packages"]])
        request = {**request, "changes": planned}
    helper.ACTIONS[action][0](**request)
    return changes


@pytest.mark.parametrize("action", HELPER_ACTIONS)
def test_the_commands_of_the_root_helper(action, helper, monkeypatch, distribution):
    for request in HELPER_ACTIONS[action]:
        commands = _helper_commands(helper, monkeypatch, action, request)
        # Only apt has to load the list of a new repository.
        assert commands or (action, distribution) == ("add_repository", "fedora")
        for argv in commands:
            assert _unknown_words(argv) == [], argv


def test_dnf_knows_where_its_lists_come_from(distribution):
    if distribution != "fedora":
        return
    for value, known in (("metadata", True), ("tuxly-gone", False)):
        setting = f"--setopt=cacheonly={value}"
        result = run_command(["dnf", "--assumeno", setting, "install", "fakeroot"], 120)
        assert ("not allowed" not in result.stderr) is known, result


@pytest.mark.parametrize("start", [start for start in CHANGE_HELP if start[0] not in OTHER])
def test_a_missing_word_is_noticed(start):
    assert _unknown_words([*start, "--tuxly-gone"]) == ["--tuxly-gone"]
    assert _unknown_words([*start, "tuxly-gone"]) == ["tuxly-gone"]


def test_smartctl_knows_all_options(helper):
    """There is no disk to ask here, so it can only complain about that, not about an option."""

    def messages(*argv):
        report = json.loads(run_command([*argv, "/dev/tuxly-gone"]).stdout)
        return report["smartctl"]["messages"][0]["string"]

    complaint = messages("smartctl", "--json=c")
    assert "tuxly-gone" in complaint
    assert messages(*helper.SMARTCTL) == complaint
    for option in helper.SMARTCTL[2:]:
        if "=" in option:
            wrong = option.split("=")[0] + "=tuxly-gone"
            assert messages("smartctl", "--json=c", wrong) != complaint, option


def test_npm_uses_the_folder_it_is_given(ran, own_folders):
    folder = str(own_folders / ".local")
    argv = ["npm", "prefix", "--global", "--prefix", folder]
    assert run_command(argv, user_path=True).stdout.strip() == folder


def test_apt_has_an_option_to_say_yes(recorder, distribution):
    if distribution == "fedora":
        assert run_command(["apt-get", "-y"]).returncode is None
        return
    assert run_command(["apt-get", "-y", "--simulate", "install", "fakeroot"]).returncode == 0
    run_command(["apt-get", "--tuxly-gone", "--simulate", "install", "fakeroot"])
    assert problem(recorder.ran[-1], distribution)


def test_rfkill_knows_the_kinds_of_radios(recorder):
    for kind in ("wlan", "bluetooth"):
        assert "invalid identifier" not in run_command(["rfkill", "list", kind]).note


def test_the_signing_key_is_checked(recorder, helper, tmp_path, monkeypatch):
    """The root helper reads a vendor's key with gpg. This one is made here, in its own folder."""
    folder = tmp_path / "gpg"
    folder.mkdir(mode=0o700)
    gpg = ["gpg", "--batch", "--homedir", str(folder)]
    made = run_command(
        [*gpg, "--passphrase", "", "--quick-generate-key", "tuxly", "default", "default", "never"],
        60,
    )
    assert made.returncode == 0, made.note
    listed = run_command([*gpg, "--list-keys", "--with-colons"]).stdout
    fingerprint = re.search(r"^fpr:+([0-9A-F]+):", listed, re.M)[1]
    armored = run_command([*gpg, "--armor", "--export"]).stdout.encode() + b"\n"
    run_command(["gpgconf", "--homedir", str(folder), "--kill", "all"])

    monkeypatch.setattr(helper, "download_key", lambda url: armored)
    assert helper.checked_key("", fingerprint, True) == armored
    binary = helper.checked_key("", fingerprint, False)
    assert binary and b"BEGIN PGP" not in binary
    with pytest.raises(helper.Failed, match="not the expected one"):
        helper.checked_key("", "0" * 40, True)
