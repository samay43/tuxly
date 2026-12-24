"""Space that could probably be freed. This only measures, and never deletes anything.

Cleanup commands appear here as text for the user to read. None of them is ever run.
"""

import platform
import re
from pathlib import Path

from .base import Tool
from .runner import run_command, section
from .scan import SCAN_TIMEOUT_SECONDS, display_path, human_size, scan_note

PACKAGE_CACHES = {
    "dnf": ["/var/cache/libdnf5", "/var/cache/dnf", "/var/cache/PackageKit"],
    "apt": ["/var/cache/apt", "/var/cache/PackageKit"],
}
KERNEL_QUERIES = {
    "dnf": ["rpm", "-q", "--qf", r"%{NAME}\t%{VERSION}-%{RELEASE}.%{ARCH}\t%{SIZE}\n"]
    + ["kernel-core", "kernel-modules", "kernel-modules-core", "kernel-modules-extra"],
    # dpkg-query expands the * itself. Its sizes are in KiB.
    "apt": ["dpkg-query", "-W", "-f", r"${Package}\t${db:Status-Status}\t${Installed-Size}\n"]
    + ["linux-image-*", "linux-modules-*"],
}
SUGGESTIONS = {
    "dnf": [
        "Package cache: sudo dnf clean packages",
        "Old kernels: sudo dnf remove --oldinstallonly",
    ],
    "apt": [
        "Package cache: sudo apt clean",
        "Old kernels and other unneeded packages: sudo apt autoremove --purge",
    ],
}
COMMON_SUGGESTIONS = [
    "System logs: sudo journalctl --vacuum-size=200M",
    "Trash: empty it in the Files app (this deletes those files for good)",
    "~/.cache: delete the folder of one large app while that app is closed",
    "Flatpak: flatpak uninstall --unused (lists what it found and asks first)",
]


def _package_manager() -> str | None:
    """Go by the distribution, since rpm and dpkg can both be installed on either family."""
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return None
    family = {release["ID"], *release.get("ID_LIKE", "").split()}
    if family & {"fedora", "rhel"}:
        return "dnf"
    if family & {"debian", "ubuntu"}:
        return "apt"
    return None


def _folders(manager: str | None) -> str:
    home = Path.home()
    paths = [
        *PACKAGE_CACHES.get(manager or "", []),
        str(home / ".local/share/Trash"),
        str(home / ".cache"),
    ]
    result = run_command(["du", "-x", "-D", "-s", "-k", "-0", *paths], timeout=SCAN_TIMEOUT_SECONDS)
    lines = []
    for entry in result.stdout.split("\0"):
        size, tab, name = entry.partition("\t")
        if tab and size.isdigit():
            lines.append(f"{human_size(int(size) * 1024):>10}  {display_path(name)}")
    return section("Package cache, trash and app caches", "\n".join(lines), scan_note(result))


def _kernel_sizes(manager: str, output: str) -> dict[str, int]:
    """Add up the packages that belong to each kernel version, in bytes."""
    sizes: dict[str, int] = {}
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 3 or not fields[2].isdigit():
            continue  # "package kernel-modules-extra is not installed"
        if manager == "dnf":
            version, size = fields[1], int(fields[2])
        else:
            # Skips removed packages, and ones like linux-image-generic that hold no kernel.
            match = re.fullmatch(
                r"linux-(?:image|modules)-(?:unsigned-|extra-)?(\d.*)", fields[0].split(":")[0]
            )
            if fields[1] != "installed" or match is None:
                continue
            version, size = match[1], int(fields[2]) * 1024
        sizes[version] = sizes.get(version, 0) + size
    return sizes


def _kernels(manager: str | None) -> str:
    title = "Installed kernels"
    if manager is None:
        return section(title, "", "Not checked: this distribution is not supported yet.")
    result = run_command(KERNEL_QUERIES[manager])
    sizes = _kernel_sizes(manager, result.stdout)
    if not sizes:
        return section(title, "", result.note or "No kernel packages were found.")

    running = platform.release()
    lines = [
        f"{human_size(size):>10}  {version}{' (running now)' if version == running else ''}"
        for version, size in sizes.items()
    ]
    if len(sizes) > 2:
        lines.append("Keep the running kernel and one other as a fallback. The rest are old.")
    else:
        lines.append("Nothing to remove: a second kernel is a useful fallback.")
    return section(title, "\n".join(lines))


def _rows(output: str) -> list[list[str]]:
    return [line.split("\t") for line in output.splitlines() if "\t" in line]


def _flatpak_runtimes() -> str:
    title = "Flatpak runtimes that no installed app uses"
    runtimes = run_command(
        ["flatpak", "list", "--runtime", "--columns=application,arch,branch,size"]
    )
    if runtimes.returncode != 0:
        return section(title, "", runtimes.note)
    apps = run_command(["flatpak", "list", "--app", "--columns=application,runtime"])
    if apps.returncode != 0:
        # Without the list of apps, every runtime would wrongly look unused.
        return section(title, "", apps.note)

    used = {row[1] for row in _rows(apps.stdout)}
    unused = [
        f"{row[3]:>10}  {row[0]} {row[2]}"
        for row in _rows(runtimes.stdout)
        # Add-ons such as org.gnome.Platform.Locale belong to a runtime, so only judge the
        # runtimes themselves.
        if len(row) == 4
        and row[0].endswith((".Platform", ".Sdk"))
        and "/".join(row[:3]) not in used
    ]
    return section(title, "\n".join(unused) or "None found.")


def cleanup_candidates() -> str:
    manager = _package_manager()
    logs = run_command(["journalctl", "--disk-usage"])
    suggestions = [*SUGGESTIONS.get(manager or "", []), *COMMON_SUGGESTIONS]
    return "\n\n".join(
        [
            _folders(manager),
            _kernels(manager),
            section("System logs", logs.stdout, logs.note),
            _flatpak_runtimes(),
            section("Commands the user could run (Tuxly has not run them)", "\n".join(suggestions)),
        ]
    )


TOOL = Tool(
    name="cleanup_candidates",
    description=(
        "Measure space that can probably be freed: package cache, old kernels, system logs, the "
        "home folder's trash, ~/.cache, and unused Flatpak runtimes. It also lists a suitable "
        "cleanup command for each. It only measures and never deletes anything. Trash folders "
        "on other drives are not counted, and kernel sizes leave out files in /boot."
    ),
    progress="measuring what could be cleaned up",
    finished="measured what could be cleaned up",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    func=cleanup_candidates,
)
