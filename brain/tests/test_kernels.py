"""Which kernels are kept. The same cases for Tuxly and for the helper, which works it out again."""

import importlib.util
import inspect
from pathlib import Path

import pytest
from kernel_cases import CASES, F44, F45, LOSSES, NEW, U1, U2, U3, Case, files_of, installed, ubuntu

from tuxly_brain.tools import kernels
from tuxly_brain.tools.base import ToolRefused

SOURCE = Path(__file__).parent.parent / "helper" / "tuxly_helper.py"


def _helper():
    spec = importlib.util.spec_from_file_location("tuxly_helper", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HELPER = _helper()
SIDES = pytest.mark.parametrize(
    ("side", "refused"), [(kernels, ToolRefused), (HELPER, HELPER.Refused)], ids=["tuxly", "helper"]
)


@SIDES
@pytest.mark.parametrize("name", CASES)
def test_which_kernels_are_old(name, side, refused):
    case = CASES[name]
    arguments = (case.manager, installed(case), case.running, files_of(case))
    if case.why:
        with pytest.raises(refused, match=case.why):
            side.sort_kernels(*arguments)
        return
    keep, old = side.sort_kernels(*arguments)
    assert (tuple(keep), set(old)) == (case.keep, set(case.old))
    # The two rules, whatever a case says.
    assert case.running in keep and len(set(keep)) == 2
    packages = [package for release in old for package in old[release]]
    assert packages and not [each for each in packages for kept in keep if each.endswith(kept)]
    assert all(any(release.rpartition("-")[0] in each for release in old) for each in packages)


@SIDES
@pytest.mark.parametrize("name", LOSSES)
def test_other_changes_can_not_take_a_needed_kernel(name, side, refused):
    loss = LOSSES[name]
    files = files_of(Case(*loss[:3]))
    owners = side.read_owners(loss.manager, loss.owned or "file /x is not owned by any package", "")
    arguments = (loss.manager, loss.changes, loss.installed, loss.running, files, owners)
    if not loss.why:
        side.check_kernels(*arguments)
        return
    with pytest.raises(refused, match=loss.why):
        side.check_kernels(*arguments)


def test_the_packages_of_an_old_kernel():
    files = files_of(Case("dnf", CASES["three, running the newest"].installed, ""))
    case = CASES["three, running the newest"]
    _, old = kernels.sort_kernels("dnf", installed(case), case.running, files)
    assert old == {
        F44: [
            f"{part}-{F44}"
            for part in ("kernel", "kernel-core", "kernel-devel", "kernel-modules")
            + ("kernel-modules-core", "kernel-modules-extra")
        ]
    }
    case = CASES["Ubuntu, three"]
    _, old = kernels.sort_kernels("apt-get", installed(case), U3, files_of(case))
    names = ("headers", "image", "modules", "modules-extra", "tools")
    assert old[U1] == sorted(["linux-headers-7.0.0-9", *(f"linux-{name}-{U1}" for name in names)])
    # The headers that another kernel shares have to stay.
    output = ubuntu(U1, U2, U3, U1.replace("generic", "lowlatency"))
    _, old = kernels.sort_kernels("apt-get", output, U3, files_of(Case("apt-get", output, U3)))
    assert "linux-headers-7.0.0-9" not in old[U1]


SAME = (
    "boot_files", "read_kernels", "kernel_age", "is_whole", "sort_kernels", "lost_kernels",
    "check_kernels", "belongs_to", "own_files", "read_owners", "check_update", "check_boot_room",
    "other_changes",
)  # fmt: skip


def test_both_copies_are_the_same():
    for name in SAME:
        assert inspect.getsource(getattr(kernels, name)) == inspect.getsource(getattr(HELPER, name))
    constants = {name for name in vars(kernels) if name.isupper()}
    assert constants >= {
        "FEDORA",
        "APT_MAKERS",
        "DNF_NEEDED",
        "BOOT_FILES",
        "KERNEL_QUERIES",
        "REMOVE_KERNELS",
    }
    for name in constants:
        assert getattr(kernels, name) == getattr(HELPER, name), name


def test_files_are_looked_up_and_empty_ones_do_not_count(tmp_path, monkeypatch):
    monkeypatch.setattr(
        kernels, "BOOT_FILES", (f"{tmp_path}/vmlinuz-{{}}", f"{tmp_path}/initrd-{{}}")
    )
    (tmp_path / f"vmlinuz-{F45}").write_text("kernel")
    (tmp_path / f"initrd-{F45}").touch()
    assert kernels.boot_files(F45) == {f"{tmp_path}/vmlinuz-{{}}"}
    assert kernels.boot_files(F44) == set()


@SIDES
def test_an_update_removes_no_kernel(side, refused):
    side.check_update("dnf", [f"+ kernel-core 0:{NEW}", "- oldnet 0:1-1.fc45.noarch"], False)
    side.check_update("apt-get", [f"+ linux-image-{U3} 7.0.0-14.14"], False)
    # Also if there would be enough others.
    for manager, change in (
        ("dnf", f"- kernel-core 0:{F44}"),
        ("dnf", f"- kernel-debug-modules 0:{F44}"),
        ("apt-get", f"- linux-image-{U1} 7.0.0-9.9"),
    ):
        with pytest.raises(refused, match="must not remove any"):
            side.check_update(manager, [change], False)
    with pytest.raises(refused, match="was to be left out"):
        side.check_update("dnf", [f"+ kernel-core 0:{NEW}"], True)
    side.check_update("dnf", ["+ vlc 0:1-1.x86_64"], True)


@SIDES
def test_a_new_kernel_has_to_fit(side, refused, tmp_path, monkeypatch):
    MIB = 1024**2
    monkeypatch.setattr(side, "BOOT", str(tmp_path))
    for name, size in ((f"initramfs-{F45}.img", 192), (f"vmlinuz-{F45}", 18), ("other", 900)):
        with (tmp_path / name).open("wb") as file:
            file.truncate(size * MIB)
    free = [0]
    room = lambda path: type("Room", (), {"f_bavail": free[0], "f_frsize": MIB})  # noqa: E731
    monkeypatch.setattr(side.os, "statvfs", room)
    # Two new ones: 2 * 210, and the biggest file once more.
    for count, needed in ((1, 402), (2, 612)):
        free[0] = needed
        side.check_boot_room(count, F45)
        free[0] = needed - 1
        with pytest.raises(refused, match=f"{needed - 1} MiB free.*{needed} MiB.*old_kernels"):
            side.check_boot_room(count, F45)
    side.check_boot_room(0, F45)
    # Nothing to compare with, but some room is needed.
    free[0] = 100
    with pytest.raises(refused, match="only 100 MiB"):
        side.check_boot_room(1, "7.5.0-mine")
    monkeypatch.setattr(side, "BOOT", str(tmp_path / "gone"))
    with pytest.raises(refused, match="can't be checked"):
        side.check_boot_room(1, F45)


@SIDES
def test_whose_the_running_kernel_is(side, refused, tmp_path, monkeypatch):
    monkeypatch.setattr(side, "OWN_FILES", (f"{tmp_path}/a-{{}}", f"{tmp_path}/b-{{}}"))
    (tmp_path / f"b-{F45}").touch()
    assert side.own_files(F45) == [f"{tmp_path}/b-{F45}"]
    # No owner is an answer, but no answer is not.
    nobody = "dpkg-query: no path found matching pattern /boot/vmlinuz-x"
    assert side.read_owners("apt-get", "", nobody) == set()
    with pytest.raises(refused, match="can't be listed.*locked"):
        side.read_owners("dnf", "", "error: database is locked")


def test_a_list_that_can_not_be_read_is_not_an_empty_one(commands, monkeypatch):
    commands.reply("rpm", stderr="database is locked", code=1)
    with pytest.raises(ToolRefused, match="locked"):
        kernels.guard_kernels("dnf", [f"- kernel-core 0:{F44}"])
    # rpm can't be started at all.
    commands.reply("rpm", error=FileNotFoundError("rpm"))
    with pytest.raises(ToolRefused, match="can't be listed"):
        kernels.guard_kernels("dnf", ["- vlc 0:1-1.x86_64"])
