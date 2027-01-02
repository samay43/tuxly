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
import time
from pathlib import Path

HELPER = Path(__file__).parent.parent / "helper" / "tuxly_helper.py"
DISTRIBUTION = platform.freedesktop_os_release()["ID"]
FEDORA = DISTRIBUTION == "fedora"
ALL = {
    "fedora": [f"7.3.{number}-300.fc45.x86_64" for number in (4, 8, 10, 11, 12)],
    "ubuntu": [f"7.0.0-{number}-generic" for number in (9, 12, 14, 15, 16)],
    "debian": [f"6.12.{number}+deb13-amd64" for number in (9, 43, 48, 57, 63)],
}[DISTRIBUTION]
OLDEST, OTHER, NEWEST, COMING, BROKEN = ALL
KERNELS = (OLDEST, OTHER, NEWEST)
MAKER = {
    "ubuntu": "Canonical Kernel Team <kernel-team@lists.ubuntu.com>",
    "debian": "Debian Kernel Team <debian-kernel@lists.debian.org>",
}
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


def sh(*argv: str, stdin: str = "") -> str:
    done = subprocess.run(argv, input=stdin, capture_output=True, text=True, check=False)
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
        f"Maintainer: {MAKER[DISTRIBUTION]}\n{more}"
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


def archived_logs() -> dict[str, int]:
    """The logs that journald has put away, each with its size on the disk."""
    files = glob.glob("/run/log/journal/**/*@*.journal", recursive=True)
    files += glob.glob("/var/log/journal/**/*@*.journal", recursive=True)
    return {file: os.stat(file).st_blocks * 512 for file in files}


def write_logs() -> None:
    """Some real logs. journald runs here, and puts its file away each time it is told to."""
    for number in range(4):
        # Random, so that it can't be compressed much.
        lines = "".join(f"{os.urandom(12_000).hex()}\n" for _ in range(500))
        end = f"the end of log {number}"
        sh("systemd-cat", "-t", "tuxly-logs", stdin=f"{lines}{end}\n")
        for _ in range(150):
            if end in sh("journalctl", "-t", "tuxly-logs", "-n", "1", "-o", "cat"):
                break
            time.sleep(0.2)
        else:
            sys.exit("journald did not write the logs.")
        if number < 3:
            sh("journalctl", "--rotate")


def shrink_logs(helper, ask) -> None:
    write_logs()
    before = archived_logs()
    assert len(before) >= 3, before
    # The real limit is far more than anyone wants to write here.
    helper.LOGS_TO_KEEP = "12M"
    message = ask("shrink_logs")
    after = archived_logs()
    freed = sum(before.values()) - sum(after.values())
    assert freed > 0 and after.keys() < before.keys(), (before, after, message)
    # The newest entries are in the active file, which is never removed.
    assert "the end of log 3" in sh("journalctl", "-t", "tuxly-logs", "-n", "1", "-o", "cat")
    print(
        f"Logs: {len(before) - len(after)} of {len(before)} archived files were removed, and "
        f"{freed / 1024**2:.1f} MiB freed. The active one is still there."
    )


def refresh_without_internet(helper, ask) -> None:
    """apt itself ends without an error then."""
    settings = Path("/etc/apt/apt.conf.d/zz-tuxly-no-internet")
    nowhere = "http://127.0.0.1:1"
    settings.write_text(
        f'Acquire::http::Proxy "{nowhere}";\nAcquire::https::Proxy "{nowhere}";\n'
        'Acquire::Retries "0";\n'
    )
    try:
        plain = helper.execute(["apt-get", "update"])
        ask("refresh_packages")
    except helper.Unfinished as error:
        assert "NOT all lists" in str(error) and "No answer from: http" in str(error), error
        print(f"Lists: apt ended with code {plain.returncode}, and Tuxly says: {error}")
    else:
        sys.exit("Nobody noticed that there is no internet.")
    finally:
        settings.unlink()


def restore_a_file(helper) -> None:
    """Here as root, so with an owner that only root can give back."""
    file = Path("/etc/systemd/logind.conf.d/tuxly.conf")
    file.parent.mkdir(exist_ok=True)
    old, new = "[Login]\nHandleLidSwitch=lock\n", "[Login]\nHandleLidSwitch=ignore\n"
    file.write_text(old)
    os.chown(file, 12, 34)
    file.chmod(0o604)

    def do(action: str, **fields) -> dict:
        return helper.handle(json.dumps({"version": helper.VERSION, "action": action, **fields}))

    sha = [helper.digest(text.encode()) for text in (old, new)]
    done = do("write_file", path=str(file), content=new, expected_sha256=sha[0])
    assert file.read_text() == new
    # Another program, such as an installer, writes the same file as its own.
    os.chown(file, 0, 0)
    file.chmod(0o600)
    do("restore_file", undo=done["undo"], current_sha256=sha[1], old_sha256=sha[0])
    now = file.stat()
    assert file.read_text() == old
    assert (now.st_uid, now.st_gid, now.st_mode & 0o7777) == (12, 34, 0o604), now
    file.unlink()
    done = do("write_file", path=str(file), content=new, expected_sha256=None)
    do("restore_file", undo=done["undo"], current_sha256=sha[1], old_sha256=None)
    assert not file.exists()
    print("Config files: one was restored with its owner, and a new one was removed.")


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
        refresh_without_internet(helper, ask)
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

    shrink_logs(helper, ask)
    restore_a_file(helper)


if __name__ == "__main__":
    main()
