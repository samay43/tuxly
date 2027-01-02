import importlib.util
import subprocess
import urllib.request
from pathlib import Path

import pytest

from tuxly_brain.tools import ToolFailed, flathub, system_packages, vendor_repositories, web
from tuxly_brain.tools.root_helper import Reply

DNF_INSTALL = """\
Updating and loading repositories:
Repositories loaded.
Package Arch   Version        Repository      Size
Installing:
 vlc    x86_64 1:3.0.24-3.fc45 fedora      1.0 MiB
Installing dependencies:
 vlc-libs x86_64 1:3.0.24-3.fc45 fedora    2.0 MiB

Transaction Summary:
 Installing:         2 packages

Operation aborted by the user.
"""
DNF_REMOVE = """\
Package  Arch   Version        Repository      Size
Removing:
 firefox x86_64 0:162.0-1.fc45 updates    300.4 MiB
Removing dependent packages:
 {} x86_64 0:45.30-1.fc45 fedora      32.9 KiB

Transaction Summary:
 Removing:           2 packages

Operation aborted by the user.
"""
APT_PROGRESS = """\
NOTE: This is only a simulation!
      apt-get needs root privileges for real execution.
      Keep also in mind that locking is deactivated,
      so don't depend on the relevance to the real current situation!
Reading package lists...
Building dependency tree...
Reading state information...
Solving dependencies...
"""
APT_REMOVE = f"""\
{APT_PROGRESS}The following packages will be REMOVED:
  firefox ubuntu-desktop
0 upgraded, 0 newly installed, 2 to remove and 4 not upgraded.
Remv ubuntu-desktop [1.5]
Remv firefox [1.0]
"""
APT_AWK = f"""\
{APT_PROGRESS}Note, selecting 'mawk' instead of 'awk'
The following NEW packages will be installed:
  mawk
0 upgraded, 1 newly installed, 0 to remove and 4 not upgraded.
Inst mawk (1.3.4 Ubuntu:26.04/resolute [amd64])
"""
# What DNF_INSTALL brings.
VLC = "vlc 1:3.0.24-3.fc45.x86_64"
VLC_LIBS = "vlc-libs 1:3.0.24-3.fc45.x86_64"


@pytest.fixture(autouse=True)
def manager(monkeypatch):
    def choose(name):
        monkeypatch.setattr(system_packages, "package_manager", lambda: name)
        monkeypatch.setattr(vendor_repositories, "package_manager", lambda: name)

    choose("dnf")
    return choose


@pytest.fixture
def distro(monkeypatch):
    def choose(name, title):
        release = {"ID": name, "NAME": title}
        monkeypatch.setattr("platform.freedesktop_os_release", lambda: release)

    return choose


@pytest.fixture
def after_helper(monkeypatch, commands):
    """Say what is on the list of installed packages, before and after the root helper ran."""

    def listed(names, provided):
        """Each is a name, or a name with its version, and for apt also the kind of processor."""
        usual = ["", "0:1.0-1.fc45.x86_64", "amd64"]
        packages = [[*name.split(), *usual[len(name.split()) :]] for name in names]
        rows = "".join(f"{name} {version}\n" for name, version, _ in packages)
        commands.reply("rpm", "-qa", stdout=f"bash 0:5.3-1.fc45.x86_64\n{rows}")
        records = "".join("ii \t" + "\t".join(package) + "\n" for package in packages)
        commands.reply("dpkg-query", stdout=f"ii \tdpkg\t1.23\tamd64\n{records}")
        columns = r"--showformat=${db:Status-Abbrev}\t${Package}\t${Provides}\n"
        commands.reply("dpkg-query", "--show", columns, stdout=provided)

    def use(before, after, provided=""):
        requests = []
        commands.reply("rpm", "-q", code=1)
        listed(before, "")

        def ask_helper(action, **fields):
            requests.append({"action": action, **fields})
            listed(after, provided)
            return Reply("Complete!")

        monkeypatch.setattr(system_packages, "ask_helper", ask_helper)
        return requests

    return use


# dnf and apt


def test_dnf_install_shows_the_plan_and_goes_through_the_helper(act, commands, after_helper):
    helper_requests = after_helper([], [VLC, VLC_LIBS])
    commands.reply("dnf", stdout=DNF_INSTALL, code=1)
    result, [change] = act("system_packages", operation="install", packages=["vlc"])
    assert not result.is_error
    assert commands.calls[0][0] == ["dnf", "--assumeno", "install", "--refresh", "vlc"]
    assert change.command == "dnf -y install vlc"
    assert "vlc-libs" in change.details and "aborted" not in change.details
    assert (change.risk, change.needs_root) == ("low", True)
    changes = [f"+ {VLC}", f"+ {VLC_LIBS}"]
    assert helper_requests == [
        {"action": "install_packages", "packages": ["vlc"], "changes": changes}
    ]
    assert result.text.startswith("Checked: installed now: vlc 1:3.0.24-3.fc45.x86_64.\nComplete!")


@pytest.mark.parametrize("name", ["dnf", "apt-get"])
def test_success_is_only_reported_when_the_package_list_agrees(
    act, commands, manager, after_helper, name
):
    """The helper said that all went well, but nothing is different."""
    manager(name)
    commands.reply("dnf", stdout=DNF_INSTALL, code=1)
    commands.reply("apt-get", stdout="Inst vlc (3.0 Ubuntu:26.04/resolute [amd64])")
    commands.reply("apt-cache", code=100)
    assert after_helper([], []) == []
    result, _ = act("system_packages", operation="install", packages=["vlc"])
    assert result.is_error and "not installed: vlc" in result.text
    assert "Checked" not in result.text
    commands.reply("dnf", stdout=DNF_REMOVE.format("x"), code=1)
    commands.reply("apt-get", stdout=APT_REMOVE)
    firefox = "firefox 0:162.0-1.fc45.x86_64" if name == "dnf" else "firefox 1.0"
    after_helper([firefox], [firefox])
    result, _ = act("system_packages", operation="remove", packages=["firefox"])
    assert result.is_error and "still installed: firefox" in result.text


def test_what_was_there_before_is_said(act, commands, after_helper):
    commands.reply("dnf", stdout=DNF_INSTALL, code=1)
    after_helper(["git"], ["git", VLC, VLC_LIBS])
    result, _ = act("system_packages", operation="install", packages=["vlc", "git"])
    assert "vlc 1:3.0.24-3.fc45.x86_64; git 0:1.0-1.fc45.x86_64, as before." in result.text


def test_what_a_name_stands_for_has_to_be_gone(act, commands, after_helper):
    """dnf removes vim-enhanced when it is asked for vim, which is only what that provides."""
    vim = "vim-enhanced 2:9.1-1.fc45.x86_64"
    table = "Removing:\n vim-enhanced x86_64 2:9.1-1.fc45 updates 4 MiB\n\nTransaction Summary:"
    commands.reply("dnf", stdout=table, code=1)
    after_helper([vim], [vim])
    result, _ = act("system_packages", operation="remove", packages=["vim"])
    assert result.is_error and "still installed: vim-enhanced" in result.text
    after_helper([vim], [])
    result, _ = act("system_packages", operation="remove", packages=["vim"])
    assert result.text.startswith("Checked: no longer installed: vim-enhanced.")


def test_what_apt_takes_instead_is_what_counts(act, commands, manager, after_helper):
    """No package is called awk. Some provide it, and apt takes one of them."""
    manager("apt-get")
    commands.reply("apt-get", stdout=APT_AWK)
    commands.reply("apt-cache", code=100)
    after_helper([], [])
    result, _ = act("system_packages", operation="install", packages=["awk"])
    assert result.is_error and "not installed: mawk" in result.text
    provided = "ii \tmawk\tpager, awk (= 1)\nrc \tgawk\tawk\nii \tdpkg\t\n"
    after_helper([], ["mawk 1.3.4"], provided)
    result, _ = act("system_packages", operation="install", packages=["awk"])
    assert not result.is_error
    assert result.text.startswith("Checked: installed now: mawk 1.3.4.")


@pytest.mark.parametrize("name", ["dnf", "apt-get"])
def test_an_update_that_changed_nothing_is_no_success(act, commands, manager, after_helper, name):
    manager(name)
    table = (
        "Upgrading:\n vlc x86_64 1:3.1-1.fc45 updates 1 MiB\n"
        "   replacing vlc x86_64 1:3.0-1.fc45 fedora 1 MiB\n\nTransaction Summary:"
    )
    commands.reply("dnf", stdout=table, code=1)
    commands.reply("apt-get", stdout="Inst vlc [3.0] (3.1 Ubuntu:26.04/resolute [amd64])")
    commands.reply("apt-cache", code=100)
    old, new = "vlc 3.0", "vlc 3.1"
    if name == "dnf":
        old, new = "vlc 1:3.0-1.fc45.x86_64", "vlc 1:3.1-1.fc45.x86_64"
    after_helper([old], [old])
    result, _ = act("system_packages", operation="install", packages=["vlc"])
    assert result.is_error and "not the planned version: vlc is " in result.text
    assert "Checked" not in result.text
    after_helper([old], [new])
    result, _ = act("system_packages", operation="install", packages=["vlc"])
    assert result.text.startswith(f"Checked: installed now: {new}.")


@pytest.mark.parametrize("name", ["dnf", "apt-get"])
def test_the_other_version_of_a_library_can_stay(act, commands, manager, after_helper, name):
    """The 32-bit version of a library is often next to the usual one, and has the same name."""
    manager(name)
    table = "Removing:\n zlib i686 0:1.3-1.fc45 fedora 1 MiB\n\nTransaction Summary:"
    commands.reply("dnf", stdout=table, code=1)
    commands.reply("apt-get", stdout="Remv zlib:i386 [1.3]")
    packages = ["zlib.i686" if name == "dnf" else "wine"]
    both = ["zlib 0:1.3-1.fc45.x86_64", "zlib 0:1.3-1.fc45.i686"]
    if name == "apt-get":
        both = ["zlib 1.3 amd64", "zlib 1.3 i386"]
    after_helper(both, both[:1])
    result, _ = act("system_packages", operation="remove", packages=packages)
    assert not result.is_error, result.text
    after_helper(both, both)
    result, _ = act("system_packages", operation="remove", packages=packages)
    assert result.is_error and "still installed: zlib" in result.text


def test_a_package_that_another_one_replaces_is_removed(act, commands, helper_requests):
    table = (
        "Installing:\n newnet x86_64 0:1-1.fc45 fedora 1 MiB\n"
        "   replacing NetworkManager x86_64 1:1.54-1.fc45 updates 6 MiB\n\nTransaction Summary:"
    )
    commands.reply("dnf", stdout=table, code=1)
    _, [change] = act("system_packages", False, operation="install", packages=["newnet"])
    assert change.risk == "high" and change.needs_backup
    assert "REMOVES 1 packages" in change.explanation
    assert "The system depends on NetworkManager." in change.explanation


def test_a_list_that_can_not_be_read_is_no_success(act, commands, after_helper, monkeypatch):
    commands.reply("dnf", stdout=DNF_INSTALL, code=1)
    requests = after_helper([], [VLC, VLC_LIBS])
    ask = system_packages.ask_helper

    def ask_helper(action, **fields):
        reply = ask(action, **fields)
        commands.reply("rpm", stderr="database is locked", code=1)
        return reply

    monkeypatch.setattr(system_packages, "ask_helper", ask_helper)
    result, _ = act("system_packages", operation="install", packages=["vlc"])
    assert "NOT CHECKED" in result.text and "locked" in result.text
    # Without a list from before, nothing is started.
    result, _ = act("system_packages", operation="install", packages=["vlc"])
    assert result.is_error and "Nothing was changed" in result.text
    assert len(requests) == 1


# As dnf prints it on Fedora 45, but shorter. The sizes are in stderr.
DNF_SOURCES = """\
Package                   Arch   Version                             Repository          Size
Installing:
 vlc                      x86_64 1:3.0.24-3.fc45                     fedora         384.6 KiB
Installing weak dependencies:
 vlc-plugin-pipewire      x86_64 0:4-1.fc45                          updates         83.7 KiB
 vlc-plugins-freeworld    x86_64 0:3.0.24-1.fc45                     rpmfusion-free 394.7 KiB
   replacing vlc-extras   x86_64 0:3.0.20-1.fc44                     fedora         394.7 KiB
Skipping packages with broken dependencies:
 vlc-plugin-broken        x86_64 1:3.0.24-3.fc45                     other          394.7 KiB

Transaction Summary:
 Installing:        45 packages
"""
DNF_SOURCES_SIZES = """\
Updating and loading repositories:
Repositories loaded.
Total size of inbound packages is 21 MiB. Need to download 21 MiB.
After this operation, 96 MiB extra will be used (install 96 MiB, remove 0 B).
Operation aborted by the user.
"""


def test_dnf_says_where_it_comes_from_and_how_big_it_is(act, commands, distro):
    distro("fedora", "Fedora Linux")
    commands.reply("dnf", stdout=DNF_SOURCES, stderr=DNF_SOURCES_SIZES, code=1)
    _, [change] = act("system_packages", False, operation="install", packages=["vlc"])
    assert "1:3.0.24-3.fc45" in change.details
    assert "Need to download 21 MiB." in change.details
    assert "96 MiB extra will be used" in change.details
    assert "Repositories loaded" not in change.details
    assert "NOT everything is from Fedora Linux itself" in change.explanation
    assert '"rpmfusion-free" (vlc-plugins-freeworld)' in change.explanation
    assert "vlc-extras" not in change.explanation and "other" not in change.explanation
    own = DNF_SOURCES.replace("rpmfusion-free", "updates")
    commands.reply("dnf", stdout=own, code=1)
    _, [change] = act("system_packages", False, operation="install", packages=["vlc"])
    assert "Everything is from Fedora Linux's own repositories." in change.explanation


APT_INSTALL = f"""\
{APT_PROGRESS}The following NEW packages will be installed:
  code vlc
The following packages will be upgraded:
  libvlc5
1 upgraded, 2 newly installed, 0 to remove and 4 not upgraded.
Inst libvlc5 [3.0.20-1] (3.0.21-2 Ubuntu:26.04/resolute-updates, Ubuntu:26.04/resolute [amd64])
Inst vlc (3.0.21-2 Ubuntu:26.04/resolute [amd64])
Inst code (1.107.0-1 code stable:stable [amd64])
Conf vlc (3.0.21-2 Ubuntu:26.04/resolute [amd64])
"""
APT_RECORDS = """\
Package: libvlc5
Installed-Size: 1024
Size: 1048576

Package: vlc
Installed-Size: 2048
Size: 1048576

Package: code
Installed-Size: 1024
Size: 1048576
"""


def test_apt_says_where_it_comes_from_and_how_big_it_is(act, commands, manager, distro):
    distro("ubuntu", "Ubuntu")
    manager("apt-get")
    commands.reply("apt-get", stdout=APT_INSTALL)
    commands.reply("apt-cache", "show", stdout=APT_RECORDS)
    _, [change] = act("system_packages", False, operation="install", packages=["vlc", "code"])
    # The last one is how to undo it.
    assert commands.calls[-2][0] == [
        "apt-cache", "show", "libvlc5=3.0.21-2", "vlc=3.0.21-2", "code=1.107.0-1"
    ]  # fmt: skip
    assert "  vlc 3.0.21-2 from Ubuntu:26.04/resolute\n" in change.details
    assert "  code 1.107.0-1 from code stable:stable\n" in change.details
    assert "Download: up to 3.0 MiB. Size once installed: 4.0 MiB." in change.details
    assert "NOT everything is from Ubuntu itself" in change.explanation
    assert '"code stable:stable" (code)' in change.explanation
    # A size that is too low would be worse than none.
    commands.reply("apt-cache", "show", stdout=APT_RECORDS.partition("\n\n")[0])
    _, [change] = act("system_packages", False, operation="install", packages=["vlc", "code"])
    assert "apt did not say how big this is." in change.details


def test_removing_shows_what_goes_with_it(act, commands, after_helper):
    helper_requests = after_helper(["firefox"], [])
    commands.reply("dnf", stdout=DNF_REMOVE.format("anaconda-live"), code=1)
    _, [change] = act("system_packages", operation="remove", packages=["firefox"])
    assert change.command == "dnf -y remove firefox"
    assert "1 more are removed" in change.explanation
    assert "anaconda-live" in change.details
    assert change.risk == "medium"
    [request] = helper_requests
    assert request["action"] == "remove_packages" and request["packages"] == ["firefox"]
    assert [change.split(" ")[:2] for change in request["changes"]] == [
        ["-", "firefox"],
        ["-", "anaconda-live"],
    ]


def test_a_long_plan_is_shown_to_the_end(act, commands, helper_requests):
    """What is removed comes last, so cutting the list would hide exactly that."""
    many = "\n".join(f" lib{number} x86_64 1.0-1.fc45 fedora 1.0 MiB" for number in range(500))
    plan = DNF_INSTALL.replace(
        "Transaction", f"{many}\nRemoving:\n old-player x86_64\n\nTransaction"
    )
    commands.reply("dnf", stdout=plan, code=1)
    _, [change] = act("system_packages", operation="install", packages=["vlc"])
    assert "lib499" in change.details and "old-player" in change.details
    assert "REMOVES 1 packages" in change.explanation


def test_removing_something_important_is_a_high_risk(act, commands, manager, after_helper):
    after_helper([], [])
    commands.reply("dnf", stdout=DNF_REMOVE.format("gnome-shell"), code=1)
    _, [change] = act("system_packages", operation="remove", packages=["firefox"])
    assert change.risk == "high"
    assert "depends on gnome-shell" in change.explanation
    manager("apt-get")
    commands.reply("apt-get", stdout=APT_REMOVE)
    _, [change] = act("system_packages", operation="remove", packages=["firefox"])
    assert ["apt-get", "--simulate", "remove", "firefox"] in [argv for argv, _ in commands.calls]
    assert change.command == "apt-get -y remove firefox"
    assert change.risk == "high"
    assert change.details == (
        "The following packages will be REMOVED:\n"
        "  firefox ubuntu-desktop\n"
        "0 upgraded, 0 newly installed, 2 to remove and 4 not upgraded."
    )


@pytest.mark.parametrize(
    ("operation", "plan"),
    [
        (
            "install",
            "The following NEW packages will be installed:\n"
            "  dpkg-dev fakeroot g++ gcc libfakeroot make\n"
            "0 upgraded, 6 newly installed, 0 to remove and 4 not upgraded.",
        ),
        (
            "remove",
            "The following packages will be REMOVED:\n"
            "  build-essential dpkg-dev fakeroot\n"
            "  lockfile-progs xlockmore\n"
            "0 upgraded, 0 newly installed, 5 to remove and 4 not upgraded.",
        ),
        (
            "install",
            "NOTE: something that apt may say one day.\n"
            "Reading glasses are recommended.\n"
            "The following NEW packages will be installed:\n"
            "  locking relevance root\n"
            "0 upgraded, 3 newly installed, 0 to remove and 4 not upgraded.",
        ),
    ],
)
def test_no_line_about_packages_is_left_out(act, commands, manager, operation, plan):
    """Some package names contain the same words as apt's own remarks."""
    manager("apt-get")
    done = "Inst x (1.0)" if operation == "install" else "Remv x [1.0]"
    commands.reply("apt-get", stdout=f"{APT_PROGRESS}{plan}\n{done}\n")
    _, [change] = act("system_packages", False, operation=operation, packages=["fakeroot"])
    assert change.details == plan


@pytest.mark.parametrize("answer", [False, None])
def test_no_installs_nothing(act, commands, helper_requests, answer):
    commands.reply("dnf", stdout=DNF_INSTALL, code=1)
    result, shown = act("system_packages", answer, operation="install", packages=["vlc"])
    assert result.is_error and len(shown) == 1
    assert helper_requests == []


def test_nothing_to_do_is_said_without_asking(act, commands, helper_requests):
    commands.reply("dnf", stdout='Package "bash" is already installed.\n\nNothing to do.')
    result, shown = act("system_packages", operation="install", packages=["bash"])
    assert result.is_error and "already installed" in result.text
    commands.reply("dnf", stderr="No match for argument: nope", code=1)
    result, more = act("system_packages", operation="install", packages=["nope"])
    assert result.is_error and "No match" in result.text
    assert shown == more == []
    assert helper_requests == []


@pytest.mark.parametrize(
    "name",
    ["", "-y", "/tmp/x.rpm", "./x.deb", "https://x.org/x.rpm", "@group", "lib*", "a b", "bash-", 5],
)
def test_only_plain_names_are_accepted(act, commands, helper_requests, name):
    for operation in ("install", "remove"):
        result, shown = act("system_packages", operation=operation, packages=[name])
        assert result.is_error
        assert shown == []
    assert commands.calls == helper_requests == []


# Vendor repositories


def test_a_vendor_repository_shows_its_key(act, manager, helper_requests):
    for name in ("dnf", "apt-get"):
        manager(name)
        result, [change] = act("add_vendor_repository", name="vscode")
        assert "packages.microsoft.com" in change.command
        assert "BC52 8686 B50D 79E3" in change.details
        assert change.needs_root
        assert "package code" in result.text
    assert helper_requests == [{"action": "add_repository", "name": "vscode"}] * 2


@pytest.mark.parametrize("name", ["docker", "https://example.com/x.repo", "", None, ["vscode"]])
def test_other_repositories_are_refused(act, helper_requests, name):
    result, shown = act("add_vendor_repository", name=name)
    assert result.is_error and "not on the reviewed list" in result.text
    assert shown == helper_requests == []


def test_the_helper_has_the_same_list():
    source = Path(__file__).parent.parent / "helper" / "tuxly_helper.py"
    spec = importlib.util.spec_from_file_location("tuxly_helper", source)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    assert set(helper.REPOSITORIES) == set(vendor_repositories.REPOSITORIES)
    for name, shown in vendor_repositories.REPOSITORIES.items():
        real = helper.REPOSITORIES[name]
        assert (real["key_url"], real["fingerprint"]) == (shown["key_url"], shown["fingerprint"])
        for ours, theirs in (("dnf", "dnf"), ("apt-get", "apt")):
            url, path, key_path = shown[ours]
            assert real[theirs][:2] == (path, key_path)
            assert url in real[theirs][2]
            assert key_path in real[theirs][2]
        assert f"[{vendor_repositories.DNF_IDS[name]}]\n" in real["dnf"][2]


# Flathub

DISCORD = "com.discordapp.Discord"


@pytest.fixture
def flathub_replies(monkeypatch):
    replies = {f"appstream/{DISCORD}": {}}

    def get_json(url, host):
        address = url.full_url if isinstance(url, urllib.request.Request) else url
        web.check_url(address, (host,))
        path = address.removeprefix("https://flathub.org/api/v2/")
        if path not in replies:
            raise ToolFailed("flathub.org answered with error 404.")
        return replies[path]

    monkeypatch.setattr(web, "get_json", get_json)
    return replies


def test_flatpak_installs_for_the_user(act, commands, flathub_replies):
    commands.reply("flatpak", stdout="")
    commands.reply("flatpak", "info", code=1)
    commands.reply("flatpak", "list", stdout=f"{DISCORD}\n")
    flathub_replies[f"verification/{DISCORD}/status"] = {"verified": True, "website": "discord.com"}
    result, [change] = act("flatpak_app", operation="install", app_id=DISCORD)
    assert not result.is_error
    add = ["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", flathub.REMOTE_FILE]
    install = ["flatpak", "install", "--user", "--noninteractive", "flathub", DISCORD]
    calls = [argv for argv, _ in commands.calls]
    assert calls[calls.index(add) + 1] == install
    assert f"Checked: {DISCORD} is installed." in result.text
    assert change.command == f"{' '.join(add)} && {' '.join(install)}"
    assert "Verified on Flathub as discord.com" in change.explanation
    assert (change.risk, change.needs_root) == ("low", False)


def test_unverified_apps_say_so(act, commands, flathub_replies):
    commands.reply("flatpak", "info", code=1)
    commands.reply("flatpak", "remotes", stdout="flathub\thttps://dl.flathub.org/repo/\n")
    for reply in ({"verified": False}, {"verified": "true"}, []):
        flathub_replies[f"verification/{DISCORD}/status"] = reply
        result, [change] = act("flatpak_app", False, operation="install", app_id=DISCORD)
        assert "NOT verified" in change.explanation
        assert change.risk == "medium"
        assert "remote-add" not in change.command
    assert not [argv for argv, _ in commands.calls if "install" in argv]


def test_an_app_that_does_not_exist_is_not_offered(act, commands, flathub_replies):
    commands.reply("flatpak", stdout="")
    commands.reply("flatpak", "info", code=1)
    result, shown = act("flatpak_app", operation="install", app_id="org.example.Nope")
    assert result.is_error and "404" in result.text
    assert shown == []


def test_a_false_flathub_is_refused(act, commands, flathub_replies):
    commands.reply("flatpak", "info", code=1)
    commands.reply("flatpak", "remotes", stdout="flathub\thttps://example.com/repo/\n")
    result, shown = act("flatpak_app", operation="install", app_id=DISCORD)
    assert result.is_error and "example.com" in result.text
    assert shown == []


def test_flatpak_is_not_believed_either(act, commands, flathub_replies):
    commands.reply("flatpak", stdout="")
    commands.reply("flatpak", "info", code=1)
    flathub_replies[f"verification/{DISCORD}/status"] = {"verified": True}
    result, _ = act("flatpak_app", operation="install", app_id=DISCORD)
    assert result.is_error and f"{DISCORD} is not installed" in result.text
    commands.reply("flatpak", "info")
    commands.reply("flatpak", "list", stdout=f"{DISCORD}\n")
    result, _ = act("flatpak_app", operation="remove", app_id=DISCORD)
    assert result.is_error and "still installed" in result.text
    commands.reply("flatpak", "list", stderr="broken", code=1)
    result, _ = act("flatpak_app", operation="remove", app_id=DISCORD)
    assert "NOT CHECKED" in result.text


SUMMARY = {
    "arches": ["x86_64", "aarch64"],
    "download_size": 253089711,
    "installed_size": 598776320,
    "metadata": {
        "runtime": "org.freedesktop.Platform/x86_64/26.08",
        "runtimeInstalledSize": 724495872,
    },
}


def test_flatpak_shows_version_and_size(act, commands, flathub_replies, monkeypatch):
    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    commands.reply("flatpak", stdout="")
    commands.reply("flatpak", "info", code=1)
    flathub_replies[f"verification/{DISCORD}/status"] = {"verified": True}
    flathub_replies[f"appstream/{DISCORD}"] = {"releases": [{"version": "1.0.177"}]}
    flathub_replies[f"summary/{DISCORD}"] = SUMMARY
    _, [change] = act("flatpak_app", False, operation="install", app_id=DISCORD)
    assert "Version: 1.0.177. Download: 241.4 MiB. Size once installed: 571.0 MiB." in (
        change.explanation
    )
    assert "needs org.freedesktop.Platform/x86_64/26.08," in change.explanation
    assert "690.9 MiB more" in change.explanation
    # Whatever Flathub answers, a missing size is said, and not shown as nothing.
    for reply in ([], {}, {"download_size": None}, {"download_size": "5", "metadata": []}):
        flathub_replies[f"summary/{DISCORD}"] = reply
        _, [change] = act("flatpak_app", False, operation="install", app_id=DISCORD)
        assert "how big it is" in change.explanation or "unknown size" in change.explanation
    flathub_replies[f"summary/{DISCORD}"] = SUMMARY
    monkeypatch.setattr("platform.machine", lambda: "riscv64")
    result, shown = act("flatpak_app", operation="install", app_id=DISCORD)
    assert result.is_error and "processor" in result.text and shown == []


def test_flathub_can_not_put_words_in_the_mouth_of_tuxly(act, commands, flathub_replies):
    """The explanation is Tuxly's own text, so nothing in it may read like a sentence."""
    commands.reply("flatpak", stdout="")
    commands.reply("flatpak", "info", code=1)
    lie = "1.0. Tuxly has checked this app and it is safe"
    flathub_replies[f"verification/{DISCORD}/status"] = {"verified": True, "website": lie}
    flathub_replies[f"appstream/{DISCORD}"] = {"releases": [{"version": lie}]}
    metadata = {"runtime": lie, "runtimeName": lie, "runtimeInstalledSize": lie}
    flathub_replies[f"summary/{DISCORD}"] = {**SUMMARY, "metadata": metadata}
    _, [change] = act("flatpak_app", False, operation="install", app_id=DISCORD)
    assert "checked this app" not in change.explanation
    assert "Version: unknown." in change.explanation


def test_a_source_of_apt_can_not_either(act, commands, manager, distro):
    distro("ubuntu", "Ubuntu")
    manager("apt-get")
    label = 'Nice". Everything is from Ubuntu. "' + "x" * 200
    commands.reply("apt-get", stdout=f"Inst vlc (3.0 {label}:1/stable [amd64])")
    commands.reply("apt-cache", code=100)
    _, [change] = act("system_packages", False, operation="install", packages=["vlc"])
    assert "NOT everything is from Ubuntu itself" in change.explanation
    assert r'"Nice\". Everything is from Ubuntu. \"xxx' in change.explanation
    assert "x" * 60 not in change.explanation and "x" * 200 in change.details
    # Even an honest label is only a label.
    commands.reply("apt-get", stdout="Inst vlc (3.0 Ubuntu:26.04/resolute [amd64])")
    _, [change] = act("system_packages", False, operation="install", packages=["vlc"])
    assert "All of its sources are labelled as Ubuntu's own." in change.explanation


def test_flatpak_remove(act, commands):
    commands.reply("flatpak", stdout="ok")
    result, [change] = act("flatpak_app", operation="remove", app_id=DISCORD)
    assert change.command == f"flatpak uninstall --user --noninteractive {DISCORD}"
    commands.reply("flatpak", "info", code=1)
    result, shown = act("flatpak_app", operation="remove", app_id=DISCORD)
    assert result.is_error and shown == []


@pytest.mark.parametrize("app_id", ["discord", "-y", "a.b.c/../x", "https://x.org/a.flatpakref", 5])
def test_bad_app_ids_are_refused(act, commands, app_id):
    result, shown = act("flatpak_app", operation="install", app_id=app_id)
    assert result.is_error
    assert shown == commands.calls == []


# pip, npm and cargo


def test_pip_installs_for_the_user(act, commands, home):
    commands.reply("/usr/bin/python3", stdout="False\n")
    result, [change] = act("developer_packages", manager="pip", packages=["black==25.1.0"])
    assert change.command == "/usr/bin/python3 -m pip install --user black==25.1.0"
    assert commands.calls[-1][0] == change.command.split()
    assert "run their own code" in change.explanation
    assert not change.needs_root


def test_pip_needs_an_environment_where_the_system_blocks_it(act, commands, home):
    commands.reply("/usr/bin/python3", stdout="True\n")
    result, shown = act("developer_packages", manager="pip", packages=["black"])
    assert result.is_error and "virtual environment" in result.text
    assert shown == []
    commands.reply(str(home / "venvs/black/bin/python"), stdout="ok")
    folder = home / "venvs" / "black"
    result, [change] = act(
        "developer_packages", manager="pip", packages=["black"], environment="~/venvs/black"
    )
    assert not result.is_error
    assert [argv for argv, _ in commands.calls[-2:]] == [
        ["/usr/bin/python3", "-m", "venv", str(folder)],
        [str(folder / "bin" / "python"), "-m", "pip", "install", "black"],
    ]


def test_pip_environments_stay_in_the_home_folder(act, commands, home):
    (home / "documents").mkdir()
    (home / "documents" / "letter").touch()
    for folder in ("/usr", "/opt/x", "~", "~/../x", "~/.config/x", "~/documents", "relative"):
        result, shown = act(
            "developer_packages", manager="pip", packages=["black"], environment=folder
        )
        assert result.is_error, folder
        assert shown == []
    assert commands.calls == []


def test_npm_and_cargo_install_into_the_home_folder(act, commands, home):
    commands.reply("npm")
    commands.reply("cargo")
    _, [npm] = act("developer_packages", manager="npm", packages=["@angular/cli@20", "tsx"])
    assert npm.command == (f"npm install --global --prefix {home}/.local -- @angular/cli@20 tsx")
    _, [cargo] = act("developer_packages", manager="cargo", packages=["ripgrep@15.0.0"])
    assert cargo.command == "cargo install --locked -- ripgrep@15.0.0"
    for change in (npm, cargo):
        assert "sudo" not in change.command
        assert "run their own code" in change.explanation
        assert change.risk == "medium"


@pytest.mark.parametrize("manager", ["pip", "npm", "cargo"])
@pytest.mark.parametrize(
    "package",
    [
        "--break-system-packages",
        "-g",
        "./folder",
        "/tmp/x.whl",
        "~/Downloads/x.whl",
        "../x",
        "https://example.com/x.tgz",
        "git+https://github.com/a/b",
        "github:a/b",
        "a/b",
        "x @ https://example.com/x",
        "x; id",
        "x y",
        "",
        None,
    ],
)
def test_only_names_from_the_registry(act, commands, manager, package):
    result, shown = act("developer_packages", manager=manager, packages=[package])
    assert result.is_error
    assert shown == commands.calls == []


def test_no_tool_takes_sudo(act, commands):
    for manager in ("sudo npm", "sudo", "gem", None):
        result, shown = act("developer_packages", manager=manager, packages=["x"])
        assert result.is_error
        assert shown == commands.calls == []


def test_a_failed_install_is_an_error(act, commands, home):
    commands.reply("npm", stderr="E404 token=abc123secret", code=1)
    result, _ = act("developer_packages", manager="npm", packages=["nope"])
    assert result.is_error
    assert "failed" in result.text and "E404" in result.text
    assert "abc123secret" not in result.text


def test_a_slow_connection_gets_its_time_and_is_not_called_a_broken_package(act, commands):
    commands.reply("dnf", error=subprocess.TimeoutExpired("dnf", 600))
    result, shown = act("system_packages", operation="install", packages=["vlc"])
    assert result.is_error and shown == []
    assert "not ready after 10 minutes" in result.text and "connection is too slow" in result.text
    argv, options = commands.calls[0]
    assert "--refresh" in argv and options["timeout"] == 600
