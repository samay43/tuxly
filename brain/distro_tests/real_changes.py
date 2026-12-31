"""Lets the root helper make its maintenance changes for real, on a system that is thrown away.

`scripts/distro-tests.sh maintenance` starts this as root, after everything else. The kernels are
tiny packages that it makes itself, because a container has none. Only one thing about the helper is
replaced: which kernel is running, since that is the one of the host.
"""

import glob
import importlib.util
import json
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

HELPER = Path(__file__).parent.parent / "helper" / "tuxly_helper.py"
FEDORA = platform.freedesktop_os_release()["ID"] == "fedora"
KERNELS = (
    ("7.3.4-200.fc44.x86_64", "7.3.8-300.fc45.x86_64", "7.3.10-300.fc45.x86_64")
    if FEDORA
    else ("7.0.0-9-generic", "7.0.0-12-generic", "7.0.0-14-generic")
)
OLDEST, OTHER, NEWEST = KERNELS
COMING, BROKEN = (
    ("7.4.1-300.fc45.x86_64", "7.4.2-300.fc45.x86_64")
    if FEDORA
    else ("7.0.0-15-generic", "7.0.0-16-generic")
)
# With this, dnf keeps several of them, and removes the oldest one when there are too many.
SEVERAL = "Provides: installonlypkg(kernel)"
SPEC = """\
Name: {name}
Version: {version}
Release: {release}
Summary: A made-up package for Tuxly's tests
License: GPL-3.0-only
Vendor: Fedora Project
{more}
%description
Not a real kernel.
%install
{install}
%files
{files}
"""


def sh(*argv: str) -> str:
    done = subprocess.run(argv, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        sys.exit(f"{argv} exited with code {done.returncode}:\n{done.stdout}\n{done.stderr}")
    return done.stdout


def _files(kernel: str) -> list[str]:
    image = "initramfs-{}.img" if FEDORA else "initrd.img-{}"
    modules = f"/usr/lib/modules/{kernel}"
    own = [f"{modules}/vmlinuz"] if FEDORA else []
    return [
        f"/boot/vmlinuz-{kernel}",
        f"/boot/{image.format(kernel)}",
        f"{modules}/modules.dep",
    ] + own


def _rpm(folder: Path, name: str, kernel: str, files: list[str], more: str = "") -> None:
    version, _, rest = kernel.partition("-")
    lines = [f"install -D /etc/os-release %{{buildroot}}{file}" for file in files]
    spec = folder / f"{name}.spec"
    spec.write_text(
        SPEC.format(
            name=name,
            version=version,
            release=rest.removesuffix(".x86_64"),
            more=more,
            install="\n".join(lines),
            files="\n".join(files),
        )
    )
    sh("rpmbuild", "-bb", "--quiet", "--define", f"_topdir {folder}", str(spec))


def _deb(folder: Path, name: str, files: list[str], more: str = "") -> None:
    tree = folder / name
    (tree / "DEBIAN").mkdir(parents=True)
    (tree / "DEBIAN/control").write_text(
        f"Package: {name}\nVersion: 7.0.0\nArchitecture: amd64\n"
        f"Maintainer: Canonical Kernel Team <kernel-team@lists.ubuntu.com>\n{more}"
        "Description: A made-up package for Tuxly's tests\n"
    )
    for file in files:
        path = tree / file.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Not a real kernel.\n")
    sh("dpkg-deb", "--build", "--root-owner-group", str(tree), str(folder / f"{name}.deb"))


def _kernel(folder: Path, kernel: str, files: list[str]) -> None:
    if FEDORA:
        _rpm(folder, "kernel-core", kernel, files, SEVERAL)
    else:
        _deb(folder, f"linux-image-{kernel}", files)


def install_kernels(folder: Path) -> None:
    """Three kernels, and a driver that was built for the oldest one."""
    for kernel in KERNELS:
        _kernel(folder, kernel, _files(kernel))
    driver = [f"/usr/lib/modules/{OLDEST}/extra/test.ko"]
    if FEDORA:
        needs = f"Requires: kernel-core = {OLDEST.removesuffix('.x86_64')}"
        _rpm(folder, f"kmod-test-{OLDEST}", "1.0-1.fc44.x86_64", driver, needs)
        # As dnf does, several versions next to each other.
        sh("rpm", "-i", "--nosignature", *glob.glob(f"{folder}/RPMS/*/*.rpm"))
    else:
        _deb(folder, f"test-driver-{OLDEST}", driver, f"Depends: linux-image-{OLDEST}\n")
        sh("dpkg", "--install", *glob.glob(f"{folder}/*.deb"))


def update_kernels(helper, ask, folder: Path) -> None:
    """An update that brings a new kernel. This one comes from a file and not from a repository."""
    manager = helper.package_manager()
    options = helper.UPGRADE[manager]

    def comes(kernel: str, files: list[str]) -> str:
        _kernel(folder, kernel, files)
        [file] = [*folder.glob(f"RPMS/*/*{kernel}*.rpm"), *folder.glob(f"*{kernel}*.deb")]
        kept = [option for option in options if option.startswith("--setopt")]
        helper.UPGRADE[manager] = [*kept, "install", str(file)]
        return str(file)

    file = comes(COMING, _files(COMING))
    if FEDORA:
        # So that this proves something: dnf does remove one if it is not told otherwise.
        usual = helper.preview("dnf", ["--setopt=installonly_limit=2", "install", file])
        assert f"- kernel-core 0:{OTHER}" in usual, usual
    planned = helper.preview(manager, helper.UPGRADE[manager])
    assert len(planned) == 1 and planned[0].startswith("+ "), planned
    message = ask("upgrade_packages", changes=planned, without_kernel=False)
    assert "NOT CHECKED" not in message, message
    for kernel in (OTHER, NEWEST, COMING):
        assert helper.is_whole(kernel, NEWEST, helper.boot_files), kernel
    # One without the file that the computer needs first.
    comes(BROKEN, [file for file in _files(BROKEN) if "init" not in file])
    planned = helper.preview(manager, helper.UPGRADE[manager])
    try:
        ask("upgrade_packages", changes=planned, without_kernel=False)
    except helper.Unfinished as error:
        assert f"DON'T RESTART YET. The kernel {BROKEN} is incomplete" in str(error), error
    else:
        sys.exit("Nobody noticed that the new kernel is incomplete.")
    helper.UPGRADE[manager] = options
    print(f"Kernels: {COMING} came, and the others stayed. {BROKEN} is known to be incomplete.")


def load_helper():
    spec = importlib.util.spec_from_file_location("tuxly_helper", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.running_kernel = lambda: NEWEST
    return module


def main() -> None:
    if os.geteuid() != 0 or os.environ.get("TUXLY_DISTRO_TESTS") != "1":
        sys.exit(
            "Only for the container of scripts/distro-tests.sh, because it changes the system."
        )
    helper = load_helper()
    manager = helper.package_manager()

    def ask(action: str, **fields) -> str:
        request = {"version": helper.VERSION, "action": action, **fields}
        return helper.handle(json.dumps(request))["message"]

    def refused(why: str, action: str, **fields) -> None:
        try:
            ask(action, **fields)
        except helper.Refused as error:
            assert why in str(error), error
        else:
            sys.exit(f"{action} was not refused: {fields}")

    # Updates: exactly the ones that were shown, and no others.
    if manager == "apt-get":
        ask("refresh_packages")
    planned = helper.preview(manager, helper.UPGRADE[manager])
    refused(
        "not what was approved",
        "upgrade_packages",
        changes=[*planned, "+ tuxly-gone 1.0-1"],
        without_kernel=False,
    )
    # What a full /boot would leave out, which is no package that isn't a kernel's own.
    fewer = helper.preview(manager, helper.UPGRADE_WITHOUT_KERNEL[manager])
    assert set(fewer) <= set(planned), fewer
    assert manager != "dnf" or all("kernel" in change for change in set(planned) - set(fewer))
    if planned:
        ask("upgrade_packages", changes=planned, without_kernel=False)
        assert helper.preview(manager, helper.UPGRADE[manager]) == []
    print(f"Updates: {len(planned)} changes were made.")

    # Kernels
    with tempfile.TemporaryDirectory() as folder:
        install_kernels(Path(folder))
    output = helper.installed_kernels(manager)
    keep, old = helper.sort_kernels(manager, output, NEWEST, helper.boot_files)
    assert (list(keep), list(old)) == ([NEWEST, OTHER], [OLDEST]), (keep, old)
    removed = helper.preview(manager, [*helper.REMOVE_KERNELS[manager], *old[OLDEST]])
    # The package manager says itself that the driver goes too.
    assert len(removed) == 2 and all(change.startswith("- ") for change in removed), removed
    refused("not what was approved", "remove_kernels", releases=[OLDEST], changes=removed[:1])
    refused("The old kernels are now", "remove_kernels", releases=[OTHER], changes=removed)
    for kernel in KERNELS:
        assert helper.is_whole(kernel, NEWEST, helper.boot_files), kernel
    ask("remove_kernels", releases=[OLDEST], changes=removed)
    assert not helper.boot_files(OLDEST)
    for kernel in (OTHER, NEWEST):
        assert helper.is_whole(kernel, NEWEST, helper.boot_files), kernel
    refused("no old kernels", "remove_kernels", releases=[OLDEST], changes=removed)
    # Nor in another way.
    package = "kernel-core" if FEDORA else f"linux-image-{OTHER}"
    removed = helper.preview(manager, ["remove", package])
    refused("kernel", "remove_packages", packages=[package], changes=removed)
    assert all(helper.boot_files(kernel) for kernel in (OTHER, NEWEST))
    print(f"Kernels: {OLDEST} was removed, {OTHER} and {NEWEST} are still there.")
    with tempfile.TemporaryDirectory() as folder:
        update_kernels(helper, ask, Path(folder))

    # The package cache
    def cached() -> list[str]:
        folders = "/var/cache/libdnf5/*/packages/*.rpm", "/var/cache/apt/archives/*.deb"
        return [file for folder in folders for file in glob.glob(folder)]

    if FEDORA:
        sh("dnf", "-y", "--setopt=keepcache=1", "install", "fakeroot")
    else:
        # Again, because the commands of the guide can have installed it already. The image is set
        # up to throw downloads away.
        keep = ("-o", "APT::Keep-Downloaded-Packages=true")
        sh("apt-get", "-y", *keep, "--reinstall", "--download-only", "install", "fakeroot")
    before = cached()
    assert before, "Nothing was kept in the cache, so this would prove nothing."
    ask("clean_package_cache")
    assert cached() == []
    print(f"Package cache: {len(before)} files were removed.")

    # There are too few logs here to remove any, so this only shows that the command is right.
    print(f"Logs: {ask('shrink_logs') or 'no message'}")


if __name__ == "__main__":
    main()
