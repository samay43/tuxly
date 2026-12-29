"""Installs and removes packages from the distribution's repositories, with dnf or apt."""

import re
import shutil
from typing import Any

from .base import Change, ChangeTool, Effect, Label, ToolFailed, ToolInputError
from .changing import REASON, check_reason, shorten
from .root_helper import ask_helper
from .runner import SEARCH_PATH, run_command

# The helper checks the names again by itself.
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._-]{0,127}")
MAX_PACKAGES = 20
PREVIEW_TIMEOUT = 120
OPERATIONS = ("install", "remove")
# Removing these, or one that takes them along, can leave a computer that doesn't start, or a system
# without a desktop or network. Both names on Fedora and on Ubuntu and Debian.
IMPORTANT = re.compile(
    # Files for developers can be removed, for example along with a compiler.
    r"(?!\S*-(?:devel|dev|headers|docs?|rpm-macros|debuginfo|debugsource)$)"
    # Only for containers and virtual machines. A computer that starts from a multipath drive also
    # has the package device-mapper-multipath, which would then be removed too and is on the list.
    r"(?!(?:systemd-container|systemd-import-keys|device-mapper-multipath-libs)$)"
    # The kernel and what starts it
    r"(?:kernel(?!-(?:devel|headers|doc|srpm))\S*|linux-(?:image|modules|signed|base|firmware)\S*|"
    r"linux-(?:generic|virtual|lowlatency|oem|raspi|aws|azure|gcp)\S*|grub\S*|shim\S*|"
    r"efibootmgr|dracut\S*|initramfs-tools\S*|initscripts\S*|microcode_ctl|"
    # Drives
    r"lvm2\S*|cryptsetup\S*|device-mapper\S*|dmsetup|multipath-tools\S*|mdadm|btrfs-progs|"
    r"e2fsprogs|xfsprogs|dosfstools|zfs\S*|mount|util-linux\S*|"
    # The base of the system
    r"glibc\S*|libc6|libc-bin|bash|dash|coreutils\S*|systemd\S*|libsystemd\S*|udev|libudev\S*|"
    r"init|dbus\S*|filesystem|setup|base-files|base-passwd|libselinux\S*|selinux-policy\S*|"
    r"sudo\S*|polkit\S*|policykit\S*|passwd|login|shadow-utils|pam|libpam\S*|authselect\S*|"
    r"dnf\S*|libdnf\S*|apt|libapt\S*|rpm|rpm-libs|dpkg|flatpak|"
    # Network and desktop
    r"NetworkManager\S*|network-manager\S*|wpa_?supplicant|netplan\S*|gnome-shell|gdm3?|"
    r"plasma-workspace|plasma-desktop|sddm|lightdm|xorg-x11-server\S*|mutter|kwin\S*|mesa\S*|"
    r"pipewire|wireplumber|ubuntu-desktop\S*)"
)
MAX_SHOWN = 15
# What apt says about itself, and not about the packages. Only these exact lines are left out, so
# that nothing else can ever be missing from what the user approves.
APT_PROGRESS = (
    "NOTE: This is only a simulation!",
    "      apt-get needs root privileges for real execution.",
    "      Keep also in mind that locking is deactivated,",
    "      so don't depend on the relevance to the real current situation!",
    "Reading package lists...",
    "Building dependency tree...",
    "Reading state information...",
    "Solving dependencies...",
)


def package_manager() -> str:
    for name in ("dnf", "apt-get"):
        if shutil.which(name, path=SEARCH_PATH):
            return name
    raise ToolFailed("Only distributions with dnf or apt are supported yet.")


def check_names(packages: Any) -> list[str]:
    if not isinstance(packages, list) or not 1 <= len(packages) <= MAX_PACKAGES:
        raise ToolInputError(f"packages must be a list of 1 to {MAX_PACKAGES} names")
    for name in packages:
        if not isinstance(name, str) or not PACKAGE.fullmatch(name) or name.endswith("-"):
            raise ToolInputError(
                "each package must be a plain name from the repositories, such as vlc. "
                "Files, web addresses, groups and patterns can't be used"
            )
    return packages


def preview(manager: str, operation: str, packages: list[str]) -> tuple[str, list[str]]:
    """Ask the package manager what would happen. Returns its plan and the packages removed."""
    if manager == "dnf":
        argv = ["dnf", "--assumeno", operation, *packages]
    else:
        argv = ["apt-get", "--simulate", operation, *packages]
    result = run_command(argv, PREVIEW_TIMEOUT)
    if result.returncode is None:
        raise ToolFailed(f"Nothing was changed. {result.note}")
    output = f"{result.stdout}\n{result.stderr}"
    if manager == "dnf":
        # It ends with an error code here, because --assumeno answers no.
        changes = "Transaction Summary:" in output
        # What it prints while loading is in stderr.
        plan = result.stdout
        start = re.search(r"^Package +Arch.*$", plan, re.M)
        plan = plan[start.start() :] if start else plan
        plan = plan.replace("Operation aborted by the user.", "").strip()
        removed = []
        removing = False
        for line in plan.splitlines():
            if line.endswith(":"):
                removing = line.startswith("Removing")
            elif removing and line.startswith(" ") and line.split():
                removed.append(line.split()[0])
    else:
        changes = result.returncode == 0 and re.search(r"^(?:Inst|Remv) ", output, re.M)
        # The lines after these repeat the same thing for each package.
        plan = re.split(r"^(?:Inst|Remv|Conf) ", output, maxsplit=1, flags=re.M)[0]
        plan = "\n".join(line for line in plan.splitlines() if line not in APT_PROGRESS).strip()
        removed = [line.split()[1] for line in output.splitlines() if line.startswith("Remv ")]
    if not changes:
        raise ToolFailed(f"Nothing was changed. {shorten(output.strip())}")
    return plan, removed


def system_packages(operation: str, packages: list[str], reason: str) -> Change:
    if operation not in OPERATIONS:
        raise ToolInputError(f"operation must be one of: {', '.join(OPERATIONS)}")
    packages = check_names(packages)
    reason = check_reason(reason)
    manager = package_manager()
    plan, removed = preview(manager, operation, packages)

    names = ", ".join(packages)
    if operation == "install":
        explanation = f"Installs {names} from the repositories set up on this computer."
        risk = "low"
        if removed:
            explanation += f" It also REMOVES {len(removed)} packages. Check them below."
            risk = "high"
    else:
        explanation = f"Removes {names}. Your own files and settings stay."
        risk = "medium"
        others = [name for name in removed if name not in packages]
        if others:
            explanation += f" {len(others)} more are removed with it. Check them below."
    important = [name for name in removed if IMPORTANT.fullmatch(name)]
    if important:
        explanation += f" The system depends on {', '.join(important)}."
        risk = "high"
    return Change(
        command=" ".join([manager, "-y", operation, *packages]),
        explanation=explanation,
        risk=risk,
        needs_root=True,
        make=lambda: (
            shorten(ask_helper(f"{operation}_packages", packages=packages).message) or "Done."
        ),
        reason=reason,
        details=plan,
        log_details=True,
        # Packages can't be backed up.
        needs_backup=bool(removed) and risk == "high",
    )


def _installed() -> dict[str, set[str]]:
    """The names of all installed packages, with their versions."""
    if package_manager() == "dnf":
        columns = "%{NAME} %{EPOCH}:%{VERSION}-%{RELEASE}\\n"
        result = run_command(["rpm", "-qa", "--queryformat", columns], PREVIEW_TIMEOUT)
        lines = [line.split() for line in result.stdout.splitlines()]
    else:
        # "ii" means installed. A removed package can stay on the list for its settings.
        columns = "--showformat=${db:Status-Abbrev}\\t${Package}\\t${Version}\\n"
        result = run_command(["dpkg-query", "--show", columns], PREVIEW_TIMEOUT)
        lines = [line.split()[1:] for line in result.stdout.splitlines() if line.startswith("ii")]
    packages: dict[str, set[str]] = {}
    for line in lines:
        if len(line) == 2:
            packages.setdefault(line[0], set()).add(line[1])
    if result.returncode != 0 or not packages:
        raise ToolFailed(f"The installed packages can't be listed. {result.note}".strip())
    return packages


def _names_of(name: str) -> set[str]:
    """What is installed under this name. dnf also accepts vim for vim-enhanced, for example."""
    if package_manager() != "dnf":
        return set()
    for option in ([], ["--whatprovides"]):
        found = run_command(["rpm", "-q", *option, "--queryformat", "%{NAME}\\n", "--", name])
        if found.returncode == 0:
            return set(found.stdout.split())
    return set()


def _some(names: set[str]) -> str:
    """For reading only. In a command, a part of the names would be wrong."""
    listed = sorted(names)
    more = len(listed) - MAX_SHOWN
    return ", ".join(listed[:MAX_SHOWN]) + (f" and {more} more" if more > 0 else "")


def _changed(operation: str, packages: list[str]) -> Effect:
    install = operation == "install"
    manager = "dnf" if package_manager() == "dnf" else "apt"
    before = _installed()
    missing = [name for name in packages if name not in before and not _names_of(name)]

    def check(result: str) -> None:
        now = _installed()
        if install:
            wrong = [name for name in packages if name not in now and not _names_of(name)]
        else:
            wrong = [name for name in packages if name in now]
        if wrong:
            state = "not" if install else "still"
            raise ToolFailed(f"This is {state} installed: {', '.join(wrong)}.")

    def undo_now(old_version: str | None) -> str:
        now = _installed()
        new, gone = now.keys() - before.keys(), before.keys() - now.keys()
        updated = {name for name in now.keys() & before.keys() if now[name] != before[name]}
        asked = new & set(packages).union(*map(_names_of, missing if install else []))
        parts = []
        if asked:
            parts.append(f"run `sudo {manager} remove {' '.join(sorted(asked))}`")
        if gone:
            parts.append(f"run `sudo {manager} install {' '.join(sorted(gone))}`")
        # Not in a command, because something else could have installed or updated them too.
        if new - asked:
            parts.append(f"these are new too, and can stay: {_some(new - asked)}")
        if updated:
            parts.append(f"these were updated, which can't be undone here: {_some(updated)}")
        return "; ".join(parts)

    if not install:
        names = " ".join(packages)
        undo = f"run `sudo {manager} install {names}`, with whatever else was removed"
    elif missing:
        undo = f"run `sudo {manager} remove {' '.join(missing)}`. What comes with it can stay"
    else:
        undo = "not needed, because everything is there already"
    return Effect(
        action=f"{operation} {', '.join(packages)} with {manager}",
        expected=(
            f"{', '.join(packages)} {'is' if len(packages) == 1 else 'are'} "
            f"{'' if install else 'no longer '}on the list of installed packages"
        ),
        undo=undo,
        check=check,
        undo_now=undo_now,
    )


def _detail(arguments: dict[str, Any]) -> Label | None:
    try:
        names = ", ".join(check_names(arguments.get("packages")))
    except ToolInputError:
        return None
    operation = arguments.get("operation")
    if operation not in OPERATIONS:
        return None
    done = {"install": "installed", "remove": "removed"}[operation]
    return Label(f"checking what it takes to {operation} {names}", f"{done} {names}")


TOOL = ChangeTool(
    name="system_packages",
    description=(
        "Install or remove packages from the repositories set up on this computer, with dnf or "
        "apt. The person sees everything that would be installed or removed, and it happens only "
        "if they say yes. Use exact package names for this distribution. For VS Code (package "
        "code) and Google Chrome (package google-chrome-stable), use add_vendor_repository first."
    ),
    progress="checking a change to the installed packages",
    finished="changed the installed packages",
    detail=_detail,
    input_schema={
        "type": "object",
        "properties": {
            "operation": {"type": "string", "enum": list(OPERATIONS)},
            "packages": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": MAX_PACKAGES,
                "description": 'For example ["vlc"].',
            },
            "reason": REASON,
        },
        "required": ["operation", "packages", "reason"],
        "additionalProperties": False,
    },
    plan=system_packages,
    effect=_changed,
)
