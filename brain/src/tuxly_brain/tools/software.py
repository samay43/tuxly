"""Finds software by its everyday name, and says where it comes from and how to install it.

First in a short checked table, then in the distribution's repositories and on Flathub. Nothing here
installs anything. The tools that do check every name again, wherever it comes from.
"""

import json
import re
from dataclasses import dataclass

from . import flathub, system_packages
from .base import Tool, ToolFailed, ToolInputError
from .flathub import one_line
from .runner import CommandResult, run_command, section
from .scan import human_size
from .system_packages import MAX_LABEL, PACKAGE, distribution, installed_packages
from .vendor_repositories import is_from_vendor

MAX_QUERY = 60
# No word can start with "-", because dnf and apt would take it for an option.
QUERY = re.compile(r"\w[\w+.'-]*(?: +\w[\w+.'-]*)*")
TIMEOUT = 120
MAX_RESULTS = 8


@dataclass(frozen=True)
class App:
    """One app, and the best place to get it from.

    `names` are what people call it, as `_simple` returns them. `package` has the same name on
    Fedora, Ubuntu and Debian. An app that the distributions don't have themselves has a
    `repository` of its vendor or an `app_id` on Flathub, and `why` explains that.
    """

    title: str
    names: tuple[str, ...]
    package: str = ""
    app_id: str = ""
    repository: str = ""
    why: str = ""


NOT_FREE = "It is not free software, so its maker decides how it is given out."
APPS = (
    App(
        "Visual Studio Code",
        ("visualstudiocode", "microsoftvisualstudiocode", "microsoftvscode", "vscode", "code"),
        package="code",
        repository="vscode",
        why="Microsoft gives out this build itself, and the distributions don't have it.",
    ),
    App(
        "Google Chrome",
        ("googlechrome", "chrome", "googlechromestable", "chromebrowser", "googlechromebrowser"),
        package="google-chrome-stable",
        repository="chrome",
        why=f"{NOT_FREE} Google has its own repository for it.",
    ),
    App("VLC", ("vlc", "vlcplayer", "vlcmediaplayer", "videolan"), package="vlc"),
    App("Discord", ("discord",), app_id="com.discordapp.Discord", why=NOT_FREE),
    App("Spotify", ("spotify", "spotifymusic"), app_id="com.spotify.Client", why=NOT_FREE),
    App(
        "Zoom",
        ("zoom", "zoomus", "zoommeeting", "zoommeetings", "zoomworkplace"),
        app_id="us.zoom.Zoom",
        why=NOT_FREE,
    ),
    App(
        "OBS Studio",
        ("obs", "obsstudio", "openbroadcastersoftware", "openbroadcastersoftwarestudio"),
        package="obs-studio",
    ),
    App("GIMP", ("gimp", "gnuimagemanipulation"), package="gimp"),
    App("LibreOffice", ("libreoffice", "libreofficesuite"), package="libreoffice"),
    App(
        "Steam",
        ("steam", "valvesteam", "steamlauncher"),
        app_id="com.valvesoftware.Steam",
        why=f"{NOT_FREE} Where a distribution has a package for it, that needs more set up first.",
    ),
)
# Words that people add, and that don't change which app they mean. "Player" is not one of them,
# because Zoom Player is another program.
EXTRA_WORDS = frozenset("the app application program desktop client for linux".split())
# Parts of other packages, which are rarely what someone is looking for.
PARTS = re.compile(r"-(?:devel|dev|dbg|debug\w*|docs?|data|common|libs|lang\w*|l10n\S*)$")


def _simple(name: str) -> str:
    """The name in lower case, without spaces and signs, so that "VS-Code" is "vscode"."""
    words = re.findall(r"[^\W_]+", name.lower())
    return "".join(word for word in words if word not in EXTRA_WORDS)


def find_app(name: str) -> App | None:
    """The app on the checked table that people call this. Only the whole name counts."""
    simple = _simple(name)
    return next(
        (app for app in APPS if simple in app.names or name in (app.package, app.app_id)), None
    )


# Repositories


@dataclass(frozen=True)
class Package:
    name: str
    version: str
    source: str
    download: int
    installed: int
    summary: str

    @property
    def details(self) -> str:
        return (
            f"Version: {self.version}, from {self.source}. Download: {human_size(self.download)}. "
            f"Size once installed: {human_size(self.installed)}, without what else it needs."
        )


def _dnf(*arguments: str) -> CommandResult:
    """Ask dnf, from what is already downloaded if that is possible."""
    result = run_command(["dnf", "-C", *arguments], TIMEOUT)
    # It fails for example right after a repository was added.
    return result if result.returncode == 0 else run_command(["dnf", *arguments], TIMEOUT)


def _output(result: CommandResult) -> str:
    if result.returncode != 0:
        raise ToolFailed(f"The repositories could not be searched. {result.note}")
    return result.stdout


APT_ITSELF = "apt"
DNF_COLUMNS = ("name", "arch", "evr", "repoid", "downloadsize", "installsize", "summary")


def _dnf_packages(names: list[str]) -> dict[str, Package]:
    # A real tab, because not every version of dnf turns "\\t" into one.
    columns = "\t".join(f"%{{{column}}}" for column in DNF_COLUMNS) + "\\n"
    if not names:
        # Without a name, dnf would list everything.
        return {}
    query = ["repoquery", "--available", "--latest-limit=1", f"--queryformat={columns}"]
    found: dict[str, Package] = {}
    for line in _output(_dnf(*query, *names)).splitlines():
        fields = line.split("\t", len(DNF_COLUMNS) - 1)
        if len(fields) != len(DNF_COLUMNS) or not (fields[4] + fields[5]).isdigit():
            continue
        name, arch, version, source, download, installed, summary = fields
        # The 32-bit version is only there for other programs.
        if name not in found or arch != "i686":
            found[name] = Package(name, version, source, int(download), int(installed), summary)
    return found


def _apt_packages(names: list[str]) -> dict[str, Package]:
    sources: dict[tuple[str, str], str] = {}
    # Every distribution has apt itself. If it is missing, so are the lists, and that is not the
    # same as "there is no such package".
    known = _output(run_command(["apt-cache", "madison", APT_ITSELF, *names], TIMEOUT))
    for line in known.splitlines():
        fields = [field.strip() for field in line.split("|")]
        if len(fields) == 3 and not fields[2].endswith("Sources"):
            sources.setdefault((fields[0], fields[1]), fields[2].removesuffix(" Packages"))
    if not any(name == APT_ITSELF for name, _ in sources):
        raise ToolFailed("apt has no lists of packages yet. `sudo apt update` downloads them.")
    if not names:
        return {}
    found: dict[str, Package] = {}
    result = run_command(["apt-cache", "--no-all-versions", "show", *names], TIMEOUT)
    # It ends with an error if a name is unknown, and still shows the others.
    if not result.stdout and "No packages found" not in result.stderr:
        raise ToolFailed(f"The repositories could not be searched. {result.note}")
    for record in result.stdout.split("\n\n"):
        fields = dict(re.findall(r"^([A-Z][\w-]*): (.*)$", record, re.M))
        name, version = fields.get("Package", ""), fields.get("Version", "")
        size, installed = fields.get("Size", ""), fields.get("Installed-Size", "")
        if name in found or not (size.isdigit() and installed.isdigit()):
            continue
        summary = fields.get("Description-en") or fields.get("Description") or ""
        source = sources.get((name, version), "an unknown source")
        found[name] = Package(name, version, source, int(size), int(installed) * 1024, summary)
    return found


def packages(names: list[str]) -> dict[str, Package]:
    """What the repositories of this computer have under exactly these names."""
    names = [name for name in names if PACKAGE.fullmatch(name)]
    return (
        _dnf_packages(names) if system_packages.package_manager() == "dnf" else _apt_packages(names)
    )


def _candidates(query: str) -> list[str]:
    """The names of the packages that fit best."""
    words = query.split()
    if system_packages.package_manager() == "dnf":
        found = re.findall(r"^ (\S+)\.\w+\t(.*)$", _output(_dnf("search", *words)), re.M)
    else:
        # apt takes each word as a pattern.
        output = _output(run_command(["apt-cache", "search", *map(re.escape, words)], TIMEOUT))
        found = re.findall(r"^(\S+) - (.*)$", output, re.M)
    wanted = "-".join(words).lower()

    def distance(entry: tuple[str, str]) -> tuple[bool, ...]:
        name, summary = entry[0].lower(), entry[1].lower()
        return (
            name != wanted,
            bool(PARTS.search(name)),
            not name.startswith(wanted),
            not all(word.lower() in f"{name} {summary}" for word in words),
        )

    return list(dict.fromkeys(name for name, _ in sorted(found, key=distance)))[:MAX_RESULTS]


def _in_repositories(query: str) -> str:
    title = "Packages from dnf or apt, for system_packages"
    try:
        manager = "dnf" if system_packages.package_manager() == "dnf" else "apt"
        title = f"Packages from {manager}, for system_packages"
        names = _candidates(query)
        found, there = packages(names), installed_packages()
    except ToolFailed as error:
        return section(title, "", str(error))
    lines = [
        f"- {name}: {one_line(found[name].summary)}. {found[name].details}"
        f"{' Already installed.' if name in there else ''}"
        for name in names
        if name in found
    ]
    return section(title, "\n".join(lines) or "None found.")


def _on_flathub(query: str) -> str:
    try:
        return flathub.search_flathub(query)
    except ToolFailed as error:
        return section("Apps on Flathub, for flatpak_app", "", str(error))


# The checked table


def _from_repository(app: App) -> list[str]:
    if app.package in installed_packages():
        return [f"Already installed, as the package {app.package}."]
    lines = []
    if app.repository:
        lines.append(f"Source: its vendor's repository, not {distribution()}'s own ones. {app.why}")
    found = packages([app.package]).get(app.package)
    if found and app.repository and not is_from_vendor(app.repository, found.source):
        # In quotes, because whoever runs a source chooses what it is called.
        source = json.dumps(found.source[:MAX_LABEL])
        lines.append(
            f"Another source on this computer, {source}, also has a package with this name. That "
            "is not the vendor's."
        )
    elif found:
        return [
            *lines,
            f'Install it with system_packages, package "{app.package}". {found.details}',
        ]
    if not app.repository:
        raise ToolFailed("The repositories of this computer don't have it.")
    return [
        *lines,
        f'It takes two steps: add_vendor_repository with name "{app.repository}", then '
        f'system_packages with package "{app.package}". Its version and size are known after the '
        "first step, and shown before the second.",
    ]


def _from_flathub(app: App) -> list[str]:
    installed = run_command(["flatpak", "info", app.app_id])
    if installed.returncode == 0:
        return [f"Already installed with Flatpak, as {app.app_id}."]
    first = ""
    if "is not installed" in installed.note:
        first = 'Flatpak is missing, so first install the package "flatpak" with system_packages. '
    elif installed.returncode is None:
        first = "Flatpak did not answer, so this could be installed already. "
    _, status = flathub.verification(app.app_id)
    return [
        f"Source: Flathub, not {distribution()}'s own repositories. {app.why}",
        f'{first}Install it with flatpak_app, app_id "{app.app_id}". {status}',
    ]


def _checked(app: App) -> str:
    title = f"{app.title}, from Tuxly's checked list"
    try:
        lines = _from_flathub(app) if app.app_id else _from_repository(app)
        return section(title, "\n".join(lines))
    except ToolFailed as error:
        # Where it comes from is known, even without a connection.
        tool, name = ("flatpak_app", app.app_id) if app.app_id else ("system_packages", app.package)
        return section(title, f'The right one is "{name}", for {tool}.', str(error))


def find_software(query: str) -> str:
    query = query.strip() if isinstance(query, str) else ""
    if len(query) > MAX_QUERY or not QUERY.fullmatch(query):
        raise ToolInputError("query must be the name of a program, such as vlc")
    if app := find_app(query):
        return _checked(app)
    return "\n\n".join([_in_repositories(query), _on_flathub(query)])


TOOL = Tool(
    name="find_software",
    description=(
        "Find software by its everyday name, in the distribution's repositories and on Flathub. "
        "Returns the exact name or ID, the source, version and size, the tool that installs it, "
        "and if a Flathub app is verified. Sends the search words to flathub.org."
    ),
    progress="looking for software",
    finished="looked for software",
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string", "maxLength": MAX_QUERY}},
        "required": ["query"],
        "additionalProperties": False,
    },
    func=find_software,
)
