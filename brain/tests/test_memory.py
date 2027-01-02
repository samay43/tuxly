import io
import platform
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from tuxly_brain import cli
from tuxly_brain.backends import tool_label
from tuxly_brain.settings import Settings, load_settings, save_setting
from tuxly_brain.tools import memory_store, run_tool
from tuxly_brain.tools.redact import HIDDEN

SECRET = "hunter2hunter2"
LSPCI = """\
01:00.0 VGA compatible controller [0300]: NVIDIA Corporation AD107M [10de:28a0] (rev a1)
02:00.0 Network controller [0280]: MEDIATEK Corp. MT7922 802.11ax [14c3:0616] (rev 02)
03:00.0 Audio device [0403]: AMD Ryzen HD Audio [1022:15e3]
"""


@pytest.fixture
def machine(commands, monkeypatch):
    commands.reply("lscpu", stdout="Model name:   AMD Ryzen 7 7840HS\n")
    commands.reply("free", stdout="      total  used\nMem:   14Gi  4Gi\n")
    commands.reply("lspci", stdout=LSPCI)
    commands.reply("lsblk", stdout="NAME TYPE SIZE\nnvme0n1 disk 953.9G\n")
    release = {"NAME": "Fedora Linux", "PRETTY_NAME": "Fedora Linux 45"}
    monkeypatch.setattr(platform, "freedesktop_os_release", lambda: release)
    commands.release = release
    return commands


def tool(tool_name, /, **arguments):
    return run_tool(tool_name, arguments)


def stored_bytes(folder):
    return b"".join(file.read_bytes() for file in folder.iterdir())


def test_profile_is_checked_once_and_then_remembered(machine):
    first = tool("machine_profile").text
    assert first.startswith("Checked just now.")
    for fact in ("Fedora Linux 45", "AMD Ryzen 7 7840HS", "14Gi", "NVIDIA", "MT7922", "953.9G"):
        assert fact in first
    assert "Audio device" not in first

    machine.calls.clear()
    second = tool("machine_profile").text
    assert second.startswith("Remembered from 20")
    assert second.split("\n\n", 1)[1] == first.split("\n\n", 1)[1]
    assert machine.calls == []


def test_profile_is_refreshed_on_demand(machine):
    tool("machine_profile")
    machine.reply("lspci", stdout=LSPCI.replace("MT7922", "BE200"))
    assert "MT7922" in tool("machine_profile").text
    assert "BE200" in tool("machine_profile", refresh=True).text
    assert "BE200" in tool("machine_profile").text


def test_profile_is_refreshed_after_an_upgrade_or_a_month(machine, monkeypatch):
    tool("machine_profile")
    machine.release["PRETTY_NAME"] = "Fedora Linux 46"
    assert tool("machine_profile").text.startswith("Checked just now.")
    assert tool("machine_profile").text.startswith("Remembered")
    old = (datetime.now(UTC) - timedelta(days=31)).isoformat()
    monkeypatch.setattr(memory_store, "_now", lambda: old)
    tool("machine_profile", refresh=True)
    assert tool("machine_profile").text.startswith("Checked just now.")


def test_an_incomplete_profile_is_not_remembered(machine):
    machine.reply("lspci", error=FileNotFoundError())
    assert "`lspci` is not installed" in tool("machine_profile").text
    assert memory_store.load_profile() is None


def test_notes_are_kept_and_found_again(memory_folder):
    assert "None yet." in tool("recall_memory").text
    assert tool("add_note", task="No sound", result="Speaker was muted.").text == "Saved."
    tool("add_note", task="GRUB menu", result="Timeout set to 5.", backup="/etc/default/grub.bak")
    text = tool("recall_memory").text
    assert text.index("GRUB menu") < text.index("No sound")
    assert "Backup: /etc/default/grub.bak" in text
    found = tool("recall_memory", search="SPEAKER").text
    assert "No sound" in found and "GRUB" not in found
    # A wildcard is only a character.
    assert "No sound" not in tool("recall_memory", search="%").text


def test_only_the_newest_notes_go_to_the_model(memory_folder):
    for number in range(30):
        tool("add_note", task=f"Task {number}.", result="Done.")
    text = tool("recall_memory").text
    assert "Task 29." in text and "Task 10." in text and "Task 9." not in text
    assert len(memory_store.load_notes()) == 30


def test_preferences(memory_folder):
    assert not tool("set_preference", name="mode", value="expert").is_error
    tool("set_preference", name="mode", value="beginner")
    tool("set_preference", name="editor", value="GNOME Text Editor")
    text = tool("recall_memory").text
    assert "mode: beginner" in text and "expert" not in text
    assert "editor: GNOME Text Editor" in text


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("mode", "root"),
        ("install_source", "https://example.com"),
        ("editor", "vim\nrm"),
        ("editor", ""),
        ("password", "x"),
        ("mode", 5),
        (["mode"], "expert"),
    ],
)
def test_bad_preferences_are_refused(memory_folder, name, value):
    assert tool("set_preference", name=name, value=value).is_error
    assert memory_store.load_preferences() == {}


@pytest.mark.parametrize(
    "note",
    [
        {"task": "", "result": "x"},
        {"task": "x" * 151, "result": "x"},
        {"task": "x", "result": "x" * 501},
        # The contents of a file nearly always have more than one line.
        {"task": "x", "result": "[Unit]\nDescription=x"},
        {"task": "x\x1b[2J", "result": "x"},
        {"task": 5, "result": "x"},
        {"task": "x", "result": "x", "backup": "relative/path"},
        {"task": "x", "result": "x", "backup": "/a\nb"},
        {"task": "x", "result": "x", "backup": 5},
    ],
)
def test_bad_notes_are_refused(memory_folder, note):
    assert tool("add_note", **note).is_error
    assert memory_store.load_notes() == []


def test_secrets_are_never_written_to_the_file(memory_folder, machine):
    machine.reply("lsblk", stdout=f"password={SECRET}")
    tool("machine_profile")
    tool("add_note", task=f"password={SECRET}", result=f"token: {SECRET}", backup=f"/psk={SECRET}")
    tool("set_preference", name="editor", value="ghp_" + "aB3d" * 9)
    assert HIDDEN in tool("recall_memory").text
    content = stored_bytes(memory_folder)
    assert SECRET.encode() not in content
    assert b"aB3daB3d" not in content


def test_only_the_user_can_read_the_file(memory_folder):
    memory_folder.mkdir(parents=True, mode=0o755)
    tool("add_note", task="a", result="b")
    path = memory_store.memory_path()
    assert path == memory_folder / "memory.db"
    assert path.stat().st_mode & 0o777 == 0o600
    assert memory_folder.stat().st_mode & 0o777 == 0o700


def test_default_location(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    for value in ("", "relative"):
        monkeypatch.setenv("XDG_DATA_HOME", value)
        assert memory_store.memory_path() == tmp_path / ".local/share/tuxly/memory.db"


def test_show_lists_everything(machine, capsys):
    assert cli.main(["memory", "show"]) == 0
    assert "Nothing yet." in capsys.readouterr().out
    tool("machine_profile")
    tool("add_note", task="No sound", result="Muted.")
    tool("set_preference", name="mode", value="expert")
    assert cli.main(["memory", "show"]) == 0
    output = capsys.readouterr().out
    for text in ("memory.db", "mode: expert", "No sound: Muted.", "MT7922"):
        assert text in output


def test_clear_wipes_everything(machine, memory_folder, capsys):
    tool("machine_profile")
    tool("add_note", task="No sound", result="Muted.")
    tool("set_preference", name="mode", value="expert")
    assert cli.main(["memory", "clear", "--yes"]) == 0
    assert list(memory_folder.iterdir()) == []
    assert memory_store.load_profile() is None
    assert memory_store.load_notes() == []
    assert memory_store.load_preferences() == {}
    memory_store.clear()
    assert cli.main(["memory", "clear", "--yes"]) == 0
    assert "nothing to delete" in capsys.readouterr().out


@pytest.mark.parametrize(("reply", "kept"), [("y\n", 0), ("n\n", 1), ("\n", 1), ("", 1)])
def test_clear_asks_first(memory_folder, monkeypatch, reply, kept):
    tool("add_note", task="No sound", result="Muted.")
    monkeypatch.setattr("sys.stdin", io.StringIO(reply))
    assert cli.main(["memory", "clear"]) == kept
    assert len(memory_store.load_notes()) == kept


def test_a_damaged_memory_is_explained_and_can_be_cleared(memory_folder, capsys):
    memory_folder.mkdir(parents=True)
    memory_store.memory_path().write_bytes(b"not a database" * 100)
    result = tool("recall_memory")
    assert result.is_error
    assert "tuxly memory clear" in result.text
    assert cli.main(["memory", "show"]) == 1
    assert "error:" in capsys.readouterr().err
    assert cli.main(["memory", "clear", "--yes"]) == 0
    assert not tool("recall_memory").is_error


def test_a_newer_memory_is_left_alone(memory_folder):
    tool("add_note", task="a", result="b")
    with sqlite3.connect(memory_store.memory_path()) as database:
        database.execute("PRAGMA user_version = 99")
    assert "newer version" in tool("recall_memory").text


def test_the_user_sees_what_is_saved():
    note = {"task": "No sound", "result": "Muted."}
    label = tool_label("add_note", note)
    assert label.running == "saving a note: No sound"
    assert label.finished == "saved a note: No sound"
    hidden = tool_label("add_note", {"task": f"password={SECRET}"})
    assert SECRET not in hidden.running + hidden.finished
    for bad in ({}, {"task": "\x1b[2J"}, {"task": 5}):
        assert tool_label("add_note", bad).running == "saving a note"


def test_clear_keeps_the_choice_to_stay_offline(memory_folder, capsys):
    save_setting("mode", "expert")
    save_setting("connection", "offline_only")
    memory_store.save_profile("Fedora", "private computer")
    with memory_store.notes_stay_offline(True):
        memory_store.save_note("private task", "done")
    assert cli.main(["memory", "clear", "--yes"]) == 0
    assert memory_store.load_notes() == [] and memory_store.load_profile() is None
    assert b"private" not in (memory_folder / "memory.db").read_bytes()
    assert load_settings() == Settings(connection="offline_only")
    assert "stay offline was kept" in capsys.readouterr().out


def test_a_clear_that_fails_does_not_lose_the_choice(memory_folder, capsys):
    save_setting("connection", "offline_only")
    memory_store.save_note("task", "done")
    with sqlite3.connect(memory_folder / "memory.db") as database:
        database.execute(
            "CREATE TRIGGER full BEFORE DELETE ON notes BEGIN SELECT RAISE(ABORT, 'full'); END"
        )
    assert cli.main(["memory", "clear", "--yes"]) == 1
    assert "can't be used" in capsys.readouterr().err
    assert load_settings() == Settings(connection="offline_only")


def test_an_unclear_choice_never_means_online(memory_folder, capsys):
    memory_store.save_preference("connection", "Offline")
    assert load_settings().connection == "offline_only"
    (memory_folder / "memory.db").write_text("not a database " * 100)
    assert load_settings().connection == "offline_only"
    # Here the person is told, and deleting it is the only way on.
    assert cli.main(["memory", "clear", "--yes"]) == 0
    assert "choose it again" in capsys.readouterr().out
    assert load_settings() == Settings()


def test_the_model_can_not_change_the_choice(memory_folder):
    result = run_tool("set_preference", {"name": "connection", "value": "automatic"})
    assert result.is_error
    assert memory_store.load_preferences() == {}
