"""Undoing the change of a config file, from the activity log to the file and back."""

import asyncio
import json
import os
import sqlite3
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_plans import (
    ALIAS,
    FOLDER,
    GRUB,
    LAST,
    User,
    carry_out,
    grub,  # noqa: F401
    grub_edit,
    system,  # noqa: F401
)

from tuxly_brain import activity, cli, server, terminal
from tuxly_brain.backends import Backend, Done
from tuxly_brain.backends.base import Notice
from tuxly_brain.tools import activity_log, config_files, memory_store, use_tool
from tuxly_brain.tools.activity_log import load, log_path
from tuxly_brain.tools.undo import undo

OLD, NEW = "size=1\ncolor=red\n", "size=1\ncolor=blue\n"
PRIVATE_LINE = "the-old-private-line"


@pytest.fixture
def file(home):
    file = home / ".config" / "app" / "settings.conf"
    file.parent.mkdir(parents=True)
    file.write_text(OLD)
    file.chmod(0o640)
    return file


def edit(old="color=red", new="color=blue", path="~/.config/app/settings.conf", user=None):
    arguments = {"path": path, "old_text": old, "new_text": new, "reason": "You asked for it."}
    user = user or User()
    result = asyncio.run(use_tool("edit_config_file", arguments, user.approve))
    assert not result.is_error, result.text
    return user.shown[-1]


def newest():
    return load()[0]


def undo_newest(user=None, entry=None):
    user = user or User()
    result = asyncio.run(undo((entry or newest().entry).id, user.approve, user.report))
    return result, user


def after_yes(do):
    """A user who says yes, and before whose yes something else happens."""

    class Meanwhile(User):
        async def approve(self, asked):
            await super().approve(asked)
            do()
            return True

    return Meanwhile()


# What comes back


def test_a_file_is_exactly_as_it_was(file):
    os.setxattr(file, "user.label", b"old")
    edit()
    file.chmod(0o666)
    os.setxattr(file, "user.label", b"new")
    result, user = undo_newest()
    assert not result.is_error, result.text
    assert file.read_text() == OLD
    assert file.stat().st_mode & 0o7777 == 0o640
    assert os.getxattr(file, "user.label") == b"old"
    [change] = user.shown
    assert change.command == "restore ~/.config/app/settings.conf" and change.risk == "medium"
    assert "-color=blue" in change.details and "+color=red" in change.details
    assert "Careful" not in change.explanation
    # It is an entry of its own, which can be undone too.
    assert (newest().entry.tool, newest().state) == ("undo", "done")
    result, _ = undo_newest()
    assert file.read_text() == NEW
    assert [path.name for path in file.parent.iterdir()] == ["settings.conf"]


def test_the_group_of_a_file_stays(file, monkeypatch):
    """A user can only give a file to a group they are in, so the calls are only recorded."""
    owners = []
    monkeypatch.setattr(config_files.os, "chown", lambda path, *owner: owners.append(owner))
    real = Path.stat

    def stat(path, **options):
        status = real(path, **options)
        if path.name != "settings.conf":
            return status
        return SimpleNamespace(st_uid=status.st_uid, st_gid=4242, st_mode=status.st_mode)

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(Path, "is_file", lambda path: True)
    edit()
    undo_newest()
    # The backup and the new file, for the edit and for the undo.
    assert owners == [(os.getuid(), 4242)] * 4


def test_a_file_that_was_new_is_removed(home):
    edit("", "alias ll='ls -l'", "~/.bashrc")
    result, user = undo_newest()
    assert not result.is_error and not (home / ".bashrc").exists()
    assert user.shown[0].command == "remove ~/.bashrc"
    assert "wasn't there before" in user.shown[0].explanation
    undo_newest()
    assert (home / ".bashrc").read_text() == "alias ll='ls -l'\n"


def test_a_file_that_is_gone_by_now_comes_back(file):
    edit()
    file.unlink()
    result, user = undo_newest()
    assert not result.is_error and file.read_text() == OLD
    assert file.stat().st_mode & 0o7777 == 0o640
    assert user.shown[0].risk == "high"


def test_a_step_of_a_plan_can_be_undone(system, home):  # noqa: F811
    (home / ".bashrc").write_text("old\n")
    carry_out(FOLDER, ALIAS)
    folder, alias = newest().steps
    assert (folder.entry.can_undo, alias.entry.can_undo) == (False, True)
    result, _ = undo_newest(entry=alias.entry)
    assert not result.is_error and (home / ".bashrc").read_text() == "old\n"


# What must not happen


def test_it_warns_before_later_changes_are_lost(file):
    edit()
    file.write_text(f"{NEW}mine=1\n")
    nobody = User("restore")
    result, _ = undo_newest(nobody)
    assert result.is_error and file.read_text() == f"{NEW}mine=1\n"
    [change] = nobody.shown
    assert change.risk == "high" and change.explanation.startswith("Careful: ")
    assert "-mine=1" in change.details


def test_a_change_while_asking_is_never_overwritten(file):
    edit()
    result, _ = undo_newest(after_yes(lambda: file.write_text("mine\n")))
    assert result.is_error and "has changed" in result.text
    assert file.read_text() == "mine\n"
    assert newest().entry.nothing_done and not newest().entry.can_undo


def test_a_file_that_appears_while_asking_is_never_overwritten(home):
    edit("", "alias ll='ls -l'", "~/.bashrc")
    (home / ".bashrc").unlink()
    result, user = undo_newest()
    assert result.is_error and "already as it was" in result.text and user.shown == []
    user = after_yes(lambda: (home / ".bashrc").write_text("mine\n"))
    arguments = {"path": "~/.bashrc", "new_text": "x", "reason": "x"}
    result = asyncio.run(use_tool("edit_config_file", arguments, user.approve))
    assert result.is_error and (home / ".bashrc").read_text() == "mine\n"


def test_too_many_later_changes_are_not_hidden(file):
    edit()
    file.write_text("line\n" * 500)
    result, user = undo_newest()
    assert result.is_error and "by hand" in result.text and user.shown == []


@pytest.mark.parametrize("gone", [True, False])
def test_a_copy_that_was_changed_is_not_restored(file, gone):
    edit()
    copy = Path(newest().entry.old_version)
    copy.unlink() if gone else copy.write_text("something else\n")
    result, user = undo_newest()
    assert result.is_error and "gone or was changed" in result.text
    assert user.shown == [] and file.read_text() == NEW


def test_a_restore_that_fails_changes_nothing(file, monkeypatch):
    edit()

    def full_disk(source, target):
        raise OSError("No space left on device")

    monkeypatch.setattr(config_files.os, "replace", full_disk)
    result, _ = undo_newest()
    assert result.is_error and "was not changed: No space left" in result.text
    assert file.read_text() == NEW
    assert [path.name for path in file.parent.iterdir()] == ["settings.conf"]
    assert newest().state == "failed" and newest().entry.nothing_done


def test_a_restore_that_did_not_work_is_not_called_done(file, monkeypatch):
    edit()
    monkeypatch.setattr(config_files, "_write_own", lambda *arguments: None)
    result, _ = undo_newest()
    assert result.is_error and "still not as it was" in result.text
    assert newest().entry.confirmed is False


def test_nothing_to_undo(file):
    edit()
    first = newest().entry
    undo_newest()
    result, user = undo_newest(entry=first)
    assert result.is_error and "already as it was" in result.text and user.shown == []


def test_only_changes_of_files_and_only_for_a_while(file, system, monkeypatch):  # noqa: F811
    edit()
    entry = newest().entry
    now = datetime.now(UTC)
    for days, offered in ((89, True), (91, False)):
        ended = (now - timedelta(days=days)).isoformat(timespec="seconds")
        assert replace(entry, ended_at=ended).can_undo is offered
    monkeypatch.setattr(activity_log, "OFFER_UNDO", timedelta(0))
    for entry_id in (entry.id, "unknown"):
        result = asyncio.run(undo(entry_id, User().approve))
        assert result.is_error and "can't undo this" in result.text
    assert file.read_text() == NEW


# Files of the system


def test_a_file_of_the_system_is_restored_by_the_helper(grub):  # noqa: F811
    grub.file.chmod(0o604)
    edit("GRUB_TIMEOUT=5", "GRUB_TIMEOUT=1", str(grub.file))
    grub.events.clear()
    grub.file.chmod(0o644)
    result, user = undo_newest()
    assert not result.is_error, result.text
    assert grub.file.read_text() == GRUB and grub.file.stat().st_mode & 0o777 == 0o604
    assert user.shown[0].needs_root and "rebuild the boot menu" in user.shown[0].command
    assert grub.events == ["backup", "restore_file", "rebuild_boot_menu", "grub2-mkconfig"]
    undo_newest()
    assert "GRUB_TIMEOUT=1" in grub.file.read_text()


def test_a_changed_copy_never_reaches_a_file_of_the_system(grub):  # noqa: F811
    """Another program of the user can change Tuxly's copy, and even the log that has its hash."""
    edit("GRUB_TIMEOUT=5", "GRUB_TIMEOUT=1", str(grub.file))
    changed = grub.file.read_text()
    saved = json.loads(newest().entry.saved_file)
    evil = b"GRUB_TIMEOUT=0\n"
    Path(saved["copy"]).write_bytes(evil)
    result, _ = undo_newest()
    assert result.is_error and f"/var/backups/tuxly/{saved['root_undo']}" in result.text

    saved["old_sha256"] = config_files._sha256(evil)
    with sqlite3.connect(log_path()) as database:
        database.execute("UPDATE entries SET saved_file = ?", (json.dumps(saved),))
    grub.events.clear()
    result, user = undo_newest()
    assert "+GRUB_TIMEOUT=0" in user.shown[0].details
    assert result.is_error and "not the one that was shown" in result.text
    assert grub.events == ["backup", "restore_file"] and grub.file.read_text() == changed


def test_an_edit_can_be_undone_when_only_the_boot_menu_failed(grub, system):  # noqa: F811
    system.failing.append("grub2-mkconfig")
    carry_out(grub_edit(grub), LAST)
    system.failing.clear()
    [step, _] = newest().steps
    assert step.state == "failed" and step.entry.can_undo
    result, _ = undo_newest(entry=step.entry)
    assert not result.is_error and grub.file.read_text() == GRUB


# The copies


def test_the_copies_are_private_and_their_content_is_nowhere_else(file, tmp_path):
    file.write_text(f"{OLD}{PRIVATE_LINE}\n")
    file.chmod(0o644)
    edit(PRIVATE_LINE, "other")
    undo_newest()
    folders = list(config_files.backups_folder().iterdir())
    assert len(folders) == 2
    for folder in (config_files.backups_folder(), *folders):
        assert folder.stat().st_mode & 0o777 == 0o700
    for folder in folders:
        assert (folder / "settings.conf").stat().st_mode & 0o777 == 0o600
    for log in log_path().parent.glob("activity.db*"):
        assert PRIVATE_LINE.encode() not in log.read_bytes()
    assert PRIVATE_LINE not in activity.export_text(load())
    assert all(PRIVATE_LINE not in note.result for note in memory_store.load_notes())
    # Neither are the hashes, which could confirm a guess.
    sent = json.dumps(activity._as_json(newest()))
    assert "sha256" not in sent and '"can_undo": true' in sent


def test_old_copies_are_deleted_after_a_while(file):
    day = 24 * 60 * 60
    edit()
    edit("color=blue", "color=red")
    offered, old = (Path(entry.entry.old_version).parent for entry in load())
    mine = config_files.backups_folder() / "mine"
    mine.mkdir()
    for folder, days in ((offered, 91), (old, 101), (mine, 1000)):
        os.utime(folder, times=(time.time() - days * day,) * 2)
    edit()
    left = set(config_files.backups_folder().iterdir())
    assert offered in left and mine in left and old not in left and len(left) == 3


# Before the decision, and in the log


def test_each_card_says_how_to_undo_it(file, system, home):  # noqa: F811
    change = edit()
    assert change.undo == config_files.UNDO == newest().entry.undo
    user = User()
    asyncio.run(use_tool("create_folder", {"path": "~/dev", "reason": "x"}, user.approve))
    assert user.shown[0].undo.startswith("delete the folder ~/dev")
    assert "delete the folder ~/dev" in newest().undo
    assert "To undo:      delete the folder ~/dev" in terminal.describe(user.shown[0])


def test_a_log_from_before_gets_the_new_column(file, monkeypatch):
    with monkeypatch.context() as before:
        before.setattr(activity_log, "MIGRATIONS", activity_log.MIGRATIONS[:1])
        with activity_log._open() as database:
            names = [name for name in activity_log.COLUMNS if name != "saved_file"]
            entry = activity_log.Entry("edit_config_file", status="done", command="write a")
            values = [getattr(entry, name) for name in names]
            marks = ", ".join("?" * len(names))
            database.execute(f"INSERT INTO entries ({', '.join(names)}) VALUES ({marks})", values)
    assert newest().entry.command == "write a" and not newest().entry.can_undo
    edit()
    assert newest().entry.can_undo


# In the window


class Slow(Backend):
    """Answers only when the test says so."""

    def __init__(self):
        self.go_on = threading.Event()
        self.prompts = []

    async def _events(self, request):
        self.prompts.append(request.prompt)
        await asyncio.to_thread(self.go_on.wait, 5)
        yield Done("Finished.")


@pytest.fixture
def backend():
    return Slow()


@pytest.fixture
def client(backend, home):
    with TestClient(server.create_app(backend, "test-token")) as client:
        yield client


def connect(client):
    return client.websocket_connect("/chat?token=test-token")


def ask_to_undo(websocket, entry_id, chat="a"):
    websocket.send_json(
        {"type": "ask", "question": "Undo this change", "chat": chat, "undo": entry_id}
    )


def test_undo_in_the_window(client, backend, file):
    edit()
    # No model is asked, so this needs no internet and costs nothing.
    backend.notice = Notice("It costs money", ())
    with connect(client) as websocket:
        ask_to_undo(websocket, newest().entry.id)
        assert websocket.receive_json() == {"type": "saved"}
        request = websocket.receive_json()
        assert request["type"] == "approval" and request["undo"] == config_files.UNDO
        assert file.read_text() == NEW
        websocket.send_json({"type": "decision", "id": request["id"], "approved": True})
        events = [websocket.receive_json() for _ in range(4)]
    kinds = ["approval_end", "approval_result", "text", "done"]
    assert [event["type"] for event in events] == kinds
    assert file.read_text() == OLD and backend.prompts == []
    backend.notice = None
    backend.go_on.set()
    with connect(client) as websocket:
        websocket.send_json({"type": "ask", "question": "And now?", "chat": "a"})
        while websocket.receive_json()["type"] != "done":
            pass
    assert "is as it was before" in backend.prompts[0]


def test_no_undo_during_an_answer(client, backend, file):
    edit()
    with connect(client) as websocket, connect(client) as other:
        websocket.send_json({"type": "ask", "question": "Hello", "chat": "a"})
        assert websocket.receive_json() == {"type": "saved"}
        ask_to_undo(other, newest().entry.id, "b")
        assert other.receive_json() == {"type": "rejected", "message": server.UNDO_LATER}
        backend.go_on.set()
        assert websocket.receive_json()["type"] == "done"
    # Also not while another undo waits for an answer.
    with connect(client) as websocket, connect(client) as other:
        ask_to_undo(websocket, newest().entry.id)
        assert websocket.receive_json() == {"type": "saved"}
        assert websocket.receive_json()["type"] == "approval"
        ask_to_undo(other, newest().entry.id, "b")
        assert other.receive_json() == {"type": "rejected", "message": server.UNDO_LATER}
    assert file.read_text() == NEW


def test_an_undo_needs_an_id(client):
    with connect(client) as websocket:
        ask_to_undo(websocket, 5)
        assert websocket.receive_json()["type"] == "rejected"


# In the terminal


def run_undo(monkeypatch, choice, user):
    monkeypatch.setattr("builtins.input", lambda question: choice)
    monkeypatch.setattr(activity, "terminal_approval", lambda: user and user.approve)
    return cli.main(["activity", "undo"])


def test_undo_in_the_terminal(file, monkeypatch, capsys):
    assert run_undo(monkeypatch, "1", User()) == 0
    assert "no change that Tuxly can undo" in capsys.readouterr().out
    edit()
    edit("size=1", "size=2")
    for choice, code in (("", 0), ("3", 1), ("0", 1), ("x", 1)):
        assert run_undo(monkeypatch, choice, User()) == code
    assert run_undo(monkeypatch, "1", None) == 1
    assert file.read_text() == "size=2\ncolor=blue\n"
    capsys.readouterr()
    assert run_undo(monkeypatch, "1", User()) == 0
    shown = capsys.readouterr().out
    assert "1. " in shown and "2. " in shown and "write ~/.config/app/settings.conf" in shown
    assert file.read_text() == NEW
