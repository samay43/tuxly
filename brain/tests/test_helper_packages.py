"""What the root helper does with packages and kernels. Nothing here runs a package manager."""

import json
import subprocess
import sys
import time

import pytest
from kernel_cases import DNF_FILES, F44, F45, FEDORA_REST, NEW, U1, U2, U3, fedora, ubuntu
from test_helper import helper  # noqa: F401

from tuxly_brain.tools import system_packages

# As dnf prints it on Fedora 45, but shorter. An update removes the oldest kernel by itself.
DNF_UPGRADE = f"""\
Package                    Arch   Version                  Repository          Size
Removing:
 kernel                    x86_64 0:7.3.4-200.fc44         updates         0.0   B
 kernel-core               x86_64 0:7.3.4-200.fc44         updates       102.4 MiB
Removing dependent packages:
 kmod-nvidia-{F44}         x86_64 3:620.70.06-1.fc44       @commandline   12.0 MiB
Upgrading:
 ImageMagick               x86_64 1:7.1.2.38-2.fc45        updates        87.7 KiB
   replacing ImageMagick   x86_64 1:7.1.2.36-1.fc45        updates        88.0 KiB
 newnet                    noarch 0:2-1.fc45               updates         6.2 MiB
   replacing oldnet        noarch 0:1-1.fc45               fedora          6.2 MiB
Installing:
 kernel                    x86_64 0:7.3.10-300.fc45        updates         0.0   B
 kernel-core               x86_64 0:7.3.10-300.fc45        updates       102.4 MiB
Skipping packages with broken dependencies:
 broken                    x86_64 0:9-1.fc45               updates         1.0 MiB

Transaction Summary:
 Installing:         2 packages
 Removing:           3 packages
"""
UPGRADE = [
    "+ ImageMagick 1:7.1.2.38-2.fc45.x86_64",
    f"+ kernel 0:{NEW}",
    f"+ kernel-core 0:{NEW}",
    "+ newnet 0:2-1.fc45.noarch",
    f"- kernel 0:{F44}",
    f"- kernel-core 0:{F44}",
    f"- kmod-nvidia-{F44} 3:620.70.06-1.fc44.x86_64",
    "- oldnet 0:1-1.fc45.noarch",
]
APT_UPGRADE = f"""\
Reading package lists...
The following NEW packages will be installed:
  linux-image-{U3}
Inst libc6 [2.43-2ubuntu1] (2.43-2ubuntu1.1 Ubuntu:26.04/resolute-updates [amd64]) []
Inst libc6:i386 [2.43-2ubuntu1] (2.43-2ubuntu1.1 Ubuntu:26.04/resolute-updates [i386])
Inst linux-image-{U3} (7.0.0-14.14 Ubuntu:26.04/resolute-updates, Ubuntu:26.04/x [amd64])
Conf libc6 (2.43-2ubuntu1.1 Ubuntu:26.04/resolute-updates [amd64])
Remv old:i386 [1.0~rc1]
"""


@pytest.fixture
def system(helper, monkeypatch):  # noqa: F811
    """A made-up computer. `answers` has what its package manager says to a question."""
    helper.answers = {"rpm": (0, fedora(F44, F45) + FEDORA_REST, ""), "dnf": (1, DNF_UPGRADE, "")}
    helper.asked = []

    def look(argv, timeout=0):
        helper.asked.append(argv)
        return helper.answers[argv[0]]

    helper.release = F45
    helper.missing = set()
    monkeypatch.setattr(helper, "look", look)
    monkeypatch.setattr(helper, "running_kernel", lambda: helper.release)
    monkeypatch.setattr(
        helper, "boot_files", lambda release: set() if release in helper.missing else DNF_FILES
    )
    return helper


def ask(helper, action, **fields):  # noqa: F811
    return helper.handle(json.dumps({"version": helper.VERSION, "action": action, **fields}))


def use_apt(system, monkeypatch, plan, kernels):
    monkeypatch.setattr(system, "find_program", lambda name: name == "apt-get")
    system.answers = {"apt-get": (0, plan, ""), "dpkg-query": (0, kernels, "")}
    system.release = U3


@pytest.mark.parametrize(("manager", "output"), [("dnf", DNF_UPGRADE), ("apt-get", APT_UPGRADE)])
def test_tuxly_and_the_helper_read_a_plan_alike(helper, commands, manager, output):  # noqa: F811
    """Otherwise every update would be refused, or a difference would not be noticed."""
    commands.reply(manager, stdout=output, code=int(manager == "dnf"))
    commands.reply("apt-cache", code=100)
    _, removed, incoming = system_packages.preview(manager, "install", ["x"])
    ours = [f"+ {package.name} {package.version}" for package in incoming]
    ours += [f"- {package.name} {package.version}" for package in removed]
    theirs = helper.parse_changes(manager, output)
    assert sorted(ours) == theirs
    if manager == "dnf":
        assert theirs == UPGRADE
    else:
        assert theirs == [
            "+ libc6 2.43-2ubuntu1.1",
            "+ libc6:i386 2.43-2ubuntu1.1",
            f"+ linux-image-{U3} 7.0.0-14.14",
            "- old:i386 1.0~rc1",
        ]
    helper.check_changes(theirs)


def test_an_update_is_exactly_what_was_approved(system):
    ask(system, "upgrade_packages", changes=UPGRADE[::-1])
    assert system.asked[0] == ["dnf", "--assumeno", "--refresh", "upgrade"]
    assert system.calls == [["dnf", "-y", "--setopt=cacheonly=metadata", "upgrade"]]
    system.calls.clear()
    more = [*UPGRADE, "+ surprise 0:1-1.fc45.x86_64"]
    newer = [UPGRADE[0].replace("38-2", "38-3"), *UPGRADE[1:]]
    for approved in (UPGRADE[1:], more, newer):
        with pytest.raises(system.Refused, match="not what was approved any more"):
            ask(system, "upgrade_packages", changes=approved)
    assert system.calls == []


def test_an_update_with_apt(system, monkeypatch):
    use_apt(system, monkeypatch, APT_UPGRADE.partition("Remv")[0], ubuntu(U1, U2))
    planned = system.parse_changes("apt-get", APT_UPGRADE.partition("Remv")[0])
    ask(system, "upgrade_packages", changes=planned)
    assert system.asked == [["apt-get", "--simulate", "upgrade", "--with-new-pkgs"]]
    [command] = system.calls
    assert command[:2] == ["apt-get", "-y"] and command[-2:] == ["upgrade", "--with-new-pkgs"]
    # A question about a config file would end it in the middle.
    assert {"Dpkg::Options::=--force-confdef", "Dpkg::Options::=--force-confold"} <= set(command)


@pytest.mark.parametrize(
    "changes",
    [
        [], "all", [5], ["vlc"], ["+ vlc"], ["* vlc 1"], ["+ vlc 1 2"], ["+ --setopt=x 1"],
        ["+ vlc 1\n"], ["+ vlc $(id)"], ["+ a 1"] * 5001,
    ],
)  # fmt: skip
def test_only_changes_can_be_approved(system, changes):
    for action, more in (("upgrade_packages", {}), ("remove_kernels", {"releases": [F44]})):
        with pytest.raises(system.Refused):
            ask(system, action, changes=changes, **more)
    assert system.calls == []


def test_an_update_never_takes_a_needed_kernel(system):
    # Running the one that dnf would remove.
    system.release = F44
    with pytest.raises(system.Refused, match="remove the running kernel"):
        ask(system, "upgrade_packages", changes=UPGRADE)
    # The new kernel is left out, so nothing would be there to fall back on.
    system.release = F45
    without = "".join(line for line in DNF_UPGRADE.splitlines(True) if "7.3.10-300" not in line)
    system.answers["dnf"] = (1, without, "")
    with pytest.raises(system.Refused, match="needed to fall back on"):
        ask(system, "upgrade_packages", changes=[c for c in UPGRADE if NEW not in c])
    assert system.calls == []


@pytest.mark.parametrize("action", ["install_packages", "remove_packages"])
def test_nothing_else_takes_a_needed_kernel_either(system, action):
    system.release = F44
    with pytest.raises(system.Refused, match="remove the running kernel"):
        ask(system, action, packages=["harmless"])
    assert not [argv for argv in system.calls if "-y" in argv]


def test_a_package_manager_that_does_not_answer_changes_nothing(system):
    system.answers["dnf"] = (1, "", "Failed to download metadata for repo 'code'")
    with pytest.raises(system.Refused, match="Failed to download metadata"):
        ask(system, "upgrade_packages", changes=UPGRADE)
    assert system.calls == []


def test_a_list_of_kernels_that_can_not_be_read_is_not_an_empty_one(system):
    system.answers["rpm"] = (1, "", "the database is locked")
    with pytest.raises(system.Refused, match="can't be listed.*locked"):
        ask(system, "upgrade_packages", changes=UPGRADE)
    assert system.calls == []


# Old kernels

THREE = fedora(F44, F45, NEW) + FEDORA_REST
PARTS = ("kernel", "kernel-core", "kernel-devel", "kernel-modules")
PARTS += ("kernel-modules-core", "kernel-modules-extra")
REMOVED = [*(f"- {part} 0:{F44}" for part in PARTS), f"- kmod-nvidia-{F44} 3:620-1.fc44.x86_64"]


def table(changes):
    rows = [change.split(" ") for change in changes]
    lines = [
        f" {name} {version.rpartition('.')[2]} {version.rpartition('.')[0]} updates 1 MiB"
        for _, name, version in rows
    ]
    return "Removing:\n" + "\n".join(lines) + "\n\nTransaction Summary:\n"


@pytest.fixture
def old_kernel(system, monkeypatch):
    system.release = NEW
    system.answers = {"rpm": (0, THREE, ""), "dnf": (1, table(REMOVED), "")}
    return system


def test_an_old_kernel_is_removed_by_its_exact_name(old_kernel):
    ask(old_kernel, "remove_kernels", releases=[F44], changes=REMOVED)
    packages = [f"{part}-{F44}" for part in PARTS]
    arguments = ["remove", "--no-autoremove", *packages]
    assert ["dnf", "--assumeno", *arguments] in old_kernel.asked
    assert old_kernel.calls == [["dnf", "-y", *arguments]]


def test_an_old_kernel_with_apt(system, monkeypatch):
    names = ("headers", "image", "modules", "modules-extra", "tools")
    packages = sorted(["linux-headers-7.0.0-9", *(f"linux-{name}-{U1}" for name in names)])
    plan = "".join(f"Remv {name} [7.0.0-9.9]\n" for name in packages)
    use_apt(system, monkeypatch, plan, ubuntu(U1, U2, U3))
    changes = [f"- {name} 7.0.0-9.9" for name in packages]
    ask(system, "remove_kernels", releases=[U1], changes=changes)
    assert system.calls == [["apt-get", "-y", "remove", "--no-auto-remove", *packages]]


@pytest.mark.parametrize(
    ("running", "releases", "why"),
    [
        # An old plan, or a model that made something up.
        (F44, [F44], "The old kernels are now"),
        (NEW, [F45], "The old kernels are now"),
        (NEW, [NEW], "The old kernels are now"),
        (NEW, [F44, F45], "The old kernels are now"),
        (NEW, [], "The old kernels are now"),
        (NEW, "all", "must be a list"),
        (NEW, [None], "must be a list"),
        # It was updated since, and its package is gone.
        ("7.2.1-200.fc44.x86_64", [F44], "is not one of the installed kernels"),
        ("7.5.0-mine", [F44], "is not one of the installed kernels"),
    ],
)
def test_what_is_sent_is_not_believed(old_kernel, running, releases, why):
    old_kernel.release = running
    with pytest.raises(old_kernel.Refused, match=why):
        ask(old_kernel, "remove_kernels", releases=releases, changes=REMOVED)
    assert old_kernel.calls == []


def test_two_kernels_always_stay(old_kernel):
    old_kernel.answers["rpm"] = (0, fedora(F44, NEW), "")
    with pytest.raises(old_kernel.Refused, match="no old kernels"):
        ask(old_kernel, "remove_kernels", releases=[F44], changes=REMOVED)
    old_kernel.answers["rpm"] = (0, THREE, "")
    old_kernel.missing = {F45}
    with pytest.raises(old_kernel.Refused, match="The old kernels are now|no old kernels"):
        ask(old_kernel, "remove_kernels", releases=[F44], changes=REMOVED)
    assert old_kernel.calls == []


@pytest.mark.parametrize(
    ("more", "why"),
    [
        (f"- kernel-core 0:{NEW}", "something else"),
        (f"- kernel-modules 0:{F45}", "something else"),
        ("- gnome-shell 0:50-1.fc45.x86_64", "something else"),
        ("+ kernel-core 0:7.9-1.fc45.x86_64", "something else|not what was approved"),
    ],
)
def test_nothing_else_goes_with_an_old_kernel(old_kernel, more, why):
    """Also if the user had approved it, which would mean that the card was wrong."""
    removed = [*REMOVED, more]
    plan = table([change for change in removed if change.startswith("-")])
    old_kernel.answers["dnf"] = (1, plan, "")
    with pytest.raises(old_kernel.Refused, match=why):
        ask(old_kernel, "remove_kernels", releases=[F44], changes=removed)
    # Not shown on the card.
    with pytest.raises(old_kernel.Refused):
        ask(old_kernel, "remove_kernels", releases=[F44], changes=REMOVED[:-1])
    assert old_kernel.calls == []


def test_damage_is_said_loudly(old_kernel, monkeypatch):
    def broken(argv):
        old_kernel.missing = {F45}
        return "Complete!"

    monkeypatch.setattr(old_kernel, "change_packages", broken)
    with pytest.raises(old_kernel.Failed, match="DON'T RESTART YET.*7.3.8-300"):
        ask(old_kernel, "remove_kernels", releases=[F44], changes=REMOVED)


def test_the_fixed_commands(system, monkeypatch):
    ask(system, "clean_package_cache")
    ask(system, "shrink_logs")
    with pytest.raises(system.Refused, match="Only apt"):
        ask(system, "refresh_packages")
    monkeypatch.setattr(system, "find_program", lambda name: name == "apt-get")
    ask(system, "clean_package_cache")
    ask(system, "refresh_packages")
    assert system.calls == [
        ["dnf", "clean", "packages"],
        ["journalctl", "--vacuum-size=200M"],
        ["apt-get", "clean"],
        ["apt-get", "update"],
    ]


# Nothing stops a package manager halfway


@pytest.fixture
def real(helper, monkeypatch):  # noqa: F811
    """The function itself, which the other tests replace. It runs only small Python programs."""
    from test_kernels import _helper

    fresh = _helper()
    monkeypatch.setattr(fresh.os.path, "isdir", lambda path: False)
    return fresh


def test_a_package_manager_is_never_stopped(real, monkeypatch, tmp_path):
    done = tmp_path / "done"
    program = f"import time; print('x' * 100_000); time.sleep(1); open({str(done)!r}, 'w')"
    monkeypatch.setattr(real, "PACKAGE_TIMEOUT", 0.2)
    with pytest.raises(real.Unfinished, match="still running"):
        real.change_packages([sys.executable, "-c", program])
    assert not done.exists()
    for _ in range(100):
        if done.exists():
            break
        time.sleep(0.1)
    assert done.exists()


def test_how_it_ended_is_reported(real):
    assert real.change_packages([sys.executable, "-c", "print('ok')"]) == "ok"
    with pytest.raises(real.Failed, match="(?s)code 3.*halfway"):
        real.change_packages([sys.executable, "-c", "print('halfway'); raise SystemExit(3)"])
    with pytest.raises(real.Failed, match="is not installed"):
        real.change_packages(["tuxly-no-such-program"])


def test_the_computer_stays_awake_and_a_logout_does_not_matter(real, monkeypatch):
    started = []

    class Process:
        def __init__(self, argv, **options):
            started.append((argv, options))

        def wait(self, timeout):
            return 0

    monkeypatch.setattr(real.os.path, "isdir", lambda path: path == "/run/systemd/system")
    monkeypatch.setattr(real.subprocess, "Popen", Process)
    real.change_packages(["dnf", "-y", "upgrade"])
    [(argv, options)] = started
    assert argv[:2] == ["systemd-run", "--scope"] and argv[-3:] == ["dnf", "-y", "upgrade"]
    assert "systemd-inhibit" in argv and "--mode=block" in argv
    assert "sleep" in next(word for word in argv if word.startswith("--what="))
    # A pipe would end it once Tuxly is closed.
    assert options["stdout"] is not subprocess.PIPE and options["start_new_session"]
