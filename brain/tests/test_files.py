"""Cloning, folders, downloads and config files. Nothing here uses the network."""

import asyncio
import hashlib
import io
import os
import re
import threading
from email.message import Message

import pytest

from tuxly_brain.tools import (
    ToolRefused,
    changing,
    config_files,
    download,
    memory_store,
    use_tool,
    web,
)

TUXLY = "https://github.com/samay43/tuxly"


# Cloning


def test_clone(act, commands, home):
    commands.reply("git")
    result, [change] = act("clone_repository", url=TUXLY)
    target = home / "Projects" / "tuxly"
    [(argv, options)] = commands.calls
    assert argv == ["git", "clone", "--", f"{TUXLY}.git", str(target)]
    assert change.command == " ".join(argv)
    assert not change.needs_root
    assert "~/Projects/tuxly" in result.text
    # git must not ask for a password, and must not use anything but https.
    assert options["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert options["env"]["GIT_ALLOW_PROTOCOL"] == "https"


def test_clone_into_another_folder(act, commands, home):
    commands.reply("git")
    for url in (f"{TUXLY}.git", f"{TUXLY}/"):
        _, [change] = act("clone_repository", url=url, folder="~/code")
        assert change.command.endswith(f"{TUXLY}.git {home}/code/tuxly")
    _, [change] = act("clone_repository", url="https://gitlab.com/group/sub/name")
    assert change.command.endswith("/Projects/name")


def test_saying_no_clones_nothing(act, commands, home):
    result, _ = act("clone_repository", False, url=TUXLY)
    assert result.is_error
    assert commands.calls == []


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/samay43/tuxly",
        "git://github.com/samay43/tuxly",
        "ssh://git@github.com/samay43/tuxly",
        "git@github.com:samay43/tuxly.git",
        "ext::sh -c id",
        "file:///etc",
        "/etc",
        "https://example.com/samay43/tuxly",
        "https://github.com.example.com/samay43/tuxly",
        "https://github.com@example.com/samay43/tuxly",
        "https://user:token@github.com/samay43/tuxly",
        "https://token@github.com/samay43/tuxly",
        "https://github.com:8443/samay43/tuxly",
        "https://github.com/samay43",
        "https://github.com/samay43/tuxly/tree/main",
        "https://github.com/samay43/..",
        "https://github.com/samay43/-x",
        "https://github.com/samay43/.git",
        "https://github.com/samay43/tuxly?x=1",
        "https://github.com/samay43/tux ly",
        "https://github.com\\@example.com/a/b",
        "--upload-pack=id",
        "",
        None,
    ],
)
def test_other_addresses_are_refused(act, commands, home, url):
    result, shown = act("clone_repository", url=url)
    assert result.is_error
    assert shown == commands.calls == []


def test_existing_folders_are_never_overwritten(act, commands, home):
    target = home / "Projects" / "tuxly"
    target.mkdir(parents=True)
    result, shown = act("clone_repository", url=TUXLY)
    assert result.is_error and "already exists" in result.text
    assert shown == []
    target.rmdir()
    target.symlink_to("/nowhere")
    assert act("clone_repository", url=TUXLY)[0].is_error
    target.unlink()

    async def made_while_asking(change):
        target.mkdir()
        return True

    arguments = {"url": TUXLY, "reason": "x"}
    assert asyncio.run(use_tool("clone_repository", arguments, made_while_asking)).is_error
    assert commands.calls == []


def test_private_repositories_explain_how_to_sign_in(act, commands, home):
    commands.reply("git", stderr="could not read Username: terminal prompts disabled", code=128)
    result, _ = act("clone_repository", url=TUXLY)
    assert result.is_error
    assert "gh auth login" in result.text


# Folders


@pytest.mark.parametrize(
    "path", ["/etc/x", "/", "~/../x", "~root/x", "x", "", "~/link/x", "~/a\nb"]
)
def test_paths_outside_the_home_folder_are_refused(act, commands, home, tmp_path, path):
    (home / "link").symlink_to(tmp_path)
    for name, arguments in [
        ("create_folder", {"path": path}),
        ("clone_repository", {"url": TUXLY, "folder": path}),
        ("edit_config_file", {"path": path, "new_text": "x"}),
        ("list_folder", {"path": path}),
        ("read_config_file", {"path": path}),
    ]:
        result, shown = act(name, **arguments)
        assert result.is_error, name
        assert shown == []
    assert commands.calls == []
    assert not (tmp_path / "x").exists()


def test_create_folder(act, home):
    result, _ = act("create_folder", False, path="~/Projects/new app")
    assert result.is_error
    assert not (home / "Projects").exists()
    result, [change] = act("create_folder", path="~/Projects/new app")
    assert change.command == f"mkdir -p '{home}/Projects/new app'"
    assert (home / "Projects" / "new app").is_dir()
    assert act("create_folder", path="~/Projects/new app")[0].is_error


def test_list_folder(act, home):
    folder = home / "Projects"
    (folder / "src").mkdir(parents=True)
    (folder / "README.md").write_text("x" * 2048)
    (folder / "odd\nfake").mkdir()
    (folder / "link").symlink_to("/etc")
    result, _ = act("list_folder", path="~/Projects")
    lines = result.text.splitlines()
    assert "src/" in lines
    assert "README.md  2 KiB" in lines
    assert "link (link)" in lines
    assert "'odd\\nfake'/" in lines
    (home / ".ssh").mkdir()
    assert act("list_folder", path="~/.ssh")[0].is_error
    assert act("list_folder", path="~/nothing")[0].is_error


# Downloads

FILE = "https://github.com/a/b/releases/download/v1/tool-1.0.AppImage"


@pytest.fixture
def online(monkeypatch):
    """Answer downloads with this content."""

    def answer(content, length=None):
        def open_url(url, hosts):
            web.check_url(url, hosts)
            response = io.BytesIO(content)
            response.headers = Message()
            response.headers["Content-Length"] = str(len(content) if length is None else length)
            return response

        monkeypatch.setattr(download, "open_url", open_url)

    return answer


def test_download(act, commands, home, online):
    online(b"#!/bin/sh\nid\n")
    result, [change] = act("download_file", url=FILE)
    saved = home / "Downloads" / "tool-1.0.AppImage"
    assert saved.read_bytes() == b"#!/bin/sh\nid\n"
    # Never run, and not even possible to run by accident.
    assert saved.stat().st_mode & 0o111 == 0
    assert commands.calls == []
    assert hashlib.sha256(saved.read_bytes()).hexdigest() in result.text
    assert "13 bytes" in result.text
    assert FILE in change.command
    assert [path.name for path in saved.parent.iterdir()] == [saved.name]
    result, shown = act("download_file", url=FILE)
    assert result.is_error and shown == []


def test_saying_no_downloads_nothing(act, home, online):
    online(b"x")
    assert act("download_file", False, url=FILE)[0].is_error
    assert not (home / "Downloads").exists()


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/a/b/file.zip",
        "ftp://github.com/a/b/file.zip",
        "file:///etc/passwd",
        "https://example.com/file.zip",
        "https://objects.githubusercontent.com.example.com/file.zip",
        "https://github.com/a/b/",
        "https://github.com/a/..",
        "https://github.com/a/%2e%2e%2fx%2f.bashrc",
        "https://github.com/a/.bashrc",
        "https://github.com/a/%0afile",
    ],
)
def test_other_downloads_are_refused(act, home, url):
    result, shown = act("download_file", url=url)
    assert result.is_error
    assert shown == []
    assert not (home / "Downloads").exists()


def test_a_broken_download_leaves_nothing(act, home, online, monkeypatch):
    online(b"half", length=8)
    result, _ = act("download_file", url=FILE)
    assert result.is_error and "cut off" in result.text
    online(b"x" * 100)
    monkeypatch.setattr(download, "MAX_BYTES", 10)
    result, _ = act("download_file", url=FILE)
    assert result.is_error and "too large" in result.text
    assert list((home / "Downloads").iterdir()) == []


def test_stopping_ends_a_download(home, monkeypatch):
    reading, stopped = threading.Event(), threading.Event()

    class Endless(io.BytesIO):
        headers = Message()

        def read(self, size=-1):
            reading.set()
            stopped.wait(0.01)
            return b"x"

        def close(self):
            stopped.set()

    monkeypatch.setattr(download, "open_url", lambda url, hosts: Endless())

    async def yes(change):
        return True

    async def stop():
        task = asyncio.create_task(use_tool("download_file", {"url": FILE, "reason": "x"}, yes))
        await asyncio.to_thread(reading.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await asyncio.to_thread(stopped.wait, 5)

    asyncio.run(stop())
    assert list((home / "Downloads").iterdir()) == []


def test_redirects_stay_on_the_list():
    redirects = web._CheckedRedirects(("github.com",))
    for url in ("https://example.com/x", "http://github.com/x", "file:///etc/passwd"):
        with pytest.raises(ToolRefused):
            redirects.redirect_request(None, None, 302, "", {}, url)


@pytest.mark.parametrize(("umask", "mode"), [(0o022, 0o644), (0o077, 0o600)])
def test_new_files_follow_the_umask(act, home, online, umask, mode):
    online(b"x")
    before = os.umask(umask)
    try:
        act("download_file", url=FILE)
        act("edit_config_file", path="~/.config/app/new.conf", old_text="", new_text="size=1")
    finally:
        os.umask(before)
    for name in ("Downloads/tool-1.0.AppImage", ".config/app/new.conf"):
        assert (home / name).stat().st_mode & 0o777 == mode


@pytest.mark.parametrize("status", [None, "Name:\tpython3\n"])
def test_new_files_are_private_if_the_umask_is_unknown(monkeypatch, status):
    def read_text(path):
        if status is None:
            raise PermissionError
        return status

    monkeypatch.setattr(changing.Path, "read_text", read_text)
    assert changing.new_file_mode() == 0o600


# Config files


def test_editing_an_own_file_makes_a_backup_and_a_note(act, home, memory_folder):
    file = home / ".config" / "app" / "settings.conf"
    file.parent.mkdir(parents=True)
    file.write_text("size=1\ncolor=red\n")
    file.chmod(0o600)
    edit = {
        "path": "~/.config/app/settings.conf",
        "old_text": "color=red",
        "new_text": "color=blue",
    }
    result, [change] = act("edit_config_file", False, **edit)
    assert result.is_error
    assert file.read_text() == "size=1\ncolor=red\n"
    assert memory_store.load_notes() == []
    assert not config_files.backups_folder().exists()

    result, [change] = act("edit_config_file", **edit)
    assert not result.is_error
    assert "-color=red" in change.details and "+color=blue" in change.details
    assert not change.needs_root
    assert file.read_text() == "size=1\ncolor=blue\n"
    assert file.stat().st_mode & 0o777 == 0o600
    [note] = memory_store.load_notes()
    assert note.backup in result.text
    with open(note.backup) as backup:
        assert backup.read() == "size=1\ncolor=red\n"
    assert config_files.backups_folder().stat().st_mode & 0o777 == 0o700
    assert "settings.conf" in note.task
    assert len(list(file.parent.iterdir())) == 1


def test_creating_and_adding_to_a_file(act, home):
    act("edit_config_file", path="~/.bashrc", new_text="alias ll='ls -l'")
    act("edit_config_file", path="~/.bashrc", new_text="alias la='ls -a'\n")
    assert (home / ".bashrc").read_text() == "alias ll='ls -l'\nalias la='ls -a'\n"


def test_root_files_go_through_the_helper(act, helper_requests, monkeypatch, memory_folder):
    old = b"GRUB_TIMEOUT=5\n"
    monkeypatch.setattr(config_files, "_read", lambda file: old)
    result, [change] = act(
        "edit_config_file",
        path="/etc/default/grub",
        old_text="GRUB_TIMEOUT=5",
        new_text="GRUB_TIMEOUT=1",
    )
    assert (change.risk, change.needs_root) == ("high", True)
    assert "rebuild the boot menu" in change.command
    assert helper_requests == [
        {
            "action": "write_file",
            "path": "/etc/default/grub",
            "content": "GRUB_TIMEOUT=1\n",
            "expected_sha256": hashlib.sha256(old).hexdigest(),
        },
        {"action": "rebuild_boot_menu"},
    ]
    [note] = memory_store.load_notes()
    assert note.backup == "/var/backups/tuxly/x/file"
    # The file alone changes nothing, so the menu has to be rebuilt again too.
    undo = f"sudo cp {note.backup} /etc/default/grub && sudo (update-grub|grub2-mkconfig -o )"
    assert re.search(undo, result.text)


def test_a_file_that_changed_while_asking_is_left_alone(home):
    file = home / ".bashrc"
    file.write_text("old\n")

    async def edited_while_asking(change):
        file.write_text("mine\n")
        return True

    arguments = {"path": "~/.bashrc", "new_text": "x", "reason": "x"}
    result = asyncio.run(use_tool("edit_config_file", arguments, edited_while_asking))
    assert result.is_error and "has changed" in result.text
    assert file.read_text() == "mine\n"


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "/etc/sudoers.d/x",
        "/etc/systemd/system/x.service",
        "/etc/NetworkManager/system-connections/wifi.nmconnection",
        "/etc/NetworkManager/conf.d/../x.conf",
        "~/.ssh/config",
        "~/.ssh/authorized_keys",
        "~/.netrc",
        "~/.npmrc",
        "~/.bash_history",
        "~/.git-credentials",
        "~/.config/gh/hosts.yml",
        "~/.config/google-chrome/Local State",
        "~/.config/rclone/rclone.conf",
        "~/.config/app/auth.json",
        "~/.config/app/token",
        "~/.config/autostart/x.desktop",
        "~/.config/systemd/user/x.service",
        "~/.local/bin/tool",
        "~/notes.conf",
        "~/.config",
    ],
)
def test_private_and_other_files_are_refused(act, helper_requests, home, path):
    for name, arguments in [
        ("read_config_file", {"path": path}),
        ("edit_config_file", {"path": path, "new_text": "x"}),
    ]:
        result, shown = act(name, **arguments)
        assert result.is_error
        assert shown == []
    assert helper_requests == []


def test_secrets_in_a_config_file_are_hidden_and_not_written_back(act, home):
    (home / ".gitconfig").write_text("[x]\npassword = hunter2\n")
    result, _ = act("read_config_file", path="~/.gitconfig")
    assert "hunter2" not in result.text and "[hidden]" in result.text
    result, shown = act(
        "edit_config_file",
        path="~/.gitconfig",
        old_text="[x]",
        new_text="[x]\npassword = [hidden]",
    )
    assert result.is_error and shown == []


def test_bad_edits_are_refused(act, home):
    (home / ".bashrc").write_text("a\na\n")
    for arguments in (
        {"old_text": "a", "new_text": "b"},
        {"old_text": "missing", "new_text": "b"},
        {"new_text": ""},
        {"new_text": "\x1b[2J"},
        {"new_text": "x\n" * 300},
        {"new_text": "x" * 70_000},
        {"new_text": 5},
    ):
        result, shown = act("edit_config_file", path="~/.bashrc", **arguments)
        assert result.is_error
        assert shown == []


def test_the_shown_lines_can_not_hide_anything(act, home):
    (home / ".bashrc").write_text("start\n\x1b[2Jtricky\n")
    _, [change] = act("edit_config_file", False, path="~/.bashrc", new_text="end")
    assert "\x1b" not in change.details
