import subprocess

import pytest

from tuxly_brain.tools import TOOLS, ChangeTool, root_helper, run_tool
from tuxly_brain.tools.base import NothingDone
from tuxly_brain.tools.runner import MAX_OUTPUT_CHARS, run_command, truncate

REQUIRED = {
    "largest_folders": {"path": "home"},
    "largest_files": {"path": "home"},
    "run_readonly": {"command": "uptime"},
    "hardware_status": {"area": "drivers"},
    "maintenance_check": {"area": "cleanup"},
}

# The others use Tuxly's own memory, files or the web, and have their own tests. So do the ones that
# make changes.
OTHERS = {
    "recall_memory",
    "add_note",
    "set_preference",
    "list_folder",
    "read_config_file",
    "find_software",
    "find_alternative",
    "read_project",
}
COMMAND_TOOLS = sorted(
    name for name, tool in TOOLS.items() if name not in OTHERS and not isinstance(tool, ChangeTool)
)
USES = [(name, REQUIRED.get(name, {})) for name in COMMAND_TOOLS]
USES += [("hardware_status", {"area": area}) for area in ("sound", "display", "bluetooth")]
USES += [("maintenance_check", {"area": "updates"})]


# Put together here, so that no scanner takes it for a real one.
MADE_UP = "-".join(["made", "up", "0123456789abcdef"])


@pytest.fixture
def secrets(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.setenv(name, MADE_UP)
    monkeypatch.setenv("LANGUAGE", "de")


@pytest.mark.parametrize("user_path", [False, True])
def test_no_command_gets_the_keys_of_the_online_model(secrets, user_path, monkeypatch, tmp_path):
    # A real program, because what it gets is what counts.
    (tmp_path / "uptime").write_text("#!/bin/sh\n/usr/bin/env\n")
    (tmp_path / "uptime").chmod(0o700)
    monkeypatch.setattr("tuxly_brain.tools.runner.SEARCH_PATH", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    result = run_command(["uptime"], user_path=user_path)
    assert "LANGUAGE=de" in result.stdout
    assert MADE_UP not in result.stdout


def test_the_user_s_settings_start_no_pager_and_download_nothing(commands, monkeypatch):
    for name, value in {"PAGER": "less", "RUSTUP_AUTO_INSTALL": "1", "GOTOOLCHAIN": "auto"}.items():
        monkeypatch.setenv(name, value)
    run_command(["nmcli", "radio"])
    env = commands.calls[0][1]["env"]
    assert (env["PAGER"], env["RUSTUP_AUTO_INSTALL"], env["GOTOOLCHAIN"]) == ("", "0", "local")


def test_the_root_helper_does_not_get_them_either(secrets, monkeypatch, tmp_path):
    program = tmp_path / "pkexec"
    program.write_text(f"#!/bin/sh\ncat > /dev/null\nenv > {tmp_path}/seen\nexit 126\n")
    program.chmod(0o700)
    monkeypatch.setattr(root_helper, "PKEXEC", str(program))
    monkeypatch.setattr(root_helper, "HELPER", str(program))
    with pytest.raises(NothingDone, match="password window"):
        root_helper.ask_helper("nothing")
    seen = (tmp_path / "seen").read_text()
    assert "LANGUAGE=de" in seen
    assert MADE_UP not in seen


def test_command_missing(commands):
    result = run_command(["nmcli", "radio"])
    assert result.stdout == ""
    assert "`nmcli` is not installed" in result.note


def test_timeout(commands):
    commands.reply("uptime", error=subprocess.TimeoutExpired("uptime", 10))
    assert "no answer within" in run_command(["uptime"]).note


def test_timeout_keeps_what_was_printed(commands):
    commands.reply("lspci", error=subprocess.TimeoutExpired("lspci", 60, output=b"4\t/var\xff"))
    result = run_command(["lspci"], timeout=60)
    assert result.stdout == "4\t/var\ufffd"
    assert "stopped after 60 seconds, so this is incomplete" in result.note
    assert commands.calls[0][1]["timeout"] == 60


def test_not_permitted(commands):
    commands.reply("uptime", error=PermissionError())
    assert "Not permitted" in run_command(["uptime"]).note


def test_failure_keeps_partial_output(commands):
    commands.reply(
        "uptime", stdout="/dev/sda1 50%\n", stderr="df: /mnt: Permission denied\n", code=1
    )
    result = run_command(["uptime"])
    assert result.stdout == "/dev/sda1 50%"
    assert "exited with code 1" in result.note
    assert "/mnt: Permission denied" in result.note


def test_truncate_keeps_the_requested_end():
    text = "START" + "x" * MAX_OUTPUT_CHARS + "END"
    assert truncate(text).startswith("START") and "END" not in truncate(text)
    assert truncate(text, keep_end=True).endswith("END")
    assert "START" not in truncate(text, keep_end=True)
    assert truncate("short") == "short"


@pytest.mark.parametrize(("name", "arguments"), USES)
def test_every_command_is_locked_down(commands, name, arguments):
    run_tool(name, arguments)
    assert commands.calls
    for argv, options in commands.calls:
        assert isinstance(argv, list)
        assert not options.get("shell")
        assert options["timeout"] > 0
        assert options["stdin"] == subprocess.DEVNULL


@pytest.mark.parametrize(("name", "arguments"), USES)
def test_tools_survive_missing_commands(commands, name, arguments):
    result = run_tool(name, arguments)
    assert not result.is_error
    assert "is not installed" in result.text


@pytest.mark.parametrize(("name", "arguments"), USES)
def test_tools_survive_timeouts(commands, name, arguments):
    commands.reply(error=subprocess.TimeoutExpired("any", 10))
    result = run_tool(name, arguments)
    assert not result.is_error
    assert "no answer within" in result.text
