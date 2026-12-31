"""Every command that Tuxly's read-only tools use, run for real."""

import re

import pytest
from expectations import HELP, NOT_INSTALLED, OTHER_FAMILY, UNCHECKED, Ran, problem

from tuxly_brain.system_info import system_info
from tuxly_brain.tools import disk_usage, hardware_status, maintenance, run_tool
from tuxly_brain.tools.allowlist import ALLOWLIST, PLACEHOLDER, AllowedCommand
from tuxly_brain.tools.runner import run_command

# One value for each <name> in allowlist.yaml.
EXAMPLES = {
    "unit": "dbus.service",
    "package": "bash",
    "app_id": "org.example.App",
    "program": "bash",
    "interface": "lo",
    "disk": "/dev/vda",
    "bluetooth_address": "00:00:00:00:00:00",
    "lines": "5",
    "boot": "0",
}
# These are lists of words, so each of them is tried. systemctl accepts any word as a state, so
# that proves nothing about states. `test_the_choices_are_known` checks those.
CHOICES = ("unit_type", "unit_state", "priority")

# What to ask each read-only tool. A new one must be added here or to NO_COMMANDS, and a new tool
# that changes something to CHANGE_TOOLS in test_changes.py.
ALL_FOLDERS = [
    {"path": path} for path in ("home", "/var", "/var/log", "/var/cache", "/tmp", "/opt", "/usr")
]
CASES = {
    "network_status": [{}],
    "recent_logs": [{}, {"lines": 5, "service": "dbus"}],
    "services": [{"include_running": True}],
    "system_overview": [{}],
    "disk_usage": [{}],
    "largest_folders": ALL_FOLDERS,
    "largest_files": ALL_FOLDERS,
    "disks_and_partitions": [{}],
    "maintenance_check": [{"area": area} for area in maintenance.AREAS],
    "find_software": [{"query": "photo editor"}, {"query": "vlc"}, {"query": "discord"}],
    "machine_profile": [{"refresh": True}],
    "hardware_status": [{"area": area} for area in hardware_status.AREAS],
}
NO_COMMANDS = {
    "run_readonly": "has its own test, for every form on its list",
    "recall_memory": "only reads Tuxly's own memory",
    "add_note": "only writes Tuxly's own memory",
    "set_preference": "only writes Tuxly's own memory",
    "list_folder": "only uses Python",
    "read_config_file": "only uses Python",
    "read_project": "only uses Python, and never runs anything from the folder",
    "find_alternative": "only reads its own list",
}
# The list allows no options for these, so there is nothing that could be missing.
NO_OPTIONS = ("lscpu", "lsmem", "uptime", "which")


def _filled_in(command: AllowedCommand, usage: str) -> list[list[str]]:
    """Turn "-p <priority>" into real arguments, once for each value that must be tried."""
    names = PLACEHOLDER.findall(usage)
    choices = [name for name in names if name in CHOICES]
    if not choices:
        return [PLACEHOLDER.sub(lambda match: EXAMPLES[match[1]], usage).split()]
    [name] = choices
    return [usage.replace(f"<{name}>", value).split() for value in _choices(name)]


def _allowed_arguments(command: AllowedCommand) -> list[list[str]]:
    """Every form, alone and with each of the options."""
    options = [words for option in command.options for words in _filled_in(command, option)]
    return [
        [*form, *option]
        for usage in command.forms
        for form in _filled_in(command, usage)
        for option in ([], *options)
    ]


def _run_allowed(command: AllowedCommand) -> None:
    for arguments in _allowed_arguments(command):
        result = run_tool("run_readonly", {"command": command.name, "arguments": arguments})
        # Only says that Tuxly allowed it. How the command went is checked from what `ran` saw.
        assert not result.is_error, result.text


@pytest.mark.parametrize("name", ALLOWLIST)
def test_every_allowed_command_works(name, ran, distribution):
    _run_allowed(ALLOWLIST[name])
    missing = {command.argv[0] for command in ran if command.output == NOT_INSTALLED}
    assert missing == ({name} & OTHER_FAMILY[distribution])


def _run_tool(name: str, monkeypatch) -> list[str]:
    # Otherwise the settings of the displays are not even asked for.
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    if name == "disk_usage":
        # Makes the tool ask for Btrfs's own report, although there is no Btrfs here.
        monkeypatch.setattr(disk_usage, "_btrfs_mounts", lambda found: ["/"])
        run_real = disk_usage.run_command

        def with_btrfs(argv, *args, **kwargs):
            found = run_real(argv, *args, **kwargs)
            return type(found)(stdout="{}") if argv[0] == "findmnt" else found

        monkeypatch.setattr(disk_usage, "run_command", with_btrfs)
    results = [run_tool(name, arguments) for arguments in CASES[name]]
    assert not [result.text for result in results if result.is_error]
    return [result.text for result in results]


@pytest.mark.parametrize("name", CASES)
def test_every_read_only_tool_works(name, ran, monkeypatch):
    _run_tool(name, monkeypatch)
    assert NOT_INSTALLED not in {command.output for command in ran}


def _choices(name: str) -> list[str]:
    [pattern] = {command.values[name] for command in ALLOWLIST.values()}
    # The last choice for a priority is a pattern, [0-7].
    return pattern.replace("[0-7]", "3").split("|")


def test_the_choices_are_known(recorder, distribution):
    states = run_command(["systemctl", "--state=help"]).stdout.split()
    assert "active" in states and "tuxly-gone" not in states
    assert set(_choices("unit_state")) <= set(states)
    types = run_command(["systemctl", "--type=help"]).stdout.split()
    assert set(_choices("unit_type")) <= set(types)
    # The other tests try each of these, so it is enough that a wrong one would be noticed.
    run_command(["journalctl", "--no-pager", "--priority=tuxly-gone"])
    assert problem(recorder.ran[-1], distribution)


def _parts(report: str) -> dict[str, str]:
    """Split a tool's report into its sections."""
    return dict(part.split("\n", 1) for part in re.split(r"^## ", report, flags=re.M)[1:])


def test_the_output_is_understood(ran, monkeypatch, own_folders):
    """Commands can work and still print something that Tuxly can't read."""
    overview = _parts(run_tool("system_overview", {}).text)
    assert re.search(r"^CPU\(s\): +\d", overview["CPU"], re.M)
    assert re.search(r"^Mem: +\d", overview["Memory"], re.M)

    profile = _parts(run_tool("machine_profile", {"refresh": True}).text)
    assert re.match(r"\d", profile["Memory that Linux can use"])

    network = _parts(run_tool("network_status", {}).text)
    wifi, devices = list(network.values())[:2]
    assert wifi.split()[:4] == ["WIFI-HW", "WIFI", "STATE", "CONNECTIVITY"]
    assert re.search(r"^lo +loopback", devices, re.M)

    info = system_info()
    assert info["cpu"]["threads"] > 0
    assert info["memory"]["total_bytes"] > info["memory"]["used_bytes"] > 0
    assert "/" in [filesystem["mount_point"] for filesystem in info["filesystems"]]

    (own_folders / "folder").mkdir()
    (own_folders / "folder" / "big file").write_bytes(b"x" * 12 * 1024 * 1024)
    files = run_tool("largest_files", {"path": "home", "min_size_mb": 10}).text
    assert re.search(r"12\.0 MiB  ~/folder/big file$", files, re.M)
    folders = run_tool("largest_folders", {"path": "home"}).text
    assert re.search(r"12\.0 MiB  ~/folder$", folders, re.M)


def test_the_log_is_really_read(ran):
    """scripts/distro-tests.sh writes this warning, and a less important message."""
    log = run_tool("recent_logs", {}).text
    assert "a warning from distro-tests" in log
    assert "a note from distro-tests" not in log
    log = run_tool("run_readonly", {"command": "journalctl", "arguments": ["-b", "0"]}).text
    assert "a note from distro-tests" in log


# Proof that the tests above would notice a missing option


def _spoiled(word: str) -> str:
    """The same word as if this distribution had never heard of it."""
    if word.startswith("-"):
        _, equals, value = word.partition("=")
        return f"--tuxly-gone{equals}{value}"
    # One column of several, as in `lsblk -o NAME,SIZE`.
    return ",".join([*word.split(",")[:-1], "tuxly-gone"])


def _breakable(ran: list[Ran], literal: set[str]) -> list[tuple[Ran, int]]:
    """Every option, list of columns and literal word in these commands, each only once."""
    found = {}
    for command in ran:
        words = [word for word in command.argv if not word.startswith("-")]
        for index, word in enumerate(command.argv[1:], start=1):
            is_option = word.startswith("-") and not word[1:].isdigit()
            if command.output != NOT_INSTALLED and (is_option or "," in word or word in literal):
                # Other values of the same option make no difference here.
                found.setdefault((*words, word.partition("=")[0]), (command, index))
    return list(found.values())


def _is_noticed(command: Ran, index: int, recorder, distribution: str) -> bool:
    """Break one word of this command. Would the tests above fail?"""
    name, word = command.argv[0], command.argv[index]
    broken = [*command.argv[:index], _spoiled(word), *command.argv[index + 1 :]]
    run_command(broken, 3, user_path=True)
    if problem(recorder.ran[-1], distribution) or (name, word) in UNCHECKED:
        return True
    if name not in HELP:
        return False
    return bool(re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", run_command(HELP[name]).stdout))


def _unnoticed(breakable: list[tuple[Ran, int]], recorder, distribution: str) -> list[str]:
    return [
        f"{command.argv[index]} in `{command}`"
        for command, index in breakable
        if not _is_noticed(command, index, recorder, distribution)
    ]


@pytest.mark.parametrize("name", [name for name in ALLOWLIST if name not in NO_OPTIONS])
def test_a_missing_option_of_an_allowed_command_is_noticed(name, recorder, distribution):
    command = ALLOWLIST[name]
    _run_allowed(command)
    literal = {
        word
        for usage in (*command.forms, *command.options, *command.before)
        for word in usage.split()
        if "<" not in word
    }
    breakable = _breakable(recorder.ran, literal)
    assert bool(breakable) == (name not in OTHER_FAMILY[distribution])
    assert _unnoticed(breakable, recorder, distribution) == []


@pytest.mark.parametrize("name", CASES)
def test_a_missing_option_of_a_tool_is_noticed(name, recorder, distribution, monkeypatch):
    _run_tool(name, monkeypatch)
    breakable = _breakable(recorder.ran, set())
    assert breakable
    assert _unnoticed(breakable, recorder, distribution) == []


def test_a_missing_program_is_noticed(recorder, distribution):
    run_command(["tuxly-no-such-program"])
    assert "Add its package" in problem(recorder.ran[0], distribution)
