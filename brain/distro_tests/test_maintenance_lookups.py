"""What updates and cleanup look up, for real. real_changes.py makes the changes afterwards."""

from pathlib import Path

import pytest
from test_changes import _unknown_words
from test_commands import _breakable, _unnoticed
from test_package_previews import MANAGERS, NEW

from tuxly_brain.tools import ToolFailed, cleanup, kernels, system_packages, updates
from tuxly_brain.tools.runner import run_command
from tuxly_brain.tools.system_packages import NothingToDo, as_changes, installed_packages, preview

APP = "org.example.App/x86_64/stable"


def test_updates_are_listed(ran):
    text = updates.list_updates()
    # "NOT KNOWN" about a restart is fine: Ubuntu's container has nothing that keeps track of it.
    assert "Not known." not in text, text
    assert "There are no updates" in text or " package" in text


def test_a_restart_is_asked_for(ran, distribution):
    needed, names, problem = updates._asked_to_restart()
    if distribution == "fedora":
        assert needed in (True, False) and problem == "" and (needed or names == [])
    else:
        assert (needed, names) == (None, [])
        # So that the recorder has something to look at.
        assert run_command(["apt-get", "--version"]).returncode == 0


def test_tuxly_and_the_helper_work_out_the_same(distribution, helper):
    """If they read a plan in two ways, every update would be refused."""
    manager = MANAGERS[distribution]
    ours = as_changes(preview(manager, "install", [NEW]))
    assert len(ours) > 1
    assert sorted(ours) == helper.preview(manager, ["install", NEW])
    helper.check_changes(ours)
    try:
        ours = as_changes(updates.planned_updates(manager, fresh=True))
    except NothingToDo:
        ours = []
    assert sorted(ours) == helper.preview(manager, helper.UPGRADE[manager])


def test_kernels_are_looked_for(ran, distribution):
    """A container uses the kernel of its host, so nothing may be called old here."""
    manager = MANAGERS[distribution]
    output = kernels.installed_kernels(manager)
    # Of the headers that a compiler needs. So the query and its columns are right.
    assert any(line.count("\t") == 2 for line in output.splitlines()), output
    with pytest.raises(cleanup.ToolRefused, match="is not one of the installed kernels"):
        cleanup.remove_old_kernels("A test.")


def _own_the_package_manager(monkeypatch, distribution) -> str:
    """A container has no kernel, so this asks who owns another file."""
    name = {"fedora": "rpm", "ubuntu": "dpkg"}[distribution]
    monkeypatch.setattr(kernels, "OWN_FILES", (f"/usr/bin/{name}",))
    return name


def test_the_owner_of_a_file_is_found(ran, distribution, monkeypatch):
    name = _own_the_package_manager(monkeypatch, distribution)
    [owner] = kernels.kernel_owners(MANAGERS[distribution])
    # Written as in a plan, or it would never be found there.
    [version] = installed_packages()[name]
    assert owner == (f"{name} {version}" if distribution == "fedora" else name)


def test_flatpak_knows_the_columns(ran):
    assert updates.flatpak_updates() == [] and cleanup.unused_runtimes() == []
    for argv in (
        ["remote-ls", "--user", "--updates", "--all", updates.UPDATE_COLUMNS],
        ["list", "--user", "--app", "--columns=ref"],
        ["list", "--user", "--columns=ref,active"],
        # Not asked for a place without any apps, as here.
        ["pin", "--user"],
    ):
        assert run_command(["flatpak", *argv]).returncode == 0
    broken = run_command(["flatpak", "list", "--user", "--columns=ref,tuxly-gone"])
    ran.pop()
    assert broken.returncode != 0


def test_flatpak_knows_the_options():
    for argv in (
        ["info", "--system", "--show-metadata", APP],
        ["remote-info", "--system", "--show-metadata", "flathub", APP],
        ["update", "--system", "--noninteractive", APP],
        ["update", "--user", "--noninteractive", APP],
        ["uninstall", "--system", "--noninteractive", "--runtime", APP],
    ):
        assert _unknown_words(["flatpak", *argv]) == [], argv


def test_a_missing_option_is_noticed(recorder, distribution, monkeypatch):
    _own_the_package_manager(monkeypatch, distribution)
    kernels.kernel_owners(MANAGERS[distribution])
    updates.flatpak_updates()
    cleanup.unused_runtimes()
    kernels.installed_kernels(MANAGERS[distribution])
    assert _unnoticed(_breakable(recorder.ran, set()), recorder, distribution) == []


def test_only_what_a_container_has_can_be_cleaned_up():
    for clean in (cleanup.remove_runtimes, updates.update_flatpaks):
        with pytest.raises(ToolFailed, match="Nothing was changed"):
            clean("A test.")


def test_the_headings_of_updates_that_wait():
    """Nothing waits here, usually. So look for the texts in the program that would print them."""
    own = "dnf" if system_packages.package_manager() == "dnf" else "The following"
    files = [*Path("/usr/lib64").glob("libdnf5-cli.so*"), Path("/usr/bin/dnf5")]
    files += Path("/usr/lib").glob("*/libapt-private.so*")
    programs = b"".join(file.read_bytes() for file in files if file.is_file())
    checked = 0
    for headings, _ in system_packages.WAITING:
        first = headings.split("|")[0]
        if first.startswith("Skipping" if own == "dnf" else own):
            assert f"{first}:".encode() in programs, first
            checked += 1
    assert checked == 2
