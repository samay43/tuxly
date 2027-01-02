import platform

import pytest

from tuxly_brain import system_info

LSCPU = """\
Architecture:          x86_64
CPU(s):                16
Model name:            AMD Ryzen 7 7840HS
Model:                 116
"""
FREE = """\
               total        used        free      shared  buff/cache   available
Mem:     15992430592  4499136512  6024175616   100000000  5800000000 11493294080
Swap:     8589930496           0  8589930496
"""
FEDORA_DF = """\
Filesystem     Type      1B-blocks         Used        Avail Use% Mounted on
/dev/nvme0n1p3 btrfs  510405902336 120259084288 388000000000  24% /
/dev/nvme0n1p3 btrfs  510405902336 120259084288 388000000000  24% /home
/dev/nvme0n1p1 vfat      268435456    114036736    154398720  43% /boot/efi
"""
UBUNTU_DF = """\
Filesystem     Type   1B-blocks       Used      Avail Use% Mounted on
/dev/sda2      ext4 52521566208 20000000000 29800000000  41% /
/dev/sdb1      exfat 1000000000   900000000   100000000  90% /media/sam/My Photos
portal         fuse.portal    0          0          0    - /run/user/1000/doc
"""


def test_reports_numbers(commands, monkeypatch):
    commands.reply("lscpu", stdout=LSCPU)
    commands.reply("free", stdout=FREE)
    commands.reply("df", stdout=FEDORA_DF)
    release = {"NAME": "Fedora Linux", "VERSION_ID": "45"}
    monkeypatch.setattr(platform, "freedesktop_os_release", lambda: release)
    monkeypatch.setattr(platform, "release", lambda: "7.3.8-300.fc45.x86_64")
    monkeypatch.setattr(system_info.os, "cpu_count", lambda: 16)
    info = system_info.system_info()
    assert info["distribution"] == {"name": "Fedora Linux", "version": "45"}
    assert info["kernel"] == "7.3.8-300.fc45.x86_64"
    assert info["cpu"] == {"model": "AMD Ryzen 7 7840HS", "threads": 16}
    assert info["memory"] == {"total_bytes": 15992430592, "used_bytes": 4499136512}
    assert [fs["mount_point"] for fs in info["filesystems"]] == ["/", "/home", "/boot/efi"]
    assert info["filesystems"][0] == {
        "mount_point": "/",
        "device": "/dev/nvme0n1p3",
        "type": "btrfs",
        "total_bytes": 510405902336,
        "used_bytes": 120259084288,
        "available_bytes": 388000000000,
        "used_percent": 24,
    }


def test_mount_points_with_spaces_and_empty_filesystems(commands):
    commands.reply("df", stdout=UBUNTU_DF)
    mounts = [fs["mount_point"] for fs in system_info.system_info()["filesystems"]]
    assert mounts == ["/", "/media/sam/My Photos"]


def test_missing_details_are_none(commands, monkeypatch):
    def unreadable():
        raise OSError

    monkeypatch.setattr(platform, "freedesktop_os_release", unreadable)
    info = system_info.system_info()
    assert info["distribution"] == {"name": None, "version": None}
    assert info["cpu"]["model"] is None
    assert info["memory"] == {"total_bytes": None, "used_bytes": None}
    assert info["filesystems"] == []
    assert info["network"] is None


def test_a_distribution_without_a_version(commands, monkeypatch):
    monkeypatch.setattr(platform, "freedesktop_os_release", lambda: {"NAME": "Debian GNU/Linux"})
    assert system_info.system_info()["distribution"]["version"] is None


# Printed by nmcli 1.58 on Fedora, with another name for the network.
WIFI = """\
wifi:connected:Cafe\\: 5 GHz
loopback:connected (externally):lo
wifi-p2p:disconnected:
ethernet:unavailable:
"""


def connection(kind, state="connected", name=None):
    return {"type": kind, "state": state, "name": name}


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (WIFI, [connection("wifi", name="Cafe: 5 GHz")]),
        (
            "ethernet:connected:Wired connection 1\nwifi:disconnected:\n"
            "bridge:connected (externally):docker0\nethernet:unmanaged:\n",
            [connection("ethernet")],
        ),
        ("wifi:disconnected:\nethernet:unavailable:\nloopback:unmanaged:\n", []),
        (
            "wifi:connecting (getting IP configuration):Home\n",
            [connection("wifi", "connecting", "Home")],
        ),
        ("wifi:connected:a\x1b[31m\u202eb\n", [connection("wifi", name="a\ufffd[31m\ufffdb")]),
        (
            "wifi:connected:a\u2028ethernet:connected:b\x85c\n",
            [connection("wifi", name="a\ufffdethernet:connected:b\ufffdc")],
        ),
        # Another program looks after the network, so NetworkManager doesn't know.
        ("ethernet:unmanaged:\nloopback:unmanaged:\n", None),
    ],
)
def test_the_network(commands, output, expected):
    commands.reply("nmcli", stdout=output)
    assert system_info.system_info()["network"] == expected


def test_networkmanager_is_not_running(commands):
    commands.reply("nmcli", stderr="Error: NetworkManager is not running.\n", code=8)
    assert system_info.system_info()["network"] is None
