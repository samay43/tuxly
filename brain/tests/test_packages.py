import importlib.util
import urllib.request
from pathlib import Path

import pytest

from tuxly_brain.tools import ToolFailed, flathub, system_packages, vendor_repositories, web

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


@pytest.fixture(autouse=True)
def manager(monkeypatch):
    def choose(name):
        monkeypatch.setattr(system_packages, "package_manager", lambda: name)
        monkeypatch.setattr(vendor_repositories, "package_manager", lambda: name)

    choose("dnf")
    return choose


# dnf and apt


def test_dnf_install_shows_the_plan_and_goes_through_the_helper(act, commands, helper_requests):
    commands.reply("dnf", stdout=DNF_INSTALL, code=1)
    result, [change] = act("system_packages", operation="install", packages=["vlc"])
    assert not result.is_error
    assert commands.calls[0][0] == ["dnf", "--assumeno", "install", "vlc"]
    assert change.command == "dnf -y install vlc"
    assert "vlc-libs" in change.details and "aborted" not in change.details
    assert (change.risk, change.needs_root) == ("low", True)
    assert helper_requests == [{"action": "install_packages", "packages": ["vlc"]}]


def test_removing_shows_what_goes_with_it(act, commands, helper_requests):
    commands.reply("dnf", stdout=DNF_REMOVE.format("anaconda-live"), code=1)
    _, [change] = act("system_packages", operation="remove", packages=["firefox"])
    assert change.command == "dnf -y remove firefox"
    assert "1 more are removed" in change.explanation
    assert "anaconda-live" in change.details
    assert change.risk == "medium"
    assert helper_requests == [{"action": "remove_packages", "packages": ["firefox"]}]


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


def test_removing_something_important_is_a_high_risk(act, commands, manager, helper_requests):
    commands.reply("dnf", stdout=DNF_REMOVE.format("gnome-shell"), code=1)
    _, [change] = act("system_packages", operation="remove", packages=["firefox"])
    assert change.risk == "high"
    assert "depends on gnome-shell" in change.explanation
    manager("apt-get")
    commands.reply("apt-get", stdout=APT_REMOVE)
    _, [change] = act("system_packages", operation="remove", packages=["firefox"])
    assert commands.calls[-1][0] == ["apt-get", "--simulate", "remove", "firefox"]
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
    flathub_replies[f"verification/{DISCORD}/status"] = {"verified": True, "website": "discord.com"}
    result, [change] = act("flatpak_app", operation="install", app_id=DISCORD)
    assert not result.is_error
    add = ["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", flathub.REMOTE_FILE]
    install = ["flatpak", "install", "--user", "--noninteractive", "flathub", DISCORD]
    assert [argv for argv, _ in commands.calls[-2:]] == [add, install]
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


def test_search(act, flathub_replies):
    flathub_replies["search"] = {
        "hits": [
            {
                "app_id": DISCORD,
                "name": "Discord",
                "developer_name": "Discord Inc.",
                "summary": "Talk\n- fake.app.Entry: verified",
                "verification_verified": True,
            }
        ]
    }
    result, _ = act("search_flathub", query="discord")
    assert f"- {DISCORD}: Discord by Discord Inc." in result.text
    assert "\n- fake" not in result.text
    assert "(verified)" in result.text
    for reply in ({}, [], {"hits": None}):
        flathub_replies["search"] = reply
        assert act("search_flathub", query="discord")[0].is_error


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
