"""The package manager's real answers, which Tuxly shows before anything is installed or removed."""

import asyncio
import re

import pytest
from expectations import NO_SUCH_PACKAGE
from unlisted import run_command

from tuxly_brain.tools import ToolFailed, developer_packages, flathub, system_packages, use_tool
from tuxly_brain.tools.system_packages import package_manager, preview

MANAGERS = {"fedora": "dnf", "ubuntu": "apt-get"}
# Has the same name everywhere, needs other packages, and scripts/distro-tests.sh leaves it out.
NEW = "vlc"
# A library, and the program that has to go with it. The script installs both, for `lspci`.
LIBRARY = {"fedora": "pciutils-libs", "ubuntu": "libpci3"}
PROGRAM = "pciutils"
# What only says how far the package manager got.
NOISE = re.compile(
    r"^(?:Updating and loading|Repositories loaded|Operation aborted|NOTE:|Reading |Building |"
    r"Solving |(?:Inst|Remv|Conf) )|locking is deactivated",
    re.M,
)


@pytest.fixture(autouse=True)
def no_helper(monkeypatch):
    """Nothing may get as far as the root helper."""

    def refuse(action, **fields):
        raise AssertionError(f"The helper was asked for {action}.")

    monkeypatch.setattr(system_packages, "ask_helper", refuse)


@pytest.fixture
def manager(distribution):
    assert package_manager() == MANAGERS[distribution]
    return package_manager()


def preview_install(manager: str, package: str) -> system_packages.Preview:
    """With the options that Tuxly uses."""
    options = ["--refresh"] if manager == "dnf" else []
    return preview(manager, "install", [package], options, system_packages.LISTS_TIMEOUT)


def _installed(name: str) -> bool:
    query = ["rpm", "-q", "--", name] if package_manager() == "dnf" else ["dpkg-query", "-W", name]
    return run_command(query).returncode == 0


def test_what_an_install_would_do(ran, manager):
    plan, removed, _ = preview_install(manager, NEW)[:3]
    assert removed == []
    assert not NOISE.search(plan), plan
    # The package itself, and at least one that it needs.
    assert re.search(rf"^ .*\b{NEW}\b", plan, re.M)
    assert len(set(re.findall(rf"\b{NEW}-[a-z-]+", plan))) > 1
    assert ran[0].argv[:2] in (("dnf", "--assumeno"), ("apt-get", "--simulate"))


def test_the_source_and_size_are_shown(ran, manager, distribution):
    change = system_packages.system_packages("install", [NEW], "A test.")
    own = {
        "fedora": "Everything is from Fedora Linux's own repositories.",
        "ubuntu": "All of its sources are labelled as Ubuntu's own.",
    }
    assert own[distribution] in change.explanation
    _, _, incoming = preview_install(manager, NEW)[:3]
    assert all(package.name in change.details for package in incoming)
    # One line for each package, so none was read wrongly.
    counts = re.findall(
        r"^ (?:Installing|Upgrading|Downgrading|Reinstalling): +(\d+) packages?$"
        r"|(\d+) (?:upgraded|newly installed|downgraded)",
        change.details,
        re.M,
    )
    assert len(incoming) == sum(int("".join(count)) for count in counts) > 0
    size = r"Need to download \d+" if manager == "dnf" else r"Download: up to \d+\.\d MiB"
    assert re.search(size, change.details), change.details[-500:]


def test_what_a_removal_would_do(ran, manager, distribution):
    library = LIBRARY[distribution]
    plan, removed, _ = preview(manager, "remove", [library])[:3]
    assert {library, PROGRAM} <= {package.name for package in removed}
    assert not NOISE.search(plan), plan
    # The package manager counts them too.
    [count] = re.findall(r"^ Removing: +(\d+) packages|(\d+) to remove", plan, re.M)
    assert len(removed) == int("".join(count))
    # The list that is looked at afterwards has the same names, with the same versions. If it wrote
    # them in another way, a removal that did nothing would look like a success.
    installed = system_packages.installed_packages()
    assert [each for each in removed if each.version not in installed.get(each.name, ())] == []


def test_every_package_is_in_the_plan(ran, distribution):
    """fakeroot has a word in it that apt also uses in its remarks."""
    if distribution == "fedora":
        plan, _, _ = preview_install("dnf", "fakeroot")[:3]
        assert re.search(r"^ fakeroot +", plan, re.M)
        return
    for package in ("fakeroot", NEW):
        plan, _, _ = preview_install("apt-get", package)[:3]
        [simulated] = [command for command in ran if command.argv[-1] == package]
        names = re.findall(r"^Inst (\S+) ", simulated.output, re.M)
        assert package in names
        assert set(names) <= set(plan.split())


def test_the_whole_question_and_a_no(ran, distribution):
    shown = []

    async def say_no(change):
        shown.append(change)
        return False

    library = LIBRARY[distribution]
    arguments = {"operation": "remove", "packages": [library], "reason": "A test."}
    result = asyncio.run(use_tool("system_packages", arguments, say_no))
    assert result.is_error and "said no" in result.text
    [change] = shown
    assert change.command == f"{MANAGERS[distribution]} -y remove {library}"
    assert re.search(r"\d+ more are removed with it", change.explanation)
    assert PROGRAM in change.details
    assert _installed(library)


def test_removing_the_shell_is_refused_or_a_high_risk(ran, distribution):
    if distribution == "fedora":
        with pytest.raises(ToolFailed, match="protected"):
            system_packages.system_packages("remove", ["bash"], "A test.")
    else:
        change = system_packages.system_packages("remove", ["bash"], "A test.")
        assert change.risk == "high"
        assert "essential" in change.details


def test_nothing_to_do(ran, manager):
    with pytest.raises(ToolFailed, match="(?s)Nothing was changed.*(?:already|Nothing to do)"):
        preview_install(manager, "bash")
    with pytest.raises(ToolFailed, match=f"(?s)Nothing was changed.*{NO_SUCH_PACKAGE}"):
        preview_install(manager, NO_SUCH_PACKAGE)


def test_what_the_root_helper_looks_up(ran, distribution, helper):
    assert helper.is_installed("bash")
    assert not helper.is_installed(NO_SUCH_PACKAGE)
    if distribution == "ubuntu":
        assert helper.apt_knows(NEW)
        # Only the start of a name, which apt itself would take for a pattern.
        assert not helper.apt_knows(NEW[:-1])


def test_what_other_installers_look_up(ran, distribution):
    assert flathub._remote_command()[0][:2] == ["flatpak", "remote-add"]
    with pytest.raises(ToolFailed, match="not installed for this user"):
        flathub.flatpak_app("remove", "org.example.App", "A test.")
    if distribution == "ubuntu":
        with pytest.raises(ToolFailed, match="virtual environment"):
            developer_packages.developer_packages("pip", ["black"], "A test.")
    else:
        change = developer_packages.developer_packages("pip", ["black"], "A test.")
        assert "--user black" in change.command


@pytest.mark.parametrize("operation", ["install", "remove"])
def test_a_missing_option_is_noticed(operation, manager, monkeypatch):
    """`preview` reads the output even after an error, so it must not mistake one for a plan."""

    def broken(argv, *args):
        return run_command([argv[0], "--tuxly-gone", *argv[2:]], *args)

    monkeypatch.setattr(system_packages, "run_command", broken)
    with pytest.raises(ToolFailed, match="tuxly-gone"):
        preview(manager, operation, ["bash"])
