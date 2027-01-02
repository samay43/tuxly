"""Tests for the program that runs as root. None of them runs it as root or changes the system."""

import ast
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from types import SimpleNamespace

import pytest

from tuxly_brain.tools import root_helper

FOLDER = Path(__file__).parent.parent / "helper"
SOURCE = FOLDER / "tuxly_helper.py"
SMART = Path(__file__).parent / "smart"
SAMPLES = sorted(SMART.glob("*.json"))
GRUB = """\
GRUB_TIMEOUT=5
GRUB_DISTRIBUTOR="$(sed 's, release .*$,,g' /etc/system-release)"
GRUB_CMDLINE_LINUX="rhgb quiet"
"""


@pytest.fixture
def helper(monkeypatch):
    spec = importlib.util.spec_from_file_location("tuxly_helper", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.calls = []
    module.logged = []

    def run(argv, timeout=0):
        module.calls.append(argv)
        return "done"

    module.previews = []
    module.planned = "Inst vlc (1.0 Ubuntu:26.04/resolute [amd64])\n"

    def look(argv, timeout=0):
        """Only for the package manager's answer to what would change."""
        module.previews.append(argv)
        return 0, module.planned, ""

    monkeypatch.setattr(module, "run", run)
    monkeypatch.setattr(module, "look", look)
    monkeypatch.setattr(module, "check_boot_room", lambda count, running: None)
    monkeypatch.setattr(module, "change_packages", run)
    monkeypatch.setattr(module, "log", module.logged.append)
    monkeypatch.setattr(module, "find_program", lambda name: name == "dnf")
    return module


@pytest.fixture
def files(helper, monkeypatch, tmp_path):
    """Let the helper write in a temporary folder in place of /etc."""
    check = {pattern.pattern: check for pattern, check in helper.FILES}
    target = tmp_path / "grub"
    monkeypatch.setattr(
        helper, "FILES", [(helper.re.compile(str(target)), check["/etc/default/grub"])]
    )
    monkeypatch.setattr(helper, "BACKUPS", tmp_path / "backups")
    target.write_text(GRUB)
    target.chmod(0o640)
    return target


def ask(helper, action, **fields):
    return helper.handle(json.dumps({"version": helper.VERSION, "action": action, **fields}))


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


APT_VLC = ["+ vlc 1.0"]
DNF_VLC = ["+ gcc-c++ 0:16-1.fc45.x86_64", "+ vlc 1:3-1.fc45.x86_64"]
DNF_TABLE = """\
Installing:
 gcc-c++  x86_64  0:16-1.fc45  updates  1 MiB
 vlc      x86_64  1:3-1.fc45   updates  1 MiB
"""


def test_allowed_actions_run_fixed_commands(helper, monkeypatch):
    helper.planned = DNF_TABLE
    ask(helper, "install_packages", packages=["vlc", "gcc-c++"], changes=DNF_VLC)
    assert helper.previews == [["dnf", "--assumeno", "--refresh", "install", "vlc", "gcc-c++"]]
    ask(helper, "change_service", operation="restart", service="bluetooth.service")
    ask(helper, "reload_services")
    ask(helper, "rebuild_boot_menu")
    assert helper.calls == [
        ["dnf", "-y", "--setopt=cacheonly=metadata", "install", "vlc", "gcc-c++"],
        ["systemctl", "--no-pager", "restart", "bluetooth.service"],
        ["systemctl", "daemon-reload"],
        ["grub2-mkconfig", "-o", "/boot/grub2/grub.cfg"],
    ]


def test_apt_only_gets_names_that_exist(helper, monkeypatch):
    monkeypatch.setattr(helper, "find_program", lambda name: name in ("apt-get", "update-grub"))

    def run(argv, timeout=0):
        helper.calls.append(argv)
        if argv[0] == "dpkg-query" and argv[-1] != "vlc":
            raise helper.Failed("not installed")
        return "vlc\nvlc-bin"

    monkeypatch.setattr(helper, "run", run)
    monkeypatch.setattr(helper, "change_packages", run)
    ask(helper, "install_packages", packages=["vlc"], changes=APT_VLC)
    helper.planned = "Remv vlc [1.0]\n"
    ask(helper, "remove_packages", packages=["vlc"], changes=["- vlc 1.0"])
    ask(helper, "rebuild_boot_menu")
    changes = [argv for argv in helper.calls if argv[0] in ("apt-get", "update-grub")]
    assert changes == [
        ["apt-get", "-y", "install", "vlc"],
        ["apt-get", "-y", "remove", "vlc"],
        ["update-grub"],
    ]
    helper.calls.clear()
    # apt would read these as a pattern, or as "install" instead of "remove".
    for action, name in [("install_packages", "vl."), ("remove_packages", "vlc+")]:
        with pytest.raises(helper.Failed, match="no package called"):
            ask(helper, action, packages=[name], changes=APT_VLC)
    assert not [argv for argv in helper.calls if argv[0] == "apt-get"]


@pytest.mark.parametrize(
    "request_text",
    [
        "",
        "not json",
        "[]",
        "5",
        "[" * 100_000,
        '{"version": 4}',
        '{"version": 4, "action": "run", "command": "id"}',
        '{"version": 4, "action": "shell"}',
        '{"version": 4, "action": ["reload_services"]}',
        '{"version": 4, "action": "handle"}',
        '{"version": 4, "action": "reload_services", "extra": 1}',
        '{"version": 4, "action": "rebuild_boot_menu", "output": "/etc/passwd"}',
        '{"version": 4, "action": "install_packages"}',
        '{"version": 4, "action": "install_packages", "packages": ["vlc"], "options": ["-x"]}',
        # As version 3 asked, which has not said what the user saw.
        '{"version": 4, "action": "install_packages", "packages": ["vlc"]}',
        '{"version": 4, "action": "remove_packages", "packages": ["vlc"]}',
    ],
)
def test_unknown_requests_are_refused(helper, request_text):
    with pytest.raises(helper.Refused):
        helper.handle(request_text)
    assert helper.calls == []


# Even if the system listed these as disks, they are not accepted.
NO_DISKS = ["dm-0", "loop0", "vda", "sda1", "nvme0", "../sda", "sda\n", "sda -s off", "-a", ""]


@pytest.fixture
def smartctl(helper, monkeypatch):
    """Answers in place of smartctl, on a computer with these disks."""
    done = subprocess.CompletedProcess([], 0, "{}", "")
    ran = []
    monkeypatch.setattr(helper, "execute", lambda argv: ran.append(argv) or done)
    monkeypatch.setattr(helper, "current_disks", lambda: ["sda", "nvme0n1", *NO_DISKS])
    done.ran = ran
    return done


@pytest.mark.parametrize("disk", ["sda", "nvme0n1"])
def test_the_health_of_a_disk_is_only_read(helper, smartctl, disk):
    assert ask(helper, "read_disk_health", disk=disk)["status"] == "ok"
    (argv,) = smartctl.ran
    assert argv == [*helper.SMARTCTL, f"/dev/{disk}"]
    # These start a test, change a setting of the disk, or let smartctl go on after an error.
    for option in ("test", "abort", "smart", "offlineauto", "saveauto", "set", "tolerance"):
        assert not any(word.startswith(f"--{option}") for word in argv)
    assert all(word.startswith("--") for word in argv[1:-1])
    # A disk that sleeps is not woken up, and serial numbers are not even printed.
    assert "--nocheck=standby,3" in argv and "--quietmode=noserial" in argv


@pytest.mark.parametrize("disk", [*NO_DISKS, "sdb", "/dev/sda", None, 1, ["sda"], {}])
def test_only_a_disk_of_this_computer_is_read(helper, smartctl, disk):
    with pytest.raises(helper.Refused):
        ask(helper, "read_disk_health", disk=disk)
    assert smartctl.ran == []


@pytest.mark.parametrize("name", [path.stem for path in SAMPLES])
def test_no_id_of_a_disk_leaves_the_helper(helper, smartctl, name):
    """As if `noserial` did nothing, and with IDs in places where nobody expects them."""
    report = json.loads((SMART / f"{name}.json").read_text())
    number = "S3RIAL0123"
    report |= {"serial_number": number, "wwn": {"id": number}, "logical_unit_id": number}
    report["nvme_namespaces"] = [{"id": 1, "eui64": {"ext_id": number}}]
    report.setdefault("smart_status", {})["serial_number"] = number
    report["temperature"] = {"current": number, "id": number}
    report["scsi_grown_defect_list"] = {"serial": number}
    for entry in report.get("ata_smart_attributes", {}).get("table", []):
        entry["serial"] = number
        entry["raw"]["serial"] = number
    smartctl.stdout, smartctl.returncode = json.dumps(report), 216
    reply = ask(helper, "read_disk_health", disk="sda")
    assert reply["status"] == "ok" and number not in reply["message"]
    message = json.loads(reply["message"])
    assert message["exit_status"] == 216
    passed = report["smart_status"].get("passed")
    assert message["report"]["smart_status"].get("passed") is passed


@pytest.mark.parametrize("output", ["", "smartctl 7.5", "[" * 100_000, "{"])
def test_an_answer_that_is_no_report_is_an_error(helper, smartctl, output):
    smartctl.stdout = output
    with pytest.raises(helper.Failed, match="no answer that can be read"):
        ask(helper, "read_disk_health", disk="sda")


@pytest.mark.parametrize("output", ["[]", "null", '{"smartctl": [], "ata_smart_attributes": 1}'])
def test_odd_reports_say_nothing(helper, smartctl, output):
    smartctl.stdout = output
    reply = ask(helper, "read_disk_health", disk="sda")
    assert not (json.loads(reply["message"])["report"] or {}).get("smart_status")


def test_another_version_is_reported(helper):
    for version in (0, 1, 3, 5, None, "4"):
        reply = helper.handle(json.dumps({"version": version, "action": "reload_services"}))
        assert reply["status"] == "outdated"
    assert helper.calls == []
    assert helper.VERSION == root_helper.VERSION


@pytest.mark.parametrize("action", ["install_packages", "remove_packages"])
@pytest.mark.parametrize(
    "packages",
    [
        [],
        "vlc",
        None,
        [5],
        ["vlc"] * 21,
        [""],
        ["-y"],
        ["--installroot=/tmp"],
        ["/tmp/evil.rpm"],
        ["./evil.deb"],
        ["https://example.com/evil.rpm"],
        ["@development-tools"],
        ["lib*"],
        ["vlc;id"],
        ["vlc\n"],
        ["vlc id"],
        ["bash-"],
        ["vlc", "$(id)"],
    ],
)
def test_bad_packages_are_refused(helper, action, packages):
    with pytest.raises(helper.Refused):
        ask(helper, action, packages=packages, changes=APT_VLC)
    assert helper.calls == []


@pytest.mark.parametrize(
    ("operation", "service"),
    [
        ("mask", "bluetooth.service"),
        ("edit", "bluetooth.service"),
        ("link", "bluetooth.service"),
        (["restart"], "bluetooth.service"),
        ("restart", "bluetooth"),
        ("start", "poweroff.target"),
        ("start", "rescue.target"),
        ("start", "systemd-poweroff.service"),
        ("enable", "debug-shell.service"),
        ("start", "emergency.service"),
        ("enable", "/tmp/evil.service"),
        ("enable", "../evil.service"),
        ("restart", "-H.service"),
        ("restart", "*.service"),
        ("restart", "a.service b.service"),
        ("restart", "a.service\n"),
        ("restart", None),
    ],
)
def test_bad_service_changes_are_refused(helper, operation, service):
    with pytest.raises(helper.Refused):
        ask(helper, "change_service", operation=operation, service=service)
    assert helper.calls == []


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "/etc/shadow",
        "/etc/sudoers",
        "/etc/sudoers.d/x",
        "/etc/systemd/system/x.service",
        "/etc/udev/rules.d/x.rules",
        "/etc/modprobe.d/x.conf",
        "/etc/sysctl.d/x.conf",
        "/etc/cron.d/x",
        "/etc/profile.d/x.sh",
        "/etc/ld.so.preload",
        "/etc/environment",
        "/etc/pam.d/sudo",
        "/etc/polkit-1/rules.d/x.rules",
        "/usr/local/libexec/tuxly-helper",
        "/root/.ssh/authorized_keys",
        "/etc/default/grub.d/../../passwd",
        "/etc/NetworkManager/conf.d/../dispatcher.d/x.conf",
        "/etc/NetworkManager/conf.d/.conf",
        "/etc/NetworkManager/conf.d/a/b.conf",
        "/etc/hosts\n",
        "etc/hosts",
        "",
        None,
    ],
)
def test_other_files_are_refused(helper, path):
    with pytest.raises(helper.Refused):
        ask(helper, "write_file", path=path, content="", expected_sha256=None)


def test_a_file_is_written_with_a_backup(helper, files, tmp_path):
    new = GRUB.replace("TIMEOUT=5", "TIMEOUT=10") + "# A comment\n\nGRUB_DEFAULT='saved'\n"
    reply = ask(helper, "write_file", path=str(files), content=new, expected_sha256=sha(GRUB))
    assert reply["status"] == "ok"
    assert files.read_text() == new
    assert files.stat().st_mode & 0o777 == 0o640
    backup = Path(reply["backup"])
    assert backup.read_text() == GRUB
    assert backup.is_relative_to(tmp_path / "backups")
    assert (tmp_path / "backups").stat().st_mode & 0o777 == 0o700
    assert sorted(path.name for path in tmp_path.iterdir()) == ["backups", "grub"]
    # The log says what happened, without the content.
    assert any("write_file" in line for line in helper.logged)
    assert not any("GRUB_" in line for line in helper.logged)


def test_a_new_file_has_no_backup(helper, files):
    files.unlink()
    reply = ask(
        helper, "write_file", path=str(files), content="GRUB_TIMEOUT=1\n", expected_sha256=None
    )
    assert reply["backup"] is None
    assert files.stat().st_mode & 0o777 == 0o644


def write(helper, files, old, new):
    """Change the file like Tuxly does. Returns the name of the backup."""
    expected = None if old is None else sha(old)
    reply = ask(helper, "write_file", path=str(files), content=new, expected_sha256=expected)
    return reply["undo"]


def restore(helper, undo, now, old):
    hashes = [None if text is None else sha(text) for text in (now, old)]
    return ask(helper, "restore_file", undo=undo, current_sha256=hashes[0], old_sha256=hashes[1])


NEW = GRUB.replace("TIMEOUT=5", "TIMEOUT=10")


def test_a_file_is_restored_exactly_as_it_was(helper, files):
    # The SELinux label is such an attribute too, but only root can set that.
    os.setxattr(files, "user.label", b"old")
    undo = write(helper, files, GRUB, NEW)
    # What something else changes about the file in the meantime is undone too.
    files.chmod(0o777)
    os.setxattr(files, "user.label", b"new")
    reply = restore(helper, undo, NEW, GRUB)
    assert files.read_text() == GRUB
    assert files.stat().st_mode & 0o7777 == 0o640
    assert os.getxattr(files, "user.label") == b"old"
    # This is a change too, so it can be undone as well.
    assert Path(reply["backup"]).read_text() == NEW
    restore(helper, reply["undo"], GRUB, NEW)
    assert files.read_text() == NEW


def test_the_owner_comes_from_the_old_version(helper, files, monkeypatch):
    undo = write(helper, files, GRUB, NEW)
    real, owners = os.lstat, []

    def lstat(path, **options):
        """Only root can give a file to someone else, so the old version just looks like it."""
        if undo in str(path):
            return SimpleNamespace(st_uid=12, st_gid=34)
        return real(path, **options)

    monkeypatch.setattr(helper.os, "lstat", lstat)
    monkeypatch.setattr(helper.os, "chown", lambda path, *owner: owners.append(owner))
    restore(helper, undo, NEW, GRUB)
    # The first is the backup of what is there now.
    assert owners == [(os.getuid(), os.getgid()), (12, 34)]


def test_a_new_file_is_removed_again(helper, files):
    files.unlink()
    new = "GRUB_TIMEOUT=10\n"
    undo = write(helper, files, None, new)
    reply = restore(helper, undo, new, None)
    assert reply["message"].startswith("Removed") and not files.exists()
    with pytest.raises(helper.Refused, match="gone already"):
        restore(helper, undo, None, None)
    restore(helper, reply["undo"], None, new)
    assert files.read_text() == new


def test_only_what_the_user_saw_is_restored(helper, files):
    undo = write(helper, files, GRUB, NEW)
    with pytest.raises(helper.Refused, match="not the one that was shown"):
        restore(helper, undo, NEW, "another old version")
    with pytest.raises(helper.Refused, match="not the one that was shown"):
        restore(helper, undo, NEW, None)
    files.write_text("edited since")
    with pytest.raises(helper.Failed, match="has changed since"):
        restore(helper, undo, NEW, GRUB)
    assert files.read_text() == "edited since"


def test_a_restore_that_fails_changes_nothing(helper, files, monkeypatch):
    undo = write(helper, files, GRUB, NEW)

    def full_disk(source, target):
        raise OSError("No space left on device")

    monkeypatch.setattr(helper.os, "replace", full_disk)
    with pytest.raises(OSError, match="No space"):
        restore(helper, undo, NEW, GRUB)
    assert files.read_text() == NEW
    assert sorted(path.name for path in files.parent.iterdir()) == ["backups", "grub"]


def test_the_backup_decides_which_file_is_restored(helper, files, monkeypatch):
    undo = write(helper, files, GRUB, NEW)
    for name in ("", ".", "..", f"../backups/{undo}", f"{undo}/", f"{undo}\n", None, [undo]):
        with pytest.raises(helper.Refused, match="name of the backup"):
            restore(helper, name, NEW, GRUB)
    with pytest.raises(helper.Refused, match="doesn't exist any more"):
        restore(helper, "20270101-000000-abcdefgh", NEW, GRUB)
    # Such as one that add_repository made.
    monkeypatch.setattr(helper, "FILES", [])
    with pytest.raises(helper.Refused, match="not a file that Tuxly can write"):
        restore(helper, undo, NEW, GRUB)
    assert files.read_text() == NEW


def test_a_backup_that_is_not_complete_is_not_used(helper, files):
    undo = write(helper, files, GRUB, NEW)
    folder = helper.BACKUPS / undo
    (folder / str(files).lstrip("/")).unlink()
    with pytest.raises(helper.Refused, match="old version is missing"):
        restore(helper, undo, NEW, None)
    (folder / "record.json").write_text("")
    with pytest.raises(helper.Refused, match="not complete"):
        restore(helper, undo, NEW, GRUB)
    assert files.read_text() == NEW


def test_old_backups_are_deleted_after_a_while(helper, files):
    day = 24 * 60 * 60
    offered, old = (write(helper, files, *texts) for texts in ((GRUB, NEW), (NEW, GRUB)))
    for name, days in ((offered, 91), (old, 101)):
        os.utime(helper.BACKUPS / name, times=(time.time() - days * day,) * 2)
    # Nothing that Tuxly didn't make.
    (helper.BACKUPS / "mine").mkdir()
    os.utime(helper.BACKUPS / "mine", times=(0, 0))
    newest = write(helper, files, GRUB, NEW)
    assert {path.name for path in helper.BACKUPS.iterdir()} == {offered, newest, "mine"}


def test_a_file_that_changed_since_approval_is_left_alone(helper, files):
    for expected in (sha("something else"), None, 5):
        with pytest.raises(helper.Failed, match="has changed"):
            ask(
                helper,
                "write_file",
                path=str(files),
                content="GRUB_TIMEOUT=1\n",
                expected_sha256=expected,
            )
    assert files.read_text() == GRUB


def test_links_and_special_files_are_refused(helper, files, tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("x")
    for make in (lambda: files.symlink_to(secret), files.mkdir, lambda: helper.os.mkfifo(files)):
        files.rmdir() if files.is_dir() else files.unlink(missing_ok=True)
        make()
        with pytest.raises(helper.Refused, match="ordinary file"):
            ask(helper, "write_file", path=str(files), content="", expected_sha256=sha("x"))
    assert secret.read_text() == "x"


@pytest.mark.parametrize(
    "line",
    [
        'GRUB_TIMEOUT="$(id)"',
        "GRUB_TIMEOUT=`id`",
        'GRUB_TIMEOUT="5"; id',
        "GRUB_TIMEOUT=5 id",
        "GRUB_TIMEOUT=$HOME",
        'GRUB_TIMEOUT="5',
        "GRUB_TIMEOUT=5 \\",
        "# comment \\",
        "PATH=/tmp",
        "id",
        ". /tmp/evil",
        "export GRUB_TIMEOUT=5",
        "GRUB_TIMEOUT=5 # \x00",
        "GRUB_TIMEOUT=5\r",
        "GRUB_TIMEOUT=5\u2028id",
    ],
)
def test_the_grub_file_can_not_run_commands(helper, files, line):
    with pytest.raises(helper.Refused):
        ask(
            helper,
            "write_file",
            path=str(files),
            content=f"{GRUB}{line}\n",
            expected_sha256=sha(GRUB),
        )
    assert files.read_text() == GRUB


def content_check(helper, path):
    return next(check for pattern, check in helper.FILES if pattern.fullmatch(path))


def test_other_files_have_their_contents_checked(helper):
    hosts = content_check(helper, "/etc/hosts")
    hosts("# Mine\n127.0.0.1 localhost me.local # here\n\nfe80::1%lo0 x\n", "")
    network = content_check(helper, "/etc/NetworkManager/conf.d/wifi-powersave.conf")
    network("[connection]\nwifi.powersave = 2\n", "")
    login = content_check(helper, "/etc/systemd/logind.conf.d/lid.conf")
    login("# Lid\n[Login]\nHandleLidSwitch=ignore\n", "")
    for check, bad in [
        (hosts, "127.0.0.1"),
        (hosts, "$(id) x"),
        (network, "[main]\nauth-polkit=false"),
        (network, "wifi.powersave=2"),
        (network, "[connection]\nnonsense"),
        (login, "[Service]\nExecStart=/bin/sh"),
        (login, "[Login] \n[Manager]"),
    ]:
        with pytest.raises(helper.Refused):
            check(bad, "")


def test_content_limits(helper, files):
    for content in ["x" * (helper.MAX_FILE_BYTES + 1), "\x1b[2J", 5, None]:
        with pytest.raises(helper.Refused):
            ask(
                helper,
                "write_file",
                path=str(files),
                content=content,
                expected_sha256=sha(GRUB),
            )


def test_commands_are_locked_down(monkeypatch, commands, helper):
    spec = importlib.util.spec_from_file_location("fresh_helper", SOURCE)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    seen = {}

    def fake_run(argv, **options):
        seen.update(options)
        return subprocess.CompletedProcess(argv, 1, "broken")

    monkeypatch.setattr(fresh.subprocess, "run", fake_run)
    monkeypatch.setenv("LD_PRELOAD", "/tmp/evil.so")
    with pytest.raises(fresh.Failed, match="exited with code 1"):
        fresh.run(["systemctl", "status"])
    assert not seen.get("shell")
    assert seen["env"] == fresh.ENVIRONMENT
    assert seen["start_new_session"] is True
    assert seen["stdin"] == subprocess.DEVNULL


def test_it_only_runs_as_root_through_pkexec():
    done = subprocess.run(
        [sys.executable, "-I", SOURCE], input="{}", capture_output=True, text=True, timeout=20
    )
    assert done.returncode == 2
    assert "only started through pkexec" in done.stderr


def test_it_needs_nothing_but_the_standard_library():
    tree = ast.parse(SOURCE.read_text(), feature_version=(3, 10))
    modules = {
        name.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in (node.names if isinstance(node, ast.Import) else [ast.alias(node.module)])
    }
    assert modules <= sys.stdlib_module_names
    # -I ignores the user's Python settings and folders.
    assert SOURCE.read_text().startswith("#!/usr/bin/python3 -I\n")


def test_the_policy_asks_for_an_administrator():
    [action] = ElementTree.parse(FOLDER / "io.github.samay43.tuxly.policy").iter("action")
    defaults = {item.tag: item.text for item in action.find("defaults")}
    assert defaults == {
        "allow_any": "no",
        "allow_inactive": "no",
        "allow_active": "auth_admin_keep",
    }
    assert action.find("annotate").text == root_helper.HELPER


# Vendor repositories


def gpg_lists(*fingerprints):
    """What gpg prints about a key file, with a subkey after each key."""
    return "\n".join(
        f"pub:-:2048:1:X:1:::-:\nfpr:::::::::{fingerprint}:\n"
        f"sub:-:2048:1:X:1:\nfpr:::::::::{'0' * 40}:"
        for fingerprint in fingerprints
    )


@pytest.fixture
def repository(helper, monkeypatch, tmp_path):
    """Put the repository files in a temporary folder, and choose what gpg says about the key."""
    entry = {**helper.REPOSITORIES["vscode"]}
    for manager in ("dnf", "apt"):
        path, key_path, content = entry[manager]
        entry[manager] = (f"{tmp_path}{path}", f"{tmp_path}{key_path}", content)
    monkeypatch.setitem(helper.REPOSITORIES, "vscode", entry)
    monkeypatch.setattr(helper, "BACKUPS", tmp_path / "backups")
    monkeypatch.setattr(helper, "download_key", lambda url: b"armored key")
    listed = [gpg_lists(entry["fingerprint"])]

    def run(argv, timeout=0):
        helper.calls.append(argv)
        if "--dearmor" in argv:
            Path(argv[argv.index("--output") + 1]).write_bytes(b"binary key")
        return listed[0]

    monkeypatch.setattr(helper, "run", run)
    return entry, listed


def test_a_repository_is_added_with_its_key(helper, repository, monkeypatch):
    entry, _ = repository
    reply = ask(helper, "add_repository", name="vscode")
    assert reply["status"] == "ok"
    path, key_path, content = entry["dnf"]
    assert Path(path).read_text() == content
    assert "gpgcheck=1" in content
    assert Path(key_path).read_bytes() == b"armored key"
    monkeypatch.setattr(helper, "find_program", lambda name: name == "apt-get")
    updated = []
    monkeypatch.setattr(helper, "download_lists", lambda: updated.append(1))
    ask(helper, "add_repository", name="vscode")
    assert Path(entry["apt"][1]).read_bytes() == b"binary key"
    assert updated == [1]
    # Adding it again keeps the old file.
    reply = ask(helper, "add_repository", name="vscode")
    assert Path(reply["backup"]).read_text() == entry["apt"][2]


def test_a_repository_stays_added_if_its_list_can_not_be_downloaded(
    helper, repository, monkeypatch
):
    entry, _ = repository
    monkeypatch.setattr(helper, "find_program", lambda name: name == "apt-get")

    def execute(argv, timeout=0):
        return subprocess.CompletedProcess(argv, 100, "E: No network", None)

    monkeypatch.setattr(helper, "execute", execute)
    with pytest.raises(helper.Unfinished, match="(?s)^Added .*No network"):
        ask(helper, "add_repository", name="vscode")
    assert Path(entry["apt"][0]).exists()


def test_another_key_is_not_accepted(helper, repository):
    entry, listed = repository
    right = entry["fingerprint"]
    for found in ([], ["A" * 40], [right, "A" * 40], [right.lower()]):
        listed[0] = gpg_lists(*found)
        with pytest.raises(helper.Failed, match="not the expected one"):
            ask(helper, "add_repository", name="vscode")
    assert not Path(entry["dnf"][0]).exists()
    assert not Path(entry["dnf"][1]).exists()


@pytest.mark.parametrize("name", ["docker", "https://example.com/x.repo", "", None, ["vscode"], 5])
def test_other_repositories_are_refused(helper, name):
    with pytest.raises(helper.Refused):
        ask(helper, "add_repository", name=name)
    with pytest.raises(helper.Refused):
        ask(helper, "add_repository", name="vscode", baseurl="https://example.com")
    assert helper.calls == []


def test_every_repository_is_signed_and_uses_https(helper):
    for entry in helper.REPOSITORIES.values():
        assert entry["key_url"].startswith("https://")
        assert helper.re.fullmatch(r"[0-9A-F]{40}", entry["fingerprint"])
        assert "\ngpgcheck=1\n" in entry["dnf"][2]
        assert f"\ngpgkey=file://{entry['dnf'][1]}\n" in entry["dnf"][2]
        assert f"\nSigned-By: {entry['apt'][1]}\n" in entry["apt"][2]
        assert "http://" not in entry["dnf"][2] + entry["apt"][2]
