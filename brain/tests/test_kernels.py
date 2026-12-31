"""Which kernels are kept. The same cases for Tuxly and for the helper, which works it out again."""

import importlib.util
import inspect
from pathlib import Path

import pytest
from kernel_cases import CASES, F44, F45, LOSSES, U1, U2, U3, Case, files_of, installed, ubuntu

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
    arguments = (loss.manager, loss.changes, loss.installed, loss.running, files)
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
    "check_kernels", "belongs_to", "other_changes",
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


def test_a_list_that_can_not_be_read_is_not_an_empty_one(commands, monkeypatch):
    commands.reply("rpm", stderr="database is locked", code=1)
    with pytest.raises(ToolRefused, match="locked"):
        kernels.guard_kernels("dnf", [f"- kernel-core 0:{F44}"])
