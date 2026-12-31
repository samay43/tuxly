"""What has to happen to which kernels. Tuxly and its root helper both have to pass all of these."""

import re
from typing import NamedTuple

FEDORA, UBUNTU = "Fedora Project", "Ubuntu Kernel Team <kernel-team@lists.ubuntu.com>"
CANONICAL = "Canonical Kernel Team <kernel-team@lists.ubuntu.com>"
DEBIAN = "Debian Kernel Team <debian-kernel@lists.debian.org>"
# As on Fedora 45. The older one is from before the upgrade to it.
F44, F45, NEW = "7.3.4-200.fc44.x86_64", "7.3.8-300.fc45.x86_64", "7.3.10-300.fc45.x86_64"
NEWEST = "7.4.0-300.fc45.x86_64"
U1, U2, U3 = "7.0.0-9-generic", "7.0.0-12-generic", "7.0.0-14-generic"
D1, D2, D3 = "6.12.9+deb13-amd64", "6.12.41+deb13-amd64", "6.12.43+deb13-amd64"
DNF_PARTS = (
    "kernel", "kernel-core", "kernel-devel", "kernel-modules", "kernel-modules-core",
    "kernel-modules-extra",
)  # fmt: skip
DNF_FILES = {
    "/boot/vmlinuz-{}",
    "/boot/initramfs-{}.img",
    "/lib/modules/{}/vmlinuz",
    "/lib/modules/{}/modules.dep",
}
APT_FILES = {"/boot/vmlinuz-{}", "/boot/initrd.img-{}", "/lib/modules/{}/modules.dep"}


def fedora(*releases: str, maker: str = FEDORA, parts: tuple[str, ...] = DNF_PARTS) -> str:
    return "".join(f"{part}\t{release}\t{maker}\n" for release in releases for part in parts)


def ubuntu(*releases: str, maker: str = UBUNTU, status: str = "installed") -> str:
    lines = []
    for release in releases:
        lines += [f"linux-image-{release}\t{status}\t{CANONICAL if maker == UBUNTU else maker}"]
        lines += [
            f"{name}-{release}\t{status}\t{maker}"
            for name in ("linux-modules", "linux-modules-extra", "linux-headers", "linux-tools")
        ]
        shared = release.rpartition("-")[0]
        lines += [f"linux-headers-{shared}\t{status}\t{maker}"]
    return "".join(f"{line}\n" for line in lines)


# What else is on the list, and has to be left alone.
FEDORA_REST = (
    f"kernel-headers\t7.3.3-300.fc45.x86_64\t{FEDORA}\n"
    f"kernel-srpm-macros\t1.0-30.fc45.noarch\t{FEDORA}\n"
    f"kernel-tools\t{F44}\t{FEDORA}\nkernel-tools-libs\t{F44}\t{FEDORA}\n"
)
UBUNTU_REST = (
    f"linux-image-generic\tinstalled\t{UBUNTU}\nlinux-generic\tinstalled\t{UBUNTU}\n"
    f"linux-firmware\tinstalled\t{UBUNTU}\nlinux-libc-dev\tinstalled\t{UBUNTU}\n"
    f"linux-base\tinstalled\t{DEBIAN}\nlinux-sound-base\tinstalled\tSomeone <a@example.org>\n"
)


class Case(NamedTuple):
    """`old` are the ones to remove, and `why` is a part of the message when nothing may go.

    `files` says which files of a kernel are there, where that isn't all of them.
    """

    manager: str
    installed: str
    running: str
    keep: tuple[str, ...] = ()
    old: tuple[str, ...] = ()
    why: str = ""
    files: dict[str, set[str]] = {}  # noqa: RUF012


GONE = "is not one of the installed kernels"
ALONE = "no other complete kernel"
TWO = "only the running one and its fallback"
CASES = {
    # Fedora
    "three, running the newest": Case("dnf", fedora(F44, F45, NEW), NEW, (NEW, F45), (F44,)),
    "the list has another order": Case("dnf", fedora(NEW, F44, F45), NEW, (NEW, F45), (F44,)),
    "running the oldest": Case("dnf", fedora(F44, F45, NEW), F44, (F44, NEW), (F45,)),
    "running one in the middle": Case("dnf", fedora(F44, F45, NEW), F45, (F45, NEW), (F44,)),
    "four": Case("dnf", fedora(F44, F45, NEW, NEWEST), F45, (F45, NEWEST), (F44, NEW)),
    "7.3.10 is newer than 7.3.8": Case("dnf", fedora(F45, NEW, F44), F44, (F44, NEW), (F45,)),
    "only one": Case("dnf", fedora(F45), F45, why=ALONE),
    "only two": Case("dnf", fedora(F44, F45), F45, why=TWO),
    "only two, running the older": Case("dnf", fedora(F44, F45), F44, why=TWO),
    "the running one is gone": Case(
        "dnf", fedora(F44, F45, NEW), "7.2.1-200.fc44.x86_64", why=GONE
    ),
    "the running one lost its main package": Case(
        "dnf",
        fedora(F44, F45) + fedora(NEW, parts=("kernel-devel", "kernel-modules")),
        NEW,
        why=GONE,
    ),
    "running a self-built one": Case("dnf", fedora(F44, F45, NEW), "7.5.0-rc2-mine", why=GONE),
    "running the debug variant": Case("dnf", fedora(F44, F45, NEW), f"{NEW}+debug", why=GONE),
    "running one from Copr": Case(
        "dnf",
        fedora(F44, F45) + fedora(NEW, maker="Fedora Copr - user someone"),
        NEW,
        why=GONE,
    ),
    "one from Copr is no fallback, and stays": Case(
        "dnf", fedora(F45) + fedora(F44, NEW, maker="Fedora Copr - user someone"), F45, why=ALONE
    ),
    "one from Copr next to three": Case(
        "dnf",
        fedora(F44, F45, NEW) + fedora("7.3.1-cachyos1.fc45.x86_64", maker="Copr"),
        NEW,
        (NEW, F45),
        (F44,),
    ),
    "the newest other one is incomplete": Case(
        "dnf",
        fedora(F44, F45, NEW),
        F45,
        why=TWO,
        files={NEW: DNF_FILES - {"/boot/initramfs-{}.img"}},
    ),
    "the only other one is incomplete": Case(
        "dnf", fedora(F44, F45), F45, why=ALONE, files={F44: DNF_FILES - {"/boot/vmlinuz-{}"}}
    ),
    "an incomplete old one can go": Case(
        "dnf", fedora(F44, F45, NEW), NEW, (NEW, F45), (F44,), files={F44: set()}
    ),
    "no files can be seen at all": Case(
        "dnf", fedora(F44, F45, NEW), NEW, why=ALONE, files=dict.fromkeys((F44, F45, NEW), set())
    ),
    # Ubuntu and Debian
    "Ubuntu, three": Case("apt-get", ubuntu(U1, U2, U3), U3, (U3, U2), (U1,)),
    "Ubuntu, running the oldest": Case("apt-get", ubuntu(U1, U2, U3), U1, (U1, U3), (U2,)),
    "Ubuntu, only one": Case("apt-get", ubuntu(U3), U3, why=ALONE),
    "Ubuntu, only two": Case("apt-get", ubuntu(U2, U3), U3, why=TWO),
    "Ubuntu, the running one is gone": Case("apt-get", ubuntu(U2, U3), U1, why=GONE),
    "Ubuntu, only the settings of the running one are left": Case(
        "apt-get", ubuntu(U2, U3) + ubuntu(U1, status="config-files"), U1, why=GONE
    ),
    "Ubuntu, one that is half installed is no fallback": Case(
        "apt-get", ubuntu(U2) + ubuntu(U3, status="half-configured"), U2, why=ALONE
    ),
    "Ubuntu, one from Liquorix is no fallback, and stays": Case(
        "apt-get",
        ubuntu(U3) + ubuntu("7.3.1-1-liquorix-amd64", maker="Steven Barrett <a@example.org>"),
        U3,
        why=ALONE,
    ),
    "Ubuntu, self-built next to three": Case(
        "apt-get",
        ubuntu(U1, U2, U3) + "linux-image-6.9.0-mine\tinstalled\troot <root@localhost>\n",
        U3,
        (U3, U2),
        (U1,),
    ),
    "Debian, 41 is newer than 9": Case(
        "apt-get", ubuntu(D1, D2, D3, maker=DEBIAN), D3, (D3, D2), (D1,)
    ),
}


def installed(case: Case) -> str:
    return case.installed + (FEDORA_REST if case.manager == "dnf" else UBUNTU_REST)


def files_of(case: Case):
    """Stands in for `boot_files`. A kernel that isn't installed has no files."""
    everything = DNF_FILES if case.manager == "dnf" else APT_FILES

    def files(release: str) -> set[str]:
        there = re.search(rf"[-\t]{re.escape(release)}\t", case.installed) is not None
        return case.files.get(release, everything if there else set())

    return files


class Loss(NamedTuple):
    """A change that would take kernels away. `why` is empty if that is fine.

    `owned` is what the package manager says about the files of the running kernel.
    """

    manager: str
    installed: str
    running: str
    changes: tuple[str, ...]
    why: str = ""
    owned: str = ""


def gone(*releases: str, part: str = "kernel-core") -> tuple[str, ...]:
    return tuple(f"- {part} 0:{release}" for release in releases)


def come(release: str) -> str:
    return f"+ kernel-core 0:{release}"


RUNNING, FALLBACK = "remove the running kernel", "needed to fall back on"
READ = "can't be read"
LOSSES = {
    "the version can't be read": Loss("dnf", fedora(F44, F45, NEW), NEW, ("- kernel-core ",), READ),
    "the version has no epoch": Loss(
        "dnf", fedora(F44, F45, NEW), NEW, (f"- kernel-core {F44}",), READ
    ),
    "one with another name that owns the running one": Loss(
        "dnf",
        fedora(F44, F45),
        "7.4.1-acme1",
        ("- kernel-acme 0:7.4.1-1.acme.x86_64",),
        RUNNING,
        "kernel-acme 0:7.4.1-1.acme.x86_64\n"
        "error: file /boot/vmlinuz-7.4.1-acme1: No such file or directory\n",
    ),
    "Debian, an unsigned one that is running": Loss(
        "apt-get",
        ubuntu(D1, D2, maker=DEBIAN),
        D3,
        (f"- linux-image-{D3}-unsigned 6.12.43-1",),
        RUNNING,
        f"linux-image-{D3}-unsigned: /boot/vmlinuz-{D3}\n",
    ),
    "Ubuntu, one of several owners": Loss(
        "apt-get",
        ubuntu(U1, U2, U3),
        U3,
        ("- acme-boot:amd64 1.0",),
        RUNNING,
        f"linux-modules-{U3}, acme-boot:amd64: /lib/modules/{U3}/modules.builtin\n",
    ),
    "nothing about kernels": Loss("dnf", fedora(F45), F45, ("- vlc 1:3.0-1.fc45.x86_64",)),
    "a new one is nothing to fall back on yet": Loss(
        "dnf", fedora(F44, F45), F45, (*gone(F44), come(NEW)), FALLBACK
    ),
    "the oldest of three, and a new one": Loss(
        "dnf", fedora(F44, F45, NEW), NEW, (*gone(F44), come(NEWEST))
    ),
    "the last fallback": Loss("dnf", fedora(F44, F45), F45, gone(F44), FALLBACK),
    "the running one": Loss("dnf", fedora(F44, F45, NEW), F44, gone(F44), RUNNING),
    "the running one, though a new one comes": Loss(
        "dnf", fedora(F44, F45), F44, (*gone(F44), come(NEW)), RUNNING
    ),
    "a part of the running one": Loss(
        "dnf", fedora(F44, F45), F45, gone(F45, part="kernel-modules"), RUNNING
    ),
    "the debug variant that is running": Loss(
        "dnf", fedora(F44, F45), f"{F45}+debug", gone(F45, part="kernel-debug-core"), RUNNING
    ),
    "one of three": Loss("dnf", fedora(F44, F45, NEW), NEW, gone(F44)),
    "two of three": Loss("dnf", fedora(F44, F45, NEW), NEW, gone(F44, F45), FALLBACK),
    "what is not needed to start": Loss(
        "dnf", fedora(F44, F45), F45, gone(F44, part="kernel-devel")
    ),
    "the running one is gone, and one of two goes": Loss(
        "dnf", fedora(F45, NEW), F44, gone(F45), FALLBACK
    ),
    "the running one is gone, and one of three goes": Loss(
        "dnf", fedora(F45, NEW, NEWEST), F44, gone(F45)
    ),
    "the running one is gone, and the only one is replaced": Loss(
        "dnf", fedora(F45), F44, (*gone(F45), come(NEWEST)), FALLBACK
    ),
    "one from Copr doesn't count": Loss(
        "dnf", fedora(F44, F45) + fedora(NEW, maker="Copr"), F45, gone(F44), FALLBACK
    ),
    "Ubuntu, the running one": Loss(
        "apt-get", ubuntu(U1, U2, U3), U2, (f"- linux-image-{U2} 7.0.0-12.12",), RUNNING
    ),
    "Ubuntu, the drivers of the running one": Loss(
        "apt-get", ubuntu(U1, U2, U3), U2, (f"- linux-modules-extra-{U2} 7.0.0-12.12",), RUNNING
    ),
    "Ubuntu, an unsigned one that is running": Loss(
        "apt-get", ubuntu(U1, U2, U3), U2, (f"- linux-image-unsigned-{U2} 7.0.0-12.12",), RUNNING
    ),
    "Ubuntu, the last fallback": Loss(
        "apt-get", ubuntu(U2, U3), U3, (f"- linux-image-{U2} 7.0.0-12.12",), FALLBACK
    ),
    "Ubuntu, one of three": Loss(
        "apt-get", ubuntu(U1, U2, U3), U3, (f"- linux-image-{U1} 7.0.0-9.9",)
    ),
    "Ubuntu, a driver that is not a part of it": Loss(
        "apt-get", ubuntu(U2, U3), U3, (f"- linux-modules-nvidia-620-{U3} 7.0.0-14.14",)
    ),
}
