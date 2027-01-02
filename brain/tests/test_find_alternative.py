import pytest

from tuxly_brain.backends import tool_label
from tuxly_brain.tools import run_tool, system_packages, web
from tuxly_brain.tools.alternatives import load_alternatives

DNF = """\
Package Arch   Version       Repository  Size
Installing:
 gimp   x86_64 2:3.2.8-1.fc45 updates 110.0 MiB

Transaction Summary:
 Installing: 1 package
"""
INSTALLED = "bash 0:5.3-1.fc45.x86_64\ngimp 2:3.2.8-1.fc45.x86_64\n"


def find(app):
    result = run_tool("find_alternative", {"app": app})
    assert not result.is_error
    return result.text


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_):
        raise AssertionError("This must not ask the internet.")

    monkeypatch.setattr(web, "open_url", refuse)


@pytest.mark.parametrize("app", load_alternatives(), ids=lambda app: app.app)
def test_every_listed_app_gives_all_that_the_list_says(app, commands):
    for name in (app.app, app.app.upper(), *app.aliases):
        text = find(name)
        assert text.startswith(f"## Instead of {app.app} on Linux\n")
        for line in (app.browser, app.note):
            assert line in text
        for item in app.alternatives:
            assert f"{item.name}{' (the same app)' if item.same_app else ''}: " in text
            assert item.difference in text
            for name in (item.flathub, item.dnf, item.apt):
                assert name in text
        # The end is there, so nothing was cut.
        assert text.endswith(("Don't guess other names.", "nothing to install for this."))
    assert commands.calls == []


def test_the_sources_are_told_apart():
    text = find("Phone Link")
    assert "Fedora package kde-connect; Ubuntu package kdeconnect\n" in text
    photoshop = find("Photoshop")
    assert "Fedora and Ubuntu package gimp; Flathub ID org.gimp.GIMP (verified)\n" in photoshop
    assert "Flathub ID com.spotify.Client (NOT verified: its developer" in find("spotify")
    assert "nothing to install" in find("Xbox") and "system_packages" not in find("Xbox")


@pytest.mark.parametrize(
    ("asked", "app"),
    [
        ("photoshop 2024", "Adobe Photoshop"),
        ("  Adobe   Photoshop ", "Adobe Photoshop"),
        ("MS Word", "Microsoft Office"),
        ("Office 2019", "Microsoft Office"),
        ("Office 365", "Microsoft Office"),
        ("7-Zip 23.01", "7-Zip"),
        ("Visual Studio 2022", "Visual Studio"),
        ("visual studio code", "Visual Studio Code"),
        ("Photoshop CC", "Adobe Photoshop"),
        ("Photoshop CS6", "Adobe Photoshop"),
        ("Lightroom Classic", "Adobe Lightroom"),
        ("VLC player", "VLC"),
        ("Acrobat Pro", "Adobe Acrobat Reader"),
        ("Chrome browser", "Google Chrome"),
    ],
)
def test_usual_ways_to_write_a_name(asked, app):
    assert find(asked).startswith(f"## Instead of {app} on Linux\n")


@pytest.mark.parametrize(
    ("asked", "similar"),
    [
        ("Notion", None),
        ("Windows 11", None),
        ("Adobe", None),
        # These share only an everyday word or a vendor with listed apps.
        ("GitHub Desktop", None),
        ("Google Meet", None),
        ("Free Download Manager", None),
        ("EA app", None),
        ("Windows Terminal", None),
        ("Google Photos", None),
        ("photoshp", "Adobe Photoshop, "),
        ("Taks Manager", "Task Manager, "),
        ("Photoshop Elements", "Adobe Photoshop, "),
        ("VMware Player", "VMware Workstation, "),
        ("Edge Browser", "Microsoft Edge, "),
    ],
)
def test_an_app_that_is_not_listed_gets_an_honest_answer(asked, similar):
    """Also when a similar one is listed, because that can be a different app."""
    text = find(asked)
    assert f"'{asked}' is not in the list. Say so." in text
    assert "isn't from Tuxly's reviewed list" in text
    assert "Flathub ID" not in text and "package" not in text
    if similar:
        assert f"The list has {similar}" in text
    else:
        assert "The list has" not in text


@pytest.mark.parametrize("app", ["", "  ", "x" * 61, "Word\nExcel", 5, None, ["Word"]])
def test_a_name_that_cannot_be_one_is_refused(app):
    result = run_tool("find_alternative", {"app": app})
    assert result.is_error and "the name of one Windows app" in result.text


def test_the_window_shows_which_app_is_looked_up():
    label = tool_label("find_alternative", {"app": "word 2016"})
    assert label.running == "looking up alternatives to Microsoft Office"
    # Something the model made up isn't shown as Tuxly's own words.
    assert "Notion" not in tool_label("find_alternative", {"app": "Notion"}).running


@pytest.mark.parametrize(
    ("app", "name", "package"),
    [
        ("Google Chrome", "chrome", "google-chrome-stable"),
        ("VS Code", "vscode", "code"),
        ("Visual Studio", "vscode", "code"),
    ],
)
def test_the_vendors_own_repository_comes_before_an_unverified_app(app, name, package):
    text = find(app)
    vendor = f"add_vendor_repository {name}, then system_packages {package}; Flathub ID "
    assert vendor in text
    assert "Where it says add_vendor_repository, use that first" in text


def test_only_these_have_a_vendors_repository():
    for app in load_alternatives():
        for item in app.alternatives:
            listed = item.flathub in ("com.google.Chrome", "com.visualstudio.code")
            assert bool(item.vendor) == listed, item.name
    assert "add_vendor_repository" not in find("Photoshop")


# The install flow


def test_a_package_from_the_list_is_installed_after_approval(
    act, commands, helper_requests, monkeypatch
):
    monkeypatch.setattr(system_packages, "package_manager", lambda: "dnf")
    commands.reply("dnf", stdout=DNF, code=1)
    commands.reply("rpm", "-qa", stdout=INSTALLED)
    assert "Ubuntu package gimp;" in find("Photoshop")
    request = {"operation": "install", "packages": ["gimp"]}
    result, [change] = act("system_packages", False, **request)
    assert result.is_error and helper_requests == []
    assert change.command == "dnf -y install gimp"
    result, [change] = act("system_packages", **request)
    assert not result.is_error
    [sent] = helper_requests
    assert sent["action"] == "install_packages" and sent["packages"] == ["gimp"]
    assert any(change.startswith("+ gimp ") for change in sent["changes"])


def test_an_app_from_the_list_is_installed_from_flathub_after_approval(act, commands, monkeypatch):
    app_id = "com.discordapp.Discord"
    assert app_id in find("Discord")
    monkeypatch.setattr(web, "get_json", lambda url, host: {"verified": True})
    commands.reply("flatpak", "info", code=1)
    commands.reply("flatpak", "remotes", stdout="flathub\thttps://dl.flathub.org/repo/\n")
    commands.reply("flatpak", "install", stdout="ok")
    commands.reply("flatpak", "list", stdout=f"{app_id}\n")
    install = ["flatpak", "install", "--user", "--noninteractive", "flathub", app_id]
    result, [change] = act("flatpak_app", False, operation="install", app_id=app_id)
    assert result.is_error and install not in [argv for argv, _ in commands.calls]
    result, [change] = act("flatpak_app", operation="install", app_id=app_id)
    assert not result.is_error and change.command == " ".join(install)
    made = [argv for argv, _ in commands.calls]
    # Afterwards, the list of apps says whether it is really there.
    assert made.count(install) == 1
    assert made[made.index(install) + 1][:2] == ["flatpak", "list"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        *(
            ("system_packages", {"operation": "install", "packages": [name]})
            for name in (
                "https://download.teamviewer.com/download/linux/teamviewer.x86_64.rpm",
                "./teamviewer_amd64.deb",
                "/home/ana/Downloads/teamviewer.rpm",
                "ppa:teamviewer/ppa",
                "copr:someone/teamviewer",
                "gimp --repofrompath=x,https://example.com",
                "--allow-unauthenticated",
            )
        ),
        *(
            ("flatpak_app", {"operation": "install", "app_id": name})
            for name in (
                "https://example.com/teamviewer.flatpakref",
                "/tmp/teamviewer.flatpak",
                "--from=https://example.com/x.flatpakref",
                "other-remote com.teamviewer.TeamViewer",
            )
        ),
        ("add_vendor_repository", {"name": "teamviewer"}),
        ("add_vendor_repository", {"name": "https://example.com/repo"}),
        ("download_file", {"url": "https://download.teamviewer.com/linux/teamviewer_amd64.deb"}),
        ("run_readonly", {"command": "bash", "arguments": ["install.sh"]}),
        ("run_readonly", {"command": "curl", "arguments": ["https://example.com/install.sh"]}),
    ],
)
def test_other_sources_are_refused_without_asking(
    act, commands, helper_requests, home, tool, arguments
):
    result, shown = act(tool, **arguments)
    assert result.is_error
    assert result.text.startswith(("Invalid input: ", "Refused: "))
    assert shown == commands.calls == helper_requests == []
