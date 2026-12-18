import json
import subprocess
from pathlib import Path

import pytest

from tuxly_brain.tools import run_tool

MIB = 1024 * 1024

FEDORA_DF = """\
Filesystem     Type   Size  Used Avail Use% Mounted on
/dev/nvme0n1p3 btrfs  475G  120G  353G  26% /
/dev/nvme0n1p3 btrfs  475G  120G  353G  26% /home
"""
FEDORA_DF_INODES = """\
Filesystem     Type  Inodes IUsed IFree IUse% Mounted on
/dev/nvme0n1p3 btrfs      0     0     0     - /
"""
BTRFS_USAGE = """\
Overall:
    Device size:\t\t 474.35GiB
    Device unallocated:\t\t   1.00MiB
    Free (estimated):\t\t  12.10GiB\t(min: 12.10GiB)
"""
BTRFS_WARNING = "WARNING: cannot read detailed chunk info, per-device usage will not be shown\n"


@pytest.fixture
def home(monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: Path("/home/sam"))
    return "/home/sam"


@pytest.fixture
def distro(monkeypatch):
    def use(id_, like="", kernel="x"):
        release = {"NAME": id_, "ID": id_, "ID_LIKE": like}
        monkeypatch.setattr("platform.freedesktop_os_release", lambda: release)
        monkeypatch.setattr("platform.release", lambda: kernel)

    return use


def du_output(*rows):
    return "".join(f"{kib}\t{name}\0" for kib, name in rows)


def find_output(*rows):
    return "".join(f"{size // 512}\t{inode}\t{name}\0" for size, inode, name in rows)


# disk_usage


def test_disk_usage_fedora_btrfs_reports_each_filesystem_once(commands):
    mounts = [
        {"source": "/dev/nvme0n1p3", "target": "/"},
        {"source": "/dev/nvme0n1p3", "target": "/home"},
        {"source": "/dev/sda1", "target": "/mnt/my data"},
    ]
    commands.reply("df", "-hlT", stdout=FEDORA_DF)
    commands.reply("df", "-ilT", stdout=FEDORA_DF_INODES)
    commands.reply("findmnt", stdout=json.dumps({"filesystems": mounts}))
    commands.reply("btrfs", stdout=BTRFS_USAGE, stderr=BTRFS_WARNING)

    text = run_tool("disk_usage", {}).text
    assert "120G  353G  26% /home" in text
    assert "Device unallocated:\t\t   1.00MiB" in text
    assert "cannot read detailed chunk info" in text
    reports = [argv for argv, _ in commands.calls if argv[0] == "btrfs"]
    assert reports == [
        ["btrfs", "filesystem", "usage", "/"],
        ["btrfs", "filesystem", "usage", "/mnt/my data"],
    ]


def test_disk_usage_btrfs_without_its_tools(commands):
    mounts = {"filesystems": [{"source": "/dev/sda1", "target": "/"}]}
    commands.reply("findmnt", stdout=json.dumps(mounts))
    assert "`btrfs` is not installed" in run_tool("disk_usage", {}).text


def test_disk_usage_ubuntu_ext4_out_of_inodes(commands):
    commands.reply("df", "-hlT", stdout="/dev/sda2 ext4 234G 101G 121G 46% /\n")
    commands.reply("df", "-ilT", stdout="/dev/sda2 ext4 15M 15M 0 100% /\n")
    commands.reply("findmnt", code=1)

    text = run_tool("disk_usage", {}).text
    assert "46% /" in text
    assert "100% /" in text
    assert "Btrfs" not in text


# largest_folders and largest_files


def test_largest_folders_sorts_and_limits(commands, home):
    commands.reply(
        "du",
        stdout=du_output(
            (2048, f"{home}/Music"), (5 * 1024 * 1024, f"{home}/Videos"), (6 * 1024 * 1024, home)
        ),
    )
    text = run_tool("largest_folders", {"path": "home", "count": 2}).text
    assert text.splitlines() == ["## Largest folders in ~", "   6.0 GiB  ~", "   5.0 GiB  ~/Videos"]


def test_largest_folders_sums_up_permission_errors(commands):
    errors = [f"du: cannot read directory '/var/lib/{n}': Permission denied" for n in range(30)]
    errors.append("du: cannot access '/var/tmp/x': No such file or directory")
    commands.reply("du", stdout=du_output((4096, "/var")), stderr="\n".join(errors), code=1)

    text = run_tool("largest_folders", {"path": "/var"}).text
    assert "4.0 MiB  /var" in text
    assert "30 protected folders could not be read" in text
    assert "cannot read directory" not in text
    assert "No such file" not in text


@pytest.mark.parametrize("tool", ["largest_folders", "largest_files"])
def test_scans_keep_partial_results_after_a_timeout(commands, tool):
    partial = {
        "du": du_output((204800, "/var/lib")),
        "find": find_output((200 * MIB, "1:1", "/var/lib")),
    }
    for name, output in partial.items():
        commands.reply(
            name, error=subprocess.TimeoutExpired(name, 60, output=(output + "99").encode())
        )
    text = run_tool(tool, {"path": "/var"}).text
    assert "200.0 MiB  /var/lib" in text
    assert "incomplete" in text


def test_largest_files(commands, home):
    commands.reply(
        "find",
        stdout=find_output(
            (200 * MIB, "1:10", f"{home}/a.iso"),
            (3 * 1024 * MIB, "1:11", f"{home}/vm.img"),
            (3 * 1024 * MIB, "1:11", f"{home}/same-file-hard-linked.img"),
            (4096, "1:12", f"{home}/sparse.img"),
        ),
    )
    text = run_tool("largest_files", {"path": "home"}).text
    assert text.splitlines()[1:] == ["   3.0 GiB  ~/vm.img", " 200.0 MiB  ~/a.iso"]


def test_largest_files_none_found(commands):
    commands.reply("find", stdout="")
    assert "No files this large were found." in run_tool("largest_files", {"path": "/opt"}).text


def test_a_line_break_in_a_file_name_cannot_fake_a_result(commands):
    commands.reply("find", stdout=find_output((200 * MIB, "1:1", "/tmp/x\n9.0 GiB  /fake\x1b[2J")))
    lines = run_tool("largest_files", {"path": "/tmp"}).text.splitlines()
    assert lines[1:] == [" 200.0 MiB  /tmp/x?9.0 GiB  /fake?[2J"]


def test_scans_stay_on_one_filesystem_and_do_not_follow_links(commands, home):
    run_tool("largest_folders", {"path": "home", "depth": 3})
    run_tool("largest_files", {"path": "home", "min_size_mb": 10})
    (du, du_options), (find, find_options) = commands.calls
    assert "-x" in du and "--max-depth=3" in du and du[-1] == home
    assert not {"-L", "--dereference"} & {*du, *find}
    assert "-xdev" in find and find[2] == home
    assert not {"-delete", "-exec", "-execdir", "-ok", "-fprintf"} & set(find)
    assert du_options["timeout"] == find_options["timeout"] == 60


@pytest.mark.parametrize("tool", ["largest_folders", "largest_files"])
@pytest.mark.parametrize(
    "path", ["/", "/etc", "/var/../etc", "/var/", "~", "-x", "", None, ["/var"]]
)
def test_scans_reject_paths_outside_the_allowlist(commands, tool, path):
    result = run_tool(tool, {"path": path})
    assert result.is_error
    assert "path must be one of" in result.text
    assert commands.calls == []


@pytest.mark.parametrize(
    ("tool", "argument", "value"),
    [
        *[("largest_folders", "depth", value) for value in (0, 5, "2", True)],
        *[("largest_folders", "count", value) for value in (0, 51, 2.5)],
        *[("largest_files", "count", value) for value in (0, 51, "10", None)],
        *[("largest_files", "min_size_mb", value) for value in (-1, 9, 100_001, "100M")],
    ],
)
def test_scans_reject_numbers_out_of_range(commands, tool, argument, value):
    result = run_tool(tool, {"path": "/var", argument: value})
    assert result.is_error
    assert f"{argument} must be a whole number" in result.text
    assert commands.calls == []


# disks_and_partitions


@pytest.mark.parametrize(
    ("lsblk", "findmnt"),
    [
        ("nvme0n1p3 part 474G btrfs fedora 26% /home", "/ /dev/nvme0n1p3[/root] btrfs rw,relatime"),
        ("sda2 part 238G ext4  46% /", "/ /dev/sda2 ext4 rw,relatime"),
    ],
    ids=["fedora", "ubuntu"],
)
def test_disks_and_partitions(commands, lsblk, findmnt):
    commands.reply("lsblk", stdout=lsblk + "\n")
    commands.reply("findmnt", stdout=findmnt + "\n")
    text = run_tool("disks_and_partitions", {}).text
    assert lsblk in text
    assert findmnt in text


# cleanup_candidates


def test_cleanup_fedora(commands, home, distro):
    distro("fedora", kernel="7.3.8-300.fc45.x86_64")
    commands.reply(
        "du",
        stdout=du_output((209156, "/var/cache/libdnf5"), (1510872, f"{home}/.cache")),
        stderr="du: cannot access '/home/sam/.local/share/Trash': No such file or directory",
        code=1,
    )
    commands.reply(
        "rpm",
        stdout="kernel-core\t7.3.1-300.fc45.x86_64\t104857600\n"
        "kernel-core\t7.3.4-300.fc45.x86_64\t104857600\n"
        "kernel-core\t7.3.8-300.fc45.x86_64\t104857600\n"
        "kernel-modules\t7.3.8-300.fc45.x86_64\t104857600\n"
        "package kernel-modules-extra is not installed\n",
        code=1,
    )
    commands.reply("journalctl", stdout="Archived and active journals take up 528.1M.\n")
    commands.reply(
        "flatpak",
        "list",
        "--runtime",
        stdout="org.gnome.Platform\tx86_64\t48\t1.0 GB\n"
        "org.gnome.Platform\tx86_64\t46\t900 MB\n"
        "org.gnome.Platform.Locale\tx86_64\t46\t300 MB\n",
    )
    commands.reply(
        "flatpak", "list", "--app", stdout="org.gnome.Maps\torg.gnome.Platform/x86_64/48\n"
    )

    text = run_tool("cleanup_candidates", {}).text
    assert "204.3 MiB  /var/cache/libdnf5" in text
    assert "1.4 GiB  ~/.cache" in text
    assert "200.0 MiB  7.3.8-300.fc45.x86_64 (running now)" in text
    assert "The rest are old." in text
    assert "528.1M" in text
    assert "900 MB  org.gnome.Platform 46" in text
    assert "org.gnome.Platform 48" not in text
    assert "Locale" not in text
    assert "sudo dnf clean packages" in text
    assert "apt" not in text


def test_cleanup_ubuntu(commands, home, distro):
    distro("ubuntu", like="debian", kernel="6.8.0-50-generic")
    commands.reply("du", stdout=du_output((512000, "/var/cache/apt")))
    commands.reply(
        "dpkg-query",
        stdout="linux-image-6.8.0-50-generic\tinstalled\t14336\n"
        "linux-modules-6.8.0-50-generic\tinstalled\t102400\n"
        "linux-modules-extra-6.8.0-50-generic\tinstalled\t102400\n"
        "linux-image-6.8.0-31-generic\tconfig-files\t14336\n"
        "linux-image-generic\tinstalled\t20\n",
    )

    text = run_tool("cleanup_candidates", {}).text
    assert "500.0 MiB  /var/cache/apt" in text
    assert "214.0 MiB  6.8.0-50-generic (running now)" in text
    assert "6.8.0-31" not in text
    assert "Nothing to remove" in text
    assert "`flatpak` is not installed" in text
    assert "sudo apt clean" in text
    assert "dnf" not in text


def test_cleanup_does_not_call_runtimes_unused_if_apps_cannot_be_listed(commands, distro):
    distro("debian")
    commands.reply("flatpak", "list", "--runtime", stdout="org.kde.Platform\tx86_64\t6.8\t1 GB\n")
    commands.reply("flatpak", "list", "--app", stderr="error: broken", code=1)
    text = run_tool("cleanup_candidates", {}).text
    assert "org.kde.Platform" not in text
    assert "error: broken" in text


def test_cleanup_on_an_unsupported_distro(commands, distro):
    distro("arch")
    text = run_tool("cleanup_candidates", {}).text
    assert "not supported yet" in text
    assert "sudo dnf" not in text and "sudo apt" not in text


@pytest.mark.parametrize("name", ["fedora", "ubuntu"])
def test_cleanup_only_runs_commands_that_report(commands, distro, name):
    distro(name)
    commands.reply("flatpak", stdout="")
    run_tool("cleanup_candidates", {})
    allowed = {
        ("du", "-x"),
        ("rpm", "-q"),
        ("dpkg-query", "-W"),
        ("journalctl", "--disk-usage"),
        ("flatpak", "list"),
    }
    ran = {tuple(argv[:2]) for argv, _ in commands.calls}
    assert ran <= allowed
    assert len(ran) == 4
